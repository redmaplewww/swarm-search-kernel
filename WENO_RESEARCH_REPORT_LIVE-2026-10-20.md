
## 2026-10-21 预算提升结果

无界模式预算从上一轮有效 200 步提升到 1200 步，配置为 `max_steps=1200`、`max_rounds=300`、4 个 Agent。由于每轮最多执行 4 个 Agent 动作，理论容量正好为 `4×300=1200`。本轮消耗了全部 1200 步和 300 轮：260 条目录候选全部验证，新增 945 个未知边界探针，其中 940 个因未产生新证据而进入 blocked，剩余 5 条 frontier。停止原因为 `budget_exhausted`，不是 `frontier_exhausted`。

预算明细见 `artifacts/weno_research_live_2026-10-20-expanded/swarm_open_world_budget1200/budget_manifest.json`。