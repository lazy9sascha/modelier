"""Plan tiers and policies for fictional models with fictional scores."""

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from modelier import arena, epoch, openrouter, plan
from modelier.policy import DOMAINS, TIERS, PolicyError, parse_policy
from modelier.route import select_route


TIME = "2030-01-01T00:00:00Z"
NOW = 1893499200
MARKER = "MARKER-TEXT"


def row(category, rank, value=1000, effort="high"):
    return dict(source="arena", name="Crown", effort=effort, metric="capability", category=category,
                value=value, low=value, high=value, rank=rank, published="2030-01-01", cost_usd=None)


def pair(code, work, value=1200, effort="high"):
    return [row("code", code, value, effort), row("work", work, value, effort)]


def code(value, rank=40, effort="high"):
    return [row("code", rank, value, effort)]


def index(rank):
    return dict(source="epoch", name="Crown", effort=None, metric="capabilities_index",
                category="overall", value=80, low=75, high=85, rank=rank, published=None, cost_usd=None)


def coding(rank, value=60):
    return dict(source="openrouter", name="Crown", effort=None, metric="coding_agent_index",
                category="code", value=value, low=None, high=None, rank=rank, published=None, cost_usd=None)


def model(name, vendor=None, pool=None, **fields):
    return dict(agent="orchard-cli", model=name, vendor=vendor or name, pool=pool or name, **fields)


def scored(entry, rows, ambiguous=False):
    matches = {}
    for source in ("arena", "epoch", "openrouter"):
        rated = any(r["source"] == source for r in rows)
        names = ["Crown-0101"] if ambiguous and source == "arena" else []
        matches[source] = {"status": "rated" if rated else "ambiguous" if names else "unrated",
                           "candidates": names}
    statuses = [match["status"] for match in matches.values()]
    status = "rated" if "rated" in statuses else "ambiguous" if "ambiguous" in statuses else "unrated"
    return dict(agent=entry["agent"], model=entry["model"], status=status, scores=rows, matches=matches)


def scores_file(models, checked=True):
    sources = {key: dict(module.SOURCE, fetched_at=TIME)
               for key, module in (("arena", arena), ("epoch", epoch), ("openrouter", openrouter))}
    return dict(schema=1, kind="scores", scored_at=TIME, sources=sources, versions_checked=checked,
                models=models)


def scan_file(efforts):
    models = [dict(id=name, label=None, default=False, efforts=values) for name, values in efforts.items()]
    return dict(schema=1, kind="scan", scanned_at=TIME, agents=[
        dict(agent="orchard-cli", status="ok", fetched_at=None, ignored=0, models=models)])


class PlanCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def file(self, data, name):
        path = self.folder / name
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return str(path)

    def files(self, models, checked=True, settings=None):
        """Write a models file and a scores file from (entry, rows) pairs."""
        data = {"schema": 1, "models": [entry for entry, _ in models]}
        if settings is not None:
            data["settings"] = settings
        rows = [scored(entry, rows) for entry, rows in models if rows is not None]
        return self.file(data, "models"), self.file(scores_file(rows, checked), "scores")

    def plan(self, *models, efforts=None, **options):
        files = self.files(models, **options)
        scan = None if efforts is None else self.file(scan_file(efforts), "scan")
        return plan.plan(*files, scan)


def by_name(result):
    return {m["model"]: m for m in result["models"]}


def tiers(result):
    return {name: [m["model"] for m in result["models"] if m["tier"] == name] for name in plan.TIERS}


def cell(result, task, domain="*"):
    return [(slot["route"].split("/", 1)[1], slot["rank"], slot.get("effort"))
            for slot in result["policy"]["cells"][task][domain]]


def about(result, name):
    return [w for w in result["warnings"] if w.startswith(f"orchard-cli/{name}:")]


