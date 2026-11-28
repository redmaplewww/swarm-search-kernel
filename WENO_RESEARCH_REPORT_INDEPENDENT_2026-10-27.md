# WENO 在流体力学中的独立文献综述

检索日期：2026-10-27  
检索方式：独立 Web 检索与人工综合；**未启动虫群算法、`search_domain`、WENO provider 或已有搜索账本**。  
主题边界：流体力学与计算流体力学中的 Weighted Essentially Non-Oscillatory（WENO）及其直接相关方法。

## 摘要

WENO 已经从 1990 年代的 ENO 选择改进，发展成一套覆盖非线性权重、模板选择、紧致重构、时空离散、复杂网格、物理约束、异构计算和数据驱动方法的高分辨率流体数值方法生态。经典 WENO-JS 仍是最常用基线，但现在的研究重点已经转向四个同时存在的目标：光滑区低耗散、间断附近无振荡、守恒与物理可行性、以及在复杂网格和现代硬件上的可承受成本。

独立检索得到的总体判断是：当前 WENO 的主要瓶颈不是“再提出一个新的权重公式”这么简单，而是如何把重构、通量、时间推进、网格几何和物理约束作为一个整体设计。WENO-Z、mapped WENO、TENO、WCNS、HWENO、CWENO、WENO-AO 和 ADER-WENO 代表了不同的解决路线；正性、熵稳定、well-balanced、散度约束和界面一致性则决定了这些路线能否用于真实流体问题。机器学习和非多项式重构正在扩展候选结构，但仍受到外推、可证明性和跨场景验证不足的限制。

## 1. 检索方法和证据边界

本轮采用分组关键词检索，而不是按照已有候选目录逐项遍历。检索组包括：

1. `weighted essentially non-oscillatory`、`ENO WENO review`、`Jiang Shu WENO`；
2. `WENO-Z`、`mapped WENO`、`critical points`、`smoothness indicator`；
3. `TENO`、`WCNS`、`HWENO`、`CWENO`、`WENO-AO`、`ADER-WENO`；
4. `positivity preserving WENO`、`entropy stable WENO`、`well-balanced WENO`；
5. `divergence-free WENO MHD`、`multicomponent WENO`、`THINC-BVD`；
6. `unstructured WENO`、`AMR`、`ALE`、`non-uniform mesh`；
7. `low dissipation WENO turbulence`、`scale-adaptive TENO`、`GPU WENO`；
8. `machine learning WENO`、`WCNS3-MR-NN`、`RBF-WENO`、`non-polynomial WENO`；
9. 2025–2026 年的 WENO、混合重构、低秩和结构保持方法。

证据优先级为：原始论文出版社页或 DOI > 学术机构/预印本页 > 综述和数据库摘要。搜索结果通常只能核对题名、作者、年份、方法目标和摘要级结论；没有把摘要信息误写成已经复现的定理或实验。因此下文区分“论文提出/报告”和“本综述的综合判断”。

## 2. 发展主线

### 2.1 ENO 到 WENO-JS

