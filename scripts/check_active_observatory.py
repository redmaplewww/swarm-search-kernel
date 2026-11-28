"""Exercise active replay and controls using a disposable fixture campaign."""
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

from playwright.sync_api import expect, sync_playwright
from search_domain.actions import run_lock
from search_domain.campaign import start
from search_domain.workflow import ActiveWorkflow, advance, control
from test_active_workflow import FixtureHost, config
import visualizer_server as server_module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", default="md_fracture_active_2026-11-09")
    parser.add_argument("--output", type=Path,
                        default=ROOT / "artifacts/chain_completion_2026-11-09/active-browser")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    errors, checks = [], []
    with TemporaryDirectory(prefix="active-browser-") as temporary:
        artifacts = Path(temporary)
        original_artifacts = server_module.ARTIFACTS
        shutil.copytree(ROOT / "artifacts" / args.campaign, artifacts / args.campaign)
        fixture = artifacts / "browser_fixture"
        start(fixture, config())
        advance(fixture, host=FixtureHost(fixture))
        with run_lock(fixture):
            workflow = ActiveWorkflow(fixture)
            try:
                with workflow.store.transaction():
                    workflow.store.enqueue("read", {"url": "https://fixture.invalid/initial",
                        "region_id": "root", "parent": "browser-failure-fixture"}, identity="browser-failure")
                    workflow.commit()
            finally:
                workflow.store.close()
        summary = advance(fixture, host=lambda request: {"review": {}})
        read_used = summary["workflow"]["usage"]["read"]
        control(fixture, budgets={"read_budget": read_used})
        server_module.ARTIFACTS = artifacts
        http = ThreadingHTTPServer(("127.0.0.1", 0), server_module.Handler)
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{http.server_port}"
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width":1512, "height":1100})
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("response", lambda response: errors.append(f"HTTP {response.status} {response.url}")
                        if response.status >= 400 and not response.url.endswith("favicon.ico") else None)
                page.goto(base + "/visualizer/", wait_until="domcontentloaded")
                page.wait_for_function(
                    "id => Array.from(document.querySelector('#runSelect').options).some(option => option.value === id)",
                    arg=args.campaign, timeout=120_000,
                )
                (args.output / "initial.html").write_text(page.content(), encoding="utf-8")

                def load(run_id):
                    page.locator("#runSelect").select_option(run_id)
                    page.locator("#loadRun").click()
                    page.wait_for_function("id => document.querySelector('#runId').textContent === id", arg=run_id)
                    page.wait_for_function("document.querySelector('#reportText').textContent.includes(document.querySelector('#runId').textContent)")

                load(args.campaign)
                data = page.request.get(base + "/api/campaign?id=" + args.campaign).json()
                frames = data["trace"]["frames"]
                assert page.locator("#modeLabel").inner_text() == "真实搜索"
                assert page.locator("#workflowPanel").is_visible()
                assert page.locator("#actionRows tr").count() == len(data["actions"])
                assert page.locator("#swarmCanvas").get_attribute("data-region-count") == str(len(frames[-1]["regions"]))
                assert "effective" in page.locator("#effectList").inner_text()
                assert "当前评估" in page.locator("#sourceRows").inner_text()
                assert page.locator("#relationList a").count() > 0
                assert "universal-ligament-rule" in page.locator("#proposalList").text_content()
                checks.append("real replay matches actions, regions, effects, assessments and rejected proposal")
                page.locator("#actionFilter").select_option("failed")
                assert page.locator("#actionRows tr").count() == data["summary"]["workflow"]["queue"]["failed"]
                page.locator("#actionFilter").select_option("all")
                page.locator("#keyframes button").filter(has_text="评估生效").click()
                assert "evaluator_effect_checked" in page.locator("#canvasStatus").inner_text()
                page.locator("#keyframes button").filter(has_text="最终").click()
                page.screenshot(path=str(args.output / "desktop-active.png"), full_page=True)
                page.set_viewport_size({"width":390, "height":844})
                page.wait_for_timeout(150)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                page.screenshot(path=str(args.output / "mobile-active.png"), full_page=True)
                page.set_viewport_size({"width":1512, "height":1100})
                checks.append("active keyframes, failure filtering and 390px layout")

                with page.expect_download() as downloaded:
                    page.locator("#exportJson").click()
                export = args.output / "active-download.json"
                downloaded.value.save_as(str(export))
                package = json.loads(export.read_text(encoding="utf-8"))
                assert package["schema_version"] == "3"
                assert package["actions"] == data["actions"]
                page.locator("#importTrace").set_input_files(str(export))
                page.wait_for_function("document.querySelector('#modeLabel').textContent.includes('来源未验证')")
                expect(page.locator("#pauseWorkflow")).to_be_disabled()
                expect(page.locator("#actionRows tr")).to_have_count(len(data["actions"]))
                checks.append("schema3 roundtrip preserves actions and report with read-only import")

                load("browser_fixture")
                assert page.locator("#modeLabel").inner_text() == "离线夹具"
                page.locator("#pauseWorkflow").click()
                page.wait_for_function("campaign.summary.workflow.paused && !controlBusy")
                page.locator("#actionFilter").select_option("failed")
                page.locator(".retry-action").first.click()
                page.wait_for_function("campaign.actions.some(a => a.status === 'pending') && !controlBusy")
                page.locator("#resumeWorkflow").click()
                page.wait_for_function("!controlBusy && campaign.summary.workflow.queue.deferred > 0")
                assert not page.locator("#errorBox").is_visible()
                page.locator("#budgetKind").select_option("read_budget")
                page.locator("#budgetLimit").fill(str(read_used + 2))
                page.locator("#updateBudget").click()
                page.wait_for_function("limit => !controlBusy && campaign.summary.workflow.limits.read === limit", arg=read_used + 2)
                page.locator("#resumeWorkflow").click()
                page.wait_for_function("!controlBusy && campaign.summary.stop_reason === 'host_actions_pending'")
                assert "read" in page.locator("#pendingList").inner_text()
                assert not page.locator("#errorBox").is_visible()
                checks.append("fixture pause, retry, budget deferral, budget increase and external handoff")
                # A small imported package must clear the preceding action queue.
                minimal = args.output / "minimal-import.json"
                minimal.write_text(json.dumps({"run_id":"minimal", "frames":[{"nodes":[], "agents":[]}]}), encoding="utf-8")
                page.locator("#importTrace").set_input_files(str(minimal))
                page.wait_for_function("document.querySelector('#runId').textContent === 'minimal'")
                assert page.locator("#actionCount").inner_text() == "0 / 0"
                assert not page.locator("#workflowPanel").is_visible()
                checks.append("import clears stale queue and controls")
                browser.close()
            assert not errors, errors
            result = {"ok":True, "checks":checks, "browser_errors":errors, "campaign":args.campaign}
            (args.output / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=True))
        finally:
            http.shutdown()
            http.server_close()
            thread.join()
            server_module.ARTIFACTS = original_artifacts


if __name__ == "__main__":
    main()
