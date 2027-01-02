"""A payment and its expressly cited reversal on statements naming both ends."""
import io
import zipfile

import pytest

from app import account_identity, source_ledger
from test_cross_source_support import cold_reopen
from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted


def _originals():
    debit = transaction("SYN-A", 交易流水号="SYN-4-SYN-A", 跨账簿事件参考号="SYN-E4",
                        交易时间="2026-02-04 10:00:00", 交易金额="10.01", 交易币种="CNY",
                        付款账号="SYN-A", 收款账号="SYN-B", 本笔交易后账面余额="89.99", 记账顺序号="4")
    debit["摘要"] = "转账"
    back = dict(debit, 交易时间="2026-02-04 10:06:00", 付款账号="SYN-B", 收款账号="SYN-A",
                交易流水号="SYN-RETURN113", 摘要="冲正 原交易流水号：SYN-4-SYN-A", 跨账簿事件参考号="",
                本笔交易后账面余额="100.00", 记账顺序号="5")
    return debit, back


def _upload(client, cid, members, *, zipped=False):
    view, receipt = accepted(client, cid, members, scope_bank=None, zipped=zipped)
    _settle(cid)
    return view, receipt


def _settle(cid):
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and account_identity.unread(int(cid)) is None


def _get(client, cid, path, **params):
    response = client.get(f"/api/v1/cases/{cid}/{path}", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _member(client, cid, source_id, name):
    raw = client.get(f"/api/v1/cases/{cid}/sources/{source_id}/file")
    assert raw.status_code == 200
    with zipfile.ZipFile(io.BytesIO(raw.content)) as original:
        return original.read(name)


def _paired(client, cid, debit, back):
    page = _get(client, cid, "flows", granularity="observations")
    assert (page["cnt"], page["amount_totals"]) == (0, [])
    assert page["total"] == len(page["items"]) == 2
    rows = {row["trade_no"]: row for row in page["items"]}
    for expected, signed, way in ((debit, "-10.01", "out"), (back, "10.01", "in")):
        row = rows[expected["交易流水号"]]
        assert (row["raw_payer_account"], row["raw_payee_account"]) == (expected["付款账号"], expected["收款账号"])
        assert (row["amount"], row["currency"], row["balance"]) == ("10.01", "CNY", expected["本笔交易后账面余额"])
        assert (row["trade_time"], row["summary"]) == (expected["交易时间"], expected["摘要"])
        ledger = row["source_ledger"]
        assert (ledger["economic_effect"], ledger["economic_amount"]) == ("paired_cancellation", "0.00")
        assert (ledger["direction"], ledger["signed_amount"], ledger["self_account"]) == (way, signed, "SYN-A")
    assert source_ledger.reversal_counts(int(cid))["possible_reversal"] == 0
    return rows


@pytest.mark.parametrize("layout", ["single", "separate", "joint", "zip"])
@pytest.mark.parametrize("back_first", [False, True], ids=["debit-first", "return-first"])
def test_cited_return_on_the_same_book_counts_neither_row(client, make_case, layout, back_first):
    cid = make_case()
    debit, back = _originals()
    rows = [back, debit] if back_first else [debit, back]
    files = [(row["交易流水号"] + ".csv", csv_rows([row])) for row in rows]
    if layout == "single":
        single, _ = _upload(client, cid, [("both.csv", csv_rows(rows))])
    elif layout == "separate":
        for member in files:
            _upload(client, cid, [member])
    else:
        _upload(client, cid, files, zipped=layout == "zip")

    # The second entry names the first, swaps both ends and restores A's
    # 100.00 balance exactly. Neither is an independent payment.
    stats = _get(client, cid, "stats")
    assert (stats["flows"], stats["amount_total"], stats["amount_totals"]) == (0, "0.00", [])
    if layout == "single":
        assert _get(client, cid, "flows")["items"] == []
        source_id = single["import_id"]
        records = _get(client, cid, f"imports/{source_id}/records")["items"]
        assert len(records) == 2
        for record in records:
            assert (record["disposition"], record["reason_code"]) == ("non_transaction", "reversal_pair")
            position = record["source_row"]
            assert record["details"]["reversal_role"] == ("reversal" if rows[position - 2] == back else "reversed")
            assert record["details"]["reversal_pair_row"] == str(5 - position)
        assert _member(client, cid, source_id, "both.csv") == csv_rows(rows)
        return
    # A later derivation leaves both original observations available.
    assert stats["source_ledger"]["paired_count"] == 2
    assert stats["certainty"]["confirmed"]["cnt"] == stats["certainty"]["open"]["cnt"] == 0
    assert stats["funds"]["observation_count"] == 0
    assert stats["event_summary"]["excluded_reference_entries"] == 1
    old = client.get("/api/stats", params={"case_id": cid}).raise_for_status().json()
    assert (old["flows"], old["amount_totals"], old["source_ledger"]) == (0, [], stats["source_ledger"])
    shown = _paired(client, cid, debit, back)
    for index, row in enumerate(rows):
        item = shown[row["交易流水号"]]
        [source] = _get(client, cid, f"flows/{item['id']}/sources")["items"]
        name, data = files[index]
        assert (source["member_path"], source["member_row"], source["source_available"]) == (name, 2, True)
        source_id = source["source_id"]
        journal = _get(client, cid, f"imports/{source_id}/records", member_path=name, source_row=2)
        [record] = journal["items"]
        assert record["disposition"] == "imported" and record["flow_id"] == item["id"]
        assert record["record_no"] == source["source_row"]
        assert _member(client, cid, source_id, name) == data
        note = source_ledger.direction_question_note(int(cid), int(item["id"]))
        assert files[1 - index][0] in note and "第 2 行" in note and "同一对冲正" in note


def _files(*rows):
    return [(f"part-{index}.csv", csv_rows([row])) for index, row in enumerate(rows, 1)]


def _money(client, cid, count, **totals):
    expected = [{"currency": code, "amount": amount} for code, amount in sorted(totals.items())]
    stats = _get(client, cid, "stats")
    assert (stats["flows"], stats["amount_totals"]) == (count, expected)
    page = _get(client, cid, "flows")
    assert (page["cnt"], page["amount_totals"]) == (count, expected)
    return page["items"]


def _withdraw(client, cid, receipt):
    response = client.delete(f"/api/batches/{receipt['batch_id']}", params={"case_id": cid})
    assert response.status_code == 200, response.text
    _settle(cid)


@pytest.mark.parametrize("change", [
    pytest.param({"付款账号": "SYN-C"}, id="other-party"),
    pytest.param({"本方账号": "SYN-B"}, id="other-book"),
    pytest.param({"本方开户银行": "Other synthetic bank"}, id="other-own-bank"),
    pytest.param({"付款人开户行": "Synthetic other bank"}, id="other-bank"),
    pytest.param({"交易币种": "USD"}, id="other-currency"),
    pytest.param({"交易金额": "10.02"}, id="one-cent-more"),
    pytest.param({"交易时间": "2026-02-04 09:59:59"}, id="too-early"),
    pytest.param({"交易时间": "2026-02-04 10:00:00"}, id="tied-clock"),
    pytest.param({"交易时间": "2026-02-04 10:06:00+08:00"}, id="incomparable-clocks"),
    pytest.param({"本笔交易后账面余额": "79.98"}, id="balance-moved-away"),
    pytest.param({"摘要": "冲正 原交易流水号：SYN-4-SYN-C"}, id="wrong-number"),
    pytest.param({"摘要": "冲正 原交易流水号：SYN-4-SYN-A999"}, id="longer-number"),
    pytest.param({"摘要": "冲正 原交易流水号：SYN-OTHER-5", "交易流水号": "SYN-4-SYN-A"}, id="citation-over-serial"),
    pytest.param({"跨账簿事件参考号": "SYN-E4"}, id="conflicting-event"),
    pytest.param({"摘要": "冲正 原交易流水号：SYN-4-SYN-A；原交易编号：SYN-OTHER-5"}, id="second-claim"),
    pytest.param({"摘要": "冲正"}, id="no-link"),
    pytest.param({"是否冲正": "否"}, id="denied"),
    pytest.param({"摘要": "冲正失败 原交易流水号：SYN-4-SYN-A"}, id="failed-return"),
    pytest.param({"摘要": "冲正手续费 原交易流水号：SYN-4-SYN-A"}, id="charge"),
    pytest.param({"摘要": "冲正后重发 原交易流水号：SYN-4-SYN-A"}, id="reissued"),
    pytest.param({"摘要": "还款 原交易流水号：SYN-4-SYN-A"}, id="repayment"),
    pytest.param({"摘要": "冲正 原交易流水号：SYN-4-SYN-A；还款"}, id="also-repayment"),
    pytest.param({"摘要": "退款 原交易流水号：SYN-4-SYN-A"}, id="refund"),
    pytest.param({"摘要": "撤销预约 原交易流水号：SYN-4-SYN-A"}, id="cancelled-appointment"),
])
def test_a_number_or_a_round_trip_alone_cannot_remove_money(client, make_case, change):
    cid = make_case()
    debit, back = _originals()
    _upload(client, cid, _files(debit, dict(back, **change)))
    totals = ({"CNY": "10.01", "USD": "10.01"} if "交易币种" in change
              else {"CNY": "20.03" if "交易金额" in change else "20.02"})
    rows = _money(client, cid, 2, **totals)
    assert len(rows) == 2 and all(row["source_ledger"] is None for row in rows)


@pytest.mark.parametrize("change", [
    pytest.param({"摘要": "撤销 原交易流水号：SYN-4-SYN-A"}, id="transaction-cancelled"),
    pytest.param({"摘要": "原交易流水号：SYN-4-SYN-A", "交易类型": "冲正"}, id="word-in-type"),
    pytest.param({"摘要": "冲正", "交易流水号": "SYN-4-SYN-A"}, id="same-issued-number"),
])
def test_an_explicit_cancellation_can_name_its_payment_either_way(client, make_case, change):
    debit, back = _originals()
    cid = make_case()
    _upload(client, cid, _files(dict(back, **change), debit))
    rows = _money(client, cid, 0)
    assert len(rows) == 2 and all(row["source_ledger"]["economic_effect"] == "paired_cancellation" for row in rows)


@pytest.mark.parametrize("rival", ["original", "return", "failed", "unread", "unclear-owner", "unclear-party"])
def test_a_rival_reopens_only_its_pair_until_withdrawn(client, make_case, rival):
    cid = make_case()
    debit, back = _originals()
    _upload(client, cid, _files(debit, back))
    _paired(client, cid, debit, back)
    other = dict(debit, 交易时间="2026-02-04 09:00:00", 本笔交易后账面余额="100.00",
                 记账顺序号="3", 跨账簿事件参考号="")
    if rival == "return":
        other = dict(back, 交易时间="2026-02-04 11:00:00", 记账顺序号="6",
                     交易流水号="SYN-SECOND-RETURN", 本笔交易后账面余额="110.01")
    elif rival == "failed":
        other["交易状态"] = "失败"
    elif rival == "unread":
        other["交易时间"] = "2026-13-04 09:00:00"
    elif rival == "unclear-owner":
        other = {k: v for k, v in other.items() if k not in {"本方账号", "本方开户银行"}}
    elif rival == "unclear-party":
        other["收款账号"] = ""
    _, receipt = _upload(client, cid, [("rival.csv", csv_rows([other]))])
    if rival in {"unread", "failed"}:
        _money(client, cid, 2, CNY="20.02")
    else:
        _money(client, cid, 3, CNY="30.03")
    assert source_ledger.reversal_counts(int(cid))["possible_reversal"] >= 1
    _withdraw(client, cid, receipt)
    _paired(client, cid, debit, back)


@pytest.mark.parametrize("drop", ["debit", "return"])
def test_repeated_support_cold_start_package_and_last_withdrawal(client, database, make_case, drop):
    from test_mirror_pending_groups import export_import

    cid = make_case()
    debit, back = _originals()
    left, right = _files(debit, back)
    first, second = (left, right) if drop == "debit" else (right, left)
    _, original = _upload(client, cid, [first])
    [alone] = _money(client, cid, 1, CNY="10.01")
    first_id = alone["id"]
    _, remaining = _upload(client, cid, [second])
    pair = _paired(client, cid, debit, back)
    ids = {row["id"] for row in pair.values()}
    assert first_id in ids
    again, repeat = _upload(client, cid, [right, left], zipped=True)
    assert (repeat["ok"], repeat["rows_dup"]) == (0, 2)
    assert _paired(client, cid, debit, back).keys() == pair.keys()
    for flow_id in ids:
        sources = _get(client, cid, f"flows/{flow_id}/sources")
        assert sources["total"] == 2
        assert sorted(item["disposition"] for item in sources["items"]) == ["duplicate", "imported"]
    _withdraw(client, cid, original)
    cold_reopen(database)
    _settle(cid)
    assert {row["id"] for row in _paired(client, cid, debit, back).values()} == ids
    [active] = _get(client, cid, f"flows/{first_id}/sources")["items"]
    assert active["source_id"] == again["import_id"] and active["source_available"]

    _, restored = export_import(client, cid)
    _settle(restored)
    rebuilt = _paired(client, restored, debit, back)
    for row in rebuilt.values():
        sources = _get(client, restored, f"flows/{row['id']}/sources")["items"]
        assert sources and not any(item["source_available"] for item in sources)
        assert {item["member_row"] for item in sources} == {2}
    _withdraw(client, cid, repeat)
    [survivor] = _money(client, cid, 1, CNY="10.01")
    expected = back if drop == "debit" else debit
    assert survivor["trade_no"] == expected["交易流水号"] and survivor["source_ledger"] is None
    assert survivor["id"] in ids - {first_id}
    assert source_ledger.reversal_counts(int(cid))["possible_reversal"] == (drop == "debit")
    assert client.get(f"/api/v1/cases/{cid}/flows/{first_id}/sources").status_code == 404
    _upload(client, cid, [first])
    _paired(client, cid, debit, back)
    _withdraw(client, cid, remaining)
    [other] = _money(client, cid, 1, CNY="10.01")
    assert other["trade_no"] == alone["trade_no"] and other["source_ledger"] is None
    _paired(client, restored, debit, back)


def test_a_later_return_leaves_only_real_payments_and_fees_on_the_canvas(client, make_case):
    import openpyxl

    cid = make_case()
    debit, back = _originals()
    # Another payment of the same amount between these parties, a fee and a disjoint USD payment.
    payment = dict(debit, 交易流水号="SYN-PAID-7", 交易时间="2026-02-04 11:11:00", 记账顺序号="7",
                   本笔交易后账面余额="89.96", 跨账簿事件参考号="SYN-E7")
    fee = dict(debit, 交易时间="2026-02-04 10:10:00", 交易金额="0.03", 记账顺序号="6",
               交易流水号="SYN-FEE-6", 摘要="手续费", 收款账号="SYN-BANK", 本笔交易后账面余额="99.97", 跨账簿事件参考号="")
    unrelated = dict(debit, 本方账号="SYN-C", 付款账号="SYN-C", 收款账号="SYN-D", 交易币种="USD",
                     交易金额="0.07", 本笔交易后账面余额="4.03", 跨账簿事件参考号="SYN-E8", 交易流水号="SYN-USD-8")
    _upload(client, cid, [("payments.csv", csv_rows([debit, fee, payment, unrelated]))])
    before = _money(client, cid, 4, CNY="20.05", USD="0.07")
    tracked = {row["trade_no"]: row["id"] for row in before}
    selection = {"case_id": cid, "flow_ids": list(tracked.values())}
    assert client.post("/api/track", json=selection).json()["added"] == 4
    _upload(client, cid, [("later.csv", csv_rows([back]))])
    visible = _money(client, cid, 3, CNY="10.04", USD="0.07")
    assert len(visible) == 5
    left = {row["trade_no"]: row["id"] for row in visible if row["source_ledger"] is None}
    assert left == {r["交易流水号"]: tracked[r["交易流水号"]] for r in (fee, payment, unrelated)}
    gone = [row["id"] for row in visible if row["source_ledger"]]
    assert len(gone) == 2
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": gone}).json() == {
        "ok": True, "added": 0, "offset": {"count": 2}}
    graph = client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()
    assert {str(fid) for edge in graph["edges"] for fid in edge["ids"]} == set(left.values())
    assert sorted(edge["total"] for edge in graph["edges"]) == ["0.03", "0.07", "10.01"]
    assert not any(edge.get("possible_reversal") for edge in graph["edges"])
    output = client.get("/api/export/tracked.xlsx", params={"case_id": cid}).raise_for_status()
    book = openpyxl.load_workbook(io.BytesIO(output.content), read_only=True)
    try:
        head, *records = book["追踪流水"].values
        assert sorted(row[head.index("交易流水号")] for row in records) == sorted(left)
    finally:
        book.close()


