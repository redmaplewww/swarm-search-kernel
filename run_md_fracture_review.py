"""Run an auditable open-world swarm search for MD metal-fracture literature.

The run deliberately exercises the generic search kernel rather than a domain
demo.  Five provider routes share one swarm coordinator and evidence ledger;
each route keeps its own query expansion, raw HTML and request log.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from dataclasses import replace
from pathlib import Path

from search_domain import (
    ProviderRegistry,
    SearchRequest,
    SearchSession,
    WebEvidenceExecutor,
    initialize_search,
    web_search_provider_factory,
)


ROOT = Path("artifacts") / ("md_fracture_review_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f"))

ROUTES = {
    "mechanisms": {
        "expansion_terms": ("molecular", "dynamics", "metal", "fracture", "crack", "propagation", "dislocation", "emission", "branching", "plasticity", "copper", "aluminum", "iron", "toughness", "void", "nucleation", "coalescence"),
        "queries": (
            '"molecular dynamics" metal fracture',
            '"molecular dynamics" metal "crack propagation"',
            '"atomistic" metal fracture "dislocation emission"',
            '"molecular dynamics" metal fracture void',
            '"atomistic" metal "crack tip"',
        ),
        "seeds": (
            {"title": "Atomistic simulations of dynamic fracture", "url": "https://doi.org/10.1103/PhysRevLett.87.045502", "snippet": "Dynamic crack propagation and lattice trapping in an atomistic model."},
            {"title": "Instability in dynamic fracture", "url": "https://doi.org/10.1103/PhysRevLett.71.2417", "snippet": "Crack-tip instability and branching in dynamic fracture."},
            {"title": "Mechanism of brittle fracture in atomistic simulations", "url": "https://doi.org/10.1103/PhysRevLett.76.2318", "snippet": "Atomistic fracture mechanisms and crack-tip processes."},
        ),
    },
    "materials_microstructure": {
        "expansion_terms": ("molecular", "dynamics", "metal", "fracture", "grain", "boundary", "nanocrystalline", "alloy", "segregation", "microstructure", "high", "entropy", "aluminum", "copper", "nickel", "steel", "interface", "size"),
        "queries": (
            '"molecular dynamics" metal fracture "grain boundary"',
            '"molecular dynamics" copper fracture',
            '"atomistic" metal fracture segregation',
            '"molecular dynamics" fracture "high entropy alloy"',
            '"molecular dynamics" fracture nanocrystalline',
        ),
        "seeds": (
            {"title": "Nanocrystalline metal deformation and fracture search", "url": "https://scholar.google.com/scholar?q=nanocrystalline+metal+fracture+molecular+dynamics", "snippet": "Search route for grain-boundary controlled atomistic fracture studies."},
            {"title": "Metal alloy fracture atomistic simulation search", "url": "https://www.sciencedirect.com/search?qs=molecular%20dynamics%20metal%20fracture", "snippet": "Search route for alloy, interface and microstructure effects."},
        ),
    },
    "methods_potentials": {
        "expansion_terms": ("molecular", "dynamics", "metal", "fracture", "crack", "potential", "eam", "lammps", "boundary", "condition", "strain", "rate", "interatomic", "validation", "temperature", "size", "atomistic", "simulation"),
        "queries": (
            'LAMMPS metal fracture tutorial',
            '"atomistic" fracture "boundary conditions"',
            '"interatomic potential" metal fracture',
            '"molecular dynamics" metal fracture "strain rate"',
            '"molecular dynamics" metal fracture temperature',
        ),
        "seeds": (
            {"title": "LAMMPS fracture documentation", "url": "https://docs.lammps.org/Howto_cracks.html", "snippet": "Official LAMMPS documentation for atomistic crack construction and fracture simulations."},
            {"title": "NIST Interatomic Potentials Repository", "url": "https://www.ctcms.nist.gov/potentials/", "snippet": "Reference repository for evaluating interatomic potentials used in metal simulations."},
            {"title": "LAMMPS documentation", "url": "https://docs.lammps.org/", "snippet": "Official implementation and command reference for molecular dynamics workflows."},
        ),
    },
    "engineering_applications": {
        "expansion_terms": ("molecular", "dynamics", "metal", "fracture", "nanowire", "tensile", "failure", "spallation", "shock", "loading", "fatigue", "crack", "irradiation", "defects", "additive", "manufacturing"),
        "queries": (
            '"molecular dynamics" metal fracture nanowire',
            '"molecular dynamics" metal spallation',
            '"atomistic" metal "fatigue crack"',
            '"molecular dynamics" metal fracture irradiation',
            '"molecular dynamics" fracture "additive manufacturing"',
        ),
        "seeds": (
            {"title": "Metal spallation molecular dynamics search", "url": "https://www.osti.gov/search/semantic:%22molecular%20dynamics%22%20metal%20spallation", "snippet": "Technical reports and research records on shock-driven voiding and spall fracture."},
            {"title": "NASA Technical Reports Server", "url": "https://ntrs.nasa.gov/search?q=molecular%20dynamics%20metal%20fracture", "snippet": "Open technical reports and conference materials relevant to computational fracture."},
        ),
    },
    "reviews_nonpapers": {
        "expansion_terms": ("molecular", "dynamics", "metal", "fracture", "review", "atomistic", "modeling", "metals", "thesis", "dissertation", "conference", "proceedings", "educational", "resource", "open", "article", "simulation"),
        "queries": (
            '"molecular dynamics" metal fracture review',
            '"atomistic" metal fracture review',
            '"molecular dynamics" metal fracture thesis',
            '"molecular dynamics" metal fracture conference',
            'LAMMPS metal fracture tutorial',
        ),
        "seeds": (
            {"title": "Google Scholar review route", "url": "https://scholar.google.com/scholar?q=review+molecular+dynamics+fracture+metals", "snippet": "Review and survey retrieval route."},
            {"title": "OSTI technical literature route", "url": "https://www.osti.gov/search/semantic:%22molecular%20dynamics%22%20fracture%20metal", "snippet": "Government reports, technical records and related non-journal materials."},
            {"title": "OpenAlex works route", "url": "https://openalex.org/works?search=molecular%20dynamics%20metal%20fracture", "snippet": "Open bibliographic graph route for works and related concepts."},
        ),
    },
}


def route_factory(route_name: str):
    """Build one independent web route while reusing the generic adapter."""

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
                "checkpoint_dir": str(ROOT / f"route_{route_name}"),
            }
        )
        request = replace(
            plan.request,
            checkpoint_dir=str(ROOT / f"route_{route_name}"),
            metadata=metadata,
        )
        return web_search_provider_factory(replace(plan, request=request))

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
        registry.register(f"web-{route_name}", route_factory(route_name), capabilities=("web", "discovery"))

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
        max_steps=140,
        max_rounds=80,
        max_expansions=55,
        zero_yield_patience=12,
        error_retry_limit=2,
        review_budget=40,
        request_budget=55,
        fairness_window=10,
        max_starvation_rounds=5,
        checkpoint_dir=str(ROOT),
        metadata={
            "query_variants": tuple(dict.fromkeys(query for route in ROUTES.values() for query in route["queries"])),
            "query_core": '"molecular dynamics" metal fracture',
            "max_pages_per_query": 1,
            "page_quantum": 1,
            "provider_timeout": 8,
            "page_size": 20,
            "min_query_terms": 2,
            "retain_low_relevance": True,
            "retain_site_mismatch": True,
            "max_query_variants": 0,
            "expansion_terms_per_page": 5,
        },
    )
    executor = WebEvidenceExecutor(output_dir=ROOT / "executor", timeout=8.0, max_fetches=70)
    session = (SearchSession.resume(ROOT, registry=registry, executor=executor) if args.resume else
               initialize_search(request, registry=registry, executor=executor))
    request = session.plan.request
    report = session.run()

    route_summaries = {}
    for route_name in ROUTES:
        route_dir = ROOT / f"route_{route_name}" / "provider_web_search"
        records_path = route_dir / "records.json"
        requests_path = route_dir / "requests.json"
        expansions_path = route_dir / "query_expansions.json"
        records = json.loads(records_path.read_text(encoding="utf-8")) if records_path.exists() else []
        requests = json.loads(requests_path.read_text(encoding="utf-8")) if requests_path.exists() else []
        expansions = json.loads(expansions_path.read_text(encoding="utf-8")) if expansions_path.exists() else []
        route_summaries[route_name] = {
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
        "routes": ["host-search", *ROUTES],
        "provider_ids": list(request.provider_ids),
        "engine": "initialize_search -> ProviderRegistry -> SwarmSearchEngine -> WebEvidenceExecutor",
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
    lines = [
        "# 分子动力学金属断裂开放空间搜索记录",
        "",
        "本次运行使用通用初始化层和多 Provider 虫群搜索内核；未使用 deterministic demo。",
        "",
        f"- 停止原因：`{report.stop_reason}`",
        f"- 步数/轮数：{report.steps}/{report.rounds}",
        f"- Provider 路线：{len(ROUTES)}",
        f"- 证据统计：{json.dumps(report.evidence_stats, ensure_ascii=False)}",
        f"- 请求预算：{json.dumps(report.budget, ensure_ascii=False)}",
        "",
        "## 路线",
        "",
    ]
    for name, summary in route_summaries.items():
        lines.append(f"- `{name}`：records={summary['records']}, requests={summary['requests']}, query_expansions={summary['query_expansions']}, errors={summary['errors']}")
    lines.extend(
        [
            "",
            "## 证据边界",
            "",
            "Provider 发现和 HTTP 抓取成功只证明来源入口可发现或页面可访问；文献综述仍需根据标题、摘要、正文和出版信息逐条核验方法与结论。原始响应、查询队列、游标、账本、执行记录和报告均保存在本目录。",
        ]
    )
    (ROOT / "workflow.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Windows consoles may use a legacy code page; keep the workflow artifact
    # UTF-8 and print an ASCII-safe summary without making a completed run fail.
    print(json.dumps(workflow, ensure_ascii=False, indent=2).encode("ascii", "backslashreplace").decode("ascii"))


if __name__ == "__main__":
    main()
