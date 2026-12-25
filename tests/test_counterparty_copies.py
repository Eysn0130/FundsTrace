"""The other party of a posting is the one its standing prints name, whichever file came first (app/counterparty_copies.py)."""
from itertools import permutations

import pytest

from app import canvas_totals, counterparty_copies, db, source_ledger
from test_historical_posting_support import _withdraw
from test_posting_prints import carried, load

HEAD = ["交易时间", "本方账号", "对方账号", "对方户名", "交易金额", "收付标志", "币种", "交易流水号", "交易余额"]
OWN, B, C, D = "6222000000000101", "6222000000000202", "6222000000000303", "6222000000000404"
PARTIES = {"blank": ("", ""), "C": (C, "合成丙"), "C's name": ("", "合成丙"), "C's number": (C, ""), "C spaced": ("6222 0000 0000 0303", "合成丙"),
           "C masked": ("622200******0303", "合成丙"), "C's CNY ledger": (C + "CNY1", "合成丙"), "C cut short": (C[-4:], "合成丙"), "another number": ("6214000000000009", "合成丙"),
           "C under another name": (C, "合成丙有限公司"), "D": (D, "合成丁"), "D's name": ("", "合成丁")}


def print_of(party):
    account, name = PARTIES[party]
    return HEAD, [["2026-03-01 10:00:00", OWN, B, "合成乙", "100.00", "收", "CNY", "SYN-87", "1000.00"],
                  ["2026-03-01 11:00:00", OWN, account, name, "50.00", "支", "CNY", "SYN-88", "950.00"]]


def party(case):
    """The end and the holder every reader sees; the payments and their sum never change."""
    rows = db.q_raw("select id,payee_account,payee_name from effective_flows where case_id=? and amount=50", [case])
    assert len(rows) == 1 and len(db.q_raw("select 1 from effective_flows where case_id=?", [case])) == 2
    [row] = rows
    for view in ("effective_flows", "effective_visible_flows"):
        [among] = db.q_raw(f"select payee_account,payee_name from {view}_among(?,?)", [case, [row["id"]]])
        assert among == {name: row[name] for name in among}
    totals = {(item["payer"], item["payee"]): (item["cnt"], item["total"]) for item in canvas_totals.all_relation_totals(case)}
    assert totals.pop((B, OWN)) == (1, "100.00")
    if row["payee_account"] or not row["payee_name"]:
        assert totals == {(OWN, row["payee_account"] or None): (1, "50.00")}
    asked = source_ledger.reversal_suspects(case, [row["id"]]) == {str(row["id"])}
    return row["payee_account"] or "", row["payee_name"] or "", asked


CASES = {
    "one names it": (("blank", "C"), (C, "合成丙", False)),
    "a name alone": (("blank", "C's name"), ("", "合成丙", False)),
    "a number and a name apart": (("blank", "C's name", "C's number"), (C, "合成丙", False)),
    "another writing of the number": (("blank", "C", "C spaced"), (C, "合成丙", False)),
    "a masked number beside the whole one": (("C masked", "C"), (C, "合成丙", False)),
    "a number cut short": (("C cut short", "blank", "C"), (C, "合成丙", False)),
    "a currency's suffix": (("C's CNY ledger", "C"), (C, "合成丙", False)),
    "two writings of its holder": (("C", "C under another name"), (C, "合成丙有限公司", False)),
    "two whole numbers of one name": (("C", "another number"), ("", "", True)),
    "two parties": (("blank", "C", "D"), ("", "", True)),
    "two parties and no blank": (("C", "D"), ("", "", True)),
    "two names": (("C's name", "D's name"), ("", "", True)),
    "a number and another holder's name": (("C", "D's name"), ("", "", True)),
    "none names it": (("blank", "blank"), ("", "", False)),
}


@pytest.mark.parametrize("prints,expected", CASES.values(), ids=CASES)
@pytest.mark.parametrize("together", [False, True], ids=["one by one", "one upload"])
def test_the_party_does_not_depend_on_the_order_of_the_prints(client, make_case, prints, expected, together):
    found = set()
    for order in sorted(set(permutations(prints))):
        case = make_case(f"SYN {order}")
        for upload in carried("zip" if together else "csv", [print_of(name) for name in order]):
            load(client, case, upload)
        found.add(party(int(case)))
    assert found == {expected}


def test_two_numbers_the_case_reads_as_one_account_are_one_party(client, make_case):
    found = set()
    for order in permutations(("C", "another number")):
        case = int(make_case(f"SYN {order}"))
        db.x("insert into mirror_card_aliases(case_id,card,account,decision_id) values (?,?,?,'SYN')", [case, PARTIES["another number"][0], C])
        for upload in carried("csv", [print_of(name) for name in order]):
            load(client, case, upload)
        db.x("insert into mirror_card_aliases(case_id,card,account,decision_id) values (?,?,?,'SYN') on conflict do nothing",
             [case, PARTIES["another number"][0], C])
        with db.transaction():
            counterparty_copies.refresh(case)
        found.add(party(case))
    assert found == {(C, "合成丙", False)}


