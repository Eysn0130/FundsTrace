"""The knowledge relay: keys, roles, the Harness budget, params and holding batch work."""
from contextlib import suppress
from http.client import HTTPConnection
import json
import socket
import time
import threading

import pytest

from app.services.knowledge.models import Yield, fixed_params
from app.services.knowledge.relay import Relay, unanswered


class Reply:
    def __init__(self, body=None, *, lines=None):
        self.status = 200
        self.lines = lines
        self.body = json.dumps(body or {"choices": [{"finish_reason": "stop"}],
                                        "usage": {"prompt_tokens": 3, "completion_tokens": 2}}).encode()

    def getheader(self, name, default=None):
        return "text/event-stream" if self.lines else "application/json"

    def read(self):
        return self.body

    def __iter__(self):
        return iter(self.lines)


class Upstream:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.seen = []

    def __call__(self, role, path, body):
        self.seen.append((role, path, json.loads(json.dumps(body))))
        outcome = self.outcomes.pop(0) if self.outcomes else Reply()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def post(relay, path, body, key):
    conn = HTTPConnection("127.0.0.1", relay.port, timeout=10)
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    conn.request("POST", path, json.dumps(body).encode(), headers)
    res = conn.getresponse()
    data = res.read()
    conn.close()
    return res.status, data


def chat(**extra):
    return {"messages": [{"role": "user", "content": "q"}], **extra}


def test_keys_paths_and_body_limit():
    upstream = Upstream()
    with Relay(upstream, "engine-key", model="chat-m", embedding="embed-m") as relay:
        assert post(relay, "/v1/chat/completions", chat(), None)[0] == 401
        assert post(relay, "/v1/chat/completions", chat(), "other")[0] == 401
        assert post(relay, "/v1/models", chat(), "engine-key")[0] == 404
        # The Harness key cannot embed.
        assert post(relay, "/v1/embeddings", {"input": "x"}, relay.dsh_key)[0] == 404
        with socket.create_connection(("127.0.0.1", relay.port)) as raw:
            raw.sendall(b"POST /v1/chat/completions HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer engine-key\r\n"
                        b"Content-Length: 4194305\r\n\r\n")
            assert b" 413 " in raw.recv(200)
        assert upstream.seen == []
        assert post(relay, "/v1/embeddings", {"input": "x", "model": "any"}, "engine-key")[0] == 200
        assert post(relay, "/v1/chat/completions", chat(), "engine-key")[0] == 200
    assert [s[:2] for s in upstream.seen] == [("embedding", "/v1/embeddings"), ("wiki", "/v1/chat/completions")]
    assert upstream.seen[0][2]["model"] == "embed-m"
    wiki = upstream.seen[1][2]
    # The trial's values are the default params.
    assert wiki["model"] == "chat-m" and wiki["temperature"] == 0 and wiki["seed"] == 20261122
    assert wiki["chat_template_kwargs"] == {"enable_thinking": False} and wiki["max_tokens"] == 2048
    assert relay.summarize() == {"count": 2, "failed": 0, "inflight": 0, "embedding": 1, "wiki": 1, "dsh": 0}
    assert relay.calls[1]["prompt_tokens"] == 3 and relay.calls[1]["finish"] == "stop"


def test_index_only_refuses_generation_and_params_hook_is_per_role():
    upstream = Upstream()
    hook = fixed_params({"wiki": {"temperature": 0.6, "max_tokens": 512}})
    with Relay(upstream, "k", model="m", embedding="e", generation=False) as relay:
        assert post(relay, "/v1/chat/completions", chat(), "k")[0] == 403
    with Relay(upstream, "k", model="m", params=hook) as relay:
        assert post(relay, "/v1/embeddings", {"input": "x"}, "k")[0] == 403  # no embedding model
        post(relay, "/v1/chat/completions", chat(max_tokens=100), "k")
        post(relay, "/v1/chat/completions", chat(max_completion_tokens=4000), "k")
        relay.start_question([])
        post(relay, "/v1/chat/completions", chat(), relay.dsh_key)
    small, capped, harness = (s[2] for s in upstream.seen)
    assert small["temperature"] == 0.6 and small["max_tokens"] == 100 and "seed" not in small
    assert capped["max_tokens"] == 512 and "max_completion_tokens" not in capped
    assert "temperature" not in harness and "max_tokens" not in harness


