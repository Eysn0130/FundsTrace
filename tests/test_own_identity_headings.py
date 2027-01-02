"""F78 (table-structure-reading-v6): further own identity headings.

The user's ruling of 2026-12-16: an own account or an own card column names
the statement's owner under any of these exact headings, and either one is
enough. Headings naming the counterparty are never the owner. Earlier readings
replay without them. All data is synthetic.
"""
import pytest

from app import table_structure_reading
from test_automatic_table_import import preview
from test_cross_source_support import register
from test_feedback_import_api import complete

TAIL = ["交易时间", "对方户名", "收付标志", "交易金额", "币种", "余额"]
ROWS = [["2024-01-05 09:00:00", "李四", "收", "100.00", "CNY", "1100.00"],
        ["2024-01-06 09:00:00", "王五", "付", "20.00", "CNY", "1080.00"]]


def lines(*rows):
    return ("\n".join(",".join(row) for row in rows) + "\n").encode()


def table(heading, value="6222000011112222"):
    return lines([heading, *TAIL], *([value, *row] for row in ROWS))


def own(view):
    return {(item["field"], item["column_index"]) for item in view["table_summary"]["mapping_evidence"]
            if item["field"] in ("self_account", "self_card")}


@pytest.mark.parametrize("heading,field", [
    ("调单账号", "self_account"), ("主端账号", "self_account"), ("公司账号", "self_account"),
    ("已调单卡号", "self_card"), ("主端卡号", "self_card")])
def test_an_own_identity_heading_names_the_owner(client, make_case, heading, field):
    view = preview(client, make_case(heading), table(heading))
    assert own(view) == {(field, "1")} or own(view) == {(field, 1)}, own(view)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}


@pytest.mark.parametrize("heading,field", [
    ("已调单账号", "self_account"), ("公司卡号", "self_card"), ("客户卡号", "self_card")])
def test_an_own_role_word_before_an_identity_word_names_the_owner(client, make_case, heading, field):
    view = preview(client, make_case(heading), table(heading))
    assert {f for f, _ in own(view)} == {field}, own(view)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}


@pytest.mark.parametrize("heading", ["客户号", "子账号", "记账账号", "账户性质", "收款账号", "付款卡号",
                                     "交易账户", "客户账户"])
def test_other_words_around_an_identity_word_are_not_an_own_column(client, make_case, heading):
    view = preview(client, make_case(heading), table(heading))
    assert not own(view)


@pytest.mark.parametrize("heading", ["对方调单账号", "对端账号", "对手卡号", "对方主端账号", "对方账/卡号",
                                     "交易对方账卡号"])
def test_a_counterparty_heading_never_names_the_owner(client, make_case, heading):
    view = preview(client, make_case(heading), table(heading))
    assert not own(view)
    assert view["table_summary"]["accepted"] == 0


def test_a_card_column_alone_posts_each_row_for_its_owner(client, make_case):
    case = make_case()
    view = preview(client, case, table("已调单卡号"))
    assert complete(client, case, view)["stage"] == "done"
    flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    assert sorted(row["amount"] for row in flows) == ["100.00", "20.00"]


def test_a_bound_card_statement_keeps_the_payment_guard(client, make_case):
    content = lines(["查询卡号", "支付账号", *TAIL, "商户名称"],
                    *(["6222000011112222", "SYN-PAY-01", *row, "某商户"] for row in ROWS))
    view = preview(client, make_case(), content)
    assert ("self_card", 1) not in own(view) and ("self_card", "1") not in own(view)


def test_without_any_own_column_the_table_is_not_posted(client, make_case):
    view = preview(client, make_case(), lines(TAIL, *ROWS))
    assert not own(view) and view["table_summary"]["accepted"] == 0


def test_an_earlier_reading_replays_without_the_new_headings():
    for version in (2, 3, 4, 5):
        with table_structure_reading.reading(version):
            assert not table_structure_reading.own_identity_headings()
    with table_structure_reading.reading(True):
        assert table_structure_reading.own_identity_headings()
    assert "table-structure-reading-v6" in table_structure_reading.POLICIES
    assert table_structure_reading.session_reading(5) == 5
    assert table_structure_reading.session_reading(6) == 6


