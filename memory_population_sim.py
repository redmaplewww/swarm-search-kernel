"""Reproducible simulations for the memory--redundancy project.

The program contains two linked experiments:
  A. fixed-population obstacle search;
  B. energy/resource population persistence.

It is deliberately explicit rather than optimized: every run records a seed,
environment seed, memory mode and population size so the reported effects can
be audited or extended.
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd


Pos = Tuple[int, int]


@dataclass
class Environment:
    size: int
    blocked: np.ndarray
    traps: np.ndarray
    resources: np.ndarray
    start_cells: List[Pos]
    target_cells: List[Pos]


def neighbors(p: Pos, size: int) -> List[Pos]:
    r, c = p
    out: List[Pos] = []
    for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        rr, cc = r + dr, c + dc
        if 0 <= rr < size and 0 <= cc < size:
            out.append((rr, cc))
    return out


def connected_component(blocked: np.ndarray, start: Pos) -> set[Pos]:
    size = blocked.shape[0]
    if blocked[start]:
        return set()
    seen = {start}
    stack = [start]
    while stack:
        p = stack.pop()
        for q in neighbors(p, size):
            if not blocked[q] and q not in seen:
                seen.add(q)
                stack.append(q)
    return seen


def build_environment(
    size: int,
    obstacle_density: float,
    trap_fraction: float,
    resource_count: int,
    seed: int,
    style: str = "bernoulli",
) -> Environment:
    rng = np.random.default_rng(seed)
    if style == "bernoulli":
        blocked = rng.random((size, size)) < obstacle_density
    elif style == "blocks":
        # Spatially correlated obstacles: random 2--4 cell blocks with the
        # requested approximate occupied fraction. This is a robustness
        # generator, not a second fitted model.
        blocked = np.zeros((size, size), dtype=bool)
        target = int(obstacle_density * size * size)
        occupied = 0
        attempts = 0
        while occupied < target and attempts < target * 4 + 100:
            h = int(rng.integers(2, 5))
            w = int(rng.integers(2, 5))
            r = int(rng.integers(1, max(2, size - h - 1)))
            c = int(rng.integers(1, max(2, size - w - 1)))
            before = int(blocked[r:r+h, c:c+w].sum())
            blocked[r:r+h, c:c+w] = True
            occupied += int(blocked[r:r+h, c:c+w].sum()) - before
            attempts += 1
    elif style == "walls":
        # Corridor-like environments made from long walls with random gaps.
        # The gaps keep the domain traversable while creating directional
        # dead-end pressure distinct from iid or block obstacles.
        blocked = np.zeros((size, size), dtype=bool)
        wall_count = max(1, int(obstacle_density * size))
        for _ in range(wall_count):
            if rng.random() < 0.5:
                r = int(rng.integers(2, max(3, size - 2)))
                blocked[r, 1:size-1] = True
                gaps = rng.choice(np.arange(1, size - 1), size=max(1, size // 8), replace=False)
                blocked[r, gaps] = False
            else:
                c = int(rng.integers(2, max(3, size - 2)))
                blocked[1:size-1, c] = True
                gaps = rng.choice(np.arange(1, size - 1), size=max(1, size // 8), replace=False)
                blocked[gaps, c] = False
    else:
        raise ValueError(f"unknown environment style: {style}")
    blocked[0, :] = blocked[-1, :] = False
    blocked[:, 0] = blocked[:, -1] = False

    # Select the largest connected component so search and persistence have a
    # well-defined accessible region. Obstacles remain otherwise random.
    open_cells = list(zip(*np.where(~blocked)))
    if not open_cells:
        raise RuntimeError("environment has no open cells")
    start = min(open_cells, key=lambda x: x[0])
    comp = connected_component(blocked, start)
    if len(comp) < max(20, size * 2):
        # Regeneration is deterministic for the supplied seed.
        return build_environment(size, obstacle_density * 0.85, trap_fraction,
                                 resource_count, seed + 1, style=style)

    # Restrict available start/target/resource cells to the same component.
    comp_list = list(comp)
    by_row = sorted(comp_list, key=lambda x: (x[0], x[1]))
    starts = by_row[: max(4, min(32, len(by_row) // 10))]
    targets = by_row[-max(4, min(32, len(by_row) // 10)):]
    if not targets:
        targets = comp_list
    target_set = set(targets)

    traps = np.zeros((size, size), dtype=bool)
    candidates = [p for p in comp_list if p not in set(starts) and p not in target_set]
    n_traps = int(trap_fraction * len(candidates))
    if n_traps:
        chosen = rng.choice(len(candidates), size=n_traps, replace=False)
        for idx in np.atleast_1d(chosen):
            traps[candidates[int(idx)]] = True

    resources = np.zeros((size, size), dtype=bool)
    # Spread resources through the accessible component. Keeping all resources
    # at the far boundary would confound memory with a single long-range trip
    # and made the persistence pilot degenerate into certain extinction.
    start_set = set(starts)
    resource_candidates = [p for p in comp_list if p not in start_set]
    chosen = rng.choice(len(resource_candidates), size=min(resource_count, len(resource_candidates)), replace=False)
    for idx in np.atleast_1d(chosen):
        resources[resource_candidates[int(idx)]] = True

    return Environment(size, blocked, traps, resources, starts, targets)


def parse_memory(mode: str) -> Tuple[str, int]:
    if mode in {"M0", "M1", "ME", "MM", "MF"}:
        return mode, 0
    if mode.startswith("M"):
        try:
            return "Mk", int(mode[1:])
        except ValueError:
            pass
    if mode.startswith("MB"):
        return "MB", int(mode[2:])
    raise ValueError(f"unknown memory mode: {mode}")


def choose_step(
    current: Pos,
    previous: Optional[Pos],
    history: List[Pos],
    shared_trail: Optional[Dict[Pos, float]],
    env: Environment,
    mode: str,
    rng: np.random.Generator,
) -> Pos:
    kind, capacity = parse_memory(mode)
    options = [q for q in neighbors(current, env.size) if not env.blocked[q]]
    if not options:
        return current

    scores = np.zeros(len(options), dtype=float)
    recent = set(history[-capacity:]) if kind in {"Mk", "MB"} and capacity else set()
    visited = set(history) if kind == "MM" else set()
    for i, q in enumerate(options):
        if kind == "M1" and previous is not None and q == previous and len(options) > 1:
            scores[i] -= 4.0
        if kind in {"Mk", "MB"} and q in recent and len(options) > 1:
            scores[i] -= 3.0
        if kind == "MM" and q in visited and len(options) > 1:
            scores[i] -= 3.0
        if kind == "MF" and q in history[-4:] and len(options) > 1:
            scores[i] -= 2.0
        if shared_trail is not None:
            scores[i] -= 0.35 * shared_trail.get(q, 0.0)

    # Soft choice keeps all policies stochastic while making memory measurable.
    scores -= scores.max()
    weights = np.exp(scores)
    weights /= weights.sum()
    return options[int(rng.choice(len(options), p=weights))]


def run_search(
    env: Environment,
    n_agents: int,
    memory: str,
    horizon: int,
    seed: int,
    shared_trail_decay: float = 0.0,
    trap_failure: float = 0.02,
    dynamic_rate: float = 0.0,
) -> Dict[str, float | int | str]:
    rng = np.random.default_rng(seed)
    positions = [env.start_cells[int(rng.integers(len(env.start_cells)))] for _ in range(n_agents)]
    previous: List[Optional[Pos]] = [None] * n_agents
    histories: List[List[Pos]] = [[p] for p in positions]
    success = np.zeros(n_agents, dtype=bool)
    alive = np.ones(n_agents, dtype=bool)
    first_hit = None
    trap_visits = 0
    shared_trail: Optional[Dict[Pos, float]] = {} if shared_trail_decay > 0 else None
    active_env = Environment(env.size, env.blocked.copy(), env.traps.copy(),
                             env.resources.copy(), env.start_cells, env.target_cells)

    for t in range(1, horizon + 1):
        if not alive.any():
            break
        if shared_trail is not None:
            for p in list(shared_trail):
                shared_trail[p] *= (1.0 - shared_trail_decay)
                if shared_trail[p] < 1e-5:
                    del shared_trail[p]
        if dynamic_rate > 0 and rng.random() < dynamic_rate:
            rr = int(rng.integers(1, env.size - 1))
            cc = int(rng.integers(1, env.size - 1))
            q = (rr, cc)
            if q not in env.start_cells and q not in env.target_cells:
                active_env.blocked[q] = not active_env.blocked[q]
        for i in range(n_agents):
            if not alive[i] or success[i]:
                continue
            q = choose_step(positions[i], previous[i], histories[i], shared_trail,
                            active_env, memory, rng)
            previous[i] = positions[i]
            positions[i] = q
            histories[i].append(q)
            if shared_trail is not None:
                shared_trail[q] = shared_trail.get(q, 0.0) + 1.0
            if active_env.traps[q]:
                trap_visits += 1
                if rng.random() < trap_failure:
                    alive[i] = False
                    continue
            if active_env.resources[q]:
                success[i] = True
                if first_hit is None:
                    first_hit = t

    successes = int(success.sum())
    return {
        "memory": memory,
        "N": n_agents,
        "horizon": horizon,
        "success_count": successes,
        "success_fraction": successes / n_agents,
        "at_least_one": int(successes > 0),
        "first_hit": first_hit if first_hit is not None else horizon + 1,
        "trap_visits": trap_visits,
        "alive_end": int(alive.sum()),
    }


def run_persistence(
    env: Environment,
    n_agents: int,
    memory: str,
    horizon: int,
    seed: int,
    memory_cost: float = 0.0,
    shared_trail_decay: float = 0.0,
    resource_regen: int = 40,
    max_population: int = 256,
    dynamic_rate: float = 0.0,
) -> Dict[str, float | int | str]:
    rng = np.random.default_rng(seed)
    positions = [env.start_cells[int(rng.integers(len(env.start_cells)))] for _ in range(n_agents)]
    previous: List[Optional[Pos]] = [None] * n_agents
    histories: List[List[Pos]] = [[p] for p in positions]
    energies = [80.0] * n_agents
    alive = [True] * n_agents
    resources = env.resources.copy()
    cooldown = np.zeros_like(resources, dtype=np.int32)
    shared_trail: Optional[Dict[Pos, float]] = {} if shared_trail_decay > 0 else None
    active_env = Environment(env.size, env.blocked.copy(), env.traps.copy(),
                             env.resources.copy(), env.start_cells, env.target_cells)
    births = 0
    deaths = 0
    max_seen = n_agents
    trap_visits = 0

    for t in range(1, horizon + 1):
        alive_ids = [i for i, ok in enumerate(alive) if ok]
        if not alive_ids:
            break
        if shared_trail is not None:
            for p in list(shared_trail):
                shared_trail[p] *= (1.0 - shared_trail_decay)
                if shared_trail[p] < 1e-5:
                    del shared_trail[p]
        if dynamic_rate > 0 and rng.random() < dynamic_rate:
            rr = int(rng.integers(1, env.size - 1))
            cc = int(rng.integers(1, env.size - 1))
            q = (rr, cc)
            if q not in env.start_cells and q not in env.target_cells:
                active_env.blocked[q] = not active_env.blocked[q]
        cooldown[cooldown > 0] -= 1
        for i in alive_ids:
            p = positions[i]
            q = choose_step(p, previous[i], histories[i], shared_trail, active_env, memory, rng)
            previous[i] = p
            positions[i] = q
            histories[i].append(q)
            kind, capacity = parse_memory(memory)
            memory_units = 1 if kind in {"M0", "M1", "MF"} else (capacity if capacity else 32)
            memory_units = min(memory_units, 64)
            cost = 0.35 + memory_cost * memory_units / 8.0
            energies[i] -= cost
            if shared_trail is not None:
                shared_trail[q] = shared_trail.get(q, 0.0) + 1.0
            if active_env.traps[q]:
                trap_visits += 1
                if rng.random() < 0.15:
                    energies[i] -= 2.0
            if active_env.resources[q] and cooldown[q] == 0:
                energies[i] = min(120.0, energies[i] + 45.0)
                resources[q] = False
                cooldown[q] = resource_regen
            if energies[i] <= 0:
                alive[i] = False
                deaths += 1
                continue
            if energies[i] >= 100.0 and len(alive) < max_population:
                # Reproduction transfers part of the parent's energy.
                energies[i] -= 50.0
                positions.append(q)
                previous.append(p)
                histories.append([q])
                energies.append(45.0)
                alive.append(True)
                births += 1
        # Resource regeneration is independent of population.
        if t % resource_regen == 0:
            for rr, cc in zip(*np.where(active_env.resources)):
                resources[rr, cc] = True
        max_seen = max(max_seen, sum(alive))

    final_population = sum(alive)
    return {
        "memory": memory,
        "N": n_agents,
        "horizon": horizon,
        "final_population": final_population,
        "extinct": int(final_population == 0),
        "births": births,
        "deaths": deaths,
        "max_population": max_seen,
        "log_growth_rate": math.log((final_population + 1) / (n_agents + 1)) / horizon,
        "trap_visits": trap_visits,
    }


def make_configs(kind: str, reps: int, size: int) -> Iterable[dict]:
    memories = ["M0", "M1", "M4", "M16", "MM"]
    if kind == "A":
        for phi in (0.15, 0.30, 0.45):
            for n_agents in (1, 4, 16, 64):
                for memory in memories:
                    for trap_fraction in (0.0, 0.20, 0.40):
                        for rep in range(reps):
                            yield {
                                "kind": "A", "size": size, "phi": phi,
                                "trap_fraction": trap_fraction,
                                "resources": 4, "N": n_agents,
                                "memory": memory, "rep": rep,
                            }
    elif kind == "B":
        for phi in (0.15, 0.30, 0.45):
            for n_agents in (1, 16, 64):
                for memory in memories:
                    for memory_cost in (0.0, 0.02):
                        for rep in range(reps):
                            yield {
                                "kind": "B", "size": size, "phi": phi,
                                "trap_fraction": 0.25,
                                "resources": 12, "N": n_agents,
                                "memory": memory, "memory_cost": memory_cost,
                                "rep": rep,
                            }
    else:
        raise ValueError(kind)


def run_campaign(kind: str, reps: int, size: int, horizon: int, outdir: Path, base_seed: int) -> pd.DataFrame:
    rows = []
    configs = list(make_configs(kind, reps, size))
    for idx, cfg in enumerate(configs):
        env_seed = base_seed + idx * 7919
        run_seed = base_seed + idx * 104729 + 17
        env = build_environment(size, cfg["phi"], cfg["trap_fraction"], cfg["resources"], env_seed)
        if kind == "A":
            row = run_search(env, cfg["N"], cfg["memory"], horizon, run_seed,
                             shared_trail_decay=0.0, trap_failure=0.02)
        else:
            row = run_persistence(env, cfg["N"], cfg["memory"], horizon, run_seed,
                                  memory_cost=cfg["memory_cost"], shared_trail_decay=0.0)
        row.update(cfg)
        row.update({"env_seed": env_seed, "run_seed": run_seed})
        rows.append(row)
        if (idx + 1) % max(1, len(configs) // 10) == 0:
            print(f"{kind}: {idx + 1}/{len(configs)}")
    df = pd.DataFrame(rows)
    outdir.mkdir(parents=True, exist_ok=True)
    df.to_csv(outdir / f"raw_{kind}.csv", index=False)
    return df


def summarize_and_plot(a: pd.DataFrame, b: pd.DataFrame, outdir: Path) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    a_summary = (a.groupby(["phi", "trap_fraction", "N", "memory"], as_index=False)
                 .agg(at_least_one_mean=("at_least_one", "mean"),
                      success_fraction_mean=("success_fraction", "mean"),
                      first_hit_median=("first_hit", "median"),
                      trap_visits_mean=("trap_visits", "mean")))
    b_summary = (b.groupby(["phi", "N", "memory", "memory_cost"], as_index=False)
                 .agg(extinction_mean=("extinct", "mean"),
                      final_population_mean=("final_population", "mean"),
                      growth_rate_mean=("log_growth_rate", "mean"),
                      births_mean=("births", "mean")))
    a_summary.to_csv(outdir / "summary_A.csv", index=False)
    b_summary.to_csv(outdir / "summary_B.csv", index=False)

    try:
        import matplotlib.pyplot as plt
        import seaborn as sns
        sns.set_theme(style="whitegrid")
        fig, axes = plt.subplots(2, 2, figsize=(13, 9), constrained_layout=True)
        a_mid = a[(a.phi == 0.30) & (a.trap_fraction == 0.20)]
        sns.lineplot(data=a_mid, x="N", y="at_least_one", hue="memory",
                     marker="o", estimator="mean", errorbar=("ci", 95),
                     ax=axes[0, 0])
        axes[0, 0].set_title("A: at least one success")
        axes[0, 0].set_xscale("log", base=2)
        sns.lineplot(data=a_mid, x="N", y="first_hit", hue="memory",
                     marker="o", estimator="median", errorbar=None,
                     ax=axes[0, 1], legend=False)
        axes[0, 1].set_title("A: median first-hit time")
        axes[0, 1].set_xscale("log", base=2)
        cost_free = b[(b.memory_cost == 0.0) & (b.phi == 0.30)]
        sns.lineplot(data=cost_free, x="N", y="extinct", hue="memory",
                     marker="o", estimator="mean", errorbar=("ci", 95),
                     ax=axes[1, 0], legend=False)
        axes[1, 0].set_title("B: extinction probability")
        axes[1, 0].set_xscale("log", base=2)
        b_mid = b[b.phi == 0.30]
        sns.lineplot(data=b_mid, x="N", y="log_growth_rate", hue="memory", style="memory_cost",
                     marker="o", estimator="mean", errorbar=None, ax=axes[1, 1])
        axes[1, 1].set_title("B: mean log growth rate")
        axes[1, 1].set_xscale("log", base=2)
        fig.savefig(outdir / "overview.png", dpi=180)
        plt.close(fig)
    except Exception as exc:
        (outdir / "plot_error.txt").write_text(str(exc), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--campaign", choices=["A", "B", "both"], default="both")
    parser.add_argument("--reps", type=int, default=30)
    parser.add_argument("--size", type=int, default=32)
    parser.add_argument("--horizon", type=int, default=1200)
    parser.add_argument("--outdir", type=Path, default=Path("artifacts/main_run"))
    parser.add_argument("--seed", type=int, default=20261018)
    args = parser.parse_args()
    args.outdir.mkdir(parents=True, exist_ok=True)
    manifest = vars(args).copy()
    manifest["outdir"] = str(args.outdir)
    (args.outdir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    a = run_campaign("A", args.reps, args.size, args.horizon, args.outdir, args.seed) if args.campaign in {"A", "both"} else pd.DataFrame()
    b = run_campaign("B", args.reps, args.size, args.horizon, args.outdir, args.seed + 1000003) if args.campaign in {"B", "both"} else pd.DataFrame()
    if not a.empty and not b.empty:
        summarize_and_plot(a, b, args.outdir)
    print(f"completed: {args.outdir}")


if __name__ == "__main__":
    main()
