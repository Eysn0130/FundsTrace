"""The other party's account under a heading no rule knows, told by payments that stand in a second book of the case.

Synthetic originals and calibration entries that exist only inside these tests."""
import json

import pytest

from app import db
from app.services.decisions import calibration, evidence_import, heading_meaning, import_assessed, import_party_proof, import_queue
from test_automatic_table_import import preview
from test_decisions_import_queue import asked_column, models, staged  # noqa: F401
from test_folder_evidence import complete
from test_import_assessed_fields import _adopt
from test_import_assessed_fields import _calibrate as _calibrate_units
from test_import_column_decision import repreview
from test_row_direction_answer import waited

HEAD = "交易时间,本方账号,本方户名,{},对方户名,收付标志,交易金额,币种,交易流水号,摘要{}\n"
OWN, ASKED = "6222000000000018", "交易伙伴账号"


def account(party):
    return f"62220000000001{party:02d}"


def payments(*times):
    """(second, party, amount, number): ``times[k]`` payments to party k."""
    found = []
    for party, count in enumerate(times):
        for _ in range(count):
            at = len(found)
            found.append((f"2026-03-{at // 8 + 1:02d} {8 + at % 8:02d}:07:13", party, f"{100 + at}.00", f"SYNB2026{at:04d}77"))
    return found


def book(client, case, made, party, *, name=None, own="合成甲"):
    """The party's own statement, which writes the same payments as money in; the batch it was imported as."""
    rows = [f"{at},{account(to)},{f'合成{to}' if name is None else name},{OWN},{own},进,{amount},CNY,{number},转账\n" for at, to, amount, number in made if to == party]
    return complete(client, case, preview(client, case, (HEAD.format("对方账号", "") + "".join(rows)).encode(), filename=f"book{party}.csv"),
                    ready=True)["result"]["batch_id"]


def table(made, cell=lambda at, party: account(party), *, heading=ASKED, named=lambda at, party: f"合成{party}", more=None, beside="备查号码"):
    rows = [f"{at},{OWN},合成甲,{cell(n, to)},{named(n, to)},出,{amount},CNY,{number},转账{',' + more(n, to) if more else ''}\n"
            for n, (at, to, amount, number) in enumerate(made)]
    return (HEAD.format(heading, f",{beside}" if more else "") + "".join(rows)).encode()


def _calibrate(client, monkeypatch, *paths):
    """Units as `_calibrate` of the other fields gives them; the party's holds its review path, asked in both orders."""
    _calibrate_units(client, monkeypatch, *paths)
    monkeypatch.setattr(calibration, "ENTRIES", tuple(
        entry._replace(review_measure="both_orders") if entry.path == import_party_proof.PATH else entry for entry in calibration.ENTRIES))


def asked(client, case, made, books, *, holder=None, **options):
    """The preview and the columns asked for the other party's account."""
    for party in books:
        book(client, case, made, party, name=holder)
    view = preview(client, case, table(made, **options), filename="own.csv")
    questions, _ = import_queue.plan(case, view["import_id"], view)
    return view, {key[2]: scope["second_book"] for _, key, _, scope, _ in questions if "counter_account" in scope["fields"]}


MADE = payments(2, 2, 2, 3, 3)


def test_the_question_is_asked_where_four_payments_of_three_parties_prove_it_and_the_answer_names_the_party(
        client, make_case, models, monkeypatch):
    seen, rule = models
    rule["answer"] = lambda _role, text: ("PARTY" if meaning(text) else "NONE", 0.95)
    _calibrate(client, monkeypatch, import_party_proof.PATH)
    case = make_case()
    view, questions = asked(client, case, MADE, (0, 1, 2))
    assert questions == {"C4": {"rows": 6, "parties": 3, "silent": 0}} and view["table_summary"]["accepted"] == len(MADE)
    assert import_queue.settle(client.app, 10)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert (decision["field"], decision["admission"]) == ("counter_account", "auto")
    ready = _adopt(client, case, view, [decision]).raise_for_status().json()
    assert complete(client, case, ready, ready=True)["result"]["ok"] == len(MADE)
    assert sorted(row["payee_account"] for row in db.q_raw("select payee_account from flows where case_id=? and self_account=?", [case, OWN])) == sorted(
        account(party) for _, party, _, _ in MADE)
    # What stood in two books counts once now.
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == len(MADE)


def test_without_a_measured_unit_the_answer_is_only_offered(client, make_case, models):
    _, rule = models
    rule["answer"] = lambda _role, text: ("PARTY" if meaning(text) else "NONE", 0.95)
    case = make_case()
    view, _ = asked(client, case, MADE, (0, 1, 2))
    assert import_queue.settle(client.app, 10)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert (decision["field"], decision["admission"]) == ("counter_account", "confirm_required")


GUARANTOR = "6229990000000{:03d}".format


@pytest.mark.parametrize("books,options", [
    ((), {}),
    # Two parties, however many payments: a guarantor's column agrees there as well.
    ((3, 4), {}),
    ((0, 1), {}),
    # Each payee has a guarantor of its own; the first two stand for themselves, the third does not.
    ((0, 1, 2), {"cell": lambda at, party: account(party) if party < 2 else GUARANTOR(party)}),
    # One guarantor for several payees whose own books are not in the case.
    ((0, 1, 2), {"cell": lambda at, party: account(party if party < 3 else 0)}),
    # Accounts that collect for many: the rows name the payees.
    ((0, 1, 2), {"named": lambda at, party: f"商户{at}"}),
    # The book's own number, and a masked one.
    ((0, 1, 2), {"cell": lambda at, party: OWN}),
    ((0, 1, 2), {"cell": lambda at, party: account(party)[:6] + "******" + account(party)[-4:]}),
    # A second column agrees too.
    ((0, 1, 2), {"more": lambda at, party: account(party)}),
    # A short, a masked number of somebody else and a phone on one proved row each.
    *(((0, 1, 2), {"cell": lambda at, party, other=other: other if at == 0 else account(party)}) for other in (
        "80012345", "622200******9999", "13800138000")),
    # A mask names nobody, even one that fits.
    ((0, 1, 2), {"named": lambda at, party: f"合*{party}" if party < 3 else f"合成{party}"}),
    # The rows name people by masks that fit no holder of the collecting accounts.
    ((0, 1, 2), {"named": lambda at, party: ("李*", "王*", "赵*", "钱*", "孙*")[at % 5]}),
    # Three accounts of one payee, of the table's own holder, and of books that name nobody; rows that name nobody.
    ((0, 1, 2), {"holder": "合成同一户", "named": lambda at, party: "合成同一户" if party < 3 else f"合成{party}"}),
    ((0, 1, 2), {"holder": "合成甲", "named": lambda at, party: "合成甲" if party < 3 else f"合成{party}"}),
    ((0, 1, 2), {"named": lambda at, party: "" if party < 3 else f"合成{party}"}),
], ids=["no book", "two parties", "two parties, four rows", "own guarantors", "one guarantor", "collecting", "own number", "masked", "rival",
        "short number of another", "masked number of another", "phone", "fitting masks", "masked names", "one payee", "own holder", "rows without a name"])
