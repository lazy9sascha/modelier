"""Put each approved model in a tier and write a policy. docs/CONTRACT.md has the rules."""

import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import arena
from .arena import EFFORTS, ScoreError
from .policy import TIERS as TASKS, parse_policy, vendor_key
from .scan import _utc
from .score import TIERS, _catalog, best, credits, load_scores, read_models


_LEADER_RANK = 10
_MIDDLE_VALUE = 1200
_INDEX_LOW = 20
_STEP = 10
_GAP = 60
_MAX_RANK = 1000
_COSTLY = ("xhigh", "max")  # the plan never selects these efforts
_NO_ARENA = "the scores file has no Arena data: run score again later"


def _capability(scores, allowed):
    """Return {effort: {category: {rank, value}}} of the Arena capability rows, lowest effort first.

    Rows with one effort and category give their best rank and best value, in any order.
    """
    table = {}
    for row in scores:
        effort = row["effort"]
        if (row["source"] != "arena" or row["metric"] != "capability"
                or allowed and effort is not None and effort not in allowed):
            continue
        rows = table.setdefault(effort, {})
        old = rows.get(row["category"], row)
        rows[row["category"]] = {"rank": min(old["rank"], row["rank"]),
                                 "value": max(old["value"], row["value"])}
    return {effort: table[effort] for effort in (*EFFORTS, None) if effort in table}


def _leads(rows):
    return all(c in rows and rows[c]["rank"] <= _LEADER_RANK for c in ("code", "work"))


def _works(rows):
    return "code" in rows and rows["code"]["value"] >= _MIDDLE_VALUE


def _index(scores, metric):
    """Return the value and the rank of an index that is not from Arena, or None."""
    row = best(scores, metric)
    return row and {"value": row["value"], "rank": row["rank"]}


def _best(efforts, tier):
    """Return the Arena numbers of the effort that the order of a tier compares."""
    coded = [(effort, rows) for effort, rows in efforts.items() if "code" in rows]
    if not coded:
        return None
    ranked = [(effort, rows) for effort, rows in coded if "work" in rows]
    if tier == "leader" and ranked:
        effort, rows = min(ranked, key=lambda item: max(item[1]["code"]["rank"], item[1]["work"]["rank"]))
    else:
        effort, rows = max(coded, key=lambda item: item[1]["code"]["value"])
    return dict(effort=effort, code_rank=rows["code"]["rank"], code=rows["code"]["value"],
                work_rank=rows["work"]["rank"] if "work" in rows else None)


def _order(model):
    """Models from the user keep the order of the file. The sort is stable for all ties."""
    if model["decided_by"] == "user":
        return 0, 0
    best = model["arena"]
    if best is None:
        return 1, math.inf
    if model["tier"] == "leader":
        return 1, max(best["code_rank"], best["work_rank"])
    return 1, -best["code"]


def _model(entry, scored, listed, warnings):
    """Return the tier that one entry gets before the check for equal pools."""
    route = f"{entry['agent']}/{entry['model']}"
    allowed = None if listed is None else listed["efforts"]
    user = entry.get("effort")
    if user is not None and allowed is not None and user not in allowed:
        warnings.append(f"{route}: the effort of the models file is not in the list of the scan")
    scores = scored["scores"] if scored else []
    efforts = _capability(scores, allowed)
    coded = any("code" in rows for rows in efforts.values())
    if any(map(_leads, efforts.values())):
        suggested, reason = "leader", "rank 10 or better in code and work"
    elif any(map(_works, efforts.values())):
        suggested, reason = "middle", f"code value {_MIDDLE_VALUE} or more"
    else:
        suggested, reason = "lower", f"no effort has a code value of {_MIDDLE_VALUE} or more"
        if not coded:
            reason = "no Arena code score"
            if scored and scored["matches"]["arena"]["status"] == "ambiguous":
                reason += ", the Arena name is ambiguous"
    tier = entry.get("tier", suggested)
    decided_by = "user" if "tier" in entry else "score"
    if decided_by == "user":
        note = "the models file gives this tier"
        reason = note if coded else f"{note}; {reason}"

    def effort(rule):
        """Return the effort to write, and the costly effort of the score that it replaces."""
        if user is not None:
            return user, None
        name = next((name for name, rows in efforts.items() if rule(rows)), None)
        if name in _COSTLY:
            return "high" if allowed and "high" in allowed else None, name
        return None if allowed == [] else name, None

    other = effort(_works)
    own = effort(_leads) if tier == "leader" else other
    return dict(route=route, agent=entry["agent"], model=entry["model"], vendor=entry["vendor"],
                pool=entry["pool"], tier=tier, decided_by=decided_by, suggested=suggested,
                reason=reason, unrated=not coded, effort=own[0], score_effort=own[1],
                other_effort=other[0], other_score_effort=other[1],
                arena=_best(efforts, tier), efforts=efforts,
                epoch=_index(scores, "capabilities_index"),
                coding_agent=_index(scores, "coding_agent_index"))


