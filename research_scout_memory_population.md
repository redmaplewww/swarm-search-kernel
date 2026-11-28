# 记忆、随机游走与种群规模：文献侦察笔记

日期：2026-10-18

## 初步结论
- “马陆没有记忆”不成立。已有实验报告了 Orthoporus texicolens 的振动习惯化/去习惯化；另有会议摘要报告操作性条件作用。但目前没有足够证据证明马陆具有复杂的空间地图或长期路线记忆。
- 马陆不是昆虫，而是节肢动物门、多足亚门、倍足纲（Diplopoda）。
- 随机游走、多随机行者首达、可陷入的自回避游走、有限记忆随机游走、外部环境记忆和群体记忆都有成熟理论或仿真对应。
- 大种群可通过冗余提高“至少一个个体逃出/找到资源”的概率，但不能普遍替代记忆：共享陷阱、资源竞争、疾病、捕食和个体间相关性会削弱冗余。
- 直接相关的种群模型表明，空间记忆可改变承载力和密度依赖；因此“记忆”和“种群规模”是交互项，而不是简单替代关系。

## 重点文献
1. Bullock, McKeown & Robertson (2009), *Habituation and Dishabituation to a Vibrational Stimulus by a Millipede, Orthoporus texicolens*, Transactions of the Illinois State Academy of Science 102:199–203.
2. Holmes, Robertson & Watson (2009), *Operant conditioning via electrical stimulus in millipedes Orthoporus texicolens*, Illinois State Academy of Science supplement (会议摘要).
3. Cloudsley-Thompson (1951), millipede 对温度、湿度、振动、接触和光暗的感觉反应。
4. Rosenberg (2016), *New observations ... mass migrations in millipedes ...* Zoological Research/PMC.
5. Collett & Collett (2002), *Memory use in insect visual navigation*, Nature Reviews Neuroscience.
6. 昆虫认知综述：昆虫导航使用地标、路径积分和联结学习，但不等于所有昆虫都有认知地图。
7. Burns, Foucaud & Mery (2011), *Costs of memory: lessons from ‘mini’ brains*, Proceedings of the Royal Society B.
8. Hemmer (1986), *Trapping of genuine self-avoiding walks*, Physical Review A.
9. Bravo Yuste (1997), *Escape Times of j Random Walkers from a Fractal Labyrinth*, Physical Review Letters.
10. Ni et al. (2013), *The Minimal Complexity of Adapting Agents Increases with Fitness*, PLOS Computational Biology；随机迷宫中一位信息位足以显著改变导航。
11. Riotte-Lambert et al. (2017), *Spatial memory shapes density dependence in population dynamics*, Proceedings of the Royal Society B；模型中有记忆种群承载力比无记忆种群高约45%，但资源耗竭更强、密度依赖出现拐点。
12. Czaczkes, Grüter & Ratnieks (2015), *Trail Pheromones ...* Annual Review of Entomology；信息可由外部信息素轨迹保存，并与个体记忆协同。
13. Fischer, Mostaghim & Albantakis (2020), *How cognitive and environmental constraints influence the reliability of simulated animats in groups*, PLOS ONE；组大小、传感器和记忆容量共同影响可靠性。
14. Couzin et al. (2002), *Collective Memory and Spatial Sorting in Animal Groups*；群体历史可影响后续集体行为，即使个体没有显式历史知识。

## 推荐最小模型
- 环境：二维格点或连续迷宫；随机矩形/渗流障碍；一个或多个出口；障碍密度和连通性可控。
- 个体状态：位置、朝向、能量、最近 k 步、访问计数、可选的共享信息素场。
- 记忆水平：m=0（Markov 随机游走，只看当前位置和即时传感器）；m=1…k（有限历史，避免立即回退或重复最近状态）；spatial map（保存访问位置/死路信息）；external memory（共享、衰减的信息素或轨迹场）。
- 主要指标：首达时间 T、限时逃出率 p_m(T)、覆盖率、陷阱停留时间、能量消耗、繁殖率、种群承载力。
- 扫描参数：N=1,2,4,...；记忆长度 k；障碍密度 φ；连通性；陷阱深度；死亡率 μ；个体相关性 ρ；信息素衰减率。
- 关键分析：独立个体至少一个成功 P=1-(1-p_m)^N；达到目标 q 所需种群 N_q=ceil(log(1-q)/log(1-p_m))；首达时间 E[min(T_1,...,T_N)] = ∫ S_m(t)^N dt；若失败由共享陷阱决定，使用相关个体/环境重复试验，不能直接套独立公式。

