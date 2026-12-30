"""Join approved model IDs to Arena names without guessing a build or effort."""

import json
import re
import stat
from datetime import datetime, timezone
from pathlib import Path

from . import arena
from .arena import ScoreError
from .policy import _items, _object, _pairs, _parse_int
from .scan import _name, _timestamp, _unique, _utc, _valid_agent


def _read(path, option):
    try:
        content = Path(path).read_text(encoding="utf-8")
        if option == "--models":
            return json.loads(content, object_pairs_hook=_pairs, parse_int=_parse_int)
        return json.loads(content, object_pairs_hook=_unique)
    except (OSError, ValueError, RecursionError):
        raise ScoreError(f"{option}: cannot read valid JSON from {path}") from None


def load_models(path):
    data = _object(_read(path, "--models"), "--models", ("schema", "models"))
    if type(data["schema"]) is not int or data["schema"] != 1:
        raise ScoreError("schema: must be 1")
    seen = set()
    for entry, here in _items(data["models"], "models", empty=True):
        _object(entry, here, ("agent", "model"), ("names",))
        for key in ("agent", "model"):
            if not _name(entry[key]):
                raise ScoreError(f"{here}.{key}: expected a printable ID without spaces")
        names = _object(entry.get("names", {}), here + ".names", (), ("arena",))
        if "arena" in names and not arena.valid_name(names["arena"]):
            raise ScoreError(f"{here}.names.arena: expected a printable name of 1 to 200 characters")
        pair = entry["agent"], entry["model"]
        if pair in seen:
            raise ScoreError(f"{here}: duplicate agent and model")
        seen.add(pair)
    return data["models"]


def _catalog(path):
    data = _read(path, "--scan")
    if (isinstance(data, dict) and data.keys() == {"schema", "kind", "scanned_at", "agents"}
            and type(data["schema"]) is int and data["schema"] == 1 and data["kind"] == "scan"
            and _timestamp(data["scanned_at"]) and isinstance(data["agents"], list)
            and all(map(_valid_agent, data["agents"]))):
        names = [a["agent"] for a in data["agents"]]
        if names == sorted(set(names)):
            return {(a["agent"], m["id"]): m["label"] for a in data["agents"] for m in a["models"]}
    raise ScoreError("--scan: expected a valid scan")


def _key(name):
    return re.sub(r"[ ._]", "-", name.lower())


_NUMBERS = re.compile(r"\d+(?:\.\d+)*")


def _different_version(label, name):
    numbers = _NUMBERS.findall((label or "").rsplit(" / ", 1)[-1])
    if not numbers or numbers == _NUMBERS.findall(name):
        return False
    dotted = re.sub(r"(?<=\d)-(?=\d)", ".", name)
    return numbers != _NUMBERS.findall(dotted)


def _match(entry, rows, label=None):
    alias = entry.get("names", {}).get("arena")
    key = _key(alias or entry["model"].rsplit("/", 1)[-1])
    exact = [row for row in rows if _key(row["name"]) == key]
    candidates = set()
    if alias is None:
        dated = re.compile(re.escape(key) + r"-(?:[0-9]{4}|[0-9]{8})")
        candidates = {row["name"] for row in rows if dated.fullmatch(_key(row["name"]))}
        if candidates or any(_different_version(label, row["name"]) for row in exact):
            candidates.update(row["name"] for row in exact)
            exact = []
    status = "ambiguous" if candidates else "rated" if exact else "unrated"
    return dict(agent=entry["agent"], model=entry["model"], status=status,
                scores=exact, candidates=sorted(candidates))


def score(models, scan, refresh, warn):
    entries = load_models(models)
    catalog = {}
    if scan is not None:
        catalog = _catalog(scan)
        for entry in entries:
            if (entry["agent"], entry["model"]) not in catalog:
                warn(f"{entry['agent']} {entry['model']} is missing from the scan")
    data = arena.snapshot(refresh, warn)
    source = dict(arena.SOURCE, fetched_at=data["fetched_at"])
    return dict(schema=1, kind="scores", scored_at=_utc(datetime.now(timezone.utc)),
                sources={"arena": source}, versions_checked=scan is not None,
                models=[_match(e, data["rows"], catalog.get((e["agent"], e["model"])))
                        for e in entries])


def lines(result):
    for entry in result["models"]:
        possible = ", ".join(entry["candidates"])
        yield f"{entry['agent']} {entry['model']}: {entry['status']}" + (f" ({possible})" if possible else "")
        efforts = {}
        for row in entry["scores"]:
            values = efforts.setdefault(row["effort"], {})
            if row["metric"] == "capability":
                values[row["category"]] = f"{row['value']:.2f} (rank {row['rank']})"
        for effort, values in efforts.items():
            yield (f"  {effort or 'unspecified'}: code {values.get('code', '-')}, "
                   f"work {values.get('work', '-')}")
    source = result["sources"]["arena"]
    yield f"{source['credit']} {source['url']} {source['fetched_at']} {source['license']}"
    if not result["versions_checked"]:
        yield "versions not checked: use --scan"


def _valid_entry(entry):
    if (not isinstance(entry, dict)
            or entry.keys() != {"agent", "model", "status", "scores", "candidates"}
            or not _name(entry["agent"]) or not _name(entry["model"])
            or not isinstance(entry["scores"], list) or not all(map(arena.valid_score, entry["scores"]))
            or not isinstance(entry["candidates"], list)
            or not all(map(arena.valid_name, entry["candidates"]))):
        return False
    if entry["scores"]:
        return entry["status"] == "rated" and not entry["candidates"]
    return entry["status"] == ("ambiguous" if entry["candidates"] else "unrated")


def _check_target(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISREG(mode):
        raise ScoreError("--out: expected a regular scores file")
    data = _read(path, "--out")
    if (isinstance(data, dict)
            and data.keys() == {"schema", "kind", "scored_at", "sources", "models", "versions_checked"}
            and type(data["versions_checked"]) is bool
            and type(data["schema"]) is int and data["schema"] == 1 and data["kind"] == "scores"
            and _timestamp(data["scored_at"]) and isinstance(data["sources"], dict)
            and data["sources"].keys() == {"arena"} and isinstance(data["models"], list)
            and all(map(_valid_entry, data["models"]))):
        source = data["sources"]["arena"]
        pairs = {(e["agent"], e["model"]) for e in data["models"]}
        if (isinstance(source, dict) and _timestamp(source.get("fetched_at"))
                and source == dict(arena.SOURCE, fetched_at=source["fetched_at"])
                and len(pairs) == len(data["models"])):
            return
    raise ScoreError("--out: existing file is not a valid scores file")


def write_scores(filename, result):
    try:
        arena.write_json(Path(filename), result, _check_target)
    except (OSError, ValueError, RecursionError):
        raise ScoreError("--out: cannot write scores") from None
