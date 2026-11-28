# 通用开放世界搜索内核与主动学习工作流

本文只定义通用 Agent 搜索层，不修改任何 WENO 适配器，也不把某一领域的字段写入核心协议。

## 目标

给定一个可能无界、可能分裂成多个不连通子域的任务，Agent 群体需要持续完成四件事：

1. 生成当前已知搜索域中的候选；
2. 主动探测未知边界和未知子域；
3. 从执行结果中发现新的搜索维度、策略族、约束和桥接关系；
4. 经独立复核和共识后，把新发现写回搜索域，使后续 Agent 真正使用新的搜索能力。

核心目标不是“把一个候选列表搜完”，而是维护一个会被证据改变的搜索图和策略语法。

## 三层对象模型

### 目标层

`GoalSpec` 保留任务陈述、义务、意图向量和约束。目标可以在搜索过程中被提案修订，但任何修订都必须增加 `goal_version`，并保留旧版本快照。

```text
Goal = (statement, obligations, intent_vector, constraints, evidence_threshold)
```

### 域层

`DomainRegion` 表示一个局部搜索域；它不是候选集合，而是候选生成规则、边界状态和邻接关系的容器。

```text
Region = (semantic_signature,
          parent,
          neighbors,
          providers,
          known_boundary,
          unknown_boundary,
          maturity,
          version)
```

无界 region 永远不能因为当前 provider 暂时没有产出而标记全局耗尽。

### 策略语法层

这是当前内核仍需补齐的层。它描述“什么算一个合法候选”，而不是描述某个候选的参数。

```text
StrategyGrammar = {
    dimensions: [DimensionSpec...],
    operators: [OperatorSpec...],
    constraints: [ValidityRule...],
    generators: [GeneratorSpec...],
    evaluators: [EvaluatorSpec...],
    version: int
}
```

一个新发现可以改变 `StrategyGrammar`，从而产生原先不存在的候选类型。

## Provider 的两级结构

Provider 必须分成两类，不能把两者都叫作 frontier probe。

### 候选 provider

在已有策略语法中生成候选，例如分页、查询词、参数组合、邻居节点和局部突变。

```text
CandidateProvider(region, cursor, agent, grammar)
    -> ExpansionBatch(options, discoveries, cursor, stats)
```

### 语法 provider

探测“当前语法之外是否存在新的搜索维度”。它的输出不是普通候选，而是结构化提案：

```text
GrammarProvider(observation_window, agent, grammar)
    -> GrammarProposal
```

语法 provider 可以由以下信号触发：

- 多个候选在同一失败模式上失效；
- 某个区域长期零收益但仍有高不确定性；
- 不同 Agent 发现了相互矛盾的证据；
- 新来源、新工具或新表示方式出现；
- 一个现有策略在局部目标上成功，但无法解释跨区域迁移失败。

## 主动学习闭环

每轮搜索按以下顺序执行：

```text
1. 读取目标、地图、策略语法和版本
2. 各 Agent 选择区域与 provider
3. 生成普通候选和未知边界探针
4. 调度候选并执行
5. 记录 Observation、局部记忆、访问密度和信息素
6. 对失败模式、冲突和新证据做结构化归因
7. 生成 GrammarProposal / DomainProposal / BridgeProposal
8. 由不同 Agent 独立复核
9. 达到共识后提交版本化更新
10. 注册新 provider、维度或 evaluator
11. 重新计算受影响区域的边界和优先级
12. 保存检查点和事件日志
```

关键点是第 10 步。提案提交后必须改变后续候选生成能力，不能只在日志中记录“发现”。

## 提案类型

通用内核需要在现有提案类型之外增加以下协议：

```text
new_dimension
new_operator
new_strategy_grammar
new_candidate_provider
new_evaluator
new_validity_rule
new_bridge
new_domain
new_obligation
constraint_refinement
```

提案最小结构：

```json
{
  "proposal_id": "stable-id",
  "kind": "new_strategy_grammar",
  "title": "human-readable hypothesis",
  "source_agent": "agent-id",
  "region_id": "region-id",
  "payload": {
    "parent_grammar_version": 3,
    "dimensions": [],
    "operators": [],
    "validity_rules": [],
    "provider_factory": "registered-capability-id",
    "evaluator_factory": "registered-capability-id"
  },
  "evidence_refs": [],
  "confidence": 0.0,
  "goal_version": 1,
  "domain_version": 4
}
```

提案不能直接携带任意可执行代码。provider 和 evaluator 必须通过受信能力注册表引用，避免搜索结果把不可审计的执行逻辑注入内核。

## 提案复核与共识

复核至少分为四项：

