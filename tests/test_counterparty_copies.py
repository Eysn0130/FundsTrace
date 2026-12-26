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
           "a card, masked name": ("6214000000000009", "合成*"), "a card, longer name": ("6214000000000009", "合成丙公司"), "C's masked name": ("", "合*丙"),
           "C's name in full width": ("", "合成丙（北京）"), "C's name in half width": ("", "合成丙 (北京)"), "the own number": (OWN, "合成丙"),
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
    "another writing of the number": (("C", "C spaced"), (C, "合成丙", False)),
    "a masked number beside the whole one": (("C masked", "C"), (C, "合成丙", False)),
    "a number cut short": (("C cut short", "C"), (C, "合成丙", False)),
    "a currency's suffix": (("C's CNY ledger", "C"), (C, "合成丙", False)),
    "two writings of its holder": (("C", "C under another name"), (C, "合成丙有限公司", False)),
    "two whole numbers of one name": (("C", "another number"), (C, "合成丙", False)),
    "two whole numbers of one name and a blank": (("blank", "C", "another number"), (C, "合成丙", False)),
    "two whole numbers, one name masked": (("C", "a card, masked name"), ("", "", True)),
    "two whole numbers, one name longer": (("C", "a card, longer name"), ("", "", True)),
    "two whole numbers, one without a name": (("C's number", "another number"), ("", "", True)),
    "a masked name of the holder": (("C", "C's masked name"), (C, "合成丙", False)),
    "one name in two widths": (("C's name in full width", "C's name in half width"), ("", "合成丙 (北京)", False)),
    "the own number and a name": (("blank", "the own number"), ("", "合成丙", False)),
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


def test_a_number_read_as_another_holders_account_is_asked_about(client, make_case):
    case = int(make_case("SYN linked"))
    other = HEAD, [["2026-03-05 09:00:00", B, LINKED, "合成戊", "7.00", "支", "CNY", "SYN-501", "93.00"]]
    for upload in carried("csv", [print_of("C"), print_of("another number"), other]):
        load(client, case, upload)
    db.x("insert into mirror_card_aliases(case_id,card,account,decision_id) values (?,?,?,'SYN')", [case, X, LINKED])
    with db.transaction():
        assert counterparty_copies.refresh(case)
    assert [row["held"] is not None for row in db.q_raw("select held from counterparty_copies where case_id=?", [case])] == [True]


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
    assert "待判定" in note
    # Each name stands with the file and the row that write it.
    files = [row["filename"] for row in db.q_raw("select filename from import_sources where case_id=? order by imported_at", [case])]
    for name, number, file in (("合成丙", C, files[0]), ("合成丁", D, files[1])):
        assert f"{number} {name}，见《{file}》第 3 行" in note


def test_two_parties_beside_the_own_number_are_no_move_inside_the_account(client, make_case):
    """One file writes the own number for the other party, two more name C and D: the question stands, and no label hides it."""
    for order in permutations(("own", "C", "D")):
        case = int(make_case(f"SYN {order}"))
        for name in order:
            head, rows = print_of("blank" if name == "own" else name)
            if name == "own":
                rows = [rows[0], [OWN if at == 2 else "" if at == 3 else cell for at, cell in enumerate(rows[1])]]
            [upload] = carried("csv", [(head, rows)])
            load(client, case, upload)
        [flow] = db.q_raw("select id,own_transfer,payee_account from effective_flows where case_id=? and amount=50", [case])
        assert (flow["own_transfer"], flow["payee_account"] or "") == (None, ""), order
        assert source_ledger.reversal_suspects(case, [flow["id"]]) == {str(flow["id"])}


@pytest.mark.parametrize("names", [("合成甲", "合成甲公司"), ("定期一本通", "整存整取"), ("定期一本通", "合成甲")], ids=str)
def test_two_wordings_beside_the_own_number_stay_a_move_inside_the_account(client, make_case, names):
    # The one file writes the holder as the other does not, or neither writes whose account it is.
    holder = lambda name: "" if "定期一本通" in names else name
    head = [*HEAD, "本方户名", "交易类型"]
    for order in permutations(names):
        case = int(make_case(f"SYN {order}"))
        for name in order:
            rows = [["2026-03-01 10:00:00", OWN, B, "合成乙", "100.00", "收", "CNY", "SYN-87", "1000.00", holder(name), "转账"],
                    ["2026-03-01 11:00:00", OWN, OWN, name, "50.00", "支", "CNY", "SYN-88", "950.00", holder(name), "定期存款"]]
            [upload] = carried("csv", [(head, rows)])
            load(client, case, upload)
        assert db.q_raw("select own_transfer from effective_flows where case_id=? and amount=50", [case]) == [{"own_transfer": "out"}], order


