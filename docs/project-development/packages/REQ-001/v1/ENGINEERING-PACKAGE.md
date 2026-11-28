# REQ-001 v1 工程包：无限空间虫群搜索内核

2026-11-09 用户授权的搜索空间、搜索记录、经验对比与 UKB 数据库接入已完成本地技术验证，设计、范围、恢复契约和证据见 [搜索记忆工程记录](SEARCH-MEMORY-INTEGRATION.md)。

2026-11-09 用户授权的执行链路补全已进入验证交付，最新工作包、代码与证据见 [链路补全工程记录](CHAIN-COMPLETION.md)。下文保留前期阶段基线，2026-11-08 查验用于追踪修复起点。

> 2026-11-08 实现程度查验：下文的阶段性“已完成”不应解读为原始自主无界遍历目标已经验收。最新真实 campaign 仍为 expansion_only + 宿主阅读回填；候选公平、元层自主编排和 evaluator 的运行时效果/恢复存在缺口。范围与可复现诊断见 [原目标查验](../../../../search-quality/UNBOUNDED-WORKFLOW-AUDIT-2026-11-08.md)。本次仅记录审计，未修改内核实现。

## 1. 身份与基线

- **需求 ID：** REQ-001
- **需求版本：** v1
- **确认状态：** 用户已确认开发
- **仓库：** [swarm-search-kernel](../../../../../README.md)
- **基线分支：** `main`
- **基线提交：** `f14d4f1e0e9181313f1075bf477198d98656834d`
- **风险级别：** 常规风险。涉及共享搜索状态、持久化检查点、外部 Provider 和证据语义，但不涉及认证权限或破坏性数据迁移。
- **主设计文档：** `UNBOUNDED_SEARCH_DEVELOPMENT_DOCUMENT_V1.md`

开始开发时，工作区已有大量未提交的搜索实验、报告和通用内核改动。本次开发必须保留这些改动，不执行 reset、clean、覆盖或批量格式化。

## 2. 需求与验收追踪

| 需求/验收 ID | 用户可观察行为或约束 | 工作包 | 模块/文件 | 测试 | 证据状态 |
|---|---|---|---|---|---|
| REQ-001-A | 无限空间任务不宣称全空间完成，只报告预算内相对完备性 | WP-0/WP-4 | `swarm.py`, `bootstrap.py` | 停止与报告契约测试 | 已完成 |
| REQ-001-B | 新维度/Provider 提案经独立复核后改变后续生成能力 | WP-1 | `grammar.py`, `swarm.py`, `bootstrap.py` | grammar/provider 集成测试 | 已完成 |
| REQ-001-C | 同一来源多次命中不虚增独立证据，但命中路径必须保留 | WP-2 | `evidence.py`, `ledger.py`, `web_provider.py` | 三账本与独立性测试 | 已完成 |
| REQ-001-D | Provider、Region 和边界探针获得可审计公平机会 | WP-3 | `swarm.py`、报告模型、`budget.py` | 公平调度和预算测试 | 已完成 |
| REQ-001-E | 检查点可恢复同一搜索前缀 | WP-4 | `bootstrap.py`, `swarm.py` | resume 集成测试 | 已完成 |
| REQ-001-F | 旧接口和已有 WENO 适配器保持兼容 | WP-5 | `__init__.py`, 旧引擎和适配器 | 全套回归测试 | 已验证 |

## 3. 仓库调查结果

### 3.1 技术栈和入口

- Python `>=3.10`，依赖仅使用标准库；来源：`pyproject.toml`。
- 通用初始化入口：`search_domain.bootstrap.initialize_search()`。
- 开放世界引擎：`search_domain.swarm.SwarmSearchEngine`。
- 兼容旧引擎：`search_domain.engine.SearchEngine`。
- 主要模型：`search_domain.models`。
- Provider/Grammar：`search_domain.swarm`、`search_domain.grammar`。
- Web 适配器：`search_domain.web_provider`。
- 测试：`test_swarm_search.py`、`test_bootstrap.py`、`test_grammar.py`、`test_web_provider.py` 及已有 WENO 测试。

### 3.2 当前事实

