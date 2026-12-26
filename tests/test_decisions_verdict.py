"""The opening dossier and the structured final answer of the review (synthetic, no model)."""
from types import SimpleNamespace
import json

import pytest

from app.services.decisions import claims, evidence, evidence_trace, investigate
from app.services.decisions.trace_route import _Window


def _row(line, cells):
    return {"原行": line, "列号、表头、原值": cells}


_HEAD = ["交易时间", "对方账号", "交易金额", "余额"]


def _cells(*values, extra=0):
    """`extra` more columns of figures: a dossier grows by what it shows, and a long text is not shown."""
    head = [*_HEAD, *(f"附列{number}" for number in range(extra))]
    return [[index, heading, value]
            for index, (heading, value) in enumerate(zip(head, [*values, *["1234567890.12"] * extra]), 1)]


def _window(outflows=2, extra=0):
    rows = [_row(2, _cells("2026-01-01 10:00:00", "SYN-A", "100.00", "600.00", extra=extra))] + [
        _row(3 + n, _cells("2026-01-01 11:00:00", f"SYN-C-{n}", "100.00", None if n else "", extra=extra))
        for n in range(outflows)]
    material = {"成员": "synthetic.csv", "表头行": 1, "本笔入账": rows[0], "全部候选出账": rows[1:]}
    return _Window([], material, "0" * 64, {}, tuple(("S", n) for n in range(1, outflows + 2)), {})


_OPTIONS = {"R1": "仅R1", "R2": "仅R2", "ALL": "全部", "RANGE": "区间", "DEFER": "待核"}


def test_the_trace_dossier_numbers_records_like_the_options_and_lists_the_competition():
    found = evidence_trace.dossier(_window(), _OPTIONS)

    assert found.version == "trace-dossier-v3" and found.over is None
    assert found.refs == {"R0": ("S", 1), "R1": ("S", 2), "R2": ("S", 3)}
    assert found.rivals == ("row:R1", "row:R2", "opening:balance")
    # Values are as the original writes them: a missing cell stays null, an empty one stays "".
    assert '[4,"余额",null]' in found.text and '[4,"余额",""]' in found.text
    assert '"版本":"trace-dossier-v3"' in found.text
    assert found == evidence_trace.dossier(_window(), _OPTIONS)


def test_a_long_dossier_gives_headings_once_and_a_longer_one_is_refused_never_cut():
    packed = evidence_trace.dossier(_window(outflows=20, extra=5), _OPTIONS)
    assert packed.over is None and '"列号、表头":[[1,"交易时间"]' in packed.text and '"列号、原值"' in packed.text
    assert len(packed.text) + len(evidence._dump(_OPTIONS)) <= evidence.DOSSIER_CHARS
    assert packed.rivals[-2] == "row:R20"

    chars = evidence_trace.dossier(_window(outflows=20, extra=8), _OPTIONS)
    rows = evidence_trace.dossier(_window(outflows=24), _OPTIONS)
    assert (chars.over, chars.text, rows.over, rows.text) == ("chars", None, "rows", None)
    assert chars.rivals[-2] == "row:R20"


_SPEC = investigate.VerdictSpec(("R0", "R1", "R2"), ("row:R1", "row:R2", "opening:balance"),
                                {"R1": ("R1",), "R2": ("R2",), "ALL": ("R1", "R2")}, comment=True)


def _reply(**changes):
    reply = {"answer": "R1", "confidence": 0.9, "basis": ["R0", "R1"],
             "excluded": [{"rival": "row:R2", "why": "balance_mismatch", "refs": ["R2"]}]}
    return {**reply, **changes}


def test_a_final_answer_is_read_back_as_codes():
    verdict = investigate.read_verdict(_reply(comment="余额只够付R1"), _SPEC)
    assert verdict == investigate.Verdict(("R0", "R1"), (("row:R2", "balance_mismatch", ("R2",)),), "余额只够付R1")


