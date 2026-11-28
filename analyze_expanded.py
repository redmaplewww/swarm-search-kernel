"""Merge the expanded campaigns and generate uncertainty-aware summaries."""

from pathlib import Path
import math
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
from matplotlib import font_manager

ROOT = Path(__file__).parent
OUT = ROOT / "artifacts" / "expanded_report"
OUT.mkdir(parents=True, exist_ok=True)
font_path = Path(r"C:\Windows\Fonts\msyh.ttc")
if font_path.exists():
    font_manager.fontManager.addfont(str(font_path))
    plt.rcParams["font.family"] = font_manager.FontProperties(fname=str(font_path)).get_name()
plt.rcParams["axes.unicode_minus"] = False

a1 = pd.read_csv(ROOT / "artifacts" / "expanded_A_p1" / "raw_A.csv")
a2 = pd.read_csv(ROOT / "artifacts" / "expanded_A_p2" / "raw_A.csv")
b1 = pd.read_csv(ROOT / "artifacts" / "expanded_B_p1" / "raw_B.csv")
b2 = pd.read_csv(ROOT / "artifacts" / "expanded_B_p2" / "raw_B.csv")
a = pd.concat([a1, a2], ignore_index=True)
b = pd.concat([b1, b2], ignore_index=True)
assert len(a) == 18000 and len(b) == 9000
assert a.isna().sum().sum() == 0 and b.isna().sum().sum() == 0

def summarize(df, group, columns):
    rows = []
    for keys, g in df.groupby(group):
        if not isinstance(keys, tuple):
            keys = (keys,)
        row = dict(zip(group, keys))
        n = len(g)
        row["n"] = n
        for col in columns:
            x = g[col].astype(float)
            mean = float(x.mean())
            se = float(x.std(ddof=1) / math.sqrt(n)) if n > 1 else 0.0
            row[f"{col}_mean"] = mean
            row[f"{col}_ci_low"] = mean - 1.96 * se
            row[f"{col}_ci_high"] = mean + 1.96 * se
        rows.append(row)
    return pd.DataFrame(rows)

am = summarize(a, ["phi", "trap_fraction", "N", "memory"], ["at_least_one", "success_fraction", "first_hit", "trap_visits"])
bm = summarize(b, ["phi", "N", "memory", "memory_cost"], ["extinct", "final_population", "log_growth_rate", "births"])
am.to_csv(OUT / "summary_A_expanded.csv", index=False)
bm.to_csv(OUT / "summary_B_expanded.csv", index=False)

# A uncertainty plot at phi=.30.
fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), constrained_layout=True)
for ax, trap in zip(axes, [0.0, 0.4]):
    sub = am[(am.phi == .30) & (am.trap_fraction == trap)]
    for memory, g in sub.groupby("memory"):
        g = g.sort_values("N")
        ax.plot(g.N, g.at_least_one_mean, marker="o", label=memory)
        ax.fill_between(g.N, g.at_least_one_ci_low.clip(0, 1), g.at_least_one_ci_high.clip(0, 1), alpha=.12)
    ax.set_xscale("log", base=2)
    ax.set_ylim(-.02, 1.02)
    ax.set_xlabel("初始个体数 N")
    ax.set_ylabel("至少一个成功的概率")
    ax.set_title(f"A线：φ=0.30，陷阱比例={trap}")
    ax.grid(alpha=.25)
axes[0].legend(title="记忆")
fig.savefig(OUT / "A_expanded_success_CI.png", dpi=180)
plt.close(fig)

# B uncertainty plot at phi=.30, cost-free.
fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), constrained_layout=True)
sub = bm[(bm.phi == .30) & (bm.memory_cost == 0.0)]
for memory, g in sub.groupby("memory"):
    g = g.sort_values("N")
    axes[0].plot(g.N, g.extinct_mean, marker="o", label=memory)
    axes[0].fill_between(g.N, g.extinct_ci_low.clip(0, 1), g.extinct_ci_high.clip(0, 1), alpha=.12)
    axes[1].plot(g.N, g.log_growth_rate_mean, marker="o", label=memory)
    axes[1].fill_between(g.N, g.log_growth_rate_ci_low, g.log_growth_rate_ci_high, alpha=.12)
for ax in axes:
    ax.set_xscale("log", base=2)
    ax.set_xlabel("初始个体数 N")
    ax.grid(alpha=.25)
axes[0].set_ylabel("灭绝概率")
axes[0].set_title("B线：φ=0.30，灭绝概率")
axes[1].set_ylabel("平均 log 增长率")
axes[1].set_title("B线：φ=0.30，长期增长率")
axes[0].legend(title="记忆")
fig.savefig(OUT / "B_expanded_persistence_CI.png", dpi=180)
plt.close(fig)

def row_a(trap, n, memory):
    return am[(am.phi == .30) & (am.trap_fraction == trap) & (am.N == n) & (am.memory == memory)].iloc[0]

def row_b(n, memory, cost=0.0):
    return bm[(bm.phi == .30) & (bm.N == n) & (bm.memory == memory) & (bm.memory_cost == cost)].iloc[0]