def test_what_the_second_books_do_not_prove_is_not_asked(client, make_case, books, options):
    assert asked(client, make_case(), MADE, books, **options)[1] == {}


@pytest.mark.parametrize("beside,cell,asks", [
    # A freight table: the carrier's account beside the consignee's. Neither is settled, so neither is asked about.
    ("承运商账户", lambda at, party: GUARANTOR(at % 5), False),
    # Account numbers under a heading that says nothing; the own number on some rows only; nothing written; two rows only.
    ("备查号码", lambda at, party: GUARANTOR(at % 5), False), ("备用卡号", lambda at, party: OWN if at % 2 else GUARANTOR(at), False),
    ("备用卡号", lambda at, party: "", False), ("备用卡号", lambda at, party: OWN if at < 2 else "", False),
    ("备用卡号", lambda at, party: "622200******0018", False),
    # The carrier's 户号 is no merchant's number, and a customer's number may be an account.
    ("承运商户号", lambda at, party: GUARANTOR(at % 5), False), ("客户号", lambda at, party: GUARANTOR(at % 5), False),
    # Placeholders fill nothing, and a mask is no word.
    ("承运商账户", lambda at, party: "-", False), ("承运商账户", lambda at, party: "null", False), ("承运商账户", lambda at, party: "******", False),
    # Headings that name the number together with something else.
    ("CARRIER_ACC_NO", lambda at, party: "6229******01", False), ("承运商账号及开户行", lambda at, party: "6229990000000001 合成银行", False),
    ("承运商账号/户名", lambda at, party: "", False), ("承运账户名下卡号", lambda at, party: "", False), ("承运商户口号码", lambda at, party: "", False),
    # The account together with its bank or its holder, and one that says it was hidden.
    ("承运商账户及开户行", lambda at, party: f"{GUARANTOR(at % 5)} 合成银行", False), ("承运商账户/户名", lambda at, party: f"{GUARANTOR(at % 5)} 合成丙", False),
    ("CarrierAccountName/No", lambda at, party: f"合成丙 {GUARANTOR(at % 5)}", False), ("承运商账户标识", lambda at, party: "6229******01", False),
    ("承运商账户", lambda at, party: "已脱敏", False), ("CARRIER_AC_NO", lambda at, party: "6229******01", False),
    ("Carrier Acc. No.", lambda at, party: "6229******01", False), ("Carrier Acc.", lambda at, party: "", False),
    ("承运商账户及开户行", lambda at, party: "622999xxxxxx0001 合成银行", False),
    # Traditional characters.
    ("承運商帳戶", lambda at, party: "6229******01", False), ("承運商帳號", lambda at, party: "", False),
    # A name, a bank or a kind beside an account word stays what its cells say.
    ("承运商账户名称", lambda at, party: "合*公司", True), ("承运商账户开户行", lambda at, party: "合成银行", True), ("承运商账户类型", lambda at, party: "01", True),
    # The import reads two columns as the own account and has settled neither.
    ("交易账卡号", lambda at, party: GUARANTOR(at % 5), False), ("客户账号", lambda at, party: GUARANTOR(at % 5), False),
    ("客户账号", lambda at, party: OWN, True),
    # The row's own number on every row, words, and a number of another kind are no second account.
    ("备用卡号", lambda at, party: OWN, True), ("账户类型", lambda at, party: "", True), ("卡片等级", lambda at, party: "金卡", True),
    ("商户编号", lambda at, party: f"8983301541100{at:02d}", True)])
def test_another_account_column_that_is_not_settled_leaves_the_question_to_the_user(client, make_case, beside, cell, asks):
    case = make_case()
    _, questions = asked(client, case, MADE, (0, 1, 2), more=cell, beside=beside)
    assert (list(questions) == ["C4"]) is asks and (asks or questions == {})


def test_the_rival_is_looked_for_again_before_an_answer_is_used():
    """An answer given before the rule existed, or before a neighbouring column lost its meaning, is refused by the proof."""
    def region(**decided):
        return evidence_import.region("t", 1, {1: "本方账号", 2: "收货人账户", 3: "承运商账户"},
                                      [(n + 2, {1: OWN, 2: account(n), 3: GUARANTOR(n)}) for n in range(6)],
                                      decided={1: "self_account", **{int(n[1:]): use for n, use in decided.items()}})
    assert import_party_proof.rivals(region(), 2) == (3,) and import_party_proof.rivals(region(), 3) == (2,)
    assert import_party_proof.rivals(region(c3="summary"), 2) == ()


@pytest.mark.parametrize("heading,named", [
    ("彼方账户名称", True), ("往来户名", True), ("交易伙伴姓名", True), ("PeerAccountName", True), ("PEER_ACCT_NM", True), ("往来账户/户名", True),
    ("交易伙伴账号", False), ("往来号码", False), ("PEER_ACCT", False), ("往来名下账户", False)])
def test_a_heading_that_names_a_name_is_never_asked_as_a_number(heading, named):
    assert heading_meaning.names_a_name(heading) is named
    assert heading_meaning.asks(heading_meaning.PARTY_ACCOUNT, heading, "several") is not named


@pytest.mark.parametrize("heading,speaks", [
    ("资金去向号码", True), ("交易伙伴账号", True), ("PEER_ACCT", True), ("字段7", False), ("账号二", False), ("A", False), ("", False),
    ("担保人账号", False), ("代收账号", False), ("子账户号码", False), ("手续费账号", False), ("原账号", False), ("本方备用账号", False),
    *((word, False) for word in ("保人账号", "旧账号", "增信方账号", "换卡前卡号", "副卡卡号", "附属卡号", "中介账号", "居间人账号", "通道账号", "上手账号",
                                "第三方账号", "控制人账号", "配偶账号", "垫款人账号", "退款账号", "冲正账号", "银行账号", "交易账号", "开户账号", "登记卡号"))])
def test_a_heading_that_says_nothing_or_names_another_holder_is_never_asked(heading, speaks):
    assert import_party_proof.heading_speaks(heading) is speaks


@pytest.mark.parametrize("heading", ["资金去向号码", "收款人账号"])
def test_a_heading_that_names_one_side_of_a_payment_is_left_to_the_user(client, make_case, heading):
    """On half of the rows the payer, or the payee, is the book itself. No model is asked, whatever the books say."""
    assert asked(client, make_case(), MADE, (0, 1, 2), heading=heading)[1] == {}


@pytest.mark.parametrize("own,books,asks", [("合成甲", (0, 1, 2), True), ("", (0, 1, 2), False), ("", (0, 1, 2, 3), True)])
def test_books_that_name_nobody_prove_by_the_names_of_the_rows(client, make_case, models, own, books, asks):
    made = payments(2, 2, 2, 2)
    case = make_case()
    for party in books:
        book(client, case, made, party, name="", own=own)
    raw = table(made).decode().replace("合成甲", own).encode()
    view = preview(client, case, raw, filename="own.csv")
    questions, _ = import_queue.plan(case, view["import_id"], view)
    assert bool([1 for _, _, _, scope, _ in questions if scope.get("second_book")]) is asks


