"""Normalize the stored quota readings of Orca without copying private data."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

from modelier.grade import _MAX_MINUTES, _MAX_RESET, _number, _positive


_WINDOWS = ("session", "weekly", "monthly")
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_NAME = re.compile(r"(?! *\Z)[A-Za-z0-9 _-]{1,64}")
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
    return _parse_usage(data, None)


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
    blocked = _bad_bucket_pools(entries)
    problems = {(pool, "bad_value") for pool in blocked}
    known = set()
    for pool, entry in entries:
        known.add(pool)
        buckets = entry.get("buckets")
        targets = []
        if isinstance(buckets, list):
            targets = [(_bucket_target(pool, bucket), bucket) for bucket in buckets]
            known.update(target[0] for target, _ in targets if target)

        status = entry.get("status")
        if status != "ok":
            problems.add((pool, "missing" if status == "fetching" else "unavailable"))
            blocked.add(pool)
            continue

        if targets:
            windows = [(*target, bucket) for target, bucket in targets if target]
        else:
            if buckets is not None and not isinstance(buckets, list):
                problems.add((pool, "bad_value"))
            windows = [(pool, name, entry[name]) for name in _WINDOWS
                       if entry.get(name) is not None]
            if not windows:
                problems.add((pool, "missing"))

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
        "problems": [{"pool": pool, "reason": reason} for pool, reason in sorted(problems)],
    }


def _run(arguments):
    # The error stream can contain private data, so nothing reads it.
    return subprocess.run(arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=_TIMEOUT, check=True).stdout


def _fetch(run, pools):
    """Return the parsed output, or None if the command or its output fails."""
    default = "orca-ide" if sys.platform.startswith("linux") else "orca"
    command = os.environ.get("ORCA_CLI_COMMAND") or default
    try:
        return _parse_usage(json.loads(run([command, "account", "list", "--json"])), pools)
    except Exception:  # A decoder error holds the raw output; it must not leave here.
        return None


def _select(usage, pools, required, max_age, now):
    """Keep the requested pools and add the problems that need them, their windows or the clock."""
    readings = [r for r in usage["readings"] if r["pool"] in pools]
    reasons = {pool: [] for pool in pools}
    unavailable = []
    for problem in usage["problems"]:
        if problem["reason"] == "unavailable":
            unavailable.append(problem["pool"] + "_")
        if problem["pool"] in reasons:
            reasons[problem["pool"]].append(problem["reason"])

    for reading in readings:
        found = reasons[reading["pool"]]
        observed = reading["observed_ts"]
        if observed is None:
            continue
        if observed > now and "bad_value" not in found:
            found.append("bad_value")
        if max_age is not None and round(now - observed, 3) > max_age and "too_old" not in found:
            found.append("too_old")

    present = {r["pool"] for r in readings}
    windows = {(r["pool"], r["window"]) for r in readings}
    for pool, found in reasons.items():
        if pool not in present:
            if not found:
                found.append("unavailable" if pool.startswith(tuple(unavailable)) else "missing")
        elif "missing" not in found and any((pool, name) not in windows
                                            for name in required.get(pool, ())):
            found.append("missing")
    return {
        "readings": readings,
        "problems": [{"pool": pool, "reason": reason}
                     for pool, found in reasons.items() for reason in found],
    }


def _known(result):
    """Return the pools that have a reading with a used percentage."""
    return {r["pool"] for r in result["readings"] if r["used_pct"] is not None}


def _merge(first, second):
    """Take each pool from the second result, unless that makes the pool worse."""
    before, after = ({item["pool"] for item in result["problems"]} for result in (first, second))
    kept = (after - before) | (after & before & (_known(first) - _known(second)))
    merged = {key: [item for item in second[key] if item["pool"] not in kept]
                   + [item for item in first[key] if item["pool"] in kept]
              for key in ("readings", "problems")}
    merged["problems"].sort(key=lambda item: item["pool"])  # The reasons of a pool keep their order.
    return merged


def read_usage(pools, *, max_age=1800, required_windows=None, run=None, clock=time.time,
               wait=time.sleep) -> dict:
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
    run = _run if run is None else run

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
            now = clock()
            selected = [_select(usage, names, required, max_age, now) for usage in outputs]
            result = selected[0] if len(selected) == 1 else _merge(*selected)
            seen.update(r["pool"] for r in result["readings"])
            if all(p["reason"] == "unavailable" for p in result["problems"]):
                break
    if result is None:
        return {"readings": [], "withheld": [],
                "problems": [{"pool": pool, "reason": "command_failed"} for pool in names]}
    result["withheld"] = sorted(seen - {r["pool"] for r in result["readings"]})
    return result
