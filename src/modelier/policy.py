"""Load and check a policy file. docs/POLICY.md explains each field."""

from __future__ import annotations

import datetime
import functools
import json
import math
import os
import re
import zoneinfo


TIERS = ("trivial", "fast", "standard", "frontier")
DOMAINS = (
    "coding", "agentic", "reasoning", "planning", "review", "writing",
    "knowledge", "korean", "visual", "classification", "general",
)
GRADES = ("GREEN", "AMBER", "RED", "UNKNOWN")
MAX_RESERVATION_SECONDS = 365 * 86400

# Each number has a default, a minimum and a maximum.
_THRESHOLDS = {"amber": (60, 0, 100), "red": (85, 0, 100), "pace_floor": (0.75, 0, 1)}
_EXPIRING = {"active_hours": (16, 0, 168), "max_pct": (98, 0, 100)}
_SESSION_PENALTY = {
    "each": (5, 0, 1000), "max": (40, 0, 1000),
    "expiring_each": (2, 0, 1000), "expiring_max": (16, 0, 1000),
}
_MAX_RANK = 1000
_PLAIN_KEY = re.compile(r"[A-Za-z0-9_*-]{1,64}")
# Python versions read different ISO 8601 forms, so fromisoformat() does not check the text.
_UNTIL = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:Z|([+-])([01][0-9]|2[0-3]):([0-5][0-9]))")


class PolicyError(ValueError):
    """The policy is not valid. The message is the field path and the reason."""


class _DuplicateKey:
    """Stands in for a JSON object that repeats a key, until the check knows its path."""

    def __init__(self, key):
        self.key = key


def load_policy(path) -> dict:
    """Read a JSON policy file. path is a string or a path object. Return the result of parse_policy."""
    return parse_policy(_read_json(path, "policy"))


def _read_json(path, kind: str):
    """Return the data of a JSON file. kind is the first word of each error."""
    try:
        name = os.fspath(path)
    except TypeError:
        name = None
    if not isinstance(name, str):  # an integer would open and close a file descriptor
        raise PolicyError(f"{kind}: the path must be a string or a path object")
    try:
        with open(name, "rb") as file:
            content = file.read()
    except OSError as error:
        raise PolicyError(f"{kind}: cannot read the file: {error.strerror}") from None
    except ValueError:
        raise PolicyError(f"{kind}: cannot read the file: the path is not valid") from None
    try:
        return json.loads(content.decode("utf-8"), object_pairs_hook=_pairs, parse_int=_parse_int)
    except UnicodeDecodeError:
        raise PolicyError(f"{kind}: is not valid UTF-8") from None
    except json.JSONDecodeError as error:
        raise PolicyError(
            f"{kind}: is not valid JSON: {error.msg} at line {error.lineno} column {error.colno}"
        ) from None
    except RecursionError:
        raise PolicyError(f"{kind}: has too many levels of lists or objects") from None


def parse_policy(data) -> dict:
    """Return a new, complete policy with all defaults. Raise PolicyError if data is not valid."""
    data = _object(data, "", ("schema", "routes", "cells"), ("settings", "adjust", "order", "prefer", "leaders"))
    if type(data["schema"]) is not int or data["schema"] != 1:
        raise PolicyError("schema: must be 1")
    settings = _settings(data.get("settings", {}))
    routes = _routes(data["routes"], settings["pools"])
    return {
        "settings": settings,
        "routes": routes,
        "cells": _cells(data["cells"], routes),
        "adjust": [_adjust(item, path, routes)
                   for item, path in _items(data.get("adjust", []), "adjust", empty=True)],
        "prefer": _prefer(data.get("prefer", []), routes),
        "order": [_order(item, path, routes)
                  for item, path in _items(data.get("order", []), "order", empty=True)],
        "leaders": _leaders(data["leaders"], routes) if "leaders" in data else [],
    }


# Sections


def _settings(value) -> dict:
    data = _object(value, "settings", (),
                   ("timezone", "quiet_hours", "thresholds", "expiring", "pools", "reservations"))
    thresholds = _numbers(data.get("thresholds", {}), "settings.thresholds", _THRESHOLDS)
    if thresholds["amber"] >= thresholds["red"]:
        raise PolicyError("settings.thresholds.amber: must be lower than settings.thresholds.red")
    expiring = _numbers(data.get("expiring", {}), "settings.expiring", _EXPIRING)
    settings = {
        "timezone": _timezone(data.get("timezone", "UTC"), "settings.timezone"),
        "quiet_hours": _quiet_hours(data.get("quiet_hours"), "settings.quiet_hours"),
        "thresholds": thresholds,
        "expiring": expiring,
        "pools": _pools(data.get("pools", {}), expiring["max_pct"]),
    }
    if "reservations" in data:
        settings["reservations"] = _reservations(data["reservations"])
    return settings