class TierTests(PlanCase):
    def test_rank_and_value_limits(self):
        result = self.plan((model("ten"), pair(10, 10)), (model("code11"), pair(11, 10)),
                           (model("work11"), pair(10, 11)), (model("at"), code(1200)),
                           (model("below"), code(1199.99)))
        self.assertEqual(tiers(result), {"leader": ["ten"], "middle": ["code11", "work11", "at"],
                                         "lower": ["below"]})
        models = by_name(result)
        self.assertEqual(models["at"]["reason"], "code value 1200 or more")
        self.assertEqual(models["below"]["reason"], "no effort has a code value of 1200 or more")

    def test_efforts_do_not_mix(self):
        rows = [row("code", 1, 1200, "low"), row("work", 40, 1200, "low"),
                row("code", 40, 1200, "high"), row("work", 1, 1200, "high")]
        result = self.plan((model("split"), rows), (model("lead"), pair(1, 1)))
        self.assertEqual(by_name(result)["split"]["suggested"], "middle")

    def test_only_the_capability_metric(self):
        other = [dict(r, metric="task_outcome") for r in pair(1, 1)]
        result = self.plan((model("other"), other), (model("lead"), pair(1, 1)))
        self.assertEqual(by_name(result)["other"]["suggested"], "lower")

    def test_unrated_and_order_in_a_tier(self):
        result = self.plan(
            (model("none"), []), (model("lead"), pair(1, 1)), (model("small"), code(900)),
            (model("work"), [row("work", 1)]), (model("big"), code(1000)), (model("tie"), code(1000)),
            (model("strong"), code(1300)), (model("good"), code(1200)), (model("missing"), None))
        self.assertEqual(tiers(result), {"leader": ["lead"], "middle": ["strong", "good"],
                                         "lower": ["big", "tie", "small", "none", "work", "missing"]})
        models = by_name(result)
        self.assertEqual([n for n, m in models.items() if m["unrated"]], ["none", "work", "missing"])
        self.assertIn("orchard-cli/missing: is missing from the scores file", result["warnings"])

    def test_ambiguous_is_unrated(self):
        entries = [model("vague"), model("lead")]
        models = self.file({"schema": 1, "models": entries}, "models")
        rows = [scored(entries[0], [], ambiguous=True), scored(entries[1], pair(1, 1))]
        result = plan.plan(models, self.file(scores_file(rows), "scores"))
        vague = by_name(result)["vague"]
        self.assertEqual((vague["tier"], vague["unrated"], vague["reason"]),
                         ("lower", True, "no Arena code score, the Arena name is ambiguous"))

    def test_user_tier_wins_and_comes_first(self):
        result = self.plan((model("auto"), pair(1, 1)), (model("z", tier="leader"), []),
                           (model("a", tier="leader"), code(1200)),
                           (model("down", tier="lower"), pair(1, 1)))
        self.assertEqual(tiers(result), {"leader": ["z", "a", "auto"], "middle": [], "lower": ["down"]})
        models = by_name(result)
        self.assertEqual([(models[n]["decided_by"], models[n]["suggested"]) for n in ("z", "a", "auto", "down")],
                         [("user", "lower"), ("user", "middle"), ("score", "leader"), ("user", "leader")])

    def test_leaders_order_by_the_worse_rank_of_the_best_effort(self):
        result = self.plan((model("five"), pair(1, 5)),
                           (model("two"), pair(9, 9, effort="low") + pair(2, 2)),
                           (model("also"), pair(5, 1)))
        self.assertEqual(tiers(result)["leader"], ["two", "five", "also"])
        self.assertEqual(by_name(result)["two"]["arena"]["effort"], "high")

    def test_one_pool_for_two_leaders(self):
        result = self.plan((model("worse", pool="one"), pair(1, 9)), (model("better", pool="one"), pair(2, 2)),
                           (model("mid"), code(1200)))
        self.assertEqual(tiers(result), {"leader": ["better"], "middle": ["worse", "mid"], "lower": []})
        worse = by_name(result)["worse"]
        self.assertEqual((worse["suggested"], worse["decided_by"]), ("middle", "score"))
        self.assertEqual(worse["reason"], "its pool already has the leader orchard-cli/better")

    def test_one_vendor_for_two_leaders(self):
        # A second model of a vendor is not a leader, also in a different agent or pool.
        petit = model("petit", "Orchard"), pair(2, 2) + [index(3)]
        for entry, by in ((petit[0], "score"), (dict(petit[0], tier="middle"), "user")):
            result = self.plan((entry, petit[1]), (model("grand", "orchard"), pair(1, 1)),
                               (model("birch"), pair(3, 3)))
            self.assertEqual(tiers(result), {"leader": ["grand", "birch"], "middle": ["petit"], "lower": []})
            found = by_name(result)["petit"]
            self.assertEqual((found["suggested"], found["decided_by"]), ("middle", by))
            self.assertEqual(found["reviewers"], ["orchard-cli/birch"])
            self.assertNotIn("Epoch", str(result["warnings"]))
        self.assertEqual(by_name(self.plan(petit, (model("grand", "orchard"), pair(1, 1))))["petit"]["reason"],
                         "its vendor already has the leader orchard-cli/grand")
        result = self.plan((model("a", "orchard", tier="leader"), []), (model("b", "orchard", tier="leader"), []))
        self.assertEqual(tiers(result)["leader"], ["a", "b"])
        self.assertIn("orchard-cli/b: uses the same vendor as the leader orchard-cli/a", result["warnings"])

    def test_user_leaders_stay_in_one_pool(self):
        result = self.plan((model("score", pool="one"), pair(1, 1)),
                           (model("first", pool="one", tier="leader"), []),
                           (model("second", pool="one", tier="leader"), []))
        self.assertEqual(tiers(result), {"leader": ["first", "second"], "middle": ["score"], "lower": []})
        self.assertIn("orchard-cli/second: uses the same pool as the leader orchard-cli/first",
                      result["warnings"])

    def test_no_leader_and_no_model(self):
        for models in ([(model("mid"), code(1200))], [(model("lead", tier="middle"), pair(1, 1))]):
            with self.assertRaisesRegex(arena.ScoreError, "leader"):
                self.plan(*models)
        with self.assertRaisesRegex(arena.ScoreError, "needs a model"):
            self.plan()


