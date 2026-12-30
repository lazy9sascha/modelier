"""Read the two Epoch AI tables from one bounded, in-memory download."""

import csv
import io
import struct
import zipfile
import zlib
from copy import copy

from . import arena

SOURCE = {"url": "https://epoch.ai/data/benchmark_data.zip", "license": "CC BY 4.0",
          "credit": "Epoch AI, Capabilities & benchmarking"}
_DOWNLOAD = 20 * 1024 * 1024
_LIMIT = 10 * 1024 * 1024
_INDEX = "epoch_capabilities_index/eci_scores.csv"
_CURSOR = "cursorbench_external.csv"


def valid_score(row):
    if not arena.valid_common(row) or row["source"] != "epoch" or row["published"] is not None:
        return False
    cost = row["cost_usd"]
    if row["metric"] == "capabilities_index":
        return (row["category"] == "overall" and row["effort"] is None and cost is None
                and arena._number(row["low"]) and arena._number(row["high"])
                and row["low"] <= row["high"])
    return (row["metric"] == "cursorbench" and row["category"] == "code"
            and row["low"] is None and row["high"] is None and 0 <= row["value"] <= 1
            and (cost is None or arena._number(cost) and cost >= 0))


def _table(archive, path, columns):
    info = copy(archive.getinfo(path))
    size = info.file_size
    if size > _LIMIT or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise ValueError
    # ZipExtFile otherwise silently truncates output to the advertised size.
    info.file_size = _LIMIT + 1
    with archive.open(info) as stream:
        body = stream.read(_LIMIT + 1)
    if len(body) != size:
        raise ValueError
    rows = csv.DictReader(io.StringIO(body.decode("utf-8-sig"), newline=""))
    if not rows.fieldnames or not columns.issubset(rows.fieldnames):
        raise ValueError
    return rows


def _ranked(scores):
    scores.sort(key=lambda score: score["value"], reverse=True)
    for rank, score in enumerate(scores, 1):
        if rank > 1:
            previous = scores[rank - 2]
            score["rank"] = previous["rank"] if score["value"] == previous["value"] else rank
    return scores


def _index(archive):
    scores = []
    for row in _table(archive, _INDEX, {"Display name", "eci", "eci_ci_low", "eci_ci_high", "date"}):
        try:
            # ECI's date describes the model release, not score publication.
            score = dict(source="epoch", name=row["Display name"], effort=None, rank=1,
                         metric="capabilities_index", category="overall", value=float(row["eci"]),
                         low=float(row["eci_ci_low"]), high=float(row["eci_ci_high"]),
                         cost_usd=None, published=None)
        except (TypeError, ValueError):
            continue
        if valid_score(score):
            scores.append(score)
    return _ranked(scores)


def _cursor(archive):
    scores = []
    for row in _table(archive, _CURSOR, {"Model version", "Score", "Cost per task"}):
        name = row["Model version"]
        if not arena.valid_name(name):
            continue
        base, sep, suffix = name.rpartition("_")
        effort = None
        if sep and (suffix.lower() == "unknown" or suffix.lower() in arena.EFFORTS):
            name = base
            if suffix.lower() != "unknown":
                effort = suffix.lower()
        cost = row["Cost per task"]
        try:
            score = dict(source="epoch", name=name, effort=effort, rank=1,
                         metric="cursorbench", category="code", value=float(row["Score"]),
                         cost_usd=None if cost == "" else float(cost), low=None, high=None,
                         published=None)
        except (TypeError, ValueError):
            continue
        if valid_score(score):
            scores.append(score)
    return _ranked(scores)


def _complete(rows):
    return {row["metric"] for row in rows} == {"capabilities_index", "cursorbench"}


def _fetch():
    body = arena.download(SOURCE["url"], _DOWNLOAD)
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            rows = _index(archive)
            rows.extend(_cursor(archive))
    except (zipfile.BadZipFile, KeyError, EOFError, RuntimeError, zlib.error, struct.error, csv.Error):
        raise ValueError from None
    if not _complete(rows):
        raise ValueError
    return rows


def snapshot(refresh, warn):
    return arena.cached_snapshot("Epoch", _fetch, valid_score, _complete, refresh, warn)