def ci(row, col):
    low = float(row[col+'_ci_low'])
    high = float(row[col+'_ci_high'])
    if col in {"at_least_one", "extinct", "success_fraction"}:
        low, high = max(0.0, low), min(1.0, high)
    return f"{row[col+'_mean']:.3f} ({low:.3f}–{high:.3f})"

lines = [
    "# 扩大重复数后的双主线实验报告", "",
    "日期：2026-10-18；扩展结果只使用扩展批次，不混入上一轮 10 次重复的结果。", "",
    "## 数据规模", "",
    "- A线：18,000 条原始记录；每个条件 100 次重复。",
    "- B线：9,000 条原始记录；每个条件 100 次重复。",
    "- A线来自 `expanded_A_p1` 和 `expanded_A_p2`，基础种子分别为 20261018 和 20361018。",
    "- B线来自 `expanded_B_p1` 和 `expanded_B_p2`，基础种子分别为 20461018 和 20561018。",
    "- 所有记录均通过缺失值检查。",
    "",
    "## 主要结果",
    "",
    "### A线：冗余补偿",
    "",
    "下表是 φ=0.30 时‘至少一个个体成功’的均值和 95% 重复间区间。",
    "",
    "| 陷阱比例 | M0,N=1 | M0,N=4 | M0,N=16 | MM,N=1 | MM,N=4 |",
    "|---:|---:|---:|---:|---:|---:|",
]
for trap in [0.0, .2, .4]:
    lines.append(f"| {trap:.1f} | {ci(row_a(trap,1,'M0'),'at_least_one')} | {ci(row_a(trap,4,'M0'),'at_least_one')} | {ci(row_a(trap,16,'M0'),'at_least_one')} | {ci(row_a(trap,1,'MM'),'at_least_one')} | {ci(row_a(trap,4,'MM'),'at_least_one')} |")
lines += [
    "",
    "扩展重复后，A线的方向保持稳定：无陷阱时 N=4 已经大幅缩小 M0 与 MM 的差距；陷阱比例为 0.40 时，M0 在 N=4 仍明显低于 MM，而 N=16 才接近高记忆性能。这个结果支持‘冗余能够补偿记忆，但共同失败会提高补偿成本’。",
    "",
    "### B线：长期持存",
    "",
    "下表是 φ=0.30、无记忆成本的结果；区间为重复间 95% 区间。",
    "",
    "| N | 记忆 | 灭绝率 | 最终种群 | log 增长率 |",
    "|---:|---|---:|---:|---:|",
]
for n, memory in [(1,'M0'),(1,'M16'),(16,'M0'),(16,'M16'),(64,'M0'),(64,'M16')]:
    r = row_b(n, memory)
    lines.append(f"| {n} | {memory} | {ci(r,'extinct')} | {ci(r,'final_population')} | {ci(r,'log_growth_rate')} |")
lines += [
    "",
    "B线同样保留了三种状态：低 N/低记忆更容易灭绝；中等 N 和中等记忆提高最终种群和增长率；N=64 的资源竞争使增长率下降，即使短期灭绝率较低。",
    "",
    "## 解释",
    "",
    "A线的结果主要反映‘至少一个个体成功’的冗余效应。B线加入能量、资源和繁殖后，种群数量出现竞争成本，因此不能用 A线的单调成功概率替代长期生态结论。",
    "",
    "这些结果与有限记忆随机搜索、协作搜索和空间记忆生态模型的研究方向一致，但本实验的贡献候选是把共同陷阱相关性、个体记忆、种群冗余和长期持存放在同一个可控框架内。[Sakiyama & Gunji 2018](https://doi.org/10.1098/rsos.171057)、[Feinerman & Korman 2012](https://arxiv.org/abs/1205.4545)、[Riotte-Lambert et al. 2017](https://pmc.ncbi.nlm.nih.gov/articles/PMC5719166/)",
    "",
    "## 统计边界",
    "",
    "扩展实验把 A线和 B线每条件重复都从 10 增加到 100，区间明显比上一轮稳定。但当前区间仍按重复样本计算，没有将环境种子作为更高层级的随机效应纳入模型，因此下一步仍应使用分层逻辑回归、环境随机效应和生存分析。",
    "",
    "## 下一步",
    "",
    "1. 对关键 Pareto 边界条件扩展到每条件 200–1,000 个环境重复。",
    "2. 加入 G3 共享轨迹场，区分纯数量冗余与分布式记忆。",
    "3. 替换随机方格环境为随机几何图和动态障碍。",
    "4. 用分层模型估计 N×M×共同陷阱相关性的交互效应。",
    "5. 将‘最小记忆’定义为达到目标灭绝概率或增长率的阈值，而不是单次搜索成功阈值。",
    "",
    "## 文件",
    "",
    "- `summary_A_expanded.csv`：A线扩展汇总。",
    "- `summary_B_expanded.csv`：B线扩展汇总。",
    "- `A_expanded_success_CI.png`：A线带区间图。",
    "- `B_expanded_persistence_CI.png`：B线带区间图。",
    "- `RUN_LOG_EXPANDED.md`：扩展运行日志。",
]
(OUT / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(OUT / "REPORT.md")
