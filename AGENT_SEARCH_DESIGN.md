# 长程 Agent 搜索域：设计与实现说明

本目录现在包含两类模型：原有的“记忆—种群”仿真，以及一个面向 Agent 长程任务的搜索域原型。后者不把任务当作一次提示词生成，而是把它当作一个可恢复的、带证据账本的开放世界搜索过程。

## 1. 问题定义

给定任务目标 `G`，Agent 需要回答四个问题：

1. 可能的选项如何构成搜索域？
2. 搜索域如何逐步扩张、遍历和去重？
3. 如何处理互不连通的子域？
4. 什么时候可以说“当前预算下已经足够搜索”，而不是把偶然找到一个答案当作完成？

工程上把目标拆成：

```text
G = (statement, obligations, intent_vector, constraints, evidence_threshold)
```

`obligations` 是必须被证据覆盖的目标义务；`intent_vector` 是可用于路由和打分的结构化数值向量；文本嵌入可以由上层适配器补充，但不能替代义务和约束。

一个选项是：

```text
o = (component, parent, vector, action, gain, uncertainty, cost, risk, bridge_to)
```

因此，搜索不是在一个“全部已知的向量空间”中一次性求最优，而是在带边界、证据和连通关系的图上持续生成候选。

## 2. 搜索域表示

`DomainComponent` 表示一个局部搜索域。它有四种彼此不同的状态：

- `frontier`：已经生成但尚未执行的候选；
- `open`：仍可生成新候选，适用于无界域；
- `exhausted`：生成器声明当前有界域已耗尽；
- `unconnected`：尚未通过已验证桥接与根域连通。

不能把 `unconnected` 当成“已搜索”。报告会分别给出 `reachable_components` 和 `unconnected_components`。

候选通过稳定签名去重。签名包含组件、标题、动作和结构向量，避免长程运行中重复探索同一条路线。

## 3. 遍历算法

核心实现位于 [`search_domain`](F:/BaiduSyncdisk/Codex/虫群算法与记忆/search_domain)，[`agent_search.py`](F:/BaiduSyncdisk/Codex/虫群算法与记忆/agent_search.py) 只保留兼容导入和 CLI 入口。核心循环是：

```text
目标结构化
  -> 各组件渐进扩张 frontier
  -> 调度一个候选
  -> 执行并记录 Observation
  -> 证据验证与义务覆盖更新
  -> 产生新候选 / 尝试桥接
  -> 检查停止条件和持久化检查点
```

扩张宽度为：

```text
k = max(1, floor(c * (visits + 1)^alpha))
```

这是 progressive widening：搜索早期保持少量分支，某个域获得更多访问后才扩大候选数。对于无界空间，算法不会声称穷尽；它只在预算、收益平台期或证据目标满足时停止。

候选调度使用带成本和风险惩罚的 UCB 风格分数：

```text
score(o) ∝ gain(o) * (0.5 + uncertainty(o))
           / (cost(o) * (1 + risk(o)))
           * (novelty(o) + exploration_bonus)
```

失败和证据会写入账本，下一轮不再把失败路线当作未探索路线。这个“痕迹”对应群体搜索里的环境记忆，但它是可审计的结构化记录，而不是不可解释的隐式状态。

## 4. 不连通搜索域

跨域不是靠相似度直接合并，而是生成 `kind="bridge"` 的桥接候选。只有桥接执行成功且证据达到阈值，两个组件之间才建立边。这样可以区分：

- 已连接且已验证；
- 桥接尝试失败；
- 仍有候选但尚未调度；
- 当前没有已知桥，但不能证明不可达。

生产系统可以把桥接生成器绑定到引用追踪、API 适配、文件导入、实验复现、格式转换或人工确认动作。

## 5. 完成判据

默认停止原因有四类：

- `all_obligations_verified`：每个目标义务都有达到阈值的证据；
- `frontier_exhausted`：所有有界组件都已耗尽且没有可执行候选；
- `budget_exhausted`：长程任务达到步数、时间、令牌或工具额度；
- `unconnected_components`：报告仍会列出未连通组件，不能伪装成全面遍历。

