import tempfile
import unittest
from pathlib import Path

import weno_strategy_campaign as campaign
from agent_strategy_search import WENOResult


class CampaignCheckpointTests(unittest.TestCase):
    def test_checkpoint_resume_preserves_open_world_progress(self):
        original_quick = campaign._quick_evaluate
        original_full = campaign.evaluate_strategy

        def fake_result(strategy, status):
            return WENOResult(
                strategy.strategy_id, strategy.family, strategy.epsilon, strategy.power,
                strategy.cfl, 1.0, 1.0, 1.0, 4.0, 1.0, 0.0, 0.0, 0.01, -1.0,
                status, strategy.scenario, strategy.source_id,
            )

        campaign._quick_evaluate = lambda strategy: fake_result(strategy, "quick")
        campaign.evaluate_strategy = lambda strategy: fake_result(strategy, "computed")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                first = campaign.run_campaign(root, campaign.CampaignConfig(budget=20, round_batch=2, max_rounds=3))
                resumed = campaign.run_campaign(root, campaign.CampaignConfig(budget=30, round_batch=2, max_rounds=5, resume=True))
            self.assertGreater(resumed["budget_used"], first["budget_used"])
            self.assertTrue(resumed["unbounded_open_world"])
            self.assertFalse(resumed["global_complete"])
            self.assertGreater(len(resumed["rounds"]), len(first["rounds"]))
        finally:
            campaign._quick_evaluate = original_quick
            campaign.evaluate_strategy = original_full

    def test_reference_cfl_control_is_recorded_when_budget_allows(self):
        original_quick = campaign._quick_evaluate
        original_full = campaign.evaluate_strategy

        def fake_result(strategy, status):
            return WENOResult(
                strategy.strategy_id, strategy.family, strategy.epsilon, strategy.power,
                strategy.cfl, 1.0, 1.0, 1.0, 4.0, 1.0, 0.0, 0.0, 0.01, -1.0,
                status, strategy.scenario, strategy.source_id,
            )

        campaign._quick_evaluate = lambda strategy: fake_result(strategy, "quick")
        campaign.evaluate_strategy = lambda strategy: fake_result(strategy, "computed")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                result = campaign.run_campaign(
                    Path(tmp), campaign.CampaignConfig(budget=80, round_batch=2, max_rounds=2)
                )
            self.assertGreater(result["reference_control_count"], 0)
            self.assertEqual(result["reference_cfl"], 0.25)
        finally:
            campaign._quick_evaluate = original_quick
            campaign.evaluate_strategy = original_full


if __name__ == "__main__":
    unittest.main()
