# 搜索空间、执行历史与经验数据库

## 默认接入

新建真实 active campaign 默认使用 campaign 同级的 `_search_memory/`。`source_mode=fixture` 的运行通过显式配置接入独立测试库。已有 campaign 由 attach 命令接入，接入过程只读取已提交历史并设置记忆配置。

```powershell
python -m search_domain.memory --root artifacts/_search_memory attach artifacts/md_fracture_active_2026-11-09
python -m search_domain.memory --root artifacts/_search_memory status
```

配置可以指定共享根和缓存、占用期限。

```json
{
  "memory": {
    "root": "artifacts/_search_memory",
    "max_age_seconds": 86400,
    "lease_seconds": 3600
  }
}
```

root 相对当前进程工作目录解析，新建 campaign 会保存解析后的路径。`max_age_seconds=0` 用于重新取得外部结果，历史记录继续累积。`memory=false` 为该 campaign 关闭接入。历史 discovery 运行先使用 `campaign activate` 复制接管，再导入 active 检查点。

## 数据所有权

| 位置 | 内容 |
|---|---|
| campaign 的 `workflow.sqlite3` | 动作、预算、协调器与权威检查点 |
| `_search_memory/memory.sqlite3` | 跨运行搜索空间、动作尝试、来源、命中、观察、关系、提案、walker 路径、比较依据和经验候选 |
| `_search_memory/receipts/` | 按 SHA-256 保存的原始请求、响应、打开记录和独立复核回执 |
| `_search_memory/ukb/ukb.sqlite` | UKB 搜索空间、尝试、比较和经验候选快照 |

UKB 运行时和通用种子固定为交付包 1.0.0，复制来源与逐文件哈希在 `search_domain/_vendor/ukb/PROVENANCE.json`。搜索域包在 `search_domain/data/search_memory/`。

## 查重与复用

搜索与阅读按任务、来源模式、Provider 定义、方向语义、语法内容和版本、查询或 URL、分页、结果数量及上下文限制形成身份。额外搜索条件通过 `search_context` 传给宿主，同时进入身份。图遍历还包括节点语义与步长、密度、精度、信息素和衰减参数。

有效缓存先把原始阅读文件物化到当前运行，再通过已有来源和摘录验证及当前 evaluator。复用结果携带 `memory_origin`，命中路径计入当前运行，外部搜索与阅读额度按实际执行计量。缓存复用从新增策略实验样本中分离。

真实搜索需要有效 raw_ref 才进入复用缓存。阅读需要有效 read_ref，access_blocked 保留历史并允许重试。新运行保存完成时间，缺少该字段的历史导入使用原响应文件修改时间作为保守代理。重复导入与复用不延长原始有效期。

另一个运行已经占用相同请求时，当前运行报告 `shared_search_pending`。继续 advance 会再次检查共享结果。租期默认一小时，推进时为本运行的在途任务续租。租期到期后允许接管，长期未推进的外部任务可能因此出现重复执行。

该机制执行精确身份查重。语义相似查询及方向重叠通过宿主收到的历史空间和记录判断。

## 效果比较与经验

比较按任务范围、方向/图节点、参数、语法及策略版本分组，提供样本 ID、工具调用、成本估计标志、新规范化来源、已读相关独立组、重复率和失败率。

这些是实际调度下的观察性统计，搜索顺序与分配额度会影响新来源数量。样本少于两次时评分因子为 1，其余因子位于 0.75 到 1.25，参与普通候选评分。原有公平槽继续提供探索机会。图遍历在候选评分中使用有界历史反馈。

research 模式的 plan 上下文含 `search_memory`，traversal 模式的宿主请求包含历史空间、比较与经验。规划响应可返回 lessons，每条需提供 condition、recommendation、rationale、attempt_ids、invalidation，可附 counterexamples 和 confidence。依据必须为同任务范围中已完成或失败的真实尝试 ID。

UKB 快照通过 propose 正式提交，条目状态为 candidate，使用 `search_memory` profile 可以读取。经验包含知识审批状态。当前自动反馈使用可核对的执行统计和宿主上下文，候选经验的语义质量需要进一步审核。

## 查询和维护

```powershell
python -m search_domain.memory --root artifacts/_search_memory list runs
python -m search_domain.memory --root artifacts/_search_memory list spaces --limit 100
python -m search_domain.memory --root artifacts/_search_memory list attempts --limit 100
python -m search_domain.memory --root artifacts/_search_memory list attempt_receipts
python -m search_domain.memory --root artifacts/_search_memory list relations
python -m search_domain.memory --root artifacts/_search_memory list walkers
python -m search_domain.memory --root artifacts/_search_memory compare --scope <list-runs返回的scope_id>
python -m search_domain.memory --root artifacts/_search_memory list lessons
python -m search_domain.memory --root artifacts/_search_memory sync --limit 1000
```

list 返回 next_cursor，将其作为下一次的 `--after`。可用 `--scope` 限定任务范围。每页最多 1000 条。

`import <run>` 只导入历史，`attach <run>` 同时为后续推进启用共享记忆。UKB 投递失败保留 outbox 和错误，sync 可重放。原运行提交后即使共享同步中断，下一次 advance 会从检查点恢复投影。UKB 已提交而 outbox 未确认时，重放按 origin 身份找到原投递。

备份时暂停相关写入，完整保留共享根、UKB 根和需继续推进的 campaign。搜索记忆和回执放在 Git 忽略的 artifacts 中。

## 验证

```powershell
python -m pytest -q test_search_memory.py test_traversal.py test_active_workflow.py test_campaign.py
python -m search_domain.campaign check artifacts/md_fracture_active_2026-11-09
```

专项覆盖数据库读取、原文复用、共享占用、缓存失效、失败重试、断点恢复、经验引用、图遍历和 UKB 投递幂等。实验样本为 source_mode=fixture，历史运行导入使用已保存的真实回执。搜索质量和成本提升需要后续同任务预算对照。