class EffortTests(PlanCase):
    def test_lowest_effort_for_each_type_of_work(self):
        rows = (code(1200, effort="low") + pair(3, 3, effort="high") + pair(1, 1, effort="max")
                + code(1199.99, effort="minimal"))
        result = self.plan((model("lead"), rows))
        lead = by_name(result)["lead"]
        self.assertEqual((lead["effort"], lead["other_effort"]), ("high", "low"))
        self.assertEqual(cell(result, "frontier"), [("lead", 10, "high")])
        self.assertEqual(cell(result, "trivial", "review"), [("lead", 10, "high")])
        for task in ("trivial", "fast", "standard"):
            self.assertEqual(cell(result, task), [("lead", 10, "low")])

    def test_null_comes_last_and_is_not_written(self):
        result = self.plan((model("null"), pair(1, 1, effort=None)),
                           (model("both"), pair(2, 2, effort=None) + pair(2, 2, effort="medium")))
        self.assertEqual(cell(result, "frontier"), [("null", 10, None), ("both", 20, "medium")])
        self.assertNotIn("effort", result["policy"]["cells"]["frontier"]["*"][0])

    def test_no_effort_obeys_and_user_effort_wins(self):
        result = self.plan((model("poor", tier="leader"), code(900)),
                           (model("own", tier="leader", effort="custom"), pair(1, 1)))
        self.assertEqual(cell(result, "frontier"), [("poor", 10, None), ("own", 20, "custom")])
        self.assertEqual(cell(result, "standard"), [("poor", 10, None), ("own", 20, "custom")])

    def test_scan_limits_the_efforts(self):
        rows = pair(1, 1, effort="low") + pair(5, 5, effort="high")
        result = self.plan((model("lead"), rows), efforts={"lead": ["high"]})
        self.assertEqual(cell(result, "frontier"), [("lead", 10, "high")])
        self.assertEqual(by_name(result)["lead"]["arena"]["code_rank"], 5)
        # A row without an effort stays. A row outside the list does not count for the tier.
        result = self.plan((model("lead"), pair(1, 1, effort=None)), (model("cut"), pair(1, 1, effort="max")),
                           efforts={"lead": ["high"], "cut": ["high"]})
        self.assertEqual(tiers(result), {"leader": ["lead"], "middle": [], "lower": ["cut"]})
        self.assertTrue(by_name(result)["cut"]["unrated"])

    def test_unknown_and_empty_lists(self):
        rows = pair(1, 1, effort="low")
        result = self.plan((model("lead"), rows), efforts={"lead": None})
        self.assertEqual(cell(result, "frontier"), [("lead", 10, "low")])
        result = self.plan((model("lead"), rows), efforts={"lead": []})
        self.assertEqual(cell(result, "frontier"), [("lead", 10, None)])

    def test_user_effort_outside_the_list_and_missing_model(self):
        result = self.plan((model("lead", effort=MARKER), pair(1, 1)), (model("gone"), code(1200)),
                           efforts={"lead": []})
        self.assertEqual(cell(result, "frontier"), [("lead", 10, MARKER)])
        self.assertIn("orchard-cli/lead: the effort of the models file is not in the list of the scan",
                      result["warnings"])
        self.assertIn("orchard-cli/gone: is missing from the scan", result["warnings"])
        self.assertEqual(tiers(result)["middle"], ["gone"])
        self.assertNotIn(MARKER, str(result["warnings"]))


    def test_costly_efforts_are_not_selected(self):
        for costly in ("xhigh", "max"):
            entries = ((model("lead"), pair(1, 1, effort=costly)),
                       (model("mid"), code(1200, effort=costly)))
            for efforts, written in ((None, None), (["low", "high", costly], "high"),
                                     (["low", costly], None), ([], None)):
                scan = None if efforts is None else {"lead": efforts, "mid": efforts}
                with self.subTest(costly, efforts=efforts):
                    result = self.plan(*entries, efforts=scan)
                    self.assertEqual(tiers(result), {"leader": ["lead"], "middle": ["mid"], "lower": []})
                    self.assertEqual(cell(result, "frontier"), [("lead", 10, written)])
                    self.assertEqual(cell(result, "standard"), [("mid", 10, written), ("lead", 70, written)])
                    for one in result["models"]:
                        self.assertEqual(
                            (one["effort"], one["score_effort"], one["other_effort"], one["other_score_effort"]),
                            (written, costly, written, costly))
                    text = [line for line in plan.lines(result) if "orchard-cli/lead: effort" in line]
                    self.assertIn(f"effort {written or '-'} (score from {costly});", text[0])

    def test_costly_effort_for_leader_work_only(self):
        rows = code(1200, effort="low") + pair(1, 1, effort="max")
        result = self.plan((model("lead"), rows), efforts={"lead": ["low", "high", "max"]})
        lead = by_name(result)["lead"]
        self.assertEqual((lead["effort"], lead["score_effort"]), ("high", "max"))
        self.assertEqual((lead["other_effort"], lead["other_score_effort"]), ("low", None))
        self.assertIn("effort high (score from max) (other work low);", "\n".join(plan.lines(result)))

    def test_costly_effort_of_a_demoted_leader(self):
        rows = code(1200, effort="low") + pair(2, 2, effort="max")
        result = self.plan((model("first", pool="one"), pair(1, 1)), (model("next", pool="one"), rows))
        demoted = by_name(result)["next"]
        self.assertEqual((demoted["tier"], demoted["effort"], demoted["score_effort"]), ("middle", "low", None))

    def test_user_can_give_a_costly_effort(self):
        for costly in ("xhigh", "max"):
            result = self.plan((model("lead", effort=costly), pair(1, 1, effort="max")))
            lead = by_name(result)["lead"]
            self.assertEqual(cell(result, "frontier"), [("lead", 10, costly)])
            self.assertEqual((lead["score_effort"], lead["other_score_effort"]), (None, None))


