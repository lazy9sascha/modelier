"""Read one Orca snapshot for a policy or a single route."""

import re
import time
from datetime import datetime, timezone

from .hook import _config
from .policy import DOMAINS, load_policy
from .route import _cell, _grade, select_route
from .usage_orca import read_usage


_MAX_AGE = 1800
# Policy labels can be arbitrary text. Keep provider/model IDs, but reject
# apparent paths and email addresses before a label can enter a reason.
_PRIVATE = re.compile(r"(?:^|[\s=:])(?:~|\.\.?)?[/\\]|(?<=[^\s/@])@[^\s/@]+\.[^\s/@]+")


class InputError(Exception):
    """A fixed instruction that is safe to show to the caller."""


def _labels(policy):
    yield from policy["settings"]["pools"]
    for name, route in policy["routes"].items():
        yield name
        yield route["agent"]
        yield route["model"]
        yield route["vendor"]
    for domains in policy["cells"].values():
        for slots in domains.values():
            for slot in slots:
                yield slot["effort"] or ""


def read_policy(config=None, policy=None):
    if policy is None:
        try:
            policy, _ = _config(config)
        except Exception:
            raise InputError("Check the hook configuration or give a valid --config file.") from None
    try:
        result = load_policy(policy)
    except Exception:
        raise InputError("Check that the policy file exists and contains a valid Modelier policy.") from None
    if any(_PRIVATE.search(label) for label in _labels(result)):
        raise InputError("Remove paths and email addresses from policy labels.")
    return result


def _cell_pools(policy, tier, domain):
    """Main pools, their direct vetoes and extra pools, including unmetered ones."""
    settings = policy["settings"]["pools"]
    routes = [policy["routes"][slot["route"]] for slot in _cell(policy, tier, domain)]
    names = {route["pool"] for route in routes}
    names |= {settings[name]["vetoed_by"] for name in names} - {None}
    names.update(name for route in routes for name in route["extra_pools"])
    return names


def _metered(policy, names):
    return sorted(name for name in names if not policy["settings"]["pools"][name]["unmetered"])


def _metered_pools(policy, tier, domain):
    return _metered(policy, _cell_pools(policy, tier, domain))


def _usage(names):
    if not names:
        return {"readings": [], "problems": []}
    try:
        return read_usage(names, max_age=_MAX_AGE)
    except Exception:
        raise InputError("Check that Orca can read quota and retry.") from None


def _select(policy, tier, domain, usage, now, authors=()):
    return select_route(policy, tier, domain, usage["readings"], now, max_age=_MAX_AGE,
                        withheld=usage.get("withheld", ()), authors=authors)


def route(policy, tier, domain, authors):
    if any(name not in policy["routes"] for name in authors):
        raise InputError("Use route IDs from the current policy in author.")
    usage = _usage(_metered_pools(policy, tier, domain))
    result = _select(policy, tier, domain, usage, time.time(), authors)
    return {**result, "usage_problems": usage["problems"]}


def _utc(timestamp):
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _pool(settings, name, usage, now):
    grade = _grade(name, usage["readings"], settings, now, _MAX_AGE)
    withheld = grade["blind"] and name in usage.get("withheld", ())
    windows = [{"window": key, "used_pct": window["used_pct"], "resets_at": _utc(window["reset_ts"])}
               for key, window in grade["windows"].items()]
    return {
        "pool": name, "grade": grade["grade"], "expiring": grade["expiring"],
        "pace": grade["pace_state"], "unmetered": settings["pools"][name]["unmetered"],
        "reason": "no reading" if withheld else grade["reason"], "windows": windows,
    }


def _status_cell(policy, tier, domain, usage, now):
    # The selector needs a concrete domain. Prefer general for a fallback.
    target = domain
    if domain == "*":
        cells = policy["cells"][tier]
        target = next((d for d in ("general", *DOMAINS) if d not in cells), None)
        if target is None:  # Even a fully shadowed fallback gets its own row.
            policy = dict(policy, cells={tier: {"*": cells["*"]}})
            target = "general"
    result = _select(policy, tier, target, usage, now)
    del result["schema"]
    result["domain"] = domain
    return result


def status(policy):
    cells = [(tier, domain) for tier, domains in policy["cells"].items() for domain in domains]
    names = {name for tier, domain in cells for name in _cell_pools(policy, tier, domain)}
    usage = _usage(_metered(policy, names))
    now = time.time()
    return {
        "schema": 1, "time": _utc(now),
        "pools": [_pool(policy["settings"], name, usage, now) for name in sorted(names)],
        "cells": [_status_cell(policy, tier, domain, usage, now) for tier, domain in cells],
        "usage_problems": usage["problems"],
    }


def lines(result):
    for pool in result["pools"]:
        yield f"{pool['pool']}: {pool['grade']} ({pool['reason']})"
    for cell in result["cells"]:
        primary = cell["primary"]
        choice = "no route is available"
        if primary:
            effort = f", effort {primary['effort']}" if primary["effort"] else ""
            blind = ", blind" if primary["blind"] else ""
            choice = f"{primary['route']}: {primary['agent']} {primary['model']}{effort}{blind}"
        yield f"{cell['tier']}/{cell['domain']}: {choice}"
