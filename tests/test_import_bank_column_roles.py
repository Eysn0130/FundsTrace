"""Only a bank's own physical field can supply its role on a ready statement."""
import io
import json

from openpyxl import Workbook
import pytest

from app import db, import_preview_cache, table_import
from app.services import imports
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_signed_amount_direction import _observations, _records


def _statement(label="对方银行名", *, zero=False):
    return (f"交易时间,本方账号,交易对方账号,收付标志,交易金额（分）,币种,对手行名,备注 [列8],对方开户行,{label},交易流水号,凭证号\n"
            f"2026-01-02 08:11:22,SYN-A,SYN-B,出,{0 if zero else 102},CNY,弱甲,摘要甲,开户甲,弱乙,T1,T1\n"
            "2026-01-02 09:11:22,SYN-A,SYN-C,进,576,USD,弱丙,摘要乙,开户乙,弱丁,T2,V2\n").encode()


def _selection(view, **edits):
    return {"mode": view["mode"], "mapping": {**view["mapping"], **edits},
            "ready_revision": view["layout_review"]["revision"]}


@pytest.mark.parametrize("heading,field,position", [
    ("可用余额", "counter_account", 10), ("本方账户可用余额", "self_card", 10),
    ("账户当前余额", "counter_bank", 10), ("对方账户币种代码", "counter_account", 10),
    ("对方银行名", "counter_bank", 10), ("交易对手方行名", "counter_card", 10),
    ("对方行名称", "self_card", 10), ("对 手＿银行 名", "counter_account", 10),
    ("对手行名", "self_account", 7), ("对手行名", "counter_bank", 10),
    ("对方银行名", "counter_account", 9), ("对方银行名", "self_account", 9),
    ("对方银行名", "counter_card", 9), ("对方银行名", "counter_bank", 3),
    ("本方开户行", "self_account", 10), ("银行名称", "counter_account", 10),
    ("我行名称", "counter_bank", 10), ("开户银行名称", "self_card", 10),
    ("对方银行账号开户行", "counter_account", 10), ("对方银行卡号", "counter_bank", 10),
])
def test_bad_repreview_keeps_the_previous_revision(client, make_case, heading, field, position):
    cid = make_case()
    view = preview(client, cid, _statement(heading))
    url = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    assert not view["automatic"] and view["table_summary"]["accepted"] == 1
    chosen = _selection(view, **{field: view["columns"][position - 1]})
    response = client.post(url + "/preview", json=chosen)
    assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_mapping"
    assert client.post(url + "/commit", json=chosen).status_code == 409
    assert not _observations(client, cid)
    good = client.post(url + "/preview", json=_selection(view, summary="备注 [列8]")).raise_for_status().json()
    assert good["mapping"]["counter_bank"] == "对方开户行"
    assert good["mapping"]["counter_account"] == "交易对方账号"


