"""Offline database and workflow regressions. All search content is a fixture."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sqlite3

import pytest

from search_domain.actions import ActionStore
from search_domain.campaign import start, pending_requests
from search_domain.memory import SearchMemory, import_campaign
from search_domain.workflow import advance, check, control
from search_domain._vendor.ukb.ukb.api import UKB
from test_active_workflow import config, FixtureHost


def settings(tmp_path, **overrides):
    return config(memory={"root": str(tmp_path / "shared")}, advance_seconds=90, **overrides)


def completed(directory, cfg, host=None):
    start(directory, cfg)
    return advance(directory, host=host or FixtureHost(directory, expand=False))


def test_two_runs_reuse_search_and_read_with_receipts_and_zero_external_cost(tmp_path):
    cfg = settings(tmp_path)
    first, second = tmp_path / "first", tmp_path / "second"
    one = completed(first, cfg)
    for path in (first / "raw").glob("*.json"):
        path.unlink()
    two = start(second, cfg)
    assert one["requests_used"] == 1 and two["requests_used"] == 0
    assert two["content_reviews"] == 1 and two["workflow"]["memory_reused"] == 2
    assert two["workflow"]["tool_calls_used"] == 0
    assert check(second)["ok"]
    memory = SearchMemory(tmp_path / "shared")
    try:
        counts = memory.status()
        assert counts["sources"] == 1 and counts["hits"] == 2
        assert counts["observations"] == 2 and counts["ukb_pending"] == 0
        comparisons = memory.compare(memory.scope(cfg))
        assert comparisons[0]["attempts"] == 1
        assert comparisons[0]["relevant_groups"] == 1
    finally:
        memory.close()


def test_pending_shared_work_is_not_dispatched_twice(tmp_path):
    cfg = settings(tmp_path)
    first, second = tmp_path / "first", tmp_path / "second"
    start(first, cfg)
    waiting = start(second, cfg)
    assert waiting["stop_reason"] == "shared_search_pending"
    assert not pending_requests(second)
    advance(first, host=FixtureHost(first, expand=False))
    resumed = advance(second)
    assert resumed["requests_used"] == 0 and resumed["content_reviews"] == 1
    assert resumed["workflow"]["memory_reused"] == 2


def test_multiple_queries_keep_paths_and_comparison_counts(tmp_path):
    cfg = settings(tmp_path)
    cfg["routes"][0]["queries"] = ["fixture one", "fixture two", "fixture three"]
    completed(tmp_path / "run", cfg)
    memory = SearchMemory(tmp_path / "shared")
    try:
        counts = memory.status()
        assert counts["sources"] == 1 and counts["hits"] == 3
        experience = memory.compare(memory.scope(cfg))[0]
        assert experience["attempts"] == 3 and experience["new_sources"] == 1
        assert experience["relevant_groups"] == 1
        assert experience["duplicate_rate"] == pytest.approx(2 / 3)
        assert .75 <= experience["priority_factor"] <= 1.25
        items = memory.list_records("hits", memory.scope(cfg), limit=2)
        assert len(items["items"]) == 2 and items["next_cursor"]
        tail = memory.list_records("hits", memory.scope(cfg), after=items["next_cursor"], limit=2)
        assert len(tail["items"]) == 1 and tail["next_cursor"] is None
    finally:
        memory.close()
    cfg["routes"][0]["queries"] = ["fresh fixture selection"]
    start(tmp_path / "selection", cfg)
    frames = json.loads((tmp_path / "selection/trace.json").read_text(encoding="utf-8"))["frames"]
    selected = next(frame for frame in frames if frame["kind"] == "action_selected")
    assert selected["memory_feedback"]["attempts"] == 3
    assert .75 <= selected["memory_feedback"]["factor"] <= 1.25
    assert selected["memory_feedback"]["factor"] != 1


def test_failed_request_is_retained_and_retry_can_succeed(tmp_path):
    cfg = settings(tmp_path)
    run = tmp_path / "run"
    start(run, cfg)
    request = pending_requests(run)[0]

    def unavailable(request):
        raise ConnectionError("offline fixture failure")

    advance(run, host=unavailable)
    control(run, retry_action_id=request["request_id"])
    result = advance(run, host=FixtureHost(run, expand=False))
    assert result["requests_used"] == 2 and result["content_reviews"] == 1
    memory = SearchMemory(tmp_path / "shared")
    try:
        comparison = memory.compare(memory.scope(cfg))[0]
        assert comparison["attempts"] == 2 and comparison["failure_rate"] == .5
    finally:
        memory.close()


def test_expired_cache_and_disabled_reuse_execute_fresh_work(tmp_path):
    cfg = settings(tmp_path)
    completed(tmp_path / "one", cfg)
    memory = SearchMemory(tmp_path / "shared")
    try:
        memory.conn.execute("UPDATE cache SET completed_at=0")
    finally:
        memory.close()
    host = FixtureHost(tmp_path / "two", expand=False)
    two = completed(tmp_path / "two", cfg, host)
    assert two["requests_used"] == 1 and two["workflow"]["memory_reused"] == 0
    cfg["memory"]["max_age_seconds"] = 0
    three = completed(tmp_path / "three", cfg)
    assert three["requests_used"] == 1 and three["workflow"]["memory_reused"] == 0


def test_lease_expiry_and_independent_connections(tmp_path):
    first, second = SearchMemory(tmp_path), SearchMemory(tmp_path)
    try:
        options = {"max_age_seconds": 100, "lease_seconds": 10}
        assert first.acquire("key", "one", **options)["status"] == "acquired"
        assert second.acquire("key", "two", **options)["status"] == "waiting"
        first.renew("key", "one", 20)
        assert second.busy("key", "two")
        first.conn.execute("UPDATE leases SET expires_at=0")
        assert second.acquire("key", "two", **options)["status"] == "acquired"
    finally:
        first.close()
        second.close()


def test_identity_separates_scope_filters_pagination_and_strategy_contents(tmp_path):
    cfg = settings(tmp_path)
    run = tmp_path / "run"
    start(run, cfg)
    store = ActionStore(run)
    try:
        action = store.actions()[0]
        coordinator = store.get("checkpoint")["coordinator"]
    finally:
        store.close()
    baseline = SearchMemory.identity(cfg, action, coordinator)["request_key"]
    for modified in (dict(cfg, goal="another fixture task"), dict(cfg, search_context={"year_from": 2024}),
                     dict(cfg, source_mode="real"), dict(cfg, max_results=10)):
        assert SearchMemory.identity(modified, action, coordinator)["request_key"] != baseline
    continuation = deepcopy(action)
    continuation["payload"]["continuation"] = "page-two"
    assert SearchMemory.identity(cfg, continuation, coordinator)["request_key"] != baseline
    strategy = deepcopy(coordinator)
    strategy["grammar"]["history"][0]["dimensions"] = [{"name": "fixture", "kind": "categorical", "values": ["new"]}]
    assert SearchMemory.identity(cfg, action, strategy)["request_key"] != baseline


def test_plan_reads_history_and_stores_evidence_linked_lessons(tmp_path):
    cfg = settings(tmp_path)
    run = tmp_path / "run"
    host = FixtureHost(run, expand=False)

    def planning(request):
        if request["action_type"] == "plan":
            context = request["context"]["search_memory"]
            attempt = next(item for item in context["recent_attempts"] if item["kind"] == "search")
            return {"rationale": "fixture comparison grounded in the saved attempt", "lessons": [{
                "condition": "this fixture task", "recommendation": "reuse the fixture's known source",
                "rationale": "one query already returned and verified the fixture source",
                "attempt_ids": [attempt["id"]], "counterexamples": [],
                "invalidation": "source content or task conditions change", "confidence": .6}]}
        return host(request)

    completed(run, cfg, planning)
    memory = SearchMemory(tmp_path / "shared")
    try:
        assert memory.status()["lessons"] == 1
        assert memory.status()["ukb_pending"] == 0
        context = memory.context(memory.scope(cfg))
        assert context["lessons"][0]["data"]["approval_status"] == "candidate"
        with pytest.raises(ValueError, match="attempt"):
            memory.add_lesson(cfg, memory.run_id(run), {**context["lessons"][0]["data"], "attempt_ids": ["invented"]})
    finally:
        memory.close()


def test_ukb_receives_readable_candidates_without_synthetic_review(tmp_path):
    cfg = settings(tmp_path)
    completed(tmp_path / "run", cfg)
    kb = UKB(str(tmp_path / "shared/ukb"))
    try:
        catalog = kb.catalog("search_memory", {"topic": ["search_memory"]}, types=["search_attempt"])
        assert catalog["items"]
        entry = kb.read("search_memory", entry_refs=[catalog["items"][0]["ref"]])["items"][0]
        assert entry["status"] == "candidate"
        assert entry["fields"]["record_id"] and entry["sources"][0]["locator"].startswith("search-memory:")
        assert kb.verify_audit()["ok"]
        assert kb.conn.execute("SELECT COUNT(*) FROM review_decision").fetchone()[0] == 0
    finally:
        kb.close()


def test_ukb_outbox_recovers_commit_before_ack_without_duplicate(tmp_path, monkeypatch):
    cfg = settings(tmp_path)
    run = tmp_path / "run"
    start(run, cfg)
    memory = SearchMemory(tmp_path / "shared")
    try:
        with memory.transaction():
            memory._queue("search_attempt", "outbox fixture", {"record_id": "outbox-test", "scope_id": memory.scope(cfg),
                "kind": "search", "query": "fixture", "status": "failed", "cache_reuse": False, "snapshot": "fixture"})
        propose = UKB.propose

        def interrupted(self, *args, **kwargs):
            propose(self, *args, **kwargs)
            raise ValueError("fixture interruption after UKB commit")

        monkeypatch.setattr(UKB, "propose", interrupted)
        assert memory.sync_ukb()["pending"] == 1
        monkeypatch.setattr(UKB, "propose", propose)
        assert memory.sync_ukb()["pending"] == 0
        kb = UKB(str(tmp_path / "shared/ukb"))
        try:
            assert kb.conn.execute("SELECT COUNT(*) FROM entry_revision WHERE title='outbox fixture'").fetchone()[0] == 1
        finally:
            kb.close()
    finally:
        memory.close()


def test_sync_failure_recovers_from_committed_campaign_without_repeating_search(tmp_path, monkeypatch):
    cfg = settings(tmp_path)
    run = tmp_path / "run"
    start(run, cfg)
    original = SearchMemory.sync_run
    interrupted = False

    def failing(self, directory, store):
        nonlocal interrupted
        if store.get("runtime")["actions_used"] and not interrupted:
            interrupted = True
            raise OSError("fixture memory unavailable after local commit")
        return original(self, directory, store)

    monkeypatch.setattr(SearchMemory, "sync_run", failing)
    host = FixtureHost(run, expand=False)
    with pytest.raises(OSError):
        advance(run, host=host)
    result = advance(run, host=host)
    assert result["requests_used"] == 1
    assert sum(call["action_type"] == "search" for call in host.calls) == 1
    assert check(run)["ok"]


def test_import_is_idempotent_and_attach_preserves_local_history(tmp_path):
    cfg = config(advance_seconds=90)
    run = tmp_path / "run"
    completed(run, cfg)
    before = json.loads((run / "summary.json").read_text(encoding="utf-8"))["workflow"]["actions_used"]
    first = import_campaign(run, tmp_path / "shared", attach=True)
    second = import_campaign(run, tmp_path / "shared")
    for key in ("attempts", "sources", "hits", "observations"):
        assert first[key] == second[key]
    after = advance(run)
    assert after["workflow"]["actions_used"] == before
    assert after["workflow"]["memory"]["attempts"] == first["attempts"]


def test_real_receipt_policy_and_corrupt_archive(tmp_path):
    memory = SearchMemory(tmp_path / "memory")
    try:
        assert memory._attachments({"results": []}, tmp_path, "search", "real") is None
        assert memory._attachments({"results": []}, tmp_path, "search", "fixture") == {}
        sha = memory.archive(b"fixture original")
        (memory.receipts / sha).write_bytes(b"changed")
        with pytest.raises(ValueError, match="damaged"):
            memory.receipt(sha)
    finally:
        memory.close()


def test_traversal_memory_keeps_nodes_edges_walkers_and_reuses_searches(tmp_path):
    from test_traversal import settings as traversal_settings, GraphHost
    cfg = traversal_settings(memory={"root": str(tmp_path / "shared")}, advance_seconds=90)
    first, second = tmp_path / "first", tmp_path / "second"
    one = completed(first, cfg, GraphHost(first))
    two = completed(second, cfg, GraphHost(second))
    assert two["requests_used"] < one["requests_used"]
    assert two["workflow"]["memory_reused"] >= 2
    assert check(second)["ok"]
    memory = SearchMemory(tmp_path / "shared")
    try:
        assert memory.status()["walkers"] == 6
        assert memory.status()["relations"] > 0
        spaces = memory.list_records("spaces", memory.scope(cfg), limit=100)["items"]
        assert any(item["region_id"].startswith("traversal:") and item["data"]["visits"] for item in spaces)
    finally:
        memory.close()


def test_replay_receipt_written_before_local_commit_recovers_cost_marker(tmp_path):
    cfg = settings(tmp_path)
    completed(tmp_path / "first", cfg)
    second = tmp_path / "second"
    start(second, cfg)
    # Restore the search action to its pre-consumption checkpoint while retaining
    # its already materialized replay receipt, as a process interruption can do.
    from search_domain.workflow import ActiveWorkflow
    third = tmp_path / "third"
    workflow = ActiveWorkflow(third, cfg)
    try:
        action = workflow.store.actions()[0]
        with workflow.store.transaction():
            identity = workflow._memory_identity(action)
            cached = workflow.memory.lookup(identity["request_key"], 86400)
            workflow._reuse_memory(action, cached)
            workflow.state["memory_replays"] = {}
            workflow.commit()
    finally:
        workflow.close()
    result = advance(third)
    assert result["requests_used"] == 0
    assert result["workflow"]["memory_reused"] == 2
    assert check(third)["ok"]


def test_traversal_expansion_can_record_lessons_and_parameter_changes_rekey_pending_work(tmp_path):
    from test_traversal import settings as traversal_settings, GraphHost
    from search_domain.workflow import ActiveWorkflow
    cfg = traversal_settings(memory={"root": str(tmp_path / "shared")}, advance_seconds=90)
    run = tmp_path / "run"
    host = GraphHost(run)

    def learning(request):
        result = host(request)
        if request["action_type"] == "expand":
            attempt = next(item for item in request["search_memory"]["recent_attempts"]
                           if item["kind"] == "search" and item["status"] == "completed")
            result["lessons"] = [{"condition": "the fixture graph", "recommendation": "reuse known graph queries",
                "rationale": "saved search attempts identify already explored points", "attempt_ids": [attempt["id"]],
                "invalidation": "the fixture graph or retrieval parameters change"}]
        return result

    completed(run, cfg, learning)
    workflow = ActiveWorkflow(run)
    try:
        assert workflow.memory.status()["lessons"] > 0
        assert workflow.memory.status()["ukb_pending"] == 0
        action = next(action for action in workflow.store.actions(("pending", "deferred")) if action["kind"] == "search")
        first = workflow._memory_identity(action)["request_key"]
        workflow.config["density"] = 7
        assert workflow._memory_identity(action)["request_key"] != first
    finally:
        workflow.close()


def test_archived_attempt_survives_original_response_removal(tmp_path):
    cfg = settings(tmp_path)
    run = tmp_path / "run"
    completed(run, cfg)
    for path in (run / "host_actions/responses").glob("*.json"):
        path.unlink()
    imported = import_campaign(run, tmp_path / "shared")
    assert imported["attempts"] > 0 and imported["ukb_pending"] == 0
    two = start(tmp_path / "second", cfg)
    assert two["requests_used"] == 0 and two["content_reviews"] == 1


def test_importing_old_receipts_does_not_refresh_cache_age(tmp_path):
    run = tmp_path / "old"
    cfg = config(advance_seconds=90)
    completed(run, cfg)
    for path in (run / "host_actions/responses").glob("*.json"):
        os.utime(path, (1, 1))
    import_campaign(run, tmp_path / "shared")
    memory = SearchMemory(tmp_path / "shared")
    try:
        rows = list(memory.conn.execute("SELECT request_key,completed_at FROM cache"))
        assert rows and all(row["completed_at"] == 1 for row in rows)
        assert all(memory.lookup(row["request_key"], 86400) is None for row in rows)
    finally:
        memory.close()


def test_unknown_memory_schema_is_rejected_without_rewriting_version(tmp_path):
    database = tmp_path / "memory.sqlite3"
    conn = sqlite3.connect(database)
    conn.execute("CREATE TABLE memory_meta(version INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO memory_meta VALUES (2)")
    conn.commit()
    conn.close()
    with pytest.raises(ValueError, match="unsupported"):
        SearchMemory(tmp_path)
    conn = sqlite3.connect(database)
    try:
        assert conn.execute("SELECT version FROM memory_meta").fetchall() == [(2,)]
        assert conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("memory_meta",)]
    finally:
        conn.close()


@pytest.mark.parametrize("value", [True, None, {"root": ""}, {"max_age_seconds": -1}, {"lease_seconds": 0}, {"unknown": 1}])
def test_invalid_memory_settings_fail_before_start(tmp_path, value):
    with pytest.raises(ValueError):
        start(tmp_path / "run", config(memory=value))
    assert not (tmp_path / "run/workflow.sqlite3").exists()
