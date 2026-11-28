# 扩大重复数运行日志（更新）

日期：2026-10-18

## A线扩展批次

### expanded_A_p1
命令：`python -u memory_population_sim.py --campaign A --reps 50 --size 24 --horizon 600 --outdir artifacts/expanded_A_p1 --seed 20261018`
- 9,000 条记录；每条件 50 次；完整结束。

### expanded_A_p2
命令：`python -u memory_population_sim.py --campaign A --reps 50 --size 24 --horizon 600 --outdir artifacts/expanded_A_p2 --seed 20361018`
- 9,000 条记录；每条件 50 次；完整结束。

A线合计：18,000 条，每条件 100 次重复。

## B线扩展批次

### expanded_B_p1
命令：`python -u memory_population_sim.py --campaign B --reps 50 --size 24 --horizon 600 --outdir artifacts/expanded_B_p1 --seed 20461018`
- 4,500 条记录；每条件 50 次；完整结束。

### expanded_B_p2
命令：`python -u memory_population_sim.py --campaign B --reps 50 --size 24 --horizon 600 --outdir artifacts/expanded_B_p2 --seed 20561018`
- 4,500 条记录；每条件 50 次；完整结束。

B线合计：9,000 条，每条件 100 次重复。

## 合并和分析

命令：`python analyze_expanded.py`

输出：[artifacts/expanded_report](artifacts/expanded_report)

- `summary_A_expanded.csv`
- `summary_B_expanded.csv`
- `A_expanded_success_CI.png`
- `B_expanded_persistence_CI.png`
- `REPORT.md`

## 完整性检查

- [x] A线两批均达到预定记录数
- [x] B线两批均达到预定记录数
- [x] A/B 原始 CSV 无缺失值
- [x] 合并脚本通过语法检查
- [x] 95% 重复间区间已生成
- [x] 概率区间已截断到 [0,1]
- [ ] 环境层级随机效应模型
- [ ] 动态环境和随机几何图稳健性
