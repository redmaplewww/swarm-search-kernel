# 无限空间虫群搜索算法开发文档 v1.0

**文档状态：** 开发基线

**适用范围：** 通用开放域搜索内核，以及未来接入的论文、网页、数据库、实验、WENO 等领域适配器。

**当前基线：** 2026-10-30 工作区版本；`pytest -q` 已通过 89 个测试。

## 1. 已确认的产品与算法边界

本系统面向可能无限、可能分裂、可能持续变化的搜索空间。系统不承诺在有限时间内搜索完全部空间，也不把一次 Provider 耗尽解释为全局空间耗尽。系统必须保证：

1. 在给定预算和已声明能力内持续产生搜索动作；
2. 搜索路径有可解释的收益、风险、证据和父子关系；
3. 各 Provider、区域和边界探针得到可审计的公平机会；
4. 候选生成、候选执行、证据验证和能力扩张互相分离；
5. 预算增加时，系统能够继续探索当前语法之外的边界，而不是重复同一批候选；
6. 所有停止原因、未探索区域、待复核提案和证据缺口都被保留。

这里的“相对完备”不是全空间完备性证明，而是对**声明的搜索前缀**提供可比较、可复现、可审计的覆盖报告。报告必须同时说明：当前搜索过什么、采用了哪些生成规则、哪些路线没有得到足够预算、哪些边界仍未知。

通用内核优先开发，WENO 作为领域适配器接入。WENO 的字段、数值求解器和实验指标不能反向写入通用协议。

## 2. 问题形式化

把任务表示为：

```text
Task = (Goal, Regions, Grammar, Providers, Agents, Evidence, Budgets, Versions)
```

其中：

- `Goal`：目标陈述、义务、硬约束、风险上限、证据门槛和停止损失；
- `Regions`：搜索空间中的局部区域。Region 是候选生成规则和边界状态的容器，不是候选列表；
- `Grammar`：什么是合法候选、有哪些维度、操作符、约束和评估器；
- `Providers`：在某个区域和游标下生成候选、链接、查询变体或新能力提案的来源；
- `Agents`：带角色、局部记忆、路径历史和资源状态的搜索个体；
- `Evidence`：来源、命中、执行观察、独立性和义务覆盖的证据链；
- `Budgets`：候选执行预算、空间扩张预算、提案复核预算、时间和外部请求预算；
- `Versions`：目标、领域、语法、Provider 和检查点版本。

系统状态可写成：

```text
S_t = (goal_t, regions_t, grammar_t, providers_t, agents_t,
       source_ledger_t, hit_ledger_t, observation_ledger_t,
       proposals_t, incumbent_t, budgets_t, versions_t)
```

每一步动作 `a` 都必须能够回答四个问题：

1. 它属于哪个 Region 和 Provider；
2. 它相对当前已知前沿增加了什么信息；
3. 它的执行成本、风险和证据要求是什么；
4. 它完成后会如何改变下一步候选生成或调度。

## 3. 总体架构：两个闭环

系统必须同时具备对象层闭环和元层闭环。只有对象层，系统只是扩大候选列表；只有元层，系统只是记录想法，不能真正改变搜索能力。

```mermaid
flowchart TD
    A[GoalSpec 与硬约束] --> B[SearchPlan]
    B --> C[Region Map + StrategyGrammar]
    C --> D[Provider / Boundary Scheduler]
    D --> E[候选、查询变体、链接、桥接动作]
    E --> F[Source/Hit 账本]
    F --> G[Agent 执行器]
    G --> H[Observation 账本]
    H --> I[Verifier 与义务覆盖]
    I --> J[局部记忆、共享记忆、信息素]
    J --> D
    H --> K[失败模式、未知边界、冲突证据]
    K --> L[Grammar/Provider/Region Proposal]
    L --> M[独立复核与挑战]
    M --> N[版本化能力注册]
    N --> C
```

### 3.1 对象层决策闭环

```text
生成或选择 Alternative
→ 执行观察动作
→ 更新证据、假设、incumbent 和记忆
→ 产生支持、淘汰、挑战或分支动作
→ 按新的边际价值选择下一动作
```

