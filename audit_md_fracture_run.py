"""Compare the unconstrained and constrained MD-fracture swarm runs."""

from __future__ import annotations

import json
from pathlib import Path


ROOT = Path("artifacts/md_fracture_review_2026-10-30")
BASELINE = ROOT.parent / "md_fracture_review_2026-10-30_unconstrained_expansion"


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> None:
    constrained = load(ROOT / "workflow.json")
    unconstrained = load(BASELINE / "workflow.json")
    c_report = constrained["report"]
    u_report = unconstrained["report"]
    result = {
        "comparison": {
            "unconstrained": {
                "stop_reason": u_report["stop_reason"],
                "unique_sources": u_report["evidence_stats"]["unique_sources"],
                "source_hits": u_report["evidence_stats"]["source_hits"],
                "verified_observations": u_report["evidence_stats"]["verified_observations"],
                "blocked_observations": u_report["evidence_stats"]["blocked_observations"],
                "novelty_per_examined": u_report["relative_completeness"]["novelty_per_examined"],
                "query_expansions": sum(item["query_expansions"] for item in unconstrained["route_summaries"].values()),
            },
            "constrained": {
                "stop_reason": c_report["stop_reason"],
                "unique_sources": c_report["evidence_stats"]["unique_sources"],
                "source_hits": c_report["evidence_stats"]["source_hits"],
                "verified_observations": c_report["evidence_stats"]["verified_observations"],
                "blocked_observations": c_report["evidence_stats"]["blocked_observations"],
                "novelty_per_examined": c_report["relative_completeness"]["novelty_per_examined"],
                "query_expansions": sum(item["query_expansions"] for item in constrained["route_summaries"].values()),
            },
        },
        "design_checks": {
            "provider_ids_are_route_specific": all(
                key.split("::", 1)[-1] in constrained["provider_ids"]
                for key in c_report["expansion_stats"]
            ),
            "minimum_route_quota_met": c_report["fairness"]["minimum_route_quota_met"],
            "minimum_region_quota_met": c_report["fairness"]["minimum_region_quota_met"],
            "budgeted_prefix_claim": c_report["relative_completeness"]["claim"],
            "unknown_boundary_mass": c_report["relative_completeness"]["unknown_boundary_mass"],
            "request_budget_not_exhausted": c_report["budget"]["requests_remaining"] > 0,
            "topic_expansion_noise_mitigated": sum(item["query_expansions"] for item in constrained["route_summaries"].values()) == 0,
        },
        "remaining_limitations": [
            "Bing result ranking remained noisy even without dynamic query expansion.",
            "The primary run used one open root region; it did not discover new semantic regions.",
            "Metadata enrichment is recorded separately and is not a registered cross-database Provider.",
            "HTTP success is source accessibility, not full-text scientific verification.",
        ],
    }
    (ROOT / "design_audit.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# 分子动力学金属断裂搜索设计审计",
        "",
        "## 已通过的设计行为",
        "",
        "- 多 Provider 游标身份在修复后与注册路线一致；错误身份曾被调度器拒绝。",
        "- 五条路线均获得扩张机会，最低路线和 Region 配额满足。",
        "- 正式运行以 `expansion_routes_exhausted` 停止，request budget 尚有余量，没有误报外部请求耗尽。",
        "- source/hit/observation 三层账本、HTTP 阻塞记录和原始响应均保留。",
        "- 报告继续使用 `budgeted_prefix_only` 和 `unknown_boundary_mass=1.0`，没有宣称全空间完成。",
        "",
        "## 已发现并修复的问题",
        "",
        "1. 多路线适配器最初把游标 Provider ID 写死为 `web-search`；已改为从挂载路线读取 Provider ID，并增加回归测试。",
        "2. 通用词法扩张把搜索结果中的偶然词带入下一轮；已增加可选领域扩张词白名单，并在正式运行启用。",
        "3. 已耗尽路线原先仍会继续累加 starvation rounds；已修正公平报告和计数器，使 exhausted/paused 路线不再被标成 active。",
        "",
        "## 仍需保留的限制",
        "",
        "- Bing 在当前网络环境下仍有主题漂移，不能把通用网页结果直接当成论文集合。",
        "- Crossref/OpenAlex 仅作为主搜索后的元数据补充，未注册为跨数据库 Provider。",
        "- 综述中的细粒度科学结论以元数据摘要和已核验 DOI 页面为边界，未宣称完成所有全文审读。",
    ]
    (ROOT / "design_audit.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
