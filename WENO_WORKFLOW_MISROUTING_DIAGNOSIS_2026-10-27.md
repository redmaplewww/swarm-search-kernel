# WENO 虫群流程误路由诊断

## 结论

WENO 的完整虫群工作流已经存在，问题发生在本次六路任务的编排层：子代理被指向了通用 `cli --demo`，而不是 WENO 的 `SwarmSearchEngine` + Provider/数值执行器入口。

## 已存在的真实流程

- `agent_strategy_search.py`：真实数值策略搜索；使用 `SwarmSearchEngine`、24个种子策略、边界 Provider 和 `evaluate_strategy()` 数值执行器。
- `weno_provider_campaign.py`：真实文献元数据扩张；接入 Crossref、OpenAlex、引用前向和参考文献后向 Provider，保存原始响应、请求日志、游标、账本和协调器。
- `run_weno_swarm_open_budget1200.py`：9个WENO文献组件、4个Agent、1200步开放域目录搜索，输出 ledger/coordinator/report/budget manifest。

## 本次错误链

1. 子代理提示词要求“读取README/AGENT_SEARCH_DESIGN并使用虫群设计”。
2. 提示词又允许“如果无法直接接入外部执行器，至少使用内核设计并运行demo”。
3. 子代理在空上下文中没有被明确指定 WENO 入口，于是运行了 `python -m search_domain.cli --demo`。
4. 该 demo 使用 `search_domain/demo.py` 的确定性 toy generator/executor，只验证账本和停止判据，不抓取网页、不运行WENO数值实验。
5. 网页来源随后由代理有限联网检索人工整理，未经过 WENO Provider 的分页、引用扩张和可恢复游标流程。

## 定性归因

- **主要问题：** 编排/提示词/入口选择错误。
- **次要问题：** 通用 CLI 把 smoke demo 作为默认可见入口，容易在空上下文代理中被误选。
- **不是主要问题：** WENO 虫群内核缺失。现有代码已经具备 Provider、游标、扩张预算、共享账本、信息素、checkpoint/resume 和真实数值执行器。
- **边界问题：** WENO 适配器是 WENO 专用的；学术、商业和自学三个新领域仍需各自的 Provider 与 verifier，不能直接把 WENO 公式或候选生成器复用过去。

## 正确入口约束

以后凡是要求“按虫群设计搜索”，必须满足：

- 禁止调用 `search_domain.cli --demo`，除非任务明确要求 smoke test；
- 明确指定 `SwarmSearchEngine`，而不是通用 `SearchEngine`；
- 必须注册真实 Provider、cursor、扩张预算和领域 verifier；
- 必须保存原始响应、请求日志、ledger、coordinator、report 和 budget manifest；
- 停止必须报告 `budget_exhausted`、`expansion_budget_exhausted`、`expansion_routes_paused` 等真实原因，并保留 frontier；
- `all_obligations_verified` 只能表示最低义务覆盖，不得解释为互联网或无限搜索空间已穷尽。