def _single_leaders(models, warnings):
    """Keep one leader from the score for each vendor and each pool. Leaders from the user all stay."""
    vendors, pools = {}, {}

    def conflict(model):
        for kind, owners, key in (("vendor", vendors, vendor_key(model["vendor"])),
                                  ("pool", pools, model["pool"])):
            if owners.get(key, model["route"]) != model["route"]:
                return kind, owners[key]
        return None

    for model in sorted((m for m in models if m["tier"] == "leader"), key=_order):
        found = conflict(model)
        if found and model["decided_by"] == "score":
            model.update(tier="middle", reason="its {} already has the leader {}".format(*found),
                         effort=model["other_effort"], score_effort=model["other_score_effort"],
                         arena=_best(model["efforts"], "middle"))
            continue
        if found:
            warnings.append("{}: uses the same {} as the leader {}".format(model["route"], *found))
        vendors.setdefault(vendor_key(model["vendor"]), model["route"])
        pools.setdefault(model["pool"], model["route"])
    for model in models:
        if model["tier"] != "leader" and model["suggested"] == "leader" and conflict(model):
            model["suggested"] = "middle"


def _cell(groups, effort):
    slots, rank = [], 0
    for group in groups:
        if slots:
            rank += _GAP - _STEP
        for model in group:
            rank += _STEP
            slot = {"route": model["route"], "rank": min(rank, _MAX_RANK)}
            if model[effort] is not None:
                slot["effort"] = model[effort]
            slots.append(slot)
    return slots


def _policy(settings, models, tiers):
    leaders, middle, lower = (tiers[name] for name in TIERS)
    # Only leaders are in review and frontier cells. Their effort is the effort for leader work.
    review = _cell([leaders], "effort")
    small = _cell([lower, middle or leaders], "other_effort")
    main = {"trivial": small, "fast": small, "standard": _cell([middle, leaders], "other_effort"),
            "frontier": review}
    return {"schema": 1, "settings": settings,
            "routes": {m["route"]: {key: m[key] for key in ("agent", "model", "vendor", "pool")}
                       for m in models},
            "cells": {task: {"*": main[task], "review": review} for task in TASKS}}


def _review(models, leaders, warnings):
    for model in models:
        vendor = vendor_key(model["vendor"])
        others = [leader for leader in leaders if vendor_key(leader["vendor"]) != vendor]
        model["reviewers"] = [leader["route"] for leader in others]
        if not others:
            warnings.append(f"{model['route']}: has no reviewer from a different vendor, "
                            "so high-risk changes do not have two reviewers")
        elif len({vendor_key(leader["vendor"]) for leader in others}) < 2:
            warnings.append(f"{model['route']}: high-risk changes do not have two reviewers "
                            "from two vendors")


def _second_opinion(models, key, name, led, warnings):
    """Warn when an index and the tier do not agree. An index never changes a tier."""
    for model in models:
        if model[key] is None:
            continue
        rank = model[key]["rank"]
        if model["tier"] == "leader" and model["decided_by"] == "score" and rank > _INDEX_LOW:
            warnings.append(f"{model['route']}: is a leader from Arena, but its {name} rank is {rank}")
        elif vendor_key(model["vendor"]) not in led and rank <= _LEADER_RANK:
            warnings.append(f"{model['route']}: is not a leader, but its {name} rank is {rank}")


