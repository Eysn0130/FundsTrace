"""A second export may independently support an existing ledger observation.

Synthetic public controls modeled on two carriers of one bank detail: a
37-column uniform feedback CSV and the same 35 named columns as a workbook.
A later carrier row may only add row-level, withdrawable support when its own
original cells prove every stored field of the one existing observation.
"""
import csv
import io
import time
from decimal import Decimal

import pytest
from openpyxl import Workbook

HEADERS = ("IP地址 MAC地址 交易余额 交易发生地 交易对手余额 交易对方卡号 交易对方名称 交易对方证件号码 "
           "交易对方账号 交易对方账号开户行 交易摘要 交易时间 交易是否成功 交易柜员号 交易流水号 交易类型 "
           "交易网点代码 交易网点名称 交易金额 传票号 借贷标志 凭证号 凭证种类 商户号 商户名称 备注 "
           "姓名(查询条件) 币种 日志号 本方卡号 本方账号 查询卡号 查询账号 终端号 证件号码(查询条件)").split()
CSV_HEADERS = HEADERS[:2] + ["Unnamed: 35", "Unnamed: 36"] + HEADERS[2:]


def posting(number, time_text, amount, side, currency="CNY", counter="10002", **changes):
    row = {"交易余额": "200.00", "交易对方名称": "工程对照", "交易对方账号": counter, "交易时间": time_text,
           "交易是否成功": "1", "交易流水号": number, "交易金额": amount, "借贷标志": side, "币种": currency,
           "本方卡号": "000820", "本方账号": "000810"}
    row.update(changes)
    return row


def base_rows():
    return [posting("PUBLIC-2", "2032-06-07 09:00:00", "40.21", "收"),
            posting("PUBLIC-3", "2032-06-07 09:00:08", "13.44", "支", counter="10003"),
            posting("PUBLIC-4", "2032-06-07 09:00:04", "11.16", "支", counter="10004"),
            posting("PUBLIC-5", "2032-06-07 09:00:02", "9.36", "支", currency="USD", counter="10005")]


def csv_carrier(rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(CSV_HEADERS)
    for row in rows:
        writer.writerow([row.get(name, "") for name in CSV_HEADERS])
    return "parallel.csv", stream.getvalue().encode("utf-8")


def workbook_carrier(rows, name="parallel.xlsx", *, padded=False):
    """The same named columns as a workbook; ``padded`` adds the two empty
    trailing columns a workbook writer leaves for "Unnamed: 35/36"."""
    tail = ["", ""] if padded else []
    book = Workbook()
    sheet = book.active
    sheet.append([*HEADERS, *tail])
    for row in rows:
        sheet.append([*(row.get(column, "") for column in HEADERS), *tail])
    stream = io.BytesIO()
    book.save(stream)
    return name, stream.getvalue()


def register(client, cid, carrier, timeout=180):
    name, blob = carrier
    base = f"/api/v1/cases/{cid}"
    view = client.post(base + "/imports/preview", files={"file": (name, blob)})
    assert view.status_code == 200, view.text
    view = view.json()
    url = f"{base}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    response = client.post(url + "/commit", json=body)
    assert response.status_code == 200, response.text
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(url).json()
        if job["stage"] in {"done", "error"}:
            break
        time.sleep(.01)
    assert job["stage"] == "done", job
    result = job["result"]
    [document] = result["table_summary"]["documents"]
    journal = client.get(url + "/records", params={"member_path": document["member_path"],
                                                   "include_preview": False, "page_size": 100}).json()
    return {"source_id": result["source_id"], "batch_id": result["batch_id"], "profile": result["table_summary"]["profile"],
            "rows": {item["source_row"]: item for item in journal["items"]}}


def funds(client, cid):
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    return stats["funds"]["observation_count"], stats["amount_totals"]


def supports(client, cid, flow_id):
    return client.get(f"/api/v1/cases/{cid}/flows/{flow_id}/sources", params={"page_size": 100}).json()["total"]


def withdraw(client, cid, source):
    return client.delete(f"/api/batches/{source['batch_id']}", params={"case_id": cid}).status_code


def summary(source):
    return {n: (row["disposition"], bool(row["flow_id"]), row.get("reason_code")) for n, row in sorted(source["rows"].items())}


def flows(client, cid):
    return {row["trade_no"]: row for row in client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]}


def cold_reopen(database):
    with database._lock:
        database._con.close()
        database._con = None


CNY_USD = [{"currency": "CNY", "amount": "64.81"}, {"currency": "USD", "amount": "9.36"}]


def pair(client, cid, csv_first, workbook_rows=None):
    carriers = [csv_carrier(base_rows()), workbook_carrier(workbook_rows or base_rows(), "equivalent.xlsx")]
    if not csv_first:
        carriers.reverse()
    first = register(client, cid, carriers[0])
    assert all(row["disposition"] == "imported" for row in first["rows"].values())
    return first, register(client, cid, carriers[1])


