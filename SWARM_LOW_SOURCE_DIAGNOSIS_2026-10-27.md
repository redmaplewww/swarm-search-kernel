# 虫群搜索来源偏少的原因诊断

结论：来源偏少主要不是 `max_steps` 数值太小，而是“外部检索没有真正接入虫群执行器”与“义务满足后早停”共同造成的。

1. `python -m search_domain.cli --demo` 运行的是确定性 smoke demo。`search_domain/demo.py` 使用内置 `demo_generator` 和 `demo_executor`，候选只是 `survey primary evidence`、`check counterexample`、`replicate minimal experiment` 等玩具选项，不是网页、论文或财报 Provider。
2. `SearchEngine._stop_reason()` 在所有目标义务和桥接条件满足时立即返回 `all_obligations_verified`，优先级高于步数预算。demo 配置 `max_steps=20`，实际输出只有6步，并保留25个frontier、4个verified、2个blocked；所以它没有穷尽候选。
3. 工作区设计文档明确说明：内核不负责外部搜索源、工具和证据真实性验证；生产接入必须实现 `CandidateGenerator/ExpansionProvider`、`Executor` 和领域 `EvidenceVerifier`。
4. 三个虫群代理的网页来源来自各自有限的联网查询和人工纳入，不是由内核自动分页、引用扩展、跨来源复核后产生。学术任务约38个候选去重为12条；商业15条；自学12条。
5. 稳定签名去重、来源质量筛选和“同一结论不重复计数”进一步降低了最终条目数，但提高了可读性。

因此，本次运行证明的是：虫群账本和停止判据可工作；没有证明“虫群算法已经以高预算驱动互联网搜索并达到高召回”。

真正提升来源数量需要：

- 把搜索 API/浏览器/论文数据库封装成真实 `ExpansionProvider`；
- 为每个主题注册关键词变体、分页、引用前向/后向、相邻领域和反例 Provider；
- 将 `max_steps`、`max_expansions`、每 Provider 页数和零收益耐心参数设为外部可控；
- 把 `all_obligations_verified` 改为“最低覆盖后继续探索，直到边际收益平台期或预算耗尽”；
- 输出候选总数、去重数、纳入数、重复率、每 Provider 新颖产出和未覆盖义务，而不是只输出 coverage。