def test_two_ended_number_needs_no_inferred_owner_or_balance(client, make_case):
    from test_cross_source_support import register

    cid = make_case()
    debit, back = _originals()
    essentials = ("交易时间", "付款账号", "收款账号", "交易金额", "交易币种", "交易流水号", "摘要")
    files = _files(*({field: row[field] for field in essentials} for row in (debit, back)))
    for source in files:
        register(client, cid, source)
        _settle(cid)
    rows = _money(client, cid, 0)
    assert len(rows) == 2
    for row in rows:
        assert row["balance"] is None and not row["self_account"]
        assert row["source_ledger"]["economic_effect"] == "paired_cancellation"
        assert row["source_ledger"]["direction"] == "unknown"


def test_disjoint_books_and_another_case_do_not_supply_or_lose_a_partner(client, make_case):
    cid, other = make_case("Synthetic target"), make_case("Synthetic separate case")
    debit, back = _originals()
    # The same amount, time and number stand on a completely different pair of accounts.
    unrelated = dict(debit, 本方账号="SYN-C", 付款账号="SYN-C", 收款账号="SYN-D", 跨账簿事件参考号="SYN-E9")
    _upload(client, cid, _files(debit, unrelated))
    _, receipt = _upload(client, other, _files(back))
    [held] = _money(client, other, 1, CNY="10.01")
    _money(client, cid, 2, CNY="20.02")
    assert client.get(f"/api/v1/cases/{cid}/flows/{held['id']}/sources").status_code == 404
    assert client.get(f"/api/v1/cases/{cid}/sources/{receipt['source_id']}/file").status_code == 404
    _upload(client, cid, [("later.csv", csv_rows([back]))])
    rows = _money(client, cid, 1, CNY="10.01")
    [left] = [row for row in rows if not row["source_ledger"]]
    assert (left["raw_payer_account"], left["raw_payee_account"]) == ("SYN-C", "SYN-D")
    for key in ("SYN-C", "SYN-A"):
        part = _get(client, cid, "flows", account=key)
        assert (part["total"], part["cnt"]) == ((1, 1) if key == "SYN-C" else (2, 0))
    assert _money(client, other, 1, CNY="10.01")[0]["id"] == held["id"]
    assert source_ledger.reversal_counts(int(other))["possible_reversal"] == 1