Liu、Osher 和 Chan 在 1994 年提出 Weighted ENO，用多个候选子模板的非线性加权替代 ENO 的单模板选择，保留间断附近的非振荡特性，同时让光滑区能恢复更高阶的组合重构（[Liu–Osher–Chan 1994](https://doi.org/10.1006/jcph.1994.1187)）。

Jiang 和 Shu 在 1996 年给出后来最常用的五阶有限差分实现：重新构造光滑性指标、明确理想线性权重和非线性权重，并以较低实现成本达到五阶光滑区精度（[Jiang–Shu 1996](https://doi.org/10.1006/jcph.1996.0130)）。WENO-JS 因此成为绝大多数后续权重、模板和应用工作的基准。

### 2.2 临界点和全局指标

Henrick、Aslam 和 Powers 证明，WENO-JS 权重在某些临界点偏离理想权重，可能破坏形式五阶收敛；mapped WENO 通过权重映射使权重更接近理想值（[Henrick–Aslam–Powers 2005](https://doi.org/10.1016/j.jcp.2005.01.023)）。

Borges 等人提出 WENO-Z，用低阶局部指标的组合构造更高阶全局光滑性指标，从而减少光滑区不必要的非线性扰动和耗散（[Borges et al. 2008](https://doi.org/10.1016/j.jcp.2007.11.038)）。此后出现 WENO-M、WENO-NS、WENO-NIP、WENO-ZN、WENO-Z+ 等路线，核心问题都围绕权重在临界点、极值点和弱波附近的渐近行为。

### 2.3 从“加权”到“目标模板选择”

TENO 通过阈值型平滑判别直接筛掉不合适的子模板，减少传统 WENO 在光滑区的权重扰动，同时优化低到中等波数的耗散和色散（[Fu–Hu–Adams 2016](https://doi.org/10.1016/j.jcp.2015.10.037)；[TENO8 相关工作](https://www.sciencedirect.com/science/article/pii/S0021999115007147)）。这代表一种思路转变：不再只调节每个模板的连续权重，而是先判断哪些模板有资格参与重构。

### 2.4 紧致、Hermite、中心和自适应阶路线

WCNS 把紧致差分/插值与非线性权重结合，以较窄的数据访问范围获得高阶和较好的谱性质（[Deng–Zhang 2000](https://doi.org/10.1006/jcph.2000.6594)）。HWENO 使用函数值和导数信息构造 Hermite 型候选多项式，并被用于有限差分、RKDG 限制器和 Hamilton–Jacobi 方程（[Qiu–Shu 2004](https://doi.org/10.1016/j.jcp.2003.07.026)）。

CWENO 和 central-WENO 通过中心大模板与局部子模板的凸组合，在多维有限体积和非均匀网格中提供更灵活的重构（[Levy–Puppo–Russo 1999](https://archive.numdam.org/item/M2AN_1999__33_3_547_0/)）。WENO-AO/WENO-AON 则把大范围高阶模板和低阶鲁棒模板组合起来，按局部平滑度自适应地改变有效阶数；后续工作关注更简单的光滑性指标和更低的计算成本（[adaptive-order WENO 2018](https://doi.org/10.1016/j.jcp.2018.09.027)）。

## 3. WENO 的核心技术问题

### 3.1 光滑性指标与权重渐近性

五阶 WENO 通常先计算三个三点子模板的多项式重构和光滑性指标 `β_k`，再由理想权重 `d_k` 与非线性因子得到 `ω_k`。设计时需要同时满足：

- 光滑区中 `ω_k` 足够快地接近 `d_k`；
- 一阶、二阶甚至更高阶临界点不发生不必要的退阶；
- 间断跨越某个子模板时，该模板权重快速降低；
- `ε`、权重指数、变量尺度和网格尺度变化不会造成不可控敏感性。

这解释了为什么大量论文集中在指标和权重，而不是重写整个有限体积或有限差分框架。问题也在于：改善渐近精度通常会减少耗散，但可能削弱激波鲁棒性；把权重做得更保守则会抹平接触间断和小尺度涡。

### 3.2 低耗散和谱性质

DNS、LES、ILES 和气动声学中的关键量不是单个 shock tube 的图像，而是 modified wavenumber、色散误差、耗散误差、能谱、结构函数和长时间统计。面向湍流的 scale-adaptive TENO 通过谱优化和尺度传感器降低多尺度流动中的耗散（[scale-adaptive TENO](https://www.sciencedirect.com/science/article/abs/pii/S0021999124000421)）。近期混合 compact–WENO 方案也试图在不同波数区间控制色散和耗散（[hybrid WENO 2024](https://doi.org/10.1016/j.compfluid.2024.106363)）。

### 3.3 正性、熵和能量稳定

高阶重构可能在强激波、低压和近真空区域产生负密度或负压力。Zhang 和 Shu 的 positivity-preserving 框架把高阶 ENO/WENO 重构与局部缩放限制器结合，保证 Euler 方程密度和压力的可行性（[Zhang–Shu positivity-preserving WENO](https://doi.org/10.1016/j.jcp.2011.11.020)）。

能量稳定和熵稳定则从离散稳定性角度约束通量、边界闭合和权重构造。Yamaleev、Carpenter 等工作系统研究了 energy-stable WENO 和有限域熵稳定有限差分方法（[energy-stable WENO methodology](https://ntrs.nasa.gov/citations/20090023545)；[finite-domain entropy-stable schemes](https://www.sciencedirect.com/science/article/pii/S0021999113004385)）。形式高阶、无振荡、正性、熵不等式和能量稳定是不同性质，不能由一个权重公式自动推出。

### 3.4 Well-balanced、干湿界面和结构保持

浅水方程除了捕捉激波，还需要在湖泊静止等平衡态上准确抵消通量梯度和源项，并在干床附近保持水深非负。高阶有限体积 WENO 已将 well-balanced 重构、dry-state 处理和 positivity-preserving limiter 结合（[shallow-water WENO with dry states](https://doi.org/10.1016/j.advwatres.2011.05.008)）。ALE-WENO 进一步在移动网格下保持平衡和正性（[structure-preserving ALE-WENO](https://www.sciencedirect.com/science/article/pii/S002199912200821X)）。

### 3.5 MHD、材料界面和多相流

MHD 需要控制 `div B=0`，否则磁场散度误差可能破坏稳定性和物理解。divergence-free WENO、constrained transport 和局部散度自由重构成为独立研究轴。2025 年的相对论 MHD 工作将局部散度自由、bound-preserving 和 WENO 重构结合到一般状态方程中（[divergence-free RMHD WENO](https://doi.org/10.1093/mnras/staf280)）。

多组分和多相流还要求质量、动量、能量和组分守恒，避免材料界面附近产生伪振荡。WENO5IS–THINC–BVD 通过 WENO 的稳健体内重构与 THINC 的锐利界面捕捉结合，并已扩展到任意组分的可压缩多相流（[WENO5IS–THINC extension](https://www.sciencedirect.com/science/article/pii/S0021999124009501)；[2026 WENO5IS–THINC–BVD](https://www.sciencedirect.com/science/article/pii/S0045793026000769)）。

## 4. 网格、时间和几何

传统有限差分 WENO 适合规则 Cartesian 网格；真实工程流动则需要有限体积、DG、非结构网格、AMR 或 ALE。非结构重构的困难包括邻域选择、几何尺度、局部矩阵条件数、边界闭合、移动网格几何守恒和通信开销。

Dumbser、Käser 等工作把 WENO 重构与 ADER 一步时空更新结合到非结构有限体积方法中（[unstructured ADER-WENO](https://doi.org/10.1016/j.jcp.2007.04.004)）。后续 ADER-WENO 与树型空间—时间 AMR 结合，减少多级时间推进和细网格同步的开销（[ADER-WENO AMR](https://www.sciencedirect.com/science/article/pii/S0021999113002660)）。这些路线说明：在复杂几何中，WENO 的实际精度取决于重构、时空预测、网格几何和边界处理的协同，而不是只取决于 `β_k`。

## 5. 主要流体应用

### 5.1 可压缩 Euler 和 Navier–Stokes

Sod、Lax、Shu–Osher、双马赫反射、激波—涡相互作用、Rayleigh–Taylor、喷管和边界层仍是常用基准。它们分别测试激波位置、接触面分辨率、激波后小尺度、强压缩和边界层耗散。不同 WENO 方法的排名通常会随着 CFL、通量分裂、变量重构和 limiter 改变。

### 5.2 不可压和低马赫流

不可压问题通常需要投影方法、压力泊松方程和离散散度约束。WENO 可以用于对流项，但不能直接把可压缩 Euler 的 WENO 重构照搬到完整不可压 Navier–Stokes。一个五阶 WENO 对流项若与低阶黏性离散、边界投影或不匹配的压力处理耦合，整体精度仍可能受后者限制（[high-order incompressible WENO solver](https://www.sciencedirect.com/science/article/pii/S0021999108006360)）。

### 5.3 浅水、海洋和大气

浅水 WENO 的关键不是单纯高阶，而是静水平衡、移动水面、干湿界面、摩擦和复杂地形。大气和海洋中的长时间积分还要求低耗散、守恒和稳定的谱性质。对于这些场景，well-balanced 与低耗散往往比形式阶数更直接地决定可用性。

### 5.4 MHD、天体物理和相对论流体

MHD 同时面对激波、强磁场、正性和散度约束；相对论 MHD 还需要亚光速速度和状态方程一致性。此时 WENO 只是重构模块，必须与 divergence-free、bound-preserving 和适合的 Riemann 通量联合设计。

## 6. 高性能计算和软件实现

WENO 的成本主要来自多个子模板、光滑性指标、非线性权重、特征分解、通量分裂和 halo 通信。GPU 实现需要处理内存带宽、寄存器压力、数组布局和多 GPU 域分解。GPU-accelerated DNS 工作表明，WENO 型压缩湍流求解器可以扩展到异构 CPU/GPU 平台，但性能必须与误差、网格规模和通信比例一起报告（[GPU DNS](https://doi.org/10.1016/j.compfluid.2022.105744)）。

Tensor-Train WENO 进一步利用低秩结构降低存储和计算量，论文报告在适合低秩问题时可取得显著加速和内存减少（[Tensor-Train WENO](https://www.sciencedirect.com/science/article/pii/S0021999125001743)）。这类结果不能简单外推到高秩、强间断或复杂边界问题。

## 7. 机器学习和非多项式重构

机器学习进入 WENO 主要有三种方式：学习光滑性指标、学习非线性权重，以及在有限候选格式之间学习选择。2021 年的 deep-learning WENO 工作让小型网络修正光滑性指标；2024 年的 ML-WENO5 直接用神经网络计算权重（[deep-learning WENO](https://www.sciencedirect.com/science/article/pii/S2590037421000431)；[ML-WENO5 2024](https://www.sciencedirect.com/science/article/pii/S0898122124002505)）。2025 年 WCNS3-MR-NN 使用多分辨率特征，并强调在不同网格层级保持原始格式精度（[WCNS3-MR-NN](https://doi.org/10.1016/j.jcp.2025.113973)）。

风险在于训练分布和验证分布不一致：网络可能只在有限的方程、马赫数、CFL、网格和激波类型上有效。更可靠的路线是让网络只输出满足守恒、正性、熵或权重范围约束的局部参数，而不是直接替代守恒更新。

非多项式路线用三角函数、对数函数、径向基函数和双曲正切函数替代或补充多项式候选重构。2025 年综述把这些方法归纳为一个正在形成的方向（[non-polynomial weighted schemes review](https://doi.org/10.7638/kqdlxxb-2025.0070)），RBF-WENO 也在 2025 年继续发展（[RBF-WENO](https://doi.org/10.1016/j.amc.2025.129472)）。其价值是增加函数表达能力，其代价是形状参数、尺度一致性、边界处理和理论收敛分析更复杂。

## 8. 当前发展现状

可以把当前 WENO 生态概括为五条并行主线：

| 主线 | 主要目标 | 代表路线 | 当前瓶颈 |
|---|---|---|---|
| 权重/指标 | 临界点精度、低耗散 | WENO-Z、mapped、Z+、NIP、ZN | 参数敏感性与激波鲁棒性冲突 |
| 模板/重构 | 更紧、更高阶、更自适应 | TENO、WCNS、HWENO、CWENO、WENO-AO | 多维复杂网格和实现成本 |
| 结构保持 | 物理可行性 | positivity、entropy、well-balanced、divergence-free | 多约束同时满足的证明与实现 |
| 工程规模 | 非结构、AMR、GPU、低秩 | ADER-WENO、ALE-WENO、GPU、TT-WENO | 内存、通信和跨平台可复现性 |
| 数据驱动/新基函数 | 自动选择和新表达能力 | ML-WENO、MR-NN、RBF、THINC 混合 | 外推、可证明性和数据依赖 |

## 9. 仍未解决的问题

1. **空间阶数和时间阶数没有自动分离。** 低 CFL、低阶时间推进或边界处理可能主导误差，不能从单次误差测试推断 WENO 权重优劣。
2. **低耗散和鲁棒性存在条件化权衡。** 光滑小尺度需要低耗散，强激波和近真空需要更保守的限制器。
3. **单一 benchmark 不能代表流体性能。** 至少需要光滑收敛、临界点、激波、激波—涡、低压/正性、浅水干湿、MHD 散度、多相界面和复杂网格测试。
4. **复杂网格上的“高阶”不只由公式决定。** 邻域、几何守恒、边界闭合和局部时间步长同样关键。
5. **机器学习方法需要硬约束和跨域验证。** 当前许多结果仍停留在有限训练分布和短时测试。
6. **文献命名并不等于方法等价。** 同一缩写可能对应不同权重、通量、变量空间或 limiter，必须核对原始公式和实现细节。

## 10. 面向后续研究的建议

最有潜力的方向不是继续单独调一个 `ε` 或权重指数，而是构造带结构约束的自适应 WENO：

- 以 WENO-Z/TENO/WENO-AO 等低耗散骨架为基础；
- 用显式正性、熵或 invariant-region 限制器保护强间断和低压状态；
- 让时间推进、通量分裂和变量空间进入同一设计；
- 在非结构/移动网格上验证几何守恒；
- 用谱误差、统计量、守恒、正性、熵残差和单位成本共同评价；
- 对机器学习只开放受约束的指标或权重参数；
- 对非多项式候选给出形状参数的尺度分析和跨网格收敛证据。

## 11. 参考来源

1. Liu, Osher, Chan (1994), *Weighted Essentially Non-oscillatory Schemes*, https://doi.org/10.1006/jcph.1994.1187
2. Jiang, Shu (1996), *Efficient Implementation of Weighted ENO Schemes*, https://doi.org/10.1006/jcph.1996.0130
3. Shu (2009), *High Order Weighted Essentially Nonoscillatory Schemes for Convection Dominated Problems*, https://doi.org/10.1137/070679065
4. Henrick, Aslam, Powers (2005), *Mapped WENO Schemes*, https://doi.org/10.1016/j.jcp.2005.01.023
5. Borges et al. (2008), *An Improved WENO Scheme*, https://doi.org/10.1016/j.jcp.2007.11.038
6. Deng, Zhang (2000), *Developing High-Order Weighted Compact Nonlinear Schemes*, https://doi.org/10.1006/jcph.2000.6594
7. Qiu, Shu (2004), *Hermite WENO Schemes*, https://doi.org/10.1016/j.jcp.2003.07.026
8. Levy, Puppo, Russo (1999), *Central WENO Schemes*, https://archive.numdam.org/item/M2AN_1999__33_3_547_0/
9. Fu, Hu, Adams (2016), *A Family of High-Order Targeted ENO Schemes*, https://doi.org/10.1016/j.jcp.2015.10.037
10. Zhang, Shu (2012), *Positivity-Preserving High Order Finite Difference WENO Schemes*, https://doi.org/10.1016/j.jcp.2011.11.020
11. Yamaleev, Carpenter (2009), *A Systematic Methodology for Constructing High-Order Energy Stable WENO Schemes*, https://ntrs.nasa.gov/citations/20090023545
12. Carpenter et al. (2014), *High-order entropy stable finite difference schemes*, https://www.sciencedirect.com/science/article/pii/S0021999113004385
13. Xing, Shu (2011), *High-order finite volume WENO schemes for shallow water equations with dry states*, https://doi.org/10.1016/j.advwatres.2011.05.008
14. Dumbser et al. (2007), *Quadrature-free non-oscillatory finite volume schemes on unstructured meshes*, https://doi.org/10.1016/j.jcp.2007.04.004
15. Dumbser et al. (2013), *ADER-WENO finite volume schemes with space-time AMR*, https://www.sciencedirect.com/science/article/pii/S0021999113002660
16. Liu et al. (2009), *A high-order incompressible flow solver with WENO*, https://www.sciencedirect.com/science/article/pii/S0021999108006360
17. *GPU-accelerated DNS of compressible turbulent flows* (2022), https://doi.org/10.1016/j.compfluid.2022.105744
18. *A finite difference scale-adaptive TENO scheme for turbulence simulations* (2024), https://www.sciencedirect.com/science/article/abs/pii/S0021999124000421
19. *Machine learning-based WENO5 scheme* (2024), https://www.sciencedirect.com/science/article/pii/S0898122124002505
20. *WCNS3-MR-NN* (2025), https://doi.org/10.1016/j.jcp.2025.113973
21. *Tensor-train WENO scheme for compressible flows* (2025), https://www.sciencedirect.com/science/article/pii/S0021999125001743
22. *Review on non-polynomial high-order accuracy nonlinear weighted schemes* (2025/2026), https://doi.org/10.7638/kqdlxxb-2025.0070
23. *An improved RBF-WENO scheme* (2025), https://doi.org/10.1016/j.amc.2025.129472
24. *Extension of WENO5IS-THINC to compressible multiphase flows* (2025), https://www.sciencedirect.com/science/article/pii/S0021999124009501
25. *High-fidelity WENO5IS-THINC-BVD* (2026), https://www.sciencedirect.com/science/article/pii/S0045793026000769
26. *Recent Advancements in Fluid Flow Simulation Using the WENO Scheme: A Comprehensive Review* (2025), https://doi.org/10.1007/s44198-025-00269-6
