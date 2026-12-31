"""Select a new route for a stopped worker. docs/CONTRACT.md has the rules."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

from .leader import _pools
from .route import _check_clock, _grade, _route_grade, select_route


def select_failover(policy: dict, tier: str, domain: str, failed: str, readings: Iterable, now: float, *,
                    limit_reached=False, authors=(), exclude_vendors=(), max_age=None,
                    withheld=()) -> dict:
    """Return the action for the stopped route, and the routes that can continue its task.

    limit_reached means that the caller saw a clear usage limit message from the provider. A 429
    response, a timeout, a login error or a lost process is not such a message.
    """
    routes, settings = policy["routes"], policy["settings"]
    if not isinstance(failed, str) or failed not in routes:
        raise ValueError("failed: unknown route")
    if not isinstance(limit_reached, bool):
        raise ValueError("limit_reached: must be true or false")
    _check_clock(now, max_age)
    readings = list(readings)
    failed_pools = _pools(routes[failed])
    blocked = {}
    for name, route in routes.items():
        # An unmetered pool has no quota that ends, so only a clear limit message stops it.
        shared = next((pool for pool in _pools(route) if pool in failed_pools
                       and (limit_reached or not settings["pools"][pool]["unmetered"])), None)
        if name == failed:
            blocked[name] = "failed_route"
        elif shared is not None:
            blocked[name] = f"shares_pool_{shared}"
        elif limit_reached and settings["pools"][route["pool"]]["vetoed_by"] in failed_pools:
            # The limit message is newer than a reading that is not yet RED.
            blocked[name] = f"vetoed_by_{settings['pools'][route['pool']]['vetoed_by']}"
    result = select_route(policy, tier, domain, readings, now, exclude_vendors=exclude_vendors,
                          authors=authors, max_age=max_age, withheld=withheld, blocked=blocked)
    return {
        "schema": result.pop("schema"), "tier": result.pop("tier"), "domain": result.pop("domain"),
        "failed": _state(failed, routes[failed], settings, readings, now, limit_reached, max_age),
        **result,
    }


def _state(name, route, settings, readings, now, limit_reached, max_age):
    """Return the action for the stopped route. The first condition that applies decides."""
    grades = {}

    def pool_grade(pool):
        if pool not in grades:
            grade = _grade(pool, readings, settings, now, max_age)
            if grade["blind"]:  # the blind exception is no evidence about a stopped worker
                grade.update(blind=False, reason="no reading")
            grades[pool] = grade
        return grades[pool]

    grade = _route_grade(route, pool_grade)
    reasons = [grade["reason"]]
    stopped = [pool for pool in _pools(route) if pool_grade(pool)["grade"] == "RED"]
    veto = settings["pools"][route["pool"]]["vetoed_by"]
    if veto is not None and pool_grade(veto)["grade"] == "RED":
        reasons.append(f"vetoed_by_{veto}: {pool_grade(veto)['reason']}")
        stopped.append(veto)
    if limit_reached:
        reasons.append("limit_reached")
    if limit_reached or stopped:
        action = "replace"
    elif grade["grade"] == "UNKNOWN":
        action = "unknown"
    else:
        action = "not_quota"
    return {"route": name, "grade": grade["grade"], "action": action, "reason": "; ".join(reasons),
            "resets_at": _utc(_last_reset([pool_grade(pool) for pool in stopped]))}


def _last_reset(grades):
    """The latest reset of the RED windows. Null if one of them has no reset time."""
    resets = [window["reset_ts"] for grade in grades for window in grade["windows"].values()
              if window["grade"] == "RED"]
    return max(resets) if resets and None not in resets else None


def _utc(timestamp):
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