### 3.2 元层搜索扩张闭环

```text
发现未解释失败、低收益高不确定区域或新来源
→ 提出新维度、操作符、Provider、Evaluator、Region 或 Bridge
→ 独立 Agent 复核并提出反例
→ 通过能力工厂和最小 witness 验证
→ 原子注册新能力并提升 grammar/domain version
→ 生成旧语法无法生成的新候选
```

元层提交以后，必须改变后续候选生成或评估能力；只写入日志但不改变运行时能力的提案不算完成。

## 4. 核心状态模型

### 4.1 GoalSpec

`GoalSpec` 保存任务陈述和可验证义务。

```text
GoalSpec = {
  goal_id,
  statement,
  obligations[],
  intent_vector,
  constraints,
  evidence_threshold,
  root_component,
  goal_version
}
```

目标义务必须是可观察或可验证的。例如“找到资料”不够具体，应拆成“发现相关来源”“完成来源可访问性验证”“完成独立证据复核”“形成带限制条件的综合结论”。目标变化不得覆盖旧目标，必须增加 `goal_version` 并保留历史快照。

### 4.2 DomainRegion

```text
DomainRegion = {
  region_id,
  label,
  parent_id,
  semantic_signature,
  neighbors[],
  providers[],
  known_boundary,
  unknown_boundary,
  maturity,
  confidence,
  status,
  version,
  visits
}
```

`neighbors` 代表可能存在邻接关系，不代表已经可达。只有通过带有足够证据的 Bridge 执行后，才能写入 `SearchLedger.edges`，并计入 `reachable_components`。

Region 不能因为某一个 Provider 返回空页就标记为全局耗尽。Provider 耗尽、路线暂停、当前语法平台期和全局任务停止必须分别表示。

### 4.3 StrategyGrammar

```text
StrategyGrammar = {
  grammar_id,
  version,
  dimensions[],
  operators[],
  validity_rules[],
  generators[],
  evaluators[],
  metadata
}
```

它描述候选如何被构造和评估，而不是描述某个候选的分数。至少支持以下提案类型：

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

语法版本变化时，受影响的候选缓存、签名索引和 Provider 路由必须带上 `grammar_version`，避免旧语法生成结果被误当成新语法覆盖。

### 4.4 Option / Alternative

候选不是一个孤立分数，而是：

```text
Option = {
  option_id,
  component_id,
  title,
  canonical_payload,
  parent_id,
  actions[],
  expected_gain,
  information_gain_prior,
  uncertainty,
  cost,
  risk,
  evidence_refs[],
  provider_id,
  grammar_version,
  kind,
  bridge_to
}
```

当前 `Option` 已具备路径、收益、不确定性、成本、风险和证据引用字段；后续需要增加来源身份、Provider、语法版本和 canonical payload，避免仅按标题和向量去重。

### 4.5 AgentState

每个 Agent 保存：

```text
AgentState = {
  agent_id,
  role,
  current_region,
  current_node,
  energy,
  exploration_rate,
  sensor_radius,
  local_memory,
  path_history,
  unresolved_hypotheses,
  recent_failures,
  status,
  discoveries
}
```

局部记忆用于避免重复和形成局部假设；共享记忆用于统计访问密度、信息素、Provider 收益、证据冲突和全局边界。单个 Agent 的发现不能直接改变全局语法，必须经过提案和复核。

## 5. 证据模型：source、hit、observation 三账本

这是本项目的正式证据模型。现有 `SearchLedger` 以候选唯一性为中心，后续必须将“来源唯一性”“来源被发现的次数”“来源被执行后的观察”拆开。

### 5.1 Canonical Source Ledger

每个真实来源只保留一个 canonical source：

```text
CanonicalSource = {
  source_id,
  canonical_uri,
  source_type,
  title,
  host,
  document_id,
  content_hash,
  first_seen_at,
  last_seen_at,
  status,
  metadata
}
```

`source_id` 应由 canonical URI、稳定文档标识或内容哈希生成。URL 参数、跟踪参数、重定向地址和同一文档的多个入口必须经过适配器归一化。Source ledger 只回答“这是什么来源”，不回答“它是否已经被验证”。

