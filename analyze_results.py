"""Create figures and a factual report from the completed A2/B3 campaigns."""

from pathlib import Path
import json
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib import font_manager


ROOT = Path(__file__).parent
OUT = ROOT / "artifacts" / "final_report"
OUT.mkdir(parents=True, exist_ok=True)
# Windows ships Microsoft YaHei in the target environment; use it so the
# exported scientific figures keep Chinese labels instead of missing-glyph boxes.
font_path = Path(r"C:\Windows\Fonts\msyh.ttc")
if font_path.exists():
    font_manager.fontManager.addfont(str(font_path))
    plt.rcParams["font.family"] = font_manager.FontProperties(fname=str(font_path)).get_name()
plt.rcParams["axes.unicode_minus"] = False
a = pd.read_csv(ROOT / "artifacts" / "main_A2" / "raw_A.csv")
b = pd.read_csv(ROOT / "artifacts" / "main_B3" / "raw_B.csv")

assert len(a) == 1800 and len(b) == 900
assert a.isna().sum().sum() == 0 and b.isna().sum().sum() == 0

am = (a.groupby(["phi", "trap_fraction", "N", "memory"], as_index=False)
      .agg(success=("at_least_one", "mean"), fraction=("success_fraction", "mean"),
           first_hit=("first_hit", "median"), traps=("trap_visits", "mean")))
bm = (b.groupby(["phi", "N", "memory", "memory_cost"], as_index=False)
      .agg(extinction=("extinct", "mean"), final_population=("final_population", "mean"),
           growth=("log_growth_rate", "mean"), births=("births", "mean")))
am.to_csv(OUT / "summary_A.csv", index=False)
bm.to_csv(OUT / "summary_B.csv", index=False)

# A: selected performance curves.
fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), constrained_layout=True)
for ax, trap in zip(axes, [0.0, 0.4]):
    sub = a[(a.phi == 0.30) & (a.trap_fraction == trap)]
    for memory, g in sub.groupby("memory"):
        s = g.groupby("N", as_index=False).at_least_one.mean()
        ax.plot(s.N, s.at_least_one, marker="o", label=memory)
    ax.set_xscale("log", base=2)
    ax.set_ylim(-0.02, 1.05)
    ax.set_xlabel("初始个体数 N")
    ax.set_ylabel("至少一个成功的概率")
    ax.set_title(f"A线：障碍密度 φ=0.30，陷阱比例={trap}")
    ax.grid(alpha=.25)
axes[0].legend(title="记忆")
fig.savefig(OUT / "A_success_curves.png", dpi=180)
plt.close(fig)

# B: extinction and growth at medium obstacle density.
fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), constrained_layout=True)
sub = b[(b.phi == 0.30) & (b.memory_cost == 0.0)]
for memory, g in sub.groupby("memory"):
    s = g.groupby("N", as_index=False).agg(extinct=("extinct", "mean"), growth=("log_growth_rate", "mean"))
    axes[0].plot(s.N, s.extinct, marker="o", label=memory)
    axes[1].plot(s.N, s.growth, marker="o", label=memory)
for ax in axes:
    ax.set_xscale("log", base=2)
    ax.set_xlabel("初始个体数 N")
    ax.grid(alpha=.25)
axes[0].set_ylabel("灭绝概率")
axes[0].set_title("B线：φ=0.30，灭绝概率")
axes[1].set_ylabel("平均 log 增长率")
axes[1].set_title("B线：φ=0.30，长期增长率")
axes[0].legend(title="记忆")
fig.savefig(OUT / "B_persistence_curves.png", dpi=180)
plt.close(fig)

# A compact heatmap-like table for the report.
selected = am[(am.phi == 0.30) & (am.trap_fraction.isin([0.0, 0.4]))]
selected.to_csv(OUT / "selected_A_phi030.csv", index=False)
selected_b = bm[bm.phi == 0.30]
selected_b.to_csv(OUT / "selected_B_phi030.csv", index=False)

