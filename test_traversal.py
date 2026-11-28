"""Traversal contracts over a finite graph with cycles and a hidden low-score branch."""
from collections import Counter
import hashlib
import json

import pytest

from search_domain.campaign import start, pending_requests
from search_domain.host_provider import HostSearchMailbox
from search_domain.workflow import ActiveWorkflow, advance, check, control


def settings(**overrides):
    return {"mode": "active", "strategy": "traversal", "source_mode": "fixture",
        "goal": "origin topic", "agents": 3, "request_budget": 20, "read_budget": 30,
        "expansion_budget": 20, "tool_budget": 100, "max_pending": 3,
        "step_size": 1, "density": 2, "precision": .5, "ai_search_decisions": False,
        "routes": [{"id": "host-fixture", "facet": "topic", "queries": ["origin topic"]}], **overrides}


class GraphHost:
    def __init__(self, directory, low=True):
        self.directory, self.low, self.calls = directory, low, []

    def __call__(self, request):
        self.calls.append(request)
        kind = request["action_type"]
        if kind == "search":
            key = hashlib.sha256(request["query"].encode()).hexdigest()[:10]
            return {"results": [{"url": f"https://fixture.invalid/{key}", "title": request["query"]}],
                    "usage": {"tool_calls": 1}}
        if kind == "read":
            url = request["url"]
            name = hashlib.sha256(url.encode()).hexdigest()[:10]
            path = self.directory / "raw" / f"{name}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            excerpt = "This fixture contains readable material about the original topic."
            path.write_text(json.dumps({"fixture": True, "text": f"Source: open({url}); {excerpt}"}), encoding="utf-8")
            return {"review": {"decision": "relevant", "evidence_level": "abstract", "facets": ["topic"],
                "rationale": "fixture topic evidence", "source_excerpt": excerpt,
                "read_ref": str(path.relative_to(self.directory)), "work_id": url, "relevance": .9},
                "neighbors": [], "usage": {"tool_calls": 1}}
        query = request["node"]["query"]
        edges = {"origin topic": ["branch a", "branch b", "branch c"],
                 "branch a": ["shared point"], "branch b": ["shared point"],
                 "branch c": [], "shared point": ["origin topic"], "low branch": []}
        neighbors = [{"title": value, "query": value, "relevance": .9} for value in edges[query]]
        if self.low and query == "origin topic":
            neighbors.append({"title": "low branch", "query": "low branch", "relevance": .1})
        if request.get("expansion_mode") == "outward":
            for neighbor in neighbors:
                neighbor["move"] = {"axis": "fixture edge", "from": query, "to": neighbor["query"]}
        return {"neighbors": neighbors, "rationale": "fixture graph neighbors", "has_more": False,
                "usage": {"tool_calls": 0}}


def test_origin_outward_cycles_density_and_walkers(tmp_path):
    initial = start(tmp_path, settings())
    assert initial["strategy"] == "traversal"
    host = GraphHost(tmp_path)
    summary = advance(tmp_path, host=host)
    searches = [request["query"] for request in host.calls if request["action_type"] == "search"]
    assert max(Counter(searches).values()) == 1
    assert "shared point" in searches and "low branch" not in searches
    assert all(request["max_results"] == 2 for request in host.calls)
    graph = summary["workflow"]["traversal"]
    assert summary["report"]["coverage"] == graph["visited"] / graph["discovered"]
    assert graph["below_precision"] == 1
    assert graph["duplicates_suppressed"] >= 2
    workflow = ActiveWorkflow(tmp_path)
    try:
        assert all(worker["completed"] > 0 for worker in workflow.traversal.data["workers"].values())
        assert len([node for node in workflow.traversal.nodes.values() if node.get("query") == "origin topic"]) == 1
        assert all(action["kind"] in {"search", "read", "expand"} for action in workflow.store.actions())
    finally:
        workflow.store.close()
    assert check(tmp_path)["ok"]


