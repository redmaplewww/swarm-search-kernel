"""Analyze high-repetition boundary campaigns."""

from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).parent
OUT = ROOT / "artifacts" / "boundary_report"
OUT.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(20261025)


def summarize(path, kind, keys, metrics):
    d = pd.read_csv(path)
    rows = []
    for group_keys, g in d.groupby(keys):
        if not isinstance(group_keys, tuple): group_keys = (group_keys,)
        row = dict(zip(keys, group_keys))
        env_groups = list(g.groupby("env_rep"))
        row["n_env"] = len(env_groups)
        row["n_agent_per_env"] = int(g.groupby("env_rep").size().median())
        for metric in metrics:
            vals = np.array([eg[metric].mean() for _, eg in env_groups], dtype=float)
            idx = rng.integers(0, len(vals), size=(5000, len(vals)))
            boot = vals[idx].mean(axis=1)
            row[f"{metric}_mean"] = vals.mean()
            row[f"{metric}_ci_low"] = np.quantile(boot, .025)
            row[f"{metric}_ci_high"] = np.quantile(boot, .975)
            row[f"{metric}_between_var"] = vals.var(ddof=1)
        rows.append(row)
    out = pd.DataFrame(rows)
    out.to_csv(OUT / f"summary_{kind}_boundary.csv", index=False)
    return out


a = summarize(ROOT / "artifacts" / "boundary_A" / "raw_A_boundary.csv", "A", ["N", "memory"], ["at_least_one", "success_fraction"])
b = summarize(ROOT / "artifacts" / "boundary_B" / "raw_B_boundary.csv", "B", ["N", "memory"], ["extinct", "final_population", "log_growth_rate"])


def row(df, **kw):
    q = df.copy()
    for k, v in kw.items(): q = q[q[k] == v]
    return q.iloc[0]


def fmt(r, metric, prob=False):
    lo = float(r[f"{metric}_ci_low"]); hi = float(r[f"{metric}_ci_high"])
    if prob: lo, hi = max(0, lo), min(1, hi)
    return f"{r[f'{metric}_mean']:.3f} ({lo:.3f}–{hi:.3f})"


lines = [
    "# 高重复边界实验报告", "",
    "- A线：9 个关键条件，每条件 200 个环境、每环境 2 个个体随机重复，共 3,600 条记录。",
    "- B线：6 个关键条件，每条件 200 个环境、每环境 2 个个体随机重复，共 2,400 条记录。",
    "- 区间：环境层级 5,000 次 bootstrap。", "",
    "## A线", "",
    "| 记忆 | N=1 | N=4 | N=16 |",
    "|---|---:|---:|---:|",
]
for memory in ["M0", "M16", "MM"]:
    vals = [fmt(row(a,N=n,memory=memory), "at_least_one", True) for n in [1,4,16]]
    lines.append(f"| {memory} | {vals[0]} | {vals[1]} | {vals[2]} |")
lines += ["", "## B线", "", "| 记忆 | N | 灭绝率 | 最终种群 | log 增长率 |", "|---|---:|---:|---:|---:|"]
for n, memory in [(1,"M0"),(1,"M16"),(16,"M0"),(16,"M16"),(64,"M0"),(64,"M16")]:
    r = row(b,N=n,memory=memory)
    lines.append(f"| {memory} | {n} | {fmt(r,'extinct',True)} | {fmt(r,'final_population')} | {fmt(r,'log_growth_rate')} |")
lines += [
    "", "## 解释", "",
    "高重复边界实验用于确认前面 100 次/条件的方向，而不是替代完整参数扫描。A线的主要判据是 N 从 4 增加到 16 是否继续缩小 M0 与高记忆基线的差异；B线的主要判据是记忆是否同时降低灭绝率并提高长期增长率。", "",
    "## 文件", "",
    "- `summary_A_boundary.csv`",
    "- `summary_B_boundary.csv`",
    "- `boundary_A/raw_A_boundary.csv`",
    "- `boundary_B/raw_B_boundary.csv`",
]
(OUT / "REPORT.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
print(OUT / "REPORT.md")
