import copy
import json
import math
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from modelier import policy as policy_module
from modelier.policy import DOMAINS, GRADES, TIERS, PolicyError, load_policy, parse_policy


EXAMPLE = pathlib.Path(__file__).resolve().parent.parent / "examples" / "policy.json"


def small() -> dict:
    """The smallest policy with two pools and two routes."""
    return {
        "schema": 1,
        "settings": {"pools": {"bistro": {}, "cellar": {}}},
        "routes": {
            "cook": {"agent": "bistro-cli", "model": "petit", "vendor": "bistro", "pool": "bistro"},
            "wine": {"agent": "cellar-cli", "model": "reserve", "vendor": "cellar", "pool": "cellar"},
        },
        "cells": {"fast": {"*": [{"route": "cook", "rank": 10}, {"route": "wine", "rank": 20}]}},
        "adjust": [{"route": "cook", "add": 5}],
        "order": [{"route": "cook", "after": [], "before": "*", "when_grade": ["GREEN"]}],
    }


def changed(path: tuple, value) -> dict:
    """The small policy with one value set. The path has keys and indexes."""
    data = small()
    target = data
    for key in path[:-1]:
        target = target.setdefault(key, {}) if isinstance(target, dict) else target[key]
    target[path[-1]] = value
    return data


HOURS = {"timezone": "UTC", "days": [0], "ranges": [[1, 4]]}


def load_text(content) -> dict:
    """The result of load_policy for a file with this text or these bytes."""
    if isinstance(content, str):
        content = content.encode("utf-8")
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "policy.json")
        with open(path, "wb") as file:
            file.write(content)
        return load_policy(path)


def load_object(data) -> dict:
    return load_text(json.dumps(data))


class PolicyCase(unittest.TestCase):
    def assert_error(self, data, message, entries=(parse_policy, load_object)):
        """Both entry points give the same error."""
        for entry in entries:
            with self.subTest(entry=entry.__name__):
                with self.assertRaises(PolicyError) as caught:
                    entry(data)
                self.assertEqual(str(caught.exception), message)

    def assert_errors(self, *cases):
        for path, value, message in cases:
            with self.subTest(path=path, value=value):
                self.assert_error(changed(path, value), message)