def test_the_party_named_by_a_copy_proves_no_pair_by_itself(client, make_case):
    """C's own ledger states a payment of the same sum on another day: naming C joins nothing."""
    case = int(make_case("SYN no proof"))
    other = HEAD, [["2026-03-09 18:30:00", C, OWN, "合成甲", "50.00", "收", "CNY", "ZZ-5", "4050.00"]]
    for upload in carried("csv", [print_of("blank"), print_of("C"), other]):
        load(client, case, upload)
    [total] = [item for item in canvas_totals.all_relation_totals(case) if (item["payer"], item["payee"]) == (OWN, C)]
    assert (total["cnt"], total["total"]) == (2, "100.00")


HALVES = {  # What the two files print of one payment, which the case joins without any row being the copy of the other.
    "by the balance": (("", "950.00"), ("SYN-88", "950.00")),
}


@pytest.mark.parametrize("second,expected", [("C", (C, "合成丙", False)), ("C's name", ("", "合成丙", False)), ("blank", ("", "", False))])
@pytest.mark.parametrize("half", HALVES)
def test_a_print_booked_as_its_own_record_names_the_party_too(client, make_case, half, second, expected):
    """One export writes no transaction number and no party, the other both: two records, counted once (same_side_folds)."""
    found = set()
    for order in permutations(range(2)):
        case, prints = int(make_case(f"SYN {half} {second} {order}")), []
        for place, name in enumerate(("blank", second)):
            head, rows = print_of(name)
            number, balance = HALVES[half][place]
            prints.append((head, [[*rows[0][:7], "" if place == 0 else rows[0][7], rows[0][8]], [*rows[1][:7], number, balance]]))
        receipts = {place: load(client, case, upload) for place, upload in zip(order, carried("csv", [prints[place] for place in order]))}
        assert db.q_raw("select count(*) n from same_side_folds where case_id=? and flow_id<>kept_id", [case])[0]["n"], "the two are one by a fold"
        rows = db.q_raw("select f.id from flows f where f.case_id=? and amount=50 and not exists(select 1 from same_side_folds s "
                        "where s.case_id=f.case_id and s.flow_id=f.id and s.kept_id<>f.id)", [case])
        [row] = db.q_raw("select payee_account,payee_name from effective_flows where case_id=? and id=?", [case, rows[0]["id"]])
        found.add((row["payee_account"] or "", row["payee_name"] or "", bool(counterparty_copies.held_flows(case))))
        totals = {(item["payer"], item["payee"]): (item["cnt"], item["total"]) for item in canvas_totals.all_relation_totals(case)}
        if expected[0]:
            assert totals[OWN, C] == (1, "50.00")
        # Without the file that names it the payment stays, with nobody at the other end.
        _withdraw(client, case, receipts[1])
        [row] = db.q_raw("select payee_account,payee_name from effective_flows where case_id=? and amount=50", [case])
        assert not row["payee_account"] and not row["payee_name"]
    assert found == {expected}


def verdict(client, case, answer):
    from app import analysis_snapshot
    group = db.q_raw("""select group_key,left_id,right_id from same_side_group_pairs where case_id=?
        order by judged is not null,left_id,right_id""", [case])[0]
    ids = [str(group["left_id"]), str(group["right_id"])]
    said = client.post(f"/api/v1/cases/{case}/same-side-decisions", json={"group_key": group["group_key"], "member_ids": ids, "verdict": answer,
                       "analysis_revision": analysis_snapshot.revision(case)})
    assert said.status_code == 200, said.text


def shown(client, case):
    """What the readers draw of the payment: the canvas, the counted record, the uncounted one and the Agent's case database."""
    from app.services import case_database
    db.x("insert into tracked_flows(case_id,canvas_id,flow_id) select case_id,0,id from flows where case_id=? on conflict do nothing", [case])
    graph = client.get("/api/graph", params={"case_id": case}).json()
    rows = {(row["payee_account"] or "", row["payee_name"] or "") for row in db.q_raw(
        "select payee_account,payee_name from effective_flows where case_id=? and amount=50", [case])}
    told = {(account or "", name or "") for account, name in case_database.snapshot(case).connection.execute(
        "select payee_account,payee_name from ledger_rows where amount=50").fetchall()}
    assert told == rows
    return sorted((edge["target"], edge["total"]) for edge in graph["edges"] if edge["target"] != OWN), sorted(rows)


