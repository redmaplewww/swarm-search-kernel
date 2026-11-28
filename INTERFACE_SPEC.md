# Agent 搜索域接口规范 v1.0

当前实现是 Python 包 `search_domain`，不是 Skill。`agent_search.py` 是兼容入口和命令行 facade；新代码应从包导入。

## 通用初始化入口

新任务不应调用 `search_domain.cli --demo` 作为搜索入口。使用
`SearchRequest`、`ProviderRegistry` 和 `initialize_search()` 创建真实的
`SearchSession`：初始化器生成 `SearchPlan`，创建目标和根域、Agent 池、Provider
路由以及开放域预算，然后启动 `SwarmSearchEngine`。没有匹配 Provider 或执行器时
会抛出 `SearchInitializationError`，不会静默回退到 demo。

```python
from search_domain import ProviderRegistry, SearchRequest, initialize_search

registry = ProviderRegistry()
registry.register("source", provider_factory)
session = initialize_search(
    SearchRequest(
        "research a new topic",
        obligations=("evidence coverage",),
        provider_ids=("source",),
    ),
    registry=registry,
    executor=real_executor,
)
report = session.run()
```

初始化器保持领域中立：默认只创建一个开放 root 域，后续领域组件由 Provider 的
discovery proposal 经独立复核后加入。论文、网页、财报、课程和实验等能力必须以
Provider/Executor/Verifier 注册，不写入核心搜索器。

### Grammar、Capability 与恢复

`initialize_search()` 默认创建 `generic-open-world` 的 `StrategyGrammar` 和
`CapabilityRegistry`。调用方可以通过 `SearchRequest.initial_grammar` 提供初始
语法，或通过 `capabilities=` 注入受信 Provider/Evaluator 工厂。提案只能引用
已注册的 capability ID；工厂可以提供 `validate(grammar, payload)` 方法，返回
`False` 时能力不会激活。能力激活失败会保留提案并写入
`capability_activation_failed` 事件。

已保存的会话可以使用：

```python
session = SearchSession.resume(
    "artifacts/search_session",
    registry=registry,
    executor=real_executor,
)
report = session.run()
```

恢复会重新加载目标、游标、Provider 统计、Agent 路径、grammar/domain 版本和
证据账本；动态 Provider 依据已提交提案和重新注册的 capability factory 构造。
缺失的 Provider 或 capability 会显式失败，不会静默从头开始。

```python
from search_domain import (
    GoalSpec, DomainComponent, Option, Observation, CandidateBatch,
    SearchLedger, SearchEngine, vectorize_goal,
)
```

## 输入结构

### `GoalSpec`

| 字段 | 类型 | 必填 | 规则 |
|---|---|---:|---|
| `goal_id` | `str` | 是 | 稳定任务标识 |
| `statement` | `str` | 是 | 原始目标描述 |
| `obligations` | `list[str]` | 是 | 至少一个，作为验收义务 |
| `intent_vector` | `dict[str, float]` | 否 | 结构化目标向量 |
| `constraints` | `dict[str, Any]` | 否 | 预算、时间、开放世界等约束 |
| `evidence_threshold` | `float` | 否 | `[0, 1]`，默认 `0.70` |
| `root_component` | `str` | 是 | 搜索图根组件 |

`vectorize_goal()` 只生成结构化特征，不冒充语义 embedding。真实 embedding 可放进 `intent_vector`。

### `DomainComponent`

```python
DomainComponent(
    component_id="research",
    label="research domain",
    bounded=False,
    metadata={"source": "papers"},
)
```

`bounded=False` 表示仍允许生成新候选；只有生成器返回 `CandidateBatch(exhausted=True)` 才表示当前组件耗尽。

### `Option`

```python
Option(
    option_id="research-001",
    component_id="research",
    title="inspect primary evidence",
    vector={"evidence_quality": 0.8},
    actions=["search", "read", "extract"],
    expected_gain=0.7,
    uncertainty=0.6,
    cost=1.0,
    risk=0.1,
    bridge_to=None,
    kind="search",
)
```

必填字段为 `option_id`、`component_id`、`title`。`cost` 必须大于零；数值必须有限。候选使用组件、标题、动作和向量生成稳定签名进行去重。

### 生成器接口

```python
def generate(
    component: DomainComponent,
    start: int,
    count: int,
) -> CandidateBatch:
    ...
```

`start` 是该组件的游标，`count` 是本轮允许生成的最大数量。生成器必须返回 `CandidateBatch`，不能返回裸列表。

### 执行器接口

```python
def execute(option: Option, goal: GoalSpec) -> Observation:
    ...
```