def test_step_opens_layers_and_keeps_inner_gaps(tmp_path):
    gaps = {}
    for step in (1, 2):
        directory = tmp_path / str(step)
        start(directory, settings(step_size=step))
        advance(directory, host=GraphHost(directory, low=False))
        frames = json.loads((directory / "trace.json").read_text(encoding="utf-8"))["frames"]
        first = next(frame for frame in frames if frame["kind"] == "traversal_visited" and frame["depth"] == 2)
        gaps[step] = sum(node["depth"] == 1 and not node["visits"] for node in first["nodes"])
    assert gaps[1] == 0
    assert gaps[2] > 0


def test_lowering_precision_resumes_buffered_branch(tmp_path):
    start(tmp_path, settings())
    host = GraphHost(tmp_path)
    first = advance(tmp_path, host=host)
    assert first["workflow"]["traversal"]["below_precision"] == 1
    control(tmp_path, parameters={"precision": .05, "density": 4})
    after = advance(tmp_path, host=host)
    assert any(request.get("query") == "low branch" for request in host.calls)
    assert after["workflow"]["traversal"]["below_precision"] == 0
    assert check(tmp_path)["ok"]


def test_external_node_and_worker_leases_survive_resume(tmp_path):
    start(tmp_path, settings())
    host = GraphHost(tmp_path)
    mailbox = HostSearchMailbox(tmp_path / "host_actions")
    request = pending_requests(tmp_path)[0]
    mailbox.submit(request["request_id"], host(request))
    advance(tmp_path)
    expand = next(request for request in pending_requests(tmp_path) if request["action_type"] == "expand")
    mailbox.submit(expand["request_id"], host(expand))
    advance(tmp_path)
    requests = pending_requests(tmp_path)
    assert len(requests) == 3
    assert len({request["agent_id"] for request in requests}) == 3
    assert len({request["node_id"] for request in requests}) == 3
    ids = {request["request_id"] for request in requests}
    workflow = ActiveWorkflow(tmp_path)
    try:
        decisions = {action["action_id"]: action["payload"]["routing_decision"]
                     for action in workflow.store.actions(("waiting_external",))}
        frame = {"agents": [{"agent_id": request["agent_id"]} for request in requests]}
        workflow.traversal.snapshot(frame)
        positions = {node["id"]: {"x": node["x"], "y": node["y"]} for node in frame["nodes"]}
        assert all(agent["position"] == positions[agent["current_node"]] for agent in frame["agents"])
        assert all(agent["target_node"] for agent in frame["agents"])
    finally:
        workflow.store.close()
    advance(tmp_path)
    assert {request["request_id"] for request in pending_requests(tmp_path)} == ids
    workflow = ActiveWorkflow(tmp_path)
    try:
        assert {action["action_id"]: action["payload"]["routing_decision"]
                for action in workflow.store.actions(("waiting_external",))} == decisions
    finally:
        workflow.store.close()


def test_pheromone_strength_changes_revisit_choice(tmp_path):
    start(tmp_path, settings())
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            left = workflow.traversal.add("topic", "left", "left", "origin", "nearby_topic", .9)
            right = workflow.traversal.add("topic", "right", "right", "origin", "nearby_topic", .9)
            workflow.traversal.nodes[left]["pheromone"] = 9
            ids = {workflow.traversal.expand(left), workflow.traversal.expand(right)}
            eligible = [action for action in workflow.store.actions() if action["action_id"] in ids]
            inhibited, _ = workflow.traversal.choose(eligible)
            assert inhibited["payload"]["node_id"] == right
            workflow.config["pheromone_strength"] = 0
            uninhibited, _ = workflow.traversal.choose(eligible)
            assert uninhibited["payload"]["node_id"] == left
    finally:
        workflow.store.close()


def test_locality_assigns_nearby_worker_and_saves_score_without_host_context(tmp_path):
    start(tmp_path, settings())
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            left = graph.add("topic", "left", "left", "origin", "nearby_topic", .9)
            right = graph.add("topic", "right", "right", "origin", "nearby_topic", .9)
            target = graph.add("topic", "left detail", "detail", left, "nearby_topic", .9)
            graph.data["wave"] = 2
            graph.data["workers"]["agent-1"]["node"] = right
            graph.data["workers"]["agent-2"]["node"] = left
            graph.data["workers"]["agent-3"]["node"] = right
            graph.nodes[target]["pheromone"] = 2
            action_id = graph.expand(target)
            action, _ = graph.choose([next(item for item in workflow.store.actions() if item["action_id"] == action_id)])
            decision = action["payload"]["routing_decision"]
            row = decision["selected"]
            assert row["agent_id"] == "agent-2"
            assert row["path"] == [left, target] and row["hops"] == 1
            assert row["components"]["pheromone"] == -2
            assert row["score"] == pytest.approx(sum(row["components"].values()))
            assert "routing_decision" not in workflow.request(action)
            assert graph.nodes[left]["visits"] == 0
    finally:
        workflow.store.close()