def halves(first, second):
    """Two files, one with the balance and one with the number, that name these parties: the user is asked."""
    prints = []
    for name, number, balance in ((first, "", "950.00"), (second, "SYN-88", "")):
        head, rows = print_of(name)
        prints.append((head, [[*rows[1][:7], number, balance]]))
    return prints


@pytest.mark.parametrize("names", [("C's name", "D's name"), ("D's name", "C's name")], ids=" ".join)
@pytest.mark.parametrize("turned", [False, True])
def test_two_records_judged_one_that_disagree_draw_neither_party(client, make_case, names, turned):
    case = int(make_case("SYN judged"))
    for upload in carried("csv", halves(*names)[::-1 if turned else 1]):
        load(client, case, upload)
    before = shown(client, case)
    verdict(client, case, "same")
    assert shown(client, case) == ([], [("", "")])
    assert counterparty_copies.held_flows(case)
    verdict(client, case, "open")
    assert shown(client, case) == before and not counterparty_copies.held_flows(case)


@pytest.mark.parametrize("own", [True, False], ids=["one names its own account", "neither does"])
@pytest.mark.parametrize("turned", [False, True])
def test_a_table_of_payers_and_payees_names_the_party_too(client, make_case, own, turned):
    case = int(make_case("SYN payers"))
    head = ["交易时间", "付款方账号", "付款方户名", "收款方账号", "收款方户名", "交易金额", "币种", "交易流水号"]
    table = lambda *party: (head, [["2026-03-01 11:00:00", OWN, "合成甲", *party, "50.00", "CNY", "SYN-88"]])
    blank = (HEAD, [print_of("blank")[1][1]]) if own else table("", "")
    for upload in carried("csv", [blank, table(C, "合成丙")][::-1 if turned else 1]):
        load(client, case, upload)
    before = shown(client, case)
    verdict(client, case, "same")
    assert shown(client, case) == ([(C, "50.00")], [(C, "合成丙")])
    verdict(client, case, "open")
    assert shown(client, case) == before


@pytest.mark.parametrize("order", [*permutations(range(2)), *permutations(range(3))], ids=str)
def test_tables_that_each_leave_out_another_end_name_both(client, make_case, order):
    """One file writes only who paid, one only who was paid; a third may write both."""
    case = int(make_case("SYN ends"))
    head = ["交易时间", "付款方账号", "付款方户名", "收款方账号", "收款方户名", "交易金额", "币种", "交易流水号"]
    ends = [((OWN, "合成甲"), ("", "")), (("", ""), (C, "合成丙")), ((OWN, "合成甲"), (C, "合成丙"))]
    prints = [(head, [["2026-03-01 11:00:00", *payer, *payee, "50.00", "CNY", "SYN-88"]]) for payer, payee in ends]
    for upload in carried("csv", [prints[place] for place in order]):
        load(client, case, upload)
    while db.q_raw("select 1 from same_side_group_pairs where case_id=? and judged is null", [case]):
        verdict(client, case, "same")
    assert [(item["payer"], item["payee"], item["cnt"], item["total"]) for item in canvas_totals.all_relation_totals(case)] == [(OWN, C, 1, "50.00")]
    assert not counterparty_copies.held_flows(case)
    assert {(row["payer_account"], row["payee_account"]) for row in db.q_raw(
        "select payer_account,payee_account from effective_flows where case_id=?", [case])} == {(OWN, C)}


