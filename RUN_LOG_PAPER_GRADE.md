# 论文级实验运行总日志

日期：2026-10-20

## 完成的运行

| 实验 | 记录数 | 环境层级 | 状态 |
|---|---:|---|---|
| A/B 扩展扫描 | 27,000 | 每条件 100 次独立环境重复 | 完成 |
| 配对 A | 8,640 | 60 环境 × 4 个体随机重复 | 完成 |
| 配对 B | 2,880 | 60 环境 × 4 个体随机重复 | 完成 |
| G0/G3 动态消融 | 3,840 | 60 环境 × 4 个体随机重复 | 完成 |
| A 边界高重复 | 3,600 | 200 环境 × 2 个体随机重复 | 完成 |
| B 边界高重复 | 2,400 | 200 环境 × 2 个体随机重复 | 完成 |

合计：48,360 条原始记录。

## 关键命令

- `python -u paper_grade_campaign.py --campaign A --env-reps 60 --agent-reps 4 --size 24 --horizon 600 --outdir artifacts/paper_A_paired --seed 20261020`
- `python -u paper_grade_campaign.py --campaign B --env-reps 60 --agent-reps 4 --size 24 --horizon 600 --outdir artifacts/paper_B_paired --seed 20261021`
- `python -u paper_grade_special.py --env-reps 60 --agent-reps 4 --size 24 --horizon 600 --outdir artifacts/paper_special --seed 20261022`
- `python -u paper_grade_boundary.py --campaign A --env-reps 200 --agent-reps 2 --size 24 --horizon 600 --outdir artifacts/boundary_A --seed 20261023`
- `python -u paper_grade_boundary.py --campaign B --env-reps 200 --agent-reps 2 --size 24 --horizon 600 --outdir artifacts/boundary_B --seed 20261024`

## 分析命令

- `python analyze_expanded.py`
- `python analyze_paired.py`
- `python analyze_special.py`
- `python analyze_boundary.py`

## 验证

- [x] 所有新增 Python 文件通过 py_compile
- [x] 所有新增实验通过烟雾测试或正式记录数检查
- [x] 所有正式 CSV 无缺失值
- [x] 环境内重复和环境间重复均被保留
- [x] 配对分析使用环境层级 bootstrap
- [x] G3、动态障碍和第二种环境生成器实际运行
- [x] 高重复边界条件达到 200 个环境
- [ ] 连续空间/随机几何图
- [ ] 500–1,000 环境临界 Pareto 扫描
- [ ] 分层逻辑回归和时间到事件模型
- [ ] 独立复现运行

## 环境簇效应模型

命令：`python fit_cluster_models.py`

- A线：2,160 个环境簇
- B线：720 个环境簇
- 每个模型 500 次环境簇 bootstrap
- B线固定陷阱比例和记忆集合，常数设计列已删除

输出：[artifacts/cluster_models](artifacts/cluster_models)

## 独立复现审计

使用边界实验保存的 `env_seed` 和 `run_seed`，对 A线 M0/N=4 与 B线 M16/N=16 各重算一条原始记录。位置、成功数、首达时间、陷阱访问、最终种群、出生、死亡、最大种群和增长率均逐项一致。

状态：通过。

## 第三环境生成器

- `paper_grade_boundary.py --style walls` 完成 A线 1,800 条、B线 1,200 条记录。
- 输出：`artifacts/walls_A`、`artifacts/walls_B`、`artifacts/walls_report`。
- 每个关键条件 100 个环境、每环境 2 个随机重复。
- 结果方向与 Bernoulli 和 spatial-block 环境一致。

累计记录数（含 walls）：51,360。


## 时间到事件模型

- `survival_analysis.py` 完成 Kaplan–Meier/RMST 环境层级 bootstrap。
- 输出：`artifacts/survival_report`。
- 每个关键条件 1,000 次环境 bootstrap。