@pytest.mark.parametrize("csv_first", [True, False])
@pytest.mark.parametrize("withdraw_first", [True, False])
def test_second_carrier_supports_each_observation_once_and_survives_either_withdrawal(
        client, database, make_case, csv_first, withdraw_first):
    cid = make_case("Synthetic two carriers")
    first, second = pair(client, cid, csv_first)
    assert {n: row["disposition"] for n, row in second["rows"].items()} == dict.fromkeys((2, 3, 4, 5), "duplicate")
    assert all(second["rows"][n]["flow_id"] == first["rows"][n]["flow_id"] for n in (2, 3, 4, 5))
    assert funds(client, cid) == (4, CNY_USD)
    ids = [first["rows"][n]["flow_id"] for n in (2, 3, 4, 5)]
    assert [supports(client, cid, fid) for fid in ids] == [2, 2, 2, 2]

    cold_reopen(database)
    assert funds(client, cid) == (4, CNY_USD)
    removed, kept = (first, second) if withdraw_first else (second, first)
    assert withdraw(client, cid, removed) == 200
    assert funds(client, cid) == (4, CNY_USD)
    assert [supports(client, cid, fid) for fid in ids] == [1, 1, 1, 1]
    remaining = client.get(f"/api/v1/cases/{cid}/flows/{ids[0]}/sources", params={"page_size": 100}).json()["items"]
    assert [item["source_id"] for item in remaining] == [kept["source_id"]]

    cold_reopen(database)
    assert funds(client, cid) == (4, CNY_USD)
    assert withdraw(client, cid, kept) == 200
    assert funds(client, cid)[0] == 0


def test_a_different_independent_number_stays_a_separate_observation(client, make_case):
    cid = make_case("Synthetic separate number")
    rows = base_rows()
    rows[0]["交易流水号"] = "SEPARATE-2"
    first, second = pair(client, cid, True, rows)
    assert second["rows"][2]["disposition"] == "imported" and second["rows"][2]["flow_id"] != first["rows"][2]["flow_id"]
    assert [second["rows"][n]["disposition"] for n in (3, 4, 5)] == ["duplicate"] * 3
    assert funds(client, cid)[0] == 5


@pytest.mark.parametrize("change", [
    {"交易网点名称": "只更改公开原网点"},                 # a shared original column differs
    {"交易流水号": "", "凭证号": "VOUCHER-219"},          # a voucher is not the transaction number
])
def test_row_without_complete_own_proof_is_told_by_number_and_balance(client, make_case, change):
    cid = make_case("Synthetic incomplete proof")
    rows = base_rows()
    rows[0].update(change)
    first, second = pair(client, cid, True, rows)
    if "凭证号" in change:  # no number, and one balance of 200.00 on every row proves nothing: both count, and are asked
        assert second["rows"][2]["disposition"] == "imported" and _fee_counts(client, cid) == (5, "105.02", 1)
    else:
        assert second["rows"][2]["disposition"] == "duplicate" and second["rows"][2]["flow_id"] == first["rows"][2]["flow_id"]
        assert supports(client, cid, first["rows"][2]["flow_id"]) == 2 and funds(client, cid) == (4, CNY_USD)
    assert [second["rows"][n]["disposition"] for n in (3, 4, 5)] == ["duplicate"] * 3


@pytest.mark.parametrize("position,note", [
    (3, "PUBLIC-3仅用于查询前笔，不是本笔流水号"),   # the number is restated elsewhere
    (3, "见PUBLIC-3.该号只作查询"),                  # restated inside a longer token
    (3, "NO.PUBLIC-3仅查询前笔"),
    (3, "O3所列流水号只供查询上一笔"),                # a cell address points at row 3
    (3, "见R3C15，该号仅作前笔查询"),                  # RC coordinates
    (3, "O2:O4区间流水号只供查询"),                    # an A1 range covering row 3
    (3, "第3行流水号仅查询上笔"),                      # an ordinal row reference
    (1, "本行流水号仅用于查询前笔"),                   # the row's own note limits its number
    (1, "本笔流水号仅供查询"),
])
@pytest.mark.parametrize("both_carriers", [True, False])
def test_identifier_cited_by_another_cell_does_not_make_a_second_row(client, make_case, position, note, both_carriers):
    cid = make_case("Synthetic cited identifier")
    rows = base_rows()
    rows[position]["备注"] = note
    first = register(client, cid, csv_carrier(rows if both_carriers else base_rows()))
    admitted = funds(client, cid)
    second = register(client, cid, workbook_carrier(rows))
    assert second["rows"][3]["disposition"] == "duplicate"
    if first["rows"][3]["flow_id"]:
        assert supports(client, cid, first["rows"][3]["flow_id"]) == 2
    assert funds(client, cid) == admitted


def test_identifier_reused_on_another_row_does_not_make_a_second_row(client, make_case):
    cid = make_case("Synthetic reused identifier")
    rows = base_rows() + [posting("PUBLIC-2", "2032-06-07 09:20:00", "40.21", "收")]
    first, second = pair(client, cid, True, rows)
    assert second["rows"][2]["disposition"] == "duplicate" and second["rows"][2]["flow_id"] == first["rows"][2]["flow_id"]
    assert supports(client, cid, first["rows"][2]["flow_id"]) == 2


def test_another_number_in_the_later_carrier_is_another_posting(client, make_case):
    """The number of row 3 reads as that of row 2 in the later carrier: row 2 is told, row 3 states another number."""
    cid = make_case("Synthetic repeated identifier")
    rows = base_rows()
    rows[1]["交易流水号"] = " PUBLIC-2 "
    first, second = pair(client, cid, True, rows)
    assert (second["rows"][2]["disposition"], second["rows"][3]["disposition"]) == ("duplicate", "imported")
    assert (supports(client, cid, first["rows"][2]["flow_id"]), supports(client, cid, first["rows"][3]["flow_id"])) == (2, 1)
    # Two written numbers: both count, and the user is asked (decision table, row 1; ruling of 2026-12-25).
    assert _fee_counts(client, cid) == (5, "78.25", 1)