def tool_round(n):
    messages = [{"role": "user", "content": "q"}]
    for i in range(n):
        messages.append({"role": "assistant", "tool_calls": [
            {"id": f"c{i}", "function": {"name": "mcp__fundstrace__search_knowledge", "arguments": "{}"}}]})
        messages.append({"role": "tool", "tool_call_id": f"c{i}", "content": f"原文 {i}"})
    return {"messages": messages, "tools": [{"function": {"name": "mcp__fundstrace__search_knowledge"}}]}


def test_harness_budget_final_only_and_evidence():
    upstream = Upstream()
    with Relay(upstream, "k", model="m") as relay:
        relay.start_question([])
        codes = [post(relay, "/v1/chat/completions", tool_round(n), relay.dsh_key)[0] for n in range(4)]
        assert codes == [200, 200, 200, 422]
        old = relay.dsh_key
        relay.start_question([])
        # A new question gets a new key and a new budget.
        assert post(relay, "/v1/chat/completions", chat(), old)[0] == 401
        assert post(relay, "/v1/chat/completions", chat(), relay.dsh_key)[0] == 200
    sent = [s[2] for s in upstream.seen]
    assert len(sent) == 4
    assert "tool_choice" not in sent[1] and sent[2]["tool_choice"] == "none"
    calls = [c for c in relay.calls if c["role"] == "dsh"]
    assert calls[2]["final_only"] and calls[2]["tool_replies"] == 2 and calls[2]["source_replies"] == 2
    assert calls[1]["invoked"] == ["mcp__fundstrace__search_knowledge"]
    assert calls[3]["code"] == 422


def test_streaming_passes_through():
    lines = [b'data: {"choices":[{"delta":{"content":"a"}}]}\n', b"\n",
             b'data: {"choices":[{"finish_reason":"stop"}],"usage":{"completion_tokens":5}}\n', b"data: [DONE]\n"]
    with Relay(Upstream(Reply(lines=lines)), "k", model="m") as relay:
        status, data = post(relay, "/v1/chat/completions", chat(stream=True), "k")
    assert status == 200 and data == b"".join(lines)
    assert relay.calls[0]["completion_tokens"] == 5 and relay.calls[0]["stream"] is True


class CutReply(Reply):
    def read(self):
        raise Yield(0.05)


def test_batch_holds_and_resends_the_same_body():
    upstream = Upstream(Yield(0.05), CutReply(), Reply({"ok": 1}))
    with Relay(upstream, "k", model="m", priority="batch") as relay:
        status, data = post(relay, "/v1/chat/completions", chat(), "k")
    assert status == 200 and json.loads(data) == {"ok": 1}
    assert len(upstream.seen) == 3 and upstream.seen[0] == upstream.seen[1] == upstream.seen[2]
    assert relay.calls[0]["held"] == 2 and relay.calls[0]["code"] == 200


def test_a_question_waits_while_the_model_loads():
    # The Harness ends a question on its first refusal, and a cold Qwen start outlasts the host's own wait.
    upstream = Upstream(Yield(0.05), Yield(0.05), Reply({"ok": 1}))
    with Relay(upstream, "k", model="m") as relay:
        status, data = post(relay, "/v1/chat/completions", chat(), "k")
    assert status == 200 and json.loads(data) == {"ok": 1}
    assert len(upstream.seen) == 3 and upstream.seen[0] == upstream.seen[2]
    assert relay.calls[0]["held"] == 2 and relay.calls[0]["code"] == 200