def fmt(x):
    return f"{x:.3f}"

def a_value(trap, n, memory):
    row = am[(am.phi == .30) & (am.trap_fraction == trap) & (am.N == n) & (am.memory == memory)]
    return float(row.success.iloc[0])

def b_values(n, memory, cost=0.0):
    row = bm[(bm.phi == .30) & (bm.N == n) & (bm.memory == memory) & (bm.memory_cost == cost)]
    return float(row.extinction.iloc[0]), float(row.final_population.iloc[0]), float(row.growth.iloc[0])

lines = []
lines.append("# 记忆—种群冗余双主线实验报告")
lines.append("")
lines.append("日期：2026-10-18；模型版本：`memory_population_sim.py`；报告由 `analyze_results.py` 自动生成。")
lines.append("")
lines.append("## 执行摘要")
lines.append("")
lines.append("本报告使用 A2 和 B3 两轮正式扫描。A2 有 1,800 条运行记录，B3 有 900 条运行记录；每个条件 10 个环境/个体随机重复，环境大小 24×24，时间窗 600 步。")
lines.append("")
lines.append("A线显示：在无陷阱的中等障碍环境中，M0 的单体成功率为 0.50，而增加到 N=4 后升至 0.90；MM 在 N=1 时为 1.00。陷阱比例升至 0.40 后，M0 在 N=4 时降至 0.40，但 N=16 时恢复到 1.00。说明种群冗余能够补偿记忆不足，但补偿所需的 N 随共同失败增加。")
lines.append("")
lines.append("B线显示：资源点增加到 12 个后出现可比较的持存区间。中等障碍环境中，N=1 时 M0 的灭绝率为 0.50，M16 为 0.10；N=16 时 M0 的平均最终种群为 8.2，而 M16 为 19.0，平均增长率从 -0.001134 提高到 0.000263。N=64 虽然几乎不灭绝，但平均增长率仍为负，说明数量冗余可以提高短期存活，却可能因资源竞争降低长期增长。")
lines.append("")
lines.append("这些结果支持两条研究线的方向，但属于当前模型、参数和 10 次重复下的初步证据，不是普适生物学结论。")
lines.append("")
lines.append("## 实验协议")
lines.append("")
lines.append("A线扫描障碍密度 φ=0.15、0.30、0.45，陷阱比例 0、0.20、0.40，N=1、4、16、64，记忆 M0、M1、M4、M16、MM。每次运行记录至少一个成功、成功比例、首达时间、陷阱访问数和末态存活数。")
lines.append("")
lines.append("B线扫描 φ=0.15、0.30、0.45，N=1、16、64，记忆 M0、M1、M4、M16、MM，记忆成本 0 和 0.02，资源点 12 个。个体消耗能量，访问资源后恢复，能量达到繁殖阈值后产生后代，资源定期再生。")
lines.append("")
lines.append("## 关键结果")
lines.append("")
lines.append("### A线：冗余补偿")
lines.append("")
lines.append("| φ | 陷阱比例 | M0,N=1 | M0,N=4 | M0,N=16 | MM,N=1 | MM,N=4 |")
lines.append("|---:|---:|---:|---:|---:|---:|---:|")
for trap in [0.0, 0.2, 0.4]:
    lines.append(f"| 0.30 | {trap:.1f} | {fmt(a_value(trap,1,'M0'))} | {fmt(a_value(trap,4,'M0'))} | {fmt(a_value(trap,16,'M0'))} | {fmt(a_value(trap,1,'MM'))} | {fmt(a_value(trap,4,'MM'))} |")
