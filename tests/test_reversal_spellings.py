"""A payment and its reversal don't both count because the bank writes the word another way (撤消, 冲消, 沖正, 撤单).

In a real table two reversals written 撤消, minutes after their payments and with the balance back where it was, counted as
payments without a question. All data here is invented.
"""
import ast
import csv
import io
import pathlib
import re
import zipfile

import pytest

from app import feedback_cancellations, feedback_import, reversal_spelling, source_posting_scope, table_amount_sign as sign, table_import
from app import table_status, table_structure_reading, table_unseen_headings
from app.services import import_row_direction, import_source_direction_review, trial_delayed_pair
from app.services.decisions import import_assessed, import_party_proof, pair_assessed, trace_counterparty
from test_reselect_unread_column import booked, commit
from test_statements_of_unseen_banks import ABOVE, OWN, PARTY, workbook

SPELLINGS = {"撤销": ("撤销", "撤消", "撤銷", "撤 消", "撤单", "撤單"), "冲正": ("冲正", "沖正", "衝正"), "冲销": ("冲销", "冲消", "沖銷", "沖消", "衝銷"),
             "抹账": ("抹账", "抹帐", "抹賬", "抹帳"), "红冲": ("红冲", "紅沖", "红沖"), "冲账": ("冲账", "冲帐", "沖賬", "沖帳", "冲賬")}
EVERY = [(word, written) for word, ways in SPELLINGS.items() for written in ways]
STRONG = [(word, written) for word, written in EVERY if word != "冲账"]
WORDS = "撤[销消銷]|[冲沖衝][正销銷账帐帳回红抵]|抹[账帐帳]|[红紅][冲沖衝]"


# Every list -----------------------------------------------------------------

@pytest.mark.parametrize("word,written", EVERY)
def test_every_list_knows_every_spelling(word, written):
    """What a list says of the word it says of each spelling."""
    present, old = dict.fromkeys(("摘要说明", "备注", "交易类型"), ""), re.sub(r"\s", "", written)
    lists = {
        "words": lambda text: (sign.reversal(text), sign.offset(text), sign.reversal(f"消费{text}"), sign.reversal(f"{text}交易")),
        "denied": lambda text: [sign.reversal(said.format(text)) or sign.offset(said.format(text)) for said in ("未{}", "非{}", "{}失败", "可{}", "反{}")],
        "charge": lambda text: sign.charge_of_reversal(f"{text}手续费"),
        "marks": lambda text: (sign.mark_heading(f"是否{text}"), sign.mark_heading(f"{text}标志"), sign.marked(f"{text}标志", "是"), sign.marked("冲正标志", f"已{text}"),
                               sign.silent_heading(f"被{text}流水号")),
        "flag": lambda text: sign.compound_flag(f"贷-{text}") and sign.compound_flag(f"贷-{text}")["mark"],
        "strict pairing": lambda text: feedback_cancellations.cancellation_text({**present, "摘要说明": f"已{text}"}),
        "net": lambda text: (table_unseen_headings._reversing(table_import, text), table_unseen_headings._taken_back(text)),
        "status": lambda text: [table_status.status([("交易状态", said.format(text), "state")]) for said in ("已{}", "未{}", "{}失败", "退款{}")],
        "hold": lambda text: (table_status.action(f"预授权{text}"), table_status.limit_label(f"预授权{text}")),
        "said of a row": lambda text: [kind for *_where, kind in source_posting_scope._claims(f"本笔已{text}", 0, statement_field=False, mention=False, identifiers=False)],
    }
    with table_structure_reading.reading(True):
        for name, said in lists.items():
            assert said(old) == said(word), name
        assert sign.reversal(written) == sign.reversal(word) and sign.offset(written) == sign.offset(word)
    # Rules that decide outside of an import.
    assert sign.reversal(old, later=True) == sign.reversal(word, later=True) and sign.offset(old, later=True) == sign.offset(word, later=True)
    assert feedback_cancellations.has_reported_cancellation_fragment(f"已{old}") == feedback_cancellations.has_reported_cancellation_fragment(f"已{word}")
    for expression in (pair_assessed._OTHER_EVENT, trace_counterparty._AGENT, import_row_direction._REVERSED_STATUS, import_row_direction._EFFECT_HEADING,
                       import_source_direction_review._SCOPED_CLAIM, import_assessed._OTHER_EVENT, import_party_proof._OTHER_HOLDER):
        for text in ("{}", "已{}", "{}标志"):
            assert bool(expression.search(text.format(old))) == bool(expression.search(text.format(word))), expression.pattern[:60]
    assert reversal_spelling.plain(old) in trial_delayed_pair._REVERSAL_STATES or word not in trial_delayed_pair._REVERSAL_STATES