# A joined account/card own column: each value registered by its own kind.
CARD = "6222000011112223"        # 16 digits, passes the card check digit (synthetic)
CARD19 = "6217000011112222337"   # 19 digits, passes it too: read as a card
ACCOUNT = "6222000011112220"     # 16 digits failing the check digit: an account
SHORT = "SYN-AC1"


def _flows(client, case, view):
    assert complete(client, case, view)["stage"] == "done"
    return {row["amount"]: row for row in
            client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]}


@pytest.mark.parametrize("heading", ["账/卡号", "交易账卡号", "查询涉及账（卡）号"])
def test_a_joined_own_column_registers_each_value_by_its_kind(client, make_case, heading):
    case = make_case(heading)
    content = lines([heading, *TAIL], [CARD, *ROWS[0]], [ACCOUNT, *ROWS[1]])
    view = preview(client, case, content)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    flows = _flows(client, case, view)
    # The card row keeps the card as its own identifier and display; the account row its account.
    assert flows["100.00"]["self_account"] == CARD and flows["100.00"]["self_display_account"] == CARD
    assert flows["20.00"]["self_account"] == ACCOUNT


def test_a_short_or_lettered_value_still_keys_its_row(client, make_case):
    content = lines(["账/卡号", *TAIL], [CARD19, *ROWS[0]], [SHORT, *ROWS[1]])
    view = preview(client, make_case(), content)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2}


@pytest.mark.parametrize("value,reason", [
    # How the own account is written withholds no money (user ruling of 2026-12-24).
    ("6222****1111", "transaction_valid"), ("6.22E+18", "transaction_valid"),
    # All zeros are a placeholder (counterparty.is_placeholder): no own number.
    ("00000000", "missing_identity")])
def test_only_an_own_cell_that_writes_no_account_leaves_its_row_waiting(client, make_case, value, reason):
    content = lines(["账/卡号", *TAIL], [CARD, *ROWS[0]], [value, *ROWS[1]])
    view = preview(client, make_case(reason), content)
    assert view["table_summary"]["reason_counts"] == (
        {"transaction_valid": 2} if reason == "transaction_valid" else {"transaction_valid": 1, reason: 1})


def test_a_joined_counterparty_column_is_not_the_owner(client, make_case):
    content = lines(["对方账/卡号", *TAIL], *([CARD, *row] for row in ROWS))
    view = preview(client, make_case(), content)
    assert not own(view)


# P1: a counterparty whose account cell is not given is keyed by its card.
P1_HEAD = "交易时间,本方账号,本方户名,对方账号,对方卡号,对方户名,借贷标志,交易金额,余额"
OWN, CNT_ACCOUNT, CNT_CARD = "6217000000000009", "6230000000000101", "6222000011110001"


def _p1(client, make_case, account_cell):
    rows = [f"2026-01-02 10:00:00,{OWN},张三,{CNT_ACCOUNT},{CNT_CARD},李四,借,100.00,900.00",
            f"2026-01-03 10:00:00,{OWN},张三,{account_cell},{CNT_CARD},李四,借,50.00,850.00"]
    case = make_case(account_cell or "blank")
    register(client, case, ("p1.csv", ("\n".join([P1_HEAD, *rows]) + "\n").encode()))
    return {row["amount"]: row for row in
            client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]}


def test_a_counterparty_with_no_account_cell_is_keyed_by_its_card(client, make_case):
    flows = _p1(client, make_case, "")
    assert flows["100.00"]["payee_account"] == CNT_ACCOUNT
    assert flows["50.00"]["payee_account"] == CNT_CARD


def test_a_masked_counterparty_account_gives_way_to_the_card_written_whole(client, make_case):
    """F85: the number written whole beside a masked one names the counterparty; the masked cell stays on its row."""
    from app import db
    flows = _p1(client, make_case, "6230********0101")
    assert flows["50.00"]["payee_account"] == CNT_CARD
    assert flows["100.00"]["payee_account"] == CNT_ACCOUNT
    cells = db.q_raw("select account_value, card_value from import_identity_cells where side='counter' order by record_no desc limit 1")
    assert (cells[0]["account_value"], cells[0]["card_value"]) == ("6230********0101", CNT_CARD)


