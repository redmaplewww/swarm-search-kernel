# 可重复的搜索测试与算法展示

本轮新建运行采用 active/traversal。当前遍历操作、参数控制和测试以 [遍历手册](TRAVERSAL.md) 为准。加载 `md_fracture_traversal_2026-11-09` 检查从原点展开的过程。research 历史运行见 [主动工作流手册](ACTIVE-WORKFLOW.md)。下文保留早期 discovery 工作流说明。

本流程对应 REQ-001 / WP-7。真实检索、离线回归与合成演示分别标识。默认先用宿主 AI 内置搜索；不调用直接 Bing HTML 路由，不自动购买搜索 API。

## 日常检查

从项目根目录执行：

```powershell
python visualizer_server.py
```

打开 [搜索轨迹控制台](http://127.0.0.1:8765/visualizer/)。加载 `md_fracture_host_campaign_2026-11-01`：

1. 先看最终运行摘要、停止原因和待宿主请求。
2. 点击“起点”“宿主等待”“首次入账”“内容复核”“最终”跳到真实关键帧；播放、逐步按钮和时间轴支持定位。
3. 点击图节点查看当时来源、主题复核、信息素；点击程序个体查看角色、能量和局部记忆。右栏可滚动。
4. 左栏显示当前事件预算和路由权重；下方“当前事件原始数据”可检查字段。
5. 最终来源表支持标题、查询、结论搜索和相关/排除/不确定/待读取筛选。展开摘录查看原始阅读记录路径。
6. 展开查询记录检查首轮与宿主追加查询，打开或展开文字报告；导出 JSON 后可离线导入回放。

导入包显示“来源未验证”，即使包内自称 real 也不自动取得本地真实运行身份。合成演示必须点击专用按钮；不生成研究报告。切回真实运行时关闭演示事件流。

原有 event_sink/POST ingest 工作流可以点击“连接实时事件桥”，先加载 session 再通过 SSE 接收后续事件；外部输入显示来源未验证，合成事件仍保留演示标记。该模式没有 campaign 的来源表和文字报告，切回保存运行即可恢复完整检查入口。

## 标准研究流程

```mermaid
flowchart LR
  A[配置目标/方向/预算] --> B[start: 请求与检查点]
  B --> C[宿主执行真实搜索并保存原始返回]
  C --> D[mailbox 回填]
  D --> E[advance: 调度/去重/入账/事件]
  E -->|有后续查询| C
  E --> F[宿主打开关键来源并保存阅读记录]
  F --> G[reviews: 摘录/判定/研究实体]
  G --> H[advance: 主题证据与记忆]
  H --> I[check: 账本/快照/报告一致性]
  I --> J[前端回放与文字检查]
```

新运行使用空目录，不能覆盖旧运行：

```powershell
python -m search_domain.campaign start artifacts/my_host_campaign --config configs/md_fracture_campaign.json
python -m search_domain.campaign pending artifacts/my_host_campaign
```

多方向配置示例为 `configs/md_fracture_campaign.json`。浏览器“创建真实搜索”入口为单主题路线，只应用目标、程序个体数、轮次和查询预算；不会偷偷运行随机演示。其他算法参数通过通用内核配置，本页面不提供无效开关。

待处理状态 `host_search_pending` 是交接点：宿主读取请求，用真正可用的内置搜索执行原查询，将原始返回保存在运行目录 `raw/`，标准化最多 `max_results` 个结果。每项包含真实 `title`、`url`、`snippet`。追加查询应来自已读结果或已发现缺口，记录理由和父查询，不能捏造搜索结果。

```python
import json
from pathlib import Path
from search_domain.host_provider import HostSearchMailbox

request_file = Path("artifacts/my_host_campaign/host-mechanisms/provider_host_search/mailbox/requests/REQUEST_ID.json")
request = json.loads(request_file.read_text(encoding="utf-8"))
# response.json 必须由本次真实宿主返回归一化而来。
response = json.loads(Path("artifacts/my_host_campaign/raw/response.json").read_text(encoding="utf-8"))
HostSearchMailbox(request_file.parent.parent).submit(request["request_id"], response)
```

回填后在原目录恢复，不重开预算：

```powershell
python -m search_domain.campaign advance artifacts/my_host_campaign
python -m search_domain.campaign pending artifacts/my_host_campaign
```

`additional_queries` 保存宿主真实规划的后续问题；新请求 ID、游标和已见 URL 自动持久化。等待不计请求、错误或已耗尽；处理批次才计逻辑查询预算。所有方向的当前查询完成即停止，不为花完预算而自动制造扩搜。

## 内容判定

读取重要来源，保存宿主 `open` 的完整工具返回 JSON。`reviews.json` 以标准化 URL 为键：

```json
{
  "https://example.org/paper": {
    "decision": "relevant",
    "evidence_level": "abstract",
    "facets": ["mechanisms"],
    "rationale": "为何相关、读到什么级别、有哪些适用限制",
    "source_excerpt": "来源中实际存在的短摘录",
    "read_ref": "raw/read-paper.json",
    "work_id": "doi:已确认的真实DOI",
    "claims": ["有来源支撑的简短结论"]
  }
}
```

`source_excerpt` 至少 25 个字符，并遵守来源引用限制；程序检查其存在于保存的阅读返回中。`read_ref` 必须位于本运行目录内且关联该 URL 的 open 返回，搜索摘要不能替代阅读。主题方向必须属于配置的 facet。

判定支持 `relevant / irrelevant / uncertain`。相关证据级别支持 `abstract / full_text / technical_document`；排除或不确定项也可用 `page_summary / access_blocked`，后两者不能产生已核验主题证据。`full_text` 表示读到了正文相关段落，不等于全文逐句精读。`work_id` 只填已核实标识；同一论文的摘要、预印本和出版入口用同一个实体标识，不能增加独立支持数。

```powershell
python -m search_domain.campaign advance artifacts/my_host_campaign
python -m search_domain.campaign check artifacts/my_host_campaign
```

已应用判定保持不可变。若判断需要改写，建立新运行版本保留原始证据和变更原因；不要在已应用账本上静默覆盖结论。尚未应用或被修改的判定不会进入最终来源/文字导出，检查会报错。批量输入先整体校验，再应用。

摘录检查只能验证记录的关联与一致性；无法证明输入未被伪造，也不能代替领域专家或数值复现。此次宿主内容判断不称为独立专家同行评审。

相关项采用 0.85 的固定证据分值接入现有阈值机制，该数值不是统计校准后的正确概率。没有在本轮增加额外模型打分调用。

## 文件契约与计数

| 文件 | 作用 |
|---|---|
| campaign.json / plan.json | 研究路线配置与内核请求 |
| raw/ | 原始宿主搜索、打开页面返回及标准化响应 |
| */provider_host_search/mailbox/ | 待执行请求及已回填响应 |
| */provider_host_search/batches/ | 已处理查询、响应、入账来源和追加查询 |
| reviews.json / applied_reviews.json | 内容判定输入与已应用摘要 |
| ledger.json / coordinator.json | 证据、候选、义务、Agent、游标及累计预算 |
| events.jsonl / trace.json | 单调 seq 事件及完整状态快照；schema_version=2 |
| sources.json / summary.json / report.md | 同一账本派生的来源表、指标、文字结果 |
| audit.json | 一致性检查与错误 |

区分五种分母：标准化回填条目、入账召回路径、唯一 URL、候选签名、已识别研究/资源实体。同路线重复 URL 在候选入账前过滤；跨路线命中保留路径。内核相同标题/动作等签名可能合并候选，所以图节点数可能少于 URL 数，来源表保留全部 URL。复核该类入口时显式附加 alias 事件，不把入口数当论文数。

`coverage` 是配置义务已有证据的比例，不是全网召回率或综述完成度。`unknown_boundary` 是内核启发值，可能在义务覆盖 100% 时仍为 100%。坐标只是稳定布局，不是语义距离；路径线是程序个体实际访问顺序，不是论文间科学因果关系。能量是内核成本状态，不代表 token、真实算力或宿主剩余额度。

`seq` 跨恢复连续；`round` 与内核 `step` 为当前执行段计数，可能重新开始。内容判定的 checkpoint step 计已记录候选观察；不要把它当查询次数。提案复核预算 `reviews_used` 与来源内容判定 `content_reviews` 分开统计。

## 成本与运行边界

查询预算只约束候选发现，宿主打开网页另记原始调用；付费第三方 API 成本为零不等于总成本为零。`context_tokens` 是交接提示，当前宿主搜索工具没有相应硬限或实际 token 返回。`max_results` 限制回填候选数，不保证宿主工具仅返回这些条目。模型/宿主搜索 token、费用均记未知，不宣称节省了固定比例成本。

独立 Python 进程或浏览器无法自行调用 Codex 私有工具，需要宿主真实执行并回填。这里避免的是直接 Bing Provider；宿主服务后端采用哪些索引并未公开到本运行，不能据此宣称其底层绝不使用 Bing。

服务仅监听 127.0.0.1，供本地单人使用。campaign 修改串行执行；不要从多个进程同时写一个运行目录。事件保存完整快照，长期大规模检索可能需要快照压缩与留存策略，本轮未承诺无界规模性能。

## 固化测试门禁

安装开发依赖和 Chromium（只需一次）：

```powershell
python -m pip install pytest playwright
python -m playwright install chromium
```

全套检查：

```powershell
python scripts/validate_search_workflow.py
```

依次执行完整 pytest、真实运行一致性审计、JavaScript 语法、Python 编译、浏览器验收和 diff whitespace 检查。日志、截图和 SHA-256 清单写入 `artifacts/campaign_development_2026-11-01/validation/`。可用 `--output` 指定新的留档目录。

日常受影响回归与独立浏览器检查：

```powershell
python scripts/validate_search_workflow.py --quick --output artifacts/my_validation
python scripts/check_observatory.py
python -m search_domain.campaign check artifacts/md_fracture_host_campaign_2026-11-01
```

`--quick` 不算全量回归。浏览器脚本默认用空闲端口临时启动服务；也可指定 `--url http://127.0.0.1:8765/visualizer/`。无需重做真实网络搜索，测试使用离线夹具及保存的实际运行证据。合成夹具只证明机制行为，不代表检索质量；真实研究产物则保留原始工具链。

交接检查应按“摘要 → 关键帧 → 一条相关来源 → 一条排除/受阻来源 → 查询与扩展 → 文字报告 → audit → 测试日志”顺序执行。零桥接或零提案如实显示；通用机制是否正确由既有桥接/提案/语法更新测试验证，不往研究动画里填充它们。
