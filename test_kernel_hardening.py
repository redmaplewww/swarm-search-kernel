"""Regression suite for P0-P3 kernel hardening, dual-field stigmergy, and open-space traversal."""

from __future__ import annotations

import json
from pathlib import Path

from search_domain import (
    AgentState,
    DomainComponent,
    ExpansionBatch,
    Observation,
    Option,
    ProviderRegistry,
    SearchCursor,
    SearchLedger,
    SearchRequest,
    SwarmCoordinator,
    initialize_search,
    vectorize_goal,
)
from search_domain.campaign import start
from search_domain.traversal_boundary import boundary_status, record_evidence, record_search
from search_domain.workflow import ActiveWorkflow, check, control
import visualizer_server


def _traversal_cfg(**overrides):
    base = {
        "mode": "active",
        "strategy": "traversal",
        "source_mode": "fixture",
        "goal": "atomistic metal fracture crack dislocation",
        "agents": 3,
        "request_budget": 12,
        "read_budget": 20,
        "expansion_budget": 12,
        "review_budget": 19,
        "tool_budget": 64,
        "step_size": 1,
        "density": 3,
        "precision": 0.5,
        "pheromone_strength": 1.0,
        "evaporation": 0.1,
        "ai_search_decisions": False,
        "routes": [{"id": "host-fixture", "facet": "topic", "queries": ["origin fracture query"]}],
    }
    base.update(overrides)
    return base


def test_negative_top_score_never_crashes_choose_move():
    registry = ProviderRegistry()

    def make_provider(plan):
        def provider(region, cursor, agent, coord):
            if cursor.offset > 0:
                return ExpansionBatch(cursor=cursor, exhausted=True)
            options = [
                Option(
                    f"heavy-{i}",
                    region.region_id,
                    f"High cost candidate {i}",
                    expected_gain=0.05,
                    uncertainty=0.05,
                    cost=8.0,
                    risk=1.0,
                    evidence_refs=[f"https://example.test/heavy/{i}"],
                )
                for i in range(10)
            ]
            return ExpansionBatch(
                options=options,
                cursor=SearchCursor("heavy", offset=10),
                exhausted=True,
            )
        return provider

    registry.register("heavy", make_provider)
    session = initialize_search(
        SearchRequest(
            "survive negative scores",
            obligations=("ev",),
            provider_ids=("heavy",),
            agent_count=2,
            max_steps=8,
            max_rounds=6,
            seed=42,
        ),
        registry=registry,
        executor=lambda opt, goal: Observation(False, [], 0.0, evidence_refs=opt.evidence_refs),
    )
    # Force low energy and high exploration rate so every candidate score is negative.
    for agent in session.coordinator.agents.values():
        agent.energy = 0.0
        agent.exploration_rate = 0.95
        agent.local_memory.extend(f"High cost candidate {i}" for i in range(10))
    for i in range(10):
        session.coordinator.deposit_inhibition(f"heavy-{i}", 4.0)
    report = session.run()
    assert report.steps == 8


def test_metabolic_energy_recovery_and_fatigue_relocation():
    goal = vectorize_goal("explore metabolic swarm", ["ev"])
    ledger = SearchLedger(goal, [DomainComponent("root", "Root", bounded=False)])
    coord = SwarmCoordinator(ledger, [AgentState("a1", role="forager", energy=0.20)])
    # Fruitless steps trigger metabolic reset rather than permanent zero energy.
    opt1 = Option("m1", "root", "Dry option 1", cost=1.5)
    ledger.add_option(opt1)
    coord.move("a1", opt1)
    coord.observe("a1", Observation(False, [], 0.0))
    assert coord.agents["a1"].metabolic_resets == 1
    assert coord.agents["a1"].energy == 0.85

    # Fruitful observation replenishes energy cleanly up to cap 1.0.
    opt2 = Option("m2", "root", "Rich option 2", cost=1.0)
    ledger.add_option(opt2)
    coord.move("a1", opt2)
    before = coord.agents["a1"].energy
    coord.observe("a1", Observation(True, ["ev"], 0.90))
    assert coord.agents["a1"].energy > before


def test_challenging_review_never_promotes_weak_proposal():
    goal = vectorize_goal("consensus safety", ["ev"])
    ledger = SearchLedger(goal, [DomainComponent("root", "Root", bounded=False)])
    coord = SwarmCoordinator(
        ledger,
        [AgentState("a1"), AgentState("a2"), AgentState("a3")],
        min_support=2,
        consensus_threshold=0.70,
    )
    prop = coord.submit_discovery(
        "a1",
        {
            "proposal_id": "weak-prop",
            "kind": "new_domain",
            "title": "dubious subspace",
            "confidence": 0.30,
            "evidence_refs": ["https://example.test/1"],
        },
    )
    coord.review_proposal(
        "weak-prop",
        "a2",
        approve=True,
        evidence_strength=0.40,
        note="weak support",
        evidence_refs=["https://example.test/2"],
    )
    assert prop.status == "reviewing"
    assert prop.confidence == 0.40

    coord.review_proposal(
        "weak-prop",
        "a3",
        approve=False,
        evidence_strength=0.95,
        note="strong independent refutation",
        evidence_refs=["https://example.test/3"],
    )
    assert prop.status == "challenged"
    assert prop.confidence == 0.40
    assert "dubious subspace" not in [c.label for c in ledger.components.values()]


