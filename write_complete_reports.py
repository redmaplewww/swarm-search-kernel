"""Rewrite the latest Provider run as three domain-appropriate reports.

This consumes the already completed generic-search artifacts.  It does not
run another network search; the audit block is read from summary.json and the
source table is read from each Provider/executor checkpoint.
"""

from __future__ import annotations

import json
from pathlib import Path

from run_three_generic_searches import TASKS


ROOT = Path("artifacts/generic_search_2026-10-28")

COMMON_METHOD = """## 检索设计与审计

本报告使用通用初始化层，不使用 WENO 专用入口，也不使用 deterministic demo。执行链为 `SearchRequest → ProviderRegistry → initialize_search → WebSearchProvider → SwarmSearchEngine → WebEvidenceExecutor`。Provider 通过 Bing HTML 执行开放网页发现，同时接收一组权威种子 URL；种子和网页结果都作为普通候选进入虫群调度，再由执行器抓取验证。

本轮配置为：4 个 Agent；外层 `max_steps=128`、`max_rounds=96`、`max_expansions=64`、零产出耐心值 32、错误重试上限 3。Provider 层 `max_pages_per_query=0`、`max_query_variants=0` 表示不在单查询或查询队列处设置硬上限；每个查询每轮最多服务 4 页后轮转，防止无限分页饿死新变体；每页最多 20 条，动态扩张每页最多 8 个词项。查询相关性至少命中 2 个词，但启用高召回模式保留低相关候选和 `site:` 跨站结果并标记 `site_mismatch`；执行器超时 8 秒、最多抓取 24 个候选。每个领域使用 8 个初始查询变体；种子 URL 数量分别为学术 12、商业 10、自学 12。

“候选来源”是 Provider 产生并通过账本去重后的来源数；“抓取验证”仅表示 URL 返回了足够长的 HTTP 内容，不等于对来源结论完成同行评审或事实独立复核。过滤数包含词项相关性过滤和 `site:` 域名约束过滤。"""


