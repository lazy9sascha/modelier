"""Leader state and selection at a fixed time, with fictional models and readings."""

import copy
import unittest

from modelier.policy import PolicyError, load_policy, parse_policy
from modelier.leader import select_leader
from modelier.route import select_route
from test_route import DAY, EXAMPLE, HOUR, NOW, expiring, reading


def build(*items, pools=None, extra=None, others=()):
    """A policy with one agent, vendor and pool for each leader and each other route."""
    items = [{"route": item} if isinstance(item, str) else item for item in items]
    names = [item["route"] for item in items] + list(others)
    return parse_policy({
        "schema": 1,
        "settings": {"pools": {**{name: {} for name in names}, **(pools or {})}},
        "routes": {name: {"agent": f"{name}-cli", "model": f"{name}-1", "vendor": name, "pool": name,
                          "extra_pools": (extra or {}).get(name, [])} for name in names},
        "cells": {"fast": {"*": [{"route": names[0], "rank": 1}]}},
        "leaders": items,
    })


def over_daily(pool, used=20):
    """GREEN, but more than one day ahead of the weekly budget."""
    return reading(pool, used, reset_ts=NOW + 7 * DAY)


class LeaderCase(unittest.TestCase):
    def select(self, policy, current, *readings, now=NOW, **options):
        return select_leader(policy, current, list(readings), now, **options)

    def assert_state(self, result, action, grade, reason):
        self.assertEqual((result["current"]["action"], result["current"]["grade"],
                          result["current"]["reason"]), (action, grade, reason))

    def assert_order(self, result, *expected):
        selected = [result["next"]] if result["next"] else []
        self.assertEqual([item["route"] for item in selected + result["alternatives"]], list(expected))

    def assert_rejected(self, result, *expected):
        self.assertEqual([(item["route"], item["reason"]) for item in result["rejected"]], list(expected))


