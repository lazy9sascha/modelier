"""Read the Artificial Analysis indexes from the public list of models of OpenRouter."""

from . import arena

SOURCE = {"url": "https://openrouter.ai/api/v1/models",
          "license": "Artificial Analysis terms, credit required",
          "credit": "Artificial Analysis (https://artificialanalysis.ai) through OpenRouter"}
_LIMIT = 10 * 1024 * 1024
# Each metric has the name of its field in the source.
_METRICS = (("coding_agent_index", "code"), ("intelligence_index", "overall"),
            ("strategy_and_ops_index", "work"))


def valid_score(row):
    return (arena.valid_common(row) and row["source"] == "openrouter"
            and (row["metric"], row["category"]) in _METRICS and 0 <= row["value"] <= 100
            and all(row[key] is None for key in ("effort", "low", "high", "cost_usd", "published")))


def _models(items):
    """Yield the company, the name and the data of each model that is not an alias or a variant."""
    for item in items:
        model = item.get("id") if isinstance(item, dict) else None
        # "~" starts another name of a model, and ":" marks a price variant.
        if not isinstance(model, str) or model.startswith("~") or ":" in model:
            continue
        company, _, name = model.rpartition("/")
        if arena.valid_name(name):
            yield company, name, item


def _rows(items):
    models = list(_models(items))
    companies = {}
    for company, name, _ in models:
        companies.setdefault(arena.name_key(name), set()).add(company)
    scores = {metric: [] for metric, _ in _METRICS}
    for _, name, item in models:
        benchmarks = item.get("benchmarks")
        indexes = benchmarks.get("artificial_analysis") if isinstance(benchmarks, dict) else None
        # A name of two companies does not say which model has the score.
        if not isinstance(indexes, dict) or len(companies[arena.name_key(name)]) > 1:
            continue
        for metric, category in _METRICS:
            score = dict(source="openrouter", name=name, effort=None, rank=1, metric=metric,
                         category=category, value=indexes.get(metric), low=None, high=None,
                         cost_usd=None, published=None)
            if valid_score(score):
                scores[metric].append(score)
    return [row for group in scores.values() for row in arena.ranked(group)]


def _complete(rows):
    return {row["metric"] for row in rows} == {metric for metric, _ in _METRICS}


def _listed(data):
    """Check the names of all models, also of those without an index."""
    names = data.get("names")
    return isinstance(names, list) and all(map(arena.valid_name, names))


def _fetch():
    data = arena.parse_json(arena.download(SOURCE["url"], _LIMIT))
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ValueError
    items, links = data["data"], data.get("links")
    total = data.get("total_count")
    # A huge number decodes to None, and True is equal to 1. Only an absent key has no count.
    if ("total_count" in data and (type(total) is not int or total != len(items))
            or isinstance(links, dict) and links.get("next") is not None):
        raise ValueError
    rows = _rows(items)
    if not _complete(rows):
        raise ValueError
    return {"rows": rows, "names": sorted({name for _, name, _ in _models(items)})}


def snapshot(refresh, warn):
    return arena.cached_snapshot("OpenRouter", _fetch, valid_score, _complete, refresh, warn, _listed)