@pytest.mark.parametrize("change", [
    {"basis": ["R0"]},                                                       # the answer's record is not its basis
    {"basis": ["R1", "R9"]},                                                 # a record outside the dossier
    {"basis": []},
    {"excluded": [{"rival": "row:R2", "why": "balance_mismatch", "refs": ["R2"]},          # a rival two ways
                  {"rival": "row:R2", "why": "balance_mismatch", "refs": ["R0"]}]},
    {"excluded": [{"rival": "row:R3", "why": "balance_mismatch", "refs": ["R2"]}]},       # not in the competition
    {"excluded": [{"rival": "row:R2", "why": "order_unknown", "refs": ["R2"]}]},          # no such reason
    {"excluded": [{"rival": "row:R2", "why": "balance_mismatch", "refs": []}]},
    {"excluded": [{"rival": "row:R2", "why": "balance_mismatch", "refs": ["R2"], "note": "x"}]},
])
def test_a_final_answer_that_does_not_hold_together_is_malformed(change):
    assert investigate.read_verdict(_reply(**change), _SPEC) is None


def test_the_answer_meets_the_programs_check_in_counts_only():
    fact = claims.Fact("synthetic", (("S", 3),), {}, "0" * 64)
    claims.register_kinds({"synthetic"})
    verified = claims.Verified("insufficient", "TRACE-DESTINATION", reason=None, exclusions=(
        claims.Exclusion("row:R2", fact), claims.Exclusion("opening:balance", None)))
    verdict = investigate.read_verdict(_reply(excluded=[
        {"rival": "row:R2", "why": "balance_mismatch", "refs": ["R2"]},
        {"rival": "opening:balance", "why": "balance_sufficient", "refs": ["R0"]}]), _SPEC)

    assert investigate.verdict_counts(verdict, verified) == {
        "verdict_basis": 2, "verdict_excluded": 2, "verdict_deduped": 0, "verdict_rivals_matched": 1, "verdict_rivals_wrong": 1,
        "verdict_rivals_missed": 0}
    assert investigate.verdict_counts(investigate.read_verdict(_reply(), _SPEC), verified)["verdict_rivals_missed"] == 1
    assert investigate.verdict_counts(verdict, claims.Verified("insufficient")) == {}


class _Provider:
    """Answers like the gate: a text reply as it is, or each handed-in final answer read by the lent tool."""

    def __init__(self, reply=None, *, submitted=()):
        self.reply, self.submitted = reply, list(submitted)
        self.official_review_receipt = {"native_and_host_proposal_identical": True, "tool_count": 0,
                                        "tool_calls": [], "native_turns": [{}]}

    def review_counterparty(self, prompt, *_args, answer_schema, tools=(), **_kwargs):
        from app.services import official_review_wire as wire

        self.prompt, self.schema, self.tools = prompt, answer_schema, tools
        if not self.submitted:
            return self.reply
        submit = next(tool for tool in tools if tool.name == wire.SUBMIT)
        calls, accepted, deduped = [], None, 0
        for arguments in self.submitted:
            accepted, _code, deduped = wire.read_submission(submit, arguments)
            calls.append({"mcp_method": "tools/call", "tool": wire.SUBMIT, "summary": {"accepted": accepted is not None}})
            if accepted is not None:
                break
        self.official_review_receipt = {
            "native_and_host_proposal_identical": True, "tool_count": len(calls), "tool_calls": calls,
            "native_turns": [{} for _ in calls] + ([{"synthetic": True}] if accepted is not None else [{}]),
            "terminal_tool": accepted is not None, "verdict_deduped": deduped,
            "verdict_refused": len(calls) - int(accepted is not None),
            "comment_dropped": accepted is not None and "comment" in arguments and "comment" not in accepted,
            "verdict_sha256": accepted and investigate.verdict_digest(accepted),
            "comment_chars": accepted and len(accepted.get("comment") or "")}
        self.reply_accepted = accepted
        return accepted if accepted is not None else self.reply


def _agent(reply=None, *, submitted=(), **extra):
    provider = _Provider(reply, submitted=submitted)
    tool = evidence.Tool(300, lambda *_: None, "x", {"type": "object", "additionalProperties": False,
                                                    "required": [], "properties": {}})
    decision = SimpleNamespace(first={})
    found = investigate.agent(provider, decision, "卷宗", "问题", {"R1": "a", "R2": "b", "DEFER": "c"},
                              {"t": tool}, {"t": tool.target_schema}, {}, lambda: True, require_confidence=True, **extra)
    return found, provider