class StateTests(LeaderCase):
    def test_no_current_leader(self):
        result = self.select(build("ash"), None, reading("ash", 5))
        self.assertEqual(result["current"], dict.fromkeys(("route", "grade", "action", "reason")))
        self.assert_order(result, "ash")

    def test_grades_of_the_main_and_an_extra_pool(self):
        policy = build("ash", extra={"ash": ["root"]}, pools={"root": {}})
        for used, action, grade in ((95, "handoff", "RED"), (None, "unknown", "UNKNOWN"),
                                    (70, "warn", "AMBER"), (5, "continue", "GREEN")):
            for pool, other in (("ash", "root"), ("root", "ash")):
                with self.subTest(used=used, pool=pool):
                    current = self.select(policy, "ash", reading(pool, used), reading(other, 1))["current"]
                    self.assertEqual((current["route"], current["action"], current["grade"]),
                                     ("ash", action, grade))

    def test_order_of_the_lines(self):
        policy = build({"route": "ash", "warn_from": {"weekly": 30}, "stop_from": {"weekly": 50}},
                       extra={"ash": ["root"]}, pools={"root": {}})
        # RED or a known limit comes before UNKNOWN, and UNKNOWN comes before a warning.
        self.assert_state(self.select(policy, "ash", reading("root", 95)), "handoff", "RED",
                          "no reading; root: weekly 95%; root weekly 95% is at or above stop_from 50%")
        self.assert_state(self.select(policy, "ash", reading("ash", 50)), "handoff", "UNKNOWN",
                          "weekly 50%; root: no reading; ash weekly 50% is at or above stop_from 50%")
        self.assert_state(self.select(policy, "ash", reading("ash", 40)), "unknown", "UNKNOWN",
                          "weekly 40%; root: no reading")
        self.assert_state(self.select(policy, "ash", reading("ash", 30), reading("root", 1)), "warn",
                          "GREEN", "weekly 30%; root: weekly 1%; ash weekly 30% is at or above warn_from 30%")

    def test_the_reason_shows_each_pool_that_reached_a_limit(self):
        for field, action in (("stop_from", "handoff"), ("warn_from", "warn")):
            policy = build({"route": "ash", field: {"weekly": 40, "5h": 75}},
                           extra={"ash": ["root"]}, pools={"root": {}})
            rows = [reading("ash", 75, "5h"), reading("ash", 10), expiring("root", 50)]
            self.assert_state(self.select(policy, "ash", *rows), action, "AMBER",
                              f"5h 75%, weekly 10%; root weekly 50% is at or above {field} 40%; "
                              f"ash 5h 75% is at or above {field} 75%")
            rows[1] = reading("ash", 45.5)
            self.assertIn(f"; ash weekly 45.5% is at or above {field} 40%; root weekly 50% is",
                          self.select(policy, "ash", *rows)["current"]["reason"])

    def test_a_full_pool_always_stops_a_leader(self):
        for used, action, nexts in ((99.9, "warn", ["ash"]), (100, "handoff", []), (120, "handoff", [])):
            for pool in ("ash", "root"):
                policy = build("ash", pools={"ash": {"overflow": True}, "root": {}}, extra={"ash": ["root"]})
                policy["settings"]["thresholds"]["red"] = 100
                rows = [reading(name, used if name == pool else 1, "monthly") for name in ("ash", "root")]
                with self.subTest(used=used, pool=pool):
                    self.assertEqual(self.select(policy, "ash", *rows)["current"]["action"], action)
                    self.assert_order(self.select(policy, None, *rows), *nexts)

    def test_limits_include_their_value(self):
        policy = build({"route": "ash", "warn_from": {"5h": 20}, "stop_from": {"5h": 40.5}})
        for used, action in ((19.9, "continue"), (20, "warn"), (40.4, "warn"), (40.5, "handoff")):
            with self.subTest(used=used):
                result = self.select(policy, "ash", reading("ash", used, "5h"), reading("ash", 50))
                self.assertEqual((result["current"]["action"], result["current"]["grade"]), (action, "GREEN"))

    def test_veto_counts_only_when_red(self):
        policy = build("ash", pools={"ash": {"vetoed_by": "gate"}, "gate": {}})
        ash = reading("ash", 5)
        self.assert_state(self.select(policy, "ash", ash, reading("gate", 95)), "handoff", "GREEN",
                          "weekly 5%; vetoed_by_gate: weekly 95%")
        for rows in ([], [reading("gate", 70)], [reading("gate", None)]):
            self.assert_state(self.select(policy, "ash", ash, *rows), "continue", "GREEN", "weekly 5%")

    def test_a_limit_that_was_not_checked_is_unknown(self):
        for field in ("warn_from", "stop_from"):
            policy = build({"route": "ash", field: {"5h": 80}})
            self.assert_state(self.select(policy, "ash", reading("ash", 5)), "unknown", "GREEN",
                              "weekly 5%; window_UNKNOWN: 5h")
            self.assert_state(self.select(policy, "ash", reading("ash", 95)), "handoff", "RED", "weekly 95%")
        policy = build({"route": "ash", "warn_from": {"5h": 80}, "stop_from": {"weekly": 60}})
        self.assertEqual(self.select(policy, "ash", reading("ash", 60))["current"]["action"], "handoff")
        # start_below is not a limit for a leader that works.
        policy = build({"route": "ash", "start_below": {"5h": 80, "weekly": 1}})
        self.assert_state(self.select(policy, "ash", reading("ash", 5)), "continue", "GREEN", "weekly 5%")

    def test_an_unknown_reading_never_causes_a_handoff(self):
        policy = build({"route": "ash", "stop_from": {"weekly": 50}}, pools={"ash": {"blind": True}})
        passed = reading("ash", 99, reset_ts=NOW - 1)
        passed["observed_ts"] = NOW - HOUR
        for rows in ([], [reading("ash", None)], [reading("ash", "x")], [passed]):
            with self.subTest(rows=rows):
                self.assertEqual(self.select(policy, "ash", *rows)["current"]["action"], "unknown")
        self.assertIn("no reading;", self.select(policy, "ash")["current"]["reason"])

    def test_old_reading(self):
        policy = build({"route": "ash", "stop_from": {"weekly": 50}})
        for used, action, grade in ((95, "handoff", "RED"), (55, "handoff", "UNKNOWN"),
                                    (40, "unknown", "UNKNOWN")):
            with self.subTest(used=used):
                row = dict(reading("ash", used), observed_ts=NOW - 60)
                current = self.select(policy, "ash", row, max_age=59)["current"]
                self.assertEqual((current["action"], current["grade"]), (action, grade))

    def test_expiring_window_keeps_the_leader_limits(self):
        policy = build({"route": "ash", "warn_from": {"weekly": 85}, "stop_from": {"weekly": 95}})
        for used, action in ((84, "continue"), (90, "warn"), (95, "handoff")):
            with self.subTest(used=used):
                current = self.select(policy, "ash", expiring("ash", used))["current"]
                self.assertEqual((current["action"], current["grade"]), (action, "GREEN"))

    def test_current_route_outside_the_list_and_unmetered(self):
        policy = build("ash", others=["elm"])
        result = self.select(policy, "elm", reading("ash", 1), reading("elm", 95))
        self.assert_state(result, "handoff", "RED", "weekly 95%")
        self.assert_order(result, "ash")
        policy = build("ash", pools={"ash": {"unmetered": True}})
        self.assert_state(self.select(policy, "ash"), "continue", "GREEN", "unmetered")