1. Provider 已有游标、分页、重复率、错误、暂停和耗尽统计。
2. Coordinator 已有 Agent 局部记忆、访问密度、信息素、提案共识和版本历史。
3. Grammar 和 Capability registry 已接入 Bootstrap，并可由提案激活动态 Provider。
4. `SearchLedger` 已挂接 source/hit/observation 三层 `EvidenceLedger`。
5. `SearchSession.resume()` 已恢复 plan、游标、Agent、动态能力和证据账本。
6. `pytest -q` 的当前回归为 89 个测试通过。

### 3.3 设计的直白说明

| 设计 | 简单功能介绍 | 预期实现效果 |
|---|---|---|
| Grammar | 规定系统可以用哪些维度、操作符和规则找东西。 | 新想法经过复核后能进入下一轮搜索，旧版本仍可追溯。 |
| Capability Registry | 只允许用户或受信工厂提供的 Provider/Evaluator 被启用。 | 搜索结果不能直接注入任意代码；能力有稳定 ID、见证值和资源声明。 |
| 三层证据账本 | 分开记录“来源是什么”“怎么找到”“实际观察到什么”。 | 同一来源多次命中不会虚增证据，但所有召回路径和观察仍保留。 |
| 公平调度 | 记录每条路线的尝试次数和欠账，轮转低频路线。 | 高收益路线可以多跑，但其他 Provider/Region 不会长期饿死。 |
| 分层预算 | 分开限制候选执行、扩张、复核和外部请求。 | 预算耗尽时报告准确说明是哪一类资源用完，避免误报 Provider 已耗尽。 |
| 检查点恢复 | 保存游标、随机状态、账本和动态提案，随后继续。 | 中断后从同一搜索前缀继续，不静默从头开始。 |
| 相对完备性报告 | 报告已检查前缀、公平性、边界未知量和证据覆盖。 | 给出预算内覆盖程度和剩余未知，不声称无限空间已全部搜索。 |

## 4. 目标设计

本需求的核心行为是“对象层搜索”和“元层能力扩张”同时运行：

```text
Provider/Region 选择
→ 候选与边界扩张
→ source/hit 记录
→ Agent 执行
→ observation 验证
→ 局部/共享记忆更新
→ 提案复核与能力注册
→ grammar/domain 版本更新
→ 重新调度
```

新能力不能由搜索结果直接注入任意代码，只能引用已注册、可验证、可回滚的能力工厂。所有动作都受到独立的 execution、expansion、review 和 request budget 约束。

## 5. 工作包

### WP-0：规格和兼容基线

**前置：** 无。

**步骤：** 固定 `REQ-001` 与开发文档；增加停止原因、相对完备性和版本字段的契约测试；保持旧 `SearchEngine` 和 WENO 适配器可运行。

**完成条件：** 文档、工程包和现有测试语义一致；不改变已有公共调用方式。

### WP-1：Grammar/Capability 默认初始化与动态激活

**前置：** WP-0。

**范围：** `bootstrap.py`、`grammar.py`、`swarm.py`、`__init__.py`。

**步骤：**

1. 为 `SearchRequest`/`SearchPlan` 增加可序列化初始 grammar 配置；
2. Bootstrap 默认创建最小 StrategyGrammar 和 CapabilityRegistry；
3. 将 registry 传入 Coordinator 并保存到检查点；
4. 提案提交时校验 parent grammar/domain version；
5. 通过 capability descriptor、witness 和工厂校验后才激活；
6. 激活 Provider 后挂接受影响 Region，刷新路由并记录版本事件。

**验收：** 初始 Provider 产生新维度提案；两个独立 Agent 复核后，新的 Provider 在下一轮生成旧语法无法生成的候选。

### WP-2：三层证据账本

**前置：** WP-1 的接口稳定。

**范围：** 新建 `search_domain/evidence.py`，改造 `ledger.py`、`web_provider.py`、`models.py`、`swarm.py`。

**步骤：**

1. 添加 `CanonicalSource`、`SourceHit`、`ObservationRecord`；
2. 按 canonical URI/document ID/content hash 建立 source 去重，并沿派生/转载 parent 归并独立性组；
3. Provider 每次命中都写入 hit，不因 source 重复而丢失路径；
4. Executor/Verifier 写入 observation、独立性组和义务匹配；
5. 保留旧 `SearchLedger` 作为兼容门面；
6. 报告同时提供 unique source、hit、observation、verified source 数量。