## 可检验假设
H1：开放、稳定环境中，零记忆或短记忆因成本可能最优。
H2：障碍密度高但可连通时，短记忆显著减少重复和陷阱停留；增大 N 只能部分替代。
H3：存在共享不可逃逸区域时，增大 N 不能解决相关失败，必须改变感知或控制规则。
H4：外部记忆在中高密度下可能比个体地图更省成本，但个体数降到无法维护轨迹时会失效。
H5：记忆收益随环境可预测性升高而增加，最优记忆长度通常是中等而非无限大。

## 马陆研究的直接实验建议
- 先用视频测量碰撞后的反转概率、持续运动长度、沿壁运动、进入凹槽后的停留时间和退出概率。
- 同一只个体重复测试新障碍与已遇障碍，加入间隔和干扰刺激，区分空间学习、习惯化、感觉适应和疲劳。
- 比较 N=1、2、4、8、16 个体；同时操控湿度、光照、食物和障碍连通性。
- 将“个体记忆”和“环境/化学线索”分开：清洗场地、交换个体、改变障碍位置，检验是否存在外部轨迹。


## 进一步检索（两条研究线）

### A. 低认知复杂度 × 高种群冗余
- Torney, Neufeld & Couzin (2009), *Context-dependent interaction leads to emergent search behavior in social aggregates*, PNAS 106:22055–22060. 个体不测量化学梯度、不计算方向，却可通过局部、情境依赖的相互作用形成群体级搜索能力。
- Campos & Méndez (2024), *Dynamic redundancy as a mechanism to optimize collective random searches*, Physical Review E 109:064109. 随机行者可以动态加入/退出；存在使首达时间或集体搜索成本最小的加入率，说明冗余本身也有最优控制问题。
- Fischer, Mostaghim & Albantakis (2020) 直接比较群体规模、传感器和记忆容量：较大群体可提高可靠性，但个体性能和群体可靠性并不总是同步增加；额外传感器可部分替代复杂内部记忆。
- 图搜索理论中，有限记忆个体可由多个个体协作补偿；相关结果表明，常数记忆加足够多的智能体可以探索一般图，而少量个体则需要更多记忆。这类结果是生物问题的算法类比，不能直接当作生态学定律。

### B. “到底多少记忆才够”
- Sakiyama & Gunji (2018), *Optimal random search using limited spatial memory*, Royal Society Open Science 5:171057. 个体只记住有限长度的近期访问痕迹，记忆会衰减；适度有限记忆即可产生更长程、更少回访的搜索，记忆无限增加反而不一定更优。
- Meyer & Rieger (2021), *Optimal non-Markovian search strategies with n-step memory*. 给出 n 步记忆随机搜索的首达时间分析；记忆长度增加可系统改善搜索，但收益递减，且策略本身比单纯增加记忆更重要。
- Feinerman & Korman (2012), *Memory Lower Bounds for Randomized Collaborative Search and Applications to Biology*. 从理论计算机科学角度给出协作搜索的记忆下界，说明“群体数量替代记忆”依赖搜索模型，不能无条件成立。
- Ni et al. (2013), *The Minimal Complexity of Adapting Agents Increases with Fitness*. 在会变化的随机迷宫中，某些适应任务只需记住一个门状态就能显著提高表现；“最小记忆”必须针对任务定义，而非抽象地问有没有记忆。

### C. 记忆进入种群生态学后的结果
- Riotte-Lambert et al. (2017), *Spatial memory shapes density dependence in population dynamics*, Proceedings of the Royal Society B. 个体空间记忆使模型承载力约提高45%，同时加重资源局部耗竭并改变密度依赖曲线，说明记忆会同时改变个体收益和群体反馈。
- Czaczkes, Grüter & Ratnieks (2015), *Trail Pheromones: An Integrative View of Their Role in Social Insect Colony Organization*. 信息素轨迹是外部记忆，可与个体记忆协同；这给出“环境记忆/群体记忆”替代个体脑内记忆的生物学机制。
- 相关移动生态模型把资源记忆、气味衰减和领地行为纳入种群动力学；但目前尚未发现一项工作同时系统扫过“个体记忆容量—种群冗余—障碍陷阱相关性—长期繁殖存活”四者。

