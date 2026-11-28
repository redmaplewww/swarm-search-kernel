"""Render readable visual acceptance artifacts for the WENO search trace."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
from matplotlib.font_manager import FontProperties


ROOT = Path(__file__).resolve().parent
ARTIFACTS = ROOT / "artifacts" / "weno_research"
OUT = ROOT / "artifacts" / "weno_research"
EVENTS = json.loads((ARTIFACTS / "events.json").read_text(encoding="utf-8"))
CATALOG = {
    item["id"]: item
    for item in json.loads((ARTIFACTS / "catalog.json").read_text(encoding="utf-8"))
}

FONT = FontProperties(fname=r"C:\Windows\Fonts\Noto Sans SC (TrueType).otf")
FONT_BOLD = FontProperties(fname=r"C:\Windows\Fonts\Noto Sans SC Bold (TrueType).otf")

COLORS = {
    "goal": (0.31, 0.27, 0.86),
    "process": (0.88, 0.95, 1.00),
    "process_edge": (0.03, 0.52, 0.78),
    "decision": (1.00, 0.95, 0.78),
    "decision_edge": (0.96, 0.62, 0.04),
    "result": (0.86, 0.98, 0.89),
    "result_edge": (0.13, 0.70, 0.31),
    "risk": (1.00, 0.89, 0.91),
    "risk_edge": (0.96, 0.35, 0.48),
    "text": (0.08, 0.13, 0.20),
    "muted": (0.35, 0.40, 0.48),
    "grid": (0.83, 0.86, 0.91),
}

DOMAIN = {
    "foundations": "FND",
    "weights": "WGT",
    "families": "FAM",
    "meshes": "MSH",
    "structure": "STR",
    "applications": "APP",
    "computing": "HPC",
    "learning": "ML",
    "frontier": "FRN",
}

SHORT_TITLE = {
    "aweno2025": "A-WENO",
    "deep_smoothness2023": "Deep smooth",
    "atmosphere2021": "Atmos FV",
    "entropy2024": "DSP entropy",
    "gpu2023": "GPU DNS",
    "wcns_t2022": "WCNS-T",
    "weno_ao_unstructured2020": "AO unstruct",
    "weno_ism2022": "WENO-ISM",
    "henrick2005": "mapped WENO",
    "cell_vertex2026": "cell-vertex",
    "deep_weno2021": "Deep WENO",
    "ocean2024": "Ocean",
    "tt2025": "Tensor-Train",
    "weno_ismesh2020": "IS-Mesh",
    "weno_loc2020": "LOC-Z",
    "ml2020": "ML weights",
    "rbf_weno2025": "RBF-WENO",
    "weno_nip2020": "WENO-NIP",
    "ml_weno5_2024": "ML-WENO5",
    "weno5is_thinc2026": "WENO-THINC",
    "weno_zn2022": "WENO-ZN",
    "ader_weno_amr2013": "ADER-AMR",
    "drystates2011": "dry-state",
    "jiang_shu1996": "WENO-JS",
    "wcns_nn2025": "WCNS-NN",
    "weno_zplusm2021": "WENO-Z+M",
    "ale_ader_weno2014": "ALE-ADER",
    "bandwidth2006": "bandwidth",
    "cweno2002": "CWENO",
    "liu1994": "WENO 1994",
    "mhd2009": "DF-WENO",
    "cweno_nonuniform2008": "nonuniform",
    "hweno2004": "HWENO",
    "incompressible2009": "incompress",
    "multicomponent2006": "multicomponent",
    "shu2009": "review",
    "dumbser_kaser2007": "unstruct FV",
    "pantano2006": "LES-AMR",
    "positivity2012": "positivity",
    "teno2016": "TENO",
    "borges2008": "WENO-Z",
    "projection2016": "projection",
    "teno8_2017": "TENO8",
    "viscous_multicomponent2014": "viscous multi",
    "wcns2000": "WCNS",
    "wellbalanced2007": "well-balanced",
    "weno_ns2012": "WENO-NS",
    "weno_ao_structured": "WENO-AO",
    "weno_aon2018": "WENO-AON",
    "weno_cu6_2010": "WENO-CU6",
    "weno_theta2018": "WENO-theta",
}


def catalog_item(option_id: str) -> dict:
    return CATALOG.get(option_id, CATALOG.get(option_id.removeprefix("weno-"), {}))


def rounded_box(ax, xy, width, height, face, edge, radius=0.04, lw=1.5):
    patch = FancyBboxPatch(
        xy,
        width,
        height,
        boxstyle=f"round,pad=0.012,rounding_size={radius}",
        facecolor=face,
        edgecolor=edge,
        linewidth=lw,
        transform=ax.transAxes,
        clip_on=False,
    )
    ax.add_patch(patch)
    return patch


def arrow(ax, start, end, color=COLORS["process_edge"], style="-|>", lw=1.8):
    ax.add_patch(
        FancyArrowPatch(
            start,
            end,
            transform=ax.transAxes,
            arrowstyle=style,
            mutation_scale=13,
            linewidth=lw,
            color=color,
            connectionstyle="arc3,rad=0",
            clip_on=False,
        )
    )


def draw_card(ax, x, y, w, h, title, body, kind="process", number=None):
    if kind == "decision":
        face, edge = COLORS["decision"], COLORS["decision_edge"]
    elif kind == "result":
        face, edge = COLORS["result"], COLORS["result_edge"]
    elif kind == "risk":
        face, edge = COLORS["risk"], COLORS["risk_edge"]
    else:
        face, edge = COLORS["process"], COLORS["process_edge"]
    rounded_box(ax, (x, y), w, h, face, edge)
    title_text = f"{number}  {title}" if number else title
    ax.text(x + 0.02, y + h - 0.035, title_text, ha="left", va="top", fontproperties=FONT_BOLD, fontsize=11, color=COLORS["text"], transform=ax.transAxes)
    ax.text(x + 0.02, y + h - 0.095, body, ha="left", va="top", fontproperties=FONT, fontsize=8.2, color=COLORS["text"], linespacing=1.45, transform=ax.transAxes)


def render_depth_map() -> Path:
    fig, ax = plt.subplots(figsize=(18, 17), dpi=160)
    ax.set_axis_off()
    fig.patch.set_facecolor("white")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    fig.text(0.045, 0.975, "WENO 检索搜索深度：D1–D8 展开", fontproperties=FONT_BOLD, fontsize=20, color=COLORS["text"])
    fig.text(0.045, 0.953, "每张卡片对应一个模块阶段；箭头表示实际控制流，黄色卡片是决策点。", fontproperties=FONT, fontsize=10.5, color=COLORS["muted"])

    cards = [
        ("D0", "用户目标", "全面检索流体力学方向 WENO\n输出：发展现状、方法族、应用和前沿"),
        ("D1", "目标向量化", "10 个 token\n8 个研究义务\n4 个约束\n证据阈值 0.70\nopen_world=1；bridge_required=1"),
        ("D2", "搜索域构建", "9 个组件：FND / WGT / FAM / MSH / STR\nAPP / HPC / ML / FRN\n每个组件绑定候选生成器"),
        ("D3", "渐进扩展", "progressive widening\nwidth=max(1, floor(2×(visits+1)^0.5))\n去重后进入 frontier\n实际形成 51 个文献候选"),
        ("D4", "跨域候选", "生成尚未检查的组件对桥接\n当前采用 foundations 作为枢纽\n8 个桥接候选进入 frontier"),
        ("D5", "frontier 调度", "对每个候选计算 gain、uncertainty、cost、risk\nnovelty：bridge=1.0，普通候选=0.85\nexploration=0.85\n选择最高分候选"),
        ("D6", "候选执行", "executor 读取候选元数据\n生成 Observation：success、facts、URL、贡献摘要\n文献候选 evidence=0.95\n桥接候选 evidence=0.93"),
        ("D7", "证据验证", "passed = success AND evidence≥0.70\n匹配事实与 8 个 obligations\n本次 59/59 threshold_met\n没有 rejected / blocked"),
        ("D8", "账本与状态更新", "写入 status、obligation_evidence、visits、reward\n记录事件和 checkpoint\n检查 coverage、连通性、预算、frontier"),
        ("D9", "停止与输出", "8/8 义务覆盖\n9/9 搜索域可达\ncoverage=1.0\n59 verified；frontier=0；blocked=0\nall_obligations_verified"),
    ]
    positions = [(0.05, 0.77), (0.275, 0.77), (0.50, 0.77), (0.725, 0.77), (0.05, 0.48), (0.275, 0.48), (0.50, 0.48), (0.725, 0.48), (0.275, 0.19), (0.725, 0.19)]
    w, h = 0.20, 0.17
    for i, (num, title, body) in enumerate(cards):
        kind = "result" if num == "D9" else "decision" if num == "D7" else "process"
        if num == "D0":
            kind = "result"
        x, y = positions[i]
        draw_card(ax, x, y, w, h, title, body, kind=kind, number=num)

    # Actual control-flow arrows, routed through the grid.
    centers = {num: (positions[i][0] + w / 2, positions[i][1] + h / 2) for i, (num, *_rest) in enumerate(cards)}
    for a, b in [("D0", "D1"), ("D1", "D2"), ("D2", "D3"), ("D3", "D4"), ("D4", "D5"), ("D5", "D6"), ("D6", "D7"), ("D7", "D8")]:
        xa, ya = centers[a]; xb, yb = centers[b]
        if abs(ya - yb) < 0.01:
            arrow(ax, (xa + w / 2, ya), (xb - w / 2, yb))
    arrow(ax, (centers["D3"][0] - 0.03, positions[3][1]), (centers["D4"][0] + w / 2, positions[4][1] + h), color=COLORS["process_edge"])
    arrow(ax, (centers["D7"][0], positions[7][1]), (centers["D8"][0] - w / 2, centers["D8"][1] + h / 2), color=COLORS["decision_edge"])
    arrow(ax, (centers["D8"][0] + w / 2, centers["D8"][1]), (centers["D9"][0] - w / 2, centers["D9"][1]), color=COLORS["result_edge"])
    ax.text(0.05, 0.105, "实际判定：D7 所有候选都通过；D8 先后检查义务覆盖、组件可达、预算和 frontier；D9 满足覆盖+连通后停止。", fontproperties=FONT, fontsize=10, color=COLORS["muted"], transform=ax.transAxes)
    ax.text(0.05, 0.075, "图例：蓝=过程，黄=判定，绿=结果，红=风险/未触发分支。", fontproperties=FONT, fontsize=9.5, color=COLORS["muted"], transform=ax.transAxes)
    path = OUT / "WENO_SEARCH_DEPTH_MAP.png"
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    fig.savefig(OUT / "WENO_SEARCH_DEPTH_MAP.svg", bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def render_event_trajectory() -> Path:
    fig, axes = plt.subplots(5, 1, figsize=(23, 12), dpi=160, gridspec_kw={"height_ratios": [1, 1, 1, 1, 0.42]})
    fig.patch.set_facecolor("white")
    fig.suptitle("WENO 实际搜索事件轨迹：E01–E59", fontproperties=FONT_BOLD, fontsize=20, color=COLORS["text"], y=0.985)
    fig.text(0.045, 0.955, "拆成四条阶段带，节点只保留事件编号、搜索域和短标题；完整标题在 Markdown 事件表中。", fontproperties=FONT, fontsize=10.5, color=COLORS["muted"])
    ranges = [(1, 17, "P1  跨域探索"), (18, 34, "P2  义务补齐"), (35, 51, "P3  目录收束"), (52, 59, "P4  跨域桥接")]
    for ax, (start, end, phase) in zip(axes[:4], ranges):
        ax.set_axis_off()
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
        ax.text(0.01, 0.80, phase, fontproperties=FONT_BOLD, fontsize=11, color=COLORS["text"], transform=ax.transAxes)
        count = end - start + 1
        left, right = 0.10, 0.98
        gap = (right - left) / max(1, count - 1)
        y = 0.44
        for idx in range(start, end + 1):
            event = EVENTS[idx - 1]
            oid = event["option_id"]
            is_bridge = oid.startswith("weno-bridge-")
            comp = "BRG" if is_bridge else DOMAIN.get(event["component_id"], event["component_id"][:3].upper())
            key = oid.replace("weno-", "")
            title = "bridge" if is_bridge else SHORT_TITLE.get(key, catalog_item(oid).get("title", key)[:13])
            x = left + (idx - start) * gap
            if is_bridge:
                face, edge = COLORS["decision"], COLORS["decision_edge"]
            else:
                face, edge = COLORS["process"], COLORS["process_edge"]
            rounded_box(ax, (x - 0.027, y - 0.19), 0.054, 0.30, face, edge, radius=0.012, lw=1.0)
            ax.text(x, y + 0.045, f"E{idx:02d}", ha="center", va="center", fontproperties=FONT_BOLD, fontsize=8.3, color=COLORS["text"], transform=ax.transAxes)
            ax.text(x, y - 0.035, comp, ha="center", va="center", fontproperties=FONT_BOLD, fontsize=6.5, color=COLORS["text"], transform=ax.transAxes)
            ax.text(x, y - 0.12, title[:10], ha="center", va="center", fontproperties=FONT, fontsize=7.0, color=COLORS["muted"], transform=ax.transAxes)
            if idx < end:
                ax.annotate(
                    "",
                    xy=(x + gap - 0.027, y - 0.04),
                    xytext=(x + 0.027, y - 0.04),
                    xycoords=ax.transAxes,
                    textcoords=ax.transAxes,
                    arrowprops={"arrowstyle": "-|>", "mutation_scale": 8, "linewidth": 1.1, "color": COLORS["process_edge"]},
                )
    axes[4].set_axis_off()
    axes[4].text(0.01, 0.68, "实际决策结果", fontproperties=FONT_BOLD, fontsize=11, color=COLORS["text"], transform=axes[4].transAxes)
    axes[4].text(0.18, 0.68, "51 文献候选：verified / evidence=0.95", fontproperties=FONT, fontsize=10.5, color=COLORS["text"], transform=axes[4].transAxes)
    axes[4].text(0.52, 0.68, "8 桥接检查：verified / evidence=0.93", fontproperties=FONT, fontsize=10.5, color=COLORS["text"], transform=axes[4].transAxes)
    axes[4].text(0.84, 0.68, "STOP：coverage=1.0", fontproperties=FONT_BOLD, fontsize=10.5, color=COLORS["result_edge"], transform=axes[4].transAxes)
    axes[4].text(0.01, 0.15, "蓝色=普通候选；黄色=桥接事件。E01–E59 顺序来自事件流，不按论文年份排序。", fontproperties=FONT, fontsize=9.5, color=COLORS["muted"], transform=axes[4].transAxes)
    path = OUT / "WENO_EVENT_TRAJECTORY.png"
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    fig.savefig(OUT / "WENO_EVENT_TRAJECTORY.svg", bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


if __name__ == "__main__":
    print(render_depth_map())
    print(render_event_trajectory())