### 5.2 Source Hit Ledger

一个来源可以被多个查询、Provider、Region 或 Agent 发现：

```text
SourceHit = {
  hit_id,
  source_id,
  provider_id,
  region_id,
  query_id,
  query_text,
  cursor_snapshot,
  agent_id,
  rank,
  relevance_features,
  raw_response_ref,
  discovered_at
}
```

Hit 不等于证据。它只记录召回路径、来源重复度、查询覆盖和 Provider 边际收益。多个 Hit 不得被误计为多个独立证据。

### 5.3 Observation Ledger

来源被执行、读取、解析或实验验证后，产生 Observation：

```text
ObservationRecord = {
  observation_id,
  source_id,
  option_id,
  agent_id,
  executor_id,
  started_at,
  finished_at,
  status,
  facts[],
  evidence_refs[],
  evidence_strength,
  independent_group,
  obligation_matches[],
  extracted_claims[],
  content_hash,
  error,
  notes
}
```

Observation 记录执行结果和失败原因。`evidence_strength` 不能只表示 HTTP 可访问性；领域 Verifier 必须根据来源类型、内容完整性、方法质量、独立性和目标义务进行判断。

### 5.4 证据状态机

```text
discovered
  → canonicalized
  → hit_recorded
  → scheduled
  → observed
  → verified / rejected / blocked
```

状态含义：

- `discovered`：适配器发现了一个原始入口；
- `canonicalized`：已归一化为唯一来源；
- `hit_recorded`：保存了召回路径和查询命中；
- `scheduled`：进入 Agent 执行队列；
- `observed`：执行器返回了结构化观察；
- `verified`：Verifier 认为它满足相应证据门槛；
- `rejected`：执行成功但未满足目标或验证条件；
- `blocked`：网络、权限、解析或资源预算阻止了执行。

### 5.5 独立性规则

证据引用、查询命中和 Agent 身份不能单独证明独立性。Observation 必须带 `independent_group` 或等价的来源关系标签，例如：

```text
same_document
same_press_release
same_dataset
independent_primary_source
independent_secondary_source
derived_from_existing_source
```

同一文档被十个查询命中，仍然只算一个来源；同一新闻稿被多个网站转载，默认不能算独立支持。

## 6. 一轮搜索的标准流程

### 6.1 初始化阶段

```text
SearchRequest
→ 校验目标、义务、约束、预算和 Provider ID
→ 生成 SearchPlan
→ 创建 GoalSpec 与根 Region
→ 创建 StrategyGrammar 与 CapabilityRegistry
→ 创建 Source/Hit/Observation 账本
→ 创建 Agent 池和共享记忆
→ 注册 Provider、Evaluator、Verifier
→ 写入初始检查点
```

初始化层必须拒绝缺少真实执行器或 Provider 的请求，不能静默回退到 demo。现有实现已经通过 `SearchRequest`、`ProviderRegistry` 和 `initialize_search()` 形成这一入口，并把 grammar、Capability Registry 和三层证据账本纳入同一个初始化结果。

### 6.2 调度阶段

调度器在每次动作前选择 `(region, provider, action)` 三元组，而不是只从全局候选列表中选最高分候选。调度过程需要同时考虑：

- 当前 Region 的未探索边界；
- Provider 的尝试次数和边际新颖度；
- 当前路线的公平欠账；
- 未连接 Region 的最低探索配额；
- 待复核提案和潜在新能力；
- 执行成本、失败风险和重复概率。

### 6.3 扩张阶段

Provider 调用必须返回 `ExpansionBatch`：

```text
ExpansionBatch = {
  options[],
  discoveries[],
  cursor,
  exhausted,
  examined,
  matched,
  filtered,
  duplicates,
  truncated,
  paused,
  progress,
  evidence_refs[],
  notes
}
```

`exhausted` 只表示当前 Provider 的当前游标耗尽；`truncated` 表示外部深度上限或 API 上限；`paused` 表示暂时停止；`progress` 表示游标前进，即使该页没有新候选，也不能立即认定路线耗尽。

### 6.4 候选执行阶段

