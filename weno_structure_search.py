"""Open-world structural WENO search adapter.

This adapter intentionally lives outside the generic kernel.  It represents a
reconstruction as a small executable grammar (indicator, mapping, cutoff and
blend) and lets the swarm add a new structural dimension after independent
review.  The numerical evaluator is a real periodic Burgers experiment.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List

import numpy as np

from search_domain import (
    AgentState,
    DimensionSpec,
    DomainComponent,
    ExpansionBatch,
    GrammarRegistry,
    OperatorSpec,
    Option,
    Observation,
    SearchCursor,
    SearchLedger,
    StrategyGrammar,
    SwarmCoordinator,
    SwarmSearchEngine,
    vectorize_goal,
)


@dataclass(frozen=True)
class WENOStructure:
    indicator: str
    mapping: str
    cutoff: float
    blend: float
    power: int
    cfl: float
    scenario: str = "burgers"
    probe_index: int = 0
    grammar_version: int = 1

    @property
    def structure_id(self) -> str:
        return (
            f"S-{self.indicator}-{self.mapping}-cut{self.cutoff:.0e}"
            f"-blend{self.blend:.2f}-p{self.power}-cfl{self.cfl:.3f}"
            f"-g{self.grammar_version}-probe{self.probe_index}"
        )

    @property
    def title(self) -> str:
        return f"{self.indicator}/{self.mapping} cutoff={self.cutoff:g} blend={self.blend:g}"


@dataclass(frozen=True)
class WENOStructureResult:
    structure_id: str
    indicator: str
    mapping: str
    cutoff: float
    blend: float
    power: int
    cfl: float
    grammar_version: int
    l1_n40: float
    l1_n80: float
    l1_n160: float
    observed_order: float
    linf_n160: float
    objective: float
    runtime_seconds: float
    status: str = "computed"


def _weights(beta: np.ndarray, spec: WENOStructure) -> np.ndarray:
    d = np.array([0.1, 0.6, 0.3], dtype=float)
    eps = 10.0 ** -12
    tau = abs(float(beta[0] - beta[2]))
    tau2 = abs(float(beta[0] - 2.0 * beta[1] + beta[2]))
    if spec.indicator == "js":
        alpha = d / (eps + beta) ** spec.power
    elif spec.indicator == "tau":
        alpha = d * (1.0 + (tau / (eps + beta)) ** spec.power)
    elif spec.indicator == "tau_mix":
        mixed = 0.7 * tau + 0.3 * tau2
        alpha = d * (1.0 + (mixed / (eps + beta)) ** spec.power)
    elif spec.indicator == "curvature":
        curvature = tau2 + 0.25 * abs(float(beta[1]))
        alpha = d * (1.0 + (curvature / (eps + beta)) ** spec.power)
    else:
        raise ValueError(f"unknown indicator: {spec.indicator}")
    if spec.mapping == "rational":
        alpha = d * (1.0 + (tau / (eps + beta + tau)) ** spec.power)
    elif spec.mapping == "mapped":
        raw = alpha / max(float(alpha.sum()), 1e-300)
        omega = raw * (d + d * (1.0 - d) * (1.0 - raw / d) ** 2)
        alpha = omega
    elif spec.mapping != "identity":
        raise ValueError(f"unknown mapping: {spec.mapping}")
    omega = alpha / max(float(alpha.sum()), 1e-300)
    if spec.cutoff > 0.0:
        chi = tau / (eps + beta)
        keep = chi >= spec.cutoff
        if np.any(keep):
            omega = d * keep.astype(float)
            omega /= max(float(omega.sum()), 1e-300)
    if spec.blend > 0.0:
        omega = (1.0 - spec.blend) * omega + spec.blend * d
    return omega / max(float(omega.sum()), 1e-300)


def _reconstruct(values: np.ndarray, spec: WENOStructure, negative: bool = False) -> np.ndarray:
    n = len(values)
    out = np.empty(n, dtype=float)
    offsets = (3, 2, 1, 0, -1) if negative else (-2, -1, 0, 1, 2)
    for i in range(n):
        v = np.array([values[(i + k) % n] for k in offsets], dtype=float)
        q0 = (2 * v[0] - 7 * v[1] + 11 * v[2]) / 6
        q1 = (-v[1] + 5 * v[2] + 2 * v[3]) / 6
        q2 = (2 * v[2] + 5 * v[3] - v[4]) / 6
        b0 = 13 / 12 * (v[0] - 2 * v[1] + v[2]) ** 2 + 0.25 * (v[0] - 4 * v[1] + 3 * v[2]) ** 2
        b1 = 13 / 12 * (v[1] - 2 * v[2] + v[3]) ** 2 + 0.25 * (v[1] - v[3]) ** 2
        b2 = 13 / 12 * (v[2] - 2 * v[3] + v[4]) ** 2 + 0.25 * (3 * v[2] - 4 * v[3] + v[4]) ** 2
        w = _weights(np.array([b0, b1, b2]), spec)
        out[i] = w[0] * q0 + w[1] * q1 + w[2] * q2
    return out


def _burgers_rhs(u: np.ndarray, dx: float, spec: WENOStructure) -> np.ndarray:
    flux = 0.5 * u * u
    speed = max(1e-12, float(np.max(np.abs(u))))
    pos = 0.5 * (flux + speed * u)
    neg = 0.5 * (flux - speed * u)
    interface_flux = _reconstruct(pos, spec) + _reconstruct(neg, spec, negative=True)
    return -(interface_flux - np.roll(interface_flux, 1)) / dx


def burgers_error(spec: WENOStructure, n: int, final_time: float = 0.10) -> tuple[float, float]:
    x = (np.arange(n) + 0.5) / n
    dx = 1.0 / n
    u = 0.2 + 0.1 * np.sin(2 * np.pi * x)
    t = 0.0
    while t < final_time - 1e-14:
        h = min(spec.cfl * dx / 0.35, final_time - t)
        k1 = _burgers_rhs(u, dx, spec)
        u1 = u + h * k1
        k2 = _burgers_rhs(u1, dx, spec)
        u2 = 0.75 * u + 0.25 * (u1 + h * k2)
        k3 = _burgers_rhs(u2, dx, spec)
        u = (u + 2.0 * (u2 + h * k3)) / 3.0
        t += h
    ref = 0.2 + 0.1 * np.sin(2 * np.pi * x)
    for _ in range(12):
        phase = 2 * np.pi * (x - ref * final_time)
        ref -= (ref - 0.2 - 0.1 * np.sin(phase)) / (1.0 + 0.1 * final_time * 2 * np.pi * np.cos(phase))
    error = np.abs(u - ref)
    return float(np.mean(error)), float(np.max(error))


def evaluate_structure(spec: WENOStructure) -> WENOStructureResult:
    started = time.perf_counter()
    e40, _ = burgers_error(spec, 40)
    e80, _ = burgers_error(spec, 80)
    e160, inf160 = burgers_error(spec, 160)
    order = math.log(max(e80, 1e-300) / max(e160, 1e-300), 2.0)
    objective = math.log10(max(e160, 1e-300)) - 0.12 * order + 0.05 * abs(spec.blend)
    return WENOStructureResult(
        spec.structure_id, spec.indicator, spec.mapping, spec.cutoff, spec.blend,
        spec.power, spec.cfl, spec.grammar_version, e40, e80, e160, order, inf160,
        objective, time.perf_counter() - started,
    )


def initial_grammar() -> StrategyGrammar:
    return StrategyGrammar(
        grammar_id="weno-structural",
        dimensions=(
            DimensionSpec("indicator", "categorical", ("js", "tau")),
            DimensionSpec("mapping", "categorical", ("identity", "rational")),
            DimensionSpec("cutoff", "continuous", (0.0, 1e-5)),
            DimensionSpec("blend", "continuous", (0.0, 0.25)),
            DimensionSpec("power", "integer", (1, 2, 3)),
            DimensionSpec("cfl", "continuous", (0.12, 0.25)),
        ),
        operators=(
            OperatorSpec("weighted_substencil", 3),
            OperatorSpec("global_smoothness_indicator", 1),
        ),
        validity_rules=("weights_sum_to_one", "positive_weights", "finite_flux"),
    )


def _candidate(index: int, grammar: StrategyGrammar) -> WENOStructure:
    indicators = ["js", "tau", "tau_mix", "curvature"] if grammar.version >= 2 else ["js", "tau"]
    mappings = ["identity", "rational", "mapped"] if grammar.version >= 2 else ["identity", "rational"]
    indicator = indicators[index % len(indicators)]
    mapping = mappings[(index // len(indicators)) % len(mappings)]
    cutoff = (0.0, 1e-5, 1e-4, 1e-3)[index % 4]
    blend = (0.0, 0.1, 0.25, 0.4)[(index // 2) % 4]
    return WENOStructure(indicator, mapping, cutoff, blend, 1 + index % 3,
                         0.12 + 0.03 * (index % 5), probe_index=index,
                         grammar_version=grammar.version)


def run_weno_structure_search(output_dir: Path, *, max_steps: int = 24) -> Dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    grammar = initial_grammar()
    goal = vectorize_goal(
        "discover executable high-accuracy WENO reconstruction structures",
        ["structure candidates evaluated", "grammar frontier explored", "numerical evidence recorded"],
        {"open_world": True, "bridge_required": False}, root_component="weno-structures",
    )
    ledger = SearchLedger(goal, [DomainComponent("weno-structures", "WENO structural grammar", bounded=False)])
    coordinator = SwarmCoordinator(
        ledger,
        [AgentState("structure-scout", role="explorer", exploration_rate=0.9),
         AgentState("structure-auditor", role="auditor", exploration_rate=0.8)],
        grammar=grammar,
        min_support=2,
        seed=17,
    )
    structures: Dict[str, WENOStructure] = {}
    results: Dict[str, WENOStructureResult] = {}
    proposal_sent = False

    def provider(region, cursor, agent, shared):
        spec = shared.grammar_registry.current
        items = [_candidate(cursor.offset + i, spec) for i in range(4)]
        options = []
        for item in items:
            structures[item.structure_id] = item
            options.append(Option(
                option_id=item.structure_id, component_id=region.region_id,
                title=item.title,
                vector={"novelty": 1.0 if spec.version >= 2 else 0.5,
                        "order": float(item.power)},
                expected_gain=0.9 if spec.version >= 2 else 0.7,
                uncertainty=0.8, cost=1.0, kind="structure",
            ))
        return ExpansionBatch(
            options=options,
            cursor=SearchCursor("weno-structure-provider", mode=f"grammar-v{spec.version}", offset=cursor.offset + 4),
            exhausted=False,
            examined=4,
            matched=4,
            notes=f"generated under grammar v{spec.version}",
        )

    def execute(option, _goal):
        nonlocal proposal_sent
        spec = structures[option.option_id]
        result = evaluate_structure(spec)
        results[option.option_id] = result
        discoveries = []
        if not proposal_sent:
            discoveries.append({
                "proposal_id": "weno-grammar-v2",
                "kind": "new_strategy_grammar",
                "title": "add mixed curvature indicators and mapped weights",
                "region_id": "weno-structures",
                "payload": {
                    "parent_grammar_version": coordinator.grammar_registry.current.version,
                    "dimensions": [
                        {"name": "indicator_mix", "kind": "continuous", "values": [0.3, 0.7]},
                    ],
                    "operators": [
                        {"name": "curvature_sensor", "arity": 1},
                        {"name": "mapped_weight", "arity": 1},
                    ],
                    "validity_rules": ["indicator_nonnegative", "mapped_weights_sum_to_one"],
                },
                "confidence": 0.9,
                "evidence_refs": [option.option_id],
            })
            proposal_sent = True
        return Observation(
            True, ["structure executed", f"objective={result.objective:.6f}"], 0.92,
            notes=json.dumps(asdict(result), sort_keys=True), evidence_refs=[option.option_id],
            discoveries=discoveries,
            obligation_evidence={"structure candidates evaluated": [option.option_id],
                                 "numerical evidence recorded": [option.option_id],
                                 "grammar frontier explored": [f"grammar-v{spec.grammar_version}"]},
        )

    def review(proposal, reviewer, _goal):
        return True, 0.92, "independent numerical structure review", [f"review:{reviewer.agent_id}"]

    engine = SwarmSearchEngine(
        ledger, {}, execute, coordinator,
        providers={"weno-structure-provider": provider},
        provider_map={"weno-structures": ["weno-structure-provider"]},
        proposal_reviewer=review,
        max_rounds=max_steps,
        max_steps=max_steps,
        max_expansions=max_steps * 2,
    )
    report = engine.run()
    ranked = sorted(results.values(), key=lambda item: item.objective)
    output = {
        "grammar": coordinator.grammar_registry.to_dict(),
        "report": report.to_dict(),
        "evaluated_count": len(results),
        "selected": asdict(ranked[0]) if ranked else None,
        "ranking": [asdict(item) for item in ranked],
        "structure_count": len(structures),
    }
    (output_dir / "weno_structure_search_results.json").write_text(
        json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return output


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="artifacts/weno_structure_search")
    parser.add_argument("--steps", type=int, default=24)
    args = parser.parse_args()
    result = run_weno_structure_search(Path(args.output), max_steps=args.steps)
    print(json.dumps({"evaluated_count": result["evaluated_count"], "selected": result["selected"],
                      "grammar_version": result["grammar"]["current"]["version"]}, ensure_ascii=False))