def test_no_list_of_these_words_stands_apart():
    """A new list of reversal words has to be looked at here: it goes by reversal_spelling, and the test above asks it."""
    decides = {"feedback_cancellations.py", "source_posting_scope.py", "table_amount_sign.py", "table_import.py", "table_status.py", "table_unseen_headings.py",
               "reversal_spelling.py", "services/import_row_direction.py", "services/import_source_direction_review.py", "services/trial_delayed_pair.py",
               "services/decisions/import_assessed.py", "services/decisions/import_party_proof.py", "services/decisions/pair_assessed.py",
               "services/decisions/trace_counterparty.py"}
    # feedback_import repeats the archives of its own old profiles; mirror_pairs and import_reference_trial read headings of
    # instructions and numbers, trial_pair_decision a letter's own sentences. The rest read contracts, papers, names and questions.
    others = {"feedback_import.py", "mirror_pairs.py", "services/import_reference_trial.py", "services/trial_pair_decision.py", "services/canvas_claims.py",
              "services/decisions/party_mentions.py", "services/decisions/party_text.py", "services/knowledge/evidence.py", "services/knowledge/reversals.py"}
    app, found = pathlib.Path(reversal_spelling.__file__).parent, set()

    def says(node):
        return any(isinstance(part, ast.Constant) and isinstance(part.value, str) and re.search(WORDS, part.value) for part in ast.walk(node))
    for path in app.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and node.args and ast.unparse(node.func) in {
                    "re.compile", "re.search", "re.match", "re.fullmatch", "re.sub", "re.findall", "frozenset", "set"} and says(node.args[0])
                    or isinstance(node, (ast.Set, ast.Tuple, ast.List)) and any(
                        isinstance(item, ast.Constant) and isinstance(item.value, str) and len(item.value) < 9 and re.search(WORDS, item.value) for item in node.elts)
                    or isinstance(node, ast.Compare) and isinstance(node.left, ast.Constant) and says(node.left)):
                found.add(path.relative_to(app).as_posix())
    assert found - decides - others == set()


def test_a_spelling_is_put_letter_for_letter():
    for text in ("网银消费撤消20.00，沖正", "沖銷 冲消", "基金申购撤单", "", "红冲 抹賬"):
        assert len(reversal_spelling.plain(text)) == len(text)
    assert reversal_spelling.plain("撤消消费") == "撤销消费" and reversal_spelling.plain("冲消费积分") == "冲消费积分"
    assert reversal_spelling.plain("冲消费用") == "冲销费用" and reversal_spelling.plain("撤单位账户") == "撤单位账户"
    assert reversal_spelling.plain("撤单退款") == "撤单退款" and reversal_spelling.plain("取消订单") == "取消订单"
    for text in ("取消", "冲消费", "撤单位", "撤单退款", "消费"):
        assert not re.search(reversal_spelling.pattern("撤销|冲销|冲正|抹账|红冲"), text)


@pytest.mark.parametrize("written", ["撤消", "冲消", "抹賬", "衝正", "撤单"])
def test_an_earlier_reading_is_repeated_as_it_was(written):
    for version in (24, 12, False):
        with table_structure_reading.reading(version, fixed=version):
            assert not sign.reversal(written) and not sign.adjusts("账务调整") and reversal_spelling.read(written) == written
            assert table_status.status([("交易状态", f"已{written}", "state")]) == {"撤消": "not_happened"}.get(written, table_status.status([("交易状态", f"已{written}", "state")]))
    # A closed bank layout keeps its version apart.
    with table_structure_reading.reading(False, fixed=True):
        assert sign.reversal(written) and sign.adjusts("账务调整")


# Through the upload ---------------------------------------------------------

HEADS = ["交易日期", "交易时间", "借贷标志", "交易金额", "余额", "对方户名", "对方账号", "摘要"]


def statement(word, *, balance=True, name="合成乙", number=PARTY, amount="10.00", after="1000.00", between=False, minutes=34, first="转账", heading="摘要"):
    rows = [["09:00:00", "贷", "50.00", "1000.00", "合成乙", PARTY, "转账"], ["09:30:00", "借", "10.00", "990.00", "合成乙", PARTY, first]]
    if between:
        rows.append(["09:31:00", "借", "7.00", "983.00", "合成丙", "6000990000000000099", "货款"])
        after = "993.00"
    rows += [[f"09:{minutes}:00", "贷", amount, after, name, number, word], ["11:00:00", "借", "5.00", f"{float(after) - 5:.2f}", "合成乙", PARTY, "转账"]]
    heads, rows = [*HEADS[:-1], heading], [["2025-03-01", *row] for row in rows]
    return [heads, *rows] if balance else [[cell for at, cell in enumerate(row) if at != 4] for row in (heads, *rows)]


def bank31(word, *, flag="进", amount="10.00"):
    """The 31-column bank feedback, which keeps its own closed layout."""
    heads = sorted(table_import.BANK_FEEDBACK_31_COLUMNS)
    rows = []
    for at, (clock, way, money, after, said) in enumerate((("09:00:00", "进", "50.00", "1000.00", "转账"), ("09:30:00", "出", "10.00", "990.00", "转账"),
                                                           ("09:34:00", flag, amount, "1000.00", word), ("11:00:00", "出", "5.00", "995.00", "转账"))):
        row = dict.fromkeys(heads, "")
        row.update({"交易卡号": OWN, "交易账号": OWN, "交易时间": f"2025-03-01 {clock}", "收付标志": way, "交易金额": money, "交易余额": after, "交易币种": "CNY",
                    "交易对手账卡号": PARTY, "对手户名": "合成乙", "摘要说明": said, "交易流水号": f"SYN{at}", "交易是否成功": "01"})
        rows.append([row[head] for head in heads])
    out = io.StringIO()
    csv.writer(out).writerows([heads, *rows])
    return out.getvalue().encode("utf-8-sig")