执行器只处理候选，不负责偷偷扩张搜索语法。执行器返回 `Observation`，可以携带结构化 discoveries，但 discoveries 必须进入提案流程。

### 6.5 提案阶段

提案流程：

```text
proposed
→ reviewing
→ committed / challenged / stale
```

提交至少要求：

1. 满足 `min_support`；
2. 至少一个非来源 Agent 独立复核；
3. 有独立证据引用；
4. 置信度达到阈值；
5. 挑战数小于支持数；
6. 提案的 parent goal/domain/grammar version 仍然有效；
7. 新能力通过受信能力工厂的 schema、资源限制和最小 witness。

### 6.6 检查点阶段

每轮或每个可配置间隔保存：

```text
plan.json
ledger.json
source_ledger.json
hit_ledger.json
observation_ledger.json
coordinator.json
provider_state/
report.json
event_history.jsonl
```

Provider 的函数对象不序列化。所有影响下一次请求的游标、查询队列、分页状态、动态查询和适配器私有状态必须进入 `SearchCursor.metadata` 或独立 Provider 状态文件。

## 7. 动作价值与调度策略

动作优先级采用保守的边际价值模型：

```text
score(a) =
  [decision_value(a)
   + λ information_gain(a)
   + μ hypothesis_discrimination(a)
   + ν boundary_expansion(a)
   + ξ diversity(a)] / cost(a)
  - risk(a)
  - duplicate_probability(a)
```

当前代码已经使用 `expected_gain`、`uncertainty`、`novelty`、`pheromone`、`cost`、`risk`、角色奖励和路线欠账；后续可继续细化信息增益和假设区分价值，并把观测后收益与先验收益分开。`expected_gain` 只能作为先验，不能在结果产生后继续充当观测事实。

调度必须满足最低公平条件：

```text
每个 active Provider 在窗口内至少被尝试一次；
每个未连接 Region 在窗口内至少得到一次边界探测；
每个 pending proposal 在 review budget 内至少得到一次复核机会；
高收益路线可以获得额外预算，但不能永久饿死低收益路线。
```

路线统计至少包括：

```text
attempts, examined, matched, filtered, novel, duplicates,
new_discoveries, errors, marginal_gain_per_cost,
consecutive_zero, paused, exhausted, truncated, fairness_deficit
```

## 8. 无限空间的边界探测

边界不是一个固定函数，而是一组可学习的行为：

1. **参数边界探针**：外推当前维度的值域；
2. **表示边界探针**：切换编码、语言、结构或数据表示；
3. **方法族探针**：尝试新的操作符组合；
4. **来源边界探针**：切换数据库、索引、工具或站点；
5. **连通性探针**：在两个 Region 之间生成 Bridge；
6. **语义边界探针**：改写查询、目标分解或义务表达；
7. **链接边界探针**：沿页面出链、引用、数据集、代码仓库和相关实体扩张。

边界探针的结果应更新：

```text
known_boundary
unknown_boundary
provider_yield
unexplained_failure_mass
grammar_frontier
```

边界探针的成功不等于发现了有效证据；它只能增加搜索域或生成能力的证据。

## 9. 预算和停止语义

预算至少分为：

```text
execution_budget     候选执行与验证
expansion_budget     Provider、查询、链接和新候选扩张
review_budget        提案复核和挑战
request_budget       外部 API/HTTP 请求
time_budget          墙钟时间
```

停止报告必须使用以下互斥或可组合原因：

```text
execution_budget_exhausted
expansion_budget_exhausted
review_budget_exhausted
request_budget_exhausted
all_obligations_verified
expansion_routes_paused
expansion_routes_exhausted
frontier_exhausted_under_current_grammar
plateau_under_current_grammar
pending_proposals
unconnected_regions
external_termination
```

其中：

- `frontier_exhausted_under_current_grammar` 只表示当前语法和已注册 Provider 没有更多候选；
- `plateau_under_current_grammar` 表示边际收益下降，不能解释为全局空间饱和；
- `all_obligations_verified` 表示当前目标义务已满足，但如果任务配置要求继续探索，不能自动终止；
- `expansion_routes_exhausted` 不包括被 API 深度限制截断的路线；
- `unconnected_regions` 表示存在未验证连接，不表示连接不存在。

