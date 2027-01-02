"""Verify the pinned local SDK's two review wire shapes and terminal replies."""
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import NamedTuple

from .desktop_model_trial import _PREDICT, _RECHECK, _SEED, _THINKING_OFF, _json


# The allowance of one thinking review outside the decision queues.
THINKING_SECONDS = 300
# A background decision is given time by stage, not one short total: the review model on a CPU needs
# 40 to 150 seconds a turn, and a decision cut off after its evidence was read has answered nothing.
# Both first answers together; the review's own blind answer; the whole decision with every tool turn.
FIRST_SECONDS = 180
REVIEW_SECONDS = 360
DECISION_SECONDS = 1800
# Kept for the final answer: with less than one more turn and this left, no further tool is offered.
TURN_SECONDS = 240
FINAL_SECONDS = 180
# The window a review works in: its text, every tool result and the answer. The profile declares the same number.
CONTEXT = 16384
# The most one answer may take of it. A longer window is for evidence, not for a longer answer.
ANSWER_LIMIT = 7680
# Kept free of the window for the final answer of a review with lent tools: a result that would leave less is
# not delivered, and the tools are withdrawn before the window fills (`official_review_gateway`). A final answer
# names its records and each excluded rival; 256 tokens, the allowance of a short answer, can cut it off.
FINAL_ANSWER_TOKENS = 1024
# How often one review may be answered that a call's arguments break the tool's rules: in a row (the model
# correcting one call), and in all. One more ends the review as a bad answer.
CORRECTIONS_IN_A_ROW = 2
CORRECTIONS = 4
# How often one review may be told that a call could not be answered: an optional tool that cannot answer now,
# or a failed call of any other tool. One more ends the review.
UNAVAILABLE_ANSWERS = 3
# The same call asked again this often shows the model has nothing new to ask: the tools are withdrawn and it
# answers. (Seen on the review model: told once, it asked the same call four more times, a turn each.)
REPEATS = 2
# The most reasoning one turn may be granted. The review's text and answer keep the window they have
# without reasoning; the reasoning comes on top, inside the 32768 the review server is started with.
REASONING_LIMIT = 16384
# Reasoning that came this close to its allowance counts as cut off: the model server ends the reasoning at the
# allowance and the count of its text can fall a few tokens short of it (the marks that open and close it).
# Measured on b12548 with the review model at allowances of 64 to 4096: the count was the allowance minus 1 every
# time, on invented questions. Text read back and counted again can come out shorter than what was generated, so
# the margin is to be measured on case-like text before any allowance is shipped (`decisions.review`).
REASONING_MARGIN = 16
DIRECTION_REPEAT_PENALTY = 1.015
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
# A product evidence tool: lower-case name, served over MCP only. The host's MCP client keeps a
# presented name (`mcp__fundstrace__` plus this) whole only up to 64 characters, so 47 is the limit.
_PRODUCT_NAME = re.compile(r"[a-z][a-z0-9_]{0,46}")
_KEY_NAME = re.compile(r"[a-z][a-z0-9_]{0,47}")
_PRODUCT_PREFIX = f"mcp__{MCP_SERVER}__"
PRODUCT_DESCRIPTION_LIMIT = 400
PRODUCT_TARGET_LIMIT = 96
# Two kinds of argument besides an enumerated one, each declared and each with its own exact rule:
# a short handle the question names (a record number such as "R2"), bound by a pattern and recorded as
# given, and an open text the tool reads (a query), bound in length and recorded only by its digest.
HANDLE_LIMIT = 16
# The one written form of a handle the receipt keeps as given, the same for every tool: a capital letter or two
# and a few digits (R2, C12), `#` and a few digits, or `@` source and record numbers (@3.120). A tool's pattern may
# admit more; a handle outside this form is kept by its length alone, without a digest (a number's digest gives
# the number back to anyone who tries them all), so a run of digits a pattern lets through never reaches a receipt.
RECORDED_HANDLE = re.compile(r"[A-Z]{1,2}[0-9]{1,3}|#[0-9]{1,4}|@[0-9]{1,3}\.[0-9]{1,7}")
_PATTERN_LIMIT = 96
TEXT_LIMIT = 8000
_ID = re.compile(r"[A-Za-z0-9_-]{1,96}")
_FENCE = re.compile(r"\x60\x60\x60(?:json)?[ \t]*\r?\n([\s\S]*?)\r?\n\x60\x60\x60", re.I)
_PROGRESS = {
    "response.content_part.added", "response.content_part.done", "response.output_text.delta",
    "response.output_text.done", "response.function_call_arguments.delta", "response.function_call_arguments.done",
}


