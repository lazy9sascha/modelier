"""The new route for a stopped worker at a fixed time, with fictional models and readings."""

import copy
import unittest

from modelier.failover import select_failover
from modelier.policy import load_policy, parse_policy
from modelier.route import select_route
from test_route import DAY, EXAMPLE, HOUR, NOW, expiring, reading


def build(*names, pools=None, extra=None, vendors=None, others=(), **sections):
    """A cell of names in this order. Each route has its own agent, vendor and main pool.

    others are routes that are not in the cell. main gives a route a different main pool.
    """
    main = sections.pop("main", {})
    every = [*names, *others]
    return parse_policy({
        "schema": 1,
        "settings": {"pools": {**{main.get(name, name): {} for name in every}, **(pools or {})}},
        "routes": {name: {"agent": f"{name}-cli", "model": f"{name}-1",
                          "vendor": (vendors or {}).get(name, name), "pool": main.get(name, name),
                          "extra_pools": (extra or {}).get(name, [])} for name in every},
        "cells": {"fast": {"*": [{"route": name, "rank": rank}
                                 for rank, name in enumerate(names, 1)]}},
        **sections,
    })


def day(number):
    return f"2030-01-{number:02}T00:00:00Z"


class FailoverCase(unittest.TestCase):
    def select(self, policy, failed, *readings, now=NOW, **options):
        return select_failover(policy, "fast", "coding", failed, list(readings), now, **options)

    def green(self, policy, failed, **options):
        """Select with 0% usage in each pool."""
        return self.select(policy, failed, *(reading(pool, 0) for pool in policy["settings"]["pools"]),
                           **options)

    def assert_state(self, result, action, grade, reason=None):
        state = result["failed"]
        self.assertEqual((state["action"], state["grade"]), (action, grade))
        if reason is not None:
            self.assertEqual(state["reason"], reason)

    def assert_routes(self, result, *expected):
        selected = [result["primary"]] if result["primary"] else []
        self.assertEqual([item["route"] for item in selected + result["alternatives"]], list(expected))

    def assert_rejected(self, result, *expected):
        self.assertEqual([(item["route"], item["reason"]) for item in result["rejected"]], list(expected))


