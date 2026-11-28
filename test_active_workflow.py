"""Offline regression cases for the active workflow and four audited gaps."""
import hashlib
import json
from pathlib import Path

import pytest

from search_domain.actions import ActionStore, run_lock
from search_domain.campaign import start, advance, pending_requests
from search_domain.host_provider import HostSearchMailbox
from search_domain.workflow import advance as active_advance, control, check


def config(**overrides):
    return {"mode": "active", "strategy": "research", "source_mode": "fixture", "goal": "metal fracture fixture",
        "agents": 3, "request_budget": 8, "read_budget": 20, "plan_budget": 3,
        "challenge_budget": 3, "review_budget": 8, "tool_budget": 64,
        "epoch_actions": 3, "routes": [{"id": "host-fixture", "facet": "mechanisms",
                                            "queries": ["initial fixture query"]}], **overrides}


class FixtureHost:
    def __init__(self, directory, *, expand=True):
        self.directory = directory
        self.expand = expand
        self.calls = []

    def opened(self, url, text="This fixture examines mechanisms of fracture in metallic materials."):
        name = hashlib.sha256(url.encode()).hexdigest()[:12]
        path = self.directory / "raw" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"fixture": True, "text": f"Source: open({url}); Abstract: {text}"}), encoding="utf-8")
        return str(path.relative_to(self.directory)), text

    def __call__(self, request):
        self.calls.append(request)
        kind = request["action_type"]
        if kind == "search":
            tag = "child" if request["region_id"] != "root" else "initial"
            return {"results": [{"url": f"https://fixture.invalid/{tag}", "title": tag}],
                    "usage": {"tool_calls": 1}}
        if kind == "read":
            uri = request["url"]
            ref, excerpt = self.opened(uri)
            review = {"decision": "relevant", "evidence_level": "abstract", "facets": ["mechanisms"],
                      "rationale": "fixture abstract supports topic relevance", "source_excerpt": excerpt,
                      "read_ref": ref, "work_id": uri, "claims": ["fixture claim about void growth"]}
            discoveries = []
            if self.expand and uri.endswith("initial"):
                discoveries = [{"proposal_id": "new-island", "kind": "new_domain", "title": "grain boundary effects",
                    "region_id": "root", "payload": {"component_id": "island", "queries": ["new grain boundary query"]},
                    "confidence": .95, "evidence_refs": [uri]},
                    {"proposal_id": "rejected-island", "kind": "new_domain", "title": "unrelated alternative",
                     "region_id": "root", "payload": {"component_id": "rejected"},
                     "confidence": .95, "evidence_refs": [uri]}]
            if self.expand and uri.endswith("child"):
                discoveries = [{"proposal_id": "evaluator", "kind": "new_evaluator", "title": "require fracture evidence",
                    "region_id": "island", "payload": {"evaluator_factory": "content-policy", "evaluator_id": "fracture-policy",
                         "capability_witness": "host-tool-evidence", "required_terms": ["fracture"]},
                    "confidence": .95, "evidence_refs": [uri]}]
            return {"review": review, "discoveries": discoveries}
        if kind == "review_proposal":
            uri = "https://fixture.invalid/independent-review"
            ref, _ = self.opened(uri)
            return {"approve": request["proposal_id"] != "rejected-island", "rationale": "independent fixture evidence",
                    "evidence_refs": [uri], "read_refs": [ref]}
        if kind == "challenge":
            return {"stance": "inconclusive", "rationale": "fixture challenge found no independent result"}
        return {"rationale": "fixture has no additional directions", "queries": [], "proposals": []}


def test_real_entry_waits_without_consuming_budget(tmp_path):
    summary = start(tmp_path, config())
    assert summary["mode"] == "active"
    assert summary["stop_reason"] == "host_actions_pending"
    assert summary["workflow"]["actions_used"] == 0
    requests = pending_requests(tmp_path)
    assert requests[0]["action_type"] == "search"
    assert advance(tmp_path)["workflow"]["actions_used"] == 0


def test_inflight_budget_reservation_and_answer_after_limit_reduction(tmp_path):
    settings = config(request_budget=1)
    settings["routes"][0]["queries"] = ["first", "second"]
    start(tmp_path, settings)
    requests = pending_requests(tmp_path)
    assert len(requests) == 1
    assert requests[0]["query"] == "first"
    HostSearchMailbox(tmp_path / "host_actions").submit(requests[0]["request_id"],
        {"results": [], "usage": {"tool_calls": 3}})
    control(tmp_path, budgets={"tool_budget": 1})
    summary = advance(tmp_path)
    assert summary["requests_used"] == 1
    assert summary["workflow"]["tool_calls_used"] == 3
    assert summary["workflow"]["usage_warnings"]
    assert summary["stop_reason"] == "action_budget_exhausted"
    assert not pending_requests(tmp_path)
    assert check(tmp_path)["ok"]