@pytest.fixture
def told(client, make_case, monkeypatch):
    """What each payment of an uploaded file came to: "pair", "asks", "counts" or its reason."""
    from app.services import imports
    plans, told_before, parse = [], [], imports._parse

    def kept(*args, **options):
        plans.append(result := parse(*args, **options))
        return result
    monkeypatch.setattr(imports, "_parse", kept)

    def upload(content, name="a.xlsx"):
        plans.clear()
        told_before.append(name)
        answer = client.post(f"/api/v1/cases/{make_case(f'Synthetic {len(told_before)}')}/imports/preview", files={"file": (name, content)})
        assert answer.status_code == 200, answer.text
        plan = plans[-1][0].attrs["table_plan"]
        found = []
        for record in plan["records"]:
            if record["disposition"] in {"auxiliary", "non_transaction"} and record["reason_code"] != "reversal_pair":
                continue
            details = record["details"]
            found.append("pair" if record["reason_code"] in {"reversal_pair", "matched_cancellation"} else record["reason_code"] if record["disposition"] != "accepted"
                         else "asks" if sign.QUESTION in details or sign.SUSPECT_REASON_FIELD in details else "counts")
        return found
    return upload


@pytest.mark.parametrize("word,written", STRONG)
def test_a_payment_and_its_reversal_leave_the_count_together(told, word, written):
    for options in ({}, {"balance": False}, {"heading": "备注"}, {"between": True}):
        rows = told(workbook(*ABOVE, *statement(written if " " in written else f"消费{written}", **options)))
        assert rows == ["counts", "pair", *["counts"] * bool(options.get("between")), "pair", "counts"], options


@pytest.mark.parametrize("written", ["撤销", "撤消", "冲消", "抹賬", "紅沖", "反交易", "撤单"])
@pytest.mark.parametrize("form", ["csv", "zip", "minus"])
def test_so_they_do_in_a_closed_bank_layout(told, written, form):
    """Its 红冲 and 反交易 counted in silence as well: these layouts keep their own reading of headings, not of words."""
    content = bank31(written, **({"flag": "出", "amount": "-10.00"} if form == "minus" else {}))
    if form == "zip":
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as archive:
            archive.writestr("交易明细.csv", content)
        content = packed.getvalue()
    assert told(content, "a.zip" if form == "zip" else "a.csv") == ["counts", "pair", "pair", "counts"]


def test_a_charge_in_a_closed_layout_leaves_its_payment_alone(told):
    assert told(bank31("冲正手续费"), "a.csv") == ["counts", "counts", "asks", "counts"]
    assert told(bank31("转账"), "a.csv") == ["counts"] * 4


@pytest.mark.parametrize("said", ["可撤消", "未撤消", "非冲消", "撤消失败", "撤单失败", "反沖正", "撤消预约", "撤單委托", "撤单退款", "退款", "退汇", "退票", "汇款退回", "退货", "冲消费积分", "未調賬", "冲借款"])
def test_what_is_no_reversal_counts_in_every_spelling(told, said):
    assert told(workbook(*ABOVE, *statement(said))) == ["counts"] * 4


@pytest.mark.parametrize("said", ["冲正手续费", "沖正手续费", "撤消手续费", "撤单手续费", "抹賬手续费"])
def test_a_charge_for_a_reversal_counts_and_asks(told, said):
    assert told(workbook(*ABOVE, *statement(said))) == ["counts", "counts", "asks", "counts"]


@pytest.mark.parametrize("said", ["撤消", "撤单", "冲消"])
def test_without_a_payment_that_fits_it_counts_and_asks(told, said):
    assert told(workbook(*ABOVE, *statement(said, amount="11.00", after="1001.00"))) == ["counts", "counts", "asks", "counts"]
    # The balance alone ties it to a payment of somebody else.
    assert told(workbook(*ABOVE, *statement(said, name="某某商贸有限公司", number="6000990000000000099"))) == ["counts", "counts", "asks", "counts"]


@pytest.mark.parametrize("said", ["撤消", "冲消", "抹賬", "撤单"])
def test_under_a_heading_nobody_reads_both_count_and_ask(told, said):
    assert told(workbook(*ABOVE, *statement(said, heading="XQ"))) == ["counts", "asks", "asks", "counts"]


@pytest.mark.parametrize("said", ["冲借", "冲贷", "冲借方", "沖貸方", "账务调整", "帳務調整", "调账", "調賬"])
def test_a_correction_of_the_books_asks_once_where_a_payment_before_it_fits(told, said):
    for options in ({}, {"balance": False}, {"heading": "备注"}, {"first": "账务调整"}):
        assert told(workbook(*ABOVE, *statement(said, **options))) == ["counts", "counts", "asks", "counts"], options
    # A bank may name another party on the correction, or its own subject.
    assert told(workbook(*ABOVE, *statement(said, name="某某商贸有限公司", number="6000990000000000099"))) == ["counts", "counts", "asks", "counts"]
    assert told(workbook(*ABOVE, *statement(said, amount="11.00", after="1001.00"))) == ["counts"] * 4


