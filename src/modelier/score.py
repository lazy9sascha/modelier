"""Join approved model IDs to source names without guessing a build or effort."""

import json
import re
import stat
from datetime import datetime, timezone
from pathlib import Path

from . import arena, epoch, openrouter
from .arena import ScoreError
from .policy import _items, _object, _pairs, _parse_int, _settings
from .scan import _name, _timestamp, _unique, _utc, _valid_agent


_SOURCES = {"arena": arena, "epoch": epoch, "openrouter": openrouter}
_INDEXES = (("coding_agent_index", "coding agent"), ("intelligence_index", "intelligence"),
            ("strategy_and_ops_index", "strategy and operations"))
TIERS = ("leader", "middle", "lower")


def _read(path, option):
    try:
        content = Path(path).read_text(encoding="utf-8")
        if option == "--models":
            return json.loads(content, object_pairs_hook=_pairs, parse_int=_parse_int)
        return json.loads(content, object_pairs_hook=_unique)
    except (OSError, ValueError, RecursionError):
        raise ScoreError(f"{option}: cannot read valid JSON from {path}") from None


def _complete(settings, entries):
    """Add default settings for each pool of an entry, then check the settings as a policy does."""
    if isinstance(settings, dict) and isinstance(settings.get("pools", {}), dict):
        pools = {entry["pool"]: {} for entry in entries if "pool" in entry}
        settings = dict(settings, pools={**pools, **settings.get("pools", {})})
    _settings(settings)
    return settings


def read_models(path):
    """Return the checked models file. Its settings have each pool of the entries."""
    data = _object(_read(path, "--models"), "--models", ("schema", "models"), ("settings",))
    if type(data["schema"]) is not int or data["schema"] != 1:
        raise ScoreError("schema: must be 1")
    seen = set()
    for entry, here in _items(data["models"], "models", empty=True):
        _object(entry, here, ("agent", "model"), ("names", "vendor", "pool", "tier", "effort"))
        for key in ("agent", "model"):
            if not _name(entry[key]):
                raise ScoreError(f"{here}.{key}: expected a printable ID without spaces")
        for key in ("vendor", "pool", "effort"):
            # " birch" and "birch" would be two vendors, so one company could review its own work.
            if key in entry and (not arena.valid_name(entry[key]) or entry[key] != entry[key].strip()):
                raise ScoreError(f"{here}.{key}: expected a printable name of 1 to 200 characters "
                                 "without white space at the start or end")
        if "tier" in entry and entry["tier"] not in TIERS:
            raise ScoreError(f"{here}.tier: expected leader, middle or lower")
        names = _object(entry.get("names", {}), here + ".names", (), tuple(_SOURCES))
        for key, name in names.items():
            if not arena.valid_name(name):
                raise ScoreError(f"{here}.names.{key}: expected a printable name of 1 to 200 characters")
        pair = entry["agent"], entry["model"]
        if pair in seen:
            raise ScoreError(f"{here}: duplicate agent and model")
        seen.add(pair)
    return dict(data, settings=_complete(data.get("settings", {}), data["models"]))


def load_models(path):
    return read_models(path)["models"]


def _catalog(path):
    data = _read(path, "--scan")
    if (isinstance(data, dict) and data.keys() == {"schema", "kind", "scanned_at", "agents"}
            and type(data["schema"]) is int and data["schema"] == 1 and data["kind"] == "scan"
            and _timestamp(data["scanned_at"]) and isinstance(data["agents"], list)
            and all(map(_valid_agent, data["agents"]))):
        names = [a["agent"] for a in data["agents"]]
        if names == sorted(set(names)):
            return {(a["agent"], m["id"]): m for a in data["agents"] for m in a["models"]}
    raise ScoreError("--scan: expected a valid scan")


_NUMBERS = re.compile(r"\d+(?:\.\d+)*")


