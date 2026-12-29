"""Prepaid balances in normalized readings and policy routes."""

import itertools
import math
import unittest

from modelier.grade import grade_pool
from modelier.policy import PolicyError, parse_policy
from modelier.route import select_route


NOW = 1893456000
PREPAID = {"balance": {"warning": 12, "minimum": 2}}


def policy(wallet=PREPAID, *, extra=False, veto=False):
    route = {"agent": "rose-cli", "model": "bud", "vendor": "rose", "pool": "wallet"}
    main = {"unmetered": True}
    if extra or veto:
        route["pool"] = "garden"
    if extra:
        route["extra_pools"] = ["wallet"]
    if veto:
        main["vetoed_by"] = "wallet"
    return parse_policy({
        "schema": 1, "settings": {"pools": {"wallet": wallet, "garden": main}},
        "routes": {"grow": route},
        "cells": {"fast": {"*": [{"route": "grow", "rank": 3}]}},
    })


def reading(amount, age=0, **fields):
    return dict(pool="wallet", window="balance", observed_ts=NOW - age, balance=amount, **fields)


def monthly(used=40):
    return {"pool": "wallet", "window": "monthly", "observed_ts": NOW, "used_pct": used}


def grade(*rows, wallet=PREPAID):
    return grade_pool("wallet", rows, policy(wallet)["settings"], NOW)


def route(config, rows, **options):
    return select_route(config, "fast", "coding", rows, NOW, **options)


