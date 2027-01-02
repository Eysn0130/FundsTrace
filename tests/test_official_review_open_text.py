"""Lent tools with a short handle or an open text argument: served exactly, failing closed, recorded by digest."""
from hashlib import sha256
import json

import pytest

from app.services import desktop_model_trial as models, official_review_wire as wire
import test_official_review_mcp as gate
from test_official_review_tools import _request, _review, _round, calls

QUERY = "query_rows"
SQL = {"type": "string", "minLength": 1, "maxLength": 200}
HANDLE = {"type": "string", "pattern": "^R[0-9]{1,2}$", "maxLength": 3}
LIMIT = {"type": "integer", "enum": [10, 50]}
# A synthetic text with what an original value would look like, and a request field it must not become.
TEXT = 'select 名称 from rows where 号码 = \'6222000011112222\' -- "tool_choice":"required"'


def _schema(**properties):
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


def _tool(schema=None, texts=("sql",), run=None):
    ran = []

    def default(arguments):
        ran.append(dict(arguments))
        return "共 1 行，已列 1 行。", {"rows": 1}

    schema = _schema(sql=SQL, limit=LIMIT) if schema is None else schema
    return wire.ReviewTool(QUERY, "Run one read-only query on the synthetic rows.", schema, run or default,
                           texts=texts), ran


def _digest(value):
    return sha256(models._json(value).encode()).hexdigest()


def test_an_open_text_is_served_and_its_receipt_keeps_only_digest_and_length():
    tool, ran = _tool()
    arguments = {"sql": TEXT, "limit": 50}
    answer, provider, seen = _review([calls(QUERY, arguments), gate.says(gate.ANSWER)], (tool,))

    assert (answer, provider.last_review_stage, ran) == (gate.ANSWER, "terminal_matched", [arguments])
    # The model is sent its own call back unchanged: only the receipt hides the text.
    assert seen[1] == gate._sent(_request([gate.USER, *_round(QUERY, arguments, "共 1 行，已列 1 行。")], [tool]))
    receipt = provider.official_review_receipt
    [call] = receipt["tool_calls"]
    assert call["target"] == {"sql": {"text_sha256": _digest(TEXT), "text_chars": len(TEXT)}, "limit": 50}
    assert receipt["tool_count"] == 1 and receipt["tools_lent"] == [QUERY]
    recorded = models._json(receipt)
    assert all(part not in recorded for part in ("6222000011112222", "名称", "select", "tool_choice"))


def test_the_same_call_gives_the_same_receipt_and_text_is_not_normalized():
    def target(text):
        tool, _ = _tool()
        _, provider, _ = _review([calls(QUERY, {"sql": text, "limit": 10}), gate.says(gate.ANSWER)], (tool,))
        return provider.official_review_receipt["tool_calls"][0]["target"]

    assert target(TEXT) == target(TEXT)
    # A full-width digit is another text, not the same one after NFKC.
    assert target("select １") != target("select 1")


def test_a_handle_is_recorded_as_given():
    tool, ran = _tool(_schema(record=HANDLE), texts=())
    _, provider, _ = _review([calls(QUERY, {"record": "R12"}), gate.says(gate.ANSWER)], (tool,))

    assert ran == [{"record": "R12"}]
    assert provider.official_review_receipt["tool_calls"][0]["target"] == {"record": "R12"}


@pytest.mark.parametrize("arguments", [
    {"sql": "", "limit": 10},
    {"sql": "x" * 201, "limit": 10},
    {"sql": 1, "limit": 10},
    {"sql": ["select 1"], "limit": 10},
    {"sql": "select 1"},
    {"sql": "select 1", "limit": 10, "more": "x"},
    {"sql": "select 1", "limit": 11},
])
def test_a_text_outside_its_rule_is_refused_without_its_value_and_three_in_a_row_close_the_review(arguments):
    tool, ran = _tool()
    answer, provider, seen = _review([calls(QUERY, arguments), gate.says(gate.ANSWER)], (tool,))

    assert (answer, ran, provider.official_review_receipt["tool_refused"]) == (gate.ANSWER, [], 1)
    refusal = seen[1]["messages"][-1]["content"]
    assert "select" not in refusal and "x" * 20 not in refusal and "select" not in json.dumps(
        provider.official_review_receipt)
    answer, provider, _ = _review([calls(QUERY, arguments, f"call_{number}") for number in (1, 2, 3)]
                                  + [gate.says(gate.ANSWER)], (tool,))
    assert (answer, ran, provider.last_review_stage) == (None, [], "tool_arguments_invalid")