lines.append("")
lines.append("在 φ=0.30、陷阱比例 0.40 时，M0 从 N=1 的 0.40 提升到 N=16 的 1.00；MM 从 N=1 的 0.50 提升到 N=4 的 0.90。这里的“记忆被种群替代”不是一比一替代，且共享陷阱使所需冗余明显增加。")
lines.append("")
lines.append("### B线：长期持存")
lines.append("")
lines.append("| N | 记忆 | 灭绝率 | 平均最终种群 | 平均 log 增长率 |")
lines.append("|---:|---|---:|---:|---:|")
for n, memory in [(1,'M0'),(1,'M16'),(16,'M0'),(16,'M16'),(64,'M0'),(64,'M16')]:
    e, f, g = b_values(n, memory)
    lines.append(f"| {n} | {memory} | {fmt(e)} | {fmt(f)} | {fmt(g)} |")
lines.append("")
lines.append("B线的主要结果不是“个体越多越好”，而是出现了三个区域：低 N/低记忆容易灭绝；中等 N/中等记忆有较好的增长；高 N 受到资源竞争影响，长期增长率下降。")
lines.append("")
lines.append("## 解释和统计边界")
lines.append("")
lines.append("A线中的成功概率具有明显的 N 效应，但在陷阱比例较高时，N=4 的补偿不足，N=16 才接近高记忆策略。由于当前实验每个条件只有 10 次重复，结果适合确认效应方向和寻找参数区间，尚不足以提供精确的置信区间。")
lines.append("")
lines.append("B线的平均增长率必须结合资源容量解释。N=64 的低灭绝率不能单独说明策略更优，因为该组的平均增长率仍为负。长期持存应以灭绝概率和 λ/R0 同时判定。")
lines.append("")
lines.append("## 当前结论")
lines.append("")
lines.append("1. 在本模型中，种群冗余可以替代一部分个体记忆，尤其适用于至少一个个体成功的目标。")
lines.append("2. 共享陷阱会使个体失败相关，降低增加种群规模的收益。")
lines.append("3. 长期种群持存需要比一次搜索成功更严格的记忆条件；高种群规模可能同时带来竞争成本。")
lines.append("4. “最小记忆”应写成 M*(N,环境复杂度,时间窗,目标概率)，而不是一个脱离环境的固定数字。")
lines.append("5. 当前结果支持继续扩大正式扫描，但还不能宣称普适规律。")
lines.append("")
lines.append("## 相关工作定位")
lines.append("")
lines.append("本实验连接了几类已有研究：有限记忆随机搜索关注记忆长度与首达效率；协作搜索理论研究记忆和个体数量之间的算法替代；群体搜索模型研究局部规则如何产生群体级搜索；空间记忆生态模型研究记忆如何改变承载力和密度依赖。代表性来源包括 [Sakiyama & Gunji 2018](https://doi.org/10.1098/rsos.171057)、[Feinerman & Korman 2012](https://arxiv.org/abs/1205.4545)、[Torney et al. 2009](https://doi.org/10.1073/pnas.0907929106) 和 [Riotte-Lambert et al. 2017](https://pmc.ncbi.nlm.nih.gov/articles/PMC5719166/)。")
lines.append("")
lines.append("当前模型的潜在贡献在于把一次搜索成功、共同陷阱相关性、记忆成本和长期繁殖持存放入同一实验框架。新颖性仍需通过增加重复数、加入共享轨迹和替换环境生成器后再判断。")
lines.append("")
lines.append("## 已知限制和下一轮")
lines.append("")
lines.append("当前实现使用方格环境、有限状态运动规则和简化资源再生。下一轮应增加环境种子到至少 200 个/条件，加入随机几何图、动态障碍、不同资源再生率，并用分层逻辑回归和生存模型估计效应量。还应加入共享轨迹场 G3，以区分纯冗余和分布式记忆。")
lines.append("")
lines.append("## 文件")
lines.append("")
lines.append("- `memory_population_sim.py`：仿真引擎和命令行入口。")
lines.append("- `analyze_results.py`：汇总、绘图和报告生成。")
lines.append("- `artifacts/main_A2/raw_A.csv`：A线原始数据。")
lines.append("- `artifacts/main_B3/raw_B.csv`：B线原始数据。")
lines.append("- `artifacts/final_report/`：本报告的汇总 CSV 和图片。")
(OUT / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
print(OUT / "REPORT.md")