def meaning(text):
    """The options of a question about what a heading names, in the order shown, or None for a question on a column."""
    options = list(json.loads(text)["questions"]["choice"]["criteria"])
    return options if "PARTY" in options else None


def ready(client, case, view):
    """The preview with the answered column adopted."""
    assert import_queue.settle(client.app, 10)
    decisions = [d for d in staged(client, case, view).raise_for_status().json()["decisions"] if d["status"] == "suggested"]
    assert decisions and {d["admission"] for d in decisions} == {"auto"}
    return _adopt(client, case, view, decisions)


@pytest.fixture
def answers(client, models, monkeypatch):
    def set_(more=None, *paths):
        models[1]["answer"] = lambda _role, text: ("PARTY" if meaning(text) else (more or {}).get(asked_column(text), "NONE"), 0.95)
        _calibrate(client, monkeypatch, import_party_proof.PATH, *paths)
    set_()
    return set_


@pytest.mark.parametrize("when", ["before the freeze", "before the write"])
def test_books_withdrawn_meanwhile_prove_nothing(client, make_case, answers, when):
    case = make_case()
    batches = [book(client, case, MADE, party) for party in (0, 1, 2)]
    view, _ = asked(client, case, MADE, ())
    if when == "before the write":
        view = ready(client, case, view).raise_for_status().json()
    else:
        assert import_queue.settle(client.app, 10)
        [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    client.delete(f"/api/batches/{batches[0]}", params={"case_id": case}).raise_for_status()
    if when == "before the freeze":
        assert _adopt(client, case, view, [decision]).status_code == 422
    else:
        job = complete(client, case, view, ready=True)
        assert job["stage"] != "done"
    assert db.q_raw("select count(*) n from flows where case_id=? and self_account=?", [case, OWN])[0]["n"] == 0


@pytest.mark.parametrize("cell", ["622200******0103", "80012345", "13800138000", "尾号0103", "备付金专户", ""])
def test_a_cell_that_is_no_whole_number_gives_its_row_no_account(client, make_case, answers, cell):
    case = make_case()
    view, questions = asked(client, case, MADE, (0, 1, 2), cell=lambda at, party: account(party) if party < 3 else cell)
    assert questions
    assert complete(client, case, ready(client, case, view).raise_for_status().json(), ready=True)["result"]["ok"] == len(MADE)
    booked = db.q_raw("select coalesce(payee_account,'') account,payee_name name from flows where case_id=? and self_account=?", [case, OWN])
    assert sorted((row["account"], row["name"]) for row in booked) == sorted(
        (account(party) if party < 3 else "", f"合成{party}") for _, party, _, _ in MADE)


def test_another_column_is_adopted_after_the_party(client, make_case, answers):
    """While the party's column is open it is a rival of the channel; afterwards the accepted rows still hold."""
    answers({"C11": "channel"}, "channel__whole_column")
    case = make_case()
    for party in (0, 1, 2):
        book(client, case, MADE, party)
    # A heading that says 账号 is no rival by rule; 号码 alone keeps the open column one.
    raw = table(MADE, heading="交易伙伴号码", more=lambda at, party: ("柜面", "网银")[at % 2]).decode().replace("备查号码", "柜台通道信息").encode()
    view = preview(client, case, raw, filename="own.csv")
    assert import_queue.settle(client.app, 10)
    first = [d for d in staged(client, case, view).raise_for_status().json()["decisions"] if d["admission"] == "auto"]
    assert [d["field"] for d in first] == ["counter_account"]
    view = ready(client, case, _adopt(client, case, view, first).raise_for_status().json()).raise_for_status().json()
    assert complete(client, case, view, ready=True)["result"]["ok"] == len(MADE)
    [booked] = db.q_raw("""select count(*) filter (coalesce(payee_account,'')<>'') named,count(*) filter (coalesce(channel,'')<>'') channels
        from flows where case_id=? and self_account=?""", [case, OWN])
    assert (booked["named"], booked["channels"]) == (len(MADE), len(MADE))


def test_a_book_that_adds_proof_meanwhile_does_not_stop_the_write(client, make_case, answers):
    case = make_case()
    view, _ = asked(client, case, MADE, (0, 1, 2))
    view = ready(client, case, view).raise_for_status().json()
    book(client, case, MADE, 3)
    assert complete(client, case, view, ready=True)["result"]["ok"] == len(MADE)


def test_an_offer_whose_books_are_gone_cannot_be_confirmed(client, make_case, models):
    models[1]["answer"] = lambda _role, text: ("PARTY" if meaning(text) else "NONE", 0.95)
    case = make_case()
    batches = [book(client, case, MADE, party) for party in (0, 1, 2)]
    view, _ = asked(client, case, MADE, ())
    assert import_queue.settle(client.app, 10)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    client.delete(f"/api/batches/{batches[0]}", params={"case_id": case}).raise_for_status()
    refused = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"], "confirmed_by_user": True}])
    assert refused.status_code == 422


@pytest.mark.parametrize("names,own", [
    (("合成同一户", "无", "未知"), "合成甲"), (("合成0", "合成1", "无"), "合成甲"), (("合成0", "待清算款项", "跨行转账过渡户"), "合成甲"),
    (("张小明", "ZHANG XIAOMING", "明小张"), "合成甲"), (("合成0", "合成1", "合成2"), "无")])
def test_words_that_name_nobody_and_two_spellings_of_one_person_are_no_people(client, make_case, models, names, own):
    case = make_case()
    for party in (0, 1, 2):
        book(client, case, MADE, party, name="", own=own)
    raw = table(MADE, named=lambda at, party: names[party] if party < 3 else f"合成{party}").decode().replace("合成甲", own).encode()
    view = preview(client, case, raw, filename="own.csv")
    questions, _ = import_queue.plan(case, view["import_id"], view)
    assert not [1 for _, _, _, scope, _ in questions if scope.get("second_book")]


@pytest.mark.parametrize("state", ["admitted", "entry gone"])
def test_the_user_confirming_an_admitted_choice_keeps_the_whole_number_rule(client, make_case, answers, monkeypatch, state):
    case = make_case()
    view, _ = asked(client, case, MADE, (0, 1, 2), cell=lambda at, party: account(party) if party < 3 else "80012345")
    assert import_queue.settle(client.app, 10)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert decision["admission"] == "auto"
    if state == "entry gone":
        monkeypatch.setattr(calibration, "ENTRIES", ())
    view = repreview(client, case, view, column_decisions=[
        {"receipt_id": decision["position"], "confirmed_by_user": True}]).raise_for_status().json()
    assert complete(client, case, view, ready=True)["result"]["ok"] == len(MADE)
    assert db.q_raw("select count(*) n from flows where case_id=? and payee_account='80012345'", [case])[0]["n"] == 0
    assert db.q_raw("select count(*) n from import_column_memory where field='counter_account'")[0]["n"] == 0


@pytest.mark.parametrize("cell", ["622200******0103", "80012345", ""])
def test_an_offer_the_user_confirms_reads_whole_numbers_only_and_is_not_remembered(client, make_case, models, cell):
    models[1]["answer"] = lambda _role, text: ("PARTY" if meaning(text) else "NONE", 0.95)
    case = make_case()
    view, questions = asked(client, case, MADE, (0, 1, 2), cell=lambda at, party: account(party) if party < 3 else cell)
    assert questions and import_queue.settle(client.app, 10)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert decision["admission"] == "confirm_required"
    view = repreview(client, case, view, column_decisions=[
        {"receipt_id": decision["position"], "confirmed_by_user": True}]).raise_for_status().json()
    assert complete(client, case, view, ready=True)["result"]["ok"] == len(MADE)
    booked = db.q_raw("select coalesce(payee_account,'') account,payee_name name from flows where case_id=? and self_account=?", [case, OWN])
    assert sorted((row["account"], row["name"]) for row in booked) == sorted(
        (account(party) if party < 3 else "", f"合成{party}") for _, party, _, _ in MADE)
    assert db.q_raw("select count(*) n from import_column_memory where field='counter_account'")[0]["n"] == 0


@pytest.mark.parametrize("one,other,offered", [
    (("PARTY", .95), ("PARTY", .95), True),
    # Below the gate the review decides, where both give the other party enough probability, D3-nano also far more
    # than a third party (ln 95/3 = 3.46, ln 92/5 = 2.91 against the line of 3.25).
    (("PARTY", .95), ("PARTY", .7), True), (("PARTY", .95), ("PARTY", .95, {"PARTY": .95, "THIRD": .03}), True),
    (("PARTY", .95), ("PARTY", .92, {"PARTY": .92, "THIRD": .05}), False), (("PARTY", .95), ("PARTY", .7, {"PARTY": .7, "THIRD": .01}), False),
    # Another meaning, from both or surely from one, and one that moves with the order.
    (("THIRD", .95), ("THIRD", .95), False), (("PARTY", .95), ("THIRD", .95), False), (("OWN", .95), ("THIRD", .95), False),
    (("FIRST", .95), ("PARTY", .95), False)])
def test_only_two_models_that_support_the_other_party_in_both_orders_offer_the_column(client, make_case, models, one, other, offered):
    def reply(role, text):
        choice, confidence, *stated = (one, other)[role]
        return ((meaning(text)[0] if choice == "FIRST" else choice), confidence, *stated) if meaning(text) else ("NONE", confidence)

    models[1]["answer"] = reply
    case = make_case()
    view, questions = asked(client, case, MADE, (0, 1, 2))
    assert questions and import_queue.settle(client.app, 10)
    decisions = staged(client, case, view).raise_for_status().json()["decisions"]
    assert [(d["field"], d["column"]) for d in decisions if d["status"] == "suggested"] == [("counter_account", 4)] * offered
    # The receipt proves both requests of an offer. A sure other meaning is not sent to a review.
    for decision in decisions:
        receipt = decision["agreement"]["first_readings"]
        assert receipt["first_formed"] == 1 and len({item["request_sha256"] for item in receipt["requests"]}) == 2
    # Each model was asked for this heading in both orders, and shown nothing else of the table.
    texts = [text for text in map(str, models[0]) if ASKED in text and "PARTY" in text]
    assert len(texts) == 4 and not any(OWN in text or "合成" in text for text in texts)


@pytest.mark.parametrize("one,other,apart", [
    ("李*", "李小明", False), ("李*明", "李小明", False), ("李*", "合成0", True), ("*小明", "李小明", False), ("*小明", "李小红", True),
    ("***", "李小明", False), ("", "李小明", False), ("合成有限公司", "合成有限公司北京分公司", False), ("李*", "*明", False), ("李*", "王*", True)])
def test_names_are_apart_only_where_what_a_mask_leaves_visible_differs(one, other, apart):
    assert import_party_proof.surely_apart(one, other) is import_party_proof.surely_apart(other, one) is apart


def test_a_column_that_would_change_what_a_row_already_states_keeps_out():
    """`party` lets the other party's account in where no accepted row stated one, and nothing else."""
    from datetime import datetime

    def plan(other, name="合成0", amount="1.00"):
        return {"rows": [{"_source_row": 1, "trade_time": datetime(2026, 3, 1), "amount": amount, "currency": "CNY", "payer_account": OWN,
                          "payee_account": other, "payer_name": "合成甲", "payee_name": name, "self_account": OWN, "self_name": "合成甲"}],
                "records": [{"record_no": 1, "disposition": "accepted", "member_path": "t", "source_row": 2}], "documents": []}
    before = import_assessed.base(plan(""))._asdict()
    assert import_assessed.keeps(before, plan("SYN-1"), set(), party={"t"})
    assert not import_assessed.keeps(before, plan("SYN-1"), set())
    assert not import_assessed.keeps(before, plan("SYN-1", name="合成9"), set(), party={"t"})
    assert not import_assessed.keeps(before, plan("SYN-1", amount="2.00"), set(), party={"t"})
    assert not import_assessed.keeps(import_assessed.base(plan("SYN-0"))._asdict(), plan("SYN-1"), set(), party={"t"})


@pytest.mark.parametrize("name,refused", [("某某公司", True), ("合成3有限公司", False), ("合*", False)])
def test_a_few_numbers_beside_two_names_refuse_the_column_only_where_a_proved_one_is_among_them(client, make_case, name, refused):
    """Parties 0 to 2 are proved; of the others, whose books are not in the case, one in 21 may stand beside two names."""
    made = payments(2, 2, 2, 2, *[1] * 18)
    at = next(n for n, (_, party, _, _) in enumerate(made) if party == 3)
    assert asked(client, make_case(), made, (0, 1, 2), named=lambda n, party: name if n == at else f"合成{party}")[1]
    books = asked(client, make_case("proved"), made, (0, 1, 2), named=lambda n, party: name.replace("3", "0") if n == 0 else f"合成{party}")[1]
    assert (books == {}) is refused


@pytest.mark.parametrize("kind", ["the party", "the channel"])
def test_a_waiting_row_is_given_its_direction_after_a_column_was_adopted(client, make_case, answers, kind):
    """The answer counts one more row, which is the user's doing and no change by the column."""
    answers({"C4": "channel"}, "channel__whole_column")
    case = make_case()
    for party in (0, 1, 2):
        book(client, case, MADE, party)
    raw = table(MADE, **({} if kind == "the party" else {"heading": "柜台通道信息", "cell": lambda at, party: ("柜面", "网银")[at % 2]}))
    lines = raw.decode().splitlines()
    lines[-1] = lines[-1].replace(",出,", ",,")
    view = ready(client, case, preview(client, case, ("\n".join(lines) + "\n").encode(), filename="own.csv")).raise_for_status().json()
    complete(client, case, view, ready=True)
    mine = lambda: db.q_raw("select count(*) n from flows where case_id=? and self_account=?", [case, OWN])[0]["n"]
    assert mine() == len(MADE) - 1
    [row] = db.q_raw("select source_row,member_path from import_records where case_id=? and source_id=? and disposition='unresolved'",
                     [case, view["import_id"]])
    answered = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/row-directions",
                           json={"rows": [{**row, "direction": "out"}]}).raise_for_status().json()
    assert not waited(db, answered["import_id"])["error_code"]
    assert mine() == len(MADE)


