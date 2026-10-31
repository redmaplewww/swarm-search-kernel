# Swarm Observatory

本地可视化控制台，专门呈现 `search_domain.swarm.SwarmSearchEngine` 的多轮搜索轨迹：实体移动、共享信息素、前沿候选、桥接提案、证据状态和运行指标都在同一时间轴里可回放。

## 启动

```powershell
python visualizer_server.py
```

打开 <http://127.0.0.1:8765/visualizer/>，点击“由 Codex 运行”可启动一段本地回放。浏览器不执行搜索内核；它只消费事件。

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

如果需要发送带完整空间快照的事件，也可以 POST 到 `http://127.0.0.1:8765/api/ingest`。事件可以附加 `agents`、`nodes`、`regions`、`search_boundary`、`bridge_links`、`pheromone`、`pheromone_routes`、`active_position` 等字段；桥接器会保留这些字段，前端按事件逐帧渲染。`regions` 和 `search_boundary` 使用 0–1 归一化坐标描述多边形边界，并可附带 `vector.evidence`、`vector.novelty` 与 `unknown_boundary`。节点还可以提供 `title`、`content`、`action`、`source`、`status` 和 `evidence_strength`，点击节点后会显示这些工作信息。

