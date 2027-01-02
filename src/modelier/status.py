"""Read quota once for a policy, a route, a leader or a failover."""

import time

from . import reservations
from .choices import add_choices, apply_choices, leader_avoided_by, load_choices, matches
from .failover import _utc, select_failover
from .grade import _DAILY_BUDGET
from .hook import _config
from .leader import leader_limits, leaders, select_leader
from .policy import DOMAINS, load_policy
from .route import _cell, _grade, select_route
from .usage_command import UsageError, read_sources
from .usage_orca import read_usage


_MAX_AGE = 1800


class InputError(Exception):
    """A fixed instruction that is safe to show to the caller."""


class _ConfiguredPolicy(dict):
    """Keep local programs separate from policy fields and out of serialized data."""

    def __init__(self, policy, config):
        super().__init__(policy)
        self.usage_commands = config.usage_commands
        self.mode = config.mode


def usage_commands(policy, required):
    """Skip configured programs if there is no metered pool to check."""
    return getattr(policy, "usage_commands", ()) if required else ()


def read_policy(config=None, policy=None, choices=None, *, option="--config"):
    """Load the policy, or the policy of the configuration, and apply the choices of the user.

    With policy, only the file in choices counts. Without it, the configuration gives the choices.
    option is the one that an error names.
    """
    optional = False
    hook_config = None
    if policy is None:
        try:
            hook_config = _config(config)
            policy, choices = hook_config.policy, hook_config.choices
            optional = hook_config.default_choices
        except UsageError as error:
            raise InputError(str(error)) from None
        except Exception:
            raise InputError(f"Check the hook configuration or give a valid {option} file.") from None
    try:
        policy = load_policy(policy)
    except Exception:
        raise InputError("Check that the policy file exists and contains a valid Modelier policy.") from None
    if choices is not None:
        try:
            policy = apply_choices(policy, load_choices(choices, optional=optional))
        except Exception:
            raise InputError("Check that the choices file exists and contains valid choices.") from None
    return _ConfiguredPolicy(policy, hook_config) if hook_config is not None else policy


def cell_choices(policy, tier, domain, failed=None):
    """The field choices for one cell, and for the stopped route. Empty without a choices file."""
    names = [slot["route"] for slot in _cell(policy, tier, domain)] + ([] if failed is None else [failed])
    return matches(policy, [(tier, domain)], _route_pools(policy, names))


def leader_choices(policy, current):
    names = [item["route"] for item in leaders(policy)] + ([] if current is None else [current])
    ids = [] if current is None else leader_avoided_by(policy, current)
    return matches(policy, ["leaders"], _route_pools(policy, names), ids)


def _cell_pools(policy, tier, domain):
    return _route_pools(policy, [slot["route"] for slot in _cell(policy, tier, domain)])


def _route_pools(policy, names):
    """Main pools, their direct vetoes and extra pools, including unmetered ones."""
    settings = policy["settings"]["pools"]
    routes = [policy["routes"][name] for name in names]
    names = {route["pool"] for route in routes}
    names |= {settings[name]["vetoed_by"] for name in names} - {None}
    names.update(name for route in routes for name in route["extra_pools"])
    return names


def _metered(policy, names):
    return sorted(name for name in names if not policy["settings"]["pools"][name]["unmetered"])


def _metered_pools(policy, tier, domain):
    return _metered(policy, _cell_pools(policy, tier, domain))


def _required(policy, names):
    """The windows that a reading of each pool must have."""
    return {name: policy["settings"]["pools"][name]["required_windows"] for name in names}


def _leader_windows(policy, current):
    """The metered pools of all leaders and of the current leader, with their necessary windows.

    The current leader can be a different route, or one that a choice avoids. A window with a leader
    limit is also necessary.
    """
    items = leaders(policy)
    names = [item["route"] for item in items] + ([] if current is None else [current])
    result = _required(policy, _metered(policy, _route_pools(policy, names)))
    avoided = leader_limits(policy, current)
    if avoided and avoided not in items:
        items = [*items, avoided]
    for item in items:
        route = policy["routes"][item["route"]]
        limits = [*item["start_below"], *item["warn_from"], *item["stop_from"]]
        for pool in (route["pool"], *route["extra_pools"]):
            if pool in result:
                result[pool] = list(dict.fromkeys([*result[pool], *limits]))
    return result


def _failover_pools(policy, tier, domain, failed):
    """The metered pools of the cell and of the stopped route."""
    names = [slot["route"] for slot in _cell(policy, tier, domain)]
    return _metered(policy, _route_pools(policy, [*names, failed]))