class BalanceTest(unittest.TestCase):
    def test_policy_limits(self):
        for warning, minimum in [(1e-6, 0), (10**15, 1e-6), (10**15, 10**15 - 1)]:
            config = {"balance": {"warning": warning, "minimum": minimum}}
            self.assertEqual(grade(reading(warning), wallet=config)["grade"], "GREEN")
            self.assertEqual(grade(reading(minimum), wallet=config)["grade"], "RED")

    def test_invalid_policy(self):
        amounts = PREPAID["balance"]
        bad = [None, {}, [], {"minimum": 1}, {"warning": 3}, dict(amounts, currency="coin"),
               dict(amounts, warning=2), dict(amounts, minimum=13), dict(amounts, minimum=5e-7),
               {"warning": 5e-7, "minimum": 0}, {"warning": 0, "minimum": 0}]
        for field in amounts:
            for value in (None, True, "4", -1, 10**15 + 1, math.inf, math.nan):
                bad.append(dict(amounts, **{field: value}))
        for value in bad:
            with self.subTest(value=value), self.assertRaisesRegex(PolicyError, "balance"):
                policy({"balance": value})

    def test_incompatible_pool_flags(self):
        for flag in ("overflow", "unmetered"):
            with self.subTest(flag=flag):
                with self.assertRaisesRegex(PolicyError, f"{flag}: cannot be true with balance"):
                    policy(dict(PREPAID, **{flag: True}))
                policy(dict(PREPAID, **{flag: False}))

    def test_amounts(self):
        for amount, expected in [(-1, "RED"), (-0.1, "RED"), (0, "RED"), (2, "RED"),
                                 (2.01, "AMBER"), (11.99, "AMBER"), ("12.00", "GREEN"),
                                 ("999999999999999", "GREEN"), (10**15, "GREEN")]:
            with self.subTest(amount=amount):
                result = grade(reading(amount, note="private"))
                self.assertEqual((result["grade"], result["usage_grade"]), (expected, expected))
                self.assertEqual(result["reason"], f"balance {float(amount):.2f}")
                window = result["windows"]["balance"]
                self.assertIsInstance(window["balance"], float)
                self.assertEqual(window["balance"], float(amount))
                self.assertIsNone(window["used_pct"])
                self.assertIsNone(result["used_pct"])
                self.assertEqual(result["penalty"], 0)
                self.assertIsNone(result["pace_state"])
                self.assertFalse(result["expiring"])
                self.assertNotIn("private", str(result))

    def test_debt_floor(self):
        for debt in (-10**15, -10**15 - 1, -10**400, -1e300, -math.inf):
            with self.subTest(debt=debt):
                result = grade(reading(debt))
                self.assertEqual(result["grade"], "RED")
                self.assertEqual(result["reason"], "balance -1000000000000000.00")
                amount = result["windows"]["balance"]["balance"]
                self.assertIsInstance(amount, float)
                self.assertEqual(amount, -1e15)

    def test_bad_readings(self):
        for amount in (None, True, False, [], {}, math.nan, math.inf, 10**15 + 1,
                       "-1", "1e2", " 12", "1000000000000000", "private", b"12"):
            with self.subTest(amount=amount):
                result = grade(reading(amount))
                self.assertEqual(result["grade"], "UNKNOWN")
                self.assertEqual(result["reason"], "balance unknown")
                self.assertIsNone(result["windows"]["balance"]["balance"])
        row = reading(12)
        del row["balance"]
        self.assertEqual(grade(row)["grade"], "UNKNOWN")

    def test_conflicting_fields(self):
        fields = ("used_pct", "used", "limit", "reset_ts", "window_minutes")
        self.assertEqual(grade(reading(12, **dict.fromkeys(fields)))["grade"], "GREEN")
        for key in fields:
            for value in (0, False, 20):
                with self.subTest(field=key, value=value):
                    self.assertEqual(grade(reading(12, **{key: value}))["grade"], "UNKNOWN")
        for value in (None, 12):
            self.assertEqual(grade(dict(monthly(), balance=value), wallet={})["grade"], "UNKNOWN")

    def test_required_balance_and_other_windows(self):
        self.assertEqual(grade()["grade"], "UNKNOWN")
        self.assertEqual(grade(monthly())["grade"], "UNKNOWN")
        self.assertEqual(grade(monthly(90))["grade"], "RED")
        self.assertEqual(grade(reading(12), wallet={})["grade"], "UNKNOWN")
        wallet = dict(PREPAID, required_windows=["balance", "monthly"])
        self.assertEqual(grade(reading(12), wallet=wallet)["grade"], "UNKNOWN")
        self.assertEqual(grade(reading(12), monthly(), wallet=wallet)["grade"], "GREEN")
        for amount, used, expected in [(3, 40, "AMBER"), (12, 70, "AMBER"),
                                       (2, 40, "RED"), (12, 90, "RED")]:
            result = grade(reading(amount), monthly(used))
            self.assertEqual(result["grade"], expected)
            self.assertEqual(result["penalty"], grade(monthly(used), wallet={})["penalty"])
            self.assertEqual(result["used_pct"], used)

    def test_balance_keeps_weekly_bonus_and_expiry(self):
        weekly = dict(monthly(50), window="weekly", reset_ts=NOW + 2 * 86400)
        result = grade(weekly, reading(3))
        self.assertEqual(result["usage_grade"], "AMBER")
        self.assertEqual(result["penalty"], grade(weekly, wallet={})["penalty"])
        result = grade(dict(weekly, used_pct=90, reset_ts=NOW + 60), reading(3))
        self.assertTrue(result["expiring"])
        self.assertFalse(result["windows"]["balance"]["expiring"])
        self.assertEqual((result["grade"], result["usage_grade"]), ("AMBER", "RED"))

    def test_join(self):
        rows = [reading(12), reading(5, 60), reading(1, 61), reading(None)]
        expected = grade(*rows)
        self.assertEqual(expected["reason"], "balance 5.00")
        self.assertEqual(expected["windows"]["balance"]["observed_ts"], NOW)
        for order in itertools.permutations(rows):
            self.assertEqual(grade(*order), expected)
        self.assertEqual(grade(reading(None), reading(12, 61))["grade"], "GREEN")
        self.assertEqual(grade(reading(12), reading(1, -1))["grade"], "GREEN")
        self.assertEqual(grade(reading(12), reading(1))["grade"], "RED")

    def test_unknown_updates_do_not_move_the_join_or_age(self):
        cases = [
            ([reading(1, 70), reading(12, 20), reading(None)], 20, 1, "RED"),
            ([reading(1, 61), reading(None)], 61, 1, "RED"),
            ([reading(12, 31), reading(None)], 31, 12, "UNKNOWN"),
            ([reading(1, 81), reading(12, 20), reading(math.nan)], 20, 12, "GREEN"),
            ([reading(None, 20), reading(math.inf)], 0, None, "UNKNOWN"),
        ]
        wallet = dict(PREPAID, max_age=30)
        veto = policy(veto=True)
        for rows, age, amount, expected in cases:
            result = grade(*rows, wallet=wallet)
            window = result["windows"]["balance"]
            self.assertEqual(window["observed_ts"], NOW - age)
            self.assertEqual(window["balance"], amount)
            self.assertEqual(result["grade"], expected)
            for order in itertools.permutations(rows):
                with self.subTest(order=order):
                    self.assertEqual(grade(*order, wallet=wallet), result)
                    if expected == "RED":
                        rejected = route(veto, order)["rejected"]
                        self.assertEqual(rejected[0]["reason"], "vetoed_by_wallet")

    def test_age(self):
        wallet = dict(PREPAID, max_age=30)
        self.assertEqual(grade(reading(12, 30), wallet=wallet)["grade"], "GREEN")
        self.assertEqual(grade(reading(12, 31), reading(None), wallet=wallet)["grade"], "UNKNOWN")
        self.assertEqual(grade(reading(1, 31), wallet=wallet)["grade"], "RED")
        self.assertEqual(grade(reading(12, 31 * 86400 + 1))["grade"], "UNKNOWN")
        result = route(policy(), [reading(12, 31)], max_age=30)
        self.assertEqual(result["rejected"][0]["reason"], "pool_UNKNOWN")

    def test_extra_pool_and_veto(self):
        config = policy(extra=True)
        for rows in ([], [reading(2)], [reading(12, 31)]):
            result = route(config, rows, max_age=30)
            self.assertEqual(result["rejected"][0]["reason"], "limited_by_wallet")
        chosen = route(config, [reading(5)])["primary"]
        self.assertEqual((chosen["grade"], chosen["score"]), ("AMBER", 103))
        self.assertIn("wallet: balance 5.00", chosen["reason"])
        veto = policy(veto=True)
        self.assertEqual(route(veto, [reading(-1)])["rejected"][0]["reason"], "vetoed_by_wallet")
        self.assertEqual(route(veto, [])["primary"]["grade"], "GREEN")

    def test_legacy_policy(self):
        result = route(policy({}), [monthly()])
        self.assertEqual(result["primary"], {
            "route": "grow", "agent": "rose-cli", "model": "bud", "vendor": "rose",
            "pool": "wallet", "effort": None, "grade": "GREEN", "score": 9,
            "blind": False, "overflow": False, "reason": "monthly 40%",
        })