def test_callback_failure_retains_receipt_and_can_resume(tmp_path):
    start(tmp_path, config())

    def unavailable(request):
        raise ConnectionError("fixture connection lost")

    summary = active_advance(tmp_path, host=unavailable)
    assert summary["workflow"]["queue"]["failed"] >= 1
    assert check(tmp_path)["ok"]
    actions = json.loads((tmp_path / "actions.json").read_text(encoding="utf-8"))
    failed = next(item for item in actions if item["kind"] == "search")
    assert "ConnectionError" in failed["error"]
    control(tmp_path, retry_action_id=failed["action_id"])
    resumed = active_advance(tmp_path, host=FixtureHost(tmp_path, expand=False))
    assert resumed["content_reviews"] == 1


def test_object_meta_expansion_effect_and_rejected_branch(tmp_path):
    start(tmp_path, config())
    host = FixtureHost(tmp_path)
    summary = active_advance(tmp_path, host=host)
    assert summary["report"]["domain_version"] > 1
    assert summary["workflow"]["epoch"] >= 3
    frames = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))["frames"]
    evaluations = [frame for frame in frames if frame["kind"] == "evaluator_effect_checked"]
    assert evaluations and all(frame["status"] in {"verified", "blocked"} for frame in evaluations)
    assert all(frame["effect_status"] in {"effective", "accepted_no_effect"} for frame in evaluations)
    assert summary["workflow"]["effects"]["new-island"]["status"] == "effective"
    plan_context = next(call["context"] for call in host.calls if call["action_type"] == "plan")
    assert plan_context["query_feedback"]
    assert "new_candidates" in plan_context["query_feedback"][0]
    assert all("evaluation_status" in source for source in plan_context["sources"])
    assert plan_context["limits"]["search"] == 8
    assert "rejected-island" not in summary["workflow"]["effects"]
    ledger = json.loads((tmp_path / "ledger.json").read_text(encoding="utf-8"))
    assert "island" in ledger["components"] and "rejected" not in ledger["components"]
    before = summary["workflow"]["actions_used"]
    resumed = active_advance(tmp_path, host=host)
    assert resumed["workflow"]["actions_used"] == before
    assert check(tmp_path)["ok"]


def test_capability_effect_does_not_credit_another_branchs_existing_candidate(tmp_path):
    from search_domain.workflow import ActiveWorkflow
    start(tmp_path, config())
    host = FixtureHost(tmp_path, expand=False)
    active_advance(tmp_path, host=host)
    workflow = ActiveWorkflow(tmp_path)
    try:
        with workflow.store.transaction():
            workflow.state["effects"]["duplicate-effect"] = {"status": "awaiting_result", "before_options": []}
            workflow.search("duplicate through another branch", "host-fixture", "root",
                            parent="fixture", proposal_id="duplicate-effect")
            workflow.commit()
    finally:
        workflow.store.close()
    summary = active_advance(tmp_path, host=host)
    assert summary["workflow"]["effects"]["duplicate-effect"]["status"] == "accepted_no_effect"
    assert not summary["workflow"]["effects"]["duplicate-effect"]["new_candidates"]


def test_budget_deferred_queries_resume_without_loss(tmp_path):
    start(tmp_path, config(request_budget=1, read_budget=1))
    host = FixtureHost(tmp_path, expand=False)

    def search_many(request):
        if request["action_type"] == "search" and request["query"] == "initial fixture query":
            return {"results": [], "additional_queries": [f"query {index}" for index in range(70)]}
        return host(request)

    first = active_advance(tmp_path, host=search_many)
    assert len(first["query_history"]) == 71
    assert first["workflow"]["queue"]["deferred"] == 70
    control(tmp_path, budgets={"request_budget": 3})
    second = active_advance(tmp_path, host=search_many)
    assert second["requests_used"] == 3
    assert len(second["query_history"]) == 71


def test_response_idempotence_and_transaction_rollback(tmp_path):
    start(tmp_path, config())
    request = pending_requests(tmp_path)[0]
    mailbox = HostSearchMailbox(tmp_path / "host_actions")
    mailbox.submit(request["request_id"], {"results": [{"url": "https://fixture.invalid/initial", "title": "fixture"}]})
    first = advance(tmp_path)
    assert first["requests_used"] == 1
    assert advance(tmp_path)["requests_used"] == 1
    read_request = next(item for item in pending_requests(tmp_path) if item["action_type"] == "read")
    mailbox.submit(read_request["request_id"], {"review": {"decision": "relevant"}})
    failed = advance(tmp_path)
    assert failed["content_reviews"] == 0
    assert failed["workflow"]["queue"]["failed"] == 1
    assert check(tmp_path)["ok"]


