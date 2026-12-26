"""An archive or a directory holding a file the case already imported: nothing twice, nothing missing, in any order.

All data is invented.
"""
import csv
from decimal import Decimal
import io
from itertools import permutations
import json

from openpyxl import Workbook
import pytest

from app import case_packages, table_import
from app.services import imports, upgrade_reread
from test_automatic_table_import import preview
from test_feedback_import_api import complete
from test_identity_dedup_p0 import _import as table_file
from test_pdf_bank_lifecycle import ledger_bytes, member_preview
from test_same_side_pending import BANK39_VALUES
from test_table_contract_lifecycle import FACT_COLUMNS
from xls_fixtures import workbook

HEAD = ["交易卡号", "交易户名", "交易时间", "交易金额", "交易余额", "收付标志", "交易对手账卡号", "对手户名", "交易流水号", "币种"]


def lines(count=4, start=0, *, reference=True, balance=True, twins=0):
    """Rows of one invented ledger; ``twins`` repeats the last one with no number or balance telling them apart."""
    found, held = [], 1000
    for number in range(start, start + count):
        held += 10 + number
        found.append(["6222020200099998888", "测试甲", f"2026-01-{1 + number % 28:02d} 10:{number % 60:02d}:01", f"{10 + number}.00",
                      f"{held}.00" if balance else "", "进", "6217000100099997777", "测试乙",
                      f"SYN{number:08d}" if reference else "", "CNY"])
    return [HEAD, *found, *([found[-1]] * twins)]


def encoded(kind, rows):
    if kind == "csv":
        stream = io.StringIO()
        csv.writer(stream).writerows(rows)
        return stream.getvalue().encode("utf-8-sig")
    if kind == "xls":
        return workbook([("流水", rows)])
    if kind == "pdf":
        return ledger_bytes()
    book, stream = Workbook(), io.BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(stream)
    return stream.getvalue()


def facts(database, cid):
    return database.q_raw(f"select {FACT_COLUMNS} from flows where case_id=? order by all", [cid])


def imported(client, cid, item):
    """Import one ``(name, bytes)`` alone or ``(route, members)`` whole; the committed job."""
    name, body = item
    view = member_preview(client, cid, name, body) if name in ("zip", "directory") else preview(client, cid, body, name)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    return {**job["result"], "import_id": view["import_id"], "previewed": view["table_summary"].get("member_repeats", [])}


def withdraw(client, cid, result):
    response = client.delete(f"/api/v1/cases/{cid}/sources/{result['import_id']}/operation",
                             params={"expected_batch_id": result["batch_id"]})
    assert response.status_code == 200, response.text


def counts(result):
    return result["ok"], result["rows_dup"]


OTHER = ("乙.csv", encoded("csv", lines(3, 100)))


@pytest.mark.parametrize("route", ["zip", "directory"])
@pytest.mark.parametrize("kind", ["csv", "xls", "xlsx", "pdf"])
def test_a_file_imported_alone_does_not_refuse_the_archive_holding_it(client, database, make_case, kind, route):
    raw = encoded(kind, lines())
    size = 20 if kind == "pdf" else 4
    alone, whole = (f"单独.{kind}", raw), (route, [(f"内/改名.{kind}", raw), OTHER])
    cid = make_case("Synthetic file then archive")
    assert counts(imported(client, cid, alone)) == (size, 0)
    result = imported(client, cid, whole)
    assert counts(result) == (3, size)
    assert result["table_summary"]["unresolved"] == 0
    # The receipt and its preview name the member and the file it repeats.
    [repeat] = result["table_summary"]["member_repeats"]
    assert "archive" not in repeat
    assert result["previewed"] == [repeat]
    assert f"内/改名.{kind}" in repeat["member_path"] and repeat["filename"] == f"单独.{kind}"
    other = make_case("Synthetic archive then file")
    assert counts(imported(client, other, whole)) == (size + 3, 0)
    again = imported(client, other, alone)
    assert counts(again) == (0, size)
    [repeat] = again["table_summary"]["member_repeats"]
    assert (repeat["filename"], repeat.get("archive")) == (f"改名.{kind}", "资料.zip" if route == "zip" else None)
    assert facts(database, cid) == facts(database, other) and len(facts(database, cid)) == size + 3
    restored = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
    assert facts(database, restored) == facts(database, cid)


