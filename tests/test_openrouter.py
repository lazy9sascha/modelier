"""Offline OpenRouter snapshot tests with fictional models."""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from modelier import arena, openrouter
from test_epoch import Response, wire


METRICS = ("coding_agent_index", "intelligence_index", "strategy_and_ops_index")


def item(model="orchard/crown-2.1", code=61.5, intelligence=55, work=48, **fields):
    indexes = dict(coding_agent_index=code, intelligence_index=intelligence, strategy_and_ops_index=work)
    return dict({"id": model, "benchmarks": {"artificial_analysis": indexes}}, **fields)


def answer(*items, **fields):
    return json.dumps(dict(data=list(items), **fields)).encode()


class OpenRouter(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name) / "modelier/openrouter.json"
        env = patch.dict(os.environ, XDG_CACHE_HOME=folder.name)
        env.start()
        self.addCleanup(env.stop)
        opener = patch.object(arena, "build_opener")
        self.open = opener.start().return_value.open
        self.addCleanup(opener.stop)
        self.warn = Mock()

    def read(self, body):
        self.open.return_value = Response(body)
        return openrouter.snapshot(True, self.warn)

    def rows(self, *items):
        return self.read(answer(*items))["rows"]

    def values(self, rows, metric="coding_agent_index"):
        return [(r["name"], r["value"], r["rank"]) for r in rows if r["metric"] == metric]

    def test_request_and_rows(self):
        data = self.read(answer(item()))
        request, = self.open.call_args.args
        self.assertEqual(request.full_url, "https://openrouter.ai/api/v1/models")
        self.assertEqual(request.header_items(), [("User-agent", "modelier")])
        self.assertIsNone(request.data)
        self.assertEqual(self.open.call_args.kwargs, {"timeout": 30})
        self.assertEqual([(r["metric"], r["category"], r["value"]) for r in data["rows"]],
                         [("coding_agent_index", "code", 61.5), ("intelligence_index", "overall", 55),
                          ("strategy_and_ops_index", "work", 48)])
        for row in data["rows"]:
            self.assertEqual((row["source"], row["name"], row["rank"]), ("openrouter", "crown-2.1", 1))
            self.assertEqual([row[k] for k in ("effort", "low", "high", "cost_usd", "published")], [None] * 5)
        self.assertEqual(json.loads(self.cache.read_text()), data)

    def test_ranks(self):
        rows = self.rows(item("a/pear", code=10), item("a/plum", code=90), item("b/fig", code=90),
                         item("b/date", code=50))
        self.assertEqual(self.values(rows), [("plum", 90, 1), ("fig", 90, 1), ("date", 50, 3), ("pear", 10, 4)])

    def test_values(self):
        huge = json.dumps(item("a/huge", code="HUGE")).replace('"HUGE"', "9" * 5000)
        bad = [item("a/" + name, code=value) for name, value in
               [("none", None), ("over", 101), ("under", -0.5), ("text", "50"), ("flag", True),
                ("nan", float("nan")), ("endless", float("inf"))]]
        body = answer(item("a/zero", code=0), item("a/full", code=100), *bad)
        rows = self.read(body[:-2] + b"," + huge.encode() + b"]}")["rows"]
        self.assertEqual(self.values(rows), [("full", 100, 1), ("zero", 0, 2)])
        # A bad index does not remove the other indexes of the model.
        self.assertEqual(len(self.values(rows, "intelligence_index")), 10)

    def test_bad_rows_and_no_measurement(self):
        bad = [None, 1, "a/b", {}, item(1), item(None), item(""), item("a/"), item("a/b\nc"),
               item("a/" + "b" * 201), {"id": "a/bare"}, {"id": "a/empty", "benchmarks": None},
               {"id": "a/list", "benchmarks": []},
               {"id": "a/null", "benchmarks": {"artificial_analysis": None}},
               {"id": "a/wrong", "benchmarks": {"artificial_analysis": [50]}},
               {"id": "a/other", "benchmarks": {"artificial_analysis": {}}}]
        rows = self.rows(*bad, item(description="not saved"))
        self.assertEqual({r["name"] for r in rows}, {"crown-2.1"})
        self.assertNotIn("not saved", self.cache.read_text())

    def test_aliases_and_variants(self):
        rows = self.rows(item("~a/pear-latest"), item("a/plum:free"), item("b/crown-2.1:extended"),
                         item("~b/crown-2.1"), item())
        self.assertEqual({r["name"] for r in rows}, {"crown-2.1"})

    def test_two_companies_with_one_name(self):
        for other in (item("cellar/crown-2.1"), item("cellar/Crown_2-1"), {"id": "cellar/crown-2.1"}):
            with self.subTest(other=other["id"]):
                rows = self.rows(item(code=99), other, item("a/pear", code=10))
                self.assertEqual(self.values(rows), [("pear", 10, 1)])

    def test_incomplete_answers(self):
        no_metric = [answer(item(**{key: None})) for key in ("code", "intelligence", "work")]
        for body in [b"MARKER", b"", b"\xff", b"[]", b"{}", b'{"data":{}}', b'{"data":[]}',
                     b"[" * 100000, b" " * (10 * 1024 * 1024) + answer(item()), *no_metric]:
            with self.subTest(body=body[:40]), self.assertRaises(arena.ScoreError) as error:
                self.read(body)
            self.assertEqual(str(error.exception), "cannot read OpenRouter and no cache is available")
        self.assertFalse(self.cache.exists())
        padded = answer(item()).ljust(10 * 1024 * 1024)
        self.assertEqual(len(self.read(padded)["rows"]), 3)

    def test_cache(self):
        old = self.read(answer(item()))
        self.assertEqual(openrouter.snapshot(False, self.warn), old)
        self.open.assert_called_once()
        self.assertEqual(self.read(b"MARKER"), old)
        self.assertIn("cannot refresh OpenRouter, using cached data aged", self.warn.call_args.args[0])
        self.assertNotIn("MARKER", str(self.warn.call_args))
        stale = dict(old, fetched_at=arena._utc(datetime.now(timezone.utc) - timedelta(days=1)))
        self.cache.write_text(json.dumps(stale))
        self.open.return_value = Response(answer(item(code=70)))
        self.assertEqual(openrouter.snapshot(False, self.warn)["rows"][0]["value"], 70)
        self.open.side_effect = TimeoutError()
        for change in (dict(value=101), dict(effort="high"), dict(source="epoch"), dict(category="overall"),
                       dict(metric=[]), dict(low=1), dict(published="2030-01-01")):
            rows = [dict(old["rows"][0], **change), *old["rows"][1:]]
            self.cache.write_text(json.dumps(dict(old, rows=rows)))
            with self.subTest(change), self.assertRaises(arena.ScoreError):
                openrouter.snapshot(False, self.warn)
        self.cache.write_text(json.dumps(dict(old, rows=old["rows"][1:])))
        with self.assertRaises(arena.ScoreError):
            openrouter.snapshot(False, self.warn)

    def test_names_of_all_models(self):
        data = self.read(answer(item(), {"id": "a/plum-0101"}, {"id": "b/plum-0101"}, item("~a/latest"),
                                item("a/fig:free")))
        self.assertEqual(data["names"], ["crown-2.1", "plum-0101"])
        self.assertEqual({r["name"] for r in data["rows"]}, {"crown-2.1"})
        self.assertEqual(openrouter.snapshot(False, self.warn), data)
        # A cache without the names is not valid, so the command requests the data again.
        for names in (None, "plum", [1], [""]):
            old = dict(data, names=names)
            if names is None:
                del old["names"]
            self.cache.write_text(json.dumps(old))
            self.open.reset_mock()
            self.open.return_value = Response(answer(item()))
            with self.subTest(names=names):
                self.assertEqual(openrouter.snapshot(False, self.warn)["names"], ["crown-2.1"])
                self.open.assert_called_once()
            self.cache.write_text(json.dumps(old))
            self.open.side_effect = TimeoutError()
            with self.subTest(names=names), self.assertRaises(arena.ScoreError):
                openrouter.snapshot(False, self.warn)
            self.open.side_effect = None

    def test_short_answer_keeps_the_cache(self):
        old = self.read(answer(item("fruit/pear", code=80), item("fruit/plum", code=40)))
        body = answer(item("fruit/plum", code=40))
        for response in (wire(body, header=f"Content-Length: {len(body) + 16}"),
                         wire(body, "206 Partial Content", f"Content-Range: bytes 0-{len(body) - 1}/254")):
            self.open.return_value = response
            self.warn.reset_mock()
            self.assertEqual(openrouter.snapshot(True, self.warn), old)
            self.assertIn("cannot refresh OpenRouter, using cached data aged", self.warn.call_args.args[0])
            self.assertEqual(json.loads(self.cache.read_text()), old)
        self.assertEqual(self.values(old["rows"]), [("pear", 80, 1), ("plum", 40, 2)])

    def test_invalid_count_keeps_the_cache(self):
        old = self.read(answer(item("fruit/pear", code=80), item("fruit/plum", code=40)))
        for total in (None, True, int("9" * 311), 1.0):
            with self.subTest(total=str(total)[:20]):
                self.warn.reset_mock()
                self.assertEqual(self.read(answer(item("fruit/plum", code=40), total_count=total)), old)
                self.assertIn("cannot refresh OpenRouter, using cached data aged", self.warn.call_args.args[0])
                self.assertEqual(json.loads(self.cache.read_text()), old)
        self.assertEqual(self.values(old["rows"]), [("pear", 80, 1), ("plum", 40, 2)])

    def test_pages(self):
        for fields in ({}, dict(total_count=1), dict(links={"next": None}), dict(links={}),
                       dict(total_count=1, links={"next": None})):
            with self.subTest(fields):
                self.assertEqual(len(self.read(answer(item(), **fields))["rows"]), 3)
        self.cache.unlink()
        for fields in (dict(total_count=2), dict(total_count=0), dict(total_count="1"),
                       dict(links={"next": "https://openrouter.ai/api/v1/models?offset=1"}),
                       dict(total_count=1, links={"next": ""})):
            with self.subTest(fields), self.assertRaises(arena.ScoreError):
                self.read(answer(item(), **fields))


if __name__ == "__main__":
    unittest.main()
