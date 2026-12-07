"""Suite v3: empty-pod closure, independent territories and lateral bridges.

Every case maps to ``docs/zcode-tasks/20261130-v3-territory-subagents-and-lateral-bridge``:
TC-01..TC-10.  All fixtures run in ``tmp_path`` only; artifacts/ is never touched.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from search_domain.campaign import review_option, start
from search_domain.host_provider import HostSearchPending
from search_domain.models import Option
from search_domain.traversal import HORIZON_MIN_RELEVANCE
from search_domain.workflow import ActiveWorkflow, advance, check
from test_traversal import settings


# --------------------------------------------------------------------------- helpers
def config(**overrides):
    base = settings(
        agents=8,
        continuous_traversal=True,
        ai_search_decisions=False,
        request_budget=200,
        read_budget=200,
        expansion_budget=200,
        tool_budget=2000,
        max_pending=6,
        density=3,
        precision=.4,
        # Neutralise global bridge cadence so each case observes only its own hook.
        bridge_cadence_actions=10 ** 6,
        territory_action_budget=24,
        territory_agents_per_domain=2,
    )
    base.update(overrides)
    return base


def action_by_id(workflow, action_id):
    return next(action for action in workflow.store.actions() if action["action_id"] == action_id)


def ensure_option(workflow, uri, title):
    if review_option(workflow.directory, workflow.session, uri) is not None:
        return
    option = Option("web-" + hashlib.sha1(uri.encode()).hexdigest()[:20], "root", title,
                    evidence_refs=[uri])
    workflow.ledger.add_option(option)


def grounded_review(workflow, uri, *, work_id, excerpt, zone="core", horizon_root=None,
                    relevance=.9, rationale="verbatim mechanism evidence", territory_id=None,
                    in_scope=None):
    directory = workflow.directory
    path = directory / "raw" / f"{hashlib.sha256(uri.encode()).hexdigest()[:16]}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"protocol": "isolated-native-web-v1",
                                "text": f'Source: open({{"ref_id":"{uri}"}})\nL1: {excerpt}'}),
                    encoding="utf-8")
    review = {"decision": "relevant", "evidence_level": "abstract", "facets": ["topic"],
              "rationale": rationale, "source_excerpt": excerpt,
              "read_ref": path.relative_to(directory).as_posix(), "work_id": work_id,
              "relevance": relevance, "zone": zone}
    if horizon_root:
        review["horizon_root"] = horizon_root
    if territory_id:
        review["territory_id"] = territory_id
    if in_scope is not None:
        review["in_scope"] = in_scope
        review["scope_reason"] = "territory relevance assessed independently"
    workflow.state["reviews"][uri] = review
    workflow.state["sources"].setdefault(uri, {"url": uri, "title": uri, "queries": [], "providers": []})
    ensure_option(workflow, uri, f"anchor {work_id} {uri}")
    return review


def build_pod(workflow, *, frozen_neighbors=6, external_query="symplectic variational integrator",
              external_url="https://external.invalid/ext-symplectic", work_id="work-ext-1"):
    """A real quarantine pod: leap -> hop-1 search -> hop-2 external source."""
    graph = workflow.traversal
    core_node = graph.add("topic", "bottleneck core branch", "Bottleneck", "origin", "nearby_topic", .9)
    core_uri = "https://fixture.invalid/core-anchor"
    core_source = graph.add("source", core_uri, "Core Anchor", core_node, "search_result", .95)
    grounded_review(workflow, core_uri, work_id="work-core-1",
                    excerpt="The core residual loss balances constraints against the data term.")
    leap = graph.leap_expand(core_node, trigger="test", extra={
        "source_node_id": core_source, "source_url": core_uri,
        "external_domain": "symplectic geometric integration",
        "structural_mechanism": "exact preservation of a geometric invariant",
        "isomorphism_claim": external_query})
    graph.expanded(action_by_id(workflow, leap), {
        "rationale": "externally analogous structure", "has_more": False,
        "neighbors": [{"title": "Symplectic integrators", "query": external_query, "relevance": .7}]})
    topic = next(node for node in graph.nodes.values() if node.get("query") == external_query)
    hop1 = next(action for action in workflow.store.actions(("pending",))
                if action["kind"] == "search" and action["payload"]["node_id"] == topic["id"])
    neighbors = [{"title": f"Frozen follow-up {index}", "query": f"thawed follow-up query {index}",
                  "relation": "related_mechanism", "relevance": .8}
                 for index in range(frozen_neighbors)]
    graph.horizon_sources(hop1, {
        "results": [{"url": external_url, "title": "External Work", "relevance": .8,
                     "selection": "read", "work_id": work_id}],
        "neighbors": neighbors, "links": []}, topic["id"])
    read = next(action for action in workflow.store.actions(("pending",))
                if action["kind"] == "read"
                and graph.nodes[action["payload"]["node_id"]].get("horizon_root") == topic["id"])
    grounded_review(workflow, external_url, work_id=work_id,
                    excerpt="Exponential map integrators preserve the symplectic two-form exactly.",
                    zone="speculative_horizon", horizon_root=topic["id"], relevance=.8)
    graph.nodes[read["payload"]["node_id"]]["work_id"] = work_id
    workflow.commit()
    return {"root": topic["id"], "core_node": core_node, "core_source": core_source,
            "core_uri": core_uri, "external_uri": external_url, "read": read,
            "work_id": work_id}


def mark_pod_read_done(workflow, pod):
    read = action_by_id(workflow, pod["read"]["action_id"])
    workflow.store.update(read["action_id"], "superseded")
    workflow.traversal.nodes[read["payload"]["node_id"]]["visits"] = 1
    return read


def pending_verifications(workflow):
    return [action for action in workflow.store.actions(("pending", "waiting_external"))
            if action["kind"] == "verify_bridge" and action["payload"].get("bridge_scope") != "lateral"]


def finish_pod_read(workflow, pod, *, neighbors=(), links=()):
    read = action_by_id(workflow, pod["read"]["action_id"])
    if not workflow.mailbox._path("requests", read["action_id"]).is_file():
        try:
            workflow.mailbox.prepare(workflow.request(read))
        except Exception as exc:
            if type(exc).__name__ != "HostSearchPending":
                raise
    review = dict(workflow.state["reviews"][pod["external_uri"]])
    review.pop("zone", None)
    review.pop("horizon_root", None)
    workflow.mailbox.submit(read["action_id"], {
        "review": review, "neighbors": list(neighbors), "links": list(links),
        "usage": {"tool_calls": 1}})


def promote_verified_pod(directory, *, frozen_neighbors=6, max_pending=6, ai_search_decisions=False):
    """Run the real dual-anchor positive closure; returns the run directory state."""
    start(directory, config(frozen_neighbors=frozen_neighbors,
                            max_pending=max_pending,
                            ai_search_decisions=ai_search_decisions))
    workflow = ActiveWorkflow(directory)
    try:
        with workflow.store.transaction():
            workflow.traversal.data["wave"] = 6
        pod = build_pod(workflow, frozen_neighbors=frozen_neighbors)
        finish_pod_read(workflow, pod)
    finally:
        workflow.close()
    advance(directory, export=False)
    workflow = ActiveWorkflow(directory)
    try:
        action = pending_verifications(workflow)[0]
        payload = action["payload"]
        workflow.mailbox.submit(action["action_id"], {
            "verified": True, "intrinsic_link_type": "shared_invariant",
            "scores": {"structural_form": .9, "operator_correspondence": .8,
                       "invariant_conservation": .85, "transferability": .8},
            "rationale": "Both constructions conserve one discrete geometric invariant.",
            "evidence_refs": [pod["core_uri"], pod["external_uri"]],
            "read_refs": [payload["core_evidence"]["read_ref"],
                          payload["horizon_evidence"]["read_ref"]],
            "usage": {"tool_calls": 0}})
    finally:
        workflow.close()
    advance(directory, export=False)
    return pod


def make_territory(workflow, *, label, words, uri, work_id, relevance=.9, parent="origin"):
    """Register an established bridged territory with one reviewed work."""
    graph = workflow.traversal
    root = graph.add("topic", f"{label} territory root", label, parent, "nearby_topic", .9,
                     zone="bridged_domain",
                     bridge_hypothesis={"external_domain": label,
                                        "structural_mechanism": words,
                                        "isomorphism_claim": words})
    graph.nodes[root]["horizon_root"] = root
    source = graph.add("source", uri, f"{words} evidence", root, "search_result", relevance,
                       zone="bridged_domain", work_id=work_id)
    grounded_review(workflow, uri, work_id=work_id, excerpt=f"{words} mechanism excerpt",
                    zone="bridged_domain", relevance=relevance, rationale=f"{words} rationale")
    graph.ensure_territory(root, label=label, source_node_id=source)
    return {"root": root, "source": source, "uri": uri, "work_id": work_id}


def write_search_receipt(workflow, action_id, query, rows):
    path = workflow.directory / "raw" / f"search-{action_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"query": query, "results": rows}), encoding="utf-8")
    return path.relative_to(workflow.directory).as_posix()


def search_rows(*specs):
    rows = []
    for index, (url, relevance, selection, work_id, in_scope) in enumerate(specs):
        rows.append({"title": f"candidate {index}", "url": url, "snippet": "snippet text",
                     "in_scope": in_scope, "scope_reason": "assessed honestly",
                     "work_id": work_id, "relevance": relevance, "selection": selection,
                     "selection_reason": f"ranked {selection}"})
    return rows


# --------------------------------------------------------------------------- TC-01
def test_tc01_empty_pod_retries_once_inside_the_same_pod(tmp_path):
    start(tmp_path, config(agents=6, ai_search_decisions=True, density=3))
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        root = graph.add("topic", "adjoint sensitivity external probe", "Adjoint sensitivity",
                         "origin", "speculative_leap", .5,
                         zone="speculative_horizon",
                         bridge_hypothesis={"external_domain": "adjoint sensitivity",
                                            "structural_mechanism": "index-one saddle sensitivity",
                                            "isomorphism_claim": "adjoint sensitivity external probe"})
        graph.nodes[root]["horizon_root"] = root
        graph.nodes[root]["horizon_ttl"] = 2
        query = "adjoint sensitivity first pass"
        action_id = workflow.store.enqueue(
            "search", {"node_id": root, "provider_id": "host-fixture", "region_id": "root",
                       "query": query, "grammar_version": 1, "search_decision_version": 1},
            identity=["tc01", "first-hop"])
        graph.bind(action_id, root)
        workflow.commit()

        action = action_by_id(workflow, action_id)
        rows = search_rows(("https://external.invalid/low-one", .20, "defer", "work-low-1", False))
        response = {"results": rows,
                    "search_assessment": {"executed_query": query,
                                          "query_reason": "honest external probe",
                                          "goal_link": "structural transfer hypothesis",
                                          "selection_reason": "pool below the sandbox floor",
                                          "reviewed_count": 1,
                                          "shortfall_reason": "no external work cleared 0.40"},
                    "raw_ref": write_search_receipt(workflow, action_id, query, rows),
                    "neighbors": [{"title": "Krylov acceleration of external solver",
                                   "query": "krylov acceleration of external solver",
                                   "relation": "related_mechanism", "relevance": .7}],
                    "additional_queries": [], "usage": {"tool_calls": 1}}
        with workflow.store.transaction():
            workflow._search_result(action, response)
            workflow.commit()

        root_node = graph.nodes[root]
        assert root_node["empty_pod_retries"] == 1
        retries = [item for item in workflow.store.actions(("pending",))
                   if item["kind"] == "search" and item["payload"]["node_id"] != root
                   and item["payload"]["node_id"] != action["payload"]["node_id"]]
        assert len(retries) == 1
        retry = retries[0]
        node = graph.nodes[retry["payload"]["node_id"]]
        assert node["zone"] == "speculative_horizon"
        assert node["horizon_root"] == root
        assert int(node["horizon_ttl"]) <= 2
        assert graph.horizon_read_count(root) == 0
        assert retry["payload"]["query"] == "krylov acceleration of external solver"
        from search_domain.traversal import contains_forbidden_anchor, extract_forbidden_anchors
        assert contains_forbidden_anchor(retry["payload"]["query"],
                                         extract_forbidden_anchors(workflow.config)) is None
    finally:
        workflow.close()
    audit = check(tmp_path)
    assert audit["ok"] is True and audit["errors"] == []


# --------------------------------------------------------------------------- TC-02
def test_tc02_empty_pod_seals_after_retry_without_zombie_tasks(tmp_path):
    start(tmp_path, config(agents=6, ai_search_decisions=True, density=3))
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        root = graph.add("topic", "dead external probe", "Dead external probe",
                         "origin", "speculative_leap", .5, zone="speculative_horizon",
                         bridge_hypothesis={"external_domain": "dead probe",
                                            "structural_mechanism": "unproductive mechanism",
                                            "isomorphism_claim": "dead external probe"})
        graph.nodes[root]["horizon_root"] = root
        graph.nodes[root]["horizon_ttl"] = 2
        query = "dead external probe"
        action_id = workflow.store.enqueue(
            "search", {"node_id": root, "provider_id": "host-fixture", "region_id": "root",
                       "query": query, "grammar_version": 1, "search_decision_version": 1},
            identity=["tc02", "first-hop"])
        graph.bind(action_id, root)
        workflow.commit()
        action = action_by_id(workflow, action_id)
        rows = search_rows(("https://external.invalid/low-a", .2, "defer", "work-low-a", False))
        response = {"results": rows,
                    "search_assessment": {"executed_query": query, "query_reason": "probe",
                                          "goal_link": "hypothesis",
                                          "selection_reason": "below floor", "reviewed_count": 1,
                                          "shortfall_reason": "no readable external work"},
                    "raw_ref": write_search_receipt(workflow, action_id, query, rows),
                    "neighbors": [{"title": "retry me", "query": "retry me mechanism",
                                   "relation": "related_mechanism", "relevance": .7}],
                    "additional_queries": [], "usage": {"tool_calls": 1}}
        with workflow.store.transaction():
            workflow._search_result(action, response)
            workflow.store.update(action["action_id"], "superseded")
            workflow.commit()

        retry = next(item for item in workflow.store.actions(("pending",))
                     if item["kind"] == "search" and graph.nodes[item["payload"]["node_id"]].get("horizon_root") == root)
        retry_query = retry["payload"]["query"]
        retry_rows = search_rows(("https://external.invalid/low-b", .2, "defer", "work-low-b", False))
        retry_response = {"results": retry_rows,
                          "search_assessment": {"executed_query": retry_query,
                                                "query_reason": "retry", "goal_link": "hypothesis",
                                                "selection_reason": "still below floor",
                                                "reviewed_count": 1,
                                                "shortfall_reason": "no readable external work"},
                          "raw_ref": write_search_receipt(workflow, retry["action_id"], retry_query, retry_rows),
                          "neighbors": [], "additional_queries": [], "usage": {"tool_calls": 1}}
        with workflow.store.transaction():
            retry_action = action_by_id(workflow, retry["action_id"])
            workflow._search_result(retry_action, retry_response)
            workflow.store.update(retry_action["action_id"], "superseded")
            workflow.commit()

        assert all(node["zone"] == "unmatched_horizon" for node in graph.horizon_pod(root))
        assert graph.nodes[root]["empty_pod_retries"] == 1
        assert workflow.state.get("probe_ledger")
        assert not workflow.state.get("negative_bridges")
        dangling = [item for item in workflow.store.actions(("pending", "waiting_external", "deferred"))
                    if graph.nodes.get(item["payload"].get("node_id"), {}).get("horizon_root") == root
                    or item["payload"].get("node_id") == root]
        assert dangling == []
    finally:
        workflow.close()
    audit = check(tmp_path)
    assert audit["ok"] is True and audit["errors"] == []


# --------------------------------------------------------------------------- TC-03
def test_tc03_positive_bridge_registers_territory_and_subagents(tmp_path):
    pod = promote_verified_pod(tmp_path)
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        root_id = pod["root"]
        territory = graph.data["territories"][root_id]
        assert territory["status"] == "active"
        assert territory["action_budget"] == 24
        assert len(territory["agents"]) == 2
        assert {workflow.coordinator.agents[agent_id].role for agent_id in territory["agents"]} == {
            "forager", "scout"}
        for agent_id in territory["agents"]:
            worker = graph.data["workers"][agent_id]
            assert worker["territory_id"] == root_id
            assert worker["node"] == root_id
        thawed = [node for node in graph.nodes.values()
                  if node.get("territory_id") == root_id and node["id"] != root_id]
        seeded_topics = [node for node in thawed if node["kind"] == "topic"]
        assert len(seeded_topics) == 5  # max(density=3, 5)
        assert all(node["zone"] == "bridged_domain" for node in thawed)
        assert all(node["territory_depth"] == 1 for node in thawed)
        assert graph.nodes[root_id]["territory_depth"] == 0
    finally:
        workflow.close()

    # Restart must load the same sub-agents from the checkpoint.
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        territory = graph.data["territories"][pod["root"]]
        assert len(territory["agents"]) == 2
        for agent_id in territory["agents"]:
            assert agent_id in workflow.coordinator.agents
            assert agent_id in graph.data["workers"]
    finally:
        workflow.close()
    audit = check(tmp_path)
    assert audit["ok"] is True and audit["errors"] == []


# --------------------------------------------------------------------------- TC-04
def test_tc04_core_walkers_and_territory_subagents_never_cross(tmp_path):
    pod = promote_verified_pod(tmp_path)

    def host(request):
        kind = request["action_type"]
        if kind == "search":
            query = request["query"]
            digest = hashlib.sha256(query.encode()).hexdigest()[:12]
            return {"results": [{"url": f"https://fixture.invalid/{digest}", "title": query,
                                 "relevance": .9, "selection": "read"}],
                    "neighbors": [], "links": [], "usage": {"tool_calls": 1}}
        if kind == "read":
            uri = request["url"]
            path = tmp_path / "raw" / f"{hashlib.sha256(uri.encode()).hexdigest()[:16]}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            excerpt = "Verbatim territory mechanism evidence about invariant preservation."
            path.write_text(json.dumps({"protocol": "isolated-native-web-v1",
                                        "text": f'Source: open({{"ref_id":"{uri}"}})\nL1: {excerpt}'}),
                            encoding="utf-8")
            return {"review": {"decision": "relevant", "evidence_level": "abstract",
                               "facets": ["topic"], "rationale": "live fixture verbatim evidence",
                               "source_excerpt": excerpt,
                               "read_ref": path.relative_to(tmp_path).as_posix(),
                               "work_id": uri, "relevance": .9},
                    "neighbors": [], "links": [], "usage": {"tool_calls": 1}}
        if kind == "expand":
            return {"rationale": "no further neighbours", "neighbors": [],
                    "has_more": False, "usage": {"tool_calls": 0}}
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
        raise AssertionError(f"unexpected request {kind}")

    advance(tmp_path, host=host, export=False)
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        territory = graph.data["territories"][pod["root"]]
        agents = set(territory["agents"])
        completed = workflow.store.actions(("completed", "failed"))
        # Actions dispatched before promotion (the pod's own read/verify audit)
        # are legitimately owned by main walkers; verify_bridge stays a main-walker
        # duty per REQ-02.  Only post-promotion territory traversal is isolated.
        promotion_seq = max((action["seq"] for action in completed
                             if action["kind"] == "verify_bridge"), default=0)
        post = [a for a in completed if a["seq"] > promotion_seq]
        territory_actions = [a for a in post if a["kind"] in {"search", "read", "expand"}
                             and graph.nodes[a["payload"]["node_id"]].get("territory_id") == pod["root"]]
        core_actions = [a for a in post if a["kind"] in {"search", "read", "expand"}
                        and not graph.nodes[a["payload"]["node_id"]].get("territory_id")]
        assert territory_actions, "territory work must have been dispatched"
        assert all(a["payload"]["agent_id"] in agents for a in territory_actions)
        assert core_actions, "core work must keep progressing"
        assert all(a["payload"]["agent_id"] not in agents for a in core_actions)
        assert max(int(node.get("territory_depth") or 0)
                   for node in graph.nodes.values()
                   if node.get("territory_id") == pod["root"]) >= 2
        visited_deep = [node for node in graph.nodes.values()
                        if node.get("territory_id") == pod["root"]
                        and int(node.get("territory_depth") or 0) >= 2
                        and graph.paper_visits(node) > 0]
        assert visited_deep, "the territory must deepen to depth 2 and be read"
        assert territory["wave"] >= 2
    finally:
        workflow.close()
    audit = check(tmp_path)
    assert audit["ok"] is True and audit["errors"] == []


# --------------------------------------------------------------------------- TC-05
def test_tc05_territory_budget_and_independent_pending_slots(tmp_path):
    start(tmp_path, config(max_pending=2, territory_action_budget=4))
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        core_topic = graph.add("topic", "core lease topic", "Core Lease Topic",
                               "origin", "nearby_topic", .9)
        other_core = graph.add("topic", "core continuation topic", "Core Continuation Topic",
                               "origin", "nearby_topic", .9)
        territory = make_territory(workflow, label="krylov territory", words="krylov preconditioner",
                                   uri="https://fixture.invalid/krylov", work_id="work-t1")
        # Four independent territory tasks are waiting for the local sub-agents.
        for index in range(4):
            topic = graph.add("topic", f"krylov territory probe {index}",
                              f"Krylov territory probe {index}", territory["root"], "bridged_thaw", .8)
            action_id = workflow.store.enqueue(
                "search", {"node_id": topic, "provider_id": "host-fixture", "region_id": "root",
                           "query": f"krylov territory probe {index}", "grammar_version": 1},
                identity=["tc05", "territory-probe", index])
            graph.bind(action_id, topic)
        # The kernel starts its seed search as an open host lease; withdraw it so
        # the case controls the core quota exactly.
        for action in workflow.store.actions(("waiting_external",)):
            workflow.store.update(action["action_id"], "superseded")
        workflow.commit()

        # Two genuine (mailbox-backed) core leases occupy the entire core quota.
        for index in range(2):
            action_id = workflow.store.enqueue(
                "search", {"node_id": core_topic, "provider_id": "host-fixture",
                           "region_id": "root", "query": f"core lease {index}",
                           "grammar_version": 1, "agent_id": f"agent-{index + 1}"},
                identity=["tc05", "core-lease", index])
            try:
                workflow.mailbox.prepare(workflow.request(action_by_id(workflow, action_id)))
            except HostSearchPending:
                pass
            workflow.store.update(action_id, "waiting_external")
        workflow.commit()
    finally:
        workflow.close()

    advance(tmp_path, export=False)
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        waiting = workflow.store.actions(("waiting_external",))
        core_waiting = [a for a in waiting if not graph.action_territory(a)]
        terr_waiting = [a for a in waiting if graph.action_territory(a) == territory["root"]]
        assert len(core_waiting) == 2
        assert terr_waiting, "territory must dispatch while the core quota is full"
        assert len(terr_waiting) == 2  # one per dedicated sub-agent
        assert all(a["payload"]["agent_id"] in graph.data["territories"][territory["root"]]["agents"]
                   for a in terr_waiting)
        assert not workflow._host_pending_available(waiting)

        chosen = __import__("run_zcode_pinn_campaign").select_diverse_batch_ids(tmp_path, 2)
        assert len(chosen) >= 2 + len(terr_waiting)
        terr_ids = {a["action_id"] for a in terr_waiting}
        assert terr_ids <= set(chosen)
        assert {a["action_id"] for a in core_waiting} <= set(chosen)

        # Exhaust the independent ledger: only territory work defers, core continues.
        record = graph.data["territories"][territory["root"]]
        record["actions_used"] = record["action_budget"] = 4
        eligible = workflow._eligible()
        assert record["status"] == "budget_exhausted"
        pending_territory = [a for a in workflow.store.actions(("pending", "deferred"))
                             if graph.action_territory(a) == territory["root"]]
        assert pending_territory and all(a["status"] == "deferred" for a in pending_territory)
        # A core quota full of its own leases is a separate cap; free one slot and the
        # main domain still dispatches normally while the territory stays exhausted.
        workflow.store.update(core_waiting[0]["action_id"], "superseded")
        core_pending = workflow.store.enqueue(
            "search", {"node_id": other_core, "provider_id": "host-fixture", "region_id": "root",
                       "query": "core continues after territory budget", "grammar_version": 1},
            identity=["tc05", "core-continues"])
        eligible = workflow._eligible()
        assert any(a["action_id"] == core_pending for a in eligible)
        chosen_action, _ = graph.choose(eligible)
        assert chosen_action is not None and chosen_action["payload"]["node_id"] == other_core
    finally:
        workflow.close()
    audit = check(tmp_path)
    assert audit["ok"] is True and audit["errors"] == []


# --------------------------------------------------------------------------- regression
def test_batch_selection_handles_agent_queue_drained_by_pop(tmp_path):
    """A single core lease shorter than batch_limit must not leave an empty agent queue.

    Regression: after ``queue.pop(0)`` emptied a group, the next outer round sorted
    ``groups`` with ``groups[key][0]`` and raised ``IndexError: list index out of
    range`` before the empty key could be removed.
    """
    start(tmp_path, config(max_pending=1))
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        core_topic = graph.add("topic", "lone core topic", "Lone Core Topic",
                               "origin", "nearby_topic", .9)
        territory = make_territory(workflow, label="queue territory", words="queue mechanism",
                                   uri="https://fixture.invalid/queue", work_id="work-q1")
        topic = graph.add("topic", "queue territory probe", "Queue Probe", territory["root"],
                          "bridged_thaw", .8)
        action_id = workflow.store.enqueue(
            "search", {"node_id": topic, "provider_id": "host-fixture", "region_id": "root",
                       "query": "queue territory probe", "grammar_version": 1},
            identity=["regression", "queue-territory"])
        graph.bind(action_id, topic)
        for action in workflow.store.actions(("waiting_external",)):
            workflow.store.update(action["action_id"], "superseded")
        core_id = workflow.store.enqueue(
            "search", {"node_id": core_topic, "provider_id": "host-fixture",
                       "region_id": "root", "query": "lone core lease",
                       "grammar_version": 1, "agent_id": "agent-1"},
            identity=["regression", "lone-core"])
        try:
            workflow.mailbox.prepare(workflow.request(action_by_id(workflow, core_id)))
        except HostSearchPending:
            pass
        workflow.store.update(core_id, "waiting_external")
        workflow.commit()
    finally:
        workflow.close()

    advance(tmp_path, export=False)

    workflow = ActiveWorkflow(tmp_path)
    try:
        waiting = workflow.store.actions(("waiting_external",))
        core_waiting = [a for a in waiting
                        if not workflow.traversal.action_territory(a)]
        terr_waiting = [a for a in waiting
                        if workflow.traversal.action_territory(a) == territory["root"]]
        assert len(core_waiting) == 1, "the core group must hold exactly one request"
        assert terr_waiting, "a territory request must coexist so territory quotas apply"
    finally:
        workflow.close()

    # batch_limit=2 > one core request: the old sort re-entered with an empty queue.
    chosen = __import__("run_zcode_pinn_campaign").select_diverse_batch_ids(tmp_path, 2)
    assert core_waiting[0]["action_id"] in chosen
    assert all(action["action_id"] in chosen for action in terr_waiting)


# --------------------------------------------------------------------------- TC-06
def test_tc06_bridged_domain_scope_autonomy_and_inheritance(tmp_path):
    scope = "Original narrow physics target only."
    start(tmp_path, config(ai_search_decisions=True, density=3,
                           search_context={"scope": scope}))
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        territory = make_territory(workflow, label="adjoint territory",
                                   words="adjoint sensitivity lagrangian", uri="https://fixture.invalid/terr",
                                   work_id="work-terr")
        topic = graph.add("topic", "krylov solver territory topic", "Krylov solver territory topic",
                          territory["root"], "bridged_thaw", .8,
                          bridge_hypothesis={"external_domain": "adjoint territory"})
        workflow.commit()

        action_id = workflow.store.enqueue(
            "search", {"node_id": topic, "provider_id": "host-fixture", "region_id": "root",
                       "query": "krylov preconditioner territory search",
                       "grammar_version": 1, "search_decision_version": 1},
            identity=["tc06", "search"])
        graph.bind(action_id, topic)
        workflow.commit()
        action = action_by_id(workflow, action_id)

        rows = search_rows(
            ("https://external.invalid/out-1", .78, "read", "work-out-1", False),
            ("https://external.invalid/out-2", .78, "read", "work-out-2", False),
            ("https://external.invalid/out-3", .78, "read", "work-out-3", False))
        query = action["payload"]["query"]
        response = {"results": rows,
                    "search_assessment": {"executed_query": query,
                                          "query_reason": "territory deepening",
                                          "goal_link": "verified structural transfer",
                                          "selection_reason": "three useful external works",
                                          "reviewed_count": 3},
                    "raw_ref": write_search_receipt(workflow, action_id, query, rows),
                    "neighbors": [], "additional_queries": [], "usage": {"tool_calls": 1}}
        with workflow.store.transaction():
            assessment = workflow._search_result(action, response)
        # The full density is preserved: three distinct out-of-scope works are read.
        read_actions = [a for a in workflow.store.actions(("pending",))
                        if a["kind"] == "read"
                        and graph.nodes[a["payload"]["node_id"]].get("territory_id") == territory["root"]]
        assert len(read_actions) >= 3
        for node in (graph.nodes[a["payload"]["node_id"]] for a in read_actions):
            assert node["zone"] == "bridged_domain"
            assert node["territory_id"] == territory["root"]

        # A territory read may honestly answer in_scope=false and stay relevant.
        read = read_actions[0]
        try:
            workflow.mailbox.prepare(workflow.request(read))
        except HostSearchPending:
            pass
        uri = read["payload"]["url"]
        dispatched_paper = json.loads(
            workflow.mailbox._path("requests", read["action_id"]).read_text(encoding="utf-8")).get("paper") or {}
        read_work_id = dispatched_paper.get("work_id") or read["payload"].get("work_id") or uri
        excerpt = "An external derivation reduces the iteration count with a Krylov subspace."
        path = tmp_path / "raw" / f"{hashlib.sha256(uri.encode()).hexdigest()[:16]}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"protocol": "isolated-native-web-v1",
                                    "text": f'Source: open({{"ref_id":"{uri}"}})\nL1: {excerpt}'}),
                        encoding="utf-8")
        review = {"decision": "relevant", "evidence_level": "abstract", "facets": ["topic"],
                  "rationale": "territory-relevant external work", "source_excerpt": excerpt,
                  "read_ref": path.relative_to(tmp_path).as_posix(), "work_id": read_work_id,
                  "relevance": .82, "in_scope": False, "scope_reason": "outside the original narrow target"}
        with workflow.store.transaction():
            workflow._read_result(read, {"review": review,
                                         "neighbors": [
                                             {"title": "territory neighbour one", "query": "territory neighbour one",
                                              "relation": "related_mechanism", "relevance": .75,
                                              "in_scope": False, "scope_reason": "outside original scope"},
                                             {"title": "territory neighbour two", "query": "territory neighbour two",
                                              "relation": "related_mechanism", "relevance": .75,
                                              "in_scope": False, "scope_reason": "outside original scope"}],
                                         "links": [{"url": "https://external.invalid/cited",
                                                    "title": "cited territory work",
                                                    "relation": "citation", "in_scope": False,
                                                    "scope_reason": "outside original scope"}],
                                         "usage": {"tool_calls": 0}})
        stored = workflow.state["reviews"][uri]
        assert "zone" not in stored and "territory_id" not in stored
        assert graph.review_zone(uri, stored) == "bridged_domain"
        assert graph.review_territory(uri, stored) == territory["root"]
        neighbours = [node for node in graph.nodes.values()
                      if node.get("query", "").startswith("territory neighbour")]
        assert len(neighbours) == 2
        parent_depth = graph.nodes[read["payload"]["node_id"]].get("territory_depth") or 0
        for node in neighbours:
            assert node["zone"] == "bridged_domain"
            assert node["territory_id"] == territory["root"]
            assert node["territory_depth"] == parent_depth + 1
        assert any(relation["to"] == "https://external.invalid/cited"
                   for relation in workflow.state["relations"])

        # A low-relevance out-of-scope territory verdict is rejected by the floor.
        second = read_actions[1]
        try:
            workflow.mailbox.prepare(workflow.request(second))
        except HostSearchPending:
            pass
        second_paper = json.loads(
            workflow.mailbox._path("requests", second["action_id"]).read_text(encoding="utf-8")).get("paper") or {}
        second_work = second_paper.get("work_id") or second["payload"].get("work_id") or second["payload"]["url"]
        bad_excerpt = "Unrelated numerical appendix without mechanism transfer."
        bad_path = tmp_path / "raw" / f"{hashlib.sha256(second['payload']['url'].encode()).hexdigest()[:16]}.json"
        bad_path.parent.mkdir(parents=True, exist_ok=True)
        bad_path.write_text(json.dumps({"protocol": "isolated-native-web-v1",
                                        "text": f'Source: open({{"ref_id":"{second["payload"]["url"]}"}})\nL1: {bad_excerpt}'}),
                            encoding="utf-8")
        with pytest.raises(ValueError, match="relevance >= 0.40"):
            workflow._read_result(second, {"review": {
                "decision": "relevant", "evidence_level": "abstract", "facets": ["topic"],
                "rationale": "weak", "source_excerpt": bad_excerpt,
                "read_ref": bad_path.relative_to(tmp_path).as_posix(), "work_id": second_work,
                "relevance": .2, "in_scope": False, "scope_reason": "outside"}, "neighbors": [], "links": [],
                "usage": {"tool_calls": 0}})
        assert HORIZON_MIN_RELEVANCE == 0.40
    finally:
        workflow.close()

    # The campaign-side sanitizer grants the same territory protection.
    from run_zcode_pinn_campaign import PLAN, JUDGE, sanitize_judgment_packet
    plan = {"tasks": [{"id": "p1", "kind": "search", "node": {"zone": "bridged_domain"},
                       "query": "krylov preconditioner territory search"}]}
    fixed = sanitize_judgment_packet(PLAN, plan, {"tasks": [{"id": "p1", "query": "",
                                                             "query_reason": "", "goal_link": ""}]})
    assert fixed["tasks"][0]["query"] == "krylov preconditioner territory search"

    search_task = {"id": "s1", "kind": "search", "node": {"zone": "bridged_domain"},
                   "candidates": [{"candidate_id": "c1", "title": "K",
                                   "url": "https://external.invalid/out-1",
                                   "exact_identity": "work-out-1"}], "density": 3}
    fixed = sanitize_judgment_packet(JUDGE, {"tasks": [search_task]}, {"tasks": [{
        "id": "s1", "selection_reason": "outside original scope but relevant",
        "shortfall_reason": "", "neighbors": [], "decisions": [{
            "candidate_id": "c1", "in_scope": False, "scope_reason": "outside original target",
            "work_id": "work-out-1", "relevance": .78, "selection": "read",
            "selection_reason": "territory relevance"}]}]})
    decision = fixed["tasks"][0]["decisions"][0]
    assert decision["selection"] == "read"
    assert decision["in_scope"] is False

    read_task = {"id": "r1", "kind": "read", "node": {"zone": "bridged_domain"},
                 "content": "e1 An external Krylov derivation reduces iterations.",
                 "facets": ["topic"], "access_blocked": False}
    fixed = sanitize_judgment_packet(JUDGE, {"tasks": [read_task]}, {"tasks": [{
        "id": "r1", "review": {"decision": "relevant", "evidence_level": "abstract",
                               "facets": ["topic"], "rationale": "external relevance",
                               "excerpt_id": "e1", "relevance": .82, "in_scope": False,
                               "scope_reason": "outside original target"},
        "links": [], "neighbors": []}]})
    assert fixed["tasks"][0]["review"]["decision"] == "relevant"

    expand_task = {"id": "x1", "kind": "expand", "node": {"zone": "bridged_domain"}}
    fixed = sanitize_judgment_packet(JUDGE, {"tasks": [expand_task]}, {"tasks": [{
        "id": "x1", "rationale": "territory neighbours", "has_more": False,
        "neighbors": [{"title": "N", "query": "krylov neighbour", "relation": "related_mechanism",
                       "relevance": .7, "in_scope": False, "scope_reason": "outside"}]}]})
    assert fixed["tasks"][0]["neighbors"][0]["in_scope"] is False


# --------------------------------------------------------------------------- TC-07
def test_tc07_lateral_bridge_verified_connects_without_disturbing_depths(tmp_path):
    start(tmp_path, config())
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        holder = graph.add("topic", "core holder", "Core Holder", "origin", "nearby_topic", .9)
        one = make_territory(workflow, label="krylov territory one",
                             words="krylov preconditioner schur complement",
                             uri="https://fixture.invalid/t-one", work_id="work-t-one")
        two = make_territory(workflow, label="krylov territory two",
                             words="krylov preconditioner multigrid cycle",
                             uri="https://fixture.invalid/t-two", work_id="work-t-two",
                             parent=holder)
        workflow.commit()
        depth_one = graph.nodes[one["root"]]["depth"]
        depth_two = graph.nodes[two["root"]]["depth"]
        assert depth_one != depth_two  # cross-depth lateral edge

        action_ids = workflow._screen_lateral_candidates(one["root"])
        assert len(action_ids) == 1
        action = action_by_id(workflow, action_ids[0])
        payload = action["payload"]
        assert payload["bridge_scope"] == "lateral"
        assert set(payload["shared_mechanism_words"]) >= {"krylov", "preconditioner"}
        assert payload["left_node_id"] and payload["right_node_id"]

        workflow._verify_bridge(action, {
            "verified": True, "intrinsic_link_type": "transferable_solver",
            "scores": {"structural_form": .9, "operator_correspondence": .85,
                       "invariant_conservation": .8, "transferability": .9},
            "rationale": "The Krylov preconditioner transfers between both solvers.",
            "evidence_refs": [payload["core_evidence"]["url"], payload["horizon_evidence"]["url"]],
            "read_refs": [payload["core_evidence"]["read_ref"], payload["horizon_evidence"]["read_ref"]]})
        workflow.commit()

        edges = [edge for edge in graph.data["edges"] if edge["kind"] == "verified_lateral_bridge"]
        assert len(edges) == 1
        assert graph.errors() == []
        assert graph.nodes[one["root"]]["depth"] == depth_one
        assert graph.nodes[two["root"]]["depth"] == depth_two
        status = graph.status()
        assert status["lateral_bridges"] and status["lateral_bridges"][0]["link_type"] == "transferable_mechanism"
        assert status["negative_lateral_bridges_count"] == 0
        assert graph.review_zone(one["uri"], workflow.state["reviews"][one["uri"]]) == "bridged_domain"
    finally:
        workflow.close()
    audit = check(tmp_path)
    assert audit["ok"] is True and audit["errors"] == []


# --------------------------------------------------------------------------- TC-08
def test_tc08_no_overlap_skips_and_rejected_lateral_keeps_both_domains(tmp_path):
    start(tmp_path, config())
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        one = make_territory(workflow, label="krylov territory one",
                             words="krylov preconditioner schur complement",
                             uri="https://fixture.invalid/t-one", work_id="work-t-one")
        disjoint = make_territory(workflow, label="metamorphic testing territory",
                                  words="mutation testing oracle adequacy coverage",
                                  uri="https://fixture.invalid/t-disjoint", work_id="work-t-disjoint")
        overlapping = make_territory(workflow, label="krylov territory two",
                                     words="krylov preconditioner multigrid cycle",
                                     uri="https://fixture.invalid/t-overlap", work_id="work-t-overlap")
        workflow.commit()

        # TC-08a: no shared non-generic mechanism words -> nothing is queued.
        assert [entry for entry in graph.data.get("checked_lateral_pairs", [])
                if "krylov territory one" in str(entry)] == []
        queued = workflow._screen_lateral_candidates(one["root"])
        actions = [action_by_id(workflow, action_id) for action_id in queued]
        assert {action["payload"]["right_side"] for action in actions} == {overlapping["root"]}
        assert not any(action["payload"].get("right_side") == disjoint["root"] for action in actions)
        assert any(entry for entry in graph.data["checked_lateral_pairs"])

        # TC-08b: overlap exists, the audit rejects it, and neither domain is sealed.
        action = actions[0]
        payload = action["payload"]
        workflow._verify_bridge(action, {
            "verified": False, "intrinsic_link_type": "none",
            "scores": {"structural_form": .2, "operator_correspondence": .1,
                       "invariant_conservation": .1, "transferability": .1},
            "rationale": "Only generic numerical vocabulary overlaps; no transferable mechanism.",
            "evidence_refs": [payload["core_evidence"]["url"], payload["horizon_evidence"]["url"]],
            "read_refs": [payload["core_evidence"]["read_ref"], payload["horizon_evidence"]["read_ref"]]})
        workflow.commit()

        assert not any(edge["kind"] == "verified_lateral_bridge" for edge in graph.data["edges"])
        assert len(workflow.state["negative_lateral_bridges"]) == 1
        assert workflow.state["negative_lateral_bridges"][0]["link_type"] == "none"
        for root_id in (one["root"], overlapping["root"], disjoint["root"]):
            assert graph.nodes[root_id]["zone"] == "bridged_domain"
            assert graph.data["territories"][root_id]["status"] == "active"
        status = graph.status()
        assert status["lateral_bridges"] == []
        assert status["negative_lateral_bridges_count"] == 1
        assert graph.errors() == []
    finally:
        workflow.close()
    audit = check(tmp_path)
    assert audit["ok"] is True and audit["errors"] == []


# --------------------------------------------------------------------------- TC-09
def test_tc09_step140_resume_migrates_territories_and_settles_empty_pods(tmp_path):
    start(tmp_path, config(agents=4, max_pending=2))
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        # One legacy promoted bridged root without a territory record.
        legacy_root = graph.add("topic", "legacy bridged domain", "Legacy Bridged Domain",
                                "origin", "nearby_topic", .9, zone="bridged_domain",
                                bridge_hypothesis={"external_domain": "legacy external domain",
                                                   "structural_mechanism": "legacy mechanism transfer"})
        graph.nodes[legacy_root]["horizon_root"] = legacy_root
        children = []
        for index in range(5):
            child = graph.add("topic", f"legacy thawed subtopic {index}",
                              f"Legacy thawed subtopic {index}", legacy_root, "bridged_thaw", .85)
            graph.nodes[child]["zone"] = "bridged_domain"
            action_id = graph.search(f"legacy thawed subtopic {index}", "host-fixture", "root",
                                     parent=legacy_root, title=f"Legacy thawed subtopic {index}")
            children.append((child, action_id))
        # Two dangling empty speculative roots with one filtered query each.
        empty_pods = []
        for index in range(2):
            root = graph.add("topic", f"dangling empty pod {index}", f"Dangling empty pod {index}",
                             "origin", "speculative_leap", .5, zone="speculative_horizon",
                             bridge_hypothesis={"external_domain": f"empty domain {index}",
                                                "structural_mechanism": f"empty mechanism {index}",
                                                "isomorphism_claim": f"dangling empty probe {index}"})
            graph.nodes[root]["horizon_root"] = root
            graph.nodes[root]["horizon_ttl"] = 2
            graph.nodes[root]["visits"] = 1
            graph.nodes[root]["frozen_horizon_candidates"] = {
                "neighbors": [{"title": "retry probe", "query": f"retry empty pod query {index}",
                               "relation": "related_mechanism", "relevance": .7}],
                "links": [], "queries": [], "sources": []}
            empty_pods.append(root)
        workflow.commit()
        # Simulate the legacy save: no territory record, no territory ids.
        assert "territories" not in graph.data or not graph.data["territories"]
        for child, _ in children:
            assert "territory_id" not in graph.nodes[child]
    finally:
        workflow.close()

    advance(tmp_path, export=False)
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        territories = graph.data["territories"]
        assert legacy_root in territories
        record = territories[legacy_root]
        assert record["status"] == "active"
        assert len(record["agents"]) == 2
        for agent_id in record["agents"]:
            assert agent_id in workflow.coordinator.agents
            assert graph.data["workers"][agent_id]["territory_id"] == legacy_root
        for child, _ in children:
            node = graph.nodes[child]
            assert node["zone"] == "bridged_domain"
            assert node["territory_id"] == legacy_root
            assert node["territory_depth"] == 1
        child_actions = [action for action in workflow.store.actions(("waiting_external",))
                         if graph.nodes[action["payload"]["node_id"]].get("territory_id") == legacy_root]
        assert child_actions
        assert all(action["payload"]["agent_id"] in record["agents"] for action in child_actions)
        for root in empty_pods:
            node = graph.nodes[root]
            assert node["empty_pod_retries"] == 1
            retries = [action for action in workflow.store.actions()
                       if action["kind"] == "search"
                       and graph.nodes.get(action["payload"].get("node_id"), {}).get("horizon_root") == root]
            assert retries
        status = graph.status()
        assert status["territories"] and status["territories"][0]["max_territory_depth"] >= 1
        assert status["lateral_bridges"] == []
        assert status["negative_lateral_bridges_count"] == 0
        assert graph.errors() == []
    finally:
        workflow.close()
    audit = check(tmp_path)
    assert audit["ok"] is True and audit["errors"] == []


# --------------------------------------------------------------------------- TC-10
def test_tc10_search_domain_has_zero_hardcoded_subject_terms():
    banned = ["physics-informed", "physics informed", "gauss-newton", "navier-stokes", "burgers"]
    hits = [(path.name, word) for path in pathlib.Path(ROOT, "search_domain").glob("*.py")
            for word in banned if word in path.read_text(encoding="utf-8").lower()]
    assert not hits, hits