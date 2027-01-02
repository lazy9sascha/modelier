"""Command line behavior with fictional data. Only the usage program tests start commands."""

import functools
import io
import json
import os
import pathlib
import runpy
import shlex
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from modelier import arena, cli, openrouter, usage_command
from modelier.failover import select_failover
from modelier.leader import select_leader
from modelier.policy import load_policy
from modelier.route import select_route
from modelier.usage_orca import read_usage


ROOT = pathlib.Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "policy.json"
NOW = 1893456000
TIME = "2030-01-01T00:00:00Z"
MARKER = "MARKER-TEXT"


def reading(pool, used, window="weekly", observed=NOW - 60, **fields):
    return {"pool": pool, "window": window, "used_pct": used, "observed_ts": observed, **fields}


BOTH = [reading("bistro", 14), reading("cellar", 20)]


class CliCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)

    def file(self, content, name="usage.json"):
        path = self.folder / name
        if not isinstance(content, (str, bytes)):
            content = json.dumps(content)
        path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        return str(path)

    def policy(self, change):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        change(data)
        return self.file(data, "policy.json")

    def main(self, *arguments):
        """Return the exit code, the output and the error of the command."""
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(arguments))
        return code, out.getvalue(), err.getvalue()

    def route(self, *arguments, policy=EXAMPLE, tier="standard", domain="coding"):
        return self.main("route", "--policy", str(policy), "--tier", tier, "--domain", domain,
                         *arguments)

    def with_file(self, usage, *arguments, **options):
        return self.route("--usage", self.file(usage), "--now", TIME, *arguments, **options)

    def result(self, usage, *arguments, code=0, **options):
        """Return the JSON result of a usage file."""
        actual, out, err = self.with_file(usage, "--json", *arguments, **options)
        self.assertEqual((actual, err), (code, ""))
        return json.loads(out)

    def assert_error(self, answer, text):
        code, out, err = answer
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err.count("\n"), 1)
        self.assertTrue(err.startswith("modelier: error: "), err)
        self.assertIn(text, err)
        self.assertNotIn(MARKER, err)


class LeaderCliCase(CliCase):
    USAGE = [reading("bistro", 91), reading("bistro", 10, "5h"), reading("cellar", 20)]

    def leader(self, usage, *arguments, policy=EXAMPLE):
        return self.main("leader", "--policy", str(policy), "--usage", self.file(usage), "--now", TIME,
                         *arguments)

    def test_text_and_json(self):
        code, out, err = self.leader(self.USAGE, "--current", "cook")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines(), [
            "current: cook: handoff, RED (5h 10%, weekly 91%)",
            "next: sommelier: cellar-cli cellar-reserve, effort high, vendor cellar, pool cellar GREEN (weekly 20%)",
            "rejected: chef: bistro-cli bistro-grand (shares_pool_bistro)",
            "rejected: grocer: market-cli market-basket (pool_UNKNOWN)"])
        code, out, err = self.leader(self.USAGE, "--current", "cook", "--json")
        expected = select_leader(load_policy(EXAMPLE), "cook", self.USAGE, NOW, max_age=1800)
        self.assertEqual((code, json.loads(out), err), (0, dict(expected, usage_problems=[]), ""))

    def test_exit_code_without_a_next_leader(self):
        for current in ("chef", "sommelier"):
            code, out, err = self.leader(self.USAGE, "--current", current, "--exclude", "sommelier",
                                         "--exclude", "grocer")
            self.assertEqual((code, err), (3, ""))
            self.assertIn("no next leader is available\n", out)
        code, out, _ = self.leader(self.USAGE, "--exclude", "sommelier", "--json")
        self.assertEqual((code, json.loads(out)["next"]), (3, None))
        self.assertEqual(json.loads(out)["current"]["action"], None)

    def test_emergency_and_alternatives_in_text(self):
        rows = [reading("bistro", 10), reading("bistro", 10, "5h"), reading("market", 1)]
        code, out, _ = self.leader(rows)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("next: chef: "))
        self.assertIn("\nalternative: grocer: market-cli market-basket, vendor market, "
                      "pool market GREEN, emergency (weekly 1%)\n", out)

    def test_errors(self):
        for option in ("--current", "--exclude"):
            self.assert_error(self.leader([], option, MARKER), f"{option}: unknown route")
        self.assert_error(self.leader([], policy=ROOT / "examples" / "one-subscription.json"), "leaders: ")
        self.assert_error(self.leader([{"window": "weekly"}, 1]), "--usage: readings[1]")
        self.assert_error(self.leader([], "--allow-overflow", "bistro"), "unknown option")
        self.assert_error(self.main("leader", "--policy", str(EXAMPLE), "--now", TIME), "--now")

    def test_default_configuration_and_one_read(self):
        (self.folder / "modelier").mkdir()
        self.file({"schema": 1, "policy": str(EXAMPLE)}, "modelier/config.json")
        usage = {"readings": [reading("cellar", 20)], "withheld": ["market"],
                 "problems": [{"pool": "bistro", "reason": "missing"}]}
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(self.folder)), \
                mock.patch.object(cli, "read_usage", return_value=usage) as read, \
                mock.patch.object(cli.time, "time", return_value=NOW):
            code, out, err = self.main("leader", "--max-age", "60")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines()[-1], "usage problem: bistro: missing")
        read.assert_called_once_with(
            ["bistro", "cellar", "market", "market_direct"], max_age=60,
            required_windows={"bistro": ["5h", "weekly"], "cellar": ["weekly"],
                              "market": [], "market_direct": []})
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(self.folder / "none")):
            answer = self.main("leader")
            self.assert_error(answer, "Check the hook configuration or give a valid --policy file.")
            self.assertNotIn("--config", answer[2])
            self.assert_error(self.main("status"), "--config")

    def test_windows_of_the_policy_and_the_limits_are_joined(self):
        def change(data):
            data["settings"]["pools"]["bistro"]["required_windows"] = ["monthly", "weekly"]
            data["routes"]["sommelier"]["extra_pools"] = ["market_direct", "garden"]
        with mock.patch.object(cli, "read_usage", return_value={"readings": [], "problems": []}) as read:
            code, _, _ = self.main("leader", "--policy", self.policy(change), "--current", "gardener")
        self.assertEqual(code, 3)
        self.assertEqual(read.call_args[1]["required_windows"],
                         {"bistro": ["monthly", "weekly", "5h"], "cellar": ["weekly"], "market": [],
                          "market_direct": ["weekly"]})