@pytest.mark.parametrize("said", ["冲账", "冲帐", "沖賬", "冲借", "冲贷", "账务调整", "调账", "消费撤销/退货", "撤销/退款"])
def test_one_rule_for_every_word_that_may_undo_a_payment(told, said):
    """Two shapes seen: a payment stands between, or the correction comes the next day and names another party or none."""
    first = [["2025-03-01", "09:00:00", "贷", "50.00", "1000.00", "", "", "转账"], ["2025-03-01", "14:30:00", "借", "10.00", "990.00", "合成乙", PARTY, "货款"]]
    between = ["2025-03-01", "15:00:00", "借", "7.00", "983.00", "合成丙", "6000990000000000022", "货款"]
    back = lambda day, clock, after, name="", number="", amount="10.00", way="贷": [day, clock, way, amount, after, name, number, said]
    proven = said in ("冲账", "冲帐", "沖賬")
    assert told(workbook(*ABOVE, HEADS, *first, between, back("2025-03-01", "17:00:00", "993.00"))) == ["counts", "counts", "counts", "asks"]
    for name, number in (("", ""), ("合成丁", "6000990000000000033")):
        assert told(workbook(*ABOVE, HEADS, *first, back("2025-03-02", "07:30:00", "1000.00", name, number))) == ["counts", "counts", "asks"], name
    # A week is the limit; and it undoes only what stands before it, of its amount, the other way.
    assert told(workbook(*ABOVE, HEADS, *first, between, back("2025-03-08", "09:00:00", "993.00"))) == ["counts", "counts", "counts", "asks"]
    assert told(workbook(*ABOVE, HEADS, *first, between, back("2025-03-09", "15:00:00", "993.00"))) == ["counts"] * 4
    assert told(workbook(*ABOVE, HEADS, *first, between, back("2025-03-02", "09:00:00", "973.00", way="借"))) == ["counts"] * 4
    assert told(workbook(*ABOVE, HEADS, *first, between, back("2025-03-02", "09:00:00", "993.01", amount="10.01"))) == ["counts"] * 4
    later = [["2025-03-01", "09:00:00", "贷", "10.00", "1010.00", "", "", said], ["2025-03-02", "09:00:00", "借", "10.00", "1000.00", "合成乙", PARTY, "货款"],
             ["2025-03-03", "09:00:00", "贷", "50.00", "1050.00", "", "", "转账"]]
    assert told(workbook(*ABOVE, HEADS, *later)) == ["counts"] * 3
    # Where 冲账 has its proof the pair still goes out: the same party, the balance back, the same day.
    pair_ = told(workbook(*ABOVE, HEADS, *first, back("2025-03-01", "14:31:00", "1000.00", "合成乙", PARTY)))
    assert pair_ == (["counts", "pair", "pair"] if proven else ["counts", "counts", "asks"])


def purchase(said, *others, day="2025-03-03", name="", amount="10.00"):
    """Purchases of one amount or another, and days later a row under the label, with nobody named."""
    rows = [["2025-03-01", "09:00:00", "贷", "50.00", "1000.00", "", "", "转账"], ["2025-03-01", "09:30:00", "借", "10.00", "990.00", name, "", "消费"]]
    balance = 990
    for at, money in enumerate((*others, "7.00")):
        balance -= float(money)
        rows.append(["2025-03-02", f"10:0{at}:00", "借", money, f"{balance:.2f}", "", "", "消费"])
    rows.append([day, "21:30:00", "贷", amount, f"{balance + float(amount):.2f}", "", "", said])
    return [HEADS, *rows]


@pytest.mark.parametrize("said", ["消费撤销/退货", "消费撤消/退货", "撤销/退款", "退货/撤单", "消费撤销、退款", "冲正或退货", "消費撤銷／退貨"])
def test_a_label_of_reversals_and_refunds_counts_and_asks_once(told, said):
    assert told(workbook(*ABOVE, *purchase(said))) == [*["counts"] * 3, "asks"]
    # The balance returned exactly makes it no more certain which of the two it is.
    assert told(workbook(*ABOVE, *statement(said))) == ["counts", "counts", "asks", "counts"]
    assert told(workbook(*ABOVE, *purchase(said, amount="11.00"))) == ["counts"] * 4
    assert told(workbook(*ABOVE, *purchase(said, day="2025-03-20"))) == ["counts"] * 4


@pytest.mark.parametrize("said", ["退货", "消费/退货", "未撤销/退货", "转账/退款"])
def test_a_label_without_a_reversal_asks_nothing(told, said):
    assert told(workbook(*ABOVE, *purchase(said))) == ["counts"] * 4


def test_a_reversal_beside_a_refund_word_without_a_choice_stays_one(told):
    assert told(workbook(*ABOVE, *statement("消费撤销"))) == ["counts", "pair", "pair", "counts"]