def test_an_open_status_does_not_erase_the_original(client, make_case):
    cid = make_case()
    debit, back = _originals()
    _upload(client, cid, _files(dict(debit, 交易状态="处理中"), back))
    _money(client, cid, 2, CNY="20.02")
    assert source_ledger.reversal_counts(int(cid))["possible_reversal"] == 1


def test_a_return_that_names_a_missing_payment_is_still_marked_on_the_graph(client, make_case):
    cid = make_case()
    debit, back = _originals()
    _upload(client, cid, _files(debit, dict(back, 摘要="冲正 原交易流水号：SYN-OTHER-TEST1")))
    items = _money(client, cid, 2, CNY="20.02")
    ids = {row["trade_no"]: row["id"] for row in items}
    chosen = {"case_id": cid, "flow_ids": list(ids.values())}
    assert client.post("/api/track", json=chosen).raise_for_status().json()["added"] == 2
    graph = client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()
    assert [e["possible_reversal"] for e in graph["edges"] if e.get("possible_reversal")] == [
        {"count": 1, "ids": [ids[back["交易流水号"]]]}]


@pytest.mark.parametrize("first,second,proved", [
    ("10:00:00+01:00", "10:06:00+02:00", False),
    ("10:00:00+02:00", "09:06:00+01:00", True),
])
def test_two_explicit_offsets_follow_the_instant_and_preserve_local_clocks(client, make_case, first, second, proved):
    cid = make_case()
    debit, back = _originals()
    rows = [dict(row, 交易时间=f"2026-02-04 {clock}") for row, clock in ((debit, first), (back, second))]
    _upload(client, cid, _files(*rows))
    items = _money(client, cid, 0) if proved else _money(client, cid, 2, CNY="20.02")
    assert {row["trade_time_original"] for row in items} == {row["交易时间"] for row in rows}
    assert all(bool(row["source_ledger"]) is proved for row in items)