def _reservations(value):
    path = "settings.reservations"
    data = _object(value, path, ("ttl_seconds", "tiers"))
    ttl = _integer(data["ttl_seconds"], f"{path}.ttl_seconds", 1, MAX_RESERVATION_SECONDS)
    tiers = {}
    for tier, windows, field in _named(data["tiers"], f"{path}.tiers"):
        _choice(tier, field, TIERS, "tier")
        tiers[tier] = _percentages(windows, field)
        if not tiers[tier] or not all(tiers[tier].values()):
            raise PolicyError(f"{field}: give one or more percentages above zero")
    if not tiers:
        raise PolicyError(f"{path}.tiers: must not be empty")
    return {"ttl_seconds": ttl, "tiers": tiers}


def _quiet_hours(value, path: str):
    if value is None:
        return None
    hours = _hour_pair(value, path)
    if hours[0] % 24 == hours[1] % 24:
        raise PolicyError(f"{path}: the start and the end must be different hours of the day")
    return hours


def _window_name(value, path):
    if not re.fullmatch(r"[A-Za-z0-9 _-]{1,64}", _text(value, path)):
        raise PolicyError(f"{path}: must be a valid window name")
    return value


def _limits(value, path):
    result = {}
    for name, limit in _mapping(value, path).items():
        field = _join(path, name)
        _window_name(name, field)
        result[name] = _number(limit, field, 1e-6, 10**15)
    return result


def _reader(value, path):
    # Never echo a field or its value from a credential configuration.
    if not isinstance(value, dict) or value.keys() != {"provider", "key_env"}:
        raise PolicyError(f"{path}: must have only provider and key_env")
    provider = _choice(value["provider"], f"{path}.provider", ("openrouter", "deepseek"), "provider")
    name = value["key_env"]
    if (not isinstance(name, str) or len(name) > 64
            or not re.fullmatch(provider.upper() + r"_[A-Z0-9_]*[A-Z0-9]", name)):
        raise PolicyError(f"{path}.key_env: must name an environment variable for this provider")
    return {"provider": provider, "key_env": name}


def _balance(value, path, reader):
    fields = ("warning", "minimum", "currency") if reader else ("warning", "minimum")
    amounts = _object(value, path, fields)
    warning = _number(amounts["warning"], f"{path}.warning", 1e-6, 10**15)
    minimum = _number(amounts["minimum"], f"{path}.minimum", 0, 10**15)
    if 0 < minimum < 1e-6:
        raise PolicyError(f"{path}.minimum: must be zero or at least 0.000001")
    if warning <= minimum:
        raise PolicyError(f"{path}.warning: must be higher than minimum")
    result = {"warning": warning, "minimum": minimum}
    if reader:
        currencies = ("USD",) if reader["provider"] == "openrouter" else ("USD", "CNY")
        result["currency"] = _choice(amounts["currency"], f"{path}.currency", currencies, "currency")
    return result


def _pools(value, max_pct) -> dict:
    result = {}
    for pool, item, path in _named(value, "settings.pools"):
        item = _object(item, path, (), ("unmetered", "blind", "never_expiring", "expiring_max_pct",
                                        "vetoed_by", "overflow", "session_penalty",
                                        "max_age", "required_windows", "limits", "balance", "reader"))
        age = item.get("max_age")
        result[pool] = {
            "limits": _limits(item.get("limits", {}), f"{path}.limits"),
            "max_age": None if age is None else _number(age, f"{path}.max_age", 0, math.inf),
            "required_windows": _unique(item.get("required_windows", []),
                                        f"{path}.required_windows", _window_name, empty=True),
            "blind": _flag(item.get("blind", False), f"{path}.blind"),
            "unmetered": _flag(item.get("unmetered", False), f"{path}.unmetered"),
            "never_expiring": _flag(item.get("never_expiring", False), f"{path}.never_expiring"),
            "expiring_max_pct": _number(item.get("expiring_max_pct", max_pct),
                                        f"{path}.expiring_max_pct", 0, 100),
            "vetoed_by": item.get("vetoed_by"),
            "overflow": _flag(item.get("overflow", False), f"{path}.overflow"),
            "session_penalty": _numbers(item.get("session_penalty", {}),
                                        f"{path}.session_penalty", _SESSION_PENALTY),
        }
        if result[pool]["blind"]:
            for key in ("overflow", "unmetered", "required_windows"):
                if result[pool][key]:
                    raise PolicyError(f"{path}.blind: cannot be true with {key}")
        if "reader" in item:
            result[pool]["reader"] = _reader(item["reader"], f"{path}.reader")
            if "balance" not in item:
                raise PolicyError(f"{path}.balance: is required with reader")
        if "balance" in item:
            for flag in ("overflow", "unmetered", "blind"):
                if result[pool][flag]:
                    raise PolicyError(f"{path}.{flag}: cannot be true with balance")
            result[pool]["balance"] = _balance(item["balance"], f"{path}.balance",
                                               result[pool].get("reader"))
    _check_vetoes(result)
    return result


