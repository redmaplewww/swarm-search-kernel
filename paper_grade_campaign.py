"""Paired-environment campaigns for hierarchical uncertainty estimation.

Each environment is reused across several independent agent random seeds. This
allows environment-level variation to be separated from within-environment
stochasticity instead of treating every trajectory as independent.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import pandas as pd

from memory_population_sim import build_environment, run_search, run_persistence


def conditions(kind: str):
    if kind == "A":
        for style in ("bernoulli", "blocks"):
            for trap_fraction in (0.0, 0.4):
                for n_agents in (1, 4, 16):
                    for memory in ("M0", "M16", "MM"):
                        yield {
                            "kind": "A", "style": style, "phi": 0.30,
                            "trap_fraction": trap_fraction, "resources": 4,
                            "N": n_agents, "memory": memory,
                        }
    elif kind == "B":
        for style in ("bernoulli", "blocks"):
            for n_agents in (1, 16, 64):
                for memory in ("M0", "M16"):
                    yield {
                        "kind": "B", "style": style, "phi": 0.30,
                        "trap_fraction": 0.25, "resources": 12,
                        "N": n_agents, "memory": memory,
                        "memory_cost": 0.0,
                    }
    else:
        raise ValueError(kind)


def run_paired(kind: str, env_reps: int, agent_reps: int, size: int,
               horizon: int, outdir: Path, seed: int) -> pd.DataFrame:
    rows = []
    configs = list(conditions(kind))
    total = len(configs) * env_reps * agent_reps
    done = 0
    for ci, cfg in enumerate(configs):
        for env_rep in range(env_reps):
            env_seed = seed + ci * 1000003 + env_rep * 7919
            env = build_environment(size, cfg["phi"], cfg["trap_fraction"],
                                    cfg["resources"], env_seed,
                                    style=cfg["style"])
            for agent_rep in range(agent_reps):
                run_seed = seed + ci * 1000003 + env_rep * 7919 + agent_rep * 104729 + 17
                if kind == "A":
                    row = run_search(env, cfg["N"], cfg["memory"], horizon,
                                     run_seed, shared_trail_decay=0.0,
                                     trap_failure=0.02)
                else:
                    row = run_persistence(env, cfg["N"], cfg["memory"], horizon,
                                          run_seed, memory_cost=cfg["memory_cost"],
                                          shared_trail_decay=0.0)
                row.update(cfg)
                row.update({"env_rep": env_rep, "agent_rep": agent_rep,
                            "env_seed": env_seed, "run_seed": run_seed})
                rows.append(row)
                done += 1
                if done % max(1, total // 20) == 0:
                    print(f"{kind}: {done}/{total}", flush=True)
    outdir.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows)
    df.to_csv(outdir / f"raw_{kind}_paired.csv", index=False)
    return df


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--campaign", choices=["A", "B"], required=True)
    p.add_argument("--env-reps", type=int, default=60)
    p.add_argument("--agent-reps", type=int, default=4)
    p.add_argument("--size", type=int, default=24)
    p.add_argument("--horizon", type=int, default=600)
    p.add_argument("--outdir", type=Path, required=True)
    p.add_argument("--seed", type=int, required=True)
    args = p.parse_args()
    run_paired(args.campaign, args.env_reps, args.agent_reps, args.size,
               args.horizon, args.outdir, args.seed)


if __name__ == "__main__":
    main()