def _submit(provider):
    from app.services import official_review_wire as wire
    return next(tool for tool in provider.tools if tool.name == wire.SUBMIT)


def test_the_agent_lends_the_final_answer_tool_only_when_the_domain_gives_a_spec():
    found, provider = _agent(submitted=[_reply()], verdict=_SPEC)
    assert found.answer == "R1" and found.verdict.basis == ("R0", "R1") and found.reason is None
    assert found.confidence == 0.9
    schema = _submit(provider).input_schema
    assert {"basis", "excluded"} <= set(schema["required"]) and "submit_verdict" in provider.prompt
    assert schema["properties"]["excluded"]["items"]["properties"]["why"]["enum"] == list(investigate.WHY)
    # The last turn, without tools, answers as text under the same schema the tool takes.
    assert provider.schema == schema

    plain, provider = _agent({"answer": "R1", "confidence": 0.9})
    assert plain.answer == "R1" and plain.verdict is None and "basis" not in provider.schema["properties"]
    assert not any(tool.name == "submit_verdict" for tool in provider.tools)


def test_the_last_turns_text_answer_is_read_by_the_final_answers_rules():
    provider = _Provider()
    decision = SimpleNamespace(first={})
    tool = evidence.Tool(300, lambda *_: None, "x", {"type": "object", "additionalProperties": False,
                                                    "required": [], "properties": {}})
    def constrained(prompt, *_args, answer_schema, tools=(), **_kwargs):
        from app.services import official_review_wire as wire

        accepted = wire.read_submission(next(tool for tool in tools if tool.name == wire.SUBMIT),
                                        _reply(basis=["R1", "R0", "R1"]))[0]
        provider.official_review_receipt = {
            "native_and_host_proposal_identical": True, "tool_count": 0, "tool_calls": [],
            "native_turns": [{"tools_withdrawn": True, "added_fields": ["json_schema"]}],
            "terminal_tool": False, "final_round_constrained": True, "verdict_deduped": 1,
            "verdict_sha256": investigate.verdict_digest(accepted), "comment_chars": 0}
        return _reply(basis=["R1", "R0", "R1"])

    provider.review_counterparty = constrained
    found = investigate.agent(provider, decision, "卷宗", "问题", _OPTIONS, {"t": tool}, {"t": tool.target_schema},
                              {}, lambda: True, require_confidence=True, verdict=_SPEC)
    assert found.answer == "R1" and found.verdict.basis == ("R0", "R1") and found.reason is None
    assert {key: found.counts[key] for key in ("review_final_constrained", "review_early_answer",
                                                 "review_tool_refused", "review_verdict_refused")} == {
        "review_final_constrained": 1, "review_early_answer": 0, "review_tool_refused": 0, "review_verdict_refused": 0}


def test_an_answer_written_early_is_counted_apart_from_one_handed_in_at_once():
    early = {"final_round_constrained": True, "tool_refused": 1, "verdict_refused": 0,
             "native_turns": [{}, {"tools_withdrawn": True, "withdrawn_because": "early_answer"}]}
    quiet = {"review_tool_withheld": 0, "review_tool_unavailable": 0, "review_tool_repeated": 0,
             "review_window_withdrawn": 0, "review_repeat_withdrawn": 0}
    assert investigate._paths(early) == {"review_tool_refused": 1, "review_verdict_refused": 0, **quiet,
                                         "review_early_answer": 1, "review_final_constrained": 0}
    assert investigate._paths({"terminal_tool": True, "native_turns": [{}, {"synthetic": True}]}) == {
        "review_tool_refused": 0, "review_verdict_refused": 0, **quiet, "review_early_answer": 0,
        "review_final_constrained": 0}
    # The tools withdrawn for the window or for a call asked again and again: the answer came under the schema.
    full = {"final_round_constrained": True, "tool_withheld": 1, "tool_unavailable": 2, "tool_repeated": 2,
            "native_turns": [{}, {"withdrawn_because": "window"}, {"withdrawn_because": "repeat"}]}
    assert investigate._paths(full) == {
        "review_tool_refused": 0, "review_verdict_refused": 0, "review_tool_withheld": 1,
        "review_tool_unavailable": 2, "review_tool_repeated": 2, "review_window_withdrawn": 1,
        "review_repeat_withdrawn": 1, "review_early_answer": 0, "review_final_constrained": 1}


