import unittest

from search_domain import (
    AgentState,
    CapabilityRegistry,
    DimensionSpec,
    DomainComponent,
    OperatorSpec,
    SearchLedger,
    StrategyGrammar,
    SwarmCoordinator,
    vectorize_goal,
)


class GrammarExtensionTests(unittest.TestCase):
    def make_coordinator(self):
        goal = vectorize_goal("discover a strategy", ["evidence"], {"open_world": True}, root_component="root")
        ledger = SearchLedger(goal, [DomainComponent("root", "Root", bounded=False)])
        grammar = StrategyGrammar(
            "demo", dimensions=(DimensionSpec("family", "categorical", ("a",)),),
            operators=(OperatorSpec("combine", 2),),
        )
        return ledger, SwarmCoordinator(
            ledger, [AgentState("a"), AgentState("b")], grammar=grammar, min_support=2
        )

    def test_committed_grammar_extension_changes_version(self):
        ledger, coordinator = self.make_coordinator()
        coordinator.submit_discovery("a", {
            "proposal_id": "grammar-1", "kind": "new_strategy_grammar",
            "title": "add sensor", "region_id": "root",
            "payload": {
                "parent_grammar_version": 1,
                "dimensions": [{"name": "sensor", "kind": "categorical", "values": ["curvature"]}],
                "operators": [{"name": "sensor_mix", "arity": 2}],
            }, "confidence": 0.9, "evidence_refs": ["exp-a"],
        })
        coordinator.review_proposal("grammar-1", "b", approve=True,
                                    evidence_strength=0.95, evidence_refs=["review-b"])
        self.assertEqual(coordinator.grammar_registry.current.version, 2)
        self.assertIn("sensor", [x.name for x in coordinator.grammar_registry.current.dimensions])
        self.assertGreater(coordinator.domain_version, 1)

    def test_dynamic_provider_factory_is_activated_by_proposal(self):
        ledger, coordinator = self.make_coordinator()
        caps = coordinator.capabilities
        caps.register_provider_factory("demo-factory", lambda grammar, payload: lambda *args: None)
        coordinator.submit_discovery("a", {
            "proposal_id": "provider-1", "kind": "new_candidate_provider",
            "title": "activate new provider", "region_id": "root",
            "payload": {"provider_factory": "demo-factory", "provider_id": "generated", "region_id": "root"},
            "confidence": 0.9, "evidence_refs": ["exp-a"],
        })
        coordinator.review_proposal("provider-1", "b", approve=True,
                                    evidence_strength=0.95, evidence_refs=["review-b"])
        self.assertIn("generated", coordinator.providers)
        self.assertIn("generated", coordinator.region_providers["root"])


if __name__ == "__main__":
    unittest.main()