class FailoverCliCase(CliCase):
    USAGE = [reading("bistro", 91), reading("cellar", 20)]

    def failover(self, usage, *arguments, policy=EXAMPLE, tier="standard", failed="cook"):
        return self.main("failover", "--policy", str(policy), "--tier", tier, "--domain", "coding",
                         "--failed", failed, "--usage", self.file(usage), "--now", TIME, *arguments)

    def test_text_and_json(self):
        code, out, err = self.failover(self.USAGE)
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(lines[0], "failed: cook: replace, RED (weekly 91%)")
        self.assertTrue(lines[1].startswith("primary: gardener: "), out)
        self.assertTrue(lines[2].startswith("alternative: sommelier: "), out)
        self.assertEqual(lines[3:], ["rejected: cook: bistro-cli bistro-petit (failed_route)"])
        code, out, err = self.failover(self.USAGE, "--json")
        expected = select_failover(load_policy(EXAMPLE), "standard", "coding", "cook", self.USAGE, NOW,
                                   max_age=1800)
        self.assertEqual((code, json.loads(out), err), (0, dict(expected, usage_problems=[]), ""))

    def test_reset_time_and_limit_message_in_text(self):
        rows = [reading("bistro", 100, reset_ts=NOW + 86400), reading("cellar", 20)]
        _, out, _ = self.failover(rows)
        self.assertTrue(out.startswith("failed: cook: replace, RED, resets 2030-01-02T00:00:00Z ("), out)
        _, out, _ = self.failover([reading("bistro", 5)], "--limit-reached")
        self.assertTrue(out.startswith("failed: cook: replace, GREEN (weekly 5%; limit_reached)\n"), out)

    def test_the_action_does_not_change_the_exit_code(self):
        green = [reading("bistro", 5), reading("cellar", 20)]
        for rows, arguments, action in (
                (green, (), "not_quota"), (green, ("--limit-reached",), "replace"),
                ([reading("cellar", 20)], (), "unknown")):
            code, out, err = self.failover(rows, "--json", *arguments)
            self.assertEqual((code, err, json.loads(out)["failed"]["action"]), (0, "", action))
        _, out, _ = self.failover(green)
        self.assertEqual(out.splitlines()[1], "quota did not stop the worker; find the cause first, "
                                              "a different model does not help")

    def test_no_new_route(self):
        code, out, err = self.failover(self.USAGE, tier="frontier", failed="chef")
        self.assertEqual((code, err), (0, ""))
        for rows, arguments in ((self.USAGE, ("--exclude-vendor", "cellar")),
                                (self.USAGE, ("--author", "sommelier"))):
            code, out, err = self.failover(rows, *arguments, tier="frontier", failed="chef")
            self.assertEqual((code, err), (3, ""))
            self.assertIn("\nno route is available\n", out)
        code, out, _ = self.failover(self.USAGE, "--author", "sommelier", "--json", tier="frontier",
                                     failed="chef")
        self.assertEqual((code, json.loads(out)["primary"]), (3, None))

    def test_errors(self):
        self.assert_error(self.failover([], failed=MARKER), "--failed: unknown route")
        self.assert_error(self.failover([], "--author", MARKER), "--author: unknown route")
        self.assert_error(self.failover([], "--allow-overflow", "bistro"), "unknown option")
        self.assert_error(self.failover([], f"--limit-reached={MARKER}"), "unknown option")
        self.assert_error(self.failover([], "--limit", ), "unknown option")
        self.assert_error(self.failover([{"window": "weekly"}, 1]), "--usage: readings[1]")
        self.assert_error(self.main("failover", "--tier", "standard", "--domain", "coding"), "--failed")

    def test_default_configuration_and_one_read(self):
        (self.folder / "modelier").mkdir()
        self.file({"schema": 1, "policy": str(EXAMPLE)}, "modelier/config.json")
        usage = {"readings": [reading("cellar", 20)], "problems": [{"pool": "bistro", "reason": "missing"}]}
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(self.folder)), \
                mock.patch.object(cli, "read_usage", return_value=usage) as read, \
                mock.patch.object(cli.time, "time", return_value=NOW):
            code, out, err = self.main("failover", "--tier", "frontier", "--domain", "coding",
                                       "--failed", "grocer", "--max-age", "60")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines()[-1], "usage problem: bistro: missing")
        # The pools of the cell, and of the failed route and its veto.
        read.assert_called_once_with(
            ["bistro", "cellar", "market", "market_direct"], max_age=60,
            required_windows={"bistro": [], "cellar": [], "market": [], "market_direct": []})
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(self.folder / "none")):
            answer = self.main("failover", "--tier", "frontier", "--domain", "coding", "--failed", "chef")
            self.assert_error(answer, "Check the hook configuration or give a valid --policy file.")


class StatusCliCase(CliCase):
    def setUp(self):
        super().setUp()
        self.policy_path = self.policy(lambda data: data.update(
            cells={"standard": {"coding": [{"route": "cook", "rank": 1}]}}))
        (self.folder / "modelier").mkdir()
        self.config = self.file(dict(schema=1, policy="../policy.json"), "modelier/config.json")
        reader = mock.patch("modelier.status.read_usage", return_value={"readings": BOTH, "problems": []})
        self.read = reader.start()
        self.addCleanup(reader.stop)
        timer = mock.patch("modelier.status.time.time", return_value=NOW)
        timer.start()
        self.addCleanup(timer.stop)

    def test_default_config_explicit_config_and_direct_policy(self):
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(self.folder)):
            result = self.main("status", "--json")
        self.assertEqual(result, self.main("status", "--config", self.config, "--json"))
        configured = json.loads(result[1])
        self.assertEqual(configured["rules"]["mode"], "warn")
        configured["rules"]["mode"] = None
        direct = self.main("status", "--policy", self.policy_path, "--json")
        self.assertEqual((direct[0], json.loads(direct[1]), direct[2]), (0, configured, ""))
        code, out, err = result
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["cells"][0]["primary"]["route"], "cook")
        self.assertEqual(self.main("status", "--config", self.config),
                         (0, "bistro: GREEN (weekly 14%)\nstandard/coding: cook: bistro-cli bistro-petit\n", ""))

    def test_general_rules_with_block_mode(self):
        self.policy(lambda data: data["settings"].update(
            thresholds={"amber": 45, "red": 79}, timezone="Asia/Seoul", quiet_hours=[1, 7],
            expiring={"active_hours": 12, "max_pct": 96}))
        config = self.file(dict(schema=1, policy="policy.json", mode="block"), "block.json")
        code, out, err = self.main("status", "--config", config, "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["rules"], {
            "amber": 45, "red": 79, "daily_pct": 14.3, "expiring_hours": 12,
            "expiring_max_pct": 96, "quiet_hours": [1, 7], "timezone": "Asia/Seoul", "mode": "block",
        })

    def test_exit_codes(self):
        self.read.return_value["readings"] = [reading("bistro", 96)]
        for options in ([], ["--json"]):
            code, out, err = self.main("status", "--policy", self.policy_path, *options)
            self.assertEqual((code, err), (3, ""))
            if options:
                self.assertIsNone(json.loads(out)["cells"][0]["primary"])
            else:
                self.assertIn("no route is available", out)
        code, out, err = self.main("status", "--policy", str(EXAMPLE))
        self.assertEqual((code, err, len(out.splitlines())), (0, "", 10))

    def test_private_errors_and_disallowed_options(self):
        for option in ("--config", "--policy"):
            for path in (MARKER, self.file({MARKER: 1})):
                self.assert_error(self.main("status", option, path), "Check")
        self.assert_error(self.main("status", "--config", MARKER, "--policy", MARKER), "--policy")
        for command in ("mcp", "status"):
            for option in ("--usage", "--usage-command", "--allow-overflow", "--now", "--max-age"):
                self.assert_error(self.main(command, option, MARKER), "unknown option")
        self.assert_error(self.main("mcp", "--policy", MARKER), "unknown option")
        self.assert_error(self.main("mcp", "--json"), "unknown option")
        self.read.assert_not_called()

    def test_reader_failure_is_private(self):
        self.read.side_effect = OSError(MARKER)
        self.assert_error(self.main("status", "--policy", self.policy_path), "Orca")

    def test_policy_labels_match_route(self):
        policy = self.policy(lambda data: data["routes"]["gardener"].update(
            model="chef/pro@1.5", vendor="Chef / Cook"))
        code, out, err = self.main("status", "--policy", policy, "--json")
        self.assertEqual((code, err), (0, ""))
        cell = next(c for c in json.loads(out)["cells"] if c["domain"] == "coding")
        with mock.patch.object(cli, "read_usage", self.read):
            route = self.route("--json", policy=policy)[1]
        self.assertEqual(cell["primary"], json.loads(route)["primary"])
        self.assertEqual(cell["primary"]["model"], "chef/pro@1.5")
        self.assertEqual(cell["primary"]["vendor"], "Chef / Cook")

    def test_usage_problem_lines_match_route(self):
        for reason in ("too_old", "command_failed"):
            rows = [reading("bistro", 8, observed=NOW - 7200)] if reason == "too_old" else []
            self.read.return_value = {"readings": rows, "problems": [{"pool": "bistro", "reason": reason}]}
            code, out, err = self.main("status", "--policy", self.policy_path)
            self.assertEqual((code, err), (3, ""))
            with mock.patch.object(cli, "read_usage", self.read):
                route = self.route(policy=self.policy_path)[1]
            self.assertEqual(out.splitlines()[-1], f"usage problem: bistro: {reason}")
            self.assertEqual(out.splitlines()[-1], route.splitlines()[-1])


class HookCliCase(CliCase):
    def invoke(self, text, *args):
        with mock.patch("sys.stdin", io.StringIO(text)):
            code, out, err = self.main("hook", "claude-code", *args)
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn(MARKER, out)
        return json.loads(out)["hookSpecificOutput"] if out else None

    def test_input_and_options(self):
        self.assertIsNone(self.invoke('{"tool_name":"Write"}'))
        for text in (MARKER, "[]", '{"tool_name":"Bash"}', "null"):
            self.assertIn("not checked", self.invoke(text)["additionalContext"])
        for args in (("--config",), ("--unknown", MARKER)):
            self.assertIn("not checked", self.invoke("{}", *args)["additionalContext"])

    def test_fake_orca(self):
        config = self.file(dict(schema=1, policy=str(EXAMPLE), mode="block"), "config.json")
        command = ("MODELIER_TASK=standard/coding tool orchestration worker-start "
                   "--agent bistro-cli --model bistro-petit --effort high --spec " + MARKER)
        event = json.dumps(dict(tool_name="Bash", tool_input=dict(command=command)))
        limits = {name: dict(provider=name, status="ok", updatedAt=int(time.time() * 1000),
                             weekly=dict(usedPercent=used), description=MARKER)
                  for name, used in (("bistro", 99), ("cellar", 5))}
        with mock.patch("modelier.usage_orca._run",
                        return_value=json.dumps({"result": {"rateLimits": limits}})) as run:
            result = self.invoke(event, "--config", config)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0][1:], ["account", "list", "--json"])
        self.assertEqual(result["hookEventName"], "PreToolUse")
        self.assertEqual(result["permissionDecision"], "deny")
        self.assertIn("overflow_not_permitted", result["permissionDecisionReason"])