执行器必须显式返回成功、事实、证据强度、备注、新候选和可选的连通组件。`success` 必须是布尔值；义务可通过 `obligation_evidence: {义务: [来源引用]}` 显式绑定来源。内核要求至少一个义务匹配后才会判为 verified。异常应在适配层转换为 `Observation(success=False, notes=...)`，不要让单个工具故障破坏整个长程运行。

### 桥接器接口

```python
def bridge(left: DomainComponent, right: DomainComponent, goal: GoalSpec) -> Sequence[Option]:
    ...
```

桥接提案只创建待执行的 `kind="bridge"` 选项；桥接选项必须设置 `kind="bridge"` 和 `bridge_to`。只有桥接执行成功且证据达到阈值，连通图才建立边。

### `SearchConfig` 与事件流

```python
SearchConfig(
    max_steps=100,
    widening_constant=2.0,
    widening_alpha=0.5,
    exploration=0.85,
    checkpoint="artifacts/session/ledger.json",
)
```

可选的 `event_sink(event: Mapping[str, Any])` 会收到每个已执行候选的事件。事件至少包含 `option_id`、`component_id`、`status`、`matched_obligations`、`coverage`、`evidence_strength`、`rationale` 和 `notes`，适合接入日志、监控或 UI。

## 输出结构

`SearchEngine.run()` 返回 `SearchReport`，也支持旧代码的 `report["coverage"]` 访问。

```json
{
  "goal_id": "...",
  "goal_vector": {"obligation_count": 3},
  "stop_reason": "all_obligations_verified",
  "steps": 6,
  "obligations": {
    "evidence": ["research-001"],
    "validation": ["test-002"]
  },
  "coverage": 1.0,
  "reachable_components": ["research", "implementation"],
  "unconnected_components": [],
  "frontier_remaining": 25,
  "verified_options": 4,
  "blocked_options": 2
}
```

当 `constraints.bridge_required=true` 时，`all_obligations_verified` 还要求所有已声明组件从根组件可达；否则会继续搜索，最终以预算耗尽并列出未连通组件。

`stop_reason` 的合法值：

- `all_obligations_verified`：所有义务都有达标证据；
- `frontier_exhausted`：所有有界组件耗尽；
- `budget_exhausted`：达到步数/工具/时间预算。

`unconnected_components` 永远单独输出。它为空只表示从根组件可达，不表示这些组件已被穷尽。

## 状态与事件

候选状态为：

```text
frontier -> scheduled -> verified
                     -> rejected
                     -> blocked
```

每次执行都会产生事件，至少包含：`option_id`、`component_id`、`status`、`matched_obligations`、`coverage`、`evidence_strength`、`rationale`、`notes`。

检查点 JSON 顶层包含 `schema_version="1.0"`、目标、组件、候选、状态、证据、连通边和事件，可通过 `SearchLedger.load(path)` 恢复。

## 运行示例

```powershell
python agent_search.py --demo
python -m search_domain.cli --demo --checkpoint artifacts/agent_search_demo/ledger.json
python -m unittest -v test_agent_search.py
```

## 多 Agent 虫群接口

开放世界任务使用 `SwarmSearchEngine`，它与 `SearchEngine` 共用账本和候选模型：

```python
from search_domain import AgentState, SwarmCoordinator, SwarmSearchEngine

coordinator = SwarmCoordinator(
    ledger,
    [AgentState("scout-a"), AgentState("scout-b")],
    min_support=2,
)
engine = SwarmSearchEngine(
    ledger,
    generators,
    execute,
    coordinator,
    proposal_reviewer=review,
    max_rounds=100,
    max_steps=1000,
)
report = engine.run()
```

`AgentState` 的关键字段为 `agent_id`、`role`、`current_region`、`current_node`、
`energy`、`exploration_rate`、`local_memory` 和 `path_history`。`DomainRegion` 保存
共享地图的 `neighbors`、`known_boundary`、`unknown_boundary`、`confidence`、
`maturity` 与 `version`。

执行器可以在 `Observation.discoveries` 中返回发现提案：

```json
{
  "kind": "new_domain",
  "title": "archive",
  "region_id": "root",
  "payload": {"component_id": "archive", "label": "Archive"},
  "evidence_refs": ["source-17"],
  "confidence": 0.86
}
```

提案的状态为 `proposed -> reviewing -> committed`。提交要求达到
`min_support`、置信度阈值和至少一个独立复核；同一 Agent 不能复核自己的提案。
重复提交只增加支持数，不等同于审查。复核必须提供不与提案来源重叠的
`evidence_refs`，通过 `coordinator.review_proposal(..., evidence_refs=[...])`
提交；回调需要返回 `(approve, evidence_strength, note, evidence_refs)`。
提交后：

- `new_domain` / `split_domain` 更新账本组件和 `domain_version`；
- `new_obligation` / `obligation_refinement` 更新目标义务、证据索引和
  `goal_version`；