@pytest.mark.parametrize("kind, route", [("csv", "directory"), ("xls", "zip"), ("xlsx", "directory"), ("pdf", "zip")])
def test_withdrawing_either_import_takes_only_what_it_alone_brought(client, database, make_case, kind, route):
    raw = encoded(kind, lines())
    size = 20 if kind == "pdf" else 4
    alone, whole = (f"单独.{kind}", raw), (route, [(f"甲.{kind}", raw), OTHER])
    cid = make_case("Synthetic withdrawal before the archive")
    withdraw(client, cid, imported(client, cid, alone))
    result = imported(client, cid, whole)
    assert counts(result) == (size + 3, 0) and "member_repeats" not in result["table_summary"]
    expected = facts(database, cid)
    for index, order in enumerate(permutations((alone, whole))):
        for first in (alone, whole):
            cid = make_case(f"Synthetic withdrawal {index} {first[0]}")
            results = {item[0]: imported(client, cid, item) for item in order}
            withdraw(client, cid, results[first[0]])
            # The archive holds the file too: it stays while either import does.
            assert len(facts(database, cid)) == (size + 3 if first is alone else size)
            assert imported(client, cid, first)["ok"] == (0 if first is alone else 3)
            assert facts(database, cid) == expected


def test_a_withdrawal_between_preview_and_commit_brings_the_file_in(client, database, make_case):
    raw = encoded("xlsx", lines())
    cid = make_case("Synthetic withdrawal under a preview")
    alone = imported(client, cid, ("甲.xlsx", raw))
    view = member_preview(client, cid, "zip", [("甲.xlsx", raw), OTHER])
    withdraw(client, cid, alone)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and counts(job["result"]) == (7, 0), job
    assert "member_repeats" not in job["result"]["table_summary"]


@pytest.mark.parametrize("route", ["zip", "directory"])
def test_an_archive_of_imported_files_only_adds_nothing(client, database, make_case, route):
    cid = make_case("Synthetic archive already imported")
    files = [(f"甲{index}.{kind}", encoded(kind, lines(4, 10 * index))) for index, kind in enumerate(("csv", "xls", "xlsx"))]
    for item in files:
        imported(client, cid, item)
    before = facts(database, cid)
    result = imported(client, cid, (route, files))
    assert counts(result) == (0, 12) and facts(database, cid) == before
    assert [item["filename"] for item in result["table_summary"]["member_repeats"]] == [name for name, _ in files]


@pytest.mark.parametrize("kind, ledger", [
    ("csv", {"reference": False}), ("xls", {"reference": False, "balance": False}),
    ("xlsx", {"reference": False, "balance": False, "twins": 2}), ("csv", {"balance": False, "twins": 1}),
    # The last row printed again where the ledger ends waits: it never counts because its file comes again.
    *((kind, {"reference": False, "twins": 1}) for kind in ("csv", "xls", "xlsx")),
], ids=["no number", "no number or balance", "equal rows", "one number twice", "last row again csv", "last row again xls",
        "last row again xlsx"])
def test_shared_files_come_to_the_same_flows_in_every_order(client, database, make_case, kind, ledger):
    """One file alone, in two archives and twice in a directory: each order gives the flows of its files read once."""
    raw = encoded(kind, lines(**ledger))
    items = [(f"单独.{kind}", raw), ("zip", [(f"甲.{kind}", raw), OTHER]),
             ("directory", [(f"一/甲.{kind}", raw), (f"二/副本.{kind}", raw), ("丙.xlsx", encoded("xlsx", lines(2, 200)))])]
    single = make_case("Synthetic files read once")
    for item in (items[0], OTHER, items[2][1][2]):
        imported(client, single, item)
    expected = facts(database, single)
    for index, order in enumerate(permutations(items)):
        cid = make_case(f"Synthetic shared files {index}")
        for item in order:
            imported(client, cid, item)
        assert facts(database, cid) == expected, [name for name, _ in order]