BODY = {
    "academic": """# 计算力学 + Agent：文献综述与发展现状

## 摘要

计算力学 Agent 研究正从领域语言模型和问答原型，转向能够调用有限元、CFD、多物理场和 CAE 工具的闭环系统。代表性工作形成了“自然语言规划—知识检索—代码/网格生成—求解器执行—错误诊断—结果解释”的共同架构。2023 年是力学语言模型和知识增强的起点；2024 年出现多 Agent FEM/CFD 原型；2025 年研究重点转为可执行性基准、RAG 和运行时反馈；2026 年出现数学推导、持久记忆和领域微调系统。总体上，论文数量和工程原型快速增加，但跨软件、跨物理场和物理保真度评测仍不成熟。

## 1. 文献范围与发表格局

本综述纳入计算力学、CAE、FEA、CFD、材料/仿真 Agent，以及对计算力学具有直接迁移价值的科学 Agent 工作。当前发表载体具有明显跨学科特征：Extreme Mechanics Letters、Computer Methods in Applied Mechanics and Engineering、Physics of Fluids、Theoretical & Applied Mechanics Letters、npj Artificial Intelligence 和 AAAI 已出现正式论文；arXiv 和机构预印本仍然占很大比例。发表状态说明该方向已经进入正式学术讨论，但尚未形成统一的“计算力学 Agent”期刊群或标准化计量口径。

## 2. 发展时间线

| 阶段 | 代表工作 | 主要贡献 |
|---|---|---|
| 2023 | MeLM、MechGPT、知识图谱/RAG 力学建模 | 将语言模型、力学知识、材料设计和代码执行连接起来 |
| 2024 | MechAgents、MetaOpenFOAM、Mechanical Designer | 多 Agent 分工、FEM/CFD 工具调用、设计反馈和自纠错原型 |
| 2025 | FEABench、AutoFEA、OpenFOAMGPT、LLM-CAE | 从案例演示转向可执行性评测、结构化检索和 CAE 闭环 |
| 2026 | MCP-SIM、ALL-FEM 等 | 持久记忆、输入澄清、运行时反馈、领域微调和多物理扩展 |

## 3. 主要研究路线

**领域知识增强。** MeLM/MechGPT 和 OpenFOAMGPT 代表通过领域微调、教程库、知识图谱和 RAG 降低通用模型幻觉。AutoFEA 进一步把项目结构和代码关系用于检索。ALL-FEM 则把大规模经验证 FEniCS 脚本作为领域训练和运行时反馈基础。

**多 Agent 协作。** 典型角色包括规划器、建模/编码器、求解器执行器、错误诊断器、后处理器和验证器。MechAgents、MetaOpenFOAM、MCP-SIM 等工作表明，角色分工和反馈闭环通常比简单增加 Agent 数量更重要。

**仿真闭环与物理约束。** FEABench 和 AutoFEA 把“能否生成并执行专业求解器输入”转成可量化问题；OpenFOAMGPT 将 RAG、执行反馈和错误修正结合。下一步验收信号应从代码可运行扩展到守恒、边界条件、单位、网格收敛、残差和高保真基准误差。

**CAE 数学推导与实验迁移。** LLM-CAE 关注数学推导、代码重构和验证；Coscientist、自驱实验室等相邻科学 Agent 说明“文献检索—实验设计—工具执行—结果解释”闭环可以迁移到实验力学和材料表征，但计算仿真与真实实验的联动仍较少。

## 4. 可靠性与研究空白

现有成功率大多来自作者自建的小规模案例集，不能直接等同于工业工程可靠性。复杂几何、接触/塑性/断裂、流固耦合、强非线性和跨求解器迁移仍缺少统一基准。未来需要报告物理保真度、数值误差、不确定度、版本稳定性、失败类型和人工干预成本，并建立可复现实验和来源独立复核协议。

## 5. 结论

当前最成熟的定位是“可审计的计算力学 Copilot 和仿真自动化组件”。短期突破点是标准化 benchmark、物理验证器、工具权限控制和跨软件适配；完全无人值守的工程签核仍不具备充分证据。""",
    "business": """# AI Agent 变现方式、渠道与行业发展报告

## 执行摘要

Agent 商业化已经形成“模型/API—云平台—企业软件—集成服务—结果计费”的多层结构。当前最稳定的收入来自 API 按量、SaaS 席位和云资源组合计费；企业集成、数据治理和运维服务承担较高客单价；按数字劳动力、动作或结果计费正在客服、销售和流程自动化中试验。行业投入快速增长，但企业从试点走向规模化仍受 ROI、数据质量、权限安全、推理成本和责任归属限制。

## 1. 主要变现模式

| 模式 | 计费单位 | 典型客户 | 主要渠道 | 关键约束 |
|---|---|---|---|---|
| API/模型按量 | 输入输出 token、缓存、批处理、工具调用 | 开发者、初创企业 | 开发者控制台、API、云市场 | 成本波动和价格竞争 |
| SaaS 席位/订阅 | 用户席位、功能等级、合同年限 | 团队和企业部门 | 办公、CRM、客服产品内置销售 | 使用率和续费证明 |
| 云 Agent 平台 | 推理、编排、检索、存储、身份、安全 | 中大型企业 | 云市场、既有采购合同 | 平台锁定和资源叠加收费 |
| 集成与治理服务 | 实施里程碑、连接器、数据治理、SLA | 受监管行业、复杂流程 | SI、咨询、直销 | 人力密集、交付周期长 |
| 数字劳动力/结果计费 | 对话、动作、任务完成、节省成本 | 客服、销售、运营 | 垂直 SaaS 和企业直销 | 结果归因和责任边界 |
| 生态分成 | 插件、模板、技能、连接器交易额 | 开发者和平台伙伴 | Agent 市场、应用商店 | 安全审核和网络效应 |

## 2. 渠道和竞争格局

基础模型厂商通过 API 和云伙伴获客；云平台把模型、Agent 运行时、知识库、身份和治理绑定到企业采购；Microsoft、Salesforce 等应用厂商凭借办公和 CRM 工作流入口销售 Agent；咨询商和系统集成商负责私有数据、流程改造和合规交付。竞争优势因此从单一模型能力扩展到工作流入口、企业数据、审计能力、生态和采购关系。

## 3. 成本与单位经济

收入之外，Agent 产品需要承担 GPU/推理、缓存、向量检索、工具调用、存储和网络、人工评测、客户成功、安全审计及销售成本。高频多轮任务会放大 token 和工具调用费用；低质量检索、重复调用和人工兜底会直接压缩毛利。更稳健的产品设计通常是“基础平台费 + 可控用量费 + 集成/治理服务”，再在结果可量化的流程逐步引入结果计费。

## 4. 行业阶段判断

市场投入和平台供给已经进入快速扩张阶段，但企业落地呈现“试验多、全面规模化少”。最容易先落地的场景是客服分流、知识问答、销售辅助、软件维护、文档处理和内部 IT；需要高责任、高准确率和复杂数据权限的场景通常仍采用人机协同。公开市场预测可以说明投入趋势，不能直接等同于 Agent 独立收入。

## 5. 风险与建议

核心风险包括幻觉和责任归属、数据泄露、版权/隐私、供应商锁定、成本不可预测和监管变化。商业评估应同时看任务完成率、人工接管率、单位任务成本、客户留存、毛利、数据隔离和审计时间，而不能只看调用量。""",
    "self_learning": """# 通用自学教材：从目标到迁移的证据化学习系统

## 使用说明

本教材适用于数学、编程、语言、工程、社会科学、职业技能和研究型学习。它不要求固定课程或单一学科，而是提供一个可以反复套用的学习系统。核心原则是：以能力表现定义目标，以主动提取产生记忆，以反馈驱动修正，以间隔和迁移检验长期掌握。

## 第一章 学习目标：把愿望变成可验收表现

把“学会机器学习”改写为“六周内能独立完成一个带数据清洗、基线模型、误差分析和复现实验的项目”。目标必须包含对象、动作、质量标准、期限和证据。最终证据可以是解题集、代码仓库、实验报告、演讲、作品或能够通过的综合测验。

## 第二章 诊断与资源栈

开始前用 10–20 分钟完成低风险测验、概念图或小作品，区分概念错误、程序错误、注意错误和表达错误。资源只保留四类：一份主教材或课程、一套可判分练习、一位反馈来源、一个真实输出场景。资源越多不等于学习越好，反馈和可验收输出必须提前安排。

## 第三章 每次学习的基本循环

1. 用 15–30 分钟输入一个小单元。
2. 合上材料，凭记忆写定义、推导、步骤或代码。
3. 对照答案或原始材料，记录错误原因。
4. 立即完成一道变式题或一个真实任务。
5. 把错题和下次复习日期写入日志。

只看视频、反复通读和高亮不能替代提取练习。练习测试、分散练习、主动学习和反馈是目前证据较稳定的通用机制；刻意练习应理解为“明确子技能、略高难度、及时反馈和重复修正”，不能简单等同于累计时长。

## 第四章 间隔、交错与迁移

可先采用 1、3、7、14、30 天的复习间隔，再按遗忘情况调整。同一主题的相近题型要交错安排，迫使学习者先识别策略而不是机械套模板。每周至少完成一次陌生情境任务、公开讲解或小项目，因为迁移不会自动发生，必须在不同情境中练习。

## 第五章 四周学习方案

| 周次 | 重点 | 交付物 |
|---|---|---|
| 第 1 周 | 目标、诊断、基础模型 | 基线测验、概念图、学习计划 |
| 第 2 周 | 减少提示、间隔和交错练习 | 错误分类表、变式练习集 |
| 第 3 周 | 跨情境项目和反馈 | 项目中间版本、反馈记录、修订版 |
| 第 4 周 | 综合测试、讲解和迁移 | 终测、公开讲解、迁移任务和复盘 |

每天可以使用“30 分钟输入 + 20 分钟闭卷提取 + 30–60 分钟应用”的结构。每周至少保留一次综合任务和一次复盘；如果时间不足，优先保留提取、反馈和真实输出，压缩被动阅读。

## 第六章 按学科调整

数学和编程采用“概念解释—无提示推导—单元测试—调试日志”；语言学习采用语境例句、提取和间隔复习；实验与艺术技能采用动作分解、慢练、录像或量规反馈；人文和社会科学采用“论点—证据—反例—引用”结构；研究型学习要加入文献批评、可复现实验和同行反馈。

## 第七章 AI 辅助与学习边界

AI 可以担任提问者、模拟考官、变式题生成器和反馈草稿器。正确顺序是先独立作答，再让 AI 指出漏洞，最后回到教材、论文或原始数据核验。不要让 AI 代写首次答案、代替来源判断或处理敏感个人资料；模型表达流畅不代表内容正确。

## 第八章 自我评估量规

每周回答五个问题：我能否不看材料完成任务？错误属于哪一类？反馈后是否真正修订？能否在陌生情境迁移？下周要改变哪一个策略？学习进度以可观察表现和错误减少衡量，而不是只记录学习时长。""",
}


