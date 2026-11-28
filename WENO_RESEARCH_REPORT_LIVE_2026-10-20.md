# WENO 在流体力学中的发展现状与研究方向

检索日期：2026-10-18  
检索范围：流体力学、计算流体力学、可压缩/不可压缩流、浅水、MHD、多相流、湍流与高性能实现  
搜索账本：`artifacts/weno_research/ledger.json`  
候选目录：`artifacts/weno_research/catalog.json`

## 1. 本次搜索的边界

WENO（Weighted Essentially Non-Oscillatory）不是一个完整的流体求解器，而是一类局部非线性重构/插值机制。实际方法还要与守恒型有限差分或有限体积离散、数值通量/Riemann 求解器、时间推进、边界处理、网格与物理约束结合。

本次搜索把目标拆成八个义务：

1. WENO 基础和精度分析；
2. 非线性权重与光滑性指标；
3. TENO、WCNS、HWENO、CWENO、WENO-AO 等旁支；
4. 非结构网格、AMR、ALE 和高维重构；
5. 正性、well-balanced、熵、散度约束和材料界面；
6. 流体应用和耗散控制；
7. GPU、HPC 和张量化；
8. 机器学习与 2025–2026 年前沿。

`search_domain` 实际执行了 51 个文献候选和 8 个跨域桥接检查，共 59 个执行事件；全部验证通过，8 个义务覆盖率为 1.0，9 个搜索域通过桥接连通，0 个候选被标为 blocked。这里的“frontier exhausted”只代表本次已装入的候选目录已遍历完，并不表示 WENO 全部文献已数学意义上穷尽；开放文献空间仍需要继续接入 Crossref、OpenAlex、Web of Science、Scopus、arXiv 和各期刊 API。

## 2. 总体判断

WENO 的主线已经从“构造一个能过激波的高阶格式”转成多目标约束设计：在光滑区接近低耗散线性格式，在间断附近保持非振荡，同时满足守恒、正性、熵稳定、平衡保持、几何适配、可扩展性和可复现性。经典 WENO-JS 仍是最常用的基准，但现代研究通常不再直接把它当作最终方案，而是围绕“权重/指标、候选模板、方程结构、网格和硬件”进行组合设计。

最稳定的共识有三点：

- 五阶 WENO-JS 是实现和对照基线；WENO-Z、映射 WENO、TENO、WENO-AO/WCNS 等主要是在临界点精度、谱性质和耗散之间重新分配误差；
- 真正困难的工程场景不是单一 Euler 激波，而是低密度/低压、干湿界面、材料界面、MHD 散度约束、多相流、强湍流和复杂网格；
- “更高阶”不自动等于“更好”。在湍流和多尺度问题中，谱耗散、色散、时间离散、通量分裂和网格分辨率往往比形式阶数更决定结果。

## 3. 发展脉络

### 3.1 1994–1996：从 ENO 选择到 WENO-JS

Liu、Osher 和 Chan 在 1994 年提出 WENO，用所有候选 ENO 子模板的凸组合替代 ENO 的单模板选择，从而在保持间断附近非振荡的同时提高光滑区阶数。Jiang 和 Shu 在 1996 年提出更实用的光滑性指标和高效实现，形成后来广泛使用的 WENO-JS 五阶有限差分基线。