def test_another_member_stating_the_same_rows_meets_the_imported_file_as_before(client, database, make_case):
    raw, longer = encoded("xlsx", lines(4)), encoded("csv", lines(7))
    totals = set()
    items = [("甲.xlsx", raw), ("zip", [("甲.xlsx", raw), ("全年.csv", longer)])]
    for index, order in enumerate(permutations(items)):
        cid = make_case(f"Synthetic overlapping export {index}")
        for item in order:
            imported(client, cid, item)
        totals.add(str(facts(database, cid)))
        assert len(facts(database, cid)) == 7
    assert len(totals) == 1


def test_a_file_registered_under_other_facts_is_held_and_the_rest_imported(client, database, make_case):
    raw = encoded("xlsx", lines(3))
    cid = make_case("Synthetic other facts")
    imported(client, cid, ("甲.xlsx", raw))
    [flow] = database.q_raw("select id from flows where case_id=? and trade_no='SYN00000001'", [cid])
    database.x("update flows set payer_name='另一读法' where id=?", [flow["id"]])
    before = facts(database, cid)
    result = imported(client, cid, ("zip", [("甲.xlsx", raw), OTHER]))
    assert counts(result) == (3, 2)
    assert result["table_summary"]["reason_counts"]["conflicting_field"] == 1
    assert [row for row in facts(database, cid) if row in before] == before and len(facts(database, cid)) == 6


def restated(rows, change):
    return [rows[0], *([change.get(index, lambda cell: cell)(cell) for index, cell in enumerate(row)] for row in rows[1:])]


@pytest.mark.parametrize("longer, shorter", [
    (("长.csv", lines(4, reference=False)), ("短.xlsx", restated(lines(3, reference=False), {8: lambda _cell: "-"}))),
    (("甲.csv", restated(lines(4, balance=False), {2: lambda cell: cell.replace(" ", "T") + "+08:00"})),
     ("乙表.csv", restated(lines(3, balance=False), {2: lambda cell: cell + "+08:00"}))),
], ids=["a placeholder number", "T in the time"])
def test_a_file_that_joined_another_files_flows_joins_them_again(client, database, make_case, longer, shorter):
    longer, shorter = ((name, encoded(name.rsplit(".")[-1], rows)) for name, rows in (longer, shorter))
    items = [longer, shorter, ("zip", [shorter, OTHER])]
    remaining = set()
    for index, order in enumerate([(0, 1, 2), (0, 2, 1), (1, 0, 2), (2, 0, 1)]):
        cid = make_case(f"Synthetic joined file {index}")
        results = {number: imported(client, cid, items[number]) for number in order}
        assert not any(result["table_summary"]["unresolved"] for result in results.values()), order
        assert len(facts(database, cid)) == 7
        restored = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
        assert facts(database, restored) == facts(database, cid)
        for number in (0, 1):
            withdraw(client, cid, results[number])
        rows = database.q_raw("select trade_time,amount,payee_account from flows where case_id=? order by all", [cid])
        remaining.add(str(rows))
        assert len(rows) == 6, order
    assert len(remaining) == 1