def _check_vetoes(pools: dict) -> None:
    paths = {pool: f"{_join('settings.pools', pool)}.vetoed_by" for pool in pools}
    for pool, item in pools.items():
        if item["vetoed_by"] is None:
            continue
        if _choice(item["vetoed_by"], paths[pool], pools, "pool") == pool:
            raise PolicyError(f"{paths[pool]}: must name a different pool")
    for pool in pools:
        seen, other = set(), pools[pool]["vetoed_by"]
        while other is not None and other not in seen:
            if other == pool:
                raise PolicyError(f"{paths[pool]}: is part of a cycle of vetoes")
            seen.add(other)
            other = pools[other]["vetoed_by"]


def vendor_key(name: str) -> str:
    """Compare vendor names without changing their spelling in results."""
    return name.strip().casefold()


def _routes(value, pools: dict) -> dict:
    result, seen = {}, {}
    for route, item, path in _named(value, "routes"):
        fields = ("agent", "model", "vendor", "pool")
        raw = _object(item, path, fields, ("extra_pools",))
        item = {field: _text(raw[field], f"{path}.{field}") for field in fields}
        _choice(item["pool"], f"{path}.pool", pools, "pool")
        item["extra_pools"] = _unique(
            raw.get("extra_pools", []), f"{path}.extra_pools",
            lambda name, here: _choice(name, here, pools, "pool"), empty=True)
        if item["pool"] in item["extra_pools"]:
            raise PolicyError(f"{path}.extra_pools: must not contain the route's pool")
        pair = (item["agent"], item["model"])
        if pair in seen:
            raise PolicyError(f"{path}: has the same agent and model as {seen[pair]}")
        seen[pair] = path
        result[route] = item
    return result


def _cells(value, routes: dict) -> dict:
    result = {}
    for tier, domains, tier_path in _named(value, "cells"):
        _choice(tier, tier_path, TIERS, "tier")
        result[tier] = {}
        for domain, slots, path in _named(domains, tier_path):
            _choice(domain, path, ("*",) + DOMAINS, "domain")
            result[tier][domain] = _cell(slots, path, routes)
    return result


def _cell(value, path: str, routes: dict) -> list:
    result, seen = [], set()
    for item, here in _items(value, path):
        item = _object(item, here, ("route", "rank"), ("effort", "rank_when_expiring", "emergency"))
        route = _choice(item["route"], f"{here}.route", routes, "route")
        if route in seen:
            raise PolicyError(f"{here}.route: is a duplicate in this cell")
        seen.add(route)
        effort, expiring = item.get("effort"), item.get("rank_when_expiring")
        result.append({
            "route": route,
            "rank": _number(item["rank"], f"{here}.rank", 0, _MAX_RANK),
            "effort": None if effort is None else _text(effort, f"{here}.effort"),
            "rank_when_expiring": None if expiring is None else _number(
                expiring, f"{here}.rank_when_expiring", 0, _MAX_RANK),
            "emergency": _flag(item.get("emergency", False), f"{here}.emergency"),
        })
    return result


def _adjust(value, path: str, routes: dict) -> dict:
    item = _object(value, path, ("route", "add"), ("tiers", "domains", "until", "hours"))
    until, hours = item.get("until"), item.get("hours")
    return {
        "route": _choice(item["route"], f"{path}.route", routes, "route"),
        **_scope(item, path),
        "add": _number(item["add"], f"{path}.add", -_MAX_RANK, _MAX_RANK),
        "until": None if until is None else _time(until, f"{path}.until"),
        "hours": None if hours is None else _hours(hours, f"{path}.hours"),
    }


