"""Budgeted open-world WENO strategy campaign.

This is the computational campaign layer above ``agent_strategy_search``.  It
keeps an unbounded candidate stream, spends cheap numerical evaluations while
exploring, promotes promising candidates to the existing full evaluator, and
records per-round gain, marginal gain, and prefix coverage.  A finite run never
claims global completeness for the open domain.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Tuple

from agent_strategy_search import (
    WENOResult,
    WENOStrategy,
    default_strategy_space,
    evaluate_strategy,
    frontier_probe_strategy,
    linear_advection_metrics,
    square_wave_bounds,
)
from weno_research import SOURCES


@dataclass
class CampaignConfig:
    budget: int = 20_000
    round_batch: int = 8
    promotion_width: int = 2
    plateau_rounds: int = 8
    max_plateau_cycles: int = 80
    checkpoint_every: int = 1
    resume: bool = False
    reference_cfl: float = 0.25
    minimum_improvement: float = 1e-3
    max_rounds: int = 2_500


def literature_probe_strategy(index: int) -> WENOStrategy:
    """Turn the existing literature frontier into executable candidates."""
    source = SOURCES[index % len(SOURCES)]
    title = str(source["title"]).lower()
    if "teno" in title:
        family = "TENO5"
    elif "jiang" in title or "weighted essentially" in title:
        family = "JS"
    elif "mapped" in title or "weno-m" in title:
        family = "MZ"
    else:
        family = "Z"
    component = str(source.get("component", ""))
    scenario = "euler_entropy" if component in {"structure", "applications", "meshes"} else "critical"
    return WENOStrategy(
        family=family,
        epsilon=10.0 ** (-(6 + (index % 8))),
        power=1 + (index % 4),
        cfl=0.08 + 0.02 * (index % 10),
        probe_index=index + 400_000,
        scenario=scenario,
        source_id=str(source["id"]),
    )


def literature_catalog_status() -> List[Dict[str, Any]]:
    """Expose source-to-implementation status without overstating coverage."""
    rows = []
    for index, source in enumerate(SOURCES):
        candidate = literature_probe_strategy(index)
        exact_ids = {"jiang_shu1996", "borges2008"}
        formal_reproduced = str(source["id"]) in exact_ids
        rows.append({
            "source_id": str(source["id"]),
            "title": str(source["title"]),
            "component": str(source.get("component", "")),
            "mapped_family": candidate.family,
            "mapped_scenario": candidate.scenario,
            "computational_adapter": candidate.family in {"JS", "Z", "MZ", "TENO5"},
            "formal_formula_reproduced": formal_reproduced,
            "status": "formal_formula_reproduced" if formal_reproduced else "mapped_candidate_requires_formula_audit",
        })
    return rows


def _quick_evaluate(strategy: WENOStrategy) -> WENOResult:
    """Low-cost real computation used for exploration."""
    started = time.perf_counter()
    e16, l_inf16 = linear_advection_metrics(strategy, 16)
    e32, _ = linear_advection_metrics(strategy, 32)
    order = math.log(max(e16, 1e-300) / max(e32, 1e-300), 2)
    over, under = square_wave_bounds(strategy, n=40)
    objective = (
        math.log10(max(e32, 1e-15))
        + 0.40 * max(0.0, 4.5 - order)
        + 8.0 * (over + under)
        + 0.01 * (time.perf_counter() - started)
    )
    return WENOResult(
        strategy_id=strategy.strategy_id,
        family=strategy.family,
        epsilon=strategy.epsilon,
        power=strategy.power,
        cfl=strategy.cfl,
        l1_n40=e16,
        l1_n80=e32,
        l1_n160=e32,
        observed_order=order,
        linf_n160=l_inf16,
        square_overshoot=over,
        square_undershoot=under,
        runtime_seconds=time.perf_counter() - started,
        objective=objective,
        status="quick",
        scenario=strategy.scenario,
        source_id=strategy.source_id,
    )


def _mutations(parent: WENOStrategy, start: int, width: int) -> List[WENOStrategy]:
    """Generate distinct local probes around an incumbent."""
    out: List[WENOStrategy] = []
    for j in range(width):
        idx = start + j
        eps = max(1e-300, parent.epsilon * (10.0 ** ((j % 3) - 1)))
        cfl = min(0.49, max(0.03, parent.cfl + (0.01 if j % 2 else -0.01)))
        out.append(WENOStrategy(parent.family, eps, parent.power + (j % 2), cfl, probe_index=idx))
    return out


def run_campaign(output_dir: Path, config: CampaignConfig | None = None) -> Dict[str, Any]:
    config = config or CampaignConfig()
    if config.budget <= 0 or config.round_batch <= 0:
        raise ValueError("budget and round_batch must be positive")
    output_dir.mkdir(parents=True, exist_ok=True)

    seed = default_strategy_space()
    queue: List[WENOStrategy] = list(seed)
    generated: Dict[str, WENOStrategy] = {item.strategy_id: item for item in seed}
    quick_results: Dict[str, WENOResult] = {}
    full_results: Dict[str, WENOResult] = {}
    control_results: Dict[str, WENOResult] = {}
    rounds: List[Dict[str, Any]] = []
    best_objective = float("inf")
    stagnant = 0
    budget_used = 0
    frontier_index = 0
    best_full_objective = float("inf")
    route = "parameter_boundary"
    route_cycle = 0
    route_history: List[Dict[str, Any]] = []
    checkpoint_path = output_dir / "campaign_checkpoint.json"
    round_log_path = output_dir / "round_metrics.jsonl"
    if config.resume and round_log_path.exists():
        rounds = [json.loads(line) for line in round_log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    else:
        round_log_path.write_text("", encoding="utf-8")

    if config.resume and checkpoint_path.exists():
        saved = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        generated = {
            item["strategy_id"]: WENOStrategy(**{key: value for key, value in item.items() if key != "strategy_id"})
            for item in saved.get("generated", [])
        }
        queue = [generated[item] for item in saved.get("queue_ids", []) if item in generated]
        quick_results = {
            item["strategy_id"]: WENOResult(**item)
            for item in saved.get("quick_results", [])
        }
        full_results = {
            item["strategy_id"]: WENOResult(**item)
            for item in saved.get("full_results", [])
        }
        control_results = {
            item["strategy_id"]: WENOResult(**item)
            for item in saved.get("control_results", [])
        }
        budget_used = int(saved.get("budget_used", budget_used))
        frontier_index = int(saved.get("frontier_index", frontier_index))
        route = str(saved.get("route", route))
        route_cycle = int(saved.get("route_cycle", route_cycle))
        stagnant = int(saved.get("stagnant_rounds", stagnant))
        best_objective = float(saved.get("best_objective", best_objective))
        best_full_objective = float(saved.get("best_full_objective", best_full_objective))
        route_history = list(saved.get("route_history", []))

    for round_id in range(1, config.max_rounds + 1):
        if budget_used >= config.budget:
            break
        if stagnant >= config.plateau_rounds:
            if route_cycle >= config.max_plateau_cycles:
                break
            route_cycle += 1
            route = (
                "method_family", "stability_axis", "scenario_axis", "shock_axis",
                "positivity_axis", "entropy_axis", "literature_fusion", "fusion_axis",
            )[(route_cycle - 1) % 8]
            epoch = (route_cycle - 1) // 8
            route_history.append({"round": round_id, "from": "plateau", "route": route, "epoch": epoch})
            stagnant = 0
        # Keep a fresh open-world frontier in every round and mix in local
        # mutations of the current best candidate when exploitation is useful.
        if route == "parameter_boundary":
            fresh = [frontier_probe_strategy(frontier_index + i) for i in range(config.round_batch)]
        elif route == "method_family":
            fresh = [literature_probe_strategy(frontier_index + i) for i in range(config.round_batch)]
        elif route == "stability_axis":
            fresh = [WENOStrategy(
                ("TENO5", "Z", "MZ", "JS")[(frontier_index + i) % 4],
                10.0 ** (-(6 + ((frontier_index + i) % 20))),
                1 + ((frontier_index + i) % 4),
                0.02 + 0.02 * ((frontier_index + i) % 20),
                probe_index=frontier_index + i + 200_000,
                scenario=("critical", "burgers", "euler_entropy", "euler_sod")[i % 4],
            ) for i in range(config.round_batch)]
        elif route == "shock_axis":
            fresh = [WENOStrategy(
                ("TENO5", "Z", "MZ", "JS")[(frontier_index + i) % 4],
                10.0 ** (-(7 + ((frontier_index + i) % 10))),
                1 + ((frontier_index + i) % 4),
                0.08 + 0.02 * ((frontier_index + i) % 12),
                probe_index=frontier_index + i + 500_000,
                scenario="euler_sod",
            ) for i in range(config.round_batch)]
        elif route == "positivity_axis":
            fresh = [WENOStrategy(
                ("JS", "Z", "TENO5")[(frontier_index + i) % 3],
                10.0 ** (-(5 + ((frontier_index + i) % 15))),
                1 + ((frontier_index + i) % 4),
                0.06 + 0.015 * ((frontier_index + i) % 15),
                probe_index=frontier_index + i + 600_000,
                scenario="euler_sod",
            ) for i in range(config.round_batch)]
        elif route == "entropy_axis":
            fresh = [WENOStrategy(
                ("Z", "TENO5", "MZ")[(frontier_index + i) % 3],
                10.0 ** (-(6 + ((frontier_index + i) % 16))),
                1 + ((frontier_index + i) % 4),
                0.08 + 0.02 * ((frontier_index + i) % 10),
                probe_index=frontier_index + i + 700_000,
                scenario="euler_entropy",
            ) for i in range(config.round_batch)]
        elif route == "literature_fusion":
            fresh = [literature_probe_strategy(frontier_index + i + len(SOURCES)) for i in range(config.round_batch)]
        else:
            fresh = [WENOStrategy(
                ("TENO5", "Z", "MZ", "JS")[(frontier_index + i) % 4],
                10.0 ** (-(5 + ((frontier_index + i) % 25))),
                1 + ((frontier_index + i) % 4),
                0.10 + 0.01 * ((frontier_index + i) % 30),
                probe_index=frontier_index + i + 300_000,
            ) for i in range(config.round_batch)]
        frontier_index += len(fresh)
        parents = sorted(quick_results.values(), key=lambda item: item.objective)[:2]
        local = _mutations(generated[parents[0].strategy_id], frontier_index, 2) if parents else []
        candidates = []
        for item in fresh + local + queue[: config.round_batch]:
            if item.strategy_id not in generated:
                generated[item.strategy_id] = item
                candidates.append(item)
            if len(candidates) >= config.round_batch:
                break
        queue = queue[config.round_batch:]

        before = best_objective
        round_cost = 0
        improved = 0
        for candidate in candidates:
            if budget_used >= config.budget:
                break
            result = _quick_evaluate(candidate)
            quick_results[candidate.strategy_id] = result
            budget_used += 1
            round_cost += 1
            if result.objective < best_objective - config.minimum_improvement:
                best_objective = result.objective
                improved += 1

        # Promote the strongest quick candidates to the full numerical task.
        promoted = [
            item for item in sorted(quick_results.values(), key=lambda item: item.objective)
            if item.strategy_id not in full_results
        ][: config.promotion_width]
        promoted_this_round = 0
        for quick in promoted:
            if quick.strategy_id in full_results or budget_used + 12 > config.budget:
                continue
            full = evaluate_strategy(generated[quick.strategy_id])
            full_results[quick.strategy_id] = full
            best_full_objective = min(best_full_objective, full.objective)
            promoted_this_round += 1
            budget_used += 12
            round_cost += 12
            if abs(full.cfl - config.reference_cfl) > 1e-12 and budget_used + 12 <= config.budget:
                control_strategy = WENOStrategy(
                    full.family, full.epsilon, full.power, config.reference_cfl,
                    probe_index=generated[quick.strategy_id].probe_index,
                    scenario=full.scenario,
                    source_id=full.source_id,
                )
                control = evaluate_strategy(control_strategy)
                control_results[quick.strategy_id] = control
                budget_used += 12
                round_cost += 12

        gain = max(0.0, before - best_objective) if math.isfinite(before) else 0.0
        marginal = gain / max(1, round_cost)
        stagnant = stagnant + 1 if marginal < config.minimum_improvement else 0
        round_record = {
            "round": round_id,
            "generated": len(candidates),
            "quick_evaluated": len(candidates),
            "promoted_full": promoted_this_round,
            "budget_used": budget_used,
            "budget_remaining": max(0, config.budget - budget_used),
            "best_objective": best_objective,
            "best_full_objective": best_full_objective,
            "gain": gain,
            "marginal_gain_per_cost": marginal,
            "stagnant_rounds": stagnant,
            "open_world": True,
            "route": route,
            "route_cycle": route_cycle,
            "finite_prefix_coverage": len(quick_results) / max(1, len(generated)),
            "global_completeness_confidence": 0.0,
            "saturation_fraction": min(1.0, stagnant / max(1, config.plateau_rounds)),
            "completeness_basis": "open-world prefix only; global infinite-domain completeness is unprovable",
        }
        rounds.append(round_record)
        if round_id % max(1, config.checkpoint_every) == 0:
            with round_log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(round_record, ensure_ascii=False) + "\n")
            checkpoint_path.write_text(json.dumps({
                "round": round_id,
                "budget_used": budget_used,
                "budget_remaining": max(0, config.budget - budget_used),
                "frontier_index": frontier_index,
                "route": route,
                "route_cycle": route_cycle,
                "stagnant_rounds": stagnant,
                "best_objective": best_objective,
                "best_full_objective": best_full_objective,
                "generated_count": len(generated),
                "quick_evaluated_count": len(quick_results),
                "full_evaluated_count": len(full_results),
                "open_world": True,
                "global_complete": False,
                "generated": [{"strategy_id": item.strategy_id, **asdict(item)} for item in generated.values()],
                "queue_ids": [item.strategy_id for item in queue],
                "quick_results": [asdict(item) for item in quick_results.values()],
                "full_results": [asdict(item) for item in full_results.values()],
                "control_results": [asdict(item) for item in control_results.values()],
                "route_history": route_history,
            }, ensure_ascii=False, indent=2), encoding="utf-8")

    ranked = sorted(full_results.values() or quick_results.values(), key=lambda item: item.objective)
    payload = {
        "config": asdict(config),
        "budget_used": budget_used,
        "budget_remaining": max(0, config.budget - budget_used),
        "stop_reason": (
            "budget_exhausted" if budget_used >= config.budget
            else ("plateau_after_route_exploration" if stagnant >= config.plateau_rounds else "max_rounds")
        ),
        "route_history": route_history,
        "unbounded_open_world": True,
        "global_complete": False,
        "generated_count": len(generated),
        "quick_evaluated_count": len(quick_results),
        "full_evaluated_count": len(full_results),
        "reference_cfl": config.reference_cfl,
        "reference_control_count": len(control_results),
        "reference_controls": [asdict(item) for item in control_results.values()],
        "literature_source_count": len(SOURCES),
        "literature_catalog_status": literature_catalog_status(),
        "rounds": rounds,
        "ranking": [asdict(item) for item in ranked[:50]],
        "selected": asdict(ranked[0]) if ranked else None,
        "completeness": {
            "finite_generated_prefix_complete": len(quick_results) == len(generated),
            "finite_prefix_coverage": len(quick_results) / max(1, len(generated)),
            "global_completeness_confidence": 0.0,
            "unexplored_infinite_boundary": True,
            "note": "有限预算只能证明已生成前缀，不可能证明无限策略域全局完备。",
        },
    }
    (output_dir / "campaign_results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "round_metrics.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rounds), encoding="utf-8"
    )
    return payload


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="artifacts/weno_strategy_campaign_20000")
    parser.add_argument("--budget", type=int, default=20_000)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    result = run_campaign(Path(args.output), CampaignConfig(budget=args.budget, resume=args.resume))
    print(json.dumps({key: result[key] for key in ("budget_used", "stop_reason", "generated_count", "selected")}, ensure_ascii=False, indent=2))
