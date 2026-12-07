"""Reproducible host-search campaign: start, advance, review, export and check."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .bootstrap import ProviderRegistry, SearchRequest, SearchSession, initialize_search
from .epistemic import review_access_state
from .evidence import canonicalize_reference
from .host_provider import HostSearchProvider, HostSearchPending
from .models import Observation
from .telemetry import TraceRecorder


def read_json(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def registry_for(config: dict) -> ProviderRegistry:
    validate_config(config)
    registry = ProviderRegistry()
    for route in config["routes"]:
        def factory(plan, route=route):
            from dataclasses import replace
            request = replace(plan.request, checkpoint_dir=str(Path(plan.request.checkpoint_dir) / route["id"]),
                              metadata={**plan.request.metadata, "query_variants": route["queries"]})
            return HostSearchProvider(replace(plan, request=request), provider_id=route["id"])
        registry.register(route["id"], factory, capabilities=("web", "host-native-search"))
    return registry


def catalog(directory: Path) -> dict[str, Any]:
    sources = {}
    for path in sorted(directory.glob("*/provider_host_search/batches/*.json")):
        batch = read_json(path)
        for record in batch["records"]:
            uri = record["url"]
            if uri not in sources:
                sources[uri] = {**record, "queries": [], "providers": []}
            for key, value in (("queries", batch["request"]["query"]), ("providers", record["provider_id"])):
                if value not in sources[uri][key]:
                    sources[uri][key].append(value)
    return sources


def normalize_text(text: str) -> str:
    # Receipts number evidence lines ``L1: ...``; judges may quote either a
    # full line (line-start prefix) or an inline span (``... L2: text``), so
    # every ``L<n>:`` marker is removed before whitespace folding.
    text = re.sub(r"^L\d+:\s*|\bL\d+:\s+", " ", text, flags=re.MULTILINE)
    return re.sub(r"\s+", " ", text).strip().lower()


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def review_digest(review: dict) -> str:
    return hashlib.sha256(json.dumps(review, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def applied_reviews(directory: Path) -> dict:
    reviews = read_json(directory / "reviews.json", {})
    applied = read_json(directory / "applied_reviews.json", {})
    return {uri: review for uri, review in reviews.items() if applied.get(uri) == review_digest(review)}


def review_option(directory: Path, session, uri: str):
    for option in session.ledger.options.values():
        if uri in option.evidence_refs:
            return option
    # The kernel deduplicates equal candidate signatures, while the source
    # ledger retains their distinct URLs. Resolve that exact signature only.
    from .models import Option
    record = catalog(directory).get(uri)
    if record:
        candidate = Option(record["option_id"], "root", record["title"], actions=["read", "extract", "verify"])
        option_id = session.ledger.signatures.get(candidate.signature)
        if option_id:
            return session.ledger.options[option_id]
    return None


def validate_reviews(directory: Path, session, reviews: dict, *, allow_revisions=False) -> None:
    applied = read_json(directory / "applied_reviews.json", {})
    obligations = set(session.ledger.goal.obligations)
    for uri, review in reviews.items():
        if not allow_revisions and uri in applied and applied[uri] != review_digest(review):
            raise ValueError("applied reviews are immutable; create a new campaign for revised judgments")
        if review_option(directory, session, uri) is None:
            raise ValueError(f"review references undiscovered source: {uri}")
        if review.get("decision") not in {"relevant", "irrelevant", "uncertain"}:
            raise ValueError("review decision must be relevant, irrelevant or uncertain")
        ref = (directory / review.get("read_ref", "")).resolve()
        if directory.resolve() not in ref.parents or not ref.is_file():
            raise ValueError("review read_ref must be a saved source inside the campaign")
        raw = read_json(ref)
        raw_text = " ".join(strings(raw))
        native_open = (isinstance(raw, dict) and raw.get("protocol") == "isolated-native-web-v1"
                       and raw.get("tool_input", {}).get("open") == [{"ref_id": uri}]
                       and review.get("evidence_level") == "access_blocked"
                       and uri in " ".join(strings(raw.get("tool_response", {}))))
        if uri.rstrip("/") not in raw_text or ("Source: open(" not in raw_text and not native_open):
            raise ValueError("review must reference a saved open response for this source, not search snippets")
        excerpt = normalize_text(review.get("source_excerpt", ""))
        if not excerpt or excerpt not in normalize_text(raw_text):
            raise ValueError("review excerpt must occur in the saved source response")
        access_state = review.get("access_state")
        if access_state is not None and access_state not in {"blocked", "complete", "partial"}:
            raise ValueError("access_state must be blocked, complete or partial")
        allowed = {"abstract", "full_text", "technical_document", "page_summary", "access_blocked"}
        if review.get("evidence_level") is not None and review["evidence_level"] not in allowed:
            raise ValueError("snippets cannot satisfy content-review obligations")
        fact_facets = [item.split(":", 1)[1] for item in obligations if item.startswith("evidence:")]
        if review["decision"] == "relevant":
            projected = access_state
            if projected is None:
                level = review.get("evidence_level")
                projected = ("blocked" if level == "access_blocked"
                             else "complete" if level in {"full_text", "technical_document"}
                             else "partial" if level is not None else None)
            if projected == "blocked":
                raise ValueError("relevant review needs readable content")
            if not review.get("facets") and len(fact_facets) == 1:
                review["facets"] = [fact_facets[0]]
            if not review.get("facets"):
                raise ValueError("relevant review needs a configured facet")
        if not review.get("rationale"):
            raise ValueError("review rationale is required")
        facts = [f"evidence:{facet}" for facet in review.get("facets", [])]
        if not set(facts) <= obligations:
            raise ValueError("review contains an unconfigured facet")


def apply_reviews(directory: Path, session, recorder: TraceRecorder, reviews: dict) -> None:
    validate_reviews(directory, session, reviews)
    applied = read_json(directory / "applied_reviews.json", {})
    for uri, review in reviews.items():
        digest = review_digest(review)
        if applied.get(uri) == digest:
            continue
        recorder.reviews[uri] = review
        facts = [f"evidence:{facet}" for facet in review.get("facets", [])]
        relevant = review["decision"] == "relevant"
        option = review_option(directory, session, uri)
        if uri not in option.evidence_refs:
            option.evidence_refs.append(uri)
            recorder({"kind": "source_alias_attached", "option_id": option.option_id, "source": uri,
                      "reason": "相同候选签名的来源入口；不额外计为独立论文"})
        agents = [agent for agent in session.coordinator.agents.values() if agent.role == "auditor"] or list(session.coordinator.agents.values())
        agent = agents[len(applied) % len(agents)]
        session.coordinator.move(agent.agent_id, option)
        observation = Observation(
            relevant, facts if relevant else [], .85 if relevant else 0,
            notes=review.get("rationale", ""), evidence_refs=[uri],
            obligation_evidence={fact: [uri] for fact in facts} if relevant else {},
            independent_group=review.get("work_id") or uri,
        )
        session.ledger.record(option, observation, session.engine.verifier,
                              agent_id=agent.agent_id, executor_id="host-content-review")
        session.coordinator.observe(agent.agent_id, observation)
        recorder({"kind": "content_reviewed", "agent_id": agent.agent_id, "option_id": option.option_id,
                  "status": session.ledger.status[option.option_id], "decision": review["decision"],
                  "evidence_level": review.get("evidence_level"),
                  "access_state": review_access_state(review), "source": uri,
                  "reason": review.get("rationale", ""), "round": session.engine.current_round,
                  "step": len(session.ledger.observations)})
        applied[uri] = digest
    write_json(directory / "applied_reviews.json", applied)


def validate_config(config: dict) -> None:
    if config.get("strategy", "research") not in {"research", "traversal"}:
        raise ValueError("strategy must be research or traversal")
    if config.get("strategy") == "traversal":
        from .traversal import validate_parameters
        validate_parameters(config)
        if "ai_search_decisions" in config and type(config["ai_search_decisions"]) is not bool:
            raise ValueError("ai_search_decisions must be boolean")
    from .memory import memory_settings
    memory_settings(config, Path.cwd())
    if not isinstance(config.get("search_context", {}), dict):
        raise ValueError("search_context must be an object")
    scope = config.get("search_context", {}).get("scope")
    if scope is not None and (not isinstance(scope, str) or not scope.strip()):
        raise ValueError("search_context.scope must be a non-empty string")
    if config.get("mode", "discovery") not in {"active", "discovery"}:
        raise ValueError("mode must be active or discovery")
    if config.get("source_mode", "real") not in {"real", "fixture"}:
        raise ValueError("source_mode must be real or fixture")
    if not config.get("goal") or not config.get("routes"):
        raise ValueError("goal and routes are required")
    ids = [route["id"] for route in config["routes"]]
    if len(ids) != len(set(ids)) or any(not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", pid) for pid in ids):
        raise ValueError("route IDs must be unique safe identifiers")
    for route in config["routes"]:
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", route.get("facet", "")):
            raise ValueError("each route needs a safe facet identifier")
        if not isinstance(route.get("queries"), list) or not route["queries"] or any(not isinstance(q, str) or not q.strip() for q in route["queries"]):
            raise ValueError("route queries must contain non-empty strings")
    for key, low, high in (("agents", 2, 18), ("rounds", 1, 10000), ("request_budget", 1, 1000), ("max_results", 1, 50), ("context_tokens", 256, 32000)):
        if key in config and (type(config[key]) is not int or not low <= config[key] <= high):
            raise ValueError(f"invalid {key}: expected integer {low}..{high}")
    for key in ("read_budget", "plan_budget", "challenge_budget", "review_budget", "tool_budget", "expansion_budget", "epoch_actions", "max_pending", "advance_seconds", "plateau_patience", "trace_limit"):
        if key in config and (type(config[key]) is not int or config[key] < 1):
            raise ValueError(f"{key} must be a positive integer")


def start(directory: str | Path, config: dict) -> dict:
    directory = Path(directory)
    if directory.exists() and any(directory.iterdir()):
        raise ValueError("new campaign directory must be empty")
    config = {"mode": "active", **config}
    if config["mode"] == "active":
        config = {"strategy": "traversal", **config}
    if config["mode"] == "active" and "memory" not in config and config.get("source_mode", "real") == "real":
        config["memory"] = {"root": str(directory.resolve().parent / "_search_memory")}
    if config.get("memory") is not False and "memory" in config:
        from .memory import memory_settings
        config["memory"] = memory_settings(config, directory)
    validate_config(config)
    if config["mode"] == "active":
        from .workflow import advance as active_advance
        return active_advance(directory, config)
    write_json(directory / "campaign.json", config)
    write_json(directory / "reviews.json", {})
    return advance(directory)


def advance(directory: str | Path) -> dict:
    directory = Path(directory)
    config = read_json(directory / "campaign.json")
    if not config:
        raise ValueError("campaign.json is missing")
    if config.get("mode") == "active" or (directory / "workflow.sqlite3").exists():
        from .workflow import advance as active_advance
        return active_advance(directory)
    registry = registry_for(config)
    reviews = read_json(directory / "reviews.json", {})
    recorder = TraceRecorder(directory, sources=catalog(directory), reviews=applied_reviews(directory))
    executor = lambda option, goal: Observation(False, [], 0, "content review required")
    if (directory / "plan.json").exists():
        session = SearchSession.resume(directory, registry=registry, executor=executor, event_sink=recorder)
    else:
        request = SearchRequest(
            config["goal"], obligations=tuple(f"evidence:{route['facet']}" for route in config["routes"]),
            provider_ids=tuple(route["id"] for route in config["routes"]),
            checkpoint_dir=str(directory), expansion_only=True,
            agent_count=config.get("agents", 6), max_rounds=config.get("rounds", 100),
            max_expansions=config.get("request_budget", 12), request_budget=config.get("request_budget", 12),
            metadata={"host_max_results": config.get("max_results", 8),
                      "host_max_context_tokens": config.get("context_tokens", 4096)},
        )
        session = initialize_search(request, registry=registry, executor=executor, event_sink=recorder)
    recorder.bind(session)
    validate_reviews(directory, session, reviews)
    # Stage one genuine request per active route so the host can batch tools.
    if session.coordinator.budget.requests_remaining:
        for pid in session.coordinator._provider_candidates("root")[:session.coordinator.budget.requests_remaining]:
            provider = session.coordinator.providers[pid]
            cursor = session.coordinator.provider_cursors.get(f"root::{pid}")
            from .swarm import SearchCursor
            try:
                provider.prepare(session.coordinator.regions["root"], cursor or SearchCursor(pid))
            except HostSearchPending:
                pass
    report = session.run()
    recorder.sources = catalog(directory)
    apply_reviews(directory, session, recorder, reviews)
    session.ledger.save(directory / "ledger.json")
    session.coordinator.save(directory / "coordinator.json")
    write_json(directory / "report.json", {**report.to_dict(), "agents": {key: agent.to_dict() for key, agent in session.coordinator.agents.items()},
                                           "pheromone_nodes": len(session.coordinator.pheromone),
                                           "visited_nodes": len(session.coordinator.visit_density),
                                           "evidence_stats": session.ledger.evidence.stats(),
                                           "coverage": len(session.ledger.covered_obligations()) / len(session.ledger.goal.obligations)})
    recorder({"kind": "campaign_checkpoint", "stop_reason": report.stop_reason,
              "round": session.engine.current_round, "step": len(session.ledger.observations)})
    recorder.export()
    return export(directory)


def pending_requests(directory: Path) -> list:
    if (directory / "workflow.sqlite3").exists():
        summary = read_json(directory / "summary.json", {})
        return [request for request in summary.get("pending_requests", [])
                if not Path(request["response_file"]).exists()]
    pending = []
    for path in sorted(directory.glob("*/provider_host_search/mailbox/requests/*.json")):
        response = path.parent.parent / "responses" / path.name
        if not response.exists():
            pending.append({**read_json(path), "request_file": str(path), "response_file": str(response)})
    return pending


def export(directory: str | Path) -> dict:
    directory = Path(directory)
    if (directory / "workflow.sqlite3").exists():
        from .workflow import ActiveWorkflow
        from .actions import run_lock
        with run_lock(directory):
            workflow = ActiveWorkflow(directory)
            try:
                return workflow.export()
            finally:
                workflow.close()
    config = read_json(directory / "campaign.json")
    ledger = read_json(directory / "ledger.json", {})
    report = read_json(directory / "report.json", {})
    coordinator = read_json(directory / "coordinator.json", {})
    reviews = applied_reviews(directory)
    sources = catalog(directory)
    pending = pending_requests(directory)
    query_history = []
    for path in sorted(directory.glob("*/provider_host_search/batches/*.json")):
        batch = read_json(path)
        query_history.append({**batch["request"], "result_count": len(batch["response"]["results"]),
                              "ingested_records": len(batch["records"]),
                              "additional_queries": batch["response"].get("additional_queries", []),
                              "raw_ref": str(path.relative_to(directory)).replace("\\", "/")})
    summary = {"run_id": directory.name, "goal": config["goal"], "source_mode": "real",
               "stop_reason": report.get("stop_reason"), "pending_requests": pending,
               "requests_used": coordinator.get("budget", {}).get("requests_used", 0),
               "budget": coordinator.get("budget", {}), "source_urls": len(sources),
               "source_hits": ledger.get("evidence", {}).get("hits", {}).__len__(),
               "content_reviews": len(reviews), "relevant_reviews": sum(r.get("decision") == "relevant" for r in reviews.values()),
               "known_work_entities": len({r.get("work_id") for r in reviews.values() if r.get("work_id")}),
               "relevant_entities": len({r.get("work_id") or uri for uri, r in reviews.items() if r.get("decision") == "relevant"}),
               "unreviewed_urls": len(sources) - len(reviews),
               "query_history": query_history, "returned_rows": sum(q["result_count"] for q in query_history),
               "tokens": None, "paid_api_cost": 0, "cost_note": "本轮未调用付费第三方 API；宿主工具与模型费用、token 未暴露，不能视为零。",
               "report": report}
    write_json(directory / "summary.json", summary)
    write_json(directory / "sources.json", [{**source, "review": reviews.get(uri)} for uri, source in sources.items()])
    lines = [f"# {directory.name} 真实搜索与算法检查报告", "", config["goal"], "",
             "## 本轮状态", "", f"- 停止原因：`{summary['stop_reason']}`；待宿主执行请求：{len(pending)}。",
             f"- 已处理宿主查询：{summary['requests_used']}；来源 URL：{len(sources)}；召回路径：{summary['source_hits']}。",
             f"- 内容复核：{len(reviews)}；相关复核：{summary['relevant_reviews']}；相关研究/资源实体：{summary['relevant_entities']}；待复核 URL：{summary['unreviewed_urls']}。",
             f"- 标准化回填条目：{summary['returned_rows']}（每次最多保留配置条数，并非宿主工具全部返回条数）；同路线重复 URL 在入账召回前过滤，因此不与 source_hits 混用。",
             "- URL、来源实体、召回路径与已核验结论分开计数；未读原文不计已核验。",
             f"- {summary['cost_note']}", "", "## 可复现流程", "",
             "1. campaign start 创建配置与查询。2. 宿主执行 pending 请求、保存原始工具返回并回填。",
             "3. campaign advance 恢复搜索；新增方向继续产生请求。4. 阅读重要来源，保存原始返回及带摘录的 reviews.json。",
             "5. advance 应用复核，导出事件、来源表、结果与本报告。6. campaign check 核对账本与展示。", "",
             "## 内容结果与证据", ""]
    for uri, review in reviews.items():
        source = sources.get(uri, {})
        lines += [f"### [{source.get('title', uri)}]({uri})", "",
                  f"判定：{review.get('decision')}；访问状态：{review_access_state(review)}；研究标识：{review.get('work_id', '未识别')}。",
                  review.get("rationale", ""), ""]
        lines += [f"- {claim}" for claim in review.get("claims", [])]
        lines += [f"- 可回查摘录：{review.get('source_excerpt', '')}", f"- 原始读取记录：`{review.get('read_ref')}`。", ""]
    lines += ["## 路线与预算", "", "| 路线 | 尝试 | 新候选 | 错误 | 状态 |", "|---|---:|---:|---:|---|"]
    for key, stats in coordinator.get("provider_stats", {}).items():
        lines.append(f"| {key} | {stats['attempts']} | {stats['novel']} | {stats['errors']} | {stats.get('pause_reason') or ('configured_prefix_complete' if stats['exhausted'] else 'open')} |")
    lines += ["", "## 查询与扩展过程", ""]
    for query in query_history:
        lines += [f"- `{query['provider_id']}` / 第 {query['query_index'] + 1} 条：{query['query']}；返回 {query['result_count']}；入账入口 {query['ingested_records']}。",
                  f"  - 原始批次：`{query['raw_ref']}`。"]
        if query["additional_queries"]:
            lines.append("  - 宿主根据结果规划后续：" + "；".join(query["additional_queries"]))
    lines += ["", "## 义务覆盖与缺口", "", "覆盖只表示各方向已有主题证据，不表示文献覆盖充分。", ""]
    for facet, refs in ledger.get("obligation_evidence", {}).items():
        lines.append(f"- `{facet}`：{len(refs)} 条义务证据。")
    lines += ["", "## 未完成项与解释边界", "", "- 本轮完成的是有限预算内的配置搜索前缀，不是无限空间穷尽。",
              "- expansion_routes_exhausted 表示当前查询及宿主追加查询处理完成，剩余查询预算不会自动用于无依据的扩搜。",
              "- 查询扩展、来源阅读与相关性判断由宿主规划；本轮为 expansion_only 发现加内容复核流程，不宣称已证明虫群优于直接搜索。",
              "- kernel reviews_used 计提案复核；content_reviews 另计来源内容判定。本轮未用提案复核额度。",
              "- 查询预算仅约束候选发现请求，不包含宿主打开网页的次数；context_tokens 是交接提示，宿主工具未暴露 token 硬限制或实际消耗。",
              "- 宿主搜索、内容判定和后续查询由宿主 AI 执行；程序 Agent 是状态实体，不代表多名独立专家。",
              "- 空白的桥接/提案不填入演示数据；没有发生就报告为零。布局坐标不代表语义距离。",
              "- 内容复核检查主题与证据摘录，不等于复现论文数值结果或证明其科学结论。", "",
              "## 来源目录", "", "| 标题 | 查询数 | 复核 |", "|---|---:|---|"]
    for uri, source in sources.items():
        title = source["title"].replace("|", " ")
        lines.append(f"| [{title}]({uri}) | {len(source['queries'])} | {reviews.get(uri, {}).get('decision', 'pending')} |")
    (directory / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def check(directory: str | Path) -> dict:
    directory = Path(directory)
    if (directory / "workflow.sqlite3").exists():
        from .workflow import check as active_check
        return active_check(directory)
    summary = export(directory)
    trace = read_json(directory / "trace.json", {"frames": []})
    ledger = read_json(directory / "ledger.json", {})
    frames = trace["frames"]
    errors = []
    from types import SimpleNamespace
    from .ledger import SearchLedger
    try:
        validate_reviews(directory, SimpleNamespace(ledger=SearchLedger.load(directory / "ledger.json")),
                         read_json(directory / "reviews.json", {}))
    except (ValueError, OSError, KeyError) as exc:
        errors.append(f"review grounding invalid: {exc}")
    if not frames or [f["seq"] for f in frames] != list(range(1, len(frames) + 1)):
        errors.append("trace sequence is missing or discontinuous")
    if any(f.get("source_mode") != "real" for f in frames):
        errors.append("synthetic frames mixed into real run")
    if frames and len(frames[-1]["nodes"]) != len(ledger.get("options", {})):
        errors.append("final replay nodes differ from the ledger")
    if summary["requests_used"] > summary["budget"].get("policy", {}).get("request_budget", 0):
        errors.append("request budget exceeded")
    if summary["requests_used"] != len(summary["query_history"]):
        errors.append("processed request count differs from saved batches")
    if any("bing" in hit.get("provider_id", "").lower() for hit in ledger.get("evidence", {}).get("hits", {}).values()):
        errors.append("unexpected Bing route")
    if frames:
        final = frames[-1]
        if {n["id"]: n["status"] for n in final["nodes"]} != ledger.get("status", {}):
            errors.append("final replay statuses differ from the ledger")
        if final.get("evidence_stats") != summary["report"].get("evidence_stats"):
            errors.append("replay and report evidence counts differ")
        if final.get("budget") != summary["budget"]:
            errors.append("replay and checkpoint budgets differ")
    if any(frames[i]["budget"]["requests_used"] > frames[i+1]["budget"]["requests_used"] for i in range(len(frames)-1)):
        errors.append("request counter regressed in replay")
    if set(read_json(directory / "reviews.json", {})) != set(applied_reviews(directory)):
        errors.append("unapplied or modified reviews exist")
    result = {"ok": not errors, "errors": errors, "frames": len(frames), "summary": summary}
    write_json(directory / "audit.json", result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "advance", "export", "check", "pending", "submit", "history", "pause", "resume", "budget", "parameters", "retry", "activate"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--budgets", type=Path)
    parser.add_argument("--action-id")
    parser.add_argument("--target", type=Path)
    parser.add_argument("--response", type=Path)
    parser.add_argument("--parameters", type=Path)
    args = parser.parse_args()
    if args.action == "start":
        result = start(args.directory, read_json(args.config) if args.config else {})
    elif args.action == "pending":
        result = pending_requests(args.directory)
    elif args.action == "submit":
        if not args.action_id or not args.response:
            parser.error("submit requires --action-id and --response")
        from .host_provider import HostSearchMailbox
        from .actions import run_lock
        with run_lock(args.directory):
            HostSearchMailbox(args.directory / "host_actions").submit(args.action_id, read_json(args.response))
        result = {"submitted": args.action_id}
    elif args.action == "history":
        if not (args.directory / "workflow.sqlite3").is_file():
            parser.error("history requires an active workflow")
        from .actions import ActionStore, run_lock
        with run_lock(args.directory):
            store = ActionStore(args.directory)
            try:
                result = {"frames": store.frames()}
            finally:
                store.close()
    elif args.action == "activate":
        if args.target is None:
            parser.error("activate requires --target")
        from .workflow import activate
        result = activate(args.directory, args.target)
    elif args.action in {"pause", "resume", "budget", "parameters", "retry"}:
        if args.action == "retry" and not args.action_id:
            parser.error("retry requires --action-id")
        if args.action == "budget" and not args.budgets:
            parser.error("budget requires --budgets")
        if args.action == "parameters" and not args.parameters:
            parser.error("parameters requires --parameters")
        from .workflow import control
        result = control(args.directory, paused={"pause": True, "resume": False}.get(args.action),
                         budgets=read_json(args.budgets) if args.budgets else None,
                         parameters=read_json(args.parameters) if args.parameters else None,
                         retry_action_id=args.action_id if args.action == "retry" else None)
        if args.action == "resume":
            result = advance(args.directory)
    else:
        result = globals()[args.action](args.directory)
    print(json.dumps(result, ensure_ascii=True, indent=2))
    if args.action == "check" and not result["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
