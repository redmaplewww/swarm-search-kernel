# 双主线实验运行日志

日期：2026-10-18

## 代码和环境

- Python：3.11.4
- NumPy：1.25.0
- pandas：2.1.2
- matplotlib：3.7.1
- 主程序：[memory_population_sim.py](memory_population_sim.py)
- 分析程序：[analyze_results.py](analyze_results.py)

## 验证运行

命令：`python -m py_compile memory_population_sim.py`

命令：`python memory_population_sim.py --campaign both --reps 2 --size 20 --horizon 100 --outdir artifacts/smoke`

结果：A/B 均完成，生成 raw CSV、summary CSV 和 overview 图；该运行只验证执行路径，不作科学结论。

## A2 正式扫描

命令：`python -u memory_population_sim.py --campaign A --reps 10 --size 24 --horizon 600 --outdir artifacts/main_A2`

配置：
- 障碍密度：0.15、0.30、0.45
- 陷阱比例：0、0.20、0.40
- 初始个体数：1、4、16、64
- 记忆：M0、M1、M4、M16、MM
- 每个条件 10 个重复

记录数：1,800。

关键修正：单次陷阱致死率从 0.35 降到 0.02，避免高陷阱密度下所有条件立即饱和为零成功率。

## B3 正式扫描

命令：`python -u memory_population_sim.py --campaign B --reps 10 --size 24 --horizon 600 --outdir artifacts/main_B3`

配置：
- 障碍密度：0.15、0.30、0.45
- 初始个体数：1、16、64
- 记忆：M0、M1、M4、M16、MM
- 记忆成本：0、0.02
- 资源点：12 个
- 每个条件 10 个重复

记录数：900。

关键修正：资源点从 4 个增加到 12 个，以避免所有条件因能量预算不足而确定性灭绝。该修正改变了生态压力参数，B2 不与 B3 混合解释。

## 结果分析

命令：`python analyze_results.py`

输出目录：[artifacts/final_report](artifacts/final_report)

包含：
- `REPORT.md`
- `summary_A.csv`
- `summary_B.csv`
- `A_success_curves.png`
- `B_persistence_curves.png`
- 精选条件 CSV

## 验证状态

- [x] 两个程序通过语法检查
- [x] 烟雾测试完成
- [x] A2 原始记录完整且无缺失值
- [x] B3 原始记录完整且无缺失值
- [x] 图表已生成并完成视觉检查
- [x] 报告中的数字来自 A2/B3 原始 CSV 汇总
- [ ] 200—1000 重复的正式统计
- [ ] 分层逻辑回归和生存模型
- [ ] G3 共享轨迹场
- [ ] 随机几何图和动态障碍稳健性

## 当前状态

当前结果是可复现的第一轮计算证据。它支持继续扩大实验，但不足以宣称普适规律。下一步应先扩充重复数和环境生成器，再进行正式效应量和置信区间估计。

## 扩展扫描

扩展运行日志见 [RUN_LOG_EXPANDED.md](RUN_LOG_EXPANDED.md)，合并报告见 [artifacts/expanded_report/REPORT.md](artifacts/expanded_report/REPORT.md)。A线 18,000 条、B线 9,000 条，均为每条件 100 次重复。
