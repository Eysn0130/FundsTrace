"""A question offers only the uses the whole column's values allow. Synthetic originals only."""
import pytest

from app.services import imports
from app.services.decisions import import_assessed, import_options, import_queue
from test_automatic_table_import import preview

HEAD = ["交易时间", "本方账号", "对方账号", "收支标志", "交易金额", "余额"]


def _table(headings, cells, *, drop=()):
    """A ledger of len(cells) postings with further columns; `drop` takes known columns away."""
    lines = [[*HEAD, *headings]]
    for i, extra in enumerate(cells, 1):
        lines.append([f"2026-01-{i % 28 + 1:02d} 10:00:00", "SYN-A", "SYN-B", "收入", "1.00", f"{i}.00", *extra])
    keep = [n for n, name in enumerate(lines[0]) if name not in drop]
    return "\n".join(",".join(line[n] for n in keep) for line in lines).encode() + b"\n"


def _plan(client, make_case, content, name="table.csv"):
    case = make_case()
    view = preview(client, case, content, filename=name)
    asks, skipped = import_queue.plan(case, view["import_id"], view)
    return ({key[2]: scope for _p, key, _c, scope, _h in asks}, {key[2]: reason for _p, key, reason in skipped},
            {key[2]: import_queue._question(int(key[2][1:]), columns, scope["fields"], scope["header_row"],
                                            scope["sample_rows"], unread=scope["unread"]).text
             for _p, key, columns, scope, _h in asks})


@pytest.mark.parametrize("known, field, wrong, right", [
    # The table lacks its time, or its amount: a heading that names one was enough to offer it over any values.
    ("交易时间", "trade_time", ("业务时间戳", "50000.00"), ("办理时间点", "2026-02-01")),
    ("交易金额", "amount", ("实际金额", "2026-02-01"), ("钱数", "50000.00"))])
def test_the_item_a_table_lacks_is_offered_only_where_the_values_can_state_it(client, make_case, known, field, wrong, right):
    content = _table([wrong[0], right[0]], [[wrong[1], right[1]]] * 12, drop=(known,))
    asked, skipped, _ = _plan(client, make_case, content)
    assert {column: scope["fields"] for column, scope in asked.items()} == {"C7": (field,)}
    assert skipped["C6"] == import_queue.SHAPE_VETO


WRONG = {
    # heading that suggests the use, known column taken away, use, values that contradict it
    "balance": ("本次账面余额", "余额", "2026-01-02"), "currency": ("资金币别代号", None, "成功"),
    "summary": ("业务事由", None, "120.50"), "channel": ("柜台通道信息", None, "2026-01-02 10:00:00"),
    "trade_no": ("账务流水标识", None, "货款"), "direction": ("标记", "收支标志", "货款"),
}


# Keep the pre-v28 question about 业务事由, including its blank and contradictory values.
@pytest.mark.usefixtures("remark_headings_left_open")
@pytest.mark.parametrize("field", list(WRONG))
def test_values_that_contradict_a_use_take_it_off_and_leave_nothing_to_ask(client, make_case, field):
    heading, known, value = WRONG[field]
    # The sampled first rows are blank; only the whole column shows what it holds.
    cells = [[""]] * 12 + [[value]] * 4
    asked, skipped, _ = _plan(client, make_case, _table([heading], cells, drop=(known,)))
    column = f"C{len(HEAD) + (known is None)}"
    assert column not in asked and skipped[column] == import_queue.SHAPE_VETO


RIGHT = {
    "balance": ("本次账面余额", "余额", lambda i: f"{i}.00"), "currency": ("资金币别代号", None, lambda i: "人民币"),
    "summary": ("业务事由", None, lambda i: "货款"), "channel": ("柜台通道信息", None, lambda i: "网银"),
    "amount": ("实际金额", "交易金额", lambda i: "1.00"),
    "trade_time": ("业务时间戳", "交易时间", lambda i: f"2026-01-{i:02d}"),
    "direction": ("标记", "收支标志", lambda i: "借" if i % 2 else "贷"),
}


