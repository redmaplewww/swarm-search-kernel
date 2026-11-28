import json
from pathlib import Path
p=Path('artifacts/weno_structure_search_v2_20/weno_structure_search_results.json')
d=json.loads(p.read_text(encoding='utf-8'))
sel=d['selected']; rep=d['report']; rows=d['ranking']
new=[x for x in rows if x['grammar_version']>=2]
out=Path('WENO_STRUCTURE_SEARCH_V2_REPORT.md')
text=f'''# WENO 结构语法搜索 v2 报告

本轮在通用开放世界搜索内核上运行，WENO 只作为领域适配器。搜索预算为 20 个执行步，未复用上一轮固定四族参数搜索的候选结果。

## 搜索过程

- 初始语法版本：v1
- 首轮结构维度：`indicator={{{{js,tau}}}}`、`mapping={{identity,rational}}`、cutoff、blend、power、CFL
- 第一个结构候选执行后提出 `weno-grammar-v2`
- 第二个 Agent 独立复核并提交提案
- 语法版本：v1 → v2
- v2 新增可生成结构：`tau_mix`、`curvature`、`mapped`
- 总生成结构：{d['structure_count']}
- 实际高保真评估：{d['evaluated_count']}
- 搜索步数：{rep['steps']}
- 停止原因：`{rep['stop_reason']}`
- 已提交提案：{', '.join(rep['committed_proposals'])}

## 当前最优

```text
结构 ID：{sel['structure_id']}
indicator：{sel['indicator']}
mapping：{sel['mapping']}
cutoff：{sel['cutoff']}
blend：{sel['blend']}
power：{sel['power']}
CFL：{sel['cfl']}
语法版本：{sel['grammar_version']}
L1(N=160)：{sel['l1_n160']:.6e}
观测阶：{sel['observed_order']:.6f}
L∞(N=160)：{sel['linf_n160']:.6e}
目标值：{sel['objective']:.6f}
```

当前最优仍然是 v1 的 `tau/identity` 结构。这个结果不表示 v2 结构无效，只表示在本轮 20 步、平滑周期 Burgers、当前 CFL 与目标函数下，v2 候选尚未超过 v1 基准。

## v2 结构证据

| indicator | mapping | 最好目标 | 观测阶 |
|---|---|---:|---:|
'''
for x in sorted(new,key=lambda z:z['objective'])[:10]:
    text += f"| {x['indicator']} | {x['mapping']} | {x['objective']:.6f} | {x['observed_order']:.4f} |\n"
text += '''

## 审计结论

本轮已经证明结构前沿能够改变搜索语法并产生旧搜索器无法生成的候选。提案经过独立 Agent 复核后才提交，`grammar_version` 被写入候选 ID 和结果文件。

本轮仍然是结构搜索的验证性运行，不足以声称发现了普遍更优的 WENO 格式。后续需要固定 CFL 对照、临界点、Euler 熵波、Sod/Shu–Osher 和正性/熵稳定测试，并让语法 provider 继续提出新的模板半径、子模板组合和限制器维度。

结果文件：`artifacts/weno_structure_search_v2_20/weno_structure_search_results.json`
'''
out.write_text(text,encoding='utf-8'); print(out)