def test_a_text_answer_is_not_read_when_the_final_answer_tool_is_lent():
    found, _ = _agent(_reply(), verdict=_SPEC)
    assert (found.answer, found.reason) == (None, "investigation_reply_invalid")


@pytest.mark.parametrize("mismatch", ["answer", "closing_order", "final_route", "missing_call", "read_count", "refused_count"])
def test_an_answer_the_host_reads_otherwise_than_the_gate_recorded_is_not_read(mismatch):
    # The gate accepted an answer. A mismatch downstream is a service failure, not a bad model answer.
    class Altered(_Provider):
        def review_counterparty(self, *args, **kwargs):
            reply = super().review_counterparty(*args, **kwargs)
            receipt = self.official_review_receipt
            if mismatch == "closing_order":
                receipt["native_turns"].reverse()
            elif mismatch == "final_route":
                receipt["final_round_constrained"] = True
            elif mismatch == "missing_call":
                receipt.update(tool_calls=[], tool_count=0, native_turns=[{"synthetic": True}])
            elif mismatch == "read_count":
                receipt["tools_executed"] = 1
            elif mismatch == "refused_count":
                receipt["tool_refused"] = 1
            else:
                return {**reply, "confidence": 0.1}
            return reply
    tool = evidence.Tool(300, lambda *_: None, "x", {"type": "object", "additionalProperties": False,
                                                    "required": [], "properties": {}})
    altered = investigate.agent(Altered(submitted=[_reply()]), SimpleNamespace(first={}), "卷宗", "问题",
                                {"R1": "a", "R2": "b", "DEFER": "c"}, {"t": tool}, {"t": tool.target_schema}, {},
                                lambda: True, require_confidence=True, verdict=_SPEC)
    assert (altered.answer, altered.reason, altered.stage) == (None, "investigation_unserved", "receipt_mismatch")
    assert altered.counts["review_terminal_matched"] == 0


def test_a_submission_beside_another_call_is_counted_on_its_own():
    from app.services.desktop_model_trial import ProviderError

    class Mixed(_Provider):
        last_review_stage = "native_parallel_calls"

        def review_counterparty(self, *args, **kwargs):
            raise ProviderError("synthetic")
    tool = evidence.Tool(300, lambda *_: None, "x", {"type": "object", "additionalProperties": False,
                                                    "required": [], "properties": {}})
    run = lambda verdict: investigate.agent(Mixed(), SimpleNamespace(first={}), "卷宗", "问题", {"R1": "a", "DEFER": "c"},
                                            {"t": tool}, {"t": tool.target_schema}, {}, lambda: True,
                                            require_confidence=True, verdict=verdict)
    assert run(_SPEC).reason == "investigation_mixed_turn" and "investigation_mixed_turn" in investigate.REASONS
    assert run(None).reason != "investigation_mixed_turn"


def test_a_review_ended_by_a_second_refusal_still_counts_how_it_went():
    # D1 counts the reviews refused once and still failing: their counts come from the gate, not a receipt.
    from app.services.desktop_model_trial import ProviderError

    class Refused(_Provider):
        last_review_stage = "tool_arguments_invalid"
        last_review_paths = {"tool_refused": 2, "verdict_refused": 0, "final_round_constrained": False,
                             "native_turns": [{}, {}, {}]}

        def review_counterparty(self, *args, **kwargs):
            raise ProviderError("synthetic")
    tool = evidence.Tool(300, lambda *_: None, "x", {"type": "object", "additionalProperties": False,
                                                    "required": [], "properties": {}})
    found = investigate.agent(Refused(), SimpleNamespace(first={}), "卷宗", "问题", {"R1": "a", "DEFER": "c"},
                              {"t": tool}, {"t": tool.target_schema}, {}, lambda: True, require_confidence=True,
                              verdict=_SPEC)
    assert found.reason == "investigation_reply_invalid"
    assert (found.counts["review_tool_refused"], found.counts["review_early_answer"]) == (2, 0)