def test_a_pre_marking_reader_did_not_register_a_reversal(client, database, make_case, former_amount_sign_reading):
    cid = make_case()
    debit, back = _originals()
    view, _ = _upload(client, cid, _files(debit, back))
    url = f"imports/{view['import_id']}/records"
    records = _get(client, cid, url)["items"]
    assert len(records) == 2 and all("reversal_role" not in item["details"] for item in records)
    _money(client, cid, 2, CNY="20.02")
    cold_reopen(database)
    _settle(cid)
    assert _get(client, cid, url)["items"] == records
    _money(client, cid, 2, CNY="20.02")


def test_an_independently_supported_event_is_not_silently_broken(client, make_case):
    cid = make_case()
    debit, back = _originals()
    received = dict(debit, 本方账号="SYN-B", 交易流水号="SYN-CREDIT-4", 本笔交易后账面余额="210.01")
    _upload(client, cid, _files(debit, back))
    _paired(client, cid, debit, back)
    _, credit = _upload(client, cid, [("receipt.csv", csv_rows([received]))])
    rows = _money(client, cid, 2, CNY="20.02")
    assert sum(row["granularity"] == "confirmed_event" for row in rows) == 1
    assert all(row["source_ledger"] is None for row in rows)
    assert source_ledger.reversal_counts(int(cid))["possible_reversal"] == 1
    _withdraw(client, cid, credit)
    _paired(client, cid, debit, back)