def _cells(client, case, view=None):
    """{record_no: {side: {...}}} from the narrow identity table."""
    from app import db
    cells = {}
    for row in db.q_raw("""select * from import_identity_cells where case_id=? order by record_no, side""", [case]):
        cell = lambda name: None if row[name + "_column"] is None else {"column": row[name + "_column"],
                                                                        "value": row[name + "_value"]}
        joined = cell("joined")
        if joined is not None:
            joined["shape"] = row["joined_shape"]
        cells.setdefault(row["record_no"], {})[row["side"]] = {
            "account": cell("account"), "card": cell("card"), "joined": joined, "key_from": row["key_from"]}
    return cells


def test_each_row_registers_its_own_and_counterparty_cells(client, make_case):
    head = ["本方账号", "本方卡号", "交易时间", "对方账号", "对方户名", "收付标志", "交易金额", "币种", "余额"]
    rows = [["SYN-ACCT", CARD, "2024-01-05 09:00:00", "SYN-C1", "李四", "收", "100.00", "CNY", "1100.00"],
            ["", CARD, "2024-01-06 09:00:00", "", "王五", "付", "20.00", "CNY", "1080.00"]]
    case = make_case()
    registered = register(client, case, ("cells.csv", lines(head, *rows)))
    # The cells live in their own table, never in the row details.
    assert not any("identity_cells" in record["details"] for record in registered["rows"].values())
    cells = _cells(client, case)
    first, second = cells[1], cells[2]
    assert first["self"]["account"] == {"column": 1, "value": "SYN-ACCT"}
    assert first["self"]["card"] == {"column": 2, "value": CARD}
    assert first["self"]["key_from"] == "account" and first["counter"]["key_from"] == "account"
    # A blank cell of a present column is "", a column the table lacks is null.
    assert second["self"]["account"] == {"column": 1, "value": ""} and second["self"]["key_from"] == "card"
    assert second["counter"]["account"] == {"column": 4, "value": ""} and second["counter"]["card"] is None
    assert second["counter"]["key_from"] is None


def test_a_joined_cell_records_its_shape(client, make_case):
    case = make_case()
    view = preview(client, case, lines(["账/卡号", *TAIL], [CARD, *ROWS[0]], [ACCOUNT, *ROWS[1]]))
    complete(client, case, view)
    cells = _cells(client, case, view)
    assert cells[1]["self"]["joined"] == {"column": 1, "value": CARD, "shape": "card"}
    assert cells[1]["self"]["key_from"] == "joined"
    assert cells[2]["self"]["joined"]["shape"] == "account"


def test_a_counterparty_account_and_card_on_one_row_are_listed_per_flow(client, make_case):
    from app import db
    rows = [f"2026-01-02 10:00:00,{OWN},张三,{CNT_ACCOUNT},{CNT_CARD},李四,借,100.00,900.00",
            f"2026-01-03 10:00:00,{OWN},张三,,{CNT_CARD},李四,借,50.00,850.00"]
    case = make_case()
    register(client, case, ("pairs.csv", ("\n".join([P1_HEAD, *rows]) + "\n").encode()))
    listed = db.q_raw("""select f.amount,c.role,c.counter_account,c.counter_card from flow_counter_cards c
                         join flows f on f.case_id=c.case_id and f.id=c.flow_id where c.case_id=?""", [case])
    assert [(str(row["amount"]), row["role"], row["counter_account"], row["counter_card"]) for row in listed] == [
        ("100.00", "payee", CNT_ACCOUNT, CNT_CARD)]


# S8: a blank own cell carried by the balance chain between rows of one own key.
S8_HEAD = ["调单账号", "交易时间", "对方户名", "收付标志", "交易金额", "币种", "余额"]