def test_identifier_repeated_in_the_first_carrier_counts_no_payment_again(client, make_case):
    cid = make_case("Synthetic identifier repeated first")
    rows = base_rows()
    rows[1]["交易流水号"] = "PUBLIC-2"
    register(client, cid, csv_carrier(rows))
    second = register(client, cid, workbook_carrier(base_rows()))
    assert second["rows"][3]["disposition"] == "imported"
    assert _fee_counts(client, cid) == (5, "78.25", 1)


def test_a_balance_still_tells_another_payment_where_its_number_does_not(client, make_case):
    cid = make_case("Synthetic repeated identifier with another balance")
    rows = base_rows()
    rows[1].update({"交易流水号": "PUBLIC-2", "交易余额": "186.56"})
    first, second = pair(client, cid, True, rows)
    assert second["rows"][3]["disposition"] == "imported"
    assert second["rows"][3]["flow_id"] != first["rows"][3]["flow_id"]
    assert funds(client, cid)[0] == 5


@pytest.mark.parametrize("fee_first", [False, True])
def test_a_number_a_payment_shares_with_its_fee_still_tells_two_payments(client, make_case, fee_first):
    """Two transfers of one second, each with a fee under its own number: a later copy adds nothing and holds nothing."""
    cid = make_case("Synthetic payments with fees")
    rows = [posting(number, "2032-06-07 09:00:00", amount, "支", counter=counter, 交易余额="")
            for number, amount, counter in (("PAY-1", "50.00", "10002"), ("PAY-1", "0.50", "10009"),
                                            ("PAY-2", "60.00", "10003"), ("PAY-2", "0.50", "10009"))]
    first = register(client, cid, csv_carrier(rows))
    assert [first["rows"][n]["disposition"] for n in (2, 3, 4, 5)] == ["imported"] * 4
    register(client, cid, workbook_carrier(rows[::-1] if fee_first else rows))
    assert funds(client, cid) == (4, [{"currency": "CNY", "amount": "111.00"}])


def test_blank_own_card_on_both_carriers_still_supports(client, make_case):
    cid = make_case("Synthetic blank card")
    rows = [dict(row, 本方卡号="") for row in base_rows()]
    first = register(client, cid, csv_carrier(rows))
    second = register(client, cid, workbook_carrier(rows))
    assert [second["rows"][n]["disposition"] for n in (2, 3, 4, 5)] == ["duplicate"] * 4
    assert funds(client, cid) == (4, CNY_USD)


def test_another_case_is_never_supported(client, make_case):
    left, right = make_case("Synthetic left"), make_case("Synthetic right")
    register(client, left, csv_carrier(base_rows()))
    other = register(client, right, workbook_carrier(base_rows()))
    assert [other["rows"][n]["disposition"] for n in (2, 3, 4, 5)] == ["imported"] * 4
    assert funds(client, left) == funds(client, right) == (4, CNY_USD)