def test_pause_budget_control_and_writer_lock(tmp_path):
    start(tmp_path, config())
    control(tmp_path, paused=True)
    host = FixtureHost(tmp_path)
    assert active_advance(tmp_path, host=host)["stop_reason"] == "paused_by_user"
    assert not host.calls
    with run_lock(tmp_path):
        with pytest.raises(ValueError, match="another process"):
            active_advance(tmp_path)
    control(tmp_path, paused=False)
    assert active_advance(tmp_path, host=host)["workflow"]["actions_used"] > 0


def test_store_fairness_and_failure_rollback(tmp_path):
    store = ActionStore(tmp_path)
    with store.transaction():
        old = store.enqueue("read", {"url": "old"}, priority=-1000)
    visited = []
    for index in range(12):
        with store.transaction():
            store.enqueue("read", {"url": f"new-{index}"}, priority=1000)
            action, _ = store.choose(store.actions(("pending",)))
            visited.append(action["action_id"])
            store.completed(action, {})
    assert old in visited[:4]
    with pytest.raises(RuntimeError):
        with store.transaction():
            store.enqueue("search", {"query": "rolled back"})
            raise RuntimeError("crash fixture")
    assert not any(action["kind"] == "search" for action in store.actions())
    store.close()


def test_retry_preserves_failed_receipt_and_recovery(tmp_path):
    start(tmp_path, config())
    host = FixtureHost(tmp_path, expand=False)
    first = pending_requests(tmp_path)[0]
    mailbox = HostSearchMailbox(tmp_path / "host_actions")
    mailbox.submit(first["request_id"], {"error": "temporary transport error"})
    advance(tmp_path)
    control(tmp_path, retry_action_id=first["request_id"])
    summary = active_advance(tmp_path, host=host)
    assert summary["requests_used"] == 2
    assert summary["workflow"]["queue"]["failed"] == 1
    assert summary["content_reviews"] == 1
    assert json.loads(mailbox._path("responses", first["request_id"]).read_text())["error"]
    assert check(tmp_path)["ok"]


def test_grammar_change_generates_new_queries_and_restores_provider(tmp_path):
    start(tmp_path, config(request_budget=12))
    host = FixtureHost(tmp_path, expand=False)

    def expanding_host(request):
        kind = request["action_type"]
        if kind == "search" and request["provider_id"] == "derived":
            version = request["grammar_version"]
            return {"results": [{"url": f"https://fixture.invalid/extra-{version}", "title": f"extra {version}"}]}
        response = host(request)
        if kind == "read" and request["url"].endswith("initial"):
            response["discoveries"] = [{"proposal_id": "provider", "kind": "new_candidate_provider",
                "title": "declarative query provider", "region_id": "root", "confidence": .95,
                "evidence_refs": [request["url"]], "payload": {"provider_factory": "host-query-template",
                    "provider_id": "derived", "region_id": "root", "capability_witness": "host-tool-evidence",
                    "queries": ["boundary fixture {grammar_terms}"]}}]
        if kind == "read" and request["url"].endswith("extra-1"):
            response["discoveries"] = [{"proposal_id": "dimension", "kind": "new_dimension",
                "title": "boundary condition", "region_id": "root", "confidence": .95,
                "evidence_refs": [request["url"]], "payload": {
                    "dimension": {"name": "boundary", "kind": "categorical", "values": ["periodic"]}}}]
        return response

    summary = active_advance(tmp_path, host=expanding_host)
    assert summary["report"]["grammar_version"] == 2
    queries = summary["query_history"]
    assert any(query["provider_id"] == "derived" and "periodic" in query["query"] for query in queries)
    assert sum(query["query"] == "initial fixture query" for query in queries) == 1
    assert summary["workflow"]["effects"]["dimension"]["status"] == "effective"
    from search_domain.workflow import ActiveWorkflow
    workflow = ActiveWorkflow(tmp_path)
    try:
        assert "periodic" in workflow.coordinator.providers["derived"].initial_queries[0]
    finally:
        workflow.store.close()


