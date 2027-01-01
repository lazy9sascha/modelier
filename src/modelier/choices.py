"""The choices of the user, and their effect on a policy. docs/CONTRACT.md has the rules."""

from __future__ import annotations

import datetime
import os
import re
from typing import Optional

from .grade import MAX_TEXT, text_length
from .policy import (DOMAINS, TIERS, PolicyError, _items, _number, _object, _read_json, _scope, _text,
                     _window_name, vendor_key)


_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_MORE = re.compile(r"([0-9]+) more(?: windows?)?")
_TARGETS = ("route", "vendor", "pool")
# With these, the field choices stays below 1 MiB, which is the limit of the Orca plugin.
_MAX_ITEMS = 50
_MAX_TEXT = 500


def load_choices(path, *, optional=False) -> Optional[dict]:
    """Read a JSON file with choices. With optional, return None if there is no such file."""
    if optional and not os.path.lexists(path):  # a broken link is an error, not an absent file
        return None
    return parse_choices(_read_json(path, "choices"))


def parse_choices(data) -> dict:
    """Return the four lists and any explicit priority. Raise PolicyError if data is not valid."""
    data = _object(data, "choices", ("schema",), ("priority", "pins", "avoid", "limits", "notes"))
    if type(data["schema"]) is not int or data["schema"] != 1:
        raise PolicyError("choices.schema: must be 1")
    result = {}
    if "priority" in data:
        if data["priority"] not in ("performance", "balance", "saving"):
            raise PolicyError("choices.priority: must be performance, balance or saving")
        result["priority"] = data["priority"]
    seen = set()
    for name, check in (("pins", _parse_pin), ("avoid", _parse_avoid),
                        ("limits", _parse_limit), ("notes", _parse_note)):
        result[name] = [check(item, path, seen) for item, path in _list(data.get(name, []), f"choices.{name}")]
    return result


def _list(value, path):
    items = _items(value, path, empty=True)
    if len(items) > _MAX_ITEMS:
        raise PolicyError(f"{path}: must have a maximum of {_MAX_ITEMS} items")
    return items


def _long_text(value, path):
    if len(_text(value, path)) > _MAX_TEXT:
        raise PolicyError(f"{path}: must have a maximum of {_MAX_TEXT} characters")
    return value


def _name(value, path):
    """A name with an invisible character would never match, so the choice would have no effect."""
    if not _text(value, path).isprintable():
        raise PolicyError(f"{path}: must not have control characters")
    return value


def _parse_pin(value, path, seen):
    item = _object(value, path, ("id", "route"), ("tiers", "domains", "effort", "note", "date"))
    effort = item.get("effort")
    return {**_common(item, path, seen), "route": _name(item["route"], f"{path}.route"),
            **_scope(item, path),
            "effort": None if effort is None else _name(effort, f"{path}.effort")}


def _parse_avoid(value, path, seen):
    item = _object(value, path, ("id",), (*_TARGETS, "tiers", "domains", "note", "date"))
    targets = [name for name in _TARGETS if name in item]
    if len(targets) != 1:
        raise PolicyError(f"{path}: must have exactly one of route, vendor and pool")
    return {**_common(item, path, seen), "target": targets[0],
            "name": _name(item[targets[0]], f"{path}.{targets[0]}"),
            **_scope(item, path),
            "leaders": "tiers" not in item and "domains" not in item}


def _parse_limit(value, path, seen):
    item = _object(value, path, ("id", "pool", "window", "stop_at"), ("note", "date"))
    result = {**_common(item, path, seen), "pool": _name(item["pool"], f"{path}.pool"),
              "window": _window_name(item["window"], f"{path}.window"),
              "stop_at": _number(item["stop_at"], f"{path}.stop_at", 0, 100)}
    if result["window"] == "balance":  # the limit would never apply
        raise PolicyError(f"{path}.window: a balance has no percentage")
    return result


def _parse_note(value, path, seen):
    item = _object(value, path, ("id", "text"), ("date",))
    return {**_common(item, path, seen), "text": _long_text(item["text"], f"{path}.text")}


def _common(item, path, seen):
    name = _text(item["id"], f"{path}.id")
    if not _ID.fullmatch(name):
        raise PolicyError(f"{path}.id: must have 1 to 64 ASCII letters, digits, _ or -")
    if name in seen:
        raise PolicyError(f"{path}.id: is a duplicate")
    seen.add(name)
    note = item.get("note")
    return {"id": name, "note": None if note is None else _long_text(note, f"{path}.note"),
            "date": _date(item["date"], f"{path}.date") if "date" in item else None}