class TiedRowTests(PlanCase):
    def both_orders(self, rows, **options):
        first, second = (self.plan((model("top", tier="leader"), pair(1, 1)), (model("crown"), order),
                                   **options) for order in (rows, rows[::-1]))
        for result in (first, second):
            del result["planned_at"]
        self.assertEqual(first, second)
        return by_name(first)["crown"]

    def test_equal_ranks_keep_the_higher_value(self):
        older, newer = code(1199, rank=20, effort="low")[0], code(1200, rank=20, effort="low")[0]
        crown = self.both_orders([older, dict(newer, published="2030-01-02")])
        self.assertEqual((crown["tier"], crown["effort"], crown["arena"]["code"]), ("middle", "low", 1200))

    def test_best_rank_and_best_value_of_different_rows(self):
        rows = code(1000, rank=5) + code(1200, rank=30) + [row("work", 40), row("work", 5)]
        crown = self.both_orders(rows)
        self.assertEqual(crown["suggested"], "leader")
        self.assertEqual(crown["arena"], {"effort": "high", "code_rank": 5, "work_rank": 5, "code": 1200})

    def test_equal_epoch_ranks(self):
        crown = self.both_orders([index(3), dict(index(3), value=90, high=95)])
        self.assertEqual(crown["epoch"], {"value": 90, "rank": 3})


