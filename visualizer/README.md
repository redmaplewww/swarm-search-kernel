# Swarm Observatory

本地可视化控制台，专门呈现 `search_domain.swarm.SwarmSearchEngine` 的多轮搜索轨迹：实体移动、共享信息素、前沿候选、桥接提案、证据状态和运行指标都在同一时间轴里可回放。

## 页面性能

画布按需绘制，暂停时静置，页面进入后台时停用播放定时器。拖动等密集交互合并为最多约每 80 ms 刷新一次，高分屏绘制倍率上限为 1.5。时间轴刻度复用 DOM。

正常加载使用 `view=replay`，重复快照段采用共享引用并通过 gzip 传输。缓存依据回放文件的路径、修改时间和大小更新。完整事件导出在服务端生成，浏览器接收下载流。回放、导入及导出使用完整事件内容。

本轮 511 帧真实数据的页面请求约 2.2 MB，测试浏览器静置 2 秒重绘为 0，JS 堆约 21 MB。复测命令为 `python scripts/check_visualizer_performance.py`，结果在 `artifacts/frontend_performance_2026-11-09/metrics.json`。浏览器总进程内存另计。

## 启动

当前新建 active 工作流采用 traversal，优先加载 `md_fracture_micro_2026-11-09`。创建表单提供研究范围与边界，默认项目范围为金属微观断裂，采样密度 6。参数、宿主回填及验证见 [遍历手册](../docs/search-quality/TRAVERSAL.md)。`/api/control` 支持 parameters、paused、budgets 和 retry_action_id，`/api/campaign` 返回 actions 及逐层遍历指标。

```powershell
python visualizer_server.py
```

打开 [本轮金属微观断裂回放](http://127.0.0.1:8765/visualizer/?run=md_fracture_micro_2026-11-09)。点击方向提议、方向搜索等关键帧，或拖动时间轴。紫色箭头及可展开列表展示范围内的维度组合和个体访问顺序。研究范围持续显示，下方为候选来源、内容判定及文字报告，可导出/导入 JSON 回放。

“创建真实搜索”创建宿主 mailbox 运行；待请求需由宿主 AI 真正执行搜索并回填，然后“恢复检查”。它不会启动演示。合成演示仅由专用按钮开启，并始终标注非研究结果。

完整操作、复核格式、数据语义、成本边界和一键测试见 [测试与展示流程](../docs/search-quality/TESTING-AND-DEMONSTRATION.md)。

## 持久运行接口

- GET `/api/campaigns`：保存运行索引。
- GET `/api/campaign?id=RUN_ID` 返回 summary、config、sources、actions 和导出窗口内的 trace。
- GET `/api/report?id=RUN_ID`：UTF-8 文字报告。
- POST `/api/run` 创建单主题主动搜索，参数包括 goal、agents、epoch_actions、request_budget 和 read_budget。
- POST `/api/advance`：以 run_id 恢复已回填的运行。
- POST `/api/demo`：显式合成演示。

程序直接接入优先使用 `search_domain.telemetry.TraceRecorder`，在会话初始化后 bind，再执行 run。服务只监听本机；不支持多进程并发写同一个 campaign。没有引入前端构建工具或外部字体网络请求。

## 接入真实 Codex 运行

搜索进程中直接把桥接器作为 `event_sink`：

```python
from visualizer_bridge import VisualizerEventBridge

bridge = VisualizerEventBridge()
engine = SwarmSearchEngine(..., event_sink=bridge)
report = engine.run()
```

如果调用方能拿到协调器和账本，可以把它们一起传入，自动补齐实体、节点、桥接边和信息素：

```python
bridge.emit_snapshot(event, coordinator=engine.coordinator, ledger=engine.ledger)
```

自定义事件仍可 POST 到 `http://127.0.0.1:8765/api/ingest`，并经 `/api/events`、`/api/session` 消费；前端点击“连接实时事件桥”接收，标记为来源未验证，演示帧继续标为演示。持久 campaign 从完整事件包加载。节点可提供 `title`、`content`、`action`、`source`、`status` 和 `evidence_strength`。移动或共享事件不会自动标为 verified；语义距离、桥接和科学结论不能从动画推断。

