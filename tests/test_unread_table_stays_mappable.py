"""A table that no heading places keeps its columns open to a choice (table-structure-reading-v17)."""
import io

import pytest

from app import table_import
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
