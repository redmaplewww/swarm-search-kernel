"""Independent Gemini real-LLM module verification suite (MOD-LIVE-A..D).

Complements ``test_v41_live_llm_modules.py`` (TC-06..TC-09) so EVERY core module
in ``search_domain/`` is verified against live ``deepseek-v4.1-flash`` HTTPS
completions with zero mock judges:
  - MOD-LIVE-A: ``search_decisions.py`` + ``bridged_domain`` territory autonomy
    (live PLAN + search JUDGE + read JUDGE where external domain is honestly
    out-of-scope for the original goal yet accepted on territory_scope >= 0.40).
  - MOD-LIVE-B: ``memory.py`` SearchMemory live-LLM cache replay under
    ``response_contract == 'ssk-v4.1'`` and non-caching of ``access_state == 'blocked'``.
  - MOD-LIVE-C: ``traversal_boundary.py`` + ``maybe_run_boundary_audit`` real-LLM
    independent ``alternate_query`` probe generation without citation requirement.
  - MOD-LIVE-D: End-to-end multi-batch open-space non-paper campaign
    (``swarm.py``, ``actions.py``, ``traversal.py``, ``workflow.py``, ``campaign.py``,
    ``telemetry.py``, ``isolated_host.py``) with live HTTP retrieval + live LLM.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from search_domain.campaign import export as export_campaign, start
from search_domain.epistemic import is_structural_witness
from search_domain.interfaces import HostSearchPending
from search_domain.isolated_host import (
    finish, finalize, model_usage, prepare, settle_submitted,
)
from search_domain.memory import SearchMemory, import_campaign
from search_domain.models import Option
from search_domain.traversal import harvest_state
from search_domain.workflow import ActiveWorkflow, check
from scripts.run_zcode_pinn_campaign import (
    ZCodeDsvJudgment, maybe_run_boundary_audit, run_campaign,
)


def _enqueue_waiting(workflow: ActiveWorkflow, kind: str, payload: dict, identity: list[str]) -> str:
    action_id = workflow.store.enqueue(kind, payload, identity=identity)
    action = next(a for a in workflow.store.actions() if a["action_id"] == action_id)
    try:
        workflow.mailbox.prepare(workflow.request(action))
    except HostSearchPending:
        pass
    workflow.store.update(action_id, "waiting_external")
    return action_id


def _ensure_option(workflow: ActiveWorkflow, uri: str, title: str) -> Option:
    for option in workflow.ledger.options.values():
        if uri in option.evidence_refs:
            return option
    option = Option("web-" + hashlib.sha1(uri.encode()).hexdigest()[:20], "root", title,
                    evidence_refs=[uri])
    workflow.ledger.add_option(option)
    return option


# ----------------------------------------------------------------- MOD-LIVE-A
def test_mod_live_a_bridged_territory_autonomy_search_and_read(tmp_path: Path):
    """Live LLM search + read inside bridged_domain: honest in_scope=False vs territory_scope."""
    cfg = {
        "mode": "active", "strategy": "traversal", "source_mode": "fixture",
        "goal": "Linux kernel epoll readiness notification and edge-triggered I/O multiplexing",
        "agents": 4, "request_budget": 60, "read_budget": 60, "expansion_budget": 60,
        "tool_budget": 400, "max_pending": 8, "step_size": 1, "density": 2,
        "precision": 0.55, "ai_search_decisions": True, "continuous_traversal": True,
        "bridge_cadence_actions": 10 ** 6,
        "routes": [{"id": "host-fixture", "facet": "io-multiplexing", "queries": ["linux epoll readiness queue"]}],
    }
    start(tmp_path, cfg)
    workflow = ActiveWorkflow(tmp_path)
    judge = ZCodeDsvJudgment(tmp_path / "isolated_host")
    try:
        graph = workflow.traversal
        terr_root = graph.add(
            "topic", "erlang actor mailbox selective receive backpressure",
            "Erlang Actor Mailbox Backpressure", "origin", "speculative_leap", 0.82,
            zone="bridged_domain",
        )
        graph.nodes[terr_root]["horizon_root"] = terr_root
        graph.nodes[terr_root]["territory_id"] = terr_root
        graph.ensure_territory(
            terr_root,
            label="Erlang/OTP actor mailbox selective receive and bounded backpressure",
            link_type="shared_operator",
            source_node_id="origin",
        )
        agent = (graph.data["territories"][terr_root].get("agents")
                 or list(graph.data["workers"]))[0]

        search_id = _enqueue_waiting(workflow, "search", {
            "query": "erlang actor mailbox bounded queue backpressure",
            "provider_id": "host-fixture", "region_id": "root",
            "node_id": terr_root, "agent_id": agent,
            "bridged_territory": True, "territory_id": terr_root,
            "search_decision_version": 1, "grammar_version": 1, "parent": None,
        }, ["mod-live-a-search"])
        graph.bind(search_id, terr_root)
        workflow.commit()
    finally:
        workflow.close()

    try:
        prepared = prepare(tmp_path, judge, 1, [search_id])
        assert len(prepared["actions"]) == 1
        act = prepared["actions"][0]
        planned_q = act["tool_input"]["system2_search_query"][0]["q"]
        assert "epoll" not in planned_q.lower(), f"Territory query drifted back to epoll: {planned_q}"

        actor_url = "https://fixture.invalid/erlang-mailbox-backpressure"
        noise_url = "https://fixture.invalid/culinary-sourdough"
        lines = [
            f"Erlang OTP Actor Mailbox Backpressure ({actor_url})",
            "【turn1search1】Each Erlang process owns a bounded actor mailbox queue; when "
            "the mailbox watermark is exceeded, sender processes suspend under credit-based "
            "backpressure until selective receive drains matching messages.",
            "----------------",
            f"Artisan Sourdough Fermentation ({noise_url})",
            "【turn1search2】Wild yeast starter hydration ratios and bulk fermentation temperature.",
            "----------------",
            f"query: {planned_q}",
        ]
        Path(act["raw"]).parent.mkdir(parents=True, exist_ok=True)
        Path(act["raw"]).write_text(json.dumps({
            "protocol": "isolated-native-web-v1",
            "tool_input": act["tool_input"],
            "tool_response": {"isError": False, "content": [{"type": "text", "text": "\n".join(lines)}]},
        }, ensure_ascii=False), encoding="utf-8")

        applied_s = finish(tmp_path, judge, [search_id])
        assert applied_s["completed"] == [search_id], applied_s
        settle_submitted(tmp_path)

        # Now run a live LLM read inside bridged_domain on the selected actor source.
        workflow = ActiveWorkflow(tmp_path)
        try:
            graph = workflow.traversal
            actor_nodes = [n for n in graph.nodes.values() if n.get("url") == actor_url]
            assert actor_nodes, "Bridged territory search did not admit actor mailbox work"
            actor_node_id = actor_nodes[0]["id"]
            assert graph.nodes[actor_node_id]["zone"] == "bridged_domain"
            _ensure_option(workflow, actor_url, "Erlang OTP Actor Mailbox Backpressure")

            # Find or enqueue waiting read
            waiting_reads = [
                a["action_id"] for a in workflow.store.actions(("waiting_external",))
                if a["kind"] == "read" and a["payload"].get("url") == actor_url
            ]
            if waiting_reads:
                read_id = waiting_reads[0]
            else:
                read_id = _enqueue_waiting(workflow, "read", {
                    "url": actor_url, "node_id": actor_node_id, "agent_id": agent,
                    "bridged_territory": True, "territory_id": terr_root,
                }, ["mod-live-a-read"])
                graph.bind(read_id, actor_node_id)
                workflow.commit()
        finally:
            workflow.close()

        prep_r = prepare(tmp_path, judge, 1, [read_id])
        ract = prep_r["actions"][0]
        body = (
            f"{actor_url} ({actor_url})\n"
            f'【turn1open1】Source: open({{"ref_id":"{actor_url}"}})\n'
            "L1: Erlang OTP process mailboxes decouple producers from consumers via asynchronous message queues.\n"
            "L2: Bounded mailbox credit enforces backpressure: each sender decrements a per-receiver credit counter "
            "and yields its reductions when the receiver queue crosses high_msgq_watermark.\n"
            "L3: Once the receiver drains queued messages below low_msgq_watermark, credits are replenished "
            "in batches, preventing unbounded heap growth without kernel epoll syscalls."
        )
        Path(ract["raw"]).parent.mkdir(parents=True, exist_ok=True)
        Path(ract["raw"]).write_text(json.dumps({
            "protocol": "isolated-native-web-v1",
            "tool_input": ract["tool_input"],
            "tool_response": {"isError": False, "content": [{"type": "text", "text": body}]},
        }, ensure_ascii=False), encoding="utf-8")

        applied_r = finish(tmp_path, judge, [read_id])
        assert applied_r["completed"] == [read_id], applied_r
        settle_submitted(tmp_path)

        workflow = ActiveWorkflow(tmp_path)
        try:
            rev = workflow.state["reviews"][actor_url]
            assert rev["decision"] == "relevant", rev
            assert is_structural_witness(rev)
            z = workflow.traversal.review_zone(actor_url, rev)
            assert z == "bridged_domain"
            assert harvest_state(rev, z, "autonomous") == "harvested_territory"
        finally:
            workflow.close()

        usage = model_usage(judge.audit)
        assert usage["requests"] >= 2 and usage["input_tokens"] > 0 and usage["output_tokens"] > 0
        print(f"[MOD-LIVE-A] usage={usage}")
    finally:
        judge.close()


# ----------------------------------------------------------------- MOD-LIVE-B
def test_mod_live_b_search_memory_live_replay_and_blocked_non_caching(tmp_path: Path):
    """Live LLM read + SearchMemory ssk-v4.1 cache replay vs non-caching of blocked reads."""
    mem_root = tmp_path / "shared_memory"
    run1 = tmp_path / "run1"
    run2 = tmp_path / "run2"
    base_cfg = {
        "mode": "active", "strategy": "traversal", "source_mode": "fixture",
        "goal": "Raft consensus log replication and leader lease safety",
        "agents": 2, "request_budget": 40, "read_budget": 40, "expansion_budget": 40,
        "tool_budget": 200, "max_pending": 6, "step_size": 1, "density": 2,
        "precision": 0.5, "ai_search_decisions": False,
        "memory": {"root": str(mem_root)},
        "routes": [{"id": "host-fixture", "facet": "consensus", "queries": ["raft log replication"]}],
    }
    good_url = "https://fixture.invalid/raft-leader-lease"
    blocked_url = "https://fixture.invalid/raft-paywalled-403"

    start(run1, base_cfg)
    wf1 = ActiveWorkflow(run1)
    judge1 = ZCodeDsvJudgment(run1 / "isolated_host")
    try:
        for s_act in wf1.store.actions(("pending",)):
            if s_act["kind"] == "search":
                wf1.store.update(s_act["action_id"], "superseded")
        g1 = wf1.traversal
        g1.source(good_url, "Raft Leader Lease", "origin", relevance=0.9)
        g1.source(blocked_url, "Raft Paywalled", "origin", relevance=0.9)
        _ensure_option(wf1, good_url, "Raft Leader Lease")
        _ensure_option(wf1, blocked_url, "Raft Paywalled")
        wf1.commit()
    finally:
        wf1.close()

    try:
        for _ in range(3):
            wf1 = ActiveWorkflow(run1)
            try:
                wf1.advance(export=False)
                waiting_ids = [
                    a["action_id"] for a in wf1.store.actions(("waiting_external",))
                    if a["kind"] == "read"
                    and not (run1 / "host_actions" / "responses" / f"{a['action_id']}.json").exists()
                ]
            finally:
                wf1.close()
            if not waiting_ids:
                break
            prep1 = prepare(run1, judge1, len(waiting_ids), waiting_ids)
            for act in prep1["actions"]:
                u = act["tool_input"]["open"][0]["ref_id"]
                if u == good_url:
                    txt = (
                        f"{u} ({u})\n"
                        f'【turn1open1】Source: open({{"ref_id":"{u}"}})\n'
                        "L1: A Raft leader maintains read linearizability without extra disk writes by "
                        "bounding clock drift under a quorum-acknowledged heartbeat lease.\n"
                        "L2: Followers promise not to grant votes until their lease timer expires, "
                        "preserving the Log Matching Property across term transitions."
                    )
                else:
                    txt = f"Failed to fetch {u} due to HTTP 403 publisher access restriction."
                Path(act["raw"]).parent.mkdir(parents=True, exist_ok=True)
                Path(act["raw"]).write_text(json.dumps({
                    "protocol": "isolated-native-web-v1",
                    "tool_input": act["tool_input"],
                    "tool_response": {"isError": False, "content": [{"type": "text", "text": txt}]},
                }, ensure_ascii=False), encoding="utf-8")
            applied1 = finish(run1, judge1, waiting_ids)
            assert set(applied1["completed"]) == set(waiting_ids), applied1
            settle_submitted(run1)
        import_campaign(run1, mem_root)

        mem = SearchMemory(mem_root)
        try:
            cache_rows = mem.conn.execute(
                "SELECT c.request_key, a.data FROM cache c JOIN attempts a ON c.attempt_id = a.id"
            ).fetchall()
            cached_targets = {json.loads(row["data"])["payload"].get("url") for row in cache_rows}
            assert good_url in cached_targets
            assert blocked_url not in cached_targets
            for row in cache_rows:
                meta = json.loads(row["data"])
                assert meta["search_context"]["response_contract"] == "ssk-v4.1"
        finally:
            mem.close()

        usage1 = model_usage(judge1.audit)
        assert usage1["requests"] >= 2 and usage1["input_tokens"] > 0
        print(f"[MOD-LIVE-B] run1 usage={usage1}, cached_targets={cached_targets}")
    finally:
        judge1.close()

    # Verify Run 2 replays good_url from SearchMemory without a new LLM call!
    start(run2, base_cfg)
    wf2 = ActiveWorkflow(run2)
    try:
        for s_act in wf2.store.actions(("pending",)):
            if s_act["kind"] == "search":
                wf2.store.update(s_act["action_id"], "superseded")
        wf2.traversal.source(good_url, "Raft Leader Lease", "origin", relevance=0.9)
        _ensure_option(wf2, good_url, "Raft Leader Lease")
        wf2.commit()
        wf2.advance(export=False)
        assert good_url in wf2.state["reviews"]
        assert wf2.state["reviews"][good_url]["decision"] == "relevant"
        assert wf2.state.get("memory_replays"), "Expected SearchMemory cache replay on run2"
    finally:
        wf2.close()


# ----------------------------------------------------------------- MOD-LIVE-C
def test_mod_live_c_boundary_audit_live_llm_alternate_query_probes(tmp_path: Path):
    """Live LLM boundary probe generation via maybe_run_boundary_audit (genre-neutral, no PINN)."""
    cfg = {
        "mode": "active", "strategy": "traversal", "source_mode": "fixture",
        "goal": "PostgreSQL MVCC vacuum freeze and transaction ID wraparound prevention",
        "agents": 3, "request_budget": 60, "read_budget": 60, "expansion_budget": 60,
        "tool_budget": 300, "max_pending": 8, "step_size": 1, "density": 2,
        "precision": 0.5, "ai_search_decisions": True, "continuous_traversal": True,
        "routes": [{"id": "host-fixture", "facet": "storage", "queries": ["postgres mvcc vacuum freeze"]}],
    }
    start(tmp_path, cfg)
    wf = ActiveWorkflow(tmp_path)
    judge = ZCodeDsvJudgment(tmp_path / "isolated_host")
    try:
        g = wf.traversal
        branch_a = g.add("topic", "mvcc visibility map", "MVCC Visibility Map", "origin", "nearby_topic", 0.9)
        src_url = "https://fixture.invalid/pg-vacuum-freeze"
        src_node = g.add("source", src_url, "PostgreSQL Vacuum Freeze", branch_a, "search_result", 0.9)
        read_path = tmp_path / "raw" / "pg_freeze.json"
        read_path.parent.mkdir(parents=True, exist_ok=True)
        excerpt = ("PostgreSQL VACUUM FREEZE replaces committed xmin transaction IDs older than "
                   "vacuum_freeze_min_age with FrozenTransactionId to prevent XID wraparound.")
        read_path.write_text(json.dumps({
            "protocol": "isolated-native-web-v1",
            "text": f'Source: open({{"ref_id":"{src_url}"}})\n{excerpt}',
        }), encoding="utf-8")
        wf.state["reviews"][src_url] = {
            "decision": "relevant", "mechanism_exposed": True, "access_state": "complete",
            "facets": ["storage"], "rationale": "explains XID freeze mechanics",
            "source_excerpt": excerpt, "read_ref": "raw/pg_freeze.json",
            "work_id": "work-pg-freeze", "relevance": 0.92, "node_id": src_node,
        }
        # Mark initial seed search completed and set boundary audit_start
        seed_searches = [a for a in wf.store.actions() if a["kind"] == "search"]
        assert seed_searches
        seed_id = seed_searches[0]["action_id"]
        wf.store.update(seed_id, "completed")
        wf.state["boundary"] = {
            "current": {"searches": 0, "work_ids": [], "branches": [], "new_evidence": 0,
                        "min_outer_depth": 1, "outer_work_ids": []},
            "windows": [
                {"searches": 40, "work_ids": [], "branches": [branch_a], "new_evidence": 0, "low_yield": True}
                for _ in range(3)
            ],
            "low_streak": 3,
            "searches": {seed_id: {"order": 1, "query": "postgres mvcc vacuum freeze",
                                   "branch": branch_a, "lane": "outer", "new_work_ids": []}},
            "query_keys": {"postgres mvcc vacuum freeze": seed_id},
            "inner_evidence": 0, "audit_start": 1, "audit": None,
        }
        wf.commit()
    finally:
        wf.close()

    try:
        queued_ok = maybe_run_boundary_audit(tmp_path, judge)
        assert queued_ok is True
        wf = ActiveWorkflow(tmp_path)
        try:
            probes = [
                a for a in wf.store.actions(("pending", "waiting_external"))
                if a["kind"] == "search" and a["payload"].get("boundary_probe")
            ]
            assert probes, "Expected live LLM boundary probes to be queued"
            for p in probes:
                assert "pinn" not in p["payload"]["query"].lower()
                assert p["payload"]["boundary_probe"]["method"] in {
                    "alternate_query", "backward_citation", "forward_citation"
                }
        finally:
            wf.close()
        usage = model_usage(judge.audit)
        assert usage["requests"] >= 1 and usage["input_tokens"] > 0 and usage["output_tokens"] > 0
        print(f"[MOD-LIVE-C] probes={len(probes)}, usage={usage}")
    finally:
        judge.close()


# ----------------------------------------------------------------- MOD-LIVE-D
def test_mod_live_d_end_to_end_open_space_live_retrieval_and_llm_campaign(tmp_path: Path):
    """End-to-end 2-batch live HTTP retrieval + live LLM non-PINN software systems campaign."""
    cfg_path = tmp_path / "open_space_chase_lev.json"
    run_dir = tmp_path / "campaign_chase_lev"
    cfg = {
        "mode": "active", "strategy": "traversal", "source_mode": "real",
        "goal": "Lock-free Chase-Lev work-stealing deque memory ordering and dynamic circular array resizing",
        "agents": 4, "request_budget": 40, "read_budget": 40, "expansion_budget": 40,
        "tool_budget": 120, "max_pending": 6, "step_size": 1, "density": 2,
        "precision": 0.5, "ai_search_decisions": True, "continuous_traversal": True,
        "bridge_cadence_actions": 6, "max_territories": 2,
        "routes": [
            {"id": "host-live", "facet": "algorithms",
             "queries": ["Chase-Lev work-stealing deque memory ordering github"]},
        ],
    }
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    report = run_campaign(run_dir, cfg_path, batch_limit=3, max_batches=2, export_every=2, full_export=False)
    assert report["batches_completed"] == 2
    assert report["model_usage"]["requests"] >= 2
    assert report["model_usage"]["input_tokens"] > 0
    assert report["model_usage"]["output_tokens"] > 0

    fin = finalize(run_dir, "e2e_smoke_complete", "2-batch live open-space verification")
    assert fin["stop_reason"] == "e2e_smoke_complete"
    summary = export_campaign(run_dir)
    assert summary["stop_reason"] == "e2e_smoke_complete"
    assert summary["workflow"]["finalized"]["stop_reason"] == "e2e_smoke_complete"
    audit = check(run_dir)
    assert audit["ok"] is True, audit["errors"]
    print(f"[MOD-LIVE-D] e2e report usage={report['model_usage']}, metrics={report['final_metrics']}")