def test_the_question_names_the_nearest_purchase(client, make_case):
    case = make_case()
    answer = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": ("a.xlsx", workbook(*ABOVE, *purchase("消费撤销/退货", "10.00", "3.00", "10.00")))})
    assert answer.status_code == 200, answer.text
    if answer.json().get("ready_evidence"):
        commit(client, case, answer.json())
    from app import db
    reasons = [row["reason"] for row in db.q("""select json_extract_string(details_json, '$.possible_reversal_reason') as reason from import_records
        where source_id in (select source_id from flows where case_id=?)""", [case]) if row["reason"]]
    top = len(ABOVE) + 1
    assert reasons == [sign.UNDOES_BESIDE.format(f"原第 {top + 5} 行", "那一笔")]
    assert len(db.q("select amount from flows where case_id=?", [case])) == 7


def test_the_correction_names_the_payment_and_its_row(client, make_case):
    case = make_case()
    answer = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": ("a.xlsx", workbook(*ABOVE, *statement("账务调整")))})
    assert answer.status_code == 200, answer.text
    if answer.json().get("ready_evidence"):
        commit(client, case, answer.json())
    from app import db
    reasons = [row["reason"] for row in db.q("""select json_extract_string(details_json, '$.possible_reversal_reason') as reason from import_records
        where source_id in (select source_id from flows where case_id=?)""", [case]) if row["reason"]]
    assert reasons == [sign.UNDOES_BESIDE.format(f"原第 {len(ABOVE) + 3} 行", "那一笔")]
    assert sorted(str(row["amount"]) for row in db.q("select amount from flows where case_id=?", [case])) == ["10.00", "10.00", "5.00", "50.00"]


@pytest.mark.parametrize("written", ["撤消", "撤单", "沖正"])
def test_the_pair_is_not_booked_and_the_source_text_stays(client, make_case, written):
    case = make_case()
    answer = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": ("a.csv", bank31(written, flag="出", amount="-10.00"))})
    assert answer.status_code == 200, answer.text
    if answer.json().get("ready_evidence"):
        commit(client, case, answer.json())
    assert set(booked(client, case)) == {"50.00", "5.00"}
    case = make_case("Synthetic other")
    answer = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": ("a.xlsx", workbook(*ABOVE, *statement(f"{written}失败")))})
    commit(client, case, answer.json()) if answer.json().get("ready_evidence") else None
    from app import db
    assert f"{written}失败" in {row["summary"] for row in db.q("select summary from flows where case_id=?", [case])}


def _in_columns(said, *columns):
    """The payment and what may undo it, the word in the remark, the column of the kind, or both."""
    head = ["账号", "交易时间", "交易金额", "借贷标志", "对方账号", "对方户名", "账户余额", "交易类型", "摘要"]
    row = lambda minute, amount, side, after, kind, text: [OWN, f"2025-03-01 09:{minute}:00", amount, side, PARTY, "合成乙", after, kind, text]
    return [head, row(10, "20.00", "出", "1000.00", "转账", "运费"), row(20, "10.00", "出", "990.00", "转账", "货款"),
            row(34, "10.00", "进", "1005.00", said if "交易类型" in columns else "转账", said if "摘要" in columns else "货款"),
            row(50, "7.00", "出", "998.00", "转账", "运费")]


@pytest.mark.parametrize("columns", [("摘要",), ("交易类型",), ("摘要", "交易类型")], ids=["remark", "kind", "both"])
@pytest.mark.parametrize("said", ["冲账", "冲帐", "消费撤销/退货", "消费撤消/退货"])
def test_the_word_in_the_remark_the_kind_or_both_asks_once(client, make_case, said, columns):
    from app import db, source_ledger
    from test_reselect_unread_column import commit
    case = make_case()
    answer = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": ("a.xlsx", workbook(*_in_columns(said, *columns)))})
    assert answer.status_code == 200, answer.text
    if answer.json().get("ready_evidence"):
        commit(client, case, answer.json())
    rows = {str(row["id"]): str(row["amount"]) for row in db.q("select id,amount from flows where case_id=? order by trade_time", [case])}
    assert [*rows.values()] == ["20.00", "10.00", "10.00", "7.00"]
    asked, marked = source_ledger.open_questions(case, [*rows]), source_ledger.reversal_suspects(case, [*rows])
    assert [str(item["flow_id"]) for item in asked] + [*map(str, marked)] == [[*rows][2]]


# A label of two kinds, by the serial and the balance (rulings of 2026-12-29) ----------------------------------------

def _labelled(rows, label="平台发起冲正/联机批交易", heading="交易类型"):
    """[(day, way, amount, serial, whether the label stands there)] as a table whose balance runs on, or states what is given."""
    head = ["账号", "交易时间", "交易金额", "借贷标志", "对方账号", "对方户名", "账户余额", "交易流水号", heading, *(["摘要"] if heading != "摘要" else [])]
    left, lines = 5000.0, []
    for at, (day, way, amount, serial, labelled, *stated) in enumerate(rows):
        left = stated[0] if stated else left + (float(amount) if way == "进" else -float(amount))
        lines.append([OWN, f"2025-03-{day:02d} 09:{at % 60:02d}:00", amount, way, "", "", f"{left:.2f}", serial, label if labelled else "转账",
                      *(["货款"] if heading != "摘要" else [])])
    return workbook(*ABOVE, head, *lines)


