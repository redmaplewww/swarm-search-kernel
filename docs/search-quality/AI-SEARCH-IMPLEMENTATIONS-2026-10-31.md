# AI Search 公开实现调查与 token 成本判断

调查日期：2026-10-31（Asia/Shanghai）。范围：4 个开源实现的固定提交源码，以及 Anthropic、Tavily 一手技术文档。方法：联网发现、GitHub API 确定提交、下载并静态阅读关键实现。没有运行这些系统，没有进行同题质量或费用实测，也没有修改本项目搜索内核。

后续用户指出本调查偏重 Agent 框架，需要扩大到 Brave、Tavily 等检索服务商。当前综合选择与成本策略见 [服务商调查](SEARCH-PROVIDER-STRATEGY-2026-10-31.md)；本文件保留为编排实现的补充材料，不能单独作为服务选型依据。

## 1. 结论

保留方案若实现为“每页大模型全文阅读 + 每条结论重复复核 + 每步重新规划”，token 成本会高。但通道检查、游标、去重、缓存、预算、基础排序等可由程序完成，无需增加生成模型调用。语义核验可以只针对少量候选片段进行。

目前本项目的 AgentState 是程序状态，不等于一个独立 LLM 实例。检查 search_domain 下实现，未发现内核自动调用 LLM 的代码。这里的判断仅涉及内核自身，不包括驱动它的外部 AI 会话、用户接入的 Provider 或未来模型服务。

建议用“程序管理大量搜索路线，模型按批次处理需要语义判断的部分”作为成本基线。采用哪个模型、是否并行及每批多少资料，属于后续实验变量。

## 2. 公开实现比较

### 2.1 Vane（原 Perplexica）：按任务模式限制研究深度

固定提交：`348feca3e378fb4157b217724ed508dc707f853f`。原仓库地址现重定向到 ItzCrazyKns/Vane。

- 研究循环上限按 speed / balanced / quality 分别设置为 2 / 6 / 25。
- speed、balanced 的网页搜索使用 SearxNG，按查询与结果摘要的 embedding 相似度筛选，结果间再做相似度去重，最多返回 20 项。
- quality 每次搜索行动先让模型从标题、摘要、URL 中选取最多 3 项，再抓取正文；检查已提取 URL，避免重复精读。
- 但正文会分块，并对各块调用模型提取事实。因此“最多 3 页”不等于“最多 3 次模型调用”，也没有证明总成本低。

借鉴：默认轻量模式，遇到明确缺口再深入。不要把所有查询都放到深度研究模式。摘要相似不能作为论文实体去重的最终依据。

