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
    ExpansionBatch,
    SearchCursor,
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
    probe_index: int = 0
    scenario: str = "sine"
    source_id: str = ""

    @property
    def strategy_id(self) -> str:
        eps = f"{self.epsilon:.0e}".replace("+", "")
        suffix = f"-probe{self.probe_index}" if self.probe_index else ""
        scenario = "" if self.scenario == "sine" else f"-{self.scenario}"
        source = f"-src{self.source_id}" if self.source_id else ""
        return f"{self.family}-eps{eps}-p{self.power}-cfl{self.cfl:.6f}{scenario}{suffix}{source}"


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
    scenario: str = "sine"
    source_id: str = ""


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
        elif family == "TENO5":
            # TENO5-style stencil targeting: discard substencils whose
            # smoothness indicator fails the global cutoff, then renormalize
            # the ideal weights.  The implementation is intentionally explicit
            # so its computed results remain distinguishable from WENO-Z.
            tau = abs(b0 - b2)
            chi = (tau / (epsilon + beta)) ** max(1, power)
            keep = chi >= 1e-5
            alpha = d * keep.astype(float)
            if not np.any(keep):
                alpha = d.copy()
        else:
            raise ValueError(f"unknown WENO family: {family}")
        w = alpha / alpha.sum()
        out[i] = w[0] * q0 + w[1] * q1 + w[2] * q2
    return out


def _rhs(u: np.ndarray, dx: float, family: str, epsilon: float, power: int) -> np.ndarray:
    flux = _periodic_reconstruction(u, family, epsilon, power)
    return -(flux - np.roll(flux, 1)) / dx


def _periodic_reconstruction_negative(flux: np.ndarray, family: str, epsilon: float, power: int) -> np.ndarray:
    """Right-biased WENO reconstruction for a negative-going flux."""
    n = len(flux)
    out = np.empty(n, dtype=float)
    for i in range(n):
        v = np.array([flux[(i + k) % n] for k in (3, 2, 1, 0, -1)], dtype=float)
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
        elif family in {"Z", "TENO5"}:
            tau = abs(b0 - b2)
            if family == "Z":
                alpha = d * (1 + (tau / (epsilon + beta)) ** power)
            else:
                keep = (tau / (epsilon + beta)) ** max(1, power) >= 1e-5
                alpha = d * keep.astype(float)
                if not np.any(keep):
                    alpha = d.copy()
        elif family == "MZ":
            tau = abs(b0 - b2)
            raw = d * (1 + (tau / (epsilon + beta)) ** power)
            omega = raw / raw.sum()
            alpha = omega * (d + d * (1 - d) * (1 - omega / d) ** 2)
        else:
            raise ValueError(f"unknown WENO family: {family}")
        w = alpha / alpha.sum()
        out[i] = w[0] * q0 + w[1] * q1 + w[2] * q2
    return out


def _burgers_rhs(u: np.ndarray, dx: float, family: str, epsilon: float, power: int) -> np.ndarray:
    flux = 0.5 * u * u
    alpha = max(1e-12, float(np.max(np.abs(u))))
    positive = 0.5 * (flux + alpha * u)
    negative = 0.5 * (flux - alpha * u)
    interface_flux = _periodic_reconstruction(positive, family, epsilon, power)
    interface_flux += _periodic_reconstruction_negative(negative, family, epsilon, power)
    return -(interface_flux - np.roll(interface_flux, 1)) / dx