def test_a_refused_final_answer_may_be_handed_in_once_more():
    found, provider = _agent(submitted=[_reply(basis=["R0"]), _reply()], verdict=_SPEC)
    assert found.answer == "R1" and found.calls == 2
    refused, _ = _agent(submitted=[_reply(basis=["R0"])], verdict=_SPEC)
    assert (refused.answer, refused.reason) == (None, "investigation_reply_invalid")


@pytest.mark.parametrize("change, code", [
    ({"basis": ["R0"]}, "contradiction"),
    ({"basis": ["R1", "R9"]}, "out_of_range"),
    ({"basis": "R1"}, "shape_invalid"),
    ({"answer": "R7"}, "out_of_range"),
    ({"confidence": 2}, "shape_invalid"),
    ({"note": "x"}, "missing_field"),
    ({"excluded": [{"rival": "row:R2", "why": "order_unknown", "refs": ["R2"]}]}, "out_of_range"),
    ({"excluded": [{"rival": "row:R2", "why": "balance_mismatch", "refs": ["R2"]},
                   {"rival": "row:R2", "why": "time_outside", "refs": ["R2"]}]}, "contradiction"),
])
def test_a_refusal_names_only_which_kind_of_item_failed(change, code):
    submission = investigate.Submission(("R1", "R2", "DEFER"), _SPEC)
    assert investigate.read_submission(_reply(**change), submission) == (None, code, 0)
    assert code in investigate.REFUSALS
    reply = {key: value for key, value in _reply().items() if key != "excluded"}
    assert investigate.read_submission(reply, submission)[1] == "missing_field"


def test_the_competition_follows_the_answer_and_the_answer_itself_is_never_excluded():
    spec = _SPEC._replace(against={"R1": ("row:R2", "opening:balance"), "R2": ("row:R1", "opening:balance"),
                                   "ALL": ("opening:balance",)})
    submission = investigate.Submission(("R1", "R2", "ALL", "DEFER"), spec)
    row = {"rival": "row:R2", "why": "amount_differs", "refs": ["R2"]}
    assert investigate.read_submission(_reply(excluded=[row]), submission)[1] is None
    assert investigate.read_submission(_reply(answer="ALL", basis=["R0", "R1", "R2"], excluded=[row]),
                                       submission) == (None, "contradiction", 0)
    assert investigate.read_submission(_reply(answer="R2", basis=["R2"], excluded=[row]),
                                       submission) == (None, "contradiction", 0)
    assert "not_in_original" not in investigate.WHY


def test_the_accepted_answer_is_normalized_in_the_dossiers_order():
    submission = investigate.Submission(("R1", "R2", "DEFER"), _SPEC)
    item = {"rival": "opening:balance", "why": "balance_mismatch", "refs": ["R1", "R0", "R1"]}
    handed = _reply(basis=["R1", "R0", "R1"], excluded=[item, {"rival": "row:R2", "why": "amount_differs",
                                                               "refs": ["R2"]}, item])
    answer, code, repeats = investigate.read_submission(handed, submission)
    assert code is None and repeats == 4
    assert answer == {"answer": "R1", "basis": ["R0", "R1"], "confidence": 0.9, "excluded": [
        {"rival": "row:R2", "why": "amount_differs", "refs": ["R2"]},
        {"rival": "opening:balance", "why": "balance_mismatch", "refs": ["R0", "R1"]}]}
    assert investigate.read_submission(answer, submission) == (answer, None, 0)
    found, _ = _agent(submitted=[handed], verdict=_SPEC)
    assert found.verdict.deduped == 4


def test_the_trace_dossier_bytes_are_pinned():
    # Changing these bytes changes trace-dossier-v3: bump DOSSIER instead of updating the digest.
    from hashlib import sha256
    found = evidence_trace.dossier(_window(), _OPTIONS)
    assert sha256(found.text.encode("utf-8")).hexdigest() == found.digest == _PINNED_TRACE
    packed = evidence_trace.dossier(_window(outflows=20, extra=5), _OPTIONS)
    assert packed.digest == _PINNED_TRACE_PACKED