@pytest.mark.parametrize("record", ["R", "R123", "r1", "R1\n", "Ｒ1", "X1", 1])
def test_a_handle_outside_its_pattern_is_refused_and_three_in_a_row_close_the_review(record):
    tool, ran = _tool(_schema(record=HANDLE), texts=())
    answer, provider, _ = _review([calls(QUERY, {"record": record}, f"call_{number}") for number in (1, 2, 3)]
                                  + [gate.says(gate.ANSWER)], (tool,))

    assert (answer, ran, provider.last_review_stage) == (None, [], "tool_arguments_invalid")


@pytest.mark.parametrize("schema, texts", [
    # Every open text is declared, and every declared text has exactly the text rule.
    (_schema(sql=SQL), ()),
    (_schema(sql=SQL), ("sql", "sql")),
    (_schema(sql=SQL), ["sql"]),
    (_schema(sql=SQL), ("other",)),
    (_schema(sql=LIMIT), ("sql",)),
    (_schema(sql=HANDLE), ("sql",)),
    (_schema(sql={**SQL, "maxLength": wire.TEXT_LIMIT + 1}), ("sql",)),
    (_schema(sql={**SQL, "maxLength": True}), ("sql",)),
    (_schema(sql={**SQL, "minLength": 0}), ("sql",)),
    (_schema(sql={**SQL, "minLength": True}), ("sql",)),
    (_schema(sql={"type": "string", "maxLength": 200}), ("sql",)),
    (_schema(sql={**SQL, "pattern": "^.*$"}), ("sql",)),
    (_schema(sql={**SQL, "x-fundstrace": "text"}), ("sql",)),
    # A handle is short, anchored ASCII and never empty.
    (_schema(record={**HANDLE, "maxLength": wire.HANDLE_LIMIT + 1}), ()),
    (_schema(record={**HANDLE, "pattern": "R[0-9]"}), ()),
    (_schema(record={**HANDLE, "pattern": "^[0-9]*$"}), ()),
    (_schema(record={**HANDLE, "pattern": "^R[０-９]$"}), ()),
    (_schema(record={**HANDLE, "pattern": "^R[0-9$"}), ()),
    (_schema(record={"type": "string", "pattern": "^R[0-9]$"}), ()),
    (_schema(record={**HANDLE, "type": "integer"}), ()),
])
def test_arguments_that_cannot_be_served_exactly_are_refused_before_the_review(schema, texts):
    with pytest.raises(ValueError):
        wire.check_tools((_tool(schema, texts)[0],))


def test_the_final_answer_tool_declares_no_open_text():
    import test_official_review_submit as submit

    tool = submit._submit()
    wire.check_tools((tool,))
    with pytest.raises(ValueError):
        wire.check_tools((wire.ReviewTool(tool.name, tool.description, tool.input_schema, tool.run,
                                          submission=tool.submission, texts=("comment",)),))


@pytest.mark.parametrize("value", ["R2", "C12", "#7", "@3.120"])
def test_a_handle_in_the_one_recorded_form_is_kept_as_given(value):
    rule = {"type": "string", "pattern": "^(R[0-9]|C[0-9]{2}|#[0-9]|@[0-9]\\.[0-9]{3})$", "maxLength": 16}
    tool, ran = _tool(_schema(record=rule), texts=())
    _, provider, _ = _review([calls(QUERY, {"record": value}), gate.says(gate.ANSWER)], (tool,))

    assert ran == [{"record": value}]
    assert provider.official_review_receipt["tool_calls"][0]["target"] == {"record": value}


@pytest.mark.parametrize("value", ["6222000011112222", "12345678", "R1234", "@1.62220000111"])
def test_a_handle_its_pattern_admits_but_outside_the_recorded_form_is_kept_by_length_alone(value):
    # A pattern that lets a run of digits through: the call is served, the receipt never holds the digits.
    rule = {"type": "string", "pattern": "^(R?[0-9]{1,16}|@[0-9]\\.[0-9]{1,14})$", "maxLength": 16}
    tool, ran = _tool(_schema(record=rule), texts=())
    _, provider, _ = _review([calls(QUERY, {"record": value}), gate.says(gate.ANSWER)], (tool,))

    assert ran == [{"record": value}]
    receipt = provider.official_review_receipt
    # Neither the value nor its digest, which a number could be found from: its length and the mark alone.
    assert receipt["tool_calls"][0]["target"] == {"record": {"handle_unrecorded": True, "handle_chars": len(value)}}
    recorded = models._json(receipt)
    assert value not in recorded and _digest(value) not in recorded
