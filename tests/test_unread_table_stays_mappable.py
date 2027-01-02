"""A table that no heading places keeps its columns open to a choice (table-structure-reading-v17)."""
import io

import pytest

from app import db, table_import, table_structure_reading
from app.services import upgrade_reread
from test_automatic_table_import import preview
from test_folder_evidence import complete

HEAD = ["交易时间", "SYN归属号", "借贷标志", "交易金额", "余额", "对方账号", "对方户名"]


def _file(head=HEAD, own=True):
    rows, balance = [], 1000
    for n in range(12):
        balance += -10 if n % 3 else 10
        row = [f"2026-01-{n + 1:02d} 10:00:00", "6200000000000701", "借" if n % 3 else "贷", "10.00", f"{balance}.00",
               f"62000000000008{n:02d}", f"合成乙{n}"]
        rows.append(row if own else [row[0], *row[2:]])
    return "\n".join(",".join(row) for row in [head if own else [head[0], *head[2:]], *rows]).encode()


def _choose(client, case, view, **mapping):
    ready = view.get("ready_evidence") or view["layout_review"]
    return client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview", json={
        "mode": view["mode"], "mapping": {**view["mapping"], **mapping}, "ready_revision": ready["revision"]})


def test_a_table_whose_own_account_no_heading_names_is_booked_once_the_user_chooses_the_column(client, make_case):
    case = make_case()
    view = preview(client, case, _file(), "synthetic.csv")
    [document] = view["table_summary"]["documents"]
    assert document["columns"] == HEAD and view["table_summary"]["accepted"] == 0
    chosen = _choose(client, case, view, self_account="SYN归属号")
    assert chosen.status_code == 200, chosen.text
    job = complete(client, case, chosen.json(), ready=True)
    assert (job["stage"], job["result"]["ok"]) == ("done", 12)
    flows = client.get(f"/api/v1/cases/{case}/flows").json()["items"]
    assert sorted(flow["payer_account"] == "6200000000000701" for flow in flows) == [False] * 4 + [True] * 8


def test_nothing_is_counted_before_the_choice(client, make_case):
    case = make_case()
    job = complete(client, case, preview(client, case, _file(), "synthetic.csv"), ready=True)
    assert (job["stage"], job["result"]["ok"]) == ("done", 0)
    assert client.get(f"/api/v1/cases/{case}/flows").json()["items"] == []


def test_a_table_without_any_own_account_stays_out(client, make_case):
    case = make_case()
    view = preview(client, case, _file(own=False), "synthetic.csv")
    chosen = _choose(client, case, view, trade_time="交易时间", amount="交易金额", direction="借贷标志")
    assert chosen.status_code == 200, chosen.text
    job = complete(client, case, chosen.json(), ready=True)
    assert (job["stage"], job["result"]["ok"]) == ("done", 0)


@pytest.mark.parametrize("head", [
    ["账号", "户名", "开户日期", "账户状态", "余额"], ["交易时间", "借贷标志", "笔数", "合计金额", "余额"],
    ["交易时间", "SYN归属号", "借贷标志", "交易金额", "余额"]])
def test_no_file_gains_a_posting_by_itself(head):
    """An account list, a summary, a statement of nobody: open to a choice, never counted without one."""
    values = {"账号": "6200000000000701", "户名": "合成甲", "开户日期": "2020-01-02", "账户状态": "正常", "余额": "100.00",
              "交易时间": "2026-01-02 10:00:00", "借贷标志": "借", "笔数": "3", "合计金额": "30.00", "交易金额": "10.00", "SYN归属号": "6200000000000701"}
    data = "\n".join(",".join(row) for row in [head, *[[values[name] for name in head]] * 4]).encode()
    for version in (16, True):
        assert table_import.parse(io.BytesIO(data), suffix=".csv", _structure_reading=version, _amount_sign=True,
                              _retain_physical_csv=True, _auto_event_profile=True)["rows"] == []