- [Liu, Osher, Chan 1994](https://doi.org/10.1006/jcph.1994.1187)
- [Jiang, Shu 1996](https://doi.org/10.1006/jcph.1996.0130)
- [Shu 2009 综述](https://doi.org/10.1137/070679065)

标准 WENO-JS 的核心问题是：非线性权重在临界点附近偏离理想线性权重，导致设计阶数下降；同时其耗散在光滑小尺度和湍流结构上往往偏大。

### 3.2 2005–2012：临界点、全局指标和正性

Henrick、Aslam 和 Powers 对五阶 WENO 的权重条件进行了系统分析，指出经典实现一般不能在临界点保持理论五阶，并提出 mapped WENO。Borges 等人用全局光滑性指标构造 WENO-Z，降低了 WENO-JS 的过度耗散。随后出现 WENO-M、WENO-NS、WENO-NIP、WENO-ZN、WENO-Z+ 等大量指标和权重变体。

- [Henrick, Aslam, Powers 2005](https://doi.org/10.1016/j.jcp.2005.01.023)
- [Borges et al. 2008, WENO-Z](https://doi.org/10.1016/j.jcp.2007.11.038)
- [WENO-NS](https://www.sciencedirect.com/science/article/pii/S0021999112003233)
- [WENO-NIP 2020](https://doi.org/10.1016/j.compfluid.2019.04.006)
- [WENO-Z+M 2021](https://doi.org/10.1016/j.jcp.2021.110608)
- [WENO-ISM 2022](https://doi.org/10.1016/j.compfluid.2022.105421)

这一阶段的另一条主线是物理可行性。对可压缩 Euler，密度和压力不能为负；对浅水方程，水深不能为负；对含源项系统，数值通量和源项必须离散平衡。正性 limiter、well-balanced 重构和熵稳定通量逐渐成为独立的设计目标。

### 3.3 2000–2018：从 WENO 到 TENO、WCNS、HWENO 和自适应阶

WENO 的“加权”路线并不是唯一答案。WCNS 将紧致插值、非线性权重和通量计算分开；HWENO 演化函数和导数，换取更紧的模板；TENO 通过阈值型目标选择，把不合适的子模板直接剔除，减少传统 WENO 在光滑区的权重扰动；WENO-AO 则在大范围高阶模板与低阶鲁棒模板之间自适应切换。

- [WCNS 起点：Deng, Zhang 2000](https://doi.org/10.1006/jcph.2000.6594)
- [HWENO：Qiu, Shu 2004](https://doi.org/10.1016/j.jcp.2003.07.026)
- [TENO 家族：Fu, Hu, Adams 2016](https://doi.org/10.1016/j.jcp.2015.10.037)
- [TENO8：Fu, Hu, Adams 2017](https://doi.org/10.1016/j.jcp.2017.07.054)
- [自适应中心-迎风 WENO-CU6](https://doi.org/10.1016/j.jcp.2010.08.019)
- [WENO-theta](https://doi.org/10.1016/j.cam.2017.07.019)
- [Central WENO](https://doi.org/10.1051/m2an:1999152)
- [WENO-AO](https://archive.ymsc.tsinghua.edu.cn/pacm_download/113/1116-paperaccversion.pdf)
- [WENO-AON 与多级自适应阶 2018](https://doi.org/10.1016/j.jcp.2018.09.027)
- [高阶 WCNS-T 2022](https://doi.org/10.1016/j.compfluid.2021.105199)

这说明 WENO 的发展不是单线“WENO-JS → 更高阶 WENO”，而是形成了一个方法族：

```text
WENO-JS / WENO-Z / mapped-WENO
        ├── 指标和权重优化：WENO-M, NS, NIP, ZN, Z+, ZQ...
        ├── 模板选择：TENO
        ├── 紧致重构：WCNS, HWENO, compact-WENO
        ├── 自适应阶：WENO-AO, WENO-AON, multi-resolution WENO
        └── 时空耦合：ADER-WENO, ALE-ADER-WENO
```

## 4. 目前的主要研究轴

### 4.1 权重和光滑性指标

这是最密集的分支。研究者通常优化以下目标的组合：

- 在一般光滑区恢复理想线性权重；
- 在一阶、二阶甚至更高阶临界点保持设计阶数；
- 不在平滑极值点把模板误判为间断；
- 在激波附近压制振荡；
- 减小对 epsilon、权重指数和经验参数的敏感性；
- 在有限波数下改善色散和耗散。

WENO-Z 的全局指标思想仍是很多后续变体的出发点。WENO-Z+ 类型方法则有意提高较不光滑子模板的权重以改善谱性质，但这带来了鲁棒性和参数控制问题。近年来常见的分析工具包括 Taylor 展开、modified wavenumber、approximate dispersion relation（ADR）、谱半径、临界点阶数分析和 benchmark shock tests。

### 4.2 高阶与低耗散

对 DNS、LES、ILES 和高马赫数湍流，经典 WENO-JS 的主要问题常常不是激波不够稳，而是光滑小尺度被过度耗散。WENO17、bandwidth-optimized WENO、TENO、WCNS 和多分辨率 WENO 都在尝试把耗散集中到真正需要的区域。

- [WENO17/very-high-order WENO](https://doi.org/10.1016/j.jcp.2009.07.039)
- [Bandwidth-optimized WENO for compressible turbulence](https://doi.org/10.1016/j.jcp.2006.05.009)
- [高效多分辨率 WENO 2021](https://doi.org/10.1016/j.compfluid.2021.105138)
- [有限差分 scale-adaptive TENO 2024](https://www.sciencedirect.com/science/article/abs/pii/S0021999124000421)

工程上需要同时报告：误差阶、激波厚度、接触间断扩散、涡量/动能谱、有效耗散、峰值保持、CFL 稳定范围和单位网格点成本。只给某个 Sod、Lax 或 Shu–Osher 图不能证明一个方案在湍流上更好。

### 4.3 非结构网格、AMR、ALE 与复杂几何

传统有限差分 WENO 的模板天然适合均匀结构网格。复杂外形和三维工程流动更倾向有限体积、DG 或 ALE，但非结构网格上的高阶重构会遇到：邻域选择、矩阵条件数、几何尺度、各向异性、边界闭合、移动网格和局部时间步长。

- [Dumbser, Kaser 2007：非结构任意高阶 FV](https://doi.org/10.1016/j.jcp.2006.06.043)
- [ADER-WENO + 空间时间 AMR](https://doi.org/10.1016/j.jcp.2013.04.017)
- [ALE ADER-WENO + local time stepping](https://doi.org/10.1016/j.cma.2014.07.019)
- [WENO-AO 非结构网格 2020](https://doi.org/10.1016/j.jcp.2019.109062)
- [结构/非结构统一的 phantom-point WENO](https://doi.org/10.1016/j.compfluid.2020.104453)
- [非均匀网格 CWENO](https://www.sciencedirect.com/science/article/pii/S0021999107005256)

WENO-AO 的关键价值是让高阶中心大模板在光滑区发挥作用，让低阶 WENO/CWENO 模板在不规则或不光滑区域提供鲁棒性。其代价是邻域搜索、几何重构和数据布局复杂度明显上升。

### 4.4 物理约束和结构保持

这是 WENO 从“数值格式”走向“可用流体算法”的核心。

| 约束 | 代表问题 | 典型方法 |
|---|---|---|
| 正性 | Euler 的密度/压力、浅水水深 | positivity-preserving limiter、局部缩放 |
| 平衡保持 | 浅水静水/动水、源项平衡 | well-balanced reconstruction/source discretization |
| 熵稳定 | 物理解选择、长时间稳定 | entropy-conservative/stable flux + sign-preserving WENO |
| 散度约束 | MHD 的 `div B = 0` | divergence-free reconstruction、constrained transport |
| 材料界面 | 多组分/多相密度和声阻抗跳跃 | quasi-conservative/consistent WENO + HLLC/THINC/BVD |

代表性工作：

- [Positivity-preserving WENO for Euler](https://doi.org/10.1016/j.jcp.2011.11.020)
- [Moving-water well-balanced WENO](https://doi.org/10.1016/j.jcp.2007.03.031)
- [Dry-state shallow-water WENO](https://doi.org/10.1016/j.advwatres.2011.05.008)
- [Divergence-free WENO for MHD](https://doi.org/10.1016/j.jcp.2009.03.038)
- [Multicomponent WENO](https://doi.org/10.1016/j.jcp.2006.04.018)
- [Viscous multicomponent FV-WENO](https://pmc.ncbi.nlm.nih.gov/articles/PMC4122134/)

未来评价格式时，必须把“形式高阶”和“物理可行性”分开。一个在光滑周期测试上五阶的格式，如果在低压激波、干床、强材料界面或强磁场中产生负密度、负压力或散度污染，就不能称为可交付的高阶流体格式。

### 4.5 流体应用

WENO 已被应用到：

- 可压缩 Euler/Navier–Stokes、激波—涡相互作用、喷管、双马赫反射、Rayleigh–Taylor；
- MHD 和天体物理；
- 浅水、河流、海岸、干湿界面和大气；
- 不可压 Navier–Stokes 的投影/分数步方法；
- 多组分、多相、材料界面和流固耦合；
- DNS、LES、ILES 和海洋中尺度涡旋。

代表性应用：

- [不可压流 WENO 求解器](https://doi.org/10.1016/j.jcp.2008.12.009)
- [不可压投影方法](https://doi.org/10.1016/j.jcp.2015.12.041)
- [大气流 WENO-limited FV](https://doi.org/10.1002/qj.3989)
- [海洋中尺度动量输运](https://doi.org/10.1029/2023MS004130)
- [多组分界面捕捉](https://doi.org/10.1016/j.jcp.2006.04.018)

在不可压流和低马赫流中，WENO 的使用并不是直接照搬可压缩 Euler。压力投影、离散不可压约束、低马赫数一致性、黏性项阶数和边界条件会改变最终误差与稳定性。

### 4.6 计算性能和软件实现

WENO 的成本主要来自：

1. 多个子模板的重构；
2. 光滑性指标和非线性权重；
3. 特征分解/通量分裂；
4. 非结构邻域和几何系数；
5. 多级时间推进和通信。

GPU 和异构计算已经成为重要方向。GPU 实现需要考虑内存带宽、寄存器压力、权重是否缓存、halo 通信、结构化数组布局和多 GPU 分解。[GPU DNS 工作](https://doi.org/10.1016/j.compfluid.2022.105744)展示了 WENO 在大规模压缩湍流上的异构扩展；[Tensor-Train WENO](https://doi.org/10.1016/j.jcp.2025.113891)则把低秩张量化用于 Euler 的 WENO 计算，目标是降低内存和计算复杂度。

一个新的实现不能只报告“单核加速比”。至少应给出：网格规模、变量数、阶数、CFL、硬件、编译器、内存占用、强/弱扩展、通信比例和误差/分辨率是否保持。

### 4.7 机器学习和数据驱动权重

机器学习进入 WENO 的方式主要有四类：

1. 学习光滑性指标；
2. 学习非线性权重；
3. 学习 WENO/TENO/THINC 等候选格式的选择器；
4. 与熵稳定、符号保持或多分辨率结构结合。

代表性工作：

- [Stevens, Colonius 2020](https://arxiv.org/abs/2002.02521)：学习 WENO5 的修正/权重，测试线性平流、Burgers 和 Euler；
- [Kossaczká et al. 2021](https://arxiv.org/abs/2103.04988)：用小型神经网络修正光滑性指标；
- [二维 Deep Smoothness WENO 2023](https://arxiv.org/abs/2309.10117)；
- [Machine-learning WENO5 2024](https://doi.org/10.1016/j.camwa.2024.05.031)：网络预测 WENO5 权重；
- [DSP-WENO / entropy-stable learning](https://arxiv.org/abs/2403.14848)；
- [WCNS3-MR-NN 2025](https://doi.org/10.1016/j.jcp.2025.113973)。

这一方向的关键风险是外推和可证明性质：训练集通常覆盖有限方程、网格、CFL、马赫数和激波类型；网络可能在新分辨率、极值点、低压或多相界面失效。较有前景的路线不是让网络替代整个求解器，而是让它在受约束的权重集合、符号条件、正性 limiter 或熵稳定框架内做局部选择。

## 5. 2025–2026 年前沿

截至本次检索，值得跟踪的近期方向包括：

- [A-WENO 浅水格式，2025](https://doi.org/10.1016/j.advwatres.2025.104898)：把高阶、保守性和移动水面平衡放在一个有限差分框架内；
- [Tensor-Train WENO，2025](https://doi.org/10.1016/j.jcp.2025.113891)：面向大规模压缩 Euler 的低秩/低内存实现；
- [WCNS3-MR-NN，2025](https://doi.org/10.1016/j.jcp.2025.113973)：多分辨率机器学习选择器，强调极值点处的精度保持；
- [Cell-vertex WENO shock-capturing quadrature，2026](https://doi.org/10.1016/j.compfluid.2026.107201)：把 WENO 型局部耗散引入 CG/DG 高阶有限元积分；
- [WENO5IS-THINC-BVD，2026](https://doi.org/10.1016/j.compfluid.2026.107034)：面向强压缩多相流，把 WENO、THINC 和 BVD 组合用于锐利界面；
- [GENO in compact GKS，2026](https://doi.org/10.1016/j.jcp.2025.114612)：从“权重组合”转向更直接的广义 ENO 平滑路径，目标是简化非结构高阶重构。
- [RBF-WENO，2025](https://doi.org/10.1016/j.amc.2025.129472)：探索径向基函数与三角函数空间在 WENO 重构和光滑性指标中的组合。

这些方向共同指向一个趋势：WENO 的创新点正在从单一权重公式扩展到“重构—通量—时间—网格—物理约束—硬件”的协同设计。

## 6. 目前仍未解决的核心问题

### 6.1 高分辨率与鲁棒性的不可避免权衡

减少耗散通常会增加激波附近振荡、负状态或长时间稳定风险；增强鲁棒性通常又会抹平涡旋和接触面。一个格式的优劣必须绑定到流动类型、分辨率、CFL 和指标，而不是脱离应用比较“谁更高阶”。

### 6.2 高阶不等于可证明稳定

形式阶数、TVD/ENO 性质、正性、熵稳定和离散最大值原理是不同概念。当前研究常把 limiter、通量修正、熵稳定通量和 WENO 重构组合使用；仅优化权重不能自动得到这些性质。

### 6.3 非结构和移动网格仍是瓶颈

复杂几何需要邻域重构和几何一致性，移动网格还需要离散几何守恒律。高阶 WENO 在规则 Cartesian 网格上的结果不能直接外推到真实工程网格。

### 6.4 湍流应用需要谱和统计验证

只比较密度云图或 shock tube 不能评价 DNS/LES 的有效分辨率。应报告能谱、结构函数、涡量、耗散率、壁面统计和网格收敛；WENO 的数值耗散可能被误解为物理亚格子模型。

### 6.5 机器学习方法需要跨域验证和硬约束

学习权重的优势来自数据分布，风险也来自数据分布。下一步应关注：跨方程、跨网格、跨 CFL、跨马赫数、跨边界、跨材料参数和长时间滚动误差；同时显式保证守恒、正性、熵或符号性质。

## 7. 面向研究选题的建议

如果目标是做一项有研究价值且能落地的流体数值工作，优先级可以这样排：

1. **低耗散但带硬约束的自适应 WENO**：以 TENO/WENO-AO/WENO-Z 类指标为基础，加入正性、熵或局部能量约束；
2. **非结构/移动网格 WENO-AO**：把高阶重构、几何守恒、局部时间步长和 AMR 统一；
3. **多相界面专用混合格式**：WENO/THINC/BVD 与一致性、压力平衡和 bound-preserving 结合；
4. **湍流场景下的耗散可控 WENO**：用谱分析和统计量而不是单纯 shock benchmark 评价；
5. **受物理约束的机器学习权重**：网络只选择合法权重或有限候选格式，不直接替代守恒更新；
6. **面向 GPU/张量化的算法—硬件协同**：减少权重存储、降低全局内存访问，并同时保持误差和稳定性。

一个合理的实验矩阵至少应包括：线性平流光滑收敛、临界点、Sod/Lax、Shu–Osher、双马赫反射、Rayleigh–Taylor、涡旋/湍流谱、低压或近真空、浅水干湿、MHD 散度、材料界面和非结构网格。每项都应同时报告精度、振荡、守恒、正性、熵残差、成本和并行性能。

## 8. 结论

WENO 仍然是流体力学高分辨率激波捕捉的重要基础，但研究重点已经从经典五阶公式本身转移到：

```text
更少耗散
  + 更高阶/更紧模板
  + 非结构/移动网格
  + 正性/熵/平衡/散度等结构保持
  + 多相与复杂物理
  + GPU/低秩/异构计算
  + 受约束的机器学习自适应
```

因此，WENO 的发展现状不是“某一个新权重取代 WENO-JS”，而是一个围绕局部重构的多分支方法生态。未来最有价值的工作会是把分辨率、鲁棒性、物理结构和计算效率放到同一个可验证框架里，而不是继续只提出一个在少量一维 benchmark 上更尖锐的权重函数。

---

# 2026-10-20 高召回虫群检索增量报告

## 检索覆盖更新

本轮把原有人工整理的 51 条目录扩展为多源候选图：

- 互联网检索：4 组、16 个变体查询，覆盖基础、权重、TENO/WCNS/HWENO/CWENO、网格、物理约束、湍流、多相、机器学习、RBF/kernel 和 2025–2026 前沿；
- Crossref：402 条原始记录，399 条 DOI/标题去重记录；
- OpenAlex：427 条原始记录，403 条 DOI/标题去重记录；
- 标题级 WENO/ENO/TENO/WCNS/HWENO/CWENO + 流体相关筛选：133 条跨库去重候选；
- 以 8 个经典核心节点做 OpenAlex 被引扩张：124 条去重候选；
- 与原目录去重后，总候选目录为 260 条。

候选元数据和原始检索结果保存在：

- `artifacts/weno_research_live_2026-10-20-expanded/crossref_raw.json`
- `artifacts/weno_research_live_2026-10-20-expanded/openalex_raw.json`
- `artifacts/weno_research_live_2026-10-20-expanded/metadata_weno_fluid_candidates.json`
- `artifacts/weno_research_live_2026-10-20-expanded/openalex_citation_expansion.json`

## 虫群内核运行

### 有界检索快照

将 260 条已经检索到的候选作为当前有界目录，运行 `SwarmSearchEngine`：

- 4 个 Agent；
- 65 轮；
- 260 个执行步；
- 260 个访问节点；
- 260 个信息素节点；
- 260 条候选全部消费；
- 8 项综述义务覆盖率为 1.0；
- 停止原因：`all_obligations_verified`。

运行产物：`artifacts/weno_research_live_2026-10-20-expanded/swarm_catalog_run/`。

### 无界检索模式

把 9 个搜索组件全部标记为 `bounded=False`，启用未知边界探针：

- 4 个 Agent；
- 50 轮；
- 200 个执行步；
- 200 个访问节点；
- 200 个信息素节点；
- 166 条 frontier 尚未消费；
- 9 个无界搜索组件；
- 停止原因：`budget_exhausted`。

运行产物：`artifacts/weno_research_live_2026-10-20-expanded/swarm_open_world_run/`。

这两个运行清楚地区分了“当前检索快照已经遍历完”和“WENO 现实文献空间已经穷尽”。后者没有被宣称成立。

## 证据等级

- 原有 51 条目录：有标题、作者、年份、期刊、链接和人工贡献摘要；
- 互联网搜索新增条目：有搜索结果页面或 DOI 页面，内容只做轻量摘要读取；
- Crossref/OpenAlex 候选：有标题、作者、年份、期刊、DOI/URL，尚未逐条通读全文；
- 引用图候选：有核心节点、被引关系、标题、年份、DOI/URL，尚未逐条通读全文。

因此，260 条是“高召回候选集合”，不是 260 篇都完成了全文质量审查。当前结果适合继续做摘要/全文分层阅读、交叉去重、引用图扩展和主题综述。

## 运行脚本

- `weno_research_live.py`：将互联网新增条目加入原始目录；
- `retrieve_weno_metadata.py`：批量读取 Crossref/OpenAlex 元数据；
- `filter_weno_metadata.py`：标题相关性筛选和跨库去重；
- `expand_openalex_citations.py`：从经典 WENO 节点扩展被引候选；
- `run_weno_citation_catalog_full.py`：高预算兼容版账本遍历；
- `run_weno_swarm.py`：有界快照的真正多 Agent 虫群运行；
- `run_weno_swarm_open.py`：无界边界探针运行。

本轮新增的算法和测试代码未破坏旧接口，当前测试为 19 个全部通过。
## 2026-10-21 预算提升结果

无界模式预算从上一轮有效 200 步提升到 1200 步，配置为 `max_steps=1200`、`max_rounds=300`、4 个 Agent。由于每轮最多执行 4 个 Agent 动作，理论容量正好为 `4×300=1200`。本轮消耗了全部 1200 步和 300 轮：260 条目录候选全部验证，新增 945 个未知边界探针，其中 940 个因未产生新证据而进入 blocked，剩余 5 条 frontier。停止原因为 `budget_exhausted`，不是 `frontier_exhausted`。

预算明细见 `artifacts/weno_research_live_2026-10-20-expanded/swarm_open_world_budget1200/budget_manifest.json`。
## 2026-10-22 边际收益停止判据

对同一目录和同一随机种子进行了 1200、2400、4800 步预算扫描。1200 步已验证全部 260 条普通目录候选；2400 和 4800 步没有新增普通文献，也没有减少剩余 5 条 frontier。有效步率从 21.67% 降至 10.83% 和 5.42%，blocked 探针比例从 78.33% 升至 89.17% 和 94.58%。连续两次预算加倍的边际有效发现均为零，因此停止继续提高同一种边界探针预算。后续若要继续，应扩展文献源、分页、引用桥接或改进边界探针，而不是简单增加步数。

扫描结果见 `artifacts/weno_research_live_2026-10-20-expanded/budget_sweep/results.json`。