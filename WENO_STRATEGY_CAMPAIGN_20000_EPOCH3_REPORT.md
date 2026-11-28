# WENO 开放域搜索：epoch3

预算上限：20000
实际消耗：8608
剩余预算：11392
停止原因：plateau_after_route_exploration
搜索轮次：269
生成候选：2184
低保真计算：2152
高保真计算：538
文献来源：51

## 重要变化

从 epoch2 checkpoint 恢复后，将路线周期上限从 16 扩展到 32。epoch3 在 scenario_axis 找到新的高保真改进，目标从约 -10.5263 降至约 -10.52929。

## 当前最优

```json
{
  "strategy_id": "Z-eps1e-07-p2-cfl0.040000-burgers-probe201721",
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
  "runtime_seconds": 7.599212799919769,
  "objective": -10.529290774217644,
  "status": "computed",
  "scenario": "burgers",
  "source_id": ""
}
```

## 完整性

16 个新增路线周期完成后出现平台期，但无限 provider 仍开放，`global_complete=false`。剩余预算可继续用 `--resume`。