class StateTests(FailoverCase):
    def test_complete_result(self):
        policy = build("ash", "elm")
        rows = [reading("ash", 91, reset_ts=NOW + 4 * DAY), reading("elm", 0)]
        before = copy.deepcopy((policy, rows))
        result = select_failover(policy, "fast", "coding", "ash", iter(rows), NOW)
        self.assertEqual((policy, rows), before)
        self.assertEqual(list(result), ["schema", "tier", "domain", "failed", "primary", "alternatives",
                                        "rejected", "warnings"])
        self.assertEqual(result["failed"], {
            "route": "ash", "grade": "RED", "action": "replace", "reason": "weekly 91%, over daily pace",
            "resets_at": day(5)})
        self.assertEqual(result["primary"], select_route(policy, "fast", "coding", rows, NOW)["primary"])
        self.assertEqual(result["rejected"], [
            {"route": "ash", "agent": "ash-cli", "model": "ash-1", "reason": "failed_route"}])
        self.assertEqual((result["schema"], result["tier"], result["domain"], result["warnings"]),
                         (1, "fast", "coding", []))

    def test_each_action_of_the_main_and_an_extra_pool(self):
        policy = build("ash", "elm", extra={"ash": ["root"]}, pools={"root": {}})
        for used, limit, action, grade in (
                (95, False, "replace", "RED"), (None, False, "unknown", "UNKNOWN"),
                (70, False, "not_quota", "AMBER"), (5, False, "not_quota", "GREEN"),
                (95, True, "replace", "RED"), (None, True, "replace", "UNKNOWN"),
                (70, True, "replace", "AMBER"), (5, True, "replace", "GREEN")):
            for pool, other in (("ash", "root"), ("root", "ash")):
                with self.subTest(used=used, limit=limit, pool=pool):
                    result = self.select(policy, "ash", reading(pool, used), reading(other, 1),
                                         reading("elm", 1), limit_reached=limit)
                    self.assert_state(result, action, grade)
                    self.assert_routes(result, "elm")  # the selection is the same for each action

    def test_veto_pool(self):
        policy = build("ash", pools={"ash": {"vetoed_by": "gate"}, "gate": {}})
        ash = reading("ash", 5)
        self.assert_state(self.select(policy, "ash", ash, reading("gate", 95)), "replace", "GREEN",
                          "weekly 5%; vetoed_by_gate: weekly 95%")
        for rows in ([], [reading("gate", 70)], [reading("gate", None)]):
            self.assert_state(self.select(policy, "ash", ash, *rows), "not_quota", "GREEN", "weekly 5%")

    def test_only_the_veto_of_the_main_pool_counts(self):
        policy = build("ash", extra={"ash": ["root"]}, pools={"root": {"vetoed_by": "gate"}, "gate": {}})
        result = self.select(policy, "ash", reading("ash", 5), reading("root", 5), reading("gate", 95))
        self.assert_state(result, "not_quota", "GREEN")

    def test_red_comes_before_unknown(self):
        policy = build("ash", extra={"ash": ["root"]}, pools={"root": {}, "ash": {"vetoed_by": "gate"},
                                                              "gate": {}})
        self.assert_state(self.select(policy, "ash", reading("root", 95)), "replace", "RED")
        self.assert_state(self.select(policy, "ash", reading("gate", 95)), "replace", "UNKNOWN")
        self.assert_state(self.select(policy, "ash"), "unknown", "UNKNOWN")
        self.assert_state(self.select(policy, "ash", limit_reached=True), "replace", "UNKNOWN",
                          "no reading; root: no reading; limit_reached")

    def test_age_reset_and_blind_pool(self):
        policy = build("ash", pools={"ash": {"blind": True}})
        passed = dict(reading("ash", 99, reset_ts=NOW - 1), observed_ts=NOW - HOUR)
        for rows in ([], [passed], [reading("ash", "x")]):
            self.assert_state(self.select(policy, "ash", *rows), "unknown", "UNKNOWN")
        self.assert_state(self.select(policy, "ash"), "unknown", "UNKNOWN", "no reading")
        for used, action, grade in ((95, "replace", "RED"), (5, "unknown", "UNKNOWN")):
            row = dict(reading("ash", used), observed_ts=NOW - 60)
            self.assert_state(self.select(policy, "ash", row, max_age=59), action, grade)

    def test_expiring_pool_did_not_stop_the_worker(self):
        self.assert_state(self.select(build("ash"), "ash", expiring("ash", 95)), "not_quota", "GREEN")

    def test_latest_reset_of_the_red_windows(self):
        policy = build("ash", extra={"ash": ["root"]},
                       pools={"root": {}, "ash": {"vetoed_by": "gate"}, "gate": {}})
        rows = [reading("ash", 100, "5h", reset_ts=NOW + 2 * HOUR),
                reading("ash", 10, reset_ts=NOW + 6 * DAY),  # not RED, so it stops nothing
                reading("root", 5, reset_ts=NOW + 5 * DAY)]
        self.assertEqual(self.select(policy, "ash", *rows)["failed"]["resets_at"], "2030-01-01T02:00:00Z")
        rows[2] = reading("root", 95, reset_ts=NOW + 2 * DAY)
        self.assertEqual(self.select(policy, "ash", *rows)["failed"]["resets_at"], day(3))
        rows.append(reading("gate", 95, reset_ts=NOW + 3 * DAY))
        self.assertEqual(self.select(policy, "ash", *rows)["failed"]["resets_at"], day(4))

    def test_reset_is_null_when_it_is_not_known(self):
        policy = build("ash", extra={"ash": ["root"]}, pools={"root": {}})
        dated = reading("ash", 95, reset_ts=NOW + DAY)
        for rows, limit in (
                ([dated, reading("root", 95)], False),  # one RED window has no reset
                ([reading("ash", 5, reset_ts=NOW + DAY), reading("root", 5)], True),
                ([reading("ash", 5, reset_ts=NOW + DAY), reading("root", 5)], False),
                ([], False)):
            with self.subTest(rows=rows, limit=limit):
                result = self.select(policy, "ash", *rows, limit_reached=limit)
                self.assertIsNone(result["failed"]["resets_at"])

    def test_empty_balance_has_no_reset(self):
        policy = build("ash", pools={"ash": {"balance": {"warning": 5, "minimum": 1}}})
        row = {"pool": "ash", "window": "balance", "balance": 0, "observed_ts": NOW}
        result = self.select(policy, "ash", row)
        self.assert_state(result, "replace", "RED")
        self.assertIsNone(result["failed"]["resets_at"])


