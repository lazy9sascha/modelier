"""Fictional quota and isolated state, including two competing CLI processes."""

import copy
import json
import os
import stat
import subprocess
import sys
from unittest import mock

from modelier import mcp, reservations, status
from modelier.grade import grade_pool
from modelier.policy import PolicyError, parse_policy
from modelier.route import select_route
from test_cli import CliCase, MARKER, NOW, ROOT, TIME, reading


def menu():
    names = ("pear", "plum")
    return {
        "schema": 1,
        "settings": {
            "pools": {name: {} for name in names},
            "reservations": {"ttl_seconds": 120, "tiers": {"standard": {"weekly": 10, "5h": 7.5}}},
        },
        "routes": {name: dict(agent=name, model="fruit", vendor=name, pool=name) for name in names},
        "cells": {"standard": {"*": [dict(route=name, rank=1) for name in names]}},
        "leaders": [dict(route=name) for name in names],
    }


class Reservations(CliCase):
    def setUp(self):
        super().setUp()
        self.data = menu()
        self.rows = [reading("pear", 80), reading("plum", 82)]
        self.state = self.folder / "state" / "modelier" / "reservations.json"
        for patch in (mock.patch.dict(os.environ, HOME=str(self.folder),
                                      XDG_STATE_HOME=str(self.folder / "state"),
                                      XDG_CONFIG_HOME=str(self.folder / "config")),
                      mock.patch("time.time", return_value=NOW)):
            patch.start()
            self.addCleanup(patch.stop)

    def args(self, rows=None):
        return ("--policy", self.file(self.data, "menu.json"), "--usage",
                self.file(self.rows if rows is None else rows))

    def pick(self, *flags, rows=None, code=0):
        actual, out, err = self.route(*self.args(rows), *flags, "--json")
        self.assertEqual((actual, err), (code, ""))
        return json.loads(out)

    def command(self, *args):
        code, out, err = self.main(*args, "--json")
        self.assertEqual((code, err), (0, ""))
        return json.loads(out)

    def test_policy_checks(self):
        for config in (None, {}, {"ttl_seconds": 1}, {"tiers": {}},
                       *[{"ttl_seconds": ttl, "tiers": {"standard": {"weekly": 2}}}
                         for ttl in [True, -1, 0, 1.5, 365 * 86400 + 1]],
                       *[{"ttl_seconds": 1, "tiers": tiers}
                         for tiers in ({}, {"unknown": {"5h": 2}}, {"standard": {}},
                                       {"standard": {"balance": 1}}, {"fast": {"!": 1}},
                                       {"standard": {"weekly": False}}, {"fast": {"weekly": 0}},
                                       {"fast": {"5h": 101}}, {"fast": {"5h": float("nan")}})]):
            self.data["settings"]["reservations"] = config
            with self.subTest(config=config), self.assertRaisesRegex(PolicyError, "settings.reservations"):
                parse_policy(self.data)

    def test_missing_config_tier_or_window(self):
        config = self.data["settings"].pop("reservations")
        with mock.patch("modelier.cli.read_usage", side_effect=AssertionError):
            self.assert_error(self.route("--reserve", policy=self.file(self.data)), "settings.reservations")
        self.data["settings"]["reservations"] = dict(config, tiers={"fast": {"5h": 2}})
        self.assert_error(self.route(*self.args(), "--reserve"), "tiers.standard")
        self.data["settings"]["reservations"] = dict(config, tiers={"standard": {"5h": 2}})
        self.assert_error(self.route(*self.args(), "--reserve"), "percentage for pool pear, window weekly")
        self.assertFalse(self.state.exists())

    def test_missing_percentage_names_the_extra_pool_and_window(self):
        self.data["routes"]["pear"]["extra_pools"] = ["vine"]
        self.data["settings"]["pools"]["vine"] = {}
        rows = [reading("pear", 5), reading("vine", 8, "monthly")]
        self.assert_error(self.route(*self.args(rows), "--reserve"), "pool vine, window monthly")
        self.assertFalse(self.state.exists())

    def test_reserve_rejects_test_time_without_pruning(self):
        self.pick("--reserve")
        before = self.state.read_bytes()
        result = self.route(*self.args(), "--reserve", "--now", "2031-01-01T00:00:00Z")
        self.assert_error(result, "--reserve cannot be used with --now")
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(self.pick("--now", TIME)["primary"]["pool"], "plum")

    def test_no_config_ignores_state_and_output_is_unchanged(self):
        args = self.args()
        before = [self.route(*args, *flags) for flags in [(), ("--json",)]]
        self.assertFalse(self.state.parent.exists())
        self.pick("--reserve")
        del self.data["settings"]["reservations"]
        with mock.patch.object(reservations, "_path", side_effect=AssertionError):
            self.assertEqual([self.route(*self.args(), *flags) for flags in [(), ("--json",)]], before)

    def test_fallback_and_cross_tier_query_use_saved_amounts(self):
        self.data["cells"]["fast"] = self.data["cells"]["standard"]
        with mock.patch.dict(os.environ, XDG_STATE_HOME=""):
            self.pick("--reserve")
            path = self.folder / ".local" / "state" / "modelier" / "reservations.json"
            self.assertTrue(path.is_file())
            self.assertFalse(self.state.exists())
            self.data["settings"]["reservations"]["tiers"]["standard"]["weekly"] = 1
            result = self.result(self.rows, tier="fast", policy=self.file(self.data, "menu.json"))
            self.assertEqual(result["primary"]["pool"], "plum")

    def test_relative_state_home_is_ignored(self):
        with mock.patch.dict(os.environ, XDG_STATE_HOME="relative"):
            path = self.folder / ".local" / "state" / "modelier" / "reservations.json"
            self.assertEqual(reservations._path(), path)
            self.pick("--reserve")
            self.assertTrue(path.is_file())

    def test_reserve_show_release_and_no_selection(self):
        self.assertEqual(self.main("reservations"), (0, "no open reservations\n", ""))
        self.assertIsNone(self.pick("--reserve", rows=[], code=3)["primary"])
        self.assertFalse(self.state.exists())
        first = self.pick("--reserve")
        ident = first["reservation_id"]
        self.assertEqual(first["primary"]["pool"], "pear")
        content = self.state.read_bytes()
        self.assertEqual(self.pick()["primary"]["pool"], "plum")
        self.assertEqual(self.state.read_bytes(), content)
        self.assertEqual(self.command("reservations")["reservations"], [
            dict(id=ident, tier="standard", created_ts=NOW, expires_ts=NOW + 120,
                 pools={"pear": {"weekly": 10, "5h": 7.5}}, unobserved={"pear": ["5h"]})])
        self.assertIn(ident, self.main("reservations")[1])
        code, out, err = self.route(*self.args(), "--reserve")
        self.assertEqual((code, err), (0, ""))
        second = self.command("reservations")["reservations"][1]["id"]
        self.assertIn(second, out)
        content = self.state.read_bytes()
        self.assertNotIn("reservation_id", self.pick("--reserve", code=3))
        self.assertEqual(self.state.read_bytes(), content)
        self.assertTrue(self.command("release", ident)["released"])
        self.assertFalse(self.command("release", ident)["released"])
        self.assertEqual(self.pick()["primary"]["pool"], "pear")
        self.assertIn(second, self.main("release", second)[1])
        self.assertEqual(self.command("reservations")["reservations"], [])

    def test_expiry_and_pruning(self):
        self.pick("--reserve")
        with mock.patch("time.time", return_value=NOW + 119):
            self.assertEqual(len(self.command("reservations")["reservations"]), 1)
        with mock.patch("time.time", return_value=NOW + 120):
            self.assertEqual(self.command("reservations")["reservations"], [])
        self.assertEqual(len(json.loads(self.state.read_text())), 1)
        args = self.args()
        with mock.patch("time.time", return_value=NOW + 120):
            result = self.command("route", *args, "--tier", "standard", "--domain", "coding", "--reserve")
        self.assertEqual(result["primary"]["pool"], "pear")
        self.assertEqual(len(json.loads(self.state.read_text())), 1)

    def test_absent_window_counts_once_it_appears_and_cannot_settle(self):
        amounts = {"weekly": 2, "5h": 30}
        self.data["settings"]["reservations"]["tiers"]["standard"] = amounts
        rows = [reading("pear", 20), reading("plum", 60), reading("plum", 20, "5h")]
        ids = []
        for _ in range(4):
            result = self.pick("--reserve", rows=rows)
            self.assertEqual(result["primary"]["pool"], "pear")
            self.assertNotIn("5h", result["primary"]["reason"])
            self.assertEqual(len(result["warnings"]), 1)
            self.assertIn("pear, window 5h", result["warnings"][0])
            ids.append(result["reservation_id"])
        for item in self.command("reservations")["reservations"]:
            self.assertEqual(item["pools"], {"pear": amounts})
        rows.append(reading("pear", 5, "5h"))
        final = [dict(row, observed_ts=NOW + 1, included_reservations=ids) for row in rows]
        with mock.patch("time.time", return_value=NOW + 1):
            result = self.pick("--reserve", rows=final)
            self.assertEqual(result["primary"]["pool"], "plum")
            self.assertEqual(result["rejected"][0]["reason"], "pool_RED")
            self.assertEqual(result["warnings"], [])
            self.assertEqual(len(self.command("reservations")["reservations"]), 5)
            self.assertTrue(self.command("release", ids[0])["released"])
            self.assertTrue(self.command("release", ids[1])["released"])
            pear = [row for row in final if row["pool"] == "pear"]
            self.assertIn("5h 65%", self.pick(rows=pear)["primary"]["reason"])
        with mock.patch("time.time", return_value=NOW + 120):
            self.assertIn("5h 5%", self.pick(rows=final)["primary"]["reason"])

    def test_release_before_a_new_reading_stops_counting_immediately(self):
        rows = [reading("pear", 78, observed=NOW - 300), reading("plum", 82)]
        ident = self.pick("--reserve", rows=rows)["reservation_id"]
        self.assertEqual(self.pick(rows=rows)["primary"]["pool"], "plum")
        self.command("release", ident)
        self.assertEqual(self.pick(rows=rows)["primary"]["reason"], "weekly 78%")
        self.assertEqual(self.pick(rows=[reading("pear", 88), rows[1]])["primary"]["pool"], "plum")

    def test_all_pools_privacy_permissions_and_no_percentages(self):
        self.data["routes"]["pear"]["extra_pools"] = ["vine", "garden", "seed", "sky"]
        self.data["settings"]["pools"].update(vine={}, garden={"unmetered": True},
            seed={"balance": {"warning": 10, "minimum": 1}}, sky={"blind": True})
        rows = [dict(self.rows[0], note=MARKER), reading("vine", 79, "5h"),
                dict(pool="seed", window="balance", balance=50, observed_ts=NOW)]
        result = self.pick("--reserve", rows=rows)
        self.assertTrue(result["primary"]["blind"])
        item, = json.loads(self.state.read_text())
        self.assertEqual(set(item), {"id", "tier", "created_ts", "expires_ts", "pools", "unobserved"})
        self.assertEqual(item["unobserved"], {"pear": ["5h"], "vine": ["weekly"]})
        self.assertEqual(len(result["warnings"]), 2)
        self.assertIn("vine, window weekly", result["warnings"][1])
        amounts = {"weekly": 10, "5h": 7.5}
        self.assertEqual(item["pools"], {"pear": amounts, "vine": amounts,
                                         "garden": {}, "seed": {}, "sky": {}})
        self.assertNotIn(MARKER, self.state.read_text())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.state.parent.stat().st_mode), 0o700)
            for file in self.state.parent.iterdir():
                self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        self.assertEqual(self.pick(rows=rows, code=3)["rejected"][0]["reason"], "limited_by_vine")
        self.assertTrue(self.command("release", item["id"])["released"])
        self.assertTrue(self.pick(rows=rows)["primary"]["blind"])

    def test_only_explicit_final_use_on_all_fresh_window_bases_settles(self):
        self.data["routes"]["pear"]["extra_pools"] = ["vine"]
        self.data["settings"]["pools"]["vine"] = {}
        rows = [reading("pear", 10), reading("pear", 10, "5h"), reading("vine", 10), reading("vine", 10, "5h")]
        ident = self.pick("--reserve", rows=rows)["reservation_id"]
        newer = [dict(row, used_pct=30, observed_ts=NOW + 1) for row in rows]
        final = [dict(row, included_reservations=[ident]) for row in newer]
        policy = parse_policy(self.data)

        def select(batch, **options):
            with mock.patch("time.time", return_value=NOW + 2):
                return reservations.route(policy, "standard", "coding",
                                          lambda: dict(readings=batch, problems=[]), **options)

        for batch in (newer, final[:2] + newer[2:], [dict(row, observed_ts=NOW) for row in final],
                      [dict(row, included_reservations=ident) for row in final],
                      final + [dict(newer[0], observed_ts=NOW + 2)],
                      [dict(final[0], used_pct=None), *newer[:1], *final[1:]]):
            with self.subTest(batch=batch):
                self.assertIn("weekly 40%", select(batch)["primary"]["reason"])
        self.assertIn("weekly 30%", select(final)["primary"]["reason"])
        expired = [dict(row, observed_ts=NOW + 1, reset_ts=NOW + 2) for row in final]
        self.assertIsNone(select(expired)["primary"])
        self.assertIsNone(select(final, max_age=0)["primary"])
        self.assertEqual(self.command("reservations")["reservations"][0]["id"], ident)
        next_id = select(final, reserve=True)["reservation_id"]
        self.assertEqual([item["id"] for item in json.loads(self.state.read_text())], [next_id])

    def test_unknown_expiry_counts_and_limits(self):
        policy = parse_policy(self.data)
        settings = policy["settings"]
        count = dict(pool="pear", window="5h", used="3", limit=5, observed_ts=NOW)
        rows = [count, dict(count, used="2", observed_ts=NOW - 5)]
        before = copy.deepcopy(rows)
        grade = grade_pool("pear", rows, settings, NOW, reserved={"5h": 7.5, "weekly": 10})
        self.assertEqual(grade["used_pct"], 67.5)
        self.assertEqual(list(grade["windows"]), ["5h"])
        self.assertEqual(rows, before)
        for row in (reading("pear", None), reading("pear", 80, reset_ts=NOW),
                    reading("pear", 80, observed=NOW + 1), dict(count, used_pct=25)):
            grade = grade_pool("pear", [row], settings, NOW, reserved={"5h": 10, "weekly": 10})
            self.assertEqual(grade["grade"], "UNKNOWN")
        expiring = [reading("pear", 95, reset_ts=NOW + 60)]
        self.assertEqual(grade_pool("pear", expiring, settings, NOW)["grade"], "GREEN")
        self.assertEqual(grade_pool("pear", expiring, settings, NOW, reserved={"weekly": 4})["grade"], "RED")
        with self.assertRaises(ValueError):
            grade_pool("pear", rows, settings, NOW, reserved={"5h": -1})

    def test_reserved_red_never_permits_overflow_or_cures_stale_data(self):
        self.data["settings"]["pools"]["pear"]["overflow"] = True
        self.pick("--reserve")
        result = self.pick("--allow-overflow", "pear")
        self.assertEqual(result["rejected"][0]["reason"], "pool_RED")
        result = self.pick("--allow-overflow", "pear", "--max-age", "1", code=3)
        self.assertEqual(result["rejected"][0]["reason"], "pool_UNKNOWN")
        self.assertTrue(self.pick("--allow-overflow", "pear", rows=[reading("pear", 93)])["primary"]["overflow"])

    def test_choices_veto_and_stacked_reservations(self):
        policy = parse_policy(self.data)
        policy["settings"]["pools"]["pear"]["stop_at"] = {"weekly": 80}
        policy["settings"]["pools"]["plum"]["vetoed_by"] = "pear"
        items = [{"pools": {"pear": {"weekly": 5}}}] * 2
        result = select_route(policy, "standard", "coding", [reading("pear", 70), self.rows[1]],
                              NOW, reserved=reservations.totals(items))
        self.assertEqual([item["reason"] for item in result["rejected"]], ["pool_RED", "vetoed_by_pear"])

    def test_leader_and_failover_use_real_usage(self):
        self.pick("--reserve")
        lead = self.command("leader", *self.args(), "--current", "pear")
        fail = self.command("failover", *self.args(), "--failed", "pear", "--tier", "standard",
                            "--domain", "coding")
        self.assertEqual(lead["current"]["action"], "warn")
        self.assertEqual(fail["failed"]["action"], "not_quota")

    def test_damage_never_replaced_or_echoed(self):
        ident = self.pick("--reserve")["reservation_id"]
        item, = json.loads(self.state.read_bytes())
        for damaged in (b"\xff", b"{", b"{}", b'[{"id":1,"id":2}]', json.dumps([item, item]).encode(),
                        json.dumps([dict(item, text=MARKER)]).encode(),
                        json.dumps([dict(item, unobserved={"pear": ["other"]})]).encode(),
                        json.dumps([dict(item, pools={"pear": {"weekly": -1}})]).encode()):
            self.state.write_bytes(damaged)
            result = self.pick()
            self.assertEqual(result["primary"]["pool"], "pear")
            self.assertTrue(result["warnings"])
            self.assertNotIn(MARKER, str(result))
            self.assert_error(self.route(*self.args(), "--reserve"), "reservations")
            self.assert_error(self.main("release", ident), "reservations")
            self.assert_error(self.main("reservations"), "reservations")
            self.assertEqual(self.state.read_bytes(), damaged)

    def test_replace_failure_keeps_old_state(self):
        self.pick("--reserve")
        before = self.state.read_bytes()
        with mock.patch("os.replace", side_effect=OSError(MARKER)):
            self.assert_error(self.route(*self.args(), "--reserve"), "reservations")
        self.assertEqual(self.state.read_bytes(), before)
        self.assertFalse(list(self.state.parent.glob("*.tmp")))

    def test_symlink_does_not_redirect_the_write(self):
        if os.name != "posix":
            self.skipTest("requires symbolic links")
        target = self.folder / "other.json"
        target.write_text("[]")
        self.state.parent.mkdir(parents=True)
        self.state.symlink_to(target)
        self.assertTrue(self.pick()["warnings"])
        self.assert_error(self.route(*self.args(), "--reserve"), "reservations")
        self.assertEqual(target.read_text(), "[]")

    def test_mcp_and_cli_share_state(self):
        config = self.file({"schema": 1, "policy": self.file(self.data, "menu.json")}, "config.json")
        args = dict(tier="standard", domain="coding")
        with mock.patch.object(status, "read_usage", return_value=dict(readings=self.rows, problems=[])):
            for invalid in (None, 1, "true"):
                self.assertTrue(mcp._call(config, "route", dict(args, reserve=invalid))["isError"])
            self.assertNotIn("reservation_id", mcp._call(config, "route", args)["structuredContent"])
            self.assertFalse(self.state.exists())
            pick = mcp._call(config, "route", dict(args, reserve=True))["structuredContent"]
            self.assertEqual(pick["primary"]["pool"], "pear")
            self.assertEqual(self.pick()["primary"]["pool"], "plum")
            self.command("release", pick["reservation_id"])
            self.pick("--reserve")
            self.assertEqual(mcp._call(config, "route", args)["structuredContent"]["primary"]["pool"], "plum")
            self.state.write_text(MARKER)
            self.assertTrue(mcp._call(config, "route", dict(args, reserve=True))["isError"])

    def test_two_processes_select_under_the_same_lock(self):
        # Pause each process after reading the file. Without the lock they
        # would both read an empty list before either could save the first pick.
        child = """
import sys, time
from modelier import cli, reservations
time.time = lambda: 1893456000
read = reservations._read
def slow(*args):
    items = read(*args)
    time.sleep(0.3)
    return items
reservations._read = slow
print('ready', flush=True)
sys.stdin.readline()
sys.exit(cli.main(sys.argv[1:]))
"""
        args = [sys.executable, "-B", "-c", child, "route", *self.args(),
                "--tier", "standard", "--domain", "coding", "--reserve", "--json"]
        workers = [subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, env=dict(os.environ, PYTHONPATH=str(ROOT / "src")))
                   for _ in range(2)]
        try:
            for worker in workers:
                self.assertEqual(worker.stdout.readline(), b"ready\n")
            for worker in workers:
                worker.stdin.write(b"go\n")
                worker.stdin.flush()
            results = []
            for worker in workers:
                out, err = worker.communicate(timeout=15)
                self.assertEqual((worker.returncode, err), (0, b""))
                results.append(json.loads(out))
        finally:
            for worker in workers:
                if worker.poll() is None:
                    worker.kill()
                    worker.communicate()
        self.assertEqual({r["primary"]["pool"] for r in results}, {"pear", "plum"})
        items = self.command("reservations")["reservations"]
        self.assertEqual(len(items), 2)
        self.assertEqual({i["id"] for i in items}, {r["reservation_id"] for r in results})