**验收：** 一个来源被五个查询命中时，unique source 为 1、hit 为 5；同一文档的重复观察不会增加独立来源组数。

### WP-3：公平调度与相对完备性报告

**前置：** WP-1。

**范围：** `swarm.py`、`models.py`、报告序列化和测试。

**步骤：**

1. 增加 Provider/Region/proposal 的 fairness deficit；
2. 实现最小路线配额和欠账优先调度，并用 starvation rounds 标记长期未尝试路线；
3. 将 information gain、boundary expansion、duplicate probability 纳入动作评分；
4. 增加 marginal gain per cost、unknown boundary mass 和 grammar frontier；
5. 扩展 `SwarmReport` 和 `SearchReport`。

**验收：** 高收益 Provider 不能永久饿死其他 active Provider 或未连接 Region；报告区分当前语法平台期和全局任务停止。

### WP-4：统一恢复

**前置：** WP-1、WP-2。

**范围：** `bootstrap.py`、`swarm.py`、Provider 状态和测试。

**步骤：**

1. 增加 `SearchSession.resume()`；
2. 重新绑定稳定 Provider/Capability ID；
3. 校验 plan、goal、domain、grammar 和 adapter state 版本；
4. 恢复游标、查询队列、随机数、三账本和事件历史；
5. 对缺失 Provider/Capability 给出明确错误；旧检查点缺少新增字段时填充兼容默认值。

**验收：** 中断恢复后的路径和游标与连续运行等价；未重新注册能力时不会静默从头开始。

### WP-5：多 Provider、链接图和 WENO 适配（按当前范围延期）

**前置：** WP-1 至 WP-4 通过验收；本阶段是否启用需另行确认。

**范围：** 适配器层，不修改通用协议。

**步骤：** 后续若启用，再按 Crossref、OpenAlex、Semantic Scholar、页面链接/引用图、数据集/代码仓库的顺序增加 Provider；纯 AI 自动生成 Provider 配置不在本阶段默认范围内。WENO 继续作为兼容领域适配器接入。

**验收：** 多来源公平调度、独立来源分组和 WENO 数值验证均能复用通用账本与停止语义。

## 6. 接口和持久化契约

### 6.1 兼容策略

- `SearchEngine` 保持旧接口和旧 `SearchReport` 字段。
- `SwarmSearchEngine` 新增字段使用默认值，旧 Provider 返回的 `ExpansionBatch` 仍可运行。
- 新检查点保留 `schema_version`；加载旧检查点时通过兼容转换填充默认 grammar、预算计数器和空证据账本。
- Provider 函数本身不序列化，只保存稳定 ID 和适配器状态。

### 6.2 数据一致性

- Source ledger 是 canonical source 的唯一所有者。
- Hit ledger 只引用已存在或可延迟解析的 `source_id`。
- Observation ledger 只引用 source、option、agent 和 executor ID，不修改 source 身份。
- 证据状态更新使用幂等 `observation_id`。
- 版本更新采用追加历史，不覆盖旧版本。

### 6.3 错误与重试

- Provider 传输错误保留原游标，不增加零收益计数。
- 达到错误重试上限后路线暂停，并保留 `last_error`。
- 截断、暂停和耗尽必须分别记录。
- 恢复时任何 schema/version 不一致都应显式失败。

## 7. 验证计划

### 快速检查

```powershell
python -m compileall search_domain
pytest -q test_grammar.py test_bootstrap.py test_swarm_search.py
```

### 交付检查

```powershell
pytest -q
git diff --check
```

### 关键行为测试

- grammar proposal → capability registry → provider attach → novel option；
- source/hit/observation 去重和独立性；
- fairness deficit 和未连接 Region 的最低配额；
- checkpoint/resume 等价性；
- provider error、empty page、truncated page 和 stale proposal；
- 旧 WENO provider、旧 CLI 和旧 `SearchEngine` 回归。

## 8. 风险、回滚和审计

### 风险

- 三账本会增加持久化数据量和迁移复杂度；
- 动态能力注册扩大了信任边界；
- 公平调度可能降低单一路线的短期收益；
- 多 Provider 的数据独立性需要适配器提供来源关系。

### 回滚

