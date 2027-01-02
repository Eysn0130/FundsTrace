"""Local transport for approved original-source reviews in the official host."""
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
from http.client import HTTPConnection, HTTPException, IncompleteRead
from http.server import BaseHTTPRequestHandler
import hmac
import json
import math
import re
import secrets
from time import monotonic
from threading import Event, Lock, Thread, Timer

from . import desktop_model_trial as models, official_review_wire as wire, review_isolation_win as isolation
from .cases import ServiceError
from . import inference_slot
from .loopback_http import LoopbackHTTPServer


_WITNESS_PATH = "/read_source_witness"
_MCP_PATH = "/mcp"
# One plain JSON reply per POST reads the same under each of these revisions,
# latest first. A client asking for any other is offered the latest, as the
# specification recommends. The pinned client first
# probes with server/discover offering 2026-07-28, a revision without an
# initialize handshake; the gate refuses the probe and the client falls back to
# initialize with 2025-11-25 (run with the pinned host on 2026-12-03). The
# receipt records each version exchange.
_MCP_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
_MCP_VERSION = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_MCP_VERSION_META = "io.modelcontextprotocol/protocolVersion"
# MCP-Protocol-Version arrived in 2025-06-18. After a handshake every MCP
# request must name the settled revision in it; only a handshake settled on an
# earlier revision may leave it out.
_MCP_HEADERLESS = ("2025-03-26", "2024-11-05")
_VERSION_REJECTED = models._json({"jsonrpc": "2.0", "error": {
    "code": -32000, "message": "Bad Request: Unsupported protocol version"}, "id": None}).encode()
_JSON = "application/json"


# A domain's line on what to send, as the refusal of its target passes it on.
_REFUSAL_LINE = 200


def _digest(value):
    return sha256(value).hexdigest()


_FAILURE_CODE = re.compile(r"[a-z][a-z0-9_]{0,47}")


