"""Read the local Orca model catalog and save only the public scan fields."""

import json
import os
import stat
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path


class ScanError(Exception):
    """A scan error with a message safe for the command line."""


def _name(value):
    return (isinstance(value, str) and 0 < len(value) <= 200
            and value.isprintable() and " " not in value)


def _label(value):
    return isinstance(value, str) and 0 < len(value) <= 200 and value.isprintable() and bool(value.strip())


def _utc(value):
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def _fetched(ms):
    if type(ms) not in (int, float) or ms <= 0:
        return None
    try:
        return _utc(datetime.fromtimestamp(ms / 1000, timezone.utc))
    except (ValueError, OverflowError, OSError):
        return None


def _query(command, *args):
    try:
        process = subprocess.run([command, "agent", *args, "--json"], timeout=120,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL)
        data = json.loads(process.stdout)
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        return None, "failed"
    if isinstance(data, dict):
        if process.returncode == 0 and data.get("ok", True) is True:
            return data.get("result"), "failed"
        error = data.get("error")
        if (process.returncode in (0, 1) and data.get("ok") is False
                and isinstance(error, dict) and error.get("code") == "capability_unsupported"):
            return None, "no_model_choice"
    return None, "failed"


def _catalog(row):
    models, seen = [], set()
    ignored = 0
    for item in row["models"]:
        if not isinstance(item, dict) or not _name(item.get("id")):
            ignored += 1
            continue
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        efforts = item.get("efforts", [])
        values = []
        if isinstance(efforts, list):
            values = [e["value"] for e in efforts if isinstance(e, dict) and _name(e.get("value"))]
        label = item.get("label")
        models.append({"id": item["id"], "label": label if _label(label) else None,
                       "default": item.get("isDefault") is True,
                       "efforts": None if item.get("effortsKnown") is False else values})
    return {"agent": row["agent"], "status": "ok", "fetched_at": _fetched(row.get("fetchedAt")),
            "models": models, "ignored": ignored}


def _rows(rows, selected):
    if isinstance(rows, list):
        for row in rows:
            if (isinstance(row, dict) and _name(row.get("agent"))
                    and row["agent"] in selected and isinstance(row.get("models"), list)):
                yield _catalog(row)


def scan(agents=()):
    """Read installed agents, then fill gaps in the bulk catalog in parallel."""
    default = "orca-ide" if sys.platform.startswith("linux") else "orca"
    command = os.environ.get("ORCA_CLI_COMMAND") or default
    installed, _ = _query(command, "installed")
    if not isinstance(installed, dict) or not isinstance(installed.get("agents"), list):
        raise ScanError("cannot read installed agents from Orca")
    names = {a["id"] for a in installed["agents"] if isinstance(a, dict) and _name(a.get("id"))}
    if agents:
        if not names.issuperset(agents):
            raise ScanError("--agent: agent is not installed")
        names = set(agents)

    def fetch(name):
        rows, status = _query(command, "models", "--agent", name)
        if isinstance(rows, dict):
            rows = [rows]
        return next(_rows(rows, {name}), {"agent": name, "status": status, "fetched_at": None,
                                          "models": [], "ignored": 0})

    catalogs = {}
    if names:
        rows, _ = _query(command, "models")
        catalogs = {row["agent"]: row for row in _rows(rows, names)}
        with ThreadPoolExecutor(max_workers=4) as workers:
            for row in workers.map(fetch, sorted(names - catalogs.keys())):
                catalogs[row["agent"]] = row
    return {"schema": 1, "kind": "scan", "scanned_at": _utc(datetime.now(timezone.utc)),
            "agents": [catalogs[name] for name in sorted(names)]}


def _timestamp(value):
    try:
        return isinstance(value, str) and _utc(datetime.strptime(
            value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)) == value
    except ValueError:
        return False


def _valid_agent(row):
    if (not isinstance(row, dict)
            or row.keys() != {"agent", "status", "fetched_at", "models", "ignored"}
            or not _name(row["agent"]) or type(row["ignored"]) is not int or row["ignored"] < 0
            or not isinstance(row["models"], list)):
        return False
    if row["status"] != "ok":
        return (row["status"] in ("failed", "no_model_choice") and not row["models"]
                and row["fetched_at"] is None and row["ignored"] == 0)
    if row["fetched_at"] is not None and not _timestamp(row["fetched_at"]):
        return False
    seen = set()
    for model in row["models"]:
        if (not isinstance(model, dict) or model.keys() != {"id", "label", "default", "efforts"}
                or (model["label"] is not None and not _label(model["label"]))
                or not _name(model["id"]) or model["id"] in seen or type(model["default"]) is not bool):
            return False
        seen.add(model["id"])
        efforts = model["efforts"]
        if efforts is not None and not (isinstance(efforts, list) and all(map(_name, efforts))):
            return False
    return True


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _check_target(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISREG(mode):
        raise ScanError("--out: expected a regular scan file")
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    if (isinstance(data, dict) and data.keys() == {"schema", "kind", "scanned_at", "agents"}
            and type(data["schema"]) is int and data["schema"] == 1 and data["kind"] == "scan"
            and _timestamp(data["scanned_at"]) and isinstance(data["agents"], list)
            and all(map(_valid_agent, data["agents"]))):
        names = [row["agent"] for row in data["agents"]]
        if names == sorted(set(names)):
            return
    raise ScanError("--out: existing file is not a valid scan")


def write_scan(filename, result):
    """Replace only a scan file, and only after the whole new file is ready."""
    path = Path(filename)
    temporary = None
    try:
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             delete=False) as file:
                temporary = Path(file.name)
                json.dump(result, file)
                file.write("\n")
            _check_target(path)
            temporary.replace(path)
            temporary = None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    except (OSError, ValueError, RecursionError):
        raise ScanError("--out: cannot read or write a valid scan file") from None
