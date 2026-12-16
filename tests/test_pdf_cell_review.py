"""The source-image channel stays a Mac source trial and is not in the 0.2.1 package.

Its reasons are facts of this repository: the shipped model set has no vision
projector, and the channel reads through the plugin tool, not /mcp.
"""
import json
from pathlib import Path
from types import SimpleNamespace

from app.services import pdf_cell_review as cells


ROOT = Path(__file__).resolve().parents[1]


def test_shipped_model_set_has_no_vision_projector():
    manifest = json.loads((ROOT / "desktop" / "model-manifest.json").read_text())

    assert [item["id"] for item in manifest["files"]] == ["d1-2b", "d3-nano", "qwen35-9b", "qwen3-embedding-06b"]
    assert not any("mmproj" in item["name"].lower() for item in manifest["files"])


def test_observation_receipt_names_the_plugin_channel_and_why_it_is_not_shipped(tmp_path):
    calls = []

    class Provider:
        official_review_receipt = {"tool_count": 1, "witness": {"png_sha256": "c" * 64}}

        def _review(self, question, pages, read, fresh, scope, **options):
            calls.append((question, pages, options))
            return {"reading": "合成读数"}

    scope = SimpleNamespace(case="7", source="a" * 32, question="合成：读出该原格的可见内容。",
                            pixels=lambda label: None, fresh=lambda: None, claim_once=lambda directory: None)
    cell = cells.ApprovedCell(scope, Provider, tmp_path / "claims", lambda: True)

    observed = cell.observe("7", "a" * 32)

    # The image exchange answers exactly one read.
    assert calls == [("合成：读出该原格的可见内容。", ["P1"], {"tool_budget": 1})]
    assert observed["channel"] == {"transport": "plugin_tool", "distribution": "mac_source_trial_only",
                                   "reason": "no_vision_projector_in_shipped_models"}
    assert (observed["proposal"], observed["image_received"], observed["formal_adoption"]) == (
        {"reading": "合成读数"}, True, False)
