"""The commands that show and change the choices file. docs/CONTRACT.md has the rules."""

from __future__ import annotations

import contextlib
import datetime
import difflib
import itertools
import json
import os
import stat
import tempfile
import time

from .choices import _long_text, _name, apply_choices, leader_avoided_by, parse_choices
from .policy import DOMAINS, TIERS, PolicyError, _read_json, _window_name, vendor_key
from .route import _cell

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
try:
    import msvcrt
except ImportError:  # not Windows
    msvcrt = None


_PREFIX = {"pins": "p", "avoid": "a", "limits": "l", "notes": "n"}
_LOCK_SECONDS = 30
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)  # Windows does not have it


class EditError(Exception):
    """A command cannot use or change the choices file. The message never has a text of the user."""


# The new item of a command, without its ID and date.


def new_pin(policy, route, tiers, domains, effort, note):
    _known(_name(route, "ROUTE"), "ROUTE", "route", {name: name for name in policy["routes"]})
    item = {"route": route, **_tasks(tiers, domains)}
    if effort is not None:
        item["effort"] = _name(effort, "--effort")
    return "pins", _with_note(item, note)


def new_avoid(policy, target, name, tiers, domains, note):
    option = f"--{target}"
    _name(name, option)
    if target == "vendor":
        names = {vendor_key(route["vendor"]): route["vendor"] for route in policy["routes"].values()}
        _known(vendor_key(name), option, target, names)
    else:
        names = policy["routes"] if target == "route" else policy["settings"]["pools"]
        _known(name, option, target, {key: key for key in names})
    return "avoid", _with_note({target: name, **_tasks(tiers, domains)}, note)


def new_limit(policy, pool, window, stop_at, note):
    pools = policy["settings"]["pools"]
    _known(_name(pool, "POOL"), "POOL", "pool", {name: name for name in pools})
    _window_name(_name(window, "--window"), "--window")
    if window == "balance":
        raise EditError("--window: a balance has no percentage")
    return "limits", _with_note({"pool": pool, "window": window, "stop_at": stop_at}, note)


def new_note(text):
    return "notes", {"text": _free_text(text, "TEXT")}


def _free_text(value, path):
    _long_text(value, path)
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise EditError(f"{path}: is not valid Unicode") from None
    return value


def _with_note(item, note):
    if note is not None:
        item["note"] = _free_text(note, "--note")
    return item


def _known(key, path, kind, names):
    """names maps each comparison key to the spelling of the policy."""
    if key in names:
        return
    near = difflib.get_close_matches(key, sorted(names), n=5, cutoff=0.4)
    detail = f"similar names: {', '.join(names[name] for name in near)}" if near else "no name is similar"
    raise EditError(f"{path}: is an unknown {kind}; {detail}")


def _tasks(tiers, domains):
    """Keep a field that the user gives, also with all values: an avoid without both stops leaders."""
    result = {}
    for field, given, order in (("tiers", tiers, TIERS), ("domains", domains, DOMAINS)):
        if given:
            result[field] = [value for value in order if value in given]
    return result


# The file


def show(path, *, optional=False) -> dict:
    """Return all items as the file has them. With optional, there can be no file."""
    data = {} if optional and not os.path.lexists(path) else _read(path)
    return {"schema": 1, "action": "show", "file": str(path),
            **({"priority": data["priority"]} if "priority" in data else {}),
            **{name: data.get(name, []) for name in _PREFIX}}


def _read(path) -> dict:
    """Return the data of a valid file. The error of a different file names the field."""
    data = _read_json(path, "choices")
    parse_choices(data)
    return data


def set_priority(path, priority, *, others=None) -> dict:
    """Change only the priority, keeping the lists and their IDs."""
    parse_choices({"schema": 1, "priority": priority})
    with _locked(path, others or {}, create=True) as target:
        previous = _previous(target)
        data = {"schema": 1} if previous is None else _read(target)
        if data.get("priority") != priority:
            data["priority"] = priority
            _save(target, data, previous)
        return {"schema": 1, "action": "priority", "file": str(path), "priority": priority}