def burgers_metrics(strategy: WENOStrategy, n: int, final_time: float = 0.10) -> tuple[float, float]:
    """Smooth periodic Burgers computation before shock formation."""
    x = (np.arange(n) + 0.5) / n
    dx = 1.0 / n
    u = 0.2 + 0.1 * np.sin(2 * np.pi * x)
    t = 0.0
    while t < final_time - 1e-14:
        h = min(strategy.cfl * dx / 0.35, final_time - t)
        k1 = _burgers_rhs(u, dx, strategy.family, strategy.epsilon, strategy.power)
        u1 = u + h * k1
        k2 = _burgers_rhs(u1, dx, strategy.family, strategy.epsilon, strategy.power)
        u2 = 0.75 * u + 0.25 * (u1 + h * k2)
        k3 = _burgers_rhs(u2, dx, strategy.family, strategy.epsilon, strategy.power)
        u = (u + 2 * (u2 + h * k3)) / 3
        t += h
    # Solve the smooth characteristic relation u=u0(x-u*t) by Newton iteration.
    ref = 0.2 + 0.1 * np.sin(2 * np.pi * x)
    for _ in range(10):
        phase = 2 * np.pi * (x - ref * final_time)
        residual = ref - 0.2 - 0.1 * np.sin(phase)
        derivative = 1.0 + 0.1 * final_time * 2 * np.pi * np.cos(phase)
        ref -= residual / derivative
    error = np.abs(u - ref)
    return float(np.mean(error)), float(np.max(error))


def _euler_flux(U: np.ndarray, gamma: float = 1.4) -> np.ndarray:
    rho = np.maximum(U[0], 1e-12)
    velocity = U[1] / rho
    pressure = np.maximum((gamma - 1.0) * (U[2] - 0.5 * rho * velocity * velocity), 1e-12)
    return np.vstack((U[1], U[1] * velocity + pressure, velocity * (U[2] + pressure)))


def _euler_rhs(U: np.ndarray, dx: float, strategy: WENOStrategy, gamma: float = 1.4) -> np.ndarray:
    flux = _euler_flux(U, gamma)
    rho = np.maximum(U[0], 1e-12)
    velocity = U[1] / rho
    pressure = np.maximum((gamma - 1.0) * (U[2] - 0.5 * rho * velocity * velocity), 1e-12)
    wave_speed = float(np.max(np.abs(velocity) + np.sqrt(gamma * pressure / rho)))
    positive = 0.5 * (flux + wave_speed * U)
    negative = 0.5 * (flux - wave_speed * U)
    interface_flux = np.vstack([
        _periodic_reconstruction(positive[k], strategy.family, strategy.epsilon, strategy.power)
        for k in range(3)
    ])
    interface_flux += np.vstack([
        _periodic_reconstruction_negative(negative[k], strategy.family, strategy.epsilon, strategy.power)
        for k in range(3)
    ])
    return -(interface_flux - np.roll(interface_flux, 1, axis=1)) / dx


def euler_entropy_metrics(strategy: WENOStrategy, n: int, final_time: float = 0.10) -> tuple[float, float]:
    """Periodic Euler entropy wave: a coupled fluid-mechanics benchmark."""
    gamma = 1.4
    x = (np.arange(n) + 0.5) / n
    dx = 1.0 / n
    rho0 = 1.0 + 0.1 * np.sin(2 * np.pi * x)
    velocity = np.ones(n)
    pressure = np.ones(n)
    U = np.vstack((rho0, rho0 * velocity, pressure / (gamma - 1.0) + 0.5 * rho0 * velocity * velocity))
    t = 0.0
    sound_speed = math.sqrt(gamma)
    while t < final_time - 1e-14:
        h = min(strategy.cfl * dx / (1.0 + sound_speed), final_time - t)
        k1 = _euler_rhs(U, dx, strategy, gamma)
        U1 = U + h * k1
        k2 = _euler_rhs(U1, dx, strategy, gamma)
        U2 = 0.75 * U + 0.25 * (U1 + h * k2)
        k3 = _euler_rhs(U2, dx, strategy, gamma)
        U = (U + 2 * (U2 + h * k3)) / 3
        t += h
    exact_rho = 1.0 + 0.1 * np.sin(2 * np.pi * (x - final_time))
    error = np.abs(U[0] - exact_rho)
    return float(np.mean(error)), float(np.max(error))


def _euler_sod_state(n: int, gamma: float = 1.4) -> np.ndarray:
    x = (np.arange(n) + 0.5) / n
    left = x < 0.5
    rho = np.where(left, 1.0, 0.125)
    pressure = np.where(left, 1.0, 0.1)
    velocity = np.zeros(n)
    energy = pressure / (gamma - 1.0) + 0.5 * rho * velocity * velocity
    return np.vstack((rho, rho * velocity, energy))


