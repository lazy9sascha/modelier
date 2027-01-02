"""Status uses one quota snapshot and the normal router for every policy cell."""

import unittest
from unittest.mock import patch

from modelier import status
from modelier.policy import DOMAINS, parse_policy
from modelier.route import select_route


NOW = 1893456000


def policy():
    return parse_policy({
        "schema": 1,
        "settings": {"pools": {
            "vine": {"overflow": True, "vetoed_by": "gate"},
            "gate": {"vetoed_by": "unused"}, "unused": {},
            "basket": {"vetoed_by": "unused"}, "leaf": {"unmetered": True},
            "grove": {"unmetered": True, "vetoed_by": "shade"}, "shade": {"unmetered": True},
            "seed": {"blind": True},
        }},
        "routes": {
            "grow": {"agent": "tree", "model": "pear", "vendor": "farm", "pool": "vine",
                     "extra_pools": ["basket", "leaf"]},
            "pick": {"agent": "tree", "model": "plum", "vendor": "farm", "pool": "grove"},
            "sow": {"agent": "flower", "model": "iris", "vendor": "field", "pool": "seed"},
        },
        "cells": {
            "standard": {"coding": [{"route": "grow", "rank": 1}, {"route": "sow", "rank": 10}],
                         "*": [{"route": "grow", "rank": 2, "effort": "low"}]},
            "fast": {"general": [{"route": "pick", "rank": 3}]},
        },
    })


def reading(pool, used, age=1, **extra):
    return dict(pool=pool, window="weekly", used_pct=used, observed_ts=NOW - age, **extra)


class StatusCase(unittest.TestCase):
    def setUp(self):
        self.policy = policy()
        self.usage = dict(readings=[reading("vine", 92, reset_ts=NOW + 3600),
                                    reading("basket", 8), reading("gate", 9)],
                          problems=[dict(pool="seed", reason="missing")], withheld=[])
        reader = patch.object(status, "read_usage", return_value=self.usage)
        self.read = reader.start()
        self.addCleanup(reader.stop)
        timer = patch.object(status.time, "time", return_value=NOW)
        self.clock = timer.start()
        self.addCleanup(timer.stop)

    def test_plan_only_changes_json_pool(self):
        old = status.status(self.policy)
        self.usage["plans"] = {"vine": "club", "gate": None}
        current = status.status(self.policy)
        self.assertEqual(list(status.lines(old)), list(status.lines(current)))
        self.assertTrue(all(pool["plan"] is None for pool in old["pools"]))
        old["pools"][-1]["plan"] = "club"
        self.assertEqual(current, old)

    def test_required_windows_go_to_the_reader(self):
        self.policy["settings"]["pools"]["gate"]["required_windows"] = ["weekly"]
        status.status(self.policy)
        self.assertEqual(self.read.call_args[1]["required_windows"],
                         {"basket": [], "gate": ["weekly"], "seed": [], "vine": []})

    def test_one_clock_after_one_read(self):
        self.read.side_effect = lambda *a, **kw: self.clock.assert_not_called() or self.usage
        result = status.status(self.policy)
        names = ["basket", "gate", "seed", "vine"]
        self.read.assert_called_once_with(names, max_age=1800,
                                          required_windows={name: [] for name in names})
        self.clock.assert_called_once_with()
        self.assertEqual(set(result), {"schema", "time", "rules", "pools", "cells", "usage_problems"})
        self.assertEqual((result["schema"], result["time"]), (1, "2030-01-01T00:00:00Z"))
        self.assertEqual(result["usage_problems"], self.usage["problems"])
        self.assertEqual(result["rules"], {
            "amber": 60, "red": 85, "daily_pct": 14.3, "expiring_hours": 16,
            "expiring_max_pct": 98, "quiet_hours": None, "timezone": "UTC", "mode": None,
        })
        rows = result["pools"]
        self.assertEqual([p["pool"] for p in rows], ["basket", "gate", "grove", "leaf", "seed", "shade", "vine"])
        self.assertEqual(rows[-1], {
            "pool": "vine", "plan": None, "source": "orca", "grade": "GREEN", "expiring": True, "pace": "UNDER",
            "unmetered": False, "reason": "weekly 92% expiring",
            "windows": [{"window": "weekly", "used_pct": 92, "resets_at": "2030-01-01T01:00:00Z"}],
        })
        self.assertEqual(rows[2], {
            "pool": "grove", "plan": None, "source": None, "grade": "GREEN", "expiring": False, "pace": None,
            "unmetered": True, "reason": "unmetered", "windows": [],
        })
        cells = result["cells"]
        self.assertEqual([(c["tier"], c["domain"]) for c in cells],
                         [("standard", "coding"), ("standard", "*"), ("fast", "general")])
        for cell in cells:
            domain = "general" if cell["domain"] == "*" else cell["domain"]
            expected = select_route(self.policy, cell["tier"], domain, self.usage["readings"],
                                    NOW, max_age=1800)
            del expected["schema"]
            self.assertEqual(dict(cell, domain=domain), expected)

    def test_withheld_and_stale(self):
        self.usage.update(withheld=["seed"], readings=[reading("vine", 1, 1801), reading("gate", 10),
                                                       reading("basket", 0)])
        result = status.status(self.policy)
        pools = {p["pool"]: p for p in result["pools"]}
        self.assertIsNone(pools["seed"]["source"])
        self.assertEqual(pools["seed"]["reason"], "no reading")
        self.assertEqual(pools["vine"]["grade"], "UNKNOWN")
        self.assertIsNone(result["cells"][0]["primary"])
        self.assertIsNone(result["cells"][1]["primary"])
        self.assertTrue(result["cells"][2]["primary"])

    def test_red_never_overflows_and_bad_window_keeps_nulls(self):
        self.usage["readings"][0] = reading("vine", 96, 1801)
        self.usage["readings"][2] = reading("gate", None)
        result = status.status(self.policy)
        self.assertEqual(result["pools"][-1]["grade"], "RED")
        self.assertEqual(result["pools"][1]["windows"],
                         [{"window": "weekly", "used_pct": None, "resets_at": None}])
        self.assertEqual(result["cells"][0]["rejected"][0]["reason"], "overflow_not_permitted")
        self.assertTrue(result["cells"][0]["primary"]["blind"])
        self.assertIsNone(result["cells"][1]["primary"])

    def test_leaders_change_nothing(self):
        before = status.status(self.policy)
        self.assertEqual(self.policy.pop("leaders"), [])
        self.assertEqual(status.status(self.policy), before)
        self.policy["leaders"] = [{"route": "sow"}]
        self.assertEqual(status.status(self.policy), before)

    def test_shadowed_wildcard_and_no_metered_pools(self):
        cells = self.policy["cells"]["fast"]
        cells["*"] = [dict(cells["general"][0], effort="high")]
        del self.policy["cells"]["standard"]
        for domains in (["general"], DOMAINS):
            cells.update({domain: cells["general"] for domain in domains})
            result = status.status(self.policy)
            self.assertEqual(result["cells"][1]["domain"], "*")
            self.assertEqual(result["cells"][1]["primary"]["effort"], "high")
            self.assertIsNone(result["cells"][0]["primary"]["effort"])
        self.read.assert_not_called()