class ScanCase(CliCase):
    def setUp(self):
        super().setUp()
        self.rows = [{"agent": "tree", "models": [
            {"id": "red/apple", "label": "Apple 2", "efforts": [{"value": "high"}]},
            {"id": "red/pear/core", "effortsKnown": False}, {"id": "blue/plum"}, None]},
            {"agent": "vine", "models": []}]
        runner = mock.patch("modelier.scan.subprocess.run", side_effect=self.run_fake)
        self.runner = runner.start()
        self.addCleanup(runner.stop)

    def run_fake(self, args, **kwargs):
        result = self.rows
        if args[2] == "installed":
            result = {"agents": [{"id": row["agent"]} for row in self.rows]}
        return mock.Mock(returncode=0, stdout=json.dumps({"result": result}))

    def test_summary_and_filters(self):
        summary = "tree: ok, 3 models, 1 ignored, red=2, blue=1\n"
        vine = "vine: ok, 0 models, 0 ignored\n"
        details = "  red/apple: high\n  red/pear/core: unknown\n  blue/plum: none\n"
        self.assertEqual(self.main("scan"), (0, summary + vine, ""))
        self.assertEqual(self.main("scan", "--agent", "vine"), (3, vine, ""))
        self.assertEqual(self.main("scan", "--agent", "vine", "--agent", "tree"),
                         (0, summary + details + vine, ""))
        self.rows[0]["models"] = [{"id": f"red/apple-{i}"} for i in range(300)]
        self.assertEqual(self.main("scan")[1], "tree: ok, 300 models, 0 ignored, red=300\n" + vine)

    def test_errors(self):
        self.assert_error(self.main("scan", "--agent", MARKER), "--agent")
        self.assertEqual(self.runner.call_count, 1)
        self.assert_error(self.main("scan", "--bad", MARKER), "unknown option")
        self.assert_error(self.main("scan", "--out"), "--out")
        self.runner.side_effect = OSError(MARKER)
        self.assert_error(self.main("scan", "--json"), "Orca")

    def test_json_file(self):
        path = self.folder / "scan.json"
        code, out, err = self.main("scan", "--json", "--out", str(path))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(path.read_text()), json.loads(out))
        self.assertEqual(len(json.loads(out)["agents"]), 2)
        self.assertEqual(self.main("scan", "--agent", "vine", "--out", str(path))[0], 3)
        self.assertEqual([a["agent"] for a in json.loads(path.read_text())["agents"]], ["vine"])
        self.assertEqual(list(self.folder.iterdir()), [path])

    def test_protect_existing_file(self):
        data = json.loads(self.main("scan", "--json")[1])
        row = data["agents"][0]
        model = row["models"][0]
        for bad in [MARKER, b"\xff", "[]", {"schema": 1, "kind": "scan"},
                    dict(data, schema=True), dict(data, kind="policy"), dict(data, extra=MARKER),
                    dict(data, scanned_at=MARKER), dict(data, agents=[row, row]),
                    dict(data, agents=[dict(row, ignored=False)]),
                    dict(data, agents=[dict(row, status="failed")]),
                    dict(data, agents=[dict(row, models=[dict(model, efforts=[None])])]),
                    dict(data, agents=[dict(row, models=[dict(model, label="  ")])]),
                    json.dumps(data).replace('"schema": 1', '"schema": 2, "schema": 1')]:
            path = pathlib.Path(self.file(bad))
            original = path.read_bytes()
            self.assert_error(self.main("scan", "--out", str(path)), "--out")
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(self.folder.iterdir()), [path])
        self.assert_error(self.main("scan", "--out", str(self.folder)), "--out")

    def test_atomic_replace_failure(self):
        path = pathlib.Path(self.file(self.main("scan", "--json")[1]))
        original = path.read_bytes()

        def fail(source, target):
            self.assertEqual(source.parent, path.parent)
            self.assertEqual(target, path)
            self.assertEqual(len(json.loads(source.read_text())["agents"]), 1)
            raise OSError(MARKER)

        with mock.patch.object(pathlib.Path, "replace", fail):
            self.assert_error(self.main("scan", "--agent", "tree", "--out", str(path)), "--out")
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(self.folder.iterdir()), [path])


class CommandCase(CliCase):
    def setUp(self):
        super().setUp()
        # A test that forgets its fake reader must fail and not start a command.
        for target in ("subprocess.run", "subprocess.Popen"):
            patch = mock.patch(target, side_effect=AssertionError("a test started a command"))
            patch.start()
            self.addCleanup(patch.stop)


class OptionTests(CommandCase):
    def test_result_is_the_result_of_select_route(self):
        expected = select_route(load_policy(EXAMPLE), "standard", "coding", BOTH, NOW, max_age=1800)
        self.assertEqual(self.result(BOTH), {**expected, "usage_problems": []})

    def test_necessary_options(self):
        options = {"--policy": str(EXAMPLE), "--tier": "standard", "--domain": "coding"}
        for missing in options:
            rest = [part for item in options.items() if item[0] != missing for part in item]
            with self.subTest(missing), mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(self.folder)):
                self.assert_error(self.main("route", *rest), missing)

    def test_unknown_values_and_options(self):
        self.assert_error(self.main(), "command")
        self.assert_error(self.route(tier="large"), "--tier")
        self.assert_error(self.route(domain="*"), "--domain")

    def test_unknown_options_and_extra_arguments_are_private(self):
        expected = (2, "", "modelier: error: unknown option or extra argument\n")
        program = f"x {MARKER}"
        for args in (("--usage-comand", program), ("--usage-c", program),
                     ("--allow", "bistro"), ("--wine\nred",), (program,),
                     ("--usage-command", "x", MARKER), (f"--json={MARKER}",)):
            with self.subTest(args=args):
                self.assertEqual(self.route(*args), expected)
        for option in ("--usage-command", "--usage-comand"):
            self.assertEqual(self.main(option, program, "route"), expected)
        self.assertEqual(self.main("cook"), expected)

    def test_tier_and_domain_select_the_cell(self):
        result = self.result(BOTH, tier="frontier", domain="review")
        self.assertEqual((result["tier"], result["domain"]), ("frontier", "review"))
        self.assertEqual(result["primary"]["route"], "chef")

    def test_exclude_vendor_more_than_one_time(self):
        result = self.result(BOTH, "--exclude-vendor", "GARDEN", "--exclude-vendor", "bistro",
                             "--exclude-vendor", "nobody")
        self.assertEqual(result["primary"]["route"], "sommelier")
        self.assertEqual([item["reason"] for item in result["rejected"]], ["excluded_vendor"] * 2)
        self.assertEqual(len(result["warnings"]), 1)

    def test_author_routes_and_explicit_exclusion(self):
        result = self.result(BOTH, "--author", "chef", "--author", "sommelier",
                             "--exclude-vendor", " GARDEN ", code=3)
        self.assertEqual([item["reason"] for item in result["rejected"]], ["excluded_vendor"] * 3)
        self.assertEqual(result["warnings"], [])

    def test_unknown_author_stops_before_usage_and_hides_the_value(self):
        with mock.patch.object(cli, "read_usage") as read:
            self.assert_error(self.route("--author", "cook", "--author", MARKER), "--author")
        read.assert_not_called()

    def test_allow_overflow(self):
        full = [reading("bistro", 95), reading("cellar", 95)]
        denied = self.result(full)
        self.assertEqual([item["reason"] for item in denied["rejected"]],
                         ["overflow_not_permitted", "pool_RED"])
        permitted = self.result(full, "--allow-overflow", "cellar", "--allow-overflow", "bistro")
        self.assertEqual([(r["route"], r["overflow"]) for r in permitted["alternatives"]],
                         [("cook", True)])
        self.assertEqual([item["reason"] for item in permitted["rejected"]], ["pool_RED"])

    def test_unknown_overflow_pool_stops_before_the_usage(self):
        with mock.patch.object(cli, "read_usage") as read:
            self.assert_error(self.route("--allow-overflow", "attic"), "--allow-overflow")
        read.assert_not_called()

    def test_max_age(self):
        old = [reading("bistro", 14, observed=NOW - 1800), reading("cellar", 20, observed=NOW - 1801)]
        self.assertEqual([r["route"] for r in self.result(old)["rejected"]], ["sommelier"])
        self.assertEqual(self.result(old, "--max-age", "1801")["rejected"], [])
        self.assertEqual(len(self.result(old, "--max-age", "0.5")["rejected"]), 2)
        for value in ("-1", "nan", "inf", "1e999", "soon", ""):
            with self.subTest(value):
                self.assert_error(self.route("--max-age", value), "--max-age")

    def test_now(self):
        usage = self.file(BOTH)
        for value in (TIME, "2030-01-01T09:00:00+09:00"):
            code, out, _ = self.route("--usage", usage, "--now", value, "--json")
            self.assertEqual((code, json.loads(out)["rejected"]), (0, []))
        for value in ("2030-01-01", "2030-01-01T00:00:00", "2030-01-01T00:00:00.5Z", str(NOW),
                      "2030-02-30T00:00:00Z", "0001-01-01T00:00:00+09:00", ""):
            with self.subTest(value):
                self.assert_error(self.route("--usage", usage, "--now", value), "--now")

    def test_now_outside_the_calendar_of_a_policy_zone(self):
        def change(data):
            data["adjust"][1]["route"] = "gardener"
            data["adjust"][1]["hours"]["timezone"] = "Asia/Seoul"

        answer = self.route("--usage", self.file(BOTH), "--now", "9999-12-31T23:59:59Z",
                            policy=self.policy(change))
        self.assert_error(answer, "--now")

    def test_now_is_not_valid_with_orca(self):
        with mock.patch.object(cli, "read_usage") as read:
            self.assert_error(self.route("--now", TIME), "--now")
            self.assert_error(self.route("--now", TIME, "--usage", "orca"), "--now")
        read.assert_not_called()

    def test_bad_policy(self):
        self.assert_error(self.route(policy=self.folder / "none.json"), "policy: cannot read")
        self.assert_error(self.route(policy=self.file("{", "policy.json")), "policy: ")
        self.assert_error(self.route(policy=self.policy(lambda data: data["routes"].clear())),
                          "cells.trivial.*[0].route")
        self.assert_error(self.route(policy=self.policy(lambda data: data.update({"a\nb": 1}))),
                          '"a\\nb"')