def _different_version(label, name):
    numbers = _NUMBERS.findall((label or "").rsplit(" / ", 1)[-1])
    if not numbers or numbers == _NUMBERS.findall(name):
        return False
    dotted = re.sub(r"(?<=\d)-(?=\d)", ".", name)
    return numbers != _NUMBERS.findall(dotted)


def _match(entry, rows, label=None, source="arena", names=()):
    """names are more names of the source, without scores. They count for the search of builds."""
    alias = entry.get("names", {}).get(source)
    key = arena.name_key(alias or entry["model"].rsplit("/", 1)[-1])
    exact = [row for row in rows if arena.name_key(row["name"]) == key]
    candidates = set()
    if alias is None:
        dated = re.compile(re.escape(key) + r"-(?:[0-9]{4}|[0-9]{8})")
        listed = {row["name"] for row in rows}.union(names)
        candidates = {name for name in listed if dated.fullmatch(arena.name_key(name))}
        if candidates or any(_different_version(label, row["name"]) for row in exact):
            candidates.update(name for name in listed if arena.name_key(name) == key)
            exact = []
    status = "ambiguous" if candidates else "rated" if exact else "unrated"
    return dict(status=status, scores=exact, candidates=sorted(candidates))


def _status(matches):
    statuses = [match["status"] for match in matches.values()]
    return "rated" if "rated" in statuses else "ambiguous" if "ambiguous" in statuses else "unrated"


def _entry(entry, tables, label, names=()):
    matches = {}
    scores = []
    for key in _SOURCES:
        match = _match(entry, tables.get(key, []), label, key, dict(names).get(key, ()))
        scores.extend(match.pop("scores"))
        matches[key] = match
    return dict(agent=entry["agent"], model=entry["model"], status=_status(matches),
                scores=scores, matches=matches)


def policy_models(policy):
    """Return each distinct (agent, model) entry from the routes of policy, in policy order."""
    entries = []
    seen = set()
    for route in policy["routes"].values():
        pair = route["agent"], route["model"]
        if pair not in seen:
            seen.add(pair)
            entries.append({"agent": route["agent"], "model": route["model"]})
    return entries


def score(models, scan, refresh, warn):
    entries = list(models) if isinstance(models, (list, tuple)) else load_models(models)
    catalog = {}
    if scan is not None:
        catalog = _catalog(scan)
        for entry in entries:
            if (entry["agent"], entry["model"]) not in catalog:
                warn(f"{entry['agent']} {entry['model']} is missing from the scan")
    sources, tables, names, errors = {}, {}, {}, []
    for key, module in _SOURCES.items():
        try:
            data = module.snapshot(refresh, warn)
        except ScoreError as error:
            errors.append(str(error))
            continue
        tables[key] = data["rows"]
        # Only OpenRouter checks this field. A different cache can have any value there.
        names[key] = data["names"] if module is openrouter else ()
        sources[key] = dict(module.SOURCE, fetched_at=data["fetched_at"])
    if not sources:
        raise ScoreError(", ".join(errors))
    for message in errors:
        warn(message)
    return dict(schema=1, kind="scores", scored_at=_utc(datetime.now(timezone.utc)),
                sources=sources, versions_checked=scan is not None,
                models=[_entry(e, tables, catalog.get((e["agent"], e["model"]), {}).get("label"), names)
                        for e in entries])


def best(scores, metric):
    """Return the row with the best rank for a metric, then the best value, or None."""
    rows = [row for row in scores if row["metric"] == metric]
    return min(rows, key=lambda row: (row["rank"], -row["value"]), default=None)