1. **可生成性**：新语法能产生稳定且可去重的候选；
2. **可执行性**：候选有对应执行器，失败也能返回结构化证据；
3. **可判定性**：存在最小的有效性和停止判据；
4. **增量价值**：新语法覆盖了当前 provider 无法覆盖的区域。

只有同时满足以下条件才能提交：

```text
独立支持数 >= min_support
存在独立复核证据
confidence >= consensus_threshold
challenge_count < support_count
parent grammar/domain version 仍然有效
```

提交后：

```text
grammar_version += 1
domain_version += 1
affected regions 重新挂接 provider
旧候选仍保留，但按 grammar_version 标记
所有事件写入 append-only history
```

## 边界探针的正确含义

边界探针不是固定函数，而是一组可学习的行为：

```text
参数边界探针       在已知维度外推
表示边界探针       更换候选表示或编码
方法族探针         搜索新的操作符组合
来源边界探针       切换数据源、索引或工具
连通性探针         尝试两个 region 之间的桥
语义边界探针       改写查询、目标分解或义务
```

调度器应根据 provider 的边际收益、重复率、新发现率和未解释失败率轮换这些探针。一个 provider 的 `exhausted` 只表示该 provider 的当前游标耗尽，不表示整个 region 或任务耗尽。

## Agent 状态与记忆

每个 Agent 保留：

```text
当前位置和路径历史
局部候选摘要
失败模式摘要
尚未复核的假设
最近使用的 provider
探索率和剩余资源
```

共享层保留：

```text
访问密度
信息素
候选签名索引
provider 统计
提案状态
目标和域版本历史
```

局部记忆用于避免重复和形成局部假设；共享记忆用于群体协同。单个 Agent 的发现只有进入提案流程后才会改变全局语法。

## 不连通搜索域

发现新 region 时先创建独立节点，不自动合并。跨域只能通过 `new_bridge` 提案生成桥接候选；桥接执行并达到证据阈值后，才建立可达边。

调度器必须同时维护：

```text
reachable regions
unconnected regions
bridge candidates
bridge failures
```

无连接不等于不存在连接，只表示当前证据不足。

## 预算和停止

开放任务至少使用三类预算：

```text
execution_budget      执行候选
expansion_budget      生成候选和新 provider
review_budget         复核提案
```

停止报告必须拆开：

```text
budget_exhausted
obligations_verified
bounded_frontier_exhausted
plateau_under_current_grammar
pending_proposals
unconnected_regions
```

`plateau_under_current_grammar` 只能说明当前语法下收益下降。它不能阻止语法 provider 继续提出新维度，也不能被解释为整个任务空间饱和。

## 可审计指标

每轮保存：

```text
new_candidates
duplicate_candidates
provider_yield
new_dimensions
new_operators
new_regions
new_bridges
proposal_accept/reject/challenge
gain
marginal_gain_per_cost
grammar_version
domain_version
reachable_prefix_coverage
unknown_boundary_mass
```

开放域的完整性报告使用两层语言：

1. 当前 grammar/provider 生成前缀的覆盖和证据质量；
2. 尚未探索的 grammar、provider、region 和无限边界。

全局无限完备性永远不能由有限预算证明。

## 对现有代码的接入边界

现有 `search_domain` 已经提供：

- `DomainRegion`；
- `ExpansionProvider`；
- `AgentState` 和局部记忆；
- 信息素和访问密度；
- `DiscoveryProposal`；
- 独立复核、共识、`goal_version` 和 `domain_version`；
- 检查点与事件历史。

通用内核下一阶段需要补充：

1. `StrategyGrammar`、`DimensionSpec`、`OperatorSpec` 和版本化注册表；
2. `GrammarProposal` 的验证器；
3. provider/evaluator capability registry；
4. 提案提交后的动态 provider 注册，而不是只能挂接预注册 provider；
5. 语法版本变化后的候选签名和缓存失效规则；
6. 新维度收益与未知边界质量的统一统计。

这些改动应在通用 `search_domain` 层完成。WENO 只作为未来的一个领域适配器，不能反向决定通用协议。

## 验收标准

一个真正完成的通用主动搜索内核必须通过以下测试：

1. 初始只有一个 provider，执行结果提出新维度；
2. 新维度经两个独立 Agent 复核后，自动注册新的 provider；
3. 后续轮次确实生成旧语法无法生成的候选；
4. grammar/domain 版本增加，旧检查点可恢复；
5. 提案被挑战时不会改变全局语法；
6. 新 region 未连通时仍被搜索，但不计入 reachable coverage；
7. provider 局部耗尽不会导致开放域全局停止；
8. 连续预算增加但当前 grammar 平台时，系统仍能继续探索语法前沿；
9. 报告明确区分当前语法饱和与全局任务饱和。

