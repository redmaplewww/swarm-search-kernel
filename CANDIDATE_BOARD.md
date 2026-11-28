# WENO 候选板

| 候选线 | 当前状态 | 证据 | 下一步 |
|---|---|---|---|
| WENO-Z 低 CFL | 当前最优 | `campaign_results.json`，高保真目标约 -7.774 | 在独立方程和固定时间误差条件下复核 |
| TENO5 | 已计算 | TENO5 数值实验通过 | 加入 Euler/间断场景 |
| MZ 映射权重 | 已计算 | 标量平流结果 | 核验公式与文献定义 |
| 参数无限边界 | 开放 | `frontier_probe_strategy` | 继续低保真探索 |
| 场景扩展 | 未完成 | 当前仅参数代理 | 实现 Burgers/Euler/Shu–Osher |
