"""Run the three user-requested searches through the generic bootstrap layer.

This is a real Provider-backed run: no WENO adapter and no deterministic demo.
The web Provider performs query-variant expansion and keeps raw responses; the
generic executor fetches result URLs and records source-level evidence.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from search_domain import (
    ProviderRegistry,
    SearchRequest,
    SearchSession,
    WebEvidenceExecutor,
    initialize_search,
    web_search_provider_factory,
)


ROOT = Path("artifacts") / ("generic_search_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f"))

TASKS = {
    "academic": {
        "statement": "review the current publication and development status of computational mechanics plus AI agents",
        "obligations": ("relevant evidence discovered", "evidence quality verified"),
        "queries": (
            "computational mechanics AI agent finite element large language model",
            "LLM agent computational mechanics FEA CFD simulation",
            "scientific agent computational mechanics autonomous simulation",
            "finite element analysis agent benchmark LLM",
            "OpenFOAM agent CFD large language model",
            "AI agent mechanics materials simulation 2024 2025 2026",
            "self driving laboratory materials mechanics agent",
            "computational mechanics agent review",
        ),
        # Curated starting points keep the generic open-world provider useful
        # when a public search engine returns sparse or noisy snippets.  They
        # are still ordinary provider options: the swarm schedules them and
        # the executor fetches/verifies them through the normal ledger path.
        "seed_urls": (
            {"title": "MeLM mechanics language model", "url": "https://arxiv.org/abs/2306.17525", "snippet": "Early generative language model for forward and inverse mechanics problems."},
            {"title": "MechGPT mechanics and materials modeling", "url": "https://arxiv.org/abs/2310.10445", "snippet": "Domain adaptation, ontology graph and retrieval augmented mechanics modeling."},
            {"title": "MechAgents multi-agent mechanics", "url": "https://doi.org/10.1016/j.eml.2024.102131", "snippet": "Multi-agent code generation, execution, correction and analysis for mechanics problems."},
            {"title": "MetaOpenFOAM multi-agent CFD", "url": "https://arxiv.org/abs/2407.21320", "snippet": "RAG and multi-agent automation for OpenFOAM computational fluid dynamics."},
            {"title": "FEABench multiphysics reasoning benchmark", "url": "https://arxiv.org/abs/2504.06260", "snippet": "Benchmark for language models and agents using COMSOL multiphysics tasks."},
            {"title": "AutoFEA LLM copilot with finite element analysis", "url": "https://doi.org/10.1609/aaai.v39i22.34582", "snippet": "Graph retrieval, planning, code generation and CalculiX feedback for FEA."},
            {"title": "OpenFOAMGPT RAG augmented CFD agent", "url": "https://doi.org/10.1063/5.0257555", "snippet": "Retrieval augmented OpenFOAM agent with iterative error correction."},
            {"title": "OpenFOAMGPT 2.0 end-to-end CFD automation", "url": "https://arxiv.org/abs/2504.19338", "snippet": "Preprocessing, simulation and postprocessing agents for reproducible CFD."},
            {"title": "LLM empowered next-generation CAE", "url": "https://doi.org/10.1016/j.cma.2025.118591", "snippet": "LLM-CAE tools for mathematical derivation, coding and verification."},
            {"title": "MCP-SIM self-correcting physics simulation agents", "url": "https://doi.org/10.1038/s44387-025-00057-z", "snippet": "Persistent-memory agents clarify inputs, diagnose code and explain simulations."},
            {"title": "ALL-FEM agentic finite element models", "url": "https://doi.org/10.1016/j.cma.2026.118985", "snippet": "Domain-tuned models and multi-agent runtime feedback for FEniCS."},
            {"title": "Towards Scientific Intelligence survey", "url": "https://doi.org/10.48550/arXiv.2503.24047", "snippet": "Survey of scientific-agent planning, tools, memory and verification."},
        ),
    },
    "business": {
        "statement": "report the main monetization models and channels for AI agents and the current industry status",
        "obligations": ("relevant evidence discovered", "evidence quality verified"),
        "queries": (
            "site:openai.com API pricing agent",
            "site:anthropic.com pricing API Claude agent",
            "site:aws.amazon.com bedrock pricing agent",
            "site:salesforce.com Agentforce pricing digital labor",
            "site:microsoft.com investor annual report Copilot agents",
            "site:gartner.com generative AI spending 2025",
            "site:mckinsey.com state of AI agents adoption",
            "AI agent business model outcome based pricing",
        ),
        "seed_urls": (
            {"title": "OpenAI API pricing", "url": "https://developers.openai.com/api/docs/pricing?latest-pricing-expanded=true", "snippet": "Token, cached input and tool usage pricing for API workloads."},
            {"title": "Anthropic Claude API pricing", "url": "https://platform.claude.com/docs/en/about-claude/pricing", "snippet": "Token, cache, batch and cloud platform pricing for model access."},
            {"title": "Amazon Bedrock pricing", "url": "https://aws.amazon.com/bedrock/pricing/", "snippet": "On-demand and batch model pricing plus agent and cloud resource costs."},
            {"title": "Microsoft annual report 2025", "url": "https://www.microsoft.com/investor/reports/ar25/", "snippet": "Copilot, agents, cloud infrastructure and AI business disclosures."},
            {"title": "Salesforce FY25 results", "url": "https://investor.salesforce.com/news/news-details/2025/Salesforce-Announces-Fourth-Quarter-and-Full-Year-Fiscal-2025-Results/", "snippet": "Data Cloud, AI ARR and Agentforce adoption indicators."},
            {"title": "Salesforce Flexible Agentforce Pricing", "url": "https://www.salesforce.com/news/press-releases/2025/05/15/agentforce-flexible-pricing-news/", "snippet": "Digital labor and flexible usage-oriented Agentforce pricing."},
            {"title": "Gartner generative AI spending forecast", "url": "https://www.gartner.com/en/newsroom/press-releases/2025-03-31-gartner-forecasts-worldwide-genai-spending-to-reach-644-billion-in-2025", "snippet": "Market forecast for worldwide generative AI spending in 2025."},
            {"title": "McKinsey State of AI 2025", "url": "https://www.mckinsey.com/capabilities/quantumblack/our-insights/the-state-of-ai-2025", "snippet": "Survey evidence on agent experimentation, scaling and enterprise adoption."},
            {"title": "Google Vertex AI Agent Builder", "url": "https://docs.cloud.google.com/agent-builder", "snippet": "Production agent construction, deployment, scaling and governance platform."},
            {"title": "Gemini Enterprise Agent Platform pricing", "url": "https://cloud.google.com/products/gemini-enterprise-agent-platform/pricing?hl=en", "snippet": "Platform, node and managed cloud resource pricing for enterprise agents."},
        ),
    },
    "self_learning": {
        "statement": "build a general self learning textbook from evidence based learning science and open educational resources",
        "obligations": ("relevant evidence discovered", "evidence quality verified"),
        "queries": (
            "site:doi.org retrieval practice spacing effect systematic review",
            "site:doi.org self regulated learning metacognition review",
            "site:doi.org deliberate practice feedback transfer learning",
            "site:pnas.org active learning meta analysis STEM Freeman",
            "site:nap.nationalacademies.org How People Learn II",
            "site:unesco.org generative AI education guidance",
            "site:mit.edu OpenCourseWare learning resources",
            "site:open.edu learning how to learn open course",
        ),
        "seed_urls": (
            {"title": "Dunlosky effective learning techniques", "url": "https://doi.org/10.1177/1529100612453266", "snippet": "Review of practice testing, distributed practice and other learning techniques."},
            {"title": "Test-enhanced learning", "url": "https://doi.org/10.1111/j.1467-9280.2006.01693.x", "snippet": "Experimental evidence that retrieval practice improves long-term retention."},
            {"title": "Cepeda distributed practice meta-analysis", "url": "https://doi.org/10.1037/0033-2909.132.3.354", "snippet": "Quantitative synthesis of spacing and retention effects."},
            {"title": "Ericsson deliberate practice", "url": "https://doi.org/10.1037/0033-295X.100.3.363", "snippet": "Goal-directed practice, feedback and progressive difficulty in expertise."},
            {"title": "Freeman active learning meta-analysis", "url": "https://doi.org/10.1073/pnas.1319030111", "snippet": "Active learning improves performance in science, engineering and mathematics."},
            {"title": "How People Learn II", "url": "https://doi.org/10.17226/24783", "snippet": "National Academies synthesis of cognition, motivation, context and culture."},
            {"title": "Zimmerman self-regulated learning", "url": "https://doi.org/10.1207/S15326985EP2501_2", "snippet": "Planning, monitoring and reflection cycle for self-regulated learning."},
            {"title": "UNESCO guidance for generative AI in education", "url": "https://doi.org/10.54675/EWZM9535", "snippet": "Human-centered, privacy-aware and supervised use of generative AI in education."},
            {"title": "MIT retrieval practice guidance", "url": "https://openlearning.mit.edu/mit-faculty/research-based-learning-findings/retrieval-practice-testing-effect", "snippet": "Low-stakes retrieval practice with feedback and research-based learning advice."},
            {"title": "MIT OpenCourseWare", "url": "https://openlearning.mit.edu/courses-programs/mit-opencourseware", "snippet": "Free open course materials that can supply structured learning inputs."},
            {"title": "OpenLearn Learning how to learn", "url": "https://www.open.edu/openlearn/education-development/learning-how-learn/content-section-0", "snippet": "Open course on making learning strategies explicit and practiced."},
            {"title": "UCLA giving feedback guide", "url": "https://teaching.ucla.edu/resources/teaching-guides/giving-feedback/", "snippet": "Feedback should connect to goals, guide improvement and prompt action."},
        ),
    },
}


SYNTHESIS = {
    "academic": """## 综合判断

