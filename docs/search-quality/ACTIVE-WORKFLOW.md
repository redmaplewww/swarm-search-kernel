# 主动搜索工作流与检查方法

2026-11-09 本轮简化后，新建 active campaign 默认使用 traversal 策略。当前操作以 [原点外扩遍历手册](TRAVERSAL.md) 为准。下文适用于 research 历史运行，实现范围见 [链路补全工程记录](../project-development/packages/REQ-001/v1/CHAIN-COMPLETION.md)。

## 操作入口

```powershell
python visualizer_server.py
```

打开 [搜索控制台](http://127.0.0.1:8765/visualizer/)，加载 `md_fracture_active_2026-11-09`。先查看最终摘要，再依次点击内容复核、扩域生效、评估生效和最终关键帧。下方可筛选失败、待续和已完成动作，查看提案、来源关系、内容摘录及报告。

时间轴中的能力、结论与节点反映当时状态。动作队列和来源表展示最终投影。域轮廓用于布局分组，来源关系保留类型和出处，图节点合并时仍可在来源表检查所有 URL。

暂停会保存控制状态。继续推进消费已回填响应并产生新的宿主任务。更新额度设置累计上限，例如阅读已用 8 次时，将上限改为 12 会提供 4 次新增额度。失败动作可以创建独立重试，旧回执仍保留。

导入 JSON 显示来源未验证，并禁用服务端控制。schema 3 导出保留事件、摘要、来源、动作和文字报告。真实运行、离线夹具、合成演示分别标识。

## 完整执行链路

```mermaid
flowchart TD
    A[持久动作队列] --> B[类型配额与候选评分]
    B --> C[宿主搜索或打开来源]
    C --> D[保存原始返回并回填]
    D --> E[事务提交与证据修订]
    E --> F[结论与挑战]
    E --> G[来源链接与引用待办]
    E --> H[新域或能力提案]
    H --> I[另一程序个体与独立来源复核]
    I --> J[受信工厂激活]
    J --> K[实际查询或重新评估]
    K --> L[能力效果检查]
    F --> A
    G --> A
    L --> A
    A --> M[对象前沿暂歇时元层规划]
    M --> A
    E --> N[同源回放与文字报告]
```

每四次选择保留一次最早合格动作服务，其余选择兼顾工作类型和评分。有限前序队列中的低分任务因此能前进，前提是相应预算可用、调用能返回。内核候选选择也加入每四次一次的年龄服务。

元层规划可生成查询、能力提案和带理由的优先级调整。新域继承搜索入口并取得专用查询。语法更新重建已注册的动态 Provider 和 evaluator，保存版本与旧游标，实际生成不同上下文的查询。新 evaluator 使用缓存阅读结果重新判定，支持撤销旧证据并保留历史观察。桥接须经独立执行核验后才改变连通关系。

## 创建与接续

```powershell
python -m search_domain.campaign start artifacts/my_active_run --config configs/md_fracture_active.json
python -m search_domain.campaign pending artifacts/my_active_run
python -m search_domain.campaign advance artifacts/my_active_run
python -m search_domain.campaign check artifacts/my_active_run
```

`pending` 返回 `host-action-v1` 请求及各自的 `response_contract`。宿主读取请求文件，使用真实工具执行，再提交对应响应。每项响应须保存实际工具返回到运行目录，搜索带 `raw_ref`，阅读带 `read_ref`、URL 和能在该原始记录中核对的短摘录。

```powershell
python -m search_domain.campaign submit artifacts/my_active_run --action-id REQUEST_ID --response response.json
python -m search_domain.campaign advance artifacts/my_active_run
```

`REQUEST_ID` 替换为实际 24 位请求标识。提交完成后重复 pending、执行宿主动作、submit 和 advance，直到预算、平台期、暂停或时间片条件触发。宿主自动化驱动可调用 `search_domain.workflow.advance(directory, host=callback)`，回调收到相同请求并返回响应对象。

| 动作 | 宿主职责 |
|---|---|
| search | 执行实际搜索，返回 title、url、snippet，保留原始返回，可追加有依据的查询与续接令牌 |
| read | 打开目标 URL，返回 review、出链、discoveries，访问受阻如实登记 |
| plan | 根据已读来源、域、结论与队列生成下一步及理由，可明确暂无新方向 |
| challenge | 搜索或阅读独立来源，给出 support、oppose 或 inconclusive，支持和反对须有保存的阅读证据 |
| review_proposal | 判断提案并引用另一来源组的实际阅读，批准和拒绝均保留理由 |
| verify_bridge | 核对至少两个已读独立研究组的证据，确认连接是否成立 |
| evaluate | 内部动作，运行已注册 evaluator，消费缓存阅读 |

提案类型支持新域、完整语法、维度、算子、候选 Provider、evaluator 和桥接。`host-query-template` 使用声明式查询模板，`content-policy` 使用证据级别和必需词等内容条件。宿主提供认知判断，内核验证契约、证据引用、作用范围、状态变化和实际效果。

```powershell
python -m search_domain.campaign pause artifacts/my_active_run
python -m search_domain.campaign resume artifacts/my_active_run
python -m search_domain.campaign budget artifacts/my_active_run --budgets budgets.json
python -m search_domain.campaign retry artifacts/my_active_run --action-id FAILED_ACTION_ID
python -m search_domain.campaign history artifacts/my_active_run > full-history.json
```

预算文件内容示例为 `{"read_budget":12,"tool_budget":40}`。重试默认同一根动作最多 3 次，重试本身仍受累计预算约束。执行恢复前修复造成失败的输入，新的阅读应使用新的真实回执。

旧配置缺少 mode 时保留原 discovery 流程。可复制旧运行并接管未读前沿，源目录保留。

```powershell
python -m search_domain.campaign activate artifacts/md_fracture_host_campaign_2026-11-01 --target artifacts/legacy_active_copy
```

接管带入历史搜索与阅读用量，新的 `actions_used` 从 0 开始，`imported_usage` 单列历史。复制失败时保留源目录，目标目录可能含未完成副本，重新使用新的空目标目录。

## 状态、预算与持久化

| 状态 | 含义 |
|---|---|
| pending | 已登记，等待调度 |
| waiting_external | 已向宿主发出请求，预占额度 |
| deferred | 当前额度不足，保留至追加预算 |
| completed | 已验证响应并提交状态 |
| failed | 本次执行失败，已保存错误及计量 |

search、read、plan、challenge、review_proposal 分别累计。verify_bridge 单独使用 review_budget 作为上限，evaluate 内部上限为 10000。总 tool_budget 按宿主报告的工具调用计量。缺失用量时保守登记，每项 1 次，challenge 2 次。

宿主等待不消耗实际执行额度。在途请求预占预算，回填后按真实报告结算。用户降低上限时，已取得的回填仍处理并记录实际调用。宿主超出请求调用数或累计总额时显式告警。该机制依赖宿主遵守请求上限，私有工具的费用与 token 未暴露时保留未知。

`max_results`、`max_context_tokens` 是宿主交接请求约束。返回的额外结果与查询持久保留。显式查询数量上限会报告截断，默认移除 64 条查询上限。

SQLite 是 active 模式的权威状态，启用事务、WAL、FULL 同步和进程级单写锁。plan、ledger、coordinator、reviews 等 JSON 是可重建投影。动作结果与后继任务同时提交，出错会回滚部分更新并记录失败。

事件在 SQLite 中逐帧压缩保留，trace.json 默认导出最近 1000 帧。完整历史由 history 命令读取。磁盘使用随历史增长，目前保留完整历史以便审计。`advance_seconds` 默认 30 秒，在动作之间检查。同步回调和 evaluator 的用时检查发生在返回后，长时间阻塞调用仍需宿主控制。

## 固化验证

```powershell
python scripts/validate_search_workflow.py
python scripts/validate_search_workflow.py --quick --output artifacts/my_validation
python scripts/check_active_observatory.py
```

默认全套执行 pytest、真实运行审计、语法编译、新旧浏览器检查、四个历史缺口的正向诊断和 whitespace 检查。quick 只执行受影响测试，报告保留 affected 标记。全量采集排除 artifacts 中的历史源码副本，避免重复测试和模块遮蔽。

浏览器控制测试使用临时夹具副本，覆盖桌面、390px、schema 3 导入导出、失败重试、暂停和追加预算。验证保存检查项、截图、日志和源文件 SHA-256，默认位于 `artifacts/chain_completion_2026-11-09/validation/`。真实运行的数据与离线机制测试分别存储。

本轮实际工具链及结果见 [链路补全报告](CHAIN-COMPLETION-REPORT-2026-11-09.md)。搜索结果质量与 token 成本比较还需要相同任务、相同预算的基准试验，当前证据用于确认执行链路与可检查性。

后续真实搜索结果见 [第二轮搜索测试](SEARCH-TEST-ROUND2-2026-11-09.md)。语法更新后仅重新调度模板实际变化的 Provider，规划上下文携带近期查询新增量、来源评估状态与类别额度。控制台增加最近查询反馈，`evaluator_effect_checked.status` 表示候选状态，`effect_status` 单独表示能力效果。