def plan(models_file, scores_file, scan_file=None):
    """Return the result of the plan command. It reads files only."""
    data = read_models(models_file)
    entries = data["models"]
    if not entries:
        raise ScoreError("models: the plan needs a model")
    names = {}
    for index, entry in enumerate(entries):
        for key in ("vendor", "pool"):
            if key not in entry:
                raise ScoreError(f"models[{index}].{key}: is a required field")
        route = f"{entry['agent']}/{entry['model']}"
        first = names.setdefault(route, index)
        if first != index:
            raise ScoreError(f"models[{index}]: has the same route name as models[{first}]: {route}")
    scores = load_scores(scores_file)
    scored = {(m["agent"], m["model"]): m for m in scores["models"]}
    catalog = None if scan_file is None else _catalog(scan_file)
    warnings = []
    no_arena = "arena" not in scores["sources"]
    if no_arena:
        warnings.append(_NO_ARENA)
    if not scores["versions_checked"]:
        warnings.append("versions not checked: make the scores again with score --scan")
    models = []
    for entry in entries:
        pair = entry["agent"], entry["model"]
        listed = None if catalog is None else catalog.get(pair)
        route = f"{entry['agent']}/{entry['model']}"
        if catalog is not None and listed is None:
            warnings.append(f"{route}: is missing from the scan")
        if pair not in scored:
            warnings.append(f"{route}: is missing from the scores file")
        models.append(_model(entry, scored.get(pair), listed, warnings))
    _single_leaders(models, warnings)
    tiers = {name: sorted((m for m in models if m["tier"] == name), key=_order) for name in TIERS}
    if not tiers["leader"]:
        cause = f"{_NO_ARENA}; " if no_arena else ""
        raise ScoreError(f"{cause}no model is in the leader tier: give one entry the tier leader")
    models = [model for name in TIERS for model in tiers[name]]
    pools = {}
    for model in models:
        del model["efforts"]
        pool = pools.setdefault(model["pool"], {"models": []})
        pool["models"].append({"route": model["route"], "tier": model["tier"]})
    for pool in pools.values():
        pool["shared"] = len({m["tier"] for m in pool["models"]}) > 1
    for name, group in tiers.items():
        if len(group) > 1 and len({vendor_key(m["vendor"]) for m in group}) == 1:
            warnings.append(f"all models of the {name} tier have one vendor")
    _review(models, tiers["leader"], warnings)
    led = {vendor_key(m["vendor"]) for m in tiers["leader"]}
    _second_opinion(models, "epoch", "Epoch", led, warnings)
    _second_opinion(models, "coding_agent", "coding agent", led, warnings)
    policy = _policy(data["settings"], models, tiers)
    parse_policy(policy)
    return dict(schema=1, kind="plan", planned_at=_utc(datetime.now(timezone.utc)), models=models,
                pools=pools, warnings=warnings, sources=scores["sources"], policy=policy)


def _effort(effort, score_effort):
    return (effort or "-") + (f" (score from {score_effort})" if score_effort else "")


def _shown(index):
    return f"{index['value']:.2f} (rank {index['rank']})" if index else "-"


def _line(model):
    effort = _effort(model["effort"], model["score_effort"])
    other = _effort(model["other_effort"], model["other_score_effort"])
    if other != effort:
        effort += f" (other work {other})"
    best = model["arena"]
    numbers = "Arena -"
    if best:
        work = "-" if best["work_rank"] is None else best["work_rank"]
        numbers = (f"Arena {best['effort'] or 'unspecified'}: code rank {best['code_rank']}, "
                   f"work rank {work}, code {best['code']:.2f}")
    mark = ", unrated" if model["unrated"] else ""
    return (f"  {model['route']}: effort {effort}; {numbers}; Epoch {_shown(model['epoch'])}; "
            f"coding agent {_shown(model['coding_agent'])}; "
            f"by {model['decided_by']} (score suggests {model['suggested']}){mark}: {model['reason']}")


def lines(result):
    """Yield the text output. The policy is not in it."""
    models = result["models"]
    for name in TIERS:
        yield f"{name}:"
        yield from (_line(model) for model in models if model["tier"] == name)
    yield "reviewers:"
    for model in models:
        yield f"  {model['route']}: {', '.join(model['reviewers']) or '-'}"
    yield "shared pools:"
    for name, pool in result["pools"].items():
        if pool["shared"]:
            used = ", ".join(f"{m['route']} ({m['tier']})" for m in pool["models"])
            yield f"  {name}: {used}"
    for warning in result["warnings"]:
        yield f"warning: {warning}"
    yield from credits(result["sources"])


def write_policy(filename, policy):
    """Make a new file only. A hard link is atomic and never replaces a file."""
    path = Path(filename)
    try:
        with tempfile.TemporaryDirectory(dir=path.parent) as folder:
            complete = Path(folder) / "policy"
            arena.write_json(complete, policy)
            os.link(complete, path)
    except FileExistsError:
        raise ScoreError("--out: the file exists, give a new name") from None
    except (OSError, ValueError, RecursionError):
        raise ScoreError("--out: cannot write the policy") from None