class OrcaTests(CommandCase):
    def test_blind_requires_no_orca_usage_data(self):
        full = {"provider": "cellar", "status": "ok", "updatedAt": NOW * 1000,
                "weekly": {"usedPercent": 100}}
        error = {"provider": "cellar", "status": "error"}
        cases = [
            ([{**full, "buckets": [{"name": "weekly", "usedPercent": 100}, None]}], 3),
            ([full, error], 3),
            ([full, {**error, "status": "fetching"}], 3),
            ([{"provider": "cellar", "status": "ok", "buckets": "bad"}], 3),
            ([error], 0),
        ]
        for extra in (False, True):
            def change(data):
                data["settings"]["pools"]["cellar"]["blind"] = True
                route = "gardener" if extra else "sommelier"
                if extra:
                    data["routes"][route]["extra_pools"] = ["cellar"]
                data["cells"]["standard"]["coding"] = [{"route": route, "rank": 1}]

            policy = self.policy(change)
            for entries, expected in cases:
                with self.subTest(extra=extra, entries=entries):
                    raw = json.dumps({"result": {"rateLimits": dict(enumerate(entries))}})
                    reader = functools.partial(read_usage, run=lambda args: raw, wait=lambda secs: None)
                    with mock.patch.object(cli, "read_usage", reader):
                        code, out, err = self.route("--json", policy=policy)
                    self.assertEqual((code, err), (expected, ""))
                    result = json.loads(out)
                    self.assertNotIn("withheld", result)
                    if expected == 3:
                        self.assertIsNone(result["primary"])
                        reason = "limited_by_cellar" if extra else "pool_UNKNOWN"
                        self.assertEqual(result["rejected"][0]["reason"], reason)
                    else:
                        self.assertTrue(result["primary"]["blind"])

    def test_blind_route_after_command_failure(self):
        policy = self.policy(lambda data: data["settings"]["pools"]["cellar"].update(blind=True))
        usage = {"readings": [], "problems": [{"pool": "cellar", "reason": "command_failed"}]}
        with mock.patch.object(cli, "read_usage", return_value=usage):
            code, out, err = self.route(policy=policy, domain="general")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("primary: sommelier:", out)
        self.assertIn("pool cellar UNKNOWN, blind,", out)
        self.assertIn("usage problem: cellar: command_failed", out)


    def orca(self, *arguments, usage=None, **options):
        """Run with a fake reader and return the answer and the reader."""
        usage = usage or {"readings": BOTH, "problems": []}
        with mock.patch.object(cli, "read_usage", return_value=usage) as read, \
                mock.patch.object(cli.time, "time", return_value=NOW):
            return self.route(*arguments, **options), read

    def test_default_source(self):
        for arguments in ((), ("--usage", "orca")):
            (code, out, _), read = self.orca("--json", *arguments)
            self.assertEqual((code, json.loads(out)["rejected"]), (0, []))
            read.assert_called_once_with(["bistro", "cellar"], max_age=1800,
                                         required_windows={"bistro": [], "cellar": []})

    def test_required_windows_go_to_the_reader(self):
        def change(data):
            data["settings"]["pools"]["cellar"]["required_windows"] = ["weekly"]

        _, read = self.orca(policy=self.policy(change))
        self.assertEqual(read.call_args[1]["required_windows"], {"bistro": [], "cellar": ["weekly"]})

    def test_max_age_goes_to_the_reader(self):
        _, read = self.orca("--max-age", "60")
        self.assertEqual(read.call_args[1]["max_age"], 60)

    def test_pools_of_the_cell_and_their_vetoes_without_unmetered_pools(self):
        _, read = self.orca(tier="fast")
        self.assertEqual(read.call_args[0][0], ["bistro", "market", "market_direct"])

    def test_metered_extra_pool_is_read_without_its_veto(self):
        def change(data):
            data["routes"]["cook"]["extra_pools"] = ["market", "garden"]

        (code, out, _), read = self.orca("--json", policy=self.policy(change))
        self.assertEqual(code, 0)
        self.assertEqual(read.call_args[0][0], ["bistro", "cellar", "market"])
        self.assertIn("limited_by_market", [row["reason"] for row in json.loads(out)["rejected"]])

    def test_only_a_direct_veto_counts_also_for_an_unmetered_pool(self):
        def change(data):
            pools = data["settings"]["pools"]
            pools["garden"]["vetoed_by"] = "market"
            pools["cellar"]["vetoed_by"] = "attic"
            pools["attic"] = {"unmetered": True}

        _, read = self.orca(policy=self.policy(change))
        self.assertEqual(read.call_args[0][0], ["bistro", "cellar", "market"])

    def test_no_read_without_a_metered_pool(self):
        def change(data):
            data["cells"]["standard"]["coding"] = [{"route": "gardener", "rank": 1}]

        (code, _, _), read = self.orca(policy=self.policy(change))
        self.assertEqual(code, 0)
        read.assert_not_called()

    def test_usage_problems(self):
        problems = [{"pool": "bistro", "reason": "too_old"}, {"pool": "cellar", "reason": "missing"}]
        usage = {"readings": [], "problems": problems}
        (code, out, _), _ = self.orca("--json", usage=usage)
        self.assertEqual((code, json.loads(out)["usage_problems"]), (0, problems))
        (_, out, _), _ = self.orca(usage=usage)
        self.assertEqual(out.splitlines()[-2:],
                         ["usage problem: bistro: too_old", "usage problem: cellar: missing"])

    def test_clock_starts_after_the_read(self):
        clock = mock.Mock(return_value=NOW - 100)

        def read(pools, **options):
            clock.return_value = NOW
            return {"readings": BOTH, "problems": []}

        with mock.patch.object(cli, "read_usage", read), mock.patch.object(cli.time, "time", clock):
            _, out, _ = self.route("--json")
        self.assertEqual(json.loads(out)["rejected"], [])  # an earlier clock ignores the readings

    def test_real_reader_with_a_failed_command_hides_its_error(self):
        def run(arguments):
            raise OSError(MARKER)

        reader = functools.partial(read_usage, run=run, wait=lambda seconds: None)
        with mock.patch.object(cli, "read_usage", reader):
            code, out, err = self.route("--exclude-vendor", "garden", "--json")
        self.assertEqual((code, err), (3, ""))
        self.assertEqual({p["reason"] for p in json.loads(out)["usage_problems"]}, {"command_failed"})
        self.assertNotIn(MARKER, out)