源码：[循环上限](https://github.com/ItzCrazyKns/Vane/blob/348feca3e378fb4157b217724ed508dc707f853f/src/lib/agents/search/researcher/index.ts#L15)、[检索与精读](https://github.com/ItzCrazyKns/Vane/blob/348feca3e378fb4157b217724ed508dc707f853f/src/lib/agents/search/researcher/actions/search/baseSearch.ts#L37)。

### 2.2 GPT Researcher：先选择原文片段，支持无模型筛选

固定提交：`3582a6841fe7dc801e2a34e34ee408641aea9bce`。

- 当前 select_context 统一管理上下文选择；auto 在配置 TypeSafe 密钥时用 Jev，否则使用 keyword。
- keyword 使用本地 BM25 对正文分块排序，无需生成模型、embedding API 或外部排序服务。默认还使用相对最佳分数阈值，避免机械补满低价值片段。
- 可选 embeddings，或用 Jev 按“无关、同主题但无帮助、部分回答、直接回答”评分。
- 少量短内容绕过压缩流程；研究器保留 visited_urls，减少重复抓取。

借鉴：将“压缩”优先实现为选择原文片段，不必每页生成摘要。BM25 仍有同义词、多语言和术语变体漏召回问题；可作为廉价粗排，与少量语义排序及探索样本结合。Jev 的存在证明可插拔用途评分的实现方式，不证明它适合本项目或优于其他排序器。

源码：[统一选择入口](https://github.com/assafelovic/gpt-researcher/blob/3582a6841fe7dc801e2a34e34ee408641aea9bce/gpt_researcher/context/select.py#L53)、[本地 BM25](https://github.com/assafelovic/gpt-researcher/blob/3582a6841fe7dc801e2a34e34ee408641aea9bce/gpt_researcher/context/lexical.py#L48)、[用途评分](https://github.com/assafelovic/gpt-researcher/blob/3582a6841fe7dc801e2a34e34ee408641aea9bce/gpt_researcher/context/jev_filter.py#L36)。

### 2.3 Jina node-DeepResearch：缺口队列与显式预算循环

固定提交：`fd323b521a51264d497bec333bfb997da1bf3210`。

- 使用 search / read / reflect / answer 等行动循环，维护 gaps、allKnowledge、visitedURLs 等状态。
- TokenTracker 汇总各工具上报的输入、输出和总 token；主循环检查累计量。
- 代码以 tokenBudget 的 85% 作为常规循环阈值，为最终回答留余量。附近注释写 10%，与乘数不一致；这里按实际代码描述。
- 未访问 URL 经过排序，每个域名保留最多 2 个用于该阶段的 URL 多样性控制；已有待读 URL 很多时限制继续搜索。

借鉴：缺口驱动续搜、全局计量、预留汇总预算。循环入口检查属于软约束，单步多调用、重试与最终生成仍可能越界；本项目若需要硬上限，应在每次模型调用前预留输入及最大输出预算。其强制最终作答策略不适合直接充当科学证据完整性标准。

源码：[循环、队列与预算](https://github.com/jina-ai/node-DeepResearch/blob/fd323b521a51264d497bec333bfb997da1bf3210/src/agent.ts#L475)、[TokenTracker](https://github.com/jina-ai/node-DeepResearch/blob/fd323b521a51264d497bec333bfb997da1bf3210/src/utils/token-tracker.ts#L26)。作者的[实现说明](https://jina.ai/news/a-practical-guide-to-implementing-deepsearch-deepresearch/)也讨论了递归子问题分配预算的困难。

### 2.4 LangChain Open Deep Research：监督者、研究单元与分层压缩

固定提交：`1b7d2e80db9faa586165c60e09096dbbfd483a64`。

- 监督者分配研究任务，研究单元调用搜索工具，再将结果压缩返回。
- 摘要、研究、压缩、最终写作使用可分别配置的模型。
- Tavily 适配器在一次调用内按 URL 去重，对有正文的结果截取配置长度后生成摘要；研究结束还会再执行压缩。
- 配置限制监督者轮次、研究单元工具轮次、并发数与输出长度；这些限制不能直接当作全任务 token 硬上限。

借鉴：分工、局部上下文、输出限制和阶段性压缩。若直接照搬，逐页摘要与二次压缩会增加模型调用；不适合作为本项目未经计量的低成本默认方案。README 的费用和 token 表是其具体历史实验的总量，不能当成单次任务成本或跨系统公平比较。

源码：[配置](https://github.com/langchain-ai/open_deep_research/blob/1b7d2e80db9faa586165c60e09096dbbfd483a64/src/open_deep_research/configuration.py#L64)、[搜索去重与逐页摘要](https://github.com/langchain-ai/open_deep_research/blob/1b7d2e80db9faa586165c60e09096dbbfd483a64/src/open_deep_research/utils.py#L44)、[研究后压缩](https://github.com/langchain-ai/open_deep_research/blob/1b7d2e80db9faa586165c60e09096dbbfd483a64/src/open_deep_research/deep_researcher.py#L511)。

### 2.5 Anthropic Research：多上下文增加容量，也增加成本

官方工程说明描述了主研究者与并行子研究者、阶段总结、外部记忆及传递成果引用。其历史内部数据中，Agent 约为聊天的 4 倍 token，多 Agent 系统约为聊天的 15 倍。比较基准是聊天，不是“多 Agent 必然是单 Agent 的 15 倍”；这些倍率也不能直接套用到当前虫群程序。

借鉴：按任务复杂度分配工作，长期结果外存，协调器只接收必要信息与引用。多模型实例适合高价值、可独立拆分的任务，不能只因为程序里有多个 Agent 就逐一绑定模型。

来源：[Anthropic 官方工程说明](https://www.anthropic.com/research/multi-agent-research-system)。闭源产品的未公开内部实现无法由这篇文章完整核实。

### 2.6 Tavily：在检索接口处控制返回内容

官方 API 可用 max_results、chunks_per_source、include_raw_content 控制材料量；返回相关原文片段后，调用方可以按需提取全文。此次读取的文档中，片段长度是目标范围而非严格上限，字符数也不等于 token 数。

借鉴：Provider 返回有限候选与带来源的相关片段，而非默认把全部原始网页塞给模型。搜索服务的 API 费用和调用方 LLM token 费用需分别计量；节省后者不代表总费用必然降低。

来源：[Tavily Search 官方参数](https://docs.tavily.com/documentation/api-reference/endpoint/search)。

## 3. 对本项目的调整建议（未实施）

推荐数据流：

```text
模型按批次规划少量查询
→ 程序执行搜索、通道检查、规范化与缓存
→ 原文分块及廉价粗排
→ 批次语义筛选，保留探索样本
→ 少量关键材料按需精读
→ 保存原文位置、事实和不确定性的证据卡
→ 程序更新路线状态与调度
→ 出现缺口、冲突、收益下降或到达决策批次时，再调用模型
```

| 工作 | 建议默认方式 | 成本边界 |
|---|---|---|
| 请求、游标、通道健康、预算 | 程序 | 无新增生成模型调用 |
| URL/文献 ID/内容哈希去重、缓存 | 程序 | 实体匹配有歧义时才升级判断 |
| 大量内容筛选 | 本地词法排序为基线，可选语义排序 | embedding / reranker 也需单独计费或计本地算力 |
| 查询规划 | 批次调用模型 | 不逐页、逐 Agent 重复调用 |
| 内容核验 | 少量候选片段，信息不足再扩大阅读 | 保留待核验与冲突状态，不把可访问性当证据质量 |
| 信息素及路线轮转 | 程序消费核验结果 | 可记录低强度探索价值，但不能虚增证据 |
| 长期记忆 | 原始材料外存，按需检索证据卡 | 卡片包含来源、位置、版本；更正和新版本可使缓存失效 |

“证据卡”不应只是自由摘要：至少关联 source/work ID、原文片段或偏移、结论、适用范围、核验状态和来源版本。这样可以减少反复输入全文，也能回查摘要是否遗漏限定条件。

## 4. token 消耗如何估算

总成本应按所有模型调用累计：输入 token（含重复传入的历史）、输出/推理 token、缓存输入计费、embedding/reranker 成本、搜索/抓取服务费用。分模型记录单价，不能用一个总 token 数准确换算混合模型费用。

一个纯算术示例，不是实测：200 页，每页 4,000 token，全部精读一次需要 800,000 输入 token；若先读取每页 200 token 的摘要/片段，再精读 20 页、每页 1,500 token 的相关段落，则这两阶段材料共 70,000 输入 token。后者尚未包含提示、输出、历史重传、核验和重试；前者也未包含这些成本。不能据此承诺实际节省比例或相同质量。

关键取舍：摘要生成本身要读取原文，因此“每页全文先由模型摘要”不等于省掉那次输入；优先选择现有检索片段、本地抽取与排序，再决定是否生成摘要。批处理减少重复提示，但单批过大同样会增加成本和漏判。

## 5. 后续对照应验证什么

在相同检索源与任务集上，比较直接搜索、现状虫群、轻量闭环，记录质量—token—总费用—时延曲线，而非只比候选数。任务覆盖学术、商业、日常信息及中英文表达。

- 质量：独立相关材料、关键方向覆盖、可追溯结论、误收、漏收、重复；不把未知全集上的召回率当成可测值。
- 成本：输入/输出/推理/缓存 token、模型与工具调用、搜索费、排序费、墙钟时间、每条合格独立证据成本。
- 机制：去掉逐页摘要、按需精读、批次规划、外部记忆分别带来什么变化。
- 开放性：保留低频路线和新概念探针；早停表示预算内收益不足，不能报告无限空间搜索完成。

这一调查支持先做按需语义判断与明确预算，尚不支持直接选择某个完整框架或声称虫群已经优于它们。

## 6. 可复查材料

本地材料目录：`artifacts/ai_search_implementation_review_2026-10-31/`。

- `source_manifest.json`：21 个下载文件的仓库、提交、路径、URL、字节数与 SHA-256。
- `*-tree.json`：本次选择文件时使用的仓库文件列表及提交。
- `sources/`：固定提交的公开源码快照，仅作为阅读材料，未执行。

源码与网页均按第三方数据阅读，不作为本地操作指令。