@pytest.mark.parametrize("marked,zero", [(True, False), (False, False), (True, True)])
def test_saved_bank_and_account_swap_requires_refresh(client, make_case, marked, zero):
    cid = make_case()
    blob = _statement(zero=zero)
    view = preview(client, cid, blob)
    url = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    current = client.post(url + "/preview", json=_selection(view, summary="备注 [列8]")).raise_for_status().json()
    stale = _selection(current, counter_account="对方开户行", counter_bank="交易对方账号")
    [row] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    saved = json.loads(row["request_json"])
    saved["mapping"] = stale["mapping"]
    if not marked:
        saved.pop(table_import.COUNTER_BANK_NAME_POLICY_KEY)
    db.x("update import_sessions set request_json=?, mapping_json=? where import_id=?",
         [json.dumps(saved), json.dumps(saved["mapping"]), view["import_id"]])
    import_preview_cache.discard(view["import_id"])
    response = client.post(url + "/commit", json=stale)
    assert response.status_code == 409 and response.json()["error"]["code"] == "preview_changed"
    assert not _observations(client, cid)
    corrected = client.post(url + "/preview", json=stale).raise_for_status().json()
    assert corrected["mapping"] == current["mapping"]
    assert client.post(url + "/commit", json=stale).status_code == 409
    job = complete(client, cid, corrected, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == (0 if zero else 1)
    [row] = _observations(client, cid)
    assert (row["payer_account"], row["payee_account"], row["payee_bank"], row["summary"],
            row["amount"], row["currency"]) == ("SYN-A", "SYN-B", "开户甲", "摘要甲", "0.00" if zero else "1.02", "CNY")
    assert bool(row.get("source_ledger")) == zero
    assert _records(client, cid, corrected)[3]["disposition"] == "unresolved"


def test_legacy_cannot_move_an_opening_bank_to_an_account(client, make_case):
    cid = make_case()
    blob = _statement().replace("对方开户行".encode(), "交易对方账号开户行".encode())
    view = client.post("/api/import/preview", params={"case_id": cid},
                       files={"file": ("synthetic.csv", blob)}).raise_for_status().json()
    old = dict(view["mapping"])
    old["counter_account"] = old.pop("counter_bank")
    response = client.post("/api/import/repreview", json={
        "mode": view["mode"], "mapping": old, "case_id": cid, "import_id": view["import_id"]})
    assert response.status_code == 422 and not _observations(client, cid)
    assert complete(client, cid, view, legacy=True)["result"]["ok"] == 1
    [row] = _observations(client, cid)
    assert (row["payee_account"], row["payee_bank"]) == ("SYN-B", "开户甲")


@pytest.mark.parametrize("saved", [False, True])
@pytest.mark.parametrize("attribute", ["对手行名", "账户余额 单位：元", "账户余额：人民币（元）", "账户余额 单位=元"])
def test_layout_checks_the_second_sheet_before_saving_or_reusing_it(client, make_case, saved, attribute):
    book = Workbook()
    for day, sheet in enumerate((book.active, book.create_sheet("Second")), 1):
        sheet.append(["交易时间", "本方账号", "往来编号", "收付标志", "交易金额", attribute, "补充"])
        sheet.append([f"2026-01-0{day} 11:12:13", "SYN-A", f"SYN-B{day}", "出", "3.45",
                      "弱行" if attribute == "对手行名" else "4444.25", "说明"])
    buf = io.BytesIO()
    book.save(buf)
    book.close()
    cid = make_case()
    view = preview(client, cid, buf.getvalue(), "regions.xlsx")
    url = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    layout = view["layout_review"]
    fields = dict(trade_time=1, self_account=2, counter_account=3, direction=4, amount=5, summary=7)
    regions = [dict(member_path=member["member_path"], header_row=1, last_row=2, mode="B", mapping=dict(fields))
               for member in layout["members"]]
    assert len(regions) == 2
    payload = dict(revision=layout["revision"], confirmed=True, regions=regions)
    if saved:
        previous = client.post(url + "/layout-review/apply", json=payload).raise_for_status().json()
        [row] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
        request = json.loads(row["request_json"])
        request[imports._CONFIRMED_LAYOUT]["regions"][1]["mapping"]["counter_account"] = 6
        db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), view["import_id"]])
        for action in ("/preview", "/commit"):
            assert client.post(url + action, json=_selection(previous)).status_code == 409
        payload["revision"] = previous["layout_review"]["revision"]
    else:
        regions[1]["mapping"]["counter_account"] = 6
        assert client.post(url + "/layout-review/apply", json=payload).status_code == 422
        regions[1]["mapping"]["counter_account"] = 3
    assert not _observations(client, cid)
    good = client.post(url + "/layout-review/apply", json=payload).raise_for_status().json()
    assert good["layout_applied"]
    assert complete(client, cid, good, ready=True)["result"]["ok"] == 2
    assert sorted((r["payee_account"], r["summary"]) for r in _observations(client, cid)) == [
        ("SYN-B1", "说明"), ("SYN-B2", "说明")]


def test_bank_instruments_and_the_selected_duplicate_memo_remain_distinct(client, make_case):
    cid = make_case()
    blob = ("交易时间,本方账号,对方银行账号,收付标志,交易金额,对手行名,对方开户行,备注 [列8],"
            "对方银行卡号,银行附言,银行附言\n"
            "2026-02-01 12:00:00,SYN-A,SYN-B,出,1.23,弱甲,开户甲,其他说明,SYN-CARD,未选,手选\n").encode()
    view = preview(client, cid, blob)
    url = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = _selection(view, counter_account="对方银行账号", counter_card="对方银行卡号", summary="银行附言 [列11]")
    good = client.post(url + "/preview", json=body).raise_for_status().json()
    assert good["mapping"]["counter_card"] == "对方银行卡号"
    assert good["mapping"]["counter_account"] == "对方银行账号"
    assert good["mapping"]["counter_bank"] == "对方开户行"
    assert good["mapping"]["summary"] == "银行附言 [列11]"
    import_preview_cache.discard(view["import_id"])
    assert complete(client, cid, good, ready=True)["result"]["ok"] == 1
    [row] = _observations(client, cid)
    assert (row["payer_account"], row["payee_account"], row["payee_bank"], row["summary"]) == (
        "SYN-A", "SYN-B", "开户甲", "手选")
    assert client.get(f"/api/v1/cases/{cid}/sources/{view['import_id']}/file").content == blob
