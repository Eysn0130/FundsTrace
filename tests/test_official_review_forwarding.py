"""The per-review gate sends the model its own bytes, never the host's.

A scripted stand-in for the host varies how it writes one approved request. The
scripted model endpoint records the bytes that arrive. Every prompt, schema and
cell here is synthetic.
"""
from base64 import b64encode
from hashlib import sha256
from http.client import HTTPConnection
import json
from types import SimpleNamespace

import pytest

from app.services import desktop_model_trial as models, official_review_wire as wire
from app.services.official_review_gateway import OfficialReviewProvider
import test_official_review_mcp as gate


MODEL, PROMPT, ANSWER = gate.MODEL, gate.PROMPT, gate.ANSWER
TOOL, PLUGIN_TOOL = gate.TOOL, gate.PLUGIN_TOOL
FIXED = '"temperature":0,"seed":20261122,"cache_prompt":false,"chat_template_kwargs":{"enable_thinking":false}'
FIXED_NAMES = ["temperature", "seed", "cache_prompt", "chat_template_kwargs"]
HEAD = ('{"model":"qwen35-9b","stream":true,"store":false,"max_tokens":256,"messages":[{"role":"user","content":"'
        + PROMPT + '"}],"stream_options":{"include_usage":true},')
GOLDEN_WITHOUT_TOOL = (HEAD + FIXED + "}").encode()
GOLDEN_WITH_TOOL = (
    HEAD + '"tools":[{"type":"function","function":{"name":"mcp__fundstrace__read_source_witness","description":'
    '"Read one registered column page of the active source when more evidence is needed.","parameters":'
    '{"type":"object","additionalProperties":false,"required":["page"],"properties":{"page":{"type":"string",'
    '"enum":["P17","P33"]}}}}}],' + FIXED + ',"parallel_tool_calls":false}').encode()
SCHEMA = {"type": "object", "properties": {"account_column": {"type": "string", "enum": ["C17", "C18", "DEFER"]}},
          "required": ["account_column"], "additionalProperties": False}


def _reversed(value):
    if isinstance(value, dict):
        return {key: _reversed(item) for key, item in reversed(value.items())}
    return [_reversed(item) for item in value] if isinstance(value, list) else value


def _plain_opening(request):
    return {**request, "messages": [{"role": "user", "content": PROMPT}, *request["messages"][1:]]}


# Ways a host may write one and the same approved request.
WRITINGS = {
    "compact": lambda request: json.dumps(request, ensure_ascii=False, separators=(",", ":")),
    "indented": lambda request: json.dumps(request, ensure_ascii=False, indent=3),
    "sorted_keys_escaped_text": lambda request: json.dumps(request, sort_keys=True),
    "reversed_keys_odd_whitespace": lambda request: "\r\n " + json.dumps(
        _reversed(request), ensure_ascii=False, separators=(" ,\t", "\n: ")) + "\n",
}
CHAT_WRITINGS = {**WRITINGS, "opening_turn_as_text": lambda request: json.dumps(_plain_opening(request))}


def _post(session, path, text):
    conn = HTTPConnection("127.0.0.1", session.port, timeout=10)
    try:
        conn.request("POST", path, text if isinstance(text, bytes) else text.encode(),
                     {"Content-Type": "application/json", "Authorization": "Bearer " + session.key})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def _run(replies, script, *, prompt=PROMPT, protocol=wire.CHAT, offers=gate.OFFERS, read=None, schema=None,
         provider_type=OfficialReviewProvider, **settings):
    """One review. `sent` keeps the host's bytes when the script posts through `post`."""
    sent = []

    def post(session, path, text):
        sent.append(text if isinstance(text, bytes) else text.encode())
        return _post(session, path, text)

    source = gate.Source()
    with gate._model(replies) as (port, seen):
        provider = provider_type({MODEL: ("127.0.0.1", port)},
                                 gate.Host(lambda session: script(session, post), prompt, protocol), protocol,
                                 **settings)
        try:
            answer = provider.review_counterparty(prompt, offers, read or (source.read if offers else None),
                                                  lambda: None, gate.BINDING, answer_schema=schema)
        except models.ProviderError:
            answer = None
    return SimpleNamespace(answer=answer, receipt=provider.official_review_receipt, sent=sent,
                           stage=provider.last_review_stage, raw=seen.raw, seen=seen)