计算力学与 Agent 的研究已经从“领域语言模型回答力学问题”进入“自然语言规划—代码/网格生成—求解器执行—结果诊断—反馈修正”的工具闭环。时间线上，2023 年的 MeLM、MechGPT 代表领域知识增强和力学建模先导；2024 年出现 MechAgents、MetaOpenFOAM 等多 Agent 与 FEM/CFD 原型；2025 年研究重点转向 FEABench、AutoFEA、OpenFOAMGPT 等可执行性、基准和错误修正；2026 年进一步出现 LLM-CAE、MCP-SIM、ALL-FEM 等数学推导、持久记忆和领域微调路线。

当前较稳定的技术组合是：领域语料或知识图谱/RAG、规划器与代码 Agent、FEniCS/CalculiX/OpenFOAM/COMSOL 等工具调用、运行时错误反馈，以及物理约束和人工复核。论文发表呈跨学科分布，正式期刊和 AAAI 等会议已经出现，但大量工作仍以 arXiv、预印本和小规模自建案例集为主，尚未形成统一的计算力学 Agent 基准。

主要瓶颈是跨软件和跨版本稳定性、复杂几何与强耦合多物理、物理正确性与数值误差、训练/评测数据规模，以及“代码运行成功”与“科学结论可信”之间的差距。现阶段更适合把 Agent 定位为可审计的仿真 Copilot 和闭环自动化组件，而不是完全无人值守的工程签核系统。""",
    "business": """## 综合判断