def test_bridge_is_executed_before_ledger_connectivity(tmp_path):
    start(tmp_path, config())
    host = FixtureHost(tmp_path)

    def bridge_host(request):
        if request["action_type"] == "verify_bridge":
            refs = ["https://fixture.invalid/initial", "https://fixture.invalid/child"]
            return {"verified": True, "rationale": "two reviewed fixture works support the relationship",
                    "evidence_refs": refs, "read_refs": [host.opened(uri)[0] for uri in refs]}
        response = host(request)
        if request["action_type"] == "read" and request["url"].endswith("child"):
            response["discoveries"] = [{"proposal_id": "bridge", "kind": "new_bridge",
                "title": "connect fixture regions", "region_id": "island", "confidence": .95,
                "evidence_refs": [request["url"]], "payload": {"left": "root", "right": "island"}}]
        return response

    summary = active_advance(tmp_path, host=bridge_host)
    ledger = json.loads((tmp_path / "ledger.json").read_text(encoding="utf-8"))
    assert "island" in ledger["edges"]["root"]
    assert summary["workflow"]["effects"]["bridge"]["status"] == "effective"
    assert check(tmp_path)["ok"]


def test_review_revision_supersedes_support_and_projection_recovers(tmp_path):
    start(tmp_path, config())
    host = FixtureHost(tmp_path, expand=False)
    active_advance(tmp_path, host=host)
    (tmp_path / "ledger.json").write_text("{}", encoding="utf-8")
    store = ActionStore(tmp_path)
    with store.transaction():
        store.enqueue("read", {"url": "https://fixture.invalid/initial", "parent": "content-change"},
                      identity=["revision", 2])
    store.close()

    def revised(request):
        result = host(request)
        if request["action_type"] == "read":
            result["review"]["decision"] = "irrelevant"
            result["review"]["facets"] = []
            result["review"]["claims"] = []
        return result

    summary = active_advance(tmp_path, host=revised)
    assert summary["report"]["coverage"] == 0
    assert summary["report"]["evidence_stats"]["verified_observations"] == 0
    assert summary["workflow"]["claims"][0]["status"] == "unconfirmed"
    assert check(tmp_path)["ok"]


def test_counterevidence_survives_normal_read_and_is_revoked_by_revision(tmp_path):
    start(tmp_path, config())
    host = FixtureHost(tmp_path, expand=False)
    counter_url = "https://fixture.invalid/counterevidence"

    def challenging(request):
        if request["action_type"] == "challenge":
            reference, excerpt = host.opened(counter_url)
            return {"stance": "oppose", "source": {"url": counter_url, "title": "counterevidence"},
                "review": {"decision": "relevant", "evidence_level": "abstract", "facets": ["mechanisms"],
                    "rationale": "fixture evidence challenges the initial claim", "source_excerpt": excerpt,
                    "read_ref": reference, "work_id": counter_url, "claims": []}}
        response = host(request)
        if request["action_type"] == "read" and request["url"] == counter_url:
            response["review"]["claims"] = []
        return response

    summary = active_advance(tmp_path, host=challenging)
    assert summary["workflow"]["claims"][0]["status"] == "contested"
    assert summary["workflow"]["challenger"]
    store = ActionStore(tmp_path)
    with store.transaction():
        store.enqueue("read", {"url": counter_url, "parent": "counterevidence-revision"}, identity="counter-revision")
    store.close()

    def revised(request):
        response = challenging(request)
        if request["action_type"] == "read" and request["url"] == counter_url:
            response["review"].update(decision="irrelevant", facets=[], claims=[])
        return response

    revised_summary = active_advance(tmp_path, host=revised)
    assert revised_summary["workflow"]["claims"][0]["status"] == "supported"
    assert not revised_summary["workflow"]["challenger"]
    assert check(tmp_path)["ok"]


def test_legacy_activation_adopts_frontier_and_preserves_original(tmp_path):
    from search_domain.workflow import activate
    from search_domain.campaign import pending_requests as pending
    old = tmp_path / "old"
    start(old, config(mode="discovery"))
    request = pending(old)[0]
    HostSearchMailbox(Path(request["request_file"]).parent.parent).submit(request["request_id"],
        {"results": [{"url": "https://fixture.invalid/initial", "title": "old source"}]})
    advance(old)
    before = (old / "ledger.json").read_bytes()
    target = tmp_path / "active"
    adopted = activate(old, target)
    assert adopted["requests_used"] == 1
    assert adopted["workflow"]["queue"]["pending"] == 1
    assert (old / "ledger.json").read_bytes() == before
    assert active_advance(target, host=FixtureHost(target, expand=False))["content_reviews"] == 1
    assert check(target)["ok"]


def test_active_audit_detects_reading_and_response_tampering(tmp_path):
    start(tmp_path, config())
    active_advance(tmp_path, host=FixtureHost(tmp_path, expand=False))
    source = next((tmp_path / "raw").glob("*.json"))
    source.write_text("{}", encoding="utf-8")
    assert not check(tmp_path)["ok"]
