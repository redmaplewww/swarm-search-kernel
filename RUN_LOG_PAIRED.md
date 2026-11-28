# 论文级配对环境实验运行日志

日期：2026-10-20

## A线

命令：`python -u paper_grade_campaign.py --campaign A --env-reps 60 --agent-reps 4 --size 24 --horizon 600 --outdir artifacts/paper_A_paired --seed 20261020`

- 条件数：36
- 环境数/条件：60
- 个体随机重复/环境：4
- 总记录：8,640
- 环境类型：Bernoulli、spatial-block
- 状态：完成

## B线

命令：`python -u paper_grade_campaign.py --campaign B --env-reps 60 --agent-reps 4 --size 24 --horizon 600 --outdir artifacts/paper_B_paired --seed 20261021`

- 条件数：12
- 环境数/条件：60
- 个体随机重复/环境：4
- 总记录：2,880
- 环境类型：Bernoulli、spatial-block
- 状态：完成

## 分析

命令：`python analyze_paired.py`

输出目录：[artifacts/paired_report](artifacts/paired_report)

- `summary_A_hierarchical.csv`
- `summary_B_hierarchical.csv`
- `A_environment_robustness.png`
- `B_environment_robustness.png`
- `REPORT.md`

分析方法：每个环境内先对 4 个个体随机重复求均值，再对 60 个环境进行 2,000 次 bootstrap；同时计算环境间方差、环境内方差和 ICC。

## 完整性检查

- [x] 两个配对实验通过语法检查和烟雾测试
- [x] A/B 原始数据记录数正确
- [x] A/B 原始数据无缺失值
- [x] 两种环境生成器均实际运行
- [x] 环境层级 bootstrap 完成
- [x] 环境稳健性图完成并检查
- [ ] 动态障碍
- [ ] G3 共享轨迹场
- [ ] 临界边界扩展到每条件 200–1,000 个环境