def test_a_confirmed_column_stays_the_users_when_a_later_column_is_taken(client, make_case, models):
    """The import is replaced by the same reading and one column more; the second books may be gone by then."""
    from test_import_column_apply import apply, finished
    models[1]["answer"] = lambda _role, text: ("PARTY" if meaning(text) else {"C11": "channel"}.get(asked_column(text), "NONE"), 0.95)
    case = make_case()
    batches = [book(client, case, MADE, party) for party in (0, 1, 2)]
    raw = table(MADE, more=lambda at, party: ("柜面", "网银")[at % 2]).decode().replace("备查号码", "柜台通道信息").encode()
    view = preview(client, case, raw, filename="own.csv")
    for field in ("counter_account", "channel"):
        assert import_queue.settle(client.app, 10)
        [decision] = [d for d in staged(client, case, view).raise_for_status().json()["decisions"]
                      if d["status"] == "suggested" and d["field"] == field]
        if field == "counter_account":
            view = repreview(client, case, view, column_decisions=[
                {"receipt_id": decision["position"], "confirmed_by_user": True}]).raise_for_status().json()
    complete(client, case, view, ready=True)
    client.delete(f"/api/batches/{batches[0]}", params={"case_id": case}).raise_for_status()
    taken = apply(client, case, view, {"receipt_id": decision["position"], "confirmed_by_user": True}).raise_for_status().json()
    assert finished(client, case, taken["import_id"])["stage"] == "done"
    [booked] = db.q_raw("""select count(*) filter (coalesce(payee_account,'')<>'') named,count(*) filter (coalesce(channel,'')<>'') channels
        from flows where case_id=? and self_account=?""", [case, OWN])
    assert (booked["named"], booked["channels"]) == (len(MADE), len(MADE))