def _usage(policy, required):
    """Read the pools in required, a dictionary from a pool to its necessary windows."""
    try:
        return read_sources(policy["settings"]["pools"], required, commands=usage_commands(policy, required),
                            orca=read_usage, max_age=_MAX_AGE)
    except UsageError as error:
        raise InputError(str(error)) from None
    except Exception:
        raise InputError("Check that Orca can read quota and retry.") from None


def route(policy, tier, domain, authors, *, reserve=False):
    if any(name not in policy["routes"] for name in authors):
        raise InputError("Use route IDs from the current policy in author.")

    def read():
        return _usage(policy, _required(policy, _metered_pools(policy, tier, domain)))

    result = reservations.route(policy, tier, domain, read, reserve=reserve, max_age=_MAX_AGE, authors=authors)
    return add_choices(result, cell_choices(policy, tier, domain))


def leader(policy, current, exclude):
    if any(name not in policy["routes"] for name in ([] if current is None else [current]) + exclude):
        raise InputError("Use route IDs from the current policy in current and exclude.")
    usage = _usage(policy, _leader_windows(policy, current))
    result = select_leader(policy, current, usage["readings"], time.time(), exclude=exclude,
                           max_age=_MAX_AGE, withheld=usage.get("withheld", ()))
    return add_choices({**result, "usage_problems": usage["problems"]}, leader_choices(policy, current))


def failover(policy, tier, domain, failed, limit_reached, authors):
    if any(name not in policy["routes"] for name in [failed, *authors]):
        raise InputError("Use route IDs from the current policy in failed and author.")
    usage = _usage(policy, _required(policy, _failover_pools(policy, tier, domain, failed)))
    result = select_failover(policy, tier, domain, failed, usage["readings"], time.time(),
                             limit_reached=limit_reached, authors=authors, max_age=_MAX_AGE,
                             withheld=usage.get("withheld", ()))
    return add_choices({**result, "usage_problems": usage["problems"]},
                       cell_choices(policy, tier, domain, failed))


def _pool(settings, name, usage, now):
    grade = _grade(name, usage["readings"], settings, now, _MAX_AGE)
    withheld = grade["blind"] and name in usage.get("withheld", ())
    windows = [{"window": key, "used_pct": window["used_pct"], "resets_at": _utc(window["reset_ts"])}
               for key, window in grade["windows"].items()]
    return {
        "pool": name, "plan": usage.get("plans", {}).get(name),
        "source": usage["sources"].get(name),
        "grade": grade["grade"], "expiring": grade["expiring"],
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
    result = select_route(policy, tier, target, usage["readings"], now, max_age=_MAX_AGE,
                          withheld=usage.get("withheld", ()))
    del result["schema"]
    result["domain"] = domain
    return result


def _rules(policy):
    settings = policy["settings"]
    return {
        "amber": settings["thresholds"]["amber"], "red": settings["thresholds"]["red"],
        "daily_pct": round(_DAILY_BUDGET, 1),
        "expiring_hours": settings["expiring"]["active_hours"],
        "expiring_max_pct": settings["expiring"]["max_pct"],
        "quiet_hours": settings["quiet_hours"], "timezone": settings["timezone"],
        "mode": getattr(policy, "mode", None),
    }


def status(policy):
    cells = [(tier, domain) for tier, domains in policy["cells"].items() for domain in domains]
    names = {name for tier, domain in cells for name in _cell_pools(policy, tier, domain)}
    usage = _usage(policy, _required(policy, _metered(policy, names)))
    now = time.time()
    result = {
        "schema": 1, "time": _utc(now), "rules": _rules(policy),
        "pools": [_pool(policy["settings"], name, usage, now) for name in sorted(names)],
        "cells": [_status_cell(policy, tier, domain, usage, now) for tier, domain in cells],
        "usage_problems": usage["problems"],
    }
    return add_choices(result, matches(policy, [(tier, domain) for tier in policy["cells"]
                                                for domain in ("*", *DOMAINS)], names))


def choice_lines(result):
    """One short line, and one line for each note. Nothing without a choices file."""
    if "choices" not in result:
        return
    choices = result["choices"]
    unused = f"; unused {', '.join(choices['unused'])}" if choices["unused"] else ""
    yield f"choices: applied {', '.join(choices['applied']) or 'none'}{unused}"
    for note in choices["notes"]:
        yield f"note: {note['id']}: {note['text']}"


def usage_problem_lines(problems):
    for problem in problems:
        name = problem.get("pool") or problem["source"]
        yield f"usage problem: {name}: {problem['reason']}"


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
    yield from usage_problem_lines(result["usage_problems"])
    yield from choice_lines(result)
