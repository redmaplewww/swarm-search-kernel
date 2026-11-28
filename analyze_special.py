"""Analyze G0/G3 shared-trail and dynamic-obstacle ablation."""

from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib import font_manager

ROOT = Path(__file__).parent
OUT = ROOT / "artifacts" / "special_report"
OUT.mkdir(parents=True, exist_ok=True)
font_path = Path(r"C:\Windows\Fonts\msyh.ttc")
if font_path.exists():
    font_manager.fontManager.addfont(str(font_path))
    plt.rcParams["font.family"] = font_manager.FontProperties(fname=str(font_path)).get_name()
plt.rcParams["axes.unicode_minus"] = False

d = pd.read_csv(ROOT / "artifacts" / "paper_special" / "raw_special.csv")
assert len(d) == 3840 and d.isna().sum().sum() == 0
rng = np.random.default_rng(20261022)

keys = ["style", "dynamic_rate", "group_mode", "N"]
rows = []
for group_keys, g in d.groupby(keys):
    if not isinstance(group_keys, tuple): group_keys = (group_keys,)
    row = dict(zip(keys, group_keys))
    envs = list(g.groupby("env_rep"))
    vals = np.array([eg.at_least_one.mean() for _, eg in envs])
    idx = rng.integers(0, len(vals), size=(3000, len(vals)))
    boot = vals[idx].mean(axis=1)
    row.update({"n_env": len(vals), "success_mean": vals.mean(),
                "success_ci_low": np.quantile(boot, .025),
                "success_ci_high": np.quantile(boot, .975),
                "env_var": vals.var(ddof=1)})
    rows.append(row)
s = pd.DataFrame(rows)
s.to_csv(OUT / "summary_special.csv", index=False)

fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), constrained_layout=True)
for ax, style in zip(axes, ["bernoulli", "blocks"]):
    sub = s[s.style == style] if False else s[s["style"] == style]
    for (dynamic, group), g in sub.groupby(["dynamic_rate", "group_mode"]):
        g = g.sort_values("N")
        label = f"{group}, ν={dynamic}"
        ax.plot(g.N, g.success_mean, marker="o", label=label)
        ax.fill_between(g.N, g.success_ci_low, g.success_ci_high, alpha=.10)
    ax.set_xscale("log", base=2)
    ax.set_ylim(-.02, 1.02)
    ax.set_xlabel("初始个体数 N")
    ax.set_ylabel("至少一个成功的概率")
    ax.set_title(f"{style} 障碍")
    ax.grid(alpha=.25)
axes[0].legend(fontsize=8)
fig.savefig(OUT / "G0_G3_dynamic.png", dpi=180)
plt.close(fig)

def row(style, dynamic, group, n):
    return s[(s["style"] == style) & (s.dynamic_rate == dynamic) &
             (s.group_mode == group) & (s.N == n)].iloc[0]

lines = [
    "# G0/G3 与动态障碍消融报告", "",
    "实验固定 φ=0.30、陷阱比例 0.40、M0；每个条件 60 个环境，每环境 4 个独立个体随机重复。",
    "G0 表示纯数量冗余，G3 表示共享轨迹场；动态率 ν 表示每步改变一个障碍格的概率。", "",
    "| 环境 | ν | 群体模式 | N=4 | N=16 |",
    "|---|---:|---|---:|---:|",
]
for style in ["bernoulli", "blocks"]:
    for dynamic in [0.0, .02]:
        for group in ["G0", "G3"]:
            vals=[]
            for n in [4,16]:
                r=row(style,dynamic,group,n)
                vals.append(f"{r.success_mean:.3f} ({r.success_ci_low:.3f}–{r.success_ci_high:.3f})")
            lines.append(f"| {style} | {dynamic:.2f} | {group} | {vals[0]} | {vals[1]} |")
lines += [
    "", "## 解释边界", "",
    "G3 只有在同一环境、同一 N 和同一动态率下超过 G0，才可解释为共享轨迹提供了额外信息；如果 G3 只改变了个体路径相关性但没有提高至少一个成功概率，应把它报告为行为改变而不是性能提升。",
    "", "## 文件", "",
    "- `summary_special.csv`：层级 bootstrap 汇总。",
    "- `G0_G3_dynamic.png`：共享轨迹和动态障碍图。",
    "- `paper_special/raw_special.csv`：原始记录。",
]
(OUT / "REPORT.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
print(OUT / "REPORT.md")
