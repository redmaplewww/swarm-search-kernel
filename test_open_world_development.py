import json
import tempfile
import unittest
from pathlib import Path

from search_domain import (
    AgentState,
    CapabilityRegistry,
    CapabilityDescriptor,
    DomainComponent,
    EvidenceLedger,
    ExpansionBatch,
    GoalSpec,
    Observation,
    Option,
    ProviderRegistry,
    SearchCursor,
    SearchLedger,
    SearchRequest,
    SwarmCoordinator,
    initialize_search,
)


class OpenWorldDevelopmentTests(unittest.TestCase):
    @staticmethod
    def executor(option, goal):
        return Observation(
            True,
            facts=list(goal.obligations),
            evidence_strength=0.95,
            evidence_refs=list(option.evidence_refs),
            obligation_evidence={item: list(option.evidence_refs) for item in goal.obligations},
        )

    def test_bootstrap_always_installs_default_grammar(self):
        registry = ProviderRegistry()
        registry.register("seed", lambda plan: lambda *args: ExpansionBatch(exhausted=True))
        session = initialize_search(
            SearchRequest("discover", provider_ids=("seed",), max_steps=1, max_rounds=1),
            registry=registry,
            executor=self.executor,
        )
        self.assertEqual(session.plan.grammar.grammar_id, "generic-open-world")
        self.assertIsNotNone(session.coordinator.grammar_registry)
        self.assertIs(session.coordinator.capabilities, registry.capabilities)

    def test_dynamic_capability_proposal_changes_provider_routes(self):
        registry = ProviderRegistry()
        registry.register("seed", lambda plan: self.seed_provider)
        capabilities = CapabilityRegistry()

        def generated_factory(grammar, payload):
            def generated(region, cursor, agent, shared):
                if cursor.offset:
                    return ExpansionBatch(cursor=cursor, exhausted=True, progress=True)
                return ExpansionBatch(
                    options=[Option("generated-option", region.region_id, "generated", evidence_refs=["https://example.test/generated"])],
                    cursor=SearchCursor("generated", mode="generated", offset=1),
                    exhausted=True,
                    progress=True,
                )
            return generated

        capabilities.register_provider_factory("generated-factory", generated_factory)

        def review(proposal, reviewer, goal):
            return True, 0.95, "independent capability review", ["review-source"]

        session = initialize_search(
            SearchRequest(
                "discover",
                obligations=("relevant evidence discovered",),
                provider_ids=("seed",),
                agent_count=2,
                max_steps=2,
                max_rounds=5,
                max_expansions=4,
                expansion_only=True,
            ),
            registry=registry,
            capabilities=capabilities,
            executor=self.executor,
            proposal_reviewer=review,
        )
        report = session.run()
        self.assertIn("generated-option", session.ledger.options)
        self.assertIn("root::generated", report.expansion_stats)
        self.assertEqual(session.coordinator.proposals["provider-proposal"].status, "committed")

    def test_sibling_dynamic_provider_proposals_commit_together(self):
        """A committed provider must not stale its independent sibling proposal."""
        registry = ProviderRegistry()
        capabilities = CapabilityRegistry()

        def generated_factory(grammar, payload):
            provider_id = str(payload["provider_id"])

            def generated(region, cursor, agent, shared):
                return ExpansionBatch(
                    options=[Option(
                        f"{provider_id}-option", region.region_id, provider_id,
                        evidence_refs=[f"https://example.test/{provider_id}"],
                    )],
                    cursor=SearchCursor(provider_id, mode="generated", offset=1),
                    exhausted=True,
                    progress=True,
                )

            return generated

        capabilities.register_provider_factory("generated-factory", generated_factory)

        def seed(region, cursor, agent, coordinator):
            if cursor.offset:
                return ExpansionBatch(cursor=cursor, exhausted=True, progress=True)
            discoveries = []
            for provider_id in ("generated-a", "generated-b"):
                discoveries.append({
                    "proposal_id": f"proposal-{provider_id}",
                    "kind": "new_candidate_provider",
                    "title": f"activate {provider_id}",
                    "region_id": region.region_id,
                    "payload": {
                        "provider_factory": "generated-factory",
                        "provider_id": provider_id,
                        "region_id": region.region_id,
                    },
                    "confidence": 0.95,
                    "evidence_refs": [f"https://example.test/{provider_id}/proposal"],
                })
            return ExpansionBatch(
                discoveries=discoveries,
                cursor=SearchCursor("seed2", mode="seed", offset=1),
                exhausted=True,
                progress=True,
            )

        registry.register("seed2", lambda plan: seed)
        session = initialize_search(
            SearchRequest(
                "discover sibling providers",
                obligations=("relevant evidence discovered",),
                provider_ids=("seed2",),
                agent_count=3,
                max_steps=2,
                max_rounds=5,
                max_expansions=5,
                expansion_only=True,
            ),
            registry=registry,
            capabilities=capabilities,
            executor=self.executor,
            proposal_reviewer=lambda proposal, reviewer, goal: (
                True, 0.95, "independent review", [f"https://review.test/{proposal.proposal_id}"]
            ),
        )
        report = session.run()
        self.assertEqual(session.coordinator.proposals["proposal-generated-a"].status, "committed")
        self.assertEqual(session.coordinator.proposals["proposal-generated-b"].status, "committed")
        self.assertIn("root::generated-a", report.expansion_stats)
        self.assertIn("root::generated-b", report.expansion_stats)

    def seed_provider(self, region, cursor, agent, coordinator):
        if cursor.offset:
            return ExpansionBatch(cursor=cursor, exhausted=True, progress=True)
        return ExpansionBatch(
            options=[Option("seed-option", region.region_id, "seed", evidence_refs=["https://example.test/source?utm_source=x"])],
            discoveries=[{
                "proposal_id": "provider-proposal",
                "kind": "new_candidate_provider",
                "title": "activate generated provider",
                "region_id": region.region_id,
                "payload": {
                    "provider_factory": "generated-factory",
                    "provider_id": "generated",
                    "region_id": region.region_id,
                },
                "confidence": 0.95,
                "evidence_refs": ["https://example.test/proposal"],
            }],
            cursor=SearchCursor("seed", mode="seed", offset=1),
            exhausted=True,
            progress=True,
        )

    def test_evidence_ledger_preserves_source_and_hit_multiplicity(self):
        evidence = EvidenceLedger()
        first = evidence.record_hit(
            reference="https://example.test/paper?utm_source=one",
            provider_id="web-a", region_id="root", query_id="q1", query_text="first",
        )
        second = evidence.record_hit(
            reference="https://example.test/paper?utm_source=two",
            provider_id="web-b", region_id="root", query_id="q2", query_text="second",
        )
        self.assertNotEqual(first, second)
        self.assertEqual(evidence.stats()["unique_sources"], 1)
        self.assertEqual(evidence.stats()["source_hits"], 2)
        source_id = next(iter(evidence.sources))
        evidence.record_observation(
            option_id="opt", source_references=["https://example.test/paper"],
            agent_id="a", executor_id="exec", status="verified", evidence_strength=0.9,
            independent_group="primary",
        )
        self.assertEqual(evidence.independent_groups(source_id), {"primary"})

    def test_evidence_independence_groups_and_derived_lineage(self):
        evidence = EvidenceLedger()
        parent = evidence.upsert_source(
            "https://example.test/original",
            independent_group="publisher-a",
        )
        derived = evidence.upsert_source(
            "https://mirror.test/reprint",
            independent_group="mirror-b",
            relation_type="derived_from_existing_source",
            parent_source_id=parent,
        )

        evidence.record_observation(
            option_id="original-1",
            source_references=["https://example.test/original"],
            agent_id="agent-1", executor_id="executor", status="verified",
        )
        evidence.record_observation(
            option_id="original-2",
            source_references=["https://example.test/original"],
            agent_id="agent-2", executor_id="executor", status="verified",
            independent_group="independent-study-b",
        )
        evidence.record_observation(
            option_id="derived-1",
            source_references=["https://mirror.test/reprint"],
            agent_id="agent-3", executor_id="executor", status="verified",
        )

        self.assertEqual(evidence.independent_groups(parent), {"publisher-a", "independent-study-b"})
        self.assertEqual(evidence.independent_groups(derived), {"publisher-a"})

    def test_session_resume_restores_cursor_and_continues(self):
        registry = ProviderRegistry()

        def factory(plan):
            def provider(region, cursor, agent, coordinator):
                if cursor.offset >= 2:
                    return ExpansionBatch(cursor=cursor, exhausted=True, progress=True)
                value = cursor.offset
                return ExpansionBatch(
                    options=[Option(f"opt-{value}", region.region_id, f"candidate {value}", evidence_refs=[f"https://example.test/{value}"])],
                    cursor=SearchCursor("resume", mode="page", offset=value + 1),
                    exhausted=False,
                    progress=True,
                )
            return provider

        registry.register("resume", factory)
        with tempfile.TemporaryDirectory() as tmp:
            request = SearchRequest(
                "resume search", provider_ids=("resume",), max_steps=1,
                max_rounds=2, max_expansions=1, checkpoint_dir=tmp,
            )
            first = initialize_search(request, registry=registry, executor=self.executor)
            first.run()
            resumed = first.resume(tmp, registry=registry, executor=self.executor)
            resumed.run()
            self.assertIn("opt-1", resumed.ledger.options)
            self.assertGreaterEqual(resumed.coordinator.provider_cursors["root::resume"].offset, 2)

    def test_session_resume_accepts_legacy_checkpoint_fields(self):
        registry = ProviderRegistry()

        def factory(plan):
            def provider(region, cursor, agent, coordinator):
                return ExpansionBatch(
                    options=[Option("legacy-option", region.region_id, "legacy", evidence_refs=["https://example.test/legacy"])],
                    cursor=SearchCursor("legacy", mode="page", offset=cursor.offset + 1),
                    exhausted=False,
                    progress=True,
                )
            return provider

        registry.register("legacy", factory)
        with tempfile.TemporaryDirectory() as tmp:
            request = SearchRequest(
                "legacy resume", provider_ids=("legacy",), max_steps=1,
                max_rounds=1, max_expansions=1, checkpoint_dir=tmp,
            )
            session = initialize_search(request, registry=registry, executor=self.executor)
            session.run()

            coordinator_path = Path(tmp) / "coordinator.json"
            coordinator = json.loads(coordinator_path.read_text(encoding="utf-8"))
            coordinator.pop("budget", None)
            coordinator.pop("grammar", None)
            for stats in coordinator.get("provider_stats", {}).values():
                stats.pop("starvation_rounds", None)
            coordinator_path.write_text(json.dumps(coordinator), encoding="utf-8")

            ledger_path = Path(tmp) / "ledger.json"
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
            ledger.pop("evidence", None)
            ledger_path.write_text(json.dumps(ledger), encoding="utf-8")

            resumed = session.resume(tmp, registry=registry, executor=self.executor)
            resumed.run()
            self.assertIn("legacy-option", resumed.ledger.options)

    def test_request_budget_stops_without_false_provider_exhaustion(self):
        registry = ProviderRegistry()

        def factory(plan):
            def provider(region, cursor, agent, coordinator):
                return ExpansionBatch(
                    options=[Option("budget-option", region.region_id, "budget", evidence_refs=["https://example.test/budget"])],
                    cursor=SearchCursor("budget", mode="page", offset=cursor.offset + 1),
                    exhausted=False,
                    progress=True,
                )
            return provider

        registry.register("budget", factory)
        session = initialize_search(
            SearchRequest(
                "budget search", provider_ids=("budget",), agent_count=1,
                max_steps=5, max_rounds=5, max_expansions=5,
                expansion_only=True, request_budget=1,
            ),
            registry=registry,
            executor=self.executor,
        )
        report = session.run()
        self.assertEqual(report.stop_reason, "request_budget_exhausted")
        self.assertFalse(report.expansion_stats["root::budget"]["exhausted"])
        self.assertEqual(report.evidence_stats["unique_sources"], 1)

    def test_strict_registry_requires_capability_descriptor(self):
        registry = ProviderRegistry()

        with self.assertRaises(ValueError):
            registry.register_provider_capability("unsafe", lambda grammar, payload: lambda *args: None)

        registry.register_provider_capability(
            "safe",
            lambda grammar, payload: lambda *args: ExpansionBatch(exhausted=True),
            descriptor=CapabilityDescriptor("safe", max_calls=2, max_seconds=1.0, witness="smoke"),
        )
        self.assertIn("safe", registry.capabilities.provider_factories)

    def test_review_budget_preserves_pending_proposal(self):
        registry = ProviderRegistry()

        def factory(plan):
            def provider(region, cursor, agent, coordinator):
                return ExpansionBatch(
                    discoveries=[{
                        "proposal_id": "pending-review",
                        "kind": "new_alias",
                        "title": "alternate label",
                        "region_id": region.region_id,
                        "payload": {"alias": "alternate"},
                        "confidence": 0.9,
                        "evidence_refs": ["source-a"],
                    }],
                    cursor=SearchCursor("review", mode="once", offset=1),
                    exhausted=True,
                    progress=True,
                )
            return provider

        registry.register("review", factory)

        def review(proposal, reviewer, goal):
            return True, 0.95, "reviewed", ["independent-review"]

        session = initialize_search(
            SearchRequest(
                "review budget", provider_ids=("review",), agent_count=2,
                min_support=3, review_budget=1, max_steps=1,
                max_rounds=4, max_expansions=2, expansion_only=True,
            ),
            registry=registry,
            executor=self.executor,
            proposal_reviewer=review,
        )
        report = session.run()
        self.assertEqual(report.stop_reason, "review_budget_exhausted")
        self.assertIn("pending-review", report.pending_proposals)
        self.assertEqual(report.budget["reviews_used"], 1)


if __name__ == "__main__":
    unittest.main()

