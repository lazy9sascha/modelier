"""Local quota reservations shared by the command line and MCP route."""

import contextlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import time

from .choice_commands import EditError, _locked, _replace
from .grade import grade_pool
from .policy import (MAX_RESERVATION_SECONDS, TIERS, PolicyError, _items, _mapping, _number, _object,
                     _percentages, _read_json, _text, _unique, _window_name)
from .route import _MAX_NOW, _MIN_NOW, _check_clock, _grade, select_route


_ID = re.compile(r"[0-9a-f]{24}")
_BAD_FILE = "Cannot read reservations. Check the reservations.json state file."
_FIELDS = ("id", "tier", "created_ts", "expires_ts", "pools")


class ReservationError(Exception):
    """A fixed error that never includes state or reading data."""


def _path():
    root = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not root.is_absolute():
        root = Path.home() / ".local" / "state"
    return root / "modelier" / "reservations.json"


def _validate(items):
    seen = set()
    for item, field in _items(items, "reservations", empty=True):
        _object(item, field, _FIELDS, ("unobserved",))
        ident = _text(item["id"], field)
        if not _ID.fullmatch(ident) or ident in seen or item["tier"] not in TIERS:
            raise ReservationError(_BAD_FILE)
        seen.add(ident)
        start = _number(item["created_ts"], field, _MIN_NOW, _MAX_NOW)
        _number(item["expires_ts"], field, start + 1, start + MAX_RESERVATION_SECONDS)
        if not _mapping(item["pools"], field):
            raise ReservationError(_BAD_FILE)
        for pool, windows in item["pools"].items():
            _text(pool, field)
            if not all(_percentages(windows, field).values()):
                raise ReservationError(_BAD_FILE)
        for pool, names in _mapping(item.get("unobserved", {}), field).items():
            if not set(_unique(names, field, _window_name)) <= item["pools"].get(pool, {}).keys():
                raise ReservationError(_BAD_FILE)


def _read(path, now):
    try:
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return []
        if not stat.S_ISREG(mode):
            raise ReservationError(_BAD_FILE)
        items = _read_json(path, "reservations")
        _validate(items)
    except (OSError, PolicyError):
        raise ReservationError(_BAD_FILE) from None
    return [item for item in items if now < item["expires_ts"]]


@contextlib.contextmanager
def _write_lock(path):
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.is_symlink() or path.with_name(path.name + ".lock").is_symlink():
            raise ReservationError(_BAD_FILE)
        with _locked(path, others={}):
            yield
    except (OSError, EditError):
        raise ReservationError("Cannot lock or write reservations. Check the state folder.") from None


def _save(path, items):
    _replace(path, (json.dumps(items, allow_nan=False) + "\n").encode("utf-8"), 0o600)


def _included(policy, readings, now, max_age):
    """Find explicit final-use reports on fresh, joined window bases only."""
    reports = {}
    settings = policy["settings"]
    grades = {}
    for row in readings:
        ids = row.get("included_reservations")
        pool, name = row.get("pool"), row["window"]
        if (not isinstance(ids, list) or not ids or not isinstance(pool, str)
                or pool not in settings["pools"]
                or not all(isinstance(i, str) and _ID.fullmatch(i) for i in ids)):
            continue
        if pool not in grades:
            grades[pool] = _grade(pool, readings, settings, now, max_age)
        grade = grades[pool]
        window = grade["windows"].get(name)
        if (not window or window["used_pct"] is None or grade["grade"] == "UNKNOWN"
                or not grade.get("full", True)):
            continue
        # An invalid or superseded row cannot certify another row's usage.
        single = grade_pool(pool, [row], settings, now)["windows"].get(name)
        if single and all(single[k] == window[k] for k in ("observed_ts", "reset_ts", "used_pct")):
            for ident in ids:
                reports[ident, pool, name] = window["observed_ts"]
    return reports


def _settled(item, reports):
    if item.get("unobserved"):
        # A window without an initial reading lasts until release or expiry.
        return False
    keys = [(item["id"], pool, name) for pool, windows in item["pools"].items() for name in windows]
    return bool(keys) and all(reports.get(key, 0) > item["created_ts"] for key in keys)


