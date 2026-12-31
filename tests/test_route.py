"""Route selection at a fixed time, with fictional models and readings."""

import copy
import itertools
import json
import pathlib
import unittest
from datetime import datetime, timezone
from unittest import mock
from zoneinfo import ZoneInfoNotFoundError

from modelier import route as route_module
from modelier.grade import grade_pool
from modelier.policy import DOMAINS, TIERS, PolicyError, load_policy, parse_policy
from modelier.route import select_route


EXAMPLE = pathlib.Path(__file__).resolve().parent.parent / "examples" / "policy.json"
HOUR = 3600
DAY = 24 * HOUR
NOW = 1893456000  # 2030-01-01T00:00:00Z, a Tuesday
NO_SESSION_PENALTY = {"each": 0, "expiring_each": 0}


def reading(pool, used, window="weekly", **fields):
    """Without a reset, a weekly reading adds a penalty of 0.15 x its usage and has no pace."""
    return {"pool": pool, "window": window, "used_pct": used, "observed_ts": NOW, **fields}


def expiring(pool, used=50):
    """A weekly window one hour before its reset. Its penalty is 0."""
    return reading(pool, used, reset_ts=NOW + HOUR)


def build(*slots, pools=None, agents=None, vendors=None, **sections):
    """A policy in which each route of the cell has its own agent, vendor and pool."""
    slots = [{"route": slot[0], "rank": slot[1], **(slot[2] if len(slot) > 2 else {})}
             for slot in slots]
    names = [slot["route"] for slot in slots]
    return parse_policy({
        "schema": 1,
        "settings": {"pools": {**{name: {} for name in names}, **(pools or {})}},
        "routes": {name: {"agent": (agents or {}).get(name, f"{name}-cli"), "model": f"{name}-1",
                          "vendor": (vendors or {}).get(name, name), "pool": name}
                   for name in names},
        "cells": {"fast": {"*": slots}},
        **sections,
    })


class RouteCase(unittest.TestCase):
    def select(self, policy, *readings, tier="fast", domain="coding", now=NOW, **options):
        return select_route(policy, tier, domain, list(readings), now, **options)

    def fresh(self, policy, **options):
        """Select with 0% usage in each pool, so that each penalty is 0."""
        return self.select(policy, *(reading(pool, 0) for pool in policy["settings"]["pools"]),
                           **options)

    def assert_routes(self, result, *expected):
        """Compare the selected routes, or the pairs of route and score."""
        selected = [result["primary"]] if result["primary"] else []
        selected += result["alternatives"]
        if expected and isinstance(expected[0], tuple):
            actual = [(item["route"], item["score"]) for item in selected]
        else:
            actual = [item["route"] for item in selected]
        self.assertEqual(actual, list(expected))

    def assert_rejected(self, result, *expected):
        self.assertEqual([(item["route"], item["reason"]) for item in result["rejected"]],
                         list(expected))


class PreferTests(RouteCase):
    def test_after_order_scope_and_old_policy(self):
        policy = build(("ash", 10), ("elm", 20),
                       order=[dict(route="elm", after=[], before="*", when_grade=["GREEN"])],
                       prefer=[dict(groups=[["ash"]], tiers=["fast"], domains=["coding"])])
        self.assert_routes(self.fresh(policy), ("ash", 9.98), ("elm", 9.99))
        self.assert_routes(self.fresh(policy, domain="review"), "elm", "ash")
        policy["cells"]["standard"] = policy["cells"]["fast"]
        self.assert_routes(self.fresh(policy, tier="standard"), "elm", "ash")
        del policy["prefer"]
        self.assert_routes(self.fresh(policy), "elm", "ash")

    def test_group_and_expiring_priority_with_short_window(self):
        policy = build(("ash", 10), ("elm", 300), ("oak", 1),
                       prefer=[dict(groups=[["ash"], ["oak", "elm"]])])
        rows = [reading("ash", 40), reading("elm", 5), reading("oak", 1)]
        self.assert_routes(self.select(policy, *rows), "ash", "oak", "elm")
        rows = [reading("ash", 0), expiring("elm", 95), expiring("oak", 80),
                reading("oak", 50, "5h")]
        self.assert_routes(self.select(policy, *rows), "elm", "oak", "ash")

    def test_equal_usage_then_score_rank_and_cell_order(self):
        policy = build(("ash", 10), ("elm", 5), ("oak", 5),
                       prefer=[dict(groups=[["oak", "elm", "ash"]])])
        self.assert_routes(self.fresh(policy, sessions={"elm": 1, "oak": 1}),
                           ("elm", 9.98), ("oak", 9.99), ("ash", 10))
        self.assert_routes(self.fresh(policy, sessions={"elm": 2}),
                           ("oak", 5), ("ash", 10), ("elm", 15))

    def test_extra_usage_and_expiry(self):
        policy = build(("ash", 1), ("elm", 20), pools={"root": {}},
                       prefer=[dict(groups=[["ash", "elm"]])])
        policy["routes"]["ash"]["extra_pools"] = ["root"]
        rows = [reading("ash", 1), reading("elm", 15)]
        self.assert_routes(self.select(policy, *rows, reading("root", 20)), "elm", "ash")
        self.assert_routes(self.select(policy, *rows, expiring("root", 90)), "ash", "elm")
        self.assert_routes(self.select(policy, reading("ash", 30), rows[1], expiring("root")),
                           "elm", "ash")

    def test_over_daily_lowest_score_in_main_or_extra(self):
        for pool in ("ash", "root"):
            policy = build(("ash", 0), ("elm", 300), pools={"root": {}},
                           prefer=[dict(groups=[["ash"], ["elm"]])])
            policy["routes"]["ash"]["extra_pools"] = ["root"]
            rows = [reading(pool, 20, reset_ts=NOW + 7 * DAY),
                    reading("ash" if pool == "root" else "root", 0), reading("elm", 0)]
            result = self.select(policy, *rows)
            self.assert_routes(result, "elm", "ash")
            other = result["alternatives"][0]
            self.assertEqual(other["grade"], "GREEN")
            self.assertEqual(result["primary"]["score"], round(other["score"] - 0.01, 2))
            del policy["prefer"]
            self.assertEqual(other, self.select(policy, *rows)["primary"])

    def test_balance_only_unmetered_and_mixed(self):
        policy = build(("ash", 1), ("elm", 50), ("oak", 100),
                       pools={"root": {"balance": {"warning": 2, "minimum": 0}},
                              "oak": {"unmetered": True}},
                       prefer=[dict(groups=[["ash", "elm", "oak"]])])
        policy["routes"]["ash"]["extra_pools"] = ["root"]
        rows = [reading("ash", 1), reading("elm", 20),
                dict(pool="root", window="balance", balance=5, observed_ts=NOW)]
        self.assert_routes(self.select(policy, *rows), "oak", "elm", "ash")
        self.assert_routes(self.select(policy, *rows, reading("root", 10)), "oak", "ash", "elm")

    def test_no_preferred_routes(self):
        policy = build(("ash", 10), ("elm", 20), ("oak", 0), ("fir", 1),
                       pools={"elm": {"overflow": True}, "oak": {"blind": True}},
                       prefer=[dict(groups=[["oak"], ["elm"], ["ash"], ["fir"]])])
        rows = [reading("ash", 65), reading("elm", 90)]
        result = self.select(policy, *rows, allow_overflow=["elm"])
        del policy["prefer"]
        self.assertEqual(result, self.select(policy, *rows, allow_overflow=["elm"]))
        self.assert_rejected(result, ("fir", "pool_UNKNOWN"))

    def test_emergency_and_same_agent_still_wait(self):
        for options, agents in (({"emergency": True}, {}), ({}, {"elm": "ash-cli"})):
            policy = build(("ash", 50), ("elm", 40, options), ("oak", 0), agents=agents,
                           prefer=[dict(groups=[["ash"], ["elm"]])])
            self.assert_routes(self.fresh(policy), ("ash", -0.02), ("oak", 0), ("elm", -0.01))