@pytest.mark.usefixtures("remark_headings_left_open")
@pytest.mark.parametrize("field", list(RIGHT))
def test_a_few_unreadable_cells_keep_the_right_use_and_are_stated(client, make_case, field):
    heading, known, value = RIGHT[field]
    # Two cells below the rows any sample reaches. A table lacking its amount is opened by 200 rows that all state one.
    broken, size = "12345.67" if field in ("summary", "channel") else "待补", 220 if field == "amount" else 20
    cells = [[broken if i in (size - 3, size - 1) else value(i % 28 + 1)] for i in range(1, size + 1)]
    asked, _, texts = _plan(client, make_case, _table([heading], cells, drop=(known,)))
    column = f"C{len(HEAD) + (known is None)}"
    assert field in asked[column]["fields"]
    if field in ("summary", "channel"):
        # A memo may be a number: that says nothing against the use.
        assert "整列核对" not in texts[column]
        return
    assert (f'有值{size}格，其中2格读不成{field}，如 R{size - 2}{column}="{broken}" R{size}{column}="{broken}"'
            in texts[column])


@pytest.mark.usefixtures("remark_headings_left_open")
def test_a_column_every_cell_of_which_fits_is_asked_without_a_note(client, make_case):
    asked, _, texts = _plan(client, make_case, _table(["业务事由"], [["货款"], ["-"], [""], ["运费"]]))
    assert asked["C7"]["unread"] == {} and "整列核对" not in texts["C7"]


def test_a_long_number_is_placed_but_not_written_out(client, make_case):
    long = {9: "6222000012345678", 12: "6222 0000 1234 5678"}
    cells = [[long.get(i, f"2026-01-{i:02d}")] for i in range(1, 21)]
    _, _, texts = _plan(client, make_case, _table(["业务时间戳"], cells, drop=("交易时间",)))
    assert "读不成trade_time，如 R10C6 R13C6" in texts["C6"] and "5678" not in texts["C6"]


@pytest.mark.usefixtures("remark_headings_left_open")
def test_an_empty_column_is_not_asked_about(client, make_case):
    asked, skipped, _ = _plan(client, make_case, _table(["业务事由"], [[""]] * 15))
    assert "C7" not in asked and skipped["C7"] == import_queue.SHAPE_UNTOLD


def test_two_unknown_codes_may_be_the_directions_and_more_may_not(client, make_case):
    asked, skipped, _ = _plan(client, make_case, _table(
        ["标记", "代号"], [[str(i % 2), str(i % 3)] for i in range(1, 13)], drop=("收支标志",)))
    assert asked["C6"]["fields"] == ("direction",) and skipped["C7"] == import_queue.SHAPE_VETO


PAIRS = [("来", "去"), ("红", "蓝"), ("流入", "流出"), ("Inward", "Outward"), ("主卡", "附卡"), ("柜台", "网银"), ("本人", "他人"),
         ("Deposit", "Withdrawal"), ("Money in", "Money out")]


@pytest.mark.parametrize("one, other", PAIRS)
def test_two_unknown_words_may_be_the_directions_and_the_program_never_accepts_them(client, make_case, one, other):
    # Though every row joins its balances as one reading of the words says: the program does not know the words.
    left, cells = 1000, []
    for i in range(1, 25):
        left += 1 if i % 2 else -1
        cells.append([f"2026-01-{i:02d} 10:00:00", "SYN-A", "SYN-B", one if i % 2 else other, "1.00", f"{left}.00"])
    lines = [["交易时间", "本方账号", "对方账号", "标记", "交易金额", "余额"], *cells]
    case = make_case()
    view = preview(client, case, "\n".join(map(",".join, lines)).encode() + b"\n")
    layout = import_queue._layout(case, view["import_id"], view)
    asks, _ = import_queue.plan(case, view["import_id"], view, layout=layout)
    [scope] = [scope for _p, key, _c, scope, _h in asks if key[2] == "C4"]
    assert scope["fields"] == ("direction",) and scope["unread"] == {}
    session, manifest, revision, *_ = layout
    region = import_queue._whole_region(case, view["import_id"], {
        "source_sha256": session["sha256"], "member_path": "table.csv", "header_row": 1,
        "region_last_row": 25, "preview_revision": revision})
    assert region.rows and import_assessed.verify(region, "direction", 4, imports._table_profile(session)).status == "refuted"


@pytest.mark.parametrize("one, other", [
    ("人民币", "美元"), ("CNY", "USD"), ("成功", "失败"), ("是", "否"), ("Y", "N待"), ("货款一批次入库结算", "运费"),
    ("6222", "6217"), ("1.00", "2.00")])
