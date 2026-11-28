"""Build the evidence-bounded MD metal-fracture literature review artifact."""

from __future__ import annotations

import json
import re
from pathlib import Path


ROOT = Path("artifacts/md_fracture_review_2026-10-30")
CATALOG = ROOT / "supplemental_metadata" / "catalog.json"
OUT = ROOT / "literature_review.md"
SELECTED = [
    ("R1", "1993", "Fracture properties of metals and alloys from molecular dynamics simulations", "10.1016/0921-5093(93)90371-k", "metadata"),
    ("R2", "1997", "Molecular dynamics simulation of fractures using an N-body potential", "10.1080/095008397179480", "metadata_abstract"),
    ("R3", "2000", "Molecular Dynamics Study on Mechanical Properties and Fracture in Amorphous Metal", "10.2514/2.1012", "metadata_abstract"),
    ("R4", "2001", "Critical behavior in spallation failure of metals", "10.1103/PhysRevB.63.060103", "metadata_abstract"),
    ("R5", "2002", "Intergranular fracture in nanocrystalline metals", "10.1103/PhysRevB.66.060101", "metadata_abstract"),
    ("R6", "2004", "Effect of stress triaxiality on void growth in dynamic fracture of metals", "10.1103/PhysRevB.69.134101", "metadata_abstract"),
    ("R7", "2004", "Onset of Void Coalescence during Dynamic Fracture of Ductile Metals", "10.1103/PhysRevLett.93.245503", "metadata_abstract"),
    ("R8", "2004", "Molecular dynamics investigation of the fracture behavior of nanocrystalline alpha-Fe", "10.1103/PhysRevB.69.134110", "metadata_abstract"),
    ("R9", "2005", "Three-dimensional molecular dynamics simulations of void coalescence during dynamic fracture of ductile metals", "10.1103/PhysRevB.71.064112", "metadata_abstract"),
    ("R10", "2007", "Atomistic simulations of crack nucleation and intergranular fracture in bulk nanocrystalline nickel", "10.1103/PhysRevB.76.024113", "metadata_abstract"),
    ("R11", "2009", "The effect of nanoscale twin boundaries on fracture toughness in nanocrystalline Ni", "10.1088/0957-4484/21/3/035706", "metadata_abstract"),
    ("R12", "2012", "Atomistic modeling of penny-shaped and through-thickness cracks in bcc iron", "10.1088/0965-0393/20/7/075004", "metadata_abstract"),
    ("R13", "2013", "Atomistic scale fracture behaviours in hierarchically nanotwinned metals", "10.1080/14786435.2013.805278", "metadata_abstract"),
    ("R14", "2014", "Comparative study of embedded atom potentials for atomistic simulations of fracture in alpha-iron", "10.1088/0965-0393/22/4/045002", "metadata_abstract"),
    ("R15", "2015", "Atomistic aspects of fracture", "10.1007/s10704-015-9988-2", "metadata_abstract_review"),
    ("R16", "2015", "Fracture and fracture toughness of nanopolycrystalline metals produced by severe plastic deformation", "10.1098/rsta.2014.0366", "metadata_abstract_review"),
    ("R17", "2019", "On the transition of fracture toughness in metallic materials with thickness: An atomistic viewpoint", "10.1016/j.commatsci.2019.109268", "metadata"),
    ("R18", "2021", "Interfacial Fatigue Fracture of Dissimilar Metals Studied by Molecular Dynamics Simulation and Experiment", "10.1115/1.0004285v", "metadata"),
    ("R19", "2021", "Atomistic studies of ductile fracture of a single crystalline cantor alloy containing a crack at cryogenic temperatures", "10.1016/j.engfracmech.2021.108120", "metadata"),
    ("R20", "2022", "Spall Fracture of Solid and Molten Copper: Molecular Dynamics, Mechanical Model and Strain Rate Dependence", "10.3390/met12111878", "metadata"),
    ("R21", "2022", "Molecular dynamics study on spallation fracture in single crystal and nanocrystalline tin", "10.1063/5.0099331", "metadata_abstract"),
    ("R22", "2023", "Nanoscale ductile fracture and associated atomistic mechanisms in a body-centered cubic refractory metal", "10.1038/s41467-023-41090-3", "metadata_abstract"),
    ("R23", "2023", "Voids Development in Metals: Numerical Modelling", "10.3390/ma16144998", "metadata_abstract_review"),
    ("R24", "2023", "A Review on the Adiabatic Shear Banding Mechanism in Metals and Alloys Considering Microstructural Characteristics, Morphology and Fracture", "10.3390/met13121988", "metadata_abstract_review"),
    ("R25", "2024", "The Effect of Impact Load on the Atomistic Scale Fracture Behavior of Nanocrystalline bcc Iron", "10.3390/nano14040370", "metadata_abstract"),
    ("R26", "2025", "Influence of Ca and Zn on fracture stress of crack in the interface of bi-crystal Mg with atomistic simulation", "10.1016/j.tafmec.2024.104820", "metadata"),
    ("R27", "2026", "Tensile Properties and Fracture Behavior of Nanocrystalline Ni85W15 Alloys Investigated via Molecular Dynamics Simulations", "10.2320/matertrans.mt-m2025117", "metadata"),
]

