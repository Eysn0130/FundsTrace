"""An open row holds back the ranges of the accounts whose money it could change, and of no other.

Each test begins with a range that is there, adds rows the import keeps out of the ledger, and expects by what those
rows write of themselves whether the range of A still is."""
from datetime import datetime
import io
import json

import pytest

from app import analysis_snapshot, balance_chain, db, ledger_navigation, principal_ledger, table_amount_sign
from app.services import trace_group_evidence
import test_feedback_import_api as archives
from test_automatic_table_import import preview
from test_feedback_import_api import complete
from test_proven_destinations import A, B, C, D, E, NAMES, imported, rows_by, statement
from test_trace_retained_balance import CARD, _carded
from test_trace_route import ledger

HELD, CANCELLED = "unresolved_source_records", "cancellation_availability_not_established"
UNBOOKED, MASKED = "6222000099990009", "6222********0009"
# D's own ledger, so that its number is that of another account of the case.
_BOOK = statement(D, ("2025-01-02 09:00:00", E, "出", "9.00"))


@pytest.fixture(autouse=True)
def names(monkeypatch):
    for number in (CARD, UNBOOKED, MASKED, "", "-", "6222********0001", "尾号0001", A + "CNY0", "本人账户"):
        monkeypatch.setitem(NAMES, number, "")


def _with(content, heading, values):
    lines = content.decode().splitlines()
    return "".join(f"{line},{value}\n" for line, value in zip(lines, [heading, *values], strict=True)).encode()


def _own(own, peer):
    return _with(statement(own, ("2026-05-19 09:00:00", peer, "进", "100.00"), ("2026-05-19 10:00:00", C, "出", "60.00")),
                 "交易后账面余额", ["100.00", "40.00"])


def _open(own, peer, *, side="?", amount="3.00", currency="CNY", clock="2026-05-19 09:30:00", balance=""):
    """One row the import cannot post, for its direction or its amount cannot be read."""
    content = statement(own, (clock, peer, side, amount)).replace(b",CNY,", f",{currency},".encode())
    return content if balance is None else _with(content, "余额", [balance])


def _range(cid, account=A):
    ids = [row["id"] for row in db.q_raw("""select id from flows where case_id=? and self_account=? and currency='CNY'
        and trade_time>='2026-05-19' order by trade_time""", [cid, account])][:2]
    rows = sorted(db.q("select * from effective_flows where case_id=? and id in (select unnest(?::bigint[]))", [cid, ids]),
                  key=lambda row: row["trade_time"])
    return trace_group_evidence.evidence(account, rows[:1], rows[1:], trace_group_evidence.prepare(cid, account, rows))


def _started(client, make_case, *books):
    cid = make_case("SYN open rows")
    imported(client, cid, _own(A, B), "a.csv")
    for place, content in enumerate(books):
        imported(client, cid, content, f"book{place}.csv")
    assert _range(cid)["conditional_group_share"] == {"min": "60.00", "max": "60.00"}
    return cid


def _add(client, cid, content, disposition="unresolved"):
    batch = imported(client, cid, content, "open.csv")["result"]["batch_id"]
    assert db.q_raw("select count(*) n from import_records where case_id=? and disposition=?", [cid, disposition])[0]["n"]
    return batch


def _edit(cid, statement, params):
    """The journal changed by hand, and as every write to a case it moves the revision."""
    db.x(statement, params)
    analysis_snapshot.invalidate(cid, refresh_source_index=False)


def _held(cid, reason=HELD):
    found = _range(cid)
    assert (found["conditional_group_share"] is None) is (reason in found["reasons"])
    return found["conditional_group_share"] is None