SERIAL = "20250301000000000{}".format
PAID, OTHER = (3, "出", "10.00", SERIAL(1), False), (3, "出", "7.00", SERIAL(2), False)


@pytest.mark.parametrize("label,heading", [("平台发起冲正/联机批交易", "交易类型"), ("平台发起冲正/联机批交易", "摘要"), ("冲正/转账", "业务类型"),
                                           ("消费撤销/退货", "交易类型"), ("消费撤销/退货", "摘要")])
def test_a_label_of_two_kinds_asks_by_the_serial_and_the_balance(told, label, heading):
    def read(*rows):
        return told(_labelled(rows, label, heading))
    # No payment before it fits: it counts and asks nothing.
    assert read(OTHER, (4, "进", "10.00", SERIAL(1), True)) == ["counts", "counts"]
    # One serial and the balance back prove the pair; one of the two alone asks.
    assert read(OTHER, PAID, (4, "进", "10.00", SERIAL(1), True)) == ["counts", "pair", "pair"]
    assert read(PAID, OTHER, (4, "进", "10.00", SERIAL(1), True)) == ["counts", "counts", "asks"]
    assert read(OTHER, PAID, (4, "进", "10.00", SERIAL(3), True)) == ["counts", "counts", "asks"]
    # Two serials and no balance back, or no serial on one of the two: both count, and it asks (ruling of 2026-12-30).
    assert read(PAID, OTHER, (4, "进", "10.00", SERIAL(3), True)) == ["counts", "counts", "asks"]
    assert read(PAID, OTHER, (4, "进", "10.00", "", True)) == ["counts", "counts", "asks"]
    # Of several of that serial and amount, the one directly before it with the balance back is proved; else it asks.
    assert read(PAID, PAID, (4, "进", "10.00", SERIAL(1), True)) == ["counts", "pair", "pair"]
    assert read(PAID, PAID, OTHER, (4, "进", "10.00", SERIAL(1), True)) == ["counts"] * 3 + ["asks"]
    # The payments under the label itself ask nothing.
    assert read((3, "出", "10.00", SERIAL(1), True), OTHER) == ["counts", "counts"]


def test_each_payment_is_named_once_and_many_rows_ask_one_question(client, make_case):
    from app.services import imports
    from app import table_import
    import io
    def reasons(count, returns):
        rows = [*((3, "出", "10.00", "", False) for _ in range(count)), OTHER, *((4, "进", "10.00", "", True) for _ in range(returns))]
        plan = table_import.parse(io.BytesIO(_labelled(rows)), suffix=".xlsx", _structure_reading=True, _amount_sign=True, _source_name="a.xlsx")
        assert len(plan["rows"]) == count + returns + 1
        notes.update({record["source_row"]: record["details"][sign.ROLE_NOTE_FIELD] for record in plan["records"] if sign.ROLE_NOTE_FIELD in record["details"]})
        return {record["source_row"]: record["details"][sign.SUSPECT_REASON_FIELD] for record in plan["records"] if sign.SUSPECT_REASON_FIELD in record["details"]}
    notes = {}
    first = len(ABOVE) + 2
    # Three labelled rows and two payments: the nearest first, each once, and the third row asks nothing.
    assert reasons(2, 3) == {first + 3: sign.UNDOES_BESIDE.format(f"原第 {first + 1} 行", "那一笔"), first + 4: sign.UNDOES_BESIDE.format(f"原第 {first} 行", "那一笔")}
    assert len(reasons(20, 20)) == 20 and not notes
    # Beyond 20 one row asks for all and has the one dot; the others say in a note which question is theirs.
    [(row, reason)] = reasons(25, 25).items()
    assert row == first + 26 and "25 行" in reason and "合计 250.00" in reason and "平台发起冲正/联机批交易" in reason
    assert [*notes.items()] == [(row + at, sign.LABEL_FOLLOWS.format(label="平台发起冲正/联机批交易", other=first + 24 - at, first=row)) for at in range(1, 25)]


# A pair takes out the very payment that was proved (review of cc2c2133) ---------------------------------------------

LABEL = "平台发起冲正/联机批交易"


def _day(*rows, heading="交易类型"):
    """[(day, clock, way, amount, serial, text, party)], the balance running on."""
    left, lines = 5000.0, []
    for day, clock, way, amount, serial, text, party in rows:
        left += float(amount) if way == "进" else -float(amount)
        lines.append([OWN, f"2025-03-{day:02d} {clock}:00", amount, way, f"60009900000000000{ord(party) % 80 + 10}" if party else "",
                      f"虚构{party}公司" if party else "", f"{left:.2f}", serial, text])
    return workbook(*ABOVE, ["账号", "交易时间", "交易金额", "借贷标志", "对方账号", "对方户名", "账户余额", "交易流水号", heading], *lines)


