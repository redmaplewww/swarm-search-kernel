"""High-repetition boundary experiments for the primary claims."""

from pathlib import Path
import argparse
import pandas as pd
from memory_population_sim import build_environment, run_search, run_persistence


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--campaign", choices=["A", "B"], required=True)
    p.add_argument("--env-reps", type=int, default=200)
    p.add_argument("--agent-reps", type=int, default=2)
    p.add_argument("--size", type=int, default=24)
    p.add_argument("--horizon", type=int, default=600)
    p.add_argument("--outdir", type=Path, required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--style", choices=["bernoulli", "blocks", "walls"], default="bernoulli")
    args = p.parse_args()

    if args.campaign == "A":
        conditions = [("A", args.style, .30, .40, 4, m) for m in ("M0", "M16", "MM")]
        conditions += [("A", args.style, .30, .40, 16, m) for m in ("M0", "M16", "MM")]
        conditions += [("A", args.style, .30, .40, 1, m) for m in ("M0", "M16", "MM")]
    else:
        conditions = [("B", args.style, .30, .25, n, m) for n in (1,16,64) for m in ("M0", "M16")]
    total = len(conditions) * args.env_reps * args.agent_reps
    rows, done = [], 0
    for ci, (kind, style, phi, trap_fraction, n_agents, memory) in enumerate(conditions):
        for env_rep in range(args.env_reps):
            env_seed = args.seed + ci * 1000003 + env_rep * 7919
            resources = 4 if kind == "A" else 12
            env = build_environment(args.size, phi, trap_fraction, resources, env_seed, style=style)
            for agent_rep in range(args.agent_reps):
                run_seed = env_seed + agent_rep * 104729 + 17
                if kind == "A":
                    row = run_search(env, n_agents, memory, args.horizon, run_seed,
                                     trap_failure=.02, shared_trail_decay=0.0)
                else:
                    row = run_persistence(env, n_agents, memory, args.horizon, run_seed,
                                          memory_cost=0.0, shared_trail_decay=0.0)
                row.update({"kind": kind, "style": style, "phi": phi,
                            "trap_fraction": trap_fraction, "N": n_agents,
                            "memory": memory, "env_rep": env_rep,
                            "agent_rep": agent_rep, "env_seed": env_seed,
                            "run_seed": run_seed})
                rows.append(row)
                done += 1
                if done % max(1, total // 20) == 0:
                    print(f"{kind}: {done}/{total}", flush=True)
    args.outdir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(args.outdir / f"raw_{args.campaign}_boundary.csv", index=False)


if __name__ == "__main__":
    main()
