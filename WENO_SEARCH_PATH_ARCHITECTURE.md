# WENO 检索路径架构图与搜索决策记录

本文件把本次 WENO 检索从目标输入到最终停止的搜索深度、候选调度、证据判断、跨域桥接和产物落盘过程画成可读架构图。它不直接展示原始 JSON；每个事件都转换成带编号的决策节点和表格。

## 0. 可视化验收版

D1–D8 搜索深度展开图见本地导出文件 `artifacts/weno_research/WENO_SEARCH_DEPTH_MAP.png`。

E01–E59 分段事件轨迹图见本地导出文件 `artifacts/weno_research/WENO_EVENT_TRAJECTORY.png`。

图已经拆成两张可读图片：第一张展开 D1–D8 的卡片和控制流，第二张把 E01–E59 分成 P1–P4 四条事件带。节点只显示编号、搜索域和短标题，完整标题保留在后面的事件表中，避免缩小后不可读。

## 1. 总体搜索路径

```mermaid
flowchart TD
    G([D0 用户目标<br/>全面检索流体力学方向 WENO]):::goal
    V["D1 目标向量化<br/>10 tokens / 8 obligations / 4 constraints<br/>evidence threshold ≥ 0.70<br/>open_world=1 / bridge_required=1"]:::process
    C["D2 构建搜索域<br/>9 components + 8 obligations"]:::process
    W["D3 渐进扩展<br/>width = max(1, floor(2 × (visits+1)^0.5))"]:::process
    B["D4 生成跨域候选<br/>组件两两桥接，去重后进入 frontier"]:::process
    Q["D5 调度 frontier<br/>score = gain × (0.5+uncertainty) / cost-risk<br/>× (novelty + exploration)"]:::process
    X["D6 执行候选<br/>提取事实、来源、贡献和可连接组件"]:::process
    Y{"D7 证据是否通过？<br/>success AND evidence ≥ 0.70"}:::decision
    R["D8 写入账本<br/>matched obligations<br/>coverage / visits / reward / status"]:::process
    T{"D9 是否满足停止条件？<br/>obligations covered AND all components reachable"}:::decision
    U["继续搜索<br/>frontier / open components / budget"]:::process
    K["未通过分支<br/>rejected 或 blocked，保留原因后继续"]:::risk
    Z([D10 最终结果<br/>59 verified events<br/>coverage=1.0<br/>frontier_remaining=0<br/>blocked=0]):::result
    P["D11 持久化输出<br/>ledger / events / catalog / report"]:::result

    G --> V --> C --> W --> B --> Q --> X --> Y
    Y -->|通过：51 个文献候选 + 8 个桥接| R --> T
    Y -->|失败：本次实际未发生| K --> U
    T -->|否| U --> W
    T -->|是| Z --> P

    classDef goal fill:#4F46E5,color:#FFFFFF,stroke:#312E81,stroke-width:2px;
    classDef process fill:#E0F2FE,color:#0C4A6E,stroke:#0284C7,stroke-width:1.5px;
    classDef decision fill:#FEF3C7,color:#78350F,stroke:#F59E0B,stroke-width:1.5px;
    classDef result fill:#DCFCE7,color:#14532D,stroke:#22C55E,stroke-width:1.5px;
    classDef risk fill:#FFE4E6,color:#881337,stroke:#FB7185,stroke-width:1.5px;
```

## 2. 搜索深度

| 深度 | 状态 | 实际动作 | 本次结果 |
|---:|---|---|---|
| D0 | 用户问题 | “尽可能全面检索流体力学 WENO” | 得到主题目标 |
| D1 | 目标向量 | 提取关键词、义务、约束和证据阈值 | 10 个 token、8 个义务、4 个约束 |
| D2 | 搜索空间 | 构造 9 个组件和候选生成器 | 基础、权重、方法族、网格、结构、应用、计算、学习、前沿 |
| D3 | 渐进展开 | 按组件访问次数扩大候选宽度 | 51 个文献候选进入 frontier |
| D4 | 调度决策 | 计算 gain、uncertainty、cost、risk、novelty、exploration | 51 个文献候选全部被调度 |
| D5 | 证据决策 | 执行候选并检查 `success` 与 `evidence_strength` | 51/51 通过，证据强度 0.95 |
| D6 | 义务更新 | 将候选事实匹配到 8 个研究义务 | 8/8 义务覆盖 |
| D7 | 连通性 | 生成并验证 foundations 到其余组件的桥接 | 8/8 桥接通过，9/9 组件可达 |
| D8 | 停止判断 | 检查覆盖、连通、预算、frontier | `all_obligations_verified` |
| D9 | 输出 | 保存账本、事件、目录和报告 | 59 个 verified 事件，0 blocked |

