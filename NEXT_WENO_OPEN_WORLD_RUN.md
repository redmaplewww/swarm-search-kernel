# 下一轮 WENO 开放域运行协议

## 启动

```bash
python weno_strategy_campaign.py \
  --budget 20000 \
  --output artifacts/weno_strategy_campaign_20000_epoch2 \
  --resume
```

## 每轮必须保存

- `round_metrics.jsonl`
- `campaign_checkpoint.json`
- 当前路线和 route cycle
- 低保真/高保真计算数
- `gain`
- `marginal_gain_per_cost`
- `finite_prefix_coverage`
- `global_completeness_confidence`
- 固定 `CFL=0.25` 控制结果

## 停止条件

只允许在以下任一条件满足时停止：

1. 预算耗尽；
2. 多个独立路线周期连续达到平台阈值，并且边际收益显著低于阈值。

provider 耗尽、当前候选列表耗尽或某一方法族没有改进，都不能作为无限域全局完成的证据。

## 结论限制

`global_complete` 必须保持 `false`，除非任务从开放域改成明确有限域。历史最优候选必须同时提供固定 CFL 控制，才能讨论空间 WENO 重构收益。