def test_a_proved_serial_takes_no_other_payment(told):
    paid, other = (3, "09:00", "出", "10.00", SERIAL(1), "转账", "甲"), (3, "09:20", "出", "10.00", SERIAL(2), "转账", "乙")
    label = (3, "09:30", "进", "10.00", SERIAL(1), LABEL, "")
    # The payment of that serial came back already: the other one stays, and the row asks.
    assert told(_day(paid, (3, "09:10", "进", "10.00", SERIAL(1), "冲正", "甲"), other, label)) == ["pair", "pair", "counts", "asks"]
    assert told(_day(paid, (3, "09:10", "进", "10.00", SERIAL(1), LABEL, "甲"), other, label)) == ["pair", "pair", "counts", "asks"]
    # Two rows of the label after one payment: one pair.
    assert told(_day(paid, (3, "09:10", "进", "10.00", SERIAL(1), LABEL, ""), label)) == ["pair", "pair", "counts"]
    # The payment of its serial stands further up, another one next to it with the balance back.
    assert told(_day(paid, other, (3, "09:25", "进", "10.00", SERIAL(7), "转账", "丙"), label)) == ["pair", "counts", "counts", "pair"]


@pytest.mark.parametrize("number", ["1", "0001", "12"])
@pytest.mark.parametrize("party", ["甲", ""])
def test_a_short_counter_is_no_serial_across_days(told, number, party):
    paid = (3, "09:00", "出", "10.00", number, "转账", "甲")
    for day in (4, 9):
        assert told(_day(paid, (day, "10:00", "进", "10.00", number, LABEL, party))) == ["counts", "asks"], day
    assert told(_day(paid, (3, "10:00", "进", "10.00", number, LABEL, party))) == ["pair", "pair"]


@pytest.mark.parametrize("heading", ["柜员备注", "订单备注", "商户备注", "核对说明"])
def test_a_remark_that_only_mentions_a_number_is_no_reversal(told, heading):
    def read(text):
        return told(_day((3, "09:00", "出", "10.00", SERIAL(1), "货款", "甲"), (3, "09:30", "出", "3.00", SERIAL(4), "餐费", "丙"),
                         (3, "10:00", "进", "10.00", SERIAL(2), text, "甲"), heading=heading))
    for text in ("原流水号{}已冲正，本笔为新付款", "原流水号{}冲正后重新付款", "请核对原流水号{}是否冲正", "原流水号{}冲正申请已拒绝"):
        assert read(text.format(SERIAL(1))) == ["asks", "counts", "asks"], text
    for text in ("冲正 原流水号{}", "原流水号{}已冲正", "冲正（原交易流水号：{}）"):
        assert read(text.format(SERIAL(1))) == ["pair", "counts", "pair"], text