- `new_constraint` 更新目标约束和 `goal_version`；
- `new_search_strategy` 在共识后将已注册的 Provider 挂接到指定区域并更新 `domain_version`；
- `new_bridge` 创建待执行桥接选项，不直接更新已验证连通边；
- `new_option` / `boundary_expansion` 把新前沿写回账本。

协调器还维护访问密度、信息素、新颖度和事件流。`save(path)` 保存完整状态；
`SwarmCoordinator.load(path, ledger)` 在恢复后的 `SearchLedger` 上恢复 Agent、
地图、提案、版本历史、共享记忆、共识策略和随机数状态。Provider 函数仍需重新注册；目标或领域版本变化后，旧提案会标记为 `stale`。

`SwarmReport` 返回 `goal_version`、`domain_version`、Agent 快照、提案快照、
已提交/待处理提案、发现的组件与义务、已访问节点数和信息素节点数。无界组件
不会因为当前生成器返回 `exhausted=True` 就被报告为 `frontier_exhausted`；
边界探针会在前一枚探针消费后继续生成，直到预算或外部终止策略生效。

## 自适应扩张 Provider

当边界探针需要打开新的搜索来源时，使用 `ExpansionBatch` 和
`SearchCursor`，而不是让执行器返回一个没有后继的泛化探针：

```python
from search_domain import ExpansionBatch, SearchCursor, SwarmSearchEngine

def crossref_page(region, cursor, agent, coordinator):
    records = fetch_crossref(region.label, offset=cursor.offset)
    return ExpansionBatch(
        options=[to_option(record) for record in records],
        cursor=SearchCursor(
            provider_id="crossref",
            mode="pagination",
            offset=cursor.offset + len(records),
            query=region.label,
        ),
        exhausted=len(records) == 0,
    )

engine = SwarmSearchEngine(
    ledger,
    generators,
    execute,
    coordinator,
    providers={"crossref": crossref_page, "citations": citation_expand},
    provider_map={"research": ["crossref", "citations"]},
)
```

协调器为每个区域和 Provider 保存 cursor、尝试次数、检查数、匹配数、过滤数、
产出数、新候选数、重复数、
blocked 次数和 exhausted 状态。当一个 Provider 没有新产出或已经耗尽时，会轮换到
同一区域的下一个 Provider。传输错误不计为零收益，默认有限重试，超过重试上限后才暂停。未显式返回游标时，内核按已检查行数推进回退偏移。`SwarmReport.expansion_stats` 和协调器检查点会保存这些边际收益数据，用于检测“继续增加预算但没有新发现”的状态。

### 2026-10-22 Provider 行为修订

每个区域与 Provider 独立保存游标和统计。调度按尝试次数公平推进，也会访问
未连通区域的检索入口；这表示可独立检索，不表示发现了物理或语义连通边。
`max_expansions` 限制单次 `run()` 的 Provider 调用数，`max_steps` 限制候选执行数，
`max_rounds` 限制调度轮数。Provider 内部实际 HTTP 请求数必须由适配器另行记录。
纯检索适配器可设 `expansion_only=True`：只扩张搜索域，不执行新候选，候选保留在
frontier 供后续筛选流程使用，避免把检索等同于审查。

Web Provider 可以通过请求 `metadata` 提供 `provider_id`，适配器会把该 ID 写入
每个 `SearchCursor`；同一 Web 适配器挂载到多条路线时不能复用固定的
`web-search` 游标身份。通用词法扩张还支持可选的 `expansion_term_allowlist`，
用于限制由标题/摘要生成的下一轮查询词。白名单只控制查询扩张，不把 HTTP 可访问
或关键词命中提升为科学证据；领域适配器仍需自行做来源和内容核验。

收益在账本去重及提案入库后计算。重复候选不算新增；连续零收益达到
`zero_yield_patience` 时暂停该路线。网络异常单独记录 `errors`/`last_error`，
保留游标并按有限重试策略恢复，不增加零收益计数；超过 `error_retry_limit` 后才暂停。
调用 `resume_provider(region_id, provider_id)` 可以清除暂停并继续。

停止原因：`expansion_budget_exhausted` 表示扩张调用预算用尽；
`expansion_routes_paused` 表示还有因错误或零收益暂停的路线；
`expansion_routes_exhausted` 仅表示已注册的路线报告耗尽。适配器遇到 API 深度上限通过
`truncated=true` 和 `pause_reason=depth_cap` 单独表示，不得计为耗尽。
WENO 适配器的 Crossref 路线使用 cursor 深分页；OpenAlex 的基础分页在 10,000 条后可能需要 API key 才能使用 cursor 分页。
三者均不代表无界搜索空间遍历完成。新策略和新区域仍可能带来发现。