def _s8(own_cells, amounts=("100.00", "20.00", "30.00"), balances=("1100.00", "1080.00", "1050.00")):
    flags = ["收", "付", "付"]
    return lines(S8_HEAD, *([own, f"2024-01-0{n + 5} 09:00:00", "某人", flag, amount, "CNY", balance]
                            for n, (own, flag, amount, balance) in enumerate(zip(own_cells, flags, amounts, balances))))


def test_a_blank_own_cell_between_rows_of_one_account_is_filled_by_the_chain(client, make_case):
    case = make_case()
    view = preview(client, case, _s8(["SYN-ACCT-01", "", "SYN-ACCT-01"]))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 3}
    complete(client, case, view)
    cells = _cells(client, case, view)
    assert cells[2]["self"]["key_from"] == "balance_fill"
    flows = {row["amount"]: row for row in
             client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]}
    assert flows["20.00"]["self_account"] == "SYN-ACCT-01"


@pytest.mark.parametrize("cells,balances", [
    (["", "SYN-ACCT-01", "SYN-ACCT-01"], ("1100.00", "1080.00", "1050.00")),   # first row: one crossing only
    (["SYN-ACCT-01", "SYN-ACCT-01", ""], ("1100.00", "1080.00", "1050.00")),   # last row
    (["SYN-ACCT-01", "", "SYN-ACCT-01"], ("1100.00", "1080.00", "1060.00")),   # the chain does not close
])
def test_a_blank_own_cell_the_chain_does_not_carry_stays_waiting(client, make_case, cells, balances):
    view = preview(client, make_case(str(cells) + str(balances)), _s8(cells, balances=balances))
    assert view["table_summary"]["reason_counts"].get("missing_identity") == 1



@pytest.mark.parametrize("cell", ["", "无", "-", "*", "0", "0000000000", "NULL"])
@pytest.mark.parametrize("place", [0, 1, 2])
def test_an_own_cell_not_given_beside_a_counterparty_account_never_fails_the_file(client, make_case, place, cell):
    """The other rows are counted, and the middle one by the account its balances carry."""
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "账户余额"]
    rows = [["2024-01-05 09:00:00", "收", "100.00", "1100.00"], ["2024-01-06 09:00:00", "付", "20.00", "1080.00"],
            ["2024-01-07 09:00:00", "付", "30.00", "1050.00"]]
    content = lines(head, *([row[0], cell if place == n else "SYN-ACCT-01", f"SYN-PEER-0{n}", *row[1:]]
                            for n, row in enumerate(rows)))
    view = preview(client, make_case(f"{place}{cell}"), content)
    assert view["table_summary"]["reason_counts"] == (
        {"transaction_valid": 3} if place == 1 else {"transaction_valid": 2, "missing_identity": 1})


def test_a_value_with_no_digit_never_keys_its_row(client, make_case):
    for heading in ("公司账号", "账/卡号"):
        content = lines([heading, *TAIL], [CARD, *ROWS[0]], ["张三", *ROWS[1]])
        view = preview(client, make_case(heading), content)
        assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1, "own_identity_without_digits": 1}


@pytest.mark.parametrize("head", [
    # A payment institution's feedback: merchant order number and status beside a counterparty account.
    ["查询账号", "交易时间", "交易金额", "收付标志", "对方账号", "商户名称", "商户单号", "交易状态"],
    ["查询账号", "交易时间", "交易金额", "收付标志", "对方账号", "商户名称", "交易单号", "交易状态"],
])
def test_a_query_account_is_the_own_one_in_a_payment_institution_layout(client, make_case, head):
    """The heading 查询账号 says whose account it is; the merchant columns beside it do not (2026-12-24)."""
    row = ["SYN-Q-1", "2025-01-03 10:12:13", "100.10", "收", "SYN-PEER", "某商户", "SYN-ORDER-1", "成功"]
    view = preview(client, make_case(str(head)), lines(head, row))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1}
    assert own(view) == {("self_account", "1")}


