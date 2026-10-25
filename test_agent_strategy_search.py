import tempfile
import unittest
from pathlib import Path

from agent_strategy_search import WENOStrategy, evaluate_strategy, run_agent_strategy_search


class AgentStrategySearchTests(unittest.TestCase):
    def test_real_weno_strategy_evaluation_returns_finite_metrics(self):
        result = evaluate_strategy(WENOStrategy("Z", 1e-12, 2, 0.25))
        self.assertEqual(result.status, "computed")
        self.assertGreater(result.l1_n40, 0.0)
        self.assertTrue(result.observed_order > 0.0)
        self.assertGreaterEqual(result.square_overshoot, 0.0)
        self.assertGreaterEqual(result.square_undershoot, 0.0)

    def test_agent_search_evaluates_all_supplied_strategies(self):
        strategies = [
            WENOStrategy("JS", 1e-6, 1, 0.25),
            WENOStrategy("Z", 1e-12, 2, 0.25),
            WENOStrategy("MZ", 1e-12, 2, 0.25),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            report = run_agent_strategy_search(Path(tmp), strategies)
        self.assertEqual(report["evaluated_count"], len(strategies))
        self.assertEqual(report["search_report"]["steps"], len(strategies))
        self.assertIsNotNone(report["selected"])
        self.assertEqual(len(report["ranking"]), len(strategies))


if __name__ == "__main__":
    unittest.main()