def test_oldest_task_guard_keeps_task_but_assigns_nearest_worker(tmp_path):
    start(tmp_path, settings())
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            left = graph.add("topic", "left", "left", "origin", "nearby_topic", .9)
            right = graph.add("topic", "right", "right", "origin", "nearby_topic", .9)
            graph.nodes[left]["pheromone"] = 99
            graph.data["workers"]["agent-2"]["node"] = left
            ids = [graph.expand(left), graph.expand(right)]
            workflow.store.put("traversal_selection_count", 3)
            action, _ = graph.choose([item for item in workflow.store.actions() if item["action_id"] in ids])
            assert action["action_id"] == ids[0]
            assert action["payload"]["agent_id"] == "agent-2"
            assert action["payload"]["routing_decision"]["coverage_guard"]
    finally:
        workflow.store.close()


def test_stable_snapshot_coordinates_and_initial_source_group(tmp_path):
    start(tmp_path, settings())
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            graph = workflow.traversal
            left = graph.add("topic", "left", "left", "origin", "nearby_topic", .9)
            source = graph.add("source", "https://fixture.invalid/a", "source", "origin", "search_result")
            first = {"agents": []}
            graph.snapshot(first)
            graph.add("topic", "right", "right", "origin", "nearby_topic", .9)
            graph.add("topic", "left detail", "detail", left, "nearby_topic", .9)
            second = {"agents": []}
            graph.snapshot(second)
            before = {node["id"]: (node["x"], node["y"]) for node in first["nodes"]}
            after = {node["id"]: (node["x"], node["y"]) for node in second["nodes"]}
            assert all(after[key] == value for key, value in before.items())
            assert graph.nodes[source]["branch"] == "origin"
            counts = second["traversal"]["coverage_counts"]
            assert counts["sources"] == 1 and counts["topics"] == 4
            assert counts["attempted"] == counts["relevant"] == 0
    finally:
        workflow.store.close()


def test_waiting_inner_layer_does_not_open_next_wave(tmp_path):
    start(tmp_path, settings())
    host = GraphHost(tmp_path, low=False)
    mailbox = HostSearchMailbox(tmp_path / "host_actions")
    for _ in range(20):
        requests = pending_requests(tmp_path)
        if any(request["action_type"] == "search" and request["node"]["depth"] == 1 for request in requests):
            break
        for request in requests:
            mailbox.submit(request["request_id"], host(request))
        advance(tmp_path)
    else:
        pytest.fail("no first-layer requests were issued")
    request = next(request for request in requests if request["action_type"] == "search")
    mailbox.submit(request["request_id"], host(request))
    after = advance(tmp_path)
    assert after["workflow"]["traversal"]["wave"] == 1
    assert all(request["node"]["depth"] <= 1 for request in pending_requests(tmp_path))
    assert check(tmp_path)["ok"]


def test_parameter_changes_preserve_dispatched_request_limits(tmp_path):
    start(tmp_path, settings())
    before = pending_requests(tmp_path)[0]
    control(tmp_path, parameters={"density": 5, "precision": .2})
    advance(tmp_path)
    after = pending_requests(tmp_path)[0]
    assert after["request_id"] == before["request_id"]
    assert after["max_results"] == before["max_results"] == 2
    assert after["precision"] == before["precision"] == .5