def lines(result):
    for entry in result["models"]:
        heading = f"{entry['agent']} {entry['model']}: {entry['status']}"
        for key, match in entry["matches"].items():
            if match["candidates"]:
                heading += f" ({key}: {', '.join(match['candidates'])})"
        yield heading
        efforts = {}
        for row in entry["scores"]:
            if row["source"] != "arena":
                continue
            values = efforts.setdefault(row["effort"], {})
            if row["metric"] == "capability":
                values[row["category"]] = f"{row['value']:.2f} (rank {row['rank']})"
        for effort, values in efforts.items():
            yield (f"  {effort or 'unspecified'}: code {values.get('code', '-')}, "
                   f"work {values.get('work', '-')}")
        for row in entry["scores"]:
            if row["metric"] == "capabilities_index":
                yield (f"  Epoch Capabilities Index: {row['value']:.2f} "
                       f"[{row['low']:.2f}, {row['high']:.2f}] (rank {row['rank']})")
            elif row["metric"] == "cursorbench":
                cost = "-" if row["cost_usd"] is None else f"${row['cost_usd']:.2f}"
                yield (f"  CursorBench {row['effort'] or 'unspecified'}: {row['value']:.1%} "
                       f"(rank {row['rank']}), cost {cost} per task")
        values = []
        for metric, label in _INDEXES:
            row = best(entry["scores"], metric)
            value = "-" if row is None else f"{row['value']:.2f} (rank {row['rank']})"
            values.append(f"{label} {value}")
        yield f"  Artificial Analysis: {', '.join(values)}"
    yield from credits(result["sources"])
    if not result["versions_checked"]:
        yield "versions not checked: use --scan"


def credits(sources):
    for source in sources.values():
        yield f"{source['credit']} {source['url']} {source['fetched_at']} {source['license']}"


def _valid_entry(entry, sources):
    if (not isinstance(entry, dict)
            or entry.keys() != {"agent", "model", "status", "scores", "matches"}
            or not _name(entry["agent"]) or not _name(entry["model"])
            or not isinstance(entry["scores"], list) or not isinstance(entry["matches"], dict)
            or entry["matches"].keys() != _SOURCES.keys()):
        return False
    rated = set()
    for row in entry["scores"]:
        if not any(source.valid_score(row) for source in _SOURCES.values()):
            return False
        rated.add(row["source"])
    for key, match in entry["matches"].items():
        if (not isinstance(match, dict) or match.keys() != {"status", "candidates"}
                or not isinstance(match["candidates"], list)
                or not all(map(arena.valid_name, match["candidates"]))):
            return False
        candidates = match["candidates"]
        if candidates and (key in rated or key not in sources):
            return False
        if match["status"] != ("rated" if key in rated else "ambiguous" if candidates else "unrated"):
            return False
    return rated.issubset(sources) and entry["status"] == _status(entry["matches"])


def _valid_sources(sources):
    return (isinstance(sources, dict) and bool(sources) and sources.keys() <= _SOURCES.keys()
            and all(isinstance(meta, dict) and _timestamp(meta.get("fetched_at"))
                    and meta == dict(_SOURCES[key].SOURCE, fetched_at=meta["fetched_at"])
                    for key, meta in sources.items()))


def _check_target(path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISREG(mode):
        raise ScoreError("--out: expected a regular scores file")
    load_scores(path, "--out", "existing file is not a valid scores file")


def load_scores(path, option="--scores", message="expected a valid scores file"):
    """Return a file from score --out after a full check."""
    data = _read(path, option)
    if (isinstance(data, dict)
            and data.keys() == {"schema", "kind", "scored_at", "sources", "models", "versions_checked"}
            and type(data["versions_checked"]) is bool
            and type(data["schema"]) is int and data["schema"] == 1 and data["kind"] == "scores"
            and _timestamp(data["scored_at"]) and _valid_sources(data["sources"])
            and isinstance(data["models"], list)
            and all(_valid_entry(e, data["sources"]) for e in data["models"])):
        pairs = {(e["agent"], e["model"]) for e in data["models"]}
        if len(pairs) == len(data["models"]):
            return data
    raise ScoreError(f"{option}: {message}")


def write_scores(filename, result):
    try:
        arena.write_json(Path(filename), result, _check_target)
    except (OSError, ValueError, RecursionError):
        raise ScoreError("--out: cannot write scores") from None
