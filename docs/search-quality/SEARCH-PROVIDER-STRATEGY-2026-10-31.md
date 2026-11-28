# 检索服务商、搜索质量与总成本约束

日期：2026-10-31（Asia/Shanghai）。状态：外部调查与设计建议，未确认开发，未调用付费服务做同题测试。

## 1. 修正研究范围

上一轮主要比较 Agent 编排框架，不能回答“应该购买哪些检索能力、在什么时机调用，才有更高性价比”。本次同时比较检索服务、提取服务、学术源、计费单位、结果长度和路由策略。

建议的研究目标是：在总费用与时延上限内，提高独立有效证据和任务方向覆盖。总费用包括搜索、提取、排序、模型阅读/生成、失败与重试、套餐未用额度，而不是只比较 token 或每千次请求价格。

## 2. 已核实的服务与价格

以下为本日直接读取的官方网页。美元价格未计税、免费额度、协议折扣和模型费用；“每千次”是不同服务各自的计费操作，不能当成质量或工作量等价。

| 服务 | 官方计费信息 | 能力与拟议用途 | 必须区分的成本 |
|---|---|---|---|
| Brave Search / LLM Context | Search 计划 $5 / 1,000 请求 | 普通检索、额外片段、面向模型的相关内容块；通用主源候选 | Answers 是另一个生成式端点；结果进入自有模型仍产生 token 成本 |
| Tavily Search | PAYGO $0.008 / credit；basic 1 credit，advanced 2 credits，即 $8 / $16 每千次 | 带相关片段，可选原始内容；兼顾发现与证据上下文 | 套餐价格可到 $0.005/credit，但有月费与用量条件；auto_parameters 可能升级 advanced |
| Exa | Lite / Auto / Deep 分别 $4 / $7 / $12 每千次，基价最多 10 结果 | 查询与 broader objective 分开，支持内容/高亮与 publication 等类别；长尾材料和专业语义路线候选 | 超过 10 结果及 AI summary 有额外价格；Lite 使用索引内容，不在查询时实时抓取 |
| Perplexity Search API | standard $5 / 1,000；fast $1 / 1,000 | 返回排名、URL、提取片段，无生成式答案；低价批量发现候选 | 最多 5 个查询可放在一个计费请求中，但占用按查询计算的限流单位；合并结果与单查不应假定等覆盖 |
| Serper | 入门预付 $50 / 50,000 credits，折算 $1 / 1,000；大包最低 $0.30 / 1,000 | Google 结果的结构化交付，地域/语言可配；大批通用发现候选 | 额度有效期 6 个月。小项目实际现金投入与消耗折算单价不同；正文与核验另计 |
| Linkup | 官方默认 Search 区域显示 $0.005–0.006 / 请求；Fetch $0.001–0.006 | 搜索、内容获取、带来源输出；其他补充源候选 | 深度档是交互控件，本次未完整核实其精确价格，不能把默认范围套用到 Deep；Research 单独报价 |
| Firecrawl | 搜索每 10 个结果 2 credits，向上取整；抓取每页另加 1 credit | 搜索后清洗正文、需要浏览器渲染的页面 | 例如最多 10 结果并全部抓取，可达 2+10=12 credits；highlights、LLM JSON 等选项另收费 |
| Jina Reader / Search | Reader 按响应 token，Search 从每请求 10,000 服务 token 起计；美元包价本次未完整核实 | 已知 URL 的清洗、CSS 选择与去噪、排序等组件 | 服务 token 不是调用方模型 token；Reader 输出进入模型后还要计模型成本；OCR 倍率另计 |
| OpenAlex | 普通全文关键词搜索 $1 / 1,000 调用；账户每天有 $1 API 免费用量 | DOI/作品实体、文献元数据与关系拓展；学术任务的专用主源候选 | list/filter、重排、语义操作与内容下载的费率不同；不是所有 API 永久无限免费 |
| Semantic Scholar | 已核实论文搜索、推荐与 batch/bulk 能力；个人 API key 初始 1 请求/秒 | 论文及其引用、相关推荐；学术补充候选 | 未登录及已登录限流不同；当前美元计费承诺未在本次可读页面完整核实，不编造统一单价 |
| 博查、秘塔 | 已核实有公开搜索 API；精确现价本次未取得可读一手定价 | 中文网页、国内内容与本地化检索的对照候选 | 博查官网价格链接跳转不可读，秘塔界面没有显示明确单价；不采用第三方转载价格填表 |