def test_first_carrier_withdrawn_after_preview_fails_without_partial_write(client, make_case):
    cid = make_case("Synthetic stale preview")
    first = register(client, cid, csv_carrier(base_rows()))
    name, blob = workbook_carrier(base_rows())
    base = f"/api/v1/cases/{cid}"
    view = client.post(base + "/imports/preview", files={"file": (name, blob)}).json()
    assert withdraw(client, cid, first) == 200
    url = f"{base}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    response = client.post(url + "/commit", json=body)
    if response.status_code == 200:
        deadline = time.monotonic() + 30
        while (job := client.get(url).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
            time.sleep(.05)
    observations = funds(client, cid)[0]
    # Either the stale link is refused as a whole, or the confirmation re-binds
    # to the current state and imports each row once. Never a link to a
    # withdrawn observation, never double money.
    assert observations in (0, 4)
    if observations == 4:
        assert all(supports(client, cid, row["id"]) == 1 for row in flows(client, cid).values())


def test_third_carrier_adds_a_third_support_and_withdrawals_keep_one_observation(client, make_case):
    cid = make_case("Synthetic three carriers")
    first = register(client, cid, csv_carrier(base_rows()))
    second = register(client, cid, workbook_carrier(base_rows()))
    rows = [dict(row, 附注="") for row in base_rows()]
    book = Workbook()
    book.active.append([*HEADERS, "附注"])
    for row in rows:
        book.active.append([row.get(column, "") for column in [*HEADERS, "附注"]])
    stream = io.BytesIO()
    book.save(stream)
    third = register(client, cid, ("third.xlsx", stream.getvalue()))
    ids = [first["rows"][n]["flow_id"] for n in (2, 3, 4, 5)]
    assert [third["rows"][n]["flow_id"] for n in (2, 3, 4, 5)] == ids
    assert [supports(client, cid, fid) for fid in ids] == [3, 3, 3, 3]
    for source, remaining in ((second, 2), (first, 1)):
        assert withdraw(client, cid, source) == 200
        assert funds(client, cid) == (4, CNY_USD)
        assert [supports(client, cid, fid) for fid in ids] == [remaining] * 4
    assert withdraw(client, cid, third) == 200
    assert funds(client, cid)[0] == 0


def test_stale_link_is_refused_inside_the_write_transaction(client, database, make_case):
    from app import importer
    from app.services.cases import ServiceError
    cid = make_case("Synthetic stale link")
    first = register(client, cid, csv_carrier(base_rows()))
    fid = first["rows"][2]["flow_id"]
    stored = database.q_raw("select * from flows where case_id=? and id=?", [cid, fid])[0]
    row = {**{key: stored[key] for key in ("trade_no", "trade_time", "payer_name", "payer_account", "payer_bank",
                                           "payee_name", "payee_account", "payee_bank", "amount", "balance",
                                           "currency", "summary", "channel", "self_account", "self_name")},
           "trade_time_utc": None, "_source_row": 1}
    batches = database.q_raw("select count(*) n from batches where case_id=?", [cid])
    for link, changed in ((fid, {"amount": str(Decimal(stored["amount"]) + 1)}), (int(fid) + 10_000, {})):
        with pytest.raises(ServiceError) as refused:
            importer.commit_rows("stale.csv", "A", [{**row, **changed}], case_id=cid, posting_links={1: link})
        assert refused.value.status == 409 and refused.value.code == "posting_link_stale"
    assert database.q_raw("select count(*) n from batches where case_id=?", [cid]) == batches
    assert funds(client, cid) == (4, CNY_USD) and supports(client, cid, fid) == 1
    assert withdraw(client, cid, first) == 200
    with pytest.raises(ServiceError):
        importer.commit_rows("stale.csv", "A", [row], case_id=cid, posting_links={1: fid})
    assert funds(client, cid)[0] == 0


def test_citation_index_stays_linear_on_a_large_region():
    from app.services.import_posting_overlap import _RegionCitations
    rows = [["2026-01-05 10:00:00", f"2026{n:08d}", "转账 往来款"] for n in range(60_000)]
    rows[59_999][2] = "202600000123仅用于查询前笔；O50:O60只供查询"
    started = time.monotonic()
    index = _RegionCitations(rows, 1, len(rows), {1})
    assert time.monotonic() - started < 30
    assert index.status(124, rows[123], 1, [(1, rows[123][1])]) == "reference_in_note"
    assert index.status(55, rows[54], 1, [(1, rows[54][1])]) == "row_addressed"
    assert index.status(2, rows[1], 1, [(1, rows[1][1])]) == "exclusive"
    rows[0][2] = "O2:O150000只供查询"
    wide = _RegionCitations(rows[:10], 1, 10, {1})
    assert wide.status(5, rows[4], 1, [(1, rows[4][1])]) == "row_addressed"   # clipped, not dropped


def two_postings_one_number():
    rows = base_rows()
    rows[1].update({"交易流水号": "PUBLIC-2"})          # rows 2 and 3 share one number
    return rows


def test_a_number_shared_by_whole_matching_groups_is_released_together(client, make_case):
    cid = make_case("Synthetic shared number groups")
    first = register(client, cid, csv_carrier(two_postings_one_number()))
    second = register(client, cid, workbook_carrier(two_postings_one_number()))
    assert [second["rows"][n]["disposition"] for n in (2, 3, 4, 5)] == ["duplicate"] * 4
    assert [second["rows"][n]["flow_id"] for n in (2, 3)] == [first["rows"][n]["flow_id"] for n in (2, 3)]
    assert funds(client, cid) == (4, CNY_USD)


def test_a_batch_number_paid_to_another_counterparty_is_another_posting_where_no_balance_tells(client, make_case):
    cid = make_case("Synthetic batch payout")
    first = register(client, cid, csv_carrier(base_rows()))
    later = base_rows() + [posting("PUBLIC-2", "2032-06-07 09:00:00", "40.21", "收", counter="20002")]
    second = register(client, cid, workbook_carrier(later))
    assert second["rows"][2]["disposition"] == "duplicate" and second["rows"][6]["disposition"] == "imported"
    assert funds(client, cid)[0] == 5


def test_a_group_larger_on_the_registered_side_leaves_its_rows_told(client, make_case):
    cid = make_case("Synthetic unequal groups")
    first = register(client, cid, csv_carrier(two_postings_one_number()))
    later = [row for n, row in enumerate(two_postings_one_number()) if n != 1]
    second = register(client, cid, workbook_carrier(later))
    assert second["rows"][2]["disposition"] == "duplicate"
    assert funds(client, cid) == (4, CNY_USD)


def test_a_number_repeated_in_another_column_tells_nothing_against_the_row(client, make_case):
    cid = make_case("Synthetic other column")
    rows = base_rows()
    rows[2]["传票号"] = "PUBLIC-2"
    first = register(client, cid, csv_carrier(rows))
    second = register(client, cid, workbook_carrier(rows))
    assert second["rows"][2]["disposition"] == "duplicate"
    assert second["rows"][3]["disposition"] == "duplicate"


def test_a_voucher_repeated_only_in_its_column_does_not_hold_the_row(client, make_case):
    cid = make_case("Synthetic shared voucher")
    rows = [dict(row, 凭证号="VOUCHER-COMMON") for row in base_rows()]
    first = register(client, cid, csv_carrier(rows))
    second = register(client, cid, workbook_carrier(rows, padded=True))
    assert [second["rows"][n]["disposition"] for n in (2, 3, 4, 5)] == ["duplicate"] * 4


def test_a_short_number_with_its_balance_is_that_row(client, make_case):
    cid = make_case("Synthetic short number")
    rows = base_rows()
    rows[0]["交易流水号"] = "P2"
    first = register(client, cid, csv_carrier(rows))
    second = register(client, cid, workbook_carrier(rows))
    assert second["rows"][2]["disposition"] == "duplicate"
    assert [second["rows"][n]["disposition"] for n in (3, 4, 5)] == ["duplicate"] * 3
    assert supports(client, cid, first["rows"][2]["flow_id"]) == 2


def same_side(client, cid):
    from app import same_side_pairs
    groups, _ = same_side_pairs._groups(int(cid))
    return [len(group["members"]) for group in groups]


@pytest.mark.parametrize("csv_first", [True, False])
@pytest.mark.parametrize("whole_first", [False, True])
def test_a_longer_export_adds_the_other_fee_of_one_second(client, make_case, csv_first, whole_first):
    """The later file writes the number of the registered fee too, so its other fee is another payment."""
    cid = make_case("Synthetic part and whole")
    rows = [posting(number, "2032-06-07 09:00:00", amount, "支", counter=counter, 交易余额="")
            for number, amount, counter in (("PAY-1", "50.00", "10002"), ("PAY-1", "0.50", "10009"),
                                            ("PAY-2", "60.00", "10003"), ("PAY-2", "0.50", "10009"))]
    carriers = (csv_carrier, workbook_carrier) if csv_first else (workbook_carrier, csv_carrier)
    for carrier, listed in zip(carriers, (rows, rows[:2]) if whole_first else (rows[:2], rows)):
        register(client, cid, carrier(listed))
    assert funds(client, cid) == (4, [{"currency": "CNY", "amount": "111.00"}])
    assert same_side(client, cid) == []


def test_a_number_shared_in_one_book_holds_nothing_of_the_other_partys(client, make_case):
    cid = make_case("Synthetic two books")
    ours = [posting("AAA-1", "2032-06-07 09:00:00", "50.00", "支", counter="10002", 本方卡号="", 交易余额=""),
            posting("AAA-1", "2032-06-07 09:00:00", "0.50", "支", counter="10009", 本方卡号="", 交易余额="")]
    theirs = [posting("BBB-7", "2032-06-07 09:00:00", "50.00", "收", counter="000810", 本方卡号="", 本方账号="10002", 交易余额="")]
    register(client, cid, csv_carrier(ours))
    second = register(client, cid, workbook_carrier(theirs))
    assert second["rows"][2]["disposition"] == "imported"
    assert "shared_number_question" not in second["rows"][2]["details"]


@pytest.mark.parametrize("balance", ["", "0.00"], ids=["no balance", "every balance zero"])
def test_two_fees_no_balance_tells_apart_both_count_and_are_asked(client, make_case, balance):
    """Each file writes its number on a payment and its fee, and neither knows the other's (ruling of 2026-12-24)."""
    cid = make_case("Synthetic fees of two files")
    for carrier, number, amount, counter in ((csv_carrier, "PAY-1", "50.00", "10002"), (workbook_carrier, "PAY-2", "60.00", "10003")):
        source = register(client, cid, carrier([
            posting(number, "2032-06-07 09:00:00", amount, "支", counter=counter, 交易余额=balance),
            posting(number, "2032-06-07 09:00:00", "0.50", "支", counter="10009", 交易余额=balance)]))
        assert {row["disposition"] for row in source["rows"].values()} == {"imported"}
    assert funds(client, cid) == (4, [{"currency": "CNY", "amount": "111.00"}])
    assert same_side(client, cid) == [2]
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("a.fundcase", package.content, "application/octet-stream")})
    assert restored.status_code == 200, restored.text