def test_a_question_stops_waiting_at_its_limit_with_retry_later():
    from app.services.knowledge.relay import FOREGROUND_WAIT
    upstream = Upstream(Yield(FOREGROUND_WAIT + 1))
    with Relay(upstream, "k", model="m") as relay:
        conn = HTTPConnection("127.0.0.1", relay.port, timeout=10)
        conn.request("POST", "/v1/chat/completions", json.dumps(chat()).encode(),
                     {"Authorization": "Bearer k", "Content-Type": "application/json"})
        res = conn.getresponse()
        assert res.status == 503 and res.getheader("Retry-After") == str(FOREGROUND_WAIT + 1)
        conn.close()
    assert len(upstream.seen) == 1 and relay.calls[0]["code"] == 503


def test_a_question_cut_after_its_answer_began_is_not_sent_again():
    class Cut(Reply):
        def __iter__(self):
            yield b'data: {"choices":[{"delta":{"content":"a"}}]}\n'
            raise OSError("cut")
    upstream = Upstream(Cut(lines=[b""]), Reply())
    with Relay(upstream, "k", model="m") as relay:
        status, _ = post(relay, "/v1/chat/completions", chat(stream=True), "k")
    assert status == 200 and len(upstream.seen) == 1


def test_closing_ends_a_held_batch_request():
    import threading
    upstream = Upstream(*[Yield(30)] * 3)
    relay = Relay(upstream, "k", model="m", priority="batch").__enter__()
    result = {}
    thread = threading.Thread(target=lambda: result.update(code=post(relay, "/v1/chat/completions", chat(), "k")[0]))
    thread.start()
    while not upstream.seen:
        pass
    relay.__exit__()
    thread.join(10)
    assert result["code"] == 503


def test_unknown_priority_is_refused():
    with pytest.raises(ValueError):
        Relay(Upstream(), "k", model="m", priority="urgent")


def test_after_the_model_failed_further_requests_are_refused_without_a_model_call():
    from app.services.knowledge.relay import MODEL_FAILURES
    upstream = Upstream(*[Yield(0.01, failed=True)] * MODEL_FAILURES)
    with Relay(upstream, "k", model="m", embedding="e", priority="batch") as relay:
        status, _ = post(relay, "/v1/chat/completions", chat(), "k")
        assert status == 502 and relay.model_failed and len(upstream.seen) == MODEL_FAILURES
        # The engine retries and embeds on: answered at once, no model is asked (and none restarted).
        for path in ("/v1/chat/completions", "/v1/embeddings"):
            status, _ = post(relay, path, {"input": "x"} if "embed" in path else chat(), "k")
            assert status == 502
    assert len(upstream.seen) == MODEL_FAILURES and [c["code"] for c in relay.calls] == [502, 502, 502]


def test_the_servers_own_prefill_and_generation_times_are_kept():
    reply = Reply({"choices": [{"finish_reason": "stop"}], "usage": {"prompt_tokens": 3, "completion_tokens": 2},
                   "timings": {"prompt_ms": 1234.6, "predicted_ms": 56.2, "prompt_n": 3}})
    with Relay(Upstream(reply), "k", model="m", priority="batch") as relay:
        assert post(relay, "/v1/chat/completions", chat(), "k")[0] == 200
    [call] = relay.calls
    assert (call["prompt_ms"], call["predicted_ms"]) == (1235, 56) and "prompt_n" not in call
    # A value that is not a finite number is left out rather than failing the request.
    odd = Reply({"choices": [{"finish_reason": "stop"}], "timings": {"prompt_ms": float("nan"),
                                                                    "predicted_ms": float("inf")}})
    with Relay(Upstream(odd), "k", model="m", priority="batch") as relay:
        assert post(relay, "/v1/chat/completions", chat(), "k")[0] == 200
    assert "prompt_ms" not in relay.calls[0] and "predicted_ms" not in relay.calls[0]


@pytest.mark.parametrize("timings", ["raw", [1], {"prompt_ms": 10**400, "predicted_ms": True}])
def test_bad_stats_never_mask_truncation_or_copy_raw_values(timings):
    from app.services.knowledge.relay import _observe
    from app.services.knowledge.worker import timeline
    event = {"role": "wiki"}
    _observe(event, json.dumps({"timings": timings, "usage": {"prompt_tokens": "raw"},
                                "choices": [{"finish_reason": "length"}]}))
    _observe(event, b'{"choices":[{"finish_reason":"raw"}],"usage":["prompt_tokens"]}')
    assert timeline([event], 1) == [{"role": "wiki", "finish": "length"}]