def add(policy, path, name, item, *, others=None) -> dict:
    """Put one item into the file, or replace the item that it changes.

    others maps a word for an error to the path of a file that this command must never write.
    """
    with _locked(path, others or {}, create=True) as target:
        previous = _previous(target)
        data = {"schema": 1} if previous is None else _read(target)
        items = data.setdefault(name, [])
        parsed = parse_choices(data)
        ids = {row["id"] for field in _PREFIX for row in parsed[field]}
        number = 1
        while f"{_PREFIX[name]}{number}" in ids:
            number += 1
        item = {"id": f"{_PREFIX[name]}{number}", **item,
                "date": datetime.date.today().isoformat()}
        new = parse_choices({"schema": 1, name: [item]})[name][0]
        found = [index for index, old in enumerate(parsed[name]) if _same_place(name, old, new)]
        if found:
            # The item that has the effect. Of two limits, the lower one applies.
            used = (min(found, key=lambda index: parsed[name][index]["stop_at"])
                    if name == "limits" else found[0])
            if _same_value(name, parsed[name][used], new):
                return _result(policy, data, path, "unchanged", name, items[used])
        # A second pin of one place has no effect, so it stays. A second limit can be lower.
        changed = found if name == "limits" else found[:1]
        old = [items[index] for index in changed]
        if old:
            item["id"] = old[0]["id"]
            items[changed[0]] = item
            for index in reversed(changed[1:]):
                del items[index]
        else:
            items.append(item)
        parse_choices(data)  # for example, a list can have too many items
        _save(target, data, previous)
        return _result(policy, data, path, "replaced" if old else "added", name, item, old)


def _same_place(name, old, new):
    """Tell if the new item is equal to the old item, or replaces it."""
    tasks = name in ("pins", "avoid") and all(set(old[key]) == set(new[key]) for key in ("tiers", "domains"))
    if name == "pins":
        return tasks and old["route"] == new["route"]
    if name == "limits":
        return old["pool"] == new["pool"] and old["window"] == new["window"]
    if name == "notes":
        return old["text"] == new["text"]
    key = vendor_key if new["target"] == "vendor" else str
    return (tasks and old["target"] == new["target"] and key(old["name"]) == key(new["name"])
            and old["leaders"] == new["leaders"] and old["note"] == new["note"])


def _same_value(name, old, new):
    fields = {"pins": ("effort", "note"), "limits": ("stop_at", "note")}.get(name, ())
    return all(old[field] == new[field] for field in fields)


def remove(policy, path, ident, *, others=None) -> dict:
    """Remove the item with this ID. others is the same as for add()."""
    if not ident.isprintable():
        raise EditError("ID: must not have control characters")
    missing = EditError("ID: no item has this ID")
    if not os.path.lexists(path):
        raise missing
    with _locked(path, others or {}) as target:
        previous = _previous(target)
        if previous is None:
            raise missing
        data = _read(target)
        for name in _PREFIX:
            for index, item in enumerate(data.get(name, [])):
                if item["id"] != ident:
                    continue
                before = parse_choices(data)
                del data[name][index]
                _save(target, data, previous)
                return _result(policy, data, path, "removed", name, item, before=before)
        raise missing


@contextlib.contextmanager
def _locked(path, others, *, create=False):
    """Lock the file of a path and give its real path. The system releases the lock of a stopped process."""
    if fcntl is None and msvcrt is None:
        raise EditError("choices: this system has no file lock, so the file cannot change")
    try:
        target = os.path.realpath(path)
        if os.path.islink(path) and not os.path.exists(path):
            raise EditError("choices: the symbolic link has no target file")
        _check_files(target, others)
        if create:
            os.makedirs(os.path.dirname(target), exist_ok=True)
        # A separate file, because os.replace gives the choices file a new identity.
        descriptor = _open_lock(target + ".lock")
        try:
            if hasattr(os, "fchmod"):  # a strict umask must not stop the next command
                with contextlib.suppress(OSError):
                    os.fchmod(descriptor, 0o600)
            _acquire(descriptor)
            try:
                yield target
            finally:
                if fcntl is None:
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(descriptor)
    except OSError as error:
        raise EditError(f"choices: cannot change the file: {error.strerror or 'system error'}") from None
    except PolicyError:  # a ValueError, with its own message
        raise
    except ValueError:
        raise EditError("choices: cannot change the file: the path is not valid") from None


