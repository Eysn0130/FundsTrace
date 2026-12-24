"""What the preview says can go in goes in, whatever a counterparty bank name heading was read as. Synthetic rows."""
import json

import pytest

from app import db, import_preview_cache, table_import, table_mapping
from test_automatic_table_import import preview
from test_folder_evidence import complete

HEAD = ["交易时间", "本方账号", "对方账号", "收支标志", "交易金额", "余额", "摘要"]
ROWS = [["2026-01-01 10:01:00", "SYN-A", "SYN-B", "支出", "10.00", "90.00", "货款"],
        ["2026-01-01 10:02:00", "SYN-A", "SYN-C", "收入", "30.00", "120.00", "退款"],
        ["2026-01-01 10:03:00", "SYN-A", "SYN-C", "收入", "5.00", "125.00", "退款"],
        ["2026-01-01 10:04:00", "SYN-A", "SYN-C", "收入", "0.00", "125.00", "结息"]]


def _tsv(heading, filled=1):
    return "\n".join("\t".join(line) for line in [
        [*HEAD, heading, "开户机构名称"],
        *[[*row, "合成支行" if i < filled else "", "合成机构" if i < 3 else ""] for i, row in enumerate(ROWS)]]).encode()


@pytest.mark.parametrize("restarted", [False, True])
@pytest.mark.parametrize("heading", sorted(table_mapping._REPORTED_COUNTER_BANK_NAMES))
def test_a_preview_that_can_go_in_is_committed_under_every_such_heading(client, make_case, heading, restarted):
    case = make_case()
    view = preview(client, case, _tsv(heading), filename="合成.tsv")
    assert view["automatic"] is True and view["table_summary"]["accepted"] == 3
    if restarted:
        import_preview_cache.discard()
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    assert sorted((row["trade_time"], row["amount"]) for row in rows if row["amount"] != "0.00") == [
        (row[0], row[4]) for row in ROWS[:3]]


def test_a_preview_made_before_the_heading_was_checked_still_needs_a_new_one(client, make_case):
    case = make_case()
    view = preview(client, case, _tsv("交易对方行名"), filename="合成.tsv")
    [session] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(session["request_json"])
    del request[table_import.COUNTER_BANK_NAME_POLICY_KEY]
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), view["import_id"]])
    answer = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit", json={
        "mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
        "ready_revision": view["ready_evidence"]["revision"]})
    assert answer.status_code == 409 and answer.json()["error"]["code"] == "preview_changed"