def test_a_voucher_in_another_column_too_is_no_transaction_number(client, make_case):
    cid = make_case("Synthetic voucher twice")
    register(client, cid, csv_carrier([posting("PAY-9", "2032-06-07 09:00:00", "50.00", "支", 凭证号="777")]))
    second = register(client, cid, workbook_carrier([
        posting("", "2032-06-07 09:00:00", "50.00", "支", 凭证号="777", 传票号="777", 日志号="777")]))
    # The import maps 777, a voucher number, for want of a transaction number: it is of another kind and contradicts
    # nothing, and the moving balance after both proves one payment.
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert (stats["amount_totals"], [group["count"] for group in stats["undecided_groups"]]) == (
        [{"currency": "CNY", "amount": "50.00"}], []), second["rows"]


def test_two_voucher_numbers_that_differ_are_asked(client, make_case):
    cid = make_case("Synthetic two vouchers")
    for carrier, voucher in ((csv_carrier, "777"), (workbook_carrier, "888")):
        register(client, cid, carrier([posting("", "2032-06-07 09:00:00", "50.00", "支", 凭证号=voucher)]))
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert (stats["amount_totals"], sum(group["count"] for group in stats["undecided_groups"])) == (
        [{"currency": "CNY", "amount": "100.00"}], 1)


