"""Verify the pinned local SDK's two review wire shapes and terminal replies."""
from dataclasses import dataclass, field
import json
import re

from .desktop_model_trial import _RECHECK, _SEED, _THINKING_OFF, _json


CHAT = "openai-completions"
RESPONSES = "openai-responses"
PATHS = {CHAT: "/v1/chat/completions", RESPONSES: "/v1/responses"}
TOOL = "read_source_witness"
MCP_SERVER = "fundstrace"
# The host's MCP client presents a served tool to the model under this name.
MCP_TOOL = f"mcp__{MCP_SERVER}__{TOOL}"
# The bare name is accepted only while a profile still loads the plugin tool.
TOOL_NAMES = (MCP_TOOL, TOOL)
# Appended to every request the gate sends the model, as on the direct path.
# Temperature, seed, prompt caching and thinking rest on these fields, not on
# how the model server was started: the template switch renders the same empty
# think block the direct path checks for. The chat template itself and the
# penalty samplers still follow the server's start-up values.
FIXED_FIELDS = {"temperature": 0, "seed": _SEED, "cache_prompt": False, "chat_template_kwargs": _THINKING_OFF}
# How a review without tools constrains its answer: the direct path's field, or nothing.
ANSWER_FORMATS = ("json_schema", "none")
SERIALIZATION = "fundstrace-compact-v1"
_DESCRIPTION = "Read one registered column page of the active source when more evidence is needed."
_ID = re.compile(r"[A-Za-z0-9_-]{1,96}")
_FENCE = re.compile(r"\x60\x60\x60(?:json)?[ \t]*\r?\n([\s\S]*?)\r?\n\x60\x60\x60", re.I)
_PROGRESS = {
    "response.content_part.added", "response.content_part.done", "response.output_text.delta",
    "response.output_text.done", "response.function_call_arguments.delta", "response.function_call_arguments.done",
}


