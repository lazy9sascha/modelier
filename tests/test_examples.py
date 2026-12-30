"""Each example policy must be valid and must select a route."""

import unittest
from pathlib import Path

from modelier.policy import TIERS, load_policy
from modelier.route import select_route


NOW = 1893499200
EXAMPLES = sorted(path for path in (Path(__file__).parents[1] / "examples").glob("*.json")
                  if path.name != "models.json")


def primary(policy, tier, full=()):
    """Return the first route while the pools in full are at 99% and the others are at 20%."""
    pools = policy["settings"]["pools"]
    readings = [{"pool": name, "window": "weekly", "used_pct": 99 if name in full else 20,
                 "window_minutes": 10080, "reset_ts": NOW + 4 * 86400, "observed_ts": NOW - 60}
                for name, pool in pools.items() if not pool["unmetered"]]
    return select_route(policy, tier, "coding", readings, NOW)["primary"]


class ExampleTests(unittest.TestCase):
    def test_each_example_selects_a_route_for_each_tier(self):
        self.assertGreaterEqual(len(EXAMPLES), 4)
        for path in EXAMPLES:
            for tier in TIERS:
                with self.subTest(path.name, tier=tier):
                    self.assertIsNotNone(primary(load_policy(path), tier))

    def test_a_full_subscription_moves_the_work(self):
        for path in EXAMPLES:
            policy = load_policy(path)
            if path.name == "one-subscription.json":
                continue
            for tier in TIERS:
                first = primary(policy, tier)
                if policy["settings"]["pools"][first["pool"]]["unmetered"]:
                    continue
                with self.subTest(path.name, tier=tier):
                    self.assertNotEqual(primary(policy, tier, {first["pool"]})["pool"], first["pool"])


if __name__ == "__main__":
    unittest.main()