@pytest.mark.parametrize("numbers", [("PAY-9", "PAY-8", ""), ("PAY-9", "", "")], ids=["two numbers", "two vouchers"])
@pytest.mark.parametrize("turned", [False, True])
def test_a_voucher_settles_no_question_between_two_numbers_of_one_kind(client, make_case, numbers, turned):
    """The voucher's row is one payment with one of the others; which two of one kind are one is still asked."""
    cid = make_case("Synthetic three files, two kinds")
    files = [carrier([posting(number, "2032-06-07 09:00:00", "50.00", "支", 凭证号=voucher)])
             for carrier, number, voucher in zip((csv_carrier, workbook_carrier, csv_carrier), numbers, ("", "" if numbers[1] else "777", "888"))]
    for file in files[::-1] if turned else files:
        register(client, cid, file)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert (stats["amount_totals"], sum(group["count"] for group in stats["undecided_groups"])) == (
        [{"currency": "CNY", "amount": "100.00"}], 1)


@pytest.mark.parametrize("turned", [False, True], ids=["number first", "voucher first"])
@pytest.mark.parametrize("change,total,questions", [
    ({}, "50.00", 0),
    ({"交易余额": ""}, "100.00", 1),                         # nothing but two numbers of two kinds
    ({"交易余额": "150.00"}, "100.00", 0),                   # another balance
    ({"交易流水号": "PAY-8"}, "100.00", 1),                  # a transaction number of its own
], ids=["one balance", "no balance", "another balance", "another number"])
def test_a_voucher_booked_as_the_number_leaves_the_balance_to_tell(client, make_case, change, total, questions, turned):
    cid = make_case("Synthetic voucher and number")
    numbered = csv_carrier([posting("PAY-9", "2032-06-07 09:00:00", "50.00", "支", 凭证号="777")])
    vouched = workbook_carrier([{**posting("", "2032-06-07 09:00:00", "50.00", "支", 凭证号="777"), **change}])
    for file in (vouched, numbered) if turned else (numbered, vouched):
        register(client, cid, file)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert (stats["amount_totals"], sum(group["count"] for group in stats["undecided_groups"])) == (
        [{"currency": "CNY", "amount": total}], questions)


def test_a_fee_named_by_its_own_file_is_asked_about_with_the_other_file_only(client, make_case):
    """A third file writes PAY-1 and PAY-2: they are two payments, and only PAY-9 may repeat either."""
    from app import same_side_pairs
    cid = make_case("Synthetic three files")
    def fees(*numbers):
        return [posting(number, "2032-06-07 09:00:00", amount, "支", counter=counter, 交易余额="")
                for n, number in enumerate(numbers) for amount, counter in ((f"{50 + n * 10 + int(number[4:])}.00", "10002"), ("0.50", "10009"))]
    for carrier, numbers in ((csv_carrier, ("PAY-1",)), (workbook_carrier, ("PAY-9",)), (csv_carrier, ("PAY-1", "PAY-2"))):
        register(client, cid, carrier(fees(*numbers)))
    numbers = {int(row["id"]): row["trade_no"] for row in client.get(
        f"/api/v1/cases/{cid}/flows?granularity=observations&page_size=100").json()["items"] if row["amount"] == "0.50"}
    groups, _ = same_side_pairs._groups(int(cid))
    pairs = {frozenset(numbers[flow] for flow in pair) for group in groups for pair in group["links"]}
    assert sorted(numbers.values()) == ["PAY-1", "PAY-2", "PAY-9"]
    assert frozenset(("PAY-1", "PAY-2")) not in pairs and frozenset(("PAY-1", "PAY-9")) in pairs


def test_a_withdrawn_row_is_found_again_by_its_number_only(client, make_case):
    """PAY-9 withdrawn: PAY-2 was asked about beside PAY-9 and PAY-1, and its own file states PAY-1 apart."""
    from app import same_side_pairs
    cid = make_case("Synthetic withdrawn third")
    register(client, cid, csv_carrier(fees_of("PAY-1", "50.00", "10002")))
    ninth = register(client, cid, workbook_carrier(fees_of("PAY-9", "59.00", "10004")))
    register(client, cid, csv_carrier([*fees_of("PAY-1", "50.00", "10002"), *fees_of("PAY-2", "60.00", "10003")]))
    assert withdraw(client, cid, ninth) == 200
    numbers = {int(row["id"]): row["trade_no"] for row in client.get(
        f"/api/v1/cases/{cid}/flows?granularity=observations&page_size=100").json()["items"]}
    pairs = [{numbers[flow] for flow in pair} for group in same_side_pairs._groups(int(cid))[0] for pair in group["links"]]
    assert {"PAY-1", "PAY-2"} not in pairs


def fees_of(number, amount, counter, balance=""):
    return [posting(number, "2032-06-07 09:00:00", amount, "支", counter=counter, 交易余额=balance),
            posting(number, "2032-06-07 09:00:00", "0.50", "支", counter="10009", 交易余额=balance)]


def two_sheets(rows, other):
    book = Workbook()
    for sheet, listed in ((book.active, rows), (book.create_sheet("二"), other)):
        sheet.append(list(HEADERS))
        for row in listed:
            sheet.append([row.get(column, "") for column in HEADERS])
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def test_a_table_of_zero_balances_beside_one_that_gives_them_states_none(client, make_case):
    """Two workbooks, each with a sheet of real balances: the zeros of the other sheet still prove nothing."""
    from test_transaction_status_rules import _import
    cid = make_case("Synthetic zero sheets")
    for name, number, amount, counter, day in (("a.xlsx", "PAY-1", "50.00", "10002", 8), ("b.xlsx", "PAY-2", "60.00", "10003", 9)):
        other = [posting(f"REAL-{day}", f"2032-06-0{day} 09:00:00", "5.00", "支", 交易余额="77.00", 本方账号="000999", 本方卡号="")]
        _import(client, cid, name, two_sheets(fees_of(number, amount, counter, "0.00"), other))
    assert funds(client, cid)[1] == [{"currency": "CNY", "amount": "121.00"}]
    assert same_side(client, cid) == [2]