class NoArenaTests(PlanCase):
    WARNING = "the scores file has no Arena data: run score again later"

    def epoch_only(self, *models):
        files = self.files(models)
        data = json.loads(Path(files[1]).read_text())
        del data["sources"]["arena"]
        self.file(data, "scores")
        return plan.plan(*files)

    def test_one_warning_and_the_reason_of_unrated(self):
        result = self.epoch_only((model("top", tier="leader"), [index(1)]), (model("plain"), [index(2)]))
        self.assertEqual(result["warnings"].count(self.WARNING), 1)
        models = by_name(result)
        self.assertEqual(models["top"]["reason"], "the models file gives this tier; no Arena code score")
        self.assertEqual(models["plain"]["reason"], "no Arena code score")
        self.assertNotIn(self.WARNING, self.plan((model("lead"), pair(1, 1)))["warnings"])

    def test_the_error_gives_the_missing_data_first(self):
        with self.assertRaises(arena.ScoreError) as error:
            self.epoch_only((model("plain"), [index(2)]))
        self.assertTrue(str(error.exception).startswith(self.WARNING + "; no model is in the leader tier"))
        with self.assertRaisesRegex(arena.ScoreError, "^no model is in the leader tier"):
            self.plan((model("mid"), code(1200)))


class PolicyTests(PlanCase):
    def test_cells_and_ranks(self):
        result = self.plan((model("l1"), pair(1, 1)), (model("l2"), pair(2, 2)),
                           (model("m1"), code(1200)), (model("s1"), code(900)), (model("s2"), code(800)),
                           (model("s3"), code(700)))
        small = [("s1", 10, None), ("s2", 20, None), ("s3", 30, None), ("m1", 90, "high")]
        leaders = [("l1", 10, "high"), ("l2", 20, "high")]
        self.assertEqual(cell(result, "trivial"), small)
        self.assertEqual(cell(result, "fast"), small)
        self.assertEqual(cell(result, "standard"), [("m1", 10, "high"), ("l1", 70, "high"), ("l2", 80, "high")])
        self.assertEqual(cell(result, "frontier"), leaders)
        for task in TIERS:
            self.assertEqual(cell(result, task, "review"), leaders)
        self.assertEqual(set(result["policy"]["routes"]["orchard-cli/l1"]),
                         {"agent", "model", "vendor", "pool"})
        self.assertNotIn("value", json.dumps(result["policy"]))

    def test_empty_groups(self):
        result = self.plan((model("lead"), pair(1, 1)), (model("mid"), code(1200)))
        self.assertEqual(cell(result, "trivial"), [("mid", 10, "high")])
        result = self.plan((model("lead"), pair(1, 1)), (model("low"), code(900)))
        self.assertEqual(cell(result, "fast"), [("low", 10, None), ("lead", 70, "high")])
        self.assertEqual(cell(result, "standard"), [("lead", 10, "high")])

    def test_maximum_rank(self):
        lower = [(model(f"s{i}"), code(900)) for i in range(101)]
        result = self.plan((model("lead"), pair(1, 1)), *lower)
        self.assertEqual([slot[1] for slot in cell(result, "trivial")[-4:]], [990, 1000, 1000, 1000])

    def test_settings(self):
        settings = {"quiet_hours": [0, 8], "pools": {"lead": {"vetoed_by": "low"}}}
        result = self.plan((model("lead"), pair(1, 1)), (model("low"), code(900)), settings=settings)
        self.assertEqual(result["policy"]["settings"],
                         {"quiet_hours": [0, 8], "pools": {"lead": {"vetoed_by": "low"}, "low": {}}})
        parse_policy(result["policy"])
        for bad, field in [({"pools": {"lead": {"vetoed_by": "absent"}}}, "settings.pools.lead.vetoed_by"),
                           ({"timezone": MARKER}, "settings.timezone"), (None, "settings"),
                           ({"pools": []}, "settings.pools"), ({"extra": 1}, "settings.extra")]:
            files = self.files([(model("lead"), pair(1, 1))])
            self.file({"schema": 1, "settings": bad, "models": [model("lead")]}, "models")
            with self.subTest(bad), self.assertRaises(PolicyError) as error:
                plan.plan(*files)
            self.assertIn(field, str(error.exception))
            self.assertNotIn(MARKER, str(error.exception))

    def test_vendor_pool_and_route_name(self):
        for key in ("vendor", "pool"):
            entry = model("two")
            del entry[key]
            with self.assertRaisesRegex(arena.ScoreError, rf"models\[1\]\.{key}"):
                self.plan((model("one"), pair(1, 1)), (entry, None))
        with self.assertRaisesRegex(arena.ScoreError, r"models\[1\].*models\[0\]: a/b/c"):
            self.plan((dict(model("c"), agent="a/b"), pair(1, 1)), (dict(model("b/c"), agent="a"), None))

    def test_reviewer_never_has_the_vendor_of_the_author(self):
        result = self.plan(
            (model("l1", "Orchard"), pair(1, 1)), (model("l2", "press"), pair(2, 2)),
            (model("m1", "orchard"), code(1200)), (model("m2", "cellar"), code(1290)),
            (model("s1", "PRESS"), code(900)))
        policy = parse_policy(result["policy"])
        readings = [{"pool": name, "window": "weekly", "used_pct": 10, "window_minutes": 10080,
                     "reset_ts": NOW + 4 * 86400, "observed_ts": NOW - 60}
                    for name in policy["settings"]["pools"]]
        for author in result["models"]:
            vendor = author["vendor"].casefold()
            for task in TIERS:
                for domain in DOMAINS:
                    answer = select_route(policy, task, domain, readings, NOW,
                                          exclude_vendors=[author["vendor"]])
                    chosen = [answer["primary"], *answer["alternatives"]]
                    self.assertNotIn(vendor, [r["vendor"].casefold() for r in chosen if r])
                    if domain == "review":
                        self.assertEqual({r["route"] for r in chosen}, set(author["reviewers"]))