class AuthorTests(RouteCase):
    def test_vendor_matching_and_warnings(self):
        policy = build(("ash", 10), ("elm", 20), ("oak", 30),
                       vendors={"ash": " Birch ", "elm": "BIRCH", "oak": " Fir "})
        policy["cells"]["fast"]["*"].pop(0)
        for authors in (["ash"], ("ash",), {"ash"}):
            result = self.fresh(policy, authors=authors,
                                exclude_vendors=[" fir", " Maple ", "maple", "birch"])
            self.assert_rejected(result, ("elm", "excluded_vendor"), ("oak", "excluded_vendor"))
            self.assertEqual(result["warnings"], ["excluded vendor ' Maple ' has no route in the policy"])
            self.assert_rejected(self.fresh(policy, authors=authors), ("elm", "excluded_vendor"))

    def test_invalid_author_fails_even_without_a_cell(self):
        policy = build(("ash", 0))
        for authors in ("ash", None, {}, [1], ["ash", "missing"], [["ash"]]):
            with self.subTest(authors=authors), self.assertRaisesRegex(ValueError, "authors"):
                self.fresh(policy, tier="standard", authors=authors)


class BlindTests(RouteCase):
    def test_only_route_and_session_penalty(self):
        policy = build(("fern", 2), pools={"fern": {"blind": True}})
        for rows in ([], [reading("oak", 100)]):
            result = self.select(policy, *rows, sessions={"fern": 2})
            self.assert_routes(result, ("fern", 12))
            route = result["primary"]
            self.assertIs(route["blind"], True)
            self.assertEqual(route["grade"], "UNKNOWN")
            self.assertEqual(route["reason"], "no reading, blind")

    def test_ignored_readings_disable_blind_for_main_and_extra_pools(self):
        main = build(("fern", 2), pools={"fern": {"blind": True}})
        extra = build(("oak", 1), pools={"fern": {"blind": True}})
        extra["routes"]["oak"]["extra_pools"] = ["fern"]
        for row in (reading("fern", 100, observed_ts=NOW + 10),
                    {"pool": "fern", "window": "weekly", "used_pct": 100}):
            with self.subTest(row=row):
                grade = grade_pool("fern", [row], main["settings"], NOW)
                self.assertEqual(grade["grade"], "UNKNOWN")
                self.assertEqual(grade["reason"], "no reading")
                self.assert_rejected(self.select(main, row), ("fern", "pool_UNKNOWN"))
                self.assert_rejected(self.select(extra, reading("oak", 0), row),
                                     ("oak", "limited_by_fern"))

    def test_withheld_argument(self):
        policy = build(("fern", 1), pools={"fern": {"blind": True}})
        for value in ("fern", None, [1]):
            with self.assertRaisesRegex(ValueError, "withheld"):
                self.select(policy, withheld=value)
        for value in (["fern"], ("fern",), {"fern"}):
            self.assert_rejected(self.select(policy, withheld=value), ("fern", "pool_UNKNOWN"))
            self.assert_routes(self.select(policy, reading("fern", 20), withheld=value), "fern")

    def test_reading_generators(self):
        policy = build(("oak", 1), ("fern", 2), pools={"fern": {"blind": True}})
        rows = [reading("oak", 0), reading("fern", 100, observed_ts=NOW + 1)]
        grade = grade_pool("fern", iter(rows), policy["settings"], NOW)
        self.assertEqual(grade["reason"], "no reading")
        result = select_route(policy, "fast", "coding", iter(rows), NOW)
        self.assert_routes(result, "oak")
        self.assert_rejected(result, ("fern", "pool_UNKNOWN"))

    def test_amber_penalty_once_with_blind_and_overflow(self):
        policy = build(("oak", 1), pools={"oak": {"overflow": True}, "elm": {},
                                          "fern": {"blind": True}})
        policy["routes"]["oak"]["extra_pools"] = ["elm", "fern"]
        for main, extra in ((70, 0), (0, 70), (70, 70)):
            result = self.select(policy, reading("oak", main), reading("elm", extra))
            self.assertEqual(result["primary"]["grade"], "UNKNOWN")
            self.assert_routes(result, ("oak", 111.5))
        result = self.select(policy, reading("oak", 100), reading("elm", 70),
                             allow_overflow=["oak"])
        self.assert_routes(result, ("oak", 216))

    def test_accepted_readings_disable_blind(self):
        policy = build(("fern", 2), pools={"fern": {"blind": True}})
        for row in (reading("fern", 5, observed_ts=NOW - 2), reading("fern", None),
                    reading("fern", "bad"), reading("fern", 4, reset_ts=False)):
            self.assert_rejected(self.select(policy, row, max_age=1), ("fern", "pool_UNKNOWN"))
        self.assert_rejected(self.select(policy, reading("fern", 99)), ("fern", "pool_RED"))
        route = self.select(policy, reading("fern", 70))["primary"]
        self.assertIs(route["blind"], False)
        self.assertEqual(route["grade"], "AMBER")

    def test_two_blind_routes_use_session_penalties(self):
        policy = build(("fern", 1), ("birch", 2),
                       pools={"fern": {"blind": True}, "birch": {"blind": True}})
        result = self.select(policy, sessions={"fern": 1})
        self.assert_routes(result, ("birch", 2), ("fern", 6))

    def test_blind_order_is_local_even_with_adjustment_and_amber(self):
        policy = build(("fern", 1), ("birch", 2), ("oak", 90),
                       pools={"fern": {"blind": True}, "birch": {"blind": True}},
                       adjust=[{"route": "fern", "add": -500}],
                       order=[{"route": "birch", "after": [], "before": "*",
                               "when_grade": ["UNKNOWN"]}])
        result = self.select(policy, reading("oak", 70))
        self.assert_routes(result, "oak", "birch", "fern")
        self.assertTrue(all(r["blind"] for r in result["alternatives"]))

    def test_duplicate_agent_paid_and_emergency_precede_blind(self):
        policy = build(("fern", 1), ("oak", 2), ("elm", 3), ("ash", 4, {"emergency": True}),
                       pools={"fern": {"blind": True}, "elm": {"overflow": True}},
                       agents={"oak": "grove", "elm": "grove"})
        result = self.select(policy, reading("oak", 0), reading("elm", 95), reading("ash", 0),
                             allow_overflow=["elm"])
        self.assert_routes(result, "oak", "ash", "elm")
        self.assertTrue(result["alternatives"][1]["overflow"])
        self.assert_rejected(result)

    def test_extra_pool_and_veto(self):
        policy = build(("fern", 1), pools={"fern": {"vetoed_by": "stop"},
                                          "stop": {"blind": True}, "shared": {"blind": True}})
        row = reading("fern", 20)
        self.assertFalse(self.select(policy, row)["primary"]["blind"])
        policy["routes"]["fern"]["extra_pools"] = ["shared"]
        route = self.select(policy, row)["primary"]
        self.assertTrue(route["blind"])
        self.assertEqual(route["grade"], "UNKNOWN")
        self.assertEqual(route["reason"], "weekly 20%; shared: no reading, blind")
        self.assert_rejected(self.select(policy, row, reading("stop", 99)), ("fern", "vetoed_by_stop"))
        for used in (None, 99):
            self.assert_rejected(self.select(policy, row, reading("shared", used)),
                                 ("fern", "limited_by_shared"))

    def test_disabled_by_default(self):
        rows = [reading("oak", 70)]
        default = build(("fern", 1), ("oak", 5))
        explicit = build(("fern", 1), ("oak", 5), pools={"fern": {"blind": False}})
        result = self.select(default, *rows)
        self.assertEqual(result, self.select(explicit, *rows))
        self.assert_routes(result, "oak")
        self.assert_rejected(result, ("fern", "pool_UNKNOWN"))

    def test_invalid_settings(self):
        for fields in ({"balance": {"warning": 2, "minimum": 1}}, {"unmetered": True},
                       {"overflow": True}, {"required_windows": ["weekly"]}, {"blind": 1}):
            with self.subTest(fields=fields), self.assertRaisesRegex(PolicyError, "blind"):
                build(("fern", 1), pools={"fern": {"blind": True, **fields}})


