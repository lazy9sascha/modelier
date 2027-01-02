"""Exercise the stdio protocol with fictional policies and a fake Orca."""

import io
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from modelier import mcp, status
from modelier.failover import select_failover
from modelier.leader import select_leader
from modelier.policy import load_policy
from modelier.route import select_route


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "policy.json"
NOW = 1893456000
PRIVATE = "private-marker"
ARGS = {"tier": "standard", "domain": "coding"}


def message(method, request_id=None, **params):
    request = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        request["id"] = request_id
    if params:
        request["params"] = params
    return (json.dumps(request) + "\n").encode()


def initialize(version="2025-11-25"):
    return message("initialize", 0, protocolVersion=version, capabilities={},
                   clientInfo={"name": "orchard", "version": "1"})


def tool(name, args, request_id=1):
    return message("tools/call", request_id, name=name, arguments=args)


class McpCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = self.root / (PRIVATE + ".json")
        self.config.write_text(json.dumps({"schema": 1, "policy": str(EXAMPLE)}))
        self.usage = {"readings": [{"pool": "bistro", "observed_ts": NOW, "used_pct": 95, "window": "5h"}],
                      "withheld": ["cellar"], "problems": [{"pool": "cellar", "reason": "missing"}]}
        reader = patch.object(status, "read_usage", return_value=self.usage)
        self.read = reader.start()
        self.addCleanup(reader.stop)
        timer = patch.object(status.time, "time", return_value=NOW)
        timer.start()
        self.addCleanup(timer.stop)

    def session(self, *lines):
        output = io.BytesIO()
        mcp._serve(self.config, io.BytesIO(b"".join(lines)), output)
        self.assertNotIn(PRIVATE.encode(), output.getvalue())
        replies = [json.loads(line) for line in output.getvalue().splitlines()]
        for reply in replies:
            self.assertEqual(reply["jsonrpc"], "2.0")
            self.assertIn("id", reply)
        return replies

    def data(self, reply):
        result = reply["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(result["content"][0]["type"], "text")
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        return result["structuredContent"]

    def test_handshake_and_tools(self):
        for requested, negotiated in (("2025-06-18", "2025-06-18"), ("future", "2025-11-25")):
            start, ping, listing = self.session(initialize(requested), message("notifications/initialized"),
                                                 message("ping", "fruit"), message("tools/list", 2))
            result = start["result"]
            self.assertEqual(result["protocolVersion"], negotiated)
            self.assertEqual(result["capabilities"], {"tools": {}})
            self.assertEqual(result["serverInfo"]["name"], "modelier")
            self.assertLess(len(result["instructions"]), 600)
            self.assertIn("If the policy has reservations, set reserve to true for a real start.",
                          result["instructions"])
            for word in ("route", "worker", "author", "review"):
                self.assertIn(word, result["instructions"])
            self.assertEqual((ping["id"], ping["result"]), ("fruit", {}))
            route, summary, leader, failover = listing["result"]["tools"]
            self.assertEqual([route["name"], summary["name"], leader["name"], failover["name"]],
                             ["route", "status", "leader", "failover"])
            self.assertIn("recommends only", failover["description"])
            self.assertIn("A 429 response, a timeout, a login error or a lost process is not such a message.",
                          failover["description"])
            self.assertEqual(set(failover["inputSchema"]["properties"]),
                             {"tier", "domain", "failed", "limit_reached", "author"})
            self.assertEqual(set(failover["inputSchema"]["required"]), {"tier", "domain", "failed"})
            self.assertIn("recommends only", leader["description"])
            self.assertIn("unknown is not a reason to hand off", leader["description"])
            self.assertEqual(set(leader["inputSchema"]["properties"]), {"current", "exclude"})
            self.assertNotIn("required", leader["inputSchema"])
            for item in (route, summary, leader, failover):
                self.assertEqual(item["annotations"]["readOnlyHint"], item is not route)
                self.assertFalse(item["inputSchema"]["additionalProperties"])
            self.assertEqual(set(route["inputSchema"]["properties"]), {"tier", "domain", "author", "reserve"})
            self.assertFalse(route["inputSchema"]["properties"]["reserve"]["default"])
            self.assertEqual(set(route["inputSchema"]["required"]), {"tier", "domain"})
            self.assertEqual(summary["inputSchema"]["properties"], {})
        self.read.assert_not_called()

    def test_route_only_reads_its_cell_and_excludes_authors(self):
        args = dict(ARGS, author=["gardener", "sommelier"])
        reply = self.session(initialize(), tool("route", args))[1]
        self.read.assert_called_once_with(["bistro", "cellar"], max_age=1800,
                                          required_windows={"bistro": [], "cellar": []})
        result = self.data(reply)
        expected = select_route(load_policy(EXAMPLE), "standard", "coding", self.usage["readings"],
                                NOW, max_age=1800, authors=args["author"], withheld=["cellar"])
        self.assertEqual(result, dict(expected, usage_problems=self.usage["problems"]))
        self.assertIsNone(result["primary"])
        self.assertEqual([r["reason"] for r in result["rejected"]],
                         ["excluded_vendor", "overflow_not_permitted", "excluded_vendor"])

    def test_leader_reads_each_leader_pool_once(self):
        policy = load_policy(EXAMPLE)
        reply = self.session(initialize(), tool("leader", {"current": "cook", "exclude": ["grocer"]}))[1]
        self.read.assert_called_once_with(
            ["bistro", "cellar", "market", "market_direct"], max_age=1800,
            required_windows={"bistro": ["5h", "weekly"], "cellar": ["weekly"],
                              "market": [], "market_direct": []})
        result = self.data(reply)
        expected = select_leader(policy, "cook", self.usage["readings"], NOW, exclude=["grocer"], max_age=1800)
        self.assertEqual(result, dict(expected, usage_problems=self.usage["problems"]))
        self.assertEqual(result["current"]["action"], "handoff")
        self.assertIsNone(result["next"])
        self.assertEqual([r["reason"] for r in result["rejected"]],
                         ["shares_pool_bistro", "pool_UNKNOWN", "excluded_route"])

    def test_leader_errors(self):
        bad = [[], {"current": PRIVATE}, {"current": None}, {"current": 1}, {"exclude": "cook"},
               {"exclude": [PRIVATE]}, {"exclude": [{}]}, {"policy": PRIVATE}, {"allow_overflow": ["bistro"]}]
        replies = self.session(initialize(), *[tool("leader", args, i) for i, args in enumerate(bad, 1)])
        for reply in replies[1:]:
            self.assertTrue(reply["result"]["isError"])
        self.config.write_text(json.dumps({"schema": 1, "policy": str(ROOT / "examples" / "one-subscription.json")}))
        reply = self.session(initialize(), tool("leader", {}))[1]
        self.assertTrue(reply["result"]["isError"])
        self.assertTrue(reply["result"]["content"][0]["text"].startswith("leaders: "))
        self.read.assert_not_called()

    def test_failover_reads_the_cell_and_the_failed_route_once(self):
        args = dict(ARGS, failed="grocer", limit_reached=True, author=["sommelier"])
        reply = self.session(initialize(), tool("failover", args))[1]
        self.read.assert_called_once_with(
            ["bistro", "cellar", "market", "market_direct"], max_age=1800,
            required_windows={"bistro": [], "cellar": [], "market": [], "market_direct": []})
        result = self.data(reply)
        expected = select_failover(load_policy(EXAMPLE), "standard", "coding", "grocer",
                                   self.usage["readings"], NOW, limit_reached=True, max_age=1800,
                                   authors=["sommelier"], withheld=["cellar"])
        self.assertEqual(result, dict(expected, usage_problems=self.usage["problems"]))
        self.assertEqual(result["failed"]["action"], "replace")
        result = self.data(self.session(initialize(), tool("failover", dict(ARGS, failed="grocer")))[1])
        self.assertEqual(result["failed"]["action"], "unknown")

    def test_failover_errors(self):
        args = dict(ARGS, failed="cook")
        bad = [None, {}, ARGS, dict(args, failed=PRIVATE), dict(args, failed=None), dict(args, failed=[]),
               dict(args, tier=PRIVATE), dict(args, domain=[]), dict(args, limit_reached="false"),
               dict(args, limit_reached=1), dict(args, limit_reached=None), dict(args, author="cook"),
               dict(args, author=[PRIVATE]), dict(args, author=[{}]), dict(args, allow_overflow=["bistro"]),
               dict(args, policy=PRIVATE)]
        replies = self.session(initialize(), *[tool("failover", item, i) for i, item in enumerate(bad, 1)])
        self.assertEqual(len(replies), len(bad) + 1)
        for reply in replies[1:]:
            self.assertTrue(reply["result"]["isError"])
        self.read.assert_not_called()

    def test_protocol_errors_and_notifications(self):
        replies = self.session(b"{\n", b"\xff\n", b"NaN\n", b"[" * 3000 + b"\n", b"{}\n",
                               message("ping", False), message("initialize"), message("tools/list", 1),
                               message("initialize", 2), initialize(), message("unknown"),
                               message("tools/call", name="status"), message(PRIVATE, 3),
                               message("tools/call", 4, name=PRIVATE), message("ping", 5))
        self.assertEqual([r.get("error", {}).get("code") for r in replies],
                         [-32700] * 4 + [-32600, -32600, -32002, -32602, None, -32601, -32602, None])
        self.assertEqual([r["id"] for r in replies], [None] * 6 + [1, 2, 0, 3, 4, 5])
        self.read.assert_not_called()

    def test_tool_errors_do_not_echo_or_stop(self):
        bad = [None, [], {}, dict(ARGS, domain=PRIVATE), dict(ARGS, tier=[]),
               dict(ARGS, author=PRIVATE), dict(ARGS, author=[PRIVATE]), dict(ARGS, author=[{}]),
               dict(ARGS, allow_overflow=["bistro"]), dict(ARGS, policy=PRIVATE)]
        lines = [tool("route", args, i) for i, args in enumerate(bad, 1)]
        replies = self.session(initialize(), *lines, tool("status", {"config": PRIVATE}, 11),
                               message("tools/call", 12, name="status"))
        for reply in replies[1:-1]:
            self.assertTrue(reply["result"]["isError"])
            self.assertTrue(reply["result"]["content"][0]["text"])
        names = ["bistro", "cellar", "market", "market_direct"]
        self.read.assert_called_once_with(names, max_age=1800,
                                          required_windows={name: [] for name in names})
        self.assertEqual(self.data(replies[-1]), status.status(status.read_policy(self.config)))

    def test_reload_config_and_policy_during_session(self):
        session = mcp._Session(self.config)
        session.reply(initialize())
        path = self.root / "menu.json"
        self.config.unlink()
        for change, line, word in (
            (lambda: None, tool("status", {}, 1), "config"),
            (lambda: self.config.write_text(PRIVATE), tool("route", ARGS, 2), "config"),
            (lambda: self.config.write_text('{"schema":1,"policy":"menu.json"}'), tool("status", {}, 3), "policy"),
            (lambda: path.write_text(json.dumps({PRIVATE: 1})), tool("route", ARGS, 4), "policy"),
        ):
            change()
            reply = session.reply(line)
            self.assertTrue(reply["result"]["isError"])
            self.assertIn(word, reply["result"]["content"][0]["text"])
            self.assertNotIn(PRIVATE, str(reply))
        path.write_bytes(EXAMPLE.read_bytes())
        self.assertEqual(self.data(session.reply(tool("route", ARGS, 5)))["primary"]["route"], "gardener")
        path.write_bytes((ROOT / "examples" / "one-subscription.json").read_bytes())
        self.assertEqual(self.data(session.reply(tool("status", {}, 6)))["pools"][0]["pool"], "orchard")
        self.read.side_effect = RuntimeError(PRIVATE)
        reply = session.reply(tool("route", ARGS, 7))
        self.assertTrue(reply["result"]["isError"])
        self.assertNotIn(PRIVATE, str(reply))

    def test_bounded_input_resynchronizes(self):
        with patch.object(mcp, "_MAX_LINE", 256):
            replies = self.session(initialize(), b"x" * 2048 + message("ping", 9), message("ping", 10))
        self.assertEqual([r["id"] for r in replies], [0, None, 10])
        self.assertEqual(replies[1]["error"]["code"], -32700)

    def test_policy_labels_and_string_ids(self):
        policy = json.loads(EXAMPLE.read_text())
        policy["routes"]["gardener"].update(model="chef/pro@1.5", vendor="Chef / Cook")
        (self.root / "menu.json").write_text(json.dumps(policy))
        self.config.write_text('{"schema":1,"policy":"menu.json"}')
        _, route, summary = self.session(initialize(), tool("route", ARGS, "client@1.0"),
                                         tool("status", {}, "batch / item"))
        self.assertEqual((route["id"], summary["id"]), ("client@1.0", "batch / item"))
        primary = self.data(route)["primary"]
        self.assertEqual((primary["model"], primary["vendor"]), ("chef/pro@1.5", "Chef / Cook"))
        cell = next(c for c in self.data(summary)["cells"] if c["domain"] == "coding")
        self.assertEqual(cell["primary"], primary)

    def test_ping_before_initialize_does_not_enable_tools(self):
        ping, blocked, start = self.session(message("ping", 1), message("tools/list", 2), initialize())
        self.assertEqual(ping["result"], {})
        self.assertEqual(blocked["error"]["code"], -32002)
        self.assertIn("capabilities", start["result"])
        self.read.assert_not_called()

    def test_null_optional_fields_match_omission(self):
        _, ping, listing, cursor, summary, omitted, route, missing = self.session(
            initialize(), b'{"jsonrpc":"2.0","id":1,"method":"ping","params":null}\n',
            b'{"jsonrpc":"2.0","id":2,"method":"tools/list","params":null}\n',
            message("tools/list", 3, cursor=None), tool("status", None, 4),
            message("tools/call", 5, name="status"), tool("route", None, 6),
            message("tools/call", 7, name="route"))
        self.assertEqual(ping["result"], {})
        self.assertEqual(listing["result"]["tools"], cursor["result"]["tools"])
        self.assertEqual(self.data(summary), self.data(omitted))
        self.assertTrue(route["result"]["isError"])
        self.assertEqual(route["result"], missing["result"])

    def test_other_false_values_are_invalid(self):
        _, params, cursor, args = self.session(
            initialize(), b'{"jsonrpc":"2.0","id":1,"method":"ping","params":false}\n',
            message("tools/list", 2, cursor=""), tool("status", [], 3))
        self.assertEqual(params["error"]["code"], -32602)
        self.assertEqual(cursor["error"]["code"], -32602)
        self.assertTrue(args["result"]["isError"])
        self.read.assert_not_called()

    def process(self):
        fake = self.root / "fake orca"
        fake.write_text("""#!/usr/bin/env python3
import json, sys, time
assert sys.argv[1:] == ["account", "list", "--json"]
print("private-marker", file=sys.stderr)
limits = {p: dict(provider=p, status="ok", updatedAt=int(time.time()*1000), weekly=dict(usedPercent=8),
                  account="private-marker") for p in ("bistro", "cellar", "market", "market-direct")}
print(json.dumps({"result": {"rateLimits": limits}}))
""")
        fake.chmod(0o700)
        env = dict(os.environ, ORCA_CLI_COMMAND=str(fake), PYTHONPATH=str(ROOT / "src"))
        return subprocess.Popen([sys.executable, "-B", "-m", "modelier", "mcp", "--config", str(self.config)],
                                env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def handshake(self, process):
        process.stdin.write(initialize())
        process.stdin.flush()
        if not select.select([process.stdout], [], [], 10)[0]:
            process.kill()
            self.fail("initialize was not flushed")
        self.assertEqual(json.loads(process.stdout.readline())["id"], 0)

    def test_full_process(self):
        with self.process() as process:
            self.handshake(process)
            lines = [message("notifications/initialized"), message("ping", 1), message("tools/list", 2),
                     tool("route", dict(ARGS, author=["gardener"]), 3), tool("status", {}, 4)]
            out, err = process.communicate(b"".join(lines), timeout=15)
            self.assertEqual((process.returncode, err), (0, b""))
            self.assertNotIn(PRIVATE.encode(), out)
            replies = [json.loads(line) for line in out.splitlines()]
            self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4])
            self.assertEqual(self.data(replies[2])["primary"]["route"], "cook")
            self.assertEqual(len(self.data(replies[3])["cells"]), 5)

    def test_interrupt_and_closed_output(self):
        # A background shell job ignores SIGINT, and the server would inherit that.
        # A child does not inherit a Python handler. It starts with the default action.
        old = signal.signal(signal.SIGINT, signal.default_int_handler)
        self.addCleanup(signal.signal, signal.SIGINT, old)
        for interrupt in (True, False):
            with self.process() as process:
                self.handshake(process)
                if interrupt:
                    process.send_signal(signal.SIGINT)
                else:
                    process.stdout.close()
                    process.stdin.write(message("ping", 2))
                    process.stdin.flush()
                self.assertEqual(process.wait(timeout=10), 0)
                self.assertEqual(process.stderr.read(), b"")