class SelectionTests(LeaderCase):
    def test_complete_result(self):
        policy = build({"route": "ash"}, {"route": "elm", "effort": "high"},
                       {"route": "oak", "emergency": True})
        rows = [reading(name, 5) for name in ("ash", "elm", "oak")]
        before = copy.deepcopy((policy, rows))
        result = select_leader(policy, "ash", iter(rows), NOW)
        self.assertEqual((policy, rows), before)
        self.assertEqual(result, {
            "schema": 1,
            "current": {"route": "ash", "grade": "GREEN", "action": "continue", "reason": "weekly 5%"},
            "next": {"route": "elm", "agent": "elm-cli", "model": "elm-1", "effort": "high", "vendor": "elm",
                     "pool": "elm", "grade": "GREEN", "emergency": False, "reason": "weekly 5%"},
            "alternatives": [{"route": "oak", "agent": "oak-cli", "model": "oak-1", "effort": None,
                              "vendor": "oak", "pool": "oak", "grade": "GREEN", "emergency": True,
                              "reason": "weekly 5%"}],
            "rejected": [{"route": "ash", "agent": "ash-cli", "model": "ash-1", "reason": "current_leader"}],
        })

    def test_excluded_routes(self):
        policy = build("ash", "elm", "oak")
        rows = [reading(name, 5) for name in ("ash", "elm", "oak")]
        result = self.select(policy, "ash", *rows, exclude=["elm", "ash"])
        self.assert_order(result, "oak")
        self.assert_rejected(result, ("ash", "current_leader"), ("elm", "excluded_route"))

    def test_shared_main_or_extra_pool(self):
        policy = build("ash", "elm", "oak", "yew", pools={"root": {}, "soil": {}},
                       extra={"ash": ["root"], "elm": ["ash"], "oak": ["soil", "root"], "yew": ["soil"]})
        rows = [reading(name, 5) for name in policy["settings"]["pools"]]
        result = self.select(policy, "ash", *rows)
        self.assert_order(result, "yew")
        self.assert_rejected(result, ("ash", "current_leader"), ("elm", "shares_pool_ash"),
                             ("oak", "shares_pool_root"))
        self.assert_order(self.select(policy, None, *rows), "ash", "elm", "oak", "yew")
        self.assert_rejected(self.select(policy, "elm", *rows), ("ash", "shares_pool_ash"),
                             ("elm", "current_leader"))

    def test_reasons_of_the_route_function(self):
        policy = build("ash", "elm", "fir", "oak", "yew", "bay",
                       pools={"ash": {"vetoed_by": "gate"}, "gate": {}, "root": {}, "oak": {"overflow": True},
                              "yew": {"blind": True}},
                       extra={"elm": ["root"]})
        rows = [reading("ash", 1), reading("gate", 95), reading("elm", 1), reading("root", 95),
                reading("fir", 95), reading("oak", 95), reading("bay", None)]
        result = self.select(policy, None, *rows)
        self.assertIsNone(result["next"])
        self.assertEqual(result["alternatives"], [])
        self.assert_rejected(result, ("ash", "vetoed_by_gate"), ("elm", "limited_by_root"),
                             ("fir", "pool_RED"), ("oak", "overflow_not_permitted"),
                             ("yew", "pool_UNKNOWN"), ("bay", "pool_UNKNOWN"))

    def test_the_blind_exception_does_not_apply(self):
        policy = build("ash", "elm", extra={"ash": ["root"]}, pools={"root": {"blind": True}})
        for options in ({}, {"withheld": ["root"]}):
            result = self.select(policy, None, reading("ash", 1), reading("elm", 1), **options)
            self.assert_order(result, "elm")
            self.assert_rejected(result, ("ash", "limited_by_root"))

    def test_start_limits(self):
        item = {"route": "ash", "start_below": {"weekly": 50, "5h": 40}}
        for used, short, reason in ((49.9, 39.9, None), (50, 1, "above_start_limit"),
                                    (1, 40, "above_start_limit"), (1, None, "window_UNKNOWN"),
                                    (50, None, "above_start_limit")):
            rows = [reading("ash", used)] + ([] if short is None else [reading("ash", short, "5h")])
            with self.subTest(used=used, short=short):
                result = self.select(build(item), None, *rows)
                self.assert_rejected(result, *([("ash", reason)] if reason else []))

    def test_a_new_leader_obeys_its_stop_limit(self):
        policy = build({"route": "ash", "warn_from": {"24h": 1}, "stop_from": {"5h": 40}})
        for short, reason in ((39, None), (40, "above_start_limit"), (None, "window_UNKNOWN")):
            rows = [reading("ash", 1)] + ([] if short is None else [reading("ash", short, "5h")])
            with self.subTest(short=short):
                result = self.select(policy, None, *rows)
                self.assert_rejected(result, *([("ash", reason)] if reason else []))

    def test_start_limits_apply_to_extra_pools_and_never_open_a_pool(self):
        policy = build({"route": "ash", "start_below": {"weekly": 50, "5h": 100}},
                       extra={"ash": ["root"]}, pools={"root": {}})
        rows = [reading("ash", 1), reading("root", 2, "5h")]
        self.assert_order(self.select(policy, None, *rows, reading("root", 49)), "ash")
        self.assert_rejected(self.select(policy, None, *rows, reading("root", 50)), ("ash", "above_start_limit"))
        self.assert_rejected(self.select(policy, None, rows[0], reading("root", 90, "5h")),
                             ("ash", "limited_by_root"))

    def test_expiring_window(self):
        rows = [expiring("ash", 90), reading("elm", 5)]
        self.assert_order(self.select(build("ash", "elm"), None, *rows), "ash", "elm")
        policy = build({"route": "ash", "start_below": {"weekly": 85}}, "elm")
        self.assert_rejected(self.select(policy, None, *rows), ("ash", "above_start_limit"))

    def test_each_step_of_the_order(self):
        policy = build({"route": "ash", "emergency": True}, "elm", "fir", "oak", "yew", "bay",
                       extra={"fir": ["root"]}, pools={"root": {}})
        rows = [reading("ash", 0), reading("elm", 70), over_daily("fir"), reading("root", 0),
                reading("oak", 50), reading("yew", 0)]
        # The list decides between oak and yew, although yew has more quota left.
        self.assert_order(self.select(policy, None, *rows, over_daily("bay", 70)),
                          "oak", "yew", "fir", "elm", "bay", "ash")
        # An extra pool counts in the same way.
        rows[2:4] = [reading("fir", 0), over_daily("root")]
        self.assert_order(self.select(policy, None, *rows, over_daily("bay", 70)),
                          "oak", "yew", "fir", "elm", "bay", "ash")

    def test_an_emergency_leader_is_next_without_others(self):
        policy = build("ash", {"route": "elm", "emergency": True})
        result = self.select(policy, "ash", reading("ash", 95), reading("elm", 70))
        self.assertEqual((result["next"]["route"], result["next"]["emergency"]), ("elm", True))

    def test_the_next_leader_would_not_hand_off(self):
        policy = load_policy(EXAMPLE)
        for used in range(0, 100, 5):
            rows = [reading(name, used, window) for name in policy["settings"]["pools"]
                    for window in ("weekly", "5h")]
            result = self.select(policy, None, *rows)
            for item in [result["next"]] if result["next"] else []:
                action = self.select(policy, item["route"], *rows)["current"]["action"]
                self.assertIn(action, ("continue", "warn"))


