"""Fictional prepaid pools and HTTPS responses. No real keys or connections."""

import io
import json
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import redirect_stderr, redirect_stdout
from functools import partial
from pathlib import Path
from unittest.mock import Mock, call, patch

from modelier import cli, hook, mcp, usage_provider
from modelier.grade import grade_pool
from modelier.policy import PolicyError, parse_policy


NOW = 1893456000
MARKER = "PRIVATE-TEST"
ENV = {"DEEPSEEK_MEADOW": MARKER, "OPENROUTER_FOREST": "FICTION", "OTHER": "keep"}
UNCAPPED = {"limit": None, "limit_remaining": None, "effective_budget": None}
CREDITS = {"data": {"total_credits": 16.1, "total_usage": 4.1}}
USD = {"currency": "USD", "total_balance": "3.50"}
CNY = {"currency": "CNY", "total_balance": "25.00"}
BALANCE = {"is_available": True, "balance_infos": [CNY, USD]}


def pool(provider="deepseek", currency="USD"):
    return {"reader": {"provider": provider, "key_env": ("DEEPSEEK_MEADOW" if provider == "deepseek"
                                                        else "OPENROUTER_FOREST")},
            "balance": {"currency": currency, "minimum": 2, "warning": 12}}


def policy(wallet):
    return {"schema": 1, "settings": {"pools": {"wallet": wallet}},
            "routes": {"grow": {"pool": "wallet", "agent": "orchard", "model": "pear",
                                "vendor": "garden"}},
            "leaders": [{"route": "grow"}],
            "cells": {"standard": {"*": [{"route": "grow", "rank": 1}]}}}


class PolicyTests(unittest.TestCase):
    def test_reader_validation_and_privacy(self):
        reader = pool()["reader"]
        for bad in (None, [], {}, MARKER, {"provider": "openrouter"}, dict(reader, key=MARKER),
                    dict(reader, url=MARKER), dict(reader, provider=MARKER),
                    dict(reader, provider="DeepSeek"), dict(reader, provider=[]),
                    {MARKER: 42}, *(dict(reader, key_env=value) for value in
                                   (MARKER, None, False, "PATH", "OPENROUTER_FOREST", "DEEPSEEK_",
                                    "DEEPSEEK_MEADOW\n", "DEEPSEEK_bad", "DEEPSEEK_" + "X" * 56))):
            with self.subTest(bad=bad), self.assertRaises(PolicyError) as exc:
                parse_policy(policy(dict(pool(), reader=bad)))
            self.assertNotIn(MARKER, str(exc.exception))

    def test_reader_needs_money_rules(self):
        for bad in ({"reader": pool()["reader"]}, dict(pool(), balance={"warning": 2, "minimum": 1}),
                    dict(pool(), balance={"warning": 2, "currency": "USD"}),
                    pool("openrouter", "CNY"), pool(currency="usd"), pool(currency=MARKER),
                    dict(pool(), blind=True), dict(pool(), unmetered=True), dict(pool(), overflow=True)):
            with self.subTest(bad=bad), self.assertRaises(PolicyError) as exc:
                parse_policy(policy(bad))
            self.assertNotIn(MARKER, str(exc.exception))


class Response(io.BytesIO):
    def __init__(self, data, status=200):
        content = data if isinstance(data, bytes) else json.dumps(data).encode()
        super().__init__(content)
        self.status = status
        self.length = len(content)


