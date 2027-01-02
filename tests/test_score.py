"""Score approved fictional models against a local imitation of the score sources."""

import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from modelier import arena, epoch, openrouter, score
from modelier.policy import PolicyError
from test_epoch import Response

EXAMPLE = Path(__file__).parents[1] / "examples" / "models.json"
ENTRY = {"agent": "orchard-cli", "model": "crown-2-1"}


def item(name="Crown 2.1 (High)", **fields):
    row = dict(model_name=name, category="code", rank=2, leaderboard_publish_date="2030-01-01",
               index_score=81, index_score_ci_lower=77, index_score_ci_upper=85,
               score=0.5, score_ci_lower=0.3, score_ci_upper=0.7)
    row.update(fields)
    return {"row": row}


def page(*rows):
    return {"rows": list(rows), "num_rows_total": len(rows)}


class Names(unittest.TestCase):
    def test_example(self):
        first, second = score.load_models(EXAMPLE)
        self.assertEqual(first, dict(ENTRY, vendor="orchard", pool="orchard", tier="leader", effort="high"))
        self.assertEqual((second["vendor"], second["pool"]), ("press", "press"))
        self.assertEqual(second["names"], {"arena": "Sprout-20300101", "epoch": "Sprout 0101",
                                           "openrouter": "sprout-0101"})
        settings = score.read_models(EXAMPLE)["settings"]
        self.assertEqual(settings["pools"], {"orchard": {}, "press": {"never_expiring": True}})

    def test_plan_fields_are_checked_and_not_used(self):
        fields = dict(vendor="a b", pool="one", tier="lower", effort="any")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "models"

            def load(entry, **top):
                path.write_text(json.dumps(dict(schema=1, models=[entry], **top)))
                return score.load_models(path)

            entry = dict(ENTRY, **fields)
            self.assertEqual(load(entry, settings={"pools": {"one": {"vetoed_by": "two"}, "two": {}}}), [entry])
            self.assertEqual(score._entry(entry, {}, None), score._entry(ENTRY, {}, None))
            for key, value in [("vendor", " "), ("vendor", 1), ("pool", ""), ("pool", []),
                               ("tier", "top"), ("tier", None), ("effort", 2), ("effort", None)]:
                with self.subTest(key=key, value=value), self.assertRaises(arena.ScoreError) as err:
                    load(dict(ENTRY, **{key: value}))
                self.assertIn(f"models[0].{key}", str(err.exception))
            with self.assertRaisesRegex(PolicyError, "settings.thresholds.amber"):
                load(ENTRY, settings={"thresholds": {"amber": 90}})

    def test_strict(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "models"
            for data, field in [
                ({"schema": True, "models": []}, "schema"),
                ({"schema": 1, "models": [], "extra": 3}, "extra"),
                ({"schema": 1, "models": {}}, "models"),
                ([ENTRY, ENTRY], "models[1]"),
                ([dict(ENTRY, extra=True)], "models[0].extra"),
                ([dict(ENTRY, agent=1)], "models[0].agent"),
                ([dict(ENTRY, model="bad id")], "models[0].model"),
                ([dict(ENTRY, names={"epoch": " "})], "models[0].names.epoch"),
                ([dict(ENTRY, names=None)], "models[0].names"),
                ([dict(ENTRY, names={"x": "y"})], "models[0].names.x"),
                ([dict(ENTRY, names={"arena": "a" * 201})], "models[0].names.arena"),
                ('{"schema":1,"schema":1,"models":[]}', "schema"),
                ('{"schema":1,"models":[{"agent":"a","model":"b","names":'
                 '{"arena":"x","arena":"y"}}]}', "models[0].names.arena"),
            ]:
                if isinstance(data, list):
                    data = {"schema": 1, "models": data}
                path.write_text(data if isinstance(data, str) else json.dumps(data))
                with self.subTest(data=data), self.assertRaises((PolicyError, arena.ScoreError)) as err:
                    score.load_models(path)
                self.assertIn(field, str(err.exception))

    def test_effort_suffix(self):
        for effort in ("none", "minimal", "low", "medium", "high", "xhigh", "max"):
            row = arena._score(item(f"Pear (Pro) ({effort.upper()})"), "capability")
            self.assertEqual((row["name"], row["effort"]), ("Pear (Pro)", effort))
        for name in ("Pear (Pro)", "Pear (High) extra", "Pear"):
            row = arena._score(item(name), "capability")
            self.assertEqual((row["name"], row["effort"]), (name, None))

    def test_versions(self):
        rows = [arena._score(item(), "capability")]
        for label in (None, "Crown", "Crown 2.1", "Store 8 / Orchard 4 / Crown 2.1"):
            self.assertEqual(score._match(ENTRY, rows, label)["scores"], rows)
        for label in ("Crown 2.2", "Crown 2.1-20300101", "Crown 2-1", "Store 2.1 / Crown 3"):
            result = score._match(ENTRY, rows, label)
            self.assertEqual((result["status"], result["candidates"], result["scores"]),
                             ("ambiguous", ["Crown 2.1"], []))
        alias = dict(ENTRY, names={"arena": "Crown 2.1"})
        self.assertEqual(score._match(alias, rows, "Crown 3")["scores"], rows)
        for label in ("Crown 2.1", "Crown 2-1"):
            dashed = [arena._score(item("Crown 2-1"), "capability")]
            self.assertEqual(score._match(ENTRY, dashed, label)["scores"], dashed)
        self.assertTrue(score._different_version("Pear 4.1", "Pear 4"))
        self.assertTrue(score._different_version("Pear 4", "Pear"))
        self.assertFalse(score._different_version("Pear 4.1.3", "Pear 4-1-3"))

    def test_builds_and_aliases(self):
        rows = [arena._score(item(name), "capability") for name in
                ("Crown 2.1 (High)", "Crown_2.1 (low)", "Crown-2-1-20300101", "Crown 2.1-0101")]
        match = score._match(dict(ENTRY, model="a/b/CROWN_2.1"), rows[:2])
        self.assertEqual([r["effort"] for r in match["scores"]], ["high", "low"])
        for subset in (rows, rows[2:3]):
            result = score._match(ENTRY, subset)
            self.assertEqual((result["status"], result["scores"]), ("ambiguous", []))
            self.assertEqual(result["candidates"], sorted(r["name"] for r in subset))
        self.assertEqual(score._match(dict(ENTRY, model="crown-2-1-free"), rows)["status"], "unrated")
        for alias, expected in (("missing", []), ("Crown-2-1", rows[:2]), ("Crown 2.1-0101", rows[-1:])):
            self.assertEqual(score._match(dict(ENTRY, names={"arena": alias}), rows)["scores"], expected)


    def test_source_precedence_and_aliases(self):
        tables = {"arena": [{"name": "Crown 2.1-0101"}],
                  "epoch": [{"name": "Crown 2.1"}, {"name": "crown-2-1"}]}
        result = score._entry(ENTRY, tables, "Crown 2.1")
        self.assertEqual(result["status"], "rated")
        self.assertEqual(result["matches"]["arena"]["status"], "ambiguous")
        self.assertEqual(result["scores"], tables["epoch"])
        result = score._entry(dict(ENTRY, names={"arena": "missing"}), tables, "Crown 3")
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["matches"]["arena"]["status"], "unrated")
        result = score._entry(dict(ENTRY, names={"epoch": "Crown 2.1"}), tables, "Crown 3")
        self.assertEqual(result["scores"], tables["epoch"])
        self.assertEqual(result["matches"]["arena"]["candidates"], ["Crown 2.1-0101"])

    def test_policy_models_order_and_dedup(self):
        policy = {
            "routes": {
                "first": {"agent": "orchard-cli", "model": "crown-2-1", "vendor": "orchard", "pool": "orchard"},
                "second": {"agent": "press-cli", "model": "sprout", "vendor": "press", "pool": "press"},
                "dup": {"agent": "orchard-cli", "model": "crown-2-1", "vendor": "orchard", "pool": "orchard_b"},
                "third": {"agent": "orchard-cli", "model": "sprout", "vendor": "orchard", "pool": "orchard"},
            }
        }
        self.assertEqual(score.policy_models(policy), [
            {"agent": "orchard-cli", "model": "crown-2-1"},
            {"agent": "press-cli", "model": "sprout"},
            {"agent": "orchard-cli", "model": "sprout"},
        ])