def _date(value, path):
    match = _DATE.fullmatch(_text(value, path))
    if not match:
        raise PolicyError(f"{path}: must have the form YYYY-MM-DD")
    try:
        datetime.date(*map(int, match.groups()))
    except ValueError:
        raise PolicyError(f"{path}: is not a date") from None
    return value


def apply_choices(policy: dict, choices: Optional[dict]) -> dict:
    """Return a new policy that obeys the choices. Without choices, return the policy itself.

    The new policy has the internal field choices for matches() and avoided_by(). A pinned slot has
    the internal field pin, and a pool with a limit has stop_at. leaders_avoided has the leaders that
    the choices removed, because their limits still apply to the current leader. A policy file cannot
    contain these fields.
    """
    if choices is None:
        return policy
    avoided = {name: [item for item in choices["avoid"] if _avoids(item, name, route)]
               for name, route in policy["routes"].items()}
    matched = {}
    cells = {tier: _choose_tier(tier, domains, choices["pins"], avoided, matched)
             for tier, domains in policy["cells"].items()}
    leaders, leaders_avoided = [], []
    matched["leaders"] = set()
    for item in policy.get("leaders", []):
        ids = set(_leader_ids(avoided[item["route"]]))
        matched["leaders"] |= ids
        (leaders_avoided if ids else leaders).append(item)
    pools, limits = _limit_pools(policy["settings"]["pools"], choices["limits"])

    known = {"route": set(policy["routes"]), "pool": set(policy["settings"]["pools"]),
             "vendor": {vendor_key(route["vendor"]) for route in policy["routes"].values()}}
    used = set().union(*matched.values(), *limits.values())
    unused = [item["id"] for item in choices["pins"] if item["id"] not in used]
    unused += [item["id"] for item in choices["avoid"]
               if (vendor_key(item["name"]) if item["target"] == "vendor" else item["name"])
               not in known[item["target"]]]
    unused += [item["id"] for item in choices["limits"] if item["id"] not in used]
    return {
        **policy,
        "settings": {**policy["settings"], "pools": pools},
        "cells": cells,
        "leaders": leaders,
        "leaders_avoided": leaders_avoided,
        "choices": {
            **({"priority": choices["priority"]} if "priority" in choices else {}),
            "ids": [item["id"] for name in ("pins", "avoid", "limits") for item in choices[name]],
            "matched": matched, "limits": limits, "avoided": avoided, "unused": unused,
            "notes": [{"id": item["id"], "text": item["text"]} for item in choices["notes"]],
        },
    }


def _leader_ids(items):
    return [item["id"] for item in items if item["leaders"]]


def _avoids(item, name, route):
    if item["target"] == "route":
        return item["name"] == name
    if item["target"] == "vendor":
        return vendor_key(item["name"]) == vendor_key(route["vendor"])
    return item["name"] in (route["pool"], *route["extra_pools"])


def _choose_tier(tier, cells, pins, avoided, matched):
    """Return the new cells of one tier.

    A choice for some domains can make a difference between domains that use the same * cell. Then
    each different domain gets its own cell. A cell that is equal to * is not necessary.
    """
    result = {}
    for domain, slots in cells.items():
        if domain != "*":
            result[domain], matched[tier, domain] = _choose(slots, tier, {domain}, pins, avoided)
    if "*" not in cells:
        return result
    users = [domain for domain in DOMAINS if domain not in cells]
    # If each domain has its own cell, no task uses *. Then only a choice for all domains applies.
    fallback, ids = _choose(cells["*"], tier, set(users or DOMAINS), pins, avoided)
    if not users:
        matched[tier, "*"] = ids
    own = {}
    for domain in users:
        slots, matched[tier, domain] = _choose(cells["*"], tier, {domain}, pins, avoided)
        if slots != fallback:
            own[domain] = slots
    if users and len(own) == len(users):
        # No task uses * now, and it could show an avoided route.
        return {**result, **own}
    # Keep the order of the policy, because status shows it.
    return {**{domain: result.get(domain, fallback) for domain in cells}, **own}


def _choose(slots, tier, domains, pins, avoided):
    """Apply each choice for the tier and all of the domains. Return the slots and the matching IDs."""
    matched, pinned = set(), {}

    def applies(item):
        return tier in item["tiers"] and domains <= set(item["domains"])

    def avoid(name):
        ids = {item["id"] for item in avoided[name] if applies(item)}
        matched.update(ids)
        return bool(ids)

    result = [slot for slot in slots if not avoid(slot["route"])]
    for pin in pins:
        name = pin["route"]
        if name not in avoided or name in pinned or not applies(pin) or avoid(name):
            continue
        matched.add(pin["id"])
        pinned[name] = {"pin": len(pinned)}
        if pin["effort"] is not None:
            pinned[name]["effort"] = pin["effort"]
    present = {slot["route"] for slot in result}
    last = max((slot["rank"] for slot in slots), default=0)
    result += [{"route": name, "rank": last, "effort": None, "rank_when_expiring": None,
                "emergency": False} for name in pinned if name not in present]
    return [{**slot, **pinned.get(slot["route"], {})} for slot in result], matched