class UsageFileTests(CommandCase):
    def test_list_and_object(self):
        self.assertEqual(self.result(BOTH), self.result({"readings": BOTH, "problems": [1]}))

    def test_standard_input(self):
        with mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(BOTH).encode()))):
            code, out, _ = self.route("--usage", "-", "--now", TIME, "--json")
        self.assertEqual((code, json.loads(out)), (0, self.result(BOTH)))
        with mock.patch.object(sys, "stdin", None):
            self.assert_error(self.route("--usage", "-"), "--usage")

    def assert_stdin_not_open(self, stdin):
        with mock.patch.object(sys, "stdin", stdin):
            self.assertEqual(self.route("--usage", "-"),
                             (2, "", "modelier: error: --usage: standard input is not open\n"))

    def test_standard_input_without_a_buffer(self):
        detached = io.TextIOWrapper(io.BytesIO())
        detached.detach()
        for stdin in (io.StringIO(""), detached):
            with self.subTest(stdin=type(stdin).__name__):
                self.assert_stdin_not_open(stdin)

    def test_closed_standard_input(self):
        stream = io.TextIOWrapper(io.BytesIO())
        stream.close()
        self.assert_stdin_not_open(stream)

    def test_current_time_without_now(self):
        usage = self.file(BOTH)
        with mock.patch.object(cli.time, "time", return_value=NOW):
            _, out, _ = self.route("--usage", usage, "--json")
        self.assertEqual(json.loads(out), self.result(BOTH))

    def test_number_with_many_digits(self):
        for digits in (30, 400, 5000):
            text = json.dumps(BOTH).replace("14", "9" * digits)
            with self.subTest(digits):
                self.assertEqual(self.result(text)["rejected"][0]["route"], "cook")

    def test_source_that_cannot_be_read(self):
        for source in (str(self.folder / "none"), str(self.folder), "a\0b", ""):
            with self.subTest(source):
                self.assert_error(self.route("--usage", source), "--usage: cannot read")

    def test_nan_and_infinity_are_not_valid_json(self):
        expected = (2, "", "modelier: error: --usage: is not valid JSON: "
                          "NaN and Infinity are not permitted\n")
        for token in ("NaN", "Infinity", "-Infinity"):
            content = json.dumps(BOTH).replace("14", token, 1)
            for arguments in ((), ("--json",)):
                with self.subTest(token, arguments=arguments):
                    self.assertEqual(self.with_file(content, *arguments), expected)

    def test_bad_file_does_not_show_its_content(self):
        cases = {
            "text": MARKER,
            "cut": f'[{{"pool": "{MARKER}"',
            "escape": f'["\\{MARKER}"]',
            "encoding": MARKER.encode() + b"\xff",
            "levels": f'["{MARKER}",' + "[" * 100000,
            "string": json.dumps(MARKER),
            "no readings": {MARKER: []},
            "readings type": {"readings": {MARKER: MARKER}},
            "item": BOTH + [MARKER],
            "null": "null",
            "empty": "",
        }
        for name, content in cases.items():
            for arguments in ((), ("--json",)):
                with self.subTest(name, arguments=arguments):
                    self.assert_error(self.with_file(content, *arguments), "--usage: ")
        self.assert_error(self.with_file(BOTH + [MARKER]), "readings[2]")

    def test_bad_values_do_not_show(self):
        for field in ("used_pct", "window_minutes", "reset_ts", "observed_ts", "pool", "account"):
            usage = [{**reading("bistro", 14), field: MARKER}, reading("cellar", 20)]
            for arguments in ((), ("--json",)):
                with self.subTest(field, arguments=arguments):
                    code, out, err = self.with_file(usage, *arguments)
                    self.assertEqual((code, err), (0, ""))
                    self.assertNotIn(MARKER, out)

    def test_window_is_a_permitted_name(self):
        for window in ("weekly", "5h", "Deep_red-7 day", "a" * 64):
            with self.subTest(window):
                self.result([reading("bistro", 14, window)])
        for window in (None, 7, True, [MARKER], {MARKER: 1}, "", "  ", "a" * 65, MARKER + "\n",
                       MARKER + "@example.com", MARKER + "\u00e9"):
            for pool in ("bistro", "market", "attic", None):  # also a pool that the cell does not use
                with self.subTest(window, pool=pool):
                    self.assert_error(self.with_file(BOTH + [reading(pool, 14, window)]),
                                      "readings[2].window")
        self.assert_error(self.with_file([{"pool": "bistro", "used_pct": MARKER}]),
                          "readings[0].window")


