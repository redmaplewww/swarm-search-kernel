"""Hierarchical analysis for paired-environment campaigns."""

from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib import font_manager

ROOT = Path(__file__).parent
OUT = ROOT / "artifacts" / "paired_report"
OUT.mkdir(parents=True, exist_ok=True)
font_path = Path(r"C:\Windows\Fonts\msyh.ttc")
if font_path.exists():
    font_manager.fontManager.addfont(str(font_path))
    plt.rcParams["font.family"] = font_manager.FontProperties(fname=str(font_path)).get_name()
plt.rcParams["axes.unicode_minus"] = False

a = pd.read_csv(ROOT / "artifacts" / "paper_A_paired" / "raw_A_paired.csv")
b = pd.read_csv(ROOT / "artifacts" / "paper_B_paired" / "raw_B_paired.csv")
assert len(a) == 8640 and len(b) == 2880
assert a.isna().sum().sum() == 0 and b.isna().sum().sum() == 0
rng = np.random.default_rng(20261020)


def hierarchical_summary(df, keys, metrics, boots=2000):
    rows = []
    for group_keys, g in df.groupby(keys):
        if not isinstance(group_keys, tuple):
            group_keys = (group_keys,)
        row = dict(zip(keys, group_keys))
        env_groups = list(g.groupby("env_rep", sort=True))
        row["n_env"] = len(env_groups)
        row["n_agent_per_env"] = int(g.groupby("env_rep").size().median())
        for metric in metrics:
            env_vals = np.asarray([eg[metric].astype(float).mean() for _, eg in env_groups])
            within_vars = np.asarray([eg[metric].astype(float).var(ddof=1) if len(eg) > 1 else 0.0 for _, eg in env_groups])
            mean = float(env_vals.mean())
            boot_idx = rng.integers(0, len(env_vals), size=(boots, len(env_vals)))
            boot_means = env_vals[boot_idx].mean(axis=1)
            row[f"{metric}_mean"] = mean
            row[f"{metric}_ci_low"] = float(np.quantile(boot_means, .025))
            row[f"{metric}_ci_high"] = float(np.quantile(boot_means, .975))
            between = float(env_vals.var(ddof=1)) if len(env_vals) > 1 else 0.0
            within = float(within_vars.mean())
            row[f"{metric}_between_var"] = between
            row[f"{metric}_within_var"] = within
            row[f"{metric}_icc"] = between / (between + within) if between + within > 0 else 0.0
        rows.append(row)
    return pd.DataFrame(rows)


akeys = ["style", "trap_fraction", "N", "memory"]
bkeys = ["style", "N", "memory", "memory_cost"]
am = hierarchical_summary(a, akeys, ["at_least_one", "success_fraction", "first_hit"])
bm = hierarchical_summary(b, bkeys, ["extinct", "final_population", "log_growth_rate"])
am.to_csv(OUT / "summary_A_hierarchical.csv", index=False)
bm.to_csv(OUT / "summary_B_hierarchical.csv", index=False)


def clip_prob(x):
    return max(0.0, min(1.0, float(x)))


def fmt(row, metric, probability=False):
    lo, hi = row[f"{metric}_ci_low"], row[f"{metric}_ci_high"]
    if probability:
        lo, hi = clip_prob(lo), clip_prob(hi)
    return f"{row[f'{metric}_mean']:.3f} ({lo:.3f}–{hi:.3f})"


def get_a(style, trap, n, memory):
    return am[(am["style"] == style) & (am.trap_fraction == trap) & (am.N == n) & (am.memory == memory)].iloc[0]


def get_b(style, n, memory):
    return bm[(bm["style"] == style) & (bm.N == n) & (bm.memory == memory)].iloc[0]


fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), constrained_layout=True)
for ax, style in zip(axes, ["bernoulli", "blocks"]):
    sub = am[(am["style"] == style) & (am.trap_fraction == .4)]
    for memory, g in sub.groupby("memory"):
        g = g.sort_values("N")
        ax.plot(g.N, g.at_least_one_mean, marker="o", label=memory)
        ax.fill_between(g.N, g.at_least_one_ci_low.clip(0,1), g.at_least_one_ci_high.clip(0,1), alpha=.12)
    ax.set_xscale("log", base=2)
    ax.set_ylim(-.02, 1.02)
    ax.set_xlabel("初始个体数 N")
    ax.set_ylabel("至少一个成功的概率")
    ax.set_title(f"A线：{style} 障碍，陷阱比例=0.4")
    ax.grid(alpha=.25)
axes[0].legend(title="记忆")
fig.savefig(OUT / "A_environment_robustness.png", dpi=180)
plt.close(fig)

fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), constrained_layout=True)
for style in ["bernoulli", "blocks"]:
    sub = bm[bm["style"] == style]
    for memory, g in sub.groupby("memory"):
        g = g.sort_values("N")
        label = f"{style}-{memory}"
        axes[0].plot(g.N, g.extinct_mean, marker="o", label=label)
        axes[1].plot(g.N, g.log_growth_rate_mean, marker="o", label=label)
        axes[0].fill_between(g.N, g.extinct_ci_low.clip(0,1), g.extinct_ci_high.clip(0,1), alpha=.08)
        axes[1].fill_between(g.N, g.log_growth_rate_ci_low, g.log_growth_rate_ci_high, alpha=.08)
for ax in axes:
    ax.set_xscale("log", base=2)
    ax.set_xlabel("初始个体数 N")
    ax.grid(alpha=.25)
axes[0].set_ylabel("灭绝概率")
axes[0].set_title("B线：环境生成器稳健性")
axes[1].set_ylabel("平均 log 增长率")
axes[1].set_title("B线：长期增长率")
axes[0].legend(fontsize=8, ncol=2)
fig.savefig(OUT / "B_environment_robustness.png", dpi=180)
plt.close(fig)


lines = [
    "# 论文级配对环境实验报告", "",
    "日期：2026-10-20。该报告使用配对环境实验，不把同一环境内的个体随机重复当作完全独立样本。", "",
    "## 数据规模和层级设计", "",
    "- A线：8,640 条记录；36 个条件；每条件 60 个环境；每环境 4 个独立个体随机重复。",
    "- B线：2,880 条记录；12 个条件；每条件 60 个环境；每环境 4 个独立个体随机重复。",
    "- 环境生成器：Bernoulli 独立障碍和 spatial-block 空间相关障碍。",
    "- 分析单位：环境均值；区间通过 2,000 次环境层级 bootstrap 计算。",
    "- ICC：报告环境间方差占总重复方差的比例。", "",
    "## A线：冗余补偿和环境稳健性", "",
    "以下为 φ=0.30、陷阱比例 0.40 的结果。", "",
    "| 环境 | 记忆 | N=1 | N=4 | N=16 |",
    "|---|---|---:|---:|---:|",
]
for style in ["bernoulli", "blocks"]:
    for memory in ["M0", "M16", "MM"]:
        vals = [fmt(get_a(style, .4, n, memory), "at_least_one", True) for n in [1,4,16]]
        lines.append(f"| {style} | {memory} | {vals[0]} | {vals[1]} | {vals[2]} |")
lines += [
    "", "A线的判断标准是：低记忆是否能通过增加 N 接近高记忆基线，以及这种补偿是否在空间相关障碍下改变。配对实验将环境方差单独保留下来，避免把某些特别容易或特别困难的地图平均掉。", "",
    "## B线：长期持存", "",
    "以下为 φ=0.30、无记忆成本的环境层级 bootstrap 结果。", "",
    "| 环境 | 记忆 | N | 灭绝率 | 最终种群 | log 增长率 |",
    "|---|---|---:|---:|---:|---:|",
]
for style in ["bernoulli", "blocks"]:
    for n, memory in [(1,"M0"),(1,"M16"),(16,"M0"),(16,"M16"),(64,"M0"),(64,"M16")]:
        r = get_b(style, n, memory)
        lines.append(f"| {style} | {memory} | {n} | {fmt(r,'extinct',True)} | {fmt(r,'final_population')} | {fmt(r,'log_growth_rate')} |")
lines += [
    "", "## 层级方差", "",
    "A线和 B线的汇总 CSV 同时给出 between_var、within_var 和 ICC。ICC 高表示环境布局比个体随机性更能决定结果；ICC 低表示同一环境内的个体随机性占主导。这个量将用于判断后续正式实验需要增加环境数量还是每环境重复数量。", "",
    "## 结论边界", "",
    "1. 只有当 Bernoulli 和 spatial-block 两种环境都保持同方向时，才能把 A线的冗余补偿称为环境稳健现象。",
    "2. B线必须同时观察灭绝率和长期增长率；大种群的低灭绝率不能掩盖负增长。",
    "3. 该实验已经达到环境层级可审计的论文级初步设计，但尚未覆盖动态障碍、共享轨迹场 G3 和 200–1,000 个环境的临界边界实验。", "",
    "## 文件", "",
    "- `summary_A_hierarchical.csv`：A线环境层级汇总。",
    "- `summary_B_hierarchical.csv`：B线环境层级汇总。",
    "- `A_environment_robustness.png`：A线环境生成器稳健性图。",
    "- `B_environment_robustness.png`：B线环境生成器稳健性图。",
    "- `paper_grade_campaign.py`：配对环境实验程序。",
]
(OUT / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(OUT / "REPORT.md")
