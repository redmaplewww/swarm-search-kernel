"""v4.1 locked-baseline deterministic acceptance suite: TC-01..TC-05.

Every case runs in pytest ``tmp_path`` only; ``artifacts/`` is never touched.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from search_domain import zones
from search_domain.campaign import start
from search_domain.epistemic import (
    CLOSED_FUNCTION_WORDS, CorpusIDF, STRUCTURAL_LINK_TYPES, count_distinct_non_function_tokens,
    cosine_idf, is_structural_witness, outcome_blocked, review_access_state, structural_tokens,
    weighted_jaccard,
)
from search_domain.isolated_host import (
    _access_state_for_windows, _window_query_tokens, deanchored_neighbors,
    receipt_windows,
)
from search_domain.memory import SearchMemory
from search_domain.models import Option
from search_domain.traversal import (
    action_budget, contains_forbidden_anchor, extract_forbidden_anchors, harvest_state,
    normalize_anchor_text, query_identity, query_key,
)
from search_domain.workflow import ActiveWorkflow, check


# --------------------------------------------------------------------------- helpers
def settings(**overrides):
    base = {
        "mode": "active", "strategy": "traversal", "source_mode": "fixture",
        "goal": "origin topic", "agents": 6, "request_budget": 200, "read_budget": 200,
        "expansion_budget": 200, "tool_budget": 2000, "max_pending": 6,
        "step_size": 1, "density": 2, "precision": .5, "ai_search_decisions": False,
        "bridge_cadence_actions": 10 ** 6, "territory_action_budget": 24,
        "territory_agents_per_domain": 2,
        "routes": [{"id": "host-fixture", "facet": "topic", "queries": ["origin topic"]}],
    }
    base.update(overrides)
    return base


def action_by_id(workflow, action_id):
    return next(action for action in workflow.store.actions() if action["action_id"] == action_id)


def raw_receipt(workflow, uri, body, name=None):
    path = workflow.directory / "raw" / (name or (hashlib.sha256(uri.encode()).hexdigest()[:16] + ".json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "protocol": "isolated-native-web-v1",
        "text": f'Source: open({{"ref_id":"{uri}"}})\n' + body,
    }), encoding="utf-8")
    return path.relative_to(workflow.directory).as_posix()


def ensure_option(workflow, uri, title):
    for option in workflow.ledger.options.values():
        if uri in option.evidence_refs:
            return option
    option = Option("web-" + hashlib.sha1(uri.encode()).hexdigest()[:20], "root", title,
                    evidence_refs=[uri])
    workflow.ledger.add_option(option)
    return option


def add_source(workflow, uri, *, parent="origin", title=None, work_id=None, excerpt,
               zone="core", horizon_root=None, territory_id=None, relevance=.9,
               mechanism=True, access="complete", branch_topic=None):
    graph = workflow.traversal
    parent_id = branch_topic or parent
    fields = {"zone": zone}
    if horizon_root:
        fields["horizon_root"] = horizon_root
    if territory_id:
        fields["territory_id"] = territory_id
    node_id = graph.add("source", uri, title or uri, parent_id, "search_result", relevance, **fields)
    if work_id:
        graph.nodes[node_id]["work_id"] = work_id
    read_ref = raw_receipt(workflow, uri, excerpt)
    review = {"decision": "relevant", "mechanism_exposed": mechanism,
              "access_state": access, "facets": ["topic"],
              "rationale": "verbatim structural evidence", "source_excerpt": excerpt,
              "read_ref": read_ref, "work_id": work_id or uri, "relevance": relevance,
              "node_id": node_id}
    workflow.state["reviews"][uri] = review
    workflow.state["sources"].setdefault(uri, {"url": uri, "title": title or uri,
                                               "queries": [], "providers": []})
    ensure_option(workflow, uri, title or uri)
    return node_id, review


def add_branch(workflow, name):
    graph = workflow.traversal
    return graph.add("topic", f"branch {name}", f"Branch {name}", "origin",
                     "nearby_topic", .9)


def add_pod(workflow, *, launch_node, query, external_domain, mechanism,
            work_id="work-ext", uri="https://external.invalid/pod", excerpt=None):
    graph = workflow.traversal
    hypothesis = {
        "launch_node": {"node_id": launch_node, "kind": graph.nodes[launch_node]["kind"],
                        "branch": graph.nodes[launch_node].get("branch"),
                        "title": graph.nodes[launch_node]["title"]},
        "core_witness": None,
        "source_node_id": launch_node,
        "external_domain": external_domain,
        "structural_mechanism": mechanism,
        "isomorphism_claim": query,
    }
    root = graph.add("topic", query, query, launch_node, "speculative_leap", .8,
                     zone="speculative_horizon", bridge_hypothesis=hypothesis)
    graph.nodes[root]["horizon_root"] = root
    graph.nodes[root]["horizon_ttl"] = 2
    graph.nodes[root]["frozen_horizon_candidates"] = {"neighbors": [], "links": [],
                                                      "queries": [], "sources": []}
    excerpt = excerpt or (f"{external_domain} exposes a transferable {mechanism} mechanism "
                          f"through {query}")
    source_id, review = add_source(workflow, uri, parent=root, title=external_domain,
                                   work_id=work_id, excerpt=excerpt,
                                   zone="speculative_horizon", horizon_root=root,
                                   relevance=.82)
    graph.nodes[source_id]["visits"] = 1
    return {"root": root, "uri": uri, "work_id": work_id, "source": source_id,
            "review": review, "hypothesis": hypothesis}


# --------------------------------------------------------------------------- TC-01
def test_tc01_zone_algebra_query_identity_cross_zone_and_new_pod_root(tmp_path):
    assert zones.QUARANTINE_ZONES == frozenset({"speculative_horizon"})
    assert zones.SEALED_ZONES == frozenset({"unmatched_horizon", "falsified_horizon"})
    assert zones.FENCED_ZONES == zones.QUARANTINE_ZONES | zones.SEALED_ZONES
    assert zones.HARVEST_ZONES == frozenset({"core", "bridged_domain"})
    assert zones.ALL_ZONES == zones.HARVEST_ZONES | zones.FENCED_ZONES
    assert zones.NON_TREE_EDGE_KINDS == frozenset({"verified_lateral_bridge", "cross_zone_hit"})
    assert query_identity(" A  B ") == query_key("A B") + " "
    assert query_identity("A B", "token") == query_key("A B") + " token"

    start(tmp_path, settings())
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        first = graph.search("alpha beta", "host-fixture", "root", parent=None)
        identity = query_identity("alpha beta")
        assert identity in graph.data["queries"]
        first_node = graph.data["queries"][identity][0]
        assert graph.nodes[first_node]["zone"] == "core"
        assert graph.nodes[first_node]["query"].strip() == "alpha beta"
        before = graph.data["duplicates"]
        reused = graph.search("Alpha   Beta", "host-fixture", "root", parent=None, relevance=.99)
        assert reused == first
        assert graph.data["duplicates"] == before + 1
        assert graph.nodes["origin"]["relevance"] is None

        core = graph.add("topic", "core parent", "Core Parent", "origin", "nearby_topic", .9)
        graph.data["tasks"]["act-core"] = core
        harbor = graph.add("topic", "harbor", "Harbor", "origin", "speculative_leap", .5,
                           zone="speculative_horizon")
        graph.nodes[harbor]["horizon_root"] = harbor
        graph.nodes[harbor]["horizon_ttl"] = 2
        graph.data["queries"][query_identity("harbor")] = [harbor, "cross-action"]
        graph.search("harbor", "host-fixture", "root", parent="act-core", relevance=.99)
        edge = next(edge for edge in graph.data["edges"]
                    if edge["from"] == core and edge["to"] == harbor)
        assert edge["kind"] == "cross_zone_hit"
        assert graph.nodes[harbor]["zone"] == "speculative_horizon"
        assert graph.nodes[harbor]["horizon_root"] == harbor
        assert graph.nodes[harbor]["relevance"] == .5

        uri = "https://external.invalid/harbor-source"
        source_id = graph.add("source", uri, "Harbor Source", harbor, "search_result", .42,
                              zone="speculative_horizon", horizon_root=harbor)
        graph.data.setdefault("papers", {})["work-harbor"] = {"work_id": "work-harbor", "urls": [uri],
                                               "node_id": source_id, "preferred_url": uri}
        graph.source(uri, "Harbor Source", "act-core", relevance=.97, zone="core")
        cross_edges = [edge for edge in graph.data["edges"]
                       if edge["from"] == core and edge["to"] == source_id]
        assert cross_edges and cross_edges[-1]["kind"] == "cross_zone_hit"
        assert graph.nodes[source_id]["zone"] == "speculative_horizon"
        assert graph.nodes[source_id]["horizon_root"] == harbor
        assert graph.nodes[source_id]["relevance"] == .42

        add_source(workflow, "https://fixture.invalid/core-witness", title="Core Witness",
                   work_id="work-core", excerpt="A shared invariant balances the residual term.")
        leap = graph.leap_expand(core, extra={"external_domain": "external field",
                                              "structural_mechanism": "shared invariant"})
        graph.expanded(action_by_id(workflow, leap), {
            "rationale": "external structural analogue", "has_more": False,
            "neighbors": [{"title": "Steal based scheduler", "query": "steal based scheduler",
                           "relation": "related_mechanism", "relevance": .7}]})
        new_pod = next(node for node in graph.nodes.values()
                       if node.get("query") == "steal based scheduler")
        assert new_pod["zone"] == "speculative_horizon"
        assert new_pod["horizon_root"] == new_pod["id"]
        assert int(new_pod["horizon_ttl"]) >= 1
        workflow.commit()
    finally:
        workflow.close()


# --------------------------------------------------------------------------- TC-02
def test_tc02_review_pointer_harvest_state_bridge_split_and_late_response(tmp_path):
    assert harvest_state({"decision": "relevant", "mechanism_exposed": True,
                          "access_state": "blocked"}) == "uncertain_blocked"
    assert harvest_state({"decision": "irrelevant"}) == "excluded_irrelevant"
    assert harvest_state({"decision": "uncertain"}) == "uncertain_unverified"
    assert harvest_state({"decision": "relevant"}, "core") == "harvested_core"
    assert harvest_state({"decision": "relevant"}, "bridged_domain", "reference_only") == "verified_reference"
    assert harvest_state({"decision": "relevant"}, "bridged_domain") == "harvested_territory"
    assert harvest_state({"decision": "relevant"}, "speculative_horizon") == "quarantined_witness"
    assert harvest_state({"decision": "relevant"}, "unmatched_horizon") == "unmatched_witness"
    assert harvest_state({"decision": "relevant"}, "falsified_horizon") == "falsified_witness"

    start(tmp_path, settings())
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        uri = "https://fixture.invalid/pointer-source"
        source_id, review = add_source(
            workflow, uri, title="Pointer Source", work_id="work-pointer",
            excerpt="The work-stealing deque exposes a concrete victim selection mechanism.")
        assert graph.review_zone(uri, review) == "core"
        legacy = {"decision": "relevant", "evidence_level": "abstract",
                  "source_excerpt": "legacy excerpt"}
        assert graph.review_zone(uri, legacy) == "core"

        # A real read keeps only the immutable node pointer on the review.
        action = {"action_id": "0" * 24, "kind": "read",
                  "payload": {"url": uri, "node_id": source_id}}
        request_file = workflow.mailbox._path("requests", action["action_id"])
        request_file.parent.mkdir(parents=True, exist_ok=True)
        request_file.write_text("{}", encoding="utf-8")
        stored_review = {"decision": "relevant", "mechanism_exposed": True,
                         "access_state": "complete", "facets": ["topic"],
                         "rationale": "concrete mechanism", "source_excerpt": review["source_excerpt"],
                         "read_ref": review["read_ref"], "work_id": "work-pointer",
                         "relevance": .9, "in_scope": True, "scope_reason": "in scope"}
        with workflow.store.transaction():
            workflow._read_result(action, {"review": stored_review, "neighbors": [], "links": []})
            workflow.commit()
        stored = workflow.state["reviews"][uri]
        assert stored["node_id"] == source_id
        assert "zone" not in stored and "territory_id" not in stored and "horizon_root" not in stored
        assert graph.review_zone(uri, stored) == "core"

        # Merging an alias never flips the review's resolved zone.
        alias = "https://fixture.invalid/pointer-alias"
        alias_id = graph.add("source", alias, "Alias", "origin", "search_result", .5,
                             zone="speculative_horizon")
        graph.nodes[alias_id]["horizon_root"] = alias_id
        graph.group_paper({"work_id": "work-pointer", "urls": [uri, alias],
                           "preferred_url": uri, "reason": "same work"})
        assert graph.review_zone(uri, stored) == "core"
        assert graph.nodes[alias_id]["zone"] == "speculative_horizon"

        # bridge_hypothesis split: launch node + core witness, no duplicated excerpt.
        leap = graph.leap_expand(graph.nodes[source_id]["id"],
                                 extra={"external_domain": "external", "isomorphism_claim": "claim"})
        hypothesis = action_by_id(workflow, leap)["payload"]["bridge_hypothesis"]
        assert hypothesis["launch_node"]["node_id"] == source_id
        assert hypothesis["core_witness"]["url"] == uri
        assert hypothesis["core_witness"]["title"] == "Pointer Source"
        assert "excerpt" not in hypothesis["core_witness"]
        assert hypothesis["source_url"] == hypothesis["core_witness"]["url"]
        assert hypothesis["source_work_id"] == hypothesis["core_witness"]["work_id"]

        # A sealed pod supersedes late work; a late response cannot re-enter core.
        pod = add_pod(workflow, launch_node=source_id, query="late response probe",
                      external_domain="late field", mechanism="late mechanism")
        pending = workflow.store.enqueue(
            "read", {"url": pod["uri"], "node_id": pod["source"]},
            identity=["late-response"])
        workflow._transition_pod_state(pod["root"], "unmatched_horizon")
        assert action_by_id(workflow, pending)["status"] == "superseded"
        assert all(node["zone"] == "unmatched_horizon"
                   for node in graph.horizon_pod(pod["root"]))
        assert all(int(node.get("horizon_ttl") or 0) == 0
                   for node in graph.horizon_pod(pod["root"]))
        assert graph.errors() == []
        workflow.commit()
    finally:
        workflow.close()


# --------------------------------------------------------------------------- TC-03
def test_tc03_receipt_windows_short_documents_access_state_and_witness(tmp_path):
    lines = [f"// boilerplate line {index} " + ("x" * 70) for index in range(80)]
    lines[60] = "fn workStealExclusive(queue: &Deque) -> Task { queue.stealBatch() }"
    long_text = "\n".join(lines)
    function_offset = len("\n".join(lines[:60]))
    assert function_offset > 4200
    windows = receipt_windows(long_text, structural_tokens("work steal exclusive scheduler"))
    assert len(windows) == 4
    covered = {index for window in windows
               for index in range(window["start_line"], window["end_line"] + 1)}
    assert 60 in covered
    assert [window["id"] for window in windows] == ["w1", "w2", "w3", "w4"]

    pep8 = "def steal(): return 1"
    assert receipt_windows(pep8, structural_tokens("steal"))[0]["text"] == pep8
    chinese_law = "任何单位和个人不得利用工作窃取调度器破坏生产秩序并逃避监管责任。"
    assert len(chinese_law) >= 30
    all_lines = pep8.splitlines() + chinese_law.splitlines() + ["a demo repository"]
    one_window = receipt_windows("\n".join(all_lines), structural_tokens("steal 调度器"),
                                 window_lines=12)
    assert _access_state_for_windows(all_lines, one_window, False) == "complete"
    assert _access_state_for_windows(all_lines, [], False) == "partial"
    subset = [{"start_line": 0, "end_line": 0, "text": all_lines[0], "id": "w1"}]
    assert _access_state_for_windows(all_lines, subset, False) == "partial"

    config = {"goal": "protein folding pathway"}
    request = {"node": {"zone": "speculative_horizon", "query": "work stealing scheduler"},
               "bridge_hypothesis": {"external_domain": "actor mailbox",
                                     "structural_mechanism": "message passing",
                                     "isomorphism_claim": "mailbox scheduling"}}
    tokens = _window_query_tokens(request, config)
    assert "protein" not in tokens and "folding" not in tokens
    assert "actor" in tokens and "mailbox" in tokens and "stealing" in tokens

    witness = {"decision": "relevant", "mechanism_exposed": True, "access_state": "complete",
               "source_excerpt": chinese_law}
    assert is_structural_witness(witness)
    shell = {"decision": "relevant", "mechanism_exposed": False, "access_state": "complete",
             "source_excerpt": "This repository is a demo."}
    assert not is_structural_witness(shell)
    hollow = {"decision": "relevant", "mechanism_exposed": True, "access_state": "complete",
              "source_excerpt": "repository"}
    assert not is_structural_witness(hollow)
    assert count_distinct_non_function_tokens(chinese_law) >= 3
    assert all(word not in CLOSED_FUNCTION_WORDS for word in ("state", "rate", "time", "space",
                                                              "level", "network", "model"))

    start(tmp_path, settings())
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        core = graph.add("topic", "hollow branch", "Hollow Branch", "origin", "nearby_topic", .9)
        add_source(workflow, "https://fixture.invalid/hollow-core", parent=core,
                   title="Hollow shell", work_id="work-hollow",
                   excerpt="one sentence shell wrapper", mechanism=False)
        assert graph._core_evidence_ranked() == []
        pod = add_pod(workflow, launch_node=core, query="hollow external probe",
                      external_domain="hollow field", mechanism="hollow mechanism",
                      uri="https://external.invalid/hollow",
                      excerpt="repository")
        assert graph.horizon_evidence(pod["root"]) == []
        workflow.commit()
    finally:
        workflow.close()

    # F-1: the memory cache identity version is explicitly ssk-v4.1.
    memory = SearchMemory(tmp_path / "memory")
    try:
        identity = SearchMemory.identity(settings(), {"kind": "read",
            "payload": {"url": "https://fixture.invalid/x", "node_id": "source-x"}},
            {"grammar": {"history": [], "current": {}}, "regions": {"root": {}},
             "proposals": {}})
        assert identity["context"]["response_contract"] == "ssk-v4.1"

        # F-2: an access-blocked read is never cached.
        directory = tmp_path / "cache-run"
        directory.mkdir()
        raw = directory / "raw.txt"
        raw.write_text("blocked receipt", encoding="utf-8")
        action = {"action_id": "blocked-read", "seq": 1, "kind": "read", "status": "completed",
                  "payload": {"url": "https://fixture.invalid/blocked"},
                  "result_hash": None, "error": None}
        blocked_response = {"review": {"access_state": "blocked", "read_ref": "raw.txt",
                                       "source_excerpt": "blocked"},
                            "usage": {"tool_calls": 1}}
        identity_dict = {"request_key": "blocked-key", "comparison_key": "compare",
                         "strategy_id": "s", "strategy_version": "v", "context": {}}
        memory.conn.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)",
                            ("run", str(directory), "scope", settings()["goal"],
                             "fixture", "{}", 0.0))
        memory._sync_attempt("run", "scope", action, identity_dict,
                             (blocked_response, json.dumps(blocked_response)),
                             False, directory, settings(), 0.0)
        assert memory.conn.execute("SELECT COUNT(*) FROM cache WHERE request_key=?",
                                   ("blocked-key",)).fetchone()[0] == 0
        healthy = {**action, "action_id": "healthy-read", "status": "completed"}
        healthy_response = {"review": {"access_state": "complete", "read_ref": "raw.txt",
                                       "source_excerpt": "readable"},
                            "usage": {"tool_calls": 1}}
        identity_dict = {**identity_dict, "request_key": "healthy-key"}
        memory._sync_attempt("run", "scope", healthy, identity_dict,
                             (healthy_response, json.dumps(healthy_response)),
                             False, directory, settings(), 0.0)
        assert memory.conn.execute("SELECT COUNT(*) FROM cache WHERE request_key=?",
                                   ("healthy-key",)).fetchone()[0] == 1
    finally:
        memory.close()


# --------------------------------------------------------------------------- TC-04
def test_tc04_cjk_anchor_guard_rotation_branch_shortlist_and_refutation(tmp_path):
    config = settings(goal="基于工作窃取调度的线程池：协程调度器与任务窃取",
                      routes=[{"id": "host-fixture", "facet": "topic",
                               "queries": ["基于工作窃取调度的线程池", "协程调度器任务窃取"]}])
    anchors = extract_forbidden_anchors(config)
    assert anchors
    assert contains_forbidden_anchor("基于工作窃取调度的线程池", anchors)
    assert contains_forbidden_anchor("工作窃取", anchors)
    assert contains_forbidden_anchor("actor mailbox scheduler", anchors) is None
    assert normalize_anchor_text("工作-窃取_调度") == "工作 窃取 调度"

    start(tmp_path, settings())
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        launch = graph.add("topic", "rotation launch", "Rotation Launch", "origin", "nearby_topic", .7)
        add_source(workflow, "https://fixture.invalid/rotation", parent=launch,
                   title="Rotation witness", work_id="work-rotation",
                   excerpt="work stealing scheduler exposes a concrete victim selection mechanism")
        graph.nodes[launch]["leap_count"] = 1
        graph.nodes[launch]["visits"] = 1
        chosen = graph._high_value_core_node()
        assert chosen is not None and chosen["id"] == launch

        # K<=3 branch-unique shortlist, including a sub-domain launch.
        branches = [add_branch(workflow, f"b{index}") for index in range(3)]
        for index, branch in enumerate(branches):
            add_source(workflow, f"https://fixture.invalid/core-{index}", parent=branch,
                       title=f"Core candidate {index}", work_id=f"work-core-{index}",
                       excerpt=f"candidate branch {index} exposes a distinct mechanism "
                               f"with invariant {index} and transfer rule {index}")
        pod = add_pod(workflow, launch_node=launch, query="external actor mailbox",
                      external_domain="actor mailbox", mechanism="message passing")
        action_id = workflow._maybe_queue_bridge(pod["root"])
        assert action_id is not None
        payload = action_by_id(workflow, action_id)["payload"]
        assert 1 <= len(payload["core_candidates"]) <= 3
        chosen_branches = [
            (graph.resolve_review_node(record["url"],
                workflow.state["reviews"][record["url"]]) or {}).get("branch")
            for record in payload["core_candidates"]]
        assert len(chosen_branches) == len(set(chosen_branches))

        # Sub-domain launch draws its origin pool from the territory.
        territory_root = graph.add("topic", "territory root", "Territory Root", "origin",
                                   "nearby_topic", .9, zone="bridged_domain")
        graph.nodes[territory_root]["horizon_root"] = territory_root
        territory_node, territory_review = add_source(
            workflow, "https://fixture.invalid/territory-witness", parent=territory_root,
            title="Territory witness", work_id="work-territory",
            excerpt="territory mechanism exposes a transferable invariant and rule",
            zone="bridged_domain", territory_id=territory_root)
        graph.ensure_territory(territory_root, label="territory", source_node_id=territory_node)

        # Verbatim refutation seals falsified; unsupported seals unmatched.
        refute_pod = add_pod(workflow, launch_node=launch, query="refute external probe",
                             external_domain="refute field", mechanism="refute mechanism",
                             uri="https://external.invalid/refute",
                             excerpt="The external derivation contradicts the stated invariant.")
        action = {"action_id": "verify-refute", "kind": "verify_bridge",
                  "payload": {"node_id": refute_pod["root"], "option_id": "option-refute",
                              "proposal_id": "proposal-refute", "horizon_root": refute_pod["root"],
                              "core_candidates": [{"url": "https://fixture.invalid/rotation",
                                                   "work_id": "work-rotation",
                                                   "read_ref": workflow.state["reviews"]
                                                   ["https://fixture.invalid/rotation"]["read_ref"],
                                                   "excerpt": "work stealing scheduler exposes a concrete victim selection mechanism"}],
                              "horizon_evidence": {"url": refute_pod["uri"],
                                                   "work_id": refute_pod["work_id"],
                                                   "read_ref": refute_pod["review"]["read_ref"],
                                                   "excerpt": refute_pod["review"]["source_excerpt"]}}}
        workflow.ledger.add_option(Option("option-refute", "root", "refute bridge"))
        workflow.state["effects"]["proposal-refute"] = {"status": "awaiting_result"}
        result = workflow._verify_bridge(action, {
            "selected_core_index": 1, "verified": False, "intrinsic_link_type": "none",
            "scores": {key: .1 for key in ("mechanism_correspondence", "invariant_preservation",
                                          "transfer_feasibility", "evidence_grounding")},
            "failure_mode": "refuted",
            "refutation_span": "The external derivation contradicts the stated invariant.",
            "rationale": "The two mechanisms conflict.",
            "evidence_refs": [action["payload"]["core_candidates"][0]["url"], refute_pod["uri"]],
            "read_refs": [action["payload"]["core_candidates"][0]["read_ref"],
                          refute_pod["review"]["read_ref"]]})
        assert result["failure_mode"] == "refuted"
        assert graph.nodes[refute_pod["root"]]["zone"] == "falsified_horizon"
        assert any(entry["horizon_root"] == refute_pod["root"]
                   for entry in workflow.state["negative_bridges"])

        unsupported = add_pod(workflow, launch_node=launch, query="unsupported external probe",
                              external_domain="unsupported field", mechanism="unsupported mechanism",
                              uri="https://external.invalid/unsupported")
        action = {"action_id": "verify-unsupported", "kind": "verify_bridge",
                  "payload": {"node_id": unsupported["root"], "option_id": "option-unsupported",
                              "proposal_id": "proposal-unsupported", "horizon_root": unsupported["root"],
                              "core_candidates": [{"url": "https://fixture.invalid/rotation",
                                                   "work_id": "work-rotation",
                                                   "read_ref": workflow.state["reviews"]
                                                   ["https://fixture.invalid/rotation"]["read_ref"],
                                                   "excerpt": "work stealing scheduler exposes a concrete victim selection mechanism"}],
                              "horizon_evidence": {"url": unsupported["uri"],
                                                   "work_id": unsupported["work_id"],
                                                   "read_ref": unsupported["review"]["read_ref"],
                                                   "excerpt": unsupported["review"]["source_excerpt"]}}}
        workflow.ledger.add_option(Option("option-unsupported", "root", "unsupported bridge"))
        workflow.state["effects"]["proposal-unsupported"] = {"status": "awaiting_result"}
        workflow._verify_bridge(action, {
            "selected_core_index": 1, "verified": False, "intrinsic_link_type": "none",
            "scores": {key: .1 for key in ("mechanism_correspondence", "invariant_preservation",
                                          "transfer_feasibility", "evidence_grounding")},
            "failure_mode": "unsupported", "rationale": "No shared invariant was found.",
            "evidence_refs": [action["payload"]["core_candidates"][0]["url"], unsupported["uri"]],
            "read_refs": [action["payload"]["core_candidates"][0]["read_ref"],
                          unsupported["review"]["read_ref"]]})
        assert graph.nodes[unsupported["root"]]["zone"] == "unmatched_horizon"
        assert workflow.state["probe_ledger"]

        # Two near-duplicate probes block all three entry points.
        fingerprint = "variational multiscale stabilisation for advection"
        workflow.state["probe_ledger"].extend([
            {"fp": fingerprint}, {"fp": "variational multiscale stabilisation of advection"}])
        assert outcome_blocked("Variational multiscale", fingerprint, workflow.state)
        assert workflow._empty_pod_retry_query({"title": fingerprint,
                                                "bridge_hypothesis": {}}) is None
        assert deanchored_neighbors([{"title": "Variational multiscale", "query": fingerprint}],
                                    [], state=workflow.state) == []
        pod_action = {"payload": {"node_id": launch, "bridge_hypothesis": {}}}
        response = {"neighbors": [{"title": "Variational multiscale", "query": fingerprint,
                                   "relevance": .8}]}
        blocked_before = sum(1 for frame in workflow.store.iter_frames()
                             if frame.get("kind") == "deanchored_leap_blocked")
        graph._deanchored_neighbors(pod_action, response)
        blocked_after = sum(1 for frame in workflow.store.iter_frames()
                            if frame.get("kind") == "deanchored_leap_blocked")
        assert blocked_after == blocked_before + 1
        workflow.commit()
    finally:
        workflow.close()


# --------------------------------------------------------------------------- TC-05
def test_tc05_zero_budget_reference_only_lateral_lane_and_finalize(tmp_path):
    assert action_budget({"action_budget": 0}) == 0
    assert action_budget({}) == 24

    from search_domain.interfaces import HostSearchPending
    from search_domain.isolated_host import finalize, resume_finalized
    start(tmp_path, settings(max_territories=1))
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        launch = graph.add("topic", "static cap launch", "Static Cap Launch", "origin",
                           "nearby_topic", .9)
        add_source(workflow, "https://fixture.invalid/cap", title="Cap witness",
                   work_id="work-cap",
                   excerpt="core mechanism exposes a shared invariant transfer rule")

        def promote(query, domain, uri):
            pod = add_pod(workflow, launch_node=launch, query=query, external_domain=domain,
                          mechanism="shared invariant", uri=uri,
                          excerpt=f"{domain} exposes a shared invariant transfer rule")
            workflow._promote_horizon_pod(pod["root"], "shared_invariant", launch)
            return pod

        first = promote("first cap probe", "first field", "https://external.invalid/first")
        second = promote("second cap probe", "second field", "https://external.invalid/second")
        territories = graph.data["territories"]
        assert territories[first["root"]]["mode"] == "autonomous"
        assert territories[second["root"]]["mode"] == "reference_only"
        assert territories[second["root"]]["agents"] == []
        assert territories[second["root"]]["action_budget"] == 0
        assert territories[second["root"]]["status"] == "reference_archived"
        assert graph.errors() == []
        workflow.commit()

        # Resume keeps the reference-only territory inert.
        workflow.close()
        workflow = ActiveWorkflow(tmp_path)
        graph = workflow.traversal
        graph.reconcile_resumed_state()
        record = graph.data["territories"][second["root"]]
        assert record["agents"] == [] and record["action_budget"] == 0

        # Lateral audit is independent from both territory budgets.
        used_before = {key: int(value.get("actions_used") or 0)
                       for key, value in graph.data["territories"].items()}
        lateral_ids = [action["action_id"] for action in workflow.store.actions(
            ("pending", "waiting_external"))
            if action["kind"] == "verify_bridge" and action["payload"].get("lateral_audit")]
        if not lateral_ids:
            lateral_ids = workflow._screen_lateral_candidates(first["root"])
        cross = [action_by_id(workflow, action_id) for action_id in lateral_ids
                 if action_by_id(workflow, action_id)["payload"]["pair_kind"] == "territory"]
        assert cross
        lateral_action = cross[0]
        assert lateral_action["payload"]["lateral_audit"] is True
        assert graph.action_territory(lateral_action) is None
        # ``_consume`` is the only place that deducts a territory budget.  The
        # lateral lane deliberately owns no territory, so replaying the counter
        # update must leave every territory untouched.  Restore the runtime so
        # the hand-driven probe cannot disturb the later finalize accounting.
        runtime_before = json.loads(json.dumps(workflow.state))
        workflow._consume(lateral_action, {"usage": {"tool_calls": 0}})
        used_after = {key: int(value.get("actions_used") or 0)
                      for key, value in graph.data["territories"].items()}
        assert used_after == used_before
        workflow.state = runtime_before

        # Explicit finalize moves unanswered requests, locks advance and resumes.
        pending_id = workflow.store.enqueue("read", {"url": "https://fixture.invalid/finalize",
                                                     "node_id": launch, "agent_id": "forager-1",
                                                     "routing_decision": {"policy": "x"}},
                                            identity=["finalize-read"])
        with pytest.raises(HostSearchPending):
            workflow.mailbox.prepare(workflow.request(action_by_id(workflow, pending_id)))
        workflow.store.update(pending_id, "waiting_external")
        workflow.commit()
    finally:
        workflow.close()

    result = finalize(tmp_path, "review_complete", "deterministic acceptance")
    assert result["stop_reason"] == "review_complete"
    request_file = tmp_path / "host_actions" / "requests" / f"{pending_id}.json"
    assert not request_file.exists()
    assert (tmp_path / "host_actions" / "abandoned" / f"{pending_id}.json").is_file()
    workflow = ActiveWorkflow(tmp_path)
    try:
        action = action_by_id(workflow, pending_id)
        assert action["status"] == "pending"
        assert "agent_id" not in action["payload"] and "routing_decision" not in action["payload"]
        assert workflow.state["finalized"]["stop_reason"] == "review_complete"
        assert workflow.advance(export=False)["stop_reason"] == "review_complete"
        with pytest.raises(ValueError, match="finalized"):
            workflow.control(paused=True)
    finally:
        workflow.close()
    assert resume_finalized(tmp_path)["finalized"] is False
    workflow = ActiveWorkflow(tmp_path)
    try:
        assert "finalized" not in workflow.state
        assert workflow.advance(export=False) is not None
    finally:
        workflow.close()
    audit = check(tmp_path)
    assert audit["ok"] is True, audit["errors"]