def test_generic_titles_do_not_collide_and_grammar_versions_separate():
    goal = vectorize_goal("collect repository docs", ["ev"])
    ledger = SearchLedger(goal, [DomainComponent("root", "Root", bounded=False)])
    readme_a = Option(
        "repo-a",
        "root",
        "README.md",
        evidence_refs=["https://github.com/org-a/kernel/blob/main/README.md"],
    )
    readme_b = Option(
        "repo-b",
        "root",
        "README.md",
        evidence_refs=["https://github.com/org-b/solver/blob/main/README.md"],
    )
    assert ledger.add_option(readme_a)
    assert ledger.add_option(readme_b)
    assert len(ledger.options) == 2

    v1 = Option("gen-v1", "root", "Multi word specific candidate title", grammar_version=1)
    v2 = Option("gen-v2", "root", "Multi word specific candidate title", grammar_version=2)
    assert v1.signature != v2.signature
    assert ledger.add_option(v1)
    assert ledger.add_option(v2)


def test_control_budget_preserves_review_and_fairness_policy(tmp_path: Path):
    start(tmp_path, _traversal_cfg(review_budget=19, request_budget=8))
    wf = ActiveWorkflow(tmp_path)
    try:
        wf.coordinator.budget.policy = type(wf.coordinator.budget.policy)(
            review_budget=19,
            request_budget=8,
            fairness_window=24,
            max_starvation_rounds=11,
        )
        with wf.store.transaction():
            wf.commit()
    finally:
        wf.close()

    control(tmp_path, budgets={"request_budget": 25})
    wf2 = ActiveWorkflow(tmp_path)
    try:
        pol = wf2.coordinator.budget.policy
        assert pol.request_budget == 25
        assert pol.review_budget == 19
        assert pol.fairness_window == 24
        assert pol.max_starvation_rounds == 11
    finally:
        wf2.close()


def test_dual_field_ancestor_pheromone_and_lexical_alignment():
    reg = ProviderRegistry()
    reg.register("noop", lambda plan: lambda *args: ExpansionBatch(exhausted=True))
    session = initialize_search(
        SearchRequest(
            "atomistic dislocation crack tip propagation in nickel",
            obligations=("dislocation emission verified",),
            provider_ids=("noop",),
            agent_count=2,
        ),
        registry=reg,
        executor=lambda o, g: Observation(True, [], 0.9),
    )
    coord = session.coordinator
    ledger = session.ledger
    assert coord.ledger.goal.intent_vector

    # Lexical alignment distinguishes relevant titles even when option.vector is empty.
    aligned = Option("aligned", "root", "Dislocation emission at crack tip in nickel", expected_gain=0.5)
    unrelated = Option("unrelated", "root", "Quarterly retail bakery revenue forecast", expected_gain=0.5)
    ledger.add_option(aligned)
    ledger.add_option(unrelated)
    agent = next(iter(coord.agents.values()))
    assert coord._score(agent, aligned) > coord._score(agent, unrelated)

    # 3-hop ancestor pheromone backpropagation guides descendants down verified corridors.
    n1 = Option("g1", "root", "Chain 1")
    n2 = Option("g2", "root", "Chain 2", parent_id="g1")
    n3 = Option("g3", "root", "Chain 3", parent_id="g2")
    leaf_good = Option("leaf-good", "root", "Candidate leaf", parent_id="g3", expected_gain=0.5)
    leaf_cold = Option("leaf-cold", "root", "Candidate leaf", parent_id=None, expected_gain=0.5)
    for item in (n1, n2, n3, leaf_good, leaf_cold):
        ledger.add_option(item)
    coord.move(agent.agent_id, n3)
    coord.observe(agent.agent_id, Observation(True, ["dislocation emission verified"], 1.0))
    assert coord.pheromone.get("g2", 0.0) > 0.0
    assert coord.pheromone.get("g1", 0.0) > 0.0
    assert coord._score(agent, leaf_good) > coord._score(agent, leaf_cold)