_GOLD = "the account in grams of gold"
# (its own account, its other end, what it writes besides), and whether A's range must go.
_TABLE = {
    "own row of the account": (A, C, {}, True),
    "own row, years away": (A, C, {"clock": "2020-05-19 09:30:00"}, True),
    "own row, its amount unread": (A, C, {"side": "出", "amount": "约三元"}, True),
    "another ledger, another party": (D, E, {}, False),
    "another ledger, no party": (D, "", {}, False),
    "another ledger, a dash for the party": (D, "-", {}, False),
    "another ledger, its amount unread": (D, E, {"side": "出", "amount": "约三元"}, False),
    "another ledger that names the account": (D, A, {}, True),
    "another ledger, a masked party that may be the account": (D, "6222********0001", {}, True),
    "another ledger, a masked party that is not": (D, MASKED, {}, False),
    "another ledger, the last digits of the account": (D, "尾号0001", {}, True),
    "another ledger, the account's number with more beside it": (D, A + "CNY0", {}, True),
    "another ledger, words for the party": (D, "本人账户", {}, True),
    "own number of no ledger, the last digits of the account": ("尾号0001", E, {}, True),
    "no own number": ("", E, {}, True),
    "no number at all": ("", "", {}, True),
    "own number hidden": (MASKED, E, {}, True),
    "own number of no ledger here": (UNBOOKED, E, {}, True),
    "the account in dollars": (A, C, {"currency": "USD"}, False),
    _GOLD: (A, C, {"currency": "GLD", "side": "出", "amount": "1.234", "balance": "9.1"}, False),
    "the account in what may be any currency": (A, C, {"currency": "本外币", "side": "出", "amount": "1.234"}, True),
    "the account in a code nobody can read": (A, C, {"currency": "01", "side": "出", "amount": "1.234"}, True),
    "the account, no currency written": (A, C, {"currency": ""}, True),
    "no own number, in dollars": ("", E, {"currency": "USD"}, False),
    # The journal keeps gold as the currency only of a row that reads whole but for the grams.
    "the account in gold, no balance printed": (A, C, {"currency": "GLD", "side": "出", "amount": "1.234"}, True),
    "own row, no balance column": (A, C, {"balance": None}, True),
    "another ledger, no balance column": (D, E, {"balance": None}, False),
    "the account in dollars, no balance column": (A, C, {"currency": "USD", "balance": None}, False),
}


@pytest.mark.parametrize("group", ["a balance column", "no balance column", "no readable time"])
def test_an_open_row_holds_back_only_what_it_could_change(client, make_case, group):
    """All in one file, asked one at a time: the others are set to a class that moves no money."""
    cid = _started(client, make_case, _BOOK)
    # A row that waits for its time alone keeps both ends, its way and its amount.
    timeless = {"side": "出", "clock": "约九点"} if group == "no readable time" else {}
    lines = [(name, _open(own, peer, **{**written, **timeless}).splitlines(), held)
             # Nor does the journal then keep gold as the currency.
             for name, (own, peer, written, held) in {**_TABLE, **({_GOLD: (*_TABLE[_GOLD][:3], True)} if timeless else {})}.items()
             if (written.get("balance", "") is None) is (group == "no balance column")]
    batch = _add(client, cid, b"\n".join([lines[0][1][0], *(row for _, (_, row), _ in lines)]) + b"\n")
    rows = db.q_raw("select source_id,record_no,disposition from import_records where case_id=? and source_id=(select source_id "
                    "from import_source_operations where case_id=? and batch_id=?) order by source_row", [cid, cid, batch])
    assert [row["disposition"] for row in rows] == ["unresolved"] * len(lines)
    assert _held(cid)
    _edit(cid, "update import_records set disposition='non_monetary' where case_id=? and disposition='unresolved'", [cid])
    assert not _held(cid)
    wrong = {}
    for (name, _, held), row in zip(lines, rows, strict=True):
        _edit(cid, "update import_records set disposition='unresolved' where source_id=? and record_no=?", [row["source_id"], row["record_no"]])
        if _held(cid) is not held:
            wrong[name] = held
        _edit(cid, "update import_records set disposition='non_monetary' where source_id=? and record_no=?", [row["source_id"], row["record_no"]])
    assert not wrong


@pytest.mark.parametrize("peer", [E, A])
def test_cells_read_again_in_place_are_asked_again(client, make_case, tmp_path, peer):
    """An upgrade that reads a file alike writes its identity cells anew; only where they say something else has the case changed."""
    from app.services import upgrade_reread
    cid = _started(client, make_case, _BOOK)
    _add(client, cid, _open(D, E))
    assert not _held(cid)
    before = analysis_snapshot.revision(cid)
    cells = tmp_path / "cells.parquet"
    columns = ",".join(f"replace(account_value,'{E}','{peer}') account_value" if name == "account_value" else name
                       for name in upgrade_reread._IDENTITY_COLUMNS)
    db.con().execute(f"""copy (select source_id,{columns} from import_identity_cells where case_id={cid} and source_id in
        (select source_id from import_records where case_id={cid} and disposition='unresolved')) to '{cells}' (format parquet)""")
    with db.transaction():
        upgrade_reread._mark_read(cid, [], (), cells)
    assert _held(cid) is (peer == A)
    assert (analysis_snapshot.revision(cid) == before) is (peer == E)