def _check_files(target, others):
    """Raise an error if a write could change a file with a different use."""
    files = {"choices file": target, "backup": target + ".bak", "lock": target + ".lock", **others}
    for name in ("backup", "lock"):
        if os.path.islink(files[name]):
            raise EditError(f"choices: the {name} is a symbolic link")
    for first, second in itertools.combinations(files, 2):
        if _same_file(files[first], files[second]):
            raise EditError(f"choices: the {first} and the {second} are the same file")


def _same_file(first, second):
    if os.path.normcase(os.path.realpath(first)) == os.path.normcase(os.path.realpath(second)):
        return True
    try:
        return os.path.samefile(first, second)  # a hard link, or a path in a different case
    except FileNotFoundError:
        return False


def _open_lock(path):
    """Open or make the lock file, and never a file that a link gives, also without O_NOFOLLOW."""
    for _ in range(10):  # a different process can make or remove the file at the same time
        try:
            before = os.lstat(path)
        except FileNotFoundError:
            try:  # O_EXCL never follows a link
                descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o600)
            except FileExistsError:
                continue
        else:
            _check_lock(before)
            try:
                descriptor = os.open(path, os.O_RDWR | _NOFOLLOW)
            except FileNotFoundError:
                continue
        try:
            opened = os.fstat(descriptor)
            _check_lock(opened)
            # A link that replaced the file after lstat has a different identity.
            if not os.path.samestat(opened, os.lstat(path)):
                raise EditError("choices: a different process changed the lock, try again")
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor
    raise EditError("choices: a different process changed the lock, try again")


def _check_lock(status):
    if stat.S_ISLNK(status.st_mode):
        raise EditError("choices: the lock is a symbolic link")
    if not stat.S_ISREG(status.st_mode):
        raise EditError("choices: the lock is not a regular file")
    if status.st_nlink > 1:
        raise EditError("choices: the lock has a second name")


def _acquire(descriptor):
    end = time.monotonic() + _LOCK_SECONDS
    while True:
        try:
            if fcntl is not None:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            return
        except OSError as error:
            if fcntl is not None and not isinstance(error, BlockingIOError):
                raise
            if time.monotonic() >= end:
                raise EditError("choices: a different process has the lock, try again") from None
            time.sleep(0.05)


def _previous(target):
    """Return the content and the mode of the present file, or None if there is no file."""
    try:
        status = os.stat(target)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(status.st_mode):  # a pipe would block the read
        raise EditError("choices: is not a regular file")
    with open(target, "rb") as file:
        return file.read(), stat.S_IMODE(status.st_mode)


def _save(target, data, previous):
    mode = 0o600
    if previous is not None:
        content, mode = previous
        _replace(target + ".bak", content, mode)
    # Only a lone surrogate cannot change to UTF-8, and its escape is valid JSON.
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    _replace(target, text.encode("utf-8", "backslashreplace"), mode)