def test_only_a_request_without_any_whole_answer_is_missing():
    def call(sha, code=200, **more):
        return {"role": "embedding", "sha256": sha, "code": code, **more}

    # The engine broke off after its own limit and asked again with the same body.
    assert unanswered([call("a", transport="BrokenPipeError"), call("a", 503), call("a"), call("b")]) is None
    assert unanswered([call("a"), call("a", transport="BrokenPipeError")]) is None
    assert unanswered([call("a"), call("b", 503)]) == "request"
    assert unanswered([call("a", finish="length"), call("b", 502)]) == "length"
    assert unanswered([call("a", 503), {"role": "wiki", "sha256": "a", "code": 200}]) == "request"
    assert unanswered([{"role": "embedding", "sha256": "a"}]) == "request"
    # A cut answer was delivered, so a whole one for the same body does not undo it.
    assert unanswered([call("a"), call("a", finish="length")]) == "length"
    assert unanswered([call("a", finish="length"), call("a")]) == "length"


def test_a_request_held_for_other_work_shows_as_waiting():
    relay = Relay(None, "engine-key", model="chat-m", embedding="embed-m", priority="batch")
    working, held, wait = [], [], relay.turn.wait

    def hold(seconds):
        held.append(relay.waiting)
        return wait(seconds)

    def upstream(role, path, body):
        working.append(relay.waiting)
        if len(working) in (1, 4):
            raise Yield(0.1, busy=True)
        if len(working) == 2:
            raise Yield(0.1)
        if len(working) == 5:
            raise ConnectionResetError
        return Reply()

    relay.upstream = upstream
    relay.turn.wait = hold
    with relay:
        # Refused for other work, then for a model that is still loading, then answered.
        assert post(relay, "/v1/embeddings", {"input": "x"}, "engine-key")[0] == 200
        assert held == [True, False] and relay.waiting is False
        # Refused for other work, then broken off: the wait is over all the same.
        assert post(relay, "/v1/embeddings", {"input": "y"}, "engine-key")[0] == 502
        assert held == [True, False, True] and relay.waiting is False
    # Never shown while the model works on this very request.
    assert working == [False] * 5


def test_requests_of_a_stopped_engine_do_not_count_against_the_next_file():
    """Two requests of one document: one gives the model up, the other still waits for it when the engine is stopped."""
    starts = []

    def upstream(_role, _path, _params):
        starts.append(1)
        time.sleep(.05)
        raise Yield(.2, failed=True)

    with Relay(upstream, "k", model="m", embedding="e", priority="batch") as relay:
        def engine_request(text):
            with suppress(OSError):
                post(relay, "/v1/embeddings", {"input": [text]}, "k")
        old = [threading.Thread(target=engine_request, args=(text,)) for text in ("a", "b")]
        for thread in old:
            thread.start()
        while not relay.model_failed:
            time.sleep(.01)
        relay.abandon()
        assert relay.summarize()["inflight"] == 0 and not relay.held
        made = len(starts)
        time.sleep(.5)
        assert len(starts) == made and relay.failures == 0 and not relay.model_failed
        for thread in old:
            thread.join(5)


def test_a_request_the_model_works_on_ends_before_the_next_file_starts():
    began, done = threading.Event(), threading.Event()

    def upstream(_role, _path, _params):
        began.set()
        time.sleep(.4)
        done.set()
        return Reply({"ok": 1})

    with Relay(upstream, "k", model="m", embedding="e", priority="batch") as relay:
        old = threading.Thread(target=post, args=(relay, "/v1/embeddings", {"input": ["a"]}, "k"))
        old.start()
        began.wait(5)
        relay.abandon()
        assert done.is_set() and relay.serial.acquire(blocking=False)
        relay.serial.release()
        old.join(5)