def test_a_card_of_the_account_is_the_account(client, make_case):
    """Paid out of another ledger to a card that is not the account's, then to one the case knows as its own."""
    cid = _started(client, make_case, _BOOK)
    _add(client, cid, _open(D, CARD))
    assert not _held(cid)
    imported(client, cid, _carded(statement(A, ("2025-01-02 09:00:00", E, "出", "9.00"))), "card.csv")
    assert _held(cid)


def test_the_numbers_of_all_accounts_read_together_are_those_read_one_by_one(client, make_case):
    cid = make_case("SYN numbers together")
    imported(client, cid, _carded(statement(A, ("2025-01-02 09:00:00", E, "出", "9.00"))), "card.csv")
    imported(client, cid, _own(D, CARD), "d.csv")
    accounts = ledger_navigation._own_accounts(cid)
    together = ledger_navigation.known_numbers(cid, accounts)
    assert CARD in together[A] and {A, D} <= {*accounts}
    assert together == {account: ledger_navigation.known_numbers(cid, [account])[account] for account in accounts}


def test_a_number_in_another_column_counts_no_more_than_on_a_posted_row(client, make_case):
    """The party is what the party's column says; a payment another ledger books with it blank holds back nothing either."""
    cid = _started(client, make_case, _BOOK)
    imported(client, cid, _open(D, "", side="出").replace("转账".encode(), f"转入{A}".encode()), "posted.csv")
    assert not _held(cid)
    _add(client, cid, _open(D, "", amount="4.00").replace("转账".encode(), f"转入{A}".encode()))
    assert not _held(cid)


def test_a_table_that_keeps_no_other_end_may_be_of_anyone(client, make_case):
    """Nothing in it says that the other end is not the account."""
    cid = _started(client, make_case, _BOOK)
    lines = [line.split(",") for line in _open(D, E, balance=None).decode().splitlines()]
    _add(client, cid, ("\n".join(",".join(line[:3] + line[5:]) for line in lines) + "\n").encode())
    assert _held(cid)


@pytest.mark.parametrize("first", ["book", "open row"])
def test_the_book_a_row_names_frees_the_others_whenever_it_comes(client, make_case, first):
    cid = _started(client, make_case)
    files = [(_BOOK, "book.csv"), (_open(D, E), "open.csv")]
    batches = [imported(client, cid, content, name)["result"]["batch_id"] for content, name in (files if first == "book" else files[::-1])]
    assert not _held(cid)
    client.delete(f"/api/batches/{batches[first != 'book']}", params={"case_id": cid}).raise_for_status()
    assert _held(cid)


def test_a_second_party_column_counts_as_on_a_posted_row(client, make_case):
    """The journal keeps nothing of what an open row writes in it: it may be the account."""
    cid = _started(client, make_case, _BOOK)

    def beside(value, **written):
        first, line = _open(D, "", balance=None, **written).decode().splitlines()
        return f"{first},收款卡号\n{line},{value}\n".encode()
    batch = imported(client, cid, beside(A, side="出"), "posted.csv")["result"]["batch_id"]
    assert _range(cid)["reasons"] == ["other_ledger_movement"]
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert not _held(cid)
    batch = _add(client, cid, beside(A, amount="4.00"))
    assert _held(cid)
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    # Under a second heading further down, where the first has no such column.
    first, line = beside("").decode().splitlines()
    above = [first.replace("收款卡号", "备注"), line.replace("2026-05-19", "2025-03-01").replace("?", "出")]
    view = preview(client, cid, "\n".join([*above, *beside(A, amount="4.00").decode().splitlines(), ""]).encode(), "two.csv")
    assert complete(client, cid, view)["stage"] == "done"
    assert [row["disposition"] for row in db.q_raw("select disposition from import_records where source_id=? order by source_row",
                                                   [view["import_id"]])] == ["imported", "non_transaction", "unresolved"]
    assert _held(cid)