@pytest.mark.parametrize("payment,returned", [
    pytest.param({"收款账号": "SYN-***123"}, {"付款账号": "SYN-***123"}, id="masked-party"),
    pytest.param({"本方卡号": "SYN000991_1"}, {"本方卡号": "SYN000991_2"}, id="other-subaccount"),
    pytest.param({"摘要": "冲正手续费"}, {}, id="disputed-fee"),
])
def test_both_originals_must_be_clear(client, make_case, payment, returned):
    cid = make_case()
    debit, back = _originals()
    _upload(client, cid, _files(dict(debit, **payment), dict(back, **returned)))
    _money(client, cid, 2, CNY="20.02")


@pytest.mark.parametrize("balance,closing,proved", [
    ("89.96", "99.97", True),
    ("89.98", "99.97", False),  # The fee's own movement does not close.
    ("89.96", "100.00", False),  # Looks right only if one drops the fee.
])
def test_a_fee_between_the_two_post_book_balances_stays_in_place(client, make_case, balance, closing, proved):
    cid = make_case()
    debit, back = _originals()
    fee = dict(debit, 交易时间="2026-02-04 10:01:00", 收款账号="SYN-BANK", 交易金额="0.03", 摘要="手续费",
               交易流水号="SYN-FEE-101", 记账顺序号="5", 本笔交易后账面余额=balance, 跨账簿事件参考号="")
    back = dict(back, 本笔交易后账面余额=closing, 记账顺序号="6")
    _upload(client, cid, _files(debit, back, fee))
    rows = _money(client, cid, 1 if proved else 3, CNY="0.03" if proved else "20.05")
    [charge] = [row for row in rows if row["trade_no"] == fee["交易流水号"]]
    assert charge["source_ledger"] is None and charge["amount"] == "0.03"


