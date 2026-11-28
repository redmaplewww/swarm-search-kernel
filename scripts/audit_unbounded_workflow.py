"""Read-only product audit plus explicitly offline counterexample fixtures.

These fixtures diagnose current guarantees; they are not real web searches or
benchmarks of retrieval quality. Existing campaign files are never modified.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from search_domain import (CapabilityRegistry, ExpansionBatch, Observation, Option,
                           ProviderRegistry, SearchCursor, SearchRequest,
                           SearchSession, initialize_search)
from search_domain.campaign import registry_for


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def fixture_executor(option, goal):
    return Observation(False, [], 0, "offline audit fixture")


def candidate_starvation():
    registry = ProviderRegistry()

    def factory(plan):
        def provider(region, cursor, agent, shared):
            index = cursor.offset
            candidates = [Option(f"high-{index}", "root", f"high priority {index}",
                                 expected_gain=1, uncertainty=1, cost=.01)]
            if index == 0:
                candidates.append(Option("low", "root", "low priority candidate",
                                         expected_gain=.001, uncertainty=0, cost=.01))
            return ExpansionBatch(options=candidates,
                                  cursor=SearchCursor("fixture", offset=index + 1),
                                  exhausted=False, progress=True)
        return provider

    registry.register("fixture", factory)
    session = initialize_search(SearchRequest(
        "offline starvation audit", obligations=("evidence",), provider_ids=("fixture",),
        agent_count=2, max_steps=40, max_rounds=40, max_expansions=50, request_budget=50),
        registry=registry, executor=fixture_executor)
    report = session.run()
    assert report.steps == 40 and session.ledger.status["low"] != "frontier"
    return {"fixture": True, "steps": report.steps,
            "generated_candidates": len(session.ledger.options),
            "low_candidate_status": session.ledger.status["low"],
            "low_candidate_visits": session.coordinator.visit_density.get("low", 0),
            "finding": "Reserved FIFO service now visits the low-score candidate under a persistent higher-score stream."}


def host_query_cap():
    additions = [f"offline query {index}" for index in range(70)]
    registry = ProviderRegistry()
    registry.register_host_search(lambda request: {"results": [], "additional_queries": additions})
    session = initialize_search(SearchRequest(
        "initial offline query", provider_ids=("host-search",), expansion_only=True,
        max_expansions=1, max_rounds=1, request_budget=1),
        registry=registry, executor=fixture_executor)
    session.run()
    queries = session.coordinator.provider_cursors["root::host-search"].metadata["queries"]
    assert len(queries) == 71
    return {"fixture": True, "offered_queries_including_initial": 71,
            "retained_queries": len(queries), "dropped_additions": 71 - len(queries),
            "finding": "All offered queries are retained for subsequent budgeted work."}


def larger_budget(source, output):
    checkpoint = output / "fixtures" / "larger_budget"
    checkpoint.mkdir(parents=True, exist_ok=True)
    for name in ("plan.json", "ledger.json", "coordinator.json"):
        shutil.copy2(source / name, checkpoint / name)
    session = SearchSession.resume(
        checkpoint, registry=registry_for(read(source / "campaign.json")),
        executor=fixture_executor,
        overrides={"request_budget": 1200, "max_expansions": 1200, "max_rounds": 1000})
    previous = len(session.ledger.options)
    used = session.coordinator.budget.requests_used
    # Run only this isolated in-memory state, never the original campaign.
    report = session.engine.run()
    assert report.stop_reason == "expansion_routes_exhausted"
    assert used == session.coordinator.budget.requests_used
    return {"fixture": True, "input": "copy of saved genuine checkpoint",
            "request_budget": 1200, "requests_used_before": used,
            "requests_used_after": session.coordinator.budget.requests_used,
            "new_candidates": len(session.ledger.options) - previous,
            "remaining_budget": session.coordinator.budget.requests_remaining,
            "stop_reason": report.stop_reason,
            "finding": "Increasing budget alone does not reopen exhausted routes or create new search directions."}


def evaluator_effect(output):
    checkpoint = output / "fixtures" / "evaluator"
    calls = {"old_executor": 0, "new_evaluator": 0}
    caps = CapabilityRegistry()

    def new_factory(grammar, payload):
        def evaluator(*args):
            calls["new_evaluator"] += 1
            return Observation(True, ["evidence"], .95)
        return evaluator

    caps.register_evaluator_factory("fixture-evaluator-factory", new_factory)
    registry = ProviderRegistry()
    registry.register("fixture", lambda plan: lambda *args: ExpansionBatch(
        options=[Option("candidate", "root", "offline fixture candidate")], exhausted=True))

    def old_executor(option, goal):
        calls["old_executor"] += 1
        return fixture_executor(option, goal)

    session = initialize_search(SearchRequest(
        "offline evaluator audit", obligations=("evidence",),
        provider_ids=("fixture",), checkpoint_dir=str(checkpoint), agent_count=2,
        max_steps=2, max_rounds=2, max_expansions=2, request_budget=2),
        registry=registry, executor=old_executor, capabilities=caps)
    session.coordinator.submit_discovery("agent-1", {
        "proposal_id": "fixture-evaluator", "kind": "new_evaluator",
        "title": "offline evaluator activation", "region_id": "root",
        "payload": {"evaluator_factory": "fixture-evaluator-factory", "evaluator_id": "new-eval"},
        "confidence": .95, "evidence_refs": ["fixture-source"]})
    session.coordinator.review_proposal("fixture-evaluator", "agent-2", approve=True,
        evidence_strength=.95, evidence_refs=["fixture-independent-review"])
    registered = "new-eval" in session.coordinator.evaluators
    session.run()
    restored = SearchSession.resume(checkpoint, registry=registry,
                                   executor=old_executor, capabilities=caps)
    assert registered and calls["old_executor"] == 0 and calls["new_evaluator"] > 0
    assert "new-eval" in restored.coordinator.evaluators
    return {"fixture": True, "proposal_committed": True,
            "registered_before_resume": registered, **calls,
            "registered_after_resume": "new-eval" in restored.coordinator.evaluators,
            "finding": "The selected evaluator executes and is rebuilt on checkpoint resume."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "artifacts/md_fracture_host_campaign_2026-11-01")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/chain_completion_2026-11-09/diagnostic_gate")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    before = {str(p.relative_to(args.source)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in args.source.rglob("*") if p.is_file()}
    summary = read(args.source / "summary.json")
    coord = read(args.source / "coordinator.json")
    plan = read(args.source / "plan.json")
    ledger = read(args.source / "ledger.json")
    real = {"source": args.source.name, "expansion_only": plan["request"]["expansion_only"],
            "requests_used": summary["requests_used"], "remaining_requests": summary["budget"]["requests_remaining"],
            "regions": len(coord["regions"]), "domain_version": coord["domain_version"],
            "grammar_version": summary["report"]["relative_completeness"]["grammar_version"],
            "proposals": len(coord["proposals"]), "candidates": len(ledger["options"]),
            "frontier_statuses": dict(Counter(ledger["status"].values())),
            "queries": len(summary["query_history"]),
            "paged_queries": sum(q["continuation"] is not None for q in summary["query_history"]),
            "source_urls": summary["source_urls"], "content_reviews": summary["content_reviews"],
            "stop_reason": summary["stop_reason"]}
    result = {"audit_date": "2026-11-09", "real_campaign_facts": real,
              "offline_diagnostics": {"candidate_fairness": candidate_starvation(),
                                      "host_query_cap": host_query_cap(),
                                      "budget_only_resume": larger_budget(args.source, args.output),
                                      "evaluator_activation": evaluator_effect(args.output)}}
    after = {str(p.relative_to(args.source)): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in args.source.rglob("*") if p.is_file()}
    result["original_campaign_unchanged"] = before == after
    assert result["original_campaign_unchanged"]
    files = [ROOT / "search_domain" / name for name in ("swarm.py", "bootstrap.py", "host_provider.py", "campaign.py", "grammar.py", "models.py")]
    result["source_sha256"] = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    (args.output / "diagnostics.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
