# WENO 独立检索记录（不使用虫群算法）

日期：2026-10-27

## 检索约束

- 未调用 `search_domain`、`SwarmCoordinator`、WENO provider 或策略搜索器。
- 未使用已有 WENO 候选队列作为本轮检索入口。
- 仅使用独立 Web 搜索结果、出版社页面、DOI 页面、NASA 技术报告页、arXiv/机构页和人工综合。

## 查询簇

1. 基础：WENO、ENO、Jiang–Shu、Liu–Osher–Chan、Shu review。
2. 权重：WENO-Z、mapped WENO、critical point、smoothness indicator、Z+、NIP、ZN。
3. 结构：TENO、WCNS、HWENO、CWENO、WENO-AO、ADER-WENO。
4. 约束：positivity preserving、entropy stable、energy stable、well-balanced。
5. 物理：MHD、divergence-free、multicomponent、multiphase、THINC-BVD。
6. 网格：unstructured、AMR、ALE、non-uniform mesh。
7. 计算：low dissipation、turbulence、scale-adaptive、GPU、tensor-train。
8. 学习：machine learning WENO、deep learning WENO、WCNS3-MR-NN。
9. 新表达：non-polynomial、RBF-WENO、trigonometric、THINC。
10. 近期：2024、2025、2026 与上述关键词组合。

## 主要核验来源

本轮直接核对了 1994–2026 年间的代表性原始论文或出版社摘要，包括 WENO 原始论文、WENO-JS、mapped WENO、WENO-Z、TENO、WCNS、HWENO、CWENO、positivity-preserving WENO、entropy-stable WENO、shallow-water WENO、unstructured ADER-WENO、GPU WENO、ML-WENO5、WCNS3-MR-NN、Tensor-Train WENO、RBF-WENO、WENO5IS–THINC-BVD 和 2025 年综述。

## 结果质量

- 方法族：覆盖主流分支。
- 流体场景：覆盖 Euler/Navier–Stokes、浅水、MHD、多组分、多相、湍流、复杂网格和高性能计算。
- 时间新鲜度：覆盖到 2025–2026 方向。
- 证据深度：大多数为原始论文页面、DOI 或摘要级；没有声称完成全文定理复核。
- 完整性：只能证明检索到的候选被整理，不能证明开放文献全集已耗尽。
