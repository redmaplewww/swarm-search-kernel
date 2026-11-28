# WENO 动态开放域 campaign：文献来源 + Euler/Burgers/Sod

预算上限：20000
实际消耗：1440
剩余预算：18560
停止原因：plateau_after_route_exploration
文献来源数：51
生成候选：392
低保真计算：360
高保真计算：90

## 动态路线

参数边界 → 文献方法族 → 稳定性轴 → 临界点/Burgers/Euler/Sod 场景 → 融合轴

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
  "runtime_seconds": 8.617095800000243,
  "objective": -10.519111982217128,
  "status": "computed",
  "scenario": "burgers",
  "source_id": ""
}
```

## 完整性判定

开放 provider 未耗尽；本轮只证明已生成前缀的计算记录。无限策略域仍不可能由有限预算证明全局完备。
