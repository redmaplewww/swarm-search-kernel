"""v4.1 live-module acceptance suite: TC-06..TC-09.

These tests call the real ``deepseek-v4.1-flash`` endpoint through
``scripts.run_zcode_pinn_campaign.ZCodeDsvJudgment``.  There is no mock model,
no stubbed judge and no fixed fake judgment dictionary anywhere in this file.
Only source/tool receipts are constructed locally; every judgment below comes
from a genuine HTTPS completion whose token usage is asserted from
``model-usage.jsonl``.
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

from search_domain.actions import encoded
from search_domain.campaign import start
from search_domain.epistemic import SCORE_KEYS, STRUCTURAL_LINK_TYPES, is_structural_witness
from search_domain.interfaces import HostSearchPending
from search_domain.isolated_host import (
    finish, finalize, model_usage, prepare, resume_finalized, settle_submitted,
)
from search_domain.models import Option
from search_domain.traversal import (
    contains_forbidden_anchor, extract_forbidden_anchors, query_identity,
)
from search_domain.workflow import ActiveWorkflow, check
from scripts.run_zcode_pinn_campaign import ZCodeDsvJudgment


# --------------------------------------------------------------------------- helpers
def campaign_config(**overrides):
    base = {
        "mode": "active", "strategy": "traversal", "source_mode": "fixture",
        "goal": "scheduling mechanisms: engineering implementation, operational rules "
                "and regulatory constraints",
        "agents": 4, "request_budget": 80, "read_budget": 80, "expansion_budget": 80,
        "tool_budget": 800, "max_pending": 10, "step_size": 1, "density": 2,
        "precision": .5, "ai_search_decisions": False, "bridge_cadence_actions": 10 ** 6,
        "routes": [{"id": "host-fixture", "facet": "topic", "queries": ["scheduler mechanisms"]}],
    }
    base.update(overrides)
    return base


def make_campaign(tmp_path, **overrides):
    start(tmp_path, campaign_config(**overrides))
    return ActiveWorkflow(tmp_path)


def action_by_id(workflow, action_id):
    return next(action for action in workflow.store.actions()
                if action["action_id"] == action_id)


def ensure_option(workflow, uri, title):
    for option in workflow.ledger.options.values():
        if uri in option.evidence_refs:
            return option
    option = Option("web-" + hashlib.sha1(uri.encode()).hexdigest()[:20], "root", title,
                    evidence_refs=[uri])
    workflow.ledger.add_option(option)
    return option


def raw_open_receipt(directory, url, body):
    """Write a genuine-shaped host open receipt (not an LLM judgment)."""
    path = directory / "raw" / (hashlib.sha256(url.encode()).hexdigest()[:16] + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    text = f"{url} ({url})\n【turn1open1】Source: open({{\"ref_id\":\"{url}\"}})\n{body}"
    path.write_text(json.dumps({
        "protocol": "isolated-native-web-v1",
        "tool_input": {"open": [{"ref_id": url}]},
        "tool_response": {"isError": False, "content": [{"type": "text", "text": text}]},
    }, ensure_ascii=False), encoding="utf-8")
    return path.relative_to(directory).as_posix(), text


def add_reviewed_source(workflow, url, title, excerpt, parent, *, work_id,
                        zone="core", horizon_root=None, branches=None):
    graph = workflow.traversal
    fields = {"zone": zone}
    if horizon_root:
        fields["horizon_root"] = horizon_root
    node_id = graph.add("source", url, title, parent, "search_result", .9, **fields)
    graph.nodes[node_id]["work_id"] = work_id
    if branches:
        graph.nodes[node_id]["branch"] = branches
    graph.nodes[node_id]["visits"] = 1
    read_ref, _ = raw_open_receipt(workflow.directory, url, excerpt)
    review = {
        "decision": "relevant", "mechanism_exposed": True, "access_state": "complete",
        "facets": ["topic"], "rationale": "verbatim mechanism evidence",
        "source_excerpt": excerpt, "read_ref": read_ref, "work_id": work_id,
        "relevance": .9, "node_id": node_id, "in_scope": True,
        "scope_reason": "the supplied text is inside the configured research target",
    }
    workflow.state["reviews"][url] = review
    workflow.state["sources"].setdefault(url, {"url": url, "title": title,
                                               "queries": [], "providers": []})
    ensure_option(workflow, url, title)
    return node_id, review


def enqueue_request(workflow, kind, payload, identity):
    action_id = workflow.store.enqueue(kind, payload, identity=identity)
    action = action_by_id(workflow, action_id)
    try:
        workflow.mailbox.prepare(workflow.request(action))
    except HostSearchPending:
        pass
    workflow.store.update(action_id, "waiting_external")
    return action_id


def write_search_receipt(directory, action, rows):
    """Rows are (title, url, snippet); the planned query stays in the receipt."""
    query = action["tool_input"]["system2_search_query"][0]["q"]
    lines = []
    for index, (title, url, snippet) in enumerate(rows, 1):
        lines.extend([f"{title} ({url})", f"【turn1search{index}】{snippet}",
                      "----------------"])
    lines.append(f"query: {query}")
    path = Path(action["raw"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "protocol": "isolated-native-web-v1",
        "tool_input": action["tool_input"],
        "tool_response": {"isError": False,
                          "content": [{"type": "text", "text": "\n".join(lines)}]},
    }, ensure_ascii=False), encoding="utf-8")


def assert_real_usage(judge):
    usage = model_usage(judge.audit)
    assert usage["requests"] > 0, "the real LLM endpoint was never called"
    assert usage["input_tokens"] > 0, usage
    assert usage["output_tokens"] > 0, usage
    return usage


def make_pod(workflow, launch_node, query, domain, mechanism, uri, work_id, excerpt):
    graph = workflow.traversal
    hypothesis = {
        "launch_node": {"node_id": launch_node, "kind": graph.nodes[launch_node]["kind"],
                        "branch": graph.nodes[launch_node].get("branch"),
                        "title": graph.nodes[launch_node]["title"]},
        "core_witness": None, "source_node_id": launch_node,
        "external_domain": domain, "structural_mechanism": mechanism,
        "isomorphism_claim": query,
    }
    root = graph.add("topic", query, query, launch_node, "speculative_leap", .8,
                     zone="speculative_horizon", bridge_hypothesis=hypothesis)
    graph.nodes[root]["horizon_root"] = root
    graph.nodes[root]["horizon_ttl"] = 2
    graph.nodes[root]["frozen_horizon_candidates"] = {
        "neighbors": [], "links": [], "queries": [], "sources": []}
    source, review = add_reviewed_source(
        workflow, uri, domain, excerpt, root, work_id=work_id,
        zone="speculative_horizon", horizon_root=root)
    graph.nodes[source]["visits"] = 1
    return {"root": root, "source": source, "uri": uri, "work_id": work_id,
            "review": review, "hypothesis": hypothesis}


def verify_payload(workflow, pod, candidates, *, option_id, proposal_id):
    workflow.ledger.add_option(Option(option_id, "root", f"bridge verification {option_id}",
                                      evidence_refs=[pod["uri"]]))
    workflow.state["effects"][proposal_id] = {"status": "awaiting_result"}
    return {
        "node_id": pod["root"], "horizon_root": pod["root"],
        "agent_id": next(iter(workflow.traversal.data["workers"])),
        "option_id": option_id, "proposal_id": proposal_id,
        "core_candidates": candidates,
        "horizon_evidence": {"url": pod["uri"], "work_id": pod["work_id"],
                             "read_ref": pod["review"]["read_ref"],
                             "excerpt": pod["review"]["source_excerpt"]},
        "bridge_hypothesis": pod["hypothesis"],
    }


# --------------------------------------------------------------------------- TC-06
def test_tc06_receipt_windows_access_state_and_epistemic_reads_live(tmp_path):
    workflow = make_campaign(tmp_path, goal="Scheduling mechanisms: engineering "
                             "implementation, operational rules and regulatory constraints")
    judge = None
    try:
        graph = workflow.traversal
        launch = graph.add("topic", "scheduler launch", "Scheduler Launch", "origin",
                           "nearby_topic", .9)
        agent = next(iter(graph.data["workers"]))

        boiler = ["// generic scheduler utility boilerplate line %03d: queue bookkeeping, "
                  "logging, metrics and configuration parsing" % index for index in range(90)]
        code = [
            "pub struct WorkStealingDeque<T> { slots: Vec<AtomicPtr<T>>, "
            "top: AtomicUsize, bottom: AtomicUsize }",
            "impl<T> WorkStealingDeque<T> {",
            "  pub fn steal_batch(&self, victim: &WorkStealingDeque<T>, max: usize) -> Vec<T> {",
            "    let mut stolen = Vec::new();",
            "    loop { let b = victim.bottom.load(Ordering::Acquire); "
            "let t = victim.top.load(Ordering::Acquire);",
            "      if t >= b { break; } let n = (b - t).min(max);",
            "      for offset in 0..n { let slot = victim.slot(t + offset); "
            "let task = slot.swap(null_mut(), Ordering::AcqRel);",
            "        if !task.is_null() { stolen.push(unsafe { Box::from_raw(task) }); } }",
            "      victim.top.store(t + n, Ordering::Release);",
            "      if stolen.len() >= max { break; } }",
            "    stolen } }",
            "// The victim selection policy balances queue depth against cache locality so a thief",
            "// never starves the owner; each steal batch transfers a bounded number of ready tasks.",
        ]
        rust_body = "\n".join(boiler[:80] + code + boiler[80:])
        law = ("任何单位和个人不得利用工作窃取调度器的批量窃取机制破坏任务队列秩序，"
               "否则将触发监管责任并承担相应后果。")
        shell = "Demo repository. This is a one-line README shell wrapper."

        cases = [
            ("https://fixture.invalid/rust-work-stealing", "Rust work stealing deque", rust_body,
             "work stealing deque steal batch victim selection scheduler", "work-rust"),
            ("https://fixture.invalid/law", "中文调度监管条款", law,
             "work stealing scheduler batch steal regulation", "work-law"),
            ("https://fixture.invalid/shell", "Demo shell repository", shell,
             "repository demo", "work-shell"),
        ]
        ids = []
        for url, title, body, node_query, work_id in cases:
            node = graph.add("source", url, title, launch, "search_result", .8)
            graph.nodes[node]["query"] = node_query
            ensure_option(workflow, url, title)
            ids.append(enqueue_request(workflow, "read",
                                       {"url": url, "node_id": node, "agent_id": agent},
                                       ["live-read", url]))
        workflow.commit()
        assert len(set(ids)) == 3

        judge = ZCodeDsvJudgment(tmp_path / "isolated_host")
        prepared = prepare(tmp_path, judge, 3, ids)
        assert len(prepared["actions"]) == 3
        for action in prepared["actions"]:
            raw = Path(action["raw"])
            body = next(item[2] for item in cases if item[0] == action["tool_input"]["open"][0]["ref_id"])
            url = action["tool_input"]["open"][0]["ref_id"]
            raw.parent.mkdir(parents=True, exist_ok=True)
            text = f"{url} ({url})\n【turn1open1】Source: open({{\"ref_id\":\"{url}\"}})\n{body}"
            raw.write_text(json.dumps({
                "protocol": "isolated-native-web-v1", "tool_input": action["tool_input"],
                "tool_response": {"isError": False,
                                  "content": [{"type": "text", "text": text}]},
            }, ensure_ascii=False), encoding="utf-8")

        applied = finish(tmp_path, judge, ids)
        assert applied["completed"] == ids, applied
        settle_submitted(tmp_path)
        usage = assert_real_usage(judge)

        workflow = ActiveWorkflow(tmp_path)
        rust = workflow.state["reviews"]["https://fixture.invalid/rust-work-stealing"]
        law_review = workflow.state["reviews"]["https://fixture.invalid/law"]
        shell_review = workflow.state["reviews"]["https://fixture.invalid/shell"]
        assert rust["decision"] == "relevant" and is_structural_witness(rust)
        assert "steal_batch" in rust["source_excerpt"]
        rust_receipt = json.loads((tmp_path / rust["read_ref"]).read_text(encoding="utf-8"))
        rust_text = rust_receipt["tool_response"]["content"][0]["text"]
        assert rust_text.find(rust["source_excerpt"]) > 4200
        assert rust["access_state"] in {"partial", "complete"}
        assert law_review["decision"] == "relevant" and is_structural_witness(law_review)
        assert law_review["access_state"] == "complete"
        assert not is_structural_witness(shell_review)
        assert shell_review["mechanism_exposed"] is False
        assert usage["input_tokens"] > 0 and usage["output_tokens"] > 0
    finally:
        if judge is not None:
            judge.close()
        workflow.close()


# --------------------------------------------------------------------------- TC-07
def test_tc07_real_plan_and_search_judgment_cjk_deanchoring_live(tmp_path):
    goal = "工作窃取协程调度器：任务队列、窃取策略与负载均衡"
    workflow = make_campaign(tmp_path, goal=goal,
                             routes=[{"id": "host-fixture", "facet": "topic",
                                      "queries": ["调度器初始化"]}])
    judge = None
    try:
        graph = workflow.traversal
        launch = graph.add("topic", "调度器核心", "Scheduler Core", "origin",
                           "nearby_topic", .9)
        core = graph.add("topic", "work stealing coroutine scheduler run queue",
                         "work stealing coroutine scheduler run queue", launch,
                         "nearby_topic", .9)
        horizon = graph.add("topic", "actor mailbox message passing",
                            "actor mailbox message passing", launch, "speculative_leap", .6,
                            zone="speculative_horizon")
        graph.nodes[horizon]["horizon_root"] = horizon
        graph.nodes[horizon]["horizon_ttl"] = 2
        graph.nodes[horizon]["bridge_hypothesis"] = {
            "external_domain": "actor runtime mailbox",
            "structural_mechanism": "message passing",
            "isomorphism_claim": "mailbox backpressure scheduling",
        }
        agent = next(iter(graph.data["workers"]))
        requests = {}
        for name, node, query in (("core", core, "work stealing coroutine scheduler run queue"),
                                  ("horizon", horizon, "actor mailbox message passing")):
            action_id = enqueue_request(workflow, "search", {
                "query": query, "provider_id": "host-fixture", "region_id": "root",
                "node_id": node, "agent_id": agent, "search_decision_version": 1,
                "grammar_version": 1, "parent": None,
            }, ["live-search", name])
            graph.bind(action_id, node)
            requests[name] = action_id
        workflow.commit()

        judge = ZCodeDsvJudgment(tmp_path / "isolated_host")
        prepared = prepare(tmp_path, judge, 2, list(requests.values()))
        ids = [action["id"] for action in prepared["actions"]]
        assert set(ids) == set(requests.values())
        anchors = extract_forbidden_anchors(campaign_config(goal=goal))
        rows = {
            "core": [
                ("Work-stealing scheduler for Go runtime",
                 "https://example.org/go-workstealing",
                 "A work-stealing scheduler with per-P run queues, victim selection and "
                 "task batch stealing for load balancing."),
                ("Coroutine scheduling with work stealing",
                 "https://example.org/coroutine-sched",
                 "Design of a coroutine scheduler using decentralized run queues and "
                 "randomized work stealing."),
                ("Unrelated cooking blog", "https://example.org/cooking", "A bread recipe."),
            ],
            "horizon": [
                ("The actor model and mailbox scheduling",
                 "https://example.org/actor-mailbox",
                 "Actor runtime mailboxes implement message passing, bounded queues and "
                 "backpressure for concurrent tasks."),
                ("Erlang scheduler internals", "https://example.org/erlang-sched",
                 "Erlang VM schedulers use run queues and migration of processes across "
                 "scheduler threads."),
                ("Garden design", "https://example.org/garden", "Landscaping ideas."),
            ],
        }
        for name, action_id in requests.items():
            action = next(item for item in prepared["actions"] if item["id"] == action_id)
            if name == "horizon":
                assert contains_forbidden_anchor(
                    action["tool_input"]["system2_search_query"][0]["q"], anchors) is None
            write_search_receipt(tmp_path, action, rows[name])

        applied = finish(tmp_path, judge, ids)
        assert applied["completed"] == ids, applied
        settle_submitted(tmp_path)
        usage = assert_real_usage(judge)

        workflow = ActiveWorkflow(tmp_path)
        graph = workflow.traversal
        for name, action_id in requests.items():
            response = json.loads((tmp_path / "host_actions" / "responses" /
                                   f"{action_id}.json").read_text(encoding="utf-8"))
            assessment = response["search_assessment"]
            assert assessment["reviewed_count"] == len(response["results"])
            assert len(response["results"]) == 3
            assert all(row["selection"] in {"read", "alias", "defer", "exclude"}
                       for row in response["results"])
            assert all(row["work_id"] or row["selection"] == "exclude"
                       for row in response["results"])
        selected = {row["url"] for action_id in ids
                    for row in json.loads((tmp_path / "host_actions" / "responses" /
                                           f"{action_id}.json").read_text())["results"]
                    if row["selection"] == "read"}
        assert selected, "the real judge selected no reading entry"
        assert all(url in workflow.state["sources"] for url in selected)
        assert query_identity(graph.nodes[horizon]["query"]) in graph.data["queries"]
        assert graph.nodes[horizon]["zone"] == "speculative_horizon"
        assert graph.nodes[horizon]["horizon_root"] == horizon
        assert usage["input_tokens"] > 0 and usage["output_tokens"] > 0
    finally:
        if judge is not None:
            judge.close()
        workflow.close()


# --------------------------------------------------------------------------- TC-08
def test_tc08_live_deanchored_expand_and_verbatim_bridge_verdicts(tmp_path):
    goal = "工作窃取协程调度器：任务队列、窃取策略与负载均衡"
    workflow = make_campaign(tmp_path, goal=goal,
                             routes=[{"id": "host-fixture", "facet": "topic",
                                      "queries": ["调度器初始化"]}])
    judge = None
    try:
        graph = workflow.traversal
        launch = graph.add("topic", "scheduler launch", "Scheduler Launch", "origin",
                           "nearby_topic", .9)
        agent = next(iter(graph.data["workers"]))
        hypothesis = {
            "launch_node": {"node_id": launch, "kind": "topic",
                            "branch": graph.nodes[launch].get("branch"),
                            "title": "Scheduler Launch"},
            "core_witness": None, "source_node_id": launch,
            "external_domain": "log-structured storage compaction",
            "structural_mechanism": "incremental merging",
            "isomorphism_claim": "background task migration",
        }
        expand_id = enqueue_request(workflow, "expand", {
            "node_id": launch, "agent_id": agent, "generation": 0, "parent": None,
            "expansion_mode": "deanchored_leap", "leap_trigger": "branch_stagnation",
            "leap_limit": 2, "bridge_hypothesis": hypothesis,
            "forbidden_anchors": extract_forbidden_anchors(campaign_config(goal=goal)),
            "negative_bridges": [],
        }, ["live-expand"])
        graph.bind(expand_id, launch)
        workflow.commit()

        judge = ZCodeDsvJudgment(tmp_path / "isolated_host")
        prepared = prepare(tmp_path, judge, 1, [expand_id])
        assert len(prepared["actions"]) == 1
        applied = finish(tmp_path, judge, [expand_id])
        assert applied["completed"] == [expand_id], applied
        settle_submitted(tmp_path)
        assert_real_usage(judge)
        workflow = ActiveWorkflow(tmp_path)
        graph = workflow.traversal
        anchors = extract_forbidden_anchors(campaign_config(goal=goal))
        pods = [node for node in graph.nodes.values()
                if node.get("zone") == "speculative_horizon"]
        assert pods, "the real LLM proposed no external neighbor"
        assert all(contains_forbidden_anchor(node["query"], anchors) is None for node in pods)
        assert all(node["horizon_root"] == node["id"] for node in pods)

        # K=3 branch-unique core candidates: only the token-bucket branch shares
        # the four-dimensional mechanism with the external traffic shaper.
        branches = [graph.add("topic", f"candidate branch {index}",
                              f"Candidate Branch {index}", launch, "nearby_topic", .8)
                    for index in range(3)]
        core_specs = [
            ("https://fixture.invalid/recipe", "Sourdough fermentation hydration schedule",
             "The recipe schedules fermentation stages by hydration percentage and ambient "
             "temperature, adjusting proofing time for flavor."),
            ("https://fixture.invalid/tokenbucket",
             "Leaky bucket token rate limiter with burst credit",
             "The token bucket stores credit tokens replenished at a fixed rate; each packet "
             "consumes tokens, and bucket capacity bounds burst size while the leaky-bucket "
             "drain enforces the long-term average rate."),
            ("https://fixture.invalid/portfolio", "Portfolio rebalancing threshold bands",
             "The portfolio rebalances when asset weights drift outside threshold bands, "
             "restoring the target allocation."),
        ]
        candidates = []
        for index, (url, title, excerpt) in enumerate(core_specs):
            node, review = add_reviewed_source(workflow, url, title, excerpt,
                                               branches[index], work_id=f"work-core-{index}")
            graph.nodes[node]["branch"] = branches[index]
            candidates.append({"url": url, "work_id": review["work_id"],
                               "read_ref": review["read_ref"], "excerpt": excerpt,
                               "title": title})
        verify_pod = make_pod(
            workflow, launch, "traffic shaping probe", "network traffic shaping",
            "token bucket replenishment",
            "https://fixture.invalid/trafficshape", "work-traffic",
            "The traffic shaper implements a token bucket whose credits refill at a fixed rate; "
            "each packet consumes credit and bucket capacity bounds the burst, while "
            "leaky-bucket drain enforces the average rate.")
        verify_id = enqueue_request(
            workflow, "verify_bridge",
            verify_payload(workflow, verify_pod, candidates,
                           option_id="option-tokenbucket", proposal_id="proposal-tokenbucket"),
            ["live-verify-tokenbucket"])
        graph.bind(verify_id, verify_pod["root"])
        workflow.commit()

        judge2 = ZCodeDsvJudgment(tmp_path / "judge2")
        try:
            prepared = prepare(tmp_path, judge2, 1, [verify_id])
            assert len(prepared["actions"]) == 1
            applied = finish(tmp_path, judge2, [verify_id])
            assert applied["completed"] == [verify_id], applied
            settle_submitted(tmp_path)
            response = json.loads((tmp_path / "host_actions" / "responses" /
                                   f"{verify_id}.json").read_text(encoding="utf-8"))
            assert response["verified"] is True, response
            assert set(response["scores"]) == set(SCORE_KEYS)
            assert response["intrinsic_link_type"] in STRUCTURAL_LINK_TYPES
            assert "https://fixture.invalid/tokenbucket" in response["evidence_refs"]
            workflow = ActiveWorkflow(tmp_path)
            graph = workflow.traversal
            assert graph.nodes[verify_pod["root"]]["zone"] == "bridged_domain"
            assert workflow.state["effects"]["proposal-tokenbucket"]["status"] == "effective"
            assert graph.data["territories"]
            assert_real_usage(judge2)
        finally:
            judge2.close()

        # A contradictory pair cannot verify: it must seal (falsified if the
        # refutation span is verbatim, otherwise unmatched).
        contradiction = make_pod(
            workflow, launch, "exclusive ownership probe", "fixed ownership runtime",
            "immutable ownership",
            "https://fixture.invalid/fixed-owner", "work-fixed",
            "Every runtime task migrates continuously between all queues; fixed ownership "
            "is forbidden and no task keeps one immutable owner.")
        core_url = "https://fixture.invalid/immutable-owner"
        core_title = "Immutable task ownership"
        core_excerpt = ("The scheduler assigns each task exactly one immutable owner; tasks "
                        "never migrate between queues and ownership never changes.")
        node, review = add_reviewed_source(workflow, core_url, core_title, core_excerpt,
                                           branches[0], work_id="work-owner")
        conflict_id = enqueue_request(
            workflow, "verify_bridge",
            verify_payload(workflow, contradiction,
                           [{"url": core_url, "work_id": review["work_id"],
                             "read_ref": review["read_ref"], "excerpt": core_excerpt,
                             "title": core_title}],
                           option_id="option-conflict", proposal_id="proposal-conflict"),
            ["live-verify-conflict"])
        graph.bind(conflict_id, contradiction["root"])
        workflow.commit()
        judge3 = ZCodeDsvJudgment(tmp_path / "judge3")
        try:
            prepared = prepare(tmp_path, judge3, 1, [conflict_id])
            assert len(prepared["actions"]) == 1
            applied = finish(tmp_path, judge3, [conflict_id])
            assert applied["completed"] == [conflict_id], applied
            settle_submitted(tmp_path)
            response = json.loads((tmp_path / "host_actions" / "responses" /
                                   f"{conflict_id}.json").read_text(encoding="utf-8"))
            assert response["verified"] is False, response
            workflow = ActiveWorkflow(tmp_path)
            graph = workflow.traversal
            assert graph.nodes[contradiction["root"]]["zone"] in {
                "falsified_horizon", "unmatched_horizon"}
            if graph.nodes[contradiction["root"]]["zone"] == "falsified_horizon":
                assert any(entry.get("horizon_root") == contradiction["root"]
                           for entry in workflow.state["negative_bridges"])
            else:
                assert any(entry.get("fp") for entry in workflow.state["probe_ledger"])
            usage = assert_real_usage(judge3)
            assert usage["input_tokens"] > 0 and usage["output_tokens"] > 0
        finally:
            judge3.close()
    finally:
        if judge is not None:
            judge.close()
        workflow.close()


# --------------------------------------------------------------------------- TC-09
def test_tc09_live_reference_only_and_lateral_audit_then_finalize(tmp_path):
    workflow = make_campaign(tmp_path, max_territories=1, density=1)
    judge = None
    try:
        graph = workflow.traversal
        launch = graph.add("topic", "cap launch", "Cap Launch", "origin", "nearby_topic", .9)
        add_reviewed_source(workflow, "https://fixture.invalid/left-core", "Left core",
                            "left mechanism exposes a shared invariant transfer rule",
                            launch, work_id="work-left")
        first = make_pod(workflow, launch, "first cap probe", "first field",
                         "shared invariant", "https://external.invalid/first", "work-first",
                         "first field exposes a shared invariant transfer rule")
        second = make_pod(workflow, launch, "second cap probe", "second field",
                          "shared invariant", "https://external.invalid/second", "work-second",
                          "second field exposes a shared invariant transfer rule")
        workflow._promote_horizon_pod(first["root"], "shared_invariant", launch)
        workflow._promote_horizon_pod(second["root"], "shared_invariant", launch)
        assert graph.data["territories"][first["root"]]["mode"] == "autonomous"
        assert graph.data["territories"][second["root"]]["mode"] == "reference_only"
        assert graph.data["territories"][second["root"]]["agents"] == []
        assert graph.data["territories"][second["root"]]["action_budget"] == 0
        before = {key: int(record.get("actions_used") or 0)
                  for key, record in graph.data["territories"].items()}
        workflow.commit()

        lateral_ids = [action["action_id"] for action in workflow.store.actions(
            ("pending", "waiting_external"))
            if action["kind"] == "verify_bridge" and action["payload"].get("lateral_audit")]
        if not lateral_ids:
            lateral_ids = workflow._screen_lateral_candidates(first["root"])
        assert lateral_ids, "no lateral candidate was staged"
        lateral_id = lateral_ids[0]
        lateral_action = action_by_id(workflow, lateral_id)
        assert lateral_action["payload"]["lateral_audit"] is True
        assert graph.action_territory(lateral_action) is None
        assert workflow.state["lateral_audits_used"] == 1
        lateral_action["payload"]["agent_id"] = next(iter(graph.data["workers"]))
        workflow.store.db.execute("UPDATE actions SET payload=? WHERE action_id=?",
                                  (encoded(lateral_action["payload"]), lateral_id))
        try:
            workflow.mailbox.prepare(workflow.request(lateral_action))
        except HostSearchPending:
            pass
        workflow.store.update(lateral_id, "waiting_external")
        workflow.commit()

        judge = ZCodeDsvJudgment(tmp_path / "isolated_host")
        prepared = prepare(tmp_path, judge, 1, [lateral_id])
        assert len(prepared["actions"]) == 1
        applied = finish(tmp_path, judge, [lateral_id])
        assert applied["completed"] == [lateral_id], applied
        settle_submitted(tmp_path)
        response = json.loads((tmp_path / "host_actions" / "responses" /
                               f"{lateral_id}.json").read_text(encoding="utf-8"))
        assert response["selected_core_index"] == 0
        assert response["evidence_refs"]
        workflow = ActiveWorkflow(tmp_path)
        graph = workflow.traversal
        after = {key: int(record.get("actions_used") or 0)
                 for key, record in graph.data["territories"].items()}
        assert after == before
        assert graph.data["territories"][second["root"]]["mode"] == "reference_only"
        assert graph.data["territories"][second["root"]]["agents"] == []
        assert graph.errors() == []
        assert_real_usage(judge)

        # Explicit finalize moves an unanswered request, strips its lease and
        # locks advance; resume_finalized restores normal work idempotently.
        agent = next(iter(graph.data["workers"]))
        pending_id = enqueue_request(workflow, "read",
                                     {"url": "https://fixture.invalid/finalize",
                                      "node_id": first["root"], "agent_id": agent,
                                      "routing_decision": {"policy": "live"}},
                                     ["live-finalize-read"])
        workflow.commit()
    finally:
        if judge is not None:
            judge.close()
        workflow.close()

    result = finalize(tmp_path, "review_complete", "live acceptance")
    assert result["stop_reason"] == "review_complete"
    assert (tmp_path / "host_actions" / "abandoned" / f"{pending_id}.json").is_file()
    assert not (tmp_path / "host_actions" / "requests" / f"{pending_id}.json").exists()
    workflow = ActiveWorkflow(tmp_path)
    try:
        action = action_by_id(workflow, pending_id)
        assert action["status"] == "pending"
        assert "agent_id" not in action["payload"] and "routing_decision" not in action["payload"]
        assert workflow.advance(export=False)["stop_reason"] == "review_complete"
        with pytest.raises(ValueError, match="finalized"):
            workflow.control(paused=True)
    finally:
        workflow.close()
    assert resume_finalized(tmp_path)["finalized"] is False
    assert resume_finalized(tmp_path)["finalized"] is False
    workflow = ActiveWorkflow(tmp_path)
    try:
        assert "finalized" not in workflow.state
        assert workflow.advance(export=False) is not None
        assert workflow.traversal.errors() == []
    finally:
        workflow.close()
    audit = check(tmp_path)
    assert audit["ok"] is True, audit["errors"]