def _one_read(protocol, name, write):
    """The replies and host script of a review that reads P17 once, with requests written by `write`."""
    if protocol == wire.CHAT:
        path, tool_id = "/v1/chat/completions", "call_1"
        requests = [gate._native_request([gate.USER], name=name),
                    gate._native_request([gate.USER, *gate._round("P17", name=name)], name=name)]
        replies = [gate.asks("P17", name=name), gate.says(ANSWER)]
    else:
        path, tool_id = "/v1/responses", "call_1|fc_1"
        requests = [gate._responses_request([gate.RESPONSES_USER], name=name),
                    gate._responses_request([gate.RESPONSES_USER, *gate._responses_round("P17", 1, name)], name=name)]
        replies = [gate.requests_page("P17", 1, name), gate.responds(ANSWER)]

    def script(session, post):
        if name == TOOL:
            session.connect()
        assert post(session, path, write(requests[0]))[0] == 200
        if name == TOOL:
            assert session.rpc("tools/call", {"name": gate.SERVED_TOOL, "arguments": {"page": "P17"}})[0] == 200
        else:
            assert session.send("/read_source_witness", {"page": "P17", "tool_call_id": tool_id})[0] == 200
        assert post(session, path, write(requests[1]))[0] == 200
        return json.dumps(ANSWER)

    return replies, script


def _direct(write=WRITINGS["compact"], request=None):
    request = request or gate._native_request([gate.USER], pages=())

    return lambda session, post: _answer(post(session, "/v1/chat/completions", write(request)))


def _answer(reply):
    status, body = reply
    if status != 200:
        return ""
    return "".join(choice["delta"].get("content") or "" for line in body.decode().splitlines()
                   if line.startswith("data: {") for choice in json.loads(line[6:])["choices"])


CHANNELS = [(wire.CHAT, TOOL), (wire.CHAT, PLUGIN_TOOL), (wire.RESPONSES, TOOL), (wire.RESPONSES, PLUGIN_TOOL)]


@pytest.mark.parametrize("protocol, name", CHANNELS)
def test_model_bytes_do_not_follow_the_host_key_order_whitespace_or_escapes(protocol, name):
    writings = CHAT_WRITINGS if protocol == wire.CHAT else WRITINGS
    runs = {label: _run(*_one_read(protocol, name, write), protocol=protocol) for label, write in writings.items()}

    assert {label: (done.answer, done.stage) for label, done in runs.items()} == {
        label: (ANSWER, "terminal_matched") for label in writings}
    # The host really wrote different bytes each time.
    assert len({tuple(done.sent) for done in runs.values()}) == len(writings)
    reference = runs["compact"]
    assert len(reference.raw) == 2
    assert all(done.raw == reference.raw for done in runs.values())
    assert [json.loads(raw) for raw in reference.raw] == reference.seen
    if (protocol, name) == (wire.CHAT, TOOL):
        assert reference.raw[0] == GOLDEN_WITH_TOOL
    # The receipt tells the two sides apart and agrees across writings on what the model was sent.
    for done in runs.values():
        turns = done.receipt["native_turns"]
        assert [turn["request_sha256"] for turn in turns] == [sha256(raw).hexdigest() for raw in done.sent]
        assert [turn["forwarded_sha256"] for turn in turns] == [sha256(raw).hexdigest() for raw in reference.raw]
        assert done.receipt["native_wire_sha256"] == turns[0]["request_sha256"]
        assert done.receipt["forwarded_wire_sha256"] == turns[0]["forwarded_sha256"]
    assert len({done.receipt["native_wire_sha256"] for done in runs.values()}) == len(writings)


def test_review_without_tools_is_sent_the_registered_bytes_whatever_the_host_writes():
    # The decoder also reads a byte order mark and the wider Unicode encodings.
    # None of them reaches the model.
    writings = [*CHAT_WRITINGS.values(),
                lambda request: b"\xef\xbb\xbf" + WRITINGS["compact"](request).encode(),
                lambda request: WRITINGS["indented"](request).encode("utf-16"),
                lambda request: WRITINGS["compact"](request).encode("utf-32-le")]

    runs = [_run([gate.says(ANSWER)], _direct(write), offers={}) for write in writings]

    assert [done.answer for done in runs] == [ANSWER] * len(writings)
    assert len({tuple(done.sent) for done in runs}) == len(writings)
    assert [done.raw for done in runs] == [[GOLDEN_WITHOUT_TOOL]] * len(writings)