class DefaultsTest(PolicyCase):
    def test_negative_pool_age_message(self):
        self.assert_error(changed(("settings", "pools", "bistro", "max_age"), -1),
                          "settings.pools.bistro.max_age: must be 0 or more")

    def test_pool_reading_limits(self):
        path = ("settings", "pools", "bistro")
        for age in (None, 0, 1.5):
            data = changed(path, {"max_age": age, "required_windows": ["5h", "tea weekly"]})
            pool = parse_policy(data)["settings"]["pools"]["bistro"]
            self.assertEqual(pool["max_age"], age)
            self.assertEqual(pool["required_windows"], ["5h", "tea weekly"])
        for field, values in [("max_age", [True, "30", float("inf"), float("nan")]),
                              ("required_windows", [None, "5h", [1], [" "], ["a", "a"],
                                                    ["a" * 65], ["bad!"]])]:
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaisesRegex(PolicyError, field):
                    parse_policy(changed(path + (field,), value))

    def test_window_limits(self):
        path = ("settings", "pools", "bistro", "limits")
        limits = {"tea weekly": 1e-6, "monthly": 12.5, "24h": 10**15}
        pool = parse_policy(changed(path, limits))["settings"]["pools"]["bistro"]
        self.assertEqual(pool["limits"], limits)
        for bad in (None, [], {"bad!": 2}, {" ": 1}, {"a" * 65: 1}, {1: 1}):
            with self.subTest(bad=bad), self.assertRaisesRegex(PolicyError, "limits"):
                parse_policy(changed(path, bad))
        for bad in (0, -1, True, "30", None, float("inf"), float("nan"), 10 ** 400,
                    math.nextafter(1e-6, 0), math.nextafter(1e15, math.inf)):
            with self.subTest(bad=bad), self.assertRaisesRegex(PolicyError, "limits.monthly"):
                parse_policy(changed(path, {"monthly": bad}))
        with self.assertRaisesRegex(PolicyError, "limits.monthly"):
            load_text(json.dumps(changed(path, {"monthly": 10 ** 400})))

    def test_all_defaults(self):
        penalty = {"each": 5, "max": 40, "expiring_each": 2, "expiring_max": 16}
        pool = {"blind": False, "unmetered": False, "never_expiring": False, "expiring_max_pct": 98,
                "max_age": None, "required_windows": [], "limits": {},
                "vetoed_by": None, "overflow": False, "session_penalty": penalty}
        slot = {"effort": None, "rank_when_expiring": None, "emergency": False}
        every = {"tiers": list(TIERS), "domains": list(DOMAINS)}
        self.assertEqual(parse_policy(small()), {
            "settings": {
                "timezone": "UTC", "quiet_hours": None,
                "thresholds": {"amber": 60, "red": 85, "pace_floor": 0.75},
                "expiring": {"active_hours": 16, "max_pct": 98},
                "pools": {"bistro": pool, "cellar": pool},
            },
            "routes": {name: dict(route, extra_pools=[]) for name, route in small()["routes"].items()},
            "cells": {"fast": {"*": [{"route": "cook", "rank": 10, **slot},
                                     {"route": "wine", "rank": 20, **slot}]}},
            "adjust": [{"route": "cook", "add": 5, "until": None, "hours": None, **every}],
            "prefer": [],
            "order": [{"route": "cook", "after": [], "before": "*", "when_grade": ["GREEN"], **every}],
            "leaders": [],
        })

    def test_optional_sections(self):
        policy = parse_policy({"schema": 1, "routes": {}, "cells": {}})
        self.assertEqual(policy["settings"]["pools"], {})
        self.assertEqual((policy["adjust"], policy["order"]), ([], []))

    def test_pool_uses_the_general_expiring_maximum(self):
        data = changed(("settings", "expiring"), {"max_pct": 95})
        data["settings"]["pools"]["cellar"] = {"expiring_max_pct": 90}
        pools = parse_policy(data)["settings"]["pools"]
        self.assertEqual(pools["bistro"]["expiring_max_pct"], 95)
        self.assertEqual(pools["cellar"]["expiring_max_pct"], 90)

    def test_partial_objects_keep_the_other_defaults(self):
        data = changed(("settings", "thresholds"), {"red": 90})
        data["settings"]["pools"]["bistro"] = {"session_penalty": {"each": 0}}
        settings = parse_policy(data)["settings"]
        self.assertEqual(settings["thresholds"], {"amber": 60, "red": 90, "pace_floor": 0.75})
        self.assertEqual(settings["pools"]["bistro"]["session_penalty"],
                         {"each": 0, "max": 40, "expiring_each": 2, "expiring_max": 16})

    def test_input_does_not_change_and_is_not_shared(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        before = copy.deepcopy(data)
        policy = parse_policy(data)
        self.assertEqual(data, before)

        def spoil(value):
            for item in list(value.values() if isinstance(value, dict) else value):
                if isinstance(item, (dict, list)):
                    spoil(item)
            value.clear()

        spoil(policy)
        self.assertEqual(data, before)
        self.assertEqual(parse_policy(small()), parse_policy(small()))


class StructureTest(PolicyCase):
    def test_unknown_fields(self):
        self.assert_errors(
            (("extra",), 1, "extra: is an unknown field"),
            (("settings", "extra"), 1, "settings.extra: is an unknown field"),
            (("settings", "thresholds"), {"green": 1}, "settings.thresholds.green: is an unknown field"),
            (("settings", "expiring"), {"x": 1}, "settings.expiring.x: is an unknown field"),
            (("settings", "pools", "bistro", "x"), 1, "settings.pools.bistro.x: is an unknown field"),
            (("settings", "pools", "bistro", "session_penalty"), {"x": 1},
             "settings.pools.bistro.session_penalty.x: is an unknown field"),
            (("routes", "cook", "x"), 1, "routes.cook.x: is an unknown field"),
            (("cells", "fast", "*", 0, "x"), 1, "cells.fast.*[0].x: is an unknown field"),
            (("adjust", 0, "x"), 1, "adjust[0].x: is an unknown field"),
            (("adjust", 0, "hours"), dict(HOURS, x=1), "adjust[0].hours.x: is an unknown field"),
            (("order", 0, "x"), 1, "order[0].x: is an unknown field"),
        )

    def test_missing_fields(self):
        for path in (("schema",), ("routes",), ("cells",), ("routes", "cook", "pool"),
                     ("cells", "fast", "*", 1, "rank"), ("adjust", 0, "add"),
                     ("order", 0, "after"), ("order", 0, "before"), ("order", 0, "when_grade")):
            with self.subTest(path=path):
                data = small()
                target = data
                for key in path[:-1]:
                    target = target[key]
                del target[path[-1]]
                with self.assertRaisesRegex(PolicyError, path[-1] + ": is a required field$"):
                    parse_policy(data)

    def test_schema(self):
        for value in (0, 2, True, 1.0, "1", None):
            with self.subTest(value=value):
                self.assert_error(changed(("schema",), value), "schema: must be 1")

    def test_wrong_types(self):
        for value in (None, [], "text", 1):
            self.assert_error(value, "policy: must be an object")
        self.assert_errors(
            (("settings",), None, "settings: must be an object"),
            (("settings", "pools"), [], "settings.pools: must be an object"),
            (("settings", "pools", "bistro"), None, "settings.pools.bistro: must be an object"),
            (("settings", "pools", "bistro", "overflow"), 1,
             "settings.pools.bistro.overflow: must be true or false"),
            (("routes",), [], "routes: must be an object"),
            (("routes", "cook", "model"), 7, "routes.cook.model: must be a string that is not empty"),
            (("routes", "cook", "model"), " ", "routes.cook.model: must be a string that is not empty"),
            (("routes", "cook", "pool"), ["bistro"], "routes.cook.pool: must be a string that is not empty"),
            (("cells", "fast"), [], "cells.fast: must be an object"),
            (("cells", "fast", "*"), {}, "cells.fast.*: must be a list"),
            (("cells", "fast", "*"), [], "cells.fast.*: must not be empty"),
            (("cells", "fast", "*", 0), "cook", "cells.fast.*[0]: must be an object"),
            (("cells", "fast", "*", 0, "route"), {}, "cells.fast.*[0].route: must be a string that is not empty"),
            (("cells", "fast", "*", 0, "effort"), 3, "cells.fast.*[0].effort: must be a string that is not empty"),
            (("cells", "fast", "*", 0, "emergency"), "no", "cells.fast.*[0].emergency: must be true or false"),
            (("adjust",), {}, "adjust: must be a list"),
            (("order",), None, "order: must be a list"),
        )

    def test_names(self):
        self.assert_error(changed(("routes", ""), {}), 'routes[""]: the name must not be empty')
        self.assert_error(changed(("routes", "a.b"), 1), 'routes["a.b"]: must be an object')
        self.assert_error(changed(("routes", "a" * 5000 + "z"), 1),
                          f'routes["{"a" * 40}...{"a" * 19}z"]: must be an object')

    def test_names_that_are_not_text(self):
        # JSON has only text names, so this is possible only in Python.
        for key in (5, None, 10 ** 5000, ("a",)):
            for path, message in (((key,), "policy"), (("routes", key), "routes"),
                                  (("settings", key), "settings"), (("cells", key), "cells")):
                self.assert_error(changed(path, 1), message + ": each name must be a string",
                                  entries=(parse_policy,))


class NumberTest(PolicyCase):
    PATHS = {
        "settings.thresholds.amber": ("settings", "thresholds", "amber"),
        "settings.expiring.active_hours": ("settings", "expiring", "active_hours"),
        "settings.pools.bistro.expiring_max_pct": ("settings", "pools", "bistro", "expiring_max_pct"),
        "settings.pools.bistro.session_penalty.each":
            ("settings", "pools", "bistro", "session_penalty", "each"),
        "cells.fast.*[0].rank": ("cells", "fast", "*", 0, "rank"),
        "cells.fast.*[0].rank_when_expiring": ("cells", "fast", "*", 0, "rank_when_expiring"),
        "adjust[0].add": ("adjust", 0, "add"),
    }

    def test_not_a_finite_number(self):
        for name, path in self.PATHS.items():
            for value in (True, False, "5", [], float("nan"), float("inf"), float("-inf")):
                with self.subTest(name=name, value=value):
                    self.assert_error(changed(path, value), f"{name}: must be a finite number")

    def test_out_of_range(self):
        for name, path in self.PATHS.items():
            for value in (-1001, 1001, 10 ** 400):
                with self.subTest(name=name, value=value):
                    for entry in (parse_policy, load_object):
                        with self.assertRaises(PolicyError) as caught:
                            entry(changed(path, value))
                        self.assertRegex(str(caught.exception), r": must be from -?\d+ to \d+$")
                        self.assertTrue(str(caught.exception).startswith(name + ": "))

    def test_very_large_integers(self):
        for sign in ("", "-"):
            for name, path in self.PATHS.items():
                # New Python versions cannot write this integer as text, so build the JSON by hand.
                text = json.dumps(changed(path, "BIG")).replace('"BIG"', sign + "9" * 5000)
                with self.subTest(name=name, sign=sign):
                    with self.assertRaisesRegex(PolicyError, ": must be from ") as loaded:
                        load_text(text)
                    self.assertTrue(str(loaded.exception).startswith(name + ": "))
                    self.assert_error(changed(path, int(sign + "1") * 10 ** 5000),
                                      str(loaded.exception), entries=(parse_policy,))

    def test_limits_are_valid(self):
        for path, value in ((("settings", "thresholds"), {"amber": 0, "red": 100, "pace_floor": 1}),
                            (("cells", "fast", "*", 0, "rank"), 0), (("adjust", 0, "add"), -1000),
                            (("adjust", 0, "add"), 0.5)):
            with self.subTest(path=path):
                parse_policy(changed(path, value))

    def test_amber_is_lower_than_red(self):
        message = "settings.thresholds.amber: must be lower than settings.thresholds.red"
        self.assert_errors(
            (("settings", "thresholds"), {"amber": 85, "red": 85}, message),
            (("settings", "thresholds"), {"amber": 90}, message),
            (("settings", "thresholds"), {"red": 60}, message),
        )


class ReferenceTest(PolicyCase):
    def test_extra_pools(self):
        path = ("routes", "cook", "extra_pools")
        self.assertEqual(parse_policy(small()), parse_policy(changed(path, [])))
        self.assertEqual(parse_policy(changed(path, ["cellar"]))["routes"]["cook"]["extra_pools"],
                         ["cellar"])
        for value in (None, "cellar", {}, [[]], ["other"], ["bistro"], ["cellar", "cellar"]):
            with self.subTest(value=value), self.assertRaisesRegex(PolicyError, "routes.cook.extra_pools"):
                parse_policy(changed(path, value))

    def test_unknown_names(self):
        slot = [{"route": "cook", "rank": 1}]
        self.assert_errors(
            (("cells", "slow"), {}, "cells.slow: is an unknown tier"),
            (("cells", "*"), {}, "cells.*: is an unknown tier"),
            (("cells", "fast", "cooking"), slot, "cells.fast.cooking: is an unknown domain"),
            (("cells", "fast", "*", 1, "route"), "x", "cells.fast.*[1].route: is an unknown route"),
            (("routes", "cook", "pool"), "x", "routes.cook.pool: is an unknown pool"),
            (("adjust", 0, "route"), "x", "adjust[0].route: is an unknown route"),
            (("adjust", 0, "tiers"), ["fast", "x"], "adjust[0].tiers[1]: is an unknown tier"),
            (("adjust", 0, "domains"), ["*"], "adjust[0].domains[0]: is an unknown domain"),
            (("order", 0, "route"), "x", "order[0].route: is an unknown route"),
            (("order", 0, "after"), ["x"], "order[0].after[0]: is an unknown route"),
            (("order", 0, "before"), ["x"], "order[0].before[0]: is an unknown route"),
            (("order", 0, "when_grade"), ["BLUE"], "order[0].when_grade[0]: is an unknown grade"),
        )

    def test_duplicate_routes(self):
        self.assert_error(changed(("cells", "fast", "*", 1, "route"), "cook"),
                          "cells.fast.*[1].route: is a duplicate in this cell")
        data = small()
        data["routes"]["wine"].update(agent="bistro-cli", model="petit")
        self.assert_error(data, "routes.wine: has the same agent and model as routes.cook")
        data["routes"]["wine"]["agent"] = "cellar-cli"
        parse_policy(data)

    def test_duplicate_routes_with_long_names(self):
        for length in (1, 63, 64, 65, 5000):
            with self.subTest(length=length):
                data = small()
                names = ["a" * length + end for end in ("1", "2")]
                data["routes"] = {name: small()["routes"]["cook"] for name in names}
                data["cells"]["fast"]["*"] = [{"route": name, "rank": 1} for name in names]
                data["adjust"] = data["order"] = []
                for entry in (parse_policy, load_object):
                    with self.assertRaisesRegex(PolicyError, "has the same agent and model as routes"):
                        entry(data)
                data["routes"][names[1]]["model"] = "other"
                self.assertEqual(list(parse_policy(data)["routes"]), names)
                self.assertEqual(list(load_object(data)["routes"]), names)

    def test_vetoes(self):
        def pools(**vetoes):
            return changed(("settings", "pools"), {
                "bistro": {}, "cellar": {}, **{pool: {"vetoed_by": by} for pool, by in vetoes.items()}})

        parse_policy(pools(bistro="cellar"))
        parse_policy(pools(bistro="cellar", a="cellar", b="a"))
        path = "settings.pools.%s.vetoed_by: "
        self.assert_error(pools(bistro="x"), path % "bistro" + "is an unknown pool")
        self.assert_error(pools(bistro=1), path % "bistro" + "must be a string that is not empty")
        self.assert_error(pools(bistro="bistro"), path % "bistro" + "must name a different pool")
        self.assert_error(pools(bistro="cellar", cellar="bistro"),
                          path % "bistro" + "is part of a cycle of vetoes")
        # bistro points to the cycle but is not a part of it.
        self.assert_error(pools(bistro="a", a="b", b="c", c="a"), path % "a" + "is part of a cycle of vetoes")

    def test_lists(self):
        self.assert_errors(
            (("adjust", 0, "tiers"), [], "adjust[0].tiers: must not be empty"),
            (("adjust", 0, "tiers"), "fast", "adjust[0].tiers: must be a list"),
            (("adjust", 0, "domains"), ["coding", "coding"], "adjust[0].domains[1]: is a duplicate"),
            (("order", 0, "when_grade"), [], "order[0].when_grade: must not be empty"),
            (("order", 0, "after"), ["wine", "wine"], "order[0].after[1]: is a duplicate"),
        )

    def test_order_positions(self):
        self.assert_errors(
            (("order", 0, "before"), [], "order[0]: after and before must not both be empty"),
            (("order", 0, "after"), ["cook"], "order[0].after: must not contain the route of this item"),
            (("order", 0, "before"), ["cook"], "order[0].before: must not contain the route of this item"),
        )
        data = changed(("order", 0, "after"), ["wine"])
        parse_policy(data)
        data["order"][0]["before"] = ["wine"]
        self.assert_error(data, "order[0].before: must not contain a route that is in after")
        data["order"][0]["before"] = []
        parse_policy(data)

    def test_every_tier_domain_and_grade_is_known(self):
        data = small()
        data["cells"] = {tier: {domain: [{"route": "cook", "rank": 1}] for domain in DOMAINS + ("*",)}
                         for tier in TIERS}
        data["order"][0]["when_grade"] = list(GRADES)
        self.assertEqual(list(parse_policy(data)["cells"]), list(TIERS))


class TimeTest(PolicyCase):
    ZONES = (
        ("settings.timezone", lambda name: changed(("settings", "timezone"), name)),
        ("adjust[0].hours.timezone",
         lambda name: changed(("adjust", 0, "hours"), dict(HOURS, timezone=name))),
    )

    def test_time_zones(self):
        for path, policy in self.ZONES:
            for name in ("UTC", "Asia/Seoul", "Europe/Paris"):
                for entry in (parse_policy, load_object):
                    entry(policy(name))
            for name in ("Moon/Base", "America", "/etc/hosts", "../UTC", "a\0b", "\ud800", "A/" * 500 + "a",
                         "A" * 100000, "asia/seoul", "ASIA/SEOUL", "utc", "posixrules", " UTC", "UTC\n"):
                with self.subTest(path=path, name=name[:20]):
                    self.assert_error(policy(name), f"{path}: is an unknown time zone")
            for name in (None, "", 10 ** 400):
                self.assert_error(policy(name), f"{path}: must be a string that is not empty")

    def test_utc_without_time_zone_data(self):
        policy_module._zones.cache_clear()
        self.addCleanup(policy_module._zones.cache_clear)
        with mock.patch("zoneinfo.available_timezones", return_value=set()):
            parse_policy(small())
            self.assert_error(changed(("settings", "timezone"), "Asia/Seoul"),
                              "settings.timezone: is an unknown time zone")

    def test_quiet_hours(self):
        for value in ([0, 8], [22, 6], [8, 24], None):
            policy = parse_policy(changed(("settings", "quiet_hours"), value))
            self.assertEqual(policy["settings"]["quiet_hours"], value)
        path = "settings.quiet_hours"
        same = f"{path}: the start and the end must be different hours of the day"
        self.assert_errors(
            (("settings", "quiet_hours"), [8, 8], same),
            (("settings", "quiet_hours"), [0, 24], same),
            (("settings", "quiet_hours"), [24, 0], same),
            (("settings", "quiet_hours"), [0], f"{path}: must have a start hour and an end hour"),
            (("settings", "quiet_hours"), [0, 25], f"{path}[1]: must be from 0 to 24"),
            (("settings", "quiet_hours"), [False, 8], f"{path}[0]: must be an integer"),
            (("settings", "quiet_hours"), [0, 7.5], f"{path}[1]: must be an integer"),
            (("settings", "quiet_hours"), "0-8", f"{path}: must be a list"),
        )

    def test_hours(self):
        parse_policy(changed(("adjust", 0, "hours"), dict(HOURS, ranges=[[0, 24]])))
        path = "adjust[0].hours"
        self.assert_errors(
            (("adjust", 0, "hours"), {}, f"{path}.timezone: is a required field"),
            (("adjust", 0, "hours"), dict(HOURS, days=[]), f"{path}.days: must not be empty"),
            (("adjust", 0, "hours"), dict(HOURS, days=[7]), f"{path}.days[0]: must be from 0 to 6"),
            (("adjust", 0, "hours"), dict(HOURS, days=[True]), f"{path}.days[0]: must be an integer"),
            (("adjust", 0, "hours"), dict(HOURS, days=[1, 1]), f"{path}.days[1]: is a duplicate"),
            (("adjust", 0, "hours"), dict(HOURS, ranges=[[22, 2]]),
             f"{path}.ranges[0]: the start must be before the end"),
            (("adjust", 0, "hours"), dict(HOURS, ranges=[[1, 4], [6]]),
             f"{path}.ranges[1]: must have a start hour and an end hour"),
        )

    def test_until(self):
        for value, result in (("2030-01-01T00:00:00+09:00", None), ("2030-01-01T00:00:00-23:59", None),
                              ("2032-02-29T23:59:59+00:00", None),
                              ("2030-01-01T00:00:00Z", "2030-01-01T00:00:00+00:00"),
                              ("0001-01-01T00:00:00Z", "0001-01-01T00:00:00+00:00"),
                              ("9999-12-31T23:59:59+01:00", None)):
            for entry in (parse_policy, load_object):
                with self.subTest(value=value, entry=entry.__name__):
                    policy = entry(changed(("adjust", 0, "until"), value))
                    self.assertEqual(policy["adjust"][0]["until"], result or value)

    def test_until_form(self):
        form = ("adjust[0].until: must have the form YYYY-MM-DDTHH:MM:SS, "
                "then Z or an offset such as +09:00")
        self.assert_errors(*((("adjust", 0, "until"), value, form) for value in (
            "tomorrow", "2030-01-01", "2030-01-01T00:00:00", "2030-01-01T00:00Z",
            "2030-01-01T00:00:00+00:99", "2030-01-01T00:00:00+24:00", "2030-01-01T00:00:00+0900",
            "2030-01-01T00:00:00+09", "2030-01-01T00:00:00+09:00:00", "2030-01-01T00:00:00.1Z",
            "2030-01-01T00:00:00,5Z", "2030-01-01!12:00:00Z", "2030-01-01X00:00:00Z",
            "2030-01-01 00:00:00Z", "2030-01-01\n00:00:00Z", "2030-01-01-09:00Z",
            "2030-01-01+09:00+09:00", "2030-01-01t00:00:00Z", "2030-01-01T00:00:00z",
            "2030-01-01T00:00:00Z\n", "20300101T000000Z", "2030-W01-1T00:00:00Z",
            "\u0662030-01-01T00:00:00Z", "\ud800", "9" * 100000)))

    def test_until_value(self):
        message = "adjust[0].until: is not a time that can change to UTC"
        self.assert_errors(*((("adjust", 0, "until"), value, message) for value in (
            "2030-02-29T00:00:00Z", "2030-13-01T00:00:00Z", "0000-01-01T00:00:00Z",
            "2030-01-01T24:00:00Z", "2030-01-01T00:00:60Z",
            "9999-12-31T23:59:59-01:00", "0001-01-01T00:00:00+01:00")))
        self.assert_errors((("adjust", 0, "until"), 1893456000,
                            "adjust[0].until: must be a string that is not empty"))


class LoadTest(PolicyCase):
    def assert_load_error(self, content, pattern):
        with self.assertRaisesRegex(PolicyError, pattern) as caught:
            load_text(content)
        return str(caught.exception)

    def test_file_and_object_give_the_same_result(self):
        self.assertEqual(load_text(json.dumps(small())), parse_policy(small()))

    def test_duplicate_keys(self):
        text = json.dumps(small())
        for old, new, path in (
                ('"schema": 1', '"schema": 1, "schema": 1', "schema"),
                ('"bistro": {}', '"bistro": {}, "bistro": {}', "settings.pools.bistro"),
                ('"add": 5', '"add": 5, "add": 5', r"adjust\[0\].add"),
                ('"rank": 20', '"rank": 20, "rank": 20', r"cells.fast.\*\[1\].rank")):
            with self.subTest(path=path):
                self.assertIn(old, text)
                self.assert_load_error(text.replace(old, new), f"^{path}: is a duplicate key$")

    def test_not_finite_in_json(self):
        for number in ("NaN", "Infinity", "-Infinity", "1e999"):
            with self.subTest(number=number):
                self.assert_load_error(json.dumps(small()).replace('"add": 5', f'"add": {number}'),
                                       r"^adjust\[0\].add: must be a finite number$")

    def test_not_json(self):
        self.assert_load_error("", "^policy: is not valid JSON: .* at line 1 column 1$")
        self.assert_load_error('{"schema": 1,}', "^policy: is not valid JSON: ")
        self.assert_load_error(b'{"\xff": 1}', "^policy: is not valid UTF-8$")

    def test_many_levels(self):
        # The limit depends on the Python version. Without a limit, the field has the wrong type.
        deep = "[" * 100000 + "]" * 100000
        self.assert_load_error(deep, "^policy: ")
        self.assert_load_error(json.dumps(small()).replace('"add": 5', f'"add": {deep}'),
                               r"^(policy: has too many levels|adjust\[0\].add: must be a finite number)")

    def test_file_that_is_not_there(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(PolicyError, "^policy: cannot read the file: "):
                load_policy(os.path.join(folder, "missing.json"))

    def test_path_types(self):
        self.assertEqual(load_policy(str(EXAMPLE)), load_policy(EXAMPLE))

        class BadPath:
            def __fspath__(self):
                return 0

        for path in (None, [], {}, 0, 1, False, True, 1.5, os.fsencode(EXAMPLE), BadPath()):
            with self.subTest(path=path), mock.patch("builtins.open") as opened:
                with self.assertRaisesRegex(PolicyError, "^policy: the path must be a string or a path object$"):
                    load_policy(path)
                opened.assert_not_called()
        for path in ("a\0b", ""):
            with self.assertRaisesRegex(PolicyError, "^policy: cannot read the file: "):
                load_policy(path)

    def test_descriptor_stays_open(self):
        with open(EXAMPLE, "rb") as file:
            with self.assertRaises(PolicyError):
                load_policy(file.fileno())
            os.fstat(file.fileno())
            self.assertEqual(file.tell(), 0)

    def test_message_does_not_show_values(self):
        data = small()
        data["routes"]["cook"]["pool"] = "PRIVATE-VALUE"
        message = self.assert_load_error(json.dumps(data), "routes.cook.pool")
        self.assertNotIn("PRIVATE-VALUE", message)
        self.assertLess(len(self.assert_load_error(json.dumps({"k" * 9000: 1}), "unknown field")), 120)


class PreferTests(unittest.TestCase):
    def test_defaults_and_scope(self):
        self.assertEqual(parse_policy(small())["prefer"], [])
        item = {"groups": [["cook"], ["wine"]]}
        self.assertEqual(parse_policy(dict(small(), prefer=[item]))["prefer"],
                         [dict(item, tiers=list(TIERS), domains=list(DOMAINS))])
        items = [dict(item, tiers=["fast"], domains=["coding"]),
                 dict(item, tiers=["fast"], domains=["review"]),
                 dict(item, tiers=["standard"])]
        self.assertEqual(len(parse_policy(dict(small(), prefer=items))["prefer"]), 3)
        for other in (item, dict(item, tiers=["fast", "standard"], domains=["coding"])):
            with self.assertRaisesRegex(PolicyError, r"^prefer\[1\]:"):
                parse_policy(dict(small(), prefer=[items[0], other]))

    def test_invalid_groups_and_filters(self):
        item = {"groups": [["cook"]]}
        for value in (None, {}, [None], [{}], [dict(item, extra=True)],
                      [dict(item, tiers=[])], [dict(item, domains=["*"])],
                      [dict(item, tiers=["fast", "fast"])],
                      *[[{"groups": groups}] for groups in
                        ([], None, [[]], ["cook"], [["missing"]], [[1]],
                         [["cook", "cook"]], [["cook"], ["cook"]])]):
            with self.subTest(value=value), self.assertRaisesRegex(PolicyError, "^prefer"):
                parse_policy(dict(small(), prefer=value))


class LeadersTests(PolicyCase):
    def test_defaults_and_values(self):
        limits = {"start_below": {"5h": 0}, "warn_from": {"tea weekly": 99.5}, "stop_from": {"weekly": 100}}
        items = [{"route": "wine"}, {"route": "cook", "effort": "high", "emergency": True, **limits}]
        self.assertEqual(parse_policy(dict(small(), leaders=items))["leaders"], [
            {"route": "wine", "effort": None, "emergency": False,
             "start_below": {}, "warn_from": {}, "stop_from": {}}, items[1]])

    def test_errors(self):
        for value, message in (
                ([], "leaders: must not be empty"), (None, "leaders: must be a list"),
                ([{}], "leaders[0].route: is a required field"),
                ([{"route": "lost"}], "leaders[0].route: is an unknown route"),
                ([{"route": "cook"}, {"route": "cook"}], "leaders[1].route: is a duplicate"),
                ([{"route": "cook", "rank": 1}], "leaders[0].rank: is an unknown field"),
                ([{"route": "cook", "effort": ""}], "leaders[0].effort: must be a string that is not empty"),
                ([{"route": "cook", "emergency": 1}], "leaders[0].emergency: must be true or false")):
            self.assert_error(dict(small(), leaders=value), message)
        for field in ("start_below", "warn_from", "stop_from"):
            path = f"leaders[0].{field}"
            for value, message in (
                    ([], f"{path}: must be an object"),
                    ({"weekly": 100.1}, f"{path}.weekly: must be from 0 to 100"),
                    ({"weekly": -1}, f"{path}.weekly: must be from 0 to 100"),
                    ({"weekly": True}, f"{path}.weekly: must be a finite number"),
                    ({"balance": 5}, f"{path}.balance: a balance has no percentage"),
                    ({"a.b": 5}, f'{path}["a.b"]: must be a valid window name')):
                self.assert_error(dict(small(), leaders=[{"route": "cook", field: value}]), message)


class ExampleTest(unittest.TestCase):
    def test_examples_show_each_optional_field(self):
        policy = load_policy(EXAMPLE)
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))

        def shown(complete, items):
            self.assertEqual(set(complete), set().union(*items))

        self.assertEqual(set(data), set(policy) | {"schema"})
        shown(policy["settings"], [data["settings"]])
        pools = data["settings"]["pools"].values()
        guide = (EXAMPLE.parents[1] / "docs" / "POLICY.md").read_text(encoding="utf-8")
        limits = json.loads(guide.split("## `settings.pools.<id>`")[1].split("```json")[1].split("```")[0])
        parse_policy(changed(("settings", "pools", "bistro"), limits))
        blind = json.loads(guide.split("### Subscriptions without readings")[1].split("```json")[1].split("```")[0])
        parse_policy(changed(("settings", "pools", "bistro"), blind))
        shown(policy["settings"]["pools"]["bistro"], [*pools, limits, blind])
        shown(policy["settings"]["pools"]["bistro"]["session_penalty"],
              [pool.get("session_penalty", {}) for pool in pools])
        for name in ("thresholds", "expiring"):
            shown(policy["settings"][name], [data["settings"][name]])
        slots = [slot for tier in data["cells"].values() for cell in tier.values() for slot in cell]
        shown(policy["cells"]["fast"]["*"][0], slots)
        for name in ("adjust", "order", "prefer", "leaders"):
            shown(policy[name][0], data[name])


if __name__ == "__main__":
    unittest.main()