@pytest.mark.parametrize("shape", ["a minus read as a repayment", "a flag the balances contradict"])
def test_a_row_that_counts_is_turned_after_a_column_was_adopted_and_back(client, make_case, answers, shape):
    """The answer turns a row the column's proof already held: the rest is judged as it was read then."""
    import test_row_direction_answer as rows
    if shape == "a minus read as a repayment":
        text = "\n".join((rows.HEAD, *(rows.line(day, "出", amount) for day, amount in ((1, "101.37"), (2, "233.58"), (3, "412.91"))),
                          *(rows.line(day, "进", amount) for day, amount in ((4, "-334.95"), (5, "-646.49"), (6, "-747.86")))))
        row, way = 5, "out"
    else:
        text, row, way = rows._marked_ledger().decode().strip(), 223, "in"
    lines = text.split("\n")
    column = len(lines[0].split(",")) + 1
    answers({f"C{column}": "channel"}, "channel__whole_column")
    case = make_case()
    data = "\n".join([lines[0] + ",柜台通道信息", *(f"{line},{('柜面', '网银')[n % 2]}" for n, line in enumerate(lines[1:]))]) + "\n"
    view = ready(client, case, preview(client, case, data.encode(), filename="own.csv")).raise_for_status().json()
    complete(client, case, view, ready=True)
    ways = lambda: {item["source_row"]: (item["way"], item["channel"]) for item in db.q_raw("""select l.source_row,f.channel,
        case when f.payer_account=f.self_account then 'out' else 'in' end way from flows f join flow_sources l
          on l.case_id=f.case_id and l.flow_id=f.id join import_source_operations o
          on o.case_id=l.case_id and o.source_id=l.source_id and o.active where f.case_id=?""", [case])}
    before = ways()
    member = view["table_summary"]["documents"][0]["member_path"]
    for direction in (way, None):
        asked = rows.ask(client, db, case, direction, row=row, member=member).raise_for_status().json()
        assert not waited(db, asked["import_id"])["error_code"]
        after = ways()
        assert [after[at][0] != before[at][0] for at in before].count(True) == (1 if direction else 0)
        assert {at: told[1] for at, told in after.items()} == {at: told[1] for at, told in before.items()}


def test_a_runtime_that_names_no_model_revision_still_gets_its_offer(client, make_case, models, monkeypatch):
    monkeypatch.setattr(calibration, "model_revision", lambda *_a, **_k: None)
    models[1]["answer"] = lambda _role, text: ("PARTY" if meaning(text) else "NONE", 0.95)
    case = make_case()
    view, _ = asked(client, case, MADE, (0, 1, 2))
    assert import_queue.settle(client.app, 30)
    assert [(item["field"], item["admission"]) for item in staged(client, case, view).raise_for_status().json()["decisions"]] == [
        ("counter_account", "confirm_required")]


@pytest.fixture(autouse=True)
def reviewer(monkeypatch):
    """The review model by its three answers: what it names after looking, and in each option order. In every test of
    this file, since no answer is given without it; it names the other party unless a test says otherwise."""
    from app.services.decisions import investigate, review
    said = {"look": "PARTY", "forward": "PARTY", "backward": "PARTY", "witness": True, "told": True, "unread": False, "stage": None, "seen": [], "answers": [],
            "cited": ("HEADING", "BOOKS"), "cards": [], "came_back": ()}

    def agent(_provider, decision, text, question, options, tools, schemas, binding, _active, **more):
        found = tools["column_profile"].run({**binding, "seen": ()}, {"column": 4})
        said["seen"].append({"text": text, "question": question, "options": dict(options), "tools": set(tools), "found": found.text,
                             "supplement": more["supplement"], "first": {tag: one.choice for tag, one in decision.first.items()}})
        if said["told"]:  # as the review gate tells a result it delivered
            more["trace"]("tool", tool="column_profile", result=found.text, summary={"finding_sha256": "0" * 64})
        said["cards"].append(more["verdict"])
        return investigate.AgentResult(said["look"], None if said["look"] else "investigation_unserved", 1, partial=(1, 1), terminal_matched=True,
                                       paths={f"review_{code}": 1 for code in said["came_back"]},
                                       witness_delivered=said["witness"] and more["witness"](found), unread=said["unread"],
                                       verdict=investigate.Verdict(tuple(said["cited"] if said["cited"] is not None else more["verdict"].requires["PARTY"]), ()))

    def choice(_provider, text, question, options, *, active=None):
        order = "forward" if next(iter(options)) == "PARTY" else "backward"
        said["answers"].append((order, text, question))
        if said["stage"]:  # the exchange broke off at this stage of the gateway
            _provider.last_review_stage = said["stage"]
            raise review._Unserved(review.failure_reason(_provider, RuntimeError()))
        return said[order]

    monkeypatch.setattr(investigate, "agent", agent)
    monkeypatch.setattr(review, "choice", choice)
    monkeypatch.setattr(review, "ready", lambda _provider: True)
    monkeypatch.setattr(review, "binding", lambda *_a, **_k: "probe")
    return said


