"""The opening dossier and the structured final answer of the review (synthetic, no model)."""
from types import SimpleNamespace
import json

import pytest

from app.services.decisions import claims, evidence, evidence_trace, investigate
from app.services.decisions.trace_route import _Window


def _row(line, cells):
    return {"原行": line, "列号、表头、原值": cells}


_HEAD = ["交易时间", "对方账号", "交易金额", "余额"]


def _cells(*values):
    return [[index, heading, value] for index, (heading, value) in enumerate(zip(_HEAD, values), 1)]


def _window(outflows=2, filler=""):
    rows = [_row(2, _cells("2026-01-01 10:00:00", "SYN-A", "100.00", "600.00"))] + [
        _row(3 + n, _cells("2026-01-01 11:00:00", f"SYN-C-{n}{filler}", "100.00", None if n else ""))
        for n in range(outflows)]
    material = {"成员": "synthetic.csv", "表头行": 1, "本笔入账": rows[0], "全部候选出账": rows[1:]}
    return _Window([], material, "0" * 64, {}, tuple(("S", n) for n in range(1, outflows + 2)))


_OPTIONS = {"R1": "仅R1", "R2": "仅R2", "ALL": "全部", "RANGE": "区间", "DEFER": "待核"}


def test_the_trace_dossier_numbers_records_like_the_options_and_lists_the_competition():
    found = evidence_trace.dossier(_window(), _OPTIONS)

    assert found.version == "trace-dossier-v1" and found.over is None
    assert found.refs == {"R0": ("S", 1), "R1": ("S", 2), "R2": ("S", 3)}
    assert found.rivals == ("row:R1", "row:R2", "opening:balance")
    # Values are as the original writes them: a missing cell stays null, an empty one stays "".
    assert '[4,"余额",null]' in found.text and '[4,"余额",""]' in found.text
    assert '"版本":"trace-dossier-v1"' in found.text
    assert found == evidence_trace.dossier(_window(), _OPTIONS)


def test_a_long_dossier_gives_headings_once_and_a_longer_one_is_refused_never_cut():
    packed = evidence_trace.dossier(_window(outflows=20, filler="X" * 150), _OPTIONS)
    assert packed.over is None and '"列号、表头":[[1,"交易时间"]' in packed.text and '"列号、原值"' in packed.text
    assert len(packed.text) + len(evidence._dump(_OPTIONS)) <= evidence.DOSSIER_CHARS
    assert packed.rivals[-2] == "row:R20"

    chars = evidence_trace.dossier(_window(outflows=20, filler="X" * 260), _OPTIONS)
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
    {"comment": "长" * 41},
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
    def __init__(self, reply):
        self.reply = reply
        self.official_review_receipt = {"native_and_host_proposal_identical": True, "tool_count": 0,
                                        "tool_calls": [], "native_turns": [{}]}

    def review_counterparty(self, prompt, *_args, answer_schema, **_kwargs):
        self.prompt, self.schema = prompt, answer_schema
        return self.reply


def _agent(reply, **extra):
    provider = _Provider(reply)
    tool = evidence.Tool(300, lambda *_: None, "x", {"type": "object", "additionalProperties": False,
                                                    "required": [], "properties": {}})
    decision = SimpleNamespace(first={})
    found = investigate.agent(provider, decision, "卷宗", "问题", {"R1": "a", "R2": "b", "DEFER": "c"},
                              {"t": tool}, {"t": tool.target_schema}, {}, lambda: True, require_confidence=True, **extra)
    return found, provider


def test_the_agent_asks_for_and_reads_the_structured_answer_only_when_the_domain_gives_a_spec():
    found, provider = _agent(_reply(), verdict=_SPEC)
    assert found.answer == "R1" and found.verdict.basis == ("R0", "R1") and found.reason is None
    assert {"basis", "excluded"} <= set(provider.schema["required"]) and "excluded" in provider.prompt
    assert provider.schema["properties"]["excluded"]["items"]["properties"]["why"]["enum"] == list(investigate.WHY)

    plain, provider = _agent({"answer": "R1", "confidence": 0.9})
    assert plain.answer == "R1" and plain.verdict is None and "basis" not in provider.schema["properties"]

    broken, _ = _agent(_reply(basis=["R0"]), verdict=_SPEC)
    assert (broken.answer, broken.reason) == (None, "investigation_reply_invalid")


def test_the_trace_dossier_bytes_are_pinned():
    # Changing these bytes changes trace-dossier-v1: bump DOSSIER instead of updating the digest.
    from hashlib import sha256
    found = evidence_trace.dossier(_window(), _OPTIONS)
    assert sha256(found.text.encode("utf-8")).hexdigest() == found.digest == _PINNED_TRACE
    packed = evidence_trace.dossier(_window(outflows=20, filler="X" * 150), _OPTIONS)
    assert packed.digest == _PINNED_TRACE_PACKED


_PINNED_TRACE = "6e05434b331dd75b24b761bef4b23cbd51142440d32e22845f975ce52bde167e"
_PINNED_TRACE_PACKED = "5906468e814a0bc64139240b20e055e902b2e8308d296536af380cf97aac2a53"


def test_an_abstention_is_told_it_may_stand_on_the_arrival_alone():
    spec = _SPEC._replace(abstain=("R0",))
    found, provider = _agent({"answer": "DEFER", "confidence": 0.5, "basis": ["R0"], "excluded": []}, verdict=spec)
    assert found.answer == "DEFER" and found.verdict.basis == ("R0",)
    assert "选待核项时 basis 只写R0即可" in provider.prompt


_TRIAL = __import__("pathlib").Path(__file__).parent / "fixtures" / "verdict_v1_trial"


def _trial():
    """A synthetic question with the verdict-v1 answer schema, for a run on the bundled review server."""
    import json
    window = _window(outflows=3)
    options = {"R1": "仅原第3行的出账全部来自本笔", "R2": "仅原第4行的出账全部来自本笔", "R3": "仅原第5行的出账全部来自本笔",
               "ALL": "原第3、4、5行的全部出账均来自本笔", "RANGE": "只能给出条件区间，不认定唯一去向", "DEFER": "证据不足，保留待核"}
    found = evidence_trace.dossier(window, options)
    spec = investigate.VerdictSpec(tuple(found.refs), found.rivals,
                                   {"R1": ("R1",), "R2": ("R2",), "R3": ("R3",), "ALL": ("R1", "R2", "R3")},
                                   comment=True, abstain=("R0",))
    provider = _Provider({"answer": "DEFER", "confidence": 0.5, "basis": ["R0"], "excluded": []})
    tool = evidence.Tool(300, lambda *_: None, "x", {"type": "object", "additionalProperties": False,
                                                    "required": [], "properties": {}})
    investigate.agent(provider, SimpleNamespace(first={}), found.text, "本笔入账去了哪里？", options, {"t": tool},
                      {"t": tool.target_schema}, {}, lambda: True, require_confidence=True, verdict=spec)
    return (json.dumps(provider.schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            provider.prompt + "\n")


def test_the_trial_files_for_the_review_server_match_the_code():
    schema, prompt = _trial()
    assert (_TRIAL / "schema.json").read_text(encoding="utf-8") == schema
    assert (_TRIAL / "prompt.txt").read_text(encoding="utf-8") == prompt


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
