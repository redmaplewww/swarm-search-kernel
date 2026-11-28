# WENO 20000 预算动态开放域搜索最终报告

预算上限：20000
实际消耗：20000
停止原因：budget_exhausted
搜索轮次：625
生成候选：5032
低保真计算：5000
高保真计算：1250

## 动态搜索路径

从 checkpoint 持续扩展到 route_cycle=77，最终因 20000 预算耗尽停止；期间完成参数、方法族、稳定性、临界点、Burgers、Euler、Sod、激波、正性、熵稳定、文献融合和融合路线。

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

无限 provider 未耗尽，`global_complete=false`。本轮只能证明已生成前缀被计算评估，不能证明无限策略域全局完备。