UNSURE = (("PARTY", .6), ("PARTY", .5))


def _attempt(case):
    [row] = db.q_raw("select outcome,reason,counts_json from model_attempts where case_id=? and position like '%c4'", [case])
    return row["outcome"], row["reason"], json.loads(row["counts_json"])


@pytest.mark.parametrize("first,said,reason", [
    (UNSURE, {}, None),
    # Each of the three can take the yes away, and none can be made up for by the others.
    (UNSURE, {"look": "THIRD"}, "review_disagree"), (UNSURE, {"look": "OPEN"}, "review_abstained"),
    (UNSURE, {"forward": "THIRD"}, "review_disagree"), (UNSURE, {"backward": "OPEN"}, "review_abstained"),
    (UNSURE, {"backward": None}, "review_invalid"), (UNSURE, {"witness": False}, "review_evidence_missing"),
    (UNSURE, {"told": False}, "review_evidence_missing"),
    # A yes has to rest on the books and the heading, and on no line that does not speak for it or is not there.
    (UNSURE, {"cited": ()}, "review_citation_invalid"), (UNSURE, {"cited": ("HEADING",)}, "review_citation_invalid"),
    (UNSURE, {"cited": ("BOOKS",)}, "review_citation_invalid"), (UNSURE, {"cited": ("HEADING", "BOOKS", "COMPANION")}, "review_citation_invalid"),
    # The same for a first model that surely names somebody else: the review is not even asked.
    ((("PARTY", .95), ("THIRD", .8)), {}, "first_support_low"), ((("THIRD", .99), ("THIRD", .99)), {}, "first_abstained"),
    # And for one that gives the other party too little probability, whatever it chose.
    ((("PARTY", .6), ("PARTY", .5, {"PARTY": .85, "THIRD": .15})), {}, "first_support_low"),
    ((("PARTY", .6, {"PARTY": .25, "THIRD": .2}), ("PARTY", .5)), {}, "first_support_low"),
    # Enough probability for the other party, but another meaning named surely enough in both orders.
    ((("THIRD", .6, {"PARTY": .35, "THIRD": .6}), ("PARTY", .95)), {}, "first_names_other_meaning"),
])
def test_the_review_looks_and_then_answers_in_both_orders_and_offers_only_a_threefold_yes(
        client, make_case, models, reviewer, first, said, reason):
    models[1]["answer"] = lambda role, text: first[role] if meaning(text) else ("NONE", .95)
    reviewer.update(said)
    case = make_case()
    view, _ = asked(client, case, MADE, (0, 1, 2))
    assert import_queue.settle(client.app, 30)
    decisions = staged(client, case, view).raise_for_status().json()["decisions"]
    outcome, told, counts = _attempt(case)
    assert [(d["field"], d["admission"]) for d in decisions if d["status"] == "suggested"] == (
        [] if reason else [("counter_account", "confirm_required")])
    assert told == reason if reason else decisions[0]["agreement"]["reason"] == "review_vote_unmeasured"
    if (reason or "").startswith("first_"):
        assert not reviewer["seen"] and not reviewer["answers"]
        return
    [look] = reviewer["seen"]
    # It is asked what the heading names, with every heading and the tools, and told no count and no first answer.
    assert ASKED in look["text"] and set(look["options"]) == {"PARTY", "OWN", "THIRD", "NOT", "OPEN"}
    assert all(heading in look["supplement"] for heading in ("本方账号", "对方户名", "收付标志", "摘要", "第4列"))
    assert {"column_profile", "column_samples", "column_cell"} <= look["tools"]
    shown = "".join((look["text"], look["question"], look["supplement"], *(text for _, text, _ in reviewer["answers"])))
    assert "其他账本核对" not in shown and OWN not in shown and "合成甲" not in shown
    # The two answers are asked only where they can still make a yes.
    answered = reviewer["look"] == "PARTY" and reviewer["told"] and reason != "review_citation_invalid"
    assert [order for order, _, _ in reviewer["answers"]] == ["forward", "backward"] * answered
    assert all(look["found"] in text for _, text, _ in reviewer["answers"])
    # The program's lines stand in front of the look and of both answers, the same bytes.
    lines = "BOOKS 支持：能在本案另一本账里找到的付款，这一列写的都是那本账自己的账号。"
    assert all(lines in text and "COMPANION 无从核对" in text for text in (look["supplement"], *(text for _, text, _ in reviewer["answers"])))
    assert reviewer["cards"][0].requires == {"PARTY": ("HEADING", "BOOKS")}
    # What each of the three named stays with the attempt.
    named = {f"review_{part}_{reviewer[part].lower()}" for part in ("look", *(("forward", "backward") if answered else ()))
             if reviewer[part]}
    assert {name for name in counts if name.startswith(("review_look_", "review_forward_", "review_backward_"))} == named


def test_a_look_that_could_not_be_served_leaves_the_question_to_be_asked_again(client, make_case, models, reviewer):
    models[1]["answer"] = lambda role, text: UNSURE[role] if meaning(text) else ("NONE", .95)
    reviewer["look"] = None
    case = make_case()
    view, _ = asked(client, case, MADE, (0, 1, 2))
    import_queue.settle(client.app, 30)
    assert staged(client, case, view).raise_for_status().json()["decisions"] == []
    outcome, reason, _ = _attempt(case)
    assert (outcome, reason) == ("failed", "investigation_unserved") and not reviewer["answers"]


@pytest.mark.parametrize("threshold,measure,admission", [
    (None, "both_orders", "auto"), (None, "confidence", "confirm_required"),
    # A stated confidence is another measure than the same answer in both orders.
    (.8, "confidence", "confirm_required")])
def test_a_threefold_yes_enters_alone_only_where_the_units_reviews_were_measured(
        client, make_case, models, reviewer, monkeypatch, threshold, measure, admission):
    models[1]["answer"] = lambda role, text: UNSURE[role] if meaning(text) else ("NONE", .95)
    _calibrate(client, monkeypatch, import_party_proof.PATH)
    entries = tuple(entry._replace(review_threshold=threshold, review_measure=measure) for entry in calibration.ENTRIES)
    monkeypatch.setattr(calibration, "ENTRIES", entries)
    case = make_case()
    view, _ = asked(client, case, MADE, (0, 1, 2))
    assert import_queue.settle(client.app, 30)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert (decision["field"], decision["admission"]) == ("counter_account", admission)
    assert reason is None or decision["agreement"]["reason"] == reason


@pytest.mark.parametrize("came_back,admission,reason", [
    # Asked only to read first, the answer is its own. With a basis that was corrected or came later it is an offer.
    ("handed_back_read_first", "auto", None), ("handed_back_basis_unsupported", "confirm_required", "review_basis_offer_only"),
    ("basis_added", "confirm_required", "review_basis_offer_only")])
