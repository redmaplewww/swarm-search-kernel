# WENO 结构语法搜索 v2 报告

本轮在通用开放世界搜索内核上运行，WENO 只作为领域适配器。搜索预算为 20 个执行步，未复用上一轮固定四族参数搜索的候选结果。

## 搜索过程

- 初始语法版本：v1
- 首轮结构维度：`indicator={{js,tau}}`、`mapping={identity,rational}`、cutoff、blend、power、CFL
- 第一个结构候选执行后提出 `weno-grammar-v2`
- 第二个 Agent 独立复核并提交提案
- 语法版本：v1 → v2
- v2 新增可生成结构：`tau_mix`、`curvature`、`mapped`
- 总生成结构：44
- 实际高保真评估：20
- 搜索步数：20
- 停止原因：`budget_exhausted`
- 已提交提案：weno-grammar-v2

## 当前最优

```text
结构 ID：S-tau-identity-cut1e-05-blend0.00-p2-cfl0.150-g1-probe1
indicator：tau
mapping：identity
cutoff：1e-05
blend：0.0
power：2
CFL：0.15
语法版本：1
L1(N=160)：1.025927e-10
观测阶：3.499123
L∞(N=160)：1.069882e-09
目标值：-10.408778
```

当前最优仍然是 v1 的 `tau/identity` 结构。这个结果不表示 v2 结构无效，只表示在本轮 20 步、平滑周期 Burgers、当前 CFL 与目标函数下，v2 候选尚未超过 v1 基准。

## v2 结构证据

| indicator | mapping | 最好目标 | 观测阶 |
|---|---|---:|---:|
| tau | identity | -10.054284 | 2.5016 |
| js | identity | -9.994056 | 4.8078 |
| curvature | identity | -9.906098 | 5.5696 |
| curvature | rational | -9.849665 | 5.5335 |
| curvature | rational | -9.781206 | 4.0168 |
| tau | rational | -9.483322 | 1.5548 |
| curvature | identity | -9.353857 | 3.1853 |
| tau | rational | -9.334596 | 1.8935 |
| tau_mix | rational | -9.215070 | 1.9033 |
| tau_mix | rational | -9.207357 | 0.5376 |


## 审计结论

本轮已经证明结构前沿能够改变搜索语法并产生旧搜索器无法生成的候选。提案经过独立 Agent 复核后才提交，`grammar_version` 被写入候选 ID 和结果文件。

本轮仍然是结构搜索的验证性运行，不足以声称发现了普遍更优的 WENO 格式。后续需要固定 CFL 对照、临界点、Euler 熵波、Sod/Shu–Osher 和正性/熵稳定测试，并让语法 provider 继续提出新的模板半径、子模板组合和限制器维度。

结果文件：`artifacts/weno_structure_search_v2_20/weno_structure_search_results.json`
