"""Quota behavior at fixed times, using synthetic readings."""

import math
import random
import unittest
from copy import deepcopy
from datetime import datetime
from fractions import Fraction
from itertools import permutations
from unittest.mock import patch
from zoneinfo import ZoneInfo

from modelier.grade import grade_pool


NOW = 1893456000
HOUR = 3600
DAY = 24 * HOUR


def reading(used, window="weekly", **fields):
    return {"pool": "paint", "window": window, "used_pct": used, "observed_ts": NOW, **fields}


class GradeTests(unittest.TestCase):
    def setUp(self):
        self.pool = {"unmetered": False, "never_expiring": False, "expiring_max_pct": 98}
        self.settings = {
            "timezone": "UTC",
            "quiet_hours": None,
            "thresholds": {"amber": 60, "red": 85, "pace_floor": 0.75},
            "expiring": {"active_hours": 16, "max_pct": 98},
            "pools": {"paint": self.pool},
        }

    def grade(self, *rows, now=NOW):
        return grade_pool("paint", list(rows), self.settings, now)

    def test_amount_and_limit(self):
        row = {"pool": "paint", "window": "weekly", "observed_ts": NOW, "used": "4.25"}
        self.assertEqual(self.grade(row)["grade"], "UNKNOWN")
        self.pool["limits"] = {"weekly": 5, "team-weekly": 10}
        self.assertEqual(self.grade(row), self.grade(reading(85)))
        self.assertEqual(self.grade(dict(row, limit=10)), self.grade(reading(85)))
        over = self.grade(dict(row, limit="4.0"))
        self.assertEqual((over["grade"], over["used_pct"]), ("RED", 106.25))
        self.assertEqual(self.grade(dict(row, used=0)), self.grade(reading(0)))
        self.assertEqual(self.grade(dict(row, window="other-weekly"))["grade"], "UNKNOWN")
        self.assertEqual(self.grade(dict(row, used=0.51, limit=0.6)), self.grade(reading(85)))

    def amount_grade(self, used, limit, **fields):
        return self.grade({"pool": "paint", "window": "weekly", "observed_ts": NOW,
                           "used": used, "limit": limit, **fields})

    def test_amount_just_above_threshold(self):
        for convert in (int, str):
            result = self.amount_grade(convert(680000000000006), convert(800000000000007))
            self.assertGreater(result["used_pct"], 85)
            self.assertEqual(result["grade"], "RED")
        result = self.amount_grade(294000000000001, 300000000000001, reset_ts=NOW + HOUR)
        self.assertGreater(result["used_pct"], 98)
        self.assertEqual(result["grade"], "RED")
        self.assertFalse(result["expiring"])

    def test_exact_amount_thresholds(self):
        for used, pct, grade in [(18, 60.0, "AMBER"), (25.5, 85.0, "AMBER"),
                                 (29.4, 98.0, "RED"), (30, 100.0, "RED")]:
            result = self.amount_grade(used, 30)
            self.assertEqual((result["used_pct"], result["grade"]), (pct, grade))

    def test_amount_ranges(self):
        self.assertEqual(self.amount_grade(0, 1e-6)["used_pct"], 0)
        self.assertEqual(self.amount_grade(10**15, 10**15)["used_pct"], 100)
        self.assertEqual(self.amount_grade(10**15, 1e-6)["used_pct"], 1e23 + math.ulp(1e23))
        self.pool["limits"] = {"weekly": 10}
        above = math.nextafter(1e15, math.inf)
        for used, limit in [(math.nextafter(0, -math.inf), 1), (above, 1),
                            (1, math.nextafter(1e-6, 0)), (1, above)]:
            self.assertEqual(self.amount_grade(used, limit)["grade"], "UNKNOWN")

    def test_amount_rounds_to_smallest_float_at_or_above_exact_percentage(self):
        rng = random.Random(12345)
        for threshold in (60, 85, 98, 100):
            for _ in range(500):
                limit = rng.randrange(10**14, 10**15 - 2)
                used = threshold * limit // 100 + rng.randint(-2, 2)
                exact = Fraction(100 * used, limit)
                pct = self.amount_grade(used, limit)["used_pct"]
                self.assertGreaterEqual(pct, exact)
                self.assertLess(math.nextafter(pct, -math.inf), exact)

    def test_invalid_amount_or_limit(self):
        self.pool["limits"] = {"weekly": 10}
        row = {"pool": "paint", "window": "weekly", "observed_ts": NOW, "used": 1}
        for bad in (None, True, -1, "1e2", " 1", "1" * 16, b"1", float("nan"), float("inf")):
            for field in ("used", "limit"):
                with self.subTest(field=field, bad=bad):
                    self.assertEqual(self.grade({**row, field: bad})["grade"], "UNKNOWN")
        for fields in ({"limit": 0}, {"limit": "0"}, {"used_pct": None}, {"used_pct": 10}):
            self.assertEqual(self.grade({**row, **fields})["grade"], "UNKNOWN")
        self.assertEqual(self.grade(reading(10, limit=None))["grade"], "UNKNOWN")
        self.assertEqual(self.grade(reading(10), dict(row, limit=0)), self.grade(reading(10)))

    def test_named_lengths_apply_to_penalty_and_pace(self):
        for name, hours in [("session", 5), ("team-session", 5), ("4h", 4),
                            ("team-168h", 168), ("720h", 720)]:
            with self.subTest(name=name):
                row = reading(40, name, reset_ts=NOW + (hours - 1) * HOUR, window_minutes=None)
                result = self.grade(row)
                self.assertEqual(result, self.grade(dict(row, window_minutes=hours * 60)))
                if hours == 5:
                    self.assertEqual((result["grade"], result["penalty"]), ("GREEN", 21))
                if hours == 168:
                    self.assertEqual(result["pace_state"], "OVER_DAILY")

    def test_expiring_pool_counts_session_without_length(self):
        result = self.grade(reading(98, reset_ts=NOW + HOUR),
                            reading(90, "session", reset_ts=NOW + HOUR, window_minutes=None))
        self.assertTrue(result["expiring"])
        self.assertEqual(result["penalty"], 22.5)

    def test_undated_peak_keeps_base_observation_time(self):
        dated = reading(30, "other", observed_ts=NOW - 100, reset_ts=NOW + 7 * DAY,
                        window_minutes=10080)
        window = self.grade(dated, reading(59, "other"))["windows"]["other"]
        self.assertEqual((window["used_pct"], window["observed_ts"]), (59, NOW - 100))

    def test_required_window_and_age_preserve_red(self):
        self.pool.update(required_windows=["monthly"], max_age=6 * HOUR)
        for used, expected in [(10, "UNKNOWN"), (99, "RED")]:
            self.assertEqual(self.grade(reading(used))["grade"], expected)
            row = reading(used, "monthly", observed_ts=NOW - 7 * HOUR,
                          reset_ts=NOW + 20 * DAY, window_minutes=43200)
            self.assertEqual(self.grade(row)["grade"], expected)
        self.assertEqual(self.grade(reading(10, "monthly", observed_ts=NOW - 6 * HOUR))["grade"],
                         "GREEN")

    def test_missing_and_unmetered(self):
        result = self.grade()
        self.assertEqual(result["grade"], "UNKNOWN")
        self.assertEqual(result["usage_grade"], "UNKNOWN")
        self.assertIsNone(result["used_pct"])
        self.assertEqual(result["reason"], "no reading")
        self.pool["unmetered"] = True
        self.assertEqual(self.grade(reading(100)), {
            "grade": "GREEN", "usage_grade": "GREEN", "used_pct": None, "penalty": 0,
            "pace_state": None, "expiring": False, "windows": {}, "reason": "unmetered",
        })

    def test_only_selected_pool_and_no_mutation(self):
        rows = [reading(99, pool="ink"), reading("15.5", "5h")]
        original = deepcopy((rows, self.settings))
        result = grade_pool("paint", rows, self.settings, NOW)
        self.assertEqual(result["used_pct"], 15.5)
        self.assertEqual(list(result["windows"]), ["5h"])
        self.assertEqual((rows, self.settings), original)

    def test_usage_thresholds_are_configurable_and_inclusive(self):
        self.settings["thresholds"].update(amber=40, red=70)
        for used, expected in [(0, "GREEN"), (39.99, "GREEN"), (40, "AMBER"),
                               (70, "AMBER"), (70.01, "RED"), (110, "RED")]:
            with self.subTest(used=used):
                result = self.grade(reading(used))
                self.assertEqual(result["grade"], expected)
                self.assertEqual(result["usage_grade"], expected)

    def test_unusable_readings(self):
        for used in (None, True, False, -0.1, "?", "nan", "inf", float("-inf")):
            with self.subTest(used=used):
                self.assertEqual(self.grade(reading(used))["grade"], "UNKNOWN")
        for reset in ("bad", -1, 253402214401):
            with self.subTest(reset=reset):
                self.assertEqual(self.grade(reading(90, reset_ts=reset))["grade"], "UNKNOWN")

    def test_unknown_wins_unless_another_window_stays_red(self):
        unknown = reading(None, "5h")
        for used, expected in [(20, "UNKNOWN"), (75, "UNKNOWN"), (95, "RED")]:
            result = self.grade(unknown, reading(used))
            self.assertEqual(result["grade"], expected)
            self.assertEqual(result["usage_grade"], expected)
            self.assertEqual(result["used_pct"], used)
        result = self.grade(unknown, reading(95, reset_ts=NOW + HOUR))
        self.assertEqual(result["grade"], "UNKNOWN")
        self.assertEqual(result["usage_grade"], "UNKNOWN")

    def test_a_full_window_is_always_red(self):
        self.settings["thresholds"]["red"] = 100
        self.settings["expiring"]["max_pct"] = self.pool["expiring_max_pct"] = 100
        for used, grade in ((99.9, "AMBER"), (100, "RED"), (100.1, "RED"), (250, "RED")):
            for fields in ({}, {"window": "5h"}, {"window": "monthly"}):
                with self.subTest(used=used, fields=fields):
                    result = self.grade(reading(used, **fields))
                    self.assertEqual((result["grade"], result["usage_grade"]), (grade, grade))
        self.assertEqual(self.grade(reading(99.9, reset_ts=NOW + HOUR))["grade"], "GREEN")
        self.assertEqual(self.grade(reading(100, reset_ts=NOW + HOUR))["grade"], "RED")
        # After the reset, the old percentage does not count.
        full = reading(100, reset_ts=NOW + HOUR)
        self.assertEqual(self.grade(full, now=NOW + HOUR)["grade"], "UNKNOWN")
        fresh = reading(1, observed_ts=NOW + HOUR, reset_ts=NOW + 100 * HOUR)
        self.assertEqual(self.grade(full, fresh, now=NOW + HOUR)["grade"], "GREEN")

    def test_pending_requires_observation_at_or_after_boundary(self):
        pending = reading(99, observed_ts=NOW - 120, reset_ts=NOW)
        stale = reading(1, observed_ts=NOW - 1, reset_ts=NOW + 7 * DAY)
        result = self.grade(stale, pending)
        self.assertEqual(result["grade"], "UNKNOWN")
        self.assertTrue(result["windows"]["weekly"]["pending"])
        self.assertIn("reset pending", result["reason"])
        self.assertIsNone(result["used_pct"])
        self.assertIsNone(result["pace_state"])
        self.assertEqual(self.grade(pending, reading(90, "5h"))["grade"], "RED")
        fresh = dict(stale, observed_ts=NOW)
        self.assertEqual(self.grade(fresh, pending, stale)["used_pct"], 1)

    def test_conflict_resolution_at_one_minute(self):
        older = reading(90, "5h", observed_ts=NOW - 60, reset_ts=NOW + HOUR)
        newer = reading(10, "5h", reset_ts=NOW + HOUR)
        self.assertEqual(self.grade(newer, older)["used_pct"], 90)
        older["observed_ts"] -= 1
        self.assertEqual(self.grade(newer, older)["used_pct"], 10)

    def test_unconfirmed_reading_cannot_lower_confirmed_use(self):
        older = reading(78, observed_ts=NOW - 300, reset_ts=NOW + DAY)
        for value, expected in [(None, 78), (20, 78), (90, 90)]:
            self.assertEqual(self.grade(older, reading(value))["used_pct"], expected)

    def test_weekly_pace_and_score_are_distinct_from_grade(self):
        for used, state, grade in [(0, "UNDER", "GREEN"), (14.28, "ON_PACE", "GREEN"),
                                   (14.29, "OVER_DAILY", "GREEN"), (25, "OVER_DAILY", "GREEN"),
                                   (25.01, "OVER_DAILY", "AMBER")]:
            with self.subTest(used=used):
                result = self.grade(reading(used, reset_ts=NOW + 7 * DAY))
                self.assertEqual(result["pace_state"], state)
                self.assertEqual(result["usage_grade"], "GREEN")
                self.assertEqual(result["grade"], grade)
        self.assertEqual(self.grade(reading(25, reset_ts=NOW + 7 * DAY))["penalty"], 70.71)
        self.settings["thresholds"]["pace_floor"] = 0.5
        self.assertEqual(self.grade(reading(30, reset_ts=NOW + 7 * DAY))["grade"], "GREEN")

    def test_worst_weekly_pace_and_short_penalty(self):
        result = self.grade(reading(5, reset_ts=NOW + 4 * DAY),
                            reading(25, "custom", reset_ts=NOW + 7 * DAY, window_minutes=10080),
                            reading(20, "5h", reset_ts=NOW + 5 * HOUR))
        self.assertEqual(result["pace_state"], "OVER_DAILY")
        self.assertEqual(result["penalty"], 75.71)
        self.assertEqual(result["grade"], "GREEN")

    def test_under_budget_discount(self):
        self.assertEqual(self.grade(reading(50, reset_ts=NOW + 2 * DAY))["penalty"], 3.21)
        self.assertEqual(self.grade(reading(50, reset_ts=NOW + 2 * DAY + 1))["penalty"], 7.5)
        self.assertEqual(self.grade(reading(5, reset_ts=NOW + DAY))["penalty"], 0)

    def test_grouped_monthly_uses_synthesized_length_only_for_penalty(self):
        row = reading(40, "large-monthly", reset_ts=NOW + 30 * DAY, window_minutes=None)
        result = self.grade(row)
        window = result["windows"]["large-monthly"]
        self.assertEqual(window["window_minutes"], 43200)
        self.assertEqual(window["window_minutes_source"], "synthesized")
        self.assertEqual(result["grade"], "GREEN")
        self.assertEqual(result["penalty"], 16)
        explicit = self.grade(dict(row, window_minutes=43200))
        self.assertEqual(explicit["windows"]["large-monthly"]["window_minutes_source"], "provider")
        self.assertEqual(explicit["grade"], "AMBER")

    def test_monthly_pace_needs_length(self):
        row = reading(40, "monthly", reset_ts=NOW + 30 * DAY)
        self.assertEqual(self.grade(row)["grade"], "GREEN")
        result = self.grade(dict(row, window_minutes=43200))
        self.assertEqual(result["grade"], "AMBER")
        self.assertIsNone(result["pace_state"])
        self.assertFalse(result["expiring"])
        self.assertIn("pace", result["reason"])

    def test_monthly_window_accepts_31_day_length(self):
        row = reading(5, "monthly", window_minutes=44640, reset_ts=NOW + 31 * DAY)
        result = self.grade(row)
        self.assertEqual(result["grade"], "GREEN")
        self.assertEqual(result["windows"]["monthly"]["window_minutes"], 44640)
        self.assertEqual(result["windows"]["monthly"]["window_minutes_source"], "provider")

    def test_expiring_boundaries_and_pool_limits(self):
        for cap, used, expected in [(98, 60, "GREEN"), (98, 85, "GREEN"), (98, 95, "GREEN"),
                                    (98, 98, "GREEN"), (98, 98.1, "RED"),
                                    (90, 90, "GREEN"), (90, 90.1, "RED")]:
            with self.subTest(cap=cap, used=used):
                self.pool["expiring_max_pct"] = cap
                result = self.grade(reading(used, reset_ts=NOW + 10 * HOUR))
                self.assertEqual(result["grade"], expected)
                self.assertEqual(result["usage_grade"], "RED" if used > 85 else "AMBER")
                self.assertEqual(result["expiring"], used <= cap)
                if used <= cap:
                    self.assertEqual(result["penalty"], 0)
                else:
                    self.assertGreater(result["penalty"], 0)

    def test_never_expiring_pool_keeps_usage_grade(self):
        self.pool["never_expiring"] = True
        result = self.grade(reading(85, reset_ts=NOW + HOUR))
        self.assertFalse(result["expiring"])
        self.assertEqual(result["grade"], "AMBER")

    def test_exhausted_window_never_expires_even_with_full_cap(self):
        self.pool["expiring_max_pct"] = 100
        for used in (100, 101):
            result = self.grade(reading(used, reset_ts=NOW + HOUR))
            self.assertFalse(result["expiring"])
            self.assertEqual(result["grade"], "RED")
        self.assertTrue(self.grade(reading(99.99, reset_ts=NOW + HOUR))["expiring"])

    def test_expiring_time_limit_and_daily_penalty(self):
        self.settings["expiring"]["active_hours"] = 42
        at_limit = self.grade(reading(95, reset_ts=NOW + 42 * HOUR))
        self.assertTrue(at_limit["expiring"])
        self.assertEqual(at_limit["grade"], "GREEN")
        self.assertNotEqual(at_limit["pace_state"], "OVER_DAILY")
        self.assertEqual(at_limit["penalty"], 0)
        outside = self.grade(reading(95, reset_ts=NOW + 42 * HOUR + 1))
        self.assertFalse(outside["expiring"])
        self.assertEqual(outside["grade"], "RED")
        self.assertEqual(outside["pace_state"], "OVER_DAILY")
        self.assertGreater(outside["penalty"], 50)

    def test_expiring_limit_counts_time_before_the_window_start(self):
        now = NOW + 8 * HOUR  # Both clocks are active immediately after the reset.
        reset = now + 7 * DAY
        for quiet, limit in [(None, 168), ([0, 8], 112)]:
            self.settings["quiet_hours"] = quiet
            self.settings["expiring"]["active_hours"] = limit
            row = reading(95, observed_ts=now, reset_ts=reset)
            self.assertTrue(self.grade(row, now=now)["expiring"])
            self.assertFalse(self.grade(dict(row, reset_ts=reset + 1), now=now)["expiring"])

    def test_expiring_does_not_relax_short_window(self):
        result = self.grade(reading(98, reset_ts=NOW + HOUR), reading(90, "5h"))
        self.assertTrue(result["expiring"])
        self.assertEqual(result["windows"]["weekly"]["grade"], "GREEN")
        self.assertEqual(result["grade"], "RED")
        self.assertEqual(result["usage_grade"], "RED")
        self.assertEqual(result["penalty"], 22.5)

    def test_expiring_pool_waives_daily_limit_across_windows(self):
        result = self.grade(reading(95, reset_ts=NOW + HOUR),
                            reading(35, "other", reset_ts=NOW + 7 * DAY, window_minutes=10080),
                            reading(20, "5h"))
        self.assertTrue(result["expiring"])
        self.assertEqual(result["grade"], "AMBER")
        self.assertNotEqual(result["pace_state"], "OVER_DAILY")
        self.assertEqual(result["penalty"], 5)

    def test_quiet_hours_across_midnight_and_null(self):
        self.settings["timezone"] = "Asia/Seoul"
        row = reading(65, reset_ts=NOW + DAY)
        self.assertFalse(self.grade(row)["expiring"])
        for quiet in ([0, 8], [22, 6]):
            self.settings["quiet_hours"] = quiet
            self.assertTrue(self.grade(row)["expiring"])
            self.assertFalse(self.grade(dict(row, reset_ts=NOW + DAY + 1))["expiring"])

    def test_utc_quiet_hours_do_not_require_zone_data(self):
        self.settings["quiet_hours"] = [0, 8]
        with patch("modelier.grade.ZoneInfo", side_effect=AssertionError("no zone data")):
            reset = NOW + DAY + 8 * HOUR
            self.assertTrue(self.grade(reading(95, reset_ts=reset))["expiring"])
            self.assertFalse(self.grade(reading(95, reset_ts=reset + 1))["expiring"])

    def test_dst_days_and_repeated_or_skipped_quiet_hour(self):
        self.settings["timezone"] = "America/New_York"
        zone = ZoneInfo(self.settings["timezone"])
        for month, day, length in [(3, 10, 23), (11, 3, 25)]:
            start = datetime(2024, month, day, tzinfo=zone).timestamp()
            end = datetime(2024, month, day + 1, tzinfo=zone).timestamp()
            row = reading(60, reset_ts=end, observed_ts=start)
            for quiet, active in [(None, length), ([3, 10], length - 7), ([0, 8], 16),
                                  ([22, 6], 16), ([1, 2], 22 if month == 3 else 23),
                                  ([2, 3], 23 if month == 3 else 24)]:
                with self.subTest(month=month, quiet=quiet):
                    self.settings["quiet_hours"] = quiet
                    self.settings["expiring"]["active_hours"] = active
                    self.assertTrue(self.grade(row, now=start)["expiring"])
                    self.settings["expiring"]["active_hours"] = active - 1
                    self.assertFalse(self.grade(row, now=start)["expiring"])

    def test_dst_adjusts_full_week_for_elapsed_percentage(self):
        self.settings.update(timezone="America/New_York", quiet_hours=[0, 8])
        zone = ZoneInfo(self.settings["timezone"])
        now = datetime(2024, 3, 10, tzinfo=zone).timestamp()
        end = datetime(2024, 3, 11, tzinfo=zone).timestamp()
        # The 168-hour interval includes 113 active hours, with 16 left.
        row = reading(85.8, reset_ts=end, observed_ts=now)
        self.assertEqual(self.grade(row, now=now)["pace_state"], "UNDER")
        self.assertEqual(self.grade(dict(row, used_pct=85.9), now=now)["pace_state"], "ON_PACE")

    def test_overnight_quiet_hours_exclude_both_sides_of_midnight(self):
        self.settings["quiet_hours"] = [22, 6]
        self.settings["expiring"]["active_hours"] = 1
        row = reading(65, reset_ts=NOW + 6 * HOUR, observed_ts=NOW - 4 * HOUR)
        self.assertTrue(self.grade(row, now=NOW - 3 * HOUR)["expiring"])
        self.assertFalse(self.grade(row, now=NOW - 3 * HOUR - 1)["expiring"])

    def test_partial_hour_dst_transition(self):
        self.settings.update(timezone="Australia/Lord_Howe", quiet_hours=[0, 1])
        self.settings["expiring"]["active_hours"] = 23
        zone = ZoneInfo(self.settings["timezone"])
        # The clock repeats 30 minutes in April and skips 30 minutes in October.
        for month, expected in [(4, False), (10, True)]:
            start = datetime(2024, month, 7 if month == 4 else 6, tzinfo=zone)
            end = start.replace(day=start.day + 1)
            row = reading(65, reset_ts=end.timestamp(), observed_ts=start.timestamp())
            self.assertEqual(self.grade(row, now=start.timestamp())["expiring"], expected)

    def test_named_week_and_default_expiring_cap(self):
        del self.pool["expiring_max_pct"]
        self.settings["expiring"]["max_pct"] = 92
        row = reading(92, "custom-weekly", reset_ts=NOW + HOUR)
        result = self.grade(row)
        self.assertTrue(result["expiring"])
        self.assertEqual(result["grade"], "GREEN")
        self.assertEqual(result["pace_state"], "UNDER")
        self.assertEqual(result, self.grade(dict(row, window_minutes=10080)))
        self.assertEqual(self.grade(dict(row, used_pct=93))["grade"], "RED")

    def test_short_window_in_quiet_hours_does_not_get_early_discount(self):
        self.settings["quiet_hours"] = [0, 8]
        row = reading(15, "other", reset_ts=NOW + 15 * 60, window_minutes=15)
        result = self.grade(row)
        self.assertIsNone(result["pace_state"])
        self.assertEqual(result["penalty"], 9.75)

    def check_orders(self, *rows):
        expected = self.grade(*rows)
        for order in permutations(rows):
            self.assertEqual(self.grade(*order), expected)
        return expected

    def test_undated_updates_keep_reset_length_and_pace(self):
        base = reading(30, "other", observed_ts=NOW - 100, reset_ts=NOW + 7 * DAY, window_minutes=10080)
        for used in (30, 35, 59):
            result = self.check_orders(base, reading(used, "other", window_minutes=300))
            self.assertEqual(result["grade"], "AMBER")
            self.assertEqual(result["pace_state"], "OVER_DAILY")
            window = result["windows"]["other"]
            self.assertEqual(window["reset_ts"], base["reset_ts"])
            self.assertEqual(window["window_minutes"], 10080)
            self.assertEqual(window["used_pct"], used)

    def test_later_undated_drop_cannot_erase_a_confirmed_peak(self):
        for prior, raised in [(95, 95), (80, 90)]:
            base = reading(prior, observed_ts=NOW - 600, reset_ts=NOW + DAY)
            result = self.check_orders(base, reading(raised, observed_ts=NOW - 300), reading(5))
            self.assertEqual(result["grade"], "RED")
            self.assertEqual(result["used_pct"], raised)
            self.assertEqual(result["windows"]["weekly"]["reset_ts"], base["reset_ts"])

    def test_unknown_usage_does_not_replace_known_usage_or_break_conflicts(self):
        reset = NOW + 3 * DAY
        for age, gap, last in [(600, 300, None), (50, 30, reset)]:
            result = self.check_orders(reading(95, observed_ts=NOW - age, reset_ts=reset),
                                       reading(None, observed_ts=NOW - gap, reset_ts=reset),
                                       reading(5, reset_ts=last))
            self.assertEqual(result["grade"], "RED")
            self.assertEqual(result["used_pct"], 95)

    def test_multiple_passed_boundaries_and_simultaneous_confirmation(self):
        earlier = reading(80, observed_ts=NOW - 200, reset_ts=NOW - 50)
        later = reading(90, observed_ts=NOW - 100, reset_ts=NOW - 10)
        stale = reading(5, observed_ts=NOW - 30, reset_ts=NOW + 7 * DAY)
        result = self.check_orders(earlier, later, stale)
        self.assertEqual(result["grade"], "UNKNOWN")
        window = result["windows"]["weekly"]
        self.assertTrue(window["pending"])
        self.assertEqual(window["reset_ts"], NOW - 10)
        passed = reading(95, reset_ts=NOW - 60)
        fresh = reading(5, reset_ts=NOW + 7 * DAY)
        self.assertTrue(self.check_orders(passed, fresh)["windows"]["weekly"]["pending"])
        invalid = dict(passed, window_minutes=-1)
        self.assertEqual(self.check_orders(invalid, fresh)["grade"], "UNKNOWN")

    def test_highest_usage_across_reset_jitter_and_same_time(self):
        low = reading(5, "5h", reset_ts=NOW + HOUR + 1)
        for age in (0, 10, 60):
            for reset in (None, NOW + HOUR):
                high = reading(95, "5h", observed_ts=NOW - age, reset_ts=reset)
                result = self.check_orders(high, low)
                self.assertEqual(result["grade"], "RED")
                self.assertEqual(result["used_pct"], 95)
                self.assertEqual(result["windows"]["5h"]["reset_ts"], low["reset_ts"])
        self.assertEqual(self.grade(dict(high, observed_ts=NOW - 61), low)["used_pct"], 5)

    def test_conflict_interval_is_anchored_to_base(self):
        for reset in (None, NOW + DAY):
            rows = [reading(95, observed_ts=NOW - 61, reset_ts=reset),
                    reading(70, observed_ts=NOW - 60, reset_ts=reset),
                    reading(5, reset_ts=reset)]
            self.assertEqual(self.check_orders(*rows)["used_pct"], 70)
        self.assertEqual(self.grade(reading(95, observed_ts=NOW - 61),
                                    reading(5, reset_ts=NOW + DAY))["used_pct"], 5)

    def test_dated_peak_must_agree_with_base_for_expiry(self):
        reset = NOW + HOUR
        for base, peak in [
            (reading(5, reset_ts=reset),
             reading(95, observed_ts=NOW - 30, reset_ts=NOW + 6 * DAY)),
            (reading(5, reset_ts=reset),
             reading(95, observed_ts=NOW - 60, reset_ts=reset - 1)),
            (reading(12, "other", reset_ts=reset, window_minutes=10080),
             reading(95, "other", observed_ts=NOW - 1, reset_ts=reset, window_minutes=300)),
        ]:
            with self.subTest(peak=peak):
                result = self.check_orders(base, peak)
                self.assertEqual(result["grade"], "RED")
                self.assertFalse(result["expiring"])
                self.assertEqual(result["used_pct"], 95)
                self.assertEqual(result["windows"][base["window"]]["reset_ts"], reset)
                agreeing = dict(base, used_pct=95, observed_ts=NOW - 10)
                self.assertTrue(self.check_orders(base, peak, agreeing)["expiring"])
                stale = dict(agreeing, observed_ts=NOW - 61)
                self.assertFalse(self.check_orders(base, peak, stale)["expiring"])
                undated = dict(base, used_pct=96, reset_ts=None)
                self.assertTrue(self.check_orders(base, peak, undated)["expiring"])

    def test_tied_lengths_are_resolved_only_among_base_readings(self):
        for reset in (None, NOW + HOUR):
            base = reading(80, "other", reset_ts=reset, window_minutes=300)
            null = reading(70, "other", reset_ts=reset, window_minutes=None)
            other = reading(70, "other", reset_ts=reset, window_minutes=10080)
            result = self.check_orders(base, null)
            self.assertEqual(result["windows"]["other"]["window_minutes"], 300)
            conflict = self.check_orders(base, null, other)
            self.assertEqual(conflict["grade"], "UNKNOWN")
            self.assertIsNone(conflict["used_pct"])
            older = dict(other, observed_ts=NOW - 1, used_pct=90)
            result = self.check_orders(base, older)
            self.assertEqual(result["used_pct"], 90)
            self.assertEqual(result["windows"]["other"]["window_minutes"], 300)
        self.assertEqual(self.check_orders(base, dict(other, reset_ts=NOW + 2 * HOUR))["grade"],
                         "UNKNOWN")
        tied_undated = dict(other, reset_ts=None)
        self.assertEqual(self.check_orders(base, tied_undated)["grade"], "AMBER")

    def test_all_windows_and_reason_have_stable_order(self):
        rows = [reading(30, reset_ts=NOW + 7 * DAY), reading(60, "5h"),
                reading(40, "monthly"), reading(35)]
        result = self.check_orders(*rows)
        self.assertEqual(result["grade"], "AMBER")
        self.assertEqual(result["windows"]["weekly"]["used_pct"], 35)

    def test_expiry_of_undated_readings(self):
        for name, minutes, age in [("5h", None, 5 * HOUR), ("weekly", None, 7 * DAY),
                                   ("monthly", None, 31 * DAY), ("other", None, 31 * DAY),
                                   ("session", None, 5 * HOUR), ("extra-2h", None, 2 * HOUR),
                                   ("other", 15, 900)]:
            with self.subTest(window=name, minutes=minutes):
                row = reading(5, name, observed_ts=NOW - age, window_minutes=minutes)
                self.assertEqual(self.grade(row)["grade"], "GREEN")
                self.assertEqual(self.grade(dict(row, observed_ts=NOW - age - 1))["grade"],
                                 "UNKNOWN")
        passed = reading(95, "5h", observed_ts=NOW - DAY, reset_ts=NOW - 20 * HOUR)
        stale = reading(5, "5h", observed_ts=NOW - 19 * HOUR, window_minutes=300)
        self.assertTrue(self.check_orders(passed, stale)["windows"]["5h"]["pending"])

    def test_session_length_defaults_to_five_hours_only_when_missing(self):
        for minutes, length in [(90, 90 * 60), (1440, DAY), (None, 5 * HOUR)]:
            with self.subTest(minutes=minutes):
                row = reading(5, "session", window_minutes=minutes)
                dated = dict(row, reset_ts=NOW + length + 300)
                result = self.grade(dated)
                self.assertEqual(result["grade"], "GREEN")
                if minutes is not None:
                    self.assertEqual(result["windows"]["session"]["window_minutes"], minutes)
                late = dict(row, reset_ts=NOW + length + 301)
                self.assertEqual(self.grade(late)["grade"], "UNKNOWN")
                current = dict(row, observed_ts=NOW - length)
                stale = dict(row, observed_ts=NOW - length - 1)
                self.assertEqual(self.grade(current)["grade"], "GREEN")
                self.assertEqual(self.grade(stale)["grade"], "UNKNOWN")

    def test_explicit_length_must_agree_with_window_name(self):
        for name, minutes in [("5h", 10080), ("weekly", 15), ("group-weekly", 300),
                              ("group-2h", "120.5")]:
            row = reading(95, name, reset_ts=NOW + HOUR, window_minutes=minutes)
            with self.subTest(name=name):
                self.assertEqual(self.grade(row)["grade"], "UNKNOWN")
                self.assertIsNone(self.grade(row)["used_pct"])
        old = reading(5, "5h", observed_ts=NOW - 300 * DAY, window_minutes=527040)
        self.assertEqual(self.grade(old)["grade"], "UNKNOWN")
        valid = reading(95, "5h", reset_ts=NOW + HOUR)
        invalid = dict(valid, used_pct=12, window_minutes=10080)
        self.assertEqual(self.check_orders(valid, invalid), self.grade(valid))

    def test_reset_limit_is_relative_to_observation(self):
        for row in [
            reading(5, "5h", observed_ts=NOW - 10 * HOUR, reset_ts=NOW + HOUR),
            reading(5, "5h", reset_ts=NOW + 30 * DAY),
            reading(5, observed_ts=NOW - 20 * DAY, reset_ts=NOW + HOUR),
        ]:
            with self.subTest(row=row):
                self.assertEqual(self.grade(row)["grade"], "UNKNOWN")
                self.assertIsNone(self.grade(row)["used_pct"])
        for name, minutes, length in [("group-session", None, 5 * HOUR),
                                      ("other", "15.5", 930), ("weekly", None, 7 * DAY),
                                      ("other", 10080, 7 * DAY)]:
            reset = NOW - 90 + length + 300
            row = reading(5, name, observed_ts=NOW - 90, reset_ts=reset, window_minutes=minutes)
            with self.subTest(name=name, minutes=minutes):
                self.assertEqual(self.grade(row)["grade"], "GREEN")
                self.assertEqual(self.grade(dict(row, reset_ts=reset + 0.5))["grade"], "UNKNOWN")
        for name, minutes in [("monthly", 43200), ("other", 10081), ("169h", None)]:
            row = reading(5, name, reset_ts=NOW + 31 * DAY, window_minutes=minutes)
            self.assertEqual(self.grade(row)["grade"], "GREEN")

    def test_ignore_missing_pool_and_unusable_or_future_observations(self):
        missing_pool = reading(5)
        del missing_pool["pool"]
        missing_time = reading(5)
        del missing_time["observed_ts"]
        for row in [missing_pool, missing_time, reading(5, pool="ink")]:
            self.assertEqual(self.grade(row), self.grade())
        for observed in (False, None, "bad", -100, 0, NOW + 1, float("inf"), 10**500):
            self.assertEqual(self.grade(reading(5, observed_ts=observed)), self.grade())
        future = reading(5, observed_ts=NOW + HOUR, reset_ts=NOW + 7 * DAY)
        self.assertEqual(self.check_orders(future, reading(95, reset_ts=NOW + DAY))["grade"],
                         "RED")
        passed = reading(95, observed_ts=NOW - 60, reset_ts=NOW)
        self.assertTrue(self.check_orders(passed, future)["windows"]["weekly"]["pending"])

    def test_invalid_reset_never_supplies_usage(self):
        for reset in (False, True, "", [], {}, 0, 0.0, "0", 10**500):
            invalid = reading(10, "5h", reset_ts=reset)
            self.assertEqual(self.grade(invalid)["grade"], "UNKNOWN")
            prior = reading(90, "5h", observed_ts=NOW - 10)
            self.assertEqual(self.check_orders(prior, invalid)["grade"], "RED")

    def test_invalid_and_extreme_durations_and_distant_reset(self):
        self.settings["quiet_hours"] = [0, 8]
        for minutes in (True, 0, -1, "bad", 527041, 1e9, 1.2e9, 1e12, 10**500, float("inf")):
            row = reading(20, "custom", reset_ts=NOW + DAY, window_minutes=minutes)
            self.assertEqual(self.grade(row)["grade"], "UNKNOWN")
        row = reading(20, "custom", reset_ts=253402214400, window_minutes=527040)
        self.assertEqual(self.grade(row)["grade"], "GREEN")
        short = reading(5, "other", reset_ts=253402214400, window_minutes=15)
        self.assertEqual(self.grade(short)["grade"], "UNKNOWN")

    def test_no_pace_or_expiry_when_no_active_seconds(self):
        self.settings["quiet_hours"] = [0, 24]
        for used, expected in [(80, "AMBER"), (85, "AMBER"), (98, "RED")]:
            result = self.grade(reading(used, reset_ts=NOW + 7 * DAY))
            self.assertEqual(result["grade"], expected)
            self.assertFalse(result["expiring"])
            self.assertIsNone(result["pace_state"])

    def test_tied_explicit_duration_can_enable_expiry_without_lowering_usage(self):
        timed = reading(12, "other", reset_ts=NOW + HOUR, window_minutes=10080)
        for peak in (80, 95):
            untimed = reading(peak, "other", reset_ts=NOW + HOUR)
            result = self.check_orders(timed, untimed)
            self.assertTrue(result["expiring"])
            self.assertEqual(result["grade"], "GREEN")
            self.assertEqual(result["used_pct"], peak)

    def test_signed_zero_is_order_independent(self):
        result = self.check_orders(reading(0), reading(-0.0))
        self.assertEqual(result["reason"], "weekly 0%")

    def test_tied_duration_cannot_cross_reset_boundaries(self):
        base = reading(95, "other", reset_ts=NOW + 2 * HOUR)
        earlier = reading(10, "other", reset_ts=NOW + HOUR, window_minutes=10080)
        result = self.check_orders(base, earlier)
        self.assertIsNone(result["windows"]["other"]["window_minutes"])
        self.assertFalse(result["expiring"])
        self.assertEqual(result["grade"], "RED")
        conflicting = dict(base, window_minutes=300)
        self.assertEqual(self.check_orders(base, earlier, conflicting)["grade"], "UNKNOWN")

    def test_hour_suffix_bounds_and_long_names(self):
        for name, hours in [("0h", 744), ("8784h", 8784), ("8785h", 744),
                            ("9" * 10000 + "h", 744), ("0" * 10000 + "5h", 5)]:
            with self.subTest(suffix=name[-8:]):
                cutoff = NOW - hours * HOUR
                self.assertEqual(self.grade(reading(5, name, observed_ts=cutoff))["grade"], "GREEN")
                older = reading(5, name, observed_ts=cutoff - 1)
                self.assertEqual(self.grade(older)["grade"], "UNKNOWN")

    def test_decimal_strings_match_numbers_in_all_reading_fields(self):
        row = reading(42.5, "other", observed_ts=NOW - 0.25, reset_ts=NOW + HOUR + 0.5,
                      window_minutes=300.5)
        for field in ("used_pct", "observed_ts", "reset_ts", "window_minutes"):
            with self.subTest(field=field):
                text = str(row[field]).zfill(16)  # 15 digits and one decimal point.
                self.assertEqual(self.grade({**row, field: text}), self.grade(row))
                self.assertEqual(self.grade({**row, field: "0" + text}),
                                 self.grade({**row, field: False}))
                for zero in ("0", "00.00"):
                    self.assertEqual(self.grade({**row, field: zero}), self.grade({**row, field: 0}))

    def test_long_decimal_strings_cannot_round_down_to_a_limit(self):
        weekly = reading("98.000000000000001", reset_ts=NOW + HOUR)
        long_window = reading(5, "other", window_minutes="527040.00000000001")
        for row in (weekly, long_window):
            result = self.grade(row)
            self.assertEqual(result["grade"], "UNKNOWN")
            self.assertIsNone(result["used_pct"])
            self.assertFalse(result["expiring"])
        valid = dict(weekly, used_pct="98.0000000000000")
        self.assertTrue(self.grade(valid)["expiring"])
        self.assertEqual(self.grade(reading("123456789012345"))["used_pct"], 123456789012345)
        self.assertIsNone(self.grade(reading("1234567890123456"))["used_pct"])

    def test_invalid_number_forms_in_all_reading_fields(self):
        row = reading(5, reset_ts=NOW + DAY, window_minutes=10080)
        invalid = (b"42", True, "42_5", "nan", "inf", " 42", "42 ", "42\n", "+42",
                   "-0", "4e2", "4E2", "", ".5", "5.", "4.2.5", "４２", "9" * 10000)
        for field in ("used_pct", "observed_ts", "reset_ts", "window_minutes"):
            expected = self.grade({**row, field: False})
            for value in invalid:
                with self.subTest(field=field, value=str(value)[:12]):
                    self.assertEqual(self.grade({**row, field: value}), expected)

    def test_string_observation_time_does_not_hide_new_exhausted_reading(self):
        older = reading(5, observed_ts=NOW - 120)
        newer = reading(100, observed_ts=str(NOW))
        result = self.check_orders(older, newer)
        self.assertEqual(result["grade"], "RED")
        self.assertEqual(result["used_pct"], 100)
        self.assertEqual(result["windows"]["weekly"]["observed_ts"], NOW)
