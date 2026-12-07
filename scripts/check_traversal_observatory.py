"""Check origin traversal replay and controls against a disposable graph fixture."""
import argparse
import json
import shutil
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright
from search_domain.campaign import pending_requests, start
from search_domain.workflow import advance, check
from test_traversal import GraphHost, settings
from test_ai_search_decisions import DecidingHost
import visualizer_server as server_module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", default="md_fracture_traversal_2026-11-09")
    parser.add_argument("--output", type=Path,
                        default=ROOT / "artifacts/traversal_2026-11-09/browser")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    errors, checks = [], []
    with TemporaryDirectory(prefix="traversal-browser-") as temporary:
        artifacts = Path(temporary)
        shutil.copytree(ROOT / "artifacts" / args.campaign, artifacts / args.campaign)
        fixture = artifacts / "browser_fixture"
        start(fixture, settings())
        advance(fixture, host=GraphHost(fixture))
        ai_fixture = artifacts / "ai_fixture"
        start(ai_fixture, settings(ai_search_decisions=True, request_budget=1, expansion_budget=1))
        advance(ai_fixture, host=DecidingHost(ai_fixture))
        original = server_module.ARTIFACTS
        server_module.ARTIFACTS = artifacts
        http = ThreadingHTTPServer(("127.0.0.1", 0), server_module.Handler)
        Thread(target=http.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{http.server_port}"
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1512, "height": 1100})
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(base + "/visualizer/?run=" + args.campaign, wait_until="domcontentloaded")
                page.wait_for_function(
                    "id => document.querySelector('#runId').textContent === id && state.frames.length > 0",
                    arg=args.campaign, timeout=120_000,
                )
                assert page.locator("#traversalPanel").is_visible()
                assert page.locator("#shellRows tr").count() >= 3
                assert page.locator("#effectList").is_hidden()
                assert page.locator("#proposalList").is_hidden()
                data = page.request.get(base + "/api/campaign?id=" + args.campaign + "&view=replay").json()
                trace = data["trace"]
                frames = [{**{key: value for key, value in frame.items() if key != "_refs"},
                           **{field: trace["sections"][field][index] for field, index in frame["_refs"].items()}}
                          for frame in trace["frames"]]
                final = frames[-1]
                assessments = [frame for frame in frames if frame["kind"] == "ai_search_decided"]
                if assessments:
                    assert page.locator("#aiSearchRows tr").count() == assessments[-1]["search_assessment"]["reviewed_count"]
                    page.locator("#keyframes button").filter(has_text="AI 首次判断").click()
                    page.wait_for_function("count => document.querySelectorAll('#aiSearchRows tr').length === count",
                                           arg=assessments[0]["search_assessment"]["reviewed_count"])
                    page.locator("#keyframes button").filter(has_text="最终").click()
                    page.wait_for_function("state.cursor === state.frames.length - 1")
                    page.locator("#aiSearchPanel").screenshot(path=str(args.output / "real-ai-search-decisions.png"))
                    checks.append("saved real AI assessments replay their entire examined pools")
                assert page.locator("#walkerPaths p").count() == len(final["agents"])
                if final["traversal"].get("scope"):
                    assert page.locator("#researchScope").inner_text().startswith(final["traversal"]["scope"])
                if final["traversal"].get("outward_moves"):
                    assert page.locator("#outwardMoves p").count() == len(final["traversal"]["outward_moves"])
                    assert any(move["searched"] for move in final["traversal"]["outward_moves"])
                assert page.locator("#nodeOverlay button").count() == len(final["nodes"])
                assert page.locator("#pheromoneLegend").is_visible()
                assert page.locator("#coverageBreakdown strong").count() == 4
                assert page.evaluate("""() => {
                    const raw = state.frames.at(-1), original = JSON.stringify(raw);
                    const view = traversalView(raw);
                    if (JSON.stringify(raw) !== original) return false;
                    const groups = new Set(view.nodes.filter(node => node.depth === 1 && node.node_type === 'source').map(node => node.branch));
                    return [...groups].every(id => id === 'origin');
                }""")
                page.locator("#showPheromone").uncheck()
                assert not page.evaluate("state.showPheromone")
                page.locator("#showPheromone").check()
                assert page.evaluate("state.showPheromone")
                page.evaluate("""const historicalIndex = state.frames.findIndex(frame => frame.kind === 'action_selected' && !frame.routing_decision);
                    if (historicalIndex >= 0) { state.cursor = historicalIndex; renderFrame(); }""")
                if page.evaluate("state.frames.some(frame => frame.kind === 'action_selected' && !frame.routing_decision)"):
                    page.wait_for_function("document.querySelector('#decisionSummary').textContent.includes('历史步骤未保存候选评分')")
                page.locator("#keyframes button").filter(has_text="最终").click()
                page.wait_for_function("state.cursor === state.frames.length - 1")
                checks.append("pheromone scale, coverage breakdown and historical score fallback preserve original replay")
                comparison = page.locator("#keyframes button").filter(has_text="候选比较")
                if comparison.count():
                    comparison.click()
                    page.wait_for_function("document.querySelectorAll('#decisionRows tr').length > 1")
                    page.locator("#decisionPanel").screenshot(path=str(args.output / "real-candidate-scores.png"))
                    page.locator("#keyframes button").filter(has_text="最终").click()
                    page.wait_for_function("state.cursor === state.frames.length - 1")
                page.locator("#nodeOverlay button").first.click()
                page.wait_for_function("document.querySelector('#pointDetail').textContent.includes('D0')")
                assert "D0" in page.locator("#pointDetail").inner_text()
                page.locator("#keyframes button").filter(has_text="起点").click()
                page.wait_for_function(
                    "count => state.cursor === 0 && document.querySelector('#nodeOverlay').children.length === count",
                    arg=len(frames[0]["nodes"]),
                )
                if final["traversal"]["duplicates_suppressed"]:
                    page.locator("#keyframes button").filter(has_text="共享防重").click()
                    assert page.evaluate("state.frames[state.cursor].traversal.duplicates_suppressed") > 0
                if final["traversal"].get("outward_moves"):
                    page.locator("#keyframes button").filter(has_text="方向提议").click()
                    assert page.evaluate("state.frames[state.cursor].kind") == "traversal_outward_discovered"
                    page.locator("#keyframes button").filter(has_text="方向搜索").click()
                    assert page.evaluate("state.frames[state.cursor].traversal.outward_moves.some(move => move.searched)")
                page.locator("#keyframes button").filter(has_text="最终").click()
                page.wait_for_function("count => document.querySelector('#nodeOverlay').children.length === count", arg=len(final["nodes"]))
                page.locator(".stage").screenshot(path=str(args.output / "traversal-graph.png"))
                page.screenshot(path=str(args.output / "desktop.png"))
                checks.append("real replay matches origin, shared deduplication, graph layers and walker paths")
                page.set_viewport_size({"width": 390, "height": 844})
                page.wait_for_timeout(200)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                page.locator(".stage").screenshot(path=str(args.output / "mobile-graph.png"))
                page.locator("#traversalPanel").screenshot(path=str(args.output / "mobile-parameters.png"))
                checks.append("390px graph and controls stay within the viewport")
                page.set_viewport_size({"width": 1512, "height": 1100})
                page.locator("#runSelect").select_option("browser_fixture")
                page.locator("#loadRun").click()
                page.wait_for_function("document.querySelector('#runId').textContent === 'browser_fixture'")
                page.wait_for_function("document.querySelectorAll('#decisionRows tr').length > 0")
                assert page.evaluate("""() => {
                    const frame = traversalView(state.frames.at(-1));
                    return frame.agents.every(agent => {
                        const row = agent.routing_decision?.selected;
                        return !row || Math.abs(row.score - Object.values(row.components).reduce((sum, value) => sum + value, 0)) < 1e-9;
                    });
                }""")
                page.locator("#decisionRows .candidate-node").first.click()
                page.wait_for_function("state.selectedPointId !== null && document.querySelector('#pointDetail').textContent.includes('评分贡献')")
                assert page.locator("#decisionContributions li").count() in {7, 9}
                page.locator("#decisionPanel").screenshot(path=str(args.output / "candidate-scores.png"))
                checks.append("new selections expose additive scores, graph distances and clickable alternatives")
                page.locator("#runSelect").select_option("ai_fixture")
                page.locator("#loadRun").click()
                page.wait_for_function("document.querySelector('#runId').textContent === 'ai_fixture' && document.querySelectorAll('#aiSearchRows tr').length === 4")
                assert page.locator("#aiQueryDecision").inner_text().find("metal microscopic crack void fracture") >= 0
                assert page.locator("#aiSearchRows").inner_text().find("论文别名") >= 0
                page.locator("#aiSearchPanel").screenshot(path=str(args.output / "ai-search-decisions.png"))
                checks.append("AI query correction, paper identity and per-result decisions are visible")
                feedback = page.locator("#queryFeedbackList tbody tr").first
                assert feedback.locator("td").first.inner_text().startswith("D")
                assert feedback.locator("td").nth(1).inner_text() == "4"
                page.locator("#queryFeedbackList").screenshot(path=str(args.output / "query-feedback.png"))
                feedback.locator(".query-replay").click()
                page.wait_for_function("state.frames[state.cursor].kind === 'ai_search_decided'")
                assert page.locator("#aiSearchRows tr").count() == 4
                page.locator("#keyframes button").filter(has_text="最终").click()
                page.set_viewport_size({"width": 390, "height": 844})
                page.wait_for_function("document.querySelector('#queryFeedbackList table') !== null")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                assert page.locator("#queryFeedbackList .table-scroll").evaluate("element => element.scrollWidth <= element.clientWidth + 1")
                assert page.locator("#queryFeedbackList td[data-label='新增论文']").first.evaluate(
                    "element => element.getBoundingClientRect().right <= innerWidth")
                page.locator("#queryFeedbackList").screenshot(path=str(args.output / "mobile-query-feedback.png"))
                page.set_viewport_size({"width": 1512, "height": 1100})
                checks.append("query layers, candidate counts and replay links render on desktop and 390px")
                page.locator("#runSelect").select_option("browser_fixture")
                page.locator("#loadRun").click()
                page.wait_for_function("document.querySelector('#runId').textContent === 'browser_fixture'")
                page.locator("#traversalDensity").fill("4")
                page.locator("#traversalPrecision").fill("0.05")
                with page.expect_response(lambda response: response.url.endswith("/api/control")):
                    page.locator("#applyTraversal").click()
                page.wait_for_function("campaign.summary.workflow.traversal.parameters.density === 4")
                page.wait_for_function("!document.querySelector('#resumeWorkflow').disabled")
                page.locator("#resumeWorkflow").click()
                page.wait_for_function("campaign.summary.pending_requests.length > 0")
                requests = pending_requests(fixture)
                low = next(request for request in requests if request.get("query") == "low branch")
                assert low["max_results"] == 4
                page.wait_for_function("!document.querySelector('#pauseWorkflow').disabled")
                page.locator("#pauseWorkflow").click()
                page.wait_for_function("campaign.summary.workflow.paused")
                assert check(fixture)["ok"]
                checks.append("parameter changes resume the retained low-score branch at the new density")
                page.locator("details").filter(has=page.locator("#goalInput")).locator("summary").click()
                page.locator("#goalInput").fill("metal microscopic fracture browser fixture")
                page.locator("#scopeInput").fill("metals and alloys, microscopic fracture only")
                page.locator("#runCodex").click()
                page.wait_for_function("campaign.summary.goal === 'metal microscopic fracture browser fixture'")
                assert page.evaluate("campaign.summary.workflow.traversal.scope") == "metals and alloys, microscopic fracture only"
                checks.append("normal creation preserves the explicit research scope")
                assert not errors, errors
                (args.output / "checks.json").write_text(json.dumps({"checks": checks, "errors": errors}, indent=2), encoding="utf-8")
                browser.close()
        finally:
            http.shutdown()
            http.server_close()
            server_module.ARTIFACTS = original
    print(json.dumps({"checks": checks, "errors": errors}, indent=2))


if __name__ == "__main__":
    main()