@pytest.mark.parametrize("version, source_only", [(16, True), (17, False)])
def test_an_earlier_reading_replays_as_the_source_it_was_kept_as(version, source_only):
    plan = table_import.parse(io.BytesIO(_file()), suffix=".csv", _structure_reading=version, _amount_sign=True,
                              _retain_physical_csv=True, _auto_event_profile=True)
    assert plan["rows"] == [] and (plan["profile"] == table_import.CSV_ALIGNED_DIRECTION_SOURCE_PROFILE) == source_only


BARE = "\n".join(["交易时间,SYN归属号,借贷标志,SYN发生,余额",
                  *(f"2026-01-0{n} 10:00:00,6200000000000701,借,10.00,{1000 - 10 * n}.00" for n in range(1, 7))]).encode()


def test_a_table_without_a_located_heading_row_stays_the_source_it_was():
    """No column could be chosen there; the source reading shows its headings."""
    plan = table_import.parse(io.BytesIO(BARE), suffix=".csv", _structure_reading=True, _amount_sign=True,
                              _retain_physical_csv=True, _auto_event_profile=True)
    assert plan["profile"] == table_import.CSV_ALIGNED_DIRECTION_SOURCE_PROFILE


@pytest.mark.parametrize("content", [_file(), BARE], ids=["heading row", "none"])
def test_an_original_stored_as_a_source_is_not_changed_by_the_upgrade(client, make_case, monkeypatch, content):
    case = make_case()
    with monkeypatch.context() as earlier:
        earlier.setattr(table_structure_reading, "mappable_when_unread", lambda: False)
        earlier.setattr(upgrade_reread, "REREAD_GENERATION", 65)
        assert complete(client, case, preview(client, case, content, "synthetic.csv"), ready=True)["stage"] == "done"
    assert upgrade_reread.run_pending()["reread"] == 1
    listed = [item["reason"] for item in client.get(f"/api/v1/cases/{case}/reread").json().get("needs_review") or ()]
    assert listed == ["reread_needs_review"]
    assert [row["parser_version"] for row in db.q_raw("select parser_version from import_sources where case_id=?", [case])] == [
        table_import.CSV_ALIGNED_DIRECTION_SOURCE_PROFILE]
    assert client.get(f"/api/v1/cases/{case}/flows").json()["items"] == []


@pytest.mark.parametrize("taken", ["余额", "交易金额", "对方账号"])
def test_a_column_of_another_use_is_no_own_account(client, make_case, taken):
    case = make_case()
    refused = _choose(client, case, preview(client, case, _file(), "synthetic.csv"), self_account=taken)
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid_mapping"


def test_a_statement_that_names_only_the_payer_may_mean_its_own_account(client, make_case):
    rows = [f"2026-01-0{n} 10:00:00,借,10.00,{1000 - 10 * n}.00,6200000000000701" for n in range(1, 7)]
    case = make_case()
    view = preview(client, case, "\n".join(["交易时间,借贷标志,交易金额,余额,付款方账号", *rows]).encode(), "synthetic.csv")
    chosen = _choose(client, case, view, self_account="付款方账号")
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["table_summary"]["accepted"] == 6


def test_a_clock_in_a_column_of_its_own_can_be_chosen(client, make_case):
    """记账日期 holds the day and 交易时间 only the clock: the user names both."""
    rows = [f"2026-01-0{n},10:0{n}:00,6200000000000701,借,10.00,{1000 - 10 * n}.00" for n in range(1, 7)]
    case = make_case()
    view = preview(client, case, "\n".join(["记账日期,交易时间,账号,借贷标志,交易金额,余额", *rows]).encode(), "synthetic.csv")
    chosen = _choose(client, case, view, trade_time="记账日期", time_part="交易时间")
    assert chosen.status_code == 200, chosen.text
    job = complete(client, case, chosen.json(), ready=True)
    assert (job["stage"], job["result"]["ok"]) == ("done", 6)
    flows = client.get(f"/api/v1/cases/{case}/flows").json()["items"]
    assert {flow["trade_time"] for flow in flows} == {f"2026-01-0{n} 10:0{n}:00" for n in range(1, 7)}


