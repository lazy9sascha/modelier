"""Orca usage behavior with fictional output. No test starts a command."""

import itertools
import json
import subprocess
import traceback
import unittest
from copy import deepcopy
from unittest import mock

from modelier import usage_orca
from modelier.grade import grade_pool
from modelier.policy import parse_policy
from modelier.route import select_route
from modelier.usage_orca import parse_usage, read_usage


NOW = 1893456000
MS = 1000
FIELDS = {"pool", "window", "used_pct", "window_minutes", "reset_ts", "observed_ts"}
WRONG_TYPES = (True, False, 7, 1.5, "text", [], [1], {}, {"a": 1})


def window(used=20, minutes=10080, reset=(NOW + 86400) * MS, **fields):
    return {"usedPercent": used, "windowMinutes": minutes, "resetsAt": reset, **fields}


def provider(name="bistro", **fields):
    return {"provider": name, "status": "ok", "updatedAt": (NOW - 60) * MS,
            "session": None, "weekly": None, "monthly": None, **fields}


def output(*providers):
    return {"result": {"rateLimits": {f"p{i}": p for i, p in enumerate(providers)}}}


def problem(pool, reason):
    return {"pool": pool, "reason": reason}


def settings(*pools):
    return {
        "timezone": "UTC", "quiet_hours": None,
        "thresholds": {"amber": 60, "red": 85, "pace_floor": 0.75},
        "expiring": {"active_hours": 16, "max_pct": 98},
        "pools": {p: {"unmetered": False, "never_expiring": False, "expiring_max_pct": 98}
                  for p in pools},
    }