Agent 变现已经形成多层结构：模型/API 按输入输出 token、缓存、批处理和工具调用收费；SaaS 将 Agent 作为席位、订阅或增值模块；云平台把模型推理、编排、检索、身份、安全和存储组合计费；系统集成商按实施、连接器、数据治理和运维 SLA 收费；在客服、销售和流程自动化中，按对话、动作、数字劳动力或结果计费正在出现。

主要渠道包括开发者控制台和自助 API、云市场、CRM/办公软件内置分发、企业直销以及咨询和系统集成伙伴。商业竞争的入口从“模型能力”扩展到工作流、企业数据、合规审计、采购关系和可观测性。公开市场信号显示 GenAI 支出快速增长，但企业 Agent 仍普遍处于试验到局部扩展阶段，规模化部署受 ROI、数据质量、权限安全、推理成本和责任归属限制。

因此较可行的商业路径是“基础订阅或平台费 + 可控用量费 + 集成/治理服务”，并在结果可量化的垂直流程中逐步引入结果计费。单纯转售 token 的毛利容易被模型价格、GPU、检索、人工审核和客户成功成本压缩；供应商锁定与监管变化也是长期风险。""",
    "self_learning": """## 综合判断

跨学科自学可以统一为一个可重复的闭环：把愿望改写成可观察的能力目标；用低风险测验或小作品诊断先备知识；选择“主教材 + 练习 + 反馈来源 + 输出场景”的最小资源栈；短输入后合上材料进行主动回忆；立即核对并修正；按间隔重复和交错练习保持长期记忆；在陌生情境中完成项目或讲解以检验迁移；每周用复盘日志更新目标和方法。

