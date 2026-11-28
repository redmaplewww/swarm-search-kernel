# 计算力学 + Agent（AI agent、科学智能体、自动化仿真/实验、LLM for computational mechanics）文献综述

**检索截止日期：2026-10-27（Asia/Shanghai）**

## 摘要

计算力学中的 Agent 研究在 2023 年由领域语言模型和多 Agent 有限元原型启动，2024 年出现 MechAgents、MetaOpenFOAM 等可执行代码—求解器闭环，2025 年转向基准评测、RAG/知识图谱和端到端 CFD/FEA，2026 年进一步出现 CAE 数学推导 Agent、记忆协调自纠错和领域微调的 ALL-FEM。证据表明，当前最成熟的路线是“自然语言规划 + 领域知识检索/微调 + 工具调用 + 执行反馈/自纠错 + 人类复核”，而非完全无人值守。代表性系统已能在受限案例集上生成可执行 FEniCS/CalculiX/OpenFOAM/COMSOL 工作流，但跨软件、复杂几何、强耦合多物理和物理正确性仍缺少统一标准。论文发表高度跨学科，载体从 Extreme Mechanics Letters、Computer Methods in Applied Mechanics and Engineering、Physics of Fluids、Theoretical & Applied Mechanics Letters 延伸至 AAAI、npj Artificial Intelligence 和 arXiv；机构信号集中于美国（MIT、Google、Notre Dame、Purdue）、中国科学院/北航、英国 Exeter、德国 Stuttgart/TU Ilmenau、韩国 KAIST、瑞典 Chalmers 等。

## 搜索配置与对照组路径

本报告是“学术领域 + Codex 原生检索”对照组，未调用工作区中的虫群搜索算法、代码或索引。使用 Codex 原生联网搜索（`system2_search_query`、`open`）检索论文原文、出版社页、arXiv、Crossref/DOI、机构论文页和开放仓储。核心英文查询组合为：

- `computational mechanics AI agent autonomous simulation large language model 2024 2025`
- `scientific agents computational science simulation LLM`
- `large language models finite element analysis autonomous engineering simulation`
- `LLM agent OpenFOAM CFD`, `multi-agent finite element`, `CAE agent model order reduction`
- `self-driving labs AI experimental automation materials`

纳入标准：标题/摘要明确涉及 Agent、多 Agent、LLM 工具调用、科学智能体或仿真/实验自动化，并与计算力学、CAE、CFD、FEA、材料/实验闭环有直接关系。相邻领域（Coscientist、自驱实验室）仅作迁移背景，不把它们当作计算力学证据。共整理 **19 条关键来源**：2023 年 5 条、2024 年 5 条、2025 年 7 条、2026 年 2 条；其中期刊论文/会议论文 10 条、arXiv/预印本 7 条、综述 2 条（部分来源同时有期刊和预印本版本）。完整字段见 `academic_direct_sources.json`。

## 时间线与发展阶段

### 2023：领域语言模型和科学 Agent 先导

MeLM（Buehler，arXiv 2306.17525）将多模态语言模型用于正/逆力学问题、微结构和材料设计；MechGPT（arXiv 2310.10445）进一步引入领域微调、本体知识图和 RAG，支持知识检索、假设生成与代码执行。随后“Generative retrieval-augmented ontologic graph…”（arXiv 2310.19998）明确提出将多个专用 LLM 作为 Agent 协作，用于材料分析、DFT 主动学习和仿真代码生成。MechAgents 的 arXiv 版本（2311.08166）在 2023 年 11 月出现，标志计算力学多 Agent 原型成形。同期 Coscientist（Nature 2023, DOI 10.1038/s41586-023-06792-0）和自驱实验室综述（Nature Synthesis 2023, DOI 10.1038/s44160-022-00231-0）证明“规划—执行—分析”闭环在实验科学中可行，为仿真 Agent 向实验控制迁移提供参照。

### 2024：从单模型生成到多 Agent 工具闭环

MechAgents 发表在 Extreme Mechanics Letters 67, 102131（DOI 10.1016/j.eml.2024.102131），以 AutoGen 编排 Coder/Executor、规划和批评 Agent，在不同边界、几何、网格和本构的弹性问题上执行、自纠错和分析。Jadhav & Farimani 的 Mechanical Designer（arXiv 2404.17525）把 FEM 评分反馈用于桁架设计迭代。Tian & Zhang（arXiv 2408.13406）用 40 次随机运行比较 Agent 角色，发现职责清晰比堆叠 Agent 数量更关键。MetaOpenFOAM（arXiv 2407.21320）用 MetaGPT 流水线与 OpenFOAM 教程 RAG 处理 8 个 CFD 任务，报告 85% 单测通过率和约 0.22 美元/测试，显示 CFD 是最早形成可执行基准的分支。

### 2025：评测、知识增强和端到端流程

