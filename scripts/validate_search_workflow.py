"""One-command regression gate: Python suite, replay audit, syntax, UI, file manifest."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign",default="md_fracture_active_2026-11-09")
    parser.add_argument("--output",type=Path,default=Path("artifacts/chain_completion_2026-11-09/validation"))
    parser.add_argument("--quick",action="store_true",help="affected tests only; never label this full regression")
    args=parser.parse_args();output=args.output.resolve();output.mkdir(parents=True,exist_ok=True)
    tests=[sys.executable,"-m","pytest","-q"]
    if args.quick:tests += ["test_active_workflow.py","test_grammar.py","test_web_provider.py","test_campaign.py","test_host_provider.py","test_host_search_runners.py","test_bootstrap.py","test_swarm_search.py","test_open_world_development.py"]
    commands=[("python-tests",tests),("campaign-audit",[sys.executable,"-m","search_domain.campaign","check",str(ROOT/"artifacts"/args.campaign)]),
              ("app-syntax",["node","--check","visualizer/app.js"]),("controller-syntax",["node","--check","visualizer/campaign-ui.js"]),
              ("compile",[sys.executable,"-m","compileall","-q","search_domain","visualizer_server.py","visualizer_bridge.py"]),
              ("active-browser",[sys.executable,"scripts/check_active_observatory.py","--campaign",args.campaign,"--output",str(output/"active-browser")]),
              ("legacy-browser",[sys.executable,"scripts/check_observatory.py","--output",str(output/"legacy-browser")]),
              ("diagnostics",[sys.executable,"scripts/audit_unbounded_workflow.py","--output",str(output/"diagnostics")]),
              ("whitespace",["git","diff","--check"])]
    manifest={"started_at":datetime.now(timezone.utc).isoformat(),"mode":"affected" if args.quick else "full","commands":[],"ok":True}
    for label,cmd in commands:
        print(f"Starting {label}",flush=True)
        with (output/f"{label}.log").open("w",encoding="utf-8") as log:
            result=subprocess.run(cmd,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,env={**os.environ,"PYTHONIOENCODING":"utf-8","PYTHONUTF8":"1"})
        manifest["commands"].append({"label":label,"command":cmd,"exit_code":result.returncode,"log":f"{label}.log"})
        print(f"Finished {label}: {result.returncode}",flush=True)
        if result.returncode:manifest["ok"]=False
        (output/"verification.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    paths=list((ROOT/"search_domain").glob("*.py"))+list((ROOT/"visualizer").glob("*"))+list((ROOT/"scripts").glob("*observatory.py"))+[ROOT/"scripts/validate_search_workflow.py",ROOT/"test_campaign.py",ROOT/"test_active_workflow.py",ROOT/"pyproject.toml",ROOT/"visualizer_server.py",ROOT/"visualizer_bridge.py"]
    paths += [path for path in (ROOT/"artifacts"/args.campaign).rglob("*") if path.is_file() and path.suffix in {".json", ".md", ".sqlite3"}]
    manifest["sha256"]={str(p.relative_to(ROOT)).replace("\\","/"):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.is_file()}
    manifest["finished_at"]=datetime.now(timezone.utc).isoformat()
    (output/"verification.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    if not manifest["ok"]:raise SystemExit(1)


if __name__=="__main__":main()
