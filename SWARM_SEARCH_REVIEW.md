# 虫群搜索方案重新审查

审查对象：`search_domain` 通用搜索包及其 WENO 适配器。
审查结论：当前实现是“可审计的有限前沿调度器”，不是完整的开放式虫群搜索。

## 1. 总结结论

用户的判断成立。当前实现保留了虫群搜索的一部分思想：

- 有多个搜索组件；
- 有 frontier；
- 有探索项；
- 有访问次数和奖励；
- 有共享账本；
- 有桥接候选；
- 有检查点和事件流。

但它还没有实现虫群搜索最关键的机制：

- 个体在未知空间中的自由游荡；
- 个体自己的局部记忆和路径记忆；
- 环境级共享痕迹或信息素；
- 主动发现未知边界；
- 由发现反向修改搜索域；
- 由发现反向修改目标义务；
- 群体对新概念的提案、确认和统一；
- 多个个体并行或异步探索；
- 对开放空间的渐近覆盖估计。

因此，当前名称更准确地说是：

```text
带证据账本的 progressive-widening graph search
```

而不是：

```text
open-world swarm exploration
```

## 2. 搜索域审查

### 当前实现

`DomainComponent` 只有以下主要状态：

```text
component_id
label
bounded
metadata
exhausted
generated_cursor
visits
reward_sum
```

组件在搜索开始时由外部一次性传入。WENO 适配器直接预先建立 9 个组件：

```text
foundations
weights
families
meshes
structure
applications
computing
learning
frontier
```

搜索过程中虽然 `SearchLedger.add_component()` 允许添加组件，但没有任何正常执行路径会根据新发现自动调用它。组件也没有动态的创建、拆分、合并、降级、冻结和重命名事件。

### 审查结论

**搜索域层：部分完成，不完整。**

当前的搜索域是预先定义的分类目录，不是会被探索过程改变的未知领域。

它能够表达：

- 已知的局部领域；
- 领域是否还有候选生成能力；
- 领域访问次数；
- 领域之间是否有已验证桥接。

它不能表达：

- 一个个体发现了原分类之外的新领域；
- 一个领域内部出现两个需要拆分的子问题；
- 两个领域在证据上应当合并；
- 当前义务覆盖不足，需要增加新的领域；
- 某个领域的边界在哪里；
- 某个领域是否只是另一个领域的命名变体；
- 某个领域已经被过度探索而边界收益下降。

### 应有的搜索域模型

搜索域需要从静态组件升级成动态知识图中的区域节点：

```text
DomainRegion = {
    region_id,
    label,
    parent_region,
    aliases,
    semantic_vector,
    known_boundary,
    unknown_boundary,
    obligations,
    neighboring_regions,
    active_agents,
    maturity,
    confidence,
    provenance,
    version
}
```

一个新发现不能直接覆盖原有分类，而应先形成提案：

```text
DiscoveryProposal(kind="new_domain")
    -> novelty check
    -> evidence check
    -> overlap check
    -> swarm consensus
    -> DomainRegion version update
```

这样才允许“自由游荡”真正改变地图，而不是只在既有组件内部取候选。

## 3. 搜索空间审查

### 当前实现

当前的 `Option` 是一个已经命名好的候选动作：

```text
option_id
component_id
title
vector
parent_id
actions
expected_gain
uncertainty
cost
risk
evidence_refs
bridge_to
kind
```

它本质上是一个候选任务记录，而不是一个可以继续扩展的空间节点。

当前搜索空间由候选生成器返回，WENO 适配器的生成器只从静态 `SOURCES` 数组中切片。`Observation.new_options` 虽然存在接口，但 WENO 执行器没有产生新候选。因此搜索空间实际上是：

```text
已知 51 个来源记录
    ↓
全部进入 frontier
    ↓
依次执行
    ↓
frontier 耗尽
```

不存在从一个候选向未知邻域移动的过程。

### 审查结论

**搜索空间层：不完整。**

当前空间具备有限图搜索的基本形状，但没有开放空间的未知部分。

它能够表达：

- 已知候选；
- 候选之间的父子关系字段；
- 候选的成本、风险和收益；
- 候选是否已验证；
- 已知组件之间的桥接。

