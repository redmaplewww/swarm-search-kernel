# WENO 开放域策略搜索：场景前沿版

预算上限：20000
实际消耗：1280
停止原因：plateau_after_route_exploration
生成候选：352
低保真计算：320
高保真计算：80
全局完整性：False

## 动态路线

参数边界 → 方法族 → 稳定性轴 → 临界点场景 → 融合轴

## 当前最优
```json
{
  "strategy_id": "Z-eps1e-06-p2-cfl0.110000-probe300301",
  "family": "Z",
  "epsilon": 1e-06,
  "power": 2,
  "cfl": 0.11,
  "l1_n40": 7.202219531743382e-06,
  "l1_n80": 3.0643335045986086e-07,
  "l1_n160": 1.9654580132562673e-08,
  "observed_order": 4.5547963495357475,
  "linf_n160": 3.0867244427135176e-08,
  "square_overshoot": 0.00011571031506574236,
  "square_undershoot": 0.00011571031506661481,
  "runtime_seconds": 13.21596399997361,
  "objective": -7.572525389241949,
  "status": "computed",
  "scenario": "sine"
}
```

## 诚实完整性判定

本轮只证明 provider 已生成前缀中的计算记录，开放边界仍存在，不能宣称全局策略空间完整。
