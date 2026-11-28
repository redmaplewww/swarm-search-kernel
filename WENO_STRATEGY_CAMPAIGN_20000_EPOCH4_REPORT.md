# WENO 开放域搜索：epoch4 / 48 路线周期

预算上限：20000
实际消耗：12704
剩余预算：7296
停止原因：plateau_after_route_exploration
搜索轮次：397
生成候选：3208
低保真计算：3176
高保真计算：794

## 搜索证据

通过 checkpoint 从前序 epoch 继续，将路线周期上限扩展到 48。共完成 48 个路线周期、397 轮动态搜索，并在 scenario_axis 找到约 -10.52929 的新高保真前沿。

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

48 个路线周期均出现严重边际收益下降，但无限 provider 仍开放；`global_complete=false`，当前只证明已生成前缀。剩余预算可继续 `--resume`。
