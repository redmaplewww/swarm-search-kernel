"""SSK-v4.1 Step-558 seam hardening suite: TC-01..TC-03.

Every case runs in pytest ``tmp_path`` only; ``artifacts/`` is never touched.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for entry in (ROOT, ROOT / "scripts"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from run_zcode_pinn_campaign import (  # noqa: E402
    JUDGE,
    clone_active_campaign,
    compute_campaign_metrics,
    sanitize_judgment_packet,
)
from search_domain.campaign import normalize_text, review_option, start  # noqa: E402
from search_domain.epistemic import structural_tokens  # noqa: E402
from search_domain.isolated_host import normalize, receipt_windows  # noqa: E402
from search_domain.models import Option  # noqa: E402
from search_domain.workflow import ActiveWorkflow, check  # noqa: E402


# --------------------------------------------------------------------------- helpers
def config(**overrides):
    base = {
        "mode": "active", "strategy": "traversal", "source_mode": "fixture",
        "goal": "origin topic", "agents": 6, "request_budget": 500, "read_budget": 500,
        "expansion_budget": 500, "tool_budget": 5000, "max_pending": 16,
        "step_size": 1, "density": 2, "precision": .4, "ai_search_decisions": False,
        "continuous_traversal": True, "bridge_cadence_actions": 10 ** 6,
        "territory_action_budget": 60, "territory_agents_per_domain": 2,
        "routes": [{"id": "host-fixture", "facet": "topic", "queries": ["origin topic"]}],
    }
    base.update(overrides)
    return base


def action_by_id(workflow, action_id):
    return next(action for action in workflow.store.actions() if action["action_id"] == action_id)


def write_json(path: Path, value) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def ensure_option(workflow, uri, title):
    for option in workflow.ledger.options.values():
        if uri in option.evidence_refs:
            return option
    option = Option("web-" + hashlib.sha1(uri.encode()).hexdigest()[:20], "root", title,
                    evidence_refs=[uri])
    workflow.ledger.add_option(option)
    return option


def grounded_review(workflow, uri, *, work_id, excerpt, zone="core", horizon_root=None,
                    relevance=.9, rationale="verbatim mechanism evidence", node_id=None):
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
    if node_id:
        review["node_id"] = node_id
    workflow.state["reviews"][uri] = review
    workflow.state["sources"].setdefault(uri, {"url": uri, "title": uri,
                                               "queries": [], "providers": []})
    ensure_option(workflow, uri, f"anchor {work_id} {uri}")
    return review


# --------------------------------------------------------------------------- TC-01
def test_tc01_timestamp_preserving_clone_and_secondary_url_resolution(tmp_path):
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    start(src, config())

    # A real waiting_external mailbox request plus a raw receipt, then backdate
    # the request so the clone has to preserve FIFO ordering.
    workflow = ActiveWorkflow(src)
    try:
        requests = sorted((src / "host_actions" / "requests").glob("*.json"))
        assert requests, "start() must dispatch at least one host request"
        stamps = {}
        for index, request in enumerate(requests):
            stamp = 1_700_000_000 + index * 7.5
            os.utime(request, (stamp, stamp))
            stamps[request.name] = request.stat().st_mtime_ns
        receipt = src / "raw" / "tc01-receipt.json"
        receipt.parent.mkdir(parents=True, exist_ok=True)
        receipt.write_text(json.dumps({
            "protocol": "isolated-native-web-v1",
            "tool_input": {"open": [{"ref_id": "https://fixture.invalid/tc01"}]},
            "tool_response": {"content": [{"type": "text",
                                           "text": "Source: open({\"ref_id\":\"https://fixture.invalid/tc01\"})\nL1: material"}]},
        }), encoding="utf-8")

        # Two route records share one title/option signature: the second URL is
        # deduplicated by the ledger and must still resolve after cloning.
        shared = {"title": "Shared Signature Paper", "option_id": "web-dedup-1",
                  "provider_id": "host-fixture", "snippet": "same work, alias URL"}
        uri_a, uri_b = "https://doi.org/10.5555/shared-alpha", "https://doi.org/10.5555/shared-beta"
        write_json(src / "host-fixture" / "provider_host_search" / "batches" / "batch-1.json", {
            "request": {"query": "origin topic", "provider_id": "host-fixture"},
            "response": {"results": [], "usage": {"tool_calls": 1}},
            "records": [{**shared, "url": uri_a}, {**shared, "url": uri_b}],
        })
        workflow.ledger.add_option(Option(
            "web-dedup-1", "root", "Shared Signature Paper",
            actions=["read", "extract", "verify"]))
        workflow.commit()
    finally:
        workflow.close()

    stub_trace = src / "trace.json"
    stub_trace.write_text('{"stub": true}', encoding="utf-8")
    src_db = src / "workflow.sqlite3"
    src_db_stat = (src_db.stat().st_size, src_db.stat().st_mtime_ns)
    src_trace_stat = (stub_trace.stat().st_size, stub_trace.stat().st_mtime_ns)

    clone_active_campaign(src, dst)

    cloned_db = dst / "workflow.sqlite3"
    assert cloned_db.is_file()
    conn = sqlite3.connect(f"file:{cloned_db.as_posix()}?mode=ro", uri=True)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()
    assert not (dst / "trace.json").exists()
    assert (dst / "host-fixture" / "provider_host_search" / "batches" / "batch-1.json").is_file()
    assert (dst / "raw" / "tc01-receipt.json").is_file()
    assert (dst / "host_actions" / "requests").is_dir()

    for name, stamp_ns in stamps.items():
        cloned = dst / "host_actions" / "requests" / name
        assert abs(cloned.stat().st_mtime - stamp_ns / 1e9) <= 1e-3

    cloned_workflow = ActiveWorkflow(dst)
    try:
        option = review_option(dst, cloned_workflow.session, uri_b)
        assert isinstance(option, Option)
        assert option.option_id == "web-dedup-1"
    finally:
        cloned_workflow.close()

    assert (src_db.stat().st_size, src_db.stat().st_mtime_ns) == src_db_stat
    assert (stub_trace.stat().st_size, stub_trace.stat().st_mtime_ns) == src_trace_stat
    assert stub_trace.is_file()
    # The SQLite backup must not leave WAL scratch files inside the source.
    assert not (src / "workflow.sqlite3-wal").exists()
    assert not (src / "workflow.sqlite3-shm").exists()

    # Guard rails: self/contained destinations and protected names are refused.
    with pytest.raises(ValueError):
        clone_active_campaign(src, src)
    with pytest.raises(ValueError):
        clone_active_campaign(src, src / "nested")
    with pytest.raises(ValueError):
        clone_active_campaign(src, tmp_path / "pinn_v2_leap_validation")
    with pytest.raises(ValueError):
        clone_active_campaign(src, tmp_path / "some_backup_dir")


# --------------------------------------------------------------------------- TC-02
def test_tc02_legacy_lateral_migration_core_guard_and_unfrozen_leaps(tmp_path):
    start(tmp_path, config(agents=8, continuous_traversal=True,
                           bridge_cadence_actions=1, max_pending=16))
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal

        # Runnable core topic with a reviewed witness.
        core_topic = graph.add("topic", "core runnable topic", "Core Runnable Topic",
                               "origin", "nearby_topic", .85)
        core_uri = "https://fixture.invalid/core-runnable"
        core_source = graph.add("source", core_uri, "Core Runnable Source", core_topic,
                                "search_result", .9)
        grounded_review(workflow, core_uri, work_id="work-core-runnable",
                        excerpt="The core residual loss balances constraints against the data term.")

        # Budget-exhausted territory holding a higher-relevance topic.
        territory_root = graph.add(
            "topic", "exhausted territory", "Exhausted Territory", "origin",
            "nearby_topic", 1.0, zone="bridged_domain",
            bridge_hypothesis={"external_domain": "exhausted territory",
                               "structural_mechanism": "invariant preservation",
                               "isomorphism_claim": "exhausted territory"})
        graph.nodes[territory_root]["horizon_root"] = territory_root
        territory_uri = "https://fixture.invalid/territory-exhausted"
        territory_source = graph.add("source", territory_uri, "Territory Source",
                                     territory_root, "search_result", .95,
                                     zone="bridged_domain", work_id="work-territory")
        grounded_review(workflow, territory_uri, work_id="work-territory",
                        excerpt="Territory mechanism preserves a discrete invariant.",
                        zone="bridged_domain", relevance=.95)
        graph.ensure_territory(territory_root, label="exhausted territory",
                               source_node_id=territory_source)
        graph.data["territories"][territory_root].update(
            status="budget_exhausted", actions_used=60, action_budget=60)
        graph.nodes[territory_root]["visits"] = 1
        graph.nodes[core_topic]["visits"] = 1
        workflow.state["actions_used"] = 5
        graph.data["last_leap_actions"] = 0

        # Legacy v3 lateral audit: deferred, no ``lateral_audit`` marker.
        lateral = workflow.store.enqueue("verify_bridge", {
            "node_id": territory_source, "bridge_scope": "lateral",
            "left_node_id": territory_source, "right_node_id": core_source,
            "left_side": territory_root, "right_side": core_topic,
            "pair_kind": "core_branch",
            "core_candidates": [{"url": territory_uri,
                                 "read_ref": workflow.state["reviews"][territory_uri]["read_ref"],
                                 "work_id": "work-territory",
                                 "excerpt": "Territory mechanism preserves a discrete invariant."}],
            "horizon_evidence": {"url": core_uri,
                                 "read_ref": workflow.state["reviews"][core_uri]["read_ref"],
                                 "work_id": "work-core-runnable",
                                 "excerpt": "The core residual loss balances constraints against the data term."},
            "bridge_hypothesis": {"left_side": territory_root, "right_side": core_topic},
        }, identity=["lateral", territory_root, core_topic])
        graph.bind(lateral, territory_source)
        workflow.store.update(lateral, "deferred")
        # A deferred leap inside the exhausted territory used to deadlock every
        # cadence check forever.
        deferred_leap = workflow.store.enqueue("expand", {
            "node_id": territory_root, "generation": 0,
            "expansion_mode": "deanchored_leap"}, identity=["territory-deferred-leap"])
        graph.bind(deferred_leap, territory_root)
        workflow.store.update(deferred_leap, "deferred")
        workflow.commit()

        migrated = graph.reconcile_resumed_state()
        assert lateral in migrated["lateral_actions"]
        action = action_by_id(workflow, lateral)
        assert action["status"] == "pending"
        assert action["payload"]["lateral_audit"] is True
        assert graph.action_territory(action) is None
        assert graph.branch_leap_in_flight(graph.nodes[territory_root]["branch"]) is False

        # All core walkers busy -> the verify executor is ``None``; the action
        # must not be stamped (regression: ``KeyError: None``).
        for index in range(1, 9):
            busy = workflow.store.enqueue("read", {
                "agent_id": f"agent-{index}", "node_id": core_topic,
                "url": f"https://busy.invalid/{index}"}, identity=["busy", index])
            workflow.store.update(busy, "waiting_external")
        workflow.commit()
        chosen, reason = graph.choose([action_by_id(workflow, lateral)])
        assert chosen is None
        assert "waiting for a walker" in reason or "quota" in reason
        refused = action_by_id(workflow, lateral)
        assert not refused["payload"].get("agent_id")

        # The exhausted territory's high-relevance node never wins, and the
        # cadence leap runs on the core topic instead.
        source = graph._high_value_core_node()
        assert source is not None and source["id"] == core_topic
        assert graph._bridge_cadence_leap() is True
        leaps = [item for item in workflow.store.actions(("pending",))
                 if item["payload"].get("expansion_mode") == "deanchored_leap"]
        assert len(leaps) == 1
        assert leaps[0]["payload"]["node_id"] == core_topic

        # record_branch_yield shares the in-flight/cooldown gate.
        branch = graph.nodes[core_topic]["branch"]
        stats = graph.branch_stats(branch)
        stats["stagnant_rounds"] = 2
        stats["leaps_triggered"] = 0
        before = len([item for item in workflow.store.actions()
                      if item["payload"].get("expansion_mode") == "deanchored_leap"])
        graph.record_branch_yield(leaps[0], total_results=4,
                                  duplicate_or_known=4, novel_selected=0)
        assert len([item for item in workflow.store.actions()
                    if item["payload"].get("expansion_mode") == "deanchored_leap"]) == before
        # Even with no leap in flight, the cadence cooldown alone holds.
        workflow.store.update(leaps[0]["action_id"], "superseded")
        stats["stagnant_rounds"] = 2
        graph.record_branch_yield(leaps[0], total_results=4,
                                  duplicate_or_known=4, novel_selected=0)
        assert len([item for item in workflow.store.actions()
                    if item["payload"].get("expansion_mode") == "deanchored_leap"]) == before
        workflow.commit()
    finally:
        workflow.close()


# --------------------------------------------------------------------------- TC-03
def _long_receipt():
    lines = [f"L{index}: verbatim evidence line {index} describing mechanisms and measurements"
             for index in range(1, 36)]
    raw = "\n".join(lines)
    # Force the legacy 900-char slice to end exactly after ``\nL9`` (inside the
    # line prefix), which used to leave an unnormalizable dangling fragment.
    index = raw.index("\nL9")
    lines[0] += "x" * (897 - index)
    raw = "\n".join(lines)
    assert raw.index("\nL9") == 897
    return raw


def test_tc03_line_safe_windows_k3_negative_verdict_and_light_check(tmp_path):
    raw = _long_receipt()
    windows = receipt_windows(raw, structural_tokens("mechanisms measurements"),
                              window_lines=35, stride=6, max_windows=1, max_chars=900)
    assert windows
    for window in windows:
        assert normalize_text(window["text"]) in normalize_text(raw)
        assert not window["text"].endswith("\nL9")

    candidates = [
        {"url": f"https://core.invalid/{index}",
         "read_ref": f"raw/core-{index}.json", "work_id": f"work-core-{index}",
         "excerpt": f"L2: candidate {index} mechanism text; L3: segment {index} claims invariance."}
        for index in range(1, 4)]
    horizon = {"url": "https://external.invalid/h", "read_ref": "raw/horizon.json",
               "work_id": "work-horizon",
               "excerpt": "L1: external mechanism preserves a shared invariant."}
    info = {"core_candidates": candidates, "horizon": horizon}
    base_decision = {
        "verified": False, "intrinsic_link_type": "none",
        "scores": {"structural_form": .1, "operator_correspondence": .1,
                   "invariant_conservation": .1, "transferability": .1},
        "rationale": "No supplied core candidate matched the external mechanism.",
        "failure_mode": "unsupported",
        "evidence_refs": [candidates[0]["url"], horizon["url"]],
        "read_refs": [candidates[0]["read_ref"], horizon["read_ref"]],
    }
    for selected in (0, None):
        decision = {**base_decision, "selected_core_index": selected}
        normalized = normalize("verify_bridge", decision, info, None,
                               request={"bridge_scope": "original"})
        assert normalized["selected_core_index"] == 1
        assert normalized["verified"] is False
        assert normalized["evidence_refs"] == [candidates[0]["url"], horizon["url"]]

    # A verified K=3 bridge must still name an explicit candidate.
    with pytest.raises(ValueError):
        normalize("verify_bridge",
                  {**base_decision, "verified": True, "failure_mode": "none",
                   "selected_core_index": None}, info, None,
                  request={"bridge_scope": "original"})

    task = {"id": "v1", "kind": "verify_bridge", "node": {"zone": "speculative_horizon"},
            "deanchored_horizon_probe": True, "core_candidates": candidates,
            "horizon_evidence": horizon, "bridge_scope": "original"}
    for selected in (0, None):
        fixed = sanitize_judgment_packet(JUDGE, {"tasks": [task]}, {"tasks": [{
            "id": "v1", "verified": False, "selected_core_index": selected,
            "intrinsic_link_type": "none",
            "scores": {"mechanism_correspondence": .1, "invariant_preservation": .1,
                       "transfer_feasibility": .1, "evidence_grounding": .1},
            "rationale": "none matched", "failure_mode": "unsupported"}]})
        assert fixed["tasks"][0]["selected_core_index"] == 1
        assert fixed["tasks"][0]["evidence_refs"] == [candidates[0]["url"], horizon["url"]]

    # End-to-end seal: a refuted span quoting candidate 3 grounds the pod.
    start(tmp_path, config(agents=8, continuous_traversal=True))
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        records = []
        for index in range(1, 4):
            topic = graph.add("topic", f"core branch {index}", f"Core Branch {index}",
                              "origin", "nearby_topic", .9)
            uri = f"https://core.invalid/{index}"
            graph.add("source", uri, f"Core {index}", topic, "search_result", .9)
            review = grounded_review(workflow, uri, work_id=f"work-core-{index}",
                                     excerpt=candidates[index - 1]["excerpt"])
            records.append({"url": uri, "work_id": f"work-core-{index}",
                            "read_ref": review["read_ref"],
                            "excerpt": candidates[index - 1]["excerpt"]})
        root = graph.add("topic", "external probe", "External Probe", "origin",
                         "speculative_leap", .5, zone="speculative_horizon",
                         bridge_hypothesis={"external_domain": "external field",
                                            "structural_mechanism": "transfer",
                                            "isomorphism_claim": "external probe"})
        graph.nodes[root]["horizon_root"] = root
        graph.add("source", horizon["url"], "External", root, "search_result", .8,
                  zone="speculative_horizon", work_id="work-horizon")
        horizon_review = grounded_review(
            workflow, horizon["url"], work_id="work-horizon", zone="speculative_horizon",
            horizon_root=root, excerpt=horizon["excerpt"], relevance=.8)
        horizon_record = {"url": horizon["url"], "work_id": "work-horizon",
                          "read_ref": horizon_review["read_ref"],
                          "excerpt": horizon["excerpt"]}
        bridge = workflow._register_bridge_structures(
            "bridged-seam", "external field", "bridge-seam", [record["url"] for record in records])
        effect_id = bridge.proposal_id
        workflow.state["effects"][effect_id] = {
            "status": "awaiting_result", "before_options": list(workflow.ledger.options)}
        payload = {"node_id": root, "option_id": "bridge-seam", "proposal_id": effect_id,
                   "horizon_root": root, "region_id": "bridged-seam",
                   "core_candidates": records, "core_evidence": records[0],
                   "horizon_evidence": horizon_record,
                   "bridge_hypothesis": dict(graph.nodes[root]["bridge_hypothesis"])}
        package = workflow.store.enqueue("verify_bridge", payload, priority=2.0,
                                         identity=[root, "verify_bridge"])
        graph.bind(package, root)
        workflow._verify_bridge(action_by_id(workflow, package), {
            "verified": False, "intrinsic_link_type": "none",
            "scores": {"mechanism_correspondence": .1, "invariant_preservation": .1,
                       "transfer_feasibility": .1, "evidence_grounding": .1},
            "rationale": "Candidate three states a different invariant; transfer is refuted.",
            "failure_mode": "refuted",
            "refutation_span": candidates[2]["excerpt"],
            "evidence_refs": [records[0]["url"], horizon_record["url"]],
            "read_refs": [records[0]["read_ref"], horizon_record["read_ref"]]})
        assert graph.nodes[root]["zone"] == "falsified_horizon"
        assert any(entry["horizon_root"] == root
                   for entry in workflow.state.get("negative_bridges") or [])
        workflow.commit()
    finally:
        workflow.close()

    trace = tmp_path / "trace.json"
    if trace.exists():
        trace.unlink()
    audit = check(tmp_path, include_trace=False)
    assert audit["ok"] is True, audit["errors"]
    for name in ("summary.json", "traversal.json", "reviews.json", "audit.json"):
        assert (tmp_path / name).is_file()
    assert not trace.exists()


def test_tc03b_metrics_resolve_legacy_zones_and_reference_modes(tmp_path):
    start(tmp_path, config(agents=6, continuous_traversal=True))
    workflow = ActiveWorkflow(tmp_path)
    try:
        graph = workflow.traversal
        core_topic = graph.add("topic", "core metric topic", "Core Metric Topic",
                               "origin", "nearby_topic", .9)
        core_uri = "https://fixture.invalid/metric-core"
        graph.add("source", core_uri, "Metric Core", core_topic, "search_result", .9)
        grounded_review(workflow, core_uri, work_id="work-metric-core",
                        excerpt="Core metric evidence is relevant.",
                        node_id=core_topic)
        # Legacy v3 review: no ``zone`` key, only the graph node is fenced.
        sealed_root = graph.add("topic", "sealed probe", "Sealed Probe", "origin",
                                "speculative_leap", .5, zone="falsified_horizon",
                                bridge_hypothesis={"external_domain": "sealed"})
        graph.nodes[sealed_root]["horizon_root"] = sealed_root
        sealed_uri = "https://fixture.invalid/metric-sealed"
        graph.add("source", sealed_uri, "Sealed Work", sealed_root, "search_result", .5,
                  zone="falsified_horizon", work_id="work-metric-sealed")
        sealed_review = grounded_review(
            workflow, sealed_uri, work_id="work-metric-sealed",
            excerpt="Sealed metric evidence stays quarantined.",
            zone="falsified_horizon", horizon_root=sealed_root, relevance=.9)
        sealed_review.pop("zone", None)
        sealed_review.pop("horizon_root", None)
        sealed_review["node_id"] = sealed_root
        reference_root = graph.add("topic", "reference territory", "Reference Territory",
                                   "origin", "nearby_topic", .8, zone="bridged_domain")
        graph.nodes[reference_root]["horizon_root"] = reference_root
        graph.ensure_territory(reference_root, mode="reference_only")
        workflow.commit()

        status = {row["territory_id"]: row for row in graph.territory_status()}
        assert status[reference_root]["mode"] == "reference_only"

        metrics = compute_campaign_metrics(tmp_path, 0.0)
        assert metrics["quarantined_reviews"] == 1
        assert metrics["relevant_reviews"] == 1
        assert metrics["zone_harvest_counts"]["falsified_horizon"]["reviews"] == 1
        assert metrics["zone_harvest_counts"]["falsified_horizon"]["relevant"] == 1
        assert metrics["zone_harvest_counts"]["core"]["relevant"] == 1
        assert metrics["reference_only_territories"] == 1
    finally:
        workflow.close()