def test_two_values_with_a_known_meaning_are_not_offered_as_the_directions(client, make_case, one, other):
    asked, _, _ = _plan(client, make_case, _table(["标记"], [[one if i % 2 else other] for i in range(1, 13)], drop=("收支标志",)))
    assert "direction" not in asked.get("C6", {"fields": ()})["fields"]


@pytest.mark.usefixtures("remark_headings_left_open")
@pytest.mark.parametrize("heading, field, one, other", [
    ("柜台通道信息", "channel", "柜台", "网银"), ("业务事由", "summary", "货款", "运费"),
    # One word a rule knows as a direction does not make the other one its opposite.
    ("业务事由", "summary", "收入", "货款"), ("柜台通道信息", "channel", "收", "网银")])
def test_two_words_under_a_heading_that_names_another_use_are_that(client, make_case, heading, field, one, other):
    asked, _, _ = _plan(client, make_case, _table([heading], [[one if i % 2 else other] for i in range(12)], drop=("收支标志",)))
    assert asked["C6"]["fields"] == (field,)


@pytest.mark.usefixtures("remark_headings_left_open")
@pytest.mark.parametrize("known, heading, one, other", [
    ("交易渠道", "柜台通道信息", "柜台", "网银"), ("摘要", "业务事由", "货款", "运费"), ("摘要", "网点备注", "柜面", "大厅")])
def test_that_use_being_taken_does_not_make_them_directions(client, make_case, known, heading, one, other):
    cells = [["转账", one if i % 2 else other] for i in range(12)]
    asked, skipped, _ = _plan(client, make_case, _table([known, heading], cells, drop=("收支标志",)))
    assert "C7" not in asked and skipped["C7"] == import_queue.SHAPE_VETO


@pytest.mark.usefixtures("remark_headings_left_open")
def test_a_column_whose_first_rows_are_blank_keeps_every_use_its_heading_leaves(client, make_case, monkeypatch):
    monkeypatch.setattr(import_options, "survey", lambda *_: {})
    cells = [["" if i < 12 else "借" if i % 2 else "贷"] for i in range(24)]
    asked, _, _ = _plan(client, make_case, _table(["业务事由"], cells, drop=("收支标志",)))
    assert set(asked["C6"]["fields"]) == {"direction", "summary"}


def test_three_words_are_no_pair_of_directions(client, make_case):
    asked, _, _ = _plan(client, make_case, _table(["标记"], [["来去回"[i % 3]] for i in range(12)], drop=("收支标志",)))
    assert "direction" not in asked.get("C6", {"fields": ()})["fields"]


def test_a_day_first_date_is_a_time_before_its_order_is_known():
    column = import_options.Column(("trade_time",))
    for row, text in enumerate(("03/04/2026", "05/04/2026"), 2):
        column.add(row, text)
    assert column.allows("trade_time") and column.stated("trade_time") is None


def test_a_formula_leaves_every_use_open_and_first_rows_alone_refute_only_what_none_fits():
    column = import_options.Column(("amount",))
    column.add(2, "=A1+B1")
    column.add(3, "货款")
    assert column.allows("amount") and not column.blank and column.stated("amount").cells == 1
    column = import_options.Column(("amount",))
    column.add(2, "", "formula")
    assert column.allows("amount") and not column.blank and column.stated("amount") is None
    part = import_options.Column(("amount",))
    for row, text in enumerate(("1.00", "待补", "待补", "待补"), 2):
        part.add(row, text)
    assert part.allows("amount", whole=False) and not part.allows("amount")


@pytest.mark.usefixtures("remark_headings_left_open")
def test_a_region_that_cannot_be_read_whole_is_judged_by_its_first_rows(client, make_case, monkeypatch):
    monkeypatch.setattr(import_options, "survey", lambda *_: {})
    asked, skipped, texts = _plan(client, make_case, _table(
        ["业务事由", "资金币别代号"], [["12.00" if i == 2 else "货款", "成功"] for i in range(1, 13)]))
    assert asked["C7"]["fields"] == ("summary",) and "整列核对" not in texts["C7"]
    assert skipped["C8"] == import_queue.SHAPE_VETO


