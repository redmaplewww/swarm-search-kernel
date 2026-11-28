# 无界决策架构 v1：从候选搜索到主动决策

## 1. 目标

构建一个能在未知、无限、分裂且持续变化的空间中运行的 anytime 决策系统。系统不承诺全空间遍历，而承诺：在声明的生成器、能力、证据和预算范围内，保持公平探索、主动扩展、竞争假设、反例挑战和可审计停止。

## 2. 状态模型

```text
S_t = (problem, alternatives, hypotheses, regions, capabilities,
       evidence, incumbent, budgets, pending_actions, versions)
```

### Problem

问题必须包含：目标、可接受结果、硬约束、风险上限、时间/成本预算、证据门槛和停止损失。目标变更产生新版本或新 branch，不直接覆盖旧目标。

### Alternative

一个 alternative 是可比较的方案或行动策略，必须有 canonical payload、生成来源、适用范围、成本模型和预期观测。它不是一个仅带分数的 Option。

### Hypothesis

假设描述“为什么某个方案在某一范围内有效”，并列出支持证据、反例、未知变量、可证伪动作和当前后验/区间。

### Region

region 表示一类候选生成规则，不是候选列表。每个 region 保存 provider、cursor、已知边界、未知边界、预算配额和版本依赖。候选邻接与验证连通必须分开。

### Capability

能力由安全原语、声明式组合和沙箱合成三层组成。任何新能力必须通过 schema、静态约束、最小 witness、资源上限、独立测试和回滚检查，才能进入 active registry。

## 3. 两个闭环

### 对象层决策闭环

```text
提出/选择 alternative
→ 执行观察动作
→ 更新假设、incumbent 和证据
→ 产生支持、淘汰、挑战或分支动作
→ 重新计算下一步决策价值
```

### 元层扩张闭环

```text
发现未解释失败或未知边界
→ 生成新 region/operator/evaluator 假设
→ 独立复核与反例挑战
→ sandbox witness
→ 原子注册新能力
→ 生成旧能力无法生成的候选
→ 重新计算对象层决策
```

只有两个闭环都存在，系统才称得上主动决策搜索。单独增加 provider 只是扩大候选流。

## 4. 动作评分

对动作 `a` 计算：

```text
score(a) =
  [decision_value(a)
   + λ information_gain(a)
   + μ hypothesis_discrimination(a)
   + ν boundary_expansion(a)
   + ξ diversity(a)] / cost(a)
  - risk(a)
  - duplicate_probability(a)
```

`decision_value` 必须引用当前 incumbent 和最强 challenger。若无法估计概率，使用保守区间，并记录区间来源。`expected_gain` 只能是先验，不得直接充当观测后的决策价值。

调度器必须执行公平约束：

- 每个 active provider 和未连接 region 有最低服务配额；
- 每个回合保留 review、challenge 和 expansion 预算；
- incumbent 连续领先时，仍保留最小反例预算；
- 低先验动作只要潜在信息价值高，就不能被永久排除。

## 5. 证据规则

证据必须是可登记对象，包含来源、内容哈希、生产事件、适用范围、独立性组和质量记录。任何 verifier 都必须能回答：

1. 这条证据来自哪里；
2. 它支持哪个假设或义务；
3. 它是否与已有证据共享同一失败源；
4. 是否存在相反证据；
5. 在什么范围内有效。

高影响决策至少需要一个独立支持和一个主动挑战，不能只靠多 Agent 投票。

## 6. 版本与提交

提案记录其依赖的 goal、region、grammar、provider 和 evaluator 版本。只有依赖重叠才 stale。提交必须原子化：

```text
validate → review → challenge → witness → commit → activate → invalidate cache
```

如果提交后没有产生新的可执行候选或新的可判定信息，状态应为 `accepted_no_effect`，而不是能力扩张。

## 7. 停止与报告

停止原因至少区分：

```text
goal_verified
bounded_closed
budget_exhausted
plateau_under_current_capabilities
pending_review
blocked
```

停止前必须报告：incumbent、最强 challenger、尚未解决的反例、未连接 region、待处理提案、未知边界、各类预算消耗和下一动作。`goal_verified` 不是“找到一个满足义务的候选”，而是“在声明范围内没有未处理的高影响挑战，且 incumbent 与 challenger 的差异达到停止门槛”。

## 8. 可实现的保证

在可重放、分页、非恶意的 provider 下，可以测试：

- prefix completeness：本轮生成前缀无遗漏；
- fairness：无限预算下每个 active route 获得无限次机会；
- sound stop：停止记录满足证据和挑战门槛；
- capability effect：新能力产生旧能力不能产生的 canonical candidate；
- replay consistency：相同检查点和输入哈希得到相同决策事件。

不能保证：

- 任意未知空间的全局完备；
- 任意噪声环境下的全局最优；
- 没有能力来源时自动发明所有行动类型；
- 无预算限制下的有限时间收敛。

## 9. 实施路线

1. 将 `Option` 拆成 `Action`、`Alternative` 和 `Hypothesis`，补充 incumbent/challenger。
2. 加入 typed evidence、独立性和反例账本。
3. 把 provider/capability 扩张改为双闭环，并实现公平配额与预算保留。
4. 为新能力加入 sandbox witness 和真实能力效果测试。
5. 用五个最小验收基准替代“跑得更久”作为架构验收标准。
6. 最后再增加多 Agent 并行；多 Agent 不能替代上述协议。