- 每个工作包保持旧字段和兼容门面；
- 新 grammar/provider 激活采用原子提交，失败时不改变当前 registry；
- 新账本写入失败时保留原始候选事件，不伪造 verified 状态；
- 检查点保留旧 schema，必要时可用兼容读取回退。

### 审计范围

本次源码审计覆盖：`search_domain/bootstrap.py`、`swarm.py`、`grammar.py`、`ledger.py`、`models.py`、`web_provider.py`、公开导出和相关测试。审计重点是版本一致性、幂等、错误恢复、去重语义、Provider 信任边界和停止报告。

## 9. 交付记录

### WP-7：真实搜索测试、可回放展示与报告（2026-11-01 扩展）

用户本轮明确授权使用新策略续做检索、完整测试、固化测试和展示流程，并同步现有前端与文字报告。沿用 REQ-001；不宣称本轮覆盖开放 Web 全集，不把演示数据作为真实运行。

- 基线与已有工作区文件指纹：`artifacts/campaign_development_2026-11-01/baseline.json`。
- 工程范围：标准 campaign 入口（配置/启动/宿主请求/回填/恢复/内容复核/导出/检查）、持久事件及快照、真实运行目录索引和回放、来源/查询/证据级别/预算/停止原因面板、可重跑测试入口及审计报告。
- 展示设计：沿用深蓝、青色、紫色的现有观察台；左侧配置与真实运行入口，中间搜索图及时间轴，右侧当前事件/路线/证据详情，下方可筛选结果与报告。坐标明确为布局位置，不冒充语义 embedding。演示和真实运行明确区分。
- 验收：真实宿主多轮调用留存原始返回，至少完成一条结果精读与核验链；同一证据驱动 JSON/文字/前端展示；播放、逐步、过滤、详情、导入导出、空状态及错误状态可检查；宿主等待/恢复不伪造请求和证据。结果不足或未出现桥接等行为如实展示。
- 验证：完整 Python 回归、标准流程一致性检查、真实查询/网页阅读证据、浏览器桌面与窄屏检查、控制台错误及可回放截图。模型与工具 token 未暴露时写 unknown，不写零成本。
- 当前状态：实现、工程自测与本轮差异审计完成；用户产品验收仍待实际使用反馈。完整套件 125 项通过（583.59 秒），全量数值测试运行期间完成的事件桥兼容修复由最终 69 项受影响回归覆盖；新增无账本快照测试包含在后者，不把两者描述成最终 126 项再次全量执行。浏览器 10 个流程检查通过，含关键帧、逐步、过滤、报告、导入导出、实时桥、真实/合成隔离及 390px 窄屏；语法、编译、一致性及 whitespace 检查通过。
- 实际研究：8 次宿主查询、64 条标准化回填、61 条入账召回、58 URL、54 候选签名；12 个来源判定中 10 相关、1 排除、1 读取受阻，相关研究/资源实体 9 个，另有 46 URL 待复核。桥接及新领域提案均为 0。5 个配置方向都有主题证据不等于文献穷尽；未与旧策略做等预算质量对照。
- 产物与命令：[标准操作流程](../../../../search-quality/TESTING-AND-DEMONSTRATION.md)、[本轮汇报](../../../../search-quality/ROUND-REPORT-2026-11-01.md)。真实数据 `artifacts/md_fracture_host_campaign_2026-11-01/`；统一验证、最终受影响回归、差异快照与审计在 `artifacts/campaign_development_2026-11-01/`。
- 审计说明：真实运行按保存事件回放，不倒填新增仪表事件；主题复核采用固定分值而非正确概率。已移除一个读取受阻项的未确认 DOI，保留 metadata_corrections.json 与显式修正事件，未改内容判定。来源判定输入保持可回查，最终导出只接受已应用摘要。
- 交接状态：本地服务已启动在 127.0.0.1:8765；所有文件保存在当前工作区，未提交或推送。artifacts 被既有 .gitignore 排除；可复用代码/配置/流程文件保留在源码目录。无额外付费 API 采购或远程部署。

### WP-6：宿主内置搜索优先（2026-11-01 扩展）

确认来源：本聊天用户明确要求“宿主 AI 的内置搜索权重提高，尽可能走这里，避免 Bing，调整 Provider”。本扩展不代表已启用付费搜索服务或实现任意 AI 生成代码。