def index_row(metric="coding_agent_index", category="code", value=60, rank=2, name="crown-2.1"):
    return dict(source="openrouter", name=name, effort=None, metric=metric, category=category,
                value=value, low=None, high=None, rank=rank, published=None, cost_usd=None)


class Indexes(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "scores"

    def result(self, *rows, names=None):
        entry = dict(ENTRY, names=names) if names else ENTRY
        sources = {key: dict(module.SOURCE, fetched_at="2030-01-01T00:00:00Z")
                   for key, module in (("epoch", epoch), ("openrouter", openrouter))}
        return dict(schema=1, kind="scores", scored_at="2030-01-01T00:00:00Z", sources=sources,
                    versions_checked=False, models=[score._entry(entry, {"openrouter": list(rows)}, None)])

    def test_matching(self):
        result = self.result(index_row())["models"][0]
        self.assertEqual((result["status"], result["matches"]["openrouter"]["status"]), ("rated", "rated"))
        self.assertEqual(list(result["matches"]), ["arena", "epoch", "openrouter"])
        named = self.result(index_row(name="pear"), names={"openrouter": "pear"})["models"][0]
        self.assertEqual(named["matches"]["openrouter"]["status"], "rated")
        dated = self.result(index_row(name="crown-2.1-0101"))["models"][0]
        self.assertEqual((dated["status"], dated["matches"]["openrouter"]["candidates"], dated["scores"]),
                         ("ambiguous", ["crown-2.1-0101"], []))

    def test_text(self):
        rows = (index_row(value=0, rank=3), index_row("intelligence_index", "overall", 55, 1))
        lines = list(score.lines(self.result(*rows)))
        self.assertEqual(lines[1], "  Artificial Analysis: coding agent 0.00 (rank 3), "
                                   "intelligence 55.00 (rank 1), strategy and operations -")
        self.assertIn("Artificial Analysis (https://artificialanalysis.ai) through OpenRouter "
                      "https://openrouter.ai/api/v1/models 2030-01-01T00:00:00Z "
                      "Artificial Analysis terms, credit required", lines)
        self.assertIn("  Artificial Analysis: coding agent -, intelligence -, strategy and operations -",
                      list(score.lines(self.result())))

    def test_builds_without_an_index(self):
        rows = [index_row(name="plum")]
        for build in ("plum-0101", "plum-20300101"):
            names = ["pear", "plum", build]
            entry = dict(ENTRY, model="fruit/plum")
            found = score._entry(entry, {"openrouter": rows}, None, {"openrouter": names})
            self.assertEqual((found["status"], found["scores"]), ("ambiguous", []))
            self.assertEqual(found["matches"]["openrouter"]["candidates"], ["plum", build])
            alias = dict(entry, names={"openrouter": "plum"})
            found = score._entry(alias, {"openrouter": rows}, None, {"openrouter": names})
            self.assertEqual((found["status"], found["scores"]), ("rated", rows))
            # The undated model is also a possible name when only the dated build has a score.
            found = score._entry(entry, {"openrouter": [index_row(name=build)]}, None, {"openrouter": names})
            self.assertEqual(found["matches"]["openrouter"]["candidates"], ["plum", build])

    def test_saved_file(self):
        data = self.result(index_row(), index_row("strategy_and_ops_index", "work"))
        self.path.write_text(json.dumps(data))
        self.assertEqual(score.load_scores(self.path), data)
        for change in (dict(value=101), dict(effort="high"), dict(category="work"), dict(source="other")):
            bad = self.result(index_row())
            bad["models"][0]["scores"][0].update(change)
            self.path.write_text(json.dumps(bad))
            with self.subTest(change), self.assertRaises(arena.ScoreError):
                score.load_scores(self.path)
        del data["sources"]["openrouter"]
        self.path.write_text(json.dumps(data))
        with self.assertRaises(arena.ScoreError):
            score.load_scores(self.path)


class Network(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cache = self.root / "modelier/arena.json"
        env = patch.dict(os.environ, XDG_CACHE_HOME=folder.name)
        env.start()
        self.addCleanup(env.stop)
        opener = patch.object(arena, "build_opener")
        self.open = opener.start().return_value.open
        self.addCleanup(opener.stop)
        self.warn = Mock()

    def test_pages_and_request(self):
        first = dict(rows=[item()] * 100, num_rows_total=101)
        last = dict(rows=[item(category="work")], num_rows_total=101)
        self.open.side_effect = [Response(json.dumps(p).encode()) for p in
                                 [first, last, page(item()), page(item(category="overall"))]]
        rows = arena.snapshot(False, self.warn)["rows"]
        self.assertEqual(len(rows), 103)
        self.assertEqual([r["metric"] for r in rows[-3:]], ["capability", "task_outcome", "steerability"])
        self.assertEqual([(r["value"], r["low"], r["high"]) for r in rows[-2:]],
                         [(81, 77, 85), (0.5, 0.3, 0.7)])
        self.assertEqual(rows[-1]["published"], "2030-01-01")
        for call, config, offset in zip(self.open.call_args_list,
                                        ["capability", "capability", "task_outcome", "steerability"],
                                        [0, 100, 0, 0]):
            request, = call.args
            url = urlsplit(request.full_url)
            self.assertEqual(call.kwargs, {"timeout": 30})
            self.assertEqual(request.header_items(), [("User-agent", "modelier")])
            self.assertIsNone(request.data)
            self.assertEqual((url.scheme, url.netloc, url.path),
                             ("https", "datasets-server.huggingface.co", "/rows"))
            self.assertEqual(parse_qs(url.query), dict(dataset=["lmarena-ai/leaderboard-dataset"],
                             config=["agent_" + config], split=["latest"], offset=[str(offset)], length=["100"]))

    def test_huge_integer_only_discards_its_row(self):
        body = json.dumps(page(item(rank="huge"), item())).replace('"huge"', "9" * 5000)
        other = json.dumps(page(item(category="overall")))
        self.open.side_effect = [Response(b.encode()) for b in (body, other, other)]
        self.assertEqual(len(arena.snapshot(False, self.warn)["rows"]), 3)

    def test_redirect(self):
        for target in ("http://datasets-server.huggingface.co/rows", "https://elsewhere.invalid/"):
            self.assertIsNone(arena._Redirect().redirect_request(None, None, 302, "", {}, target))

    def test_bad_rows(self):
        bad = [None, {}, {"row": 1}, item("a\nb"), item("a" * 201), item(""), item(rank=True),
               item(category="other"), item(leaderboard_publish_date="bad"), item(index_score=None),
               item(index_score_ci_lower=float("inf")), item(index_score_ci_upper=float("nan")),
               item(index_score=10**400), item(model_name=[])]
        pages = [page(*bad, item()), page(item()), page(item(), item(category="overall"))]
        with patch.object(arena, "_page", side_effect=pages):
            rows = arena.snapshot(False, self.warn)["rows"]
        self.assertEqual(rows, [arena._score(item(), "capability"), arena._score(item(), "task_outcome"),
                                arena._score(item(category="overall"), "steerability")])
        self.assertNotIn("model_name", self.cache.read_text())

    def test_invalid_response_and_limits(self):
        for body in (b"MARKER", b" " * (5 * 1024 * 1024) + b"{}", b"[]",
                     b'{"rows":[],"num_rows_total":1}', b'{"rows":[],"num_rows_total":2001}'):
            self.open.return_value = Response(body)
            with self.assertRaises(arena.ScoreError) as err:
                arena.snapshot(False, self.warn)
            self.assertNotIn("MARKER", str(err.exception))
        with patch.object(arena, "_page", return_value=dict(rows=[item()], num_rows_total=21)) as get:
            with self.assertRaises(arena.ScoreError):
                arena.snapshot(False, self.warn)
            self.assertEqual(get.call_count, 20)

    def test_each_config_needs_an_accepted_row(self):
        with patch.object(arena, "_page", return_value=page(item(category="overall"))) as get:
            old = arena.snapshot(False, self.warn)
            saved = self.cache.read_bytes()
            for index in range(3):
                for invalid in (page(), page({"row": {"new_field": 42}})):
                    with self.subTest(config=index, invalid=invalid):
                        pages = [page(item("New", category="overall"))] * 3
                        pages[index] = invalid
                        get.side_effect = pages
                        self.warn.reset_mock()
                        self.assertEqual(arena.snapshot(True, self.warn), old)
                        self.warn.assert_called_once()
                        self.assertEqual(self.cache.read_bytes(), saved)
            self.cache.write_text(json.dumps(dict(old, rows=old["rows"][:-1])))
            get.side_effect = TimeoutError()
            with self.assertRaises(arena.ScoreError):
                arena.snapshot(False, self.warn)

    def test_refresh_age_and_complete_fallback(self):
        with patch.object(arena, "_page", return_value=page(item(category="overall"))) as get:
            old = arena.snapshot(False, self.warn)
            self.assertEqual(json.loads(self.cache.read_text()), old)
            self.assertEqual(arena.snapshot(False, self.warn), old)
            self.assertEqual(get.call_count, 3)
            get.side_effect = [page(item("New")), OSError("MARKER")]
            self.assertEqual(arena.snapshot(True, self.warn), old)
            self.assertEqual(json.loads(self.cache.read_text()), old)
            self.assertNotIn("MARKER", str(self.warn.call_args))
            now = datetime(2030, 1, 2, tzinfo=timezone.utc)
            old["fetched_at"] = arena._utc(now - timedelta(days=1))
            self.cache.write_text(json.dumps(old))
            get.side_effect = TimeoutError()
            with patch.object(arena, "datetime", wraps=datetime) as clock:
                clock.now.return_value = now
                self.assertEqual(arena.snapshot(False, self.warn), old)
            self.assertIn("86400 seconds", self.warn.call_args.args[0])
            self.cache.write_text("broken")
            with self.assertRaises(arena.ScoreError):
                arena.snapshot(False, self.warn)

    def test_short_answer_keeps_the_cache(self):
        def answers(missing=0, status=200):
            body = json.dumps(page(item(category="overall"))).encode()
            headers = {"Content-Length": str(len(body) + missing)}
            return [Response(body, status, headers) for _ in range(3)]

        self.open.side_effect = answers()
        old = arena.snapshot(False, self.warn)
        for bad in (answers(missing=1), answers(status=206)):
            self.open.side_effect = bad
            self.assertEqual(arena.snapshot(True, self.warn), old)
            self.assertIn("cannot refresh Arena, using cached data aged", self.warn.call_args.args[0])

    def test_names_of_a_different_source_have_no_effect(self):
        common = dict(source="epoch", name="Crown 2.1", effort=None, rank=1, cost_usd=None, published=None)
        rows = {"arena": [arena._score(item("Crown 2.1", category="overall"), m) for m in arena._METRICS],
                "epoch": [dict(common, metric="capabilities_index", category="overall", value=80,
                               low=75, high=85),
                          dict(common, metric="cursorbench", category="code", value=0.5,
                               low=None, high=None)]}
        models = self.root / "models"
        models.write_text(json.dumps(dict(schema=1, models=[dict(ENTRY, model="fruit/crown-2-1")])))
        self.cache.parent.mkdir()
        self.open.side_effect = TimeoutError()
        for source in rows:
            for names in (None, ["crown-2-1-0101"]):
                for key, saved in rows.items():
                    data = dict(fetched_at=arena._utc(datetime.now(timezone.utc)), rows=saved)
                    if key == source:
                        data["names"] = names
                    self.cache.with_name(key + ".json").write_text(json.dumps(data))
                with self.subTest(source, names=names):
                    entry, = score.score(models, None, False, self.warn)["models"]
                    self.assertEqual([entry["matches"][key] for key in rows],
                                     [dict(status="rated", candidates=[])] * 2)
                    self.assertEqual(len(entry["scores"]), 5)

    def test_home_cache(self):
        with patch.dict(os.environ, XDG_CACHE_HOME="", HOME=str(self.root)), \
                patch.object(arena, "_page", return_value=page(item(category="overall"))):
            arena.snapshot(False, self.warn)
            self.assertTrue((self.root / ".cache/modelier/arena.json").is_file())