def test_traversal_prioritizes_high_relevance_and_rewarded_corridor(tmp_path: Path):
    start(tmp_path, _traversal_cfg(continuous_traversal=True))
    wf = ActiveWorkflow(tmp_path)
    try:
        with wf.store.transaction():
            origin_act, _ = wf.traversal.choose(wf._eligible(host_available=True))
            wf.store.completed(origin_act, {"results": []})
            wf.traversal.finish(origin_act)

            # Enqueue low-relevance tangent first (lower seq) and high-relevance core topic second.
            wf.traversal.search(
                "marginal tangent topic",
                "host-fixture",
                "root",
                parent=origin_act["action_id"],
                relevance=0.51,
                title="Marginal 0.51",
            )
            high_act = wf.traversal.search(
                "crack tip dislocation nucleation",
                "host-fixture",
                "root",
                parent=origin_act["action_id"],
                relevance=0.98,
                title="Core 0.98",
            )
            chosen, _ = wf.traversal.choose(wf._eligible(host_available=True))
            assert chosen["action_id"] == high_act
            dec = chosen["payload"]["routing_decision"]["selected"]
            assert dec["components"]["relevance"] > 0.5

            # Reinforcing parent corridor boosts child attraction component.
            high_node_id = chosen["payload"]["node_id"]
            wf.traversal.deposit_reward(high_node_id, 1.2)
            child_act = wf.traversal.search(
                "twin boundary dislocation interaction",
                "host-fixture",
                "root",
                parent=high_act,
                relevance=0.90,
                title="Child 0.90",
            )
            wf.traversal.data["wave"] = 3
            child_node = wf.traversal.nodes[
                next(a for a in wf.store.actions() if a["action_id"] == child_act)["payload"]["node_id"]
            ]
            assert wf.traversal.ancestor_reward_trail(child_node) > 0.5
    finally:
        wf.close()


def test_inner_backlog_read_does_not_reset_outer_boundary_and_narrow_branch_converges(tmp_path: Path):
    start(tmp_path, _traversal_cfg(continuous_traversal=True))
    wf = ActiveWorkflow(tmp_path)
    try:
        with wf.store.transaction():
            origin_act, _ = wf.traversal.choose(wf._eligible(host_available=True))
            wf.store.completed(origin_act, {"results": []})
            wf.traversal.finish(origin_act)

            # Single-branch narrow campaign: D1 inner source vs D2 outer search window.
            d1_topic = wf.traversal.add("topic", "d1 branch", "D1 Branch", "origin", "nearby_topic", 0.9)
            inner_src = wf.traversal.add("source", "https://fixture.test/inner-d1", "Inner Paper", d1_topic, "search_result", 0.9)
            d2_outer = wf.traversal.add("topic", "d2 outer", "D2 Outer", d1_topic, "nearby_topic", 0.9)
            outer_src = wf.traversal.add("source", "https://fixture.test/outer-d2", "Outer Paper", d2_outer, "search_result", 0.9)

            for i in range(120):
                fake_outer = {
                    "action_id": f"outer-{i:04d}",
                    "payload": {
                        "node_id": d2_outer,
                        "routing_decision": {"coverage_lane": "outer"},
                    },
                }
                record_search(wf, fake_outer, {"query": f"outer probe {i}"}, set())

            status_before = boundary_status(wf)
            assert status_before["stage"] == "audit_due"
            assert status_before["low_streak"] == 3

            # Reading an older inner-shell source (D1 topic -> source depth 2, topic_depth 1 < outer depth 2) preserves streak!
            record_evidence(wf, node_id=inner_src, work_id="work:inner-1")
            status_after_inner = boundary_status(wf)
            assert status_after_inner["stage"] == "audit_due"
            assert status_after_inner["low_streak"] == 3
            assert status_after_inner["inner_evidence"] == 1

            # Reading a genuine outer-frontier source (D2 topic -> source depth 3, topic_depth 2 >= 2) resets streak!
            record_evidence(wf, node_id=outer_src, work_id="work:outer-1")
            status_after_outer = boundary_status(wf)
            assert status_after_outer["stage"] == "sampling"
            assert status_after_outer["low_streak"] == 0
    finally:
        wf.close()


def test_batch_mutation_and_lru_replay_cache(tmp_path: Path):
    run_a = tmp_path / "run_a"
    run_b = tmp_path / "run_b"
    start(run_a, _traversal_cfg())
    start(run_b, _traversal_cfg(goal="second campaign"))

    wf = ActiveWorkflow(run_a)
    try:
        with wf.store.transaction():
            with wf.traversal.batch_mutation():
                a = wf.traversal.add("topic", "topic a", "A", "origin", "nearby_topic", 0.8)
                b = wf.traversal.add("topic", "topic b", "B", a, "nearby_topic", 0.8)
                c = wf.traversal.add("topic", "topic c", "C", b, "nearby_topic", 0.8)
                # Add shortcut edge from origin -> c inside batch
                wf.traversal.add("topic", "topic c", "C", "origin", "shortcut", 0.8)
            assert wf.traversal.nodes[c]["depth"] == 1
            assert wf.traversal.errors() == []
            wf.commit()
    finally:
        wf.close()
    assert check(run_a)["ok"]

    visualizer_server.REPLAY_CACHE.clear()
    trace_a = visualizer_server.replay_trace(run_a)
    trace_b = visualizer_server.replay_trace(run_b)
    assert trace_a["encoding"] == "shared-sections-v1"
    assert trace_b["encoding"] == "shared-sections-v1"
    assert len(visualizer_server.REPLAY_CACHE) == 2
    assert visualizer_server.replay_trace(run_a) is trace_a