def _replace(path, content, mode):
    """A reader sees the old file or the complete new file, also if this process stops."""
    folder, name = os.path.split(path)
    descriptor, temporary = tempfile.mkstemp(dir=folder, prefix=f".{name}.", suffix=".tmp")
    try:
        with open(descriptor, "wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


# The result of a change


def _result(policy, data, path, action, name, item, old=(), *, before=None):
    """before has the choices that had the removed item. The effect of that item comes from them."""
    now = parse_choices(data)
    applied = apply_choices(policy, now)
    effect, warnings = None, []
    if name in ("pins", "avoid"):
        was = applied if before is None else apply_choices(policy, before)
        matched = was["choices"]["matched"]
        effect = {"cells": sum(item["id"] in matched.get((tier, domain), ())
                               for tier in TIERS for domain in DOMAINS)}
        if name == "avoid":
            effect["leaders"] = sum(item["id"] in leader_avoided_by(was, leader["route"])
                                    for leader in policy["leaders"])
    elif name == "limits":
        effect = _applying_limit(applied, now["limits"], item["pool"], item["window"])
        if action != "removed" and effect["stop_at"] is None:
            warnings.append("the policy has no quota for this pool, so the limit has no effect")
    if action in ("added", "replaced"):
        if name == "pins" and "effort" in item:
            warnings.append("the effort was not checked")
        if name == "limits":
            warnings.append("the window name was not checked; a pool without a reading of its "
                            "window is not available")
    if action != "unchanged":
        for tier in TIERS:  # one text for all tiers would be too long for Orca
            empty = [f"{tier}/{domain}" for domain in DOMAINS
                     if _cell(policy, tier, domain) and not _cell(applied, tier, domain)]
            if empty:
                warnings.append(f"no route is left for: {', '.join(empty)}")
        if policy["leaders"] and not applied["leaders"]:
            warnings.append("no leader is left")
    return {"schema": 1, "action": action, "file": str(path), "list": name, "item": item,
            "old": list(old), "effect": effect, "warnings": warnings}


def _applying_limit(applied, limits, pool, window):
    """Return the percentage that applies to a window of a pool, and the ID of its limit.

    This can be a different item than the one of the command, because a file can have two limits.
    """
    stop_at = applied["settings"]["pools"].get(pool, {}).get("stop_at", {}).get(window)
    ident = next((row["id"] for row in limits
                  if (row["pool"], row["window"], row["stop_at"]) == (pool, window, stop_at)), None)
    return {"stop_at": stop_at, "id": ident}


# Text output


def lines(result):
    if result["action"] == "priority":
        yield f"priority: {result['priority']}"
        return
    if result["action"] == "show":
        yield f"file: {result['file']}"
        rows = [_describe(name, item) for name in _PREFIX for item in result[name]]
        if "priority" in result:
            rows.insert(0, f"priority: {result['priority']}")
        yield from rows or ["no choices"]
        return
    name, item, action = result["list"], result["item"], result["action"]
    if action == "replaced":
        yield f"replaced: {item['id']}"
        for old in result["old"]:
            yield f"old: {_describe(name, old)}"
        yield f"new: {_describe(name, item)}"
    elif action == "unchanged":
        yield f"unchanged, an equal item exists: {_describe(name, item)}"
    else:
        yield f"{action}: {_describe(name, item)}"
    label = "effect"
    if action == "removed":  # the effect of a limit is the one that applies now
        label = "effect now" if name == "limits" else "effect before the removal"
    yield f"{label}: {_effect(name, item, result['effect'])}"
    for warning in result["warnings"]:
        yield f"warning: {warning}"


def _effect(name, item, effect):
    if name == "notes":
        return "each result shows this note"
    if name == "limits":
        if effect["stop_at"] is None:
            return f"no limit applies to the window {item['window']} of the pool {item['pool']}"
        return (f"the pool {item['pool']} is RED from {effect['stop_at']}% of the window {item['window']} "
                f"(limit {effect['id']})")
    total = len(TIERS) * len(DOMAINS)
    leaders = effect.get("leaders")
    return f"{effect['cells']} of {total} cells match" + (f", leaders removed: {leaders}" if leaders else "")


def _describe(name, item):
    """One line for one item. The note or the text of the user is last."""
    if name == "notes":
        parts = ["note"]
    elif name == "limits":
        parts = [f"limit pool {item['pool']}", f"window {item['window']}", f"stop at {item['stop_at']}%"]
    else:
        target = next(key for key in ("route", "vendor", "pool") if key in item)
        parts = [f"{'pin' if name == 'pins' else 'avoid'} {target} {item[target]}"]
        tasks = [f"{field} {' '.join(item[field])}" for field in ("tiers", "domains") if field in item]
        parts += tasks or ["all tasks" if name == "pins" else "all tasks and leaders"]
        if "effort" in item:
            parts.append(f"effort {item['effort']}")
    if "date" in item:
        parts.append(f"date {item['date']}")
    text = item.get("text", item.get("note"))
    if text is not None:
        parts.append(f"text: {text}" if name == "notes" else f"note: {text}")
    return f"{item['id']}: {', '.join(parts)}"