@pytest.mark.parametrize("protocol, name", CHANNELS)
def test_repeated_runs_of_one_review_send_the_model_identical_bytes(protocol, name):
    # The gate has no random source. The scripted model also repeats its call
    # identifiers, which a real model server generates anew for each run.
    runs = [_run(*_one_read(protocol, name, WRITINGS["compact"]), protocol=protocol) for _ in range(3)]

    assert [done.answer for done in runs] == [ANSWER] * 3
    assert len({tuple(done.raw) for done in runs}) == 1
    assert len({(done.receipt["forwarded_wire_sha256"],
                 tuple(turn["forwarded_sha256"] for turn in done.receipt["native_turns"])) for done in runs}) == 1
    # The per-review key and port never reach the model's bytes.
    assert all(len(done.raw) == 2 for done in runs)


def test_repeated_runs_of_a_constrained_review_without_tools_send_identical_bytes():
    runs = [_run([gate.says(ANSWER)], _direct(), offers={}, schema=SCHEMA) for _ in range(3)]

    assert [done.answer for done in runs] == [ANSWER] * 3
    assert {tuple(done.raw) for done in runs} == {(GOLDEN_WITHOUT_TOOL[:-1] + b',"json_schema":'
                                                   + models._json(SCHEMA).encode() + b"}",)}


RESPONSES_HEAD = ('{"model":"qwen35-9b","stream":true,"store":false,"max_output_tokens":256,"input":[{"role":"user",'
                  '"content":[{"type":"input_text","text":"' + PROMPT + '"}]}],')
RESPONSES_TOOL = ('"tools":[{"type":"function","name":"mcp__fundstrace__read_source_witness","description":'
                  '"Read one registered column page of the active source when more evidence is needed.","parameters":'
                  '{"type":"object","additionalProperties":false,"required":["page"],"properties":{"page":'
                  '{"type":"string","enum":["P17","P33"]}}}}],')


def test_responses_review_with_the_tool_is_sent_the_registered_bytes():
    done = _run(*_one_read(wire.RESPONSES, TOOL, WRITINGS["reversed_keys_odd_whitespace"]), protocol=wire.RESPONSES)

    assert done.answer == ANSWER
    assert done.raw[0] == (RESPONSES_HEAD + RESPONSES_TOOL + FIXED + "}").encode()
    witness = json.dumps(gate._witness_text("P17"), ensure_ascii=False)
    assert done.raw[1] == (
        RESPONSES_HEAD[:-2] + ',{"type":"function_call","id":"fc_1","call_id":"call_1","name":'
        '"mcp__fundstrace__read_source_witness","arguments":"{\\"page\\":\\"P17\\"}"},'
        '{"type":"function_call_output","call_id":"call_1","output":' + witness + "}],"
        + RESPONSES_TOOL + FIXED + "}").encode()


def test_responses_review_without_tools_carries_the_registered_schema_last():
    request = {"model": MODEL, "stream": True, "store": False, "max_output_tokens": 256,
               "input": [gate.RESPONSES_USER]}
    runs = []
    for write in WRITINGS.values():
        def script(session, post, write=write):
            status, body = post(session, "/v1/responses", write(request))
            assert status == 200
            frames = [json.loads(line[6:]) for line in body.decode().splitlines() if line.startswith("data: ")]
            return frames[-1]["response"]["output"][0]["content"][0]["text"]

        runs.append(_run([gate.responds(ANSWER)], script, protocol=wire.RESPONSES, offers={}, schema=SCHEMA))

    golden = (RESPONSES_HEAD + FIXED + ',"json_schema":{"type":"object","properties":{"account_column":'
              '{"type":"string","enum":["C17","C18","DEFER"]}},"required":["account_column"],'
              '"additionalProperties":false}}').encode()
    assert [(done.answer, done.raw) for done in runs] == [(ANSWER, [golden])] * len(WRITINGS)
    assert runs[0].receipt["native_turns"][0]["added_fields"] == [*FIXED_NAMES, "json_schema"]
    assert runs[0].receipt["forwarding"]["answer_format"]["mode"] == "json_schema"

    plain = _run([gate.responds(ANSWER)], script, protocol=wire.RESPONSES, offers={})

    assert plain.raw == [(RESPONSES_HEAD + FIXED + "}").encode()]