def _status_map(executions: list[dict]) -> dict[str, str]:
    result = {}
    for item in executions:
        if item.get("success"):
            result[item.get("option_id", "")] = "抓取验证成功"
        elif item.get("error") == "fetch_budget_reached":
            result[item.get("option_id", "")] = "未执行：达到抓取预算"
        else:
            result[item.get("option_id", "")] = f"抓取失败：{item.get('error') or 'HTTP/内容不足'}"
    return result


def rewrite_one(name: str) -> None:
    directory = ROOT / name
    summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
    records = json.loads((directory / "provider_web_search" / "records.json").read_text(encoding="utf-8"))
    executions = json.loads((directory / "executor" / "executions.json").read_text(encoding="utf-8"))
    requests_path = directory / "provider_web_search" / "requests.json"
    expansions_path = directory / "provider_web_search" / "query_expansions.json"
    requests = json.loads(requests_path.read_text(encoding="utf-8")) if requests_path.exists() else []
    query_expansions = json.loads(expansions_path.read_text(encoding="utf-8")) if expansions_path.exists() else []
    report = summary["report"]
    stats = report["expansion_stats"]["root::web-search"]
    config = TASKS[name]
    status = _status_map(executions)
    title = {
        "academic": "计算力学 + Agent：文献综述与发展现状",
        "business": "AI Agent 变现方式、渠道与行业发展报告",
        "self_learning": "通用自学教材：从目标到迁移的证据化学习系统",
    }[name]
    lines = [BODY[name], "", COMMON_METHOD, "", "## 本次运行的实际统计", ""]
    lines.extend([
        "| 指标 | 配置/结果 |",
        "|---|---:|",
        f"| 查询变体 | {summary['query_variants']} |",
        f"| 权威种子 URL | {len(config.get('seed_urls', ())) } |",
        f"| Agent 数量 | 4 |",
        f"| 最大步数 / 实际步数 | 128 / {report['steps']} |",
        f"| 最大轮数 / 实际轮数 | 96 / {report['rounds']} |",
        f"| Provider 最大扩张 / 实际扩张 | 64 / {stats['attempts']} |",
        f"| 初始查询 / 动态查询扩张 / Provider HTTP 请求 | {summary['query_variants']} / {len(query_expansions)} / {len(requests)} |",
        f"| 已实际查询变体 / 当前查询队列总长度 / 待调度变体 | {summary.get('queried_query_variants', 0)} / {summary.get('discovered_query_variants', 0)} / {summary.get('query_queue_pending', 0)} |",
        f"| Provider 分页时间片 | 每查询每轮 4 页（Provider 总分页无硬上限） |",
        f"| Provider 候选来源 | {summary['provider_records']} |",
        f"| Provider 检查 / 匹配 / 过滤 / 重复 | {stats['examined']} / {stats['matched']} / {stats['filtered']} / {stats['duplicates']} |",
        f"| 执行器尝试 / 抓取验证成功 | {summary['executor_attempts']} / {summary['executor_verified']} |",
        f"| 信息素节点 / 访问节点 | {report['pheromone_nodes']} / {report['visited_nodes']} |",
        f"| 错误 / 重试上限 | {stats['errors']} / 3 |",
        f"| Provider 状态 / 引擎停止原因 | {'exhausted' if stats['exhausted'] else 'open'} / `{report['stop_reason']}` |",
        "",
        "## 查询变体",
        "",
    ])
    lines.extend(f"- {query}" for query in config["queries"])
    lines.extend(["", "## 来源清单", ""])
    for row in records:
        lines.append(f"- [{row['title']}]({row['url']}) — {row.get('snippet', '')[:240]}（{status.get(row.get('option_id', ''), '未进入执行器')}）")
    lines.extend([
        "",
        "## 证据边界与复核建议",
        "",
        "Provider 候选和 HTTP 抓取验证不能替代全文阅读、同行评审、财务口径核对或学习效果实验。报告正文用于组织当前检索得到的证据和可执行结论；涉及具体论文性能、市场金额、公司指标和学习效果的数字，应在正式引用或决策前打开来源原文复核。原始 HTML、请求日志、账本、协调器状态和执行记录保存在本目录下。",
    ])
    (directory / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    summary["report_type"] = {"academic": "literature_review", "business": "industry_report", "self_learning": "textbook"}[name]
    summary["report_version"] = "complete-domain-report-v1"
    (directory / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    for name in TASKS:
        rewrite_one(name)
    root_summary_path = ROOT / "summary.json"
    root_summary = {
        name: json.loads((ROOT / name / "summary.json").read_text(encoding="utf-8"))
        for name in TASKS
    }
    root_summary["report_version"] = "complete-domain-report-v1"
    root_summary["report_types"] = {
        "academic": "literature_review",
        "business": "industry_report",
        "self_learning": "textbook",
    }
    root_summary_path.write_text(json.dumps(root_summary, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