@pytest.mark.parametrize("turned", [False, True])
def test_one_account_at_opposite_ends_of_two_tables_stays_at_both(client, make_case, turned):
    case = int(make_case("SYN itself"))
    head = ["交易时间", "付款方账号", "付款方户名", "收款方账号", "收款方户名", "交易金额", "币种", "交易流水号"]
    prints = [(head, [["2026-03-01 11:00:00", *payer, *payee, "50.00", "CNY", "SYN-88"]])
              for payer, payee in (((OWN, "合成甲"), ("", "")), (("", ""), (OWN, "合成甲")))]
    for upload in carried("csv", prints[::-1 if turned else 1]):
        load(client, case, upload)
    ends = lambda: sorted((row["payer_account"] or "", row["payee_account"] or "") for row in db.q_raw(
        "select payer_account,payee_account from effective_visible_flows where case_id=?", [case]))
    before = ends()
    verdict(client, case, "same")
    assert {(row["side"], row["account"]) for row in db.q_raw("select side,account from counterparty_copies where case_id=?", [case])} == {
        ("payer", OWN), ("payee", OWN)}
    db.x("insert into tracked_flows(case_id,canvas_id,flow_id) select case_id,0,id from flows where case_id=?", [case])
    graph = client.get("/api/graph", params={"case_id": case}).json()
    assert [node["account"] for node in graph["nodes"]] == [OWN]
    verdict(client, case, "open")
    assert ends() == before


@pytest.mark.parametrize("turned", [False, True])
def test_an_open_row_waits_on_the_account_that_only_a_copy_names(client, make_case, turned):
    case = int(make_case("SYN waiting"))
    rest = HEAD, [["2026-03-05 09:00:00", C, B, "合成乙", "70.00", "", "CNY", "SYN-301", ""]]
    prints = carried("csv", [print_of("blank"), print_of("C")][::-1 if turned else 1] + [rest])
    for upload in prints:
        load(client, case, upload)
    assert [(row["account"], row["amount"]) for row in source_ledger.open_rows(case)] == [(C, "70.00")]


@pytest.mark.parametrize("other", ["another number", "D"])
@pytest.mark.parametrize("turned", [False, True])
def test_a_number_that_is_not_drawn_is_still_known(client, make_case, other, turned):
    """Two copies name two numbers: an open row waits on either, and its holder tells it from another's number."""
    from app.services.decisions import counterparty_numbers
    case, (number, name) = int(make_case("SYN undrawn")), PARTIES[other]
    rest = HEAD, [["2026-03-05 09:00:00", number, B, "合成乙", "70.00", "", "CNY", "SYN-301", ""]]
    for upload in carried("csv", [print_of("C"), print_of(other)][::-1 if turned else 1] + [rest]):
        load(client, case, upload)
    assert [(row["account"], row["amount"]) for row in source_ledger.open_rows(case)] == [(number, "70.00")]
    assert counterparty_numbers.reused(case, counterparty_numbers._key(number), holder="合成贸易有限公司")
    assert not counterparty_numbers.reused(case, counterparty_numbers._key(number), holder=name)


@pytest.mark.parametrize("unread,expected", [("blank", (C, "合成丙")), ("D", ("", ""))])
@pytest.mark.parametrize("turned", [False, True])
def test_a_print_in_an_unknown_currency_names_the_party_too(client, make_case, unread, expected, turned):
    case = int(make_case("SYN currency"))
    head, rows = print_of(unread)
    prints = [(head, [[*row[:6], "01", *row[7:]] for row in rows]), print_of("C")]
    receipts = [load(client, case, upload) for upload in carried("csv", prints[::-1 if turned else 1])]
    assert party(case) == (*expected, unread == "D")
    assert shown(client, case)[1] == [expected]
    from app.services import case_database
    assert {row for row in case_database.snapshot(case).connection.execute("select currency,fact_currency from ledger_rows").fetchall()} == {("CNY", "CNY")}
    _withdraw(client, case, receipts[0 if turned else 1])
    assert shown(client, case)[1] == [PARTIES[unread]]


def test_a_start_that_finds_the_folds_again_finds_the_parties(client, make_case):
    from app import same_side_pairs
    case, prints = int(make_case("SYN start")), []
    for name, number in (("blank", ""), ("C", "SYN-88")):
        head, rows = print_of(name)
        prints.append((head, [rows[0], [*rows[1][:7], number, rows[1][8]]]))
    for upload in carried("csv", prints):
        load(client, case, upload)
    stored = db.q_raw("from counterparty_copies where case_id=? order by flow_id", [case])
    assert stored
    for table in ("same_side_folds", "counterparty_copies"):
        db.x(f"delete from {table} where case_id=?", [case])
    db.x("update same_side_state set policy='same-side-pending-v10' where case_id=?", [case])
    same_side_pairs.ensure()
    assert db.q_raw("from counterparty_copies where case_id=? order by flow_id", [case]) == stored


CARD_HEAD = [*HEAD[:2], "对方账号", "对方卡号", *HEAD[3:]]
X, LINKED = "6214000000000009", "6230000000000008"
ACCOUNT, CARD = "110000000000303", "6217000000000303"