def _hours(value, path: str) -> dict:
    item = _object(value, path, ("timezone", "days", "ranges"))
    ranges = []
    for pair, here in _items(item["ranges"], f"{path}.ranges"):
        pair = _hour_pair(pair, here)
        if pair[0] >= pair[1]:
            raise PolicyError(f"{here}: the start must be before the end")
        ranges.append(pair)
    return {
        "timezone": _timezone(item["timezone"], f"{path}.timezone"),
        "days": _unique(item["days"], f"{path}.days", lambda day, here: _integer(day, here, 0, 6)),
        "ranges": ranges,
    }


def _order(value, path: str, routes: dict) -> dict:
    item = _object(value, path, ("route", "after", "before", "when_grade"), ("tiers", "domains"))

    def other_routes(field):
        return _unique(item[field], f"{path}.{field}",
                       lambda name, here: _choice(name, here, routes, "route"), empty=True)

    route = _choice(item["route"], f"{path}.route", routes, "route")
    after = other_routes("after")
    before = "*" if item["before"] == "*" else other_routes("before")
    if not after and not before:
        raise PolicyError(f"{path}: after and before must not both be empty")
    if route in after:
        raise PolicyError(f"{path}.after: must not contain the route of this item")
    if before != "*":
        if route in before:
            raise PolicyError(f"{path}.before: must not contain the route of this item")
        if set(after) & set(before):
            raise PolicyError(f"{path}.before: must not contain a route that is in after")
    return {
        "route": route,
        **_scope(item, path),
        "after": after,
        "before": before,
        "when_grade": _unique(item["when_grade"], f"{path}.when_grade",
                              lambda grade, here: _choice(grade, here, GRADES, "grade")),
    }


def _prefer(value, routes: dict) -> list:
    result = []
    covered = set()
    for raw, path in _items(value, "prefer", empty=True):
        item = _object(raw, path, ("groups",), ("tiers", "domains"))
        scope = _scope(item, path)
        cells = {(tier, domain) for tier in scope["tiers"] for domain in scope["domains"]}
        if covered & cells:
            raise PolicyError(f"{path}: overlaps an earlier prefer item")
        covered.update(cells)
        groups = []
        seen = set()
        for group, here in _items(item["groups"], f"{path}.groups"):
            names = []
            for name, field in _items(group, here):
                name = _choice(name, field, routes, "route")
                if name in seen:
                    raise PolicyError(f"{field}: is a duplicate")
                seen.add(name)
                names.append(name)
            groups.append(names)
        result.append({**scope, "groups": groups})
    return result


def _leaders(value, routes: dict) -> list:
    result, seen = [], set()
    for raw, path in _items(value, "leaders"):
        item = _object(raw, path, ("route",),
                       ("effort", "emergency", "start_below", "warn_from", "stop_from"))
        route = _choice(item["route"], f"{path}.route", routes, "route")
        if route in seen:
            raise PolicyError(f"{path}.route: is a duplicate")
        seen.add(route)
        effort = item.get("effort")
        result.append({
            "route": route,
            "effort": None if effort is None else _text(effort, f"{path}.effort"),
            "emergency": _flag(item.get("emergency", False), f"{path}.emergency"),
            **{field: _percentages(item.get(field, {}), f"{path}.{field}")
               for field in ("start_below", "warn_from", "stop_from")},
        })
    return result


def _percentages(value, path: str) -> dict:
    result = {}
    for name, limit in _mapping(value, path).items():
        field = _join(path, name)
        if _window_name(name, field) == "balance":  # the limit would never apply
            raise PolicyError(f"{field}: a balance has no percentage")
        result[name] = _number(limit, field, 0, 100)
    return result


def _scope(item: dict, path: str) -> dict:
    return {
        "tiers": _unique(item.get("tiers", list(TIERS)), f"{path}.tiers",
                         lambda tier, here: _choice(tier, here, TIERS, "tier")),
        "domains": _unique(item.get("domains", list(DOMAINS)), f"{path}.domains",
                           lambda domain, here: _choice(domain, here, DOMAINS, "domain")),
    }


# Values. A message never contains a value from the policy, only its path.


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            return _DuplicateKey(key)
        result[key] = value
    return result


def _parse_int(text: str) -> int:
    """Read a JSON integer. int() has a digit limit in new Python versions, and no path for its error."""
    if len(text) <= 100:
        return int(text)
    return -10 ** 100 if text[0] == "-" else 10 ** 100  # out of range for each field