FEABench（arXiv 2504.06260）提出 COMSOL 多物理基准（15 个手工核验题 + 200 个扩展题），最佳 Agent 策略 API 可执行率 88%，把“能否调用专业求解器”从演示变成可量化问题。AutoFEA（AAAI 2025, DOI 10.1609/aaai.v39i22.34582）以 512 个 FEA 项目训练 GCN-Transformer 链路检索，结合分步规划、LLM 生成和 CalculiX 执行，针对幻觉和输入文件可靠性。OpenFOAMGPT（Physics of Fluids 2025, DOI 10.1063/5.0257555）以 GPT-4o/o1、RAG 教程库和迭代错误修正覆盖多相流、传热和湍流；OpenFOAMGPT 2.0（arXiv 2504.19338）拆分为预处理、提示生成、模拟器和后处理四 Agent，报告 450 多次仿真 100% 成功/可复现，但属于作者自建案例集。后续状态评估（Theoretical & Applied Mechanics Letters 2025, DOI 10.1016/j.taml.2025.100623）指出零样本复杂设置常失败，小型本地模型难以生成有效求解器文件，复杂边界条件仍需专家监督。CFDAgent（arXiv 2507.23693）把文本、图像和几何输入接入网格—浸入边界求解—可视化流水线。跨领域综述《Towards Scientific Intelligence》（arXiv 2503.24047）在架构、工具、记忆、规划、验证和伦理层面对科学 Agent 进行系统归纳。

### 2026：记忆协调、CAE 推导和领域微调

Guo 等在 CMAME 450, 118591（DOI 10.1016/j.cma.2025.118591）提出 LLM-CAE Agent，用 MCP 工具串联数学推导、代码实现和验证，自动生成数据无关的 TAPS 降阶求解器，覆盖磁静力、线弹性、非线性 PDE 和高维热传导。Park、Moon、Ryu 的 MCP-SIM（npj Artificial Intelligence 2, 10，DOI 10.1038/s44387-025-00057-z，2026-01-20）用输入澄清、代码、诊断、解释 Agent 和共享持久记忆处理 12 个线性弹性、传热、流动、热机耦合、压电、相场断裂任务，报告测试集 100% 成功。ALL-FEM（Deotale 等，CMAME 457, 118985，DOI 10.1016/j.cma.2026.118985；arXiv 2603.21011）构建 1000+ 条经验证 FEniCS 代码，微调 3B–120B 模型，在 39 个固体/流体/多物理题上，GPT‑OSS 120B 微调模型嵌入多 Agent 后代码级正确率 71.79%，优于非 Agent GPT‑5 Thinking。该工作同时明确指出：可靠的全自动仿真系统尚未实现。

## 主要研究问题

1. **自然语言到可执行模型。** 如何从欠规格描述补齐 PDE、材料、边界/初始条件、几何和网格，并映射到 FEniCS、CalculiX、OpenFOAM 或 COMSOL API。
2. **物理正确性与幻觉抑制。** 语法可执行不等于方程、本构、单位、边界条件和守恒正确；研究采用 RAG、知识图、领域微调、运行时错误反馈和结果验证。
3. **Agent 编排。** 比较单 Agent、Coder–Executor 双 Agent、规划—建模—编码—执行—批评多 Agent；现有消融提示角色清晰比数量扩张更有效。
4. **跨软件和跨物理泛化。** 从教程级 OpenFOAM 案例走向复杂几何、湍流模型、流固耦合、塑性、相场断裂和移动域输运。
5. **可信评测与可复现。** 需要公开任务、执行日志、数值误差、物理保真度、成本、稳定性和失败分类，而不是只报“成功运行”。
6. **仿真—实验闭环。** 自驱实验室和 Coscientist 已能调用实验硬件；计算力学 Agent 尚少直接连接力学试验、材料表征和在线校准。
7. **人机责任和安全。** 任务失败、模型版本漂移、许可证/数据隐私和高风险工程部署要求可审计的人类复核和权限边界。

## 方法谱系

- **领域模型/知识增强：** MeLM/MechGPT 的微调、本体图和 RAG；AutoFEA 的 GCN-Transformer 代码关系检索；OpenFOAMGPT 的教程向量库；ALL-FEM 的 1000+ FEniCS 代码微调。
- **规划与多 Agent：** AutoGen/MetaGPT/LangChain 组织 Planner、Formulator、Coder、Executor、Corrector、Evaluator、Postprocessor；MCP-SIM 增加输入澄清和解释、共享记忆。
- **工具调用与执行反馈：** COMSOL Java API、FEniCS/CalculiX/OpenFOAM 命令行和 MCP 工具；通过编译错误、残差、收敛和守恒检查驱动反思—修订。
- **设计与优化：** LLM 生成候选结构，FEM 或代理模型评分，再迭代提示；可与贝叶斯优化、主动学习和降阶模型结合。
- **评测与验证：** FEABench 的可执行率、OpenFOAMGPT 的案例成功/重复率、ALL-FEM 的代码级正确率，以及未来需要的物理保真度、数值误差和跨版本稳定性。
- **实验自动化迁移：** Coscientist、LLM 化学合成平台将文献侦察—实验设计—硬件执行—谱图分析—结果解释模块化；计算力学可借鉴其权限控制和闭环数据记录。

