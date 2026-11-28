# WENO 开放域搜索：epoch2 可恢复长程运行

预算上限：20000
实际消耗：4512
剩余预算：15488
停止原因：plateau_after_route_exploration
搜索轮次：141
生成候选：1160
低保真计算：1128
高保真计算：282
文献来源：51

## Epoch 路线

第一轮八路线完成后进入第二轮八路线，第二轮使用新 probe_index 和新边界候选。

## 当前最优

```json
{
  "strategy_id": "Z-eps1e-07-p2-cfl0.040000-burgers-probe200201",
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
  "runtime_seconds": 7.8949333999771625,
  "objective": -10.526333566217055,
  "status": "computed",
  "scenario": "burgers",
  "source_id": ""
}
```

## 完整性

两轮路线均出现平台期，但无限 provider 仍开放；`global_complete=false`，只能证明已生成前缀的计算覆盖。

## 可恢复性

每轮写入 `campaign_checkpoint.json` 和 `round_metrics.jsonl`，可用 `--resume` 继续。