@pytest.mark.parametrize("order", ["file, archive", "archive, file", "two archives"])
def test_sources_sharing_a_file_are_read_again_together(client, database, make_case, order):
    """An upgrade that reads a shared file otherwise changes each source holding it, and leaves no counted row waiting."""
    raw = encoded("xlsx", lines(3))
    alone, whole, more = ("甲.xlsx", raw), ("zip", [("甲.xlsx", raw), OTHER]), ("zip", [("甲.xlsx", raw), ("丙.csv", encoded("csv", lines(2, 300)))])
    cid = make_case("Synthetic shared file read again")
    for item in {"file, archive": (alone, whole), "archive, file": (whole, alone), "two archives": (whole, more)}[order]:
        imported(client, cid, item)
    expected = facts(database, cid)
    database.x("update flows set summary='旧读法' where case_id=? and trade_no='SYN00000001'", [cid])
    for session in database.q_raw("select import_id,request_json from import_sessions where case_id=? and stage='done'", [cid]):
        request = json.loads(session["request_json"])
        request.pop(imports.GENERATION_KEY, None)
        database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), session["import_id"]])
    database.x("update case_rereads set generation=0 where case_id=?", [cid])
    assert upgrade_reread.run_pending()["reread"] == 1
    state = client.get(f"/api/v1/cases/{cid}/reread").json()
    assert (state["state"], state["summary"]["removed"], state["needs_review"]) == ("current", 0, []), state
    assert facts(database, cid) == expected
    assert not database.q_raw("select 1 from import_records where case_id=? and disposition='unresolved'", [cid])


def test_a_file_whose_flow_a_table_of_two_sides_states_too_counts_once(client, database, make_case):
    """Both ends written alike, each row of the own book is a payment that table states (ruling of 2026-12-24): one
    each. The same book in an archive is the rows registered."""
    rows = lines(3, balance=False)
    sides = [["付款方账号", "付款方户名", "收款方账号", "收款方户名", "交易时间", "交易金额", "交易流水号", "币种"],
             *([row[6], row[7], row[0], row[1], row[2], row[3], row[8], row[9]] for row in rows[1:])]
    raw = encoded("xlsx", rows)
    cid = make_case("Synthetic flow of two sides")
    imported(client, cid, ("两端.csv", encoded("csv", sides)))
    assert counts(imported(client, cid, ("本账.xlsx", raw))) == (3, 0)
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == 3
    result = imported(client, cid, ("zip", [("本账.xlsx", raw), OTHER]))
    assert counts(result) == (3, 3) and not result["table_summary"].get("unresolved")
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == 6


def bank39(*, twins):
    """A bank feedback workbook of three numberless rows, the last printed again ``twins`` times."""
    columns, rows, held = sorted(table_import.BANK_FEEDBACK_39_COLUMNS), [], 500
    for number in range(3):
        held -= 100 + number
        stated = {**BANK39_VALUES, "交易时间": f"2026-03-04 09:1{number}:11", "交易金额": f"{100 + number}.00",
                  "交易余额": f"{held}.00", "交易流水号": "", "日志号": ""}
        rows.append([stated.get(name, "") for name in columns])
    return encoded("xlsx", [columns, *rows, *([rows[-1]] * twins)])


def total(database, cid):
    return tuple(database.q_raw("select count(*) n,sum(amount) amount from flows where case_id=?", [cid])[0].values())


@pytest.mark.parametrize("route", ["zip", "directory"])
@pytest.mark.parametrize("twins", [0, 1, 2])
def test_a_line_printed_again_beside_a_held_row_is_no_new_payment(client, database, make_case, route, twins):
    # The archive reads the holder's name otherwise than the file alone (F62), so its rows wait.
    # A line printed again with its balance moved the account once, however often it is printed (v14).
    raw = bank39(twins=twins)
    for order in permutations((("bank39.xlsx", raw), (route, [("bank39.xlsx", raw), OTHER]))):
        cid = make_case(f"Synthetic printed line of a held file, {order[0][0]} first")
        for item in order:
            if item[0] == "bank39.xlsx":
                table_file(client, cid, *item)
            else:
                imported(client, cid, item)
        assert total(database, cid) == (6, Decimal("636.00")), [name for name, _ in order]