## 10. 相对完备性报告

系统不输出“搜索完毕百分比”。报告使用多个可审计指标：

### 10.1 声明前缀覆盖

对每个 Provider、Region、Grammar version 记录已检查游标范围、候选数、重复数、过滤数和新颖候选数。

```text
prefix_coverage(region, provider, grammar_version)
= examined_cursor_mass / declared_cursor_mass
```

如果 Provider 没有有限声明的游标范围，则该项为“不可定义”，不能伪造百分比。

### 10.2 路线公平度

```text
fairness_deficit = max_attempts_in_window - attempts(route)
```

报告最大欠账、平均欠账和未获得最低配额的路线。

### 10.3 边际收益

```text
marginal_gain_per_cost
= (new_sources + new_dimensions + new_regions + new_bridges)
  / total_cost
```

它用于调度和平台期诊断，不作为完整性证明。

### 10.4 证据覆盖

```text
obligation_coverage
= verified_obligations / declared_obligations
source_quality
= independent_verified_sources / required_source_groups
```

证据覆盖和搜索空间覆盖必须分开显示。

### 10.5 未知边界质量

报告当前 `unknown_boundary_mass`、未接入 Provider 数量、待复核提案数、未连接 Region 数量和未处理失败模式。相对完备性报告必须同时展示“已覆盖”和“仍未知”。

## 11. 当前代码与目标架构的映射

| 目标能力 | 当前实现 | 后续增强 |
|---|---|---|
| 目标与预算初始化 | `search_domain/bootstrap.py` 已默认创建 grammar/capability，并建立分层 budget policy；证据账本由 ledger 挂接 | 适配器外部状态一致性校验 |
| Region 与 Agent | `search_domain/swarm.py` | 增加公平欠账、假设和失败记忆 |
| Provider 游标 | `ExpansionBatch`、`SearchCursor` | 增加 Provider 状态持久化和 route identity |
| 虫群调度 | `SwarmCoordinator._score()` 已结合收益、风险、重复率、路线欠账和 starvation rounds | 更细的假设区分和边界价值模型 |
| 提案共识 | `DiscoveryProposal` 已支持 review budget、challenge action 和 witness | 更细的复核策略 |
| 语法版本 | `search_domain/grammar.py` 已接入 Bootstrap 和版本历史 | 增加语法变化后的缓存失效和路由重算 |
| 能力注册 | 严格 `CapabilityRegistry` 要求 descriptor，并校验 witness 和工厂输入 | OS 级沙箱、运行时调用/时限强制和回滚 |
| 候选账本 | `SearchLedger` 已挂接 source/hit/observation 三层 `EvidenceLedger`，支持 canonical 去重、命中保留和派生来源归并 | 为更多领域适配器补充独立性组和内容哈希 |
| Web Provider | 已使用 canonical URL 并由扩张流程记录 hit | 增加更多用户提供的 Provider 适配器 |
| 旧候选引擎 | `search_domain/engine.py` | 保持兼容；新功能优先进入 `SwarmSearchEngine` |
| 检查点 | `SearchSession.resume()` 已恢复 plan、游标、动态 Provider 和证据账本 | 增加适配器外部状态一致性校验 |
| 停止报告 | `SwarmReport` 已增加公平度、边际收益、未知边界、证据统计和 review/request budget 停止原因 | 更细的多 Provider 配额报告 |

当前剩余缺口主要是：Capability descriptor 目前提供输入/资源契约和 witness 校验，不是 OS 级沙箱；descriptor 的最大调用次数和运行时长尚未由内核强制执行；多 Provider 的硬配额仍是增强项；跨数据库 Provider 和纯 AI 自动生成 Provider 配置按确认范围暂不实现。

## 12. 目标接口草案

### 12.1 Provider

```python
class ExpansionProvider(Protocol):
    def __call__(
        self,
        region: DomainRegion,
        cursor: SearchCursor,
        agent: AgentState,
        shared: SwarmCoordinator,
    ) -> ExpansionBatch: ...
```

Provider 必须是无副作用可恢复的：同一 `cursor` 重试时不能悄悄跳过数据；游标推进和外部请求日志必须可追踪。

