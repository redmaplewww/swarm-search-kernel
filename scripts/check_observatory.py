"""Browser acceptance of the saved real campaign; no live searches or paid API calls."""
import argparse
import json
import sys
from pathlib import Path
from threading import Thread
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qsl, urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import expect, sync_playwright


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url")
    parser.add_argument("--campaign", default="md_fracture_host_campaign_2026-11-01")
    parser.add_argument("--output",type=Path,default=Path("artifacts/campaign_development_2026-11-01/browser"))
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    server=None
    if not args.url:
        from visualizer_server import Handler
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        Thread(target=server.serve_forever,daemon=True).start()
        args.url=f"http://127.0.0.1:{server.server_port}/visualizer/"
    checks=[];errors=[]
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            page=browser.new_page(viewport={"width":1512,"height":1100},device_scale_factor=1)
            page.on("pageerror",lambda e:errors.append(str(e)))
            page.on("console",lambda m:errors.append(m.text) if m.type=="error" and "favicon" not in m.text else None)
            page.on("response",lambda response:errors.append(f"HTTP {response.status}: {response.url}")
                    if response.status>=400 and not response.url.endswith('/favicon.ico')
                    and not (response.status==400 and response.url.endswith('/api/run')) else None)
            initial_url = urlsplit(args.url)
            query = dict(parse_qsl(initial_url.query))
            query["run"] = args.campaign
            page.goto(initial_url._replace(query=urlencode(query)).geturl(), wait_until="domcontentloaded")
            page.wait_for_function(
                "id => Array.from(document.querySelector('#runSelect').options).some(option => option.value === id)",
                arg=args.campaign, timeout=120_000,
            )
            # Reconnaissance before actions: retain the rendered DOM and screenshot.
            page.screenshot(path=str(args.output/"initial.png"),full_page=True)
            (args.output/"initial.html").write_text(page.content(),encoding="utf-8")
            page.locator("#runSelect").select_option(args.campaign)
            page.locator("#loadRun").click()
            page.wait_for_function("id => document.querySelector('#runId').textContent === id",arg=args.campaign)
            page.wait_for_function("document.querySelectorAll('#sourceRows tr').length > 1")
            data=page.request.get(args.url.split('/visualizer')[0]+"/api/campaign?id="+args.campaign).json()
            summary=data["summary"];frames=data["trace"]["frames"]
            assert page.locator("#modeLabel").inner_text()=="真实搜索"
            expect(page.locator("#sourceRows tr")).to_have_count(summary["source_urls"], timeout=120_000)
            expect(page.locator(".node-hit")).to_have_count(len(frames[-1]["nodes"]), timeout=120_000)
            assert not page.locator("#errorBox").is_visible()
            checks.append("real campaign/source/ledger counts match")
            page.locator("#sourceFilter").select_option("relevant")
            assert page.locator("#sourceRows tr").count()==summary["relevant_reviews"]
            page.locator("#sourceFilter").select_option("uncertain")
            assert page.locator("#sourceRows").inner_text().find("access_blocked")>=0
            page.locator("#sourceFilter").select_option("all")
            page.locator("#sourceSearch").fill("no-such-source-fixture")
            assert "没有符合" in page.locator("#sourceRows").inner_text()
            page.locator("#sourceSearch").fill("")
            checks.append("review filters and empty results")
            page.locator(".node-hit").first.click(force=True)
            assert not page.locator("#pointDetail").get_attribute("class").endswith("empty")
            page.locator("#stepBack").click()
            expect(page.locator("#timeline")).to_have_value(str(len(frames)-2))
            page.locator("#timeline").evaluate("el=>{el.value=0;el.dispatchEvent(new Event('input'));}")
            expect(page.locator(".node-hit")).to_have_count(len(frames[0]["nodes"]))
            page.locator("#timeline").evaluate("el=>{el.value=el.max;el.dispatchEvent(new Event('input'));}")
            checks.append("node detail, single step and timeline history")
            page.locator('#keyframes button').filter(has_text='首次入账').click()
            expected=next(f for f in frames if f['kind']=='candidates_ingested')
            expect(page.locator(".node-hit")).to_have_count(len(expected["nodes"]))
            page.locator('#keyframes button').filter(has_text='最终').click()
            checks.append("process keyframes map to recorded states")
            assert summary["goal"] in page.locator("#reportText").text_content()
            with page.expect_download() as download:
                page.locator("#exportJson").click()
            export_path=args.output/"download.json";download.value.save_as(str(export_path))
            exported=json.loads(export_path.read_text(encoding="utf-8"))
            assert exported["summary"]["source_urls"]==summary["source_urls"]
            assert len(exported["frames"])==len(frames)
            page.locator("#importTrace").set_input_files(str(export_path))
            page.wait_for_function("document.querySelector('#modeLabel').textContent.includes('来源未验证')")
            assert page.locator("#sourceRows tr").count()==summary["source_urls"]
            checks.append("report text, export and import roundtrip")
            # Hostile strings are rendered literally and non-http links disabled.
            hostile={"run_id":"fixture-import", "frames":[{"seq":1,"nodes":[{"id":"unsafe","x":.5,"y":.5,"title":"<img src=x onerror=window.injected=true>","source":"javascript:window.injected=true"}],"agents":[]}]}
            fixture=args.output/"hostile-import.json";fixture.write_text(json.dumps(hostile),encoding="utf-8")
            page.locator("#importTrace").set_input_files(str(fixture))
            page.wait_for_function("document.querySelector('#runId').textContent==='fixture-import'")
            page.locator(".node-hit").click(force=True)
            assert page.locator("#pointDetail img").count()==0
            assert not page.evaluate("Boolean(window.injected)")
            assert page.locator("#pointDetail a").get_attribute("href")=="#"
            checks.append("source strings escape HTML and unsafe links")
            page.locator("#loadRun").click()
            page.wait_for_function("document.querySelector('#modeLabel').textContent==='真实搜索'")
            page.locator("#runCodex").click()
            page.wait_for_selector("#errorBox:not([hidden])")
            assert "goal is required" in page.locator("#errorBox").inner_text()
            checks.append("invalid start reports error without a synthetic run")
            page.locator("#loadRun").click()
            page.wait_for_function("document.querySelector('#errorBox').hidden")
            page.locator(".node-hit").nth(1).click(force=True)
            page.screenshot(path=str(args.output/"desktop-real.png"),full_page=True)
            page.set_viewport_size({"width":390,"height":844})
            page.wait_for_timeout(200)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
            page.screenshot(path=str(args.output/"mobile-real.png"),full_page=True)
            checks.append("desktop and 390px layout without page overflow")
            page.set_viewport_size({"width":1512,"height":1100})
            page.locator('#liveBridge').click()
            page.request.post(args.url.split('/visualizer')[0]+'/api/ingest',data={
                'kind':'fixture_live_event','run_id':'external-fixture','source_mode':'external',
                'nodes':[],'agents':[],'reason':'offline browser fixture'})
            page.wait_for_function("document.querySelector('#canvasStatus').textContent==='fixture_live_event'")
            assert '来源未验证' in page.locator('#modeLabel').inner_text()
            page.locator('#loadRun').click()
            page.wait_for_function("document.querySelector('#modeLabel').textContent==='真实搜索'")
            checks.append('legacy event bridge receives SSE without claiming campaign provenance')
            page.locator("#demoRun").click()
            page.wait_for_function("document.querySelector('#modeLabel').textContent.includes('合成演示')")
            page.wait_for_selector(".node-hit")
            assert "不生成研究报告" in page.locator("#reportText").text_content()
            page.screenshot(path=str(args.output/"demo-labeled.png"),full_page=True)
            page.locator("#loadRun").click()
            page.wait_for_function("document.querySelector('#modeLabel').textContent==='真实搜索'")
            page.wait_for_timeout(250)
            assert page.locator(".node-hit").count()==len(frames[-1]["nodes"])
            checks.append("demo is explicit and cannot contaminate real replay")
            browser.close()
        # Expected invalid-start response is tested above; Chromium logs it as an error.
        errors=[e for e in errors if "400 (Bad Request)" not in e and "404 (Not Found)" not in e]
        assert not errors, errors
        result={"ok":True,"checks":checks,"browser_errors":errors,"campaign":args.campaign}
        (args.output/"results.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
        print(json.dumps(result,ensure_ascii=True))
    finally:
        if server:server.shutdown();server.server_close()


if __name__=="__main__":main()
