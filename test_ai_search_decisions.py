"""AI judgments must change queued work and preserve genuine receipt contracts."""
import json

import pytest

from search_domain.campaign import pending_requests, start
from search_domain.workflow import ActiveWorkflow, advance, check
from test_traversal import GraphHost, settings


def row(url, work_id, selection="read", relevance=.95):
    return {"url": url, "title": work_id, "snippet": "Fixture microscopic fracture evidence.",
        "work_id": work_id, "selection": selection, "selection_reason": "AI fixture selection rationale",
        "in_scope": selection != "exclude", "scope_reason": "AI fixture goal assessment",
        "relevance": relevance}


def response_for(directory, request, rows, executed=None, groups=None):
    query = executed or request["query"]
    path = directory / "raw" / f"{request['request_id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"fixture": True, "tool_query": query, "results": rows}), encoding="utf-8")
    return {"results": rows, "raw_ref": str(path.relative_to(directory)), "usage": {"tool_calls": 1},
        "search_assessment": {"executed_query": query, "query_reason": "Retain microscopic fracture context",
            "goal_link": "Original metal microscopic fracture goal", "selection_reason": "Choose distinct papers",
            "reviewed_count": len(rows), "shortfall_reason": "Finite fixture pool", "work_groups": groups or []}}


class DecidingHost(GraphHost):
    def __call__(self, request):
        if request["action_type"] == "search":
            self.calls.append(request)
            rows = [row("https://fixture.invalid/a", "doi:paper-a", "alias"),
                row("https://fixture.invalid/off-topic", "", "exclude", .1),
                row("https://fixture.invalid/a.pdf", "doi:paper-a"),
                row("https://fixture.invalid/b", "doi:paper-b")]
            return response_for(self.directory, request, rows, "metal microscopic crack void fracture")
        if request["action_type"] == "expand":
            self.calls.append(request)
            return {"rationale": "Fixture has no further neighbors", "neighbors": [], "has_more": False,
                    "usage": {"tool_calls": 0}}
        response = super().__call__(request)
        response["review"]["work_id"] = request["paper"]["work_id"]
        return response


def test_ai_grouping_selection_and_query_correction_reach_normal_runner(tmp_path):
    start(tmp_path, settings(ai_search_decisions=True, request_budget=1, expansion_budget=1))
    host = DecidingHost(tmp_path)
    summary = advance(tmp_path, host=host)
    reads = [request for request in host.calls if request["action_type"] == "read"]
    assert {request["url"] for request in reads} == {"https://fixture.invalid/a.pdf", "https://fixture.invalid/b"}
    workflow = ActiveWorkflow(tmp_path)
    try:
        sources = [node for node in workflow.traversal.nodes.values() if node["kind"] == "source"]
        assert len(sources) == 2
        paper = workflow.traversal.data["papers"]["doi:paper-a"]
        assert len(paper["urls"]) == 2
        assert workflow.traversal.trail(workflow.traversal.nodes[paper["node_id"]]) > 0
        feedback = workflow.state["query_feedback"][-1]
        assert (feedback["considered_rows"], feedback["scope_allowed_rows"], feedback["selected_papers"]) == (4, 3, 2)
        assert feedback["new_papers"] == 2
        assert feedback["query"] == "metal microscopic crack void fracture"
        assert feedback["proposed_query"] == "origin topic"
        assert summary["workflow"]["traversal"]["coverage_counts"]["sources"] == 2
    finally:
        workflow.close()
    assert check(tmp_path)["ok"]


def test_new_traversal_defaults_to_ai_contract_and_old_mode_is_explicit(tmp_path):
    config = settings()
    config.pop("ai_search_decisions")
    start(tmp_path, config)
    request = pending_requests(tmp_path)[0]
    assert request["search_decision_version"] == 1
    assert "work_groups" in request["response_contract"]


def test_ai_drift_correction_is_executed_as_a_followup_query(tmp_path):
    start(tmp_path, settings(ai_search_decisions=True, request_budget=2, expansion_budget=1))
    host = DecidingHost(tmp_path)

    def callback(request):
        if request["action_type"] == "search" and request["query"] == "origin topic":
            host.calls.append(request)
            response = response_for(tmp_path, request, [row("https://fixture.invalid/off-topic", "", "exclude", .1)])
            response["search_assessment"]["shortfall_reason"] = "AI detected retrieval drift from fracture context"
            response["neighbors"] = [{"query":"refined metal microscopic crack query", "title":"refined fracture task",
                "relevance":.98, "in_scope":True, "scope_reason":"AI restores the original fracture condition",
                "relation":"query_refinement"}]
            return response
        return host(request)

    advance(tmp_path, host=callback)
    assert [request["query"] for request in host.calls if request["action_type"] == "search"] == [
        "origin topic", "refined metal microscopic crack query"]
    workflow = ActiveWorkflow(tmp_path)
    try:
        feedback = workflow.state["query_feedback"][0]
        assert feedback["considered_rows"] == 1 and feedback["scope_allowed_rows"] == 0
        assert feedback["selected_papers"] == 0
    finally:
        workflow.close()


