"""Agent-level strategy search with a reproducible WENO numerical task.

This module is an adapter layer.  It imports the existing search kernel but
does not change its search-domain implementation.  A strategy is an explicit
combination of WENO weight family, epsilon, nonlinear exponent and CFL.  The
executor runs a real scalar linear-advection experiment and returns measured
metrics to the swarm engine.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping

import numpy as np

from search_domain import (
    AgentState,
    CandidateBatch,
    DomainComponent,
    Observation,
    Option,
    SearchLedger,
    SwarmCoordinator,
    SwarmSearchEngine,
    vectorize_goal,
)


@dataclass(frozen=True)
class WENOStrategy:
    family: str
    epsilon: float
    power: int
    cfl: float

    @property
    def strategy_id(self) -> str:
        eps = f"{self.epsilon:.0e}".replace("+", "")
        return f"{self.family}-eps{eps}-p{self.power}-cfl{self.cfl:.2f}"


@dataclass
class WENOResult:
    strategy_id: str
    family: str
    epsilon: float
    power: int
    cfl: float
    l1_n40: float
    l1_n80: float
    l1_n160: float
    observed_order: float
    linf_n160: float
    square_overshoot: float
    square_undershoot: float
    runtime_seconds: float
    objective: float
    status: str = "computed"


def _periodic_reconstruction(u: np.ndarray, family: str, epsilon: float, power: int) -> np.ndarray:
    """Positive-speed fifth-order WENO reconstruction at i+1/2."""
    n = len(u)
    out = np.empty(n, dtype=float)
    for i in range(n):
        v = np.array([u[(i + k) % n] for k in (-2, -1, 0, 1, 2)], dtype=float)
        q0 = (2 * v[0] - 7 * v[1] + 11 * v[2]) / 6
        q1 = (-v[1] + 5 * v[2] + 2 * v[3]) / 6
        q2 = (2 * v[2] + 5 * v[3] - v[4]) / 6
        b0 = 13 / 12 * (v[0] - 2 * v[1] + v[2]) ** 2 + 1 / 4 * (v[0] - 4 * v[1] + 3 * v[2]) ** 2
        b1 = 13 / 12 * (v[1] - 2 * v[2] + v[3]) ** 2 + 1 / 4 * (v[1] - v[3]) ** 2
        b2 = 13 / 12 * (v[2] - 2 * v[3] + v[4]) ** 2 + 1 / 4 * (3 * v[2] - 4 * v[3] + v[4]) ** 2
        beta = np.array([b0, b1, b2])
        d = np.array([0.1, 0.6, 0.3])
        if family == "JS":
            alpha = d / (epsilon + beta) ** power
        elif family == "Z":
            tau = abs(b0 - b2)
            alpha = d * (1 + (tau / (epsilon + beta)) ** power)
        elif family == "MZ":
            tau = abs(b0 - b2)
            raw = d * (1 + (tau / (epsilon + beta)) ** power)
            omega = raw / raw.sum()
            mapped = omega * (d + d * (1 - d) * (1 - omega / d) ** 2)
            alpha = mapped
        else:
            raise ValueError(f"unknown WENO family: {family}")
        w = alpha / alpha.sum()
        out[i] = w[0] * q0 + w[1] * q1 + w[2] * q2
    return out


def _rhs(u: np.ndarray, dx: float, family: str, epsilon: float, power: int) -> np.ndarray:
    flux = _periodic_reconstruction(u, family, epsilon, power)
    return -(flux - np.roll(flux, 1)) / dx


def linear_advection_metrics(strategy: WENOStrategy, n: int) -> tuple[float, float]:
    x = (np.arange(n) + 0.5) / n
    dx = 1.0 / n
    u = np.sin(2 * np.pi * x)
    initial = u.copy()
    t = 0.0
    dt = strategy.cfl * dx
    while t < 1.0 - 1e-14:
        h = min(dt, 1.0 - t)
        k1 = _rhs(u, dx, strategy.family, strategy.epsilon, strategy.power)
        u1 = u + h * k1
        k2 = _rhs(u1, dx, strategy.family, strategy.epsilon, strategy.power)
        u2 = 0.75 * u + 0.25 * (u1 + h * k2)
        k3 = _rhs(u2, dx, strategy.family, strategy.epsilon, strategy.power)
        u = (u + 2 * (u2 + h * k3)) / 3
        t += h
    error = np.abs(u - initial)
    return float(np.mean(error)), float(np.max(error))


def linear_advection_error(strategy: WENOStrategy, n: int) -> float:
    """Compatibility helper returning the L1 error only."""
    return linear_advection_metrics(strategy, n)[0]


def square_wave_bounds(strategy: WENOStrategy, n: int = 160) -> tuple[float, float]:
    x = (np.arange(n) + 0.5) / n
    dx = 1.0 / n
    u = np.where((x > 0.25) & (x < 0.75), 1.0, 0.0)
    t = 0.25
    dt = strategy.cfl * dx
    elapsed = 0.0
    while elapsed < t - 1e-14:
        h = min(dt, t - elapsed)
        k1 = _rhs(u, dx, strategy.family, strategy.epsilon, strategy.power)
        u1 = u + h * k1
        k2 = _rhs(u1, dx, strategy.family, strategy.epsilon, strategy.power)
        u2 = 0.75 * u + 0.25 * (u1 + h * k2)
        k3 = _rhs(u2, dx, strategy.family, strategy.epsilon, strategy.power)
        u = (u + 2 * (u2 + h * k3)) / 3
        elapsed += h
    return float(max(0.0, float(u.max()) - 1.0)), float(max(0.0, -float(u.min())))


def evaluate_strategy(strategy: WENOStrategy) -> WENOResult:
    started = time.perf_counter()
    e40, _ = linear_advection_metrics(strategy, 40)
    e80, _ = linear_advection_metrics(strategy, 80)
    e160, linf160 = linear_advection_metrics(strategy, 160)
    order = math.log(max(e40, 1e-300) / max(e80, 1e-300), 2)
    overshoot, undershoot = square_wave_bounds(strategy)
    # Lower is better.  Accuracy has priority; oscillation and cost are tie
    # breakers so the selected policy is useful beyond one smooth test.
    objective = (
        math.log10(max(e160, 1e-15))
        + 0.40 * max(0.0, 4.5 - order)
        + 8.0 * (overshoot + undershoot)
        + 0.01 * (time.perf_counter() - started)
    )
    return WENOResult(
        strategy_id=strategy.strategy_id, family=strategy.family,
        epsilon=strategy.epsilon, power=strategy.power, cfl=strategy.cfl,
        l1_n40=e40, l1_n80=e80, l1_n160=e160, observed_order=order,
        linf_n160=linf160, square_overshoot=overshoot,
        square_undershoot=undershoot,
        runtime_seconds=time.perf_counter() - started, objective=objective,
    )


def default_strategy_space() -> List[WENOStrategy]:
    return [
        WENOStrategy(family, epsilon, power, cfl)
        for family in ("JS", "Z", "MZ")
        for epsilon in (1e-6, 1e-12)
        for power in (1, 2)
        for cfl in (0.25, 0.45)
    ]


def run_agent_strategy_search(output_dir: Path, strategies: Iterable[WENOStrategy] | None = None) -> Dict[str, Any]:
    strategies = list(strategies or default_strategy_space())
    output_dir.mkdir(parents=True, exist_ok=True)
    by_id = {item.strategy_id: item for item in strategies}
    results: Dict[str, WENOResult] = {}
    goal = vectorize_goal(
        "select a high precision robust WENO strategy",
        ["strategy search complete"],
        {"open_world": False, "bridge_required": False},
        root_component="weno-strategy",
    )
    ledger = SearchLedger(goal, [DomainComponent("weno-strategy", "WENO strategy space", bounded=True)])
    coordinator = SwarmCoordinator(ledger, [AgentState("strategy-scout", role="auditor", exploration_rate=0.8)], seed=11)

    def generator(component: DomainComponent, start: int, count: int) -> CandidateBatch:
        batch = strategies[start:start + count]
        options = [Option(
            option_id=item.strategy_id, component_id=component.component_id,
            title=item.strategy_id, vector={"accuracy": 1.0 if item.family != "JS" else 0.8,
                                             "robustness": 1.0 if item.family in {"Z", "MZ"} else 0.7},
            expected_gain=1.0 if item.family in {"Z", "MZ"} else 0.8,
            uncertainty=0.8, cost=1.0, risk=0.1,
        ) for item in batch]
        return CandidateBatch(options, exhausted=start + len(batch) >= len(strategies))

    def executor(option: Option, _goal: Any) -> Observation:
        result = evaluate_strategy(by_id[option.option_id])
        results[option.option_id] = result
        return Observation(True, [], 0.95, notes=json.dumps(asdict(result), sort_keys=True), evidence_refs=[option.option_id])

    report = SwarmSearchEngine(
        ledger, {"weno-strategy": generator}, executor, coordinator,
        max_rounds=len(strategies) + 4, max_steps=len(strategies),
    ).run()
    ranked = sorted(results.values(), key=lambda item: item.objective)
    payload = {
        "task": "Agent strategy search for high-precision WENO",
        "strategy_count": len(strategies), "evaluated_count": len(results),
        "search_report": report.to_dict(),
        "ranking": [asdict(item) for item in ranked],
        "selected": asdict(ranked[0]) if ranked else None,
        "selection_rule": "minimize log10(L1_n160) + order penalty + shock oscillation penalty + small runtime penalty",
    }
    (output_dir / "strategy_search_results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="artifacts/agent_strategy_weno")
    args = parser.parse_args()
    result = run_agent_strategy_search(Path(args.output))
    print(json.dumps({"evaluated_count": result["evaluated_count"], "selected": result["selected"],
                      "stop_reason": result["search_report"]["stop_reason"]}, indent=2))
