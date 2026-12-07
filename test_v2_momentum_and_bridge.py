"""Suite B: deterministic mechanism and anti-cheat tests for kernel v2.

Each test exercises one documented invariant of the v2 momentum/bridge work
packages.  All fixtures are local and deterministic: no network access, no model
calls, and every verbatim reading receipt is a real file inside the campaign.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from search_domain import traversal_boundary as boundary
from search_domain.campaign import pending_requests, start
from search_domain.host_provider import HostSearchMailbox
from search_domain.isolated_host import PLAN, pending as pending_isolated, prepare
from search_domain.models import Option
from search_domain.traversal import (
    HORIZON_MIN_RELEVANCE,
    contains_forbidden_anchor,
    extract_forbidden_anchors,
    query_key,
)
from search_domain.workflow import ActiveWorkflow, advance, check, resolve_agent_roles
from test_traversal import settings


def config(**overrides):
    base = settings(
        agents=4,
        continuous_traversal=True,
        request_budget=50,
        read_budget=60,
        expansion_budget=40,
        tool_budget=400,
        max_pending=8,
        density=3,
        precision=0.4,
        ai_search_decisions=False,
    )
    base.update(overrides)
    return base


def action_by_id(workflow, action_id):
    return next(action for action in workflow.store.actions() if action["action_id"] == action_id)


def occupy(workflow, agent_ids, node_id="origin"):
    """Reserve walkers through real waiting_external leases (no private shortcuts)."""
    leases = {action["payload"].get("agent_id"): action["action_id"]
              for action in workflow.store.actions(("waiting_external",))}
    for index, agent_id in enumerate(agent_ids):
        if agent_id in leases:
            continue
        lease = workflow.store.enqueue(
            "search", {"node_id": node_id, "agent_id": agent_id, "query": f"lease {index} {agent_id}"},
            identity=[agent_id, "occupancy-lease"])
        workflow.store.update(lease, "waiting_external")
        leases[agent_id] = lease
    return leases


def free_workers(workflow, agent_ids=None):
    """Release any residual dispatch lease so the named walkers are genuinely idle."""
    released = {}
    for action in workflow.store.actions(("waiting_external",)):
        agent_id = action["payload"].get("agent_id")
        if agent_ids is None or agent_id in agent_ids:
            workflow.store.update(action["action_id"], "superseded")
            released[agent_id] = action["action_id"]
    return released


def grounded_review(workflow, uri, *, work_id, excerpt, zone="core", horizon_root=None,
                    option_id=None, relevance=.9):
    """Write a genuinely grounded review backed by a real saved open receipt."""
    directory = workflow.directory
    path = directory / "raw" / f"{hashlib.sha256(uri.encode()).hexdigest()[:16]}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"protocol": "isolated-native-web-v1",
                                "text": f'Source: open({{"ref_id":"{uri}"}})\nL1: {excerpt}'}),
                    encoding="utf-8")
    review = {"decision": "relevant", "evidence_level": "abstract", "facets": ["topic"],
              "rationale": "verbatim mechanism evidence", "source_excerpt": excerpt,
              "read_ref": path.relative_to(directory).as_posix(), "work_id": work_id,
              "relevance": relevance, "zone": zone}
    if horizon_root:
        review["horizon_root"] = horizon_root
    workflow.state["reviews"][uri] = review
    workflow.state["sources"].setdefault(uri, {"url": uri, "title": uri, "queries": [], "providers": []})
    if option_id and option_id not in workflow.ledger.options:
        workflow.ledger.add_option(Option(option_id, "root", f"anchor {work_id} {uri}",
                                          evidence_refs=[uri]))
    return review


def horizon_pod(workflow, *, external_query="symplectic variational integrator for Hamiltonian systems",
                external_url="https://external.invalid/ext-symplectic", work_id="work-ext-1",
                source_node=None):
    """Build a real quarantine pod: leap -> hop-1 search -> hop-2 external source."""
    graph = workflow.traversal
    core_node = graph.add("topic", "bottleneck core branch", "Bottleneck", "origin", "nearby_topic", .9)
    core_uri = "https://fixture.invalid/core-anchor"
    core_source = source_node or graph.add("source", core_uri, "Core Anchor", core_node, "search_result", .95)
    grounded_review(workflow, core_uri, work_id="work-core-1",
                    excerpt="The core residual loss balances PDE constraints against the data term.",
                    option_id="opt-core")
    leap = graph.leap_expand(core_node, trigger="test", extra={
        "source_node_id": core_source, "source_url": core_uri,
        "external_domain": "symplectic geometric integration",
        "structural_mechanism": "exact preservation of a geometric invariant",
        "isomorphism_claim": external_query})
    graph.expanded(action_by_id(workflow, leap), {
        "rationale": "externally analogous structure",
        "has_more": False,
        "neighbors": [{"title": "Symplectic integrators", "query": external_query, "relevance": .7}]})
    topic = next(node for node in graph.nodes.values() if node.get("query") == external_query)
    hop1 = next(action for action in workflow.store.actions(("pending",))
                if action["kind"] == "search" and action["payload"]["node_id"] == topic["id"])
    graph.horizon_sources(hop1, {
        "results": [{"url": external_url, "title": "External Work", "relevance": .8,
                     "selection": "read", "work_id": work_id}],
        "neighbors": [{"title": "Frozen deepening", "query": "thawed variational splitting follow-up",
                       "relevance": .8}],
        "links": [{"url": "https://external.invalid/cited-work", "title": "Cited Work"}]},
        topic["id"])
    read = next(action for action in workflow.store.actions(("pending",))
                if action["kind"] == "read"
                and graph.nodes[action["payload"]["node_id"]].get("horizon_root") == topic["id"])
    grounded_review(workflow, external_url, work_id=work_id,
                    excerpt="Exponential map integrators preserve the symplectic two-form exactly.",
                    zone="speculative_horizon", horizon_root=topic["id"], option_id=f"opt-{work_id}")
    graph.nodes[read["payload"]["node_id"]]["work_id"] = work_id
    workflow.commit()
    return {"root": topic["id"], "core_node": core_node, "core_source": core_source,
            "core_uri": core_uri, "external_uri": external_url, "read": read,
            "work_id": work_id}


def finish_pod_read(workflow, pod, *, neighbors=(), links=()):
    """Submit the hop-2 read response exactly like the host would, then advance."""
    read = action_by_id(workflow, pod["read"]["action_id"])
    if not workflow.mailbox._path("requests", read["action_id"]).is_file():
        try:
            workflow.mailbox.prepare(workflow.request(read))
        except Exception as exc:  # HostSearchPending is the expected control flow
            if type(exc).__name__ != "HostSearchPending":
                raise
    review = dict(workflow.state["reviews"][pod["external_uri"]])
    review.pop("zone", None)
    review.pop("horizon_root", None)
    workflow.mailbox.submit(read["action_id"], {
        "review": review, "neighbors": list(neighbors), "links": list(links),
        "usage": {"tool_calls": 1}})


def mark_pod_read_done(workflow, pod):
    """Close the hop-2 read lease so the pod counts as fully read."""
    read = action_by_id(workflow, pod["read"]["action_id"])
    workflow.store.update(read["action_id"], "superseded")
    workflow.traversal.nodes[read["payload"]["node_id"]]["visits"] = 1
    return read


def pending_verifications(workflow):
    return [action for action in workflow.store.actions(("pending", "waiting_external"))
            if action["kind"] == "verify_bridge"]


# --------------------------------------------------------------------------- T01
def test_t01_role_quota_assembly_and_backward_compat(tmp_path):
    assert resolve_agent_roles(8) == ("forager", "forager", "forager", "scout", "scout",
                                      "auditor", "auditor", "bridge")
    for count in (4, 6, 12):
        roles = resolve_agent_roles(count)
        assert len(roles) == count
        assert set(roles) == {"forager", "scout", "auditor", "bridge"}
    assert resolve_agent_roles(6, ["auditor", "scout"]) == (
        "auditor", "scout", "auditor", "scout", "auditor", "scout")
    assert resolve_agent_roles(3) == ("forager", "scout", "auditor")

    start(tmp_path, config(agents=8))
    workflow = ActiveWorkflow(tmp_path)
    try:
        roles = [agent.role for agent in workflow.coordinator.agents.values()]
        assert roles == ["forager", "forager", "forager", "scout", "scout",
                         "auditor", "auditor", "bridge"]
        workers = workflow.traversal.data["workers"]
        assert workers["agent-1"]["role"] == "forager"
        assert workers["agent-1"]["mode"] == "DEEPEN"
        assert workers["agent-1"]["active_branch"] == "origin"
        assert workers["agent-2"]["mode"] == "DEEPEN"
        assert workers["agent-8"]["role"] == "bridge"
        assert workers["agent-8"]["mode"] == "LEAP"
        assert workers["agent-6"]["mode"] == "PATROL"
        with workflow.store.transaction():
            for worker in workers.values():
                worker.pop("mode", None)
                worker.pop("active_branch", None)
                worker.pop("branch_stagnation", None)
                worker.pop("pending_anchor_parent", None)
            workflow.commit()
    finally:
        workflow.close()

    resumed = ActiveWorkflow(tmp_path)
    try:
        for worker in resumed.traversal.data["workers"].values():
            assert worker["mode"] in {"DEEPEN", "LEAP", "PATROL"}
            assert worker["active_branch"] == "origin"
            assert worker["branch_stagnation"] == 0
            assert worker["pending_anchor_parent"] is None
        assert resumed.traversal.data["branch_stats"] == {}
    finally:
        resumed.close()


# --------------------------------------------------------------------------- T02
def test_t02_forager_monotonic_deepening_immune_to_oldest_hijack(tmp_path):
    start(tmp_path, config(continuous_traversal=False, agents=4))
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            graph.data["wave"] = 6
            seed = graph.data["queries"]["origin topic "][1]
            shallow_action = graph.search("shallow backlog query", "host-fixture", "root",
                                          parent=seed, relevance=.9, title="Shallow backlog")
            shallow_node = graph.data["tasks"][shallow_action]
            assert graph.nodes[shallow_node]["depth"] == 1
            chain = [shallow_node]
            for depth in range(2, 6):
                chain.append(graph.add("topic", f"stream depth {depth}", f"Stream D{depth}",
                                       chain[-1], "nearby_topic", .9))
            deep_node = chain[-1]
            assert graph.nodes[deep_node]["depth"] == 5
            deep_action = graph.expand(deep_node)
            worker = graph.data["workers"]["agent-1"]
            assert worker["role"] == "forager"
            worker["node"] = chain[3]
            assert graph.nodes[chain[3]]["depth"] == 4
            worker["mode"] = "DEEPEN"
            worker["active_branch"] = graph.nodes[shallow_node]["branch"]
            free_workers(workflow)
            leases = occupy(workflow, ["agent-2", "agent-3", "agent-4"])
            workflow.commit()

        eligible = [action_by_id(workflow, shallow_action), action_by_id(workflow, deep_action)]
        picks = []
        for counter in range(6):
            workflow.store.put("traversal_selection_count", counter)
            chosen, _ = graph.choose(eligible)
            assert chosen is not None
            picks.append((chosen["payload"]["node_id"], chosen["payload"]["agent_id"],
                          chosen["payload"]["routing_decision"]["coverage_guard"]))
        # The deep forager is never teleported back to the shallow D1 gap.
        assert all(node == deep_node for node, _, _ in picks)
        assert all(agent == "agent-1" for _, agent, _ in picks)
        assert graph.nodes[deep_node]["depth"] >= 4

        # A freed auditor sweeps the shallow backlog on the very next guard beat.
        workflow.store.update(leases["agent-3"], "superseded")  # agent-3 = auditor
        workflow.store.put("traversal_selection_count", 3)
        chosen, _ = graph.choose(eligible)
        assert chosen["payload"]["node_id"] == shallow_node
        assert chosen["payload"]["agent_id"] == "agent-3"
        assert chosen["payload"]["routing_decision"]["coverage_guard"] is True
    finally:
        workflow.close()


# --------------------------------------------------------------------------- T03
def test_t03_lineage_momentum_and_branch_switch_hysteresis(tmp_path):
    start(tmp_path, config(continuous_traversal=False, agents=2))
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            graph.data["wave"] = 4
            branch_alpha = graph.add("topic", "stream alpha", "Stream Alpha", "origin", "nearby_topic", .9)
            branch_beta = graph.add("topic", "circle beta", "Circle Beta", "origin", "nearby_topic", .9)
            node_x = graph.add("topic", "stream alpha detail", "Alpha Detail", branch_alpha, "nearby_topic", .9)
            child_x = graph.add("topic", "stream alpha deeper", "Alpha Deeper", node_x, "nearby_topic", .9)
            node_y = graph.add("topic", "circle beta detail", "Beta Detail", branch_beta, "nearby_topic", .9)
            x_action = graph.expand(child_x)
            y_action = graph.expand(node_y)
            worker = graph.data["workers"]["agent-1"]
            worker["node"] = node_x
            worker["mode"] = "DEEPEN"
            worker["active_branch"] = graph.nodes[branch_alpha]["branch"]
            free_workers(workflow)
            occupy(workflow, ["agent-2"])
            workflow.commit()

        eligible = [action_by_id(workflow, x_action), action_by_id(workflow, y_action)]
        for counter in range(4):
            workflow.store.put("traversal_selection_count", counter)
            chosen, _ = graph.choose(eligible)
            assert chosen["payload"]["node_id"] == child_x
            assert chosen["payload"]["agent_id"] == "agent-1"
            if not chosen["payload"]["routing_decision"]["coverage_guard"]:
                components = chosen["payload"]["routing_decision"]["selected"]["components"]
                assert components["momentum"] == pytest.approx(1.10)
                assert components["distance"] == 0.0
                assert components["hysteresis"] == 0.0
        assert node_y not in graph.data["workers"]["agent-1"]["path"]

        # The cross-centre branch switch alone carries the hysteresis damper.
        workflow.store.put("traversal_selection_count", 0)
        detour, _ = graph.choose([action_by_id(workflow, y_action)])
        assert detour["payload"]["node_id"] == node_y
        components = detour["payload"]["routing_decision"]["selected"]["components"]
        assert components["hysteresis"] == pytest.approx(-1.25)
        assert components["momentum"] == 0.0
    finally:
        workflow.close()


# --------------------------------------------------------------------------- T04
def test_t04_post_search_anchor_read_micro_continuity(tmp_path):
    start(tmp_path, config(continuous_traversal=False, agents=2))
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            graph.data["wave"] = 4
            parent = graph.add("topic", "anchor parent topic", "Anchor Parent", "origin", "nearby_topic", .88)
            parent_node = graph.nodes[parent]
            parent_node["pheromone"] = 1.0  # the parent just ran a search
            parent_node["marked_at"] = graph.data["tick"]
            child = graph.add("source", "https://fixture.invalid/anchor-child", "Anchor Child",
                              parent, "search_result", .92)
            read_id = workflow.store.enqueue("read", {"url": "https://fixture.invalid/anchor-child",
                "region_id": "root", "parent": "anchor", "node_id": child},
                identity=["anchor-child", "read"])
            graph.bind(read_id, child)
            rival = graph.add("topic", "rival elsewhere", "Rival", "origin", "nearby_topic", .92)
            rival_action = graph.expand(rival)
            worker = graph.data["workers"]["agent-1"]
            worker["node"] = parent
            worker["mode"] = "DEEPEN"
            worker["pending_anchor_parent"] = parent
            worker["active_branch"] = graph.nodes[parent]["branch"]
            free_workers(workflow)
            occupy(workflow, ["agent-2"])
            workflow.commit()

        eligible = [action_by_id(workflow, read_id), action_by_id(workflow, rival_action)]
        workflow.store.put("traversal_selection_count", 0)
        chosen, _ = graph.choose(eligible)
        assert chosen["action_id"] == read_id
        components = chosen["payload"]["routing_decision"]["selected"]["components"]
        assert components["momentum"] == pytest.approx(1.10)
        assert components["distance"] == 0.0  # the +1.0 parent inhibition cannot evict the child

        with workflow.store.transaction():
            graph = workflow.traversal
            worker = graph.data["workers"]["agent-1"]
            sibling = graph.add("source", "https://fixture.invalid/sibling-anchor", "Sibling", parent,
                                "search_result", .92)
            sibling_read = workflow.store.enqueue("read", {"url": "https://fixture.invalid/sibling-anchor",
                "region_id": "root", "parent": "anchor", "node_id": sibling},
                identity=["sibling-anchor", "read"])
            graph.bind(sibling_read, sibling)
            worker["node"] = child
            worker["pending_anchor_parent"] = parent
            workflow.commit()
        workflow.store.put("traversal_selection_count", 0)
        chosen, _ = graph.choose([action_by_id(workflow, sibling_read)])
        components = chosen["payload"]["routing_decision"]["selected"]["components"]
        assert chosen["payload"]["node_id"] == sibling
        assert components["momentum"] == pytest.approx(1.10)
        assert components["distance"] == 0.0
    finally:
        workflow.close()


# --------------------------------------------------------------------------- T05
def test_t05_stagnation_triggers_leap_mode_and_deanchored_expand(tmp_path):
    # v4.1 REQ-03 routes branch-stagnation leaps through the shared global
    # cadence gate, so the fixture must open one cadence window.
    start(tmp_path, config(continuous_traversal=False, agents=3, bridge_cadence_actions=1))
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            graph.data["wave"] = 4
            workflow.state["actions_used"] = 1
            chain = [graph.add("topic", "depleted d1", "Depleted D1", "origin", "nearby_topic", .9)]
            for depth in range(2, 4):
                chain.append(graph.add("topic", f"depleted d{depth}", f"Depleted D{depth}",
                                       chain[-1], "nearby_topic", .9))
            bottleneck = chain[-1]
            worker = graph.data["workers"]["agent-1"]
            worker["node"] = bottleneck
            worker["mode"] = "DEEPEN"
            worker["active_branch"] = graph.nodes[chain[0]]["branch"]
            receipts = [{"action_id": f"stagnant-{index}", "kind": "search",
                         "payload": {"node_id": bottleneck, "agent_id": "agent-1"}}
                        for index in (1, 2)]
            workflow.commit()
        stats = graph.record_branch_yield(receipts[0], total_results=10,
                                          duplicate_or_known=9, novel_selected=0)
        assert stats["stagnant_rounds"] == 1
        assert worker["mode"] == "DEEPEN"
        stats = graph.record_branch_yield(receipts[1], total_results=10,
                                          duplicate_or_known=8, novel_selected=0)
        assert stats["stagnant_rounds"] == 2
        assert worker["mode"] == "LEAP"
        assert worker["branch_stagnation"] == 2
        leaps = [action for action in workflow.store.actions(("pending",))
                 if action["kind"] == "expand"
                 and action["payload"].get("expansion_mode") == "deanchored_leap"]
        assert len(leaps) == 1
        assert leaps[0]["payload"]["node_id"] == bottleneck
        assert leaps[0]["payload"]["leap_trigger"] == "branch_stagnation"
        assert leaps[0]["payload"]["forbidden_anchors"]

        with workflow.store.transaction():
            other = graph.add("topic", "other branch", "Other", "origin", "nearby_topic", .9)
            other_action = graph.expand(other)
            free_workers(workflow)
            occupy(workflow, ["agent-2", "agent-3"])
            workflow.commit()
        workflow.store.put("traversal_selection_count", 0)
        chosen, _ = graph.choose([action_by_id(workflow, other_action)])
        components = chosen["payload"]["routing_decision"]["selected"]["components"]
        assert components["hysteresis"] == 0.0
    finally:
        workflow.close()


# --------------------------------------------------------------------------- T06
def test_t06_deanchoring_hard_guard_rejects_core_anchor_terms(tmp_path):
    directory = tmp_path / "explicit"
    start(directory, config(anchor_terms=["pinn", "physics-informed neural"]))
    workflow = ActiveWorkflow(directory)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            core = graph.add("topic", "bottleneck core", "Bottleneck", "origin", "nearby_topic", .9)
            workflow.commit()
        pseudo = graph.leap_expand(core, trigger="test")
        with pytest.raises(ValueError, match="forbidden core domain anchor"):
            graph.expanded(action_by_id(workflow, pseudo), {
                "rationale": "pseudo cross-domain leap",
                "has_more": False,
                "neighbors": [{"title": "Adaptive PINN collocation",
                               "query": "Adaptive PINN collocation for stiff PDEs",
                               "relevance": .8}]})

        genuine = graph.leap_expand(core, trigger="test", extra={
            "source_node_id": core, "source_url": "https://fixture.invalid/core",
            "external_domain": "symplectic geometric integration",
            "structural_mechanism": "energy-preserving time stepping"})
        external_query = "Symplectic Lie-group variational integrator for stiff Hamiltonian systems"
        graph.expanded(action_by_id(workflow, genuine), {
            "rationale": "genuine external mechanism transfer",
            "has_more": False,
            "neighbors": [{"title": "Symplectic Lie-group variational integrator",
                           "query": external_query, "relevance": .7}]})
        node = next(node for node in graph.nodes.values() if node.get("query") == external_query)
        assert node["zone"] == "speculative_horizon"
        assert node["horizon_ttl"] == 2
        assert node["horizon_root"] == node["id"]
        hypothesis = node["bridge_hypothesis"]
        assert hypothesis["source_node_id"] == core
        assert hypothesis["source_url"] == "https://fixture.invalid/core"
        assert hypothesis["external_domain"] == "Symplectic Lie-group variational integrator"
        assert hypothesis["structural_mechanism"]
        assert hypothesis["isomorphism_claim"] == external_query
        assert node["frozen_horizon_candidates"] == {"neighbors": [], "links": [], "queries": [], "sources": []}
        edge = next(edge for edge in graph.data["edges"] if edge["to"] == node["id"])
        assert edge["kind"] == "speculative_leap"
        workflow.commit()
    finally:
        workflow.close()

    # Without explicit anchor_terms the forbidden vocabulary is extracted from goal/routes.
    auto = config(anchor_terms=None,
                  goal="physics-informed neural networks for PDE solutions",
                  routes=[{"id": "host-fixture", "facet": "topic", "queries": [
                      "physics-informed neural network methods inverse problems",
                      "physics-informed neural network training dynamics",
                      "physics-informed neural networks for flows"]}])
    extracted = extract_forbidden_anchors(auto)
    assert extracted
    assert contains_forbidden_anchor("physics-informed neural adaptive collocation sampling", extracted)
    assert contains_forbidden_anchor("Symplectic Lie-group variational integrator", extracted) is None
    directory = tmp_path / "auto"
    start(directory, auto)
    workflow = ActiveWorkflow(directory)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            core = graph.add("topic", "bottleneck core", "Bottleneck", "origin", "nearby_topic", .9)
            leap = graph.leap_expand(core, trigger="test")
            workflow.commit()
        with pytest.raises(ValueError, match="forbidden core domain anchor"):
            graph.expanded(action_by_id(workflow, leap), {
                "rationale": "anchor drift",
                "has_more": False,
                "neighbors": [{"title": "Physics-informed adaptive collocation",
                               "query": "physics-informed neural adaptive collocation sampling",
                               "relevance": .8}]})
    finally:
        workflow.close()


# --------------------------------------------------------------------------- T07
def _horizon_campaign(directory, judge_answer):
    cfg = config(agents=4, ai_search_decisions=True, anchor_terms=["pinn"], max_pending=4)
    start(directory, cfg)
    workflow = ActiveWorkflow(directory)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            graph.data["wave"] = 6
            core = graph.add("topic", "core bottleneck", "Core Bottleneck", "origin", "nearby_topic", .9)
            leap = graph.leap_expand(core, trigger="test")
            graph.expanded(action_by_id(workflow, leap), {
                "rationale": "external transfer", "has_more": False,
                "neighbors": [{"title": "Symplectic integration",
                               "query": "symplectic variational integrator for Hamiltonian systems",
                               "relevance": .7}]})
            workflow.commit()
        advance(directory, export=False)
    finally:
        workflow.close()
    requests = pending_isolated(directory)[0]
    horizon = next(request for request in requests
                   if (request.get("node") or {}).get("zone") == "speculative_horizon")

    def judge(instruction, packet):
        assert instruction == PLAN
        tasks = []
        for task in packet["tasks"]:
            query = (judge_answer if task["id"] == horizon["request_id"]
                     else (task.get("query") or "origin topic"))
            tasks.append({"id": task["id"], "query": query,
                          "query_reason": "fixture plan", "goal_link": "fixture goal"})
        return {"tasks": tasks}

    return horizon, judge, prepare(directory, judge, 3)


def test_t07_isolated_host_plan_preserves_deanchored_purity(tmp_path):
    horizon, _, result = _horizon_campaign(
        tmp_path / "drift", "adaptive PINN collocation sampling")
    assert horizon["request_id"] in result["planning_failures"]
    assert "forbidden core domain anchor" in result["planning_failures"][horizon["request_id"]]
    assert all(action["id"] != horizon["request_id"] for action in result["actions"])
    assert horizon["forbidden_anchors"] == ["pinn"]

    horizon, judge, result = _horizon_campaign(
        tmp_path / "pure", "exponential map integrators for Lie group mechanical systems")
    action = next(action for action in result["actions"] if action["id"] == horizon["request_id"])
    query = action["tool_input"]["system2_search_query"][0]["q"]
    assert query == "exponential map integrators for Lie group mechanical systems"
    assert "pinn" not in query.casefold()
    assert action.get("deanchored") is True

    # The judge packet itself is purified: it carries the probe flag and vocabulary.
    from search_domain.isolated_host import compact_request
    packet = compact_request(horizon)
    assert packet["deanchored_horizon_probe"] is True
    assert packet["forbidden_anchors"] == ["pinn"]
    assert packet["zone"] == "speculative_horizon"


# --------------------------------------------------------------------------- T08
def test_t08_quarantine_ttl2_enforces_zero_hop3_escape(tmp_path):
    start(tmp_path, config(agents=3))
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            graph.data["wave"] = 6
            core = graph.add("topic", "bottleneck core", "Bottleneck", "origin", "nearby_topic", .9)
            leap = graph.leap_expand(core, trigger="test")
            graph.expanded(action_by_id(workflow, leap), {
                "rationale": "two external fields", "has_more": False,
                "neighbors": [
                    {"title": "Symplectic integrators",
                     "query": "symplectic variational integrators for Hamiltonian systems", "relevance": .7},
                    {"title": "Operator duality",
                     "query": "operator duality for adjoint PDE systems", "relevance": .6}]})
            topics = [node for node in graph.nodes.values() if node.get("zone") == "speculative_horizon"]
            assert len(topics) == 2
            assert all(topic["horizon_ttl"] == 2 for topic in topics)
            hop1 = [action for action in workflow.store.actions(("pending",))
                    if action["kind"] == "search"
                    and graph.nodes[action["payload"]["node_id"]].get("zone") == "speculative_horizon"]
            assert len(hop1) == 2
            topic = graph.nodes[hop1[0]["payload"]["node_id"]]
            graph.horizon_sources(hop1[0], {
                "results": [
                    {"url": "https://external.invalid/a", "title": "Ext A", "relevance": .8,
                     "selection": "read", "work_id": "ext-a"},
                    {"url": "https://external.invalid/b", "title": "Ext B", "relevance": .7,
                     "selection": "read", "work_id": "ext-b"},
                    {"url": "https://external.invalid/c", "title": "Ext C", "relevance": .6,
                     "selection": "read", "work_id": "ext-c"}],
                "neighbors": [{"title": "hop three topic", "query": "third hop forbidden topic", "relevance": .9}],
                "links": [{"url": "https://external.invalid/cited", "title": "Cited"}],
                "additional_queries": ["another third hop query"]}, topic["id"])
            root = graph.nodes[topic["horizon_root"]]
            reads = [action for action in workflow.store.actions(("pending",))
                     if action["kind"] == "read"
                     and graph.nodes[action["payload"]["node_id"]].get("horizon_root") == root["id"]]
            assert len(reads) == 2  # no more than two representative works per pod
            assert all(graph.nodes[action["payload"]["node_id"]]["horizon_ttl"] == 1 for action in reads)
            frozen = root["frozen_horizon_candidates"]
            assert any("third hop" in neighbor["query"] for neighbor in frozen["neighbors"])
            assert any("cited" in link["url"] for link in frozen["links"])
            assert "another third hop query" in frozen["queries"]
            # Second-hop endpoint: its neighbours/links are frozen too.
            graph.freeze_horizon(root["id"], neighbors=[
                {"title": "read child", "query": "fourth hop prohibited", "relevance": .9}],
                links=[{"url": "https://external.invalid/ref2", "title": "Ref2"}])
            pod_ids = {node["id"] for node in graph.horizon_pod(root["id"])}
            topic_ids = {topic["id"] for topic in topics}
            deeper_searches = [action for action in workflow.store.actions()
                               if action["kind"] == "search"
                               and action["payload"].get("node_id") in pod_ids
                               and action["payload"]["node_id"] not in topic_ids]
            assert deeper_searches == []
            deeper_expands = [action for action in workflow.store.actions()
                              if action["kind"] == "expand"
                              and action["payload"].get("node_id") in pod_ids]
            assert deeper_expands == []
            assert graph.expand(root["id"]) is None
            assert graph.refine() is False
            assert not any(query_key(query) in graph.data["queries"]
                           for query in frozen["queries"] + ["third hop forbidden topic",
                                                             "fourth hop prohibited"])
            workflow.commit()
    finally:
        workflow.close()


# --------------------------------------------------------------------------- T09
def test_t09_horizon_probes_isolated_from_core_boundary_window(tmp_path):
    start(tmp_path, config(agents=2))
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            graph.data["wave"] = 4
            core = graph.add("topic", "core anchor topic", "Core Anchor", "origin", "nearby_topic", .9)
            leap = graph.leap_expand(core, trigger="test")
            graph.expanded(action_by_id(workflow, leap), {
                "rationale": "external probe", "has_more": False,
                "neighbors": [{"title": "Symplectic integration",
                               "query": "symplectic variational integrator for Hamiltonian systems",
                               "relevance": .7}]})
            horizon = next(action for action in workflow.store.actions(("pending",))
                           if action["kind"] == "search"
                           and graph.nodes[action["payload"]["node_id"]].get("zone") == "speculative_horizon")
            free_workers(workflow)
            occupy(workflow, ["agent-2"])
            workflow.commit()
        chosen, _ = graph.choose([action_by_id(workflow, horizon["action_id"])])
        assert chosen["payload"]["routing_decision"]["coverage_lane"] == "horizon_probe"
        node_id = chosen["payload"]["node_id"]
        for index in range(3):
            probe = {"action_id": f"falsified-probe-{index}",
                     "payload": {"node_id": node_id,
                                 "routing_decision": {"coverage_lane": "horizon_probe"}}}
            boundary.record_search(workflow, probe, {"query": f"external probe {index}"}, set())
        state = workflow.state["boundary"]
        assert state["current"]["searches"] == 0
        assert boundary.boundary_status(workflow)["current_searches"] == 0
        assert all(record["lane"] == "horizon_probe" for record in state["searches"].values())
        root = graph.nodes[node_id].get("horizon_root") or node_id
        workflow._seal_horizon_pod(root, reason="unit_test_falsified")
        assert workflow.state["boundary"]["current"]["searches"] == 0
        assert boundary.boundary_status(workflow)["low_streak"] == 0
    finally:
        workflow.close()


# --------------------------------------------------------------------------- T10
def test_t10_verify_bridge_dual_anchor_positive_commits_domain_and_thaws(tmp_path):
    start(tmp_path, config(agents=8))
    workflow = ActiveWorkflow(tmp_path)
    try:
        domain_before = workflow.coordinator.domain_version
        with workflow.store.transaction():
            graph = workflow.traversal
            graph.data["wave"] = 6
        pod = horizon_pod(workflow)
        finish_pod_read(workflow, pod, neighbors=[
            {"title": "Read neighbour", "query": "read endpoint neighbour query", "relevance": .8}],
            links=[{"url": "https://external.invalid/read-citation", "title": "Read citation"}])
    finally:
        workflow.close()

    # The kernel finishes the read and automatically queues the dual-anchor audit.
    advance(tmp_path, export=False)
    workflow = ActiveWorkflow(tmp_path)
    try:
        queued = pending_verifications(workflow)
        assert queued, "reading the pod must auto-queue verify_bridge"
        action = queued[0]
        payload = action["payload"]
        assert payload["horizon_root"] == pod["root"]
        assert payload["core_evidence"]["work_id"] == "work-core-1"
        assert payload["horizon_evidence"]["work_id"] == "work-ext-1"
        assert payload["core_evidence"]["read_ref"] != payload["horizon_evidence"]["read_ref"]
        frozen = workflow.traversal.nodes[pod["root"]]["frozen_horizon_candidates"]
        assert frozen["neighbors"], "unfrozen deepening candidates must exist before the verdict"
        workflow.mailbox.submit(action["action_id"], {
            "verified": True,
            "intrinsic_link_type": "shared_invariant",
            "scores": {"structural_form": .9, "operator_correspondence": .8,
                       "invariant_conservation": .85, "transferability": .8},
            "rationale": "Both constructions conserve a geometric invariant under the same discrete map.",
            "evidence_refs": [pod["core_uri"], pod["external_uri"]],
            "read_refs": [payload["core_evidence"]["read_ref"],
                          payload["horizon_evidence"]["read_ref"]],
            "usage": {"tool_calls": 0}})
    finally:
        workflow.close()

    advance(tmp_path, export=False)
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        pod_nodes = graph.horizon_pod(pod["root"])
        assert pod_nodes
        assert all(node["zone"] == "bridged_domain" for node in pod_nodes)
        assert graph.review_zone(pod["external_uri"], workflow.state["reviews"][pod["external_uri"]]) == "bridged_domain"
        assert workflow.coordinator.domain_version > domain_before
        bridge = next(option for option in workflow.ledger.options.values()
                      if option.kind == "bridge" and option.bridge_to in workflow.coordinator.regions)
        assert bridge.option_id in workflow.ledger.options
        assert payload["region_id"] in workflow.coordinator.regions
        assert workflow.coordinator.regions[payload["region_id"]].neighbors
        edges = [edge for edge in graph.data["edges"] if edge["kind"] == "verified_bridge"]
        assert edges and edges[-1]["to"] == pod["root"]
        assert edges[-1]["link_type"] == "shared_invariant"
        thawed = [action for action in workflow.store.actions(("pending", "waiting_external"))
                  if action["kind"] == "search"
                  and action["payload"].get("query") == "thawed variational splitting follow-up"]
        assert len(thawed) == 1
        assert graph.nodes[thawed[0]["payload"]["node_id"]]["zone"] == "bridged_domain"
        bridged_searches = [action for action in workflow.store.actions(("pending", "waiting_external"))
                            if action["kind"] == "search"
                            and graph.nodes[action["payload"]["node_id"]].get("zone") == "bridged_domain"]
        assert len(bridged_searches) <= 3
        assert not graph.nodes[pod["root"]]["frozen_horizon_candidates"]["neighbors"]
        assert workflow.state["effects"][payload["proposal_id"]]["status"] == "effective"
        summary = workflow.export()
        assert summary["bridged_reviews"] >= 1
        assert summary["report"]["zone_counts"]["bridged_domain"] >= 1
    finally:
        workflow.close()
    assert check(tmp_path)["ok"]


# --------------------------------------------------------------------------- T11
def test_t11_verify_bridge_negative_seals_pod_and_records_negative_memory(tmp_path):
    start(tmp_path, config(agents=8))
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            graph.data["wave"] = 6
        pod = horizon_pod(workflow, external_query="variational multiscale stabilisation for advection",
                          external_url="https://external.invalid/ext-vms", work_id="work-ext-2")
        finish_pod_read(workflow, pod)
    finally:
        workflow.close()

    advance(tmp_path, export=False)
    workflow = ActiveWorkflow(tmp_path)
    try:
        action = pending_verifications(workflow)[0]
        payload = action["payload"]
        workflow.mailbox.submit(action["action_id"], {
            "verified": False,
            "intrinsic_link_type": "none",
            "scores": {"structural_form": .2, "operator_correspondence": .1,
                       "invariant_conservation": .1, "transferability": .15},
            "rationale": "The external stabilisation has no shared operator or invariant with the core residual.",
            "evidence_refs": [pod["core_uri"], pod["external_uri"]],
            "read_refs": [payload["core_evidence"]["read_ref"],
                          payload["horizon_evidence"]["read_ref"]],
            "usage": {"tool_calls": 0}})
    finally:
        workflow.close()

    advance(tmp_path, export=False)
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        assert all(node["zone"] == "unmatched_horizon" for node in graph.horizon_pod(pod["root"]))
        assert graph.review_zone(pod["external_uri"], workflow.state["reviews"][pod["external_uri"]]) == "unmatched_horizon"
        frozen = graph.nodes[pod["root"]]["frozen_horizon_candidates"]
        assert frozen["locked"] is True
        assert frozen["neighbors"] == [] and frozen["links"] == []
        negatives = workflow.state.get("negative_bridges") or []
        assert not negatives
        assert workflow.state.get("probe_ledger")
        summary = workflow.export()
        assert summary["quarantined_reviews"] >= 1
        assert summary["bridged_reviews"] == 0
        assert all(workflow.state["reviews"][uri].get("zone") != "speculative_horizon"
                   for uri in workflow.state["reviews"])
        # Negative memory blocks a repeat leap toward the same dead end.
        with workflow.store.transaction():
            core = graph.add("topic", "second bottleneck", "Second Bottleneck", "origin", "nearby_topic", .9)
            leap = graph.leap_expand(core, trigger="test")
            workflow.state.setdefault("probe_ledger", []).extend([
                {"fp": "variational multiscale stabilisation for advection"},
                {"fp": "variational multiscale stabilisation of advection"},
            ])
            accepted = graph.expanded(action_by_id(workflow, leap), {
                "rationale": "repeat dead end", "has_more": False,
                "neighbors": [{"title": "Variational multiscale",
                               "query": "variational multiscale stabilisation for advection",
                               "relevance": .8}]})
            workflow.commit()
        assert accepted == 0
        blocked = [frame for frame in workflow.store.iter_frames()
                   if frame.get("kind") == "deanchored_leap_blocked"]
        assert blocked
    finally:
        workflow.close()
    assert check(tmp_path)["ok"]


# --------------------------------------------------------------------------- T12
def test_t12_verify_bridge_anti_spoofing_adversarial_checks(tmp_path):
    start(tmp_path, config(agents=8))
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            graph.data["wave"] = 6
        pod = horizon_pod(workflow)
        # A second distinct core work and a mirror URL of the first core work.
        second_core = "https://fixture.invalid/core-anchor-two"
        grounded_review(workflow, second_core, work_id="work-core-2",
                        excerpt="A second independent core derivation bounds the residual.",
                        option_id="opt-core-2")
        mirror = "https://fixture.invalid/core-anchor-mirror"
        grounded_review(workflow, mirror, work_id="work-core-1",
                        excerpt="The core residual loss balances PDE constraints against the data term.",
                        option_id="opt-core-mirror")
        workflow.commit()
        mark_pod_read_done(workflow, pod)
        action_id = workflow._maybe_queue_bridge(pod["root"])
        assert action_id is not None
        action = action_by_id(workflow, action_id)
        core_ref = action["payload"]["core_evidence"]["read_ref"]
        horizon_ref = action["payload"]["horizon_evidence"]["read_ref"]
        base = {"intrinsic_link_type": "shared_invariant",
                "scores": {"structural_form": .9, "operator_correspondence": .9,
                           "invariant_conservation": .9, "transferability": .9},
                "usage": {"tool_calls": 0}}

        # A: two core works can never impersonate a cross-domain bridge.
        with pytest.raises(ValueError, match="evidence_refs/read_refs must match"):
            workflow._verify_bridge(action, {
                **base, "verified": True,
                "rationale": "two core works only",
                "evidence_refs": [pod["core_uri"], second_core],
                "read_refs": [core_ref, workflow.state["reviews"][second_core]["read_ref"]]})

        # B: two mirror URLs of one work share a single independence group.
        with pytest.raises(ValueError, match="evidence_refs/read_refs must match"):
            workflow._verify_bridge(action, {
                **base, "verified": True,
                "rationale": "mirrored identity",
                "evidence_refs": [pod["core_uri"], mirror],
                "read_refs": [core_ref, workflow.state["reviews"][mirror]["read_ref"]]})

        # C: invented or mismatched verbatim receipts are rejected.
        with pytest.raises(ValueError, match="evidence_refs/read_refs must match"):
            workflow._verify_bridge(action, {
                **base, "verified": True,
                "rationale": "ghost reference",
                "evidence_refs": [pod["core_uri"], "https://fixture.invalid/ghost"],
                "read_refs": [core_ref, horizon_ref]})
        with pytest.raises(ValueError, match="evidence_refs/read_refs must match"):
            workflow._verify_bridge(action, {
                **base, "verified": True,
                "rationale": "swapped receipts",
                "evidence_refs": [pod["core_uri"], pod["external_uri"]],
                "read_refs": [core_ref, core_ref]})

        # The pod stays quarantined: no spoofed verdict mutated the graph.
        assert workflow.traversal.nodes[pod["root"]]["zone"] == "speculative_horizon"
        assert not any(edge["kind"] == "verified_bridge" for edge in graph.data["edges"])
        assert "negative_bridges" not in workflow.state or not workflow.state["negative_bridges"]
    finally:
        workflow.close()


# --------------------------------------------------------------------------- T13
CADENCE_SEEDS = [f"core seed topic {index} for residual mechanics balance" for index in range(12)]
HORIZON_QUERY = "symplectic variational integrator for Hamiltonian systems"
CORE_EXCERPT = "The core residual loss balances PDE constraints against the data term."


class LiveBridgeHost:
    """Deterministic host for a live continuous campaign.

    Core searches deliberately return no neighbours so the core wave cannot be
    advanced by the reserved outer lane: the campaign stays at ``wave == 1``
    while 12 seed searches are still queued.  Horizon probes get one external
    read; expansion and brige audits answer like a real host.
    """

    def __init__(self, directory, seeds, external_query):
        self.directory = directory
        self.seeds = seeds
        self.external_query = external_query
        self.log = []

    def __call__(self, request):
        kind = request["action_type"]
        node = request.get("node") or {}
        self.log.append({"action_id": request["request_id"], "kind": kind,
                         "zone": node.get("zone"), "depth": node.get("depth"),
                         "expansion_mode": request.get("expansion_mode"),
                         "query": request.get("query"), "url": request.get("url")})
        if kind == "search":
            if node.get("zone") == "speculative_horizon":
                return {"results": [{"url": "https://external.invalid/ext-symplectic",
                                     "title": "External Work", "relevance": .8, "selection": "read"}],
                        "usage": {"tool_calls": 1}}
            if request["query"] == self.seeds[0]:
                return {"results": [], "usage": {"tool_calls": 1}}
            key = hashlib.sha256(request["query"].encode()).hexdigest()[:12]
            return {"results": [{"url": f"https://fixture.invalid/{key}",
                                 "title": request["query"], "relevance": .9, "selection": "read"}],
                    "usage": {"tool_calls": 1}}
        if kind == "read":
            url = request["url"]
            path = self.directory / "raw" / f"{hashlib.sha256(url.encode()).hexdigest()[:16]}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            excerpt = "Verbatim mechanism evidence about residual balance and constraint coupling."
            path.write_text(json.dumps({"protocol": "isolated-native-web-v1",
                                        "text": f'Source: open({{"ref_id":"{url}"}})\nL1: {excerpt}'}),
                            encoding="utf-8")
            return {"review": {"decision": "relevant", "evidence_level": "abstract",
                               "facets": ["topic"], "rationale": "live fixture verbatim evidence",
                               "source_excerpt": excerpt,
                               "read_ref": path.relative_to(self.directory).as_posix(),
                               "work_id": url, "relevance": .9},
                    "neighbors": [], "links": [], "usage": {"tool_calls": 1}}
        if kind == "expand":
            if request.get("expansion_mode") == "deanchored_leap":
                return {"rationale": "structurally analogous external mechanism", "has_more": False,
                        "neighbors": [{"title": "Symplectic integrators",
                                       "query": self.external_query, "relevance": .7}],
                        "usage": {"tool_calls": 0}}
            return {"rationale": "no further neighbours", "has_more": False, "neighbors": [],
                    "usage": {"tool_calls": 0}}
        if kind == "verify_bridge":
            return {"verified": True, "intrinsic_link_type": "shared_invariant",
                    "scores": {"structural_form": .9, "operator_correspondence": .8,
                               "invariant_conservation": .85, "transferability": .8},
                    "rationale": "Both constructions conserve one discrete invariant.",
                    "evidence_refs": [request["core_evidence"]["url"],
                                      request["horizon_evidence"]["url"]],
                    "read_refs": [request["core_evidence"]["read_ref"],
                                  request["horizon_evidence"]["read_ref"]],
                    "usage": {"tool_calls": 0}}
        raise AssertionError(f"unexpected live host request: {kind}")


def inject_d1_core_evidence(directory):
    """Ground the first searched D1 branch with a real receipt while wave == 1.

    A depth-2 source read cannot be dispatched at ``wave == 1`` by design, so the
    live campaign's first verified D1 paper is written here with a genuine saved
    open receipt -- the same shape a host read produces, only without moving the
    core wave.
    """
    workflow = ActiveWorkflow(directory)
    try:
        sources = sorted((node for node in workflow.traversal.nodes.values()
                          if node["kind"] == "source" and node["depth"] == 2),
                         key=lambda node: node["id"])
        if not sources:
            return False
        grounded_review(workflow, sources[0]["url"], work_id="work-core-d1", excerpt=CORE_EXCERPT)
        workflow.commit()
        return True
    finally:
        workflow.close()


def test_t13_live_continuous_bridge_cadence_and_horizon_wave_bypass(tmp_path):
    cfg = config(agents=8, ai_search_decisions=False, bridge_cadence_actions=6,
                 step_size=1, max_pending=3, precision=.4, density=3,
                 anchor_terms=["pinn"],
                 routes=[{"id": "host-fixture", "facet": "topic", "queries": CADENCE_SEEDS}])
    start(tmp_path, cfg)
    host = LiveBridgeHost(tmp_path, CADENCE_SEEDS, HORIZON_QUERY)
    mailbox = HostSearchMailbox(tmp_path / "host_actions")
    seeds = set(CADENCE_SEEDS)
    rounds, injected, first_leap = [], False, {}
    for _ in range(7):
        advance(tmp_path)
        workflow = ActiveWorkflow(tmp_path)
        try:
            open_seeds = sum(1 for action in workflow.store.actions(("pending", "waiting_external", "deferred"))
                             if action["kind"] == "search" and action["payload"].get("query") in seeds)
            leap = next((action for action in workflow.store.actions()
                         if action["payload"].get("expansion_mode") == "deanchored_leap"), None)
            record = {"wave": workflow.traversal.data["wave"],
                      "used": workflow.state["actions_used"],
                      "open_seeds": open_seeds, "leap": leap["action_id"] if leap else None}
            if leap and not first_leap:
                first_leap = {**record, "last_leap": int(workflow.traversal.data.get("last_leap_actions") or 0)}
        finally:
            workflow.close()
        rounds.append(record)
        if not injected and inject_d1_core_evidence(tmp_path):
            injected = True
        requests = pending_requests(tmp_path)
        if not requests:
            break
        for request in requests:
            mailbox.submit(request["request_id"], host(request))

    # (a) The cadence leap fires on the live queue, not only when refine() runs.
    assert first_leap, "bridge cadence never enqueued a de-anchored leap"
    assert first_leap["open_seeds"] > 0, "the cadence leap must fire before the 12 core seeds drain"
    assert first_leap["last_leap"] >= 6, "the first cadence leap must wait for a full cadence window"
    assert all(record["wave"] == 1 for record in rounds), "core wave must stay at the first shell"

    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        leap = min((action for action in workflow.store.actions()
                    if action["payload"].get("expansion_mode") == "deanchored_leap"),
                   key=lambda action: action["seq"])
        assert leap["payload"]["leap_trigger"] == "bridge_cadence"
        assert leap["status"] == "completed"
        source = graph.nodes[leap["payload"]["node_id"]]
        assert source["depth"] == 1 and source.get("zone", "core") == "core"
        assert leap["payload"]["routing_decision"]["gates"]["wave"] == 1
        bridge = next(agent_id for agent_id, worker in graph.data["workers"].items()
                      if worker.get("role") == "bridge")

        # (b) Both hops sit strictly outside the wave shell and run on the bridge walker.
        hop1_log = next(item for item in host.log
                        if item["kind"] == "search" and item["zone"] == "speculative_horizon")
        hop1 = action_by_id(workflow, hop1_log["action_id"])
        hop1_node = graph.nodes[hop1["payload"]["node_id"]]
        assert hop1_log["query"] == HORIZON_QUERY and hop1_log["depth"] >= 2
        assert hop1_log["depth"] > 1 and hop1["payload"]["routing_decision"]["gates"]["wave"] == 1
        assert hop1["status"] == "completed" and hop1["payload"]["agent_id"] == bridge
        assert hop1["payload"]["routing_decision"]["coverage_lane"] == "horizon_probe"
        assert hop1_node["horizon_root"] == hop1_node["id"]
        assert hop1_node["bridge_hypothesis"]["source_node_id"] == source["id"]

        hop2_log = next(item for item in host.log
                        if item["kind"] == "read" and item["zone"] == "speculative_horizon")
        hop2 = action_by_id(workflow, hop2_log["action_id"])
        assert hop2_log["depth"] >= 3
        assert hop2_log["depth"] > 1 and hop2["payload"]["routing_decision"]["gates"]["wave"] == 1
        assert hop2["status"] == "completed" and hop2["payload"]["agent_id"] == bridge
        assert graph.nodes[hop2["payload"]["node_id"]]["horizon_root"] == hop1_node["id"]

        # (c) Closing the pod queues the dual-anchor audit and it completes cleanly.
        verifications = [action for action in workflow.store.actions()
                         if action["kind"] == "verify_bridge"]
        assert verifications, "closing the pod must queue verify_bridge automatically"
        assert all(action["status"] == "completed" for action in verifications)
        assert verifications[0]["payload"]["horizon_root"] == hop1_node["id"]
        assert verifications[0]["payload"]["core_evidence"]["work_id"] == "work-core-d1"
        assert verifications[0]["payload"]["horizon_evidence"]["work_id"] != "work-core-d1"
        assert all(node["zone"] == "bridged_domain" for node in graph.horizon_pod(hop1_node["id"]))
        assert not any(action["status"] == "failed" for action in workflow.store.actions())
    finally:
        workflow.close()
    assert check(tmp_path)["ok"]


# --------------------------------------------------------------------------- T14
def test_t14_horizon_admission_floor_survives_core_precision(tmp_path):
    """Live dsv4.1f audit regression: core precision must not re-seal a pod.

    The real campaign ran with ``precision=0.55`` while the speculative sandbox
    admits external topics/sources at ``relevance >= 0.40``.  ``dsv4.1f``
    honestly scored intentionally out-of-scope works such as "Adjoint
    sensitivity analysis and Lagrangian duality for PDE-constrained
    optimization" and "Backward Error Analysis for Numerical Integrators" at
    0.50.  ``_in_scope`` compared them against 0.55, so their queued
    search/read actions could never be dispatched: the pod never closed, no
    ``verify_bridge`` was queued, and the bridge cadence stayed blocked behind
    the forever-pending work.
    """
    assert HORIZON_MIN_RELEVANCE == 0.40
    start(tmp_path, config(precision=.55, density=3))
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        route = workflow.config["routes"][0]["id"]
        with workflow.store.transaction():
            core = graph.add("topic", "core marginal topic", "Core marginal",
                             "origin", "nearby_topic", .50)
            horizon = graph.add("topic", "adjoint sensitivity external probe",
                                "Adjoint sensitivity", "origin", "speculative_leap", .50,
                                zone="speculative_horizon",
                                bridge_hypothesis={"isomorphism_claim":
                                                   "adjoint sensitivity external probe"})
            graph.nodes[horizon]["horizon_root"] = horizon
            bridged = graph.add("topic", "thawed bridged follow-up", "Bridged follow-up",
                                "origin", "bridged_thaw", .45, zone="bridged_domain")
            sealed = graph.add("topic", "falsified external probe", "Falsified probe",
                               "origin", "speculative_leap", .90, zone="falsified_horizon")

            def pending_search(node_id, identity):
                action_id = workflow.store.enqueue(
                    "search", {"node_id": node_id, "provider_id": route, "region_id": "root",
                               "query": f"{identity} query", "grammar_version": 1},
                    identity=["t14", identity])
                graph.bind(action_id, node_id)
                return action_id

            core_action = pending_search(core, "core-marginal")
            horizon_action = pending_search(horizon, "adjoint-external")
            sealed_action = pending_search(sealed, "falsified-external")
            workflow.commit()

        # Zone-aware floors: core keeps precision, admitted sandbox work does not.
        assert graph._in_scope(graph.nodes[core]) is False
        assert graph._in_scope(graph.nodes[horizon]) is True
        assert graph._in_scope(graph.nodes[bridged]) is True
        assert graph._in_scope(graph.nodes[sealed]) is False

        # The actual dispatch gate: the 0.50 pod action must leave the queue.
        free_workers(workflow)
        chosen, _ = graph.choose([action_by_id(workflow, horizon_action)])
        assert chosen is not None and chosen["action_id"] == horizon_action
        assert chosen["payload"]["routing_decision"]["coverage_lane"] == "horizon_probe"
        assert chosen["payload"]["agent_id"] == next(
            agent_id for agent_id, worker in graph.data["workers"].items()
            if worker.get("role") == "bridge")

        # Marginal core work and sealed pods stay blocked by their own contracts.
        free_workers(workflow)
        assert graph.choose([action_by_id(workflow, core_action)])[0] is None
        free_workers(workflow)
        assert graph.choose([action_by_id(workflow, sealed_action)])[0] is None

        # First-hop admission enforces the same floor without rewriting AI scores.
        with workflow.store.transaction():
            bottleneck = graph.add("topic", "bottleneck core branch", "Bottleneck",
                                   "origin", "nearby_topic", .90)
            leap = graph.leap_expand(bottleneck, trigger="t14")
            workflow.commit()
        graph.expanded(action_by_id(workflow, leap), {
            "rationale": "honest weak structural guess",
            "has_more": False,
            "neighbors": [
                {"title": "Weak external", "query": "weak external structural guess",
                 "relevance": .39},
                {"title": "Adjoint sensitivity", "query": "adjoint sensitivity lagrangian duality",
                 "relevance": .45}]})
        admitted = [node for node in graph.nodes.values()
                    if node.get("query") == "adjoint sensitivity lagrangian duality"]
        assert len(admitted) == 1 and admitted[0]["zone"] == "speculative_horizon"
        assert graph._in_scope(admitted[0]) is True
        assert not any(node.get("query") == "weak external structural guess"
                       for node in graph.nodes.values())

        # Speculative branches never inflate the core convergence-window target.
        baseline = boundary._active_branch_target(workflow)
        with workflow.store.transaction():
            graph.add("topic", "extra speculative branch", "Extra speculative",
                      "origin", "speculative_leap", .95, zone="speculative_horizon")
            workflow.commit()
        assert boundary._active_branch_target(workflow) == baseline
        assert baseline < boundary.MIN_BRANCHES
    finally:
        workflow.close()



# --------------------------------------------------------------------------- T15
def test_t15_bridge_core_anchor_ranks_evidence_not_ascii_url(tmp_path):
    """Live dsv4.1f audit regression: the core anchor is the strongest reviewed
    work, never the lexicographically largest URL.

    The real campaign held 27 relevant core reviews spanning arxiv.org, doi.org
    and one github.com repository.  ``leap_expand`` ran on a topic node whose
    URL is ``""``, so ``core_relevant_evidence(prefer_url="")`` ranked every
    record as unpreferred and took the last URL in ASCII order.  Because
    ``'g' > 'd' > 'a'``, the GitHub README (relevance 0.92, no work_id)
    silently beat arxiv/doi papers scored 0.96-0.98, and every
    ``negative_bridges`` rationale reported a repository description instead
    of the mathematical work that seeded the branch.
    """
    start(tmp_path, config(agents=8))
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        github_uri = "https://github.com/NanxiiChen/PI-CViT"
        arxiv_uri = "https://arxiv.org/abs/2608.05892"
        pdf_uri = "https://arxiv.org/pdf/2608.05892"
        doi_uri = "https://doi.org/10.1016/j.jcp.2024.112781"
        with workflow.store.transaction():
            first = graph.add("topic", "core bottleneck A", "Bottleneck A",
                              "origin", "nearby_topic", .97)
            second = graph.add("topic", "core bottleneck B", "Bottleneck B",
                               "origin", "nearby_topic", .95)
            graph.add("source", github_uri, "PI-CViT repository", first, "search_result", .92)
            graph.add("source", arxiv_uri, "FALM-PINN", first, "search_result", .98)
            graph.add("source", doi_uri, "JCP residual paper", second, "search_result", .95)
            workflow.commit()

        # The repository really is the lexicographically last URL: the old
        # ``sorted(records, key=url)[-1]`` picked it for every bridge.
        assert max([github_uri, arxiv_uri, pdf_uri, doi_uri]) == github_uri

        with workflow.store.transaction():
            graph.group_paper({"work_id": "arxiv:2608.05892", "urls": [arxiv_uri, pdf_uri],
                               "preferred_url": arxiv_uri, "reason": "same paper"})
            grounded_review(workflow, github_uri, work_id="github:pi-cvit",
                            excerpt="README describes a physics-informed continuous ViT.",
                            relevance=.92)
            grounded_review(workflow, arxiv_uri, work_id="arxiv:2608.05892",
                            excerpt="FALM-PINN couples a Fourier basis with Levenberg--Marquardt.",
                            relevance=.98, option_id="opt-arxiv")
            grounded_review(workflow, pdf_uri, work_id="arxiv:2608.05892",
                            excerpt="Full-text derivation of the bilevel spectral bias argument.",
                            relevance=.90)
            grounded_review(workflow, doi_uri, work_id="doi:10.1016/j.jcp.2024.112781",
                            excerpt="Residual a posteriori error control for PINN training.",
                            relevance=.95)
            workflow.commit()

        # Global ranking: the AI relevance verdict decides, not URL bytes.
        core = graph.core_relevant_evidence()
        assert core["work_id"] == "arxiv:2608.05892"
        assert core["url"] == arxiv_uri
        assert graph.core_relevant_evidence() == core  # deterministic across calls
        # Alias preference resolves through the grouped work identity.
        assert graph.core_relevant_evidence(prefer_url=pdf_uri)["work_id"] == "arxiv:2608.05892"

        # A leap from a topic node now names the reviewed work of its own branch.
        with workflow.store.transaction():
            leap = graph.leap_expand(second, trigger="t15")
            workflow.commit()
        hypothesis = action_by_id(workflow, leap)["payload"]["bridge_hypothesis"]
        assert hypothesis["source_url"] == doi_uri
        assert hypothesis["source_work_id"] == "doi:10.1016/j.jcp.2024.112781"
        assert graph.core_relevant_evidence(
            prefer_url=hypothesis["source_url"])["url"] == doi_uri

        # The queued bridge audit must anchor to that branch work, not to the
        # globally highest-scoring paper and never to the GitHub repository.
        external_query = "symplectic variational integrator for Hamiltonian systems"
        external_url = "https://external.invalid/ext-symplectic"
        graph.expanded(action_by_id(workflow, leap), {
            "rationale": "externally analogous structure", "has_more": False,
            "neighbors": [{"title": "Symplectic integrators", "query": external_query,
                           "relevance": .7}]})
        topic = next(node for node in graph.nodes.values() if node.get("query") == external_query)
        hop1 = next(action for action in workflow.store.actions(("pending",))
                    if action["kind"] == "search" and action["payload"]["node_id"] == topic["id"])
        graph.horizon_sources(hop1, {
            "results": [{"url": external_url, "title": "External Work", "relevance": .8,
                         "selection": "read", "work_id": "work-ext-t15"}],
            "neighbors": [], "links": []}, topic["id"])
        read = next(action for action in workflow.store.actions(("pending",))
                    if action["kind"] == "read"
                    and graph.nodes[action["payload"]["node_id"]].get("horizon_root") == topic["id"])
        grounded_review(workflow, external_url, work_id="work-ext-t15",
                        excerpt="Exponential map integrators preserve the symplectic two-form.",
                        zone="speculative_horizon", horizon_root=topic["id"], relevance=.8)
        graph.nodes[read["payload"]["node_id"]]["work_id"] = "work-ext-t15"
        workflow.commit()

        mark_pod_read_done(workflow, {"read": read})
        action_id = workflow._maybe_queue_bridge(topic["id"])
        assert action_id is not None
        queued = action_by_id(workflow, action_id)
        core_evidence = queued["payload"]["core_evidence"]
        assert core_evidence["work_id"] == "doi:10.1016/j.jcp.2024.112781"
        assert core_evidence["url"] == doi_uri
        assert queued["payload"]["bridge_hypothesis"]["source_url"] == doi_uri
    finally:
        workflow.close()
