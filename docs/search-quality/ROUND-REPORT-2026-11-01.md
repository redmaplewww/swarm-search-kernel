# 2026-11-01 宿主优先搜索、测试与展示汇报

本轮延续金属材料断裂的分子动力学研究检索，完成真实宿主搜索、内容分级复核和可回放展示。程序和前端保存在当前工作区，未提交或推送 Git。工程检查不能替代用户验收。

## 可检查结果

- 真实数据目录：`artifacts/md_fracture_host_campaign_2026-11-01/`。
- [研究结果与来源报告](../../artifacts/md_fracture_host_campaign_2026-11-01/report.md)。
- [来源表](../../artifacts/md_fracture_host_campaign_2026-11-01/sources.json)、[运行摘要](../../artifacts/md_fracture_host_campaign_2026-11-01/summary.json)、[一致性审计](../../artifacts/md_fracture_host_campaign_2026-11-01/audit.json)。
- [全套验证记录](../../artifacts/campaign_development_2026-11-01/validation/verification.json)、[浏览器验收](../../artifacts/campaign_development_2026-11-01/validation/browser/results.json)。
- [固定运行与检查流程](TESTING-AND-DEMONSTRATION.md)。

## 搜索与算法实际做了什么

| 环节 | 本轮结果 | 解释 |
|---|---:|---|
| 配置研究方向 | 5 | 机制、微结构、方法验证、冲击层裂、技术资源 |
| 宿主查询 | 8 / 12 预算 | 5 个首轮查询及 3 个有来源线索的后续查询 |
| 标准化回填条目 | 64 | 每次至多 8 条；不代表工具只返回这些结果 |
| 入账召回路径 | 61 | 同路线重复 URL 在入账前过滤 |
| 唯一来源 URL | 58 | 包含同一论文的不同入口及技术资源 |
| 候选签名节点 | 54 | 相同候选签名可能合并，来源表仍保留 URL |
| 来源判定 | 12 | 10 个相关、1 个排除、1 个读取受阻 |
| 相关研究/资源实体 | 9 | 10 个相关入口中的 PRL 与 arXiv 归为同一研究 |
| 待内容复核 URL | 46 | 未读来源不作已验证结论 |
| 桥接 / 新领域提案 | 0 / 0 | 本轮未发生，不加入演示数据 |
| 停止 | expansion_routes_exhausted | 当前查询前缀完成，仍余 4 次预算；不是全网完成 |

宿主规划方向并执行真实查询，内核负责有状态的 Provider 调度、预算、游标、候选签名去重和三层证据记录。宿主阅读来源后，程序按保存的摘录应用主题判定，并记录复核个体的访问、局部记忆和共享信息素。这里的程序个体不是独立专家；复核次序由宿主输入顺序决定，不应把访问路径解释为虫群已经优化出了最佳阅读顺序。

本轮使用 `expansion_only` 发现加内容复核，没有把一般 HTTP 成功或搜索摘要变成科学证据。初次查询发生在更细的 host_results_received 事件加入之前，原 trace 保留当时真实记录；查询及扩展仍能从原始批次回查，不倒填假装当时发生的事件。后续运行自动记录查询接收与追加事件，这些路径已由离线契约测试覆盖。

## 文献方向的阶段性判断

