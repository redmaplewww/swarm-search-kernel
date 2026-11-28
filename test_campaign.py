"""Offline fixtures exercise protocol and truth boundaries, never search quality."""
import json
from copy import deepcopy
from pathlib import Path
from threading import Thread
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from search_domain.campaign import start, advance, pending_requests, check, read_json, write_json
from search_domain.host_provider import HostSearchMailbox
from visualizer_bridge import normalize_event


def config(budget=3):
    return {"mode": "discovery", "goal": "fixture research", "agents": 2, "rounds": 20, "request_budget": budget,
            "routes": [{"id": "host-fixture", "facet": "mechanisms", "queries": ["initial fixture query"]}]}


def submit(directory, rows, additions=None):
    request = pending_requests(directory)[0]
    HostSearchMailbox(Path(request["request_file"]).parent.parent).submit(request["request_id"],
        {"results": rows, "additional_queries": additions or [], "host_tool": "offline-fixture"})


def review(directory, uri="https://example.org/paper", decision="relevant", level="abstract"):
    excerpt = "The model investigates void growth and fracture in a metal."
    write_json(directory / "raw/read.json", {"text": f"Source: open({uri}); Abstract: {excerpt}"})
    value = {"decision": decision, "evidence_level": level, "rationale": "fixture content review",
             "facets": ["mechanisms"] if decision == "relevant" else [],
             "source_excerpt": excerpt, "read_ref": "raw/read.json", "work_id": "fixture:one"}
    write_json(directory / "reviews.json", {uri: value})
    return value


def discovered(tmp_path):
    start(tmp_path, config())
    submit(tmp_path, [{"url": "https://example.org/paper", "title": "Fixture paper", "snippet": "unverified"}])
    advance(tmp_path)


def test_wait_resume_expansion_evidence_and_idempotence(tmp_path):
    first = start(tmp_path, config())
    assert first["requests_used"] == 0 and first["stop_reason"] == "host_search_pending"
    advance(tmp_path)
    assert len(pending_requests(tmp_path)) == 1
    submit(tmp_path, [{"url": "https://example.org/paper", "title": "Fixture paper"}], ["grounded followup"])
    second = advance(tmp_path)
    assert second["requests_used"] == 1 and second["content_reviews"] == 0
    assert second["report"]["evidence_stats"]["verified_observations"] == 0
    submit(tmp_path, [{"url": "https://example.org/paper", "title": "Fixture paper"}])
    assert advance(tmp_path)["requests_used"] == 2
    review(tmp_path)
    final = advance(tmp_path)
    assert final["content_reviews"] == 1 and final["report"]["coverage"] == 1
    assert final["report"]["evidence_stats"]["verified_observations"] == 1
    assert advance(tmp_path)["report"]["evidence_stats"]["observations"] == 1
    assert check(tmp_path)["ok"]
    kinds = {f["kind"] for f in read_json(tmp_path / "trace.json")["frames"]}
    assert {"host_results_received", "queries_expanded", "candidates_ingested", "agent_moved", "content_reviewed"} <= kinds


@pytest.mark.parametrize("change", [
    {"source_excerpt": "Invented excerpt never seen in the raw document"},
    {"evidence_level": "search_snippet"},
    {"facets": ["unconfigured"]},
    {"read_ref": "../outside.json"},
    {"evidence_level": "access_blocked"},
])
def test_invalid_reviews_do_not_appear_verified(tmp_path, change):
    discovered(tmp_path)
    value = review(tmp_path)
    value.update(change)
    write_json(tmp_path / "reviews.json", {"https://example.org/paper": value})
    with pytest.raises(ValueError): advance(tmp_path)
    assert read_json(tmp_path / "summary.json")["content_reviews"] == 0
    assert not check(tmp_path)["ok"]


def test_wrong_source_and_search_response_cannot_ground_review(tmp_path):
    discovered(tmp_path)
    review(tmp_path)
    write_json(tmp_path / "raw/read.json", {"text": "Source: search(); The model investigates void growth and fracture in a metal."})
    with pytest.raises(ValueError, match="saved open"): advance(tmp_path)


def test_applied_review_cannot_silently_change(tmp_path):
    discovered(tmp_path); value = review(tmp_path); advance(tmp_path)
    value["decision"] = "irrelevant"
    write_json(tmp_path / "reviews.json", {"https://example.org/paper": value})
    with pytest.raises(ValueError, match="immutable"): advance(tmp_path)
    assert not check(tmp_path)["ok"]