class ExtraPoolTests(RouteCase):
    def policy(self, *extras, pools=None):
        policy = build(("large", 10, {"rank_when_expiring": 1}),
                       pools={**{name: {} for name in extras}, **(pools or {})})
        policy["routes"]["large"]["extra_pools"] = list(extras)
        return policy

    def test_route_without_extra_pools_keeps_its_score_and_reason(self):
        policy = build(("large", 10), ("small", 10), pools={"general": {}})
        policy["routes"]["small"]["pool"] = "large"
        rows = [reading("large", 20), reading("general", 70)]
        before = self.select(policy, *rows)["alternatives"][0]
        policy["routes"]["large"]["extra_pools"] = ["general"]
        result = self.select(policy, *rows)
        self.assertEqual(result["primary"], before)
        self.assertEqual(before["reason"], "weekly 20%")
        self.assert_routes(result, ("small", 13), ("large", 120.5))

    def test_each_limit_can_block_the_route(self):
        policy = self.policy("general")
        for large, general, reason in [
            (10, 100, "limited_by_general"), (100, 10, "pool_RED"),
            (10, None, "limited_by_general"),
        ]:
            with self.subTest(large=large, general=general):
                rows = [reading("large", large)]
                if general is not None:
                    rows.append(reading("general", general))
                result = self.select(policy, *rows)
                self.assertIsNone(result["primary"])
                self.assert_rejected(result, ("large", reason))

    def test_first_limit_after_veto_before_overflow(self):
        policy = self.policy("general", "team", pools={
            "general": {"overflow": True}, "large": {"overflow": True, "vetoed_by": "stop"},
            "stop": {}})
        rows = [reading(pool, 100) for pool in ("large", "team", "general")]
        for allowed in ([], ["large", "general"]):
            result = self.select(policy, *rows, allow_overflow=allowed)
            self.assert_rejected(result, ("large", "limited_by_general"))
        result = self.select(policy, *rows, reading("stop", 100))
        self.assert_rejected(result, ("large", "vetoed_by_stop"))

    def test_worst_grade_and_highest_penalty_can_come_from_different_pools(self):
        policy = self.policy("general", "team")
        result = self.select(policy, reading("large", 10), reading("general", 70),
                             reading("team", 50, "session"), sessions={"large": 1, "general": 9})
        self.assert_routes(result, ("large", 135))  # rank 10, sessions 5, AMBER 100, session quota 20
        self.assertEqual(result["primary"]["grade"], "AMBER")
        for name in ("general", "team"):
            self.assertIn(name, result["primary"]["reason"])

    def test_amber_only_once_and_only_main_pool_controls_expiring_rank(self):
        policy = self.policy("general", "team")
        result = self.select(policy, reading("large", 65), reading("general", 70), expiring("team"))
        self.assert_routes(result, ("large", 120.5))
        result = self.select(policy, expiring("large"), reading("general", 70), reading("team", 10))
        self.assert_routes(result, ("large", 111.5))

    def test_age_and_required_windows(self):
        for settings, options in [({"max_age": 1}, {}), ({}, {"max_age": 1}),
                                  ({"required_windows": ["session"]}, {})]:
            with self.subTest(settings=settings, options=options):
                policy = self.policy("general", pools={"general": settings})
                result = self.select(policy, reading("large", 10),
                                     reading("general", 20, observed_ts=NOW - 2), **options)
                self.assert_rejected(result, ("large", "limited_by_general"))


class AmountTests(RouteCase):
    def test_monthly_request_count_and_invoice_budget(self):
        for pool, settings, amounts, expected in [
            ("lumen", {}, {"used": 120, "limit": 300}, ("GREEN", 16.0, "monthly 40%")),
            ("invoice", {"limits": {"monthly": 30}}, {"used": 21}, ("AMBER", 125.5, "monthly 70%")),
        ]:
            with self.subTest(pool=pool):
                policy = build((pool, 10), pools={pool: settings})
                row = {"pool": pool, "window": "monthly", "observed_ts": NOW,
                       "reset_ts": NOW + 15 * DAY, "window_minutes": 43200, **amounts}
                result = self.select(policy, row)
                primary = result["primary"]
                self.assertEqual((primary["grade"], primary["score"], primary["reason"]), expected)
                self.assertEqual(result["rejected"], [])

    def test_daily_request_limit_reached(self):
        policy = build(("mint", 10))
        row = {"pool": "mint", "window": "24h", "used": 50, "limit": 50,
               "observed_ts": NOW, "reset_ts": NOW + 6 * HOUR, "window_minutes": 1440}
        grade = grade_pool("mint", [row], policy["settings"], NOW)
        self.assertEqual((grade["grade"], grade["penalty"], grade["reason"]),
                         ("RED", 21.25, "24h 100%"))
        self.assertEqual(grade["windows"]["24h"]["window_minutes"], 1440)
        result = self.select(policy, row)
        self.assertIsNone(result["primary"])
        self.assertEqual(result["rejected"][0]["reason"], "pool_RED")