ABSENT = object()


def _responses_answer(created=MODEL, in_progress=MODEL, completed=MODEL, progress=ABSENT):
    """A Responses stream that answers directly. Each argument is the model a frame names, or ABSENT."""
    def named(frame, model):
        return frame if model is ABSENT else {**frame, "model": model}

    item = {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": json.dumps(ANSWER)}]}
    start = {"id": "resp_synthetic", "object": "response", "status": "in_progress"}
    frames = [{"type": "response.created", "response": named(start, created)},
              {"type": "response.in_progress", "response": named(start, in_progress)},
              named({"type": "response.output_item.added", "output_index": 0, "item": {"id": "msg_1"}}, progress),
              {"type": "response.output_item.done", "output_index": 0, "item": item},
              {"type": "response.completed", "response": named(
                  {"id": "resp_synthetic", "object": "response", "status": "completed", "output": [item]}, completed)}]
    return "".join(f"event: {frame['type']}\ndata: {json.dumps(frame)}\n\n" for frame in frames).encode()


def _responses_direct(session, post):
    request = {"model": MODEL, "stream": True, "store": False, "max_output_tokens": 256,
               "input": [gate.RESPONSES_USER]}
    status, body = post(session, "/v1/responses", WRITINGS["compact"](request))
    if status != 200:
        return ""
    frames = [json.loads(line[6:]) for line in body.decode().splitlines() if line.startswith("data: ")]
    return frames[-1]["response"]["output"][0]["content"][0]["text"]


@pytest.mark.parametrize("names", [
    # The local model server leaves the model off the opening frames.
    {"created": ABSENT, "in_progress": ABSENT},
    {"created": ABSENT},
    {"created": ABSENT, "completed": ABSENT},
    {},
], ids=["only_on_completed", "in_progress_and_completed", "only_on_in_progress", "on_every_response"])
def test_responses_answer_is_accepted_once_a_frame_names_the_recheck_model(names):
    done = _run([_responses_answer(**names)], _responses_direct, protocol=wire.RESPONSES, offers={})

    assert (done.answer, done.stage) == (ANSWER, "terminal_matched")


@pytest.mark.parametrize("names", [
    {"created": ABSENT, "in_progress": ABSENT, "completed": ABSENT},
    {"created": "other-model"},
    {"created": ABSENT, "in_progress": "other-model"},
    {"completed": "other-model"},
    {"created": ABSENT, "in_progress": ABSENT, "completed": None},
    {"progress": "other-model"},
    {"created": ABSENT, "in_progress": ABSENT, "progress": MODEL.upper()},
], ids=["no_frame", "mismatch_on_created", "mismatch_on_in_progress", "mismatch_on_completed",
        "null_on_completed", "mismatch_on_progress_frame", "case_variant_on_progress_frame"])
def test_responses_answer_without_proof_of_the_recheck_model_is_refused(names):
    done = _run([_responses_answer(**names)], _responses_direct, protocol=wire.RESPONSES, offers={})

    assert (done.answer, done.receipt, done.stage) == (None, None, "native_stream_rejected")
    assert len(done.raw) == 1


def _chat_answer(*names, usage=True):
    """A chat stream that answers directly: a content chunk, the finishing chunk and, with
    `usage`, the usage frame. Each name is the model that frame names, or ABSENT."""
    def named(frame, model):
        return frame if model is ABSENT else {**frame, "model": model}

    frames = [{"id": "chatcmpl-synthetic", "choices": [
                  {"index": 0, "delta": {"role": "assistant", "content": json.dumps(ANSWER)}, "finish_reason": None}]},
              {"id": "chatcmpl-synthetic", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]
    if usage:
        frames.append({"id": "chatcmpl-synthetic", "choices": [],
                       "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
    assert len(names) == len(frames)
    return gate._stream(*(named(frame, model) for frame, model in zip(frames, names)), "[DONE]")


@pytest.mark.parametrize("stream", [
    _chat_answer(ABSENT, ABSENT, MODEL), _chat_answer(ABSENT, MODEL, usage=False),
    _chat_answer(MODEL, ABSENT, ABSENT), _chat_answer(MODEL, MODEL, MODEL),
], ids=["only_on_usage_frame", "only_on_finishing_chunk", "only_on_first_chunk", "on_every_frame"])
def test_chat_answer_is_accepted_once_a_frame_names_the_recheck_model(stream):
    done = _run([stream], _direct(), offers={})

    assert (done.answer, done.stage) == (ANSWER, "terminal_matched")


@pytest.mark.parametrize("stream", [
    _chat_answer(ABSENT, ABSENT, ABSENT), _chat_answer(ABSENT, ABSENT, usage=False),
    _chat_answer("other-model", MODEL, MODEL), _chat_answer(MODEL, "other-model", MODEL),
    _chat_answer(MODEL, MODEL, "other-model"), _chat_answer(ABSENT, ABSENT, None),
    _chat_answer(MODEL.upper(), ABSENT, ABSENT),
], ids=["no_frame", "no_frame_without_usage", "mismatch_on_first_chunk", "mismatch_on_finishing_chunk",
        "mismatch_on_usage_frame", "null_on_usage_frame", "case_variant_on_first_chunk"])
def test_chat_answer_without_proof_of_the_recheck_model_is_refused(stream):
    done = _run([stream], _direct(), offers={})

    assert (done.answer, done.receipt, done.stage) == (None, None, "native_stream_rejected")
    assert len(done.raw) == 1


def test_receipt_names_the_appended_fields_and_both_request_hashes():
    done = _run(*_one_read(wire.CHAT, TOOL, WRITINGS["indented"]))

    assert done.receipt["forwarding"] == {
        "serialization": "fundstrace-compact-v1",
        "fixed_fields": {"temperature": 0, "seed": 20261122, "cache_prompt": False,
                         "chat_template_kwargs": {"enable_thinking": False}},
        "answer_format": {"mode": "none", "reason": "no_schema_registered"}}
    assert [(turn["added_fields"], turn["forwarded_bytes"]) for turn in done.receipt["native_turns"]] == [
        ([*FIXED_NAMES, "parallel_tool_calls"], len(raw)) for raw in done.raw]
    assert all(turn["request_sha256"] != turn["forwarded_sha256"] for turn in done.receipt["native_turns"])
    assert done.receipt["native_response_sha256"] == done.receipt["native_turns"][-1]["response_sha256"]


def test_fixed_seed_is_the_direct_path_seed():
    assert wire.FIXED_FIELDS["seed"] == models._SEED == 20261122


def test_gate_turns_thinking_off_with_the_direct_path_template_switch(monkeypatch):
    # The direct path renders its prompt through the chat template with this
    # switch and checks for the empty think block. The gate sends the same switch.
    direct = {}

    def request(_self, _tag, route, body):
        direct.setdefault(route, body)
        if route == "/apply-template":
            return {"prompt": "<|im_start|>user\n合成<|im_end|>\n" + models._NO_THINK}
        if route == "/tokenize":
            return {"tokens": [1, 2]}
        return {"content": json.dumps(ANSWER), "truncated": False, "stop_type": "eos"}

    monkeypatch.setattr(models._LoopbackProvider, "_request", request)
    assert models._LoopbackProvider({MODEL: ("127.0.0.1", 1)})._completion("合成", SCHEMA) == ANSWER

    plain = _run([gate.says(ANSWER)], _direct(), offers={})
    tooled = _run(*_one_read(wire.RESPONSES, TOOL, WRITINGS["compact"]), protocol=wire.RESPONSES)

    switch = direct["/apply-template"]["chat_template_kwargs"]
    assert switch == {"enable_thinking": False}
    assert [json.loads(raw)["chat_template_kwargs"] for raw in [*plain.raw, *tooled.raw]] == [switch] * 3


def test_receipt_keeps_its_own_copy_of_the_fixed_fields():
    first = _run([gate.says(ANSWER)], _direct(), offers={})
    first.receipt["forwarding"]["fixed_fields"]["chat_template_kwargs"]["enable_thinking"] = True

    second = _run([gate.says(ANSWER)], _direct(), offers={})

    assert second.raw == first.raw == [GOLDEN_WITHOUT_TOOL]
    assert second.receipt["forwarding"]["fixed_fields"]["chat_template_kwargs"] == {"enable_thinking": False}


def test_direct_path_schema_constrains_a_review_without_tools_and_is_recorded():
    material = "合成复核材料：请就 account_column 作答。"
    prompt = material + "\n请按上面字段原样给一个JSON对象。"
    request = {**gate._native_request([], pages=()), "messages": [{"role": "user", "content": prompt}]}
    receipts, raws = [], []

    def completion(**settings):
        script = _direct(request=request)
        with gate._model([gate.says(ANSWER)]) as (port, seen):
            provider = OfficialReviewProvider(
                {MODEL: ("127.0.0.1", port)}, gate.Host(lambda session: script(session, _post), prompt), wire.CHAT,
                **settings)
            answer = provider._completion(material, SCHEMA, before_request=lambda: None)
        receipts.append(provider.official_review_receipt)
        raws.append(seen.raw)
        return answer, seen

    answer, seen = completion()

    assert answer == ANSWER
    assert list(seen[0])[-5:] == [*FIXED_NAMES, "json_schema"]
    assert seen[0]["json_schema"] == SCHEMA
    assert receipts[0]["native_turns"][0]["added_fields"] == [*FIXED_NAMES, "json_schema"]
    assert receipts[0]["forwarding"]["answer_format"] == {
        "mode": "json_schema", "schema_sha256": sha256(models._json(SCHEMA).encode()).hexdigest()}

    answer, seen = completion(answer_format="none")

    assert answer == ANSWER and "json_schema" not in seen[0]
    assert receipts[1]["native_turns"][0]["added_fields"] == FIXED_NAMES
    assert receipts[1]["forwarding"]["answer_format"] == {"mode": "none", "reason": "disabled_by_configuration"}
    assert receipts[0]["forwarded_wire_sha256"] != receipts[1]["forwarded_wire_sha256"]
    with pytest.raises(ValueError):
        OfficialReviewProvider({MODEL: ("127.0.0.1", 1)}, gate.Host(None), wire.CHAT, answer_format="grammar")


def test_answer_schema_is_not_sent_with_a_request_that_offers_the_tool():
    done = _run(*_one_read(wire.CHAT, TOOL, WRITINGS["compact"]), schema=SCHEMA)

    assert done.answer == ANSWER and done.raw[0] == GOLDEN_WITH_TOOL
    assert all("json_schema" not in request for request in done.seen)
    assert done.receipt["forwarding"]["answer_format"] == {"mode": "none", "reason": "tools_offered"}
    with pytest.raises(ValueError):
        _run([], _direct(), offers={}, schema=[SCHEMA])


@pytest.mark.parametrize("extra", [
    {"parallel_tool_calls": True}, {"parallel_tool_calls": False}, {"repeat_penalty": 1.01},
    {"temperature": 0}, {"temperature": 0.7}, {"seed": 20261122}, {"seed": 1}, {"cache_prompt": False},
    {"cache_prompt": True}, {"json_schema": SCHEMA}, {"response_format": {"type": "json_object"}},
    {"grammar": "root ::= [0-9]+"}, {"top_p": 1}, {"chat_template_kwargs": {"enable_thinking": True}},
    {"chat_template_kwargs": {"enable_thinking": False}}, {"chat_template_kwargs": {}},
    {"reasoning_format": "none"}, {"reasoning_effort": "none"}, {"tool_choice": "required"}, {"tool_choice": "auto"},
])
def test_host_cannot_supply_decoding_or_format_fields_itself(extra):
    request = {**gate._native_request([gate.USER], pages=()), **extra}

    done = _run([gate.says(ANSWER)], _direct(request=request), offers={}, schema=SCHEMA)

    assert (done.answer, done.receipt, done.stage, done.raw) == (None, None, "review_unavailable", [])


@pytest.mark.parametrize("budget", ["256.0", "2.56e2", "256e0", '"256"', "255", "true"])
def test_other_writings_of_the_output_budget_stay_refused(budget):
    text = WRITINGS["compact"](gate._native_request([gate.USER], pages=())).replace(
        '"max_tokens":256', '"max_tokens":' + budget)
    assert '"max_tokens":' + budget in text

    done = _run([gate.says(ANSWER)], lambda session, post: _answer(post(session, "/v1/chat/completions", text)),
                offers={})

    assert (done.answer, done.stage, done.raw) == (None, "review_unavailable", [])


@pytest.mark.parametrize("text", [
    '{"model":"qwen35-9b","model":"qwen35-9b","stream":true,"store":false,"max_tokens":256,'
    '"stream_options":{"include_usage":true},"messages":[{"role":"user","content":"' + PROMPT + '"}]}',
    WRITINGS["compact"](gate._native_request([gate.USER], pages=())) + "{}",
    "[" + WRITINGS["compact"](gate._native_request([gate.USER], pages=())) + "]",
])
def test_duplicate_keys_and_text_around_the_body_stay_refused(text):
    done = _run([gate.says(ANSWER)], lambda session, post: _answer(post(session, "/v1/chat/completions", text)),
                offers={})

    assert (done.answer, done.stage, done.raw) == (None, "review_unavailable", [])


IMAGE_NOTE = ("Image sha256:{}; request preview 40x12px. "
              "It may be resized or re-encoded; source dimensions, format, and byte size may differ.")


@pytest.mark.parametrize("write", list(CHAT_WRITINGS.values()), ids=list(CHAT_WRITINGS))
def test_image_review_is_forwarded_as_the_gate_writes_it(write):
    encoded, digest = b64encode(gate.PNG).decode(), sha256(gate.PNG).hexdigest()
    opening = {"role": "user", "content": [{"type": "text", "text": gate.IMAGE_QUESTION}]}
    turns = [opening,
             {"role": "assistant", "content": None, "tool_calls": [{
                 "id": "call_1", "type": "function", "function": {"name": PLUGIN_TOOL, "arguments": '{"page":"P1"}'}}]},
             {"role": "tool", "content": IMAGE_NOTE.format(digest), "tool_call_id": "call_1"},
             {"role": "user", "content": [{"type": "text", "text": "Attached image(s) from tool result:"},
                                          {"type": "image_url", "image_url": {
                                              "url": "data:image/png;base64," + encoded}}]}]
    plain = {"role": "user", "content": gate.IMAGE_QUESTION}
    first = plain if write is CHAT_WRITINGS["opening_turn_as_text"] else opening
    bodies = [WRITINGS["compact"] if first is plain else write] * 2
    requests = [gate._image_request([first], [gate.IMAGE_TOOL]), gate._image_request([first, *turns[1:]], [])]

    def script(session):
        assert _post(session, "/v1/chat/completions", bodies[0](requests[0]))[0] == 200
        assert session.send("/read_source_witness", {"page": "P1", "tool_call_id": "call_1"})[0] == 200
        assert _post(session, "/v1/chat/completions", bodies[1](requests[1]))[0] == 200
        return json.dumps({"reading": "合成读数"})

    answer, provider, seen = gate._image_review(
        [gate.asks("P1", name=PLUGIN_TOOL), gate.says({"reading": "合成读数"})], script)

    fixed = {"temperature": 0, "seed": 20261122, "cache_prompt": False,
             "chat_template_kwargs": {"enable_thinking": False}}
    expected = [{"model": MODEL, "stream": True, "store": False, "max_tokens": 256, "messages": [plain],
                 "stream_options": {"include_usage": True}, "tools": [gate.IMAGE_TOOL], **fixed, "parallel_tool_calls": False},
                {"model": MODEL, "stream": True, "store": False, "max_tokens": 256, "messages": [plain, *turns[1:]],
                 "stream_options": {"include_usage": True}, "tools": [], **fixed}]
    assert answer == {"reading": "合成读数"}
    assert seen.raw == [models._json(body).encode() for body in expected]
    receipt = provider.official_review_receipt
    assert [turn["forwarded_sha256"] for turn in receipt["native_turns"]] == [
        sha256(raw).hexdigest() for raw in seen.raw]
    assert receipt["forwarding"]["answer_format"] == {"mode": "none", "reason": "no_schema_registered"}


@pytest.mark.parametrize("name", [TOOL, PLUGIN_TOOL])
def test_tool_call_is_out_of_scope_when_a_reader_exists_but_no_page_is_registered(name):
    source = gate.Source()

    done = _run([gate.asks("P17", name=name)], _direct(), offers={}, read=source.read)

    # No tool was offered, so no name counts as the other registered name.
    assert (done.answer, done.receipt, done.stage, source.reads) == (None, None, "review_unavailable", [])
    assert done.raw == [GOLDEN_WITHOUT_TOOL]


@pytest.mark.parametrize("authorization", [
    "Bearer é", "Bearer \xff\xfe", b"Bearer \xe5\xaf\x86\xe9\x92\xa5", "承载 0000".encode(),
])
def test_authorization_outside_ascii_is_refused_quietly(authorization, capfd):
    refused = []

    def script(session, post):
        conn = HTTPConnection("127.0.0.1", session.port, timeout=10)
        try:
            conn.request("POST", "/v1/chat/completions", json.dumps(gate._native_request([gate.USER])).encode(),
                         {"Content-Type": "application/json", "Authorization": authorization})
            response = conn.getresponse()
            refused.append((response.status, response.read()))
        finally:
            conn.close()
        return session.review()

    done = _run([gate.says(ANSWER)], script)

    captured = capfd.readouterr()
    assert refused == [gate.REFUSED]
    # The refusal neither fails the review of the key holder nor reaches the model.
    assert (done.answer, done.stage, len(done.raw)) == (ANSWER, "terminal_matched", 1)
    assert "Traceback" not in captured.err and captured.err == ""


@pytest.mark.parametrize("message", [gate.says(ANSWER), gate.asks("P17")])
def test_idle_empty_sse_comment_does_not_replace_or_reject_a_complete_reply(message):
    with_keepalive = b":\r\n\r\n" + message.replace(b"data:", b":\n\ndata:")
    for raw in (with_keepalive, wire.without_reasoning(with_keepalive)):
        assert wire.terminal(raw, wire.CHAT) == wire.terminal(message, wire.CHAT)
    for malformed in (b":\n\n", b": arbitrary bytes\n\n" + message, message + b"data: [DONE]\n\n"):
        with pytest.raises((ValueError, wire.TerminalFailure)):
            wire.terminal(malformed, wire.CHAT)


@pytest.mark.parametrize("allowance", [0, 2048])
def test_only_the_blind_direction_choice_uses_the_measured_repeat_penalty(allowance, monkeypatch):
    # The penalty was measured on answers without reasoning; with a reasoning allowance (as shipped since
    # 2026-12-17) no question gets it.
    from app.services.decisions import review

    monkeypatch.setattr(review, "BLIND_REASONING", allowance)

    options = {"direction": "收支方向", "NEW": "保留为新列", "NONE": "待核"}
    for target in ("direction", "channel"):
        choices = {target: options["direction"], "NEW": options["NEW"], "NONE": options["NONE"]}
        question = "SYN 选择一列的用途"
        material = "SYN 列内容"
        prompt = (material + "\n\n" + question + "\n选项：\n"
                  + "\n".join(f"{code}：{label}" for code, label in choices.items())
                  + '\n只回答一个 JSON 对象，choice 的值为选项代号。')
        body = gate._native_request([{"role": "user", "content": prompt}], pages=())

        def script(session):
            return _answer(_post(session, "/v1/chat/completions", WRITINGS["compact"](body)))

        with gate._model([gate.says({"choice": target})]) as (port, seen):
            provider = OfficialReviewProvider({MODEL: ("127.0.0.1", port)}, gate.Host(script, prompt, wire.CHAT), wire.CHAT)
            provider.begin_decision()
            assert review.choice(provider, material, question, choices) == target
            [sent] = seen
            receipt = provider.official_review_receipt
            expected = 1.015 if target == "direction" and not allowance else None
            assert sent.get("repeat_penalty") == expected
            assert receipt["forwarding"]["fixed_fields"].get("repeat_penalty") == expected
            assert ("repeat_penalty" in receipt["native_turns"][0]["added_fields"]) == (expected is not None)
            assert sent["temperature"] == 0 and sent["chat_template_kwargs"] == {"enable_thinking": bool(allowance)}


def test_a_previous_4b_frame_cannot_prove_a_9b_review_on_either_protocol():
    assert MODEL == "qwen35-9b"
    for protocol, response, request in (
            (wire.CHAT, _chat_answer(MODEL, "qwen35-4b", MODEL), _direct()),
            (wire.RESPONSES, _responses_answer(completed="qwen35-4b"), _responses_direct)):
        done = _run([response], request, protocol=protocol, offers={})
        assert (done.answer, done.receipt, done.stage) == (None, None, "native_stream_rejected")