def _limit_pools(pools, items):
    """Return the pools with their limits, and the IDs of the limits of each pool."""
    result, ids = dict(pools), {}
    for item in items:
        name, window = item["pool"], item["window"]
        if name not in pools or pools[name]["unmetered"]:  # no quota, so no percentage
            continue
        pool = result[name]
        limits = pool.get("stop_at", {})
        required = pool["required_windows"]
        result[name] = {
            **pool,
            "stop_at": {**limits, window: min(item["stop_at"], limits.get(window, 100))},
            "required_windows": required if window in required else [*required, window],
            "blind": False,  # as for each pool with a required window
        }
        ids.setdefault(name, set()).add(item["id"])
    return result, ids


def matches(policy: dict, places, pools, ids=()) -> dict:
    """Return the field choices of a result, or an empty object if no choices apply to the policy.

    places has the cells of the result as pairs of tier and domain, or "leaders". ids has other IDs
    that match the result.
    """
    state = policy.get("choices")
    if state is None:
        return {}
    applied = set(ids).union(*(state["matched"].get(place, ()) for place in places),
                          *(state["limits"].get(pool, ()) for pool in pools))
    return {"choices": {"applied": [name for name in state["ids"] if name in applied],
                        "unused": state["unused"], "notes": state["notes"]}}


def add_choices(result: dict, field: dict) -> dict:
    """Return the result with the field of matches(). Without choices, the result does not change."""
    return {**_short_reasons(result), **field} if field else result


def _short_reasons(value):
    if isinstance(value, list):
        return [_short_reasons(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {key: fit_reason(item) if key == "reason" and isinstance(item, str) else _short_reasons(item)
            for key, item in value.items()}


def fit_reason(text: str) -> str:
    """Shorten a reason for Orca. "; " divides its parts, and ", " the items of a part."""
    over = text_length(text) - MAX_TEXT
    if over <= 0:
        return text
    parts = [part.split(", ") for part in text.split("; ")]
    sizes = [text_length(", ".join(part)) for part in parts]
    others = [0] * len(parts)
    while over > 0 and any(len(part) > 1 for part in parts):
        index = max((i for i, part in enumerate(parts) if len(part) > 1), key=sizes.__getitem__)
        item = parts[index].pop()
        size = text_length(item) + 2 - (0 if others[index] else 12)  # 12 for the number
        number = _MORE.fullmatch(item)  # grade.py can have shortened this part before
        others[index] += int(number.group(1)) if number else 1
        sizes[index] -= size
        over -= size
    texts = [", ".join([*part, f"{rest} more"] if rest else part) for part, rest in zip(parts, others)]
    result, removed = "; ".join(texts), 0
    # The last parts have the cause of an action, so remove the parts after the first one.
    while text_length(result) > MAX_TEXT and len(texts) > 2:
        del texts[1]
        removed += 1
        result = "; ".join([texts[0], f"{removed} more", *texts[1:]])
    if text_length(result) > MAX_TEXT:
        while text_length(result) > MAX_TEXT - 3:
            result = result[:min(len(result) - 1, MAX_TEXT)]
        result += "..."
    return result


def avoided_by(policy: dict, name: str, tiers, domains) -> list:
    """Return the IDs of the choices that avoid the route in all of these tiers and domains."""
    state = policy.get("choices")
    if state is None:
        return []
    return [item["id"] for item in state["avoided"][name]
            if set(tiers) <= set(item["tiers"]) and set(domains) <= set(item["domains"])]


def avoids_all_tasks(policy: dict, name: str) -> bool:
    """Tell if the choices together avoid the route for each tier and domain."""
    state = policy.get("choices")
    items = [] if state is None else state["avoided"][name]
    tasks = {(tier, domain) for item in items for tier in item["tiers"] for domain in item["domains"]}
    return len(tasks) == len(TIERS) * len(DOMAINS)


def leader_avoided_by(policy: dict, name: str) -> list:
    """Return the IDs of the choices that avoid the route as a leader."""
    state = policy.get("choices")
    return [] if state is None else _leader_ids(state["avoided"][name])
