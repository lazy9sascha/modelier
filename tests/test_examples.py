"""Each example policy must be valid and must select a route."""

import json
import tempfile
import unittest
from pathlib import Path

from modelier.plan import plan
from modelier.policy import TIERS, load_policy, parse_policy
from modelier.route import select_route


NOW = 1893499200
EXAMPLES = sorted(path for path in (Path(__file__).parents[1] / "examples").glob("*.json")
                  if path.name not in ("models.json", "usage.json"))


def primary(policy, tier, full=()):
    """Return the first route while the pools in full are at 99% and the others are at 20%."""
    pools = policy["settings"]["pools"]
    readings = [{"pool": name, "window": "weekly", "used_pct": 99 if name in full else 20,
                 "window_minutes": 10080, "reset_ts": NOW + 4 * 86400, "observed_ts": NOW - 60}
                for name, pool in pools.items() if not pool["unmetered"]]
    return select_route(policy, tier, "coding", readings, NOW)["primary"]


class ExampleTests(unittest.TestCase):
    def test_the_models_example_gives_a_plan_without_scores(self):
        scores = {"schema": 1, "kind": "scores", "scored_at": "2030-01-01T00:00:00Z", "models": [],
                  "sources": {"epoch": {"url": "https://epoch.ai/data/benchmark_data.zip",
                                        "license": "CC BY 4.0", "credit": "Epoch AI, Capabilities & benchmarking",
                                        "fetched_at": "2030-01-01T00:00:00Z"}},
                  "versions_checked": False}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "scores.json"
            path.write_text(json.dumps(scores))
            result = plan(Path(__file__).parents[1] / "examples" / "models.json", path)
        policy = parse_policy(result["policy"])
        for tier in TIERS:
            with self.subTest(tier):
                self.assertIsNotNone(primary(policy, tier))

    def test_frontier_coding_prefers_the_less_used_pool(self):
        policy = load_policy(Path(__file__).parents[1] / "examples" / "policy.json")
        rows = [dict(pool=name, window="weekly", used_pct=used, observed_ts=NOW)
                for name, used in (("bistro", 12), ("cellar", 10))]
        result = select_route(policy, "frontier", "coding", rows, NOW)
        self.assertEqual(result["primary"]["route"], "sommelier")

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