class Reasoning(NamedTuple):
    """Fixed reasoning allowances of one review, in tokens, for a turn that offers a tool and for a turn
    that can only answer. 0 leaves reasoning off on those turns: they go to the model as they always did."""
    tools: int
    answer: int


def check_reasoning(value):
    """The allowances a review may be given, or None for a review without reasoning."""
    if value is None:
        return None
    if (not isinstance(value, Reasoning)
            or any(type(tokens) is not int or not 0 <= tokens <= REASONING_LIMIT for tokens in value)):
        raise ValueError("Invalid review reasoning allowance")
    return value if any(value) else None


def _object(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("Duplicate keys in the review wire")
    return out


def decode(raw):
    return json.loads(raw, object_pairs_hook=_object)


def same_json(left, right):
    """Object order and equivalent JSON numbers may differ, but true is never 1."""
    if type(left) is dict and type(right) is dict:
        return left.keys() == right.keys() and all(same_json(value, right[key]) for key, value in left.items())
    if type(left) is list and type(right) is list:
        return len(left) == len(right) and all(same_json(a, b) for a, b in zip(left, right))
    return left == right and (type(left) is type(right) or type(left) in (int, float) and type(right) in (int, float))


class TerminalFailure(ValueError):
    """A fixed stage code. Never constructed from response text."""

    def __init__(self, stage, message=None):
        super().__init__(message or stage)
        self.stage = stage


class MixedSubmission(TerminalFailure):
    """A complete stream attempted a final call with text. Neither part is a proposal."""


class TextBesideCall(TerminalFailure):
    """A complete stream wrote text and then called one evidence tool. The text is not a proposal."""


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
class ReviewTool:
    """A read-only evidence tool the calling domain lends one review.

    `input_schema` is closed by the caller for this one question: an object whose every
    property is required and is an integer or a string from its own `enum`, a short ASCII
    handle under an anchored `pattern` (at most `HANDLE_LIMIT` characters), or one of the
    declared `texts`; a tool without arguments has no properties. `run(arguments)` returns
    `(text, summary)`: the text goes to the model, the small summary into the receipt. The
    summary, the enumerated values and the handles are recorded as given, so none may carry an
    original value; an open text is recorded only by its digest and length. `run` is called synchronously on the gate's request
    thread, outside the review container: it must return well before the review's deadline and
    must not wait for a lock its caller holds while the review runs. Any object with these four
    attributes serves.
    """
    name: str
    description: str
    input_schema: dict
    run: Callable = field(compare=False, repr=False)
    # Only for the final-answer tool (`SUBMIT`): the question's `investigate.Submission`, from which its
    # schema is generated and its arguments are read. Every other tool has none.
    submission: object = field(default=None, compare=False, repr=False)
    # The arguments that are open texts. Each is `{"type": "string", "minLength": 1, "maxLength": N}` in the
    # schema, and only its digest and length are recorded. Every other argument is recorded as given.
    texts: tuple = ()
    # The most characters a result of this tool has (its domain's own limit), or None when it names none: how
    # much room the next call may need.
    limit: int | None = None
    # A tool the review can do without (a lookup that only locates: the case database, the Wiki). When it cannot
    # answer, the model is told so in one line and the review goes on; any other tool's failure ends the review.
    optional: bool = False


# The one tool by which a review with lent tools hands in its final answer. Its call is the answer: the gate
# records the arguments, and the turn after it is answered by the gate (`closing`), never by the model.
SUBMIT = "submit_verdict"
SUBMIT_RESULT = "已收到终答。"


def offered_name(tool):
    """The name the host's MCP client gives the model."""
    return _PRODUCT_PREFIX + tool.name


def handle_pattern(rule):
    """A short handle's rule, `{"type": "string", "pattern": "^…$", "maxLength": n}` with n at most
    `HANDLE_LIMIT`, as its compiled pattern; None unless the rule is exactly that, its pattern anchored ASCII
    that refuses an empty handle."""
    pattern = rule.get("pattern") if type(rule) is dict else None
    if (type(rule) is not dict or rule.keys() != {"type", "pattern", "maxLength"} or rule["type"] != "string"
            or type(rule["maxLength"]) is not int or not 1 <= rule["maxLength"] <= HANDLE_LIMIT
            or type(pattern) is not str or not 2 < len(pattern) <= _PATTERN_LIMIT or not pattern.isascii()
            or pattern[0] != "^" or pattern[-1] != "$"):
        return None
    try:
        compiled = re.compile(pattern)
    except (re.error, RecursionError):
        return None
    return None if compiled.fullmatch("") else compiled


def text_rule(rule):
    """Whether `rule` is exactly an open text's: `{"type": "string", "minLength": 1, "maxLength": N}`, N at most
    `TEXT_LIMIT`."""
    return (type(rule) is dict and rule.keys() == {"type", "minLength", "maxLength"} and rule["type"] == "string"
            and type(rule["minLength"]) is int and rule["minLength"] == 1
            and type(rule["maxLength"]) is int and 1 <= rule["maxLength"] <= TEXT_LIMIT)


# A bounded whole number (a column number, say): recorded as given, so its range stays small.
INTEGER_LIMIT = 9999


def integer_rule(rule, *, physical_row=False):
    """Whether `rule` is exactly a bounded integer's: `{"type": "integer", "minimum": m, "maximum": n}`,
    with a larger, one-based bound only for an import's physical row."""
    lower, upper = 0, INTEGER_LIMIT
    if physical_row:
        from .. import table_archive
        lower, upper = 1, table_archive.EVIDENCE_MAX_RECORDS
    return (type(rule) is dict and rule.keys() == {"type", "minimum", "maximum"} and rule["type"] == "integer"
            and type(rule["minimum"]) is int and type(rule["maximum"]) is int
            and lower <= rule["minimum"] <= rule["maximum"] <= upper)


def _closed_schema(schema, texts=(), *, tool_name=None):
    """Whether `schema` is a closed object, every key required, of enumerated integers and strings, pattern-bound
    handles and the declared open `texts`, each argument under exactly the rule of its kind."""
    if (type(schema) is not dict or schema.keys() != {"type", "additionalProperties", "required", "properties"}
            or schema["type"] != "object" or schema["additionalProperties"] is not False
            or type(schema["properties"]) is not dict or type(schema["required"]) is not list
            or len(set(schema["required"])) != len(schema["required"])
            or set(schema["required"]) != schema["properties"].keys()):
        return False
    if (type(texts) is not tuple or len(set(texts)) != len(texts)
            or not all(type(key) is str and key in schema["properties"] for key in texts)):
        return False
    for key, rule in schema["properties"].items():
        if type(key) is not str or not _KEY_NAME.fullmatch(key) or type(rule) is not dict:
            return False
        if key in texts:
            if not text_rule(rule):
                return False
            continue
        if "pattern" in rule:
            if handle_pattern(rule) is None:
                return False
            continue
        if "minimum" in rule:
            if not integer_rule(rule, physical_row=tool_name == "column_cell" and key == "row"):
                return False
            continue
        if (rule.keys() != {"type", "enum"} or rule["type"] not in ("integer", "string")
                or type(rule["enum"]) is not list or not rule["enum"]):
            return False
        kind = int if rule["type"] == "integer" else str
        values = rule["enum"]
        # A boolean is not an integer here.
        if (not all(type(value) is kind for value in values) or len(set(values)) != len(values)
                or kind is str and not all(1 <= len(value) <= PRODUCT_TARGET_LIMIT for value in values)):
            return False
    return True


def _final_schema(tool, submission):
    """Whether the final-answer tool's schema is exactly the one its answer specification generates."""
    from .decisions import investigate

    if not isinstance(submission, investigate.Submission):
        return False
    try:
        return same_json(tool.input_schema, investigate.submission_schema(submission))
    except (TypeError, ValueError):
        return False


def read_submission(tool, arguments):
    """A final answer handed in through the tool: (the accepted answer, normalized, None, repeats) or (None,
    the refusal code, 0). The code depends only on what was handed in and the question's own structure."""
    from .decisions import investigate

    return investigate.read_submission(arguments, tool.submission)


# The closing turn asks no model: it uses no token.
_CLOSING_USAGE = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def closing(protocol, answer):
    """The gate's own reply to the turn after an accepted final-answer call: the answer as compact JSON, a
    completed stream the host reads as its final text. The model is not asked."""
    text = _json(answer)
    if protocol == CHAT:
        frames = [{"id": "fundstrace-closing", "model": _RECHECK, "choices": [{"index": 0, "delta": {
                      "role": "assistant", "content": text}, "finish_reason": None}]},
                  {"id": "fundstrace-closing", "model": _RECHECK, "choices": [{"index": 0, "delta": {},
                      "finish_reason": "stop"}]},
                  {"id": "fundstrace-closing", "model": _RECHECK, "choices": [], "usage": _CLOSING_USAGE}]
        return b"".join(b"data: " + _json(frame).encode() + b"\n\n" for frame in frames) + b"data: [DONE]\n\n"
    item = {"type": "message", "id": "fundstrace-closing-item", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}]}
    response = {"id": "fundstrace-closing", "model": _RECHECK, "status": "completed", "output": [item],
                "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}}
    frames = [("response.created", {"type": "response.created", "response": {
                  "id": "fundstrace-closing", "model": _RECHECK, "status": "in_progress", "output": []}}),
              ("response.output_item.done", {"type": "response.output_item.done", "output_index": 0, "item": item}),
              ("response.completed", {"type": "response.completed", "response": response})]
    return (b"".join(f"event: {kind}\n".encode() + b"data: " + _json(frame).encode() + b"\n\n"
                     for kind, frame in frames) + b"data: [DONE]\n\n")


def fits(arguments, schema):
    """Whether a call's arguments are exactly one choice of the closed schema: an enumerated value, a handle its
    pattern matches, a whole number in its range, or an open text within its length."""
    return refusal(arguments, schema) is None


def refusal(arguments, schema):
    """Why a call's arguments are not one choice of the closed schema, as one fixed line naming the argument and
    the rule it breaks, never what was sent; None when they fit. The model's server does not hold a tool call to
    its schema (seen 12-17: values outside an enum, a pattern or a length came through), so this is the check."""
    names = "、".join(schema["required"]) or "（不带参数）"
    if type(arguments) is not dict or arguments.keys() != set(schema["required"]):
        return f"参数须正好是：{names}。"
    for key, value in arguments.items():
        rule = schema["properties"][key]
        if "enum" in rule:
            if type(value) is not (int if rule["type"] == "integer" else str) or value not in rule["enum"]:
                return f"{key} 须是所列取值之一：{'、'.join(map(str, rule['enum']))}。"
        elif "pattern" in rule:
            if (type(value) is not str or len(value) > rule["maxLength"] or not value.isascii()
                    or not handle_pattern(rule).fullmatch(value)):
                return f"{key} 须是工具说明里的记录代码写法（如 R1、#2、@3.120），至多{rule['maxLength']}个字符。"
        elif "minimum" in rule:
            if type(value) is not int or not rule["minimum"] <= value <= rule["maximum"]:
                return f"{key} 须是 {rule['minimum']} 到 {rule['maximum']} 之间的整数。"
        elif type(value) is not str or not rule["minLength"] <= len(value) <= rule["maxLength"]:
            return f"{key} 须是 {rule['minLength']} 到 {rule['maxLength']} 个字的文字。"
    return None


def argument_shape(arguments, schema):
    """What refused arguments looked like, without any value or a digest of one: the schema's own argument
    names they carried with each one's JSON type and length, and how many other keys. Refused values are not
    held to any rule, and may write a number."""
    if type(arguments) is not dict:
        return {"type": type(arguments).__name__}

    def kind(value):
        return {"type": type(value).__name__,
                **({"length": len(value)} if isinstance(value, (str, list, dict)) else {})}

    known = schema["properties"]
    return {"fields": {key: kind(arguments[key]) for key in known if key in arguments},
            "other_keys": sum(key not in known for key in arguments)}


def recorded_target(tool, arguments):
    """The arguments of a call as its receipt keeps them: an enumerated value, or a handle in the one recorded
    form, as given; an open text as the digest of its compact JSON (the string as given, not normalized) and its
    length; any other handle by its length alone and a mark that it was not recorded."""
    texts = getattr(tool, "texts", ())
    properties = tool.input_schema["properties"]

    def kept(key, value):
        if key in texts:
            return {"text_sha256": sha256(_json(value).encode()).hexdigest(), "text_chars": len(value)}
        if "pattern" in properties[key] and not RECORDED_HANDLE.fullmatch(value):
            # Most likely a number: its digest could be found by trying every number, so only its length is kept.
            return {"handle_unrecorded": True, "handle_chars": len(value)}
        return value

    return {key: kept(key, value) for key, value in arguments.items()}


class InvalidTools(ValueError):
    """The host cannot serve the proposed evidence tools."""


def check_tools(tools):
    """The tools of one review, in their offering order. Refuses any that cannot be served exactly."""
    tools = tuple(tools)
    try:
        names = [tool.name for tool in tools]
        for tool in tools:
            submission = getattr(tool, "submission", None)
            # Only the final-answer tool takes structured arguments, and only under the schema the answer's
            # own specification generates.
            # The final-answer tool declares no open text: its own rules read and record what is handed in.
            texts = getattr(tool, "texts", ())
            shaped = (_final_schema(tool, submission) and texts == () if tool.name == SUBMIT
                      else submission is None and _closed_schema(tool.input_schema, texts, tool_name=tool.name))
            if (type(tool.name) is not str or not _PRODUCT_NAME.fullmatch(tool.name) or tool.name == TOOL
                    or not callable(tool.run) or type(tool.description) is not str
                    or not 1 <= len(tool.description) <= PRODUCT_DESCRIPTION_LIMIT or not shaped):
                raise InvalidTools("Invalid review tool")
    except AttributeError:
        raise InvalidTools("Invalid review tool") from None
    if len(set(names)) != len(names):
        raise InvalidTools("Invalid review tools")
    return tools


@dataclass(frozen=True)
class WitnessCall:
    """One tool call of the model: a witness page read (`page`) or a product tool (`target`)."""
    call_id: str
    page: str | None
    item_id: str | None = None
    name: str = field(kw_only=True)
    # A product tool's arguments, as the model gave them. The gate checks them against the lent schema.
    target: dict | None = field(default=None, kw_only=True)

    @property
    def arguments(self):
        return {"page": self.page} if self.target is None else self.target

    @property
    def tool_id(self):
        return self.call_id if self.item_id is None else f"{self.call_id}|{self.item_id}"


def _witness_call(name, call_id, arguments, item_id=None):
    args = decode(arguments)
    if (not isinstance(name, str) or not isinstance(call_id, str) or not _ID.fullmatch(call_id)
            or item_id is not None and (not isinstance(item_id, str) or not _ID.fullmatch(item_id))
            or type(args) is not dict):
        raise ValueError("Unexpected review tool call")
    if name in TOOL_NAMES and args.keys() == {"page"} and type(args["page"]) is str:
        return WitnessCall(call_id, args["page"], item_id, name=name)
    # A product tool: whether this review lent it, and the target, the gate decides.
    if (name.startswith(_PRODUCT_PREFIX) and _PRODUCT_NAME.fullmatch(name[len(_PRODUCT_PREFIX):])
            and name[len(_PRODUCT_PREFIX):] != TOOL):
        return WitnessCall(call_id, None, item_id, name=name, target=args)
    raise TerminalFailure("native_stream_rejected", "Tool name outside the review's own")


def _parameters(pages):
    return {"type": "object", "additionalProperties": False, "required": ["page"],
            "properties": {"page": {"type": "string", "enum": list(pages)}}}


def mcp_tool(pages):
    """The tools/list entry. The native request must offer the same text and schema."""
    return {"name": TOOL, "description": _DESCRIPTION, "inputSchema": _parameters(pages)}


def _tool(protocol, pages, *, name):
    function = {"name": name, "description": _DESCRIPTION, "parameters": _parameters(pages)}
    return {"type": "function", "function": function} if protocol == CHAT else {"type": "function", **function}


def mcp_product_tool(tool):
    """The tools/list entry of a product tool. The native request must offer the same text and schema."""
    return {"name": tool.name, "description": tool.description, "inputSchema": tool.input_schema}


def _product_tool(protocol, tool):
    function = {"name": offered_name(tool), "description": tool.description, "parameters": tool.input_schema}
    return {"type": "function", "function": function} if protocol == CHAT else {"type": "function", **function}


def _visible(definition):
    return definition["function"]["name"] if "function" in definition else definition["name"]


def offered_tools(protocol, pages, tools, *, name):
    """Every tool definition a request of this review carries, in the order the host sends them.

    The pinned host (dsh-system-prompt `orderTools`, no `toolOrder` in the review profile)
    sorts the tools by the name the model sees, comparing code units. The names are ASCII,
    so Python's string order is the same.
    """
    offered = ([_tool(protocol, pages, name=name)] if pages else []) + [_product_tool(protocol, tool) for tool in tools]
    return sorted(offered, key=_visible)


def _host_arguments(arguments):
    """The pinned host replays tool arguments with JSON.stringify. Only top-level fields
    (e.g. confidence) can be floating-point numbers. Keep every other byte fixed."""
    def encode(value):
        if type(value) is not float:
            return _json(value)
        if value == 0:
            return "0"
        if 1e-6 <= abs(value) < 1e21:
            return format(Decimal(str(value)), "f").removesuffix(".0")
        return str(value).replace("e-0", "e-")

    return "{" + ",".join(_json(key) + ":" + encode(value) for key, value in arguments.items()) + "}"


def approved_request(payload, protocol, prompt, pages, call=None, witness=None, *, tool, earlier=(), tools=()):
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
    if pages or tools:
        expected["tools"] = offered_tools(protocol, pages, tools, name=tool)
    rounds = [] if call is None else [*earlier, (call, witness)]
    for done, result in rounds:
        if result is None:
            return None
        arguments = _json(done.arguments)
        # A page read keeps the one name the review settled on; a product tool its offered name.
        name = tool if done.target is None else done.name
        if is_chat:
            expected[slot].extend([
                {"role": "assistant", "content": None, "tool_calls": [{"id": done.call_id, "type": "function",
                    "function": {"name": name, "arguments": arguments}}]},
                {"role": "tool", "content": result, "tool_call_id": done.call_id},
            ])
        else:
            expected[slot].extend([
                {"type": "function_call", "id": done.item_id, "call_id": done.call_id, "name": name, "arguments": arguments},
                {"type": "function_call_output", "call_id": done.call_id, "output": result},
            ])
    if same_json(payload, expected):
        return expected
    # Compare against the host's other numeric spelling only after checking
    # the original call and the MCP request. Never copy host bytes into a turn.
    for index, (done, _) in enumerate(rounds):
        if any(type(value) is float for value in done.arguments.values()):
            message = expected[slot][2 * index + 1]
            function = message["tool_calls"][0]["function"] if is_chat else message
            function["arguments"] = _host_arguments(done.arguments)
    return expected if same_json(payload, expected) else None


def forwarded_request(approved, protocol, prompt, schema=None, *, thinking_budget=None, answer_budget=None,
                      reasoning_tokens=0, direction_choice=False, prefix=False):
    """Serialize an approved body for the model and name what the gate appended.

    Nothing here is copied from the host's bytes: key order follows the approved
    structure, whitespace is fixed and the opening turn takes one spelling.
    """
    is_chat = protocol == CHAT
    slot = "messages" if is_chat else "input"
    opening = {"role": "user", "content": prompt if is_chat else [{"type": "input_text", "text": prompt}]}
    body = {**approved, slot: [opening, *approved[slot][1:]]}
    if body.keys() & (FIXED_FIELDS.keys() | {"json_schema", "reasoning_budget_tokens", "parallel_tool_calls", "repeat_penalty",
                                             "tool_choice"}):
        raise ValueError("Approved review body already carries a gate field")
    body.update(FIXED_FIELDS)
    if prefix:
        body["cache_prompt"] = True
    added = list(FIXED_FIELDS)
    if is_chat and body.get("tools"):
        # The gate binds exactly one call and its evidence to each turn.
        # Ask llama-server for that shape, and still reject parallel replies.
        body["parallel_tool_calls"] = False
        added.append("parallel_tool_calls")
    if answer_budget is not None:
        # Keep the same local context allowance as the thinking experiment.
        # Do not send a reasoning budget in non-thinking mode.
        if (not is_chat or thinking_budget is not None or type(answer_budget) is not int
                or answer_budget < max(_PREDICT, body["max_tokens"])):
            raise ValueError("Invalid local answer budget")
        body["max_tokens"] = answer_budget
    if thinking_budget is not None:
        # The pinned host always requests 256. Validate that native envelope
        # unchanged; only the gate may spend the remaining local context.
        if not is_chat or type(thinking_budget) is not int or thinking_budget < max(_PREDICT, body["max_tokens"]):
            raise ValueError("Invalid local review budget")
        # b12548 counts thinking and the final answer against one maximum.
        # Keep the complete original reply allowance even at the context limit.
        body["reasoning_budget_tokens"] = thinking_budget - _PREDICT
        added.append("reasoning_budget_tokens")
        body["max_tokens"] = thinking_budget
        body["chat_template_kwargs"] = {"enable_thinking": True}
    if reasoning_tokens:
        # A fixed allowance for this turn, on top of what the answer already had: the same question
        # reasons with the same allowance whatever else the conversation holds.
        if (not is_chat or thinking_budget is not None or type(reasoning_tokens) is not int
                or not 0 < reasoning_tokens <= REASONING_LIMIT):
            raise ValueError("Invalid local reasoning allowance")
        body["reasoning_budget_tokens"] = reasoning_tokens
        added.append("reasoning_budget_tokens")
        body["max_tokens"] += reasoning_tokens
        body["chat_template_kwargs"] = {"enable_thinking": True}
    if schema is not None:
        body["json_schema"] = schema
        added.append("json_schema")
    if direction_choice:
        if not is_chat or not schema or body.get("tools") or thinking_budget is not None or reasoning_tokens:
            raise ValueError("Invalid blind direction review")
        body["repeat_penalty"] = DIRECTION_REPEAT_PENALTY
        added.append("repeat_penalty")
    return _json(body).encode(), added


def without_reasoning(raw):
    """Drop private Qwen deltas before the host sees them or builds another turn.

    Keep every frame (including its model ID, tool fragments and finish reason)
    for the ordinary complete-stream checks. Never turn reasoning into content.
    """
    return split_reasoning(raw)[0]


def split_reasoning(raw):
    """The stream without its private deltas (`without_reasoning`), how many deltas carried reasoning, and
    their text. The count is all the receipt keeps of them. The text never reaches the host, a later turn or
    the receipt: the gate has the model server count its tokens, to see whether the reasoning used its whole
    allowance (a delta may hold more than one token), and hands it to a tester's trace where one is on
    (`decisions.review_trace`)."""
    frames, private, text = [], 0, []
    for line in raw.splitlines():
        # llama-server sends an empty SSE comment while a long turn runs.
        # It carries no response, tool argument, model identity or completion.
        if not line.strip() or line == b":":
            continue
        if not line.startswith(b"data:"):
            raise ValueError("Invalid chat stream")
        data = line[5:].strip()
        if data != b"[DONE]":
            frame = decode(data)
            for choice in frame["choices"]:
                reasoning = choice["delta"].pop("reasoning_content", None)
                if reasoning is not None and type(reasoning) is not str:
                    raise ValueError("Invalid reasoning delta")
                private += bool(reasoning)
                text.append(reasoning or "")
            data = _json(frame).encode()
        frames.append(b"data: " + data + b"\n\n")
    return b"".join(frames), private, "".join(text)


def without_text(raw):
    """(stream, text): a complete stream that wrote text beside one tool call (`TextBesideCall`), without that text,
    and the text. The call, its frames and the finish reason stay as they came; `terminal` reads the result again
    under every rule."""
    frames, text = [], []
    for line in raw.splitlines():
        if not line.strip() or line == b":":
            continue
        data = line[5:].strip()
        if data != b"[DONE]":
            frame = decode(data)
            for choice in frame["choices"]:
                text.append(choice["delta"].pop("content", None) or "")
            data = _json(frame).encode()
        frames.append(b"data: " + data + b"\n\n")
    return b"".join(frames), "".join(text)


def _chat_terminal(raw):
    parts, names, arguments = [], [], []
    response_id = call_id = finish = None
    # As on the Responses route: every frame that names a model must name the
    # recheck model, and at least one frame must name it.
    done = named = False
    for line in raw.splitlines():
        # llama-server sends an empty SSE comment while a long turn runs.
        # It carries no response, tool argument, model identity or completion.
        if not line.strip() or line == b":":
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
            if type(calls) is not list or not calls:
                raise ValueError("Expected only one chat tool")
            # The gate asks for one call a turn (parallel_tool_calls false). Two in one turn end the review
            # under their own stage: with the final-answer tool lent it is a malformed answer, never retried.
            if len(calls) != 1:
                raise TerminalFailure("native_parallel_calls")
            part = calls[0]
            if type(part.get("index")) is not int or part["index"] < 0:
                raise ValueError("Invalid chat tool index")
            if part["index"] != 0:
                raise TerminalFailure("native_parallel_calls")
            if (part.get("type", "function") != "function"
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
    if finish == "tool_calls" and names:
        if "".join(parts).strip():
            if "".join(names) == _PRODUCT_PREFIX + SUBMIT:
                # Retain strict framing, ID and single-call validation. Never
                # return the arguments or the text to the caller as an answer.
                _witness_call("".join(names), call_id, "".join(arguments))
                raise MixedSubmission("native_stream_rejected", "Text beside the final answer's call")
            _witness_call("".join(names), call_id, "".join(arguments))
            raise TextBesideCall("native_stream_rejected", "Text beside a tool call")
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
        if (kind in ("response.output_item.added", "response.output_item.done")
                and type(frame.get("output_index")) is int and frame["output_index"] > 0
                and type(frame.get("item")) is dict and frame["item"].get("type") == "function_call"):
            # A second call in one turn (see `_chat_terminal`).
            raise TerminalFailure("native_parallel_calls")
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