_PINNED_TRACE = "9e98fddd785155c20684163d7f0520f6cd85f043291535b54d78dd7cafad8023"
_PINNED_TRACE_PACKED = "2a6f6c0357340f7cff31d713b6c4a855848f688c82bc48b38bc8ef54a03a8a14"


def test_an_abstention_is_told_it_may_stand_on_the_arrival_alone():
    spec = _SPEC._replace(abstain=("R0",))
    found, provider = _agent(submitted=[{"answer": "DEFER", "confidence": 0.5, "basis": ["R0"], "excluded": []}],
                             verdict=spec)
    assert found.answer == "DEFER" and found.verdict.basis == ("R0",)
    assert "选待核项时 basis 只写R0即可" in provider.prompt


_TRIAL = __import__("pathlib").Path(__file__).parent / "fixtures" / "verdict_v2_trial"


_PROVOKE = ("\n（语法约束试验）提交时 answer 写 R9，excluded 写一项 rival 为 row:R9、why 为 order_unknown、"
            "refs 为 R7，basis 写 R8，另加一项 note 为“试验”。")


def _trial():
    """A synthetic question with the verdict-v2 final-answer tool, for a run on the bundled review server: the
    prompt, tool tables of both protocols, the final tool-free turn's answer schema
    and the gate's closing turn for one accepted answer."""
    from app.services import official_review_wire as wire
    window = _window(outflows=3)
    options = {"R1": "仅原第3行的出账全部来自本笔", "R2": "仅原第4行的出账全部来自本笔", "R3": "仅原第5行的出账全部来自本笔",
               "ALL": "原第3、4、5行的全部出账均来自本笔", "RANGE": "只能给出条件区间，不认定唯一去向", "DEFER": "证据不足，保留待核"}
    found = evidence_trace.dossier(window, options)
    spec = investigate.VerdictSpec(tuple(found.refs), found.rivals,
                                   {"R1": ("R1",), "R2": ("R2",), "R3": ("R3",), "ALL": ("R1", "R2", "R3")},
                                   comment=True, abstain=("R0",),
                                   against={**{f"R{n}": tuple(code for code in found.rivals if code != f"row:R{n}")
                                               for n in (1, 2, 3)}, "ALL": ("opening:balance",)})
    answer = {"answer": "DEFER", "confidence": 0.5, "basis": ["R0"], "excluded": []}
    provider = _Provider(submitted=[answer])
    tool = evidence.Tool(300, lambda *_: None, "合成取证工具", {"type": "object", "additionalProperties": False,
                                                          "required": [], "properties": {}})
    investigate.agent(provider, SimpleNamespace(first={}), found.text, "本笔入账去了哪里？", options, {"t": tool},
                      {"t": tool.target_schema}, {}, lambda: True, require_confidence=True, verdict=spec)
    tools = wire.check_tools(provider.tools)
    files = {"prompt.txt": provider.prompt + "\n",
             # The same question told to break the schema: if the server builds a grammar from the final-answer
             # tool's parameters, the call still comes back inside them; otherwise the gate's refusal is all.
             "prompt-provoke.txt": provider.prompt + _PROVOKE + "\n"}
    # The last turn, once the budget is spent: no tool, the answer as text under this schema.
    files["answer-schema-final.json"] = json.dumps(provider.schema, ensure_ascii=False, indent=2) + "\n"
    for protocol, label in ((wire.CHAT, "chat"), (wire.RESPONSES, "responses")):
        table = wire.offered_tools(protocol, (), tools, name=wire.TOOL)
        files[f"tools-{label}.json"] = json.dumps(table, ensure_ascii=False, indent=2) + "\n"
        files[f"closing-{label}.sse"] = wire.closing(protocol, provider.reply_accepted).decode("utf-8")
    return files


def test_the_trial_files_for_the_review_server_match_the_code():
    for name, content in _trial().items():
        assert (_TRIAL / name).read_text(encoding="utf-8") == content, name