@pytest.mark.parametrize("name", ["微信支付账单流水.csv", "支付宝交易明细.csv"])
def test_a_file_name_does_not_change_whose_the_query_account_is(client, make_case, name):
    head = ["查询账号", "交易时间", "交易金额", "收付标志", "对方账号", "商户名称"]
    row = ["SYN-Q-1", "2025-01-03 10:12:13", "100.10", "收", "SYN-PEER", "某商户"]
    view = preview(client, make_case(name), lines(head, row), filename=name)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1}
    assert own(view) == {("self_account", "1")}


def _pairs(case):
    from app import db
    return db.q_raw("select counter_account,counter_card from flow_counter_cards where case_id=?", [case])


def test_the_identity_tables_follow_their_source_and_case(client, make_case, database):
    from app import case_packages, db
    from test_cross_source_support import cold_reopen, withdraw
    rows = [f"2026-01-02 10:00:00,{OWN},张三,{CNT_ACCOUNT},{CNT_CARD},李四,借,100.00,900.00"]
    case = make_case()
    source = register(client, case, ("life.csv", ("\n".join([P1_HEAD, *rows]) + "\n").encode()))
    assert len(_pairs(case)) == 1
    # Cold start keeps both; a case package carries neither (the identity rules then fall back).
    cold_reopen(database)
    assert len(_pairs(case)) == 1
    restored = case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
    assert _pairs(restored) == [] and client.get(f"/api/v1/cases/{restored}/stats").status_code == 200
    # Withdrawing the source leaves no counterparty pair behind.
    assert withdraw(client, case, source) == 200
    assert _pairs(case) == []
    # Deleting the case removes its identity cells.
    assert client.delete(f"/api/cases/{case}").status_code in (200, 204)
    assert db.q_raw("select count(*) n from import_identity_cells where case_id=?", [case])[0]["n"] == 0


@pytest.mark.parametrize("mark", ["-", "—", "/", "无", "N/A"])
def test_a_placeholder_counterparty_account_is_no_number(client, make_case, database, mark):
    head = ["调单账号", "交易时间", "对方账号", "对方户名", "收付标志", "交易金额", "币种", "余额"]
    rows = [["SYN-ACCT-01", "2024-01-05 09:00:00", mark, "李四", "收", "100.00", "CNY", "1100.00"]]
    case = make_case(mark)
    view = preview(client, case, lines(head, *rows))
    complete(client, case, view)
    # The stored counterparty keeps the original text (readers treat it as blank);
    # the identity cell records the column as present and blank.
    [flow] = database.q("select payer_account,payee_account from flows where case_id=?", [case])
    assert flow["payer_account"] == mark and flow["payee_account"] == "SYN-ACCT-01"
    cells = _cells(client, case)[1]["counter"]
    assert cells["account"] == {"column": 3, "value": ""} and cells["key_from"] is None


@pytest.mark.parametrize("mark", ["-", "无"])
def test_a_placeholder_own_cell_leaves_the_owner_missing(client, make_case, mark):
    view = preview(client, make_case(mark), table("调单账号", mark))
    assert view["table_summary"]["reason_counts"] == {"missing_identity": 2}


def test_zeros_written_with_separators_are_all_zeros(client, make_case):
    content = lines(["账/卡号", *TAIL], [CARD, *ROWS[0]], ["0000-0000", *ROWS[1]])
    view = preview(client, make_case(), content)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1, "missing_identity": 1}


@pytest.mark.parametrize("mark", ["-", "—", "/", "无", "N/A"])
def test_a_placeholder_counterparty_account_yields_to_its_card(client, make_case, mark):
    flows = _p1(client, make_case, mark)
    assert flows["50.00"]["payee_account"] == CNT_CARD


def test_a_placeholder_counterparty_account_yields_to_its_card_in_an_ordinary_table(client, make_case, database):
    head = ["调单账号", "交易时间", "对方账号", "对方卡号", "对方户名", "收付标志", "交易金额", "币种", "余额"]
    rows = [["SYN-ACCT-01", "2024-01-05 09:00:00", "-", CNT_CARD, "李四", "收", "100.00", "CNY", "1100.00"]]
    case = make_case()
    register(client, case, ("ordinary.csv", lines(head, *rows)))
    [flow] = database.q("select payer_account from flows where case_id=?", [case])
    assert flow["payer_account"] == CNT_CARD