它不能表达：

- 尚未命名的候选区域；
- 从候选执行结果产生的未知邻居；
- 引用、被引、相关工作、同义词和反例扩张；
- 多个候选构成的局部密度和边界；
- 某个区域已知部分与未知部分的比例；
- 因新发现产生的新义务或新约束。

### 应有的搜索空间模型

开放搜索空间至少应同时包含“已知节点”和“未知边界”：

```text
SearchSpace = {
    known_nodes,
    frontier_nodes,
    boundary_probes,
    rejected_nodes,
    blocked_nodes,
    aliases,
    edges,
    regions,
    coverage_estimates,
    source_provenance
}
```

`boundary_probe` 是关键。它不是一篇已经知道的论文，而是一个探索动作，例如：

```text
从 WENO-Z 扩展引用网络
从 TENO 搜索同义术语
从非结构 WENO 搜索同一作者的后续工作
搜索某一时期所有包含 weighted essentially non-oscillatory 的论文
搜索当前结论的反例或失败报告
迁移到相邻但未连通的物理问题
```

只有把 boundary probe 纳入 frontier，算法才有可能主动发现未知空间。

## 4. 搜索算法审查

### 当前实现

当前 `SearchEngine.run()` 每轮只执行一个候选：

```text
渐进扩展
→ 生成桥接
→ scheduler.choose()
→ executor(option)
→ verifier.verify()
→ ledger.record()
→ 检查停止
```

`ProgressiveScheduler` 是一个全局单调度器。它根据以下分数选出一个候选：

```text
score(o) ∝
    expected_gain × (0.5 + uncertainty)
    / (cost × (1 + risk))
    × (novelty + exploration_bonus)
```

这不是多个个体在空间中移动，而是一个中央调度器从候选队列中取出下一项。

### 审查结论

**搜索算法层：具备前沿调度能力，但不构成完整虫群算法。**

当前实现有“群体账本”，但没有“群体个体”。

缺少的核心对象包括：

```text
AgentState
LocalMemory
Position
PathHistory
Energy / Budget
SensorModel
Role
CommunicationState
```

缺少的核心过程包括：

```text
individual sensing
local exploration
random walk / Lévy move / mutation
local novelty detection
stigmergic update
agent-to-agent communication
role switching
return / migration / teleport bridge
collective consensus
```

当前的 `exploration=0.85` 只是 UCB 风格分数中的一个探索奖励，不等于个体自由游荡。它不会产生新方向，只会在已经存在的候选中调整选择顺序。

因此，当前算法是：

```text
centralized frontier scheduling
```

而不是：

```text
decentralized multi-agent swarm exploration
```

## 5. 新发现是否应该修改领域和义务

应该，而且这是虫群搜索与普通队列搜索的关键区别之一。

但不能让任何一个个体的单次噪声发现直接修改全局目标。需要一个“发现—提案—确认—合并”的群体循环：

```text
个体局部观察
    ↓
新颖性检测
    ↓
形成 DiscoveryProposal
    ↓
其他个体独立复核或寻找反例
    ↓
共享账本聚合证据
    ↓
达到确认阈值
    ↓
修改领域、义务、边界或约束
    ↓
重新生成 frontier
    ↓
重新分配个体任务
```

建议支持以下发现类型：

```text
new_domain
split_domain
merge_domain
new_obligation
obligation_refinement
new_constraint
new_alias
new_bridge
counterexample
duplicate_cluster
boundary_expansion
```

例如，一个个体在搜索“WENO 低耗散”时发现大量论文实际使用 `TENO`、`WCNS` 或 `THINC-BVD` 作为替代术语，它不应只生成一条普通候选，而应上报：

```text
new_alias / boundary_expansion
建议把 TENO、WCNS、THINC-BVD 加入目标搜索词和搜索域边界
```

如果多个独立个体又发现“低耗散”与“谱分辨率”“modified wavenumber”“bandwidth optimization”高度相关，则应生成：

```text
obligation_refinement
将“低耗散”拆分为：
    平滑区耗散
    激波耗散
    色散误差
    湍流能谱保持
```