def cards(account, card, name="合成丙", number="SYN-88", time="2026-03-01 11:00:00"):
    return CARD_HEAD, [["2026-03-01 10:00:00", OWN, B, "", "合成乙", "100.00", "收", "CNY", "SYN-87", "1000.00"],
                       [time, OWN, account, card, name, "50.00", "支", "CNY", number, "950.00"]]


def orders(client, make_case, prints):
    """Every order of these prints, in one case each."""
    for order in permutations(prints):
        case = int(make_case(f"SYN {order}"))
        yield case, {key: load(client, case, upload) for key, upload in zip(order, carried("csv", [prints[key] for key in order]))}


def test_the_card_and_the_account_one_row_writes_are_one_party(client, make_case):
    # Whatever the card's file calls the holder.
    for case, _ in orders(client, make_case, {"both": cards(ACCOUNT, CARD), "card": cards("", CARD, "合成丙公司")}):
        assert party(case) == (ACCOUNT, "合成丙公司", False)


def test_an_account_and_a_card_of_one_name_are_drawn_on_the_account(client, make_case):
    from app.services import account_suggestions, accounts, main_accounts
    for case, receipts in orders(client, make_case, {"account": cards(ACCOUNT, ""), "card": cards("", CARD)}):
        assert party(case) == (ACCOUNT, "合成丙", False)
        # The payment is found by either number, and its note states both.
        for number in (ACCOUNT, CARD):
            assert [item["account"] for item in account_suggestions.suggest_accounts(case, number)["items"]] == [ACCOUNT]
            assert [item["account"] for item in accounts.list_registry(case, q=number)["items"]] == [ACCOUNT]
            assert [item["account"] for item in main_accounts.main_account_candidates(case, number)["items"]] == [ACCOUNT]
        [flow] = db.q_raw("select id from flows where case_id=? and amount=50", [case])
        assert CARD in (note := source_ledger.direction_question_note(case, flow["id"])) and ACCOUNT in note
        # Nothing else is joined by it.
        assert not db.q_raw("select 1 from card_account_aliases where case_id=?", [case])
        # Only the card is left once the other file is withdrawn, and nothing to look up under the account.
        _withdraw(client, case, receipts["account"])
        assert party(case) == (CARD, "合成丙", False)
        assert not account_suggestions.suggest_accounts(case, ACCOUNT)["items"]


def restored(client, case):
    """The case that its own package restores."""
    package = client.get(f"/api/cases/{case}/export")
    assert package.status_code == 200, package.text
    answer = client.post("/api/cases/import", files={"file": ("SYN.fundcase", package.content)})
    assert answer.status_code == 200, answer.text
    return int(answer.json()["case_id"])


@pytest.mark.parametrize("prints", [(cards(ACCOUNT, CARD), cards("", CARD, "合成丙公司")),
                                    (cards("44001000000000000303", ""), cards("", "4367420000000000008"))],
                         ids=["one row writes both", "one file each"])
def test_a_restored_case_reads_the_same_party(client, make_case, prints):
    case = int(make_case("SYN package"))
    for upload in carried("csv", prints):
        load(client, case, upload)
    assert party(case)[0] == prints[0][1][1][2] and party(restored(client, case)) == party(case)


def test_a_case_a_file_was_withdrawn_from_restores(client, make_case):
    case = int(make_case("SYN withdrawn package"))
    receipts = [load(client, case, upload) for upload in carried("csv", [cards(ACCOUNT, CARD), cards("", CARD), cards("", "8" * 1100, number="SYN-90")])]
    _withdraw(client, case, receipts[1])
    ends = {row["payee_account"][:20] for row in db.q_raw("select payee_account from effective_flows where case_id=? and amount=50", [restored(client, case)])}
    assert ends == {ACCOUNT, "8" * 20}


@pytest.mark.parametrize("written", [C, C + "CNY1", C + "ＣＮＹ１", "6222 0000 0000 0303", "6222\u00a00000\u30000000\u200b0303", "６２２２００００００００0303",
                                     "6222.0000.0000.0303", '="' + C + '"', "'" + C, "SYN-A1", "00" + C, "00" + C + "CNY1", "0000", "00A1"])
def test_a_number_is_compared_alike_in_both_languages(written):
    [row] = db.q_raw(f"select {counterparty_copies.number_sql('n')} n from (select ?::varchar n)", [written])
    assert row["n"] == counterparty_copies._written(written)


