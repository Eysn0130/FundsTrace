"""Synthetic Windows diagnosis only. No case fixtures, payloads or raw answers in reports."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
os.environ["FUND_DATA_DIR"] = tempfile.mkdtemp(dir=os.environ["RUNNER_TEMP"])
from app.main import app
from app.services import model_runtime, official_review_host, official_review_gateway
from app.services.decisions import import_queue, review
from fastapi.testclient import TestClient

def say(*parts):
    print("SYN-check", *parts, flush=True)

def category(choice):
    return choice if choice in ("direction", "NEW", "NONE") else "other"

def run():
    packet = json.loads(Path(__file__).with_name("synthetic-packet.json").read_text(encoding="utf-8"))
    source = (root / "desktop/harness/tests/installed-model-journey.mjs").read_text(encoding="utf-8")
    sample = re.search(r"const source='([^']+)';", source)[1].replace(r"\n", "\n")
    assert "SYN-A" in sample and "SYN-B" in sample and sample.count("\n") == 6
    manifest = json.loads((root/"desktop/model-manifest.json").read_text())
    weights, verified = {}, {}
    directory = Path(tempfile.mkdtemp(dir=os.environ["RUNNER_TEMP"]))
    for item in manifest["files"]:
        file = Path(os.environ["RUNNER_TEMP"]) / item["name"]
        file = file.rename(directory / item["name"])
        assert file.stat().st_size == item["bytes"]
        with file.open("rb") as stream:
            assert hashlib.file_digest(stream, "sha256").hexdigest() == item["sha256"]
        weights[item["id"]] = dict(path=str(file), bytes=item["bytes"], sha256=item["sha256"])
        verified[file.name] = dict(bytes=file.stat().st_size, sha256=item["sha256"],
                                   mtimeMs=file.stat().st_mtime_ns / 1e6)
    (directory / "verified.json").write_text(json.dumps(dict(version=1, files=verified)))
    server = Path(os.environ["FUNDS_TRACE_LLAMA_DIR"]) / "funds-trace-llama-server.exe"
    config = dict(server=str(server), lowMemory=False, weights=weights, review=dict(
        runtime=os.environ["FUNDS_TRACE_REVIEW_FILES"], node=os.environ["FUNDS_TRACE_REVIEW_NODE"]))
    provider = official_review_gateway.OfficialReviewProvider
    first, forward, blind = provider.single_choice, provider._forward, review.choice

    def answer(self, tag, *args, **kwargs):
        result = first(self, tag, *args, **kwargs)
        say("first", tag, category(result.choice), result.confidence)
        return result

    def request(self, route, raw, **kwargs):
        body = json.loads(raw)
        expected = {**packet["body"], "repeat_penalty": 1.015}
        if body.get("json_schema"):
            say("independent", body.get("repeat_penalty"), "matches", body == expected,
                "messages", body.get("messages") == expected["messages"])
        return forward(self, route, raw, **kwargs)

    def inspect(*args, **kwargs):
        choice = blind(*args, **kwargs)
        say("blind", category(choice))
        return choice

    # The source CI fixture stages the subset separately from its pinned
    # profile and Windows support files (as in test_official_review_runtime).
    host = official_review_host.ReviewHost(config["review"]["runtime"], config["review"]["node"],
                                          root / "desktop/review-runtime/profile")
    runtime = model_runtime.ModelRuntime(config, review_host=host)
    try:
        say("runtime", runtime.status()["state"], runtime.status().get("reason"))
        assert runtime.status()["state"] == "ready"
        say("review", runtime.status()["review"]["state"])
        assert runtime.status()["review"]["state"] == "ready"
        with TestClient(app) as client, patch.object(provider, "single_choice", answer), \
                patch.object(provider, "_forward", request), patch.object(review, "choice", inspect):
            app.state.model_runtime = runtime
            cid = client.post("/api/v1/cases", json={"name":"SYN direction"}).raise_for_status().json()["id"]
            url = f"/api/v1/cases/{cid}/imports"
            preview = client.post(url+"/preview", files={"file":("SYN-MODELS.csv", sample.encode())}).raise_for_status().json()
            assert preview["column_questions"] == 3
            assert import_queue.settle(app, 900)
            r = client.get(url+"/"+preview["import_id"]+"/column-decisions",
                           params={"revision":preview["ready_evidence"]["revision"]}).raise_for_status().json()
            say("reasons", [item["reason"] for item in r["questions"]])
            assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["flows"] == 0
            assert [(d["field"], d["column"], d["admission"]) for d in r["decisions"]] == [
                ("direction", 3, "confirm_required")]
    finally:
        runtime.close()

if __name__ == "__main__":
    assert sys.platform == "win32" and os.environ.get("GITHUB_ACTIONS") == "true"
    with patch.object(official_review_host, "WINDOWS_REVIEW", True):
        run()