## 建议的可发表问题定义
不要把问题写成“记忆是否必要”，而写成：

> 在障碍环境的复杂度、失败相关性和环境变化率给定时，个体记忆长度/容量与种群规模之间是否存在可量化的替代关系？达到给定生存概率或长期增长率所需的最小记忆是多少？

定义状态参数 θ=(障碍密度、连通性、陷阱深度、环境变化率、死亡率、资源空间相关性)，记忆参数 M=(最近 k 步、b bit 有限状态、地图容量 B、衰减时间 τ)，种群规模 N，时间窗 H，目标成功概率 q。定义

M*(N,θ,H,q)=min{M: P_persist(N,M,θ,H)≥q}。

同时定义 N*(M,θ,H,q)，两者构成记忆—冗余 Pareto 前沿，而不是寻找一个脱离环境的“通用最小记忆”。

## 推荐的仿真分层
1. **单体基线**：M0 为 Markov 随机游走；M1 为避免立即回退；Mk 为保存最近 k 步；MF 为有限状态死路记忆；MM 为访问地图；ME 为可衰减共享轨迹场。
2. **环境**：二维格点或图，控制障碍占比 φ、可达区域连通性 κ、死胡同深度 L、出口/资源点数量和位置相关性；另设环境随时间变化率 ν。
3. **种群机制**：独立个体、碰撞/排斥、局部通信、共享轨迹场四种层级；加入能量、死亡和繁殖，使“逃出一次”与“种群持续存在”分开。
4. **输出**：首达时间、至少一个个体成功率、成功个体比例、限时灭绝概率、长期增长率 λ/R0、覆盖率、陷阱占用、回访率和每次成功的能耗。
5. **统计**：每个参数格点至少数百至上千个随机环境重复；把个体随机性和环境随机性分层重采样，报告均值、分位数和置信区间；单独报告共享陷阱造成的个体相关性。

## 关键解析式
若单个体在时间 H 内成功概率为 p_M，且个体条件独立，则至少一个成功的概率为

P≥1=1-(1-p_M)^N，

达到 q 所需的个体数为

N_q=ceil[log(1-q)/log(1-p_M)]。

但这只适合“至少一个成功”的指标。若要求大多数个体成功，需用二项分布尾概率；若要求长期存活，需用带资源和繁殖的个体基础模型或分枝过程，判据是长期增长率 λ>0 或 R0>1。共享陷阱、共同天气和资源竞争会使个体不独立，直接套用上式会高估大种群收益。

## 新颖性判断
已有工作已经覆盖：有限记忆随机搜索、非马尔可夫首达、图探索记忆下界、多行者冗余、群体涌现搜索、空间记忆对承载力的影响。因此“随机游走 + 记忆 + 多个体”作为宽泛题目新颖性不足。

仍有明确价值的切入点是把上述领域真正接起来：
- 把目标从找到一次目标改为带死亡/繁殖的长期种群持存；
- 显式区分个体记忆、共享环境记忆和单纯增加个体数；
- 量化共享陷阱导致的相关失败，给出冗余失效边界；
- 输出记忆—种群规模相图和 Pareto 前沿；
- 用马陆式局部感觉和行为参数做实验校准，而非把马陆直接假设成“无记忆随机行者”。

因此，这个选题有意义，但需要从“有没有记忆”收缩为“在何种环境和人口统计要求下，多少记忆可以被多少冗余替代，以及替代何时失效”。

## 双主线执行文件
- `PLAN.md`：完整实验协议、变量、任务、统计模型、运行顺序和判据。
- `CHECKLIST.md`：执行前、A线、B线、正式统计和结论验收清单。
- 当前阶段：已同时启动 A/B 的共同模型设计与实验契约；尚未运行正式参数扫描，因此没有把设计预期写成计算结果。