def _units(text):
    """One text as the pinned host's model client counts it: 3.5 characters a token, of UTF-16 code units."""
    return -(-len(text.encode("utf-16-le")) // 7)


def _string_keys(value, depth=0):
    """Whether every mapping inside `value` has string keys only, within a fixed depth."""
    if depth > 16:
        return False
    if isinstance(value, dict):
        return all(type(key) is str and _string_keys(item, depth + 1) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return all(_string_keys(item, depth + 1) for item in value)
    return True


def _reply_limit(raw):
    """The most bytes the reply to this request may have: what the tokens it allows (reasoning included) can take,
    never less than an ordinary model reply may have, and never more than the largest allowance there is can take."""
    request = json.loads(raw)
    tokens = request["max_tokens"] if "max_tokens" in request else request["max_output_tokens"]
    return max(models._MAX_BYTES, min(tokens, wire.CONTEXT + wire.REASONING_LIMIT) * _BYTES_PER_TOKEN)


class _VersionRejected(ValueError):
    """An MCP request after the handshake that does not name the settled revision."""


# The pinned host's model client keeps this many estimated tokens free of the
# declared window before it lowers the answer allowance (pi-ai 1.8.0, 3.5 characters
# a token; for a window with 32768 or more tokens to spare it keeps 15 % instead).
_CLIENT_RESERVE = 4096
# Tokens the chat template and the tool definition add around the counted texts.
_TEMPLATE_ALLOWANCE = 512
# What another call may bring into the window, where the lent tools name no limit of their own: the characters
# of a result, the tokens of the call itself, and the fewest tokens a character is counted as (measured on the
# review model: prose and tool definitions .3 to .6, rows of numbers .7 to .85).
_RESULT_CHARACTERS = 1500
_CALL_TOKENS = 64
_TOKENS_PER_CHARACTER = .5
# Units of the host's own character count (`estimate`) a result must leave free: room for the gate's own lines
# (a correction, a repeat, an unavailable tool), each of which must still fit after it.
_LINE_UNITS = 96
# Bytes of a streamed reply for each token its request allows. The model server sends every token in a chunk of its
# own, and each repeats the envelope (id, model, build, finish reason): 200 to 300 bytes around a few of text. An
# average over the whole turn, worked out from the form in which llama-server writes its chunks, not measured.
_BYTES_PER_TOKEN = 512
# A tool's own failure that may pass by itself: tried again after these pauses (seconds) before it counts. An
# original that does not parse, or a case too large for the memory it may take, fails the same way again and
# is not among them; nor is an attempt tried again that itself took longer than `_RETRY_WITHIN`.
_TEMPORARY = frozenset({"busy", "io", "snapshot_closed", "knowledge_unavailable"})
_RETRY_PAUSES = (.5, 2.0)
_RETRY_WITHIN = 10.0
# A failure that ends the review whatever the tool: the question itself is no longer the one that was asked.
_REVOKED = frozenset({"stale", "binding_invalid"})
# What ends a review whichever tool it comes from, an optional one included: the question is no longer the one
# asked (also when its table is no longer in the preview); the time ran out or the user (or a shutdown)
# interrupted, which is no fault of a tool and is asked again under its own reason; or an original that changed
# or cannot be read back, after which nothing read under this question can be trusted to be what was registered.
# Any other failure is one call's: the model is told in one line and the review goes on (`_run`).
_ENDS = _REVOKED | {"investigation_timeout", "investigation_interrupted", "source_unavailable", "source_unreadable",
                    "source_changed", "source_missing", "region_not_in_preview"}


class _ReviewExchange:
    # The host's profile decides which registered name it offers the model.
    tool_names = wire.TOOL_NAMES

    def __init__(self, provider, prompt, offers, read, before_request, binding, tool_budget=None, *,
                 answer_schema=None, tools=(), thinking=False, reasoning=None, trace=None):
        # A tester's trace of this review (`decisions.review_trace`), or None. It is told what the receipt
        # never holds: arguments, results, reasoning. It cannot change the review.
        self.trace = trace
        # The product evidence tools the calling domain lends this review, in offering order.
        self.tools = wire.check_tools(tools)
        self.product = {wire.offered_name(tool): tool for tool in self.tools}
        # The final-answer tool, when the domain lends one: its accepted arguments are the answer, and calls
        # it refused (malformed, one more allowed) are counted.
        self.submit = next((tool for tool in self.tools if tool.name == wire.SUBMIT), None)
        self.verdict = None
        self.verdict_refused = 0
        # (answer, codes of its basis) of the first hand-in, whatever became of it and whether it was given back (`_note`).
        self.first_hand_in = None
        self.verdict_refusal = None
        # A hand-in with text beside it before any original was read: nothing is accepted until one is (`_submit`).
        self.read_owed = False
        # The hand-ins given back without spending the one correction, by code: each at most once.
        self.handed_back = []
        self.verdict_deduped = 0
        self.comment_dropped = False
        # Lent tools' calls refused for their arguments (answered with one fixed line; `wire.CORRECTIONS_IN_A_ROW`
        # and `wire.CORRECTIONS` say how often); the open call's refusal line while it waits for the host to run
        # it. A refused call spends no budget.
        self.tool_refused = 0
        self.refused_in_a_row = 0
        self.call_refusal = None
        # Results the window could not take (answered with one fixed line; the tools are withdrawn next), and
        # optional tools that could not answer (told so in one line; the review goes on without them).
        self.tool_withheld = 0
        self.tool_unavailable = 0
        self.unavailable = set()
        # Calls of the other lent tools that failed without ending the review (told so in one line too), by tool
        # and arguments, with their code: the same call is not run a second time. And every lent tool's failure
        # of this review, as tool name and fixed code, for the receipt: never an argument, a result or a message.
        self.failed_calls = {}
        self.tool_failures = []
        # Calls already answered with their result, by tool and arguments, and how often one was asked again:
        # the same call brings the same bytes, so it is answered with one line and not run or delivered twice.
        self.delivered = {}
        self.tool_repeated = 0
        self.window_full = False
        # The conversation as the model server last counted it: tokens and the characters they stand for; and
        # as the host's client counts it, with the most that count may reach.
        self.window_tokens = None
        self.window_characters = None
        self.host_units = None
        self.host_limit = None
        # Set when the review is closed: a pause before a retry ends at once.
        self._ended = Event()
        # Unless the calling domain grants otherwise, the total number of reads and
        # tool calls is the number of registered pages and lent tools plus one.
        if tool_budget is None:
            tool_budget = len(offers) + len(self.tools) + 1
        if type(tool_budget) is not int or tool_budget < 1:
            raise ValueError("Invalid review tool budget")
        if answer_schema is not None and type(answer_schema) is not dict:
            raise ValueError("Invalid review answer schema")
        reasoning = wire.check_reasoning(reasoning)
        if (thinking or reasoning) and provider.protocol != wire.CHAT:
            raise ValueError("Thinking is registered only for local chat reviews")
        if thinking and reasoning:
            raise ValueError("A review reasons within the remaining context or a fixed allowance, not both")
        self.thinking = thinking
        # Fixed allowances by turn (`wire.Reasoning`), or None. A turn whose allowance is 0 is sent
        # exactly as a review without reasoning sends it.
        self.reasoning = reasoning
        self.thinking_budget = None
        self.answer_budget = None
        self.provider = provider
        self.prompt = prompt
        self.pages = tuple(offers)
        self.read = read
        self.before_request = before_request
        self.check_delivery = None
        self.binding = binding
        self.tool_budget = tool_budget
        # The direct path's answer schema. It constrains only a request that offers no tool.
        if self.submit is not None and answer_schema is not None and not wire.same_json(
                self.submit.input_schema, answer_schema):
            raise ValueError("Final review schema differs from the submission schema")
        self.answer_schema = answer_schema
        # Only the product's blind, single-column direction question
        # was checked with this decoding setting, and only answered without reasoning. The host
        # cannot supply the schema or inherit the setting on a tool follow-up.
        self.direction_choice = (
            provider.decision and provider.protocol == wire.CHAT and not thinking
            and not (reasoning and reasoning.answer)
            and not self.pages and not self.tools and provider.answer_format == "json_schema"
            and answer_schema == {"type": "object", "properties": {
                "choice": {"type": "string", "enum": ["direction", "NEW", "NONE"]}},
                "required": ["choice"], "additionalProperties": False})
        self.answer_constrained = False
        self.path = wire.PATHS[provider.protocol]
        self.requests = []
        self.tool = None
        # The open tool call with its result and receipt. A round the model has
        # already been answered moves to `rounds` as (call, result, receipt).
        self.call = None
        self.witness = None
        self.read_attempted = False
        self.tool_receipt = None
        self.rounds = []
        # Only lent tools, never page reads. A returned result and a
        # verified follow-up sent to the model need no terminal proposal.
        self.tools_executed = 0
        self.tools_forwarded = 0
        self.original_delivered = False
        self.mcp_methods = {}
        self.mcp_versions = []
        self.mcp_settled = None
        self.answer = None
        self.failed = False
        self.terminal_failure = None
        # The failing lent tool's code, when a tool failed the review.
        self.tool_failure = None
        # Set once the host has returned: a request handler still running reads nothing more.
        self.closed = False
        # The host cannot carry this identity to another exchange. A blind
        # answer, a separate hand-in and an unbound call always start fresh.
        self.inference_profile = None
        self.prefix_scope = (inference_slot.Scope() if provider.decision and binding and self.tools
                             and provider.protocol == wire.CHAT else None)
        self._socket_guard = Lock()
        self._socket = None

    def approved_request(self, payload, protocol, prompt, pages, call, witness):
        """The body this review expects in place of `payload`, or None when they differ."""
        return wire.approved_request(payload, protocol, prompt, pages, call, witness, tool=self.tool,
                                     earlier=[done[:2] for done in self.rounds], tools=self.tools)

    def _refuse(self, stage, message):
        # The first failure of a review keeps its stage.
        if self.terminal_failure is None:
            self.terminal_failure = stage
            # The gate's own fixed words, never the model's.
            self._trace("refused", stage=stage, why=message)
        raise ValueError(message)

    def _check_active(self):
        if self.closed:
            raise ValueError("Review is closed")
        self.before_request()
        if self.check_delivery is not None:
            # The container's live policy applies to both model requests after
            # connect() and results about to go back to the Harness.
            self.check_delivery()
        if self.closed:
            raise ValueError("Review is closed")

    @contextmanager
    def _sending(self, sock):
        # Each request carries this exchange's own grant through connect().
        # A late handler cannot publish its socket into the next review.
        self._check_active()
        with self._socket_guard:
            if self.closed:
                raise ValueError("Review is closed")
            self._socket = sock
        try:
            yield self._sent
        finally:
            with self._socket_guard:
                self._socket = None

    def _sent(self):
        # Called after the complete approved request was written, even if
        # the model never replies. A retry sends the same evidence again. Only
        # one call can be open, and only a successful evidence run advances it.
        with self._socket_guard:
            if not self.closed and self.tools_forwarded < self.tools_executed:
                self.tools_forwarded += 1
                # A successful MCP response can be a schema, a refusal or
                # a lead. Use the current question's original-cell citations
                # only once that exact text has reached the reviewer.
                receipt = self.tool_receipt or {}
                summary = receipt.get("summary") or {}
                from .decisions.investigate import ReviewTool
                if (self.call is not None and isinstance(self.product.get(self.call.name), ReviewTool)
                        and summary.get("cited") and not summary.get("truncated")
                        and type(summary.get("original_cells")) is int
                        and summary["original_cells"] == len(summary["cited"]) and "cited_total" not in summary
                        and isinstance(summary.get("numbers"), dict) and not summary["numbers"].get("refused")
                        and summary.get("tool") == receipt.get("tool")
                        and summary.get("finding_sha256") == receipt.get("result_sha256")):
                    self.original_delivered = True

    def close(self):
        self._ended.set()
        with self._socket_guard:
            self.closed = True
            self.prefix_scope = None
            abandoned = self._socket
        if abandoned is not None:
            models._shutdown(abandoned)

    def _fit_witness(self, text):
        # A source read can outlive the grant, and tokenization can too.
        # Neither a late page nor a late product tool result may leave the gate.
        self._check_active()
        self.witness = text
        self.measure(self.estimate())
        self._check_active()

    def accept(self, path, raw, versions=(), *, on_correction=None):
        """`versions` holds every MCP-Protocol-Version header line of the request."""
        if self.failed or self.answer is not None or self.closed:
            raise ValueError("Review is closed")
        if path == _MCP_PATH:
            # The header is checked before the body is read, so a wrong revision
            # is reported as such whatever the body holds.
            self._check_version(versions)
            return self._mcp(wire.decode(raw))
        data = wire.decode(raw)
        if path == _WITNESS_PATH:
            return 200, _JSON, self._witness(data)
        if path != self.path:
            raise ValueError("Unexpected review endpoint")
        return 200, "text/event-stream", self._native(data, raw, on_correction)

    def _short_of_time(self):
        """In a background decision: less is left than one more tool turn and the final answer need.
        The model then gets the result it asked for and must answer; what it read is not wasted."""
        provider = self.provider
        return bool(provider.decision and provider.deadline - monotonic() < wire.TURN_SECONDS + wire.FINAL_SECONDS)

    def _native(self, data, raw, on_correction):
        # A follow-up must deliver the result of the open tool call. Nothing
        # follows a direct answer or a failed turn.
        check = (data, self.provider.protocol, self.prompt, self.pages, self.call, self.witness)
        approved = None
        if self.requests:
            if self.witness is not None:
                approved = self.approved_request(*check)
        else:
            # The first request fixes the one name this review uses throughout.
            for name in self.tool_names:
                self.tool = name
                approved = self.approved_request(*check)
                if approved is not None:
                    break
        if approved is None:
            raise ValueError("Unapproved native review body")
        if self.verdict is not None:
            # The turn after an accepted final answer: the gate answers it with that answer; the model is not
            # asked and nothing it might say is taken.
            self._check_active()
            body = wire.closing(self.provider.protocol, self.verdict)
            self.requests.append({"request_sha256": _digest(raw), "synthetic": True, "response_sha256": _digest(body)})
            self.answer = wire.terminal(body, self.provider.protocol)
            return body
        # The host's bytes end here. The model receives the gate's own
        # serialization of the approved body with the registered fields appended.
        # With lent tools, the turn after the last call the budget allows carries
        # no tool: the model can only answer, within the answer schema if any.
        withdrawn = None
        if self.tools and self.call is not None:
            if self._spent() >= self.tool_budget:
                withdrawn = "budget"
            elif self._short_of_time():
                withdrawn = "time"
            elif self._short_of_room():
                withdrawn = "window"
            elif self.tool_repeated >= wire.REPEATS:
                withdrawn = "repeat"
        body, result = self._ask(raw, approved, withdrawn)
        # Text while tools are still offered: retry an unreadable proposal or
        # an early hand-in once, under the answer schema. The host sees only
        # the retry. The two sends carry the very same evidence.
        if (not withdrawn and approved.get("tools") and self.answer_schema is not None
                and self.provider.answer_format == "json_schema" and not isinstance(result, wire.WitnessCall)
                and (result is None or self.submit is not None)):
            # A refused submit_verdict already spent this question's
            # single correction. Early text and mixed calls share it.
            if self.verdict_refused:
                self._refuse("verdict_invalid", "Final answer refused twice")
            withdrawn = "early_answer"
            if self.submit is not None and isinstance(result, dict):
                self._note(result)  # A hand-in written as text while tools were offered is refused like the others.
            # Revocation can stop the retry before it acquires its own request entry.
            self.requests[-1]["withdrawn_because"] = withdrawn
            if on_correction is not None and self.provider.decision:
                self._check_active()
                on_correction()
            body, result = self._ask(raw, approved, withdrawn)
        self._check_active()
        if isinstance(result, wire.WitnessCall):
            if withdrawn:
                self._refuse("tool_budget_exceeded" if withdrawn in ("budget", "time", "window", "repeat")
                             else "native_stream_rejected", "No tool is offered on the final turn")
            refused = None
            if result.target is not None:
                # A product tool: lent to this review, and a target it was lent for.
                tool = self.product.get(result.name)
                if tool is None:
                    self._refuse("native_stream_rejected", "Review tool this review did not lend")
                # Arguments outside the lent schema are answered with one fixed line and may be corrected, a
                # limited number of times; a final answer's are read when it runs and answered the same way.
                refused = None if tool is self.submit else wire.refusal(result.target, tool.input_schema)
                if refused is not None and not self._may_correct():
                    self.tool_refused += 1
                    self._refuse("tool_arguments_invalid", "Review tool arguments refused too often")
            else:
                if self.pages and result.name != self.tool:
                    self._refuse("native_stream_rejected", "Review tool under a name this review did not offer")
                # Scope first: a page outside the registered ones is refused as such
                # even when the call is also beyond the budget.
                if result.page not in self.pages or self.read is None:
                    raise ValueError("Review tool outside its original scope")
            # Page-only reviews retain the witness protocol and its own scope check above.
            if self._spent() >= self.tool_budget:
                self._refuse("tool_budget_exceeded", "Review tool outside its budget")
            if self.call is not None:
                self.rounds.append((self.call, self.witness, self.tool_receipt))
            self.call, self.witness, self.read_attempted, self.tool_receipt = result, None, False, None
            self.call_refusal = refused
        else:
            # With a final-answer tool lent, a text answer is still recorded (the host's own terminal must
            # match it). Only on the turn the tools were withdrawn is it the final answer, read as a hand-in.
            self.answer = result
            if self.submit is not None and withdrawn and self.answer_constrained:
                self._final_text(result)
        return body

    def _ask(self, raw, approved, withdrawn):
        """Serialize the cache decision with this process's actual model call."""
        endpoints = self.provider.endpoints
        if hasattr(endpoints, "inference_slot"):
            self._check_active()
            _, port = endpoints[models._RECHECK]
            slot = endpoints.inference_slot(port)
            if slot:
                profile = endpoints.inference_profile()
                if self.inference_profile and profile != self.inference_profile:
                    raise models.ProviderError("model lease ended")
                self.inference_profile = profile
                scope = self.prefix_scope if not withdrawn else None
                with slot.turn(scope, self.provider._remaining(), check_waiter=self._check_waiter) as turn:
                    body, result = self._ask_model(raw, approved, withdrawn, turn=turn, port=port, slot=slot)
                    turn.complete = result is not None and not self.closed
                    return body, result
        return self._ask_model(raw, approved, withdrawn)

    def _check_waiter(self):
        # The host can leave a handler waiting behind a foreground request.
        # Poll only the lease here. The full source and delivery checks still
        # run before forwarding and again on the connected socket.
        if self._ended.is_set() or self.provider.preempted:
            raise models.ProviderError("model lease ended")
        self.provider._remaining()

    def _ask_model(self, raw, approved, withdrawn, *, turn=None, port=None, slot=None):
        """Forward one approved turn. Record the path before a failed reply can lose it."""
        if withdrawn:
            approved = {key: value for key, value in approved.items() if key != "tools"}
            if self.submit is not None:
                self.answer_schema = self.submit.input_schema
        constrain = (self.answer_schema is not None and not approved.get("tools")
                     and self.provider.answer_format == "json_schema")
        reasoning = 0
        if self.reasoning is not None:
            reasoning = self.reasoning.tools if approved.get("tools") else self.reasoning.answer
        forwarded, added = wire.forwarded_request(approved, self.provider.protocol, self.prompt,
                                                  self.answer_schema if constrain else None,
                                                  thinking_budget=self.thinking_budget, answer_budget=self.answer_budget,
                                                  reasoning_tokens=reasoning, direction_choice=self.direction_choice,
                                                  prefix=turn is not None and turn.reuse)
        self._check_active()
        entry = {"request_sha256": _digest(raw), "forwarded_sha256": _digest(forwarded),
                 "forwarded_bytes": len(forwarded), "added_fields": added}
        if turn is not None:
            entry["cache_prompt"] = turn.reuse
        if self.window_tokens is not None:
            # What the model server counted of this turn's text: how full the window really is.
            entry["window_tokens"] = self.window_tokens
        if withdrawn:
            entry.update(tools_withdrawn=True, withdrawn_because=withdrawn)
        if withdrawn == "early_answer":
            entry["early_answer"] = {key: self.requests[-1][key] for key in ("forwarded_sha256", "response_sha256")}
            if self.requests[-1].get("mixed_submission"):
                entry["early_answer"]["rejected"] = "mixed_submission"
            self.requests[-1] = entry
        else:
            self.requests.append(entry)
        self.answer_constrained = self.answer_constrained or constrain
        if self.answer_budget is not None:
            entry["max_tokens"] = self.answer_budget
        if self.thinking:
            entry["max_tokens"] = self.thinking_budget
            entry["reasoning_budget_tokens"] = self.thinking_budget - models._PREDICT
        if self.reasoning is not None:
            # Each turn names its own allowance, 0 included: the review's turns need not agree.
            entry["reasoning_budget_tokens"] = reasoning
            if reasoning:
                entry["max_tokens"] = (self.answer_budget or approved["max_tokens"]) + reasoning
        try:
            body = self.provider._forward(self.path, forwarded, sending=self._sending, expected_port=port, expected_slot=slot)
        except wire.TerminalFailure as exc:
            self._refuse(exc.stage, "Review HTTP response rejected")
        except (OSError, IncompleteRead) as exc:
            # The deadline timer can cut a socket mid-chunk. Classify at the failed
            # turn, before host teardown, and never parse or retry a partial reply.
            expired = not self.provider.preempted and monotonic() >= self.provider.deadline
            if isinstance(exc, TimeoutError) or expired:
                self._refuse("native_http_timeout", "Review HTTP timeout")
            if isinstance(exc, IncompleteRead):
                self._refuse("native_http_incomplete", "Incomplete review HTTP response")
            self._refuse("native_http_interrupted", "Review HTTP interrupted")
        except HTTPException:
            self._refuse("native_stream_unreadable", "Invalid review HTTP response")
        entry["response_sha256"] = _digest(body)
        try:
            thought = None
            if self.thinking or reasoning:
                # Private deltas never reach the host or any later turn.
                body, private, thought = wire.split_reasoning(body)
                if reasoning:
                    entry["reasoning_deltas"] = private
                    self._count_reasoning(entry, reasoning, thought)
            self._trace("turn", turn=len(self.requests), tools_offered=bool(approved.get("tools")),
                        withdrawn_because=withdrawn or None, window_tokens=self.window_tokens,
                        reasoning_allowance=reasoning, reasoning_tokens=entry.get("reasoning_tokens"),
                        reasoning_spent=entry.get("reasoning_spent", False), reasoning=thought or None)
            try:
                return body, wire.terminal(body, self.provider.protocol)
            except wire.TextBesideCall:
                if not (self.tools and approved.get("tools")):
                    raise
                # A sentence before a tool call ("I look at the samples next"). The server's grammar binds the call,
                # not the text before it, and at temperature 0 the same turn would come again. The text is dropped
                # as reasoning is: it is no answer and never reaches the host, a later turn or the receipt (a
                # tester's trace, where one is on, holds it). The call then passes every check a call without text
                # passes.
                body, text = wire.without_text(body)
                entry["text_dropped"] = True
                self._trace("text_dropped", turn=len(self.requests), text=text)
                return body, wire.terminal(body, self.provider.protocol)
        except wire.TerminalFailure as exc:
            if (approved.get("tools") and self.answer_schema is not None and self.provider.answer_format == "json_schema"
                    and exc.stage in ("proposal_unparseable", "proposal_shape_invalid")):
                return body, None
            if (isinstance(exc, wire.MixedSubmission) and self.submit is not None and self.original_delivered
                    and approved.get("tools") and self.answer_schema is not None
                    and self.provider.answer_format == "json_schema"):
                # A rejected hand-in gets the existing one tool-free final turn.
                # No evidence tool is replayed and no rejected content is forwarded.
                entry["mixed_submission"] = True
                try:
                    self._note(wire.terminal(wire.without_text(body)[0], self.provider.protocol).target)
                except (wire.TerminalFailure, ValueError, TypeError, KeyError, AttributeError):
                    self._note(None)  # What it named can't be told: whatever comes next was named after it.
                return body, None
            if (isinstance(exc, wire.MixedSubmission) and self.submit is not None and not self.original_delivered
                    and not self.read_owed and not self.verdict_refused and approved.get("tools")):
                # The same, but no original was read yet: the hand-in is given back once with the request to read
                # (`_submit`), whatever it says. The text beside it is dropped as beside an evidence call.
                body, text = wire.without_text(body)
                entry["text_dropped"] = self.read_owed = True
                self._trace("text_dropped", turn=len(self.requests), text=text)
                return body, wire.terminal(body, self.provider.protocol)
            self.terminal_failure = exc.stage
            self._trace("refused", stage=exc.stage, why=str(exc))
            raise
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            # The reader or server failed. No evidence of a bad model answer.
            self._refuse("native_stream_unreadable", "Unreadable review stream")

    def _trace(self, event, **fields):
        """Tell the tester's trace, where one is on. A trace that fails changes nothing."""
        if self.trace is not None and not self.closed:
            try:
                self.trace(event, **fields)
            except Exception:  # noqa: BLE001
                pass

    def _count_reasoning(self, entry, allowance, thought):
        """Whether this turn's reasoning used its whole allowance, by the model server's own count of its text.
        The server ends reasoning at the allowance and the model then answers on what it had thought so far:
        such an answer must not pass for one reasoned to the end, so the turn is marked. A count that cannot be
        had marks the turn too: nothing shows that the reasoning was whole."""
        try:
            tokens = self.provider._request(models._RECHECK, "/tokenize", {
                "content": thought, "add_special": False, "parse_special": False},
                sending=self._sending).get("tokens") if thought else []
        except (models.ProviderError, OSError, ValueError, TypeError, AttributeError):
            # A review that was withdrawn, closed or out of time meanwhile ends as such, not as cut-off reasoning.
            self._check_active()
            tokens = None
        if type(tokens) is list:
            entry["reasoning_tokens"] = len(tokens)
        if type(tokens) is not list or len(tokens) >= allowance - wire.REASONING_MARGIN:
            entry["reasoning_spent"] = True

    def paths(self):
        """The receipt's fields on how the review went, available whether or not it ended with an answer."""
        return {"tool_refused": self.tool_refused, "verdict_refused": self.verdict_refused,
                "tool_withheld": self.tool_withheld, "tool_unavailable": self.tool_unavailable,
                "tool_repeated": self.tool_repeated, "verdict_handed_back": list(self.handed_back),
                "tool_failures": [list(failure) for failure in self.tool_failures],
                "final_round_constrained": bool(self.tools) and self.answer_constrained,
                "native_turns": [{key: entry[key] for key in ("withdrawn_because", "reasoning_budget_tokens",
                                                               "reasoning_spent", "synthetic", "text_dropped") if key in entry}
                                 for entry in self.requests]}

    def _may_correct(self):
        """Whether one more call with wrong arguments is still answered with its correction line."""
        return self.refused_in_a_row < wire.CORRECTIONS_IN_A_ROW and self.tool_refused < wire.CORRECTIONS

    def _short_of_room(self):
        """With lent tools, after a result: the window cannot take the smallest result another call may bring
        and still leave the final answer its share. The model then gets what it read and must answer."""
        if self.window_full:
            return True
        if self.window_tokens is None:
            return False  # Nothing was counted: a review outside the decision queues keeps its own limits.
        limits = [getattr(tool, "limit", None) or _RESULT_CHARACTERS for tool in self.tools
                  if tool is not self.submit and tool.name not in self.unavailable]
        if not limits:
            return False
        rate = max(self.window_tokens / max(self.window_characters, 1), _TOKENS_PER_CHARACTER)
        needed = math.ceil(min(limits) * rate) + _CALL_TOKENS + wire.FINAL_ANSWER_TOKENS
        if wire.CONTEXT - _TEMPLATE_ALLOWANCE - self.window_tokens < needed:
            return True
        # The host's own count of characters can bind first on text that costs few tokens.
        return (self.host_units is not None
                and self.host_units + _units("x" * (min(limits) + 4 * _CALL_TOKENS)) + _LINE_UNITS > self.host_limit)

    def _spent(self):
        """Only page reads and evidence runs spend the budget. Submissions have their own limit."""
        # The current result also counts, including plugin image pages. An accepted
        # submission goes straight to the synthetic closing turn, before this check.
        return len(self.rounds) + (self.call is not None) - self.tool_refused - self.verdict_refused - len(self.handed_back)

    def _final_text(self, answer):
        """The last turn's text answer, read by the final answer's own rules; one that does not hold ends the
        review (there is no turn left to try again)."""
        if self.read_owed and not self.original_delivered:
            self._refuse("native_stream_rejected", "Final answer without the original it was asked to read")
        accepted, code, repeats = wire.read_submission(self.submit, answer)
        if accepted is None:
            self.verdict_refused += 1
            self.verdict_refusal = self.verdict_refusal or code
            self._refuse("verdict_invalid", "Final text answer refused")
        self.verdict, self.verdict_deduped = accepted, repeats
        self.comment_dropped = "comment" in answer and "comment" not in accepted

    def _check_version(self, versions):
        # After the handshake every MCP request names the settled revision.
        # Optional whitespace around a field value is not part of it (RFC 9110).
        if self.mcp_settled is None:
            return
        values = [value.strip(" \t") for value in versions]
        if (values or self.mcp_settled not in _MCP_HEADERLESS) and values != [self.mcp_settled]:
            if self.terminal_failure is None:
                self.terminal_failure = "mcp_protocol_version_rejected"
            raise _VersionRejected("MCP request outside the settled revision")

    def _mcp(self, message):
        # One JSON-RPC message per POST, answered as plain JSON: no batch, no
        # event stream and no server-issued session.
        if (type(message) is not dict or message.get("jsonrpc") != "2.0"
                or type(params := message.get("params", {})) is not dict
                or "id" in message and type(message["id"]) not in (int, str)):
            raise ValueError("Unapproved MCP message")
        method, notice = message.get("method"), "id" not in message
        # Before the handshake only the version probe, the handshake itself and
        # ping are served. After it, there is no second handshake.
        if self.mcp_settled is None and (notice or method not in ("server/discover", "initialize", "ping")):
            self._refuse("mcp_request_unregistered", "MCP request before the handshake")
        if self.mcp_settled is not None and method == "initialize":
            self._refuse("mcp_request_unregistered", "Repeated MCP handshake")
        if method == "notifications/initialized" and notice:
            reply = None
        elif method == "server/discover" and not notice and self.mcp_settled is None:
            # The pinned client is expected to probe for versions before the
            # handshake and to fall back to initialize on this error.
            reply = {"error": {"code": -32601, "message": "Method not found"}}
            meta = params.get("_meta")
            offered = meta.get(_MCP_VERSION_META) if type(meta) is dict else None
            self.mcp_versions.append({"method": method, "error": -32601, "offered":
                                      offered if type(offered) is str and _MCP_VERSION.fullmatch(offered) else None})
        elif notice:
            self._refuse("mcp_request_unregistered", "Unregistered MCP notification")
        else:
            reply = {"result": self._mcp_result(method, params)}
        self.mcp_methods[method] = self.mcp_methods.get(method, 0) + 1
        if reply is None:
            return 202, _JSON, b""
        return 200, _JSON, models._json({"jsonrpc": "2.0", "id": message["id"], **reply}).encode()

    def _mcp_result(self, method, params):
        offered = wire.MCP_TOOL in self.tool_names and bool(self.pages) and self.read is not None
        if method == "initialize":
            # Version choice pending a run with the pinned host, see _MCP_VERSIONS.
            asked = params.get("protocolVersion")
            if type(asked) is not str or not _MCP_VERSION.fullmatch(asked):
                raise ValueError("Unapproved MCP handshake")
            answered = asked if asked in _MCP_VERSIONS else _MCP_VERSIONS[0]
            self.mcp_versions.append({"method": method, "asked": asked, "answered": answered})
            self.mcp_settled = answered
            return {"protocolVersion": answered,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": wire.MCP_SERVER, "version": "1"}}
        if method == "ping":
            return {}
        if method == "tools/list":
            # In the order the host sends them on, by name (see `wire.offered_tools`).
            return {"tools": sorted(([wire.mcp_tool(self.pages)] if offered else [])
                                    + [wire.mcp_product_tool(tool) for tool in self.tools],
                                    key=lambda tool: tool["name"])}
        lent = {tool.name: tool for tool in self.tools}
        name = params.get("name")
        if (method != "tools/call" or params.keys() - {"name", "arguments", "_meta"} or type(name) is not str
                or not (offered and name == wire.TOOL or name in lent)):
            self._refuse("mcp_request_unregistered", "Unregistered MCP method or tool")
        if name in lent:
            tool = lent[name]
            # The call answers the model's open call of this tool, with exactly its arguments.
            arguments = params.get("arguments", {})
            if (self.call is None or self.call.target is None or self.call.name != wire.offered_name(tool)
                    or not wire.same_json(arguments, self.call.target)
                    or tool is not self.submit and self.call_refusal is None
                    and not wire.fits(arguments, tool.input_schema)):
                raise ValueError("No matching native tool call")
            text = self._run(tool)
            self.tool_receipt["mcp_method"] = method
            return {"content": [{"type": "text", "text": text}], "isError": False}
        # A read answers the model's open call over the transport of its name.
        # The budget was applied when that call was admitted, so a call beyond
        # it never opens and finds no match here.
        if (self.call is None or self.call.target is not None or self.call.name != wire.MCP_TOOL
                or params.get("arguments") != {"page": self.call.page}):
            raise ValueError("No matching native witness call")
        self._read()
        self.tool_receipt["mcp_method"] = method
        return {"content": [{"type": "text", "text": self.witness}], "isError": False}

    def _witness(self, payload):
        # The plugin tool posts the identifiers of the native call it answers.
        if (self.call is None or self.call.target is not None or self.call.name != wire.TOOL
                or payload != {"page": self.call.page, "tool_call_id": self.call.tool_id}):
            raise ValueError("No matching native witness call")
        return self._read()

    def _read(self):
        if self.call is None or self.read_attempted or len(self.requests) != len(self.rounds) + 1:
            raise ValueError("No matching native witness call")
        self.read_attempted = True
        self._check_active()
        answer = self.read(self.call.page)
        scope = answer["范围"]
        if (answer["列页"] != self.call.page or self.binding is None
                or not all(scope.get(key) == value for key, value in self.binding.items())):
            raise ValueError("Witness source scope changed")
        columns, rows = answer["表头"], answer["原行"]
        evidence = {"page": self.call.page, "source_sha256": scope["sha256"],
                    "revision_sha256": _digest(scope["revision"].encode()), "header_cells": columns,
                    "original_cells": rows}
        text = models._json(evidence)
        data = text.encode()
        if len(data) > 64 * 1024:
            raise ValueError("Witness page exceeds its output allowance")
        self._fit_witness(text)
        self.tool_receipt = {"tool": self.call.name, "page": self.call.page,
                             "call_id_sha256": _digest(self.call.call_id.encode()),
                             "result_sha256": _digest(data), "headers": len(columns),
                             "data_cells": sum(cell is not None for row in rows.values() for cell in row.values()),
                             "source_sha256": scope["sha256"], "revision_sha256": evidence["revision_sha256"]}
        return data

    def _run(self, tool):
        """`_run_call`, told to the tester's trace: the call as the model made it and the text it was answered
        with, or the stage the review ended at."""
        call = self.call
        try:
            text = self._run_call(tool)
        except BaseException:
            self._trace("tool", tool=getattr(tool, "name", None), arguments=getattr(call, "target", None),
                        ended=self.terminal_failure or self.tool_failure or "refused")
            raise
        receipt = self.tool_receipt or {}
        self._trace("tool", tool=getattr(tool, "name", None), arguments=getattr(call, "target", None), result=text,
                    summary=receipt.get("summary"), seconds=receipt.get("seconds"))
        return text

    def _run_call(self, tool):
        """Run the lent tool for the open call. A failure that may pass is tried again. A call that still cannot
        be answered is told of in one line and the review goes on without it (`_unavailable_call` for a tool
        that only locates, `_failed_call` for any other): nothing is made up, and no answer can rest on a read
        that did not come. Only what makes the question itself void ends the review (`_ENDS`)."""
        if self.call is None or self.read_attempted or len(self.requests) != len(self.rounds) + 1:
            raise ValueError("No matching native tool call")
        self.read_attempted = True
        self._check_active()
        if tool is self.submit:
            return self._submit()
        if self.call_refusal is not None:
            return self._refused_call(tool, self.call_refusal)
        if tool.name in self.unavailable:
            # Told once already: it is not run again in this review.
            return self._unavailable_call(tool, None, 0.0)
        asked = (tool.name, json.dumps(self.call.target, ensure_ascii=False, sort_keys=True))
        if asked in self.delivered:
            return self._repeated_call(tool, self.delivered[asked])
        if asked in self.failed_calls:
            # This very call failed before in this review: it is not run again, and is told of again.
            return self._failed_call(tool, asked, None, 0.0)
        started = monotonic()
        pauses = iter(_RETRY_PAUSES)
        while True:
            tried = monotonic()
            try:
                outcome = tool.run(dict(self.call.target))
                break
            except Exception as error:  # A domain tool's own failure, of any kind, is this review's tool failure.
                if getattr(error, "code", None) == "target_invalid":
                    # The domain's refusal of a target the schema admits (a record not seen yet, a cell without a
                    # number): answered like arguments outside the schema, with the domain's own line on what to send.
                    line = error.args[1] if len(error.args) > 1 and type(error.args[1]) is str else ""
                    if not self._may_correct():
                        self.tool_refused += 1
                        self._refuse("tool_arguments_invalid", "Review tool arguments refused too often")
                    return self._refused_call(tool, line[:_REFUSAL_LINE] or "参数不合工具说明。", fitted=True)
                # The domain's fixed failure code, when it gives one; never its message.
                code = getattr(error, "code", None)
                code = code if type(code) is str and _FAILURE_CODE.fullmatch(code) else "unclassified"
            pause = next(pauses, None) if code in _TEMPORARY and monotonic() - tried <= _RETRY_WITHIN else None
            if pause is None or self.provider.deadline - monotonic() <= pause:
                if code in _ENDS:
                    self.tool_failure = code
                    self.tool_failures.append((tool.name, code))
                    self._refuse("tool_failed", "Review tool failed")
                if getattr(tool, "optional", False):
                    return self._unavailable_call(tool, code, round(monotonic() - started, 3))
                return self._failed_call(tool, asked, code, round(monotonic() - started, 3))
            # The question must still be the one asked, before the pause and after it. A closed review ends
            # the pause at once.
            self._check_active()
            self._ended.wait(pause)
            self._check_active()
        seconds = round(monotonic() - started, 3)
        shaped = type(outcome) in (tuple, list) and len(outcome) == 2
        if shaped:
            text, summary = outcome
            try:
                # A JSON object of string keys at every level, without NaN or infinities; tuples read as
                # lists. The receipt keeps this normalized copy.
                shaped = type(summary) is dict and _string_keys(summary)
                if shaped:
                    summary_text = json.dumps(summary, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                    kept = json.loads(summary_text)
                    data = text.encode() if type(text) is str else None
                    shaped = type(text) is str and bool(text) and len(summary_text.encode()) <= 1024
            except (TypeError, ValueError, UnicodeError, RecursionError):
                shaped = False
        if not shaped:
            # A tool that answered outside its shape: this call brought nothing, like one that failed.
            if getattr(tool, "optional", False):
                return self._unavailable_call(tool, "result_shape", seconds)
            return self._failed_call(tool, asked, "result_shape", seconds)
        self.refused_in_a_row = 0
        if len(data) > 64 * 1024 or not self._fit_result(text):
            # Never cut: the result stays out whole, the model is told so and answers on what it has.
            return self._withheld_result(tool, data, seconds)
        with self._socket_guard:
            if not self.closed:
                self.tools_executed += 1
        self.delivered[asked] = len(self.rounds) + 1
        self.tool_receipt = {"tool": tool.name, "target": wire.recorded_target(tool, self.call.target),
                             "call_id_sha256": _digest(self.call.call_id.encode()),
                             "result_sha256": _digest(data), "result_chars": len(text),
                             "summary": kept, "seconds": seconds,
                             # Its place among all the review's calls, page reads included.
                             "sequence": len(self.rounds) + 1}
        return text

    def _repeated_call(self, tool, earlier):
        """A call this review already has the result of: a tool gives the same bytes for the same arguments, so
        it is not run and its result not delivered a second time. The call still spends the budget."""
        self.tool_repeated += 1
        self.refused_in_a_row = 0
        text = (f"{tool.name} 用同样的参数已在第 {earlier} 次调用查过，结果同前，不再重复。"
                "请换参数、改用其他工具，或按已取得的证据作答。")
        return self._answered(tool, text, wire.recorded_target(tool, self.call.target),
                              {"repeated": True, "of": earlier}, 0.0)

    def _fit_result(self, text):
        """Whether the window takes a lent tool's result and still leaves the final answer its share. Refuses
        nothing: a result that does not fit is answered by `_withheld_result`."""
        self._check_active()
        self.witness = text
        counted = self.estimate(probe=True, margin=_LINE_UNITS)
        fitted = counted is not False and self.measure(
            counted, reserve=wire.FINAL_ANSWER_TOKENS - models._PREDICT, probe=True)
        self._check_active()
        return fitted

    def _answered(self, tool, text, target, summary, seconds):
        """The gate's own line in place of a result, with its receipt. The line must fit: it is the last thing
        this review reads before it answers, or one line among those it may still read."""
        data = text.encode()
        self._fit_witness(text)
        self.tool_receipt = {"tool": tool.name, "target": target,
                             "call_id_sha256": _digest(self.call.call_id.encode()),
                             "result_sha256": _digest(data), "result_chars": len(text),
                             "summary": summary, "seconds": seconds, "sequence": len(self.rounds) + 1}
        return text

    def _withheld_result(self, tool, data, seconds):
        """A result the window cannot take: it is not delivered and not cut. The tools are withdrawn on the
        next turn (`_short_of_room`)."""
        self.tool_withheld += 1
        self.window_full = True
        text = f"{tool.name} 的结果放不进剩余篇幅，未送达。工具已收回，请按已取得的证据作答；证据不足时选待核项。"
        return self._answered(tool, text, wire.recorded_target(tool, self.call.target),
                              {"withheld": True, "withheld_bytes": len(data)}, seconds)

    def _unavailable_call(self, tool, code, seconds):
        """An optional tool that cannot answer now: said in one line, never passed off as an empty result. The
        tool is not run again in this review, and a review told so too often, by these lines and those of
        `_failed_call` together, ends as a failed tool. `code` None: the tool was told of before and is not run."""
        self.tool_unavailable += 1
        if code or self.tool_unavailable > wire.UNAVAILABLE_ANSWERS:
            self.tool_failures.append((tool.name, code or "unavailable"))
        if self.tool_unavailable > wire.UNAVAILABLE_ANSWERS:
            self.tool_failure = code or "unavailable"
            self._refuse("tool_failed", "Review tool unavailable too often")
        self.unavailable.add(tool.name)
        self.refused_in_a_row = 0
        text = (f"{tool.name} 现在不可用，这一步没有查成，不等于没有查到。不要再调用它；"
                "请改用其他工具，或按已取得的证据作答。")
        return self._answered(tool, text, wire.recorded_target(tool, self.call.target),
                              {"unavailable": True, **({"code": code} if code else {})}, seconds)

    def _failed_call(self, tool, asked, code, seconds):
        """A call of a tool the answer may rest on that could not be answered: said in one fixed line that names
        the tool and nothing of the case, never passed off as an empty result. Other calls of the tool stay
        open; this one is not run again (`code` None: it is the same call once more). It counts with the
        unavailable tools: a review told so too often ends as a failed tool, and one that then answers "cannot
        tell" is unfinished (`investigate.agent`)."""
        self.tool_unavailable += 1
        repeated, code = code is None, code or self.failed_calls[asked]
        # A failure is recorded once, when the call was run, and once more if it is the line that ends the review.
        if not repeated or self.tool_unavailable > wire.UNAVAILABLE_ANSWERS:
            self.tool_failures.append((tool.name, code))
        if self.tool_unavailable > wire.UNAVAILABLE_ANSWERS:
            self.tool_failure = code
            self._refuse("tool_failed", "Review tool failed too often")
        self.failed_calls[asked] = code
        self.refused_in_a_row = 0
        text = (f"{tool.name} 这一次没有查成，是工具自身的原因，不等于没有查到。不要用同样的参数再查；"
                "可换参数、改用其他工具，或按已取得的证据作答。")
        return self._answered(tool, text, wire.recorded_target(tool, self.call.target),
                              {"unavailable": True, "failed": True, "code": code}, seconds)

    def _refused_call(self, tool, line, *, fitted=False):
        """Answer a lent tool's call refused for its arguments with one fixed line: which argument breaks which
        rule, never what was sent. Its receipt keeps the arguments' shape (as given, when they fit the schema)."""
        self.tool_refused += 1
        self.refused_in_a_row += 1
        text = (f"{tool.name} 未执行：{line}请按工具说明改正后再调用；"
                f"连续{wire.CORRECTIONS_IN_A_ROW + 1}次或累计{wire.CORRECTIONS + 1}次不合规，本次复核即结束。")
        target = (wire.recorded_target(tool, self.call.target) if fitted
                  else {"refused_shape": wire.argument_shape(self.call.target, tool.input_schema)})
        return self._answered(tool, text, target, {"refused": True}, 0.0)

    def _note(self, arguments):
        """Keep what the first hand-in of this review named. Later ones change nothing."""
        if self.first_hand_in is None:
            arguments = arguments if isinstance(arguments, dict) else {}
            named, answer = arguments.get("basis"), arguments.get("answer")
            self.first_hand_in = (answer if isinstance(answer, str) else None,
                                  {code for code in named if isinstance(code, str)} if isinstance(named, list) else set())

    def _named_late(self):
        """Whether the accepted answer, or a code of its basis, was first named after a hand-in came back. Another answer
        on the same codes counts too: for the first one they may have been refused."""
        if self.verdict is None or self.first_hand_in is None:
            return False
        answer, basis = self.first_hand_in
        return self.verdict["answer"] != answer or bool(set(self.verdict.get("basis") or ()) - basis)

    def _submit(self):
        """The final-answer call: accepted once, refused (and answered with its fixed code text) once more at
        most. The text depends only on what was handed in and the question's own structure.

        Two hand-ins are given back besides, each once: one that came with text before any original was read, and
        one whose basis doesn't carry its answer by the question's own lines (`investigate.unsupported`). The
        second time such a basis is taken as it is, and the domain refuses the answer. A basis that also breaks the
        question's own structure still has its one ordinary correction after that."""
        from .decisions import investigate

        arguments = dict(self.call.target)
        answer, code, repeats = wire.read_submission(self.submit, arguments)
        back = ("read_first" if self.read_owed and not self.original_delivered else
                "basis_unsupported" if (code == "contradiction" and self.submit.submission.spec.citable is not None
                                        or answer is not None and investigate.unsupported(answer, self.submit.submission)) else None)
        if back == "read_first" and back in self.handed_back:
            self._refuse("native_stream_rejected", "Final answer without the original it was asked to read")
        self._note(arguments)
        if back is not None and back not in self.handed_back:
            self.handed_back.append(back)
            answer, code, text = None, back, investigate.HANDED_BACK[back]
        elif answer is not None:
            self.verdict, self.verdict_deduped = answer, repeats
            # A comment that did not fit is dropped from the accepted answer (never handed back).
            self.comment_dropped = "comment" in arguments and "comment" not in answer
            text = wire.SUBMIT_RESULT
        else:
            self.verdict_refused += 1
            self.verdict_refusal = self.verdict_refusal or code
            if self.verdict_refused > 1:
                self._refuse("verdict_invalid", "Final answer refused twice")
            text = investigate.REFUSALS[code]
        data = text.encode()
        self._fit_witness(text)
        # Only what is accepted is digested, without its comment (`investigate.verdict_digest`); a refused
        # hand-in is described by its shape alone: its values are not held to the grammar.
        target = ({"accepted_sha256": investigate.verdict_digest(answer)} if answer is not None
                  else {"refused_shape": investigate.submission_shape(arguments, self.submit.submission)})
        self.tool_receipt = {"tool": self.submit.name, "target": target,
                             "call_id_sha256": _digest(self.call.call_id.encode()),
                             "result_sha256": _digest(data), "result_chars": len(text),
                             "summary": {"accepted": answer is not None, **({"refusal": code} if code else {})},
                             "seconds": 0.0, "sequence": len(self.rounds) + 1}
        return text

    def estimate(self, *, probe=False, margin=0):
        """Check the host's character budget locally and return the text the tokenizer must count. With
        `probe`, a text past the budget less `margin` returns False and refuses nothing.

        A host that declares a context window gives two limits. Its model client
        estimates the conversation from character counts (the prompt, the tool
        definition, every call and every page) and lowers the answer allowance
        once that estimate nears the window; the gate would refuse the lowered
        request, so the text is refused here under its own stage. The model's
        real token count is measured by the model server itself, against the
        model's own context.
        """
        window = getattr(self.provider.host, "context_window", None)
        if window is None:
            if not self.thinking and not self.provider.decision:
                return
            window = wire.CONTEXT
        stage = "prompt_over_budget" if self.call is None else "witness_over_budget"
        texts = [self.prompt]
        rounds = [done[:2] for done in self.rounds] + ([] if self.call is None else [(self.call, self.witness)])
        for call, result in rounds:
            texts += [call.name + models._json(call.arguments), result]
        offered = []
        if self.pages or self.tools:
            name = self.tool or wire.MCP_TOOL
            offered = [models._json([item["function"] for item in
                                     wire.offered_tools(wire.CHAT, self.pages, self.tools, name=name)])]
        estimate = sum(map(_units, (*texts, *offered)))
        limit = window - models._PREDICT - _CLIENT_RESERVE
        if estimate + margin > limit:
            if probe:
                return False
            self._refuse(stage, "Review text exceeds the conversation allowance of its host")
        self.host_units, self.host_limit = estimate, limit
        # The template allowance covers one witness tool; lent tools' definitions are counted themselves.
        counted = texts + offered if self.tools else texts
        return "\n".join(counted)

    def measure(self, text, *, reserve=0, probe=False):
        """Count `text` on the model server and set the turn's answer allowance. `reserve` keeps that many more
        tokens free. With `probe`, a text that does not fit returns False and refuses nothing."""
        if text is None:
            return True
        stage = "prompt_over_budget" if self.call is None else "witness_over_budget"
        tokens = self.provider._request(models._RECHECK, "/tokenize", {
            "content": text, "add_special": False, "parse_special": False},
            sending=self._sending).get("tokens")
        if type(tokens) is not list:
            self._refuse(stage, "Review text could not be counted")
        if len(tokens) + models._PREDICT + _TEMPLATE_ALLOWANCE + reserve > wire.CONTEXT:
            if probe:
                return False
            self._refuse(stage, "Review text exceeds the model's context")
        self.window_tokens, self.window_characters = len(tokens), len(text)
        budget = min(wire.CONTEXT - len(tokens) - _TEMPLATE_ALLOWANCE, wire.ANSWER_LIMIT)
        if self.thinking:
            self.thinking_budget = budget
        elif self.provider.decision and self.provider.protocol == wire.CHAT:
            self.answer_budget = budget
        return True

    def receipt(self, result):
        self.before_request()
        if self.failed or self.answer is None:
            raise ValueError("Incomplete review exchange")
        if result.returncode != 0:
            raise wire.TerminalFailure("host_terminal_unavailable")
        try:
            host_answer = wire.proposal(result.stdout.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError):
            raise wire.TerminalFailure("host_terminal_invalid") from None
        if not wire.same_json(self.answer, host_answer):
            raise wire.TerminalFailure("host_terminal_mismatch", "Incomplete or unmatched review terminal")
        # An answer exists only after every opened tool call was read and sent back.
        receipts = [done[2] for done in self.rounds] + ([] if self.call is None else [self.tool_receipt])
        proof = {"runtime_revision": self.provider.host.install.revision, "protocol": self.provider.protocol,
                 "source_prompt_sha256": _digest(self.prompt.encode()), "native_http": 200,
                 "native_wire_sha256": self.requests[0]["request_sha256"],
                 "forwarded_wire_sha256": self.requests[0]["forwarded_sha256"],
                 "forwarding": self._forwarding(),
                 "native_response_sha256": self.requests[-1]["response_sha256"], "native_turns": self.requests,
                 "native_and_host_proposal_identical": True, "tool_count": len(receipts),
                 "tool_budget": self.tool_budget, "firsts": dict(self.provider.first_transport)}
        if self.inference_profile:
            proof["inference"] = self.inference_profile
        # Page reads keep their own fields; the lent tools' calls are listed apart, in call order.
        reads = [item for item in receipts if "target" not in item]
        if reads:
            proof["witness"] = reads[0]
        if len(reads) > 1:
            proof["witnesses"] = reads
        if self.tools:
            proof["tools_lent"] = [tool.name for tool in self.tools]
            proof["tool_refused"] = self.tool_refused
            proof["tool_withheld"] = self.tool_withheld
            proof["tool_unavailable"] = self.tool_unavailable
            proof["tool_repeated"] = self.tool_repeated
            if self.tool_failures:
                proof["tool_failures"] = [list(failure) for failure in self.tool_failures]
            proof["tools_executed"] = self.tools_executed
            proof["tools_forwarded"] = self.tools_forwarded
            # Plain investigations also lose their tools on the final, schema-constrained turn.
            proof["final_round_constrained"] = self.answer_constrained
            proof["tool_calls"] = [item for item in receipts if "target" in item]
        if self.submit is not None:
            from .decisions import investigate

            # Whether the answer was handed in through the final-answer tool, its digest, and the refused calls.
            proof["terminal_tool"] = self.verdict is not None and not self.answer_constrained
            proof["verdict_refused"] = self.verdict_refused
            if self.handed_back:
                proof["verdict_handed_back"] = list(self.handed_back)
            if self.verdict_refusal is not None:
                proof["verdict_first_refusal"] = self.verdict_refusal
            # Named only after a hand-in was refused or given back, whatever was said then and however the answer came.
            if self._named_late():
                proof["verdict_basis_added"] = True
            if self.verdict is not None:
                proof["verdict_sha256"] = investigate.verdict_digest(self.verdict)
                proof["comment_chars"] = len(self.verdict.get("comment") or "")
                proof["verdict_deduped"] = self.verdict_deduped
                proof["comment_dropped"] = self.comment_dropped
        if self.mcp_methods:
            proof["mcp_methods"] = self.mcp_methods
        if self.mcp_versions:
            proof["mcp_versions"] = self.mcp_versions
        # What isolated this run travels with its result; a host shared by two
        # reviews may already hold the next run's facts.
        if isolation := getattr(result, "facts", None) or getattr(self.provider.host, "facts", None):
            proof["isolation"] = dict(isolation)
        return proof


    def _forwarding(self):
        """What the gate made of the host's requests on their way to the model."""
        if self.answer_schema is None:
            answer = {"mode": "none", "reason": "no_schema_registered"}
        elif self.answer_constrained:
            answer = {"mode": "json_schema",
                      "schema_sha256": _digest(models._json(self.answer_schema).encode())}
        else:
            answer = {"mode": "none", "reason": "disabled_by_configuration"
                      if self.provider.answer_format == "none" else "tools_offered"}
        fields = deepcopy(wire.FIXED_FIELDS)
        if any("cache_prompt" in item for item in self.requests):
            del fields["cache_prompt"]
        if self.direction_choice:
            fields["repeat_penalty"] = wire.DIRECTION_REPEAT_PENALTY
        if self.thinking:
            fields["chat_template_kwargs"] = {"enable_thinking": True}
        forwarding = {"serialization": wire.SERIALIZATION, "fixed_fields": fields, "answer_format": answer}
        if "cache_prompt" not in fields:
            forwarding["prefix_policy"] = inference_slot.POLICY
        if self.reasoning is not None:
            # The template switch follows each turn's allowance (`native_turns`), so it is not a fixed field.
            del fields["chat_template_kwargs"]
            forwarding["reasoning"] = self.reasoning._asdict()
        return forwarding


def _unbound():
    pass


class OfficialReviewProvider(models._LoopbackProvider):
    """First answers stay native. The official host handles only the approved review."""

    def __init__(self, endpoints, host, protocol, *, answer_format="json_schema"):
        if answer_format not in wire.ANSWER_FORMATS:
            raise ValueError("Unregistered review answer format")
        super().__init__(endpoints)
        # Whether a review without tools carries the direct path's answer
        # constraint. The receipt names the choice. Support for the field on the
        # model server's chat and responses routes is pending a run with the real model.
        self._initial_deadline = self.deadline
        self.decision = False
        self.decision_deadline = None
        # The deadline this provider last set itself, to tell a stage's end from a cancellation.
        self._granted = None
        self.answer_format = answer_format
        self.host = host
        self.protocol = protocol
        self.first_transport = {}
        self.official_review_receipt = None
        self.last_review_tool_progress = (0, 0)
        self.last_review_stage = None
        self.last_review_deadline_reached = None
        # With `last_review_stage` "tool_failed": the lent tool's fixed failure code.
        self.last_tool_failure = None
        # How the last review went, ended or not (`investigate._paths` reads it like a receipt): refused calls
        # and answers, and why a turn's tools were withdrawn.
        self.last_review_paths = None

    def preempt(self):
        """As for any provider, and the review host's process ends with the requests: a review cut off
        must not sit in its container until its own client gives up. Marks, kills and returns."""
        super().preempt()
        interrupt = getattr(self.host, "interrupt", None)
        if interrupt is not None:
            interrupt()

    def begin_decision(self):
        """A background decision is timed by stage, within one absolute limit for the whole of it.

        The first answers get their own allowance from the start of the lease. Each review stage is
        then granted as it begins (`_stage`), never past the decision's limit. A lease that was
        shortened, expired or preempted is never renewed.
        """
        if not self.decision and self.deadline == self._initial_deadline and monotonic() < self.deadline:
            start = self._initial_deadline - models._SECONDS
            self.decision_deadline = start + wire.DECISION_SECONDS
            self.deadline = self._granted = start + wire.FIRST_SECONDS
            self.decision = True

    def _stage(self, tools):
        """Grant the review stage that begins now: the blind answer its own allowance, an investigation
        the rest of the decision (the gate keeps the final answer's share, see `_native`)."""
        # A review begins only after both first answers are in, so their allowance having run out by
        # then is no reason to refuse it. A deadline someone else shortened is a cancellation: it stays.
        if self.preempted or self.deadline != self._granted or monotonic() >= self.decision_deadline:
            return
        limit = self.decision_deadline
        self.deadline = self._granted = limit if tools else min(limit, monotonic() + wire.REVIEW_SECONDS)

    def _completion(self, material, schema, *, on_generation=None, before_request=None):
        answer = self._review(material + "\n请按上面字段原样给一个JSON对象。", {}, None, before_request, None,
                              answer_schema=schema)
        # Reached only at terminal_matched: the stream named the recheck model and
        # the host returned exactly the text that model generated.
        if on_generation is not None:
            on_generation()
        return answer

    def review_counterparty(self, prompt, offers, read, fresh, binding, *, tool_budget=None, answer_schema=None,
                            tools=(), thinking=False, reasoning=None, trace=None):
        """`tool_budget` is the calling domain's grant of source reads and tool calls for this one
        review, by default the number of registered pages and lent tools plus one.

        `answer_schema`, when the domain has one, constrains the answer of a review that offers no
        tool, and the turn after a review with lent `tools` used its whole budget.
        `tools` are `official_review_wire.ReviewTool`s (or objects with the same four attributes):
        read-only evidence tools of the domain, each with an input schema closed for this question,
        run in this process (never in the review container). For the three decision queues
        `thinking` reserves the remaining local context, with reasoning stripped at the gate.
        Other requests retain the registered short-answer contract.
        `reasoning` (`wire.Reasoning`) instead grants each turn a fixed number of reasoning tokens on
        top of its answer, by whether the turn offers a tool; it is stripped at the gate as well. The
        text a review may send is the same with and without it, and so is the time it is given.
        `trace` is a tester's `decisions.review_trace` function, or None.
        """
        # The lease starts before the first judges. Thinking can use a larger
        # total once, never reset it on a new turn or revive an expired grant.
        if self.decision:
            self._stage(tools)
        elif thinking and self.deadline == self._initial_deadline and monotonic() < self.deadline:
            self.deadline += wire.THINKING_SECONDS - models._SECONDS
        return self._review(prompt, offers, read, fresh, binding, tool_budget=tool_budget,
                            answer_schema=answer_schema, tools=tools, thinking=thinking, reasoning=reasoning,
                            trace=trace)

    exchange_type = _ReviewExchange

    def _review(self, prompt, offers, read, fresh, binding, *, tool_budget=None, answer_schema=None, tools=(),
                thinking=False, reasoning=None, trace=None):
        self.official_review_receipt = None
        self.last_review_tool_progress = (0, 0)
        self.last_review_stage = "review_unavailable"
        self.last_review_deadline_reached = None
        self.last_tool_failure = None
        self.last_review_paths = None
        if fresh is None:
            # Only a review that binds no changeable source has nothing to check again.
            if offers or read is not None or binding is not None or tools:
                raise ValueError("A review of a bound source needs its freshness check")
            fresh = _unbound
        # Bind cancellation to this review's host. Both tokenizer and generation
        # recheck this grant after connecting and before writing the request.
        check_cancelled = getattr(self.host, "check_cancelled", None)

        def check_grant():
            fresh()
            if check_cancelled is not None:
                check_cancelled()
            # A case lock or a source digest check can outlast the lease.
            self._remaining()

        session = self.exchange_type(self, prompt, offers, read, check_grant, binding, tool_budget,
                                     answer_schema=answer_schema, tools=tools, thinking=thinking,
                                     reasoning=reasoning, trace=trace)
        secret = secrets.token_hex(24)
        expected_key = ("Bearer " + secret).encode()
        guard = Lock()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def finish_refusal(self):
                # Closing a socket with unread POST bytes can discard the
                # refusal on Windows. Send it first, then discard a bounded
                # body without parsing it, holding the review lock or
                # changing the authorized session, even on a disconnect.
                self.close_connection = True
                self.wfile.flush()
                size = self.headers.get("Content-Length", "")
                if not re.fullmatch(r"[0-9]{1,9}", size) or self.headers.get("Transfer-Encoding"):
                    return
                remaining = min(int(size), models._MAX_BYTES)
                deadline = monotonic() + 0.25
                while remaining and (budget := deadline - monotonic()) > 0:
                    self.connection.settimeout(budget)
                    chunk = self.rfile.read1(min(remaining, 8192))
                    if not chunk:
                        break
                    remaining -= len(chunk)

            def do_GET(self):
                # Streamable HTTP clients may ask for an event stream or end a
                # session. The gate has neither.
                try:
                    self.send_response(405)
                    self.send_header("Allow", "POST")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                except OSError:
                    pass

            do_DELETE = do_GET

            def do_POST(self):
                streaming = False

                def begin_correction():
                    # Two generations share one host POST. Start its SSE
                    # response between them, without sending any rejected
                    # text or call. Only a verified final stream has a body.
                    nonlocal streaming
                    streaming = True
                    self.close_connection = True
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Connection", "close")
                    self.end_headers()

                status, mime, data = 409, _JSON, b'{"error":"review_gateway_refused"}'
                # Compared as bytes: a header may carry characters outside ASCII.
                authorized = self.client_address[0] == "127.0.0.1" and hmac.compare_digest(
                    self.headers.get("Authorization", "").encode("utf-8", "replace"), expected_key
                )
                if authorized:
                    with guard:
                        try:
                            amount = int(self.headers.get("Content-Length", "0"))
                            if not 1 <= amount <= models._MAX_BYTES:
                                raise ValueError("Review request outside size allowance")
                            status, mime, data = session.accept(
                                self.path, self.rfile.read(amount),
                                self.headers.get_all("MCP-Protocol-Version") or (), on_correction=begin_correction)
                        except _VersionRejected:
                            status, data = 400, _VERSION_REJECTED
                            session.failed = True
                        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OSError,
                                HTTPException, ServiceError, models.ProviderError, isolation.Unavailable):
                            session.failed = True
                try:
                    if streaming:
                        if status != 200 or session.failed:
                            return  # No terminal message on an aborted correction.
                    else:
                        self.send_response(status)
                        self.send_header("Content-Type", mime)
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                    self.wfile.write(data)
                    if not authorized:
                        self.finish_refusal()
                except OSError:
                    if authorized:
                        with guard:
                            session.failed = True

        with LoopbackHTTPServer(("127.0.0.1", 0), Handler) as server:
            # Each stage closes its own server before the final grant check.
            # Bound the idle shutdown wait without extending that grant.
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            ended = None
            try:
                # Nothing of the prompt reaches the model server before the host can
                # run and the source is still current.
                if (available := getattr(self.host, "available", None)) is not None and (reason := available()):
                    ended = reason
                    raise models.ProviderError("official review unavailable")
                check_grant()
                try:
                    content = session.estimate()
                except ValueError:
                    raise models.ProviderError("official review unavailable") from None

                def check_prompt(check_delivery=None):
                    session.check_delivery = check_delivery
                    try:
                        session.measure(content)
                    except ValueError:
                        raise models.ProviderError("official review unavailable") from None

                # /tokenize receives the whole prompt. On Windows even this first
                # request must wait for the relay and the local dump policy check.
                options = {}
                if getattr(self.host, "defer_tokenization", False):
                    options["check_prompt"] = check_prompt
                else:
                    check_prompt()
                result = self.host.run(prompt, protocol=self.protocol, gate_port=server.server_port,
                                       client_key=secret, page_choices=session.pages, before_request=check_grant,
                                       deadline=self.deadline, **options)
                # A well-formed final answer may still arrive too late. Check
                # when the host returns, before our own HTTP teardown adds time.
                if monotonic() >= self.deadline:
                    if session.terminal_failure is None:
                        ended = "review_interrupted"
                    raise models.ProviderError("model deadline reached")
            except (models.ProviderError, InterruptedError) as exc:
                # The host names why a review did not run to its end, unless the gate
                # already recorded the first failure. Cleanup can itself cross the deadline.
                expired = monotonic() >= self.deadline
                if session.terminal_failure is None and ended is None:
                    ended = getattr(exc, "stage", None)
                    if ended is None and (expired or isinstance(exc, InterruptedError)):
                        ended = "review_interrupted"
                self.last_review_deadline_reached = expired
                raise
            finally:
                # The host is gone: nothing more is read, and a model turn still in flight has no reader.
                session.close()
                self.last_review_tool_progress = (session.tools_executed, session.tools_forwarded)
                self.last_review_paths = session.paths()
                server.shutdown()
                thread.join()
                # A handler may still be reading a tool or waiting on the model.
                # Neither may keep the queue's lease after its host has ended.
                held = guard.acquire(timeout=1)
                try:
                    if ended is not None:
                        self.last_review_stage = ended
                    elif session.terminal_failure is not None:
                        self.last_review_stage = session.terminal_failure
                    self.last_tool_failure = session.tool_failure
                finally:
                    if held:
                        guard.release()
        if not held:
            # The host ended with a request still in flight: the review is unfinished.
            raise models.ProviderError("official review unavailable")
        with guard:
            try:
                self.official_review_receipt = session.receipt(result)
            except models.ProviderError:
                if session.terminal_failure is None and monotonic() >= self.deadline:
                    self.last_review_stage = "review_interrupted"
                    self.last_review_deadline_reached = True
                raise
            except wire.TerminalFailure as exc:
                self.last_review_stage = exc.stage
                raise models.ProviderError("official review unavailable") from None
            except (UnicodeError, ValueError, RecursionError):
                # The Harness may end on its own once its model turn ran out of time,
                # just before the host would have ended it: the review was interrupted.
                if session.terminal_failure is None and monotonic() >= self.deadline:
                    self.last_review_stage = "review_interrupted"
                    self.last_review_deadline_reached = True
                raise models.ProviderError("official review unavailable") from None
        self.last_review_stage = "terminal_matched"
        return session.answer

    def _native_headers(self):
        return {"Content-Type": "application/json"}

    @staticmethod
    def _stream_body(response, limit):
        if response.status != 200:
            raise models.ProviderError("official review response rejected")
        mime = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
        length = response.getheader("Content-Length")
        transfer = response.getheader("Transfer-Encoding")
        # http.client can silently treat a malformed length as a close-delimited body.
        if (mime != "text/event-stream" or transfer is not None and transfer.lower() != "chunked"
                or length is not None and (response.length is None or not length.strip().isdecimal())):
            raise wire.TerminalFailure("native_stream_unreadable")
        if response.length is not None:
            if response.length > limit:
                raise wire.TerminalFailure("native_response_over_budget")
            # Only the no-argument read enforces the declared length. A bounded
            # read may return a short body even when its SSE ends with [DONE].
            return response.read()
        body = response.read(limit + 1)
        if len(body) > limit:
            raise wire.TerminalFailure("native_response_over_budget")
        return body

    def _forward(self, path, raw, *, sending, expected_port=None, expected_slot=None):
        limit = _reply_limit(raw)
        host, port = self.endpoints[models._RECHECK]
        if expected_port is not None and port != expected_port:
            raise models.ProviderError("model lease ended")
        conn = HTTPConnection(host, port, timeout=self._remaining())
        try:
            conn.connect()
            if conn.sock.getpeername() != ("127.0.0.1", port):
                raise models.ProviderError("official review endpoint is not local")
            sock = conn.sock
            self._flying(sock)
            timer = Timer(self._remaining(), models._shutdown, args=(sock,))
            timer.daemon = True
            timer.start()
            try:
                headers = self._native_headers()
                with sending(conn.sock) as sent:
                    if expected_port is not None:
                        # The port can be reused during connect or a source check.
                        # Only the process whose sequence we locked may receive this turn.
                        if self.endpoints.inference_slot(port) is not expected_slot:
                            raise models.ProviderError("model lease ended")
                        headers.update(expected_slot.headers())
                        self._remaining()
                    conn.request("POST", path, raw, headers)
                    sent()
                    with conn.getresponse() as response:
                        return self._stream_body(response, limit)
            finally:
                timer.cancel()
                self._landed(sock)
        finally:
            conn.close()