def test_an_answer_stands_when_the_named_row_is_withdrawn_and_another_file_still_states_it(client, make_case):
    from app import same_side_pairs
    cid = make_case("Synthetic withdrawn named row")
    first = register(client, cid, csv_carrier(fees_of("PAY-7", "40.00", "10004")[1:]))
    register(client, cid, workbook_carrier(fees_of("PAY-2", "60.00", "10003")))
    again = [*fees_of("PAY-7", "40.00", "10004")[1:], posting("PAY-8", "2032-06-08 09:00:00", "9.00", "支", 交易余额="")]
    third = register(client, cid, csv_carrier(again))
    before = [len(group["members"]) for group in same_side_pairs._groups(int(cid))[0]]
    assert before == [2]
    assert third["rows"][2]["disposition"] == "duplicate"
    assert withdraw(client, cid, first) == 200
    assert same_side(client, cid) == [2]


FEE_AT = "2032-06-07 09:00:03"


# Numbers as a bank issues them: fewer than eight digits may be a counter and prove no posting under two accounts
# (account_identity.issued_numbers, 2026-12-26).
def _fee_files(at=FEE_AT, number="PAY-70310291", owns=("000810", "000811"), names=("李四", "李四", "李四"), balance="99.50", led=False):
    """Two files that each write one number on a payment and its fee; the first lists the fee under each of ``owns``."""
    def row(number, amount, counter, left, own="000810", name="李四", when=at):
        return posting(number, when, amount, "支", counter=counter, 交易余额=left, 本方卡号="", 本方账号=own, 本方户名=name)
    # ``led``: each number's own book leads up to the fee.
    before = ([row(number, "50.00", "10002", "100.00", when="2032-06-07 09:00:01"),
               row(number, "30.00", "10004", "100.00", "000811", when="2032-06-07 09:00:02")] if led else
              [row(number, "50.00", "10002", "100.00")])
    return [csv_carrier(before + [row(number, "0.50", "10009", "99.50", own, name) for own, name in zip(owns, names)]),
            workbook_carrier([row("PAY-81450362", "60.00", "10003", "159.50" if balance else ""), row("PAY-81450362", "0.50", "10009", balance)])]


@pytest.fixture
def fee_headings(monkeypatch):
    for name in ("HEADERS", "CSV_HEADERS"):
        monkeypatch.setitem(globals(), name, ["本方户名" if head == "姓名(查询条件)" else head for head in globals()[name]])


def _fee_case(client, make_case, files, order):
    cid = make_case("Synthetic fee under two accounts")
    return cid, {index: register(client, cid, files[index]) for index in order}


def _fee_counts(client, cid):
    from app import same_side_pairs
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    return stats["flows"], stats["amount_totals"][0]["amount"], same_side_pairs.undecided_count(int(cid))


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
@pytest.mark.parametrize("change,counts", [
    ({}, (5, "111.50", 1)), ({"owns": ("000810", "000811", "000812")}, (6, "112.00", 1)),
    ({"balance": ""}, (5, "111.50", 1)), ({"at": "2032-06-07"}, (5, "111.50", 1)), ({"at": "2032-06-07 09:05"}, (5, "111.50", 1)),
    ({"number": "0000"}, (4, "111.00", 1)), ({"led": True}, (6, "141.50", 1)), ({"names": ("李四", "王五")}, (5, "111.50", 1)),
    ({"number": "PAY-1"}, (5, "111.50", 1)),
], ids=["one", "three accounts", "no balance", "day only", "whole minute", "zeros", "two by the balances", "two holders", "a number of one digit"])
def test_a_fee_listed_under_two_accounts_meets_the_shared_number_of_another_file_alike(
        client, make_case, fee_headings, change, counts, order):
    """The first file lists the fee under both accounts of one holder: it counts for each, and is asked (ruling of
    2026-12-29), but for two holders. The other file writes another
    real number on it: that counts too, and is asked, whatever the balance (decision table, row 1; ruling of
    2026-12-25). Whichever file came first."""
    cid, _ = _fee_case(client, make_case, _fee_files(**change), order)
    assert _fee_counts(client, cid) == counts