def test_audit_rechecks_raw_grounding(tmp_path):
    discovered(tmp_path); review(tmp_path); advance(tmp_path)
    write_json(tmp_path / "raw/read.json", {"text": "Source: open(https://example.org/paper); removed abstract"})
    assert any("grounding invalid" in error for error in check(tmp_path)["errors"])


def test_title_alias_dedup_keeps_distinct_url_review(tmp_path):
    start(tmp_path, config())
    submit(tmp_path, [{"url": url, "title": "Same fixture title"} for url in ("https://example.org/one", "https://example.org/two")])
    result=advance(tmp_path)
    assert result["source_urls"] == 2
    assert len(read_json(tmp_path/"ledger.json")["options"]) == 1
    review(tmp_path, "https://example.org/two")
    result=advance(tmp_path)
    assert result["content_reviews"] == 1 and check(tmp_path)["ok"]
    frame=read_json(tmp_path/"trace.json")["frames"][-1]
    assert frame["nodes"][0]["source"] == "https://example.org/two"


def test_budget_and_safe_config(tmp_path):
    bad=config();bad["routes"][0]["id"]="../escape"
    with pytest.raises(ValueError): start(tmp_path, bad)
    assert not (tmp_path/"campaign.json").exists()
    start(tmp_path,config(1))
    submit(tmp_path,[],["followup over budget"])
    result=advance(tmp_path)
    assert result["requests_used"] == 1 and not pending_requests(tmp_path)
    assert check(tmp_path)["ok"]


def test_audit_detects_status_and_provider_tampering(tmp_path):
    discovered(tmp_path)
    trace=read_json(tmp_path/"trace.json");trace["frames"][-1]["nodes"][0]["status"]="verified"
    write_json(tmp_path/"trace.json",trace)
    ledger=read_json(tmp_path/"ledger.json")
    next(iter(ledger["evidence"]["hits"].values()))["provider_id"]="bing-html"
    write_json(tmp_path/"ledger.json",ledger)
    errors=check(tmp_path)["errors"]
    assert "unexpected Bing route" in errors
    assert "final replay statuses differ from the ledger" in errors


def test_event_bridge_never_verifies_movement():
    for kind in ("agent_moved", "observation_shared"):
        assert normalize_event({"kind":kind})["status"] != "verified"


def test_bridge_without_ledger_does_not_infer_verified_from_region_confidence():
    from types import SimpleNamespace
    from visualizer_bridge import VisualizerEventBridge
    captured=[]
    bridge=VisualizerEventBridge();bridge.emit=captured.append
    region=SimpleNamespace(region_id="root",confidence=1.0)
    bridge.emit_snapshot({"kind":"checkpoint"},coordinator=SimpleNamespace(regions={"root":region},agents={},pheromone={}))
    assert captured[0]["nodes"][0]["status"] == "unverified"
    normalized=normalize_event({"kind":"checkpoint","round":0,"step":0,"reason":"original reason"},seq=10)
    assert normalized["round"] == normalized["step"] == 0
    assert normalized["reason"] == "original reason"


def test_server_real_start_wait_report_and_path_boundary(tmp_path, monkeypatch):
    import visualizer_server as server
    monkeypatch.setattr(server,"ARTIFACTS",tmp_path)
    http=ThreadingHTTPServer(("127.0.0.1",0),server.Handler)
    thread=Thread(target=http.serve_forever,daemon=True);thread.start()
    base=f"http://127.0.0.1:{http.server_port}"
    try:
        request=Request(base+"/api/run",data=json.dumps({"goal":"server fixture"}).encode(),headers={"Content-Type":"application/json"})
        result=json.load(urlopen(request));run_id=result["summary"]["run_id"]
        assert result["summary"]["stop_reason"] == "host_actions_pending"
        assert result["summary"]["requests_used"] == 0
        assert json.load(urlopen(base+"/api/campaign?id="+run_id))["trace"]["source_mode"] == "real"
        assert "真实搜索" in urlopen(base+"/api/report?id="+run_id).read().decode()
        with pytest.raises(HTTPError): urlopen(base+"/api/campaign?id=..%2F..")
    finally:
        http.shutdown();http.server_close();thread.join()
