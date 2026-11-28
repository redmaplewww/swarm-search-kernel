# WENO 策略搜索本轮完整校验

审查日期：2026-10-25

## 审查结论

本轮工程执行是成功的：代码可运行，实验可复现，候选结果被保存，已有测试通过。

本轮算法能力是不完整的：策略空间是有限且偏窄的 24 个静态组合；WENO 适配层没有接入通用内核已有的开放域 provider、cursor、expansion proposal、复核、共识和版本化更新；Agent 没有依据实验结果生成新候选或修改搜索域。因此本轮应定义为“有限策略枚举 + 数值评估 + 排序”，不能定义为完整的虫群前沿搜索。

## 证据核对

| 项目 | 结果 | 证据 |
|---|---|---|
| 真实数值执行 | 通过 | 周期线性平流、三阶 SSP-RK、五阶有限差分 WENO、方波测试 |
| 候选数量 | 24 | 3 个 family × 2 个 epsilon × 2 个 p × 2 个 CFL |
| 候选遍历 | 通过，但仅限静态列表 | `default_strategy_space()` 与 `strategies[start:start+count]` |
| 前沿 provider | 未接入 | `SwarmSearchEngine` 未传 `providers` / `provider_map` |
| 未知边界 | 未启用 | `DomainComponent(..., bounded=True)` |
| 新选项发现 | 未发生 | executor 返回 `Observation(True, [], ...)`，`new_options` 默认为空 |
| 新义务验证 | 未完成 | 目标义务为 `strategy search complete`，观察没有 `obligation_evidence` |
| 停止原因 | 预算耗尽 | 24 步、24 个节点，`stop_reason=budget_exhausted` |
| 版本化域更新 | 未发生 | `goal_version=1`、`domain_version=1`，无 committed proposals |
| 可复现测试 | 通过 | 策略层 2 项测试；此前全套测试 49 项通过；`compileall` 与 wheel 构建通过 |

## 策略空间审查

当前空间只包含：

1. 权重族：JS、Z、一个本地 MZ 变体；
2. `epsilon`：`1e-6`、`1e-12`；
3. 非线性指数：`p=1`、`p=2`；
4. `CFL=0.25`、`0.45`。

这对验证“适配层能调用真实实验并排序候选”足够，但对“寻找高精度 WENO 策略”不足。没有覆盖时间推进阶数、通量分裂、特征/分量重构、Riemann 求解器、正性保持、熵稳定、well-balanced、低马赫、TENO、WENO-AO、HWENO、CWENO、WCNS、THINC-BVD、AMR、非结构网格、Euler/Navier–Stokes/MHD 或成本约束。

因此当前 24 个候选的穷举完备性，只能证明在这 24 个预先写入的组合内没有漏测，不能证明 WENO 策略域已经被遍历。

## Agent 决策审查

代码确实调用了 `SwarmSearchEngine`，但候选的主要信息在生成阶段静态给出：Z/MZ 获得更高的 `expected_gain` 与 robustness 先验，JS 获得较低的 accuracy/robustness 向量。实验结果只被保存到 `results`，最后由外部 `sorted(..., key=objective)` 选出最优。

这意味着当前 Agent 具备调度和记录能力，不具备“观察—提出新策略—复核—共识—更新策略域—继续搜索”的闭环。最终选择 `JS-eps1e-06-p2-cfl0.25` 只适用于当前目标函数、当前实现、当前标量周期平流和当前 24 个候选，不能外推为普适的 WENO 最优方案。

## 实验结论的有效范围

当前结果支持以下结论：

- 在当前标量正速度周期平流任务中，低 CFL 候选整体优于 `CFL=0.45`；
- 当前目标函数下，24 个候选中排名第一的是 `JS-eps1e-06-p2-cfl0.25`；
- 该选择同时受空间误差、观测阶、方波振荡和运行时间项影响；
- 观测阶约为 3.49–4.37，不能由此宣称五阶整体精度。

当前结果不支持以下结论：

- 某个 WENO 权重族在所有流体问题上普遍最优；
- 当前策略空间已接近完整或达到饱和；
- 搜索已经发现并覆盖了未知前沿；
- 已经解决真实 Euler、Navier–Stokes、低压、多相、MHD 或复杂网格下的精度—鲁棒性权衡。

## 合理性判定

**工程合理性：通过。** 适配层隔离了原始内核，输入输出结构清楚，测试和构建成功。

**科学验证充分性：部分通过。** 数值任务真实且可复现，但问题族过窄，时间离散与空间离散误差没有分离，MZ 命名和公式对应关系也需要单独核验。

**虫群搜索完整性：不通过。** 没有开放边界探针、扩展 provider、发现提案、独立复核、群体共识和版本化策略域更新。

**结论可信边界：局部基线。** 本轮可以作为 Agent 策略层的最小可运行基线，不能作为通用策略搜索完成版。

## 修复优先级

1. 先把策略域改成分层、可扩展的开放域：基础参数、离散化、通量、变量空间、限制器、物理场景、网格和成本。
2. 为每一层注册 provider 和 cursor，允许边界探针主动提出未枚举方向。
3. 将实验器输出转换为结构化 discoveries/new_options，并要求至少一个独立复核后再提交共识。
4. 把“策略搜索完成”拆成候选覆盖、场景覆盖、验证覆盖和前沿饱和等可验证义务。
5. 加入 Euler shock tube、Shu–Osher、临界点、低压/正性、Taylor–Green，以及时间阶和空间阶分离实验。
6. 对 MZ 采用明确文献公式、来源和回归测试，避免把本地变体直接当作标准方法名称。

## 迁移完成后的复核结果

上述审查指出的适配层缺口已完成第一轮修复。WENO 层现在使用两个 Agent、开放世界根组件、`seed-grid` provider 和经共识激活的 `frontier-probe` provider。真实默认运行评估了 24 个种子候选和 12 个前沿候选，共 36 个候选。

运行证据：

- `artifacts/agent_strategy_weno_complete/strategy_search_results.json`；
- `domain_version=2`；
- 1 个 `new_search_strategy` 提案已独立复核并提交；
- `seed-grid` 产生 24 个新候选，`frontier-probe` 产生 12 个新候选；
- 停止原因为 `expansion_routes_exhausted`；
- 全套回归测试：`49 passed in 191.00s`；
- 策略层真实测试：`2 passed in 193.740s`。

开放域校验的最新产物位于 `artifacts/agent_strategy_weno_open_world_final/strategy_search_results.json`：本轮预算产生并执行 32 个候选，遗漏 0、意外 0、重复 0，`finite_prefix_complete=true`；两个 provider 均未耗尽，`coverage.complete=false`，停止原因为 `expansion_budget_exhausted`。这才是无限空间搜索应有的报告语义。

因此，“迁移接口没有接通”的问题已修复；“前沿 provider 仍只覆盖有限参数边界”的旧实现也已纠正为基于游标的无限候选流。当前仍没有覆盖完整 WENO 方法族和真实流体场景，这属于领域建模范围问题，而不是接口迁移失败。

## 无限域完整性纠正

此前将 `expansion_routes_exhausted` 和 `coverage.complete=true` 用于有限前沿列表，是错误的。无限策略空间不存在有限步全局遍历证明。当前实现改为：前沿 provider 永不耗尽；运行因预算停止；结果报告 `finite_prefix_complete`、`missing_ids`、`provider_produced_candidates` 和 `all_providers_exhausted`；`coverage.complete` 固定为 `false`。这区分了“本轮生成前缀已完整评估”和“无限空间已完整遍历”。
