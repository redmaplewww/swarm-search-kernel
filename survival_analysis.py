"""Environment-cluster bootstrap survival analysis for first success."""

from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).parent
OUT = ROOT / "artifacts" / "survival_report"
OUT.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(20261030)

d = pd.read_csv(ROOT / "artifacts" / "paper_A_paired" / "raw_A_paired.csv")
d = d[(d["style"] == "bernoulli") & (d.trap_fraction == .4) & (d.phi == .30) & (d.N.isin([4,16]))]

def km_rmst(times, events, horizon):
    order = np.argsort(times)
    times = np.asarray(times)[order]
    events = np.asarray(events)[order].astype(int)
    unique = np.unique(times)
    survival = 1.0
    prev = 0.0
    area = 0.0
    median = horizon + 1
    for t in unique:
        t = float(t)
        area += survival * max(0.0, min(t, horizon) - prev)
        at_risk = int(np.sum(times >= t))
        deaths = int(np.sum((times == t) & (events == 1)))
        if at_risk > 0 and deaths > 0:
            survival *= (1.0 - deaths / at_risk)
        if survival <= .5 and median > horizon:
            median = t
        prev = t
        if t >= horizon:
            break
    if prev < horizon:
        area += survival * (horizon - prev)
    return area, median

rows = []
for (n, memory), g in d.groupby(["N", "memory"]):
    env_ids = np.array(sorted(g.env_rep.unique()))
    env_arrays = [(eg.first_hit.to_numpy(float), eg.at_least_one.to_numpy(int))
                  for _, eg in g.groupby("env_rep")]
    pooled_times = g.first_hit.to_numpy(float)
    pooled_events = g.at_least_one.to_numpy(int)
    rmst, median = km_rmst(pooled_times, pooled_events, 600)
    boots = []
    for _ in range(1000):
        sampled = rng.integers(0, len(env_arrays), size=len(env_arrays))
        bt = np.concatenate([env_arrays[i][0] for i in sampled])
        be = np.concatenate([env_arrays[i][1] for i in sampled])
        br, _ = km_rmst(bt, be, 600)
        boots.append(br)
    boots = np.asarray(boots)
    rows.append({"N": n, "memory": memory, "n_env": len(env_ids),
                 "rmst": rmst, "rmst_ci_low": np.quantile(boots,.025),
                 "rmst_ci_high": np.quantile(boots,.975), "median_first_hit": median})
result = pd.DataFrame(rows)
result.to_csv(OUT / "first_success_survival.csv", index=False)
lines = ["# 首次成功时间分析", "", "数据：Bernoulli 环境、phi=0.30、陷阱比例0.40；每个条件60个环境，每环境4个随机重复。RMST为600步时间窗内限制平均生存时间，区间按环境 bootstrap。", "", "| N | 记忆 | RMST | 95%区间 | KM中位首达时间 |", "|---:|---|---:|---:|---:|"]
for _, r in result.iterrows():
    lines.append(f"| {int(r.N)} | {r.memory} | {r.rmst:.1f} | {r.rmst_ci_low:.1f}–{r.rmst_ci_high:.1f} | {int(r.median_first_hit)} |")
(OUT / "REPORT.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
print(OUT / "REPORT.md")