class ResultTests(RouteCase):
    def test_example_policy(self):
        result = self.select(load_policy(EXAMPLE), reading("bistro", 14), tier="standard")
        self.assertEqual(result, {
            "schema": 1, "tier": "standard", "domain": "coding",
            "primary": {"route": "gardener", "agent": "garden-cli", "model": "garden-sprout",
                        "effort": None, "vendor": "garden", "pool": "garden", "grade": "GREEN",
                        "score": 8.0, "blind": False, "overflow": False, "reason": "unmetered"},
            "alternatives": [
                {"route": "cook", "agent": "bistro-cli", "model": "bistro-petit",
                 "effort": "high", "vendor": "bistro", "pool": "bistro", "grade": "GREEN",
                 "score": 12.1, "blind": False, "overflow": False, "reason": "weekly 14%"}],
            "rejected": [{"route": "sommelier", "agent": "cellar-cli", "model": "cellar-reserve",
                          "reason": "pool_UNKNOWN"}],
            "warnings": [],
        })
        json.dumps(result, allow_nan=False)

    def test_each_example_cell_has_a_valid_result(self):
        policy = load_policy(EXAMPLE)
        for tier, domain in itertools.product(TIERS, DOMAINS):
            with self.subTest(tier=tier, domain=domain):
                result = self.fresh(policy, tier=tier, domain=domain)
                self.assertIsNotNone(result["primary"])
                self.assertEqual(result["rejected"], [])

    def test_order_of_readings_and_arguments_do_not_change(self):
        policy = load_policy(EXAMPLE)
        rows = [reading("bistro", 14), reading("bistro", 30, "5h"), expiring("cellar"),
                reading("bistro", 12, observed_ts=NOW - 30)]
        options = {"exclude_vendors": ["Garden", "nobody"], "allow_overflow": ["bistro"],
                   "sessions": {"bistro": 2}, "max_age": 60}
        original = copy.deepcopy((policy, rows, options))
        expected = select_route(policy, "standard", "coding", rows, NOW, **options)
        self.assert_routes(expected, ("cook", 8.99), ("sommelier", 9))
        for order in itertools.permutations(rows):
            self.assertEqual(
                select_route(policy, "standard", "coding", list(order), NOW, **options), expected)
        self.assertEqual((policy, rows, options), original)

    def test_result_does_not_share_state_with_the_policy(self):
        policy = build(("cook", 10), ("wine", 20))
        original = copy.deepcopy(policy)
        result = self.fresh(policy, exclude_vendors=["wine"])
        result["primary"].clear()
        result["rejected"][0].clear()
        self.assertEqual(policy, original)

    def test_unknown_arguments(self):
        policy = build(("cook", 10))
        for options, message in [
            ({"tier": "slow"}, "unknown tier"), ({"tier": None}, "unknown tier"),
            ({"domain": "cooking"}, "unknown domain"), ({"domain": "*"}, "unknown domain"),
            ({"allow_overflow": ["cellar"]}, "unknown pool in allow_overflow"),
        ]:
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, message):
                self.fresh(policy, **options)

    def test_names_must_be_a_list_a_tuple_or_a_set_of_strings(self):
        policy = build(("cook", 10), pools={"cook": {"overflow": True}})
        for argument in ("exclude_vendors", "allow_overflow"):
            for value in ("cook", "", None, 5, b"cook", {"cook": 1}, iter(["cook"]),
                          ["cook", None], ("cook", 5), {"cook", b"cook"}, [["cook"]]):
                with self.subTest(argument=argument, value=value):
                    with self.assertRaisesRegex(ValueError, f"^{argument}: must be a list"):
                        self.fresh(policy, **{argument: value})

    def test_list_tuple_and_set_give_the_same_result(self):
        policy = build(("cook", 10), ("wine", 20), pools={"cook": {"overflow": True}})
        rows = [reading("cook", 90), reading("wine", 0)]
        for kind in (list, tuple, set, frozenset):
            with self.subTest(kind=kind):
                result = self.select(policy, *rows, exclude_vendors=kind(["wine"]),
                                     allow_overflow=kind(["cook"]))
                self.assert_routes(result, ("cook", 223.5))
                self.assert_rejected(result, ("wine", "excluded_vendor"))
                self.assert_routes(self.select(policy, *rows, exclude_vendors=kind(),
                                               allow_overflow=kind()), ("wine", 20))


    def test_max_age_must_be_a_finite_number_of_zero_or_more(self):
        metered = build(("cook", 10))
        unmetered = build(("cook", 10), pools={"cook": {"unmetered": True}})
        no_cell = build(("cook", 10))
        no_cell["cells"] = {}
        for policy in (metered, unmetered, no_cell):
            for value in (True, False, -1, -0.5, float("nan"), float("inf"), float("-inf"),
                          "60", b"60", [60]):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, "^max_age: "):
                    self.fresh(policy, max_age=value)
            for value in (None, 0, 0.0, 0.5, 60, 10 ** 400):
                with self.subTest(value=value):
                    self.fresh(policy, max_age=value)

    def test_now_must_be_a_number_in_the_valid_range(self):
        metered = build(("cook", 10))
        no_cell = build(("cook", 10))
        no_cell["cells"] = {}
        for policy in (metered, no_cell):
            for value in (True, False, None, "1893456000", [NOW], 0, -NOW, 86399.9, 253402214400.5,
                          NOW * 1000, 10 ** 400, float("nan"), float("inf"), float("-inf")):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, "^now: "):
                    self.select(policy, now=value)

    def test_limits_of_now_work_in_each_time_zone(self):
        for now, zone in itertools.product((86400, 253402214400),
                                           ("UTC", "Pacific/Kiritimati", "Pacific/Pago_Pago")):
            hours = {"timezone": zone, "days": list(range(7)), "ranges": [[0, 24]]}
            policy = build(("cook", 10), adjust=[{"route": "cook", "add": 5, "hours": hours}],
                           settings={"timezone": zone, "quiet_hours": [0, 8], "pools": {"cook": {}}})
            with self.subTest(now=now, zone=zone):
                result = self.select(policy, reading("cook", 0, observed_ts=now), now=now)
                self.assert_routes(result, ("cook", 15))


class CellTests(RouteCase):
    def test_domain_cell_replaces_the_star_cell(self):
        policy = build(("cook", 10), ("wine", 20))
        policy["cells"]["fast"]["coding"] = policy["cells"]["fast"]["*"][1:]
        self.assert_routes(self.fresh(policy), "wine")
        self.assert_routes(self.fresh(policy, domain="writing"), "cook", "wine")

    def test_missing_cell_has_no_route(self):
        policy = build(("cook", 10))
        policy["cells"]["standard"] = {"writing": policy["cells"]["fast"]["*"]}
        for tier in ("standard", "frontier"):
            with self.subTest(tier=tier):
                self.assertEqual(self.fresh(policy, tier=tier), {
                    "schema": 1, "tier": tier, "domain": "coding", "primary": None,
                    "alternatives": [], "rejected": [], "warnings": []})


