# Swarm Search Kernel

一个面向长程 Agent 任务的 Python 搜索内核。它把搜索建模为可动态扩展的领域图：多个 Agent 保留局部记忆并共享访问状态与信息素；未知边界可继续生成探针；新发现通过提案、独立复核和共识提交为带版本的领域或目标更新。

该内核提供通用搜索机制，不负责替调用方实现具体搜索源、外部工具或领域证据真实性验证。

## 功能

- 有界与开放搜索域，以及通过 Provider 和生成器动态扩展候选。
- 多 Agent 的当前位置、路径历史、局部记忆、访问密度和共享信息素。
- 对新领域、新义务、约束、搜索策略和桥接关系进行提案、独立复核、共识提交与版本记录。
- 可恢复的搜索账本、协调器检查点、事件流和完整性相关统计。
- 明确区分候选池耗尽、预算耗尽、Provider 截断和来源确认耗尽。
- 严格布尔输入与义务证据校验、版本化提案冲突保护，以及桥接先执行后连通。
- 检查点恢复共识策略和随机状态；Provider 传输错误执行有限重试。

## 安装

需要 Python 3.10 或更高版本。运行时不依赖第三方库。

```powershell
python -m pip install .
```

在源码目录直接运行也可以，无需安装：

```powershell
python -m search_domain.cli --demo
python -m unittest -v test_agent_search.py test_swarm_search.py
```

## 快速开始

```python
from search_domain import (
    AgentState,
    DomainComponent,
    SearchLedger,
    SwarmCoordinator,
    SwarmSearchEngine,
    vectorize_goal,
)

goal = vectorize_goal(
    "find and verify a useful route",
    ["evidence"],
    {"open_world": True},
    root_component="research",
)
ledger = SearchLedger(goal, [
    DomainComponent("research", "Research", bounded=False),
])
coordinator = SwarmCoordinator(
    ledger,
    [AgentState("scout-a"), AgentState("scout-b")],
    min_support=2,
)

# Register domain-specific generators, providers, and an executor before running.
```

## 通用初始化层

`search_domain` 的核心不是领域工作流。新任务应先通过
`SearchRequest`、`ProviderRegistry` 和 `initialize_search()` 创建真实搜索会话，
再由 `SwarmSearchEngine` 执行。初始化层会生成可审计的 `SearchPlan`，创建目标、
根搜索域、Agent 池、Provider 路由和预算，并在 `checkpoint_dir` 中保存
`plan.json`、`ledger.json`、`coordinator.json` 和 `report.json`。

```python
from search_domain import (
    ExpansionBatch, ExpansionProvider, Observation, Option,
    ProviderRegistry, SearchCursor, SearchRequest, initialize_search,
)

registry = ProviderRegistry()

def make_provider(plan):
    def provider(region, cursor, agent, coordinator):
        # 接入真实的论文、网页、数据库或业务工具；不要返回 demo 数据。
        rows = fetch_real_sources(region.label, cursor)
        return ExpansionBatch(
            options=[Option(row.id, region.region_id, row.title,
                            evidence_refs=[row.url]) for row in rows],
            cursor=SearchCursor("my-source", "pagination",
                                cursor.offset + len(rows)),
            exhausted=not rows,
        )
    return provider

registry.register("my-source", make_provider)

def execute(option, goal):
    result = read_and_verify_source(option)
    return Observation(
        result.success, result.facts, result.evidence_strength,
        evidence_refs=result.references,
        obligation_evidence=result.obligation_evidence,
    )

session = initialize_search(
    SearchRequest(
        "research the requested topic",
        obligations=("evidence coverage",),
        provider_ids=("my-source",),
        checkpoint_dir="artifacts/search_session",
    ),
    registry=registry,
    executor=execute,
)
report = session.run()
```

如果没有匹配的 Provider 或执行器，初始化层会显式抛出
`SearchInitializationError`，不会自动回退到 `cli --demo`。`--demo` 只用于内核
smoke test；它不代表真实外部搜索。

完整的无限空间搜索开发基线见
[开发文档](UNBOUNDED_SEARCH_DEVELOPMENT_DOCUMENT_V1.md)。文档将相对完备性定义为
预算内搜索前缀、路线公平、证据质量和未知边界的组合报告，不宣称全空间穷尽。
证据使用三层账本：唯一 `CanonicalSource`、召回路径 `SourceHit`、执行结果
`ObservationRecord`。同一来源的多次命中会保留路径，但不会虚增独立来源数。

运行时还支持复核预算、外部请求预算和路线公平欠账报告。Bootstrap 注册的动态
能力需要 `CapabilityDescriptor` 和 witness；用户仍可以直接注册自己的 Provider，
系统不会自动生成或执行未注册的 AI Provider。

完整输入输出结构、多 Agent 发现协议和 Provider 接口见 [接口规范](INTERFACE_SPEC.md)。领域集成应提供自定义 verifier，以处理来源独立性、否定事实、单位和具体领域语义。

## 可视化控制台

`visualizer/` 提供 Swarm Observatory 前端，`visualizer_server.py` 提供本地静态服务与 SSE 事件桥。启动后打开 <http://127.0.0.1:8765/visualizer/> 即可回放搜索轨迹：

```powershell
python visualizer_server.py
```

浏览器不执行搜索内核，只消费事件。真实运行可以把 `visualizer_bridge.VisualizerEventBridge` 作为 `event_sink` 接入 `SwarmSearchEngine`，也可以向 `/api/ingest` POST 事件信封。字段约定和接入示例见 [可视化说明](visualizer/README.md)。

## 开放搜索边界

`frontier_exhausted` 只适用于有界候选空间。开放组件即使当前没有候选，也会保留未知边界探测语义；实际运行通常由步数、时间或外部预算停止。信息素和多 Agent 状态用于引导遍历，不构成无界空间的完备性保证。Provider 的注册和结果真实性仍由集成方负责。

## 验证

```powershell
python -m unittest -v test_swarm_search.py test_bootstrap.py test_grammar.py test_web_provider.py test_open_world_development.py
python -m unittest -v test_agent_strategy_search.py
python -m search_domain.cli --demo
```

`test_agent_strategy_search.py` 会运行真实数值策略评估，耗时数分钟。

## 文档

- [接口规范](INTERFACE_SPEC.md)：输入、输出、Provider、发现提案与检查点格式。
- [搜索设计](AGENT_SEARCH_DESIGN.md)：动态搜索域、个体与群体状态、遍历策略。
- [实现审查](SWARM_SEARCH_REVIEW.md)：行为边界、完整性判据与已知限制。
- [可视化控制台](visualizer/README.md)：事件字段、桥接方式与本地启动说明。
- [WENO 策略搜索实验](WENO_STRATEGY_SEARCH_REPORT.md)：使用 Agent 策略层运行真实数值实验并分析精度限制因素。