def test_a_card_and_its_account_with_a_currencys_suffix_are_one_party(client, make_case):
    head = [*HEAD[:2], "本方卡号", *HEAD[2:]]
    ledger = head, [["2026-03-05 09:00:00", C + "CNY1", X, "", "", "7.00", "支", "CNY", "SYN-501", "93.00"]]
    case = int(make_case("SYN suffix"))
    for upload in carried("csv", [print_of("C"), print_of("another number"), ledger]):
        load(client, case, upload)
    [row] = db.q_raw("select payee_account from effective_flows where case_id=? and amount=50", [case])
    assert row["payee_account"] and not counterparty_copies.held_flows(case)


def test_the_flow_list_finds_the_payment_by_either_number(client, make_case):
    case = int(make_case("SYN list"))
    for upload in carried("csv", [cards(ACCOUNT, ""), cards("", CARD)]):
        load(client, case, upload)
    for number in (ACCOUNT, CARD):
        for field in ("entity", "account", "counter"):
            assert client.get("/api/flows", params={"case_id": case, field: number}).json()["total"] == 1
    # An edge lists what is drawn on it.
    assert client.get("/api/flows", params={"case_id": case, "counter": CARD, "counter_exact": True}).json()["total"] == 0



@pytest.mark.parametrize("prints,linked,named,expected", [
    # A number written in part may be anybody's.
    ([(D[-4:], "合成丙"), (X, "合成丙")], None, {}, None),
    ([("622200******0303", "合成丙"), ("621400******0009", "合成丙")], None, {}, None),
    ([("622200******0303", "合成戊"), (C, "合成丙"), (X, "合成丙")], None, {}, None),
    # A holder that is nobody in particular, or partly hidden.
    ([(C, "客户"), (X, "客户")], None, {}, None),
    ([(C, "合成＊"), (X, "合成＊")], None, {}, None),
    # Whom the case names at the account of a number, and what it keeps a ledger of.
    ([(C + "CNY1", "合成丙"), (X, "合成丙")], None, {C: {"合成戊"}}, None),
    ([(C, "合成丙"), (X, "合成丙")], {X: LINKED}, {LINKED: {"合成戊"}}, None),
    ([(C, "合成丙"), (X, "合成丙")], {X: LINKED}, {LINKED: {None}, C: {None}}, None),
    ([(C, "合成丙"), (X, "合成丙")], {X: LINKED}, {LINKED: {None}}, X),
    ([(C, "合成丙"), (C, "合成＊")], None, {}, C),
    # Zeros before a number are one of its writings.
    ([("00" + C, ""), (C, "合成丙")], None, {}, C),
    ([("00622200******0303", ""), ("00" + C, "合成丙")], None, {}, "00" + C),
])
def test_what_makes_two_numbers_one_payee(prints, linked, named, expected):
    account, name, held, _, _ = counterparty_copies._party([[OWN]], prints, [], linked or {}, named)
    assert (account, bool(held)) == (expected or "", expected is None)
    assert held or name == "合成丙"


@pytest.mark.parametrize("more,asked", [
    # Another record names somebody else at the number with a currency's suffix.
    ([["2026-03-05 09:00:00", B, "6214000000000009CNY1", "合成戊", "7.00", "支", "CNY", "SYN-501", "93.00"]], True),
    # The case names somebody else at one of the numbers.
    ([["2026-03-05 09:00:00", B, "6214000000000009", "合成戊", "7.00", "支", "CNY", "SYN-501", "93.00"]], True),
    ([["2026-03-05 09:00:00", B, "6214 0000 0000 0009", "合成戊", "7.00", "支", "CNY", "SYN-501", "93.00"]], True),
    # Both are ledgers of the case, which it does not read as one.
    ([["2026-03-05 09:00:00", C, "", "", "7.00", "支", "CNY", "SYN-501", "93.00"],
      ["2026-03-06 09:00:00", "6214000000000009", "", "", "8.00", "支", "CNY", "SYN-601", "42.00"]], True),
    # One of them is: that is the one drawn.
    ([["2026-03-06 09:00:00", "6214000000000009", "", "", "8.00", "支", "CNY", "SYN-601", "42.00"]], False),
], ids=["another holder, a currency's ledger", "another holder", "another holder, number in groups", "two ledgers", "one ledger"])
def test_one_name_is_one_payee_only_where_the_case_does_not_say_otherwise(client, make_case, more, asked):
    prints = {"C": print_of("C"), "other": print_of("another number"), "more": (HEAD, more)}
    for case, _ in list(orders(client, make_case, prints))[::2]:
        [row] = db.q_raw("select id,payee_account from effective_flows where case_id=? and amount=50", [case])
        assert (row["payee_account"] or "", bool(source_ledger.reversal_suspects(case, [row["id"]]))) == (
            ("", True) if asked else ("6214000000000009", False))