MANUAL = [
    ("R28", "1993", "Instability in dynamic fracture", "https://doi.org/10.1103/PhysRevLett.71.2417", "swarm_verified_seed"),
    ("R29", "1996", "Mechanism of brittle fracture in atomistic simulations", "https://doi.org/10.1103/PhysRevLett.76.2318", "swarm_verified_seed"),
    ("R30", "2001", "Atomistic simulations of dynamic fracture", "https://doi.org/10.1103/PhysRevLett.87.045502", "swarm_verified_seed"),
    ("N1", "—", "LAMMPS crack and fracture documentation", "https://docs.lammps.org/Howto_cracks.html", "technical_resource"),
    ("N2", "—", "NIST Interatomic Potentials Repository", "https://www.ctcms.nist.gov/potentials/", "technical_resource"),
    ("N3", "—", "NASA Technical Reports Server search route", "https://ntrs.nasa.gov/search?q=molecular%20dynamics%20metal%20fracture", "technical_resource"),
    ("N4", "—", "OSTI technical literature search route", "https://www.osti.gov/search/semantic:%22molecular%20dynamics%22%20fracture%20metal", "technical_resource"),
]


def normalize_doi(value: str) -> str:
    return value.lower().replace("https://doi.org/", "").strip()


def main() -> None:
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    by_doi = {normalize_doi(item.get("doi", "")): item for item in catalog}
    selected_records = []
    for ref_id, year, title, doi, evidence in SELECTED:
        record = dict(by_doi.get(normalize_doi(doi), {}))
        record.update({"ref_id": ref_id, "year_label": year, "evidence": evidence, "doi": doi})
        if not record.get("title"):
            record["title"] = title
        selected_records.append(record)
    (ROOT / "selected_sources.json").write_text(
        json.dumps(selected_records, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    body = r'''# 分子动力学金属断裂研究文献综述

## 摘要

分子动力学（MD）把金属断裂从连续介质中的裂纹尖端问题推进到原子键断裂、位错发射、晶界滑移、纳米孔洞演化和冲击波作用的尺度。现有研究形成了五条相互连接的主线：动态裂纹传播与分叉，延性断裂中的孔洞成核—长大—聚合，纳米晶和晶界/孪晶控制的断裂，势函数与边界/加载条件对结果的控制，以及高应变率、冲击和界面断裂。综述性工作指出，MD 对原子机制有不可替代的解释力，但其结论高度依赖势函数、系统尺寸、应变率、温度、初始缺陷和裂纹构造方式。工程上最稳妥的定位是：MD 为断裂机制和参数标定提供原子尺度证据，再与实验、连续体或多尺度模型耦合，而不是单独承担宏观寿命或工程安全判定。

## 1. 搜索范围与证据边界

本综述来自一次可恢复的开放空间虫群搜索。主搜索分为五条路线：断裂机制、材料/微结构、方法与势函数、工程应用、综述与非论文资料。主运行使用 `initialize_search → ProviderRegistry → SwarmSearchEngine → WebEvidenceExecutor`，保留了 `plan.json`、`ledger.json`、`coordinator.json`、`report.json`、每条路线的查询/游标/原始 HTML、执行记录和工作流摘要。

主运行的停止原因为 `expansion_routes_exhausted`：五条路线各完成 6 次扩张尝试，路线公平和最低路线配额均满足；这表示配置的查询前缀已走完，不表示金属断裂文献空间已穷尽。主运行统计为 123 个唯一来源、193 个来源命中、121 条观察、49 条 HTTP 抓取成功观察和 72 条阻塞观察。HTTP 抓取成功只证明页面可访问，不能替代对全文方法和结论的核验。

由于当前阶段不注册跨数据库 Provider，Crossref/OpenAlex 被作为搜索后的元数据补充：保存了 5 个查询的原始 JSON，并用于去重、年份、作者、标题、摘要和引用数整理。带 `metadata` 标签的文献主要是元数据级证据；带 `metadata_abstract` 的文献有 OpenAlex 摘要；带 `swarm_verified_seed` 的 DOI 页面在主搜索执行器中成功抓取。LAMMPS、NIST、NASA 和 OSTI 属于技术/灰色资料，不与同行评议论文等量齐观。

## 2. 断裂机制：从裂纹尖端到孔洞聚合

早期原子模拟把核心问题表述为：裂纹尖端附近的键断裂如何与位错发射、晶格俘获和裂纹速度耦合。动态断裂研究显示，裂纹传播并非简单地沿预制裂纹面匀速前进；裂纹尖端的局部结构、晶格离散性和不稳定性可以导致速度上限、分叉和非稳态传播（R28–R30）。这类工作奠定了 MD 在“裂纹为什么以这种方式传播”方面的优势，但也提醒我们，二维晶格或理想化初始裂纹不能直接代表真实三维工程试样。

对延性金属，最一致的机制链条是孔洞成核、长大和聚合。铜的三维 MD 研究把应力三轴度与孔洞长大联系起来，并进一步量化了两个孔洞在聚合前后的相关增长、间隙收缩和方向性演化（R6–R9）。这条机制与宏观延性断裂模型中的微孔洞聚合相呼应，但 MD 提供了宏观模型通常没有的原子级成核位置、局部剪切和位错结构。冲击和爆炸载荷下，孔洞分布、自由表面反射和应力波形共同决定 spallation 失效；Ta 的临界行为研究和 Cu、Sn 等金属的后续工作把“孔洞网络何时连通”作为高应变率失效的关键判据（R4、R20–R21）。

脆性/延性转变通常不是单一材料常数，而是裂纹取向、温度、晶体结构、缺陷和加载速率共同作用的结果。N-body/EAM 类模型显示，低温下可以出现解理，而升温后位错成核会促成脆—延转变（R2）；bcc 铁的裂纹几何和取向还会改变位错环发射与不稳定断裂的竞争关系（R12）。

## 3. 微结构效应：晶界、晶粒尺寸、孪晶与合金化

纳米晶金属研究的共同发现是：晶界不只是阻碍位错的几何界面，也可能成为孔洞成核、应力集中、晶界协调和裂纹偏转的主动参与者。纳米晶 Ni 的研究观察到以晶界孔洞聚合为主的晶间断裂，并发现能量释放可以高于简单 Griffith 估计，因为晶界协调机制消耗了额外能量（R5）。纳米晶 α-Fe 同时出现晶内和晶间断裂，温度与平均晶粒尺寸会改变两种机制的相对贡献（R8）。纳米晶 Ni 的循环拉伸研究把裂纹起始定位到晶界和三叉结处的纳米孔洞，并把从位错主导塑性到晶界主导断裂的转变联系起来（R10）。

孪晶和层级孪晶提供了“强度—韧性”协同的原子机制案例。纳米孪晶 Ni 中，孪晶界可通过部分位错运动提供裂纹尖端的塑性容纳，从而提高断裂韧性（R11）；层级纳米孪晶 Cu 的结果则表明，裂纹沿不同孪晶面传播时可能表现为解理、偏转或更强的阻滞（R13）。这些结果支持一个更谨慎的结论：微结构设计不能只用平均晶粒尺寸描述，晶界性质、孪晶间距、取向和三叉结拓扑同样是断裂状态变量。

在合金和复杂材料中，断裂机制继续受到界面化学和成分涨落影响。Cantor 合金、Mg 双晶界、Ni-W 纳米晶合金和异质金属界面研究把成分、低温、界面结合和晶界结构纳入裂纹问题（R18–R19、R26–R27）。2023 年 BCC 难熔金属研究还将原子模拟与原子分辨实验结合，直接讨论纳米尺度延性断裂中的位错活动和裂纹尖端机制（R22），这是单纯依赖模拟结果的重要验证方向。

## 4. 方法学：势函数、加载、边界和尺度

MD 断裂结果首先受原子相互作用模型约束。α-Fe 的系统比较显示，不同 EAM 势函数对裂纹尖端重构、解理/位错竞争和断裂能给出显著不同的结果（R14）。因此，“使用 EAM”不是足够的方法说明；研究必须报告势函数来源、拟合目标、晶体缺陷和表面能的适用范围，并至少用独立势函数或实验数据做敏感性分析。

第二个关键是加载和边界。应变率常常比工程实验高很多个数量级；这会改变位错成核、热激活过程和孔洞动力学。铜的孔洞研究在 10^7–10^10 s^-1 范围内讨论三轴度和应变率（R6），Sn 的冲击研究使用非平衡 MD 讨论 13.5–61 GPa 的冲击压力（R21）。这些结果适合揭示高应变率机制，但不能直接外推到准静态断裂。温度、自由表面、周期边界、试样厚度和预制裂纹形状也必须作为可复现实验条件记录。

第三个关键是尺度和裂纹构造。二维模型、纳米尺寸试样和预制尖裂纹有利于隔离机制，却会放大表面、有限尺寸和初始缺陷的影响。裂纹厚度转变的原子观点（R17）说明，宏观断裂韧性并不是简单从纳米裂纹结果线性放大得到。更可靠的路径是使用 MD 识别局部机制和参数，再通过黏聚区、晶体塑性、相场或其他连续体模型完成尺度桥接。

## 5. 高应变率、冲击、疲劳和界面应用

Spallation 研究形成了独立的应用分支：压缩波传播、自由表面反射、空洞成核和碎片喷射在纳秒或更短时间尺度上耦合。Ta 的临界孔洞网络、Pb/Sn 的晶粒尺寸效应、Cu 的熔化/固态转变与应变率效应，说明“spall strength”必须和材料状态、晶粒结构、温度、波形及孔洞统计一起解释（R4、R20–R21）。高能激光和短脉冲加载还需要把电子—声子耦合或两温模型与 MD 结合；这类工作应与普通拉伸断裂分开评价。

疲劳和界面断裂比单次拉伸更难。异种金属界面疲劳研究把 MD 与实验结合（R18），但界面粗糙度、化学反应层、残余应力和循环次数的可达尺度仍有限。当前文献更适合用来识别裂纹尖端和界面滑移机制，尚不足以单独给出工程寿命曲线。

## 6. 非论文资料的作用

LAMMPS 官方 crack 文档（N1）提供裂纹构造、边界和输入脚本层面的可复现入口；NIST Interatomic Potentials Repository（N2）可用于核对势函数来源、适用材料和验证文献；NASA NTRS 与 OSTI（N3–N4）补充会议论文、技术报告、冲击/激光实验和工程背景。这些资料的价值在于方法、实现和实验条件，而不是替代同行评议论文的结论。搜索门户本身只用于发现入口，不进入独立证据计数。

## 7. 当前共识、争议与研究空白

**相对稳定的共识：** 延性金属动态断裂通常可观察到孔洞成核—长大—聚合；晶界和三叉结是纳米晶金属的重要失效位置；势函数、应变率、温度和边界条件会改变定量结果；spallation 需要孔洞统计与应力波传播共同解释；MD 最适合提供原子机制和参数，而不是单独完成工程尺度预测。

**仍有争议或证据不足的部分：** 脆—延转变的临界条件是否能跨势函数、晶粒尺寸和加载速率迁移；纳米孪晶、界面偏聚和复杂合金的增韧机制能否在宏观尺度保持；高应变率 MD 结果如何可靠外推到实验和工程速率；机器学习势函数是否能同时保持断裂面的能量、缺陷动力学和长时间稳定性；以及模拟中“裂纹成了”与实验中“断裂韧性/寿命可预测”之间的验证链条如何建立。

**优先研究路径：** 建立带势函数和不确定度记录的公开基准；统一报告裂纹构造、边界、温度、应变率和尺寸；将同一材料的 MD、原位实验和连续体反演放在同一验证矩阵；对晶界、孪晶、氢/辐照缺陷和多组元合金采用可解释的因果变量；对每个结论同时报告可复现实验条件和尺度外推边界。

## 8. 对本次虫群搜索设计的一致性审计

1. **路线身份：** 第一次多 Provider 运行触发了游标 Provider ID 不一致异常，修复后每条路线的游标都带有对应 `web-<route>` ID；调度器没有允许错误恢复。
2. **预算：** 修正运行以 `expansion_routes_exhausted` 停止，55 次请求预算中实际使用 30 次；没有把请求预算耗尽误报为路线耗尽。
3. **公平：** 五条路线各扩张 6 次，`minimum_route_quota_met=true`，路线欠账为 0；这与“预算内相对公平”一致。
4. **证据：** source/hit/observation 三层账本保留了 123/193/121 的数量关系；49 条成功观察和 72 条阻塞观察被分开记录，未把 403、404、超时或 fetch budget 当成有效证据。
5. **边界：** `unknown_boundary_mass=1.0`，报告没有声称金属断裂文献空间已完成搜索。
6. **缺陷与修复：** 不受约束的词法扩张一次产生 50 个扩展查询并引入大量非主题页面；加入领域扩张词白名单后，扩展查询为 0，路线回到初始五查询的可审计前缀。这个结果说明 Provider 仍需要领域语义过滤或用户提供的查询词表，不能把通用搜索引擎的词法扩张当成语义探索。

## 9. 结论

分子动力学已经形成一套解释金属断裂原子机制的成熟方法谱系：从动态裂纹不稳定性、位错—裂纹尖端相互作用，到孔洞聚合、晶界断裂、纳米孪晶增韧和冲击 spallation。最有价值的研究不是单纯增加模拟步数，而是把势函数、边界、加载速率、微结构和实验验证同时纳入证据链。对于未来工作，建议将 MD 作为多尺度断裂研究的机制层和参数层，与原位实验、连续体模型和不确定度量化组成闭环。

本综述是预算内搜索前缀的证据综合，不是 PRISMA 意义上的穷尽性系统综述；其可复现入口和全部中间记录保存在同目录中。

## 参考文献与资料
'''

    refs = []
    for ref_id, year, title, doi, evidence in SELECTED:
        record = by_doi.get(normalize_doi(doi), {})
        display_title = record.get("title") or title
        display_title = re.sub(r"<mml:math.*?<mml:mi>α</mml:mi>.*?</mml:math>", "alpha", display_title)
        display_title = re.sub(r"<[^>]+>", "", display_title)
        display_title = display_title.replace("nanocrystallinealpha", "nanocrystalline alpha").replace("inα", "in α")
        authors = ", ".join(record.get("authors", [])[:6])
        suffix = f"；证据标签：{evidence}"
        refs.append(f"- **{ref_id}.** {authors}（{year}）。{display_title}。https://doi.org/{normalize_doi(doi)}{suffix}。")
    for ref_id, year, title, url, evidence in MANUAL:
        refs.append(f"- **{ref_id}.** {title}（{year}）。{url}；证据标签：{evidence}。")
    OUT.write_text(body + "\n".join(refs) + "\n", encoding="utf-8")
    (ROOT / "review_manifest.json").write_text(
        json.dumps({"selected_references": [item[0] for item in SELECTED], "manual_sources": [item[0] for item in MANUAL], "body": str(OUT)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps({"review": str(OUT), "references": len(refs)}, ensure_ascii=True))


if __name__ == "__main__":
    main()