class WarningTests(PlanCase):
    def test_reviewers(self):
        result = self.plan((model("l1", "a"), pair(1, 1)), (model("l2", "b"), pair(2, 2)),
                           (model("by-c", "c"), code(1200)), (model("by-a", "A"), code(1250)))
        models = by_name(result)
        self.assertEqual(models["by-c"]["reviewers"], ["orchard-cli/l1", "orchard-cli/l2"])
        self.assertEqual(models["by-a"]["reviewers"], ["orchard-cli/l2"])
        self.assertEqual(about(result, "by-c"), [])
        self.assertEqual(about(result, "by-a"), [
            "orchard-cli/by-a: high-risk changes do not have two reviewers from two vendors"])
        result = self.plan((model("lead", "a"), pair(1, 1)))
        self.assertEqual(by_name(result)["lead"]["reviewers"], [])
        self.assertIn("has no reviewer", about(result, "lead")[0])

    def test_shared_pools_and_one_vendor(self):
        result = self.plan((model("lead", "a", "one"), pair(1, 1)), (model("m1", "b", "one"), code(1200)),
                           (model("m2", "B", "two"), code(1250)), (model("s1", "c"), code(900)))
        self.assertEqual(result["pools"]["one"], {"shared": True, "models": [
            {"route": "orchard-cli/lead", "tier": "leader"}, {"route": "orchard-cli/m1", "tier": "middle"}]})
        self.assertFalse(result["pools"]["two"]["shared"])
        self.assertIn("all models of the middle tier have one vendor", result["warnings"])
        self.assertNotIn("leader tier", str(result["warnings"]))
        self.assertNotIn("lower tier", str(result["warnings"]))

    def test_epoch_never_changes_a_tier(self):
        result = self.plan(
            (model("far"), pair(1, 1) + [index(21)]), (model("near"), pair(2, 2) + [index(20)]),
            (model("user", tier="leader"), [index(50)]), (model("top"), code(1200) + [index(10)]),
            (model("next"), code(1200) + [index(11)]))
        self.assertEqual([w for w in result["warnings"] if "Epoch" in w], [
            "orchard-cli/far: is a leader from Arena, but its Epoch rank is 21",
            "orchard-cli/top: is not a leader, but its Epoch rank is 10"])
        self.assertEqual(tiers(result)["leader"], ["user", "far", "near"])
        self.assertEqual(by_name(result)["far"]["epoch"], {"value": 80, "rank": 21})

    def test_coding_agent_index_never_changes_a_tier(self):
        result = self.plan(
            (model("far"), pair(1, 1) + [coding(21)]), (model("near"), pair(2, 2) + [coding(20)]),
            (model("user", tier="leader"), [coding(50)]), (model("top"), code(1200) + [coding(10)]),
            (model("next"), code(1200) + [coding(11)]))
        self.assertEqual(result["warnings"][-2:], [
            "orchard-cli/far: is a leader from Arena, but its coding agent rank is 21",
            "orchard-cli/top: is not a leader, but its coding agent rank is 10"])
        self.assertNotIn("Epoch", str(result["warnings"]))
        self.assertEqual(tiers(result), {"leader": ["user", "far", "near"], "middle": ["top", "next"],
                                         "lower": []})

    def test_coding_agent_field_and_text(self):
        result = self.plan((model("lead"), pair(1, 1) + [index(3), coding(4, 0), coding(9, 0)]),
                           (model("bare"), code(1200)))
        models = by_name(result)
        self.assertEqual(models["lead"]["coding_agent"], {"value": 0, "rank": 4})
        self.assertIsNone(models["bare"]["coding_agent"])
        text = list(plan.lines(result))
        self.assertIn("; Epoch 80.00 (rank 3); coding agent 0.00 (rank 4); by score", text[1])
        self.assertIn("; Epoch -; coding agent -; by score", text[3])
        self.assertTrue(text[-1].startswith("Artificial Analysis (https://artificialanalysis.ai) "))

    def test_versions_not_checked(self):
        warning = "versions not checked: make the scores again with score --scan"
        self.assertIn(warning, self.plan((model("lead"), pair(1, 1)), checked=False)["warnings"])
        self.assertNotIn(warning, self.plan((model("lead"), pair(1, 1)))["warnings"])


