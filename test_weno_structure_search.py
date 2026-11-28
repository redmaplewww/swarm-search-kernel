import tempfile
import unittest
from pathlib import Path

from weno_structure_search import (
    WENOStructure,
    evaluate_structure,
    run_weno_structure_search,
)


class WENOStructureSearchTests(unittest.TestCase):
    def test_new_structure_is_executable(self):
        result = evaluate_structure(WENOStructure(
            indicator="tau_mix", mapping="mapped", cutoff=1e-4,
            blend=0.1, power=2, cfl=0.12, grammar_version=2,
        ))
        self.assertTrue(result.l1_n160 > 0.0)
        self.assertTrue(result.observed_order > 0.0)
        self.assertEqual(result.grammar_version, 2)

    def test_search_commits_grammar_and_evaluates_post_update_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_weno_structure_search(Path(tmp), max_steps=8)
        self.assertEqual(result["grammar"]["current"]["version"], 2)
        self.assertIn("weno-grammar-v2", result["report"]["committed_proposals"])
        self.assertTrue(any(item["grammar_version"] == 2 for item in result["ranking"]))
        self.assertTrue(any(item["indicator"] in {"tau_mix", "curvature"} for item in result["ranking"]))


if __name__ == "__main__":
    unittest.main()
