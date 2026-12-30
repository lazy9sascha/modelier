"""Fetch and cache Arena snapshots. The other score sources share the helpers of this module."""

import json
import math
import os
import re
import tempfile
from datetime import date, datetime, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .scan import _timestamp, _unique, _utc

DATASET = "lmarena-ai/leaderboard-dataset"
SOURCE = {"url": "https://huggingface.co/datasets/" + DATASET,
          "license": "CC BY 4.0", "credit": "Arena (LMArena)"}
_HOST = "datasets-server.huggingface.co"
_LIMIT = 5 * 1024 * 1024
_METRICS = ("capability", "task_outcome", "steerability")
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_EFFORT = re.compile(r"\((" + "|".join(EFFORTS) + r")\)$", re.I | re.ASCII)


class ScoreError(Exception):
    """A score error safe to print."""


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # The default handler drains the redirect body without a size limit.
        return None


def download(url, limit):
    """Return the complete answer of up to limit bytes."""
    request = Request(url, headers={"User-Agent": "modelier"})
    with build_opener(_Redirect()).open(request, timeout=30) as response:
        status, length = response.status, response.headers.get("Content-Length")
        body = response.read(limit + 1)
    # A read with a limit returns a short answer without an error.
    if status != 200 or len(body) > limit or length is not None and int(length) != len(body):
        raise ValueError
    return body


def _page(metric, offset):
    query = urlencode(dict(dataset=DATASET, config="agent_" + metric, split="latest",
                           offset=offset, length=100))
    body = download(f"https://{_HOST}/rows?{query}", _LIMIT)
    return parse_json(body)


def parse_json(body):
    # A huge integer in one row must not prevent decoding the other rows.
    return json.loads(body, parse_int=lambda text: int(text) if len(text) <= 310 else None)


def name_key(name):
    """Return the form of a model name that matching compares."""
    return re.sub(r"[ ._]", "-", name.lower())


def ranked(scores):
    """Sort the scores of one metric by value and give equal values the same rank."""
    scores.sort(key=lambda score: score["value"], reverse=True)
    for rank, score in enumerate(scores, 1):
        if rank > 1:
            previous = scores[rank - 2]
            score["rank"] = previous["rank"] if score["value"] == previous["value"] else rank
    return scores


def valid_name(name):
    return isinstance(name, str) and 0 < len(name) <= 200 and name.isprintable() and bool(name.strip())


def _number(value):
    try:
        return type(value) in (float, int) and math.isfinite(value)
    except OverflowError:
        return False


def valid_common(row):
    if not isinstance(row, dict) or row.keys() != {
            "source", "name", "effort", "metric", "category", "value", "low", "high",
            "rank", "published", "cost_usd"}:
        return False
    effort = row["effort"]
    return (valid_name(row["name"])
            and (effort is None or effort in EFFORTS)
            and type(row["rank"]) is int and _number(row["rank"]) and row["rank"] > 0
            and _number(row["value"]))


def valid_score(row):
    if not valid_common(row):
        return False
    try:
        if date.fromisoformat(row["published"]).isoformat() != row["published"]:
            return False
    except (ValueError, TypeError):
        return False
    return (row["source"] == "arena" and row["cost_usd"] is None
            and row["metric"] in _METRICS and row["category"] in ("code", "work", "overall")
            and (row["metric"] != "steerability" or row["category"] == "overall")
            and all(_number(row[key]) for key in ("low", "high")))


def _score(item, metric):
    if not isinstance(item, dict) or not isinstance(item.get("row"), dict):
        return None
    row = item["row"]
    name = row.get("model_name")
    if not valid_name(name):
        return None
    match = _EFFORT.search(name)
    effort = None
    if match:
        effort = match[1].lower()
        name = name[:match.start()].rstrip()
    key = "score" if metric == "steerability" else "index_score"
    score = dict(source="arena", name=name, effort=effort, metric=metric,
                 category=row.get("category"), value=row.get(key), low=row.get(key + "_ci_lower"),
                 high=row.get(key + "_ci_upper"), rank=row.get("rank"),
                 cost_usd=None, published=row.get("leaderboard_publish_date"))
    return score if valid_score(score) else None


def _complete(rows):
    return {row["metric"] for row in rows} == set(_METRICS)


def _fetch():
    scores = []
    for metric in _METRICS:
        offset = 0
        total = None
        for _ in range(20):
            page = _page(metric, offset)
            if not isinstance(page, dict):
                raise ValueError
            count, rows = page.get("num_rows_total"), page.get("rows")
            if (type(count) is not int or not 0 <= count <= 2000
                    or total is not None and count != total
                    or not isinstance(rows, list) or len(rows) > min(100, count - offset)
                    or not rows and offset < count):
                raise ValueError
            total = count
            for item in rows:
                score = _score(item, metric)
                if score:
                    scores.append(score)
            offset += len(rows)
            if offset == total:
                break
        else:
            raise ValueError
    if not _complete(scores):
        raise ValueError
    return scores


def write_json(path, data, check=None):
    """Validate the destination just before replacing it with a complete file."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False) as file:
            temporary = Path(file.name)
            json.dump(data, file, allow_nan=False)
            file.write("\n")
        if check is not None:
            check(path)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _cached(path, now, validate, complete, extra):
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
        # Arena snapshots from before the cost field remain usable offline.
        if isinstance(data, dict) and isinstance(data.get("rows"), list):
            for row in data["rows"]:
                if isinstance(row, dict) and row.get("source") == "arena":
                    row.setdefault("cost_usd", None)
        if (isinstance(data, dict) and _timestamp(data.get("fetched_at"))
                and isinstance(data.get("rows"), list) and all(map(validate, data["rows"]))
                and complete(data["rows"]) and (extra is None or extra(data))):
            fetched = datetime.fromisoformat(data["fetched_at"][:-1] + "+00:00")
            if fetched <= now:
                return data, int((now - fetched).total_seconds())
    except (OSError, ValueError, RecursionError):
        pass
    return None, None


def snapshot(refresh, warn):
    return cached_snapshot("Arena", _fetch, valid_score, _complete, refresh, warn)


def cached_snapshot(name, fetch, validate, complete, refresh, warn, extra=None):
    """A source with more fields than rows gives extra, which checks them. Its fetch returns all."""
    path = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "modelier" / (name.lower() + ".json")
    old, age = _cached(path, datetime.now(timezone.utc), validate, complete, extra)
    if old and age < 86400 and not refresh:
        return old
    try:
        fields = fetch()
    except (OSError, HTTPException, ValueError, RecursionError, OverflowError):
        if old is None:
            raise ScoreError(f"cannot read {name} and no cache is available") from None
        warn(f"cannot refresh {name}, using cached data aged {age} seconds")
        return old
    if extra is None:
        fields = {"rows": fields}
    data = {"fetched_at": _utc(datetime.now(timezone.utc)), **fields}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, data)
    except (OSError, ValueError):
        warn(f"cannot save the {name} cache")
    return data