@pytest.mark.parametrize("different", ["number", "amount"])
def test_an_independent_original_remains_visible_and_counted(client, make_case, different):
    cid = make_case()
    debit, back = _originals()
    earlier = dict(debit, 交易时间="2026-02-04 09:00:00", 记账顺序号="3",
                   本笔交易后账面余额="100.00", 跨账簿事件参考号="")
    if different == "number":
        earlier["交易流水号"] = "SYN-OTHER-5"
    else:
        earlier["交易金额"] = "0.20"
    _upload(client, cid, _files(debit, back, earlier))
    [left] = [row for row in _money(client, cid, 1, CNY=earlier["交易金额"]) if not row["source_ledger"]]
    assert (left["trade_no"], left["trade_time"]) == (earlier["交易流水号"], earlier["交易时间"])


def test_append_one_side_with_unrelated_activity_preserves_its_support(client, make_case):
    cid = make_case()
    debit, back = _originals()
    a, b = _files(debit, back)
    _, first = _upload(client, cid, [a])
    _, second = _upload(client, cid, [b])
    id_before = _paired(client, cid, debit, back)[debit["交易流水号"]]["id"]
    unrelated = dict(debit, 交易时间="2026-02-04 10:20:00", 交易金额="0.19", 交易币种="USD",
                     交易流水号="SYN-APPEND-109", 跨账簿事件参考号="SYN-OTHER-109", 本笔交易后账面余额="0.81")
    view, later = _upload(client, cid, [("longer.csv", csv_rows([debit, unrelated]))])
    assert (later["ok"], later["rows_dup"]) == (1, 1)
    _money(client, cid, 1, USD="0.19")
    assert _get(client, cid, f"flows/{id_before}/sources")["total"] == 2
    _withdraw(client, cid, first)
    _money(client, cid, 1, USD="0.19")
    [source] = _get(client, cid, f"flows/{id_before}/sources")["items"]
    assert (source["source_id"], source["member_row"]) == (view["import_id"], 2)
    _withdraw(client, cid, second)
    rows = _money(client, cid, 2, CNY="10.01", USD="0.19")
    assert {row["trade_no"] for row in rows} == {debit["交易流水号"], unrelated["交易流水号"]}


def test_disputing_one_pair_leaves_the_other_currency_and_sources_intact(client, make_case):
    cid = make_case()
    debit, back = _originals()
    paid = dict(debit, 本方账号="SYN-C", 付款账号="SYN-C", 收款账号="SYN-D", 交易金额="3.17",
                交易流水号="SYN-PAY-12", 交易币种="USD", 本笔交易后账面余额="16.83", 跨账簿事件参考号="")
    returned = dict(back, 本方账号="SYN-C", 付款账号="SYN-D", 收款账号="SYN-C", 交易金额="3.17", 交易币种="USD",
                    交易流水号="SYN-RETURN-12", 本笔交易后账面余额="20.00", 摘要="冲正 原交易流水号：SYN-PAY-12")
    _upload(client, cid, [("paid.csv", csv_rows([debit, paid])), ("returns.csv", csv_rows([returned, back]))])
    both = _money(client, cid, 0)
    assert len(both) == 4 and all(row["source_ledger"]["economic_effect"] == "paired_cancellation" for row in both)

    def dollars(rows):
        return {row["trade_no"]: (row["id"], row["source_ledger"]) for row in rows if row["currency"] == "USD"}

    other = dict(debit, 交易时间="2026-02-04 09:00:00", 本笔交易后账面余额="100.00",
                 记账顺序号="3", 跨账簿事件参考号="")
    _, receipt = _upload(client, cid, [("competing.csv", csv_rows([other]))])
    disputed = _money(client, cid, 3, CNY="30.03")
    assert dollars(disputed) == dollars(both)
    assert all(not row["source_ledger"] for row in disputed if row["currency"] == "CNY")
    listed = client.get("/api/v1/cases", params={"with_counts": True}).raise_for_status().json()["items"]
    assert next(item for item in listed if item["id"] == str(cid))["flow_count"] == 3
    _withdraw(client, cid, receipt)
    assert dollars(_money(client, cid, 0)) == dollars(both)


