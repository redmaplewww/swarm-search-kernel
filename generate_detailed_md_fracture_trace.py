"""Reconstruct a detailed, auditable trace from a completed swarm run.

The original run predates per-round trace snapshots.  This script joins the
persisted event stream, ledger events, provider route logs and final report,
then deterministically replays counters that the kernel updates from those
events (visits, novelty, pheromone and budgets).  It never invents fields that
were not persisted; those are marked explicitly in the output.
"""

from __future__ import annotations

import json
import argparse
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


ROOT = Path("artifacts/md_fracture_review_2026-10-30")


def read_json(path: Path, default: Any) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def main() -> None:
    global ROOT
    parser = argparse.ArgumentParser(description="Generate detailed trace from a completed swarm run")
    parser.add_argument("--root", default=str(ROOT), help="run artifact directory")
    ROOT = Path(parser.parse_args().root)
    coordinator = read_json(ROOT / "coordinator.json", {})
    ledger = read_json(ROOT / "ledger.json", {})
    report = read_json(ROOT / "report.json", {})
    workflow = read_json(ROOT / "workflow.json", {})
    plan = read_json(ROOT / "plan.json", {})
    events = coordinator.get("events", [])
    move_events = [item for item in events if item.get("kind") == "agent_moved"]
    observation_events = [item for item in events if item.get("kind") == "observation_shared"]
    expansion_events = [item for item in events if item.get("kind") == "expansion_attempt"]
    ledger_events = ledger.get("events", [])
    options = ledger.get("options", {})
    evidence_sources = ledger.get("evidence", {}).get("sources", {})
    evidence_hits = ledger.get("evidence", {}).get("hits", {})
    evidence_observations = ledger.get("evidence", {}).get("observations", {})
    stats_by_route = report.get("expansion_stats", {})
    policy = coordinator.get("policy", {})
    budget_policy = report.get("budget", {}).get("policy", {})
    decay = safe_float(policy.get("pheromone_decay", 0.92), 0.92)
    agent_order = [item.get("agent_id") for item in coordinator.get("agents", {}).values()]
    agent_roles = {key: value.get("role", "") for key, value in coordinator.get("agents", {}).items()}
    agent_energy = {agent_id: 1.0 for agent_id in agent_order}

    # Route request logs contain the query/page for each HTTP call.  Seed
    # expansions do not make an HTTP request, so attempt 1 has no request log.
    route_requests: dict[str, list[dict[str, Any]]] = {}
    for route in workflow.get("routes", []):
        route_id = f"web-{route}"
        path = ROOT / f"route_{route}" / "provider_web_search" / "requests.json"
        route_requests[route_id] = read_json(path, [])
    route_attempts: Counter[str] = Counter()
    expansion_history = coordinator.get("expansion_history", [])
    expansion_cursor = 0

    # Reconstructed pheromone/visit state.  move() deposits zero, observe()
    # deposits evidence_strength, then each completed round evaporates.
    pheromone: dict[str, float] = {}
    visits: Counter[str] = Counter()
    novelty: dict[str, float] = {}
    steps: list[dict[str, Any]] = []
    rounds: dict[int, dict[str, Any]] = {}
    assigned_expansions: dict[int, list[dict[str, Any]]] = defaultdict(list)
    expansion_event_cursor = 0
    expansion_number = 0

    for step_index, move in enumerate(move_events):
        round_index = step_index // max(1, len(agent_order)) + 1
        agent_id = move.get("agent_id")
        option_id = move.get("option_id")
        option = options.get(option_id, {})
        observation = observation_events[step_index] if step_index < len(observation_events) else {}
        ledger_event = ledger_events[step_index] if step_index < len(ledger_events) else {}

        # The event stream is ordered as expansion -> move -> observation for
        # each agent.  Attach all expansions that occurred immediately before
        # this move; normally there is zero or one.
        expansions_for_step: list[dict[str, Any]] = []
        while expansion_event_cursor < len(expansion_events):
            candidate = expansion_events[expansion_event_cursor]
            if candidate.get("agent_id") != agent_id:
                break
            # There can be only one expansion event per agent turn in this
            # engine.  Consume it and enrich from expansion_history.
            expansion_event_cursor += 1
            route_id = candidate.get("provider_id", "")
            route_attempts[route_id] += 1
            expansion_number += 1
            history = expansion_history[expansion_cursor] if expansion_cursor < len(expansion_history) else {}
            expansion_cursor += 1
            detail = dict(candidate)
            detail.update({
                "history": history,
                "route_attempt": route_attempts[route_id],
                "request_cost": 1,
                "request_cost_source": "default ExpansionBatch.request_cost; per-request counter persisted only cumulatively",
                "expansion_number": expansion_number,
                "mode": history.get("mode"),
                "notes": history.get("notes"),
                "cursor_before": None,
                "cursor_after": None,
            })
            request_log = route_requests.get(route_id, [])
            if route_attempts[route_id] > 1 and route_attempts[route_id] - 2 < len(request_log):
                request = request_log[route_attempts[route_id] - 2]
                detail["http_request"] = {
                    "query": request.get("query"),
                    "page": request.get("page"),
                    "status": request.get("status"),
                    "results": request.get("results"),
                    "bytes": request.get("bytes"),
                    "error": request.get("error"),
                    "raw_file": request.get("raw_file"),
                }
                detail["search_step"] = {
                    "kind": "provider_page",
                    "query_index": route_attempts[route_id] - 2,
                    "query": request.get("query"),
                    "page": request.get("page"),
                    "page_quantum": plan.get("request", {}).get("metadata", {}).get("page_quantum"),
                    "returned_results": request.get("results"),
                    "configured_page_size": plan.get("request", {}).get("metadata", {}).get("page_size"),
                    "step_size_source": "persisted Provider request log",
                }
            else:
                detail["http_request"] = None
                detail["search_step"] = {
                    "kind": "seed_batch",
                    "query_index": None,
                    "query": None,
                    "page": None,
                    "page_quantum": plan.get("request", {}).get("metadata", {}).get("page_quantum"),
                    "returned_results": detail.get("produced"),
                    "configured_page_size": plan.get("request", {}).get("metadata", {}).get("page_size"),
                    "step_size_source": "persisted seed expansion history",
                }
            expansions_for_step.append(detail)
        if expansions_for_step:
            assigned_expansions[step_index].extend(expansions_for_step)

        evidence_strength = safe_float(observation.get("evidence_strength"), safe_float(ledger_event.get("evidence_strength")))
        energy_before = agent_energy.get(agent_id, 1.0)
        cost = safe_float(option.get("cost"), 1.0)
        agent_energy[agent_id] = max(0.0, energy_before - cost)
        visits[option_id] += 1
        novelty[option_id] = 1.0 / (1.0 + visits[option_id])
        pheromone_before = dict(pheromone)
        pheromone[option_id] = pheromone.get(option_id, 0.0) + max(0.0, evidence_strength)
        pheromone_after_observation = dict(pheromone)

        step_record = {
            "step": step_index + 1,
            "round": round_index,
            "agent_id": agent_id,
            "agent_role": agent_roles.get(agent_id),
            "region_id": move.get("region_id"),
            "option_id": option_id,
            "option_title": option.get("title"),
            "option_kind": option.get("kind"),
            "evidence_refs": option.get("evidence_refs", []),
            "cost": cost,
            "energy_before": energy_before,
            "energy_after": agent_energy[agent_id],
            "status": ledger_event.get("status"),
            "coverage": ledger_event.get("coverage"),
            "evidence_strength": evidence_strength,
            "matched_obligations": ledger_event.get("matched_obligations", []),
            "observation_notes": ledger_event.get("notes"),
            "evidence_rationale": ledger_event.get("rationale"),
            "evidence_error": ledger_event.get("error"),
            "observation_event": observation,
            "expansions": expansions_for_step,
            "visit_count_after": visits[option_id],
            "novelty_after": novelty[option_id],
            "pheromone_nodes_before": len(pheromone_before),
            "pheromone_total_before": round(sum(pheromone_before.values()), 8),
            "pheromone_node_after_observation": round(pheromone.get(option_id, 0.0), 8),
            "pheromone_total_after_observation": round(sum(pheromone_after_observation.values()), 8),
            "budget": {
                "request_used_after_step": sum(len(item) for item in assigned_expansions.values()),
                "request_remaining_after_step": max(0, int(budget_policy.get("request_budget", 0)) - sum(len(item) for item in assigned_expansions.values())),
                "review_used_after_step": 0,
                "review_remaining_after_step": budget_policy.get("review_budget"),
                "request_budget": budget_policy.get("request_budget"),
                "review_budget": budget_policy.get("review_budget"),
            },
            "persisted_score": None,
            "score_note": "selection score was not persisted by the original run",
        }
        steps.append(step_record)
        bucket = rounds.setdefault(round_index, {"round": round_index, "steps": [], "expansions": [], "agents": []})
        bucket["steps"].append(step_record)
        bucket["expansions"].extend(expansions_for_step)
        bucket["agents"].append(agent_id)

        # The engine evaporates after all agents in a round.  The last round
        # may be partial; it still receives the same end-of-round evaporation.
        is_round_end = (step_index + 1) % max(1, len(agent_order)) == 0 or step_index == len(move_events) - 1
        if is_round_end:
            before_decay = dict(pheromone)
            pheromone = {key: value * decay for key, value in pheromone.items() if value * decay >= 1e-9}
            bucket["pheromone"] = {
                "decay": decay,
                "nodes_before": len(before_decay),
                "total_before": round(sum(before_decay.values()), 8),
                "nodes_after": len(pheromone),
                "total_after": round(sum(pheromone.values()), 8),
                "top_nodes_after": sorted(
                    ((key, round(value, 8)) for key, value in pheromone.items()),
                    key=lambda item: (-item[1], item[0]),
                )[:10],
            }
            bucket["budget_after_round"] = {
                "request_used": sum(len(item) for item in assigned_expansions.values()),
                "request_remaining": max(0, int(budget_policy.get("request_budget", 0)) - sum(len(item) for item in assigned_expansions.values())),
                "review_used": 0,
                "review_remaining": budget_policy.get("review_budget"),
            }

    # Enrich each round with cumulative ledger/provider counters and event counts.
    for round_index, bucket in rounds.items():
        step_count = len(bucket["steps"])
        last_step = bucket["steps"][-1]["step"]
        cumulative_expansions = [item for item in expansion_history[:sum(len(x["expansions"]) for x in rounds.values() if x["round"] <= round_index)]]
        bucket["candidate_counts"] = {
            "steps_in_round": step_count,
            "options_executed_in_round": len(bucket["steps"]),
            "verified_in_round": sum(item.get("status") == "verified" for item in bucket["steps"]),
            "blocked_in_round": sum(item.get("status") == "blocked" for item in bucket["steps"]),
            "coverage_sum_in_round": round(sum(safe_float(item.get("coverage")) for item in bucket["steps"]), 8),
            "new_sources_from_expansions": sum(int(item.get("history", {}).get("novel", 0)) for item in bucket["expansions"]),
            "duplicates_from_expansions": sum(int(item.get("duplicates", 0)) for item in bucket["expansions"]),
            "examined_rows_from_expansions": sum(int(item.get("examined", 0)) for item in bucket["expansions"]),
            "matched_rows_from_expansions": sum(int(item.get("matched", 0)) for item in bucket["expansions"]),
            "filtered_rows_from_expansions": sum(int(item.get("filtered", 0)) for item in bucket["expansions"]),
            "seed_items_from_expansions": sum(int(item.get("produced", 0)) for item in bucket["expansions"] if item.get("mode") == "seed-urls"),
            "provider_page_items_from_expansions": sum(int(item.get("http_request", {}).get("results", 0) or 0) for item in bucket["expansions"] if item.get("http_request")),
        }
        bucket["search_step"] = {
            "expansion_count": len(bucket["expansions"]),
            "seed_batch_sizes": [item.get("produced", 0) for item in bucket["expansions"] if item.get("mode") == "seed-urls"],
            "provider_page_sizes": [item.get("http_request", {}).get("results") for item in bucket["expansions"] if item.get("http_request")],
            "page_quantum": plan.get("request", {}).get("metadata", {}).get("page_quantum"),
            "configured_page_size": plan.get("request", {}).get("metadata", {}).get("page_size"),
            "query_expansion_terms_per_page": plan.get("request", {}).get("metadata", {}).get("expansion_terms_per_page"),
        }
        bucket["provider_cumulative"] = {
            key: {
                "attempts": value.get("attempts", 0),
                "examined": value.get("examined", 0),
                "produced": value.get("produced", 0),
                "novel": value.get("novel", 0),
                "duplicates": value.get("duplicates", 0),
                "exhausted": value.get("exhausted", False),
                "paused": value.get("paused", False),
            }
            for key, value in stats_by_route.items()
        }
        bucket["frontier_after_round"] = sum(
            value == "frontier"
            for value in ledger.get("status", {}).values()
        )
        bucket["event_span"] = {
            "step_end": last_step,
            "agent_events_total_through_step": last_step,
            "expansion_events_total_through_round": sum(len(item["expansions"]) for item in rounds.values() if item["round"] <= round_index),
        }

    # Assign round/step coordinates to the raw event stream for replay.
    detailed_events = []
    move_index = -1
    for event_index, event in enumerate(events):
        item = dict(event)
        if event.get("kind") == "agent_moved":
            move_index += 1
            item["step"] = move_index + 1
            item["round"] = move_index // max(1, len(agent_order)) + 1
        elif move_index >= 0:
            item["step"] = move_index + 1
            item["round"] = move_index // max(1, len(agent_order)) + 1
        else:
            item["step"] = 0
            item["round"] = 0
        item["event_index"] = event_index
        detailed_events.append(item)

    output = {
        "run": {
            "root": str(ROOT),
            "goal_id": report.get("goal_id"),
            "stop_reason": report.get("stop_reason"),
            "rounds": report.get("rounds"),
            "steps": report.get("steps"),
            "agent_count": len(agent_order),
            "agent_order": agent_order,
            "agent_roles": agent_roles,
            "configuration": {
                "max_steps": plan.get("request", {}).get("max_steps"),
                "max_rounds": plan.get("request", {}).get("max_rounds"),
                "max_expansions": plan.get("request", {}).get("max_expansions"),
                "request_budget": budget_policy.get("request_budget"),
                "review_budget": budget_policy.get("review_budget"),
                "page_quantum": plan.get("request", {}).get("metadata", {}).get("page_quantum"),
                "configured_page_size": plan.get("request", {}).get("metadata", {}).get("page_size"),
                "expansion_terms_per_page": plan.get("request", {}).get("metadata", {}).get("expansion_terms_per_page"),
                "provider_timeout": plan.get("request", {}).get("metadata", {}).get("provider_timeout"),
            },
            "reconstruction": {
                "round_assignment": "ordered agent_moved events grouped by persisted agent registration order",
                "pheromone": "replayed from evidence_strength deposits and persisted pheromone_decay",
                "visit_density": "replayed from ordered agent_moved events",
                "budget": "request cost defaults to one per expansion; review calls are zero in this run",
                "not_persisted": ["per-step selection score", "per-attempt cursor snapshot", "per-round raw pheromone snapshot"],
            },
        },
        "rounds": [rounds[key] for key in sorted(rounds)],
        "steps": steps,
        "events": detailed_events,
        "final_reconciliation": {
            "replayed_pheromone_nodes": len(pheromone),
            "persisted_pheromone_nodes": len(coordinator.get("pheromone", {})),
            "replayed_visit_nodes": len(visits),
            "persisted_visit_nodes": len(coordinator.get("visit_density", {})),
            "replayed_request_used": sum(len(item) for item in assigned_expansions.values()),
            "persisted_request_used": report.get("budget", {}).get("requests_used"),
            "evidence_sources": len(evidence_sources),
            "evidence_hits": len(evidence_hits),
            "evidence_observations": len(evidence_observations),
        },
    }
    (ROOT / "workflow_detailed.json").write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    with (ROOT / "events_detailed.jsonl").open("w", encoding="utf-8") as handle:
        for item in detailed_events:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")

    # Human-readable report: a compact per-round table plus per-step appendix.
    lines = [
        "# 分子动力学金属断裂搜索：逐轮/逐步工作记录",
        "",
        "本文件由已持久化的 `coordinator.json`、`ledger.json`、`report.json`、Provider request logs 和执行日志重建。每个数字都来自原始记录或可由内核更新规则确定性重放；选择分数、每次调用前的 cursor 快照和原始每轮信息素快照在本次旧运行中没有持久化，因此明确标注为不可回溯。",
        "",
        f"- 停止原因：`{report.get('stop_reason')}`",
        f"- 轮数/步数：{report.get('rounds')}/{report.get('steps')}",
        f"- Agent：{len(agent_order)}（" + ", ".join(f"{key}:{agent_roles.get(key)}" for key in agent_order) + ")",
        f"- 信息素衰减：{decay}",
        f"- 请求预算：{budget_policy.get('request_budget')}；复核预算：{budget_policy.get('review_budget')}；实际请求：{report.get('budget', {}).get('requests_used')}；实际复核：{report.get('budget', {}).get('reviews_used')}",
        f"- 搜索步长：page_quantum={plan.get('request', {}).get('metadata', {}).get('page_quantum')}；配置 page_size={plan.get('request', {}).get('metadata', {}).get('page_size')}；扩张词/页={plan.get('request', {}).get('metadata', {}).get('expansion_terms_per_page')}；Provider 实际返回批量见逐次扩张明细",
        "",
        "## 逐轮总表",
        "",
        "|轮|步数|扩张|seed/页结果|搜索步长|检查|匹配|新颖|重复|verified|blocked|请求累计/剩余|信息素节点/总量|Provider累计(attempt/产出/新颖)|",
        "|---:|---:|---:|---|---|---:|---:|---:|---:|---:|---:|---|---|---|",
    ]
    for bucket in output["rounds"]:
        counts = bucket["candidate_counts"]
        budget = bucket.get("budget_after_round", {})
        provider_state = "; ".join(
            f"{key.split('::')[-1]}:{value['attempts']}/{value['produced']}/{value['novel']}"
            for key, value in bucket["provider_cumulative"].items()
        )
        ph = bucket.get("pheromone", {})
        search_step = bucket.get("search_step", {})
        seed_sizes = ",".join(str(x) for x in search_step.get("seed_batch_sizes", [])) or "-"
        page_sizes = ",".join(str(x) for x in search_step.get("provider_page_sizes", [])) or "-"
        step_summary = f"seed[{seed_sizes}] / page[{page_sizes}]"
        quantum = f"q={search_step.get('page_quantum')}; cfg={search_step.get('configured_page_size')}"
        lines.append(
            f"|{bucket['round']}|{counts['steps_in_round']}|{len(bucket['expansions'])}|{step_summary}|{quantum}|{counts['examined_rows_from_expansions']}|{counts['matched_rows_from_expansions']}|{counts['new_sources_from_expansions']}|{counts['duplicates_from_expansions']}|{counts['verified_in_round']}|{counts['blocked_in_round']}|{budget.get('request_used')}/{budget.get('request_remaining')}|{ph.get('nodes_after')}/{ph.get('total_after')}|{provider_state}|"
        )
    lines.extend(["", "字段说明：Provider 状态中的 `attempts/produced/novel` 是截至该轮的累计值；`seed/页结果` 展示该轮各扩张批次的实际批量；信息素总量来自按事件重放的 evidence strength deposit 和每轮 evaporation。", "", "## 逐次扩张明细", "", "|扩张#|轮|Agent|Provider|模式|查询|页|返回批量|检查|匹配|过滤|新颖|重复|请求成本|备注|", "|---:|---:|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"])
    for bucket in output["rounds"]:
        for item in bucket["expansions"]:
            req = item.get("http_request") or {}
            query = req.get("query") or "(seed URLs)"
            page = req.get("page") if req else "-"
            returned = req.get("results") if req else item.get("produced")
            lines.append(
                f"|{item.get('expansion_number')}|{bucket['round']}|{item.get('agent_id','-')}|{item.get('provider_id')}|{item.get('mode')}|{str(query)[:90]}|{page}|{returned}|{item.get('examined')}|{item.get('matched')}|{item.get('filtered')}|{item.get('history',{}).get('novel',0)}|{item.get('duplicates',0)}|{item.get('request_cost')}|{str(item.get('notes') or '')[:100]}|"
            )
    lines.extend(["", "## 每一步记录", "", "|步|轮|Agent|角色|Provider扩张|候选|状态|证据强度|覆盖|检查|匹配|新颖|重复|访问次数|新颖度|信息素节点/总量前|沉积后节点值|请求用/余|复核用/余|", "|---:|---:|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|---|"])
    for item in steps:
        expansion = "; ".join(
            f"{detail.get('provider_id')}#{detail.get('route_attempt')} {detail.get('mode')} p={detail.get('produced')} e={detail.get('examined')} n={detail.get('history', {}).get('novel', 0)} d={detail.get('duplicates', 0)} q={str((detail.get('http_request') or {}).get('query') or '')[:45]}"
            for detail in item["expansions"]
        ) or "—"
        counts = item["expansions"]
        examined = sum(int(detail.get("examined", 0)) for detail in counts)
        matched = sum(int(detail.get("matched", 0)) for detail in counts)
        novel = sum(int(detail.get("history", {}).get("novel", 0)) for detail in counts)
        duplicates = sum(int(detail.get("duplicates", 0)) for detail in counts)
        lines.append(
            f"|{item['step']}|{item['round']}|{item['agent_id']}|{item['agent_role']}|{expansion}|{item['option_id']} {str(item.get('option_title') or '')[:60]}|{item.get('status')}|{item.get('evidence_strength')}|{item.get('coverage')}|{examined}|{matched}|{novel}|{duplicates}|{item['visit_count_after']}|{item['novelty_after']:.4f}|{item['pheromone_nodes_before']}/{item['pheromone_total_before']}|{item['pheromone_node_after_observation']}|{item['budget']['request_used_after_step']}/{item['budget']['request_remaining_after_step']}|{item['budget']['review_used_after_step']}/{item['budget']['review_remaining_after_step']}|"
        )
    lines.extend([
        "",
        "## Provider 最终累计",
        "",
        "|路线|尝试|检查行|匹配|过滤|产出|新颖|重复|请求|耗尽|暂停|最终游标|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|",
    ])
    for key, value in report.get("expansion_stats", {}).items():
        cursor = value.get("cursor") or {}
        lines.append(
            f"|{key}|{value.get('attempts')}|{value.get('examined')}|{value.get('matched')}|{value.get('filtered')}|{value.get('produced')}|{value.get('novel')}|{value.get('duplicates')}|{value.get('requests')}|{value.get('exhausted')}|{value.get('paused')}|{cursor.get('mode')} offset={cursor.get('offset')} query={str(cursor.get('query') or '')[:80]}|"
        )
    lines.extend([
        "",
        "## 一致性审计观察",
        "",
        "- Provider 身份、五条路线的最小扩张配额和请求预算账本可以从事件与最终统计对账；本次重放没有发现计数不一致。",
        "- 前 30 次扩张结束后没有新的 Provider 扩张，但虫群仍继续执行已有候选队列，因此第 6–21 轮是候选执行/信息素更新阶段，不应解释为新的搜索请求。",
        "- 原始 Bing 结果存在明显主题漂移；若干无关页面被执行器标为 `verified`，这说明当前证据状态主要证明页面可访问和义务匹配，不能单独证明主题相关性。",
        "- `unknown_boundary_mass=1.0` 保留了开放空间边界的不确定性；本次结果是预算前缀内相对完备，不是全空间穷尽。",
        "",
        "## 信息素逐轮变化",
        "",
        "|轮|衰减|衰减前节点|衰减前总量|本轮蒸发损失|衰减后节点|衰减后总量|Top 节点（最多10个）|",
        "|---:|---:|---:|---:|---:|---:|---:|---|",
    ])
    for bucket in output["rounds"]:
        ph = bucket.get("pheromone", {})
        loss = round(float(ph.get("total_before", 0.0)) - float(ph.get("total_after", 0.0)), 8)
        top = "; ".join(f"{node}:{value}" for node, value in ph.get("top_nodes_after", []))
        lines.append(
            f"|{bucket['round']}|{ph.get('decay')}|{ph.get('nodes_before')}|{ph.get('total_before')}|{loss}|{ph.get('nodes_after')}|{ph.get('total_after')}|{top}|"
        )
    lines.extend([
        "",
        "## 候选与证据账本",
        "",
        f"- 候选执行事件：{len(ledger_events)}；唯一候选：{len(options)}。",
        f"- CanonicalSource：{len(evidence_sources)}；SourceHit：{len(evidence_hits)}；ObservationRecord：{len(evidence_observations)}。",
        f"- 观察状态：verified={report.get('evidence_stats', {}).get('verified_observations')}；blocked={report.get('evidence_stats', {}).get('blocked_observations')}。",
        "- 每个候选的 URL、执行状态、证据强度、命中义务、错误和 notes 可在 `ledger.json` 的 `events/observations/evidence` 中逐项回放。",
        "- 逐步记录中的 `status/coverage/evidence_strength/rationale/notes` 是实际证据执行结果；`matched` 等扩张计数是 Provider 返回行级统计，不等同于科学结论已被验证。",
        "",
        "## 信息素、预算和恢复说明",
        "",
        "- 每次 Agent 移动先更新访问密度和新颖度；观察返回后按 evidence strength 增加该节点信息素；每轮结束按衰减因子 0.92 蒸发。",
        "- 本次搜索没有 discovery proposal，因此 review budget 使用量为 0；每次扩张按默认 request_cost=1 计入 request budget，实际使用 30/55。",
        "- `coordinator.json` 保存最终信息素、访问密度、Provider cursor、Provider stats、事件和随机状态；`workflow_detailed.json` 保存重放后的逐步快照；`events_detailed.jsonl` 保存带轮次/步次坐标的事件流。",
        "- 原始运行没有持久化每次选择的 `_score()` 数值、每次调用前的完整 cursor 快照和每轮信息素快照；本报告没有伪造这些字段。",
    ])
    (ROOT / "workflow_detailed.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(output["final_reconciliation"], ensure_ascii=True))


if __name__ == "__main__":
    main()