## 3. 实际事件轨迹图

每个节点对应一个搜索账本事件。E01–E51 是文献候选，E52–E59 是桥接检查。箭头表示调度器实际记录的先后顺序；同一节点没有再次隐式展开。

```mermaid
flowchart LR
  subgraph P1["阶段 P1：E01–E17，跨域探索"]
    E01["E01<br/>frontier<br/>A Well-Balanced Conser…"]:::verified
    E02["E02<br/>learning<br/>Deep Smoothness WENO f…"]:::verified
    E03["E03<br/>applications<br/>High-Order WENO-Limite…"]:::verified
    E04["E04<br/>structure<br/>Learning WENO for Entr…"]:::verified
    E05["E05<br/>computing<br/>GPU DNS"]:::verified
    E06["E06<br/>families<br/>WCNS-T"]:::verified
    E07["E07<br/>meshes<br/>An Efficient Class of …"]:::verified
    E08["E08<br/>weights<br/>WENO-ISM"]:::verified
    E09["E09<br/>foundations<br/>Mapped WENO Schemes: A…"]:::verified
    E10["E10<br/>frontier<br/>Cell-Vertex WENO Shock…"]:::verified
    E11["E11<br/>learning<br/>Enhanced Fifth-Order W…"]:::verified
    E12["E12<br/>applications<br/>A New WENO-Based Momen…"]:::verified
    E13["E13<br/>computing<br/>Tensor-Train WENO Sche…"]:::verified
    E14["E14<br/>families<br/>A New Method Towards H…"]:::verified
    E15["E15<br/>weights<br/>Simple Smoothness Indi…"]:::verified
    E16["E16<br/>learning<br/>Enhancement of Shock-C…"]:::verified
    E17["E17<br/>frontier<br/>An Improved RBF-WENO S…"]:::verified
    E01 --> E02
    E02 --> E03
    E03 --> E04
    E04 --> E05
    E05 --> E06
    E06 --> E07
    E07 --> E08
    E08 --> E09
    E09 --> E10
    E10 --> E11
    E11 --> E12
    E12 --> E13
    E13 --> E14
    E14 --> E15
    E15 --> E16
    E16 --> E17
  end
  subgraph P2["阶段 P2：E18–E34，义务补齐"]
    E18["E18<br/>weights<br/>A New WENO-NIP Scheme …"]:::verified
    E19["E19<br/>learning<br/>Machine Learning-Based…"]:::verified
    E20["E20<br/>frontier<br/>High-Fidelity WENO5IS-…"]:::verified
    E21["E21<br/>weights<br/>WENO-ZN"]:::verified
    E22["E22<br/>meshes<br/>ADER-WENO Finite Volum…"]:::verified
    E23["E23<br/>structure<br/>High-Order Finite Volu…"]:::verified
    E24["E24<br/>foundations<br/>Efficient Implementati…"]:::verified
    E25["E25<br/>learning<br/>WCNS3-MR-NN: Machine-L…"]:::verified
    E26["E26<br/>weights<br/>An Improved WENO-Z+ Sc…"]:::verified
    E27["E27<br/>meshes<br/>ALE ADER-WENO Finite V…"]:::verified
    E28["E28<br/>applications<br/>Bandwidth-Optimized WE…"]:::verified
    E29["E29<br/>families<br/>Central WENO Schemes f…"]:::verified
    E30["E30<br/>foundations<br/>Weighted Essentially N…"]:::verified
    E31["E31<br/>structure<br/>Divergence-Free Recons…"]:::verified
    E32["E32<br/>meshes<br/>A Central WENO Scheme …"]:::verified
    E33["E33<br/>families<br/>Hermite WENO Schemes a…"]:::verified
    E34["E34<br/>applications<br/>A High-Order Incompres…"]:::verified
    E18 --> E19
    E19 --> E20
    E20 --> E21
    E21 --> E22
    E22 --> E23
    E23 --> E24
    E24 --> E25
    E25 --> E26
    E26 --> E27
    E27 --> E28
    E28 --> E29
    E29 --> E30
    E30 --> E31
    E31 --> E32
    E32 --> E33
    E33 --> E34
  end
  subgraph P3["阶段 P3：E35–E51，目录收束"]
    E35["E35<br/>structure<br/>Implementation of WENO…"]:::verified
    E36["E36<br/>foundations<br/>High Order Weighted Es…"]:::verified
    E37["E37<br/>meshes<br/>Arbitrary High-Order N…"]:::verified
    E38["E38<br/>applications<br/>Low-Numerical-Dissipat…"]:::verified
    E39["E39<br/>structure<br/>Positivity-Preserving …"]:::verified
    E40["E40<br/>families<br/>A Family of High-Order…"]:::verified
    E41["E41<br/>weights<br/>An Improved WENO Schem…"]:::verified
    E42["E42<br/>applications<br/>Projection Methods for…"]:::verified
    E43["E43<br/>families<br/>Targeted ENO Schemes w…"]:::verified
    E44["E44<br/>structure<br/>Finite-Volume WENO Sch…"]:::verified
    E45["E45<br/>families<br/>Developing High-Order …"]:::verified
    E46["E46<br/>structure<br/>High-Order Well-Balanc…"]:::verified
    E47["E47<br/>weights<br/>An Improved WENO Schem…"]:::verified
    E48["E48<br/>families<br/>An Efficient Class of …"]:::verified
    E49["E49<br/>families<br/>Simple Smoothness Indi…"]:::verified
    E50["E50<br/>families<br/>An Adaptive Central-Up…"]:::verified
    E51["E51<br/>families<br/>A New Adaptive WENO-th…"]:::verified
    E35 --> E36
    E36 --> E37
    E37 --> E38
    E38 --> E39
    E39 --> E40
    E40 --> E41
    E41 --> E42
    E42 --> E43
    E43 --> E44
    E44 --> E45
    E45 --> E46
    E46 --> E47
    E47 --> E48
    E48 --> E49
    E49 --> E50
    E50 --> E51
  end
  subgraph P4["阶段 P4：E52–E59，桥接检查"]
    E52["E52<br/>bridge<br/>applications"]:::bridge
    E53["E53<br/>bridge<br/>computing"]:::bridge
    E54["E54<br/>bridge<br/>families"]:::bridge
    E55["E55<br/>bridge<br/>frontier"]:::bridge
    E56["E56<br/>bridge<br/>learning"]:::bridge
    E57["E57<br/>bridge<br/>meshes"]:::bridge
    E58["E58<br/>bridge<br/>structure"]:::bridge
    E59["E59<br/>bridge<br/>weights"]:::bridge
    E52 --> E53
    E53 --> E54
    E54 --> E55
    E55 --> E56
    E56 --> E57
    E57 --> E58
    E58 --> E59
  end
  E17 --> E18
  E34 --> E35
  E51 --> E52
  E59 --> STOP([STOP<br/>覆盖=1.0<br/>全部组件可达]):::result
  classDef verified fill:#E0F2FE,color:#0C4A6E,stroke:#0284C7,stroke-width:1px;
  classDef bridge fill:#FEF3C7,color:#78350F,stroke:#F59E0B,stroke-width:1.5px;
  classDef result fill:#DCFCE7,color:#14532D,stroke:#22C55E,stroke-width:2px;
```