- 基线 HEAD：`fcde5468a91240cf5b21b0f239ff810faea719ae`；已有修改及本任务文件快照见 `artifacts/host_search_priority_2026-11-01/baseline.json`，保留原工作区。
- 设计：提供宿主搜索回调和可恢复的文件交接入口；宿主默认权重 8，其他来源 1；同权重维持原轮内公平策略，不同权重执行加权调度并保留防饥饿；Bing 网页适配器需显式 opt-in，禁止自动回退。
- 接口：HostSearchProvider 只返回候选及召回路径，不宣称内容已核验。宿主不可从独立 Python 进程直接访问时，输出待执行请求、保存检查点、以 `host_search_pending` 停止；回填真实结果后恢复。等待不消耗外部请求预算或错误重试。
- 范围：`host_provider.py`、Provider 注册/调度/检查点、公开导出、MD 运行入口、接口与运行说明、专项回归。
- 验证：权重分配、低收益/异常后补充来源、Bing 默认禁用和显式启用、旧 checkpoint 兼容、宿主请求等待/回填/恢复、真实宿主工具到候选账本的 smoke。
- 当前状态：实现及最终相关回归完成，78 项通过；代码编译、文档链接及 diff whitespace 检查通过。初版实现启动的全量回归 109 项通过（549.80 秒），之后受影响的改动由最终 78 项覆盖；不将分阶段结果描述成最终文件的再次全量运行。文件留在工作区，未提交或推送。
- 实现证据：`artifacts/host_search_priority_2026-11-01/verification.json` 保存最终相关命令、退出码和源码 SHA-256；`priority_distribution.json` 保存七补充路线的合成调度分配，仅用于验证权重，不代表真实检索质量。
- 真实工具 smoke：`live_smoke/host_tool_raw.json` → `host_tool_response.json` → mailbox → checkpoint resume；10 个真实 URL 候选、1 次逻辑请求、0 条已核验 Observation。等待阶段 0 次请求。候选不等同于独立合格文献。
- 附带恢复修复：正文 executor 从已有执行记录恢复累计 fetch 数，避免每次宿主交接后重置正文抓取额度；三个运行器支持原目录 resume 并统计宿主批次，新运行不删除历史输出。
- 审计：对比本任务基线，未覆盖此前 Web Provider/测试的已有改动。新等待状态不推进游标、不计错误和请求；Bing 即使高权重也被默认阻断，禁用路线不作为已耗尽报告。遗留边界：回调/文件协议需要宿主实际执行工具，独立进程不能自动调用桌面私有工具；网页内容的领域真实性仍由 verifier 负责。

当前实现状态：

- WP-0：已完成。开发文档、接口契约和验收范围已固定。
- WP-1：已完成。Bootstrap 默认创建 grammar/capability；动态 Provider 提案可经独立复核激活；严格 Provider Registry 要求 descriptor，激活时校验 witness 和工厂输入。
- WP-2：已完成。`search_domain/evidence.py` 提供 source/hit/observation 三层账本、canonical URL 去重、命中路径保留和派生来源独立性归并。
- WP-3：已完成。报告提供 fairness、relative completeness、unknown boundary、evidence stats、review/request budget 和 starvation rounds。
- WP-4：已完成。`SearchSession.resume()` 恢复 plan、ledger、coordinator、Provider 游标、动态能力、预算计数器和随机状态，并兼容旧字段缺失。
- WP-5：按当前确认范围延期。通用内核保持 Provider 中立；跨数据库 Provider 暂不实现，纯 AI 自动生成 Provider 配置也暂不实现。已有 WENO 适配器继续通过兼容接口运行。

已执行验证：

```text
pytest -q test_open_world_development.py test_bootstrap.py test_grammar.py test_swarm_search.py
43 passed

pytest -q
89 passed in 225.94s

python -m compileall -q search_domain
git diff --check
```

本次代码审计仍需注意：能力 descriptor 当前是输入/资源契约和 witness 校验，不是 OS 级沙箱；多 Provider 硬配额和跨数据库 Provider 属于后续范围。工作区在开发开始前已经包含大量未提交文件和修改，不能将整个工作区状态归因于 REQ-001；交付时应按本工程包列出的目标文件审查实际差异。

