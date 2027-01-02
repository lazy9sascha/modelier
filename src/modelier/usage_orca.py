"""Normalize the stored quota readings of Orca without copying private data."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from functools import partial

from modelier.grade import _MAX_MINUTES, _MAX_RESET, _number, _positive


_WINDOWS = ("session", "weekly", "monthly")
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_NAME = re.compile(r"(?! *\Z)[A-Za-z0-9 _-]{1,64}")
_PLAN = re.compile(r"(?! )[A-Za-z0-9 +_-]{1,24}(?<! )")
_TIMEOUT = 20
_RETRY_DELAY = 5


def _permitted(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _pool_id(text):
    return text.replace("-", "_")


def _optional(value, limit, scale=1):
    """Return a positive number or None, and whether the value is valid."""
    if value is None:
        return None, True
    number = _positive(value)
    number = number and number / scale
    if not number or number > limit:
        return None, False
    return number, True


def _reading(pool, name, window, observed):
    """Return one normalized reading and whether all of its values are valid."""
    fields = window if isinstance(window, dict) else {}
    used = _number(fields.get("usedPercent"))
    minutes, minutes_ok = _optional(fields.get("windowMinutes"), _MAX_MINUTES)
    reset, reset_ok = _optional(fields.get("resetsAt"), _MAX_RESET, 1000)
    valid = used is not None and minutes_ok and reset_ok and observed is not None
    if name == "session" and minutes and minutes < 1440 and minutes % 60 == 0:
        name = f"{minutes / 60:.0f}h"
    return {
        "pool": pool, "window": name, "used_pct": used if valid else None,
        "window_minutes": minutes, "reset_ts": reset, "observed_ts": observed,
    }, valid


def _bucket_target(pool, bucket):
    """Return the pool and window of a bucket, or None if they are not known."""
    if not isinstance(bucket, dict):
        return None
    bucket_id = bucket.get("id")
    if _permitted(_ID, bucket_id):
        group, _, window = bucket_id.rpartition("-")
        if group and window:
            return f"{pool}_{_pool_id(group)}", window
    name = bucket.get("name")
    return (pool, name.lower()) if _permitted(_NAME, name) else None


def _bad_bucket_pools(entries):
    """Return the pools that a bucket without a known pool can belong to."""
    targets = {}  # All values of a provider count together.
    readable = set()
    for pool, entry in entries:
        buckets = entry.get("buckets")
        if isinstance(buckets, list) and buckets:
            targets.setdefault(pool, []).extend(_bucket_target(pool, b) for b in buckets)
            if entry.get("status") == "ok":
                readable.add(pool)

    bad = set()
    for pool in readable:
        names = {target and target[0] for target in targets[pool]}
        if None in names or (pool in names and len(names) > 1):
            bad |= names - {None} | {pool}
    return bad


def parse_usage(data) -> dict:
    """Convert the decoded output of `orca account list --json`."""
    usage = _parse_usage(data, None)
    result = {key: usage[key] for key in ("readings", "withheld", "problems")}
    return _with_plans(result, [usage], None)


def _parse_usage(data, requested):
    result = data.get("result") if isinstance(data, dict) else None
    limits = result.get("rateLimits") if isinstance(result, dict) else None
    if not isinstance(limits, dict):
        raise ValueError("Orca output has no rateLimits object") from None

    entries = []
    providers = set()
    for entry in limits.values():
        if not isinstance(entry, dict):
            continue
        name = entry.get("provider")
        pool = _pool_id(name) if _permitted(_ID, name) else None
        if any(entry.get(key) is not None for key in (*_WINDOWS, "buckets")):
            providers.add(pool)  # None means the usage could belong to any provider.
        if pool is not None:
            entries.append((pool, entry))

    readings = []
    defective = _bad_bucket_pools(entries)
    blocked = set(defective)
    problems = {(pool, "bad_value") for pool in blocked}
    faults = set()  # Problems of a value that no reading shows.
    plans = {}
    families = {}  # The pool of each provider and the pools of its buckets.
    known = set()
    for pool, entry in entries:
        plan = entry.get("planType")
        if _permitted(_PLAN, plan):
            plans.setdefault(pool, set()).add(plan)
        known.add(pool)
        family = families.setdefault(pool, {pool})
        buckets = entry.get("buckets")
        targets = []
        if isinstance(buckets, list):
            targets = [(_bucket_target(pool, bucket), bucket) for bucket in buckets]
            family.update(target[0] for target, _ in targets if target)
            known.update(family)

        status = entry.get("status")
        if status != "ok":
            problems.add((pool, "missing" if status == "fetching" else "unavailable"))
            blocked.add(pool)
            continue

        if targets:
            windows = [(*target, bucket) for target, bucket in targets if target]
        else:
            if buckets is not None and not isinstance(buckets, list):
                faults.add((pool, "bad_value"))
            windows = [(pool, name, entry[name]) for name in _WINDOWS
                       if entry.get(name) is not None]
            if not windows:
                faults.add((pool, "missing"))

        updated = _positive(entry.get("updatedAt"))
        observed = updated and updated / 1000 or None
        for target, name, window in windows:
            reading, valid = _reading(target, name, window, observed)
            readings.append(reading)
            if not valid:
                problems.add((target, "bad_value"))

    readings = [r for r in readings if r["pool"] not in blocked]
    missing = (known if requested is None else set(requested)) - {r["pool"] for r in readings}
    if None not in providers:
        prefixes = tuple(provider + "_" for provider in providers)
        missing = {pool for pool in missing if pool in providers or pool.startswith(prefixes)}
    return {
        "readings": readings,
        "withheld": sorted(missing),
        "problems": [{"pool": pool, "reason": reason}
                     for pool, reason in sorted(problems | faults)],
        "plans": plans,
        "defective": defective, "faults": faults, "families": families,
    }


def _run(arguments, **options):
    # The error stream can contain private data, so nothing reads it.
    return subprocess.run(arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=_TIMEOUT, check=True, **options).stdout


def _fetch(run, pools):
    """Return the parsed output, or None if the command or its output fails."""
    default = "orca-ide" if sys.platform.startswith("linux") else "orca"
    command = os.environ.get("ORCA_CLI_COMMAND") or default
    try:
        return _parse_usage(json.loads(run([command, "account", "list", "--json"])), pools)
    except Exception:  # A decoder error holds the raw output; it must not leave here.
        return None


def _window_problems(rows, max_age, now):
    """Return the problems of the windows that have no good reading."""
    windows = {}
    for row in rows:
        observed = row["observed_ts"]
        future = observed is not None and observed > now
        old = (max_age is not None and observed is not None
               and round(now - observed, 3) > max_age)
        bad = row["used_pct"] is None or future
        windows.setdefault(row["window"], []).append((bad, old))
    found = set()
    for states in windows.values():
        if (False, False) not in states:  # One good reading is enough for its window.
            found.update("bad_value" for bad, _ in states if bad)
            found.update("too_old" for _, old in states if old)
    return found


def _with_plans(result, outputs, pools):
    """Keep display metadata separate from readings, including across retries."""
    # A provider can give its plan in one attempt and its buckets in another.
    families = {}
    for output in outputs:
        for provider, family in output["families"].items():
            families.setdefault(provider, set()).update(family)
    values = {}
    for output in outputs:
        for provider, plans in output["plans"].items():
            family = families[provider]
            for pool in family if pools is None else family & pools:
                values.setdefault(pool, set()).update(plans)
    if values:
        result["plans"] = {pool: next(iter(names)) if len(names) == 1 else None
                           for pool, names in values.items()}
    return result


def _combine(outputs, pools, required, max_age, now):
    """Put the readings of all outputs together and find the problems that stay."""
    last = outputs[-1]
    # A bucket without a known pool in the last output can hide use in an earlier reading.
    blocked = set(last["defective"])
    for output in outputs:
        for provider in last["defective"]:
            blocked |= output["families"].get(provider, set())

    readings = []
    for output in outputs:
        readings += [r for r in output["readings"]
                     if r["pool"] in pools and r["pool"] not in blocked and r not in readings]

    unavailable = tuple(p["pool"] + "_" for p in last["problems"] if p["reason"] == "unavailable")
    problems = []
    for pool in pools:
        rows = [r for r in readings if r["pool"] == pool]
        if rows:
            found = _window_problems(rows, max_age, now)
            sources = [o for o in outputs if any(r["pool"] == pool for r in o["readings"])]
            found.update(reason for reason in ("bad_value", "missing")
                         if all((pool, reason) in o["faults"] for o in sources))
            known = {r["window"] for r in rows if r["used_pct"] is not None}
            if any(name not in known for name in required.get(pool, ())):
                found.add("missing")
        else:
            found = {p["reason"] for p in last["problems"] if p["pool"] == pool}
            if pool in blocked:
                found.add("bad_value")
            if not found:
                found = {"unavailable" if pool.startswith(unavailable) else "missing"}
        order = ("bad_value", "too_old", "missing", "unavailable")
        problems += [{"pool": pool, "reason": reason} for reason in order if reason in found]
    return _with_plans({"readings": readings, "problems": problems}, outputs, set(pools))


def read_usage(pools, *, max_age=1800, required_windows=None, run=None, clock=time.time,
               wait=time.sleep, env=None) -> dict:
    """Read the requested pools from Orca, with one more attempt for a bad result."""
    if (not isinstance(pools, (list, tuple, set))
            or not all(isinstance(pool, str) for pool in pools)):
        raise ValueError("pools must be a list, a tuple or a set of strings")
    if max_age is not None and (isinstance(max_age, bool) or not isinstance(max_age, (int, float))
                                or not 0 <= max_age < float("inf")):
        raise ValueError("max_age must be None or a finite number of 0 or more")
    required = {} if required_windows is None else required_windows
    if (not isinstance(required, dict)
            or not all(isinstance(windows, (list, tuple, set))
                       and all(isinstance(name, str) for name in windows)
                       for windows in required.values())):
        raise ValueError("required_windows must be None or a dict of window name lists")
    names = sorted(set(pools))
    if run is None:
        run = _run if env is None else partial(_run, env=env)

    seen = set()
    outputs = []
    result = None
    for attempt in range(2):
        if attempt:
            wait(_RETRY_DELAY)
        latest = _fetch(run, names)
        if latest is not None:
            outputs.append(latest)
            seen.update(latest["withheld"])
        if outputs:
            result = _combine(outputs, names, required, max_age, clock())
            seen.update(r["pool"] for r in result["readings"])
            if all(p["reason"] == "unavailable" for p in result["problems"]):
                break
    if result is None:
        return {"readings": [], "withheld": [],
                "problems": [{"pool": pool, "reason": "command_failed"} for pool in names]}
    result["withheld"] = sorted(seen - {r["pool"] for r in result["readings"]})
    return result