class RejectionTests(RouteCase):
    def test_warning_order_uses_original_spelling(self):
        result = self.fresh(build(("cook", 10)), exclude_vendors=["ghost", "Nobody"])
        self.assertEqual(result["warnings"], ["excluded vendor 'Nobody' has no route in the policy",
                                              "excluded vendor 'ghost' has no route in the policy"])

    def test_pool_age_only_tightens_general_limit(self):
        policy = build(("cook", 10), ("wine", 20), pools={"cook": {"max_age": 1800}})
        rows = [reading(pool, 10, observed_ts=NOW - 31 * 60) for pool in ("cook", "wine")]
        for limit in (None, 3600):
            result = self.select(policy, *rows, max_age=limit)
            self.assert_routes(result, "wine")
            self.assert_rejected(result, ("cook", "pool_UNKNOWN"))
        fresh = reading("cook", 10, observed_ts=NOW - 29 * 60)
        self.assert_routes(self.select(policy, fresh), "cook")
        self.assert_routes(self.select(policy, fresh, max_age=60))

    def test_incomplete_red_pool_still_vetoes_and_cannot_use_overflow(self):
        policy = build(("cook", 10), ("cellar", 20), pools={
            "cook": {"vetoed_by": "cellar"},
            "cellar": {"overflow": True, "required_windows": ["monthly"], "max_age": 0}})
        rows = [reading("cook", 10), reading("cellar", 99)]
        for extra in ([], [reading("cellar", 10, "monthly", observed_ts=NOW - 1)]):
            result = self.select(policy, *rows, *extra, allow_overflow=["cellar"])
            self.assert_routes(result)
            self.assert_rejected(result, ("cook", "vetoed_by_cellar"), ("cellar", "pool_UNKNOWN"))
        result = self.select(policy, *rows, reading("cellar", 10, "monthly"), allow_overflow=["cellar"])
        self.assert_rejected(result, ("cook", "vetoed_by_cellar"))
        self.assertTrue(result["primary"]["overflow"])

    def test_future_observation_is_ignored_for_overflow(self):
        policy = build(("cook", 10), pools={"cook": {"overflow": True}})
        result = self.select(policy, reading("cook", 99), reading("cook", 20, "5h", observed_ts=NOW + HOUR),
                             allow_overflow=["cook"])
        self.assert_routes(result, ("cook", 224.85))
        self.assertTrue(result["primary"]["overflow"])


    def test_excluded_vendor_ignores_case(self):
        policy = build(("cook", 10), ("wine", 20), vendors={"cook": "Bistro"})
        result = self.fresh(policy, exclude_vendors=("bISTRO",))
        self.assert_routes(result, "wine")
        self.assert_rejected(result, ("cook", "excluded_vendor"))
        self.assertEqual(result["warnings"], [])

    def test_warning_for_a_vendor_without_a_route(self):
        policy = build(("cook", 10))
        for names in (["Nobody", "cook", "ghost", "nobody"], ["nobody", "ghost", "Nobody"]):
            with self.subTest(names=names):
                warnings = self.fresh(policy, exclude_vendors=names)["warnings"]
                self.assertEqual(len(warnings), 2)
                self.assertIn("'Nobody'", warnings[0])
                self.assertIn("'ghost'", warnings[1])

    def test_vendor_of_a_different_cell_gives_no_warning(self):
        policy = build(("cook", 10), ("wine", 20))
        policy["cells"]["fast"]["*"].pop()
        self.assertEqual(self.fresh(policy, exclude_vendors=["wine"])["warnings"], [])

    def test_unavailable_pools(self):
        policy = build(("cook", 10), ("wine", 20), ("tea", 30), ("soup", 40))
        result = self.select(policy, reading("cook", 86), reading("tea", None), reading("soup", 85))
        self.assert_routes(result, "soup")
        self.assert_rejected(result, ("cook", "pool_RED"), ("wine", "pool_UNKNOWN"),
                             ("tea", "pool_UNKNOWN"))

    def test_veto(self):
        policy = build(("cook", 10), pools={"cook": {"vetoed_by": "cellar", "overflow": True},
                                            "cellar": {"vetoed_by": "attic"}, "attic": {}})
        attic = reading("attic", 99)
        for used, expected in [(99, [("cook", "vetoed_by_cellar")]), (70, []), (None, [])]:
            with self.subTest(used=used):
                result = self.select(policy, reading("cook", 0), reading("cellar", used), attic)
                self.assert_rejected(result, *expected)
        result = self.select(policy, reading("cook", 99), reading("cellar", 99),
                             allow_overflow=["cook", "cellar"])
        self.assert_rejected(result, ("cook", "vetoed_by_cellar"))

    def test_first_reason_applies(self):
        policy = build(("cook", 10), pools={"cook": {"vetoed_by": "cellar", "overflow": True},
                                            "cellar": {}})
        rows = [reading("cook", 99), reading("cellar", 99)]
        result = self.select(policy, *rows, exclude_vendors=["cook"])
        self.assert_rejected(result, ("cook", "excluded_vendor"))
        self.assert_rejected(self.select(policy, *rows), ("cook", "vetoed_by_cellar"))
        self.assert_rejected(self.select(policy, rows[0]), ("cook", "overflow_not_permitted"))

    def test_overflow_needs_known_usage_in_each_window(self):
        policy = build(("cook", 10), pools={"cook": {"overflow": True}})
        weekly = reading("cook", 99)
        passed = reading("cook", 20, "5h", observed_ts=NOW - HOUR, reset_ts=NOW - 60)
        for row in (reading("cook", None, "5h"), passed, reading("cook", 20, "5h", reset_ts=0)):
            with self.subTest(row=row):
                result = self.select(policy, weekly, row, allow_overflow=["cook"])
                self.assert_routes(result)
                self.assert_rejected(result, ("cook", "pool_UNKNOWN"))
                self.assert_rejected(self.select(policy, weekly, row),
                                     ("cook", "overflow_not_permitted"))
        result = self.select(policy, weekly, reading("cook", 20, "5h"), allow_overflow=["cook"])
        self.assert_routes(result, "cook")

    def test_overflow_needs_a_new_reading_of_each_window(self):
        policy = build(("cook", 10), pools={"cook": {"overflow": True}})
        rows = [reading("cook", 99), reading("cook", 20, "5h", observed_ts=NOW - 61)]
        for max_age, expected in [(60, [("cook", "pool_UNKNOWN")]), (61, []), (None, [])]:
            with self.subTest(max_age=max_age):
                result = self.select(policy, *rows, max_age=max_age, allow_overflow=["cook"])
                self.assert_rejected(result, *expected)
        self.assert_rejected(self.select(policy, *rows, max_age=60),
                             ("cook", "overflow_not_permitted"))

    def test_unknown_window_does_not_change_other_red_pools(self):
        policy = build(("cook", 10), ("wine", 20), pools={"wine": {"vetoed_by": "cook"}})
        result = self.select(policy, reading("cook", 99), reading("cook", None, "5h"),
                             reading("wine", 0))
        self.assert_rejected(result, ("cook", "pool_RED"), ("wine", "vetoed_by_cook"))

    def test_old_reading(self):
        policy = build(("cook", 10))
        old = reading("cook", 20, observed_ts=NOW - 100)
        for max_age, available in [(None, True), (100, True), (99.5, False), (0, False)]:
            with self.subTest(max_age=max_age):
                result = self.select(policy, old, max_age=max_age)
                self.assert_rejected(result, *([] if available else [("cook", "pool_UNKNOWN")]))
        self.assert_routes(self.select(policy, reading("cook", 20), max_age=0), "cook")

    def test_one_old_window_is_sufficient(self):
        policy = build(("cook", 10))
        old = reading("cook", 10, "5h", observed_ts=NOW - 61)
        result = self.select(policy, reading("cook", 20), old, max_age=60)
        self.assert_rejected(result, ("cook", "pool_UNKNOWN"))

    def test_old_red_reading_stays_red(self):
        policy = build(("cook", 10), ("wine", 20), pools={"wine": {"vetoed_by": "cook"}})
        result = self.select(policy, reading("cook", 90, observed_ts=NOW - 100),
                             reading("wine", 0), max_age=60)
        self.assert_rejected(result, ("cook", "pool_RED"), ("wine", "vetoed_by_cook"))

    def test_unmetered_pool_has_no_age(self):
        policy = build(("cook", 10), pools={"cook": {"unmetered": True}})
        self.assert_routes(self.select(policy, max_age=0), ("cook", 10))