@pytest.mark.usefixtures("remark_headings_left_open")
def test_each_table_of_a_file_is_read_in_its_own_columns(client, make_case):
    first = _table(["业务事由"], [["货款"]] * 12)
    second = _table(["业务事由"], [["12.00"]] * 12).replace(b"2026-01", b"2026-03")
    case = make_case()
    view = preview(client, case, first + second)
    asks, skipped = import_queue.plan(case, view["import_id"], view)
    assert [key[1] for _p, key, *_ in asks if key[2] == "C7"] == [1]
    assert [(key[1], reason) for _p, key, reason in skipped if key[2] == "C7"] == [(14, import_queue.SHAPE_VETO)]


@pytest.mark.usefixtures("remark_headings_left_open")
@pytest.mark.parametrize("heading, field, values", [
    ("业务事由", "summary", ["货款", "货款", "20260105001"]), ("业务事由", "summary", ["1200", "3400", "房租"]),
    ("柜台通道信息", "channel", ["01", "02", "07"]), ("柜台通道信息", "channel", ["网银", "ATM", "0107"])])
def test_ordinary_values_of_a_text_column_keep_its_use(client, make_case, heading, field, values):
    cells = [[values[i % len(values)].format(i=i, c=chr(65 + i))] for i in range(1, 25)]
    asked, _, _ = _plan(client, make_case, _table([heading], cells))
    assert asked["C7"]["fields"] == (field,)


@pytest.mark.parametrize("values", [["N{i:05d}", "\\N", "NaN"], ["网银{i:05d}"], ["AB{c}K"], ["7000{i:04d}"]])
def test_a_serial_number_is_left_to_the_user_and_never_asked(client, make_case, values):
    # The program has no check that could take the answer: numbers of accounts, codes and rows differ from row to row too.
    assert "trade_no" not in import_assessed.FIELDS
    cells = [[values[i % len(values)].format(i=i, c=chr(65 + i))] for i in range(1, 25)]
    asked, skipped, _ = _plan(client, make_case, _table(["账务流水标识"], cells))
    assert "C7" not in asked and skipped["C7"] == import_queue.RULE_ONLY


def test_a_blank_column_speaks_for_no_use():
    assert not import_options.Column(("amount",)).speaks_for("amount")


def test_what_the_reader_cannot_judge_counts_neither_way(client, make_case):
    from datetime import datetime
    from io import BytesIO

    from openpyxl import Workbook

    book = Workbook()
    book.active.append(["业务时间戳", *HEAD[1:]])
    for i in range(1, 13):
        book.active.append([datetime(2026, 1, i, 10, 5), "SYN-A", "SYN-B", "收入", "1.00", f"{i}.00"])
    book.save(out := BytesIO())
    asked, _, texts = _plan(client, make_case, out.getvalue(), "table.xlsx")
    assert asked["C1"]["fields"] == ("trade_time",) and "整列核对" not in texts["C1"]
    column = import_options.Column(("balance",))
    for row, text in enumerate(("12345678", "100.00", "200.00"), 2):
        column.add(row, text)
    assert column.allows("balance") and column.stated("balance") is None
    column = import_options.Column(("balance",))
    column.add(2, "12345678")
    assert not column.allows("balance")


def test_a_survey_stops_when_its_preview_is_no_longer_the_live_one(client, make_case):
    from app.services import imports

    case = make_case()
    view = preview(client, case, _table(["业务事由"], [["货款"]] * 12))
    # A current preview can still be surveyed, but the rule already settled this physical column.
    assert view["mapping"]["summary"] == "业务事由"
    assert import_queue.plan(case, view["import_id"], view) == ([], [])
    session = imports._session(case, view["import_id"])
    member = view["table_summary"]["members"][0]["member_path"]
    wanted = {(member, 1): (13, {7: ("summary",)})}
    assert import_options.survey(session, wanted)[member, 1][7].written == 12
    assert import_options.survey(session, wanted, lambda: False) == {}


def test_a_row_counter_is_neither_asked_about_nor_left_open(client, make_case):
    asked, skipped, _ = _plan(client, make_case, _table(["流水序号"], [[str(i)] for i in range(1, 25)]))
    assert "C7" not in asked and "C7" not in skipped


def test_a_column_of_serials_with_one_short_number_is_not_offered_as_the_amount():
    column = import_options.Column(("amount",))
    for row in range(2, 220):
        column.add(row, f"900{row:08d}")
    column.add(220, "1234567")
    assert not column.speaks_for("amount")