def test_a_yes_on_a_basis_that_was_corrected_is_offered_and_never_adopted_alone(
        client, make_case, models, reviewer, monkeypatch, came_back, admission, reason):
    models[1]["answer"] = lambda role, text: UNSURE[role] if meaning(text) else ("NONE", .95)
    _calibrate(client, monkeypatch, import_party_proof.PATH)
    monkeypatch.setattr(calibration, "ENTRIES", tuple(
        entry._replace(review_threshold=None, review_measure="both_orders") for entry in calibration.ENTRIES))
    reviewer["came_back"] = (came_back,)
    case = make_case()
    view, _ = asked(client, case, MADE, (0, 1, 2))
    assert import_queue.settle(client.app, 30)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert (decision["field"], decision["admission"]) == ("counter_account", admission)


def test_a_held_out_run_counts_such_a_yes_as_an_offer_only(client, make_case, models, reviewer, monkeypatch):
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    models[1]["answer"] = lambda role, text: UNSURE[role] if meaning(text) else ("NONE", .95)
    reviewer["came_back"] = ("basis_added",)
    case = make_case()
    asked(client, case, MADE, (0, 1, 2))
    assert import_queue.settle(client.app, 30)
    _, _, counts = _attempt(case)
    assert (counts["review_path_accepts"], counts["review_path_offer_only"]) == (0, 1)


SURE = (("PARTY", .99), ("PARTY", .99))
# At the unraised gate, but below what another computer would need.
NEAR = (("PARTY", .76), ("PARTY", .95))


@pytest.mark.parametrize("held_out,first,said,offered,ended,accepts", [
    # In the product a review is asked only where the first models leave the question open.
    (False, SURE, {}, True, None, None), (False, NEAR, {}, True, None, None),
    (False, NEAR, {"look": "THIRD"}, False, "review_disagree", None),
    (False, UNSURE, {"look": None}, False, "investigation_unserved", None),
    # In a held-out run also where they agree near the gate: their answer stands, and the review's is counted apart.
    (True, SURE, {}, True, None, None), (True, NEAR, {}, True, None, 1), (True, NEAR, {"look": "THIRD"}, True, None, 0),
    (True, NEAR, {"backward": None}, True, None, 0), (True, UNSURE, {"backward": None}, False, "review_invalid", 0),
    # A review that did not come to its end is asked again, whatever the first models said, and counts as nothing.
    (True, NEAR, {"look": None}, False, "investigation_unserved", None),
    (True, NEAR, {"look": "OPEN", "unread": True}, False, "investigation_tool_failed", None),
    # An answer the model got wrong is its answer. A host that failed on the way is none.
    (True, NEAR, {"stage": "proposal_unparseable"}, True, None, 0),
    *((held, first, {"stage": stage}, False, "investigation_unserved", None) for held, first in ((True, NEAR), (True, UNSURE), (False, UNSURE))
      for stage in ("host_terminal_invalid", "mcp_request_unregistered"))])
def test_the_review_paths_own_result_is_counted_only_where_it_came_to_its_end(
        client, make_case, models, reviewer, monkeypatch, held_out, first, said, offered, ended, accepts):
    monkeypatch.setattr(heading_meaning, "AGREEMENT_WRITES", True)  # the agreement path, as the form first had it
    monkeypatch.setattr(heading_meaning, "HELD_OUT", held_out)
    models[1]["answer"] = lambda role, text: first[role] if meaning(text) else ("NONE", .95)
    reviewer.update(said)
    case = make_case()
    view, _ = asked(client, case, MADE, (0, 1, 2))
    import_queue.settle(client.app, 30)
    decisions = staged(client, case, view).raise_for_status().json()["decisions"]
    assert [d["field"] for d in decisions if d["status"] == "suggested"] == ["counter_account"] * offered
    _, reason, counts = _attempt(case)
    assert (counts.get("review_path_accepts"), bool(reviewer["seen"])) == (accepts, first is not SURE)
    if ended:
        assert reason == ended
    # A 0 says why.
    assert [name for name in counts if name.startswith("review_path_") and name != "review_path_accepts"] == [
        "review_path_" + (ended or ("review_invalid" if "stage" in said or "backward" in said else "review_disagree"))] * (accepts == 0)


def test_a_second_book_withdrawn_while_the_review_runs_leaves_the_column_open(client, make_case, models, reviewer, monkeypatch):
    from app.services.decisions import review
    models[1]["answer"] = lambda role, text: UNSURE[role] if meaning(text) else ("NONE", .95)
    reviewer["cited"] = None  # what the lines of that look ask for: with a book gone they are others
    case, batches, choice = make_case(), [], review.choice
    for party in (0, 1, 2):
        batches.append(book(client, case, MADE, party))

    def withdrawing(*given, **more):
        if batches:
            client.delete(f"/api/batches/{batches.pop()}", params={"case_id": case}).raise_for_status()
        return choice(*given, **more)

    monkeypatch.setattr(review, "choice", withdrawing)
    view, _ = asked(client, case, MADE, ())
    assert import_queue.settle(client.app, 120)
    assert staged(client, case, view).raise_for_status().json()["decisions"] == []
    outcome, reason, counts = _attempt(case)
    assert (outcome, reason) == ("undecided", import_party_proof.FEW) and counts["review_look_party"] == 1


@pytest.mark.parametrize("held_out", [False, True])
@pytest.mark.parametrize("said,offered,reason", [({}, True, None), ({"look": "THIRD"}, False, "review_disagree"),
                                                  ({"look": None}, False, "investigation_unserved")])
def test_an_agreement_alone_is_no_answer_and_the_review_decides_it(
        client, make_case, models, reviewer, monkeypatch, held_out, said, offered, reason):
    assert heading_meaning.AGREEMENT_WRITES is False
    monkeypatch.setattr(heading_meaning, "HELD_OUT", held_out)
    models[1]["answer"] = lambda role, text: SURE[role] if meaning(text) else ("NONE", .95)
    reviewer.update(said)
    case = make_case()
    view, _ = asked(client, case, MADE, (0, 1, 2))
    assert import_queue.settle(client.app, 30)
    decisions = staged(client, case, view).raise_for_status().json()["decisions"]
    assert [d["field"] for d in decisions if d["status"] == "suggested"] == ["counter_account"] * offered
    _, told, counts = _attempt(case)
    # The review path's own count belongs to a held-out run.
    ended = held_out and reason != "investigation_unserved"
    assert counts.get("review_path_accepts") == (int(offered) if ended else None)
    assert len(reviewer["seen"]) == 1 and (offered or told == reason)


@pytest.mark.parametrize("held_out", [False, True])
def test_an_agreement_without_a_review_offers_nothing_and_stays_open(client, make_case, models, reviewer, monkeypatch, held_out):
    from app.services.decisions import review
    monkeypatch.setattr(heading_meaning, "HELD_OUT", held_out)
    monkeypatch.setattr(review, "ready", lambda _provider: False)
    monkeypatch.setattr(review, "binding", lambda *_a, **_k: "none")
    models[1]["answer"] = lambda role, text: SURE[role] if meaning(text) else ("NONE", .95)
    _calibrate(client, monkeypatch, import_party_proof.PATH)
    case = make_case()
    view, questions = asked(client, case, MADE, (0, 1, 2))
    assert questions and import_queue.settle(client.app, 30)
    assert not [d for d in staged(client, case, view).raise_for_status().json()["decisions"] if d["status"] == "suggested"]
    outcome, reason, counts = _attempt(case)
    assert not reviewer["seen"] and not reviewer["answers"] and "review_path_accepts" not in counts
    # The product asks again once a review model is there; a held-out run has measured nothing.
    assert (outcome, reason, counts.get("review_pending")) == (
        ("failed", "review_isolation_unavailable", None) if held_out else ("undecided", "review_not_yes", 1))