def totals(items):
    """Sum open percentage points per pool and window, independent of file order."""
    groups = {}
    for item in items:
        for pool, windows in item["pools"].items():
            for name, amount in windows.items():
                groups.setdefault(pool, {}).setdefault(name, []).append(amount)
    return {pool: {name: math.fsum(values) for name, values in windows.items()}
            for pool, windows in groups.items()}


def _new(policy, tier, primary, readings, now):
    config = policy["settings"]["reservations"]
    amounts = config["tiers"][tier]
    route = policy["routes"][primary["route"]]
    pools, unobserved = {}, {}
    for pool in (route["pool"], *route["extra_pools"]):
        windows = grade_pool(pool, readings, policy["settings"], now)["windows"]
        known = {name for name, window in windows.items() if window["used_pct"] is not None}
        if not known:  # unmetered, balance only or blind
            pools[pool] = {}
            continue
        for name in sorted(known):
            if name not in amounts:
                raise ReservationError(f"To reserve quota, give settings.reservations.tiers.{tier} "
                                       f"a percentage for pool {pool}, window {name}.")
        pools[pool] = dict(amounts)
        missing = [name for name in amounts if name not in known]
        if missing:
            unobserved[pool] = missing
    item = {"id": secrets.token_hex(12), "tier": tier, "created_ts": now,
            "expires_ts": now + config["ttl_seconds"], "pools": pools}
    if unobserved:
        item["unobserved"] = unobserved
    return item


def route(policy, tier, domain, read_usage, now=None, *, reserve=False, **options):
    """Check the request before starting usage programs. Never run them under the lock."""
    config = policy["settings"].get("reservations")
    if reserve and now is not None:
        raise ReservationError("--reserve cannot be used with --now.")
    if reserve and (not config or tier not in config["tiers"]):
        raise ReservationError("To reserve quota, set settings.reservations.ttl_seconds "
                               f"and settings.reservations.tiers.{tier} in the policy.")
    if now is not None:
        _check_clock(now, options.get("max_age"))
    usage = read_usage()
    readings = usage["readings"]
    options["withheld"] = usage.get("withheld", ())
    if config:
        result = _select(policy, tier, domain, readings, now, reserve, options)
    else:
        result = select_route(policy, tier, domain, readings, time.time() if now is None else now, **options)
    result["usage_problems"] = usage["problems"]
    return result


def _select(policy, tier, domain, readings, now, reserve, options):
    path = _path()
    with _write_lock(path) if reserve else contextlib.nullcontext():
        if now is None:
            now = time.time()
        try:
            items = _read(path, now)
        except ReservationError:
            if reserve:
                raise
            result = select_route(policy, tier, domain, readings, now, **options)
            result["warnings"].append(_BAD_FILE + " Using readings alone.")
            return result

        if items:
            reports = _included(policy, readings, now, options.get("max_age"))
            items = [item for item in items if not _settled(item, reports)]
        result = select_route(policy, tier, domain, readings, now, reserved=totals(items), **options)
        if reserve and result["primary"]:
            item = _new(policy, tier, result["primary"], readings, now)
            _save(path, [*items, item])
            result["reservation_id"] = item["id"]
            for pool, names in item.get("unobserved", {}).items():
                for name in names:
                    result["warnings"].append(f"Pool {pool}, window {name} has no reading. "
                                              "The reservation is saved but cannot count yet.")
        return result


def show():
    return {"schema": 1, "reservations": _read(_path(), time.time())}


def release(ident):
    if not _ID.fullmatch(ident):
        raise ReservationError("ID: use the reservation ID from route.")
    path = _path()
    with _write_lock(path):
        items = _read(path, time.time())
        kept = [item for item in items if item["id"] != ident]
        released = len(kept) != len(items)
        if released:
            _save(path, kept)
    return {"schema": 1, "reservation_id": ident, "released": released}


def lines(result):
    if "released" in result:
        label = "released" if result["released"] else "already closed"
        yield f"{result['reservation_id']}: {label}"
        return
    if not result["reservations"]:
        yield "no open reservations"
    for item in result["reservations"]:
        for pool, windows in item["pools"].items():
            details = ", ".join(f"{name} +{pct:g}%" for name, pct in windows.items())
            yield (f"{item['id']}: {item['tier']}, {pool}, {details or 'no percentage'}, "
                   f"expires at {item['expires_ts']:f}")
