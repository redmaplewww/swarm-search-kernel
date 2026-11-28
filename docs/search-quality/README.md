# 搜索质量研究

这些文件记录待比较的设计与外部实现调查，不代表已确认开发范围或已验证的性能提升。

| 文档 | 内容 | 何时阅读 |
|---|---|---|
| [原点外扩遍历](TRAVERSAL.md) | 金属微观范围约束、密度 6 的 97 来源数据、参数与真实回放 | 当前默认操作入口 |
| [搜索记忆数据库](SEARCH-MEMORY.md) | 搜索空间、执行历史、跨运行查重、经验比较和 UKB 接入 | 数据库使用与搜索经验复用 |
| [第二轮真实搜索测试](SEARCH-TEST-ROUND2-2026-11-09.md) | 实际新增来源、重复查询、无收益扩展、评估更正与自适应查询 | 当前搜索测试结果 |
| [主动工作流手册](ACTIVE-WORKFLOW.md) | 默认 active 流程、宿主动作协议、预算与暂停恢复、故障回执、迁移与验证 | 当前日常操作入口 |
| [链路补全报告](CHAIN-COMPLETION-REPORT-2026-11-09.md) | 已实现工作包、真实执行链路、验证与剩余限制 | 检查本轮开发结果 |
| [保留方案](PROPOSAL-2026-10-31.md) | 2026-10-31 讨论的搜索质量闭环及 token 成本待决问题 | 比较改造方案、恢复讨论上下文时 |
| [外部实现调查](AI-SEARCH-IMPLEMENTATIONS-2026-10-31.md) | 公开 AI Search 源码、成本机制与适配建议 | 选择搜索架构与成本控制方法时 |
| [服务商与成本约束策略](SEARCH-PROVIDER-STRATEGY-2026-10-31.md) | Brave、Tavily 等服务的能力、当前计费、分层路由与预算设计 | 当前优先阅读；综合选择检索服务与质量成本策略时 |
| [宿主搜索 Provider](HOST-SEARCH-PROVIDER.md) | 已实现的宿主优先权重、工具交接协议、Bing 阻断和恢复命令 | 运行搜索、接入宿主工具或调整 Provider 时优先阅读 |
| [测试与展示流程](TESTING-AND-DEMONSTRATION.md) | 标准 campaign、复核、回放、报告与一键验证 | 本轮使用和问题检查入口 |
| [本轮结果汇报](ROUND-REPORT-2026-11-01.md) | 真实检索结果、算法过程、质量和成本边界、验证证据 | 审查本轮改动与研究进度 |
| [无界搜索实现程度查验](UNBOUNDED-WORKFLOW-AUDIT-2026-11-08.md) | 原始目标与当前工作方式的差距、四个可复现诊断、后续验收 | 判断“无限空间遍历”实际实现程度时优先阅读 |

既有实测和改动记录见 [quality_improvement_followup.md](../../artifacts/md_fracture_review_2026-10-31_high_budget/quality_improvement_followup.md)。