def test_a_long_table_under_one_label_marks_every_open_row(client):
    """The shape of a real table: 2,299 rows, all under the label, one serial and amount on many of them. 19 rows stand
    directly after their payment with the balance back; 390 more have a payment of their serial and amount further up."""
    import io
    import time
    from app import table_import
    rows, proved, open_rows = [], [], []

    def add(way, amount, serial):
        at = len(rows)
        rows.append((3 + at // 300, f"{9 + at % 300 // 60:02d}:{at % 60:02d}", way, amount, SERIAL(serial), LABEL, ""))
        return len(rows) - 1
    for batch in range(19):
        add("出", "88.00", 100 + batch), add("出", "5.10", 900 + batch), add("出", "88.00", 100 + batch)
        proved.append(add("进", "88.00", 100 + batch))
    for batch in range(130):
        for _ in range(3):
            add("出", f"{20 + batch}.00", 200 + batch)
        add("出", "3.33", 700 + batch)
        for _ in range(3):
            open_rows.append(add("进", f"{20 + batch}.00", 200 + batch))
    while len(rows) < 2299:
        add("进", f"{len(rows)}.77", 5000 + len(rows))
    started = time.monotonic()
    plan = table_import.parse(io.BytesIO(_day(*rows)), suffix=".xlsx", _structure_reading=True, _amount_sign=True, _source_name="a.xlsx")
    assert time.monotonic() - started < 120
    first = len(ABOVE) + 2
    records = {record["source_row"] - first: record for record in plan["records"] if record["source_row"] >= first}
    gone = {at for at, record in records.items() if record["disposition"] != "accepted"}
    assert gone == {*proved, *(at - 1 for at in proved)}
    asked = {at: record["details"][sign.SUSPECT_REASON_FIELD] for at, record in records.items() if sign.SUSPECT_REASON_FIELD in record["details"]}
    # One question, one dot; every other open row says in a note which question is its own (ruling of 2026-12-30).
    noted = {at: record["details"][sign.ROLE_NOTE_FIELD] for at, record in records.items() if "所提的是" in record["details"].get(sign.ROLE_NOTE_FIELD, "")}
    assert [*asked] == open_rows[:1] and sorted(noted) == open_rows[1:]
    assert f"{len(open_rows)} 行" in asked[open_rows[0]] and all(f"原第 {first + open_rows[0]} 行所提" in noted[at] for at in open_rows[1:])


# Only the bank's word alone states a reversal (ruling of 2026-12-29) ------------------------------------------------

@pytest.mark.parametrize("heading", ["摘要", "备注", "交易类型"])
def test_a_refund_whose_words_come_close_to_a_reversal_stays(told, heading):
    def read(text, day=6, between=False):
        return told(_day((3, "09:00", "出", "1722.29", SERIAL(1), "货款", "甲"), *([(3, "11:00", "出", "3.00", SERIAL(4), "餐费", "丙")] if between else []),
                         (day, "10:00", "进", "1722.29", SERIAL(2), text, "甲"), heading=heading))
    for text in ("诉讼撤销退费", "撤销担保退保证金", "红冲重开发票款", "冲正器退货", "补上次冲正差额", "借款冲销", "货款冲销"):
        assert read(text) == ["counts", "asks"], text
        assert read(text, between=True) == ["counts", "counts", "asks"], text
        # Directly after an equal opposite payment the balance is always back: that proves nothing.
        assert read(text, day=3) == ["counts", "asks"], text
    # Without an equal payment before it nothing is asked.
    assert told(_day((3, "09:00", "出", "5.00", SERIAL(1), "货款", "甲"), (6, "10:00", "进", "1722.29", SERIAL(2), "诉讼撤销退费", "甲"), heading=heading)) == ["counts"] * 2


@pytest.mark.parametrize("heading", ["摘要", "备注", "交易类型"])
@pytest.mark.parametrize("first,then", [("出", "进"), ("进", "出")])
def test_two_genuine_payments_side_by_side_stay(told, heading, first, then):
    for text in ("借款冲销", "冲销借支", "押金冲销", "备用金冲销", "撤销担保金", "撤销投资款", "诉讼撤销费", "撤销后重付", "冲正后重新付款", "上月多付冲正"):
        for party in ("甲", ""):
            assert told(_day((3, "09:00", first, "10.00", SERIAL(1), "借款", "甲"), (3, "10:00", then, "10.00", SERIAL(2), text, party),
                             (3, "11:00", "出", "4.00", SERIAL(3), "餐费", "丙"), heading=heading)) == ["counts", "asks", "counts"], (text, party)


@pytest.mark.parametrize("serial", [SERIAL(1), "1"])
def test_a_label_pairs_no_two_people(told, serial):
    def row(at, way, amount, party):
        return 3, f"09:{at:02d}", way, amount, serial, LABEL, party
    assert told(_day(row(0, "出", "10.00", "甲"), row(1, "进", "10.00", "乙"))) == ["counts", "asks"]
    assert told(_day(row(0, "出", "10.00", "甲"), row(1, "进", "10.00", "甲"))) == ["pair", "pair"]
    # One serial on a batch of four people.
    assert told(_day(row(0, "出", "10.00", "甲"), row(1, "出", "20.00", "乙"), row(2, "进", "20.00", "丙"), row(3, "进", "10.00", "丁"))) == [
        "counts", "counts", "asks", "asks"]


def test_the_banks_word_alone_beside_another_party_is_asked_by_the_file(told):
    """The whole case then lets a single fitting payment go (test_reversal_other_party.py)."""
    for text in ("冲正", "撤销", "抹账"):
        for heading in ("摘要", "交易类型"):
            assert told(_day((3, "09:00", "出", "10.00", SERIAL(1), "货款", "甲"), (3, "09:01", "进", "10.00", SERIAL(2), text, "乙"),
                             heading=heading)) == ["counts", "asks"], (text, heading)


@pytest.mark.parametrize("heading", ["摘要", "备注", "交易类型"])
def test_the_banks_word_with_its_own_additions_states_a_reversal(told, heading):
    def read(text, party="甲", between=False, day=3):
        return told(_day((3, "09:00", "出", "10.00", SERIAL(1), "货款", "甲"), *([(3, "09:30", "出", "3.00", SERIAL(4), "餐费", "丙")] if between else []),
                         (day, "10:00", "进", "10.00", SERIAL(2), text, party), heading=heading))
    for text in ("冲正", "撤消", "撤单", "沖正", "抹账", "反交易", "当日冲正", "交易撤销", "系统冲正", "自动冲正交易", "错账冲正", "冲销原交易", "REVERSAL", "消费撤销",
                 "红字冲销", "记账差错冲正", f"冲正 原流水号{SERIAL(1)}", f"撤销 原交易流水号：{SERIAL(1)}"):
        assert read(text) == ["pair", "pair"], text
        assert read(text, between=True) == ["pair", "counts", "pair"], text
    # 记账差错，冲回 …: the pair, or a question; never silence.
    assert read(f"记账差错，冲回{SERIAL(1)}", between=True)[-1] in ("pair", "asks")
    # Directly after the payment of the day with the balance back, a longer text is still a sentence.
    assert read("撤单 重新下单") == ["counts", "asks"]
    assert read("撤单 重新下单", party="丁") == ["counts", "asks"]
    assert read("撤单 重新下单", between=True) == ["counts", "counts", "asks"]