class RankTests(RouteCase):
    def adjusted(self, now=NOW, tier="fast", domain="coding", **fields):
        policy = build(("cook", 10), adjust=[{"route": "cook", "add": 5, **fields}],
                       pools={"cook": {"unmetered": True}})
        policy["cells"]["trivial"] = policy["cells"]["fast"]
        return self.select(policy, now=now, tier=tier, domain=domain)["primary"]["score"]

    def test_rank_when_expiring(self):
        slot = {"rank_when_expiring": 0, "emergency": True}
        policy = build(("cook", 50, slot), ("wine", 20))
        self.assert_routes(self.select(policy, expiring("cook"), reading("wine", 0)),
                           ("cook", 0), ("wine", 20))
        self.assert_routes(self.select(policy, reading("cook", 0), reading("wine", 0)),
                           ("wine", 20), ("cook", 50))

    def test_expiring_without_a_special_rank_changes_nothing(self):
        policy = build(("cook", 5, {"emergency": True}), ("wine", 20))
        self.assert_routes(self.select(policy, expiring("cook"), reading("wine", 0)),
                           ("wine", 20), ("cook", 5))

    def test_adjust_items_add_up(self):
        policy = build(("cook", 10, {"rank_when_expiring": 30}), ("wine", 20), adjust=[
            {"route": "cook", "add": 5}, {"route": "cook", "add": -12.5},
            {"route": "wine", "add": -30}])
        self.assert_routes(self.fresh(policy), ("wine", -10), ("cook", 2.5))
        self.assert_routes(self.select(policy, expiring("cook")), ("cook", 22.5))

    def test_adjust_applies_to_rank_zero(self):
        policy = build(("cook", 0), ("wine", 3, {"rank_when_expiring": 0}), adjust=[
            {"route": "cook", "add": 5}, {"route": "wine", "add": 7}])
        self.assert_routes(self.select(policy, reading("cook", 0), expiring("wine")),
                           ("cook", 5), ("wine", 7))

    def test_equal_sums_are_equal_ranks(self):
        policy = build(("cook", 0.3), ("wine", 0.1), ("tea", 0.7),
                       adjust=[{"route": "wine", "add": 0.2}, {"route": "tea", "add": -0.4}])
        self.assert_routes(self.fresh(policy), ("cook", 0.3), ("wine", 0.3), ("tea", 0.3))
        policy["cells"]["fast"]["*"].reverse()
        self.assert_routes(self.fresh(policy), ("tea", 0.3), ("wine", 0.3), ("cook", 0.3))

    def test_adjust_scope(self):
        scope = {"tiers": ["fast"], "domains": ["coding"]}
        self.assertEqual(self.adjusted(**scope), 15)
        self.assertEqual(self.adjusted(tier="trivial", **scope), 10)
        self.assertEqual(self.adjusted(domain="writing", **scope), 10)

    def test_adjust_until(self):
        until = "2030-01-01T09:00:00+09:00"  # the same time as NOW
        self.assertEqual(self.adjusted(now=NOW - 0.5, until=until), 15)
        self.assertEqual(self.adjusted(now=NOW, until=until), 10)
        self.assertEqual(self.adjusted(until="0001-01-01T00:00:00Z"), 10)
        self.assertEqual(self.adjusted(until="9999-12-31T23:59:59Z"), 15)

    def test_adjust_hours(self):
        hours = {"timezone": "UTC", "days": [1], "ranges": [[1, 4], [6, 10]]}
        for offset, expected in [(HOUR - 0.5, 10), (HOUR, 15), (4 * HOUR - 0.5, 15), (4 * HOUR, 10),
                                 (6 * HOUR, 15), (10 * HOUR, 10), (DAY + HOUR, 10)]:
            with self.subTest(offset=offset):
                self.assertEqual(self.adjusted(now=NOW + offset, hours=hours), expected)

    def test_adjust_hours_use_the_local_day(self):
        # At NOW it is Tuesday 09:00 in Seoul and Monday 19:00 in New York.
        for zone, day, hour in [("Asia/Seoul", 1, 9), ("America/New_York", 0, 19)]:
            for days, start, expected in [([day], hour, 15), ([1 - day], hour, 10),
                                          ([day], hour + 1, 10)]:
                hours = {"timezone": zone, "days": days, "ranges": [[start, start + 1]]}
                with self.subTest(hours=hours):
                    self.assertEqual(self.adjusted(hours=hours), expected)

    def test_utc_hours_need_no_time_zone_data(self):
        hours = {"timezone": "UTC", "days": [1], "ranges": [[0, 1]]}
        with mock.patch.object(route_module, "ZoneInfo", side_effect=ZoneInfoNotFoundError):
            self.assertEqual(self.adjusted(hours=hours), 15)
            self.assertEqual(self.adjusted(now=NOW + HOUR, hours=hours), 10)

    def hours_that_apply(self, now):
        """The hours of a Sunday in New York for which a range of one hour applies."""
        return [hour for hour in range(24) if self.adjusted(now=now, hours={
            "timezone": "America/New_York", "days": [6], "ranges": [[hour, hour + 1]]}) == 15]

    def test_adjust_hours_at_the_skipped_hour(self):
        change = datetime(2030, 3, 10, 7, tzinfo=timezone.utc).timestamp()  # 02:00 becomes 03:00
        for offset, expected in [(-1, [1]), (0, [3]), (HOUR - 1, [3]), (HOUR, [4])]:
            with self.subTest(offset=offset):
                self.assertEqual(self.hours_that_apply(change + offset), expected)

    def test_adjust_hours_at_the_repeated_hour(self):
        change = datetime(2030, 11, 3, 6, tzinfo=timezone.utc).timestamp()  # 02:00 becomes 01:00
        for offset, expected in [(-HOUR - 1, [0]), (-HOUR, [1]), (-1, [1]), (0, [1]),
                                 (HOUR - 1, [1]), (HOUR, [2])]:
            with self.subTest(offset=offset):
                self.assertEqual(self.hours_that_apply(change + offset), expected)

    def test_adjust_hours_follow_daylight_saving_time(self):
        hours = {"timezone": "America/New_York", "days": list(range(7)), "ranges": [[9, 10]]}
        july = NOW + 181 * DAY
        self.assertEqual(self.adjusted(now=NOW + 14 * HOUR, hours=hours), 15)
        self.assertEqual(self.adjusted(now=july + 13 * HOUR, hours=hours), 15)
        self.assertEqual(self.adjusted(now=july + 14 * HOUR, hours=hours), 10)

    def test_adjust_needs_until_and_hours(self):
        hours = {"timezone": "UTC", "days": [1], "ranges": [[0, 24]]}
        self.assertEqual(self.adjusted(hours=hours, until="2030-01-02T00:00:00Z"), 15)
        self.assertEqual(self.adjusted(hours=hours, until="2029-01-01T00:00:00Z"), 10)
        self.assertEqual(self.adjusted(hours={**hours, "days": [2]}, until="2031-01-01T00:00:00Z"), 10)


