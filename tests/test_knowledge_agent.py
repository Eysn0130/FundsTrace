"""The per-question Harness profile is the product's review profile, pointed at one library."""
from pathlib import Path

import pytest

from app.services.knowledge import agent

REVIEW_PROFILE = Path(__file__).resolve().parents[1] / "desktop/review-runtime/profile/cordis.patch.yml"


def test_review_profile_is_pointed_at_the_library_and_model():
    text = agent.profile_text(REVIEW_PROFILE.read_text("utf8"), "qwen35-4b")
    assert "process.env.KB_MCP_URL" in text and "'Bearer ' + process.env.KB_MCP_KEY" in text
    assert "qwen35-9b" not in text and text.count("qwen35-4b") == 2 and "maxTokens: 768" in text
    # The model still goes through the relay's per-question gate.
    assert "Number(process.env.FUNDS_TRACE_REVIEW_GATE) + '/v1'" in text


def test_a_changed_profile_is_refused():
    with pytest.raises(RuntimeError, match="profile changed"):
        agent.profile_text("- insert: []\n", "qwen35-4b")


def test_unverified_harness_is_refused(tmp_path):
    with pytest.raises(RuntimeError, match="DSH inventory verification failed"):
        agent.check_runtime({"files": tmp_path, "node": tmp_path / "node", "profile": tmp_path})


def test_an_answer_whose_search_lost_its_vectors_is_not_shown_as_complete():
    from app.services.knowledge.agent import vectors_used
    ok = {"role": "embedding", "code": 200, "ms": 12}
    dsh = {"role": "dsh", "code": 200, "ms": 900}
    assert vectors_used([ok, dsh], ["mcp__fundstrace__search_knowledge"])
    # The engine fell back to keywords: the query embedding failed, was cut, or never came back.
    assert not vectors_used([{**ok, "code": 503}, dsh], ["mcp__fundstrace__search_knowledge"])
    assert not vectors_used([{**ok, "cut": True}, dsh], ["mcp__fundstrace__search_knowledge"])
    assert not vectors_used([{"role": "embedding"}, dsh], ["mcp__fundstrace__search_knowledge"])
    # A search with no query embedding at all ran on keywords alone.
    assert not vectors_used([dsh], ["mcp__fundstrace__search_knowledge"])
    # Reading a Wiki page needs no embedding.
    assert vectors_used([dsh], ["mcp__fundstrace__read_wiki"])


def test_the_harness_exit_reason_is_kept_as_codes_only():
    # The Harness's own lines, as it writes them when the model or the library's tools refuse.
    loading = b'dsh: SERVER: 503: {"type":"loading","message":"The local model is loading"}\n'
    assert agent.harness_reason(loading) == "SERVER_503"
    assert agent.harness_reason(b"dsh: SERVER: 503 status code (no body)\n") == "SERVER_503"
    tools = (b"dsh: warning: 1 entry did not activate\n"
             b"mcp-fundstrace (@deepseek-ai/dsh-mcp-client): Error: mcp-client(fundstrace): initial connection or "
             b"tool synchronization failed\n    at Object.apply (file:///C:/Users/someone/x.js:1:1)\n"
             b"dsh: TRANSPORT: Connection error.: connect ECONNREFUSED 127.0.0.1:9\n")
    assert agent.harness_reason(tools) == "MCP_START+TRANSPORT"
    assert agent.harness_reason(b"\xff\xfe broken") == "unknown"