这就是群体认知的统一：不是某个个体私下改变目标，而是个体发现被转化为可审查的全局结构更新。

## 6. 应增加的群体状态

### 个体状态

```text
AgentState = {
    agent_id,
    role,
    current_node,
    current_region,
    local_memory,
    path_history,
    energy,
    exploration_temperature,
    sensor_capability,
    last_observation,
    status
}
```

角色可以动态变化：

```text
scout       负责发现边界
forager     负责深入高收益区域
bridge      负责连接不连通区域
auditor     负责复核证据和寻找反例
mapper      负责整理新领域和新义务
```

### 群体共享状态

```text
SwarmMemory = {
    known_map,
    pheromone_field,
    novelty_field,
    uncertainty_field,
    visited_density,
    blocked_map,
    proposal_pool,
    consensus_state,
    goal_versions,
    domain_versions,
    coverage_estimates
}
```

### 个体移动规则

每个个体下一步不应只从现有 Option 中选择，而应在以下动作中选择：

```text
exploit_known_candidate
explore_boundary
random_walk
levy_jump
follow_pheromone
avoid_visited_region
follow_citation_edge
spawn_new_query
bridge_to_disconnected_region
return_to_high-value_node
```

可使用如下概率结构：

```text
P(move) ∝
    α × novelty
  + β × uncertainty
  + γ × expected_gain
  + δ × pheromone_gradient
  - λ × revisit_density
  - μ × cost
```

其中 `random_walk` 和 `Levy jump` 不是无目的随机，而是给未知边界保留探索概率。

## 7. 新发现的全局更新机制

建议把 `Observation` 扩展为：

```text
Observation = {
    facts,
    evidence,
    discovered_nodes,
    discovered_edges,
    discovered_regions,
    proposed_obligations,
    proposed_constraints,
    aliases,
    counterexamples,
    confidence,
    provenance
}
```

然后由 `SwarmCoordinator` 处理：

```text
1. 接收所有个体观察；
2. 对新发现去重和聚类；
3. 判断是否超出已有领域边界；
4. 形成领域、义务或约束提案；
5. 分配其他个体进行独立复核；
6. 达到共识阈值后提交新版本；
7. 重新建立 frontier 和桥接任务；
8. 重新分配个体角色；
9. 记录 GoalVersion / DomainVersion；
10. 继续搜索。
```

所有修改都必须版本化：

```text
goal_v1 → goal_v2
domain_map_v1 → domain_map_v2
obligation_set_v1 → obligation_set_v2
```

不能直接覆盖旧目标，否则无法判断搜索是因为目标完成，还是因为目标被中途改变。

## 8. 完整性应该如何定义

开放世界不能证明“全部搜索完”。应该把完整性分成四级：

### L0：固定候选完整

当前 51 个候选是否全部处理。现有模块已经能做到。

### L1：声明空间完整

指定数据库、时间范围、关键词、语言和文献类型后，分页结果是否全部拉取。当前模块没有实现。

### L2：关联扩展完整

对所有核心节点完成参考文献、被引文献、同义词和相关作者扩展。当前模块没有实现。

### L3：开放边界收敛

连续若干轮扩展没有产生新的高相关节点，且新义务和新领域提案收敛。当前模块没有实现。

因此当前只能声明：

```text
在当前静态候选目录和预算内完成
```

不能声明：

```text
WENO 搜索空间已经完整遍历
```

## 9. 最终审查结论

| 层级 | 当前状态 | 结论 |
|---|---|---|
| 搜索域 | 静态组件目录 | 不足以表示动态发现边界 |
| 搜索空间 | 有限 Option 集合 | 没有真正的未知边界和新邻居生成 |
| 搜索算法 | 单中央调度器 | 不是多个体自由游荡的虫群算法 |
| 共享记忆 | 事件账本 | 有记录，但没有信息素式动态影响 |
| 新发现 | `new_options` 接口存在 | 没有自动升级领域和义务的闭环 |
| 群体统一 | 共享 ledger | 没有提案、复核、共识和版本化更新 |
| 完整性 | 当前候选目录耗尽 | 不能推出开放空间完整 |