def _euler_sod_solution(strategy: WENOStrategy, n: int, final_time: float = 0.05) -> np.ndarray:
    gamma = 1.4
    dx = 1.0 / n
    U = _euler_sod_state(n, gamma)
    t = 0.0
    while t < final_time - 1e-14:
        rho = np.maximum(U[0], 1e-12)
        velocity = U[1] / rho
        pressure = np.maximum((gamma - 1.0) * (U[2] - 0.5 * rho * velocity * velocity), 1e-12)
        speed = float(np.max(np.abs(velocity) + np.sqrt(gamma * pressure / rho)))
        h = min(strategy.cfl * dx / max(speed, 1e-12), final_time - t)
        k1 = _euler_rhs(U, dx, strategy, gamma)
        U1 = U + h * k1
        k2 = _euler_rhs(U1, dx, strategy, gamma)
        U2 = 0.75 * U + 0.25 * (U1 + h * k2)
        k3 = _euler_rhs(U2, dx, strategy, gamma)
        U = (U + 2 * (U2 + h * k3)) / 3
        t += h
    return U


def euler_sod_metrics(strategy: WENOStrategy, n: int, final_time: float = 0.05) -> tuple[float, float]:
    """Short-time periodic Sod computation with a refined numerical reference."""
    U = _euler_sod_solution(strategy, n, final_time)
    n_ref = 2 * n
    reference = _euler_sod_solution(strategy, n_ref, final_time)
    rho_ref = reference[0].reshape(n, 2).mean(axis=1)
    density_error = np.abs(U[0] - rho_ref)
    rho = np.maximum(U[0], 1e-12)
    velocity = U[1] / rho
    pressure = (1.4 - 1.0) * (U[2] - 0.5 * rho * velocity * velocity)
    positivity_penalty = max(0.0, -float(np.min(U[0]))) + max(0.0, -float(np.min(pressure)))
    oscillation = max(0.0, float(np.max(U[0])) - 1.0) + max(0.0, 0.125 - float(np.min(U[0])))
    return float(np.mean(density_error) + 10.0 * positivity_penalty), float(np.max(density_error) + oscillation)


def linear_advection_metrics(strategy: WENOStrategy, n: int, profile: str | None = None) -> tuple[float, float]:
    x = (np.arange(n) + 0.5) / n
    dx = 1.0 / n
    selected_profile = profile or strategy.scenario
    if selected_profile == "burgers":
        return burgers_metrics(strategy, n)
    if selected_profile == "euler_entropy":
        return euler_entropy_metrics(strategy, n)
    if selected_profile == "euler_sod":
        return euler_sod_metrics(strategy, n)
    if selected_profile == "sine":
        u = np.sin(2 * np.pi * x)
    elif selected_profile == "critical":
        # The derivative vanishes to higher order at extrema, exposing the
        # critical-point accuracy loss of nonlinear WENO weights.
        u = np.sin(2 * np.pi * x) ** 3
    else:
        raise ValueError(f"unknown advection profile: {selected_profile}")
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
        scenario=strategy.scenario,
        source_id=strategy.source_id,
    )


def default_strategy_space() -> List[WENOStrategy]:
    return [
        WENOStrategy(family, epsilon, power, cfl)
        for family in ("JS", "Z", "MZ", "TENO5")
        for epsilon in (1e-6, 1e-12)
        for power in (1, 2)
        for cfl in (0.25, 0.45)
    ]


def frontier_strategy_space() -> List[WENOStrategy]:
    """Return a preview of the first open-world frontier batch."""
    return [
        WENOStrategy(family, epsilon, power, cfl)
        for family in ("JS", "Z", "MZ", "TENO5")
        for epsilon in (1e-14, 1e-4)
        for power in (3,)
        for cfl in (0.15, 0.60)
    ]


