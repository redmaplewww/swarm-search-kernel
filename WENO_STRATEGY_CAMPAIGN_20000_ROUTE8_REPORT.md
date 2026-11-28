# WENO 动态开放域策略搜索：八路线版

预算上限：20000
实际消耗：2464
剩余预算：17536
停止原因：plateau_after_route_exploration
生成候选：648
低保真计算：616
高保真计算：154
文献来源数：51

## 路线完成顺序

method_family → stability_axis → scenario_axis → shock_axis → positivity_axis → entropy_axis → literature_fusion → fusion_axis

## 当前最优候选

```json
{
  "strategy_id": "Z-eps1e-07-p2-cfl0.040000-burgers-probe200161",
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
  "runtime_seconds": 8.562929500010796,
  "objective": -10.519653616216802,
  "status": "computed",
  "scenario": "burgers",
  "source_id": ""
}
```

## 完整性判定

八类路线均经历平台期，但无限 provider 仍开放；本轮只证明已生成前缀的计算记录，不能声称无限策略域全局完成。

后续运行已支持逐轮 `round_metrics.jsonl` 和 `campaign_checkpoint.json`，可用 `--resume` 在同一输出目录继续搜索；平台期后的新 epoch 不会复用上一轮边界。