## 发表载体、地域与机构信号

发表载体呈明显跨学科分布：计算力学核心期刊 CMAME（Guo、ALL-FEM）、Extreme Mechanics Letters（MechAgents）、Physics of Fluids/OpenFOAM、Theoretical & Applied Mechanics Letters；人工智能会议 AAAI（AutoFEA）；综合 AI 期刊 npj Artificial Intelligence（MCP-SIM）；大量早期工作先在 arXiv 发布。该分布说明研究仍处于快速原型期，尚未形成单一“计算力学 Agent”专门期刊群。

地域上，MIT 的 Buehler 系列最早建立力学语言模型和 MechAgents；Google Research 提供 FEABench 工程仿真基准；Notre Dame/Wright State 推进 AutoFEA；Purdue 团队主导 ALL-FEM；中国科学院自动化所发布科学 Agent 综述，北航与英国 Exeter、德国 Stuttgart/TU Ilmenau 形成 OpenFOAMGPT 合作；KAIST 推出 MCP-SIM；Chalmers 发展 CFDAgent。总体信号是美国、中国及欧洲/韩国并行，多数论文为跨机构合作。由于检索以代表性论文为主、未做完整 Scopus/WoS 计量，不能据此推断精确国家排名或总发文量。

## 代表性工作与证据强度

- **高强度（同行评审、原文可核验）：** MechAgents（期刊 DOI）；AutoFEA（AAAI 正式论文和 DOI）；OpenFOAMGPT（Physics of Fluids DOI）；TAML 状态评估；CMAME CAE agent；MCP-SIM（npj AI DOI）；Coscientist（Nature DOI）。
- **中强度（arXiv/公开代码/机构页，结果需独立复核）：** MetaOpenFOAM、OpenFOAMGPT 2.0、FEABench、CFDAgent、ALL-FEM 预印本。ALL-FEM 同时已有 CMAME 正式 DOI，因此其核心结果强度较高。
- **背景/迁移证据：** 自驱实验室综述、LLM 科学 Agent 综述和 LLM 化学合成平台，支持实验闭环与通用架构判断，但不直接证明计算力学性能。

## 空白与未来方向

1. **统一物理保真度标准。** 在 FEABench 可执行率之外，报告守恒、边界满足、单位一致性、网格收敛、残差、与高保真基准误差及不确定度；区分“代码运行成功”和“科学结论可信”。
2. **更难、更开放的基准。** 引入 CAD/扫描几何、非结构网格、强非线性接触、塑性、断裂、湍流、流固耦合和多软件迁移；固定随机种子、版本和成本，公开失败轨迹。
3. **可审计的验证器和权限。** 让 Agent 自动生成制造解、网格独立性、守恒和单元测试；高风险修改需人类批准，保留完整提示、工具调用和结果 provenance。
4. **领域数据与开放模型。** 构建许可清晰、版本化、含方程—代码—结果三元组的 FEA/CFD 数据集；结合参数高效微调、RAG 和符号/数值混合推理，减少对闭源模型依赖。
5. **跨求解器和实验闭环。** 通过标准化 MCP/插件接口连接 FEniCS、OpenFOAM、Abaqus/CalculiX、COMSOL 及试验机/显微镜，实现仿真—实验校准和主动学习。
6. **记忆和持续学习安全。** 共享记忆需防止错误案例污染、过时 API 和“睡眠行走”式越权；采用版本化记忆、可撤销写入和不确定度门控。
7. **人机协作与经济性。** 比较 token/算力、工程师时间、许可证和能源成本；研究 Agent 如何把专家从脚本劳动转向模型选择、验证和决策。
8. **从演示到工业认证。** 与制造、能源、航空和生物力学伙伴建立盲测，符合软件质量、可追溯和行业规范，才能支撑安全关键部署。

## 证据强度与局限

检索优先采用论文原文、出版社、DOI/Crossref、arXiv 和机构页；结论只在来源直接报告的范围内外推。主要局限包括：（1）领域快速演化，2026 年论文部分刚在线，引用和独立复现有限；（2）许多结果使用自建小规模案例或教程，不能代表开放世界仿真；（3）“成功率/100%可复现”常由作者定义，跨论文指标不可直接比较；（4）地域与机构判断来自作者署名和项目页，未进行完整 bibliometric 去重；（5）预印本版本、期刊版本和搜索摘要可能存在日期/作者差异，正式引用应以 DOI 版本为准；（6）本对照组未使用工作区虫群搜索算法，因此召回与去重能力可能低于专门文献计量系统。建议后续用 OpenAlex/Crossref API 做完整检索式、引文网络和年度发文量复核。

## 结构化来源

见同目录文件 [`academic_direct_sources.json`](./academic_direct_sources.json)，包含标题、作者、年份、DOI/URL、来源类型、证据摘要、与综述结论的关系及机构/地域信号。