class ResolverTests(unittest.TestCase):
    def test_surviving_resolvers_do_not_hold_reader_threads(self):
        with tempfile.TemporaryDirectory() as tmp:
            release = Path(tmp, "release")
            stub = f"""
import pathlib, socket, sys, time
def blocked(*args, **kwargs):
    while not pathlib.Path({str(release)!r}).exists():
        time.sleep(0.01)
    sys.exit(0)
socket.getaddrinfo = blocked
"""
            children = []

            def survive(child):
                children.append(child)

            before = set(threading.enumerate())
            with patch.object(usage_provider, "os", environ=ENV), \
                    patch.object(usage_provider, "_TIMEOUT", 1), \
                    patch.object(usage_provider, "_RESOLVER", stub + usage_provider._RESOLVER), \
                    patch.object(socket, "getaddrinfo", side_effect=AssertionError), \
                    patch.object(subprocess.Popen, "kill", survive):
                callers = ThreadPoolExecutor(max_workers=16)
                try:
                    calls = [callers.submit(usage_provider.read_balance, str(i), pool())
                             for i in range(16)]
                    done, pending = wait(calls, timeout=2)
                    self.assertFalse(pending)
                    callers.shutdown()
                    self.assertTrue(all(task.result() is None for task in done))
                    self.assertFalse(release.exists())
                    self.assertEqual(len(children), 16)
                    self.assertTrue(all(child.poll() is None for child in children))
                    self.assertTrue(all(child.stdout.closed for child in children))
                    self.assertFalse(set(threading.enumerate()) - before)
                finally:
                    release.touch()
                    callers.shutdown()
                    for child in children:
                        child.wait(timeout=3)

    def test_waiting_lookup_leaves_no_process_or_reader_thread(self):
        # Replace getaddrinfo in both interpreters. A lookup in the parent
        # would leave a worker waiting for release after the call returns.
        for count in (1, 16):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as tmp:
                started = Path(tmp, "started")
                released = Path(tmp, "release")
                wait = f"""
import socket, time, pathlib
def blocked(*args, **kwargs):
    pathlib.Path({str(started)!r}).touch()
    end = time.monotonic() + 3
    while time.monotonic() < end and not pathlib.Path({str(released)!r}).exists():
        time.sleep(0.01)
    return []
socket.getaddrinfo = blocked
"""
                release = threading.Event()
                children = []
                popen = subprocess.Popen

                def start(*args, **kwargs):
                    child = popen(*args, **kwargs)
                    children.append(child)
                    return child

                pools = {str(i): pool() for i in range(count)}
                before = set(threading.enumerate())
                try:
                    with patch.object(usage_provider, "os", environ=ENV), \
                            patch.object(usage_provider, "_TIMEOUT", 0.6), \
                            patch.object(usage_provider, "_RESOLVER", wait + usage_provider._RESOLVER), \
                            patch.object(socket, "getaddrinfo", side_effect=lambda *a, **k: release.wait(3)), \
                            patch.object(subprocess, "Popen", side_effect=start) as launch:
                        start_time = time.monotonic()
                        if count == 1:
                            self.assertIsNone(usage_provider.read_balance("0", pools["0"]))
                        else:
                            result = usage_provider.read_live(pools, dict.fromkeys(pools, []),
                                                              orca=None, max_age=1800)
                            self.assertEqual(len(result["problems"]), count)
                            self.assertEqual(result["readings"], [])
                        self.assertLess(time.monotonic() - start_time, 1.5)
                        self.assertTrue(started.exists())
                        self.assertFalse(set(threading.enumerate()) - before)
                        launch.assert_called_once()
                        self.assertEqual(launch.call_args.kwargs["env"], {})
                        self.assertNotIn(MARKER, str(launch.call_args.args))
                        self.assertIsNotNone(children[0].returncode)
                        self.assertNotEqual(children[0].returncode, 0)
                finally:
                    release.set()
                    released.touch()

    def test_numeric_connection_reuses_lookup_and_preserves_hostname(self):
        fake = """
import socket
def answer(host, port, **kwargs):
    assert host == "openrouter.ai" and port == 443
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.7", port))]
socket.getaddrinfo = answer
"""
        with patch.object(usage_provider, "os", environ=ENV), \
                patch.object(usage_provider, "_RESOLVER", fake + usage_provider._RESOLVER), \
                patch.object(socket, "getaddrinfo", side_effect=AssertionError), \
                patch.object(socket, "socket") as factory, \
                patch.object(ssl.SSLContext, "wrap_socket") as wrap, \
                patch.object(subprocess, "Popen", wraps=subprocess.Popen) as launch, \
                patch.object(usage_provider.http.client.HTTPSConnection, "getresponse",
                             side_effect=[Response(CREDITS), Response({"data": UNCAPPED})]):
            row = usage_provider.read_balance("wallet", pool("openrouter"))
            self.assertEqual(row["balance"], 12)
            launch.assert_called_once()
            self.assertEqual(factory.return_value.connect.call_args_list, [call(("192.0.2.7", 443))] * 2)
            self.assertEqual([c.kwargs["server_hostname"] for c in wrap.call_args_list],
                             ["openrouter.ai"] * 2)


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.env = ENV.copy()
        for target in (patch.object(usage_provider, "os", environ=self.env),
                       patch.object(usage_provider.time, "time", return_value=NOW),
                       patch.object(usage_provider.http.client, "HTTPSConnection")):
            self.transport = target.start()
            self.addCleanup(target.stop)
        self.connection = self.transport.return_value

    def replies(self, *items):
        self.connection.getresponse.side_effect = [
            item if isinstance(item, (Response, Exception)) else Response(item) for item in items]

    def check(self, wallet, amount, grade):
        settings = parse_policy(policy(wallet))["settings"]
        row = usage_provider.read_balance("wallet", settings["pools"]["wallet"])
        expected = dict(pool="wallet", window="balance", balance=amount, observed_ts=NOW)
        self.assertEqual(row, expected if amount is not None else None)
        actual = grade_pool("wallet", [row] if row else [], settings, NOW)
        self.assertEqual(actual["grade"], grade)

    def test_openrouter_addresses_and_key(self):
        self.replies(CREDITS, {"data": UNCAPPED})
        self.check(pool("openrouter"), 12, "GREEN")
        self.assertEqual(self.transport.call_count, 2)
        for args, kwargs in self.transport.call_args_list:
            self.assertEqual(args, ("openrouter.ai",))
            self.assertTrue(0 < kwargs["timeout"] <= 5)
        headers = {"Authorization": "Bearer FICTION"}
        self.assertEqual(self.connection.request.call_args_list,
                         [call("GET", "/api/v1/credits", headers=headers),
                          call("GET", "/api/v1/key", headers=headers)])
        self.assertEqual(self.connection.close.call_count, 2)

    def test_smaller_of_remaining_cap_and_account_credit(self):
        for remaining, amount, grade in [(0, 0, "RED"), (2, 2, "RED"), (7, 7, "AMBER"), (20, 12, "GREEN")]:
            self.replies(CREDITS, {"data": dict(UNCAPPED, limit=30, limit_remaining=remaining, usage=50)})
            self.check(pool("openrouter"), amount, grade)
        self.replies({"data": {"total_credits": 2.2, "total_usage": 0.2}},
                     {"data": dict(UNCAPPED, limit=5, limit_remaining=5)})
        self.check(pool("openrouter"), 2, "RED")

    def test_effective_budget_can_block_even_an_uncapped_key(self):
        for left, cap, amount, grade in [(-2, None, 0, "RED"), (0, None, 0, "RED"),
                                         (0.5, None, 0.5, "RED"), (3, 10, 3, "AMBER"),
                                         (10, 5, 5, "AMBER"), (50, 20, 12, "GREEN")]:
            key = dict(limit=cap, limit_remaining=cap, effective_budget={"remaining_usd": left})
            self.replies(CREDITS, {"data": key})
            self.check(pool("openrouter"), amount, grade)

    def test_effective_budget_must_be_explicit_and_valid(self):
        self.replies(CREDITS, {"data": {"limit": None, "limit_remaining": None}})
        self.check(pool("openrouter"), None, "UNKNOWN")
        for bad in (False, 3, "0", [], {}, *({"remaining_usd": value} for value in
                                           (True, None, "5", {}, 1e16))):
            self.replies(CREDITS, {"data": dict(UNCAPPED, effective_budget=bad)})
            self.check(pool("openrouter"), None, "UNKNOWN")

    def test_no_partial_openrouter_reading(self):
        for bad in ({}, {"limit": 5}, {"limit": 5, "limit_remaining": None},
                    {"limit_remaining": -1}, {"limit_remaining": False}, {"limit_remaining": "9"},
                    {"limit": 5, "limit_remaining": 7}, {"limit": None, "limit_remaining": 4},
                    {"currency": "CNY", "limit_remaining": 7}):
            self.replies(CREDITS, {"data": dict(bad, effective_budget=None)})
            self.check(pool("openrouter"), None, "UNKNOWN")
        self.replies(CREDITS, Response(MARKER, 403))
        self.check(pool("openrouter"), None, "UNKNOWN")
        for credits, used in [(True, 0), (-1, 0), (42, -1), (42, 43), ("20", 1), (1e16, 1)]:
            self.replies({"data": {"total_credits": credits, "total_usage": used}},
                         {"data": dict(UNCAPPED, limit=10, limit_remaining=9)})
            self.check(pool("openrouter"), None, "UNKNOWN")

    def test_deepseek_currency_and_address(self):
        self.replies(BALANCE, BALANCE)
        self.check(pool(), 3.5, "AMBER")
        self.transport.assert_called_once()
        self.assertEqual(self.transport.call_args.args, ("api.deepseek.com",))
        self.connection.request.assert_called_once_with(
            "GET", "/user/balance", headers={"Authorization": "Bearer " + MARKER})
        self.check(pool(currency="CNY"), 25, "GREEN")
        self.replies({"is_available": False, "balance_infos": [dict(USD, total_balance="0")]})
        self.check(pool(), 0, "RED")

    def test_bad_or_ambiguous_deepseek_reply(self):
        for rows in (None, {}, [], [CNY], [USD, USD], [None], [{}],
                     *([dict(USD, total_balance=value)] for value in
                       ("-3", "1e2", "NaN", " 5", "1" * 16, None, True, 12))):
            self.replies(dict(BALANCE, balance_infos=rows))
            self.check(pool(), None, "UNKNOWN")
        for reply in (dict(BALANCE, is_available=False), dict(BALANCE, is_available=1),
                      dict(BALANCE, error=MARKER), {"balance_infos": [USD]}, b'{"a":1,"a":2}',
                      b"\xff", [], b"{" + MARKER.encode(), b"NaN"):
            self.replies(reply)
            self.check(pool(), None, "UNKNOWN")

    def test_missing_or_unsafe_key_never_connects(self):
        del self.env["DEEPSEEK_MEADOW"]
        self.check(pool(), None, "UNKNOWN")
        for value in ("", " ", "\r\n more", "é", "a b"):
            self.env["DEEPSEEK_MEADOW"] = value
            self.check(pool(), None, "UNKNOWN")
        self.transport.assert_not_called()

    def test_direct_call_cannot_send_another_providers_key(self):
        wallet = pool()
        wallet["reader"]["key_env"] = "OPENROUTER_FOREST"
        self.assertIsNone(usage_provider.read_balance("wallet", wallet))
        self.transport.assert_not_called()

    def test_redirect_and_http_errors_do_not_retry_or_expose_data(self):
        for status in (301, 302, 307, 308, 401, 403, 429, 500):
            self.replies(Response(BALANCE, status))
            self.check(pool(), None, "UNKNOWN")
        self.assertEqual(self.transport.call_count, 8)
        self.assertEqual(self.connection.request.call_count, 8)

    def test_bounded_response_and_truncation(self):
        body = json.dumps(BALANCE).encode().ljust(65536)
        self.replies(body)
        self.check(pool(), 3.5, "AMBER")
        for length in (None, 65537, 65538):
            reply = Response(body + b" ")
            reply.length = length
            self.replies(reply)
            self.check(pool(), None, "UNKNOWN")
        reply = Response(body[:200])
        reply.length = 300
        self.replies(reply)
        self.check(pool(), None, "UNKNOWN")

    def test_deadline_even_when_connect_stalls(self):
        release = threading.Event()
        self.connection.connect.side_effect = lambda: release.wait(2)
        self.connection.close.side_effect = release.set
        try:
            with patch.object(usage_provider, "_TIMEOUT", 0.05):
                self.check(pool(), None, "UNKNOWN")
            self.assertTrue(release.is_set())
        finally:
            release.set()
        self.connection.request.assert_not_called()

    def test_silent_providers_share_one_deadline(self):
        names = [f"pool{i:02d}" for i in range(16)]
        pools = {name: pool() for name in names}
        waiting = threading.Barrier(len(names))
        workers = []

        def connect(host, **kwargs):
            client, peer = socket.socketpair()
            self.addCleanup(peer.close)
            self.addCleanup(client.close)
            client.settimeout(2)
            connection = Mock(sock=client, close=client.close)

            def wait_for_headers():
                workers.append(threading.current_thread())
                waiting.wait(timeout=1)
                client.recv(1)
                raise OSError

            connection.getresponse.side_effect = wait_for_headers
            return connection

        self.transport.side_effect = connect
        start = time.monotonic()
        with patch.object(usage_provider, "_TIMEOUT", 0.3):
            result = usage_provider.read_live(pools, dict.fromkeys(names, []), orca=None, max_age=1800)
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(len(set(workers)), len(names))
        self.assertFalse(any(t.is_alive() for t in workers))
        self.assertEqual(result["problems"], [dict(pool=n, reason="provider_failed") for n in names])

    def test_deadline_interrupts_a_response_that_owns_the_socket(self):
        client, peer = socket.socketpair()
        self.addCleanup(peer.close)
        self.addCleanup(client.close)
        client.settimeout(2)
        peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 500\r\nConnection: close\r\n\r\n{")
        workers = []

        def response():
            workers.append(threading.current_thread())
            reply = usage_provider.http.client.HTTPResponse(client)
            reply.begin()
            # Match HTTPConnection.getresponse when the server sends Connection: close.
            self.connection.sock = None
            client.close()
            return reply

        self.connection.sock = client
        self.connection.getresponse.side_effect = response
        with patch.object(usage_provider, "_TIMEOUT", 0.1):
            self.check(pool(), None, "UNKNOWN")
        self.assertEqual(len(workers), 1)
        self.assertFalse(workers[0].is_alive())
        self.assertEqual(client.fileno(), -1)
        self.connection.close.assert_called_once()

    def test_failure_is_local_and_excludes_orca_fallback(self):
        pools = {"a": pool(), "b": pool("openrouter"), "c": {}, "d": pool()}
        self.replies(CREDITS, {"data": dict(UNCAPPED, limit=10, limit_remaining=9)})

        def connect(host, **kwargs):
            if host == "api.deepseek.com":
                raise OSError(MARKER)
            return self.connection

        self.transport.side_effect = connect
        orca = Mock(return_value=dict(readings=[], problems=[], withheld=["c"]))
        result = usage_provider.read_live(pools, {"a": [], "b": [], "c": ["weekly"]},
                                          orca=orca, max_age=90)
        orca.assert_called_once_with(["c"], required_windows={"c": ["weekly"]}, max_age=90,
                                     env={"OTHER": "keep"})
        self.assertEqual(result, {"readings": [dict(pool="b", balance=9, window="balance",
                                                    observed_ts=NOW)],
                                  "problems": [dict(pool="a", reason="provider_failed")],
                                  "withheld": ["c"]})

    def test_orca_subprocess_gets_no_reader_key_and_cannot_replace_a_failed_read(self):
        pools = {"wallet": pool(), "other": {}}
        self.replies(TimeoutError(MARKER))
        account = {"provider": "wallet", "status": "ok", "updatedAt": NOW * 1000,
                   "weekly": {"usedPercent": 1}}
        data = {"result": {"rateLimits": {"one": account, "two": dict(account, provider="other")}}}
        orca = partial(cli.read_usage, clock=lambda: NOW, wait=lambda _: None)
        with patch("modelier.usage_orca.subprocess.run") as run:
            run.return_value.stdout = json.dumps(data).encode()
            usage = usage_provider.read_live(pools, {"wallet": [], "other": []},
                                              orca=orca, max_age=1800)
        run.assert_called_once()
        self.assertNotIn("DEEPSEEK_MEADOW", run.call_args.kwargs["env"])
        self.assertEqual([row["pool"] for row in usage["readings"]], ["other"])
        self.assertEqual(usage["problems"], [{"pool": "wallet", "reason": "provider_failed"}])

    def test_status_sources(self):
        for provider, responses, expected in (
            ("openrouter", [CREDITS, {"data": UNCAPPED}], "openrouter"),
            ("deepseek", [BALANCE], "deepseek"),
            ("deepseek", [TimeoutError(MARKER)], None),
        ):
            with self.subTest(provider=provider, expected=expected):
                self.replies(*responses)
                result = cli.status.status(parse_policy(policy(pool(provider))))
                self.assertEqual(result["pools"][0]["source"], expected)
                self.assertNotIn(pool(provider)["reader"]["key_env"], json.dumps(result))

    def test_commands_and_hook(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "policy.json")
            path.write_text(json.dumps(policy(pool())))
            config = Path(tmp, "config.json")
            config.write_text(json.dumps(dict(schema=1, policy=path.name, mode="block")))
            options = ["--tier", "standard", "--domain", "coding"]
            for command, args in (("route", options), ("leader", []), ("status", []),
                                  ("failover", options + ["--failed", "grow"])):
                self.replies(BALANCE)
                with redirect_stdout(io.StringIO()) as out:
                    cli.main([command, "--policy", str(path), "--json", *args])
                self.assertIn("AMBER", out.getvalue())
                self.assertNotIn(MARKER, out.getvalue())
            self.replies(BALANCE)
            result = mcp._call(config, "route", {"tier": "standard", "domain": "coding"})
            self.assertEqual(result["structuredContent"]["primary"]["grade"], "AMBER")
            command = "MODELIER_TASK=standard/coding tool orchestration worker-start --agent orchard --model pear"
            event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
            self.replies(BALANCE, TimeoutError(MARKER))
            self.assertIsNone(hook.run(io.StringIO(event), config, cli._metered_pools))
            result = hook.run(io.StringIO(event), config, cli._metered_pools)
            self.assertIn("pool_UNKNOWN", str(result))
            self.assertNotIn(MARKER, str(result))
            self.assertEqual(self.transport.call_count, 7)

    def test_explicit_sources_and_test_clock(self):
        del self.env["OPENROUTER_FOREST"]
        row = b'[{"pool":"wallet","window":"weekly"}]'
        with patch.object(cli, "_load", return_value=parse_policy(policy(pool()))), \
                patch.object(cli, "read_command", return_value=row) as command, \
                patch.object(cli, "_read_file", return_value=json.loads(row)) as file:
            args = ["route", "--policy", "policy", "--tier", "standard", "--domain", "coding", "--json"]
            for option in ("--usage", "--usage-command"):
                with redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(cli.main(args + [option, "source"]), 2)
                self.assertIn("multiple sources", err.getvalue())
            command.assert_called_once_with("source", env={"OTHER": "keep"})
            file.return_value = []
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(cli.main(args + ["--usage", "-", "--now", "2030-01-01T00:00:00Z"]), 2)
            self.assertIn("--now", err.getvalue())
            self.transport.assert_not_called()
            self.replies(BALANCE)
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(args + ["--usage", "-"]), 0)
            self.assertEqual(json.loads(out.getvalue())["primary"]["grade"], "AMBER")