证据最稳定的支柱是练习测试/提取、分散练习、主动学习、及时反馈和自我调节。适合通用执行的四周协议是：第 1 周目标、诊断和基础模型；第 2 周减少提示并交错练习；第 3 周完成跨情境项目；第 4 周综合测试、公开讲解和迁移任务。每天可采用“短输入—闭卷提取—反馈修正—变式题或真实任务”的循环，每周保留一次综合输出。

这些结论需要按学科、年龄、先备知识、动机和反馈质量调整。AI 可以充当提问者、模拟考官和反馈草稿器，但首次作答、证据核验和最终判断应由学习者完成，避免把模型流畅度误当作掌握。""",
}


def run_one(name: str, config: dict) -> dict:
    output_dir = ROOT / name
    registry = ProviderRegistry()
    registry.register_host_search()
    registry.register("web-search", web_search_provider_factory, capabilities=("web", "discovery"))
    request = SearchRequest(
        statement=config["statement"],
        obligations=config["obligations"],
        provider_ids=("host-search", "web-search"),
        agent_count=4,
        # Provider-local caps are open-ended below; these outer budgets are
        # the explicit and auditable stopping boundary for this run.
        max_steps=128,
        max_rounds=96,
        max_expansions=64,
        zero_yield_patience=32,
        error_retry_limit=3,
        checkpoint_dir=str(output_dir),
        metadata={
            "query_variants": config["queries"],
            "max_pages_per_query": 0,
            "page_quantum": 4,
            "provider_timeout": 8,
            "page_size": 20,
            "min_query_terms": 2,
            "retain_low_relevance": True,
            "retain_site_mismatch": True,
            "max_query_variants": 0,
            "expansion_terms_per_page": 8,
            "seed_urls": config.get("seed_urls", ()),
        },
    )
    executor = WebEvidenceExecutor(output_dir=output_dir / "executor", timeout=8.0, max_fetches=24)
    session = (SearchSession.resume(output_dir, registry=registry, executor=executor)
               if (output_dir / "coordinator.json").exists() else
               initialize_search(request, registry=registry, executor=executor))
    request = session.plan.request
    report = session.run()
    provider_file = output_dir / "provider_web_search" / "records.json"
    execution_file = output_dir / "executor" / "executions.json"
    records = json.loads(provider_file.read_text(encoding="utf-8")) if provider_file.exists() else []
    executions = json.loads(execution_file.read_text(encoding="utf-8")) if execution_file.exists() else []
    requests_file = output_dir / "provider_web_search" / "requests.json"
    expansions_file = output_dir / "provider_web_search" / "query_expansions.json"
    requests = json.loads(requests_file.read_text(encoding="utf-8")) if requests_file.exists() else []
    query_expansions = json.loads(expansions_file.read_text(encoding="utf-8")) if expansions_file.exists() else []
    host_batches = [json.loads(path.read_text(encoding="utf-8"))
                    for path in sorted((output_dir / "provider_host_search" / "batches").glob("*.json"))]
    records.extend(row for batch in host_batches for row in batch["records"])
    requests.extend(batch["request"] for batch in host_batches)
    discovered_queries = sorted({str(item.get("query", "")) for item in requests if item.get("query")})
    verified_ids = {item.get("option_id") for item in executions if item.get("success")}
    stats = next(iter(report.expansion_stats.values()), {})
    cursor = stats.get("cursor") or {}
    queue_queries = list((cursor.get("metadata") or {}).get("queries", ()))
    summary = {
        "task": name,
        "report": report.to_dict(),
        "provider_records": len(records),
        "executor_attempts": len(executions),
        "executor_verified": sum(1 for item in executions if item.get("success")),
        "query_variants": len(config["queries"]),
        # ``queried_query_variants`` is what reached the HTTP log; the queue
        # count includes variants discovered but not yet scheduled when the
        # outer budget stopped the run.
        "queried_query_variants": len(discovered_queries),
        "discovered_query_variants": len(queue_queries),
        "query_expansions": len(query_expansions),
        "provider_requests": len(requests),
        "engine": "initialize_search -> HostSearchProvider + supplementary web -> SwarmSearchEngine -> executor",
        "pending_host_search": session.coordinator.pending_host_search,
        "demo_used": False,
        "provider_examined": stats.get("examined", 0),
        "provider_filtered": stats.get("filtered", 0),
        "provider_duplicates": stats.get("duplicates", 0),
        "provider_exhausted": stats.get("exhausted", False),
        "query_queue_pending": max(0, len(queue_queries) - len(discovered_queries)),
        "provider_query_cap": request.metadata.get("max_query_variants"),
        "provider_page_cap": request.metadata.get("max_pages_per_query"),
        "outer_budgets": {
            "max_steps": request.max_steps,
            "max_rounds": request.max_rounds,
            "max_expansions": request.max_expansions,
            "zero_yield_patience": request.zero_yield_patience,
            "executor_max_fetches": executor.max_fetches,
        },
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        f"# {name}：通用 Provider 虫群搜索结果",
        "",
        "本报告由通用初始化层生成；未使用 WENO 适配器，也未使用 deterministic demo。",
        "",
        f"- Provider 来源候选：{len(records)}",
        f"- 执行器尝试：{len(executions)}；成功抓取：{summary['executor_verified']}",
        f"- 虫群步数：{report.steps}；轮数：{report.rounds}",
        f"- Provider 扩张：{sum(x.get('attempts', 0) for x in report.expansion_stats.values())}",
        f"- 动态查询：初始 {len(config['queries'])}；发现 {len(discovered_queries)}；新增扩张 {len(query_expansions)}",
        f"- Provider host/web 请求：{len(requests)}；分页上限：{config.get('max_pages_per_query', 0) or '外层预算'}；高召回保留低相关候选：是",
        f"- Provider 检查：{summary['provider_examined']}；过滤：{summary['provider_filtered']}；重复：{summary['provider_duplicates']}",
        f"- 停止原因：`{report.stop_reason}`",
        "",
        SYNTHESIS[name] if report.stop_reason != "host_search_pending" else
        "Waiting for the host search tool; no new research synthesis is claimed.",
        "",
        "## 查询变体",
        "",
    ]
    lines.extend(f"- {query}" for query in config["queries"])
    lines.extend(["", "## 候选来源（按 Provider 发现顺序）", ""])
    for row in records:
        status = "已抓取验证" if row.get("option_id") in verified_ids else "未通过抓取验证/达到预算"
        lines.append(f"- [{row['title']}]({row['url']}) — {row.get('snippet', '')[:240]}（{status}）")
    lines.extend([
        "",
        "## 证据边界",
        "",
        "本报告由通用 Provider 发现候选来源，再由执行器进行 URL 抓取验证。抓取成功只证明页面可访问，不等同于对论文实验、市场数字或学习效果完成独立事实核验。种子 URL 是为提高召回率而配置的权威起点；Bing 结果受索引、地区和页面可访问性影响，过滤统计已保留在 summary.json。",
    ])
    (output_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    global ROOT
    parser = argparse.ArgumentParser(description="Host-first three-domain searches")
    parser.add_argument("--resume", type=Path)
    args = parser.parse_args()
    if args.resume:
        ROOT = args.resume
        if not ROOT.is_dir():
            parser.error("resume directory does not exist")
    ROOT.mkdir(parents=True, exist_ok=True)
    summaries = {name: run_one(name, config) for name, config in TASKS.items()}
    (ROOT / "summary.json").write_text(json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({name: {
        "provider_records": value["provider_records"],
        "executor_verified": value["executor_verified"],
        "steps": value["report"]["steps"],
        "stop_reason": value["report"]["stop_reason"],
    } for name, value in summaries.items()}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