### 12.2 Verifier

```python
class Verifier(Protocol):
    def verify(
        self,
        goal: GoalSpec,
        source: CanonicalSource,
        observation: ObservationRecord,
    ) -> VerificationResult: ...
```

Verifier 负责证据门槛和义务匹配，不负责生成搜索候选。

### 12.3 Capability Registry

```python
class CapabilityFactory(Protocol):
    def validate(self, grammar, payload) -> CapabilityWitness: ...
    def build(self, grammar, payload) -> Callable[..., Any]: ...
    def rollback(self, capability_id) -> None: ...
```

未通过 schema、资源上限和最小 witness 的能力不能进入 active registry。搜索结果只能引用已注册的 capability ID，不能直接注入任意可执行代码。

### 12.4 Evidence Ledger

```python
class EvidenceLedger(Protocol):
    def upsert_source(self, source: CanonicalSource) -> str: ...
    def record_hit(self, hit: SourceHit) -> str: ...
    def record_observation(self, item: ObservationRecord) -> str: ...
    def source_hits(self, source_id: str) -> list[SourceHit]: ...
    def observations(self, source_id: str) -> list[ObservationRecord]: ...
    def independent_groups(self, source_id: str) -> set[str]: ...
```

## 13. 分阶段开发计划

### Phase 0：规格冻结和基线（已完成）

目标：以本文件作为设计基线，保持现有测试通过。

交付：

- 明确无限空间、相对完备、停止语义和证据独立性；
- 固定 `GoalSpec`、`DomainRegion`、`StrategyGrammar`、`Option`、`Observation` 的字段语义；
- 保存当前 89 个测试作为回归基线；
- 增加停止原因和报告字段的契约测试。

### Phase 1：语法扩张与能力注册闭环（已完成）

目标：新提案必须能够改变后续候选生成能力。

实现：

1. Bootstrap 默认创建初始 `StrategyGrammar` 和 `CapabilityRegistry`；
2. 将它们写入 `SearchPlan` 和检查点；
3. `new_dimension`、`new_operator`、`new_candidate_provider` 提交时验证 parent grammar version；
4. 注册前执行 descriptor、witness 和工厂输入校验；
5. 提交后自动挂接受影响 Region，刷新 Provider 路由和候选缓存；
6. 增加“旧语法不能生成、新语法能够生成”的端到端测试。

验收：两个独立 Agent 复核后，新 Provider 被自动注册，下一轮真正生成新候选。

### Phase 2：三层证据账本（已完成）

目标：保留来源唯一性、命中路径和执行证据。

实现：

1. 在 `search_domain/evidence.py` 提供 source/hit/observation 三层账本；
2. 保持 `SearchLedger` 兼容层，将旧候选状态映射到新账本；
3. Web Provider 记录 canonical URL、查询、页码、排名、原始响应引用；
4. 执行器写入 Observation、内容哈希和独立性组；
5. 报告同时输出 unique sources、total hits、observations、verified sources；
6. 增加同一来源多查询命中、独立性组和派生来源归并测试。

### Phase 3：公平调度与相对完备性指标（已完成）

目标：让路线公平和边际收益可测量。

实现：

1. 增加 route deficit 和 region deficit；
2. 为 Provider、未连接 Region 和 pending proposal 提供欠账优先机会，并记录 starvation rounds；
3. 将信息增益、假设区分价值和未知边界价值接入评分；
4. 记录 marginal gain per cost、unknown boundary mass 和 grammar frontier；
5. 增加 review/request budget 计数器和预算耗尽停止原因。

### Phase 4：统一恢复和适配器状态（已完成）

目标：中断后可以从检查点继续同一搜索前缀。

实现：

1. 增加 `SearchSession.resume()`；
2. ProviderRegistry 和 CapabilityRegistry 支持稳定 ID 重新绑定；
3. 恢复 plan、goal、domain、grammar、provider 游标、预算和账本版本字段；
4. 对游标、查询队列、随机数、证据账本和事件历史做一致性检查；
5. 恢复失败时明确报告需要重新注册的能力，而不是静默从头运行。