@unittest.skipUnless(hasattr(os, "killpg"), "usage programs require process groups")
class UsageProgramTests(CliCase):
    def setUp(self):
        super().setUp()
        reader = mock.patch.object(cli, "read_usage", side_effect=AssertionError("unexpected Orca"))
        self.orca = reader.start()
        self.addCleanup(reader.stop)
        clock = mock.patch.object(cli.time, "time", return_value=NOW)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def program(self, code, *args):
        path = self.file(code, f"usage {len(list(self.folder.iterdir()))}.py")
        return shlex.join([sys.executable, "-S", path, *args])

    def emit(self, data):
        return self.program("import sys; print(sys.argv[1])", json.dumps(data))

    def config(self, *commands):
        (self.folder / "modelier").mkdir(exist_ok=True)
        return self.file(dict(schema=1, policy=str(EXAMPLE), usage_commands=commands),
                         "modelier/config.json")

    def test_configured_programs_and_orca_for_all_default_commands(self):
        self.config(shlex.split(self.emit(LeaderCliCase.USAGE)))
        self.orca.side_effect = None
        self.orca.return_value = {"readings": [], "problems": []}
        cell = ("--tier", "frontier", "--domain", "coding")
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(self.folder)):
            for command, args, field in (("route", cell, "primary"), ("leader", (), "next"),
                                         ("failover", (*cell, "--failed", "chef"), "primary")):
                with self.subTest(command=command):
                    code, out, err = self.main(command, *args, "--json")
                    self.assertEqual((code, err), (0, ""))
                    self.assertEqual(json.loads(out)[field]["route"], "sommelier")
        self.orca.assert_called_once_with(["market", "market_direct"], max_age=1800,
                                          required_windows={"market": [], "market_direct": []})

    def test_explicit_sources_replace_programs_and_policy_skips_config(self):
        marker = self.folder / "started"
        self.config(shlex.split(self.program("import sys; open(sys.argv[1], 'w').close()", str(marker))))
        cell = ("--tier", "frontier", "--domain", "coding")
        self.orca.side_effect = None
        self.orca.return_value = {"readings": BOTH, "problems": []}
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(self.folder)):
            for options in (("--usage", self.file(BOTH), "--now", TIME), ("--usage-command", self.emit(BOTH)),
                            ("--usage", "orca"), ("--policy", str(EXAMPLE))):
                self.assertEqual(self.main("route", *cell, *options)[0], 0)
            self.assert_error(self.main("route", *cell, "--now", TIME), "--now")
        self.assertEqual(self.orca.call_count, 2)
        self.assertFalse(marker.exists())

    def test_status_and_mcp_share_programs_and_private_errors(self):
        program = shlex.split(self.emit(LeaderCliCase.USAGE))
        config = self.config(program, ["/missing/" + MARKER])
        with mock.patch("modelier.status.read_usage", return_value={"readings": [], "problems": []}) as read:
            code, out, err = self.main("status", "--config", config, "--json")
            self.assertEqual((code, err), (0, ""))
            result = json.loads(out)
            self.assertEqual(result["pools"][0]["grade"], "RED")
            self.assertEqual(result["pools"][0]["source"], "program")
            self.assertEqual(result["usage_problems"], [{"source": "command 2", "reason": "command_failed"}])
            self.assertNotIn(MARKER, out)
            self.assertEqual(read.call_args[0][0], ["market", "market_direct"])
            self.assertEqual(cli.mcp._call(config, "status", {})["structuredContent"], result)
            _, choices = cli.handoff._selection(cli.status.read_policy(config), "chef", [], False, False)
            self.assertEqual([item["route"] for item in choices], ["sommelier"])
            self.config(program, shlex.split(self.emit([reading(MARKER, 10), reading("cellar", 9)])))
            self.assert_error(self.main("status", "--config", config), "command 2")
            error = cli.mcp._call(config, "leader", {})
            self.assertTrue(error["isError"])
            self.assertIn("command 2", str(error))
            self.assertNotIn(MARKER, str(error))

    def output(self, *args, code=0, **kwargs):
        status, out, err = self.route("--json", *args, **kwargs)
        self.assertEqual((status, err), (code, ""))
        self.assertNotIn(MARKER, out)
        return json.loads(out)

    def test_files_stdin_and_repeated_sources(self):
        path = self.file(BOTH[:1])
        with mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(BOTH[1:]).encode()))):
            result = self.output("--usage", "-", "--usage", path, "--now", TIME)
        self.assertEqual(result["rejected"], [])
        for source in ("-", "orca", self.file([], "empty")):
            self.assert_error(self.route("--usage", source, "--usage", source), "--usage")
        command = self.emit([])
        self.assert_error(self.route("--usage-command", command, "--usage-command", command),
                          "--usage-command")

    def test_quoted_arguments_no_shell_eof_and_multiple_commands(self):
        program = self.program("""
import sys
assert sys.stdin.read() == ''
assert sys.argv[1:] == ['two words', '$HOME', ';', '*']
print(%r)
""" % json.dumps({"readings": BOTH[:1]}), "two words", "$HOME", ";", "*")
        result = self.output("--usage-command", program, "--usage-command", self.emit(BOTH[1:]))
        self.assertEqual((result["rejected"], result["usage_problems"]), ([], []))
        self.orca.assert_not_called()

    def test_orca_last_and_only_for_missing_pools(self):
        self.clock.return_value = NOW - 100

        def read(pools, **options):
            self.clock.return_value = NOW
            return {"readings": BOTH[1:], "problems": []}

        self.orca.side_effect = read
        result = self.output("--usage", "orca", "--usage-command", self.emit(BOTH[:1]))
        self.orca.assert_called_once_with(["cellar"], max_age=1800, required_windows={"cellar": []})
        self.assertEqual(result["rejected"], [])
        result = self.output("--usage", "orca", "--usage", self.file(BOTH[1:]),
                             "--usage-command", self.emit([reading("bistro", 10, observed=1)]))
        self.assertEqual(self.orca.call_count, 1)
        self.assertEqual(result["rejected"][0]["route"], "cook")

    def test_now_and_policy_cannot_start_a_program(self):
        marker = self.folder / "started"
        program = self.program("import sys; open(sys.argv[1], 'w').close()", str(marker), MARKER)
        self.assert_error(self.route("--usage-command", program, "--now", TIME), "--now")
        self.assert_error(self.route("--usage", "orca", "--usage", self.file([]), "--now", TIME),
                          "--now")
        for key in ("command", "usage_command", "usage_commands"):
            policy = self.policy(lambda data: data.update({key: program}))
            self.assert_error(self.route(policy=policy), "unknown field")
        self.assertFalse(marker.exists())

    def test_duplicate_pools_across_sources_only(self):
        for name in ("bistro", MARKER):
            rows = [reading(name, 10), reading(name, 25, "monthly")]
            self.output("--usage-command", self.emit(rows))
            for first, second in (("--usage", "--usage"), ("--usage", "--usage-command"),
                                  ("--usage-command", "--usage-command")):
                left = self.file(rows) if first == "--usage" else self.emit(rows)
                right = self.file(rows, "second") if second == "--usage" else self.emit(rows)
                self.assert_error(self.route(first, left, second, right),
                                  "bistro" if name == "bistro" else "pool")

    def test_failures_are_private_and_discard_the_entire_batch(self):
        failed = [MARKER, "'", "", self.program("import sys; print(%r); sys.exit(2)" % json.dumps(BOTH)),
                  self.program("import sys; print(sys.argv[1], file=sys.stderr); print(sys.argv[1])", MARKER),
                  self.emit(BOTH + [None]), self.emit(BOTH + [{"window": MARKER + "!"}]),
                  self.program("print('[NaN]')"), self.program("import sys; sys.stdout.buffer.write(b'\\xff')")]
        args = ["--usage-command", self.emit(BOTH[:1])]
        for command in failed:
            args.extend(["--usage-command", command])
        result = self.output(*args)
        self.assertEqual(result["usage_problems"], [
            {"source": f"command {i}", "reason": "command_failed"} for i in range(2, len(failed) + 2)])
        self.assertEqual([r["route"] for r in result["rejected"]], ["sommelier"])

    def test_failure_blocks_blind_and_keeps_orca_problems(self):
        policy = self.policy(lambda data: data["settings"]["pools"]["cellar"].update(blind=True))
        self.assertTrue(self.output("--usage-command", self.emit([]), policy=policy,
                                    domain="general")["primary"]["blind"])
        problem = {"pool": "cellar", "reason": "command_failed"}
        self.orca.side_effect = None
        self.orca.return_value = {"readings": [], "problems": [problem]}
        args = ("--usage", "orca", "--usage-command", MARKER)
        result = self.output(*args, policy=policy, domain="general", code=3)
        self.assertEqual(result["usage_problems"], [
            {"source": "command 1", "reason": "command_failed"}, problem])
        status, out, err = self.route(*args, policy=policy, domain="general")
        self.assertEqual((status, err), (3, ""))
        self.assertIn("usage problem: command 1: command_failed", out)
        self.assertNotIn(MARKER, out)

    def test_output_limit_includes_exactly_one_mib(self):
        command = self.program("import sys; sys.stdout.write('[]'.ljust(1024 * 1024))")
        self.assertEqual(self.output("--usage-command", command)["usage_problems"], [])

    def run_with_sleeping_child(self, parent_code):
        import fcntl

        # Both processes hold the same lock until they die, even if one becomes a zombie.
        path = self.folder / "lock"
        path.unlink(missing_ok=True)
        command = self.program("""
import fcntl, os, sys, time
lock = open(sys.argv[1], 'w')
fcntl.flock(lock, fcntl.LOCK_EX)
if os.fork() == 0:
    os.close(1)
    time.sleep(4)
    os._exit(0)
%s
time.sleep(4)
""" % parent_code, str(path))
        with mock.patch.object(usage_command, "TIMEOUT", 0.35):
            start = time.monotonic()
            result = self.output("--usage-command", command)
        elapsed = time.monotonic() - start
        with path.open() as lock:
            for _ in range(50):
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    time.sleep(0.005)
            else:
                self.fail("a process still holds the lock")
        return result, elapsed

    def test_exit_kills_child_with_closed_stdout(self):
        for status in (0, 1):
            with self.subTest(status=status):
                result, _ = self.run_with_sleeping_child(
                    f"print({json.dumps(BOTH)!r})\nsys.exit({status})")
                if status == 0:
                    self.assertEqual(result["usage_problems"], [])
                    self.assertEqual(result["rejected"], [])
                else:
                    self.assertEqual(result["usage_problems"], [
                        {"source": "command 1", "reason": "command_failed"}])
                    self.assertEqual(len(result["rejected"]), 2)

    def test_timeout_and_oversize_kill_parent_and_child(self):
        for extra in ("", "os.write(1, b' ' * (1024 * 1024 + 1))", "os.close(1)"):
            with self.subTest(extra=extra):
                result, elapsed = self.run_with_sleeping_child(extra)
                if extra.startswith("os.write"):
                    self.assertLess(elapsed, 0.35)
                self.assertEqual(result["usage_problems"], [
                    {"source": "command 1", "reason": "command_failed"}])