class ParseTests(unittest.TestCase):
    def names(self, *providers):
        return [(r["pool"], r["window"]) for r in parse_usage(output(*providers))["readings"]]

    def one(self, **fields):
        result = parse_usage(output(provider(**fields)))
        self.assertEqual(len(result["readings"]), 1)
        return result["readings"][0], result["problems"]

    def test_plan_is_optional_and_separate_from_readings(self):
        entry = provider(weekly=window())
        expected = parse_usage(output(entry))
        for plan in ("a", "bistro Plus+_2-x", "A" * 24):
            with self.subTest(plan=plan):
                result = parse_usage(output(dict(entry, planType=plan)))
                self.assertEqual(result, dict(expected, plans={"bistro": plan}))
        for plan in (None, True, 1, 1.5, [], {}, "", " ", " a", "a ", "a\n", "a\tb",
                     "é", "a.b", "a/b", "a@b", "x" * 25):
            with self.subTest(plan=plan):
                self.assertEqual(parse_usage(output(dict(entry, planType=plan, plan="other"))), expected)

    def test_provider_plans_apply_to_buckets_and_conflicts_survive_retry(self):
        tea = provider(planType="club", buckets=[window(id="tea-weekly")])
        self.assertEqual(parse_usage(output(tea))["plans"], {"bistro": "club", "bistro_tea": "club"})
        other = provider(planType="basic", weekly=window())
        self.assertIsNone(parse_usage(output(tea, other))["plans"]["bistro_tea"])
        run = mock.Mock(side_effect=[json.dumps(output(other)), json.dumps(output(tea))])
        result = read_usage(["bistro_tea"], run=run, clock=lambda: NOW, wait=lambda _: None)
        self.assertEqual(result["plans"], {"bistro_tea": None})
        self.assertEqual(result["problems"], [])

    def test_null_session_leaves_weekly_grade(self):
        result = parse_usage(output(provider(session=None, weekly=window(20))))
        self.assertEqual([r["window"] for r in result["readings"]], ["weekly"])
        grade = grade_pool("bistro", result["readings"], settings("bistro"), NOW)
        self.assertEqual(grade["grade"], "GREEN")

    def test_sixteen_digit_string_is_invalid(self):
        row, problems = self.one(weekly=window("1234567890123456"))
        self.assertIsNone(row["used_pct"])
        self.assertEqual(problems, [problem("bistro", "bad_value")])

    def test_bucket_id_at_length_limit(self):
        group = "a" * 61
        row, problems = self.one(buckets=[window(id=group + "-5h", minutes=300)])
        self.assertEqual((row["pool"], row["window"]), ("bistro_" + group, "5h"))
        self.assertEqual(problems, [])

    def test_bad_bucket_blocks_other_entries_and_colliding_provider(self):
        tea = window(id="tea-5h", minutes=300)
        bad = [problem("bistro", "bad_value"), problem("bistro_tea", "bad_value")]
        result = parse_usage(output(provider(buckets=[tea]), provider(status="error", buckets=[7])))
        self.assertEqual(result["readings"], [])
        self.assertCountEqual(result["problems"], bad + [problem("bistro", "unavailable")])
        result = parse_usage(output(provider(buckets=[tea, 7]), provider("bistro_tea", weekly=window())))
        self.assertEqual(result["readings"], [])
        self.assertCountEqual(result["problems"], bad)

    def test_normalized_reading_and_no_mutation(self):
        data = output(provider("corner-shop", weekly=window(42.5)))
        original = deepcopy(data)
        self.assertEqual(parse_usage(data), {"problems": [], "withheld": [], "readings": [{
            "pool": "corner_shop", "window": "weekly", "used_pct": 42.5,
            "window_minutes": 10080, "reset_ts": NOW + 86400, "observed_ts": NOW - 60,
        }]})
        self.assertEqual(data, original)

    def test_invalid_top_level(self):
        bad = [None, *WRONG_TYPES, {"rateLimits": {}}]
        bad += [{"result": value} for value in (None, *WRONG_TYPES)]
        bad += [{"result": {"rateLimits": value}} for value in (None, True, 7, "text", [], [1])]
        for data in bad:
            with self.subTest(data=data):
                with self.assertRaises(ValueError) as caught:
                    parse_usage(data)
                self.assertEqual(str(caught.exception), "Orca output has no rateLimits object")
                self.assertIsNone(caught.exception.__cause__)
                self.assertIsNone(caught.exception.__context__)
        self.assertEqual(parse_usage(output()), {"withheld": [], "readings": [], "problems": []})

    def test_invalid_top_level_hides_the_context_of_the_caller(self):
        with self.assertRaises(ValueError) as caught:
            try:
                raise KeyError("private")
            except KeyError:
                parse_usage(None)
        error = caught.exception
        self.assertTrue(error.__suppress_context__)
        self.assertNotIn("KeyError", "".join(
            traceback.format_exception(type(error), error, error.__traceback__)))

    def test_values_that_are_not_providers(self):
        names = (None, True, 7, [], {}, "", "a b", "chef@example.test", "caf\u00e9",
                 "bistro\n", "x" * 65)
        entries = [provider(name, weekly=window()) for name in names]
        entries += [None, *WRONG_TYPES, [provider(weekly=window())]]
        self.assertEqual(parse_usage(output(*entries)), {"withheld": [], "readings": [],
                                                         "problems": []})
        self.assertEqual(self.names(provider("x" * 64, weekly=window())), [("x" * 64, "weekly")])

    def test_three_windows_and_no_other(self):
        entry = provider(session=window(minutes=300), weekly=window(), monthly=window(minutes=43200),
                         yearly=window())
        self.assertEqual(self.names(entry),
                         [("bistro", "5h"), ("bistro", "weekly"), ("bistro", "monthly")])

    def test_ok_without_a_window_is_missing(self):
        missing = problem("bistro", "missing")
        for fields in ({}, {"buckets": None}, {"buckets": []}, {"updatedAt": None}):
            with self.subTest(fields=fields):
                withheld = ["bistro"] if fields.get("buckets") is not None else []
                self.assertEqual(parse_usage(output(provider(**fields))),
                                 {"withheld": withheld, "readings": [], "problems": [missing]})
        self.assertEqual(parse_usage(output(provider(buckets=7)))["problems"],
                         [problem("bistro", "bad_value"), missing])

    def test_session_names(self):
        cases = [(300, "5h"), ("300", "5h"), (60, "1h"), (1380, "23h"), (1440, "session"),
                 (90, "session"), (30, "session"), (None, "session"), (0, "session")]
        for minutes, name in cases:
            with self.subTest(minutes=minutes):
                self.assertEqual(self.one(session=window(minutes=minutes))[0]["window"], name)
        self.assertEqual(self.one(weekly=window(minutes=300))[0]["window"], "weekly")

    def test_buckets_replace_windows_only_with_items(self):
        for buckets in (None, []):
            self.assertEqual(self.names(provider(weekly=window(), buckets=buckets)),
                             [("bistro", "weekly")])
        entry = provider("corner-shop", weekly=window(99),
                         buckets=[window(id="tea-weekly"), window(id="iced-tea-session", minutes=300),
                                  window(id="tea-5h", minutes=300)])
        self.assertEqual(self.names(entry), [("corner_shop_tea", "weekly"),
                                             ("corner_shop_iced_tea", "5h"),
                                             ("corner_shop_tea", "5h")])

    def test_bucket_without_a_usable_id_uses_its_name(self):
        for bucket_id in (None, 7, [], "", "tea", "-weekly", "tea-", "te a-weekly", "x" * 64 + "-5h"):
            with self.subTest(bucket_id=bucket_id):
                entry = provider(buckets=[window(id=bucket_id, name="Premium Tea_1-a")])
                self.assertEqual(self.names(entry), [("bistro", "premium tea_1-a")])
        self.assertEqual(self.names(provider(buckets=[window(name="Session", minutes=300)])),
                         [("bistro", "5h")])

    def test_bad_bucket_withholds_all_pools_of_its_provider(self):
        bad = [None, *WRONG_TYPES]
        bad += [window(name=name) for name in
                (None, 7, [], "", "  ", "chef@example.test", "th\u00e9", "tea\n", "x" * 65)]
        for bucket in bad:
            for buckets in ([window(id="tea-5h"), bucket, window(id="ale-weekly")],
                            [bucket, window(id="ale-weekly"), window(id="tea-5h")]):
                with self.subTest(buckets=buckets):
                    result = parse_usage(output(provider(buckets=buckets),
                                                provider("cellar", weekly=window())))
                    self.assertEqual([r["pool"] for r in result["readings"]], ["cellar"])
                    self.assertCountEqual(result["problems"], [
                        problem(p, "bad_value") for p in ("bistro", "bistro_tea", "bistro_ale")])

    def test_mixed_buckets_withhold_all_pools_of_their_provider(self):
        grouped = [window(id="tea-5h", minutes=300), window(id="ale-weekly")]
        for bucket_id in (None, 7, "", "tea", "-weekly", "tea-", "tea.weekly"):
            named = window(id=bucket_id, name="Weekly")
            for buckets in ([named, *grouped], [*grouped, named], [grouped[0], named, grouped[1]]):
                with self.subTest(buckets=buckets):
                    result = parse_usage(output(provider(buckets=buckets),
                                                provider("cellar", weekly=window())))
                    self.assertEqual([r["pool"] for r in result["readings"]], ["cellar"])
                    self.assertCountEqual(result["problems"], [
                        problem(p, "bad_value") for p in ("bistro", "bistro_tea", "bistro_ale")])

    def test_buckets_of_all_values_of_a_provider_count_together(self):
        good = provider("corner-shop", buckets=[window(5, id="tea-5h", minutes=300)])
        other = provider("cellar", buckets=[window(id="ale-weekly")])
        for name in ("corner-shop", "corner_shop"):
            for bucket in (7, window(99, name="Weekly")):
                bad = provider(name, buckets=[bucket])
                for order in itertools.permutations([good, bad, other]):
                    with self.subTest(order=order):
                        result = parse_usage(output(*order))
                        self.assertEqual([r["pool"] for r in result["readings"]], ["cellar_ale"])
                        self.assertEqual(result["problems"], [
                            problem("corner_shop", "bad_value"),
                            problem("corner_shop_tea", "bad_value")])

    def test_good_buckets_in_two_values_stay_valid(self):
        values = [provider(buckets=[window(id="tea-5h", minutes=300)]),
                  provider(buckets=[window(id="tea-weekly"), window(id="ale-weekly")])]
        for order in (values, values[::-1]):
            self.assertCountEqual(self.names(*order), [
                ("bistro_tea", "5h"), ("bistro_tea", "weekly"), ("bistro_ale", "weekly")])
            self.assertEqual(parse_usage(output(*order))["problems"], [])

    def test_order_of_the_values_does_not_change_the_result(self):
        values = [provider(status="error", buckets=[window(id="ale-weekly")]),
                  provider(status="error", buckets=[7]), provider(status="fetching"), provider(),
                  provider(weekly=window(None)), provider(buckets=[window(id="tea-5h")]),
                  provider(buckets=[window(name="Weekly")]), provider(buckets=7),
                  provider("bistro-tea", weekly=window()), provider("bistro-tea", status="error")]
        for group in itertools.combinations(values, 3):
            results = set()
            for order in itertools.permutations(group):
                result = parse_usage(output(*order))
                results.add((repr(sorted(map(repr, result["readings"]))), repr(result["problems"])))
            with self.subTest(group=group):
                self.assertEqual(len(results), 1)

    def test_buckets_with_only_names_stay_valid(self):
        entry = provider(buckets=[window(name="Chat"), window(30, id="tea", name="Completions")])
        result = parse_usage(output(entry))
        self.assertEqual([(r["pool"], r["window"], r["used_pct"]) for r in result["readings"]],
                         [("bistro", "chat", 20), ("bistro", "completions", 30)])
        self.assertEqual(result["problems"], [])

    def test_buckets_of_a_wrong_type(self):
        for buckets in (True, False, 0, 7, "", "text", {}, {"a": 1}):
            with self.subTest(buckets=buckets):
                reading, problems = self.one(weekly=window(), buckets=buckets)
                self.assertEqual(reading["used_pct"], 20)
                self.assertEqual(problems, [problem("bistro", "bad_value")])

    def test_window_of_a_wrong_type(self):
        for name in ("session", "weekly", "monthly"):
            for value in WRONG_TYPES:
                with self.subTest(name=name, value=value):
                    reading, problems = self.one(**{name: value})
                    self.assertEqual(reading, {
                        "pool": "bistro", "window": name, "used_pct": None, "window_minutes": None,
                        "reset_ts": None, "observed_ts": NOW - 60})
                    self.assertEqual(problems, [problem("bistro", "bad_value")])

    def test_bad_numbers(self):
        common = [True, False, "", "text", "-1", "1e3", " 5", "\u0665", b"5", [], {}, -1,
                  float("nan"), float("inf"), 10 ** 400]
        cases = {
            ("usedPercent", "used_pct"): common + [None],
            ("windowMinutes", "window_minutes"): common + [0, "0", 527040.5],
            ("resetsAt", "reset_ts"): common + [0, "0", 253402214400001],
        }
        for (source, field), values in cases.items():
            for value in values:
                with self.subTest(source=source, value=value):
                    reading, problems = self.one(weekly={**window(), source: value})
                    self.assertIsNone(reading["used_pct"])
                    self.assertIsNone(reading[field])
                    self.assertEqual(problems, [problem("bistro", "bad_value")])
        for value in common + [None, 0, "0", 5e-324]:
            with self.subTest(updated=value):
                reading, problems = self.one(weekly=window(), updatedAt=value)
                self.assertIsNone(reading["used_pct"])
                self.assertIsNone(reading["observed_ts"])
                self.assertEqual(reading["reset_ts"], NOW + 86400)
                self.assertEqual(problems, [problem("bistro", "bad_value")])

    def test_valid_numbers(self):
        for value, expected in [(0, 0), (120, 120), ("42.5", 42.5)]:
            reading, problems = self.one(weekly=window(value))
            self.assertEqual((reading["used_pct"], problems), (expected, []))
        reading, problems = self.one(weekly=window(minutes="527040", reset="253402214400000"),
                                     updatedAt=str(NOW * MS + 500))
        self.assertEqual(problems, [])
        self.assertEqual((reading["window_minutes"], reading["reset_ts"], reading["observed_ts"]),
                         (527040, 253402214400, NOW + 0.5))
        for entry in ({"usedPercent": 5}, window(5, None, None)):
            reading, problems = self.one(weekly=entry)
            self.assertEqual((reading["used_pct"], problems), (5, []))
            self.assertIsNone(reading["window_minutes"])
            self.assertIsNone(reading["reset_ts"])

    def test_missing_percentage_and_time(self):
        entry = provider(weekly={"windowMinutes": 10080})
        self.assertEqual(parse_usage(output(entry))["problems"], [problem("bistro", "bad_value")])
        entry = provider(weekly=window())
        del entry["updatedAt"]
        self.assertEqual(parse_usage(output(entry))["problems"], [problem("bistro", "bad_value")])

    def test_one_problem_for_two_bad_windows(self):
        entry = provider(session=window(None), weekly=window(None))
        result = parse_usage(output(entry))
        self.assertEqual(len(result["readings"]), 2)
        self.assertEqual(result["problems"], [problem("bistro", "bad_value")])

    def test_status(self):
        for status in (None, *WRONG_TYPES, "error", "unavailable", "OK"):
            with self.subTest(status=status):
                entry = provider(status=status, weekly=window(), buckets=[7])
                self.assertEqual(parse_usage(output(entry)), {
                    "withheld": ["bistro"], "readings": [],
                    "problems": [problem("bistro", "unavailable")]})
        self.assertEqual(parse_usage(output(provider(status="fetching", weekly=window()))),
                         {"withheld": ["bistro"], "readings": [],
                          "problems": [problem("bistro", "missing")]})

    def test_unavailable_pool_has_no_readings_in_any_order(self):
        entries = [provider("corner-shop", weekly=window()), provider("corner_shop", status="error")]
        for order in (entries, entries[::-1]):
            self.assertEqual(parse_usage(output(*order)), {
                "withheld": ["corner_shop"], "readings": [],
                "problems": [problem("corner_shop", "unavailable")]})


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.count = 0

    def mark(self):
        self.count += 1
        return f"marker{self.count}@example.test"

    def private_output(self):
        mark = self.mark

        def private_window(**fields):
            return window(resetDescription=mark(), secret=mark(), **fields)

        def private_provider(name, **fields):
            return provider(name, **{
                "planType": mark(), "error": mark(), "extraUsage": {"unit": mark()},
                "usageMetadata": {"account": {"id": mark(), "email": mark()}}, mark(): mark(),
                **fields})

        def bad_window():
            return {"usedPercent": mark(), "windowMinutes": mark(), "resetsAt": mark(),
                    "resetDescription": mark()}

        data = output(
            private_provider("bistro", planType="club", session=private_window(),
                             weekly=bad_window(), monthly=mark()),
            private_provider("cellar", weekly=private_window(), updatedAt=mark(), buckets=mark()),
            private_provider("market", buckets=[
                private_window(id="tea-weekly", name=mark(), group=mark(), windowName=mark())]),
            private_provider("grocer", buckets=[
                private_window(id=mark(), name="Chat", group=mark())]),
            private_provider("garden", buckets=[private_window(id=mark(), name=mark()), mark()]),
            private_provider("bakery", status=mark(), weekly=private_window()),
            private_provider(mark(), weekly=private_window()),
        )
        data["result"]["rateLimits"].update({mark(): mark(), "accounts": [{"email": mark()}]})
        data["result"].update(accounts=[{"id": mark(), "email": mark()}], owner=mark())
        data.update(id=mark(), _meta={"runtimeId": mark()})
        return data

    def assert_clean(self, value):
        self.assertGreater(self.count, 0)
        self.assertNotIn("marker", value)
        self.assertNotIn("example.test", value)

    def test_no_marker_in_the_result(self):
        data = self.private_output()
        pools = ["bistro", "cellar", "market_tea", "grocer", "garden", "bakery", "grill"]
        parsed = parse_usage(data)
        read = read_usage(pools, run=lambda _: json.dumps(data), clock=lambda: NOW,
                          wait=lambda _: None)
        self.assertGreater(len(parsed["readings"]), 5)
        for result in (parsed, read):
            self.assert_clean(repr(result))
            self.assertEqual(result["plans"], {"bistro": "club"})
            for reading in result["readings"]:
                self.assertEqual(set(reading), FIELDS)
            for item in result["problems"]:
                self.assertEqual(set(item), {"pool", "reason"})

    def test_no_marker_in_an_exception(self):
        for data in (self.mark(), [self.mark()], {self.mark(): self.mark()},
                     {"result": self.mark()}, {"result": {"rateLimits": self.mark()}}):
            with self.assertRaises(ValueError) as caught:
                parse_usage(data)
            error = caught.exception
            self.assertIsNone(error.__cause__)
            self.assertIsNone(error.__context__)
            self.assert_clean(repr(error) + "".join(
                traceback.format_exception(type(error), error, error.__traceback__)))

    def test_no_marker_after_a_failed_command(self):
        def fail(_):
            raise subprocess.CalledProcessError(1, ["orca"], self.mark(), self.mark())

        for run in (fail, lambda _: self.mark(), lambda _: '{"result": "' + self.mark()):
            result = read_usage(["bistro"], run=run, clock=lambda: NOW, wait=lambda _: None)
            self.assertEqual(result, {"withheld": [], "readings": [],
                                      "problems": [problem("bistro", "command_failed")]})


class ReadTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.waits = []

    def read(self, pools, *outputs, now=NOW, **options):
        """Each output is returned by one run. An exception is raised."""
        self.calls.clear()
        self.waits.clear()

        def run(arguments):
            self.calls.append(arguments)
            item = outputs[len(self.calls) - 1]
            if isinstance(item, Exception):
                raise item
            return json.dumps(item) if isinstance(item, dict) else item

        return read_usage(pools, run=run, clock=lambda: now, wait=self.waits.append, **options)

    def assert_runs(self, count):
        self.assertEqual(len(self.calls), count)
        self.assertEqual(self.waits, [5] * (count - 1))

    def test_invalid_pools_exception_has_no_cause(self):
        try:
            raise KeyError("example")
        except KeyError:
            with self.assertRaises(ValueError) as caught:
                read_usage("bistro")
        self.assertIsNone(caught.exception.__cause__)

    def test_decoder_integer_error_is_contained(self):
        data = '{"unused":' + "9" * 5000 + ',"result":{"rateLimits":{}}}'
        # Some Python builds have no integer digit limit.
        try:
            json.loads(data)
        except ValueError:
            result = self.read(["bistro"], data, data)
        else:
            with mock.patch.object(usage_orca.json, "loads", side_effect=ValueError("digit limit")):
                result = self.read(["bistro"], data, data)
        self.assert_runs(2)
        self.assertEqual(result, {"withheld": [], "readings": [],
                                  "problems": [problem("bistro", "command_failed")]})

    def test_good_output_needs_one_run_and_keeps_requested_pools(self):
        data = output(provider(weekly=window()), provider("cellar", weekly=window(None)),
                      provider("market", status="error"))
        result = self.read(["bistro"], data)
        self.assertEqual([r["pool"] for r in result["readings"]], ["bistro"])
        self.assertEqual(result["problems"], [])
        self.assert_runs(1)

    def test_pools_argument(self):
        data = output(provider(weekly=window()))
        for pools in (("bistro",), {"bistro"}, ["bistro", "bistro"]):
            self.assertEqual(len(self.read(pools, data)["readings"]), 1)
        self.assertEqual(self.read([], data), {"withheld": [], "readings": [], "problems": []})
        for pools in ("bistro", "", b"bistro", b"", bytearray(), None, 7, {}, {"bistro": 1},
                      frozenset(["bistro"]), iter(["bistro"]), ["bistro", None], [["bistro"]]):
            with self.subTest(pools=pools):
                with self.assertRaises(ValueError):
                    self.read(pools, data)
                self.assertEqual(self.calls, [])

    def test_unavailable_does_not_cause_a_second_run(self):
        data = output(provider("corner-shop", status="error"))
        result = self.read(["corner_shop", "corner_shop_tea"], data)
        self.assertEqual(result["problems"], [problem("corner_shop", "unavailable"),
                                              problem("corner_shop_tea", "unavailable")])
        self.assert_runs(1)

    def test_max_age_argument(self):
        data = output(provider(weekly=window()))
        for max_age in (True, False, -1, -0.5, float("nan"), float("inf"), float("-inf"),
                        "1800", "", b"1", [], {}):
            with self.subTest(max_age=max_age):
                with self.assertRaises(ValueError):
                    self.read(["bistro"], data, max_age=max_age)
                self.assertEqual(self.calls, [])
        for max_age in (None, 60, 60.5, 10 ** 400):
            self.assertEqual(self.read(["bistro"], data, max_age=max_age)["problems"], [])
        self.assertEqual(self.read(["bistro"], data, now=NOW - 60, max_age=0)["problems"], [])

    def test_unavailable_prefix_does_not_hide_a_provider_without_a_window(self):
        data = output(provider(status="error"), provider("bistro-go"))
        self.assertEqual(self.read(["bistro_go"], data, data)["problems"],
                         [problem("bistro_go", "missing")])
        self.assert_runs(2)

    def test_unavailable_prefix_needs_the_separator(self):
        data = output(provider(status="error"))
        self.assertEqual(self.read(["bistrot"], data, data)["problems"],
                         [problem("bistrot", "missing")])

    def test_unavailable_prefix_does_not_hide_a_pool_with_readings(self):
        data = output(provider(status="error"), provider("bistro_tea", weekly=window()))
        result = self.read(["bistro_tea"], data)
        self.assertEqual((len(result["readings"]), result["problems"]), (1, []))

    def test_missing(self):
        cases = [output(), output(provider()), output(provider(status="fetching"))]
        for data in cases:
            with self.subTest(data=data):
                self.assertEqual(self.read(["bistro"], data, data),
                                 {"withheld": [], "readings": [],
                                  "problems": [problem("bistro", "missing")]})
                self.assert_runs(2)
        data = output(provider(status="fetching"))
        self.assertEqual(self.read(["bistro_tea"], data, data)["problems"],
                         [problem("bistro_tea", "missing")])

    def test_age_limit(self):
        def aged(seconds):
            return output(provider(weekly=window(95), updatedAt=(NOW - seconds) * MS))

        self.assertEqual(self.read(["bistro"], aged(1800))["problems"], [])
        result = self.read(["bistro"], aged(1801), aged(1801))
        self.assertEqual(result["problems"], [problem("bistro", "too_old")])
        self.assertEqual(result["readings"][0]["used_pct"], 95)
        self.assert_runs(2)
        self.assertEqual(self.read(["bistro"], aged(11), aged(11), max_age=10)["problems"],
                         [problem("bistro", "too_old")])
        self.assertEqual(self.read(["bistro"], aged(10 ** 6), max_age=None)["problems"], [])

    def test_age_is_compared_in_milliseconds(self):
        data = output(provider(weekly=window(), updatedAt=NOW * MS - 2))
        self.assertEqual(self.read(["bistro"], data, max_age=0.002)["problems"], [])
        self.assert_runs(1)
        self.assertEqual(self.read(["bistro"], data, data, max_age=0.001)["problems"],
                         [problem("bistro", "too_old")])

    def test_time_later_than_the_clock(self):
        data = output(provider(session=window(), weekly=window(), updatedAt=(NOW + 1) * MS))
        result = self.read(["bistro"], data, data)
        self.assertEqual(result["problems"], [problem("bistro", "bad_value")])
        self.assertEqual([r["used_pct"] for r in result["readings"]], [20, 20])
        self.assertEqual(self.read(["bistro"], data, now=NOW + 1)["problems"], [])

    def test_a_pool_can_have_two_problems(self):
        data = output(provider(session=window(None), weekly=window(), updatedAt=MS))
        self.assertEqual(self.read(["bistro"], data, data)["problems"],
                         [problem("bistro", "bad_value"), problem("bistro", "too_old")])

    def test_blind_main_and_extra_require_a_provider_without_data(self):
        empty = output()
        data = output(provider(buckets=[window(100, id="coffee-weekly")]))
        cases = [
            (data, empty, True),
            (empty, data, True),
            (data, data, True),
            (output(provider(status="error", weekly=window(100))), empty, True),
            (empty, output(provider(status="fetching", monthly=window(100))), True),
            (empty, output({"weekly": window(100)}), True),
            (output(provider("bad name", buckets=[])), empty, True),
            (output(provider("bist", weekly=window(100))), empty, False),
            (output(provider(status="error")), empty, False),
            (empty, output(provider(status="fetching")), False),
            (empty, empty, False),
        ]
        for buckets in ("bad", 7, [], [{"usedPercent": 100}]):
            malformed = output(provider(buckets=buckets))
            cases.append((malformed, malformed, True))

        for pool in ("bistro", "bistro_tea"):
            for extra in (False, True):
                policy = parse_policy({
                    "schema": 1,
                    "settings": {"pools": {pool: {"blind": True}, "local": {"unmetered": True}}},
                    "routes": {"brew": {"agent": "brew-cli", "model": "leaf", "vendor": "garden",
                                        "pool": "local" if extra else pool,
                                        "extra_pools": [pool] if extra else []}},
                    "cells": {"fast": {"*": [{"route": "brew", "rank": 1}]}},
                })
                for first, second, blocked in cases:
                    with self.subTest(pool=pool, extra=extra, first=first, second=second):
                        usage = self.read([pool], first, second)
                        self.assertEqual(usage["withheld"], [pool] if blocked else [])
                        result = select_route(policy, "fast", "coding", usage["readings"], NOW,
                                              withheld=usage["withheld"])
                        if blocked:
                            self.assertIsNone(result["primary"])
                            reason = f"limited_by_{pool}" if extra else "pool_UNKNOWN"
                            self.assertEqual(result["rejected"][0]["reason"], reason)
                        else:
                            self.assertTrue(result["primary"]["blind"])

    def test_withheld_excludes_final_readings_and_unrelated_names(self):
        pools = ["bistro", "bistro_tea", "bistro_tea_hot", "bistrot"]
        data = output(provider(buckets=[window(100, id="tea-weekly")]))
        result = self.read(pools, data, data)
        self.assertEqual(result["withheld"], ["bistro", "bistro_tea_hot"])
        result = self.read(pools, output({"buckets": "bad"}), data)
        self.assertEqual(result["withheld"], ["bistro", "bistro_tea_hot", "bistrot"])
        self.assertEqual([r["pool"] for r in result["readings"]], ["bistro_tea"])

    def test_withheld_across_attempts_and_requested_pools(self):
        first = output(provider(buckets="bad"), provider("tea", status="error", weekly=window()),
                       provider("other", buckets="bad"))
        second = output(provider("cellar", status="fetching", buckets=[window(id="red-weekly")]))
        self.assertEqual(parse_usage(second)["withheld"], ["cellar", "cellar_red"])
        pools = ["tea", "bistro", "cellar_red", "absent"]
        result = self.read(pools, first, second)
        self.assertEqual(result["withheld"], ["bistro", "cellar_red", "tea"])
        self.assert_runs(2)
        restored = output(provider(weekly=window(100)))
        self.assertEqual(self.read(["bistro"], first, restored)["withheld"], [])
        self.assertEqual(self.read(["bistro"], first, OSError())["withheld"], ["bistro"])

    def test_second_output_adds_its_readings(self):
        bad, good = output(provider(weekly=window(None))), output(provider(weekly=window(30)))
        result = self.read(["bistro"], bad, good)
        self.assertEqual(([r["used_pct"] for r in result["readings"]], result["problems"]),
                         ([None, 30], []))
        self.assert_runs(2)
        result = self.read(["bistro"], bad, output())
        self.assertEqual(([r["used_pct"] for r in result["readings"]], result["problems"]),
                         ([None], [problem("bistro", "bad_value")]))

    def test_absent_required_window_then_present(self):
        first = output(provider(weekly=window(20)))
        second = output(provider(session=window(30, 300), weekly=window(21)))
        result = self.read(["bistro"], first, second, required_windows={"bistro": ["5h", "weekly"]})
        self.assertEqual([(r["window"], r["used_pct"]) for r in result["readings"]],
                         [("weekly", 20), ("5h", 30), ("weekly", 21)])
        self.assertEqual(result["problems"], [])
        self.assert_runs(2)

    def test_required_window_absent_two_times(self):
        data = output(provider(weekly=window(20)))
        result = self.read(["bistro"], data, data, required_windows={"bistro": ["5h", "weekly"]})
        self.assertEqual(result["problems"], [problem("bistro", "missing")])
        self.assertEqual([r["window"] for r in result["readings"]], ["weekly"])
        self.assertEqual(result["withheld"], [])
        self.assert_runs(2)
        pools = settings("bistro")
        pools["pools"]["bistro"]["required_windows"] = ["5h", "weekly"]
        self.assertEqual(grade_pool("bistro", result["readings"], pools, NOW)["grade"], "UNKNOWN")

    def test_required_window_without_a_percentage(self):
        data = output(provider(session=window(None, 300), weekly=window(20)))
        result = self.read(["bistro"], data, data, required_windows={"bistro": ("5h",)})
        self.assertEqual(result["problems"], [problem("bistro", "bad_value"),
                                              problem("bistro", "missing")])
        self.assert_runs(2)

    def test_required_windows_present_need_no_delay(self):
        data = output(provider(session=window(10, 300), weekly=window(20)))
        required = {"bistro": {"5h", "weekly"}, "cellar": ["monthly"]}  # cellar is not requested
        self.assertEqual(self.read(["bistro"], data, required_windows=required)["problems"], [])
        self.assert_runs(1)

    def test_policy_without_required_windows(self):
        data = output(provider(weekly=window(20)))
        for required in (None, {}, {"bistro": []}):
            with self.subTest(required=required):
                result = self.read(["bistro"], data, required_windows=required)
                self.assertEqual(result["problems"], [])
                self.assert_runs(1)

    def test_required_window_does_not_change_an_unavailable_pool(self):
        data = output(provider(status="error", weekly=window()))
        result = self.read(["bistro"], data, required_windows={"bistro": ["5h"]})
        self.assertEqual(result["problems"], [problem("bistro", "unavailable")])
        self.assert_runs(1)

    def test_required_windows_argument(self):
        for required in ([], "5h", 7, {"bistro": "5h"}, {"bistro": None}, {"bistro": [5]}):
            with self.subTest(required=required):
                with self.assertRaises(ValueError):
                    self.read(["bistro"], output(), required_windows=required)
                self.assertEqual(self.calls, [])

    def select(self, first, second, pool="leaf", required=("5h", "weekly"), veto=False):
        """Read two outputs and select a route. The pool can be the veto of the route."""
        pools = {pool: {"required_windows": list(required)}, "other": {}}
        if veto:
            pools["trees"] = {"unmetered": True, "vetoed_by": pool}
        policy = parse_policy({
            "schema": 1, "settings": {"pools": pools},
            "routes": {"pear": {"agent": "orchard", "model": "pear", "vendor": "farm",
                                "pool": "trees" if veto else pool}},
            "cells": {"fast": {"*": [{"route": "pear", "rank": 1}]}},
        })
        # The pool "other" is absent, so there is always a second run.
        usage = self.read([pool, "other"], first, second, required_windows={pool: list(required)})
        self.assert_runs(2)
        result = select_route(policy, "fast", "coding", usage["readings"], NOW,
                              withheld=usage["withheld"], max_age=1800)
        verdict = "available" if result["primary"] else result["rejected"][0]["reason"]
        return verdict, [p["reason"] for p in usage["problems"] if p["pool"] == pool], usage

    def leaf(self, five=None, weekly=None, age=10, **fields):
        session = None if five is None else window(five, 300, (NOW + 3600) * MS)
        week = None if weekly is None else window(weekly)
        return output(provider("leaf", session=session, weekly=week,
                               updatedAt=(NOW - age) * MS, **fields))

    def test_retry_keeps_a_red_veto(self):
        verdict, problems, _ = self.select(self.leaf(five=96), self.leaf(weekly=12), veto=True)
        self.assertEqual((verdict, problems), ("vetoed_by_leaf", []))

    def test_retry_keeps_a_red_pool_when_only_weekly_is_required(self):
        verdict, problems, _ = self.select(self.leaf(five=96), self.leaf(weekly=10),
                                           required=("weekly",))
        self.assertEqual((verdict, problems), ("pool_RED", []))

    def test_partial_second_output_above_the_limit(self):
        verdict, _, _ = self.select(self.leaf(five=10, weekly=20), self.leaf(five=96))
        self.assertEqual(verdict, "pool_RED")

    def test_each_output_has_one_required_window(self):
        verdict, problems, _ = self.select(self.leaf(five=10), self.leaf(weekly=20))
        self.assertEqual((verdict, problems), ("available", []))

    def test_window_goes_down_after_a_reset(self):
        first = output(provider("leaf", session=window(96, 300, (NOW - 3) * MS),
                                updatedAt=(NOW - 10) * MS))
        verdict, problems, _ = self.select(first, self.leaf(five=12, weekly=20, age=1))
        self.assertEqual((verdict, problems), ("available", []))

    def test_unavailable_second_output_after_a_complete_one(self):
        verdict, problems, usage = self.select(self.leaf(five=10, weekly=20),
                                               output(provider("leaf", status="error")))
        self.assertEqual((verdict, problems, usage["withheld"]), ("available", [], []))

    def test_second_reading_older_than_the_maximum_age(self):
        verdict, problems, _ = self.select(self.leaf(five=10), self.leaf(five=12, weekly=20,
                                                                        age=1850))
        self.assertEqual((verdict, problems), ("pool_UNKNOWN", ["too_old"]))
        verdict, problems, _ = self.select(self.leaf(five=10, weekly=20),
                                           self.leaf(five=12, weekly=22, age=1850))
        self.assertEqual((verdict, problems), ("available", []))

    def test_lower_older_reading_does_not_remove_a_limit(self):
        first = self.leaf(five=96, weekly=20)
        for age, veto, expected in [(1850, True, "vetoed_by_leaf"), (600, False, "pool_RED")]:
            with self.subTest(age=age):
                second = self.leaf(five=12, weekly=20, age=age)
                self.assertEqual(self.select(first, second, veto=veto)[0], expected)

    def test_lower_newer_reading_in_the_conflict_window(self):
        verdict, _, _ = self.select(self.leaf(five=96, weekly=20),
                                    self.leaf(five=12, weekly=20, age=7))
        self.assertEqual(verdict, "pool_RED")

    def test_equal_readings_occur_one_time(self):
        data = self.leaf(weekly=20)
        _, problems, usage = self.select(data, data)
        self.assertEqual((len(usage["readings"]), problems), (1, ["missing"]))

    def test_unknown_bucket_in_the_second_output_blocks_the_provider(self):
        first = output(provider("leaf", buckets=[window(10, id="tea-weekly"),
                                                 window(20, id="ale-weekly")]))
        second = output(provider("leaf", buckets=[window(30, id="ale-weekly"), window(100)]))
        usage = self.read(["leaf_ale", "leaf_tea"], first, second,
                          required_windows={"leaf_tea": ["5h"]})
        self.assertEqual(usage["readings"], [])
        self.assertEqual(usage["problems"], [problem("leaf_ale", "bad_value"),
                                             problem("leaf_tea", "bad_value")])
        self.assertEqual(usage["withheld"], ["leaf_ale", "leaf_tea"])

    def test_second_output_without_the_unknown_bucket(self):
        first = output(provider("leaf", buckets=[window(10, id="ale-weekly"), window(100)]))
        second = output(provider("leaf", buckets=[window(30, id="ale-weekly")]))
        usage = self.read(["leaf_ale"], first, second)
        self.assertEqual(([r["used_pct"] for r in usage["readings"]], usage["problems"]),
                         ([30], []))

    def test_invalid_second_output_keeps_the_first(self):
        old = output(provider(weekly=window(95), updatedAt=MS))
        for second in ("not JSON", {"result": 7}, OSError()):
            result = self.read(["bistro"], old, second)
            self.assertEqual(result["readings"][0]["used_pct"], 95)
            self.assertEqual(result["problems"], [problem("bistro", "too_old")])
            self.assert_runs(2)

    def test_first_output_is_checked_with_the_clock_after_the_last_run(self):
        now = [NOW]

        def run(_):
            self.calls.append(now[0])
            return json.dumps(first) if len(self.calls) == 1 else "not JSON"

        def wait(seconds):
            now[0] += seconds

        for updated, expected in [(NOW - 1799, ["too_old"]), (NOW + 3, [])]:
            with self.subTest(updated=updated):
                now[0] = NOW
                self.calls.clear()
                first = output(provider(weekly=window(5), updatedAt=updated * MS))
                result = read_usage(["bistro", "cellar"], run=run, clock=lambda: now[0], wait=wait)
                self.assertEqual(self.calls, [NOW, NOW + 5])
                self.assertEqual([r["used_pct"] for r in result["readings"]], [5])
                self.assertEqual(result["problems"], [
                    *(problem("bistro", reason) for reason in expected),
                    problem("cellar", "missing")])

    def test_failed_command(self):
        good = output(provider(weekly=window()))
        failures = [OSError(), subprocess.TimeoutExpired(["orca"], 20),
                    subprocess.CalledProcessError(1, ["orca"]), "", "not JSON", "[]", "null", "7",
                    "[" * 200000, b"\xff\xfe\xff", None, {"ok": False}]
        for failure in failures:
            with self.subTest(failure=str(failure)[:20]):
                self.assertEqual(self.read(["cellar", "bistro"], failure, failure), {
                    "withheld": [], "readings": [],
                    "problems": [problem("bistro", "command_failed"),
                                 problem("cellar", "command_failed")]})
                self.assert_runs(2)
                self.assertEqual(self.read(["bistro"], failure, good)["problems"], [])

    def test_wrong_type_in_each_position(self):
        """Replace each value of a full output with each wrong type."""
        full = output(provider(session=window(), weekly=window(), monthly=window()),
                      provider("cellar", buckets=[window(id="tea-weekly", name="Tea"),
                                                  window(id="ale-5h", name="Ale")]),
                      provider("market", buckets=[window(name="Chat"), window(name="Mail")]))

        def paths(value, path=()):
            yield path
            children = (value.items() if isinstance(value, dict)
                        else enumerate(value) if isinstance(value, list) else ())
            for key, child in children:
                yield from paths(child, path + (key,))

        count = 0
        for path in paths(full):
            for wrong in (None, *WRONG_TYPES):
                holder = {"root": deepcopy(full)}
                target, key = holder, "root"
                for step in path:
                    target, key = target[key], step
                target[key] = wrong
                text = json.dumps(holder["root"])
                pools = ["bistro", "cellar_ale", "cellar_tea", "market"]
                with self.subTest(path=path, wrong=wrong):
                    result = self.read(pools, text, text)
                    self.assertEqual(set(result), {"readings", "problems", "withheld"})
                    for reading in result["readings"]:
                        self.assertEqual(set(reading), FIELDS)
                    for pool in pools:
                        grade_pool(pool, result["readings"], settings(*pools), NOW)
                count += 1
        self.assertGreater(count, 300)

    def test_command_name(self):
        data = output(provider(weekly=window()))
        cases = [("linux", {}, "orca-ide"), ("darwin", {}, "orca"), ("win32", {}, "orca"),
                 ("linux", {"ORCA_CLI_COMMAND": ""}, "orca-ide"),
                 ("linux", {"ORCA_CLI_COMMAND": "/example app/orca"}, "/example app/orca")]
        for platform, environment, command in cases:
            with self.subTest(platform=platform, environment=environment):
                with mock.patch.object(usage_orca.sys, "platform", platform), \
                        mock.patch.dict(usage_orca.os.environ, environment, clear=True):
                    self.read(["bistro"], data)
                self.assertEqual(self.calls, [[command, "account", "list", "--json"]])

    def test_a_false_runner_replaces_the_default(self):
        class Runner:
            calls = 0

            def __bool__(self):
                return False

            def __call__(self, _):
                self.calls += 1
                return json.dumps(output(provider(weekly=window())))

        runner = Runner()
        with mock.patch.object(usage_orca.subprocess, "run", side_effect=OSError) as default:
            result = read_usage(["bistro"], run=runner, clock=lambda: NOW, wait=self.waits.append)
        self.assertEqual((len(result["readings"]), result["problems"]), (1, []))
        self.assertEqual(runner.calls, 1)
        default.assert_not_called()

    def test_default_run_has_no_shell_and_a_time_limit(self):
        done = subprocess.CompletedProcess([], 0, json.dumps(output(provider(weekly=window()))).encode())
        with mock.patch.object(usage_orca.subprocess, "run", return_value=done) as run:
            result = read_usage(["bistro"], clock=lambda: NOW, wait=self.waits.append)
        self.assertEqual((len(result["readings"]), result["problems"]), (1, []))
        run.assert_called_once()
        arguments, options = run.call_args
        self.assertEqual(arguments[0][1:], ["account", "list", "--json"])
        self.assertEqual(options, {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE,
                                   "stderr": subprocess.DEVNULL, "timeout": 20, "check": True})