@pytest.mark.parametrize("balance", [True, False])
@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_printed_line_waits_with_the_row_registered_under_other_facts(client, database, make_case, kind, balance):
    raw = encoded(kind, lines(3, reference=False, balance=balance, twins=1))
    cid = make_case("Synthetic printed line under other facts")
    imported(client, cid, (f"甲.{kind}", raw))
    before = total(database, cid)
    database.x("update flows set payee_bank='另一读法' where case_id=? and amount=12", [cid])
    result = imported(client, cid, ("zip", [(f"甲.{kind}", raw), OTHER]))
    # The row and its reprint are the file's own rows registered under other facts. Where they write a balance they wait,
    # as a workbook's do, and add no money: the balance is held against what the case holds, after the import.
    waits = 2 if kind == "xlsx" or balance else 0
    assert counts(result) == (3, 4 - waits) and result["table_summary"]["unresolved"] == waits
    assert total(database, cid) == (before[0] + 3, before[1] + 333)


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_file_named_for_another_account_adds_no_printed_line(client, database, make_case, kind):
    raw = encoded(kind, [row[2:] for row in lines(3, reference=False, twins=1)])
    cid = make_case("Synthetic file named for two accounts")
    imported(client, cid, (f"甲_6222020200099998888.{kind}", raw))
    imported(client, cid, ("zip", [(f"乙_6222020200099991111.{kind}", raw), OTHER]))
    assert total(database, cid) == (6, Decimal("366.00"))


@pytest.mark.parametrize("twins", [0, 1])
@pytest.mark.parametrize("route, kind", [("zip", "xlsx"), ("directory", "xlsx"), ("directory", "csv")])
@pytest.mark.parametrize("spelling", ["placeholder", "offset"])
def test_the_same_archive_again_joins_the_flows_it_joined(client, database, make_case, spelling, route, kind, twins):
    if spelling == "placeholder":
        longer, shorter = lines(5, reference=False), [row[:] for row in lines(3, reference=False, twins=twins)]
        for row in shorter[1:]:
            row[8] = "-"
    else:
        longer, shorter = lines(5), [row[:] for row in lines(3, twins=twins)]
        for row in longer[1:]:
            row[2] = row[2].replace(" ", "T") + "+08:00"
        for row in shorter[1:]:
            row[2] += "+08:00"
    whole = (route, [(f"短.{kind}", encoded(kind, shorter)), OTHER])
    cid = make_case("Synthetic archive imported twice beside a longer file")
    imported(client, cid, ("长.csv", encoded("csv", longer)))
    imported(client, cid, whole)
    assert total(database, cid) == (8, Decimal("393.00"))
    again = imported(client, cid, whole)
    assert again["ok"] == 0 and again["rows_dup"] + again["table_summary"]["unresolved"] == 6 + twins
    assert again["table_summary"]["unresolved"] <= twins
    assert total(database, cid) == (8, Decimal("393.00"))


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
@pytest.mark.parametrize("first, second", [
    ("zip", "zip"), ("zip", "directory"), ("directory", "zip"), ("zip", "alone"), ("alone", "zip")])
def test_the_same_bytes_named_for_another_account_are_not_a_second_ledger(client, database, make_case, kind, first, second):
    raw = encoded(kind, [row[2:] for row in lines(3, reference=False)])

    def item(route, account):
        name = f"甲_{account}.{kind}"
        return (name, raw) if route == "alone" else (route, [(name, raw)])

    cid = make_case("Synthetic file under two account names")
    imported(client, cid, item(first, "6222020200099998888"))
    result = imported(client, cid, item(second, "6222020200099991111"))
    assert result["ok"] == 0 and total(database, cid) == (3, Decimal("33.00"))
    case_packages.import_package(case_packages.export_package(cid)[0])


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
@pytest.mark.parametrize("first, second", [
    (("zip", "短"), ("zip", "别名")), (("directory", "a/短"), ("zip", "短")), (("zip", "短"), ("directory", "a/别名"))])
def test_a_renamed_file_joins_the_flows_its_bytes_joined(client, database, make_case, kind, first, second):
    longer, shorter = lines(5), [row[:] for row in lines(3, twins=1)]
    for row in longer[1:]:
        row[2] = row[2].replace(" ", "T") + "+08:00"
    for row in shorter[1:]:
        row[2] += "+08:00"
    raw = encoded(kind, shorter)
    cid = make_case("Synthetic renamed file beside a longer one")
    long = imported(client, cid, ("长.csv", encoded("csv", longer)))
    imported(client, cid, (first[0], [(f"{first[1]}.{kind}", raw)]))
    assert total(database, cid) == (5, Decimal("60.00"))
    again = imported(client, cid, (second[0], [(f"{second[1]}.{kind}", raw)]))
    assert again["ok"] == 0 and total(database, cid) == (5, Decimal("60.00"))
    withdraw(client, cid, long)
    assert total(database, cid) == (3, Decimal("33.00"))