def test_neighbor_failure_rolls_back_graph_and_tasks(tmp_path):
    start(tmp_path, settings(expansion_budget=1))
    host = GraphHost(tmp_path)

    def invalid(request):
        if request["action_type"] == "expand":
            return {"rationale": "invalid fixture", "neighbors": [
                {"query": "partial node", "relevance": .8,
                 "move": {"axis": "scale", "from": "origin", "to": "another scale"}},
                {"query": "", "relevance": .9}]}
        return host(request)

    summary = advance(tmp_path, host=invalid)
    assert summary["workflow"]["queue"]["failed"] == 1
    workflow = ActiveWorkflow(tmp_path)
    try:
        assert all(node.get("query") != "partial node" for node in workflow.traversal.nodes.values())
    finally:
        workflow.store.close()
    assert check(tmp_path)["ok"]


def test_outward_requests_record_searched_transitions(tmp_path):
    start(tmp_path, settings())
    host = GraphHost(tmp_path)
    summary = advance(tmp_path, host=host)
    expansions = [request for request in host.calls if request["action_type"] == "expand"]
    assert all(request["expansion_mode"] == "outward" for request in expansions)
    assert all("ORIGINAL goal" in request["response_contract"] for request in expansions)
    assert all(len(request["known_queries"]) <= 24 for request in expansions)
    moves = summary["workflow"]["traversal"]["outward_moves"]
    assert any(move["searched"] and move["to"] == "shared point" for move in moves)
    assert any(not move["searched"] and move["to"] == "low branch" for move in moves)
    assert "shared point" in (tmp_path / "report.md").read_text(encoding="utf-8")


def test_stronger_connection_reopens_known_low_score_point(tmp_path):
    start(tmp_path, settings())
    host = GraphHost(tmp_path)
    advance(tmp_path, host=host)
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            origin_action = workflow.traversal.data["queries"]["origin topic "][1]
            workflow.traversal.search("low branch", "host-fixture", "root", parent=origin_action, relevance=.8)
            workflow.commit()
    finally:
        workflow.close()
    advance(tmp_path, host=host)
    assert sum(request.get("query") == "low branch" for request in host.calls) == 1
    assert check(tmp_path)["ok"]


def test_scope_rejects_sources_and_queries_even_with_high_local_relevance(tmp_path):
    start(tmp_path, settings(search_context={"scope": "fixture microscopic metals"}))
    host = GraphHost(tmp_path)

    def scoped(request):
        result = host(request)
        for row in result.get("results", []) + result.get("neighbors", []):
            row["in_scope"] = True
        if "review" in result:
            result["review"]["in_scope"] = True
        if request["action_type"] == "search":
            result["results"].append({"url": "https://fixture.invalid/rock", "title": "rock fracture",
                "in_scope": False, "scope_reason": "outside the original material scope"})
        if request["action_type"] == "expand":
            result["neighbors"].append({"query": "hydraulic rock fracture", "relevance": 1,
                "in_scope": False, "scope_reason": "outside metal microscopic fracture"})
        return result

    summary = advance(tmp_path, host=scoped)
    assert summary["workflow"]["traversal"]["scope_excluded"] >= 2
    assert not any(request.get("query") == "hydraulic rock fracture" for request in host.calls)
    assert not any(request.get("url") == "https://fixture.invalid/rock" for request in host.calls)
    assert check(tmp_path)["ok"]


def test_repeated_access_failures_prioritize_another_host(tmp_path):
    start(tmp_path, settings())
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            for index in range(2):
                node_id = workflow.traversal.add("source", f"https://blocked.invalid/{index}", "blocked", "origin", "source")
                workflow.traversal.nodes[node_id]["blocked"] = True
            first = workflow.traversal.source("https://blocked.invalid/next", "blocked next", "unknown")
            second = workflow.traversal.source("https://public.invalid/paper", "public paper", "unknown")
            choices = [action for action in workflow.store.actions() if action["payload"].get("node_id") in {first, second}]
            selected, _ = workflow.traversal.choose(choices)
            assert selected["payload"]["node_id"] == second
    finally:
        workflow.close()


@pytest.mark.parametrize("parameters", [{"step_size": True}, {"density": 0}, {"precision": 1.1},
                                       {"pheromone_strength": -1}, {"evaporation": float("nan")}])
def test_parameters_validate_before_commit(tmp_path, parameters):
    start(tmp_path, settings())
    with pytest.raises(ValueError):
        control(tmp_path, parameters=parameters)
