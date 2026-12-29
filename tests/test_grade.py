"""Quota behavior at fixed times, using synthetic readings."""

import unittest
from copy import deepcopy
from datetime import datetime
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
        unknown = {"pool": "paint", "window": "5h"}
        for used, expected in [(20, "UNKNOWN"), (75, "UNKNOWN"), (95, "RED")]:
            result = self.grade(unknown, reading(used))
            self.assertEqual(result["grade"], expected)
            self.assertEqual(result["usage_grade"], expected)
            self.assertEqual(result["used_pct"], used)
        result = self.grade(unknown, reading(95, reset_ts=NOW + HOUR))
        self.assertEqual(result["grade"], "UNKNOWN")
        self.assertEqual(result["usage_grade"], "UNKNOWN")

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

    def test_monthly_pace_needs_length(self):
        row = reading(40, "monthly", reset_ts=NOW + 30 * DAY)
        self.assertEqual(self.grade(row)["grade"], "GREEN")
        result = self.grade(dict(row, window_minutes=43200))
        self.assertEqual(result["grade"], "AMBER")
        self.assertIsNone(result["pace_state"])
        self.assertFalse(result["expiring"])
        self.assertIn("pace", result["reason"])

    def test_expiring_boundaries_and_pool_limits(self):
        for used, expected in [(60, "GREEN"), (85, "GREEN"), (85.1, "AMBER"),
                               (98, "AMBER"), (98.1, "RED")]:
            with self.subTest(used=used):
                result = self.grade(reading(used, reset_ts=NOW + HOUR))
                self.assertTrue(result["expiring"])
                self.assertEqual(result["grade"], expected)
                self.assertEqual(result["penalty"], 0)
        self.pool["expiring_max_pct"] = 90
        self.assertEqual(self.grade(reading(90, reset_ts=NOW + HOUR))["grade"], "AMBER")
        self.assertEqual(self.grade(reading(91, reset_ts=NOW + HOUR))["grade"], "RED")
        self.pool["never_expiring"] = True
        result = self.grade(reading(85, reset_ts=NOW + HOUR))
        self.assertFalse(result["expiring"])
        self.assertEqual(result["grade"], "AMBER")

    def test_expiring_requires_strictly_lower_usage_than_elapsed(self):
        self.settings["expiring"]["active_hours"] = 42
        self.assertFalse(self.grade(reading(75, reset_ts=NOW + 42 * HOUR))["expiring"])
        self.assertTrue(self.grade(reading(74, reset_ts=NOW + 42 * HOUR))["expiring"])
        self.assertFalse(self.grade(reading(74, reset_ts=NOW + 42 * HOUR + 1))["expiring"])

    def test_expiring_does_not_relax_short_window(self):
        result = self.grade(reading(98, reset_ts=NOW + HOUR), reading(92, "5h"))
        self.assertEqual(result["grade"], "RED")
        self.assertEqual(result["usage_grade"], "RED")
        self.assertEqual(result["penalty"], 23)

    def test_quiet_hours_across_midnight_and_null(self):
        self.settings["timezone"] = "Asia/Seoul"
        row = reading(65, reset_ts=NOW + DAY)
        self.assertFalse(self.grade(row)["expiring"])
        for quiet in ([0, 8], [22, 6]):
            self.settings["quiet_hours"] = quiet
            self.assertTrue(self.grade(row)["expiring"])
            self.assertFalse(self.grade(dict(row, reset_ts=NOW + DAY + 1))["expiring"])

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
        self.assertTrue(self.grade(row, now=now)["expiring"])
        self.assertFalse(self.grade(dict(row, used_pct=85.9), now=now)["expiring"])

    def test_overnight_quiet_hours_exclude_both_sides_of_midnight(self):
        self.settings["quiet_hours"] = [22, 6]
        self.settings["expiring"]["active_hours"] = 1
        row = reading(65, reset_ts=NOW + 6 * HOUR)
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
        self.assertEqual(result["grade"], "AMBER")
        self.assertIsNone(result["pace_state"])
        self.assertEqual(self.grade(dict(row, used_pct=93))["grade"], "RED")

    def test_short_weekly_reading_in_quiet_hours_does_not_get_early_discount(self):
        self.settings["quiet_hours"] = [0, 8]
        row = reading(15, reset_ts=NOW + 7 * DAY + HOUR, window_minutes=15)
        result = self.grade(row)
        self.assertEqual(result["pace_state"], "UNDER")
        self.assertEqual(result["penalty"], 9.75)
