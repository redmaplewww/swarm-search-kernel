# Agent变现主要方式、渠道与行业现状（Codex原生检索对照组）

检索截止：2026-10-27（Asia/Shanghai）。本报告仅使用 Codex 原生联网搜索，未调用工作区虫群搜索算法。

## 核心结论
Agent商业化已形成“模型/工具按量计费 + 软件订阅/席位 + 企业项目交付 + 平台生态分成”的多层结构。模型厂商通过token、缓存、批处理和工具调用收费；SaaS厂商把Agent嵌入CRM、办公、客服，以席位、对话/动作或混合计费；云平台按模型推理、编排、存储、检索、身份与安全组件分别计费。企业采购仍以可审计ROI、数据隔离和集成能力为主，规模化部署少于试点。

## 变现模式与渠道
1. **API/按量**（事实）：OpenAI、Anthropic、Google、AWS Bedrock按输入/输出token、缓存命中、批处理或工具调用计费；Anthropic支持预付credits和月度发票，AWS批处理模型价格可比按需低50%。渠道是开发者控制台、云市场和OEM集成。来源见 [OpenAI API定价](https://developers.openai.com/api/docs/pricing?latest-pricing-expanded=true)、[Anthropic定价文档](https://platform.claude.com/docs/en/about-claude/pricing)、[AWS Bedrock定价](https://aws.amazon.com/bedrock/pricing/)。
2. **个人/团队订阅**（事实）：Claude等产品按月订阅，部分计划包含API credits；适合个人、专业团队和开发者。渠道为官网、自助注册、应用商店与企业销售。[Claude Plans](https://claude.com/pricing?stream=top)。
3. **SaaS席位/企业合同**（事实）：Microsoft 365 Copilot、CRM/客服等把Agent作为现有软件SKU或增值席位，按用户、合同年限和用量组合。Microsoft 2025年报将Copilot与Agents置于Microsoft 365 Commercial平台；其云成本因AI基础设施投入上升。[Microsoft 2025年报](https://www.microsoft.com/investor/reports/ar25/)。
4. **平台代理与分成**（事实+推断）：AWS Bedrock、Google Vertex/Gemini Enterprise Agent Platform提供模型、Agent运行时、检索、身份和治理，按云资源与管理费收取；模型方借云渠道覆盖采购、合规和既有承诺。平台代理通常在模型费外叠加平台管理、存储和网络费用。[Vertex Agent Builder文档](https://docs.cloud.google.com/agent-builder)、[Google定价](https://cloud.google.com/products/gemini-enterprise-agent-platform/pricing?hl=en)。
5. **企业项目/集成与垂直服务**（事实+推断）：咨询商、系统集成商和软件厂商按实施里程碑、连接器、数据治理、运维SLA收费；价值来自流程改造而非单纯token差价。渠道为云厂商伙伴、SI、行业展会和直销。McKinsey指出组织正从试点转向规模化，但仍存在人才、数据、运营模式等瓶颈。[McKinsey State of AI 2025](https://www.mckinsey.com/capabilities/quantumblack/our-insights/the-state-of-ai-2025)。
6. **按结果/数字劳动力计费**（事实）：Salesforce Agentforce在2025年推出Flexible Pricing，围绕数字劳动力和灵活额度设计；其FY25披露Data Cloud & AI ARR为9亿美元、同比增长120%，Agentforce处理38万次对话、84%解决率。[Salesforce定价公告](https://www.salesforce.com/news/press-releases/2025/05/15/agentforce-flexible-pricing-news/)、[FY25业绩](https://investor.salesforce.com/news/news-details/2025/Salesforce-Announces-Fourth-Quarter-and-Full-Year-Fiscal-2025-Results/)。
7. **开发者生态、插件与模板**（推断）：Agent市场、连接器、技能/模板、评测和观测工具可采用抽佣、上架费、企业版授权；成功依赖生态网络效应与安全审核，公开可比收入数据有限。
8. **广告/导流与交易佣金**（预测）：面向消费者的Agent可能通过推荐、搜索导流、预订/购物佣金变现，但需披露排序与利益冲突，当前公开财务证据弱，仍属早期探索。

## 客户、渠道与成本结构
客户分为开发者/初创、SMB、企业和公共部门。开发者偏好自助API与云市场；企业偏好框架合同、私有网络、审计、SLA和SI交付。成本端包括GPU/推理、缓存与数据存储、检索与向量数据库、工具调用、人工审核、合规安全、客户成功和销售。AWS明确Agent工作流还会产生S3、Knowledge Bases等额外费用；因此毛利取决于模型效率、缓存命中、路由和任务成功率，而非单一token价格。[AWS定价](https://aws.amazon.com/bedrock/pricing/)。

## 竞争格局与可验证指标
基础模型层由OpenAI、Anthropic、Google、Meta及云自研模型竞争，云平台通过多模型和企业采购关系形成分发壁垒；应用层由Microsoft、Salesforce及垂直SaaS争夺工作流入口。Gartner预计2025年全球GenAI支出6440亿美元，同比增长76.4%；其中模型终端用户支出约142亿美元，预计2029年达到750亿美元。[Gartner支出预测](https://www.gartner.com/en/newsroom/press-releases/2025-03-31-gartner-forecasts-worldwide-genai-spending-to-reach-644-billion-in-2025)、[模型预测](https://www.gartner.com/en/newsroom/press-releases/2025-07-10-gartner-forecasts-worldwide-end-user-spending-on-generative-ai-models-to-total-us-dollars-14-billion-in-2025)。McKinsey 2025调查显示，23%受访者称组织已在至少一个环节扩展Agent，另有39%处于试验；IT与知识管理最常见，说明“使用广泛、规模化有限”。

## 风险与未来趋势
事实风险包括成本不可预测、幻觉与责任归属、数据泄露、供应商锁定、版权/隐私/行业监管及高并发SLA。推断趋势是混合计费（席位底费+动作/结果用量）、模型路由与缓存优化、云市场捆绑、可观测性和安全治理成为采购标准。预测是“结果计费”会在客服、软件维护、销售运营等可量化场景增长；广告和交易分成需等用户规模与监管明确后才可能扩大。

## 搜索配置与对照组路径
- 工具：Codex原生 `mcp__codex_apps__search_service_web_run`，`system2_search_query`。
- 查询覆盖：官方API/云定价、Microsoft/Salesforce年报和业绩、Gartner市场预测、McKinsey调查、AWS/Google/Anthropic文档。
- 对照组路径：未读取、未调用工作区任何虫群搜索算法或本地检索脚本；仅将联网结果人工整理为报告。
- 时间：2026-10-27；检索结果可能包含未来页面，正文优先采用截至该日期已发布且可核验材料。

## 证据强度与局限
强证据：官方定价、SEC/公司年报、公司业绩公告、Gartner/McKinsey原始页面。中证据：官方帮助中心和产品文档中关于计费组件的说明。弱证据：生态抽佣、广告/导流及结果计费的行业推断，因公司通常不单独披露Agent收入。市场规模口径差异大（AI总支出、GenAI支出、模型支出不可直接相加）；调查为受访者自报且不代表全部企业。价格、产品和预测会变动，使用前应复核链接。