class SelectionTests(FailoverCase):
    def test_shared_main_and_extra_pools(self):
        policy = build("ash", "elm", "fir", "oak", "yew", pools={"root": {}, "soil": {}},
                       extra={"ash": ["root"], "elm": ["ash"], "fir": ["soil", "root"], "yew": ["soil"]},
                       main={"oak": "root"})
        for limit in (False, True):
            result = self.green(policy, "ash", limit_reached=limit)
            self.assert_routes(result, "yew")
            self.assert_rejected(result, ("ash", "failed_route"), ("elm", "shares_pool_ash"),
                                 ("fir", "shares_pool_root"), ("oak", "shares_pool_root"))

    def test_the_same_vendor_in_a_different_pool_stays_available(self):
        policy = build("ash", "elm", "oak", vendors={"elm": "ash", "oak": "ash"}, main={"oak": "ash"})
        result = self.select(policy, "ash", reading("ash", 95), reading("elm", 5))
        self.assert_routes(result, "elm")
        self.assert_rejected(result, ("ash", "failed_route"), ("oak", "shares_pool_ash"))

    def test_failed_route_outside_the_cell(self):
        policy = build("ash", "elm", others=["oak"], main={"oak": "elm"})
        result = self.select(policy, "oak", reading("ash", 5), reading("elm", 95))
        self.assert_state(result, "replace", "RED")
        self.assert_routes(result, "ash")
        self.assert_rejected(result, ("elm", "shares_pool_elm"))
        policy = build("ash", others=["oak"])
        result = self.green(policy, "oak")
        self.assert_routes(result, "ash")
        self.assert_rejected(result)

    def test_unmetered_pool(self):
        policy = build("ash", "elm", "oak", pools={"ash": {"unmetered": True}}, main={"elm": "ash"})
        result = self.select(policy, "ash", reading("oak", 5))
        self.assert_state(result, "not_quota", "GREEN", "unmetered")
        self.assert_routes(result, "elm", "oak")
        self.assert_rejected(result, ("ash", "failed_route"))
        result = self.select(policy, "ash", reading("oak", 5), limit_reached=True)
        self.assert_state(result, "replace", "GREEN", "unmetered; limit_reached")
        self.assert_routes(result, "oak")
        self.assert_rejected(result, ("ash", "failed_route"), ("elm", "shares_pool_ash"))

    def test_a_limit_message_also_stops_the_routes_that_its_pool_vetoes(self):
        policy = build("ash", "elm", "fir", pools={"ash": {}, "elm": {"vetoed_by": "ash"}})
        result = self.green(policy, "ash", limit_reached=True)
        self.assert_routes(result, "fir")
        self.assert_rejected(result, ("ash", "failed_route"), ("elm", "vetoed_by_ash"))
        self.assert_routes(self.green(policy, "ash"), "elm", "fir")

    def test_a_shared_metered_pool_beside_an_unmetered_pool(self):
        policy = build("ash", "elm", pools={"free": {"unmetered": True}, "root": {}},
                       extra={"ash": ["free", "root"], "elm": ["free", "root"]})
        self.assert_rejected(self.green(policy, "ash"), ("ash", "failed_route"), ("elm", "shares_pool_root"))
        self.assert_rejected(self.green(policy, "ash", limit_reached=True), ("ash", "failed_route"),
                             ("elm", "shares_pool_free"))

    def test_shared_pool_comes_before_the_usual_reasons(self):
        policy = build("ash", "elm", "oak", "yew", vendors={"elm": "ash", "yew": "ash"},
                       main={"elm": "ash"})
        result = self.select(policy, "ash", reading("ash", 95), reading("oak", 95), reading("yew", 5),
                             authors=["ash"])
        self.assertIsNone(result["primary"])
        self.assert_rejected(result, ("ash", "failed_route"), ("elm", "shares_pool_ash"),
                             ("oak", "pool_RED"), ("yew", "excluded_vendor"))

    def test_authors_and_excluded_vendors(self):
        policy = build("ash", "elm", "oak", "yew", others=["bay"], vendors={"bay": "elm"})
        result = self.green(policy, "ash", authors=["bay"], exclude_vendors=["OAK", "none"])
        self.assert_routes(result, "yew")
        self.assert_rejected(result, ("ash", "failed_route"), ("elm", "excluded_vendor"),
                             ("oak", "excluded_vendor"))
        self.assertEqual(result["warnings"], ["excluded vendor 'none' has no route in the policy"])

    def test_paid_usage_is_never_permitted(self):
        policy = build("ash", "elm", pools={"elm": {"overflow": True}})
        result = self.select(policy, "ash", reading("ash", 95), reading("elm", 95))
        self.assertIsNone(result["primary"])
        self.assert_rejected(result, ("ash", "failed_route"), ("elm", "overflow_not_permitted"))
        with self.assertRaises(TypeError):
            self.select(policy, "ash", allow_overflow=["elm"])

    def test_withheld_pool_cannot_be_blind(self):
        policy = build("ash", "elm", pools={"elm": {"blind": True}})
        self.assert_routes(self.select(policy, "ash"), "elm")
        self.assert_rejected(self.select(policy, "ash", withheld=["elm"]), ("ash", "failed_route"),
                             ("elm", "pool_UNKNOWN"))

    def test_order_and_preferences_do_not_change(self):
        policy = load_policy(EXAMPLE)
        rows = [reading(pool, 5) for pool in policy["settings"]["pools"]]
        for tier in policy["cells"]:
            for failed in policy["routes"]:
                with self.subTest(tier=tier, failed=failed):
                    result = select_failover(policy, tier, "coding", failed, rows, NOW)
                    trimmed = copy.deepcopy(policy)
                    pools = {name: route["pool"] for name, route in policy["routes"].items()}
                    gone = [name for name, pool in pools.items() if name == failed or (
                        pool == pools[failed] and pool != "garden")]
                    for slots in trimmed["cells"][tier].values():
                        slots[:] = [slot for slot in slots if slot["route"] not in gone]
                    expected = select_route(trimmed, tier, "coding", rows, NOW)
                    self.assertEqual((result["primary"], result["alternatives"]),
                                     (expected["primary"], expected["alternatives"]))

    def test_route_is_the_same_without_blocked_routes(self):
        policy = load_policy(EXAMPLE)
        for used in (5, 70, 95):
            rows = [reading(pool, used) for pool in policy["settings"]["pools"]]
            for tier in policy["cells"]:
                expected = select_route(policy, tier, "coding", rows, NOW)
                for blocked in (None, {}, {"unknown": "failed_route"}):
                    with self.subTest(used=used, tier=tier, blocked=blocked):
                        self.assertEqual(
                            select_route(policy, tier, "coding", rows, NOW, blocked=blocked), expected)


class ArgumentTests(FailoverCase):
    def test_bad_arguments(self):
        policy = build("ash")
        for failed, options, text in (
                ("PRIVATE", {}, "^failed: unknown route$"), (None, {}, "^failed"), ([], {}, "^failed"),
                ("ash", {"limit_reached": "false"}, "^limit_reached"),
                ("ash", {"limit_reached": 1}, "^limit_reached"),
                ("ash", {"authors": ["PRIVATE"]}, "^authors: unknown route$"),
                ("ash", {"authors": "ash"}, "^authors"), ("ash", {"exclude_vendors": "ash"}, "^exclude"),
                ("ash", {"withheld": "ash"}, "^withheld"), ("ash", {"now": float("nan")}, "^now"),
                ("ash", {"max_age": -1}, "^max_age")):
            with self.subTest(failed=failed, options=options), self.assertRaisesRegex(ValueError, text):
                self.select(policy, failed, **options)
        with self.assertRaisesRegex(ValueError, "unknown tier"):
            select_failover(policy, "PRIVATE", "coding", "ash", [], NOW)


if __name__ == "__main__":
    unittest.main()
