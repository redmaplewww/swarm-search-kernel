import tempfile
import unittest
from pathlib import Path

from agent_strategy_search import (
    WENOStrategy,
    evaluate_strategy,
    frontier_strategy_space,
    run_agent_strategy_search,
)


class AgentStrategySearchTests(unittest.TestCase):
    def test_real_weno_strategy_evaluation_returns_finite_metrics(self):
        result = evaluate_strategy(WENOStrategy("Z", 1e-12, 2, 0.25))
        self.assertEqual(result.status, "computed")
        self.assertGreater(result.l1_n40, 0.0)
        self.assertTrue(result.observed_order > 0.0)
        self.assertGreaterEqual(result.square_overshoot, 0.0)
        self.assertGreaterEqual(result.square_undershoot, 0.0)

    def test_frontier_method_family_is_computationally_supported(self):
        result = evaluate_strategy(WENOStrategy("TENO5", 1e-12, 2, 0.25))
        self.assertEqual(result.status, "computed")
        self.assertTrue(result.l1_n160 > 0.0)

    def test_critical_point_scenario_is_computationally_supported(self):
        result = evaluate_strategy(WENOStrategy("Z", 1e-12, 2, 0.25, scenario="critical"))
        self.assertEqual(result.scenario, "critical")
        self.assertTrue(result.l1_n160 > 0.0)

    def test_burgers_scenario_is_computationally_supported(self):
        result = evaluate_strategy(WENOStrategy("Z", 1e-12, 2, 0.25, scenario="burgers"))
        self.assertEqual(result.scenario, "burgers")
        self.assertTrue(result.l1_n160 > 0.0)

    def test_euler_entropy_scenario_is_computationally_supported(self):
        result = evaluate_strategy(WENOStrategy("Z", 1e-12, 2, 0.25, scenario="euler_entropy"))
        self.assertEqual(result.scenario, "euler_entropy")
        self.assertTrue(result.l1_n160 > 0.0)

    def test_euler_sod_scenario_is_computationally_supported(self):
        result = evaluate_strategy(WENOStrategy("Z", 1e-12, 2, 0.25, scenario="euler_sod"))
        self.assertEqual(result.scenario, "euler_sod")
        self.assertTrue(result.l1_n160 >= 0.0)

    def test_agent_search_evaluates_all_supplied_strategies(self):
        strategies = [
            WENOStrategy("JS", 1e-6, 1, 0.25),
            WENOStrategy("Z", 1e-12, 2, 0.25),
            WENOStrategy("MZ", 1e-12, 2, 0.25),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            report = run_agent_strategy_search(Path(tmp), strategies)
        self.assertGreaterEqual(
            report["evaluated_count"],
            len(strategies) + 8,
        )
        self.assertEqual(report["search_report"]["steps"], report["evaluated_count"])
        self.assertGreaterEqual(report["candidate_count"], report["evaluated_count"])
        self.assertIsNotNone(report["selected"])
        self.assertEqual(len(report["ranking"]), report["evaluated_count"])
        self.assertGreaterEqual(report["frontier_preview_count"], 1)
        self.assertGreaterEqual(report["search_report"]["domain_version"], 2)
        self.assertTrue(report["search_report"]["committed_proposals"])
        self.assertIn("weno-strategy::frontier-probe", report["search_report"]["expansion_stats"])
        self.assertFalse(report["coverage"]["complete"])
        self.assertTrue(report["coverage"]["unbounded_open_world"])
        self.assertIn(report["coverage"]["finite_prefix_complete"], (True, False))
        self.assertTrue(report["coverage"]["stop_reason_is_budget"])
        self.assertEqual(report["coverage"]["unexpected_ids"], [])
        self.assertEqual(report["coverage"]["provider_produced_candidates"], report["candidate_count"])


if __name__ == "__main__":
    unittest.main()