def test_an_interrupted_pair_write_rolls_back_before_retry(client, database, make_case, monkeypatch):
    from app import case_reversals
    from test_folder_evidence import complete, preview

    cid = make_case()
    debit, back = _originals()
    a, b = _files(debit, back)
    _upload(client, cid, [a])
    _money(client, cid, 1, CNY="10.01")

    def state():
        return {table: database.q_raw(f"select * from {table} where case_id=? order by all", [cid])
                for table in ("batches", "flows", "flow_sources", "import_sources", "import_records",
                              "case_reversals", "event_members", "analysis_state")}

    original = state()
    view = preview(client, cid, [b], scope_bank=None)
    rebuild, written = case_reversals.rebuild, []

    def fail_after_pair(case):
        if rebuild(case):
            written.extend(database.q_raw("select role from case_reversals where case_id=? and paired", [case]))
            raise RuntimeError("Synthetic interruption after both roles")
        return False

    with monkeypatch.context() as stopping:
        stopping.setattr(case_reversals, "rebuild", fail_after_pair)
        assert complete(client, cid, view)["stage"] == "error"
    _settle(cid)
    assert sorted(row["role"] for row in written) == ["reversal", "reversed"]
    assert state() == original
    _money(client, cid, 1, CNY="10.01")
    _upload(client, cid, [b])
    _paired(client, cid, debit, back)


@pytest.mark.parametrize("one_statement", [True, False])
def test_a_new_payment_after_the_return_can_only_compete_as_a_possible_copy(client, database, make_case, one_statement):
    cid = make_case()
    debit, back = _originals()
    after = dict(debit, 交易时间="2026-02-04 11:00:00", 本笔交易后账面余额="89.99",
                 记账顺序号="6", 摘要="重新支付", 跨账簿事件参考号="SYN-E6")
    files = ([("payments.csv", csv_rows([debit, after])), ("return.csv", csv_rows([back]))]
             if one_statement else _files(debit, back, after))
    _upload(client, cid, files)

    def answer(verdict):
        [group] = database.q_raw("select group_key,left_id,right_id from same_side_group_pairs where case_id=?", [cid])
        result = client.post(f"/api/v1/cases/{cid}/same-side-decisions", json={
            "group_key": group["group_key"], "member_ids": [str(group["left_id"]), str(group["right_id"])],
            "verdict": verdict, "analysis_revision": _get(client, cid, "stats")["analysis_revision"]})
        assert result.status_code == 200, result.text
        _settle(cid)

    if not one_statement:
        # Two files may have printed the same debit. Until decided, neither may leave the count.
        pending = _money(client, cid, 3, CNY="30.03")
        assert {row["trade_time"] for row in pending if row.get("undecided")} == {
            debit["交易时间"], after["交易时间"], back["交易时间"]}  # The return is as open as the payment it names.
        answer("separate")
    [remaining] = [row for row in _money(client, cid, 1, CNY="10.01") if not row["source_ledger"]]
    assert remaining["trade_time"] == after["交易时间"]
    if not one_statement:
        answer("open")
        _money(client, cid, 3, CNY="30.03")


def test_an_unread_clock_on_another_amount_is_not_a_competing_original(client, make_case):
    cid = make_case()
    debit, back = _originals()
    unrelated = dict(debit, 交易金额="0.07", 交易时间="2026-99-04 09:00:00",
                     记账顺序号="6", 摘要="重新支付", 跨账簿事件参考号="")
    view, _ = _upload(client, cid, _files(debit, back, unrelated))
    [record] = _get(client, cid, f"imports/{view['import_id']}/records", disposition="unresolved")["items"]
    assert record["reason_code"] == "invalid_time"
    _paired(client, cid, debit, back)


@pytest.mark.parametrize("count,proved", [(6, True), (7, False)])
def test_an_incomplete_balance_run_is_never_treated_as_a_complete_one(client, make_case, count, proved):
    cid = make_case()
    debit, back = _originals()
    steps = [dict(debit, 交易时间=f"2026-02-04 10:00:{step:02d}", 交易金额="0.01",
                  交易流水号=f"SYN-FEE-{step}", 收款账号="SYN-BANK", 摘要="手续费",
                  本笔交易后账面余额=f"89.{99-step:02d}", 记账顺序号=str(4 + step), 跨账簿事件参考号="")
             for step in range(1, count + 1)]
    back = dict(back, 本笔交易后账面余额=f"99.{100-count:02d}", 记账顺序号=str(5 + count))
    _upload(client, cid, [("returns.csv", csv_rows([back])), ("fees.csv", csv_rows(steps[::-1])),
                          ("paid.csv", csv_rows([debit]))])
    # The existing reversal rule checks at most six intervening postings. A seventh leaves the pair open.
    rows = _money(client, cid, count if proved else count + 2, CNY="0.06" if proved else "20.09")
    assert sum(row["summary"] == "手续费" and row["source_ledger"] is None for row in rows) == count