class OutputTests(CommandCase):
    def test_text_has_one_line_for_each_item(self):
        usage = [reading("bistro", 95), reading("cellar", 95)]
        code, out, err = self.with_file(usage, "--exclude-vendor", "nobody",
                                        "--allow-overflow", "bistro")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines(), [
            "primary: gardener: garden-cli garden-sprout, vendor garden, pool garden GREEN, "
            "score 8.0 (unmetered)",
            "alternative: cook: bistro-cli bistro-petit, effort high, vendor bistro, "
            "pool bistro RED, paid extra usage, score 224.25 (weekly 95%)",
            "rejected: sommelier: cellar-cli cellar-reserve (pool_RED)",
            "warning: excluded vendor 'nobody' has no route in the policy",
        ])

    def test_no_route(self):
        code, out, err = self.with_file([], "--exclude-vendor", "garden")
        self.assertEqual((code, err), (3, ""))
        self.assertEqual([line.split(":")[0] for line in out.splitlines()],
                         ["no route is available"] + ["rejected"] * 3)
        result = self.result([], "--exclude-vendor", "garden", code=3)
        self.assertEqual((result["primary"], result["alternatives"]), (None, []))
        self.assertEqual(set(result), set(self.result(BOTH)))

    def test_no_cell(self):
        policy = self.policy(lambda data: data["cells"].pop("fast"))
        result = self.result([], tier="fast", policy=policy, code=3)
        self.assertEqual((result["primary"], result["rejected"]), (None, []))
        code, out, err = self.with_file([], tier="fast", policy=policy)
        self.assertEqual((code, out, err), (3, "no route is available\n", ""))

    def test_names_cannot_break_the_text(self):
        def change(data):
            data["routes"]["gardener"].update(agent="line\nbreak", model="\ud800 caf\u00e9")

        policy = self.policy(change)
        stream = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
        with redirect_stdout(stream):
            code = cli.main(["route", "--policy", policy, "--tier", "standard", "--domain", "coding",
                             "--usage", self.file(BOTH), "--now", TIME])
        stream.seek(0)
        lines = stream.read().splitlines()
        self.assertEqual((code, len(lines)), (0, 3))
        self.assertIn("line\\nbreak \\ud800 caf\\xe9", lines[0])

    def test_module_returns_the_exit_code(self):
        with mock.patch.object(sys, "argv", ["modelier", "route"]), \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
            runpy.run_module("modelier", run_name="__main__")
        self.assertEqual(stop.exception.code, 2)

    def test_entry_point(self):
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('[project.scripts]\nmodelier = "modelier.cli:main"\n', text)


class ScoreTests(CliCase):
    def setUp(self):
        super().setUp()
        self.models = str(ROOT / "examples/models.json")
        self.args = ("score", "--models", self.models)
        env = mock.patch.dict(os.environ, XDG_CACHE_HOME=str(self.folder),
                              XDG_CONFIG_HOME=str(self.folder / "cfg"))
        env.start()
        self.addCleanup(env.stop)
        from test_epoch import archive
        indexes = dict(coding_agent_index=61, intelligence_index=55, strategy_and_ops_index=48)
        models = {"data": [{"id": "orchard/crown-2.1", "benchmarks": {"artificial_analysis": indexes}}]}
        self.bodies = {openrouter.SOURCE["url"]: json.dumps(models).encode()}
        zipped = archive()
        download = mock.patch("modelier.arena.download",
                              side_effect=lambda url, limit: self.bodies.get(url, zipped))
        self.download = download.start()
        self.addCleanup(download.stop)
        network = mock.patch("modelier.arena._page")
        self.page = network.start()
        self.addCleanup(network.stop)
        row = dict(model_name="Crown 2.1 (Low)", category="code", rank=4, index_score=73,
                   index_score_ci_lower=70, index_score_ci_upper=75, leaderboard_publish_date="2030-01-01")
        other = dict(row, model_name="Pear", category="overall", score=1, score_ci_lower=0,
                     score_ci_upper=2)
        self.other = {"rows": [{"row": other}], "num_rows_total": 1}
        self.page.return_value = {"rows": [{"row": other}, {"row": row}, {"row": dict(row, category="work",
                                  model_name="Crown 2.1 (High)", index_score=80)}], "num_rows_total": 3}

    def test_output_and_scan(self):
        scan = self.file(dict(schema=1, kind="scan", scanned_at=TIME, agents=[
            dict(agent="orchard-cli", status="ok", fetched_at=None, ignored=0,
                 models=[dict(id="crown-2-1", label="Crown 2.1", default=True, efforts=None)])]))
        target = self.folder / "scores"
        args = (*self.args, "--out", str(target))
        code, out, err = self.main(*args, "--scan", scan)
        self.assertEqual(code, 0)
        self.assertIn("press/sprout-free", err)
        self.assertNotIn("crown-2-1", err)
        self.assertIn("low: code 73.00 (rank 4), work -", out)
        self.assertIn("high: code -, work 80.00 (rank 4)", out)
        self.assertIn("Epoch Capabilities Index: 80.00 [75.00, 85.00] (rank 1)", out)
        self.assertIn("CursorBench high: 68.0% (rank 1), cost $2.50 per task", out)
        self.assertIn("Artificial Analysis: coding agent 61.00 (rank 1), intelligence 55.00 (rank 1), "
                      "strategy and operations 48.00 (rank 1)", out)
        self.assertIn("Artificial Analysis: coding agent -, intelligence -, strategy and operations -", out)
        self.assertIn("through OpenRouter", out.splitlines()[-1])
        self.assertEqual(out.count("CC BY 4.0"), 2)
        result = json.loads(target.read_text())
        self.assertEqual(result["kind"], "scores")
        self.assertIs(result["versions_checked"], True)
        self.assertEqual([e["status"] for e in result["models"]], ["rated", "unrated"])
        self.assertEqual(result["sources"]["arena"]["license"], "CC BY 4.0")
        code, out, err = self.main(*args, "--json", "--refresh")
        self.assertEqual((code, err, self.page.call_count), (0, "", 6))
        self.assertEqual(json.loads(out), json.loads(target.read_text()))
        self.assertIs(json.loads(out)["versions_checked"], False)
        self.assertEqual(self.main(*self.args)[1].splitlines()[-1], "versions not checked: use --scan")
        for invalid in (1, None):
            result["versions_checked"] = invalid
            target.write_text(json.dumps(result))
            self.assert_error(self.main(*args), "--out")
        del result["versions_checked"]
        target.write_text(json.dumps(result))
        self.assert_error(self.main(*args), "--out")

    def test_check_label_in_scan(self):
        model = dict(id="crown-2-1", label="Crown 2.2", default=False, efforts=None)
        scan = self.file(dict(schema=1, kind="scan", scanned_at=TIME, agents=[
            dict(agent="orchard-cli", status="ok", fetched_at=None, ignored=0, models=[model])]))
        code, out, _ = self.main(*self.args, "--scan", scan, "--json")
        self.assertEqual(code, 3)
        entry = json.loads(out)["models"][0]
        self.assertEqual(entry["matches"]["epoch"], dict(status="ambiguous",
                         candidates=["Crown 2.1", "crown-2-1"]))
        self.assertEqual(entry["matches"]["openrouter"], dict(status="ambiguous", candidates=["crown-2.1"]))
        self.assertEqual((entry["status"], entry["matches"]["arena"]["candidates"], entry["scores"]),
                         ("ambiguous", ["Crown 2.1"], []))

    def test_protected_files(self):
        path = self.folder / "target"
        args = (*self.args, "--out", str(path))
        for content in ("other", '{"kind":"scores"}', '{"kind":"scan"}', '{"kind":"scores","kind":"scores"}'):
            path.write_text(content)
            self.assert_error(self.main(*args), "--out")
            self.assertEqual(path.read_text(), content)
        path.unlink()
        path.symlink_to(self.folder / "absent")
        self.assert_error(self.main(*args), "--out")
        self.assertTrue(path.is_symlink())
        self.assertEqual(set(self.folder.iterdir()), {path, self.folder / "modelier"})

    def test_partial_failure(self):
        self.page.side_effect = TimeoutError()
        code, out, err = self.main(*self.args, "--json")
        self.assertEqual(code, 0)
        self.assertIn("warning: cannot read Arena", err)
        self.assertEqual(list(json.loads(out)["sources"]), ["epoch", "openrouter"])
        (self.folder / "modelier/epoch.json").unlink()
        (self.folder / "modelier/openrouter.json").unlink()
        self.page.side_effect = None
        self.download.side_effect = TimeoutError()
        code, out, err = self.main(*self.args, "--json")
        self.assertEqual(code, 0)
        self.assertIn("warning: cannot read Epoch", err)
        self.assertEqual(list(json.loads(out)["sources"]), ["arena"])
        self.assertTrue(all(r["cost_usd"] is None for r in json.loads(out)["models"][0]["scores"]))

    def test_openrouter_fails_alone(self):
        self.bodies[openrouter.SOURCE["url"]] = b"MARKER"
        code, out, err = self.main(*self.args, "--json")
        self.assertEqual(code, 0)
        self.assertEqual(err, "modelier: warning: cannot read OpenRouter and no cache is available\n")
        result = json.loads(out)
        self.assertEqual(list(result["sources"]), ["arena", "epoch"])
        first = result["models"][0]
        self.assertEqual(first["matches"]["openrouter"], dict(status="unrated", candidates=[]))
        self.assertEqual(first["status"], "rated")

    def test_dated_build_without_an_index(self):
        indexes = dict(coding_agent_index=40, intelligence_index=55, strategy_and_ops_index=48)
        plum = {"id": "fruit/plum", "benchmarks": {"artificial_analysis": indexes}}
        models = self.file({"schema": 1, "models": [{"agent": "orchard-cli", "model": "fruit/plum"}]},
                           "plum.json")
        empty = dict.fromkeys(indexes)
        for build in ({"id": "fruit/plum-0101"},
                      {"id": "fruit/plum-20300101", "benchmarks": {"artificial_analysis": empty}}):
            self.bodies[openrouter.SOURCE["url"]] = json.dumps({"data": [plum, build]}).encode()
            # The second run reads the cache.
            for refresh in (("--refresh",), ()):
                with self.subTest(build["id"], refresh=refresh):
                    code, out, _ = self.main("score", "--models", models, "--json", *refresh)
                    entry = json.loads(out)["models"][0]
                    self.assertEqual((code, entry["status"], entry["scores"]), (3, "ambiguous", []))
                    self.assertEqual(entry["matches"]["openrouter"]["candidates"],
                                     ["plum", build["id"].split("/")[1]])

    def test_without_models_uses_active_policy(self):
        policy = self.policy(lambda data: data["routes"].update({
            "crown": {"agent": "orchard-cli", "model": "crown-2-1", "vendor": "orchard", "pool": "bistro"},
        }))
        (self.folder / "cfg/modelier").mkdir(parents=True)
        self.file({"schema": 1, "policy": policy}, "cfg/modelier/config.json")
        code, out, err = self.main("score", "--json")
        self.assertEqual((code, err), (0, ""))
        result = json.loads(out)
        self.assertEqual([(m["agent"], m["model"]) for m in result["models"]], [
            ("bistro-cli", "bistro-grand"),
            ("bistro-cli", "bistro-petit"),
            ("cellar-cli", "cellar-reserve"),
            ("market-cli", "market-basket"),
            ("garden-cli", "garden-sprout"),
            ("orchard-cli", "crown-2-1"),
        ])
        self.assertEqual(result["models"][-1]["status"], "rated")
        self.assertEqual(result["models"][0]["status"], "unrated")

    def test_errors_and_no_scores(self):
        self.download.side_effect = TimeoutError()
        self.assert_error(self.main("score"), "--config")
        self.assert_error(self.main("score", "--policy", str(EXAMPLE)), "unknown")
        self.assert_error(self.main(*self.args, "--scan", self.models), "--scan")
        self.assert_error(self.main(*self.args, "--ref"), "unknown")
        self.page.assert_not_called()
        self.page.side_effect = OSError(MARKER)
        self.assert_error(self.main(*self.args), "Arena")
        self.page.side_effect = None
        self.page.return_value = {"rows": [], "num_rows_total": 0}
        self.assert_error(self.main(*self.args), "Arena")
        self.page.return_value = self.other
        self.assertEqual(self.main(*self.args)[0], 3)