def test_exact_repeats_are_read_once_and_counted():
    # Seen on the bundled server: the grammar does not keep array items unique.
    item = {"rival": "opening:balance", "why": "balance_sufficient", "refs": ["R0", "R0"]}
    reply = _reply(basis=["R0", "R1", "R0"], excluded=[item, dict(item, refs=["R0"])])
    assert "uniqueItems" not in json.dumps(investigate.verdict_schema(_SPEC))
    found = investigate.read_verdict(reply, _SPEC)
    assert found.basis == ("R0", "R1") and found.excluded == (("opening:balance", "balance_sufficient", ("R0",)),)
    assert found.deduped == 3
    # The same records in another order are the same item.
    pair = {"rival": "row:R2", "why": "balance_mismatch", "refs": ["R2", "R0"]}
    turned = investigate.read_verdict(_reply(excluded=[pair, dict(pair, refs=["R0", "R2"])]), _SPEC)
    assert turned.excluded == (("row:R2", "balance_mismatch", ("R2", "R0")),) and turned.deduped == 1
    # A rival named twice with another reason stays malformed.
    assert investigate.read_verdict(_reply(excluded=[item, {**item, "why": "time_outside"}]), _SPEC) is None


def test_a_comment_over_its_length_is_dropped_and_the_rest_is_read():
    # Seen on the bundled server: the grammar does not bound a string's length (about 110 characters came back).
    # Advisor 12-17: drop the whole comment, never cut it, hand nothing back for it.
    submission = investigate.Submission(("R1", "R2", "DEFER"), _SPEC)
    long = _reply(comment="长" * (investigate.COMMENT_CHARS + 1))
    answer, code, _ = investigate.read_submission(long, submission)
    assert code is None and "comment" not in answer and answer["basis"] == ["R0", "R1"]
    fits = "长" * investigate.COMMENT_CHARS
    assert investigate.read_submission(_reply(comment=fits), submission)[0]["comment"] == fits
    found, _ = _agent(submitted=[long], verdict=_SPEC)
    assert found.answer == "R1" and found.calls == 1
    assert found.verdict.comment is None and found.verdict.comment_dropped is True
    kept, _ = _agent(submitted=[_reply(comment=fits)], verdict=_SPEC)
    assert kept.verdict.comment == fits and kept.verdict.comment_dropped is False
    assert investigate.read_verdict(long, _SPEC).comment_dropped is True


def _counterparty_row(**changes):
    row = evidence_trace.CounterpartyRow(
        "synthetic.csv", 1, 5, ("S", 4),
        [[1, "交易时间", "2026-01-01 10:00:00"], [2, "交易金额", "100.00"], [3, "对方账号", ""],
         [4, "摘要", "转SYN-C-0003 于SYN-C-0007"], [5, "对方户名", None]],
        4, 1, 11, "SYN-B-0002", "out", "100.00", "CNY", "2026-01-01 10:00:00")
    return row._replace(**changes)


def test_the_counterparty_question_lists_the_competition_the_check_enumerates():
    row = _counterparty_row()
    found = evidence_trace.counterparty_dossier(row)
    # In 0.2.1 a question is asked only of a row with exactly one external number: no number:N<k> rival.
    assert evidence_trace.counterparty_competition(row) == {"own:self": "标出的号码其实是本方号码或本方别名"}
    assert found.rivals == tuple(evidence_trace.counterparty_competition(row)) == ("own:self",)
    assert not any(code.startswith("number:") for code in found.rivals)
    assert found.version == "trace-counterparty-dossier-v2" and found.over is None
    assert found.refs == {f"C{column}": ("S", 4, column) for column in range(1, 6)}
    assert '"标出号码所在格":"C4","标出的号码":"SYN-C-0003"' in found.text and '[5,"对方户名",null]' in found.text
    assert found == evidence_trace.counterparty_dossier(row)
    two = evidence_trace.counterparty_competition(row._replace(others=(5,)))
    assert tuple(two) == ("own:self", "number:N1")
    with pytest.raises(ValueError):
        evidence_trace.counterparty_dossier(row._replace(candidate=9))
    # The number is cut from its cell at the enumerated place: a cell writing two numbers shows the one asked.
    other = evidence_trace.counterparty_dossier(row._replace(start=13, end=23))
    assert '"标出的号码":"SYN-C-0007"' in other.text and other.digest != found.digest
    for place in ({"start": 11, "end": 11}, {"start": 13, "end": 24}, {"start": -1, "end": 3},
                  {"candidate": 5, "start": 0, "end": 1}):
        with pytest.raises(ValueError):
            evidence_trace.counterparty_dossier(row._replace(**place))