“搜索完成”应由目标义务覆盖、证据独立性、反例检查、剩余 frontier 的预期收益和资源预算共同决定。对开放世界，最多能给出“在当前生成器和预算下的充分搜索”，不能给出数学意义上的全空间证明。

## 6. 如何接入真实 Agent

需要替换三个接口：

1. `CandidateGenerator(component, start, count)`：由任务分解器、语义检索、反例生成器、引用/依赖图扩展器产生选项；
2. `Executor(option, goal)`：执行浏览器、代码、数据库、实验或人工确认动作；
3. `EvidenceVerifier.verify(...)`：加入来源质量、独立性、时间有效性、可重复性和冲突检测。

已有 `SearchLedger.save()` 可以作为 JSON 检查点。生产实现建议把事件追加写入 SQLite 或事件流，并额外保存工具输入、输出哈希、来源 URL 和重放信息。

## 7. 验证范围

[`test_agent_search.py`](F:/BaiduSyncdisk/Codex/虫群算法与记忆/test_agent_search.py) 覆盖：

- 目标向量和候选去重；
- 无界组件的渐进扩张与预算停止；
- 不连通组件只有在桥接验证后才变为可达；
- 证据义务覆盖与失败状态；
- 检查点可读回且不丢失事件。

内置 demo 可运行：

```powershell
python agent_search.py --demo
python -m unittest -v test_agent_search.py
```

它不是生物或 Agent 性能结论，而是后续接入真实候选生成器和执行器的最小可审计骨架。

## 8. 多 Agent 动态搜索内核

`SearchEngine` 保留原有的单调度器接口；需要开放世界探索时使用
`SwarmSearchEngine`。两者共享 `GoalSpec`、`DomainComponent`、`Option`、
`Observation` 和 `SearchLedger`，因此已有生成器和执行器可以渐进迁移。

虫群层维护四类状态：

- `DomainRegion` 是可变的共享搜索地图，保存别名、邻接域、已知/未知边界、
  成熟度和版本；
- `AgentState` 保存个体当前位置、路径历史、局部记忆、能量和探索率；
- 协调器维护按节点的访问密度、信息素和新颖度，移动评分同时考虑收益、
  不确定性、成本、风险和探索率；
- `DiscoveryProposal` 把新域、新义务、新约束、新桥和新候选从观察结果中
  分离出来，经过独立重复观测或显式复核后才提交。

默认边界探针是 `kind="boundary_probe"` 的普通 `Option`。每个区域只保留一个
仍在 frontier 的探针；探针执行后会根据 Agent 的路径长度生成下一枚探针，
因此无界区域不会因为一个探针被验证就静默停止。无界组件即使当前生成器返回
`exhausted=True`，也不会被报告为 `frontier_exhausted`，最终停止只能来自预算或
显式的外部终止策略。

提案提交会递增 `goal_version` 或 `domain_version`，并把完整快照写入历史。未知
组件中的新候选不会被丢弃，而会转成 `new_domain` 提案，等待群体共识后加入账本。
`SwarmCoordinator.save()` 与 `.load(path, ledger)` 可保存和恢复 Agent、地图、
信息素、提案、事件和版本历史。
## 9. 自适应扩张而非重复探针

边界探针只是搜索动作的默认后备形式。开放世界任务应为区域注册多个
`ExpansionProvider`，例如分页、查询词变体、引用前向、引用后向、相似度扩展和
新数据源切换。Provider 接收 `DomainRegion`、`SearchCursor`、Agent 和共享协调器，
返回 `ExpansionBatch`，其中可以包含新候选、新发现、下一页 cursor 和 exhausted 标记。

协调器按“区域 × Provider”记录尝试次数、产出数、新候选数、重复数、blocked 次数、
连续零收益次数和边际收益。一个 Provider 没有新产出或耗尽后，调度器会轮换到同一区域
的其他 Provider。这使预算增加后能够改变搜索策略，而不是重复执行同一个无信息边界探针。

`SwarmReport.expansion_stats` 是开放世界搜索的覆盖证据之一。若连续预算加倍时新候选数、
frontier 下降量和新发现数均为零，同时 blocked 比例上升，应停止增加同一种预算并扩展
Provider、分页、引用图或查询词空间。