恢复时分别加载 `SearchLedger` 与 `SwarmCoordinator`，重新注册 Provider 函数；
函数不序列化。所有影响后续请求的状态必须进入 `SearchCursor.metadata` 或独立
持久化的适配器状态。游标必须属于返回它的 Provider，协议不匹配会显式报错。
WENO 实例保存原始响应、请求日志、候选元数据、账本、协调器和报告；使用
`python weno_provider_campaign.py --resume --max-expansions 52` 继续。
修复访问故障后可加 `--resume-paused`，此参数会重新启用所有暂停路线。

当前限制：Provider 集由调用方注册；提案可以组合已注册的 Provider，但没有自动构造新 Provider 的代码合成器；
共识要求不同 Agent 身份，但无法仅凭身份保证独立证据。向量相似度和信息素
只影响搜索优先级，不能作为完整性证明。

### 三层证据账本

真实研究的持久回放接口由 `search_domain.campaign` 与 `telemetry` 提供：`start / pending / advance / export / check`。事件包 schema_version=2，`seq` 跨恢复单调递增，每个事件包含实际候选、程序个体、信息素、证据计数与累计预算快照。`round/step` 为执行段计数。`source_mode=real` 标识本地真实输入，合成演示在独立 `/api/demo`；导入包不自动获得本地真实来源身份。

`reviews.json` 通过已保存的 URL open 返回及短摘录应用主题判定；搜索摘要不能满足义务。已应用判定摘要不可静默修改；最终来源表和报告仅导出已应用的判定。候选签名去重和来源 URL 去重分开，必要时记录 alias 关联。`check` 核对摘录关联、最终状态/计数/预算、事件连续性、请求批次数与直接 Bing 路由。

宿主 token 实耗未知时保存 null。查询预算不包含网页阅读，context_tokens 为交接提示而非宿主硬限。完整字段、恢复步骤及演示含义见 [测试与展示流程](docs/search-quality/TESTING-AND-DEMONSTRATION.md)。

候选去重与证据计数分离。`EvidenceLedger` 保存三类记录：

- `CanonicalSource`：归一化 URL、文档标识或内容哈希后的唯一来源；
- `SourceHit`：查询、Provider、Region、Agent 和游标发现该来源的路径；
- `ObservationRecord`：执行器对来源的实际观察、证据强度、义务匹配、内容哈希和独立性组。

同一来源被多个查询命中时只增加命中记录，不增加独立来源数；同一来源的多次执行仍保留多个 Observation。`SwarmReport.evidence_stats`、
`fairness` 和 `relative_completeness` 分别报告证据数量、路线欠账和预算内搜索前缀指标。

### 运行预算与公平调度

宿主内置搜索优先：`ProviderRegistry.register_host_search(search=None)` 注册可选的真实工具
回调；无回调时通过 checkpoint 下的 mailbox 与宿主交接。`SearchRequest.provider_weights`
可配置路线权重，默认宿主为 8，宿主可用时所有补充路线的基础权重归一化为合计 1。
不同权重按加权公平调度并保留饥饿保护；同权重保留原轮内公平逻辑。
`fairness.routes` 附带 `configured_weight`、`allocation_weight`、`routing_blocked`。

宿主尚未执行请求时，`HostSearchPending` 在 Provider prepare 阶段触发；引擎保存
`pending_host_search` 并以 `host_search_pending` 停止。等待不计请求、错误、零收益或耗尽，
恢复后保留原游标。协议和真实 smoke 见 [宿主搜索说明](docs/search-quality/HOST-SEARCH-PROVIDER.md)。
Bing HTML 默认阻断，只有显式 `allow_bing_search=True` 才能启用；宿主桥接没有隐含 Bing 回退。

`SearchRequest` 支持 `review_budget`、`request_budget`、`fairness_window` 和
`max_starvation_rounds`。Provider 每次扩张调用默认消耗一个 request budget；
适配器可以通过 `coordinator.consume_request(n)` 记录额外外部调用。提案复核通过
`coordinator.consume_review()` 计量，预算耗尽时保留 pending proposal，并使用
`review_budget_exhausted` 或 `request_budget_exhausted` 停止原因。

调度按 Provider/Region 的尝试次数和 starvation rounds 选择欠账路线，并在
`SwarmReport.fairness` 中报告窗口、路线欠账、区域欠账和最低配额是否满足。它保证
预算内的机会分配，不表示所有来源已经被搜索。

### Capability 描述符

Bootstrap 的 `ProviderRegistry` 使用严格能力注册。动态 Provider 需要
`CapabilityDescriptor`，声明类型、最大调用次数、最大运行时间和 witness；提案
payload 中的 `capability_witness` 必须匹配。旧的直接 `SwarmCoordinator` 注册接口
仍允许非严格模式，以保持已有领域适配器兼容。当前能力校验是资源和输入契约层，
尚未提供操作系统级沙箱。