def test_an_enclosed_table_without_postings_holds_back_nothing(client, make_case):
    from openpyxl import Workbook
    from test_trace_ledger_end import _load
    cid = _started(client, make_case)
    for note, held in ((["本次查询结果仅供参考"], False), (["1", C, "90.00"], True)):
        book, stream = Workbook(), io.BytesIO()
        for line in _BOOK.decode().splitlines():
            book.active.append(line.split(","))
        other = book.create_sheet("附表")
        for line in [["编号", "对方", "本次数额"], note] if held else [note, ["第 1 页"]]:
            other.append(line)
        book.save(stream)
        _load(client, cid, stream.getvalue(), f"b{held}.xlsx")
        assert db.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'", [cid])[0]["n"]
        assert _held(cid) is held


def test_the_range_names_the_open_rows_of_its_account_in_another_currency(client, make_case):
    cid = _started(client, make_case, _BOOK)
    _add(client, cid, _open(A, C, currency="USD") + _open(D, E).split(b"\n", 1)[1] + _open(D, E, currency="USD").split(b"\n", 1)[1])
    found = _range(cid)
    assert found["conditional_group_share"] == {"min": "60.00", "max": "60.00"} and found["open_rows_beside"] == 1
    assert "本账户另有 1 条其他币种的来源记录待核" in found["judgment"]
    asked = cid, A, "CNY", datetime(2026, 5, 19), datetime(2026, 5, 20)
    assert principal_ledger.limitations(principal_ledger.read(*asked))[-1] == "open_rows_of_another_currency"
    # They are open still, and hold back the ledger that is theirs.
    assert db.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'", [cid]) == [{"n": 3}]
    assert principal_ledger.read(cid, A, "USD", *asked[3:])["reasons"] == ["no_own_ledger_entries", HELD]


def test_a_posted_row_in_gold_is_none_of_the_yuan_ledger(client, make_case):
    cid = _started(client, make_case)
    imported(client, cid, _open(A, C, side="出", currency="GLD"), "gold.csv")
    assert db.q_raw("select count(*) n from flows where case_id=? and currency='GLD'", [cid]) == [{"n": 1}]
    assert not _held(cid)
    imported(client, cid, _open(A, C, side="出", currency="本外币", clock="2026-05-19 09:40:00"), "unread.csv")
    assert _range(cid)["conditional_group_share"] is None


@pytest.mark.parametrize("currency", ["GLD", "XAU", "Q7"])
def test_an_account_with_rows_in_gold_alone_holds_back_no_yuan(client, make_case, currency):
    """Gold and any other unit count under their own code, in a fixed bank layout too (2027-01-02): none of it is yuan."""
    cid = _started(client, make_case)
    rows = [archives.transaction(**{"交易卡号": UNBOOKED, "交易币种": currency, "交易流水号": f"SYN-G{place}",
                                    "交易时间": f"2026-05-19 09:3{place}:00"}) for place in range(2)]
    complete(client, cid, archives.preview(client, cid, archives.archive(rows)))
    assert db.q_raw("select count(*) n from flows where case_id=? and currency=?", [cid, currency]) == [{"n": 2}]
    assert not db.q_raw("select 1 from import_records where case_id=? and disposition='unresolved'", [cid])
    assert not _held(cid)


def test_gold_is_read_only_where_nothing_beside_it_writes_another_currency():
    def printed(*currencies, flag="出"):
        cells = [{"role": "flag", "raw": flag}, *({"role": "currency", "raw": raw} for raw in currencies)]
        return ledger_navigation._printed_metal(table_amount_sign.question({"cny", "other"}, cells, "", field="currency"))
    assert printed("GLD") == printed("gld ", "") == "GLD"
    assert printed("GLD", "CNY") is printed("GLD", "XAU") is printed("GLD", "01") is printed("GLD", flag="出-美元") is None
    assert printed("USD") is printed("01") is printed() is ledger_navigation._printed_metal(None) is None


@pytest.mark.parametrize("status", [404, 503], ids=["gone", "not readable for now"])
def test_an_original_that_is_gone_says_nothing_of_its_rows(client, make_case, monkeypatch, status):
    from app.services import imports
    from app.services.cases import ServiceError
    cid = _started(client, make_case, _BOOK)
    _add(client, cid, _open(D, E))
    assert not _held(cid)

    def gone(*_):
        raise ServiceError(status, "source", "")
    with monkeypatch.context() as patched:
        patched.setattr(imports, "_source_session", gone)
        assert _held(cid)
    assert not _held(cid)


