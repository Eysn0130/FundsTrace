"""The other party's account under a heading no rule knows, told by payments that stand in a second book of the case.

Synthetic originals and calibration entries that exist only inside these tests."""
import pytest

from app import db
from app.services.decisions import import_assessed, import_party_proof, import_queue
from test_automatic_table_import import preview
from test_decisions_import_queue import asked_column, models, staged  # noqa: F401
from test_folder_evidence import complete
from test_import_assessed_fields import _adopt, _calibrate

HEAD = "交易时间,本方账号,本方户名,{},对方户名,收付标志,交易金额,币种,交易流水号,摘要{}\n"
OWN, ASKED = "6222000000000018", "资金去向号码"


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


def book(client, case, made, party, *, name=None):
    """The party's own statement, which writes the same payments as money in."""
    rows = [f"{at},{account(to)},{name or f'合成{to}'},{OWN},合成甲,进,{amount},CNY,{number},转账\n" for at, to, amount, number in made if to == party]
    complete(client, case, preview(client, case, (HEAD.format("对方账号", "") + "".join(rows)).encode(), filename=f"book{party}.csv"), ready=True)


def table(made, cell=lambda at, party: account(party), *, heading=ASKED, named=lambda at, party: f"合成{party}", more=None):
    rows = [f"{at},{OWN},合成甲,{cell(n, to)},{named(n, to)},出,{amount},CNY,{number},转账{',' + more(n, to) if more else ''}\n"
            for n, (at, to, amount, number) in enumerate(made)]
    return (HEAD.format(heading, ",备查号码" if more else "") + "".join(rows)).encode()


def asked(client, case, made, books, **options):
    """The preview and the columns asked for the other party's account."""
    for party in books:
        book(client, case, made, party)
    view = preview(client, case, table(made, **options), filename="own.csv")
    questions, _ = import_queue.plan(case, view["import_id"], view)
    return view, {key[2]: scope["second_book"] for _, key, _, scope, _ in questions if "counter_account" in scope["fields"]}


MADE = payments(2, 2, 2, 3, 3)


def test_the_question_is_asked_where_four_payments_of_three_parties_prove_it_and_the_answer_names_the_party(
        client, make_case, models, monkeypatch):
    seen, rule = models
    rule["answer"] = lambda _role, text: ("counter_account" if asked_column(text) == "C4" else "NONE", 0.95)
    _calibrate(client, monkeypatch, import_party_proof.PATH)
    case = make_case()
    view, questions = asked(client, case, MADE, (0, 1, 2))
    assert questions == {"C4": {"rows": 6, "parties": 3}} and view["table_summary"]["accepted"] == len(MADE)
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
    rule["answer"] = lambda _role, text: ("counter_account" if asked_column(text) == "C4" else "NONE", 0.95)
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
], ids=["no book", "two parties", "two parties, four rows", "own guarantors", "one guarantor", "collecting", "own number", "masked", "rival"])
def test_what_the_second_books_do_not_prove_is_not_asked(client, make_case, books, options):
    assert asked(client, make_case(), MADE, books, **options)[1] == {}


@pytest.mark.parametrize("heading,speaks", [
    ("资金去向号码", True), ("交易伙伴账号", True), ("PEER_ACCT", True), ("字段7", False), ("账号二", False), ("A", False), ("", False),
    ("担保人账号", False), ("代收账号", False), ("子账户号码", False), ("手续费账号", False), ("原账号", False), ("本方备用账号", False)])
def test_a_heading_that_says_nothing_or_names_another_holder_is_never_asked(heading, speaks):
    assert import_party_proof.heading_speaks(heading) is speaks


def test_a_column_that_agrees_with_one_party_too_few_is_refused_when_the_answer_is_in(client, make_case, models, monkeypatch):
    """The books are counted again when the answer is adopted: one that was withdrawn meanwhile proves nothing."""
    _, rule = models
    rule["answer"] = lambda _role, text: ("counter_account" if asked_column(text) == "C4" else "NONE", 0.95)
    _calibrate(client, monkeypatch, import_party_proof.PATH)
    case = make_case()
    view, _ = asked(client, case, MADE, (0, 1, 2))
    assert import_queue.settle(client.app, 10)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    monkeypatch.setattr(import_party_proof, "LEAST_PARTIES", 4)
    assert _adopt(client, case, view, [decision]).status_code == 422


def test_a_column_that_would_change_what_a_row_already_states_keeps_out():
    """`party` lets the other party's account in where no accepted row stated one, and nothing else."""
    from datetime import datetime

    def plan(other, name="合成0", amount="1.00"):
        return {"rows": [{"_source_row": 1, "trade_time": datetime(2026, 3, 1), "amount": amount, "currency": "CNY", "payer_account": OWN,
                          "payee_account": other, "payer_name": "合成甲", "payee_name": name, "self_account": OWN, "self_name": "合成甲"}],
                "records": [{"record_no": 1, "disposition": "accepted", "member_path": "t", "source_row": 2}], "documents": []}
    before = import_assessed.base(plan(""))._asdict()
    assert import_assessed.keeps(before, plan("SYN-1"), set(), party=True)
    assert not import_assessed.keeps(before, plan("SYN-1"), set())
    assert not import_assessed.keeps(before, plan("SYN-1", name="合成9"), set(), party=True)
    assert not import_assessed.keeps(before, plan("SYN-1", amount="2.00"), set(), party=True)
    assert not import_assessed.keeps(import_assessed.base(plan("SYN-0"))._asdict(), plan("SYN-1"), set(), party=True)


@pytest.mark.parametrize("name,refused", [("某某公司", True), ("合成3有限公司", False), ("合*", False)])
def test_a_few_numbers_beside_two_names_refuse_the_column_only_where_a_proved_one_is_among_them(client, make_case, name, refused):
    """Parties 0 to 2 are proved; of the others, whose books are not in the case, one in 21 may stand beside two names."""
    made = payments(2, 2, 2, 2, *[1] * 18)
    at = next(n for n, (_, party, _, _) in enumerate(made) if party == 3)
    assert asked(client, make_case(), made, (0, 1, 2), named=lambda n, party: name if n == at else f"合成{party}")[1]
    books = asked(client, make_case("proved"), made, (0, 1, 2), named=lambda n, party: name.replace("3", "0") if n == 0 else f"合成{party}")[1]
    assert (books == {}) is refused
