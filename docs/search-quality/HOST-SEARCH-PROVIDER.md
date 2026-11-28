# 宿主 AI 内置搜索 Provider

更新：2026-11-01。授权：用户要求宿主内置搜索优先、提高其权重并避免 Bing。

## 行为

- `HostSearchProvider` 默认权重为 8；宿主可用时，所有补充 Provider 的相对权重归一化为总和 1。增加备用路线不会将宿主的份额稀释为少数。
- 收益对基础权重只做 0.9–1.1 倍修正。不同权重使用加权公平调度，达到饥饿轮次上限的补充路线获得试探机会；实际比例受有限预算、错误、耗尽和饥饿保护影响，不承诺每个短窗口严格 8:1。
- 没有宿主路线时沿用其他来源；所有基础权重相同时保留旧的轮内公平逻辑。宿主报错时执行有限重试，之后可由其他非 Bing 来源补充。
- Bing HTML 默认 `routing_blocked`；提高其权重也不能绕过。只有显式设置 `metadata={"web_search_engine": "bing", "allow_bing_search": True}` 才能启用。内核无法保证宿主服务商内部不使用某个第三方索引；本规则禁止的是项目直接调用 Bing 的路线。
- 不自动购买 API、不虚构 OpenAI/Bing 私有接口、不将宿主结果自动标记为已核验。

## 同进程回调

```python
from search_domain import ProviderRegistry, SearchRequest, initialize_search

registry = ProviderRegistry()
registry.register_host_search(search=my_host_search_bridge)
# my_host_search_bridge 接收 request dict，必须真正执行宿主工具并返回结构化结果。
session = initialize_search(
    SearchRequest(
        "research the topic",
        provider_ids=("host-search",),
        provider_weights={"host-search": 8},
        metadata={"query_variants": ["topic mechanism review"]},
    ),
    registry=registry,
    executor=my_content_verifier,
)
```

这里的 callback 由调用方提供，库不假设独立 Python 可以直接调用桌面模型的工具。`provider_weights` 可以调整已注册路线，0 表示不调度；权重必须有限且非负。动态 Provider 也可以通过 `provider_weight` 属性声明其默认权重。

## 文件交接：当前 Codex 可执行的方式

启动纯发现任务：

```powershell
python -m search_domain.host_search artifacts/my_host_run --statement "research the topic" --query "topic mechanism review" --requests 20
```

默认只挂载宿主搜索。确有补充需要可加 `--html-fallback`，它只启用 DuckDuckGo HTML。`--host-weight` 可调整新任务权重。已有非空目录需要 `--resume`，不会删除旧结果。

缺少回填时输出 `stop_reason=host_search_pending`，请求位于：

```text
<checkpoint>/provider_host_search/mailbox/requests/<request_id>.json
```

请求包含 goal、query、region_id、continuation、max_results、max_context_tokens。最后两个是给宿主执行器的内容控制要求，不代表库能控制宿主内部模型的实际 token 消耗。

宿主执行自己的真实搜索工具，保存原始输出，再按以下契约回填：

```python
from search_domain import HostSearchMailbox

mailbox = HostSearchMailbox("artifacts/my_host_run/provider_host_search/mailbox")
mailbox.submit(request_id, {
    "results": [
        {"title": actual_title, "url": actual_url, "snippet": actual_snippet},
    ],
    "next_token": None,
    "additional_queries": [],
})
```

`results` 必须是数组，URL 只接受 HTTP/HTTPS，按 canonical URL 去重。可用不重复的 `next_token` 继续同一查询；宿主规划的新查询可放在 `additional_queries`，受 `host_max_queries` 配置控制。错误用 `{"error": "真实错误"}` 回填，进入 Provider 的有限重试逻辑。Mailbox 校验 request_id 并以原子替换保存 JSON。

恢复：

```powershell
python -m search_domain.host_search artifacts/my_host_run --resume
```

MD 两个运行器和三领域运行器已默认注册 host-search，支持 `--resume <原运行目录>`；回填后必须用原运行器恢复，以保留其 executor、能力工厂和复核逻辑。通用 `host_search` CLI 只恢复纯发现任务，不能替领域执行器进行核验。三个运行器的新任务均使用独立时间戳目录。

等待时不会消耗请求/错误重试预算，不会推进游标，也不会把等待写成耗尽；Coordinator 保存 pending 请求。回填成功消耗一次逻辑请求并记录 SourceHit、候选和原始批次，不产生“质量已核验”的结论。已配置的查询完成只代表该队列完成，不代表开放世界全部完成。

## 可追溯与配置

- plan.json：保存 `provider_weights` 和查询/内容上限。
- coordinator.json：保存权重、游标、pending_host_search、累计预算。
- report.json：`host_search_pending` 停止原因及 fairness 中 configured_weight、allocation_weight、routing_blocked。
- provider_host_search/batches：每次回填的 request、原始 response 和入账记录。

旧检查点没有新增字段时使用兼容默认值；原先没有 host-search 的旧任务不会在恢复时静默插入新 Provider，可由调用方显式开启新的配置任务。

## 验证

专项回归覆盖加权优先、七条补充路线聚合、错误回退、请求等待/回填/恢复、URL 去重、Bing 阻断、权重覆盖和旧检查点字段缺失。

最终相关测试 78 项通过，包括三个真实运行入口的首次等待和回填后恢复，均断言未触发 HTTP 备用搜索。初版实现全量测试 109 项通过，之后的改动由上述最终相关测试覆盖；命令、日志和源码指纹见 `artifacts/host_search_priority_2026-11-01/verification.json`。合成的 180 次调度中宿主获得 148 次（82.2%），七条补充来源均有机会；这是调度测试，不代表实际检索质量或实际 token 节省。

真实 smoke 证据在 `artifacts/host_search_priority_2026-11-01/live_smoke/`：通过当前宿主工具执行了一次 MD 金属断裂查询，10 个真实 URL 候选回填入账，逻辑搜索预算为 1，等待阶段为 0。部分候选可能偏题或属于同一研究的不同页面；未将它们视为 10 篇独立已核验文献，未执行正文验证。