class PlanTests(CliCase):
    def setUp(self):
        super().setUp()
        from test_plan import index, model, pair, scored, scores_file
        lead, low = model("lead"), model("low")
        self.models = self.file({"schema": 1, "models": [lead, low]}, "models.json")
        data = scores_file([scored(lead, pair(2, 3, 1203) + [index(4)]), scored(low, [])])
        self.scores = self.file(data, "scores.json")
        self.args = ("plan", "--models", self.models, "--scores", self.scores)

    def test_text(self):
        code, out, err = self.main(*self.args)
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(lines[:11], [
            "leader:",
            "  orchard-cli/lead: effort high; Arena high: code rank 2, work rank 3, code 1203.00; "
            "Epoch 80.00 (rank 4); coding agent -; by score (score suggests leader): "
            "rank 10 or better in code and work",
            "middle:",
            "lower:",
            "  orchard-cli/low: effort -; Arena -; Epoch -; coding agent -; by score (score suggests lower), "
            "unrated: no Arena code score",
            "reviewers:",
            "  orchard-cli/lead: -",
            "  orchard-cli/low: orchard-cli/lead",
            "shared pools:",
            "warning: orchard-cli/lead: has no reviewer from a different vendor, so high-risk changes "
            "do not have two reviewers",
            "warning: orchard-cli/low: high-risk changes do not have two reviewers from two vendors"])
        self.assertEqual(lines[11], f"Arena (LMArena) {arena.SOURCE['url']} {TIME} CC BY 4.0")
        self.assertIn("Epoch AI, Capabilities & benchmarking", lines[12])
        self.assertEqual(lines[13], f"{openrouter.SOURCE['credit']} {openrouter.SOURCE['url']} {TIME} "
                                    f"{openrouter.SOURCE['license']}")
        self.assertEqual(lines[14:], ["add --out FILE to save the policy"])
        self.assertNotIn("cells", out)

    def test_json_and_out(self):
        target = self.folder / "policy.json"
        code, out, err = self.main(*self.args, "--out", str(target), "--json")
        self.assertEqual((code, err), (0, ""))
        result = json.loads(out)
        self.assertEqual(set(result), {"schema", "kind", "planned_at", "models", "pools", "warnings",
                                       "sources", "policy"})
        self.assertEqual((result["schema"], result["kind"]), (1, "plan"))
        self.assertEqual(result["sources"], json.loads(pathlib.Path(self.scores).read_text())["sources"])
        self.assertEqual(result["sources"]["openrouter"]["credit"], openrouter.SOURCE["credit"])
        self.assertEqual([m["coding_agent"] for m in result["models"]], [None, None])
        self.assertEqual(json.loads(target.read_text()), result["policy"])
        load_policy(target)
        saved = target.read_bytes()
        self.assert_error(self.main(*self.args, "--out", str(target)), "new name")
        self.assertEqual(target.read_bytes(), saved)
        target.unlink()
        code, out, _ = self.main(*self.args, "--out", str(target))
        self.assertEqual(code, 0)
        self.assertNotIn("--out", out)

    def test_white_space_cannot_make_a_second_vendor(self):
        from test_plan import code, model, pair, scored, scores_file
        top, junior = model("top", "Birch"), model("junior", "birch ")
        pools = {name: {"unmetered": True} for name in ("top", "junior")}
        scores = self.file(scores_file([scored(top, pair(1, 1)), scored(junior, code(1200))]), "two.json")

        def answer():
            models = self.file({"schema": 1, "settings": {"pools": pools}, "models": [top, junior]},
                               "two-models.json")
            return self.main("plan", "--models", models, "--scores", scores, "--json")

        self.assert_error(answer(), "models[1].vendor")
        for key, value in [("vendor", " birch"), ("pool", "junior "), ("effort", " low")]:
            junior = dict(model("junior", "birch"), **{key: value})
            self.assert_error(answer(), f"models[1].{key}")

        junior = model("junior", "birch")
        code_, out, err = answer()
        self.assertEqual((code_, err), (0, ""))
        result = json.loads(out)
        self.assertEqual(result["models"][1]["reviewers"], [])
        selected = select_route(load_policy(self.file(result["policy"], "policy.json")), "fast", "review",
                                [], NOW, exclude_vendors=["birch"])
        self.assertIsNone(selected["primary"])

        top, junior = model("top", "Birch Labs"), model("junior", "Cedar Works")
        self.assertEqual(json.loads(answer()[1])["models"][1]["reviewers"], ["orchard-cli/top"])

    def test_no_network_program_or_quota(self):
        blocked = AssertionError("plan must read files only")
        with mock.patch("socket.socket", side_effect=blocked), \
                mock.patch("subprocess.Popen", side_effect=blocked), \
                mock.patch.object(cli, "read_usage", side_effect=blocked):
            self.assertEqual(self.main(*self.args)[0], 0)

    def test_errors_hide_the_text_of_the_files(self):
        empty = self.file({"schema": 1, "models": []}, "empty.json")
        bad = self.file('{"kind": "' + MARKER + '"}', "bad.json")
        broken = self.file(MARKER, "broken.json")
        for arguments, text in [
            (("plan",), "--models"),
            (("plan", "--models", self.models), "--scores"),
            (("plan", "--models", empty, "--scores", self.scores), "needs a model"),
            (("plan", "--models", self.models, "--scores", bad), "--scores"),
            (("plan", "--models", self.models, "--scores", broken), "--scores"),
            ((*self.args, "--scan", bad), "--scan"),
            ((*self.args, "--ref"), "unknown"),
        ]:
            with self.subTest(arguments):
                answer = self.main(*arguments)
                self.assert_error(answer, text)
                self.assertNotIn(MARKER, answer[2])


if __name__ == "__main__":
    unittest.main()