def _object(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("Duplicate keys in the review wire")
    return out


def decode(raw):
    return json.loads(raw, object_pairs_hook=_object)


class TerminalFailure(ValueError):
    """A fixed stage code. Never constructed from response text."""

    def __init__(self, stage, message=None):
        super().__init__(message or stage)
        self.stage = stage


def proposal(text):
    text = text.strip()
    fence = _FENCE.fullmatch(text)
    try:
        answer = decode(fence[1] if fence else text)
    except (ValueError, RecursionError):
        raise TerminalFailure("proposal_unparseable") from None
    if type(answer) is not dict:
        raise TerminalFailure("proposal_shape_invalid")
    return answer


@dataclass(frozen=True)
class WitnessCall:
    call_id: str
    page: str
    item_id: str | None = None
    name: str = field(kw_only=True)

    @property
    def tool_id(self):
        return self.call_id if self.item_id is None else f"{self.call_id}|{self.item_id}"


def _witness_call(name, call_id, arguments, item_id=None):
    args = decode(arguments)
    if (name not in TOOL_NAMES or not isinstance(call_id, str) or not _ID.fullmatch(call_id)
            or item_id is not None and (not isinstance(item_id, str) or not _ID.fullmatch(item_id))
            or type(args) is not dict or args.keys() != {"page"} or type(args["page"]) is not str):
        raise ValueError("Unexpected review tool call")
    return WitnessCall(call_id, args["page"], item_id, name=name)


def _parameters(pages):
    return {"type": "object", "additionalProperties": False, "required": ["page"],
            "properties": {"page": {"type": "string", "enum": list(pages)}}}


def mcp_tool(pages):
    """The tools/list entry. The native request must offer the same text and schema."""
    return {"name": TOOL, "description": _DESCRIPTION, "inputSchema": _parameters(pages)}


def _tool(protocol, pages, *, name):
    function = {"name": name, "description": _DESCRIPTION, "parameters": _parameters(pages)}
    return {"type": "function", "function": function} if protocol == CHAT else {"type": "function", **function}


def approved_request(payload, protocol, prompt, pages, call=None, witness=None, *, tool, earlier=()):
    """The only body this review may send, or None unless the native request equals it.

    `earlier` holds the (call, result) pairs of tool rounds already sent back;
    `call` and `witness` are the round this request delivers.
    """
    if type(payload) is not dict or payload.get("stream") is not True or payload.get("store") is not False:
        return None
    is_chat = protocol == CHAT
    slot = "messages" if is_chat else "input"
    budget = "max_tokens" if is_chat else "max_output_tokens"
    if type(payload.get(budget)) is not int or payload[budget] != 256:
        return None
    if is_chat:
        options = payload.get("stream_options")
        if type(options) is not dict or options.keys() != {"include_usage"} or options["include_usage"] is not True:
            return None
    turns = payload.get(slot)
    if not isinstance(turns, list) or not turns:
        return None
    content = [{"type": "text" if is_chat else "input_text", "text": prompt}]
    if turns[0] != {"role": "user", "content": content} and (not is_chat or turns[0] != {"role": "user", "content": prompt}):
        return None
    expected = {"model": _RECHECK, "stream": True, "store": False, budget: 256, slot: [turns[0]]}
    if is_chat:
        expected["stream_options"] = {"include_usage": True}
    if pages:
        expected["tools"] = [_tool(protocol, pages, name=tool)]
    rounds = [] if call is None else [*earlier, (call, witness)]
    for done, result in rounds:
        if result is None:
            return None
        arguments = _json({"page": done.page})
        if is_chat:
            expected[slot].extend([
                {"role": "assistant", "content": None, "tool_calls": [{"id": done.call_id, "type": "function",
                    "function": {"name": tool, "arguments": arguments}}]},
                {"role": "tool", "content": result, "tool_call_id": done.call_id},
            ])
        else:
            expected[slot].extend([
                {"type": "function_call", "id": done.item_id, "call_id": done.call_id, "name": tool, "arguments": arguments},
                {"type": "function_call_output", "call_id": done.call_id, "output": result},
            ])
    return expected if payload == expected else None


def forwarded_request(approved, protocol, prompt, schema=None):
    """Serialize an approved body for the model and name what the gate appended.

    Nothing here is copied from the host's bytes: key order follows the approved
    structure, whitespace is fixed and the opening turn takes one spelling.
    """
    is_chat = protocol == CHAT
    slot = "messages" if is_chat else "input"
    opening = {"role": "user", "content": prompt if is_chat else [{"type": "input_text", "text": prompt}]}
    body = {**approved, slot: [opening, *approved[slot][1:]]}
    if body.keys() & FIXED_FIELDS.keys() or "json_schema" in body:
        raise ValueError("Approved review body already carries a gate field")
    body.update(FIXED_FIELDS)
    added = list(FIXED_FIELDS)
    if schema is not None:
        body["json_schema"] = schema
        added.append("json_schema")
    return _json(body).encode(), added


def _chat_terminal(raw):
    parts, names, arguments = [], [], []
    response_id = call_id = finish = None
    # As on the Responses route: every frame that names a model must name the
    # recheck model, and at least one frame must name it.
    done = named = False
    for line in raw.splitlines():
        if not line.strip():
            continue
        if done or not line.startswith(b"data:"):
            raise ValueError("Invalid chat stream")
        data = line[5:].strip()
        if data == b"[DONE]":
            done = True
            continue
        frame = decode(data)
        if "model" in frame:
            if frame["model"] != _RECHECK:
                raise ValueError("Unexpected chat stream model")
            named = True
        if "id" in frame:
            if type(frame["id"]) is not str or response_id is not None and frame["id"] != response_id:
                raise ValueError("Conflicting chat response IDs")
            response_id = frame["id"]
        choices = frame["choices"]
        if choices == [] and finish and type(frame.get("usage")) is dict:
            continue
        if type(choices) is not list or len(choices) != 1 or finish:
            raise ValueError("Invalid chat stream choice")
        choice = choices[0]
        delta = choice["delta"]
        if (choice.get("index") != 0 or type(delta) is not dict
                or delta.keys() - {"role", "content", "reasoning_content", "tool_calls"}
                or delta.get("role", "assistant") != "assistant" or delta.get("reasoning_content") not in (None, "")):
            raise ValueError("Unexpected chat stream content")
        if (content := delta.get("content")) is not None:
            if type(content) is not str:
                raise ValueError("Invalid chat stream text")
            parts.append(content)
        if "tool_calls" in delta:
            calls = delta["tool_calls"]
            if type(calls) is not list or len(calls) != 1:
                raise ValueError("Expected only one chat tool")
            part = calls[0]
            if (part.get("index") != 0 or part.get("type", "function") != "function"
                    or part.keys() - {"index", "id", "type", "function"}):
                raise ValueError("Unexpected chat tool fragment")
            if "id" in part:
                if call_id is not None and call_id != part["id"]:
                    raise ValueError("Conflicting chat tool IDs")
                call_id = part["id"]
            function = part["function"]
            if function.keys() - {"name", "arguments"}:
                raise ValueError("Unexpected chat function fragment")
            names.append(function.get("name", ""))
            arguments.append(function.get("arguments", ""))
        finish = choice.get("finish_reason")
        if finish in ("length", "content_filter"):
            raise TerminalFailure("native_stream_incomplete")
        if finish not in (None, "stop", "tool_calls"):
            raise ValueError("Unexpected chat finish reason")
    if not done or finish is None:
        raise TerminalFailure("native_stream_incomplete")
    if not named:
        raise ValueError("Chat stream never named the model")
    if finish == "stop" and not names:
        return proposal("".join(parts))
    if finish == "tool_calls" and not "".join(parts).strip():
        return _witness_call("".join(names), call_id, "".join(arguments))
    raise ValueError("Unexpected chat terminal state")


def _responses_terminal(raw):
    event = response_id = item_id = output = completed = None
    # Every frame that names a model must name the recheck model, and at least
    # one frame up to the completed response must name it. The local server
    # leaves the model off its opening frames.
    done = named = False
    for line in raw.splitlines():
        if not line.strip():
            continue
        if not done and not completed and line.startswith(b"event:") and event is None:
            event = line[6:].strip().decode()
            continue
        if done or not line.startswith(b"data:"):
            raise ValueError("Invalid responses stream")
        data = line[5:].strip()
        if data == b"[DONE]" and event is None and completed is not None:
            done = True
            continue
        frame = decode(data)
        kind = frame["type"]
        if completed is not None or event is not None and event != kind:
            raise ValueError("Unexpected responses event")
        event = None
        for holder in (frame, frame.get("response")):
            if type(holder) is dict and "model" in holder:
                if holder["model"] != _RECHECK:
                    raise ValueError("Unexpected responses stream model")
                named = True
        if kind in ("response.created", "response.in_progress"):
            started = frame["response"]
            current_id = started["id"]
            if (type(current_id) is not str or output is not None
                    or response_id is not None and (kind == "response.created" or current_id != response_id)):
                raise ValueError("Conflicting responses stream start")
            response_id = current_id
        elif kind == "response.output_item.added":
            if output is not None or item_id is not None or frame.get("output_index") != 0 or type(frame["item"]["id"]) is not str:
                raise ValueError("Unexpected responses item start")
            item_id = frame["item"]["id"]
        elif kind == "response.output_item.done" and output is None and frame.get("output_index") == 0:
            output = frame["item"]
            if item_id is not None and output.get("id") != item_id:
                raise ValueError("Conflicting responses item IDs")
        elif kind == "response.completed":
            completed = frame["response"]
        elif kind == "response.incomplete":
            raise TerminalFailure("native_stream_incomplete")
        elif (kind not in _PROGRESS or output is not None
              or frame.get("output_index", 0) != 0 or item_id is not None and frame.get("item_id", item_id) != item_id):
            raise ValueError("Failed or repeated responses event")
    if completed is None or output is None:
        raise TerminalFailure("native_stream_incomplete")
    if (event is not None or not named or output.get("status") != "completed"
            or completed.get("status") != "completed"
            or response_id is not None and completed.get("id") != response_id
            or completed.get("error") or completed.get("incomplete_details") or completed.get("output") != [output]):
        raise ValueError("Responses stream did not complete with one output")
    if output.get("type") == "function_call" and isinstance(output.get("id"), str):
        return _witness_call(output.get("name"), output.get("call_id"), output["arguments"], output["id"])
    if output.get("type") == "message" and output.get("role") == "assistant":
        parts = output["content"]
        if type(parts) is list and len(parts) == 1 and parts[0].get("type") == "output_text":
            return proposal(parts[0]["text"])
    raise ValueError("Unexpected responses terminal output")


def terminal(raw, protocol):
    return _chat_terminal(raw) if protocol == CHAT else _responses_terminal(raw)
