# 通用虫群搜索初始化层缺口诊断

## 结论

`search_domain` 的核心多Agent引擎可以执行不预设领域的搜索，但当前仓库没有把“自然语言搜索命令”编译成可运行搜索会话的通用初始化层。因此它是一个可嵌入内核，不是当前可直接接收一条命令的完整产品入口。

## 已有能力

`SwarmSearchEngine` 可以处理任意满足接口的目标：`GoalSpec`、`DomainComponent`、`AgentState`、`ExpansionProvider`、`Executor`、`Verifier`、预算和 checkpoint 都是通用类型。

## 缺失层

1. **目标编译器**：从自然语言产生 `GoalSpec.obligations`、约束、证据阈值和开放世界策略。`vectorize_goal()` 只做结构化向量，不能推导义务。
2. **初始领域地图**：从目标生成 root 与初始 `DomainComponent/DomainRegion`。当前 `SearchLedger` 和 `SwarmCoordinator` 要求调用方先传入组件。
3. **Agent 池初始化**：决定 Agent 数量、角色、探索率、共识阈值、随机种子和共享策略。
4. **Provider 能力路由**：按目标绑定论文、网页、财报、课程等 Provider；当前必须显式 `register_provider()` 和 `attach_provider()`。
5. **通用执行器/验证器**：把搜索结果转成 `Observation`，并将具体来源与具体义务绑定；协议存在，实现缺失。
6. **运行策略**：根据“广泛检索/精确回答/持续监测”选择 `max_steps`、`max_expansions`、零收益耐心和早停策略。
7. **非 demo CLI**：当前 `search_domain.cli` 只有 `--demo`，没有接受自然语言命令并启动真实 Provider 的通用入口。

## 本次误路由原因

由于缺少上述初始化层，我在六路任务中让子代理直接阅读设计文档并自行选择入口，又允许 fallback 到 demo。空上下文子代理找不到“从自然语言启动真实通用会话”的入口，于是选择了 `cli --demo`。

## 应有的初始化流程

`raw_request -> GoalCompiler -> DomainMapper -> ProviderRouter -> AgentPool/Coordinator -> SwarmSearchEngine -> EvidenceVerifier -> checkpoint/report`

初始化层应先生成可审计的 `SearchPlan`，再启动搜索；Provider 和验证器应由能力注册表提供，而不是写死 WENO 或任何单一领域。`demo` 只能作为显式 smoke test，不能作为通用搜索 fallback。
