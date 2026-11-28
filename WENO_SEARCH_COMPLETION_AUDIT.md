# WENO 无限域动态搜索完成性审计

审计对象：`artifacts/weno_strategy_campaign_20000_epoch2/`

## 要求矩阵

| 要求 | 状态 | 证据与限制 |
|---|---|---|
| 预算上限 20000 | 已满足 | `campaign_results.json`：`budget_used=20000` |
| 动态候选生成 | 已满足 | 无限 `frontier_probe_strategy`、cursor、多个路线 provider |
| 无限开放域 | 已满足（机制） | provider 不返回 exhausted；报告 `unexplored_infinite_boundary=true` |
| 多路线前沿 | 已满足 | 参数、方法族、稳定性、场景、激波、正性、熵稳定、文献融合、融合路线 |
| 文献搜索接近原方案 | 部分满足 | 51 条来源接入 provider，并输出 `literature_catalog_status`；Jiang–Shu 1996 与 Borges 2008 已标记为当前实现对应公式，其他来源仍需逐项复现 |
| 真实计算支撑 | 已满足（当前实现范围） | 标量平流、临界点、Burgers、Euler 熵波、Sod；固定 CFL 控制已接入后续运行 |
| 每轮收益估计 | 已满足 | `round_metrics.jsonl`：gain、marginal_gain_per_cost、best objective |
| 每轮完整性估计 | 已满足（开放域语义） | finite prefix coverage、global completeness confidence、saturation fraction |
| 新发现/路线切换 | 已满足 | checkpoint 中 route_cycle 和 route_history |
| checkpoint/resume | 已满足 | `campaign_checkpoint.json`、`--resume`，测试通过 |
| 无限域全局完整遍历 | 不可满足/未声称 | 数学上不存在有限预算证明；`global_complete=false` |
| WENO 空间精度的公平比较 | 部分满足 | 固定 CFL 控制已实现；历史 20000 run 未包含该控制，需新预算重跑 |
| Euler 激波全面验证 | 部分满足 | 已有短时 Sod；尚未覆盖 Shu–Osher、双马赫、特征重构和正性 limiter |

## 当前可支持的结论

在当前实现、场景、目标函数和 20000 预算下，动态搜索找到了一个 Burgers 场景高保真候选：WENO-Z、`epsilon=1e-7`、`p=2`、`CFL=0.04`，目标约为 `-10.529361`。该结果受到时间离散误差影响，固定 CFL 审计已证明低 CFL 会显著改善总误差，因此不能将它直接表述为固定时间离散条件下普遍最优的空间 WENO 格式。

## 当前不能支持的结论

- 无限 WENO 策略空间已经完整遍历；
- 51 篇文献对应的方法都已逐项按原公式实现；
- 某个 WENO 权重族在所有流体问题中普遍最优；
- 当前最优参数已经解决 Euler 激波、低压、多相或复杂网格问题。

## 下一步唯一必要证据

若要继续提高结论强度，需要新的计算预算运行带固定 CFL 控制的 campaign，并加入正式 Euler Shu–Osher、双马赫、正性/熵稳定和逐文献公式复现。无限域的全局完整性仍只能报告为不可证明，不能通过增加有限预算改变这一数学事实。