_PAIRS = {
    "own": ({"account": A}, True), "of another ledger": ({"account": D}, False), "of no ledger here": ({"account": UNBOOKED}, True),
    "no account": ({"account": None}, True), "nothing kept": (None, True), "own, in dollars": ({"account": A, "currency": "USD"}, False),
    "own, currency unread": ({"account": A, "currency": "01"}, True)}


def test_a_payment_and_what_cancelled_it_hold_back_the_account_they_are_booked_in(client, make_case):
    """The import keeps such a pair in the journal alone. What it kept of the account is set here by hand."""
    cid = _started(client, make_case, _BOOK)
    _add(client, cid, _open(D, E))
    for name, (facts, held) in _PAIRS.items():
        if facts:
            facts = {"currency": "CNY", **facts, "account": facts["account"] and balance_chain.account_key(facts["account"])}
        _edit(cid, """update import_records set disposition='cancelled',reason_code='matched_cancellation',details_json=? where case_id=?
            and disposition in ('unresolved','cancelled')""", [json.dumps({balance_chain.PENDING_FIELD: json.dumps(facts)} if facts else {}), cid])
        assert _held(cid, CANCELLED) is held, name


@pytest.mark.parametrize("pair,own", [(False, E), (True, E), (True, "wxid_syn_e")],
                         ids=["an open row years away", "a cancelled pair", "a cancelled pair under no number"])