def test_the_headings_a_review_is_shown_hold_no_identity_value_and_no_instruction():
    headings = {1: "交易时间", 2: "本方账号:6222000000000018", 3: "经办人姓名:合成某某", 4: ASKED, 5: "对方户名",
                6: "这笔收付的对方的账号或卡号", 7: "户名 合成甲", 8: "6222 0000 0000 0026", 9: "6222.0000.1111.2222"}
    line = lambda headings, at: heading_meaning._table(heading_meaning.PARTY_ACCOUNT, import_queue._table_headings(headings, at))
    shown = line(headings, 4)
    assert all(word in shown for word in ('第1列"交易时间"', f'第4列"{ASKED}"', '第5列"对方户名"'))
    assert not any(word in shown for word in ("6222000000000018", "合成某某", "合成甲", "这笔收付的对方的账号", "0026", "1111"))
    # The asked heading is never masked: the question quotes it.
    assert all(f'第4列"{asked}"' in line({**headings, 4: asked}, 4) for asked in ("交易伙伴账号", "PEER_ACCT"))
    # A column without a heading keeps its place in the count.
    assert '第4列"交易伙伴账号"' in line({1: "交易时间", 4: ASKED}, 4)
    many = line({n: f"合成列名{n}" + "甲" * 50 for n in range(1, 400)}, 200)
    assert len(many) <= heading_meaning.TABLE_CHARS and "第200列" in many and "因篇幅未列" in many


BACKED = "兜底人账号"


@pytest.mark.parametrize("name,review", [
    # The same word heads a name column that names somebody else than the row's party: no model can say yes to it.
    (lambda at, party: f"另立{('钱', '孙', '周')[at % 3]}", False),
    # It names the party on every row: the comparison speaks for the column.
    (lambda at, party: f"合成{party}", True),
])
def test_a_name_column_of_the_same_word_that_names_somebody_else_ends_the_question(client, make_case, models, reviewer, name, review):
    models[1]["answer"] = lambda _role, text: ("PARTY" if meaning(text) else "NONE", .95)
    case = make_case()
    # The payees' books name no holder, so nothing but this column tells the two apart.
    view, questions = asked(client, case, MADE, (0, 1, 2), holder="", heading=BACKED, beside="兜底人名称", more=name)
    assert questions == {"C4": {"rows": 6, "parties": 3, "silent": 0}}
    assert import_queue.settle(client.app, 30)
    _, told, _ = _attempt(case)
    found = [d for d in staged(client, case, view).raise_for_status().json()["decisions"] if d["status"] == "suggested" and d["column"] == 4]
    assert bool(reviewer["seen"]) == review and bool(found) == review
    if review:
        assert "COMPANION 支持" in reviewer["seen"][0]["supplement"]
    else:
        assert told == "review_evidence_against"


ALL = (0, 1, 2, 3, 4)
SPLIT, AGREED = (("PARTY", .95), ("THIRD", .8)), (("THIRD", .95), ("THIRD", .95))
NEARLY = (("PARTY", .99), ("PARTY", .94, {"PARTY": .94, "THIRD": .055}))


@pytest.mark.parametrize("books,holder,judges,look,asks,reason", [
    # Every account belongs, by the case's own books, to the person its row names: the review is asked although the
    # judges stopped the question.
    (ALL, None, SPLIT, "PARTY", True, None),
    # It still has to say yes, and the heading may still speak for somebody else.
    (ALL, None, SPLIT, "THIRD", True, "review_disagree"),
    # What both judges surely call something else is never proposed; what the review found stays with the attempt.
    (ALL, None, AGREED, "PARTY", True, "first_agree_other_meaning"),
    # Both name the party's account and one gives somebody else a little too much: nobody is against it.
    (ALL, None, NEARLY, "PARTY", True, None),
    # Where the books name no holder nothing carries the column without the judges, and they stop it as before.
    (ALL, "", SPLIT, "PARTY", False, "first_support_low"), (ALL, "", AGREED, "PARTY", False, "first_abstained"),
    # The same where two payees have no book: what stands in their rows is not checked.
    ((0, 1, 2), None, SPLIT, "PARTY", False, "first_support_low"),
])
def test_the_review_recovers_what_the_judges_lost_only_where_the_books_check_every_row(
        client, make_case, models, reviewer, monkeypatch, books, holder, judges, look, asks, reason):
    models[1]["answer"] = lambda role, text: judges[role] if meaning(text) else ("NONE", .95)
    reviewer["look"] = look
    _calibrate(client, monkeypatch, import_party_proof.PATH)
    case = make_case()
    view, _ = asked(client, case, MADE, books, holder=holder)
    assert import_queue.settle(client.app, 30)
    found = [d for d in staged(client, case, view).raise_for_status().json()["decisions"] if d["status"] == "suggested"]
    # An offer, also under a measured unit: the judges did not support it.
    assert [(d["field"], d["admission"]) for d in found] == [("counter_account", "confirm_required")] * (reason is None)
    assert bool(reviewer["seen"]) == asks
    _, told, counts = _attempt(case)
    assert counts.get("review_recovered", 0) == asks and told == reason
    if asks:
        assert counts[f"review_look_{look.lower()}"] == 1 and counts["rows_unchecked"] == 0


@pytest.mark.parametrize("judges,offered", [(AGREED, False), (SPLIT, False), (UNSURE, True)])
def test_an_insureds_column_is_not_recovered_where_only_some_payees_are_the_insured(client, make_case, models, reviewer, judges, offered):
    """Three payees are insured themselves, and their books prove those rows. Two are paid for somebody else, whose
    account stands beside their name, and no book of the case shows it."""
    models[1]["answer"] = lambda role, text: judges[role] if meaning(text) else ("NONE", .95)
    case = make_case()
    view, questions = asked(client, case, MADE, (0, 1, 2), heading="被保险人账号", cell=lambda _at, party: account(party if party < 3 else party + 50))
    assert questions and import_queue.settle(client.app, 30)
    found = [d["admission"] for d in staged(client, case, view).raise_for_status().json()["decisions"] if d["status"] == "suggested" and d["column"] == 4]
    # Judges who read the heading as the party's own still need the review, which is told how many rows are unchecked.
    assert found == ["confirm_required"] * offered and bool(reviewer["seen"]) == offered
    if offered:
        assert "另有6行的付款在本案没有第二本账" in reviewer["seen"][0]["supplement"] and _attempt(case)[2]["rows_unchecked"] == 6