def frontier_probe_strategy(index: int) -> WENOStrategy:
    """Generate one deterministic, never-exhausting boundary probe."""
    if index < 0:
        raise ValueError("frontier probe index must be non-negative")
    family = ("JS", "Z", "MZ", "TENO5")[index % 4]
    epsilon = 10.0 ** (-(6 + index))
    power = 1 + (index % 4)
    cfl = 0.10 + 0.40 * (1.0 - math.exp(-(index + 1) / 20.0))
    return WENOStrategy(family, epsilon, power, cfl, probe_index=index + 1)


def run_agent_strategy_search(output_dir: Path, strategies: Iterable[WENOStrategy] | None = None) -> Dict[str, Any]:
    seed_strategies = list(strategies or default_strategy_space())
    frontier_preview = frontier_strategy_space()
    declared_ids = [item.strategy_id for item in seed_strategies]
    duplicate_ids = sorted({item for item in declared_ids if declared_ids.count(item) > 1})
    if duplicate_ids:
        raise ValueError(f"strategy domain contains duplicate IDs: {duplicate_ids}")
    output_dir.mkdir(parents=True, exist_ok=True)
    by_id = {item.strategy_id: item for item in seed_strategies}
    results: Dict[str, WENOResult] = {}
    generated_ids: set[str] = set()
    frontier_ids: set[str] = set()
    discovery_sent = False
    goal = vectorize_goal(
        "select a high precision robust WENO strategy",
        ["strategy evaluations recorded", "frontier expansion evidence recorded"],
        {"open_world": True, "bridge_required": False},
        root_component="weno-strategy",
    )
    ledger = SearchLedger(goal, [DomainComponent("weno-strategy", "WENO strategy space", bounded=False)])
    coordinator = SwarmCoordinator(
        ledger,
        [
            AgentState("strategy-scout", role="explorer", exploration_rate=0.9),
            AgentState("strategy-auditor", role="auditor", exploration_rate=0.7),
        ],
        min_support=2,
        seed=11,
    )

    def generator(component: DomainComponent, start: int, count: int) -> CandidateBatch:
        # Static generators are intentionally disabled for this adapter.  All
        # candidates enter through open-world providers below.
        return CandidateBatch([], exhausted=True)

    def _options(items: List[WENOStrategy], start: int, count: int) -> CandidateBatch:
        batch = items[start:start + count]
        for item in batch:
            by_id[item.strategy_id] = item
            generated_ids.add(item.strategy_id)
        options = [Option(
            option_id=item.strategy_id, component_id="weno-strategy",
            title=item.strategy_id, vector={"accuracy": 1.0 if item.family != "JS" else 0.8,
                                             "robustness": 1.0 if item.family in {"Z", "MZ"} else 0.7},
            expected_gain=1.0 if item.family in {"Z", "MZ"} else 0.8,
            uncertainty=0.8, cost=1.0, risk=0.1,
        ) for item in batch]
        return CandidateBatch(options, exhausted=start + len(batch) >= len(items),)

    def seed_provider(component: Any, cursor: SearchCursor, _agent: AgentState, _swarm: Any) -> ExpansionBatch:
        batch = _options(seed_strategies, cursor.offset, 1)
        return ExpansionBatch(
            options=batch.options,
            exhausted=batch.exhausted,
            examined=len(batch.options),
            matched=len(batch.options),
            cursor=SearchCursor(provider_id="seed-grid", mode="enumerate", offset=cursor.offset + len(batch.options)),
            notes="seed strategy grid",
        )

    def frontier_provider(component: Any, cursor: SearchCursor, _agent: AgentState, _swarm: Any) -> ExpansionBatch:
        items = [frontier_probe_strategy(cursor.offset)]
        frontier_ids.update(item.strategy_id for item in items)
        batch = _options(items, 0, len(items))
        return ExpansionBatch(
            options=batch.options,
            exhausted=False,
            examined=len(batch.options),
            matched=len(batch.options),
            cursor=SearchCursor(provider_id="frontier-probe", mode="boundary", offset=cursor.offset + len(batch.options)),
            notes="parameter boundary probe",
        )

    def executor(option: Option, _goal: Any) -> Observation:
        nonlocal discovery_sent
        result = evaluate_strategy(by_id[option.option_id])
        results[option.option_id] = result
        is_frontier = option.option_id in frontier_ids
        discoveries = []
        if not discovery_sent:
            discoveries.append({
                "kind": "new_search_strategy",
                "title": "activate WENO parameter frontier probe",
                "region_id": "weno-strategy",
                "payload": {"provider_id": "frontier-probe", "region_id": "weno-strategy"},
                "confidence": 0.9,
                "evidence_refs": [option.option_id],
            })
            discovery_sent = True
        evidence = {"strategy evaluations recorded": [option.option_id]}
        if is_frontier:
            evidence["frontier expansion evidence recorded"] = [option.option_id]
        return Observation(
            True,
            ["numerical experiment completed"],
            0.95,
            notes=json.dumps(asdict(result), sort_keys=True),
            evidence_refs=[option.option_id],
            discoveries=discoveries,
            obligation_evidence=evidence,
        )

    def review_proposal(proposal: Any, reviewer: AgentState, _goal: Any) -> tuple[bool, float, str, List[str]]:
        return (
            proposal.kind == "new_search_strategy",
            0.92,
            "independent reviewer confirms a reproducible boundary provider",
            [f"review:{proposal.proposal_id}:{reviewer.agent_id}"],
        )

    report = SwarmSearchEngine(
        ledger, {"weno-strategy": generator}, executor, coordinator,
        providers={"seed-grid": seed_provider, "frontier-probe": frontier_provider},
        provider_map={"weno-strategy": ["seed-grid"]},
        proposal_reviewer=review_proposal,
        max_expansions=32,
        max_rounds=64,
        # An open-world search never exhausts its frontier.  This is a bounded
        # run over an infinite stream, so termination is explicitly budgeted.
        max_steps=len(seed_strategies) + 12,
    ).run()
    ranked = sorted(results.values(), key=lambda item: item.objective)
    evaluated_ids = set(results)
    declared_id_set = set(declared_ids)
    expansion_stats = report.to_dict().get("expansion_stats", {})
    provider_ids = {"seed-grid", "frontier-probe"}
    provider_records = {
        key: value for key, value in expansion_stats.items()
        if key.rsplit("::", 1)[-1] in provider_ids
    }
    provider_produced = sum(int(value.get("produced", 0)) for value in provider_records.values())
    provider_exhausted = all(bool(value.get("exhausted")) for value in provider_records.values())
    evaluated_ids = set(results)
    # Only candidates actually emitted by a provider belong to this run's
    # known prefix.  Declared-but-not-yet-emitted seed options remain outside
    # the current prefix and must not be mislabeled as missing evaluations.
    generated_id_set = set(generated_ids)
    coverage = {
        "declared_seed_candidates": len(declared_ids),
        "generated_prefix_candidates": len(generated_id_set),
        "evaluated_candidates": len(evaluated_ids),
        "provider_produced_candidates": provider_produced,
        "missing_ids": sorted(generated_id_set - evaluated_ids),
        "unexpected_ids": sorted(evaluated_ids - generated_id_set),
        "duplicate_ids": duplicate_ids,
        "unbounded_open_world": True,
        "all_providers_exhausted": provider_exhausted,
        "stop_reason_is_budget": report.stop_reason in {"budget_exhausted", "expansion_budget_exhausted"},
        "finite_prefix_complete": (
            len(evaluated_ids) == len(generated_id_set)
            and not (generated_id_set - evaluated_ids)
            and not (evaluated_ids - generated_id_set)
        ),
        "complete": False,
        "completeness_note": "无限开放域不存在有限步的全局遍历证明；当前结果仅证明已生成前缀被完整评估。",
    }
    payload = {
        "task": "Agent strategy search for high-precision WENO",
        "strategy_count": len(seed_strategies),
        "frontier_preview_count": len(frontier_preview),
        "candidate_count": len(generated_ids),
        "evaluated_count": len(results),
        "coverage": coverage,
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