def _join(path: str, key: str) -> str:
    """Return the path of a field, for messages only. Two long keys can have the same path."""
    if _PLAIN_KEY.fullmatch(key):
        return f"{path}.{key}" if path else key
    if len(key) > 64:
        key = f"{key[:40]}...{key[-20:]}"
    return f"{path}[{json.dumps(key)}]"


def _mapping(value, path: str) -> dict:
    if isinstance(value, _DuplicateKey):
        raise PolicyError(f"{_join(path, value.key)}: is a duplicate key")
    if not isinstance(value, dict):
        raise PolicyError(f"{path or 'policy'}: must be an object")
    if not all(isinstance(key, str) for key in value):
        raise PolicyError(f"{path or 'policy'}: each name must be a string")
    return value


def _object(value, path: str, required=(), optional=()) -> dict:
    for key in _mapping(value, path):
        if key not in required and key not in optional:
            raise PolicyError(f"{_join(path, key)}: is an unknown field")
    for key in required:
        if key not in value:
            raise PolicyError(f"{_join(path, key)}: is a required field")
    return value


def _named(value, path: str):
    for key, item in _mapping(value, path).items():
        here = _join(path, key)
        if not key.strip():
            raise PolicyError(f"{here}: the name must not be empty")
        yield key, item, here


def _items(value, path: str, *, empty=False):
    if not isinstance(value, list):
        raise PolicyError(f"{path}: must be a list")
    if not value and not empty:
        raise PolicyError(f"{path}: must not be empty")
    return [(item, f"{path}[{index}]") for index, item in enumerate(value)]


def _unique(value, path: str, check, *, empty=False) -> list:
    result = []
    for item, here in _items(value, path, empty=empty):
        item = check(item, here)
        if item in result:
            raise PolicyError(f"{here}: is a duplicate")
        result.append(item)
    return result


def _text(value, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PolicyError(f"{path}: must be a string that is not empty")
    return value


def _choice(value, path: str, allowed, kind: str) -> str:
    if _text(value, path) not in allowed:
        raise PolicyError(f"{path}: is an unknown {kind}")
    return value


def _flag(value, path: str) -> bool:
    if not isinstance(value, bool):
        raise PolicyError(f"{path}: must be true or false")
    return value


def _number(value, path: str, low, high):
    # type() and not isinstance(), because a boolean is an int.
    if type(value) not in (int, float) or (type(value) is float and not math.isfinite(value)):
        raise PolicyError(f"{path}: must be a finite number")
    if not low <= value <= high:
        if high == math.inf:
            raise PolicyError(f"{path}: must be {low} or more")
        raise PolicyError(f"{path}: must be from {low} to {high}")
    return value


def _integer(value, path: str, low: int, high: int) -> int:
    if type(value) is not int:
        raise PolicyError(f"{path}: must be an integer")
    return _number(value, path, low, high)


def _numbers(value, path: str, limits: dict) -> dict:
    data = _object(value, path, (), limits)
    return {name: _number(data.get(name, default), f"{path}.{name}", low, high)
            for name, (default, low, high) in limits.items()}


def _hour_pair(value, path: str) -> list:
    hours = [_integer(hour, here, 0, 24) for hour, here in _items(value, path)]
    if len(hours) != 2:
        raise PolicyError(f"{path}: must have a start hour and an end hour")
    return hours


@functools.lru_cache(maxsize=None)
def _zones() -> frozenset:
    return frozenset(zoneinfo.available_timezones() | {"UTC"})


def _timezone(value, path: str) -> str:
    # Not ZoneInfo(value): on some systems it ignores case or reads files that are not zones.
    return _choice(value, path, _zones(), "time zone")


def _time(value, path: str) -> str:
    match = _UNTIL.fullmatch(_text(value, path))
    if not match:
        raise PolicyError(f"{path}: must have the form YYYY-MM-DDTHH:MM:SS, then Z or an offset such as +09:00")
    *numbers, sign, hours, minutes = match.groups()
    offset = datetime.timedelta(hours=int(hours or 0), minutes=int(minutes or 0))
    try:
        time = datetime.datetime(*map(int, numbers),
                                 tzinfo=datetime.timezone(-offset if sign == "-" else offset))
        time.astimezone(datetime.timezone.utc)
    except (ValueError, OverflowError):
        raise PolicyError(f"{path}: is not a time that can change to UTC") from None
    return time.isoformat()
