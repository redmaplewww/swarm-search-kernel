# 搜索内核交接

## 本次交接

目前的真实案例是金属和合金微观断裂，重点是原子与纳米尺度的起裂、扩展及损伤。代码、配置、测试和可视化可以在干净的克隆中运行。既有真实案例的回放及续跑需要对应的本地运行目录。最新检查点仍在外层取样，已有 **5 / 40** 次外层检索入账。[测试与真实搜索结果](validation/2026-11-29.md)

## 环境和验证

需要 Python 3.10 或更高版本。JavaScript 语法检查和宿主驱动回归需要 Node.js。浏览器验收需要 Playwright 和 Chromium。

```powershell
python -m pip install -e . pytest playwright
python -m playwright install chromium
python -m pytest -q
node --check scripts/run_isolated_host.js
node --check visualizer/app.js
node --check visualizer/campaign-ui.js
```

拥有已保存的真实案例后，可运行 `python scripts/validate_search_workflow.py --campaign md_fracture_micro_2026-11-09 --output artifacts/handoff_validation`。全流程包含内核测试、检查点审计、前端验收和日志清单。[测试与算法展示手册](search-quality/TESTING-AND-DEMONSTRATION.md)

## 接手真实运行

1. 从原机器交接整个 `artifacts/md_fracture_micro_2026-11-09/` 运行目录，保留数据库、`host_actions/`、`raw/` 和 `isolated_host/`。迁移前停止写入并用 SQLite 的备份接口保存一致的数据库。需要跨运行记忆时，同时交接其配置指向的本地记忆存储；交接后核对该路径。
2. 用 `python -m search_domain.campaign check <run>` 检查状态。用 `python -m search_domain.campaign pending <run>` 查看宿主待办。用 `python -m search_domain.isolated_host usage <run>` 查看独立模型的累计输入、缓存输入和输出 token。
3. 有额度授权时，从同一检查点接续。用具备原生网页搜索能力的宿主加载 `scripts/run_isolated_host.js`，传入本窗口实际额度基线、授权上限和重置时间。也可按主动工作流手册执行已有待办，保存真实回执后回填并继续推进。
4. 运行 `python -m search_domain.isolated_host publish <run>` 更新摘要、报告和回放。运行 `python visualizer_server.py` 后在浏览器选择运行，依次看宿主状态、边界窗口、Agent 路线及信息素、查询反馈和来源复核。

从空目录启动同一案例的命令如下。这会使用新的运行和计量基线。

```powershell
python -m search_domain.campaign start artifacts/md_fracture_new --config configs/md_fracture_micro.json
python -m search_domain.campaign pending artifacts/md_fracture_new
```

参考 [主动工作流](search-quality/ACTIVE-WORKFLOW.md)、[独立宿主执行](search-quality/ISOLATED-HOST.md)和[宿主搜索协议](search-quality/HOST-SEARCH-PROVIDER.md)。

## 实现入口与接手重点

| 入口 | 职责 |
| --- | --- |
| [workflow.py](../search_domain/workflow.py) 和 [actions.py](../search_domain/actions.py) | SQLite 检查点、动作队列、宿主交接和结果入账 |
| [traversal.py](../search_domain/traversal.py) 和 [traversal_boundary.py](../search_domain/traversal_boundary.py) | 从原点逐层拓展，内外层调度与边界收益审核 |
| [isolated_host.py](../search_domain/isolated_host.py) 和 [宿主驱动](../scripts/run_isolated_host.js) | 独立模型判断、真实回执、模型计量和连续续跑 |
| [memory.py](../search_domain/memory.py) 和 [search_decisions.py](../search_domain/search_decisions.py) | 跨运行记忆、原页验证前后的候选归并与查重 |
| [观察台](../visualizer/README.md) | 同一检查点的来源、路径、信息素、调度依据和回放 |

- 真实检索默认优先宿主内置搜索。直接 Bing 路由需要显式启用。宿主分别保留实际搜索输入、原始返回和模型判断。摘要只支持发现候选，来源复核关联实际读取的 URL。
- 每批四项是交接粒度。连续驱动跨时间片自动推进。最后一个百分点改为逐项派发，每次调用前读取额度。达到授权上限时保存检查点并暂停新调用。已提交的响应可以本地结算。
- 边界窗口由 40 次实际入账且去重的外层检索组成。需要三个连续低收益窗口，并完成替代表述和前后向引文的独立探查、分支覆盖审核，才能标记 `boundary_yield_verified`。可视化覆盖率的分母是已发现的搜索图。
- 目前样本显示外层推进慢，单位查询的模型成本仍高。对照测试应分开统计真实查询数、独立论文数、原页证据、外层样本和独立模型用量。单条判断失败可以保留原回执，用新动作标识重新处理。[遍历实现与检验](search-quality/TRAVERSAL.md)
