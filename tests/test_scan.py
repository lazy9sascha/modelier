"""Catalog queries with fictional Orca responses."""

import json
import os
import subprocess
import threading
import unittest
from unittest.mock import patch

from modelier.scan import ScanError, scan


def answer(result):
    return subprocess.CompletedProcess([], 0, json.dumps({"ok": True, "result": result}))


def installed(*names):
    return answer({"agents": [{"id": name} for name in names]})


def failure(code, status=1):
    return subprocess.CompletedProcess([], status, json.dumps(
        {"ok": False, "error": {"code": code, "message": "PRIVATE"}}))


def catalog(name):
    return {"agent": name, "models": [{"id": "crown"}]}


DAMAGED = [OSError("PRIVATE"), subprocess.TimeoutExpired("PRIVATE", 120),
           subprocess.CompletedProcess([], 0, b"\xff"), subprocess.CompletedProcess([], 0, "PRIVATE"),
           subprocess.CompletedProcess([], 0, "[" * 2000), answer(None), answer(42),
           failure("other"), subprocess.CompletedProcess([], 1, installed("tree").stdout)]


class ScanTests(unittest.TestCase):
    def query(self, *responses, agents=()):
        with patch("modelier.scan.subprocess.run", side_effect=responses) as run:
            result = scan(agents)
        self.assertEqual(run.call_count, len(responses))
        return result

    def test_command(self):
        for platform, override, command in [("linux", "", "orca-ide"), ("darwin", "", "orca"),
                                            ("linux", "/my tools/cli", "/my tools/cli")]:
            with patch.dict(os.environ, ORCA_CLI_COMMAND=override), patch("sys.platform", platform), \
                    patch("modelier.scan.subprocess.run",
                          side_effect=[installed("tree"), answer([]), answer(catalog("tree"))]) as run:
                self.assertEqual(scan()["agents"][0]["status"], "ok")
            self.assertEqual([c.args[0] for c in run.call_args_list], [
                [command, "agent", "installed", "--json"], [command, "agent", "models", "--json"],
                [command, "agent", "models", "--agent", "tree", "--json"]])
            for call in run.call_args_list:
                self.assertEqual(call.kwargs["timeout"], 120)
                self.assertEqual(call.kwargs["stderr"], subprocess.DEVNULL)

    def test_normalization(self):
        bad = ["", [], None, 5, "a b", "a\nb", "a\u200bb", "x" * 201]
        long = "木" * 200
        rows = [None, catalog("extra"), catalog([]), catalog("z"),
                {"agent": "a", "description": "PRIVATE", "fetchedAt": 1893456000123,
                 "models": [{"id": long, "isDefault": True, "label": "Crown 2.1",
                             "efforts": [None, {}, *[{"value": v, "label": "PRIVATE"}
                                                     for v in ["low", *bad, "high"]]]},
                            {"id": long}, {"id": "b", "effortsKnown": False,
                                           "efforts": [{"value": "PRIVATE"}]},
                            {"id": "c", "efforts": []}, None, {}, *[{"id": v} for v in bad]]}]
        result = self.query(installed("z", *bad, "a", "z"), answer(rows))
        self.assertEqual(result.keys(), {"kind", "schema", "scanned_at", "agents"})
        self.assertEqual((result["kind"], result["schema"]), ("scan", 1))
        self.assertRegex(result["scanned_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual([r["agent"] for r in result["agents"]], ["a", "z"])
        self.assertEqual(result["agents"][0], {
            "agent": "a", "status": "ok", "ignored": len(bad) + 2,
            "fetched_at": "2030-01-01T00:00:00Z",
            "models": [{"id": long, "label": "Crown 2.1", "default": True, "efforts": ["low", "high"]},
                       {"id": "b", "label": None, "default": False, "efforts": None},
                       {"id": "c", "label": None, "default": False, "efforts": []}]})
        self.assertIsNone(result["agents"][1]["fetched_at"])

    def test_labels(self):
        bad = ["", "   ", "A\nB", "x" * 201, 3, None, []]
        labels = ["A 2", "木" * 200]
        models = [dict(id=str(i), label=value) for i, value in enumerate(bad + labels)]
        row = self.query(installed("tree"), answer([dict(agent="tree", models=models)]))["agents"][0]
        self.assertEqual(row["ignored"], 0)
        self.assertEqual([m["label"] for m in row["models"]], [None] * len(bad) + labels)

    def test_bad_time(self):
        for ms in [True, 0, -1, "PRIVATE", {}, 10**50, None]:
            row = dict(catalog("tree"), fetchedAt=ms)
            self.assertIsNone(self.query(installed("tree"), answer([row]))["agents"][0]["fetched_at"])

    def test_first_query_failure(self):
        for response in DAMAGED + [answer([]), answer({"agents": {}})]:
            with self.assertRaisesRegex(ScanError, "^cannot read installed agents from Orca$"):
                self.query(response)
        self.assertEqual(self.query(installed())["agents"], [])

    def test_bulk_failure(self):
        for response in DAMAGED + [answer({}), answer([{"agent": "tree", "models": {}}])]:
            result = self.query(installed("tree", "vine"), response, answer([catalog("tree")]),
                                agents=["tree"])
            self.assertEqual(result["agents"][0]["models"][0]["id"], "crown")

    def test_individual_failure(self):
        for response in DAMAGED + [answer([]), answer(catalog("other")), answer({"agent": "tree"}),
                                   failure("capability_unsupported", 2)]:
            result = self.query(installed("tree"), answer([]), response)
            self.assertEqual(result["agents"], [{"agent": "tree", "status": "failed",
                                                 "fetched_at": None, "models": [], "ignored": 0}])

    def test_partial_catalog(self):
        result = self.query(installed("vine", "tree"), answer([catalog("vine")]),
                            failure("capability_unsupported"))
        self.assertEqual(result["agents"][0], {"agent": "tree", "status": "no_model_choice",
                                               "fetched_at": None, "models": [], "ignored": 0})
        self.assertEqual(result["agents"][1]["status"], "ok")

    def test_parallel_limit(self):
        names = list("abcdefgh")
        barrier = threading.Barrier(4, timeout=5)
        threads = set()

        def run(args, **kwargs):
            if args[2] == "installed":
                return installed(*names)
            if "--agent" not in args:
                return answer([])
            threads.add(threading.get_ident())
            barrier.wait()
            return answer(catalog(args[-2]))

        with patch("modelier.scan.subprocess.run", side_effect=run):
            self.assertEqual([r["agent"] for r in scan()["agents"]], names)
        self.assertEqual(len(threads), 4)