class WriteTests(PlanCase):
    def setUp(self):
        super().setUp()
        self.target = self.folder / "policy.json"

    def test_new_file_only(self):
        plan.write_policy(str(self.target), {"schema": 1})
        self.assertEqual(json.loads(self.target.read_text()), {"schema": 1})
        with self.assertRaisesRegex(arena.ScoreError, "give a new name"):
            plan.write_policy(str(self.target), {"schema": 2})
        self.assertEqual(json.loads(self.target.read_text()), {"schema": 1})
        self.assertEqual(list(self.folder.iterdir()), [self.target])

    def test_symbolic_link(self):
        other = self.folder / "other"
        for content in (None, "old"):
            if content:
                other.write_text(content)
            self.target.symlink_to(other)
            with self.assertRaisesRegex(arena.ScoreError, "give a new name"):
                plan.write_policy(str(self.target), {})
            self.assertTrue(self.target.is_symlink())
            self.assertEqual(other.read_text() if other.exists() else None, content)
            self.target.unlink()

    def test_two_writers(self):
        results, barrier = [], threading.Barrier(8)
        link = os.link

        def together(*arguments):
            barrier.wait()
            link(*arguments)

        def write(number):
            try:
                plan.write_policy(str(self.target), {"writer": number})
                results.append(number)
            except arena.ScoreError:
                pass

        with patch.object(plan.os, "link", together):
            threads = [threading.Thread(target=write, args=(n,)) for n in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(len(results), 1)
        self.assertEqual(json.loads(self.target.read_text()), {"writer": results[0]})
        self.assertEqual(list(self.folder.iterdir()), [self.target])

    def test_a_failure_leaves_no_file(self):
        for place, name in ((plan.os, "link"), (arena.json, "dump")):
            with patch.object(place, name, side_effect=OSError(MARKER)), \
                    self.assertRaisesRegex(arena.ScoreError, "cannot write the policy"):
                plan.write_policy(str(self.target), {})
            self.assertEqual(list(self.folder.iterdir()), [])
        with self.assertRaisesRegex(arena.ScoreError, "cannot write the policy"):
            plan.write_policy(str(self.folder / "absent" / "policy"), {})


if __name__ == "__main__":
    unittest.main()