class GradeTests(unittest.TestCase):
    def grade(self, pool, *providers):
        readings = parse_usage(output(*providers))["readings"]
        return grade_pool(pool, readings, settings(pool), NOW)

    def test_grades_of_parsed_readings(self):
        cases = [(window(20), "GREEN"), (window(100, reset=(NOW + 6 * 86400) * MS), "RED"),
                 (window(None), "UNKNOWN"), (7, "UNKNOWN")]
        for weekly, expected in cases:
            with self.subTest(expected=expected, weekly=weekly):
                entry = provider(session=window(10, 300, (NOW + 3600) * MS), weekly=weekly)
                result = self.grade("bistro", entry)
                self.assertEqual(result["grade"], expected)
                self.assertEqual(list(result["windows"]), ["5h", "weekly"])

    def test_bad_bucket_cannot_leave_a_green_pool(self):
        good = window(5, 300, (NOW + 3600) * MS, id="tea-5h")
        self.assertEqual(self.grade("bistro_tea", provider(buckets=[good]))["grade"], "GREEN")
        for name in ("T\u00e9", "Weekly"):
            with self.subTest(name=name):
                entry = provider(buckets=[good, window(100, id="tea.weekly", name=name)])
                self.assertEqual(self.grade("bistro_tea", entry)["grade"], "UNKNOWN")

    def test_bad_time_is_unknown(self):
        self.assertEqual(self.grade("bistro", provider(weekly=window(), updatedAt=None))["grade"],
                         "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