@pytest.mark.parametrize("leaves", [0, 1])
@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
@pytest.mark.parametrize("owns", [("000810",), ("000810", "000811")], ids=["one account", "two accounts"])
def test_what_stays_after_a_withdrawal_counts_its_fee(client, make_case, fee_headings, owns, order, leaves):
    """Each file writes a number of its own on the fee: both count, and are asked. Whichever file is withdrawn, the
    other still counts all it lists, and nothing is asked any more but the fee one file lists under two accounts."""
    cid, sources = _fee_case(client, make_case, _fee_files(owns=owns), order)
    assert _fee_counts(client, cid) == ((4, "111.00", 1) if len(owns) == 1 else (5, "111.50", 1))
    client.delete(f"/api/batches/{sources[leaves]['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _fee_counts(client, cid) == ((2, "60.50", 0) if leaves == 0 else (2, "50.50", 0) if len(owns) == 1 else (3, "51.00", 1))


@pytest.mark.parametrize("order", [(0, 1, 2), (1, 2, 0), (2, 0, 1)])
def test_a_fee_three_files_number_otherwise_counts_for_each_and_is_asked(client, make_case, fee_headings, order):
    """Three real numbers (decision table, row 1). The first file lists the fee under both accounts, each of the others
    under one of them and a number of its own. That speaks against one book of the two accounts, so what the first file
    lists under both counts for each, and is asked (``_two_numbers``, 2026-12-26)."""
    files = _fee_files()
    more = csv_carrier([posting("PAY-92560484", FEE_AT, amount, "支", counter=party, 交易余额=left, 本方卡号="", 本方账号="000811", 本方户名="李四")
                        for amount, party, left in (("70.00", "10005", "169.50"), ("0.50", "10009", "99.50"))])
    cid, _ = _fee_case(client, make_case, [*files, ("more.csv", more[1])], order)
    assert _fee_counts(client, cid) == (7, "182.00", 1)


@pytest.mark.parametrize("order", [(0, 1, 2), (1, 0, 2), (1, 2, 0), (2, 1, 0)])
def test_a_third_file_of_the_second_account_adds_no_fee(client, make_case, fee_headings, order):
    """It writes the first file's number: only the second file's own number still counts beside it. The fee of the first
    file counts for each of its two accounts. Both are asked."""
    files = _fee_files()
    third = csv_carrier([posting("PAY-70310291", FEE_AT, "0.50", "支", counter="10009", 交易余额="99.50", 本方卡号="", 本方账号="000811", 本方户名="李四")])
    cid, _ = _fee_case(client, make_case, [*files, ("third.csv", third[1])], order)
    assert _fee_counts(client, cid) == (5, "111.50", 1)


@pytest.mark.parametrize("own,name", [("000812", "王五"), ("000812", "李四")], ids=["another holder", "another account"])
def test_a_fee_whose_first_booking_left_is_not_another_account_s_of_the_same_number(client, make_case, fee_headings, own, name):
    other = csv_carrier([posting("PAY-81450362", FEE_AT, "0.50", "支", counter="10009", 交易余额="99.50", 本方卡号="", 本方账号=own, 本方户名=name)])
    cid, sources = _fee_case(client, make_case, [*_fee_files(), ("other.csv", other[1])], (1, 0, 2))
    client.delete(f"/api/batches/{sources[1]['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _fee_counts(client, cid) == (4, "51.50", 1)


@pytest.mark.parametrize("number,counts", [("PAY-81450362", (2, "60.50", 0)), ("PAY-30471589", (3, "61.00", 1))])
def test_a_third_print_after_a_withdrawal_is_read_beside_the_remaining_file(client, make_case, fee_headings, number, counts):
    """What the remaining file writes is compared, not the withdrawn one: its number adds nothing, another real
    number counts and is asked."""
    third = csv_carrier([posting(number, FEE_AT, "0.50", "支", counter="10009", 交易余额="99.50", 本方卡号="", 本方账号="000810", 本方户名="李四")])
    cid, sources = _fee_case(client, make_case, _fee_files(owns=("000810",)), (0, 1))
    client.delete(f"/api/batches/{sources[0]['batch_id']}", params={"case_id": cid}).raise_for_status()
    register(client, cid, ("third.csv", third[1]))
    assert _fee_counts(client, cid) == counts


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
@pytest.mark.parametrize("kind", ["came back", "still", "two numbers"])
def test_a_shared_number_and_a_balance_that_proves_nothing_count_and_ask(client, make_case, fee_headings, kind, order):
    """The amount came back that day, the balance never moves, or one file states two such fees: nobody proves one posting."""
    def row(number, amount, side, party, left, when="2032-06-07"):
        return posting(number, when, amount, side, counter=party, 交易余额=left, 本方卡号="", 本方账号="000810", 本方户名="李四")
    if kind == "came back":
        books = [[row("PAY-70310291", "50.00", "支", "10002", "100.00"), row("PAY-70310291", "0.50", "支", "10009", "99.50")],
                 [row("PAY-81450362", "0.50", "收", "10009", "100.00"), row("PAY-81450362", "0.50", "支", "10009", "99.50")]]
        expected = (4, "51.50", 1)
    elif kind == "still":
        books = [[row(number, amount, "支", party, "100.00", FEE_AT) for amount, party in ((first, "10002"), ("0.50", "10009"))]
                 for number, first in (("PAY-70310291", "50.00"), ("PAY-81450362", "60.00"))]
        expected = (4, "111.00", 1)
    else:
        books = [[row("PAY-70310291", "50.00", "支", "10002", "100.00", FEE_AT), row("PAY-70310291", "0.50", "支", "10009", "99.50", FEE_AT)],
                 [row(number, amount, "支", party, left, FEE_AT) for number, first in (("PAY-81450362", "60.00"), ("PAY-30471583", "70.00"))
                  for amount, party, left in ((first, "10003", "159.50"), ("0.50", "10009", "99.50"))]]
        expected = (6, "181.50", 1)
    cid, _ = _fee_case(client, make_case, [csv_carrier(books[0]), workbook_carrier(books[1])], order)
    assert _fee_counts(client, cid) == expected