class ArgumentTests(LeaderCase):
    def test_bad_arguments(self):
        policy = build("ash")
        for current, options, text in (
                ("PRIVATE", {}, "^current: unknown route$"), (1, {}, "^current"), ([], {}, "^current"),
                (None, {"exclude": ["PRIVATE"]}, "^exclude: unknown route$"), (None, {"exclude": "ash"}, "^exclude"),
                (None, {"exclude": [1]}, "^exclude"), (None, {"withheld": "ash"}, "^withheld"),
                (None, {"now": 1}, "^now"), (None, {"now": float("nan")}, "^now"),
                (None, {"max_age": -1}, "^max_age"), (None, {"max_age": True}, "^max_age")):
            with self.subTest(current=current, options=options), self.assertRaisesRegex(ValueError, text):
                self.select(policy, current, **options)

    def test_a_policy_without_leaders(self):
        policy = build("ash")
        for change in (lambda: policy.update(leaders=[]), lambda: policy.pop("leaders")):
            change()
            with self.assertRaisesRegex(PolicyError, "^leaders: "):
                self.select(policy, None)

    def test_leaders_do_not_change_a_route(self):
        policy = load_policy(EXAMPLE)
        rows = [reading("bistro", 20), reading("cellar", 10)]
        for tier in policy["cells"]:
            without = {key: value for key, value in policy.items() if key != "leaders"}
            self.assertEqual(select_route(policy, tier, "coding", rows, NOW),
                             select_route(without, tier, "coding", rows, NOW))


if __name__ == "__main__":
    unittest.main()