@pytest.mark.parametrize("text", ["原交易流水号：SYN-4-SYN-A***", "原交易流水号：SYN-4-SYN-A、SYN-99",
                                  "原交易流水号：SYN-4-SYN-A 或 SYN-99"])
def test_a_second_column_cannot_make_a_truncated_citation_complete(client, make_case, text):
    cid = make_case()
    debit, back = _originals()
    _upload(client, cid, _files(debit, dict(back, 摘要=text, 交易类型="冲正")))
    _money(client, cid, 2, CNY="20.02")


def test_a_return_on_the_receiving_book_preserves_the_opposite_directions(client, make_case):
    cid = make_case()
    debit, back = _originals()
    _upload(client, cid, _files(dict(debit, 本方账号="SYN-B", 本笔交易后账面余额="110.01"), dict(back, 本方账号="SYN-B")))
    items = _money(client, cid, 0)
    assert {row["trade_no"]: (row["source_ledger"]["self_account"], row["source_ledger"]["signed_amount"])
            for row in items} == {debit["交易流水号"]: ("SYN-B", "10.01"), back["交易流水号"]: ("SYN-B", "-10.01")}


def test_a_disjoint_ledger_reversal_and_its_other_entries_do_not_change(client, make_case):
    from test_case_reversals import AFTER, BACK, BEFORE, PAID, _load

    cid = make_case()
    _load(client, cid, earlier=[*BEFORE, PAID], later=[BACK, *AFTER])
    _settle(cid)

    def ledger():
        rows = _get(client, cid, "flows", granularity="observations")["items"]
        return {row["id"]: (row["amount"], row["balance"], row["source_ledger"])
                for row in rows if row["trade_no"].startswith("N")}

    existing = ledger()
    assert len(existing) == 5 and sum(info is not None for _, _, info in existing.values()) == 2
    _money(client, cid, 3, CNY="9533.00")
    view, receipt = _upload(client, cid, _files(*_originals()))
    assert view["import_id"] == receipt["source_id"]
    assert len(_money(client, cid, 3, CNY="9533.00")) == 7
    assert ledger() == existing
    _withdraw(client, cid, receipt)
    assert len(_money(client, cid, 3, CNY="9533.00")) == 5
    assert ledger() == existing


@pytest.mark.parametrize("position,stated,proved", [
    ("debit", "100.00", True), ("debit", "110.00", False),
    ("return", "89.99", True), ("return", "110.01", False),
])
def test_a_contradictory_same_entry_balance_does_not_authorize_exclusion(client, make_case, position, stated, proved):
    cid = make_case()
    debit, back = _originals()
    (debit if position == "debit" else back)["本笔交易前账面余额"] = stated
    view, _ = _upload(client, cid, _files(debit, back))
    records = _get(client, cid, f"imports/{view['import_id']}/records")["items"]
    record = next(row for row in records if row["member_path"] == ("part-1.csv" if position == "debit" else "part-2.csv"))
    assert record["details"]["balance_basis"] == ("same_entry_exact" if proved else "same_entry_breakpoint")
    if proved:
        _paired(client, cid, debit, back)
    else:
        _money(client, cid, 2, CNY="20.02")


def test_an_old_complete_cache_with_no_cross_file_return_is_rebuilt_on_open(client, database, make_case, monkeypatch):
    from app import case_reversals, mirror_pairs

    cid = make_case()
    debit, back = _originals()
    with monkeypatch.context() as old:
        old.setattr(mirror_pairs, "POLICY", "ledger-mirror-pairs-v88")
        # v88 considered only postings with a registered ordinary-ledger role.
        old.setattr(case_reversals, "_ended_pairs", lambda *_: {})
        for part in _files(debit, back):
            _upload(client, cid, [part])
        _money(client, cid, 2, CNY="20.02")
        assert database.q_raw("select policy from mirror_state where case_id=?", [cid]) == [
            {"policy": "ledger-mirror-pairs-v88"}]
    for _ in range(2):
        cold_reopen(database)
        _settle(cid)
        _paired(client, cid, debit, back)
        assert database.q_raw("select policy from mirror_state where case_id=?", [cid]) == [
            {"policy": "ledger-mirror-pairs-v102"}]