class ScoreTests(RouteCase):
    def score(self, row, **options):
        policy = build(("cook", 10), pools={"cook": {"overflow": True}})
        return self.select(policy, row, **options)["primary"]

    def test_quota_penalty_and_amber(self):
        self.assertEqual(self.score(reading("cook", 20))["score"], 13)
        self.assertEqual(self.score(reading("cook", 20, "5h"))["score"], 18)
        amber = self.score(reading("cook", 60))
        self.assertEqual((amber["grade"], amber["score"]), ("AMBER", 119))

    def test_score_has_two_decimals(self):
        self.assertEqual(self.score(reading("cook", 33.37))["score"], 15.01)
        policy = build(("cook", 10.126), pools={"cook": {"unmetered": True}})
        self.assertEqual(self.select(policy)["primary"]["score"], 10.13)

    def test_zero_has_no_sign(self):
        for rank, add in [(0, -0.001), (0, 0), (5, -5), (5, -5.004)]:
            with self.subTest(rank=rank, add=add):
                policy = build(("cook", rank), adjust=[{"route": "cook", "add": add}])
                self.assertEqual(str(self.fresh(policy)["primary"]["score"]), "0.0")

    def test_session_count_with_a_fraction(self):
        self.assertEqual(self.score(reading("cook", 0), sessions={"cook": 1.5})["score"], 17.5)
        self.assertEqual(self.score(expiring("cook"), sessions={"cook": 0.25})["score"], 10.5)

    def test_session_penalty(self):
        for count, normal, expires in [(0, 10, 10), (3, 25, 16), (8, 50, 26), (500, 50, 26)]:
            with self.subTest(count=count):
                sessions = {"cook": count, "wine": 9}
                self.assertEqual(self.score(reading("cook", 0), sessions=sessions)["score"], normal)
                self.assertEqual(self.score(expiring("cook"), sessions=sessions)["score"], expires)

    def test_missing_or_bad_session_count(self):
        bad = (None, True, -1, "3", [2], float("nan"), float("inf"), float("-inf"), 10 ** 400)
        for sessions in (None, {}, {"wine": 4}, *({"cook": count} for count in bad)):
            with self.subTest(sessions=sessions):
                self.assertEqual(self.score(reading("cook", 0), sessions=sessions)["score"], 10)

    def test_pool_without_session_penalty(self):
        policy = build(("cook", 10), pools={"cook": {"session_penalty": NO_SESSION_PENALTY}})
        self.assert_routes(self.fresh(policy, sessions={"cook": 7}), ("cook", 10))

    def test_overflow(self):
        result = self.score(reading("cook", 90), allow_overflow=["cook"], sessions={"cook": 2})
        self.assertEqual((result["grade"], result["overflow"], result["score"], result["reason"]),
                         ("RED", True, 233.5, "weekly 90%"))

    def test_a_full_pool_needs_permission_when_red_is_100(self):
        policy = build(("ash", 1), pools={"ash": {"overflow": True}})
        policy["settings"]["thresholds"]["red"] = 100
        for used in (99.9, 100, 120):
            for permitted in ((), ("ash",)):
                with self.subTest(used=used, permitted=permitted):
                    result = self.select(policy, reading("ash", used), allow_overflow=permitted)
                    if used < 100:
                        self.assertEqual((result["primary"]["grade"], result["primary"]["overflow"]),
                                         ("AMBER", False))
                    elif permitted:
                        self.assertEqual((result["primary"]["grade"], result["primary"]["overflow"]),
                                         ("RED", True))
                    else:
                        self.assert_rejected(result, ("ash", "overflow_not_permitted"))
        # After the reset, the usage is unknown, and permission does not help.
        row = reading("ash", 100, reset_ts=NOW + HOUR)
        result = self.select(policy, row, now=NOW + HOUR, allow_overflow=("ash",))
        self.assert_rejected(result, ("ash", "pool_UNKNOWN"))

    def test_overflow_does_not_get_the_quota_penalty(self):
        result = self.score(reading("cook", 100, "5h"), allow_overflow=["cook"])
        self.assertEqual(result["score"], 225)

    def test_overflow_has_a_maximum_for_the_used_percentage(self):
        for used, score in [(999, 359.85), (1000, 360), (1001, 360), (1e300, 360)]:
            with self.subTest(used=used):
                result = self.score(reading("cook", used), allow_overflow=["cook"])
                self.assertEqual(result["score"], score)

    def test_overflow_while_a_window_is_expiring(self):
        policy = build(("cook", 10, {"rank_when_expiring": 4}), pools={"cook": {"overflow": True}})
        result = self.select(policy, expiring("cook"), reading("cook", 100, "5h"),
                             allow_overflow=["cook"], sessions={"cook": 2})
        self.assert_routes(result, ("cook", 223))

    def test_permission_changes_only_red_pools_with_overflow(self):
        green = self.score(reading("cook", 20), allow_overflow=["cook"])
        self.assertEqual((green["overflow"], green["score"]), (False, 13))
        policy = build(("cook", 10), ("wine", 20), pools={"wine": {"overflow": True}})
        result = self.select(policy, reading("cook", 99), allow_overflow=["cook", "wine"])
        self.assert_rejected(result, ("cook", "pool_RED"), ("wine", "pool_UNKNOWN"))