最终结论：**这套搜索方案的工程骨架是完整的，但虫群搜索的核心认知机制还没有构建完整。** 当前最需要的不是继续增加某个领域的文献，而是把系统从“固定地图上的候选调度”升级为“可发现新区域、可修改地图、可修改目标、可形成群体共识的开放搜索系统”。

优先级应为：

1. 先增加动态搜索空间和未知边界探针；
2. 再增加个体状态、局部记忆和多角色游荡；
3. 再增加共享信息素/新颖性场和异步通信；
4. 再增加新发现提案与目标、领域、义务版本化；
5. 最后增加收敛和完整性报告。

## 10. 2026-10-22 实现复审补充

以上结论记录的是重构前状态；本节记录后续代码变化和仍未解决的问题。

### 已补上的行为

- 搜索域可以在共识后新增区域；Provider 会继承到新区域，并使用独立游标。
- 调度器按各区域的尝试数公平扩张，不会只探索根区域；没有证据桥接时，账本仍保留组件不连通。
- 游标、请求统计、检查点可以恢复；Provider 函数需重新注册。
- 扩张批次记录检查数、方法匹配数、过滤数、重复数和新选项数；HTTP 错误与零收益分开处理。
- API 深度上限以截断暂停报告，不再冒充源耗尽。
- `expansion_only` 保持新候选在 frontier，避免把检索动作误算成审查。
- 重复提案只增加支持数，不再自动成为审查。提交需要 reviewer 提供独立的 `evidence_refs`。
- `new_search_strategy` 提案可以在复核共识后，将已注册的 Provider 接入指定区域，并记录在领域版本历史中。
- 有界生成器的非最终空页不会被当作生成结束。

### 复审仍发现的限制

1. Provider 的集合仍由调用方预先注册。引擎能组合已注册策略，但没有根据新发现自动构造新的检索策略或 API 适配器。
2. 当前多个 Agent 在单进程同步轮次中行动，不是并行、异步的自由游荡；信息素用于排序，但没有概率覆盖保证。
3. Provider 的 `evidence_refs` 字符串由适配器提供，内核不能验证 DOI、URL 内容、来源独立性或来源是否支持主张。共识门槛不是学术真实性验证器。
4. 新领域默认继承父区域全部 Provider。Provider 必须按区域语义限制查询，否则会在多个区域重复抓取。
5. 区域邻接与账本的证据连通边是不同概念。新领域提案可创建地图邻居，但只有经验证桥接才能改变 `reachable_components`。
6. “零收益暂停”是有限探索策略，不是空间完成证明；恢复路线只保留游标，不会使已经观察过的候选重新变新。

结论：模块现在有动态扩张、状态记忆、共享信息素、提案复核及版本化地图/目标的可执行骨架；它仍是**同步的、Provider 驱动的开放搜索内核**，不具备无界空间完备性证明或自动策略创造能力。

## 11. WENO 检索适配器复审

- 适配器通过 Crossref 与 OpenAlex 分页、OpenAlex 被引检索和参考文献图扩展取回元数据。检索不读取全文。
- 关键词集合采用多种 WENO 拼写和应用领域查询，但不是所有数据库、语言、别名或会议论文的完整词表。
- 每个源均有分页和每次运行扩张预算；命中上限标记 `truncated`，不是完整性结论。
- 候选按 DOI 或规范化标题去重。该规则无法覆盖所有无 DOI 版本、预印本/期刊版本及标题变化。
- 引用路线从 5 个核心方法 DOI 分别分页；Crossref 查询为 cursor 分页。旧 offset 检查点通过 replay-skip 迁移，避免直接跳过结果。
- 标题匹配只做宽松候选过滤。当前标题中的流体词统计是初筛，不等于纳入决定；一般 WENO 理论与非流体应用会留待人工/后续筛选。
- 2026-10-22 初期运行使用了元数据占位执行器，导致候选被写成拒绝状态。迁移保留原检查点并将候选恢复为 frontier；之后改用 `expansion_only`，检索不代表筛选。
- 当前结果没有人工全文复核，也没有独立验证全部 DOI、卷期页码、重复版本或数值结论。不能称为 WENO 全文献综述。
