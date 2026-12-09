"""F6 (2026-12-04): direction writings and numeric direction codes.

A flag writing whose meaning is unique reads like the established words:
存/取, 汇入/汇出, 来账/往账, +/-, a word with an agreeing note in brackets
(借（支出）) and a word with inner spaces (收　入). A numeric code has one
meaning for the whole file, proved by the balance chain (D4 step 3); what
the chain cannot prove waits in the decision channel, not counted and not
an error. All values are synthetic and worked by hand.
"""
import json

from test_signed_amount_direction import _csv, _import, _money_flows, _records, _stats, _totals

OWN, PEER = "0000F6OWN", "0000F6PEER"


def test_writings_with_a_unique_meaning_read_as_directions(client, make_case):
    case_id = make_case("F6 words")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种"]
    words = [("存", "in"), ("取", "out"), ("汇入", "in"), ("汇出", "out"), ("来账", "in"), ("往账", "out"),
             ("+", "in"), ("-", "out"), ("借（支出）", "out"), ("贷(收入)", "in"), ("收　入", "in")]
    rows = [[f"2030-05-01 09:{index:02d}:00", OWN, PEER, f"{index + 1}.00", word, "CNY"]
            for index, (word, _) in enumerate(words)]
    view, job = _import(client, case_id, "words.csv", _csv(headers, rows))
    assert job["result"]["ok"] == len(words)
    expected = sorted((OWN, PEER, f"{index + 1}.00") if direction == "out" else (PEER, OWN, f"{index + 1}.00")
                      for index, (_, direction) in enumerate(words))
    assert _money_flows(client, case_id) == expected


def test_a_note_that_contradicts_its_word_is_not_read(client, make_case):
    case_id = make_case("F6 contradicting note")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种"]
    view, job = _import(client, case_id, "note.csv", _csv(headers, [
        ["2030-05-01 09:00:00", OWN, PEER, "1.00", "借（收入）", "CNY"],
        ["2030-05-01 09:01:00", OWN, PEER, "2.00", "出", "CNY"]]))
    assert _records(client, case_id, view)[2]["disposition"] == "unresolved"
    assert _money_flows(client, case_id) == [(OWN, PEER, "2.00")]


def test_numeric_codes_proved_by_a_closing_balance_chain_read_the_whole_file(client, make_case):
    """Balance 0 → 100 → 70 → 120 → 100: code 1 raises it, code 2 lowers it.
    The first row has no preceding balance; the code's file-wide meaning
    reads it too."""
    case_id = make_case("F6 codes with balance")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "借贷标志", "余额", "交易币种"]
    view, job = _import(client, case_id, "codes.csv", _csv(headers, [
        ["2030-05-01 09:00:00", OWN, PEER, "100.00", "1", "100.00", "CNY"],
        ["2030-05-01 09:01:00", OWN, PEER, "30.00", "2", "70.00", "CNY"],
        ["2030-05-01 09:02:00", OWN, PEER, "50.00", "1", "120.00", "CNY"],
        ["2030-05-01 09:03:00", OWN, PEER, "20.00", "2", "100.00", "CNY"]]))
    assert job["result"]["ok"] == 4
    assert _money_flows(client, case_id) == [(OWN, PEER, "20.00"), (OWN, PEER, "30.00"),
                                             (PEER, OWN, "100.00"), (PEER, OWN, "50.00")]
    assert {item["details"]["direction_basis"] for item in _records(client, case_id, view).values()} == {
        "source_code_balance_chain"}


def test_numeric_codes_without_a_balance_wait_and_are_not_counted(client, make_case):
    case_id = make_case("F6 codes without balance")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "借贷标志", "交易币种"]
    view, job = _import(client, case_id, "codes.csv", _csv(headers, [
        ["2030-05-01 09:00:00", OWN, PEER, "100.00", "1", "CNY"],
        ["2030-05-01 09:01:00", OWN, PEER, "30.00", "2", "CNY"]]))
    records = _records(client, case_id, view)
    assert {item["disposition"] for item in records.values()} == {"unresolved"}
    assert "invalid_direction" not in {item["reason_code"] for item in records.values()}
    question = json.loads(records[2]["details"]["amount_sign_question"])
    assert set(question["candidates"]) == {"in", "out"}
    assert _money_flows(client, case_id) == [] and _totals(_stats(client, case_id)) == {}


def test_codes_whose_chain_disagrees_are_not_given_a_meaning(client, make_case):
    """Code 1 raises the balance once and lowers it once: no single meaning."""
    case_id = make_case("F6 codes disagree")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "借贷标志", "余额", "交易币种"]
    view, job = _import(client, case_id, "codes.csv", _csv(headers, [
        ["2030-05-01 09:00:00", OWN, PEER, "100.00", "1", "100.00", "CNY"],
        ["2030-05-01 09:01:00", OWN, PEER, "30.00", "1", "130.00", "CNY"],
        ["2030-05-01 09:02:00", OWN, PEER, "50.00", "1", "80.00", "CNY"]]))
    records = _records(client, case_id, view)
    assert "source_code_balance_chain" not in {item["details"].get("direction_basis") for item in records.values()}


def test_words_and_proved_codes_survive_a_case_package(client, make_case):
    from test_mirror_pending_groups import export_import
    case_id = make_case("F6 package")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "借贷标志", "余额", "交易币种"]
    _import(client, case_id, "codes.csv", _csv(headers, [
        ["2030-05-01 09:00:00", OWN, PEER, "100.00", "1", "100.00", "CNY"],
        ["2030-05-01 09:01:00", OWN, PEER, "30.00", "2", "70.00", "CNY"],
        ["2030-05-01 09:02:00", OWN, PEER, "50.00", "1", "120.00", "CNY"]]))
    _import(client, case_id, "words.csv", _csv(["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种"], [
        ["2030-05-02 09:00:00", OWN, PEER, "4.00", "来账", "CNY"],
        ["2030-05-02 09:01:00", OWN, PEER, "3.00", "借（支出）", "CNY"]]))
    before = (_money_flows(client, case_id), _totals(_stats(client, case_id)))
    assert before == ([(OWN, PEER, "3.00"), (OWN, PEER, "30.00"), (PEER, OWN, "100.00"), (PEER, OWN, "4.00"),
                       (PEER, OWN, "50.00")], {"CNY": "187.00"})
    _, restored = export_import(client, case_id)
    assert (_money_flows(client, restored), _totals(_stats(client, restored))) == before
