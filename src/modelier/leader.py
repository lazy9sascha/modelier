"""Tell if a leader must hand off, and to which route. docs/CONTRACT.md has the rules."""

from __future__ import annotations

from itertools import chain
from typing import Iterable, Optional

from .choices import leader_avoided_by
from .grade import MAX_TEXT, text_length
from .policy import PolicyError
from .route import _check_clock, _grade, _names, _rejection, _route_grade


def leaders(policy: dict) -> list:
    """Return the leaders of the policy, or raise an error that names the field."""
    result = policy.get("leaders")
    if not result and not policy.get("leaders_avoided"):
        raise PolicyError("leaders: is a required field for the selection of a leader")
    return result


def leader_limits(policy: dict, name: Optional[str]) -> dict:
    """Return the item of a leader, also if a choice avoids it, or an empty object."""
    items = [*leaders(policy), *policy.get("leaders_avoided", ())]
    return next((item for item in items if item["route"] == name), {})


def select_leader(policy: dict, current: Optional[str], readings: Iterable, now: float, *,
                  exclude=(), max_age=None, withheld=()) -> dict:
    """Return the action for the current leader, the next leader, and each rejected leader."""
    items, routes = leaders(policy), policy["routes"]
    settings = policy["settings"]
    _check_clock(now, max_age)
    if current is not None and (not isinstance(current, str) or current not in routes):
        raise ValueError("current: unknown route")
    if any(name not in routes for name in _names(exclude, "exclude")):
        raise ValueError("exclude: unknown route")
    _names(withheld, "withheld")  # no effect, because a leader never uses the blind exception
    readings = list(readings)
    grades = {}

    def pool_grade(pool):
        if pool not in grades:
            grade = _grade(pool, readings, settings, now, max_age)
            if grade["blind"]:
                grade.update(blind=False, reason="no reading")
            grades[pool] = grade
        return grades[pool]

    available, rejected = [], []
    for item in items:
        name = item["route"]
        route = routes[name]
        pools = _pools(route)
        reason = _exclusion(name, pools, current, routes, exclude)
        reason = reason or _rejection(route, settings["pools"][route["pool"]], pool_grade, (), ())
        reason = reason or _start_problem(item, {pool: pool_grade(pool) for pool in pools})
        if reason:
            rejected.append({"route": name, "agent": route["agent"], "model": route["model"],
                             "reason": reason})
            continue
        grade = _route_grade(route, pool_grade)
        over = any(pool_grade(pool)["pace_state"] == "OVER_DAILY" for pool in pools)
        available.append(((item["emergency"], grade["grade"] != "GREEN", over), {
            "route": name, "agent": route["agent"], "model": route["model"],
            "effort": item["effort"], "vendor": route["vendor"], "pool": route["pool"],
            "grade": grade["grade"], "emergency": item["emergency"], "reason": grade["reason"],
        }))
    # The sort is stable, so the order of the list decides each tie.
    ordered = [result for _, result in sorted(available, key=lambda pair: pair[0])]
    return {
        "schema": 1,
        "current": _state(current, leader_limits(policy, current), routes, settings["pools"], pool_grade,
                          () if current is None else leader_avoided_by(policy, current),
                          "choices" in policy),
        "next": ordered[0] if ordered else None,
        "alternatives": ordered[1:],
        "rejected": rejected,
    }


def _pools(route):
    return [route["pool"], *route["extra_pools"]]


def _exclusion(name, pools, current, routes, exclude):
    if name == current:
        return "current_leader"
    if name in exclude:
        return "excluded_route"
    if current is not None:
        for pool in pools:
            if pool in _pools(routes[current]):
                return f"shares_pool_{pool}"
    return None


def _known(grades, window):
    """The pools with a known percentage for one window name, and these percentages."""
    windows = [(pool, grade["windows"].get(window)) for pool, grade in grades.items()]
    return [(pool, item["used_pct"]) for pool, item in windows
            if item is not None and item["used_pct"] is not None]


def _reached(limits, grades):
    """The pool, name, percentage and limit of each window that is at or above its limit."""
    return [(pool, name, used, limit) for name, limit in limits.items()
            for pool, used in _known(grades, name) if used >= limit]


def _unchecked(names, grades):
    """The names of the windows without a known percentage. Their limits cannot be checked."""
    return [name for name in names if not _known(grades, name)]


def _start_problem(item, grades):
    # Without the check of stop_from, a new leader could have to hand off at once.
    if _reached(item["start_below"], grades) or _reached(item["stop_from"], grades):
        return "above_start_limit"
    if _unchecked([*item["start_below"], *item["stop_from"]], grades):
        return "window_UNKNOWN"
    return None


def _state(current, limits, routes, pools, pool_grade, avoided, short):
    """Return the action for the current leader. The first condition that applies decides."""
    if current is None:
        return {"route": None, "grade": None, "action": None, "reason": None}
    route = routes[current]
    grades = {pool: pool_grade(pool) for pool in _pools(route)}
    grade = _route_grade(route, pool_grade)
    veto = pools[route["pool"]]["vetoed_by"]
    vetoed = veto is not None and pool_grade(veto)["grade"] == "RED"
    reasons = [[grade["reason"]]]

    def reached(field):
        found = _reached(limits.get(field, {}), grades)
        reasons.append([f"{pool} {name} {used:g}% is at or above {field} {limit:g}%"
                        for pool, name, used, limit in found])
        return bool(found)

    if vetoed:
        reasons.append([f"vetoed_by_{veto}: {pool_grade(veto)['reason']}"])
    unchecked = _unchecked({**limits.get("stop_from", {}), **limits.get("warn_from", {})}, grades)
    # A known percentage only increases before its reset, so an old reading can also stop a leader.
    if reached("stop_from") or vetoed or grade["grade"] == "RED":
        action = "handoff"
    elif grade["grade"] == "UNKNOWN" or unchecked:
        action = "unknown"
        if unchecked:
            reasons.append(["window_UNKNOWN: " + ", ".join(unchecked)])
    elif reached("warn_from") or grade["grade"] == "AMBER" or avoided:
        action = "warn"
    else:
        action = "continue"
    # The user can have a reason to finish the work first, so an avoid alone gives only a warning.
    choices = [f"avoided by choice {name}" for name in avoided]
    text = "; ".join(chain(*reasons, choices))
    if short and text_length(text) > MAX_TEXT:
        reasons = [group if len(group) < 2 else [group[0], f"{len(group) - 1} more windows"]
                   for group in reasons]
        if len(choices) > 1:
            choices = [f"avoided by {len(choices)} choices"]
        text = "; ".join(chain(*reasons, choices))
    return {"route": current, "grade": grade["grade"], "action": action, "reason": text}
