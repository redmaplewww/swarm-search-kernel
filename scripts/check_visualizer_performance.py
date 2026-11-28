"""Measure the real replay with one disposable headless browser."""
import argparse
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--campaign", default="md_fracture_micro_2026-11-09")
    parser.add_argument("--output", type=Path, default=Path("artifacts/frontend_performance_2026-11-09"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1512, "height": 1100}, device_scale_factor=3)
        page.set_default_timeout(120_000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_init_script("""window.paintCount = 0;
            const clear = CanvasRenderingContext2D.prototype.clearRect;
            CanvasRenderingContext2D.prototype.clearRect = function(...args) {
                window.paintCount++;
                return clear.apply(this, args);
            };""")
        cdp = page.context.new_cdp_session(page)
        cdp.send("Performance.enable")
        started = time.perf_counter()
        page.goto(args.url + "/visualizer/?run=" + args.campaign, wait_until="domcontentloaded")
        page.wait_for_function("id => document.querySelector('#runId').textContent === id && document.querySelector('#reportText').textContent.includes(id)", arg=args.campaign)
        page.wait_for_function("document.querySelector('#nodeOverlay').children.length > 0")
        load_seconds = time.perf_counter() - started
        page.wait_for_timeout(250)
        before = page.evaluate("paintCount")
        metrics_before = {item["name"]: item["value"] for item in cdp.send("Performance.getMetrics")["metrics"]}
        page.wait_for_timeout(2000)
        metrics_after = {item["name"]: item["value"] for item in cdp.send("Performance.getMetrics")["metrics"]}
        idle_paints = page.evaluate("paintCount") - before
        assert idle_paints == 0, idle_paints
        assert page.evaluate("canvas.width / canvas.clientWidth") <= 1.51
        assert page.evaluate("Math.abs(canvas.height - canvas.clientHeight * Math.min(devicePixelRatio, 1.5)) <= 2")
        frame_count = page.evaluate("state.frames.length")
        assert frame_count == len(page.request.get(args.url + "/api/campaign?id=" + args.campaign + "&view=replay").json()["trace"]["frames"])
        # Repeated nodes share the same objects after decoding the wire format.
        assert page.evaluate("campaign.trace.encoding") == "shared-sections-v1"
        page.locator("#keyframes button").filter(has_text="起点").click()
        page.wait_for_function("state.cursor === 0 && document.querySelector('#timeline').value === '0'")
        page.locator("#playToggle").click()
        page.wait_for_function("state.cursor > 0")
        page.evaluate("""Object.defineProperty(document, 'hidden', {configurable: true, value: true});
            document.dispatchEvent(new Event('visibilitychange'));""")
        hidden_cursor = page.evaluate("state.cursor")
        hidden_paints = page.evaluate("paintCount")
        page.wait_for_timeout(800)
        assert page.evaluate("state.cursor") == hidden_cursor
        assert page.evaluate("paintCount") == hidden_paints
        page.evaluate("""delete document.hidden;
            document.dispatchEvent(new Event('visibilitychange'));""")
        page.wait_for_function("cursor => state.cursor > cursor", arg=hidden_cursor)
        page.locator("#playToggle").click()
        page.wait_for_timeout(180)
        paused = page.evaluate("paintCount")
        page.wait_for_timeout(750)
        assert page.evaluate("paintCount") == paused
        page.locator("#keyframes button").filter(has_text="最终").click()
        page.wait_for_function("state.cursor === state.frames.length - 1")
        page.locator("#nodeOverlay button").first.click()
        page.wait_for_function("document.querySelector('#pointDetail').textContent.includes('D0')")
        assert "D0" in page.locator("#pointDetail").inner_text()
        assert page.evaluate("Math.abs(canvas.height - canvas.clientHeight * Math.min(devicePixelRatio, 1.5)) <= 2")
        page.locator(".stage").screenshot(path=str(args.output / "optimized.png"))
        resource = page.evaluate("performance.getEntriesByType('resource').find(entry => entry.name.includes('/api/campaign?'))?.encodedBodySize")
        result = {"frames": frame_count, "idle_paints_in_2_seconds": idle_paints,
            "idle_main_thread_seconds": metrics_after["TaskDuration"] - metrics_before["TaskDuration"],
            "js_heap_bytes": metrics_after["JSHeapUsedSize"], "replay_response_bytes": resource,
            "load_seconds": load_seconds, "errors": errors}
        assert not errors, errors
        (args.output / "metrics.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2))
        browser.close()


if __name__ == "__main__":
    main()