FIRST, SECOND = "甲_6222020200099998888", "乙_6222020200099991111"


@pytest.mark.parametrize("route", ["zip", "directory"])
@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_one_file_under_two_account_names_counts_once_however_it_is_packed(client, database, make_case, kind, route):
    raw = encoded(kind, [row[2:] for row in lines(3, reference=False)])
    both = (route, [(f"{FIRST}.{kind}", raw), (f"{SECOND}.{kind}", raw)])
    for number, order in enumerate(((both,), (both, both), (both, (route, both[1][1:])), ((route, both[1][1:]), both),
                                    ((route, both[1][:1]), both))):
        cid = make_case(f"Synthetic file packed under two names, {number}")
        brought = [imported(client, cid, item) for item in order]
        assert total(database, cid) == (3, Decimal("33.00")), number
        kept = facts(database, cid)
        for result in brought[:-1]:
            withdraw(client, cid, result)
        if number in (0, 1, 3, 4):  # The last import holds the very file that counted: it stays with it.
            assert facts(database, cid) == kept, number
        imported(client, cid, order[-1])
        assert total(database, cid) == (3, Decimal("33.00")), number


@pytest.mark.parametrize("packed", ["one archive", "two archives"])
def test_an_upgrade_keeps_the_rows_an_earlier_reading_counted_under_both_names(client, database, make_case, monkeypatch, packed):
    raw = encoded("csv", [row[2:] for row in lines(3, reference=False)])
    first, second = ((f"{name}.csv", raw) for name in (FIRST, SECOND))
    cid = make_case("Synthetic upgrade of one file under two names")
    with monkeypatch.context() as earlier:
        for name in ("_bind_same_bytes", "_bind_repeated_members"):
            earlier.setattr(imports, name, lambda *args: None)
        for item in ((("zip", [first, second]),) if packed == "one archive" else (("zip", [first]), ("zip", [second]))):
            imported(client, cid, item)
    assert total(database, cid) == (6, Decimal("66.00"))
    before = facts(database, cid)
    for session in database.q_raw("select import_id,request_json from import_sessions where case_id=? and stage='done'", [cid]):
        request = json.loads(session["request_json"])
        request.pop(imports.GENERATION_KEY, None)
        database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), session["import_id"]])
    database.x("update case_rereads set generation=0 where case_id=?", [cid])
    upgrade_reread.run_pending()
    state = client.get(f"/api/v1/cases/{cid}/reread").json()
    assert state["needs_review"] and facts(database, cid) == before, state
    # The user may still open each one and see what the new reading makes of it.
    for item in state["needs_review"]:
        shown = client.post(f"/api/v1/cases/{cid}/reread/sources/{item['source_id']}/preview")
        assert shown.status_code == 200, shown.text
    assert not database.q_raw("select 1 from import_records where case_id=? and disposition='unresolved'", [cid])


def test_an_upgrade_reads_an_archive_anew_whose_second_name_always_waited(client, database, make_case):
    raw = encoded("csv", [row[2:] for row in lines(3, reference=False)])
    cid = make_case("Synthetic upgrade beside a waiting copy")
    result = imported(client, cid, ("zip", [(f"{FIRST}.csv", raw), (f"{SECOND}.csv", raw), OTHER]))
    assert (result["ok"], result["table_summary"]["unresolved"]) == (6, 3)
    expected = facts(database, cid)
    database.x("update flows set summary='旧读法' where case_id=?", [cid])
    for session in database.q_raw("select import_id,request_json from import_sessions where case_id=? and stage='done'", [cid]):
        request = json.loads(session["request_json"])
        request.pop(imports.GENERATION_KEY, None)
        database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), session["import_id"]])
    database.x("update case_rereads set generation=0 where case_id=?", [cid])
    upgrade_reread.run_pending()
    state = client.get(f"/api/v1/cases/{cid}/reread").json()
    assert (state["state"], state["needs_review"]) == ("current", []), state
    assert facts(database, cid) == expected


