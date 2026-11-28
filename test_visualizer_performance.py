"""Lossless replay transport and cache invalidation."""
import json
import os
import gzip
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.request import Request, urlopen

from visualizer_server import replay_trace
import visualizer_server


def test_shared_replay_round_trip_and_cache(tmp_path):
    nodes = [{"id": "a", "title": "metal crack", "x": .5, "y": .5}]
    trace = {"schema_version": "3", "frames": [
        {"seq": index, "nodes": nodes, "edges": [], "agents": [],
         "workflow": {"traversal": {"wave": 1}}, "custom": {"preserved": True}}
        for index in range(4)]}
    path = tmp_path / "trace.json"
    path.write_text(json.dumps(trace), encoding="utf-8")
    compact = replay_trace(tmp_path)
    decoded = []
    for frame in compact["frames"]:
        values = {key: value for key, value in frame.items() if key != "_refs"}
        values.update({field: compact["sections"][field][index] for field, index in frame["_refs"].items()})
        decoded.append(values)
    assert decoded == trace["frames"]
    assert len(compact["sections"]["nodes"]) == 1
    assert replay_trace(tmp_path) is compact
    trace["frames"][0]["seq"] = 9
    timestamp = path.stat().st_mtime_ns
    path.write_text(json.dumps(trace), encoding="utf-8")
    os.utime(path, ns=(timestamp + 1000000, timestamp + 1000000))
    assert replay_trace(tmp_path)["frames"][0]["seq"] == 9


def test_replay_gzip_and_full_export(tmp_path, monkeypatch):
    directory = tmp_path / "sample"
    directory.mkdir()
    frame = {"seq": 1, "nodes": [{"id": "origin"}], "agents": []}
    for name, value in {"campaign.json": {}, "summary.json": {"run_id": "sample"},
                        "trace.json": {"frames": [frame]}, "sources.json": [{"url": "https://example.org"}],
                        "actions.json": []}.items():
        (directory / name).write_text(json.dumps(value), encoding="utf-8")
    (directory / "report.md").write_text("saved report", encoding="utf-8")
    monkeypatch.setattr(visualizer_server, "ARTIFACTS", tmp_path)
    server = ThreadingHTTPServer(("127.0.0.1", 0), visualizer_server.Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        request = Request(base + "/api/campaign?id=sample&view=replay", headers={"Accept-Encoding": "gzip"})
        with urlopen(request) as response:
            assert response.headers["Content-Encoding"] == "gzip"
            data = json.loads(gzip.decompress(response.read()))
            assert data["trace"]["encoding"] == "shared-sections-v1"
        with urlopen(base + "/api/export?id=sample") as response:
            exported = json.load(response)
            assert exported["frames"] == [frame]
            assert exported["sources"] == [{"url": "https://example.org"}]
            assert exported["report"] == "saved report"
    finally:
        server.shutdown()
        server.server_close()


def test_workflow_writer_streams_json_without_full_string(tmp_path, monkeypatch):
    from search_domain import workflow

    def reject_full_serialization(*args, **kwargs):
        raise MemoryError("full replay strings must not be allocated")

    monkeypatch.setattr(workflow.json, "dumps", reject_full_serialization)
    value = {"unicode": "金属微观断裂", "frames": [{"seq": index} for index in range(100)]}
    path = tmp_path / "trace.json"
    workflow.write(path, value)
    assert json.loads(path.read_text(encoding="utf-8")) == value
    assert not path.with_suffix(".json.tmp").exists()
