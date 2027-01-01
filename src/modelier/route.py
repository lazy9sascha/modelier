"""Select a route for one task. docs/CONTRACT.md has the rules of each step."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Iterable
from zoneinfo import ZoneInfo

from .grade import _evidence_problem, _is_blind, grade_pool
from .policy import DOMAINS, TIERS, vendor_key


_MAX_SELECTED = 3
_AMBER_PENALTY = 100
_OVERFLOW_PENALTY = 200
_OVERFLOW_WEIGHT = 0.15
_MAX_OVERFLOW_USED = 1000
_GAP = 0.01
# Outside this range, a local time can be impossible.
_MIN_NOW = 86400
_MAX_NOW = 253402214400


def select_route(policy: dict, tier: str, domain: str, readings: Iterable, now: float, *,
                 exclude_vendors=(), allow_overflow=(), sessions=None, max_age=None,
                 withheld=(), authors=(), blocked=None, reserved=None) -> dict:
    """Return the best route, a maximum of two alternatives, and each rejected route."""
    if tier not in TIERS:
        raise ValueError(f"unknown tier: {tier!r}")
    if domain not in DOMAINS:
        raise ValueError(f"unknown domain: {domain!r}")
    pools = policy["settings"]["pools"]
    exclude_vendors = sorted(_names(exclude_vendors, "exclude_vendors"))
    allow_overflow = _names(allow_overflow, "allow_overflow")
    for pool in allow_overflow:
        if pool not in pools:
            raise ValueError(f"unknown pool in allow_overflow: {pool!r}")
    _check_clock(now, max_age)
    excluded = {vendor_key(vendor) for vendor in exclude_vendors}

    for name in _names(authors, "authors"):
        if name not in policy["routes"]:
            raise ValueError("authors: unknown route")
        excluded.add(vendor_key(policy["routes"][name]["vendor"]))

    withheld = set(_names(withheld, "withheld"))
    blocked = blocked or {}
    readings = list(readings)
    grades = {}

    def pool_grade(pool):
        if pool not in grades:
            grade = _grade(pool, readings, policy["settings"], now, max_age)
            if reserved and reserved.get(pool) and grade["grade"] != "UNKNOWN":
                # Only a real RED reading can qualify for paid overflow.
                real_red = grade["grade"] == "RED"
                grade = _grade(pool, readings, policy["settings"], now, max_age, reserved[pool])
                grade["reserved_red"] = grade["grade"] == "RED" and not real_red
            if grade["blind"] and pool in withheld:
                grade.update(blind=False, reason="no reading")
            grades[pool] = grade
        return grades[pool]

    priority = policy.get("choices", {}).get("priority", "balance")
    available, fallback, rejected = [], [], []
    for slot in _cell(policy, tier, domain):
        route = policy["routes"][slot["route"]]
        pool = pools[route["pool"]]
        reason = blocked.get(slot["route"]) or _rejection(route, pool, pool_grade, excluded, allow_overflow)
        if reason:
            rejected.append({"route": slot["route"], "agent": route["agent"],
                             "model": route["model"], "reason": reason})
            continue
        grade = _route_grade(route, pool_grade)
        rank, emergency = _rank(slot, grade["expiring"])
        rank += sum(item["add"] for item in policy["adjust"]
                    if item["route"] == slot["route"] and _in_scope(item, tier, domain)
                    and _in_time(item, now))
        rank = round(rank, 6)  # equal sums must be equal ranks, also 0.1 + 0.2 and 0.3
        count = _session_count(sessions, route["pool"])
        group = fallback if grade["blind"] else available
        group.append({
            "rank": rank,
            "defer_emergency": priority != "balance" and emergency,
            "defer_metered": priority == "saving" and any(
                not pools[name]["unmetered"] for name in (route["pool"], *route["extra_pools"])),
            "emergency": emergency,
            # A pin never prefers paid extra usage. The usual order applies to such a route.
            "pin": None if grade["grade"] == "RED" else slot.get("pin"),
            "result": {
                "route": slot["route"], "agent": route["agent"], "model": route["model"],
                "effort": slot["effort"], "vendor": route["vendor"], "pool": route["pool"],
                "grade": grade["grade"], "score": _score(rank, grade, pool, count, priority),
                "blind": grade["blind"], "overflow": grade["grade"] == "RED",
                "reason": grade["reason"],
            },
        })

    # A pinned route is always first, so no score rule moves it or compares with it.
    if priority != "performance":
        movable, movable_fallback = _movable(available), _movable(fallback)
        for item in policy["order"]:
            if _in_scope(item, tier, domain):
                _apply_order(item, movable)
                _apply_order(item, movable_fallback)
        for item in policy.get("prefer", ()):
            if _in_scope(item, tier, domain):
                _apply_prefer(item, movable + movable_fallback, policy["routes"], grades)
                break
    selected = sorted(_select(available) + _select(fallback), key=_pin)
    selected = [route["result"] for route in selected[:_MAX_SELECTED]]
    return {
        "schema": 1, "tier": tier, "domain": domain,
        "primary": selected[0] if selected else None,
        "alternatives": selected[1:],
        "rejected": rejected,
        "warnings": _warnings(exclude_vendors, policy["routes"]),
    }


def _check_clock(now, max_age):
    # A comparison with NaN is false, so these checks also reject NaN.
    if not (_is_number(now) and _MIN_NOW <= now <= _MAX_NOW):
        raise ValueError(f"now: must be a number from {_MIN_NOW} to {_MAX_NOW}")
    if max_age is not None and not (_is_number(max_age) and 0 <= max_age < math.inf):
        raise ValueError("max_age: must be null or a finite number of 0 or more")


def _names(value, argument):
    """Reject one string, because a loop would read each character as a name."""
    if not isinstance(value, (list, tuple, set, frozenset)) or not all(
            isinstance(name, str) for name in value):
        raise ValueError(f"{argument}: must be a list, a tuple or a set of strings")
    return value


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _cell(policy, tier, domain):
    domains = policy["cells"].get(tier, {})
    return domains.get(domain, domains.get("*", []))


def _grade(pool, readings, settings, now, max_age, reserved=None):
    grade = grade_pool(pool, readings, settings, now, reserved=reserved)
    grade["amber"] = grade["grade"] == "AMBER"
    grade["blind"] = _is_blind(pool, settings["pools"][pool], readings, grade["windows"])
    windows = grade["windows"].values()
    old = max_age is not None and any(now - window["observed_ts"] > max_age for window in windows)
    if old and grade["grade"] != "RED":
        grade["grade"] = "UNKNOWN"
    if grade["grade"] == "RED":
        grade["full"] = (not old and not _evidence_problem(settings["pools"][pool], grade["windows"], now)
                         and all(window["used_pct"] is not None for window in windows))
    return grade


def _rejection(route, pool, pool_grade, excluded, allow_overflow):
    """Return the first reason that applies, or None for an available route."""
    if vendor_key(route["vendor"]) in excluded:
        return "excluded_vendor"
    veto = pool["vetoed_by"]
    if veto is not None and pool_grade(veto)["grade"] == "RED":
        return f"vetoed_by_{veto}"
    for name in route["extra_pools"]:
        extra = pool_grade(name)
        if extra["grade"] in ("RED", "UNKNOWN") and not extra["blind"]:
            return f"limited_by_{name}"
    grade = pool_grade(route["pool"])
    if grade["blind"]:
        return None
    stopped = any("stop_at" in window for window in grade["windows"].values())
    if grade["grade"] == "RED" and pool["overflow"] and not stopped and not grade.get("reserved_red"):
        if route["pool"] not in allow_overflow:
            return "overflow_not_permitted"
        return None if grade["full"] else "pool_UNKNOWN"  # paid usage needs a full reading
    return f"pool_{grade['grade']}" if grade["grade"] in ("RED", "UNKNOWN") else None


def _route_grade(route, pool_grade):
    """Combine available quotas without changing the cached main pool."""
    main = pool_grade(route["pool"])
    if not route["extra_pools"]:
        return main
    extras = [(name, pool_grade(name)) for name in route["extra_pools"]]
    grades = [main] + [grade for _, grade in extras]
    worst = max((grade["grade"] for grade in grades), key=("GREEN", "AMBER", "UNKNOWN", "RED").index)
    penalty = max(grade["penalty"] for grade in grades)
    reasons = [main["reason"]]
    for name, grade in extras:
        if grade["blind"] or grade["grade"] == worst or grade["penalty"] == penalty:
            reasons.append(f"{name}: {grade['reason']}")
    return dict(main, grade=worst, penalty=penalty, blind=any(g["blind"] for g in grades),
                amber=any(g["amber"] for g in grades), reason="; ".join(reasons))


def _rank(slot, expiring):
    """Return the rank before the adjust items, and the emergency state."""
    if expiring and slot["rank_when_expiring"] is not None:
        return slot["rank_when_expiring"], False
    return slot["rank"], slot["emergency"]


def _in_scope(item, tier, domain):
    return tier in item["tiers"] and domain in item["domains"]


def _in_time(item, now):
    until, hours = item["until"], item["hours"]
    if until is not None and now >= datetime.fromisoformat(until).timestamp():
        return False
    if hours is None:
        return True
    # UTC must also work on a system without time zone data.
    zone = timezone.utc if hours["timezone"] == "UTC" else ZoneInfo(hours["timezone"])
    local = datetime.fromtimestamp(math.floor(now), zone)
    return local.weekday() in hours["days"] and any(
        start <= local.hour < end for start, end in hours["ranges"])


def _session_count(sessions, pool):
    """Return the session count of a pool. It is only a hint, so a bad number is 0."""
    count = (sessions or {}).get(pool)
    if not _is_number(count):
        return 0
    try:
        count = float(count)
    except OverflowError:
        return 0
    return count if math.isfinite(count) and count > 0 else 0


def _round(score):
    return round(float(score), 2) + 0.0  # the addition changes -0.0 to 0.0


def _score(rank, grade, pool, count, priority):
    score = rank
    if priority != "performance":
        limits = pool["session_penalty"]
        prefix = "expiring_" if grade["expiring"] else ""
        score += min(limits[prefix + "each"] * count, limits[prefix + "max"])
        if grade["grade"] != "RED":
            score += grade["penalty"] + (_AMBER_PENALTY if grade["amber"] else 0)
    if grade["grade"] == "RED":  # only a route that uses permitted overflow gets here
        score += _OVERFLOW_PENALTY + _OVERFLOW_WEIGHT * min(grade["used_pct"], _MAX_OVERFLOW_USED)
    return _round(score)


def _apply_order(item, available):
    """Move the route of the item if its score does not obey the item."""
    results = {route["result"]["route"]: route["result"] for route in available}
    moved = results.pop(item["route"], None)
    if moved is None or moved["grade"] not in item["when_grade"]:
        return
    after = [result["score"] for name, result in results.items() if name in item["after"]]
    before = [result["score"] for name, result in results.items()
              if (name not in item["after"] if item["before"] == "*" else name in item["before"])]
    score = moved["score"]
    if all(score > other for other in after) and all(score < other for other in before):
        return
    moved["score"] = _round(min(before) - _GAP if before else max(after) + _GAP)


def _pool_usage(grade):
    """A balance alone sorts after any known percentage."""
    windows = grade["windows"].values()
    percentages = [w for w in windows if w["used_pct"] is not None]
    if windows and not percentages:
        return math.inf
    return max((w["used_pct"] for w in percentages if not w["expiring"]), default=0)


def _apply_prefer(item, available, routes, grades):
    groups = {name: index for index, group in enumerate(item["groups"]) for name in group}
    preferred = []
    limit = math.inf
    for candidate in available:
        result = candidate["result"]
        name = result["route"]
        route = routes[name]
        main = grades[route["pool"]]
        pools = [main] + [grades[pool] for pool in route["extra_pools"]]
        if (name not in groups or result["grade"] != "GREEN"
                or any(pool["pace_state"] == "OVER_DAILY" for pool in pools)):
            limit = min(limit, result["score"])
            continue
        # Stable sorting preserves cell order when all five keys tie.
        key = (not main["expiring"], groups[name], max(map(_pool_usage, pools)),
               result["score"], candidate["rank"])
        preferred.append((key, result))

    preferred.sort(key=lambda pair: pair[0])
    for _, result in reversed(preferred):
        if result["score"] >= limit:
            result["score"] = _round(limit - _GAP)
        limit = result["score"]


def _pin(route):
    """The position of a pinned route. All other routes come later and are equal."""
    return math.inf if route["pin"] is None else route["pin"]


def _movable(available):
    return [route for route in available if route["pin"] is None]


def _select(available):
    """Take the pinned routes and one route for each other agent, then fill the free positions."""
    # The sort is stable, so the order of the cell decides the last ties.
    ordered = sorted(available, key=lambda route: (
        _pin(route), route["defer_emergency"], route["defer_metered"], route["result"]["score"], route["rank"]))
    first, agents = [], set()
    for route in ordered:
        if route["pin"] is not None or (
                not route["emergency"] and route["result"]["agent"] not in agents):
            agents.add(route["result"]["agent"])
            first.append(route)
    rest = [route for route in ordered if route not in first]
    return (first + rest)[:_MAX_SELECTED]


def _warnings(exclude_vendors, routes):
    known = {vendor_key(route["vendor"]) for route in routes.values()}
    result = {}
    for vendor in exclude_vendors:
        key = vendor_key(vendor)
        if key not in known:
            result.setdefault(key, f"excluded vendor {vendor!r} has no route in the policy")
    return list(result.values())