## 4. 每个搜索决策

| 事件 | 搜索域 | 候选/桥接 | 状态 | 证据 | 覆盖义务 | 决策理由 |
|---|---|---|---|---:|---|---|
| E01 | frontier | A Well-Balanced Conservative High-Order Alternative Finite-Difference WENO | verified | 0.95 | machine learning and recent directions | threshold_met |
| E02 | learning | Deep Smoothness WENO for Two-Dimensional Hyperbolic Conservation Laws | verified | 0.95 | machine learning and recent directions | threshold_met |
| E03 | applications | High-Order WENO-Limited Finite-Volume Algorithm for Atmospheric Flow | verified | 0.95 | fluid applications | threshold_met |
| E04 | structure | Learning WENO for Entropy Stable Schemes to Solve Conservation Laws | verified | 0.95 | physical constraints | threshold_met |
| E05 | computing | GPU-Accelerated DNS of Compressible Turbulent Flows | verified | 0.95 | performance and scalability | threshold_met |
| E06 | families | A High-Order Weighted Compact Nonlinear Scheme for Compressible Flows | verified | 0.95 | alternative WENO families | threshold_met |
| E07 | meshes | An Efficient Class of WENO Schemes with Adaptive Order for Unstructured Meshes | verified | 0.95 | unstructured and adaptive meshes | threshold_met |
| E08 | weights | An Efficient Smoothness Indicator Mapped WENO Scheme | verified | 0.95 | nonlinear weight design | threshold_met |
| E09 | foundations | Mapped WENO Schemes: Achieving Optimal Order Near Critical Points | verified | 0.95 | WENO foundations | threshold_met |
| E10 | frontier | Cell-Vertex WENO Shock-Capturing Quadrature for CG/DG | verified | 0.95 | machine learning and recent directions | threshold_met |
| E11 | learning | Enhanced Fifth-Order WENO Shock-Capturing Schemes with Deep Learning | verified | 0.95 | machine learning and recent directions | threshold_met |
| E12 | applications | A New WENO-Based Momentum Advection Scheme for Ocean Mesoscale Turbulence | verified | 0.95 | fluid applications | threshold_met |
| E13 | computing | Tensor-Train WENO Scheme for Compressible Flows | verified | 0.95 | performance and scalability | threshold_met |
| E14 | families | A New Method Towards High-Order WENO Schemes on Structured and Unstructured Grids | verified | 0.95 | alternative WENO families | threshold_met |
| E15 | weights | Simple Smoothness Indicator WENO-Z Scheme | verified | 0.95 | nonlinear weight design | threshold_met |
| E16 | learning | Enhancement of Shock-Capturing Methods via Machine Learning | verified | 0.95 | machine learning and recent directions | threshold_met |
| E17 | frontier | An Improved RBF-WENO Scheme for Hyperbolic Conservation Laws | verified | 0.95 | machine learning and recent directions | threshold_met |
| E18 | weights | A New WENO-NIP Scheme for Hyperbolic Conservation Laws | verified | 0.95 | nonlinear weight design | threshold_met |
| E19 | learning | Machine Learning-Based WENO5 Scheme | verified | 0.95 | machine learning and recent directions | threshold_met |
| E20 | frontier | High-Fidelity WENO5IS-THINC-BVD Hybrid Reconstruction for Compressible Multiphase Flows | verified | 0.95 | machine learning and recent directions | threshold_met |
| E21 | weights | High Order WENO-ZN Schemes for Hyperbolic Conservation Laws | verified | 0.95 | nonlinear weight design | threshold_met |
| E22 | meshes | ADER-WENO Finite Volume Schemes with Space-Time AMR | verified | 0.95 | unstructured and adaptive meshes | threshold_met |
| E23 | structure | High-Order Finite Volume WENO Schemes for Shallow Water Equations with Dry States | verified | 0.95 | physical constraints | threshold_met |
| E24 | foundations | Efficient Implementation of Weighted ENO Schemes | verified | 0.95 | WENO foundations | threshold_met |
| E25 | learning | WCNS3-MR-NN: Machine-Learning Shock Capturing with Accuracy Preservation | verified | 0.95 | machine learning and recent directions | threshold_met |
| E26 | weights | An Improved WENO-Z+ Scheme for Solving Hyperbolic Conservation Laws | verified | 0.95 | nonlinear weight design | threshold_met |
| E27 | meshes | ALE ADER-WENO Finite Volume Schemes with Local Time Stepping | verified | 0.95 | unstructured and adaptive meshes | threshold_met |
| E28 | applications | Bandwidth-Optimized WENO for DNS of Compressible Turbulence | verified | 0.95 | fluid applications | threshold_met |
| E29 | families | Central WENO Schemes for Hyperbolic Systems | verified | 0.95 | alternative WENO families | threshold_met |
| E30 | foundations | Weighted Essentially Non-oscillatory Schemes | verified | 0.95 | WENO foundations | threshold_met |
| E31 | structure | Divergence-Free Reconstruction of Magnetic Fields and WENO Schemes for MHD | verified | 0.95 | physical constraints | threshold_met |
| E32 | meshes | A Central WENO Scheme on Non-Uniform Meshes | verified | 0.95 | unstructured and adaptive meshes | threshold_met |
| E33 | families | Hermite WENO Schemes and Their Application as RKDG Limiters | verified | 0.95 | alternative WENO families | threshold_met |
| E34 | applications | A High-Order Incompressible Flow Solver with WENO | verified | 0.95 | fluid applications | threshold_met |
| E35 | structure | Implementation of WENO Schemes in Compressible Multicomponent Flow Problems | verified | 0.95 | physical constraints | threshold_met |
| E36 | foundations | High Order Weighted Essentially Nonoscillatory Schemes for Convection Dominated Problems | verified | 0.95 | WENO foundations | threshold_met |
| E37 | meshes | Arbitrary High-Order Non-Oscillatory Finite Volume Schemes on Unstructured Meshes | verified | 0.95 | unstructured and adaptive meshes | threshold_met |
| E38 | applications | Low-Numerical-Dissipation Patch-Based AMR for LES of Compressible Flows | verified | 0.95 | fluid applications | threshold_met |
| E39 | structure | Positivity-Preserving High-Order Finite Difference WENO Schemes for Compressible Euler | verified | 0.95 | physical constraints | threshold_met |
| E40 | families | A Family of High-Order Targeted ENO Schemes for Compressible-Fluid Simulations | verified | 0.95 | alternative WENO families | threshold_met |
| E41 | weights | An Improved WENO Scheme for Hyperbolic Conservation Laws | verified | 0.95 | nonlinear weight design | threshold_met |
| E42 | applications | Projection Methods for Incompressible Flow with WENO Finite Differences | verified | 0.95 | fluid applications | threshold_met |
| E43 | families | Targeted ENO Schemes with Tailored Resolution Property | verified | 0.95 | alternative WENO families | threshold_met |
| E44 | structure | Finite-Volume WENO Scheme for Viscous Compressible Multicomponent Flows | verified | 0.95 | physical constraints | threshold_met |
| E45 | families | Developing High-Order Weighted Compact Nonlinear Schemes | verified | 0.95 | alternative WENO families | threshold_met |
| E46 | structure | High-Order Well-Balanced Finite Volume WENO for Shallow Water with Moving Water | verified | 0.95 | physical constraints | threshold_met |
| E47 | weights | An Improved WENO Scheme with a New Smoothness Indicator | verified | 0.95 | nonlinear weight design | threshold_met |
| E48 | families | An Efficient Class of WENO Schemes with Adaptive Order | verified | 0.95 | alternative WENO families | threshold_met |
| E49 | families | Simple Smoothness Indicator and Multi-Level Adaptive Order WENO | verified | 0.95 | alternative WENO families | threshold_met |
| E50 | families | An Adaptive Central-Upwind WENO Scheme | verified | 0.95 | alternative WENO families | threshold_met |
| E51 | families | A New Adaptive WENO-theta Scheme | verified | 0.95 | alternative WENO families | threshold_met |
| E52 | foundations | foundations 与 applications 的桥接 | verified | 0.93 | 结构连通性 | threshold_met |
| E53 | foundations | foundations 与 computing 的桥接 | verified | 0.93 | 结构连通性 | threshold_met |
| E54 | foundations | foundations 与 families 的桥接 | verified | 0.93 | 结构连通性 | threshold_met |
| E55 | foundations | foundations 与 frontier 的桥接 | verified | 0.93 | 结构连通性 | threshold_met |
| E56 | foundations | foundations 与 learning 的桥接 | verified | 0.93 | 结构连通性 | threshold_met |
| E57 | foundations | foundations 与 meshes 的桥接 | verified | 0.93 | 结构连通性 | threshold_met |
| E58 | foundations | foundations 与 structure 的桥接 | verified | 0.93 | 结构连通性 | threshold_met |
| E59 | foundations | foundations 与 weights 的桥接 | verified | 0.93 | 结构连通性 | threshold_met |