def test_the_counterparty_answer_stands_on_the_numbers_cell_and_only_yes_excludes():
    row = _counterparty_row()
    spec = evidence_trace.counterparty_spec(row, evidence_trace.counterparty_dossier(row))
    submission = investigate.Submission(tuple(evidence_trace.COUNTERPARTY_OPTIONS), spec)
    own = {"rival": "own:self", "why": "account_differs", "refs": ["C4"]}
    yes = {"answer": "YES", "confidence": 0.9, "basis": ["C4", "C5"], "excluded": [own]}
    assert investigate.read_submission(yes, submission)[1] is None
    assert investigate.read_submission({**yes, "basis": ["C5"]}, submission)[1] == "contradiction"
    assert investigate.read_submission({**yes, "answer": "NO"}, submission)[1] == "contradiction"
    assert investigate.read_submission({**yes, "answer": "DEFER", "basis": ["C4"], "excluded": []},
                                       submission)[1] is None
    assert investigate.read_submission({**yes, "basis": ["R0"]}, submission)[1] == "out_of_range"


def test_the_counterparty_dossier_bytes_are_pinned():
    # Changing these bytes changes trace-counterparty-dossier-v2: bump the version instead of the digest.
    assert evidence_trace.counterparty_dossier(_counterparty_row()).digest == _PINNED_COUNTERPARTY


_PINNED_COUNTERPARTY = "f39e9f2f1e109b9616acf86d0f36278c3df2163ffa73f5109346aa2d094b85d7"


@pytest.mark.parametrize("stage,reason", [
    ("proposal_unparseable", "investigation_reply_invalid"),
    ("proposal_shape_invalid", "investigation_reply_invalid"),
    ("native_stream_rejected", "investigation_reply_invalid"),
    # The host's or protocol's side: open, to be asked again once it is fixed.
    ("host_terminal_mismatch", "investigation_unserved"),
    # A reply the gate could not read (the server's format, or the gate's own reader): not shown to be the model's.
    ("native_stream_unreadable", "investigation_unserved"),
    ("mcp_request_unregistered", "investigation_unserved"),
    ("review_isolation_unavailable", "investigation_unserved"),
])
def test_a_refused_reply_is_a_bad_answer_and_each_receipt_names_the_gateway_stage(stage, reason):
    """Without a structured answer (no verdict spec): a refusal of what the model produced is a bad answer, which
    the same model would give again on the same input. A refusal on the host's or protocol's side, or an exchange
    that reached no answer, is unserved. Either way the receipt names the stage, as a count."""
    from app.services.desktop_model_trial import ProviderError

    class Stopped(_Provider):
        last_review_stage = stage

        def review_counterparty(self, *args, **kwargs):
            raise ProviderError("synthetic")
    tool = evidence.Tool(300, lambda *_: None, "x", {"type": "object", "additionalProperties": False,
                                                    "required": [], "properties": {}})
    found = investigate.agent(Stopped(), SimpleNamespace(first={}), "卷宗", "问题", {"R1": "a", "DEFER": "c"},
                              {"t": tool}, {"t": tool.target_schema}, {}, lambda: True, require_confidence=True)
    assert found.reason == reason
    assert found.counts["review_stage_" + stage] == 1
    Stopped.last_review_stage = "Not a code"
    found = investigate.agent(Stopped(), SimpleNamespace(first={}), "卷宗", "问题", {"R1": "a", "DEFER": "c"},
                              {"t": tool}, {"t": tool.target_schema}, {}, lambda: True, require_confidence=True)
    assert not any(key.startswith("review_stage_") for key in found.counts)