DAY_AND_CLOCK = {"trade_time": "记账日期", "time_part": "交易时间", "self_account": "账号", "direction": "借贷标志",
                 "amount": "交易金额", "balance": "余额"}


def _day_and_clock(cells, *, version=True, chosen=DAY_AND_CLOCK, head="记账日期,交易时间"):
    lines = [f"{head},账号,借贷标志,交易金额,余额", *(
        f"{day},{clock},6200000000000701,借,10.00,{990 - 10 * n}.00" for n, (day, clock) in enumerate(cells))]
    plan = table_import.parse(io.BytesIO("\n".join(lines).encode()), suffix=".csv", _structure_reading=version, _amount_sign=True,
                              mode="B" if chosen else None, mapping=chosen, _manual_mapping_evidence=bool(chosen))
    return [str(row["trade_time"]) for row in plan["rows"]], [record["disposition"] for record in plan["records"]]


def test_a_posting_day_is_the_day_of_a_clock_only_where_the_user_names_both():
    cells = [("2026-01-02", "10:02:00"), ("2026-01-03", ""), ("", "10:04:00"), ("2026-01-05", "10:05:00")]
    booked = ["2026-01-02 10:02:00", "2026-01-05 10:05:00"]
    assert _day_and_clock(cells) == (booked, ["accepted", "unresolved", "unresolved", "accepted"])
    # Nobody chose: the payment counts by its posting day, the clock stays unknown (ruling P1 of 2026-12-28).
    assert _day_and_clock(cells, chosen=None) == (["2026-01-02 00:00:00", "2026-01-05 00:00:00"], ["accepted", "unresolved", "unresolved", "accepted"])
    # An earlier reading replays as it was: nothing is borrowed.
    assert _day_and_clock(cells, chosen=None, version=18)[0] == _day_and_clock(cells, version=18)[0] == []


def test_a_time_written_whole_is_kept_beside_the_chosen_day():
    """The chosen day never replaces the day a transaction time writes itself."""
    assert _day_and_clock([("2026-01-02", "2026-01-01 23:50:00")] * 2) == ([], ["unresolved"] * 2)


@pytest.mark.parametrize("own", ["2026-01-01", ""])
def test_a_table_with_a_transaction_day_of_its_own_borrows_none(own):
    """A row that names another day than the posting keeps its own; one that names none counts by its posting day
    without a clock (ruling P1 of 2026-12-28), and an earlier reading holds it as before."""
    chosen, plain = (_day_and_clock([(f"{own},2026-01-02", "10:02:00")] * 2, chosen=choice, head="交易日期,记账日期,交易时间")
                     for choice in (DAY_AND_CLOCK, None))
    assert chosen == plain == ((["2026-01-01 10:02:00"] if own else ["2026-01-02 00:00:00"]) * 2, ["accepted"] * 2)
    if not own:
        for choice in (DAY_AND_CLOCK, None):
            assert _day_and_clock([(",2026-01-02", "10:02:00")] * 2, chosen=choice, head="交易日期,记账日期,交易时间", version=18) == ([], ["unresolved"] * 2)


def test_the_mapping_a_preview_stores_reads_as_the_one_submitted():
    """The only time column is stored with the mapping although the user named the clock alone."""
    alone = {field: column for field, column in DAY_AND_CLOCK.items() if field != "trade_time"} | {"time_part": "办理时刻"}
    head, cells = "记账日期,办理时刻", [("2026-01-02", "10:02:00")] * 2
    submitted = _day_and_clock(cells, chosen=alone, head=head)
    assert submitted == _day_and_clock(cells, chosen={**alone, "trade_time": "记账日期"}, head=head)
    assert submitted == (["2026-01-02 10:02:00"] * 2, ["accepted"] * 2)