## 5. 调度器如何作出选择

每轮搜索实际执行以下顺序：

```text
1. 对每个未耗尽组件执行 progressive widening；
2. 生成新的文献候选，并把未重复候选放入 frontier；
3. 生成尚未检查过的组件对桥接候选；
4. 对所有 frontier 候选计算调度分数；
5. 选择分数最高的候选；
6. 执行候选，产生 Observation；
7. 用证据阈值验证 Observation；
8. 更新 obligations、component visits、reward、status 和事件流；
9. 写入 checkpoint；
10. 检查停止条件。
```

本次运行中的证据决策很整齐：51 个文献候选均为 `success=true`、`evidence_strength=0.95`，8 个桥接事件为 `evidence_strength=0.93`，均高于 0.70 阈值，因此没有触发 rejected 或 blocked 分支。

## 6. 搜索结果与限制

这次运行证明了模块可以完成“目标向量化 → 多域展开 → progressive widening → frontier 调度 → 证据验证 → 跨域桥接 → 停止判定 → 账本落盘”的闭环。

但它遍历的是当前装入的 51 个候选目录。`frontier_remaining=0` 的含义是目录已遍历完，而不是整个 WENO 文献空间已经穷尽。若要达到开放世界检索，还需要接入 Crossref、OpenAlex、arXiv、Scopus、Web of Science 或期刊 API，并把全文抽取、引用图和重复版本归并接到当前事件流上。

图中约定：蓝色节点表示过程或已验证候选；黄色节点表示决策或桥接；绿色节点表示最终结果；红色节点表示失败分支或风险。实线表示实际执行路径，未绘制的 rejected/blocked 分支是模块支持但本次未触发的分支。