def test_a_payment_the_own_side_does_not_prove_one_is_not_joined_by_the_name(client, make_case):
    """Without the balance after them, two rows of one number and one holder that name two accounts stay two payments."""
    def unproved(party):
        head, rows = print_of(party)
        return head, [[*row[:-1], ""] for row in rows]
    for case, _ in orders(client, make_case, {"C": unproved("C"), "other": unproved("another number")}):
        assert {row["payee_account"] for row in db.q_raw("select payee_account from effective_flows where case_id=? and amount=50", [case])} == {
            C, "6214000000000009"}
        assert not db.q_raw("select 1 from counterparty_copies where case_id=?", [case])


def test_a_holder_too_long_for_the_journal_is_read_in_every_order(client, make_case):
    name = "合成有限责任公司" * 14
    head = [*HEAD, "摘要"]
    prints = {key: (head, [["2026-03-01 11:00:00", OWN, account, holder, "50.00", "支", "CNY", "SYN-88", "950.00", text]])
              for key, account, holder, text in (("blank", "", "", ""), ("named", C, name, "货款"))}
    for case, _ in orders(client, make_case, prints):
        [row] = db.q_raw("select payee_account,payee_name from effective_flows where case_id=?", [case])
        assert (row["payee_account"], row["payee_name"]) == (C, name)


def test_a_long_own_holder_loses_no_disagreeing_number(client, make_case):
    head = [*HEAD[:2], "本方户名", *HEAD[2:]]
    prints = {key: (head, [["2026-03-01 11:00:00", OWN, holder, account, name, "50.00", "支", "CNY", "SYN-88", "950.00"]])
              for key, holder, account, name in (("C", "", C, "合成丙"), ("D", "合成有限责任公司" * 14, D, "合成丁"))}
    for case, _ in orders(client, make_case, prints):
        assert len(counterparty_copies.held_flows(case)) == 1


@pytest.mark.parametrize("kept", [0, 1], ids=["the first kept", "the second kept"])
def test_an_undone_fold_leaves_the_party_of_the_records_own_prints(client, make_case, kept):
    """A payment whose only standing print is blank, counted with one that names its party, and then by itself again."""
    case = int(make_case("SYN undone"))
    for upload in carried("csv", [print_of("C"), print_of("blank")]):
        load(client, case, upload)
    db.x("update import_source_operations set active=false where source_id=(select min_by(source_id,flow_id) from flow_sources where case_id=? and disposition='imported')", [case])
    [other] = carried("csv", [(HEAD, [["2026-03-01 11:00:00", B, C, "合成丙", "50.00", "支", "CNY", "SYN-88", "950.00"]])])
    load(client, case, other)
    pair = [row["id"] for row in db.q_raw("select id from flows where case_id=? and amount=50 order by id", [case])]
    drawn = lambda: db.q_raw("select id,payee_account,payee_name from effective_flows where case_id=? and amount=50 order by id", [case])
    apart = drawn()
    assert [row["payee_account"] or "" for row in apart] == ["", C]
    for flow_id in pair:
        db.x("insert into same_side_folds(case_id,flow_id,kept_id) values (?,?,?)", [case, flow_id, pair[kept]])
    with db.import_transaction(single_thread=True):
        counterparty_copies.follow_folds(case)
    assert {row["payee_account"] for row in drawn()} == {C}
    db.x("delete from same_side_folds where case_id=?", [case])
    with db.import_transaction(single_thread=True):
        counterparty_copies.follow_folds(case)
    assert drawn() == apart


TYPED = {"blank": ("", ""), "C": (C, "合成丙"), "D": (D, "合成丁"), "masked": ("622200******0303", "合成丙"), "one name": ("6214000000000009", "合成丙")}


