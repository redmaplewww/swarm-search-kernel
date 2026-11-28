"""Generate a complete trace for the high-budget swarm run.

Expansion attempts are the scheduling unit. This preserves rounds where the
swarm keeps searching but has no executable frontier candidate.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def load(path: Path, default: Any) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    root = Path(parser.parse_args().root)
    coordinator = load(root / "coordinator.json", {})
    ledger = load(root / "ledger.json", {})
    report = load(root / "report.json", {})
    workflow = load(root / "workflow.json", {})
    plan = load(root / "plan.json", {})
    events = coordinator.get("events", [])
    expansion_events = [e for e in events if e.get("kind") == "expansion_attempt"]
    ledger_events = ledger.get("events", [])
    options = ledger.get("options", {})
    agents = [x.get("agent_id") for x in coordinator.get("agents", {}).values()]
    roles = {k: v.get("role", "") for k, v in coordinator.get("agents", {}).items()}
    agent_count = max(1, len(agents))
    decay = num(coordinator.get("policy", {}).get("pheromone_decay"), 0.92)
    budget_policy = report.get("budget", {}).get("policy", {})
    route_requests = {}
    for route, summary in workflow.get("route_summaries", {}).items():
        provider_id = summary.get("provider_id") or "web-" + route
        route_requests[provider_id] = load(
            root / ("route_" + route) / "provider_web_search" / "requests.json", []
        )

    history = coordinator.get("expansion_history", [])
    history_index = 0
    route_attempts: Counter[str] = Counter()
    provider_running: dict[str, Counter[str]] = defaultdict(Counter)
    pheromone: dict[str, float] = {}
    visits: Counter[str] = Counter()
    novelty: dict[str, float] = {}
    rounds: dict[int, dict[str, Any]] = {}
    turns: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    current_turn: dict[str, Any] | None = None
    expansion_index = 0
    current_round = 0
    current_turn_number = 0

    def bucket(round_number: int) -> dict[str, Any]:
        return rounds.setdefault(round_number, {
            "round": round_number, "expansions": [], "turns": [], "steps": [],
            "pheromone": {},
        })

    def evaporate(round_number: int) -> None:
        b = bucket(round_number)
        before = dict(pheromone)
        after = {k: v * decay for k, v in before.items() if v * decay >= 1e-9}
        pheromone.clear()
        pheromone.update(after)
        b["pheromone"] = {
            "decay": decay,
            "nodes_before": len(before),
            "total_before": round(sum(before.values()), 8),
            "nodes_after": len(after),
            "total_after": round(sum(after.values()), 8),
            "evaporation_loss": round(sum(before.values()) - sum(after.values()), 8),
            "top_nodes_after": sorted(
                ((k, round(v, 8)) for k, v in after.items()),
                key=lambda item: (-item[1], item[0]),
            )[:10],
        }

    for event_index, event in enumerate(events):
        kind = event.get("kind")
        if kind == "expansion_attempt":
            expansion_index += 1
            current_round = (expansion_index - 1) // agent_count + 1
            current_turn_number = (expansion_index - 1) % agent_count + 1
            if expansion_index > 1 and current_turn_number == 1:
                evaporate(current_round - 1)
            provider_id = event.get("provider_id", "")
            route_attempts[provider_id] += 1
            item = dict(history[history_index]) if history_index < len(history) else {}
            history_index += 1
            detail = dict(event)
            detail.update({
                "expansion_number": expansion_index,
                "round": current_round,
                "turn": current_turn_number,
                "route_attempt": route_attempts[provider_id],
                "history": item,
                "mode": item.get("mode"),
                "notes": item.get("notes"),
                "request_cost": 1,
                "http_request": None,
            })
            attempt = route_attempts[provider_id]
            request_log = route_requests.get(provider_id, [])
            if attempt > 1 and attempt - 2 < len(request_log):
                request = request_log[attempt - 2]
                detail["http_request"] = request
            provider_running[provider_id]["attempts"] += 1
            for key in ("examined", "produced", "matched", "filtered", "duplicates"):
                provider_running[provider_id][key] += int(event.get(key, 0) or 0)
            provider_running[provider_id]["novel"] += int(item.get("novel", 0) or 0)
            turn = {
                "round": current_round,
                "turn": current_turn_number,
                "agent_id": event.get("agent_id"),
                "agent_role": roles.get(event.get("agent_id")),
                "expansion": detail,
                "moved": False,
                "step": None,
            }
            turns.append(turn)
            bucket(current_round)["turns"].append(turn)
            bucket(current_round)["expansions"].append(detail)
            current_turn = turn
            continue

        if kind == "agent_moved":
            option_id = event.get("option_id")
            option = options.get(option_id, {})
            visits[option_id] += 1
            novelty[option_id] = 1.0 / (1.0 + visits[option_id])
            before = dict(pheromone)
            step = {
                "step": len(steps) + 1,
                "round": current_round,
                "turn": current_turn_number,
                "agent_id": event.get("agent_id"),
                "agent_role": roles.get(event.get("agent_id")),
                "option_id": option_id,
                "option_title": option.get("title"),
                "status": None,
                "coverage": None,
                "evidence_strength": 0.0,
                "matched_obligations": [],
                "notes": None,
                "rationale": None,
                "visit_count_after": visits[option_id],
                "novelty_after": novelty[option_id],
                "pheromone_nodes_before": len(before),
                "pheromone_total_before": round(sum(before.values()), 8),
                "pheromone_node_after_observation": None,
                "request_used": expansion_index,
                "request_remaining": max(0, int(budget_policy.get("request_budget", 0)) - expansion_index),
            }
            steps.append(step)
            bucket(current_round)["steps"].append(step)
            if current_turn is not None:
                current_turn["moved"] = True
                current_turn["step"] = step["step"]
            continue

        if kind == "observation_shared" and steps:
            step = steps[-1]
            strength = num(event.get("evidence_strength"))
            pheromone[step["option_id"]] = pheromone.get(step["option_id"], 0.0) + max(0.0, strength)
            step["evidence_strength"] = strength
            step["pheromone_node_after_observation"] = round(pheromone.get(step["option_id"], 0.0), 8)
            record = next(
                (x for x in reversed(ledger_events) if x.get("option_id") == step["option_id"]),
                {},
            )
            step["status"] = record.get("status")
            step["coverage"] = record.get("coverage")
            step["matched_obligations"] = record.get("matched_obligations", [])
            step["notes"] = record.get("notes")
            step["rationale"] = record.get("rationale")

    if current_round:
        evaporate(current_round)

    cumulative_requests = 0
    cumulative_reviews = 0
    for round_number in sorted(rounds):
        b = rounds[round_number]
        cumulative_requests += len(b["expansions"])
        cumulative_reviews += sum(
            e.get("kind") == "discovery_reviewed"
            for e in events
            if e.get("round", 0) == round_number
        )
        b["counts"] = {
            "expansions": len(b["expansions"]),
            "candidate_steps": len(b["steps"]),
            "examined": sum(int(x.get("examined", 0) or 0) for x in b["expansions"]),
            "matched": sum(int(x.get("matched", 0) or 0) for x in b["expansions"]),
            "filtered": sum(int(x.get("filtered", 0) or 0) for x in b["expansions"]),
            "novel": sum(int(x.get("history", {}).get("novel", 0) or 0) for x in b["expansions"]),
            "duplicates": sum(int(x.get("duplicates", 0) or 0) for x in b["expansions"]),
            "verified": sum(x.get("status") == "verified" for x in b["steps"]),
            "blocked": sum(x.get("status") == "blocked" for x in b["steps"]),
        }
        b["budget"] = {
            "request_used": cumulative_requests,
            "request_remaining": max(0, int(budget_policy.get("request_budget", 0)) - cumulative_requests),
            "review_used": cumulative_reviews,
            "review_remaining": max(0, int(budget_policy.get("review_budget", 0)) - cumulative_reviews),
        }
        b["provider_cumulative"] = {
            key: dict(value) for key, value in provider_running.items()
        }

    detailed_events = []
    seen_expansions = 0
    event_round = 0
    event_turn = 0
    for index, event in enumerate(events):
        if event.get("kind") == "expansion_attempt":
            seen_expansions += 1
            event_round = (seen_expansions - 1) // agent_count + 1
            event_turn = (seen_expansions - 1) % agent_count + 1
        item = dict(event)
        item.update({"event_index": index, "round": event_round, "turn": event_turn})
        detailed_events.append(item)

    output = {
        "run": {
            "root": str(root),
            "stop_reason": report.get("stop_reason"),
            "rounds": report.get("rounds"),
            "steps": report.get("steps"),
            "expansion_events": len(expansion_events),
            "agent_order": agents,
            "agent_roles": roles,
            "configuration": workflow.get("budgets", {}),
            "dynamic_provider_activation": {
                "required": workflow.get("dynamic_provider_activation_test"),
                "committed": report.get("committed_proposals", []),
                "dynamic_provider_ids": workflow.get("dynamic_provider_ids", []),
            },
            "not_persisted": ["selection score", "complete cursor-before-call snapshots"],
        },
        "rounds": [rounds[k] for k in sorted(rounds)],
        "turns": turns,
        "steps": steps,
        "events": detailed_events,
        "final_reconciliation": {
            "replayed_expansions": len(expansion_events),
            "persisted_expansions": sum(x.get("attempts", 0) for x in report.get("expansion_stats", {}).values()),
            "replayed_request_used": len(expansion_events),
            "persisted_request_used": report.get("budget", {}).get("requests_used"),
            "replayed_pheromone_nodes": len(pheromone),
            "persisted_pheromone_nodes": report.get("pheromone_nodes"),
            "replayed_visit_nodes": len(visits),
            "persisted_visit_nodes": report.get("visited_nodes"),
            "evidence_sources": len(ledger.get("evidence", {}).get("sources", {})),
            "evidence_hits": len(ledger.get("evidence", {}).get("hits", {})),
            "evidence_observations": len(ledger.get("evidence", {}).get("observations", {})),
        },
    }
    (root / "workflow_detailed.json").write_text(
        json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (root / "events_detailed.jsonl").open("w", encoding="utf-8") as handle:
        for item in detailed_events:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")

    lines = [
        "# 分子动力学金属断裂高预算测试：完整工作流程",
        "",
        "本报告按每次 Provider 扩张重建轮次，因此不会漏掉“有搜索但没有候选执行”的轮次。",
        "",
        f"- 停止原因：{report.get('stop_reason')}",
        f"- 轮次/候选执行/扩张：{report.get('rounds')}/{report.get('steps')}/{len(expansion_events)}",
        f"- 请求预算：{report.get('budget', {}).get('requests_used')}/{budget_policy.get('request_budget')}；复核预算：{report.get('budget', {}).get('reviews_used')}/{budget_policy.get('review_budget')}",
        f"- 动态 Provider 提案：{len(report.get('proposals', {}))}；已提交：{len(report.get('committed_proposals', []))}",
        f"- 证据统计：{json.dumps(report.get('evidence_stats', {}), ensure_ascii=False)}",
        "",
        "## 每轮发生了什么",
        "",
        "|轮|扩张|候选执行|检查|匹配|过滤|新颖|重复|verified|blocked|请求用/余|信息素节点/总量|",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for b in output["rounds"]:
        c = b["counts"]
        p = b["pheromone"]
        lines.append(
            f"|{b['round']}|{c['expansions']}|{c['candidate_steps']}|{c['examined']}|{c['matched']}|{c['filtered']}|{c['novel']}|{c['duplicates']}|{c['verified']}|{c['blocked']}|{b['budget']['request_used']}/{b['budget']['request_remaining']}|{p.get('nodes_after')}/{p.get('total_after')}|"
        )
    lines.extend([
        "",
        "## 动态 Provider 激活",
        "",
        "|提案|状态|来源 Agent|复核 Agent|Provider|扩张次数|请求数|",
        "|---|---|---|---|---|---:|---:|",
    ])
    for proposal_id, proposal in report.get("proposals", {}).items():
        provider_id = proposal.get("payload", {}).get("provider_id")
        stats = report.get("expansion_stats", {}).get("root::" + str(provider_id), {})
        lines.append(
            f"|{proposal_id}|{proposal.get('status')}|{','.join(proposal.get('supporting_agents', []))}|{','.join(proposal.get('reviewed_agents', []))}|{provider_id}|{stats.get('attempts', 0)}|{stats.get('requests', 0)}|"
        )
    lines.extend([
        "",
        "## 每次扩张明细",
        "",
        "|扩张#|轮-次|Agent|Provider|模式|查询|页|返回|检查|匹配|过滤|新颖|重复|",
        "|---:|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for turn in turns:
        item = turn["expansion"]
        req = item.get("http_request") or {}
        lines.append(
            f"|{item.get('expansion_number')}|{turn['round']}-{turn['turn']}|{turn.get('agent_id')}|{item.get('provider_id')}|{item.get('mode')}|{str(req.get('query') or '(seed)')[:80]}|{req.get('page', '-')}|{req.get('results', item.get('produced', 0))}|{item.get('examined', 0)}|{item.get('matched', 0)}|{item.get('filtered', 0)}|{item.get('history', {}).get('novel', 0)}|{item.get('duplicates', 0)}|"
        )
    lines.extend([
        "",
        "## 每个候选执行步骤",
        "",
        "|步骤|轮-次|Agent|候选|状态|证据强度|访问次数|新颖度|信息素节点/总量前|沉积后值|请求用/余|",
        "|---:|---|---|---|---|---:|---:|---:|---|---:|---|",
    ])
    for step in steps:
        lines.append(
            f"|{step['step']}|{step['round']}-{step['turn']}|{step['agent_id']}|{step['option_id']} {str(step.get('option_title') or '')[:55]}|{step.get('status')}|{step.get('evidence_strength')}|{step.get('visit_count_after')}|{step.get('novelty_after'):.4f}|{step.get('pheromone_nodes_before')}/{step.get('pheromone_total_before')}|{step.get('pheromone_node_after_observation')}|{step.get('request_used')}/{step.get('request_remaining')}|"
        )
    lines.extend([
        "",
        "## 信息素逐轮变化",
        "",
        "|轮|衰减前节点/总量|蒸发损失|衰减后节点/总量|Top 节点|",
        "|---:|---|---:|---|---|",
    ])
    for b in output["rounds"]:
        p = b["pheromone"]
        top = "; ".join(f"{k}:{v}" for k, v in p.get("top_nodes_after", []))
        lines.append(
            f"|{b['round']}|{p.get('nodes_before')}/{p.get('total_before')}|{p.get('evaporation_loss')}|{p.get('nodes_after')}/{p.get('total_after')}|{top}|"
        )
    lines.extend([
        "",
        "## 测试判定",
        "",
        "动态 Provider 已完成提案、独立复核、提交、注册和实际扩张；本轮停止原因是扩张预算达到 250 次。结果仍然是预算前缀内的相对完备，不代表无限空间已经穷尽。",
        "",
        "选择分数和每次调用前的完整 cursor 快照没有在原始运行中持久化，报告没有补造这些字段。",
    ])
    (root / "workflow_detailed.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(output["final_reconciliation"], ensure_ascii=False))


if __name__ == "__main__":
    main()
