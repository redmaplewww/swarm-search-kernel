"""High-budget end-to-end MD metal-fracture swarm test.

This run keeps the five user/AI supplied web routes, enables dynamic Provider
activation by default, and records the full proposal -> review -> commit ->
registration -> execution path.  The dynamically activated Providers are
still web Providers with explicit, trusted capability factories; no external
cross-database connector is introduced.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from search_domain import (
    CapabilityDescriptor,
    ExpansionBatch,
    ProviderRegistry,
    SearchRequest,
    SearchSession,
    WebEvidenceExecutor,
    initialize_search,
    web_search_provider_factory,
)

from run_md_fracture_review import ROUTES


ROOT = Path("artifacts") / ("md_fracture_high_budget_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f"))

DYNAMIC_ROUTES = {
    "dynamic_repository": {
        "provider_id": "web-dynamic_repository",
        "capability_id": "dynamic-web-repository",
        "witness": "md-dynamic-repository-v1",
        "queries": (
            '"molecular dynamics" metal fracture thesis',
            '"atomistic" metal fracture dissertation',
            '"molecular dynamics" nanocrystalline fracture repository',
        ),
        "seeds": (
            {"title": "Dynamic repository route seed", "url": "https://www.ctcms.nist.gov/potentials/", "snippet": "Potential repository anchor for a dynamically activated literature route."},
        ),
        "expansion_terms": (
            "molecular", "dynamics", "metal", "fracture", "atomistic", "thesis", "dissertation",
            "repository", "nanocrystalline", "grain", "boundary", "alloy", "crack", "void",
        ),
        "proposal_evidence": ("https://www.ctcms.nist.gov/potentials/",),
        "review_evidence": ("https://docs.lammps.org/",),
    },
    "dynamic_technical": {
        "provider_id": "web-dynamic_technical",
        "capability_id": "dynamic-web-technical",
        "witness": "md-dynamic-technical-v1",
        "queries": (
            '"molecular dynamics" metal fracture "technical report"',
            '"molecular dynamics" spallation report',
            '"atomistic" metal fracture report',
        ),
        "seeds": (
            {"title": "Dynamic technical-report route seed", "url": "https://ntrs.nasa.gov/", "snippet": "Technical-report anchor for a dynamically activated route."},
        ),
        "expansion_terms": (
            "molecular", "dynamics", "metal", "fracture", "technical", "report", "spallation",
            "shock", "engineering", "atomistic", "crack", "void", "fatigue", "irradiation",
        ),
        "proposal_evidence": ("https://ntrs.nasa.gov/",),
        "review_evidence": ("https://www.osti.gov/",),
    },
}


def _web_route_factory(route_name: str, *, output_root: Path):
    route = ROUTES[route_name]

    def factory(plan):
        metadata = dict(plan.request.metadata)
        metadata.update(
            {
                "query_variants": route["queries"],
                "seed_urls": route["seeds"],
                "provider_route": route_name,
                "provider_id": f"web-{route_name}",
                "expansion_term_allowlist": route["expansion_terms"],
                "checkpoint_dir": str(output_root / f"route_{route_name}"),
            }
        )
        request = replace(
            plan.request,
            checkpoint_dir=str(output_root / f"route_{route_name}"),
            metadata=metadata,
        )
        return web_search_provider_factory(replace(plan, request=request))

    return factory


def _dynamic_capability_factory(route_name: str, *, base_request: SearchRequest, output_root: Path):
    route = DYNAMIC_ROUTES[route_name]

    def factory(grammar, payload):
        provider_id = str(payload.get("provider_id") or route["provider_id"])
        metadata = dict(base_request.metadata)
        metadata.update(
            {
                "query_variants": route["queries"],
                "seed_urls": route["seeds"],
                "provider_route": route_name,
                "provider_id": provider_id,
                "expansion_term_allowlist": route["expansion_terms"],
                "checkpoint_dir": str(output_root / f"route_{route_name}"),
            }
        )
        request = replace(
            base_request,
            provider_ids=(provider_id,),
            checkpoint_dir=str(output_root / f"route_{route_name}"),
            metadata=metadata,
        )
        return web_search_provider_factory(SimpleNamespace(request=request))

    return factory


def _proposal_trigger_factory(base_factory, *, output_root: Path):
    emitted = False

    def factory(plan):
        base = base_factory(plan)

        def provider(region, cursor, agent, coordinator):
            nonlocal emitted
            batch = base(region, cursor, agent, coordinator)
            if not emitted:
                emitted = True
                for route_name, route in DYNAMIC_ROUTES.items():
                    batch.discoveries.append(
                        {
                            "proposal_id": f"proposal-{route_name}",
                            "kind": "new_candidate_provider",
                            "title": f"activate {route_name} Provider",
                            "region_id": region.region_id,
                            "payload": {
                                "provider_factory": route["capability_id"],
                                "provider_id": route["provider_id"],
                                "region_id": region.region_id,
                                "capability_witness": route["witness"],
                                "route_name": route_name,
                            },
                            "confidence": 0.95,
                            "evidence_refs": list(route["proposal_evidence"]),
                        }
                    )
                batch.notes = (batch.notes + "; " if batch.notes else "") + "dynamic_provider_proposals=2"
            return batch

        return provider

    return factory


def main() -> None:
    global ROOT
    parser = argparse.ArgumentParser(description="Host-first MD literature search")
    parser.add_argument("--resume", type=Path)
    args = parser.parse_args()
    if args.resume:
        ROOT = args.resume
        if not (ROOT / "coordinator.json").exists():
            parser.error("resume checkpoint does not exist")
    else:
        ROOT.mkdir(parents=True, exist_ok=False)

    registry = ProviderRegistry()
    registry.register_host_search()
    for route_name in ROUTES:
        factory = _web_route_factory(route_name, output_root=ROOT)
        if route_name == "mechanisms":
            factory = _proposal_trigger_factory(factory, output_root=ROOT)
        registry.register(
            f"web-{route_name}", factory, capabilities=("web", "discovery")
        )

    request = SearchRequest(
        statement=(
            "review molecular dynamics research on fracture in metallic materials, "
            "including mechanisms, microstructure, numerical methodology, engineering "
            "applications, reviews, technical reports, theses and other relevant materials"
        ),
        obligations=("relevant evidence discovered", "evidence quality verified"),
        provider_ids=("host-search", *tuple(f"web-{name}" for name in ROUTES)),
        agent_count=6,
        agent_roles=("scout", "scout", "auditor", "synthesizer", "auditor", "scout"),
        max_steps=1000,
        max_rounds=200,
        max_expansions=250,
        zero_yield_patience=30,
        error_retry_limit=3,
        review_budget=150,
        request_budget=300,
        fairness_window=20,
        max_starvation_rounds=10,
        min_support=2,
        consensus_threshold=0.70,
        checkpoint_dir=str(ROOT),
        metadata={
            "query_variants": tuple(dict.fromkeys(query for route in ROUTES.values() for query in route["queries"])),
            "query_core": '"molecular dynamics" metal fracture',
            "dynamic_provider_activation_test": True,
            "dynamic_provider_required": True,
            "dynamic_provider_required_count": 2,
            "max_pages_per_query": 0,
            "page_quantum": 2,
            "provider_timeout": 10,
            "page_size": 20,
            "min_query_terms": 2,
            "retain_low_relevance": False,
            "retain_site_mismatch": False,
            "max_query_variants": 25,
            "expansion_terms_per_page": 5,
        },
    )

    for route_name, route in DYNAMIC_ROUTES.items():
        registry.register_provider_capability(
            route["capability_id"],
            _dynamic_capability_factory(route_name, base_request=request, output_root=ROOT),
            descriptor=CapabilityDescriptor(
                route["capability_id"],
                max_calls=100,
                max_seconds=120.0,
                witness=route["witness"],
            ),
        )

    def proposal_reviewer(proposal, reviewer, goal):
        route_name = str(proposal.payload.get("route_name") or "")
        route = DYNAMIC_ROUTES.get(route_name)
        if route is None:
            return False, 0.0, "unknown dynamic route", ["https://docs.lammps.org/"]
        return (
            True,
            0.95,
            f"independent capability review by {reviewer.agent_id}",
            list(route["review_evidence"]),
        )

    executor = WebEvidenceExecutor(
        output_dir=ROOT / "executor",
        timeout=10.0,
        max_fetches=300,
    )
    session = (SearchSession.resume(
        ROOT, registry=registry, executor=executor, proposal_reviewer=proposal_reviewer,
    ) if args.resume else initialize_search(
        request, registry=registry, executor=executor, proposal_reviewer=proposal_reviewer,
    ))
    request = session.plan.request
    report = session.run()

    routes = list(ROUTES) + list(DYNAMIC_ROUTES)
    route_summaries = {}
    for route_name in routes:
        route_dir = ROOT / f"route_{route_name}" / "provider_web_search"
        def load(name):
            path = route_dir / name
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        records, requests, expansions = load("records.json"), load("requests.json"), load("query_expansions.json")
        route_summaries[route_name] = {
            "provider_id": (DYNAMIC_ROUTES[route_name]["provider_id"] if route_name in DYNAMIC_ROUTES else f"web-{route_name}"),
            "records": len(records),
            "requests": len(requests),
            "query_expansions": len(expansions),
            "errors": sum(bool(item.get("error")) for item in requests),
            "raw_dir": str((route_dir / "raw").as_posix()),
        }

    host_batches = [json.loads(path.read_text(encoding="utf-8"))
                    for path in sorted((ROOT / "provider_host_search" / "batches").glob("*.json"))]
    route_summaries["host-search"] = {
        "provider_id": "host-search", "records": sum(len(batch["records"]) for batch in host_batches),
        "requests": len(host_batches), "pending": session.coordinator.pending_host_search,
        "query_expansions": sum(len(batch["response"].get("additional_queries", [])) for batch in host_batches),
        "errors": sum(bool(batch["response"].get("error")) for batch in host_batches),
    }

    workflow = {
        "task": request.statement,
        "routes": ["host-search", *routes],
        "provider_ids": list(request.provider_ids),
        "dynamic_provider_ids": [route["provider_id"] for route in DYNAMIC_ROUTES.values()],
        "engine": "initialize_search -> ProviderRegistry -> SwarmSearchEngine -> WebEvidenceExecutor",
        "dynamic_provider_activation_test": True,
        "dynamic_provider_required_count": 2,
        "demo_used": False,
        "pending_host_search": session.coordinator.pending_host_search,
        "budgets": {
            "max_steps": request.max_steps,
            "max_rounds": request.max_rounds,
            "max_expansions": request.max_expansions,
            "review_budget": request.review_budget,
            "request_budget": request.request_budget,
            "executor_max_fetches": executor.max_fetches,
        },
        "route_summaries": route_summaries,
        "report": report.to_dict(),
        "artifacts": {
            "plan": "plan.json",
            "ledger": "ledger.json",
            "coordinator": "coordinator.json",
            "report": "report.json",
            "executor": "executor/executions.json",
        },
    }
    (ROOT / "workflow.json").write_text(json.dumps(workflow, ensure_ascii=False, indent=2), encoding="utf-8")
    (ROOT / "workflow.md").write_text(
        "\n".join(
            [
                "# 分子动力学金属断裂高预算完整测试",
                "",
                "动态 Provider 激活是默认测试项。测试必须记录并验证 proposal → review → commit → register → execute 全链路。",
                "",
                f"- stop_reason: `{report.stop_reason}`",
                f"- rounds/steps: {report.rounds}/{report.steps}",
                f"- proposals: {len(report.proposals)}; committed: {len(report.committed_proposals)}; pending: {len(report.pending_proposals)}",
                f"- budget: {json.dumps(report.budget, ensure_ascii=False)}",
                f"- evidence: {json.dumps(report.evidence_stats, ensure_ascii=False)}",
                "",
                "## Provider 路线",
                "",
                *[f"- `{name}`: {json.dumps(summary, ensure_ascii=False)}" for name, summary in route_summaries.items()],
                "",
                "## 结果判定",
                "",
                "动态 Provider 激活是否通过，以 committed proposal 数量、动态 Provider 的扩张统计和事件链为准；没有实际执行动态 Provider 时，本测试不判定为完整通过。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps(workflow, ensure_ascii=False, indent=2).encode("ascii", "backslashreplace").decode("ascii"))


if __name__ == "__main__":
    main()
