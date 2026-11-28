"""Critical ablation: pure redundancy vs shared trail memory under dynamics."""

from pathlib import Path
import argparse
import pandas as pd
from memory_population_sim import Environment, build_environment, run_search


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--env-reps", type=int, default=60)
    p.add_argument("--agent-reps", type=int, default=4)
    p.add_argument("--size", type=int, default=24)
    p.add_argument("--horizon", type=int, default=600)
    p.add_argument("--outdir", type=Path, required=True)
    p.add_argument("--seed", type=int, required=True)
    args = p.parse_args()
    rows = []
    conditions = []
    for style in ("bernoulli", "blocks"):
        for dynamic_rate in (0.0, 0.02):
            for group_mode in ("G0", "G3"):
                for n_agents in (4, 16):
                    conditions.append((style, dynamic_rate, group_mode, n_agents))
    total = len(conditions) * args.env_reps * args.agent_reps
    done = 0
    for ci, (style, dynamic_rate, group_mode, n_agents) in enumerate(conditions):
        for env_rep in range(args.env_reps):
            env_seed = args.seed + ci * 1000003 + env_rep * 7919
            env = build_environment(args.size, 0.30, 0.40, 4, env_seed, style=style)
            for agent_rep in range(args.agent_reps):
                run_seed = env_seed + agent_rep * 104729 + 17
                decay = 0.04 if group_mode == "G3" else 0.0
                row = run_search(env, n_agents, "M0", args.horizon, run_seed,
                                 shared_trail_decay=decay, trap_failure=0.02,
                                 dynamic_rate=dynamic_rate)
                row.update({"style": style, "dynamic_rate": dynamic_rate,
                            "group_mode": group_mode, "phi": 0.30,
                            "trap_fraction": 0.40, "env_rep": env_rep,
                            "agent_rep": agent_rep, "env_seed": env_seed,
                            "run_seed": run_seed})
                rows.append(row)
                done += 1
                if done % max(1, total // 20) == 0:
                    print(f"special: {done}/{total}", flush=True)
    args.outdir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(args.outdir / "raw_special.csv", index=False)


if __name__ == "__main__":
    main()