@pytest.mark.parametrize("fault", ["missing", "duplicate", "count", "unknown_url", "unanchored_alias"])
def test_invalid_ai_decision_rolls_back_paper_and_source_updates(tmp_path, fault):
    start(tmp_path, settings(ai_search_decisions=True))
    workflow = ActiveWorkflow(tmp_path)
    try:
        action = workflow.store.actions(("waiting_external",))[0]
        request = json.loads(workflow.mailbox._path("requests", action["action_id"]).read_text(encoding="utf-8"))
        rows = [row("https://fixture.invalid/a", "paper-a")]
        response = response_for(tmp_path, request, rows)
        if fault == "missing":
            response.pop("search_assessment")
        elif fault == "duplicate":
            rows.append(row("https://fixture.invalid/b", "paper-a"))
            response = response_for(tmp_path, request, rows)
        elif fault == "count":
            response["search_assessment"]["reviewed_count"] = 6
        elif fault == "unanchored_alias":
            rows[0]["selection"] = "alias"
        else:
            response["search_assessment"]["work_groups"] = [{"work_id":"paper-a",
                "urls":["https://unknown.invalid/a"], "preferred_url":"https://unknown.invalid/a", "reason":"unsupported"}]
        workflow.mailbox.submit(action["action_id"], response)
    finally:
        workflow.close()
    advance(tmp_path)
    workflow = ActiveWorkflow(tmp_path)
    try:
        assert workflow.store.actions(("failed",))
        assert not workflow.traversal.data.get("papers")
        assert not workflow.state["sources"]
    finally:
        workflow.close()


def test_legacy_alias_tasks_are_reconciled_without_rewriting_visits(tmp_path):
    start(tmp_path, settings())
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            parent = next(iter(graph.data["tasks"]))
            left = graph.source("https://fixture.invalid/a", "paper", parent)
            right = graph.source("https://fixture.invalid/a.pdf", "paper", parent)
            graph.group_paper({"work_id":"paper-a", "urls":["https://fixture.invalid/a", "https://fixture.invalid/a.pdf"],
                "preferred_url":"https://fixture.invalid/a.pdf", "reason":"AI recognized an author PDF alias"})
            reads = [action for action in workflow.store.actions(("pending",)) if action["kind"] == "read"]
            assert len(reads) == 1 and reads[0]["payload"]["url"].endswith("a.pdf")
            primary = graph.data["papers"]["paper-a"]["node_id"]
            assert reads[0]["payload"]["node_id"] == primary
            assert len(workflow.store.actions(("superseded",))) == 1
            graph.nodes[left].update(pheromone=2, visits=1)
            graph.nodes[right].update(pheromone=3, visits=1)
            assert graph.trail(graph.nodes[left]) == graph.trail(graph.nodes[right]) == 5
            assert graph.paper_visits(graph.nodes[primary]) == 2
            assert graph.nodes[left]["visits"] == graph.nodes[right]["visits"] == 1
            assert graph.status()["paper_alias_nodes"] == 1
            graph.nodes[primary]["relevance"] = .1
            graph.source("https://fixture.invalid/a.pdf", "paper", parent, relevance=.98)
            assert graph.nodes[primary]["relevance"] == .98
            assert graph._in_scope(graph.nodes[primary])
            graph.finish({"kind":"read", "payload":{"node_id":primary, "agent_id":"agent-1"}})
            assert graph.trail(graph.nodes[primary]) == pytest.approx(6 * (1 - workflow.config.get("evaporation", .1)))
    finally:
        workflow.close()


def test_grouping_preserves_dispatched_alias_read_and_allows_fresh_alternative(tmp_path):
    from search_domain.actions import encoded
    from search_domain.host_provider import HostSearchPending

    start(tmp_path, settings())
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            parent = next(iter(graph.data["tasks"]))
            left = graph.source("https://fixture.invalid/a", "paper", parent)
            graph.source("https://fixture.invalid/a.pdf", "paper", parent)
            read = next(action for action in workflow.store.actions(("pending",)) if action["payload"].get("url", "").endswith("/a"))
            read["payload"]["agent_id"] = "agent-2"
            workflow.store.db.execute("UPDATE actions SET payload=? WHERE action_id=?", (encoded(read["payload"]), read["action_id"]))
            try:
                workflow.mailbox.prepare(workflow.request(read))
            except HostSearchPending:
                pass
            workflow.store.update(read["action_id"], "waiting_external")
            saved = workflow.mailbox._path("requests", read["action_id"]).read_bytes()
            graph.group_paper({"work_id":"paper-a", "urls":["https://fixture.invalid/a", "https://fixture.invalid/a.pdf"],
                "preferred_url":"https://fixture.invalid/a.pdf", "reason":"AI fixture alias reconciliation"})
            assert workflow.mailbox._path("requests", read["action_id"]).read_bytes() == saved
            assert any(item["action_id"] == read["action_id"] for item in workflow.store.actions(("waiting_external",)))
            assert not [item for item in workflow.store.actions(("pending",)) if item["kind"] == "read"]
            workflow.store.update(read["action_id"], "completed")
            graph.nodes[left].update(visits=1, blocked=True)
            graph.source("https://fixture.invalid/alternative", "paper", parent)
            graph.group_paper({"work_id":"paper-a", "urls":["https://fixture.invalid/alternative"],
                "preferred_url":"https://fixture.invalid/alternative", "reason":"AI selects a new unattempted paper entry"})
            graph.source("https://fixture.invalid/alternative", "paper", parent)
            reads = [item for item in workflow.store.actions(("pending",)) if item["kind"] == "read"]
            assert len(reads) == 1 and reads[0]["payload"]["url"].endswith("alternative")
    finally:
        workflow.close()
