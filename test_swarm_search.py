import tempfile
import unittest
from pathlib import Path

from search_domain import (
    AgentState,
    CandidateBatch,
    DomainComponent,
    ExpansionBatch,
    Observation,
    Option,
    SearchLedger,
    SearchCursor,
    SwarmCoordinator,
    SwarmSearchEngine,
    vectorize_goal,
    DISCOVERY_INPUT_SCHEMA,
)


class SwarmSearchTests(unittest.TestCase):
    def make_ledger(self, *, bounded=True):
        goal = vectorize_goal(
            "discover and validate a route",
            ["fact"],
            {"open_world": not bounded},
            root_component="root",
        )
        return SearchLedger(goal, [DomainComponent("root", "Root", bounded=bounded)])

    def make_coordinator(self, ledger, *, min_support=2):
        return SwarmCoordinator(
            ledger,
            [
                AgentState("scout-a", exploration_rate=0.9),
                AgentState("scout-b", exploration_rate=0.9),
            ],
            min_support=min_support,
            seed=7,
        )

    def test_discovery_requires_independent_support_and_commits_domain(self):
        ledger = self.make_ledger()
        coordinator = self.make_coordinator(ledger)
        discovery = {
            "proposal_id": "p-domain",
            "kind": "new_domain",
            "title": "new archive",
            "payload": {"component_id": "archive", "label": "Archive"},
            "confidence": 0.95,
        }
        proposal = coordinator.submit_discovery("scout-a", discovery)
        self.assertFalse(coordinator.commit_ready())
        self.assertEqual(proposal.status, "proposed")

        coordinator.submit_discovery("scout-b", discovery)
        self.assertEqual(coordinator.commit_ready(), [])
        self.assertEqual(proposal.reviewed_agents, [])
        coordinator.review_proposal("p-domain", "scout-b", approve=True,
                                    evidence_strength=0.95, evidence_refs=["independent-source"])
        self.assertIn("archive", ledger.components)
        self.assertGreater(coordinator.domain_version, 1)
        self.assertEqual(proposal.status, "committed")

    def test_same_agent_cannot_review_own_proposal(self):
        ledger = self.make_ledger()
        coordinator = self.make_coordinator(ledger)
        coordinator.submit_discovery(
            "scout-a",
            {"proposal_id": "p", "kind": "new_alias", "title": "Root alias", "payload": {"alias": "R"}},
        )
        with self.assertRaises(ValueError):
            coordinator.review_proposal("p", "scout-a", approve=True, evidence_strength=1.0)

    def test_explicit_review_commits_obligation_and_versions_goal(self):
        ledger = self.make_ledger()
        coordinator = self.make_coordinator(ledger)
        coordinator.submit_discovery(
            "scout-a",
            {
                "proposal_id": "p-obligation",
                "kind": "new_obligation",
                "title": "check sources",
                "payload": {"obligation": "check sources"},
                "confidence": 0.9,
            },
        )
        coordinator.review_proposal(
            "p-obligation",
            "scout-b",
            approve=True,
            evidence_strength=0.95,
            note="independent check",
            evidence_refs=["independent-source"],
        )
        self.assertIn("check sources", ledger.goal.obligations)
        self.assertEqual(coordinator.proposals["p-obligation"].status, "committed")
        self.assertGreater(coordinator.goal_version, 1)
        self.assertIn("check sources", ledger.obligation_evidence)

    def test_boundary_probe_is_frontier_and_new_probe_can_follow_consumption(self):
        ledger = self.make_ledger(bounded=False)
        coordinator = self.make_coordinator(ledger)
        first = coordinator.spawn_boundary_probe("scout-a")
        self.assertEqual(ledger.status[first.option_id], "frontier")
        coordinator.move("scout-a", first)
        ledger.status[first.option_id] = "verified"
        second = coordinator.spawn_boundary_probe("scout-a")
        self.assertNotEqual(first.option_id, second.option_id)
        self.assertIn(second.option_id, ledger.options)

    def test_move_memory_visit_density_and_pheromone_evaporation(self):
        ledger = self.make_ledger()
        coordinator = self.make_coordinator(ledger)
        option = Option("n1", "root", "inspect boundary", kind="boundary_probe")
        ledger.add_option(option)
        coordinator.move("scout-a", option)
        coordinator.observe("scout-a", Observation(False, ["seen"], 0.8, "blocked"))
        self.assertIn("seen", coordinator.agents["scout-a"].local_memory)
        self.assertEqual(coordinator.visit_density[option.option_id], 1)
        self.assertGreater(coordinator.pheromone[option.option_id], 0)
        before = coordinator.pheromone[option.option_id]
        coordinator.evaporate_pheromone()
        self.assertLess(coordinator.pheromone[option.option_id], before)

    def test_observation_new_option_is_ingested_by_swarm_engine(self):
        ledger = self.make_ledger()
        coordinator = self.make_coordinator(ledger)
        seed = Option("seed", "root", "seed")
        ledger.add_option(seed)

        def generator(component, start, count):
            return CandidateBatch([], exhausted=True)

        def execute(option, goal):
            return Observation(
                False,
                [],
                0.0,
                "found a follow-up",
                new_options=[Option("follow-up", "root", "follow-up")],
            )

        engine = SwarmSearchEngine(
            ledger,
            {"root": generator},
            execute,
            coordinator,
            max_rounds=1,
            max_steps=1,
        )
        engine.run()
        self.assertIn("follow-up", ledger.options)

    def test_unknown_component_option_is_preserved_through_domain_consensus(self):
        ledger = self.make_ledger()
        coordinator = self.make_coordinator(ledger)
        ledger.add_option(Option("seed", "root", "seed"))

        def generator(component, start, count):
            return CandidateBatch([], exhausted=True)

        def execute(option, goal):
            return Observation(
                False,
                [],
                0.9,
                new_options=[Option("remote-1", "remote", "remote candidate")],
            )

        def review(proposal, reviewer, goal):
            return True, 0.95, "confirmed", ["independent-review-source"]

        engine = SwarmSearchEngine(
            ledger,
            {"root": generator},
            execute,
            coordinator,
            proposal_reviewer=review,
            max_rounds=1,
            max_steps=1,
        )
        engine.run()
        self.assertIn("remote", ledger.components)
        self.assertIn("remote-1", ledger.options)

    def test_checkpoint_round_trip_preserves_swarm_state(self):
        ledger = self.make_ledger()
        coordinator = self.make_coordinator(ledger)
        option = coordinator.spawn_boundary_probe("scout-a")
        coordinator.move("scout-a", option)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "swarm.json"
            coordinator.save(path)
            restored = SwarmCoordinator.load(path, ledger)
        self.assertEqual(restored.agents["scout-a"].path_history, ["%s" % option.option_id])
        self.assertEqual(restored.visit_density, coordinator.visit_density)
        self.assertEqual(restored.domain_version, coordinator.domain_version)

    def test_checkpoint_round_trip_preserves_policy_and_rng(self):
        ledger = self.make_ledger()
        coordinator = SwarmCoordinator(
            ledger, [AgentState("scout-a")], min_support=4,
            consensus_threshold=0.91, pheromone_decay=0.5, seed=42,
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "swarm-policy.json"
            coordinator.save(path)
            restored = SwarmCoordinator.load(path, ledger)
        self.assertEqual(restored.min_support, 4)
        self.assertEqual(restored.consensus_threshold, 0.91)
        self.assertEqual(restored.pheromone_decay, 0.5)
        self.assertEqual(restored.rng.getstate(), coordinator.rng.getstate())

    def test_stale_proposal_cannot_commit_after_goal_version_changes(self):
        ledger = self.make_ledger()
        coordinator = self.make_coordinator(ledger)
        coordinator.submit_discovery(
            "scout-a", {"proposal_id": "first", "kind": "new_constraint", "title": "mode",
                         "payload": {"key": "mode", "value": "first"}, "confidence": 0.9,
                         "evidence_refs": ["source-first"]},
        )
        coordinator.submit_discovery(
            "scout-a", {"proposal_id": "second", "kind": "new_constraint", "title": "mode",
                         "payload": {"key": "mode", "value": "second"}, "confidence": 0.9,
                         "evidence_refs": ["source-second"]},
        )
        coordinator.review_proposal("first", "scout-b", approve=True, evidence_strength=0.95,
                                    evidence_refs=["review-first"])
        coordinator.review_proposal("second", "scout-b", approve=True, evidence_strength=0.95,
                                    evidence_refs=["review-second"])
        self.assertEqual(ledger.goal.constraints["mode"], "first")
        self.assertEqual(coordinator.proposals["second"].status, "stale")

    def test_invalid_parent_does_not_partially_create_domain(self):
        ledger = self.make_ledger()
        coordinator = self.make_coordinator(ledger)
        coordinator.submit_discovery(
            "scout-a", {"proposal_id": "bad-parent", "kind": "new_domain", "title": "Remote",
                         "region_id": "missing", "payload": {"component_id": "remote"},
                         "confidence": 0.9, "evidence_refs": ["source"]},
        )
        coordinator.review_proposal("bad-parent", "scout-b", approve=True, evidence_strength=0.95,
                                    evidence_refs=["review"])
        self.assertNotIn("remote", ledger.components)
        self.assertEqual(coordinator.proposals["bad-parent"].status, "reviewing")

    def test_unbounded_swarm_does_not_claim_frontier_exhaustion(self):
        ledger = self.make_ledger(bounded=False)
        coordinator = self.make_coordinator(ledger)

        def generator(component, start, count):
            return CandidateBatch([], exhausted=True)

        def execute(option, goal):
            return Observation(True, ["fact"], 0.9)

        report = SwarmSearchEngine(
            ledger,
            {"root": generator},
            execute,
            coordinator,
            max_rounds=3,
            max_steps=3,
        ).run()
        self.assertEqual(report.stop_reason, "budget_exhausted")
        self.assertGreater(report.steps, 0)

    def test_bounded_swarm_reports_verified_completion(self):
        ledger = self.make_ledger(bounded=True)
        coordinator = self.make_coordinator(ledger)
        ledger.add_option(Option("fact", "root", "fact"))

        def generator(component, start, count):
            return CandidateBatch([], exhausted=True)

        def execute(option, goal):
            return Observation(True, ["fact"], 0.95)

        report = SwarmSearchEngine(
            ledger,
            {"root": generator},
            execute,
            coordinator,
            max_rounds=4,
            max_steps=4,
        ).run()
        self.assertEqual(report.stop_reason, "all_obligations_verified")

    def test_expansion_providers_switch_after_zero_or_exhausted_yield(self):
        ledger = self.make_ledger(bounded=False)
        coordinator = self.make_coordinator(ledger)

        def page_provider(region, cursor, agent, shared):
            if cursor.offset == 0:
                return ExpansionBatch(
                    options=[Option("page-1", "root", "page result")],
                    cursor=SearchCursor("page", mode="pagination", offset=1),
                    exhausted=True,
                )
            return ExpansionBatch(
                cursor=SearchCursor("page", mode="pagination", offset=cursor.offset),
                exhausted=True,
            )

        def query_provider(region, cursor, agent, shared):
            return ExpansionBatch(
                options=[Option("query-1", "root", "query expansion")],
                cursor=SearchCursor("query", mode="query_variant", offset=1),
                exhausted=True,
            )

        engine = SwarmSearchEngine(
            ledger,
            {"root": lambda component, start, count: CandidateBatch([], exhausted=True)},
            lambda option, goal: Observation(True, ["fact"], 0.9),
            coordinator,
            providers={"page": page_provider, "query": query_provider},
            provider_map={"root": ["page", "query"]},
            max_rounds=1,
            max_steps=2,
        )
        engine.run()
        self.assertIn("page-1", ledger.options)
        self.assertIn("query-1", ledger.options)
        stats = coordinator.expansion_report()
        self.assertEqual(stats["root::page"]["novel"], 1)
        self.assertEqual(stats["root::query"]["novel"], 1)
        self.assertEqual(stats["root::page"]["exhausted"], True)

    def provider_engine(self, providers, **kwargs):
        ledger = self.make_ledger(bounded=False)
        coord = self.make_coordinator(ledger)
        engine = SwarmSearchEngine(
            ledger, {}, lambda o, g: Observation(False, [], 0.0), coord,
            providers=providers, provider_map={"root": list(providers)},
            max_rounds=30, max_steps=100, **kwargs,
        )
        return ledger, coord, engine

    def test_duplicate_batches_pause_without_false_novelty_or_dummy_probes(self):
        def duplicate(region, cursor, agent, shared):
            return ExpansionBatch(options=[Option("same", "root", "same")],
                                  cursor=SearchCursor("dup", offset=cursor.offset + 1))
        ledger, coord, engine = self.provider_engine({"dup": duplicate}, zero_yield_patience=2)
        report = engine.run()
        stats = coord.expansion_report()["root::dup"]
        self.assertEqual(stats["novel"], 1)
        self.assertEqual(stats["duplicates"], 2)
        self.assertEqual(report.stop_reason, "expansion_routes_paused")
        self.assertEqual(set(ledger.options), {"same"})
        coord.resume_provider("root", "dup")
        self.assertEqual(coord.provider_cursors["root::dup"].offset, 3)

    def test_cursor_progress_prevents_zero_yield_pause_for_open_world_provider(self):
        calls = []
        def paged_duplicate(region, cursor, agent, shared):
            calls.append(cursor.offset)
            if len(calls) < 4:
                return ExpansionBatch(
                    options=[Option("same-progress", "root", "same")],
                    cursor=SearchCursor("paged", offset=cursor.offset + 1),
                    progress=True,
                )
            return ExpansionBatch(
                cursor=SearchCursor("paged", offset=cursor.offset + 1),
                exhausted=True,
                progress=True,
            )
        ledger, coord, engine = self.provider_engine({"paged": paged_duplicate}, zero_yield_patience=2)
        report = engine.run()
        self.assertEqual(len(calls), 4)
        self.assertEqual(report.stop_reason, "expansion_routes_exhausted")
        self.assertEqual(coord.expansion_report()["root::paged"]["consecutive_zero"], 0)

    def test_three_sources_are_fair_and_errors_are_not_zero_yield(self):
        calls = []
        def source(pid):
            def provider(region, cursor, agent, shared):
                calls.append(pid)
                if pid == "a":
                    raise OSError("offline")
                return ExpansionBatch(exhausted=True)
            return provider
        ledger, coord, engine = self.provider_engine({p: source(p) for p in "abc"})
        report = engine.run()
        self.assertEqual(calls, ["a", "b", "c", "a"])
        stats = coord.expansion_report()["root::a"]
        self.assertEqual(stats["errors"], 2)
        self.assertEqual(stats["consecutive_zero"], 0)
        self.assertFalse(stats["exhausted"])
        self.assertEqual(report.stop_reason, "expansion_routes_paused")
        self.assertFalse(ledger.options)

    def test_provider_rounds_give_each_route_a_turn_before_repeating(self):
        ledger = self.make_ledger(bounded=False)
        coordinator = SwarmCoordinator(
            ledger,
            [AgentState(f"agent-{index}") for index in range(6)],
        )
        provider_ids = [f"source-{index}" for index in range(7)]

        def provider_factory(provider_id):
            def provider(region, cursor, agent, shared):
                return ExpansionBatch(
                    cursor=SearchCursor(
                        provider_id, mode="page", offset=cursor.offset + 1
                    ),
                    progress=True,
                )
            return provider

        providers = {provider_id: provider_factory(provider_id) for provider_id in provider_ids}
        engine = SwarmSearchEngine(
            ledger,
            {},
            lambda option, goal: Observation(False, [], 0.0),
            coordinator,
            providers=providers,
            provider_map={"root": provider_ids},
            expansion_only=True,
            max_rounds=20,
            max_steps=1000,
            max_expansions=120,
            zero_yield_patience=100,
        )

        report = engine.run()

        attempts = [
            report.expansion_stats[f"root::{provider_id}"]["attempts"]
            for provider_id in provider_ids
        ]
        self.assertEqual(sum(attempts), 120)
        self.assertLessEqual(max(attempts) - min(attempts), 1)

    def test_provider_yield_weight_changes_allocation_only_slightly(self):
        ledger = self.make_ledger(bounded=False)
        coordinator = SwarmCoordinator(
            ledger,
            [AgentState("agent-a"), AgentState("agent-b")],
        )
        provider_ids = ["productive", "quiet-a", "quiet-b"]
        calls = {provider_id: 0 for provider_id in provider_ids}

        def provider_factory(provider_id):
            def provider(region, cursor, agent, shared):
                calls[provider_id] += 1
                options = []
                if provider_id == "productive":
                    options.append(Option(
                        f"productive-{calls[provider_id]}",
                        region.region_id,
                        "new source",
                    ))
                return ExpansionBatch(
                    options=options,
                    cursor=SearchCursor(
                        provider_id, mode="page", offset=cursor.offset + 1
                    ),
                    progress=True,
                )
            return provider

        providers = {provider_id: provider_factory(provider_id) for provider_id in provider_ids}
        engine = SwarmSearchEngine(
            ledger,
            {},
            lambda option, goal: Observation(False, [], 0.0),
            coordinator,
            providers=providers,
            provider_map={"root": provider_ids},
            expansion_only=True,
            max_rounds=30,
            max_steps=1000,
            max_expansions=60,
            zero_yield_patience=100,
        )

        report = engine.run()

        attempts = {
            provider_id: report.expansion_stats[f"root::{provider_id}"]["attempts"]
            for provider_id in provider_ids
        }
        self.assertGreater(attempts["productive"], attempts["quiet-a"])
        self.assertGreater(attempts["productive"], attempts["quiet-b"])
        self.assertLessEqual(max(attempts.values()) / min(attempts.values()), 1.3)
        weights = [
            route["allocation_weight"]
            for route in report.fairness["routes"].values()
        ]
        self.assertTrue(all(0.9 <= weight <= 1.1 for weight in weights))

    def test_empty_pages_preserve_cursor_and_expansion_budget(self):
        def provider(region, cursor, agent, shared):
            return ExpansionBatch(cursor=SearchCursor("pages", offset=cursor.offset + 100))
        ledger, coord, engine = self.provider_engine({"pages": provider}, max_expansions=2)
        report = engine.run()
        self.assertEqual(report.stop_reason, "expansion_budget_exhausted")
        self.assertEqual(report.steps, 0)
        self.assertEqual(coord.provider_cursors["root::pages"].offset, 200)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            coord.save(path)
            restored = SwarmCoordinator.load(path, ledger)
        self.assertEqual(restored.expansion_report(), coord.expansion_report())
        self.assertFalse(restored.providers)

    def test_batch_accounts_for_examined_rows_and_depth_truncation(self):
        ledger = self.make_ledger(bounded=False)
        coord = self.make_coordinator(ledger)
        coord.register_provider("bounded", lambda *args: ExpansionBatch(
            options=[Option("new", "root", "new")], examined=10, matched=4,
            filtered=6, duplicates=3, truncated=True,
        ))
        coord.attach_provider("root", "bounded")
        result = coord.expand_region("scout-a", "root")
        coord.record_expansion_gain("root", result[0], novel=1, duplicates=result[1].duplicates)
        stats = coord.expansion_report()["root::bounded"]
        self.assertEqual((stats["examined"], stats["matched"], stats["filtered"]), (10, 4, 6))
        self.assertEqual(stats["duplicates"], 3)
        self.assertTrue(stats["truncated"])
        self.assertFalse(stats["exhausted"])
        self.assertTrue(stats["paused"])

    def test_expansion_only_keeps_candidates_frontier_and_never_calls_executor(self):
        ledger = self.make_ledger(bounded=False)
        coord = self.make_coordinator(ledger)
        def provider(region, cursor, agent, shared):
            return ExpansionBatch(options=[Option("candidate", "root", "candidate")], exhausted=True)
        engine = SwarmSearchEngine(ledger, {},
            lambda *args: (_ for _ in ()).throw(AssertionError("executor must not run")), coord,
            providers={"source": provider}, provider_map={"root": ["source"]},
            expansion_only=True, max_expansions=4)
        report = engine.run()
        self.assertEqual(report.steps, 0)
        self.assertEqual(report.stop_reason, "expansion_routes_exhausted")
        self.assertEqual(ledger.status["candidate"], "frontier")

    def test_wrong_provider_cursor_is_rejected(self):
        _, _, engine = self.provider_engine({"a": lambda *a: ExpansionBatch(cursor=SearchCursor("b"))})
        with self.assertRaises(ValueError):
            engine.run()

    def test_disconnected_region_has_independent_expansion_entry(self):
        ledger, coord, engine = self.provider_engine({"a": lambda *args: ExpansionBatch(exhausted=True)})
        ledger.add_component(DomainComponent("island", "Island", bounded=False))
        coord.sync_regions()
        coord.register_provider("island-source", lambda *args: ExpansionBatch(
            options=[Option("island-result", "island", "island result")], exhausted=True))
        coord.attach_provider("island", "island-source")
        engine.run()
        self.assertIn("island-result", ledger.options)
        self.assertNotIn("island", ledger.reachable_components())
        self.assertEqual(coord.expansion_report()["island::island-source"]["attempts"], 1)

    def test_bounded_generator_is_not_finished_after_an_empty_nonfinal_page(self):
        ledger = self.make_ledger()
        coord = self.make_coordinator(ledger)
        calls = []
        def generator(component, start, count):
            calls.append(start)
            if len(calls) == 1:
                return CandidateBatch([], exhausted=False)
            return CandidateBatch([Option("late", "root", "late")], exhausted=True)
        report = SwarmSearchEngine(ledger, {"root": generator},
            lambda *args: Observation(True, ["fact"], 0.95), coord,
            max_rounds=3, max_steps=3).run()
        self.assertIn("late", ledger.options)
        self.assertEqual(report.stop_reason, "all_obligations_verified")

    def test_provider_new_component_survives_review_and_inherits_routes(self):
        def provider(region, cursor, agent, shared):
            return ExpansionBatch(options=[Option("remote-result", "remote", "remote")], exhausted=True)
        ledger, coord, engine = self.provider_engine({"source": provider}, max_expansions=2,
            proposal_reviewer=lambda *args: (True, 0.95, "independently checked", ["review-source"]))
        engine.run()
        self.assertIn("remote-result", ledger.options)
        self.assertEqual(coord.region_providers["remote"], ["source"])
        self.assertIn("remote::source", coord.expansion_report())

    def test_search_strategy_proposal_attaches_registered_provider_after_review(self):
        self.assertIn("new_search_strategy", DISCOVERY_INPUT_SCHEMA["properties"]["kind"]["enum"])
        ledger = self.make_ledger()
        coord = self.make_coordinator(ledger)
        coord.register_provider("alternate", lambda *args: ExpansionBatch(exhausted=True))
        item = {"proposal_id": "route-proposal", "kind": "new_search_strategy",
                "title": "Use alternate index", "region_id": "root",
                "payload": {"provider_id": "alternate", "region_id": "root"},
                "evidence_refs": ["route-doc"], "confidence": 0.95}
        coord.submit_discovery("scout-a", item)
        coord.review_proposal("route-proposal", "scout-b", approve=True,
                              evidence_strength=0.95, evidence_refs=["independent-route-doc"])
        self.assertEqual(coord.region_providers["root"], ["alternate"])
        self.assertGreater(coord.domain_version, 1)

    def test_repeated_submission_does_not_substitute_for_evidence_review(self):
        coordinator = self.make_coordinator(self.make_ledger())
        item = {"proposal_id": "needs-review", "kind": "new_alias", "title": "WENO variant",
                "region_id": "root", "payload": {"alias": "WENO-X"},
                "evidence_refs": ["source-a"], "confidence": 0.95}
        coordinator.submit_discovery("scout-a", item)
        coordinator.submit_discovery("scout-b", item)
        self.assertFalse(coordinator.commit_ready())
        with self.assertRaises(ValueError):
            coordinator.review_proposal("needs-review", "scout-b", approve=True,
                                         evidence_strength=0.99, evidence_refs=["source-a"])
        self.assertFalse(coordinator.commit_ready())


if __name__ == "__main__":
    unittest.main()
