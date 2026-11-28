# WENO 动态开放域搜索：64 路线周期

预算上限：20000
实际消耗：16800
剩余预算：3200
停止原因：plateau_after_route_exploration
搜索轮次：525
生成候选：4232
低保真计算：4200
高保真计算：1050

## 结果

从 checkpoint 持续扩展到 64 个路线周期；在 route_cycle=50 的 scenario_axis 发现新的高保真目标约 -10.529361。

## 当前最优

```json
{
  "strategy_id": "Z-eps1e-07-p2-cfl0.040000-burgers-probe203281",
  "family": "Z",
  "epsilon": 1e-07,
  "power": 2,
  "cfl": 0.04,
  "l1_n40": 3.303082724247231e-08,
  "l1_n80": 8.572984626017965e-10,
  "l1_n160": 2.4785016053407993e-11,
  "observed_order": 5.2678717353018865,
  "linf_n160": 6.640238359167938e-11,
  "square_overshoot": 3.30021404117975e-05,
  "square_undershoot": 3.300214041189976e-05,
  "runtime_seconds": 7.592152300057933,
  "objective": -10.529361391216353,
  "status": "computed",
  "scenario": "burgers",
  "source_id": ""
}
```

## 完整性

64 个周期后出现严重平台期，但无限 provider 仍开放，`global_complete=false`。剩余预算可继续 `--resume`。