空洞成核、长大和聚合可作为损伤机制主线。直接铜 MD 聚合研究、纳米晶镍的晶间断裂研究，以及钽层裂的实验/MD 对照提供了不同加载与微结构条件下的入口；不能把一种材料的阈值直接推广给所有金属。[铜空洞聚合](https://journals.aps.org/prl/abstract/10.1103/PhysRevLett.93.245503)、[纳米晶镍](https://journals.aps.org/prb/abstract/10.1103/PhysRevB.76.024113)、[钽层裂](https://laro.lanl.gov/esploro/outputs/journalArticle/Spall-strength-dependence-on-grain-size/9916370736303761)。

势函数选择与验证需要成为模拟方案的独立检查环节。NIST 的官方说明和 LAMMPS 势文件说明支持按任务校验、保存来源和实现信息；ML 势验证综述提供数值误差与物理检验两个层面的参考。它们尚不能证明某个势已适用于目标断裂工况。[NIST](https://www.ctcms.nist.gov/potentials/faq.html)、[LAMMPS](https://github.com/lammps/lammps/blob/develop/potentials/README)、[ML 势验证](https://arxiv.org/abs/2211.12484)。

本轮排除 Nature Index 主题摘要作为原始研究证据；一个 PMC 入口返回验证码，保留受阻状态；出版社层裂入口 403 后改用 LANL 机构摘要并保存两者记录。PRL 和 arXiv 的同一工作没有重复计算为两个独立研究。

现有缺口包括：铁和其他 BCC 材料的全文复核、孪晶影响、缺陷/裂尖位错的更细机制、应变率和尺寸外推、势函数之间的断裂基准对照，以及铜/钽冲击工况的全文细节。五个配置义务都有证据只表示方向被触及，不表示综述已经充分。

## 成本与质量结论

本轮直接 Bing Provider 和付费第三方搜索 API 调用均为 0。8 次搜索工具调用之外，另有 12 次打开工具调用、13 个页面请求，含 2 个未取得论文内容的入口。记录见 [host_usage.json](../../artifacts/md_fracture_host_campaign_2026-11-01/host_usage.json)。

宿主工具没有暴露实际 token 和费用；4096 context_tokens 是请求提示，不是可证明已执行的硬限制。本轮不宣称零总成本或已达到某个 token 节省比例。宿主后端索引未公开，不把“未调用 Bing Provider”扩大解释为宿主底层绝无 Bing。

这次验证的是检索—阅读—账本—展示链条可用，且结果可审计。尚未在同一个冻结题集上与旧策略或 Brave/Tavily 做等预算质量对照，不能仅凭这些数量宣称搜索质量提升多少。

## 测试与展示的固定产物

新增标准 campaign 和完整事件快照，真实/合成模式分开，移动不再默认标记为 verified。前端支持关键帧、播放/逐步、当前事件路由预算、来源过滤、节点详情、报告、事件导入导出，并通过桌面及窄屏交互检查。

一键门禁保存每条检查命令、退出码、日志、截图和文件 SHA-256。专项覆盖等待恢复、追加查询、预算、摘录/URL 关联、不可静默修改的判定、相同候选签名的多入口、篡改检测、真实与合成分离。全量结果以 verification.json 和 python-tests.log 的最终记录为准。

实际结果：完整 Python 套件 **125 passed in 583.59s**；全量数值测试期间完成的事件桥兼容修复由最后 **69 passed in 8.08s** 的受影响回归覆盖，新加的无账本快照测试也在后者中。没有再称这为最终 126 项全量复跑。浏览器 **10 项流程检查通过**，脚本错误为空；JavaScript 语法、Python 编译、真实账本一致性及 diff whitespace 均通过。补充阶段说明见 [supplemental_verification.json](../../artifacts/campaign_development_2026-11-01/supplemental_verification.json)。

桌面和窄屏截图：[desktop-real.png](../../artifacts/campaign_development_2026-11-01/validation/browser/desktop-real.png)、[mobile-real.png](../../artifacts/campaign_development_2026-11-01/validation/browser/mobile-real.png)。源码差异审计见 [SOURCE-AUDIT.md](../../artifacts/campaign_development_2026-11-01/SOURCE-AUDIT.md)。

## 已知工程边界

完整快照会随来源和事件量增长；尚未做无界规模性能验证和压缩。服务面向本地单人使用，同一目录不要由多个进程并发写。内容判定默认 0.85 为既有验证阈值机制的固定分值，不是统计校准后的正确概率。此次可运行状态保留在工作区，不等同于已发布版本。