### 一手来源

- Brave：[计划与价格](https://brave.com/search/api/)、[LLM Context 参数](https://api-dashboard.search.brave.com/documentation/services/llm-context)。Search 区域写每月 $5 免费额度，页面顶部还有其他赠送额度宣传；不将赠额作为长期单价基线。
- Tavily：[信用点与价格](https://docs.tavily.com/documentation/api-credits)、[Search 参数](https://docs.tavily.com/documentation/api-reference/endpoint/search)、[限流](https://docs.tavily.com/documentation/rate-limits)。
- Exa：[价格](https://exa.ai/pricing)、[Search 模式与参数](https://exa.ai/docs/reference/search)。本次当前页为 Lite/Auto/Deep；不采用搜索引擎缓存里的旧模式报价。
- Perplexity：[价格与批量计费](https://docs.perplexity.ai/docs/getting-started/pricing)、[Search 返回及限制](https://docs.perplexity.ai/docs/search/overview)、[Fast 与标准适用范围](https://docs.perplexity.ai/docs/search/fast-search)。
- Serper：[官网价格和成功请求计费规则](https://serper.dev/)。此服务提供 Google 结果，不等于 Google 官方 API。
- Linkup：[官方价格](https://www.linkup.so/pricing)。默认页不能完整验证每个交互档位。
- Firecrawl：[计费规则](https://docs.firecrawl.dev/billing)、[套餐](https://www.firecrawl.dev/pricing)。套餐月费、年付和超额 credit 的单价不同。
- Jina：[Reader 参数及计费单位](https://jina.ai/reader/)。
- OpenAlex：[免费日预算及付费](https://help.openalex.org/access/pricing/)、[按操作价格](https://help.openalex.org/access/example-costs/)。
- Semantic Scholar：[官方教程及 batch、限流](https://webflow.semanticscholar.org/product/api/tutorial)。主产品页本次返回 403。
- 中文源：[博查官方能力页](https://open.bochaai.com/)、[秘塔官方 API 界面](https://metaso.cn/search-api/playground)。

## 3. 哪些能力可以直接减少 token

1. **Brave LLM Context** 可直接指定整体上下文近似 token 上限、单 URL 上限及相关性阈值。默认整体 8,192，不应在循环里无意识地每次全部传入模型。少量上下文可能漏掉证据，阈值需实测。
2. **Tavily** 可以控制 max_results、chunks_per_source、原始内容与答案。自有模型负责综合时，通常不需要为每个分支先生成一个服务商答案。若 Search 已返回足够正文，不应再自动 Extract 同一 URL；额外字段的费用以 usage 为准，不能自称全部免费。
3. **Exa** 可直接取 highlights 或 text，查询之外的 objective 用来表达总任务、排除项和所需事实。Lite 没有实时抓取，新闻或价格任务不能只按低价选它。
4. **Perplexity Search** 的返回内容量可用 max_tokens 与 max_tokens_per_page 控制，文档明确不因此改变 Search 请求价格。官方示例的 50,000 是示例参数，不是应照抄的成本默认值。

结论：优先利用供应商已有的检索、提取和排序结果，再决定是否自己调用模型压缩。供应商返回的片段、摘要或答案仍不是经过本项目独立核验的事实；需要保留来源及信息不足状态。

## 4. 推荐的组合：按缺口路由，不全面广播

### 4.1 初始化不要锁死单一品牌

两条主源实验候选：

- **上下文直接可用路线：Brave LLM Context。** 观察有效片段、权威出处及所需二次抓取量。
- **低价批量路线：Perplexity Fast Search。** 将相关但不同侧面的查询按 API 限制批量提交，限制返回 token；困难查询比较标准档。

Serper 在批量使用 Google 结果有明显价值，但入门预付与有效期使它不必然是小用量任务的最低实际成本。它应作为 Google 覆盖的对照，不因消耗单价低就默认胜出。

Tavily 不只属于昂贵补救：它的片段/正文若明显减少二次抓取和模型阅读，总成本可能比廉价 SERP 更低。因此还要设置 **Tavily basic 或 advanced 单源** 对照，避免先验认定“廉价主源 + Tavily 后备”一定最优。

### 4.2 什么时候调用第二个服务

| 当前缺口 | 下一动作候选 | 不应做的动作 |
|---|---|---|
| 命中相关，关键证据段落不足 | 读取已有 URL；选 Tavily Extract、Exa Contents、Jina Reader，复杂页面选 Firecrawl | 对同一个查询再买一堆标题 |
| 多轮重复、某方向无人覆盖 | 换索引/检索机制，或换查询表达；比较 Brave、Serper、Exa、Tavily 的条件增益 | 将全部查询始终发往所有服务 |
| 长尾技术表述、概念关系不易命中 | Exa 带 objective、Tavily advanced、Perplexity 标准档等对照 | 只在旧长串后继续追加词 |
| 学术文献脉络缺失 | OpenAlex / Semantic Scholar 按已知作品扩展引用与推荐，再用 Web 找综述、报告和原文 | 仅依赖通用 Web 的前十条 |
| 中文本地内容不足 | 博查、秘塔与通用源做中英文任务对照 | 假定英文供应商的中文质量等价 |
| 频率限制或通道异常 | 依 Retry-After 冷却、保留任务，必要时健康源接替 | 把故障当成领域耗尽，或无上限重试 |

第二个服务的价值是条件增益：在前面已发现的材料之外，补了多少新的独立材料与任务缺口。多服务商不等于多独立证据；它们可以命中同一研究、转载同一内容，底层数据来源也可能相关。

### 4.3 三种任务使用不同入口

- 学术：作品实体、关键词和引用图 → 网页补综述/灰色文献 → 重点原文阅读。
- 商业/技术调查：一般 Web 与专业语义检索 → 官网/产品文档/定价原页核对。
- 日常/中文本地：地域、语言、时间约束明确的检索 → 对关键事实取得原出处。

这是通用路由规则，不把 MD、WENO 或某家服务写成内核固定领域。

## 5. 成本算术与真实支出

下表仅核算搜索操作的消费成本，不包含模型、提取、税、最低充值、套餐闲置和免费赠额；各行质量与召回不等价。Perplexity 的两次批量请求最多包含 10 个相关查询，但合并结果列表的表现必须单独测。

| 场景 | 算术 | 搜索消费费用 |
|---|---|---:|
| Brave 10 请求 | 10 × $0.005 | $0.050 |
| Tavily advanced 10 请求 | 10 × $0.016 | $0.160 |
| Serper 入门包内消耗 10 查询 | 10 × $0.001 | $0.010；另有 $50 预付门槛 |
| Perplexity fast 2 批 + Tavily advanced 2 请求 | 2 × $0.001 + 2 × $0.016 | $0.034 |
| Brave 10 请求 + Tavily advanced 2 请求 | $0.050 + $0.032 | $0.082 |
| Brave 10 请求 + Exa auto 2 请求 | $0.050 + $0.014 | $0.064 |

价格高的接口也可能降低总成本。纯算术示例：Tavily advanced 与 Brave 一次请求差 $0.011；假设读模型输入单价为 $2/百万 token，少输入 5,500 token 就抵消这个差额。不涉及具体模型报价，也不证明哪家实际上节省这么多。减少二次搜索、失败抓取和输出重试同样有价值。

正式选择应比较两条曲线：达到同等质量门槛需要多少钱；同样预算内能达到多少质量。单纯最低搜索价或最大候选量均不足以选型。

## 6. 对虫群的实质调整：选择带成本的检索动作

每个动作标记：服务/端点、研究方向、查询、深度、返回内容上限、费用预估、最大重试、时延预算和需弥补的缺口。例如“继续主源查询”“换索引”“读取已有 URL”“扩展引文”“精读冲突片段”属于不同动作。

调度依据以**新增合格证据或覆盖增益 / 增量总费用**为主，保留探索份额与不确定性，避免只奖励已经容易成功的路线。不能直接用各服务不可比的 relevance score 当统一事实质量；排序融合可先使用排名，核验再给证据奖励。

初始没有收益数据时，使用少量均衡探针；积累后按任务类型估计服务的条件收益。交通故障不计为语义失败；重复命中不重复奖励；新增来源不必然新增独立事实。所谓公平是保留合理试探机会，不是给不同单价服务完全相同的调用次数。

### 当前预算模型的缺口

本项目 `BudgetMeter` 主要维护 request_budget / requests_used。Coordinator 按 Provider 扩张调用消耗请求次数。它不是完整的第三方费用账本：一次逻辑扩张可以包含多个查询或收费操作；候选执行器的正文读取、未来模型调用也有单独成本。

因此需补一个费用层，而不是只调小 max_expansions：

- 任务及全局货币上限，USD/CNY 分币种记录；换汇与税另明确，不能静默混加。
- 调用前预留端点费用、最大输出及允许重试成本；响应后按 usage/credits/costDollars 结算。
- 单独统计计费请求、查询数量、结果数、提取页数、模型 token；它们不是同一计费单位。
- 变价、未定价或动态 Research 动作不得在无可靠上界时自动进入严格预算模式。
- 限制每次进入模型的内容、总阅读量和重试次数，并为最终整理预留费用。

可以保证的是执行不突破已配置且正确计量的费用边界；预算内是否已达到质量门槛要独立报告。未达标时显示缺口，不通过降低标准假装完成。

## 7. 缓存、时效与运营因素

缓存键至少包括服务、查询、语言/地域、时间范围、深度、域名过滤与分页。论文历史与新闻价格使用不同有效期。全文可以外存但不全量回灌模型；更新版本或更正要使相关证据失效。

缓存权利也影响可用方案：Brave 官网明确要求包含 storage rights 的计划才可存结果，不能假定最便宜计划支持永久缓存。其他服务同样需按所选端点/条款配置；将自身请求账本和可保存的结果内容分开。

Serper 预付过期、套餐闲置、生产/开发限流、响应内容过长、提取附加选项、错误页仍被收费等，都会改变真实单位有效成本。Firecrawl 明确返回错误状态页面的文档也可能收费；不能按 HTTP 200 简单估算消费。

当前 Bing HTML / DuckDuckGo HTML 已出现偏题和挑战，不适合作为未经验证的稳定生产基线。官方结构化 API 可以减少页面解析和验证码相关失效，但实际地域可达性、覆盖与时延仍需测试。Microsoft 的传统 Bing Search API 已于 2025-08-11 退休，不能把旧 v7 API 当作现成接入选项：[官方公告](https://learn.microsoft.com/en-us/lifecycle/announcements/bing-search-api-retirement)。本项目抓 Bing HTML 是另一条通道，不能混为同一故障原因。

## 8. 最小可决策实验

阶段一不买所有套餐：利用符合条款的试用/已有额度，在相同任务上比较 Brave、Tavily basic/advanced、Perplexity fast/standard；Exa 补专业长尾；Serper 仅在可用试用或已有额度下进入首轮。中文和学术任务另加其专用源。

先做固定查询对照，隔离检索能力；再做允许服务专用 query/objective 和动态路由的端到端对照。两者不可混着报告，否则无法知道提升来自查询改写还是服务。原词重复、长短查询、中英同义词都覆盖。

阶段二比较单源与混合：在同样总费用上限下，测试第二来源的边际独立证据、方向覆盖与时延。质量核验标准固定；材料合并后盲评，按论文/原始报道/官方文档实体去重，避免给聚合型接口虚增分数。

结果记录：质量门槛达成率、任务覆盖、独立可追溯证据、误收/漏收、费用及 token、重试、空结果/无正文、p50/p95 时延、每个有效新证据成本。不声称知道开放 Web 的完整召回率；对于有参考集合的子任务单独报告参考集合召回。

目前已获得足够的一手价格与功能证据来设计实验，但没有得到跨服务的真实同题样本，因此不宣布任何单一供应商质量胜出，也不承诺某个混合比例已经最优。