def test_a_traced_step_follows_the_book_that_frees_it(client, make_case, monkeypatch, pair, own):
    """The step is decided anew with the import and the withdrawal, not only when the whole case is."""
    from app.services import tracing
    from test_proven_destinations import graph, trace
    monkeypatch.setitem(NAMES, own, "戊")
    cid = make_case("SYN open rows of a traced step")
    imported(client, cid, ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.03"), ("2026-05-01 10:00:00", C, "出", "20.01"),
                                 ("2026-05-01 11:00:00", D, "出", "30.02")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor, out = ids[B, A, "100.03"], [ids[A, C, "20.01"], ids[A, D, "30.02"]]
    imported(client, cid, _open(own, "", clock="2026-05-01 10:30:00" if pair else "2020-05-01 09:30:00"), "open.csv")
    if pair:
        _edit(cid, """update import_records set disposition='cancelled',reason_code='matched_cancellation' where case_id=?
            and disposition='unresolved'""", [cid])
    assert trace(client, cid, anchor)["picked_ids"] == []

    def drawn():
        kept = set(graph(client, cid)["tracked_ids"])
        db.x("update trace_status set stale=true where case_id=?", [cid])
        assert tracing.refresh(cid) and set(graph(client, cid)["tracked_ids"]) == kept
        return kept
    batch = imported(client, cid, statement(own, ("2025-01-02 09:00:00", D, "出", "9.00")), "book.csv")["result"]["batch_id"]
    assert drawn() == {int(anchor), *map(int, out)}
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert drawn() == {int(anchor)}


_ONE_COLUMN = "交易时间,交易账号,交易户名,对方账号,对方户名,收付标志,交易金额,余额,币种"
_NO_PARTY = "交易时间,交易账号,交易户名,收付标志,交易金额,余额,币种"
_TWO_COLUMNS = "交易时间,交易账号,交易户名,对方账号,对方户名,收入,支出,余额,币种"
_NEAR = "2026-05-19 09:30:00"


def _table(heading, *rows):
    """Open rows under a heading of their own, beside one posted row of another year that makes it a table of postings."""
    first = {"交易时间": "2025-01-02 09:00:00", "交易账号": D, "交易户名": "丁", "对方账号": E, "对方户名": "戊", "收付标志": "出",
             "交易金额": "9.00", "支出": "9.00", "币种": "CNY"}
    return "\n".join([heading, *(",".join(row.get(name, "") for name in heading.split(",")) for row in (first, *rows))]).encode() + b"\n"


@pytest.mark.parametrize("heading,cells,held", [
    (_ONE_COLUMN, {"交易金额": "0.00"}, False), (_ONE_COLUMN, {"交易金额": "0", "币种": "CNY"}, False),
    (_NO_PARTY, {"交易金额": "0.00"}, False), (_ONE_COLUMN, {"交易金额": "0", "交易账号": A}, False),
    (_ONE_COLUMN, {"交易金额": "", "交易时间": _NEAR}, True), (_ONE_COLUMN, {"交易金额": "八", "交易时间": _NEAR}, True),
    (_ONE_COLUMN, {"交易金额": "0.001", "交易时间": _NEAR}, True),
    (_ONE_COLUMN, {"交易金额": "0.00/5.00", "交易时间": _NEAR}, True), (_ONE_COLUMN, {"交易金额": "—", "交易时间": _NEAR}, True),
    (_TWO_COLUMNS, {"收入": "0.00", "支出": "八"}, True), (_TWO_COLUMNS, {"收入": "0.00", "支出": "5.00"}, True),
    (_TWO_COLUMNS, {"收入": "八", "支出": "0.00"}, True)])
def test_an_amount_printed_as_zero_moves_nothing_and_one_nobody_read_may(client, make_case, heading, cells, held):
    cid = _started(client, make_case)
    # A zero beside no time, account or balance is kept as a zero row; one beside an account still waits for its time.
    nothing = cells["交易金额"] in ("0.00", "0") and "交易账号" not in cells if "交易金额" in cells else False
    _add(client, cid, _table(heading, cells), "non_monetary" if nothing else "unresolved")
    assert _held(cid) is held


@pytest.mark.parametrize("name", ["李四", "定期一本通", ""])
def test_a_number_without_a_ledger_may_be_of_anyone_whatever_holder_stands_beside_it(client, make_case, name):
    """The amount is negative beside a flag that says money came in, so the row waits, and what it states makes no
    ledger of its number. No balances reach around the range."""
    cid = _started(client, make_case)
    _add(client, cid, _table(_ONE_COLUMN, {"交易时间": _NEAR, "交易账号": UNBOOKED, "交易户名": name, "收付标志": "进", "交易金额": "-3.00", "币种": "CNY"}))
    assert _held(cid)


def test_a_row_without_stored_cells_is_of_its_own_book_where_its_other_end_is_blank(client, make_case):
    """What the import noted of the row then says so; without the note nobody knows."""
    cid = _started(client, make_case, _BOOK)
    _add(client, cid, _table(_ONE_COLUMN, {"交易时间": _NEAR, "交易账号": D, "交易金额": "3.00", "币种": "CNY"}))
    _edit(cid, "delete from import_identity_cells where case_id=?", [cid])
    assert not _held(cid)
    _edit(cid, """update import_records set details_json=json_merge_patch(details_json,'{"counterparty_basis":null}')
        where case_id=? and disposition='unresolved'""", [cid])
    assert _held(cid)


@pytest.mark.parametrize("pairs,held", [([(A, D, "same")], True), ([(A, D, "copy_serial_differs")], True), ([(A, D, "number_differs")], False),
                                        ([(A, D, "names_differ")], True), ([(A, D, "class_number_differs")], True),
                                        ([(A, E, "copy_serial_differs"), (E, D, "counted_once")], True)])
def test_a_book_that_may_be_the_accounts_own_shares_its_open_rows(client, make_case, pairs, held):
    cid = _started(client, make_case, _BOOK)
    _add(client, cid, _table(_ONE_COLUMN, {"交易时间": _NEAR, "交易账号": D, "交易金额": "3.00", "币种": "CNY"}))
    assert not _held(cid)
    for left, right, verdict in pairs:
        _edit(cid, "insert into ledger_identity_pairs(case_id,left_key,right_key,verdict,shared,detail) values (?,?,?,?,9,'')", [cid, *sorted((left, right)), verdict])
    assert _held(cid) is held


def test_a_card_of_a_book_that_may_be_the_accounts_own_shares_its_open_rows_too(client, make_case):
    """The card has records of its own, so that it is a book of the case as well."""
    cid = _started(client, make_case, _carded(_BOOK), statement(CARD, ("2025-01-03 09:00:00", E, "出", "8.00")))
    _add(client, cid, _table(_ONE_COLUMN, {"交易时间": _NEAR, "交易账号": CARD, "交易金额": "3.00", "币种": "CNY"}))
    assert not _held(cid)
    _edit(cid, "insert into ledger_identity_pairs(case_id,left_key,right_key,verdict,shared,detail) values (?,?,?,'copy_serial_differs',9,'')", [cid, *sorted((A, D))])
    assert _held(cid)


def _closing(gap=""):
    """A's ledger with balances from the day before the range to the day after; ``gap``: one that the balances jump over."""
    rows, balances = [("2026-05-18 09:00:00", B, "进", "500.00"), ("2026-05-19 09:00:00", B, "进", "100.00"),
                      ("2026-05-19 10:00:00", C, "出", "60.00"), ("2026-05-20 09:00:00", C, "出", "1.00")], ["500.00", "600.00", "540.00", "539.00"]
    if gap:
        balances[2:] = ["543.00", "542.00"]
    return _with(statement(A, *rows), "交易后账面余额", balances)


@pytest.mark.parametrize("heading,rows,gap,held", [
    (_ONE_COLUMN, [{"交易金额": ""}], "", False), (_ONE_COLUMN, [{"交易金额": "八", "交易账号": ""}], "", False),
    (_ONE_COLUMN, [{"交易金额": "3.00", "交易账号": A}], "", False),
    # Its own balance is one the account has, or one it never had by the others.
    (_ONE_COLUMN, [{"交易金额": "八", "交易账号": A, "余额": "600.00"}], "", False), (_ONE_COLUMN, [{"交易金额": "八", "交易账号": A, "余额": "7.00"}], "", True),
    (_ONE_COLUMN, [{"交易金额": "3.00", "交易账号": A, "余额": "7.00"}], "", True),
    (_ONE_COLUMN, [{"交易金额": "八", "交易账号": A, "余额": "539.00"}], "", True),
    # The one posting the balances miss.
    (_ONE_COLUMN, [{"交易金额": "3.00"}], "gap", True), (_ONE_COLUMN, [{"交易金额": ""}], "gap", True),
    # Closed balances do not show what came and went.
    (_ONE_COLUMN, [{"交易金额": "3.00"}, {"交易金额": "3.00"}], "", True), (_ONE_COLUMN, [{"交易金额": "3.00"}, {"交易金额": "4.00"}], "", False),
    (_ONE_COLUMN, [{"交易金额": "3.00"}, {"交易金额": "4.00"}, {"交易金额": "7.00"}], "", True),
    (_ONE_COLUMN, [{"交易金额": ""}, {"交易金额": "4.00"}], "", True), (_ONE_COLUMN, [{"交易金额": ""}, {"交易金额": ""}], "", True),
    (_ONE_COLUMN, [{"交易金额": ""}, {"交易金额": "0.00"}], "", False),
    (_ONE_COLUMN, [{"交易金额": ""}, {"交易金额": "4.00", "交易时间": "2026-08-19 09:30:00"}], "", False),
    (_ONE_COLUMN, [{"交易金额": ""}, {"交易金额": "4.00", "交易时间": ""}], "", True),
    (_TWO_COLUMNS, [{"收入": "八", "支出": "八"}], "", True)])
def test_closed_balances_leave_aside_what_they_would_show(client, make_case, heading, rows, gap, held):
    cid = make_case("SYN closed balances")
    imported(client, cid, _closing(gap), "a.csv")
    _add(client, cid, _table(heading, *({"交易时间": _NEAR, "交易账号": UNBOOKED, "币种": "CNY", **row} for row in rows)))
    ids = [row["id"] for row in db.q_raw("select id from flows where case_id=? and self_account=? order by trade_time", [cid, A])][1:3]
    picked = sorted(db.q("select * from effective_flows where case_id=? and id in (select unnest(?::bigint[]))", [cid, ids]), key=lambda row: row["trade_time"])
    found = trace_group_evidence.evidence(A, picked[:1], picked[1:], trace_group_evidence.prepare(cid, A, picked))
    assert (HELD in found["reasons"]) is held
    if not gap:
        assert (found["conditional_group_share"] is None) is held
        assert ("没有缺记" in found["judgment"]) is not held


@pytest.mark.parametrize("end,held", [("2026-05-19 23:00:00", False), ("2026-06-10 00:00:00", True)])
def test_open_rows_that_cancel_are_looked_for_to_the_end_of_the_period_asked_for(client, make_case, end, held):
    """The balances close from May to late June, and in and out between them show nowhere."""
    cid = make_case("SYN period end")
    imported(client, cid, _closing().replace(b"2026-05-20 09:00:00", b"2026-06-20 09:00:00"), "a.csv")
    row = {"交易时间": "2026-06-01 09:30:00", "交易账号": A, "交易金额": "30.00", "币种": "CNY"}
    _add(client, cid, _table(_ONE_COLUMN, row, row))
    read = principal_ledger.read(cid, A, "CNY", datetime(2026, 5, 19), datetime.fromisoformat(end))
    assert ("unresolved_source_records" in read["reasons"]) is held