### Phase 5：多来源和图扩张（按确认范围延期）

目标：减少单一搜索引擎的召回偏差。

跨数据库 Provider、引用/数据集/代码关系图和纯 AI 自动生成 Provider 配置不属于当前阶段。后续若启用该阶段，Provider 仍必须通过用户或受信能力工厂注册，并复用现有公平、预算和独立性协议。

### Phase 6：领域适配器与 WENO（兼容保留）

WENO 适配器沿用通用内核接口，负责：

- WENO 结构、数值格式和求解器参数的候选生成；
- 数值实验执行与误差指标；
- 稳定性、精度和计算成本的 Verifier；
- 领域专用 Provider 和 Grammar 扩张。

WENO 不得修改通用 source/hit/observation 语义，也不得把某个实验的停止原因伪装成全局搜索完备性。

## 14. 验收测试矩阵

### 14.1 语法与能力

1. 初始只有一个 Provider，观察结果提出新维度；
2. 两个独立 Agent 复核后，grammar version 增加；
3. 新 Provider 被自动注册并挂接 Region；
4. 后续轮次生成旧语法无法生成的新候选；
5. parent grammar version 过期时提案变为 stale；
6. 未通过 witness 的能力不能激活。

### 14.2 证据

1. 同一 URL 被多个查询发现时只产生一个 CanonicalSource；
2. 多个查询命中仍保留多个 SourceHit；
3. 同一来源的多次执行保留多个 Observation；
4. 同一文档转载不能自动计为独立来源；
5. 内容哈希变化会产生新的版本或冲突事件；
6. 仅 HTTP 可访问不能直接满足高等级证据义务。

### 14.3 无限空间与停止

1. Provider 空页但游标前进时不会暂停路线；
2. Provider 局部耗尽不会导致 Region 全局耗尽；
3. 未连接 Region 仍获得最低扩张机会；
4. 预算增加时能够继续生成新的查询、链接或语法候选；
5. 当前语法平台期会报告 plateau，而不是全空间完成；
6. 运行报告明确列出 pending proposals、unknown boundary 和 unconnected regions。

### 14.4 恢复与审计

1. 中断后恢复的游标、随机数和 Agent 路径与连续运行一致；
2. Provider 函数未重新注册时恢复明确失败；
3. 事件日志可以重建 source、hit、observation 和 proposal 的因果链；
4. 旧检查点不能覆盖新目标或新 grammar；
5. 重复运行相同 seed 和相同 Provider 状态得到可解释的等价路径。

## 15. 风险与约束

### 15.1 搜索引擎偏差

单一 Web 索引不能代表全空间。必须报告 Provider 集合、索引范围、过滤规则和请求失败，后续通过多 Provider 和链接图扩张缓解。

### 15.2 词法漂移

仅从标题提取词项会产生低价值扩张。需要把词法、同义改写、文档类型、站点、时间、引用和语义改写分层统计，并按边际收益淘汰低价值分支。

### 15.3 证据虚增

重复转载、同一原始文档的多个入口和多个 Agent 的重复执行不能被当成独立证据。三账本和 independent group 是硬约束。

### 15.4 能力注入风险

提案不得携带任意可执行代码。只能引用已经注册、可验证、可回滚的 Provider/Evaluator 工厂。

### 15.5 预算偏置

如果执行预算远小于扩张预算，报告会出现大量“发现但未验证”的来源；如果扩张预算过小，系统会过早陷入当前语法。报告必须同时显示两种预算的消耗和未完成队列。

## 16. 当前开发结论

当前实现已经完成了开放 Provider、分页游标、错误语义、Agent 记忆、提案共识、版本化 Region、三层证据账本、分层预算、公平性报告和检查点恢复。当前可交付内核能够：

```text
默认 Grammar/Capability 初始化
→ 提案驱动的能力注册
→ 三层证据账本
→ 公平调度与分层预算
→ 相对完备性报告
→ 统一恢复
```

这条链路已经形成“在无限空间中持续探索并且能够解释自己为什么走这条路径”的通用内核。它仍然不会声称搜索完全部空间，但能够给出预算内、路径级、证据级和边界级的相对完备报告。

