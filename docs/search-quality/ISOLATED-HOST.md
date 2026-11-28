# 独立上下文搜索

搜索运行的权威状态在 `workflow.sqlite3`。查询判断和结果判断分别使用新的 Codex CLI 请求。每次在临时目录启动 `exec --ephemeral --ignore-user-config`，单独读入当前批次的 JSON。后续批次从 SQLite 重建上下文。

宿主工具仍优先执行网页搜索和指定 URL 的阅读。独立 CLI 的实时搜索事件能够给出候选摘要。指定 URL 的读取事件在本机实测只给出页面元数据，完整打开结果由宿主网页工具提供。模型判断请求禁用网页搜索和 shell，使用 Codex 原生登录。

## 运行

使用支持 `tools.mcp__codex_apps__search_service_web_run` 的宿主执行器加载 [批量驱动](../../scripts/run_isolated_host.js)。例如在 Codex 的工具编排环境里执行以下代码。

```javascript
const workdir = "<replace with absolute checkout path>";
let source = await tools.exec_command({
  cmd: "Get-Content -LiteralPath scripts/run_isolated_host.js -Raw",
  workdir,
  yield_time_ms: 10000,
});
let script = source.output;
while (source.session_id != null) {
  source = await tools.write_stdin({ session_id: source.session_id, chars: "" });
  script += source.output;
}
if (source.exit_code !== 0) throw new Error("Could not load the host driver");
const run = eval(script);
text(await run(tools, {
  run: "artifacts/md_fracture_micro_2026-11-09",
  workdir,
  limit: 4,
  model: "gpt-6-luna",
  weekly: { baseline: authorizedBaseline, ceiling: authorizedCeiling, resetsAt },
}));
```

`weekly` 使用本次获授权的周额度基线、绝对上限和对应窗口重置时间。连续模式默认每批四项，批次数无限制。时间片结束后接续原检查点。额度读数失败时重试，可从本机 Codex 读取同一周窗的额度。剩余最后一个百分点时逐项派发和结算。额度读数达到上限时暂停新增调用，已提交的结果仍可本地结算。宿主状态和遍历状态分别写入检查点。获得下一窗口授权后，以同一运行和新的周窗口参数接续。省略 `weekly` 时只执行一次交接，用于独立验收。默认模型请求材料上限为 24 KiB UTF-8，可用 `maxPacketBytes` 覆盖。超过材料上限的批次自动拆分。单项超限会保留原始回执和交接状态。

可选 `tokenBudget` 按该运行中已记录的模型输入与输出累计，在每次模型请求前检查。它是请求间停止阈值，最后一个请求的实际用量可能越过阈值。原生网页检索服务的内部用量由宿主计量，本地只有动作次数。

可选 `model` 为查询规划与结果判断指定 Codex 模型。对应 CLI 参数为 `--model`，请求记录保留该设置。

## 交接和恢复

1. `prepare` 读取 SQLite 的待办。查询判断先落盘，再向工具驱动返回真实检索参数。
2. 驱动调用原生网页工具。每份返回写入独立文件，便于中断后重用。
3. `finish` 分配候选 ID，查找当前候选相关的已知论文和内容证据，构造下一次独立请求。读取核验原始目标 URL 和引文，搜索核验已判断候选是否完整。规范化输出使用现有 v1 合同，校验通过后提交给原运行并继续推进。
4. `publish` 一次生成可视化和报告投影。中途推进写入 SQLite，批量执行的内部循环可以省去整份回放导出。

命令入口为 `python -m search_domain.isolated_host {prepare,finish,publish} <run>`。维护时可用 `--ids` 处理指定的待办，重试前核对已有原始回执和模型判断记录。旧版或其他类型的任务继续通过原宿主交接处理。

每次模型请求的线程标识、输入包字节数、用量和状态写入 `isolated_host/model-usage.jsonl`。可以用 `python -m search_domain.isolated_host usage <run>` 查看累计实际用量。驱动的 `onProgress` 接收启动基线、每批结算和最终检查点的用量。原始网页返回位于 `raw/isolated_*.json`，已保存的判断位于 `isolated_host/judgments/`。正文访问受阻时保留原目标的失败返回。其他入口仍按原有队列身份独立处理。

## 连续前沿与边界复查

连续模式交错派发搜索、复核和邻域展开。每五个检索机会安排两个最近外层、两个内层和一个按队龄补漏。在某类任务暂缺时先处理可达前沿。外层每次最多推进当前步长，选路分数继续使用距离、信息素和占用。已核实身份和原文摘录由执行器接回回执。单项校验失败可由 `reprocess <run> --ids <failed-id>` 创建新动作身份，复用该次真实返回，原工具调用不会重复。

每40次实际入账且去重的外层检索形成一个观测窗口。至少覆盖三个分支、至多新增两篇有用候选、且未增加相关复核证据的窗口计为低收益。三个连续低收益窗口进入边界审核阶段。外层新候选或任一分支新增相关复核可重新打开边界。

边界审核先用 `probe <run> --audit plan.json` 提交独立探查路线。计划的 `probes` 每项提供 `parent_action_id`、`query`、`method`、`rationale` 和引文路线的已复核 `source_url`。`method` 支持 `alternate_query`、`forward_citation`、`backward_citation`。这些路线按常规宿主搜索执行。再用 `certify <run> --audit review.json` 提交覆盖核验。审核包含 `coverage_review`、每分支 `branch_reviews`、`unresolved_high_value` 及探查 `probes`。每项探查需引用实际入账的 `action_id`、事先保存的 `method` 和 `rationale`。内核核对真实探查、分支覆盖和未决队列。覆盖判断需要基于领域证据完成。