@pytest.mark.parametrize("order", permutations(("blank", "C", "D")), ids=" ".join)
def test_the_party_goes_with_the_file_that_names_it(client, make_case, order):
    case = int(make_case("SYN withdrawn"))
    receipts = dict(zip(order, [load(client, case, upload) for upload in carried("csv", [print_of(name) for name in order])]))
    assert party(case) == ("", "", True)
    _withdraw(client, case, receipts["D"])
    assert party(case) == (C, "合成丙", False)
    _withdraw(client, case, receipts["C"])
    assert party(case) == ("", "", False)


def test_the_party_points_at_the_row_and_the_cell_that_state_it(client, make_case):
    case = int(make_case("SYN cell"))
    first, second = [load(client, case, upload) for upload in carried("csv", [print_of("blank"), print_of("C")])]
    [flow] = db.q_raw("select id,payee_account,payee_name from flows where case_id=? and amount=50", [case])
    # The stored record keeps what its own row writes.
    assert not flow["payee_account"] and not flow["payee_name"]
    [stated] = db.q_raw("select source_id,record_no from counterparty_copies where case_id=?", [case])
    assert stated["source_id"] == second["source_id"]
    assert f"{C} 合成丙" in (note := source_ledger.direction_question_note(case, flow["id"])) and "第 3 行第 3 列" in note


def test_an_undecided_party_is_a_dot_on_the_own_account(client, make_case):
    case = int(make_case("SYN dot"))
    for upload in carried("csv", [print_of("C"), print_of("D")]):
        load(client, case, upload)
    [flow] = db.q_raw("select id from flows where case_id=? and amount=50", [case])
    db.x("insert into tracked_flows(case_id,canvas_id,flow_id) select case_id,0,id from flows where case_id=?", [case])
    graph = client.get("/api/graph", params={"case_id": case}).json()
    assert {(edge["source"], edge["target"]) for edge in graph["edges"]} == {(B, OWN)}
    [own] = [node for node in graph["nodes"] if node["account"] == OWN]
    assert str(flow["id"]) in [str(item) for line in own["terminal_subtotals"] for item in line.get("trace_anchors", ())]
    note = source_ledger.direction_question_note(case, flow["id"])
    assert "合成丙" in note and "合成丁" in note and "待判定" in note


def test_the_party_named_by_a_copy_proves_no_pair_by_itself(client, make_case):
    """C's own ledger states a payment of the same sum on another day: naming C joins nothing."""
    case = int(make_case("SYN no proof"))
    other = HEAD, [["2026-03-09 18:30:00", C, OWN, "合成甲", "50.00", "收", "CNY", "ZZ-5", "4050.00"]]
    for upload in carried("csv", [print_of("blank"), print_of("C"), other]):
        load(client, case, upload)
    [total] = [item for item in canvas_totals.all_relation_totals(case) if (item["payer"], item["payee"]) == (OWN, C)]
    assert (total["cnt"], total["total"]) == (2, "100.00")


def test_a_long_ledger_is_read_within_a_small_memory(client, make_case):
    """Every row of one long export repeated by another that names nobody: streamed, never held as rows."""
    case, count = int(make_case("SYN long")), 60_000
    details = ("""json_object('reason',repeat('x',600),'table_structure_basis',
        cast(json_object('duplicate_support',json_object('party',json_array('62170000'||i,'合成'||i))) as varchar))""")
    db.x("""insert into flows(id,case_id,batch_id,trade_no,trade_time,payer_account,payee_account,payee_name,amount,currency,self_account)
        select 9000000+i,?,1,i::varchar,timestamp '2026-01-01',?,'','',1,'CNY',? from range(?) t(i)""", [case, OWN, OWN, count])
    for source, disposition, text in (("a", "imported", "'{}'"), ("b", "duplicate", details)):
        db.x("insert into import_source_operations(case_id,source_id,active) values (?,?,true)", [case, source])
        db.x("insert into flow_sources(case_id,source_id,source_row,flow_id,disposition) select ?,?,i+1,9000000+i,? from range(?) t(i)",
             [case, source, disposition, count])
        db.x(f"""insert into import_records(case_id,source_id,record_no,member_path,source_row,record_key,disposition,reason_code,details_json)
            select ?,?,i+1,'m',i+1,?||i,?,'',{text} from range(?) t(i)""", [case, source, source, disposition, count])
    limit = db.q_raw("select current_setting('memory_limit') m")[0]["m"]
    db.x("set memory_limit='200MB'")
    try:
        with db.import_transaction():  # As an import reads them: joins in their declared order.
            assert counterparty_copies.refresh(case)
            assert not counterparty_copies.refresh(case)
            assert db.q_raw("select count(*) n from counterparty_copies where case_id=? and account<>''", [case])[0]["n"] == count
    finally:
        db.x(f"set memory_limit='{limit}'")