class OrderTests(RouteCase):
    def ordered(self, *items, rows=None, ranks=(10, 20, 30), **options):
        items = [{"after": [], "before": [], "when_grade": ["GREEN"], **item} for item in items]
        policy = build(*zip(("cook", "wine", "tea"), ranks), order=items,
                       pools={"cook": {"overflow": True}})
        if rows is None:
            return self.fresh(policy, **options)
        return self.select(policy, *rows, **options)

    def test_before(self):
        self.assert_routes(self.ordered({"route": "tea", "before": ["wine"]}),
                           ("cook", 10), ("tea", 19.99), ("wine", 20))
        self.assert_routes(self.ordered({"route": "tea", "before": ["wine", "cook"]}),
                           ("tea", 9.99), ("cook", 10), ("wine", 20))

    def test_after(self):
        self.assert_routes(self.ordered({"route": "cook", "after": ["wine"]}),
                           ("wine", 20), ("cook", 20.01), ("tea", 30))
        self.assert_routes(self.ordered({"route": "cook", "after": ["wine", "tea"]}),
                           ("wine", 20), ("tea", 30), ("cook", 30.01))

    def test_correct_position_does_not_change(self):
        self.assert_routes(self.ordered({"route": "wine", "after": ["cook"], "before": ["tea"]}),
                           ("cook", 10), ("wine", 20), ("tea", 30))

    def test_equal_score_is_not_a_correct_position(self):
        self.assert_routes(self.ordered({"route": "wine", "before": ["cook"]}, ranks=(10, 10, 30)),
                           ("wine", 9.99), ("cook", 10), ("tea", 30))
        self.assert_routes(self.ordered({"route": "cook", "after": ["wine"]}, ranks=(10, 10, 30)),
                           ("wine", 10), ("cook", 10.01), ("tea", 30))

    def test_star_is_each_route_that_is_not_in_after(self):
        self.assert_routes(self.ordered({"route": "tea", "before": "*"}),
                           ("tea", 9.99), ("cook", 10), ("wine", 20))
        self.assert_routes(self.ordered({"route": "tea", "after": ["cook"], "before": "*"}),
                           ("cook", 10), ("tea", 19.99), ("wine", 20))

    def test_wrong_after_uses_the_before_route(self):
        self.assert_routes(self.ordered({"route": "cook", "after": ["wine"], "before": ["tea"]}),
                           ("wine", 20), ("cook", 29.99), ("tea", 30))

    def test_before_wins(self):
        self.assert_routes(self.ordered({"route": "tea", "after": ["wine"], "before": ["cook"]}),
                           ("tea", 9.99), ("cook", 10), ("wine", 20))

    def test_only_available_routes_count(self):
        item = {"route": "tea", "after": ["wine"], "before": ["cook"]}
        self.assert_routes(self.ordered(item, rows=[reading("wine", 0), reading("tea", 0)]),
                           ("wine", 20), ("tea", 30))
        self.assert_routes(self.ordered(item, rows=[reading("wine", 0), reading("tea", 0)],
                                        ranks=(10, 40, 30)), ("wine", 40), ("tea", 40.01))
        self.assert_routes(self.ordered(item, rows=[reading("tea", 0)]), ("tea", 30))
        self.assert_routes(self.ordered(item, rows=[reading("cook", 0), reading("wine", 0)]),
                           ("cook", 10), ("wine", 20))

    def test_when_grade(self):
        rows = [reading("cook", 0), reading("tea", 60)]
        item = {"route": "tea", "before": ["cook"]}
        self.assert_routes(self.ordered(item, rows=rows), ("cook", 10), ("tea", 139))
        self.assert_routes(self.ordered({**item, "when_grade": ["RED", "AMBER"]}, rows=rows),
                           ("tea", 9.99), ("cook", 10))

    def test_overflow_route_has_the_grade_red(self):
        rows = [reading("cook", 90), reading("wine", 0)]
        item = {"route": "cook", "before": ["wine"]}
        self.assert_routes(self.ordered(item, rows=rows, allow_overflow=["cook"]),
                           ("wine", 20), ("cook", 223.5))
        self.assert_routes(self.ordered({**item, "when_grade": ["RED"]}, rows=rows,
                                        allow_overflow=["cook"]), ("cook", 19.99), ("wine", 20))

    def test_items_apply_in_the_order_of_the_policy(self):
        first = {"route": "tea", "before": ["cook"]}
        second = {"route": "wine", "before": ["tea"]}
        self.assert_routes(self.ordered(first, second), ("wine", 9.98), ("tea", 9.99), ("cook", 10))
        self.assert_routes(self.ordered(second, first), ("tea", 9.99), ("cook", 10), ("wine", 20))

    def test_scope(self):
        item = {"route": "tea", "before": "*", "domains": ["writing"], "tiers": ["fast"]}
        self.assert_routes(self.ordered(item, domain="writing"), "tea", "cook", "wine")
        self.assert_routes(self.ordered(item), "cook", "wine", "tea")
        self.assert_routes(self.ordered({**item, "tiers": ["trivial"]}, domain="writing"),
                           "cook", "wine", "tea")


class SelectionTests(RouteCase):
    def test_equal_scores_use_the_rank_and_then_the_cell(self):
        policy = build(("cook", 15), ("wine", 10), ("tea", 15))
        self.assert_routes(self.fresh(policy, sessions={"wine": 1}),
                           ("wine", 15), ("cook", 15), ("tea", 15))

    def test_the_tie_rank_includes_the_adjust_items(self):
        policy = build(("cook", 10), ("wine", 15), adjust=[
            {"route": "cook", "add": 10}, {"route": "wine", "add": -5}])
        self.assert_routes(self.fresh(policy, sessions={"wine": 2}), ("wine", 20), ("cook", 20))

    def test_first_pass_takes_one_route_for_each_agent(self):
        policy = build(("cook", 10), ("chef", 11), ("wine", 20), ("tea", 30),
                       agents={"chef": "cook-cli"})
        self.assert_routes(self.fresh(policy), "cook", "wine", "tea")

    def test_second_pass_fills_the_free_positions(self):
        policy = build(("cook", 10), ("chef", 11), ("baker", 12), ("wine", 20),
                       agents={"chef": "cook-cli", "baker": "cook-cli"})
        self.assert_routes(self.fresh(policy), "cook", "wine", "chef")

    def test_emergency_route_waits_for_the_second_pass(self):
        emergency = {"emergency": True}
        policy = build(("cook", 1, emergency), ("wine", 20), ("tea", 30))
        self.assert_routes(self.fresh(policy), "wine", "tea", "cook")
        policy = build(("cook", 1, emergency), ("wine", 20), ("tea", 30), ("soup", 40))
        self.assert_routes(self.fresh(policy), "wine", "tea", "soup")

    def test_second_pass_uses_the_score_for_all_routes(self):
        policy = build(("cook", 10), ("chef", 11), ("wine", 5, {"emergency": True}),
                       ("tea", 12, {"emergency": True}), agents={"chef": "cook-cli"})
        self.assert_routes(self.fresh(policy), "cook", "wine", "chef")

    def test_only_emergency_routes(self):
        emergency = {"emergency": True}
        policy = build(("cook", 9, emergency), ("chef", 8, emergency), agents={"chef": "cook-cli"})
        self.assert_routes(self.fresh(policy), "chef", "cook")

    def test_no_available_route(self):
        policy = build(("cook", 10), ("wine", 20))
        result = self.select(policy)
        self.assertIsNone(result["primary"])
        self.assertEqual(result["alternatives"], [])
        self.assert_rejected(result, ("cook", "pool_UNKNOWN"), ("wine", "pool_UNKNOWN"))

    def test_each_pool_is_graded_one_time(self):
        policy = build(("cook", 10), ("wine", 20), pools={"wine": {"vetoed_by": "cook"}})
        with mock.patch.object(route_module, "grade_pool", wraps=route_module.grade_pool) as grade:
            self.fresh(policy)
        self.assertEqual(sorted(call.args[0] for call in grade.call_args_list), ["cook", "wine"])


if __name__ == "__main__":
    unittest.main()