@pytest.mark.parametrize("other", [False, True])
@pytest.mark.parametrize("names", [("甲",), (FIRST, SECOND)])
@pytest.mark.parametrize("first", ["zip", "directory"])
def test_an_upgrade_leaves_rows_shared_with_a_source_it_cannot_read_again(client, database, make_case, first, names, other):
    raw = encoded("csv", lines(3) if len(names) == 1 else [row[2:] for row in lines(3, reference=False)])
    packed = [(f"{name}.csv", raw) for name in names] + [OTHER] * other
    items = [("zip", packed), ("directory", [packed[0], *([OTHER] if len(packed) == 1 else [])])]
    cid = make_case("Synthetic upgrade beside a directory")
    for item in items if first == "zip" else items[::-1]:
        result = imported(client, cid, item)
        if item[0] == "directory":
            directory = result
    before = facts(database, cid)
    # A number and a balance the original does not write: a summary alone no longer keeps two readings of a row apart (v14).
    database.x("update flows set trade_no='SYN-OLD',balance=777 where case_id=?", [cid])
    for session in database.q_raw("select import_id,request_json from import_sessions where case_id=? and stage='done'", [cid]):
        request = json.loads(session["request_json"])
        request.pop(imports.GENERATION_KEY, None)
        database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), session["import_id"]])
    database.x("update case_rereads set generation=0 where case_id=?", [cid])
    upgrade_reread.run_pending()
    # A directory waits for the user; the archive sharing its file waits with it, every row where it was.
    assert len(client.get(f"/api/v1/cases/{cid}/reread").json()["needs_review"]) == 2
    assert len(facts(database, cid)) == len(before)
    withdraw(client, cid, directory)
    left = {row["id"] for row in database.q_raw("select id from flows where case_id=?", [cid])}
    assert len(left) == 3 + 3 * other


@pytest.mark.parametrize("beside", ["alone", "zip", "current directory"])
@pytest.mark.parametrize("first", ["archive", "other"])
def test_an_upgrade_leaves_rows_shared_with_a_source_out_of_its_reach(client, database, make_case, monkeypatch, first, beside):
    raw = encoded("csv", lines(3))
    items = {"archive": ("zip", [("甲.csv", raw), OTHER]),
             "other": {"alone": ("甲.csv", raw), "zip": ("zip", [("甲.csv", raw)]), "current directory": ("directory", [("甲.csv", raw)])}[beside]}
    cid = make_case("Synthetic upgrade beside an original out of reach")
    results = {name: imported(client, cid, items[name]) for name in sorted(items, key=lambda name: name != first)}
    other = results["other"]["import_id"]
    before = total(database, cid)
    # A number and a balance the original does not write: a summary alone no longer keeps two readings of a row apart (v14).
    database.x("update flows set trade_no='SYN-OLD',balance=777 where case_id=?", [cid])
    for session in database.q_raw("select import_id,request_json from import_sessions where case_id=? and stage='done'", [cid]):
        if beside == "current directory" and session["import_id"] == other:
            continue
        request = json.loads(session["request_json"])
        request.pop(imports.GENERATION_KEY, None)
        database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), session["import_id"]])
    available = imports._source_available
    if beside != "current directory":
        monkeypatch.setattr(imports, "_source_available", lambda row: row["import_id"] != other and available(row))
    database.x("update case_rereads set generation=0 where case_id=?", [cid])
    upgrade_reread.run_pending()
    waiting = {item["source_id"] for item in client.get(f"/api/v1/cases/{cid}/reread").json()["needs_review"]}
    assert results["archive"]["import_id"] in waiting and total(database, cid) == before
    monkeypatch.setattr(imports, "_source_available", available)
    withdraw(client, cid, results["other"])
    assert total(database, cid) == before