@pytest.mark.parametrize("prints,expected", [
    (("blank", "C"), (C, False)), (("C", "D"), ("", True)), (("masked", "C"), (C, False)), (("C", "one name"), (C, False)),
    (("C", "plain D"), ("", True)), (("blank", "plain D"), (D, False)), (("masked", "plain C"), (C, False))],
    ids=["blank, C", "C, D", "masked, C", "C, one name", "C, plain D", "blank, plain D", "masked, plain C"])
def test_a_folder_that_types_its_numbers_draws_the_same_party(client, make_case, prints, expected):
    """The accounts of a folder are read by its own registers: an open question is drawn to neither, a named party to its number."""
    import test_folder_evidence as folder
    head = ["交易时间", "本方账号", "本方卡号", "对方账号", "对方户名", "交易金额", "收付标志", "币种", "交易流水号", "交易余额"]
    for order in permutations(prints):
        case, receipts = int(make_case(f"SYN typed {order}")), []
        for place, key in enumerate(order):
            account, name = TYPED[key.removeprefix("plain ")]
            if key.startswith("plain "):
                [upload] = carried("csv", [(head, [["2026-01-01 10:00:00", "SYN-A", "SYN-C1", account, name, "10.25", "出", "CNY", "SYN-T1", "100.00"]])])
                receipts.append(load(client, case, upload))
            else:
                row = folder.transaction(**{"交易对手账卡号": account, "对手户名": name, "对手开户银行": ""})
                receipts.append(folder.accepted(client, case, [(f"transactions{place}.csv", folder.table("transaction", [row])),
                                                              (f"accounts{place}.csv", folder.table("account", [folder.account()]))])[1])

        def read():
            [row] = db.q_raw("select id,payee_account from effective_flows where case_id=?", [case])
            [total] = canvas_totals.all_relation_totals(case)
            assert (total["payee"] or "", total["total"]) == (row["payee_account"] or "", "10.25")
            return row["payee_account"] or "", bool(source_ledger.reversal_suspects(case, [row["id"]]))
        assert read() == expected, order


@pytest.mark.parametrize("booked", ["'',''", "'1100000'||(10000000+i%5000),'合成'||i%5000", "'1100000'||(10000000+i%5000),'另一人'||i%5000"],
                         ids=["the other blank", "the other its account", "another holder"])
def test_a_long_ledger_is_read_within_a_small_memory(client, make_case, booked):
    """Every row of one long export repeated by another that writes another party: streamed, never held as rows."""
    case, count = int(make_case("SYN long")), 60_000
    details = ("""json_object('reason',repeat('x',600),'table_structure_basis',
        cast(json_object('duplicate_support',json_object('party',json_array(),
        'not_adopted',json_array('payee_account','payee_name'),
        'also_states',json_object('payee_account','6217000'||(10000000+i%5000),'payee_name','合成'||i%5000))) as varchar))""")
    db.x(f"""insert into flows(id,case_id,batch_id,trade_no,trade_time,payer_account,payee_account,payee_name,amount,currency,self_account)
        select 9000000+i,?,1,i::varchar,timestamp '2026-01-01',?,{booked},1,'CNY',? from range(?) t(i)""", [case, OWN, OWN, count])
    for source, disposition, text in (("a", "imported", "'{}'"), ("b", "duplicate", details)):
        db.x("insert into import_source_operations(case_id,source_id,active) values (?,?,true)", [case, source])
        db.x("insert into flow_sources(case_id,source_id,source_row,flow_id,disposition) select ?,?,i+1,9000000+i,? from range(?) t(i)",
             [case, source, disposition, count])
        db.x(f"""insert into import_records(case_id,source_id,record_no,member_path,source_row,record_key,disposition,reason_code,details_json)
            select ?,?,i+1,'m',i+1,?||i,?,'',{text} from range(?) t(i)""", [case, source, source, disposition, count])
    limit = db.q_raw("select current_setting('memory_limit') m")[0]["m"]
    # The case itself lies in memory here: the reading gets a little beside it.
    held = db.q_raw("select sum(memory_usage_bytes)::bigint n from duckdb_memory()")[0]["n"]
    db.x(f"set memory_limit='{held // 1_000_000 + 160}MB'")
    try:
        for changed in (True, False):
            with db.import_transaction():  # As an import reads them: joins in their declared order.
                assert counterparty_copies.refresh(case) == changed
        assert db.q_raw("select count(*) n from counterparty_copies where case_id=? and (held is not null)=?", [case, "另一人" in booked])[0]["n"] == count
    finally:
        db.x(f"set memory_limit='{limit}'")
