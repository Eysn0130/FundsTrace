"""Synthetic evidence of an account printed beside its main account."""
import csv
import io
from contextlib import nullcontext
from decimal import Decimal

import pytest
from openpyxl import Workbook

from app import account_identity, same_side_pairs, table_import
from app.services import import_posting_overlap as overlap
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen, withdraw
from test_folder_evidence import archive, complete
from test_main_account_across_files import FORMS, MAINS, SUB, under

BANKS = "合成松涛银行", "合成银杏银行城东支行"
MAIN = ("主账号", MAINS[0])
OWN = ("本方账号", SUB)
BANK = ("本方开户行", BANKS[0])

# The first and last credit are CNY. The middle credit is USD.
ONE = [{"currency": "CNY", "amount": "1444.50"}, {"currency": "USD", "amount": "722.25"}]
TWO = [{"currency": "CNY", "amount": "2889.00"}, {"currency": "USD", "amount": "1444.50"}]
LINES = [(2, "CNY", Decimal("711.25"), Decimal("9711.25")), (3, "USD", Decimal("722.25"), Decimal("10433.25")),
         (4, "CNY", Decimal("733.25"), Decimal("11166.25"))]


def _capture(columns, *, mapping=None):
    name, data = under("details.csv", MAINS[0], told=FORMS["both"], days=(1,))
    heads, row = list(csv.reader(io.StringIO(data.decode())))
    stream = io.StringIO()
    csv.writer(stream).writerows([[*(cell[i] for cell in columns), *rest[2:]] for i, rest in enumerate((heads, row))])
    raw = stream.getvalue().encode()
    plan = table_import.parse(raw, suffix=".csv", _structure_reading=True, _amount_sign=True,
                              _source_name=name, mapping=mapping)
    for field, label in (mapping or {}).items():
        assert [col["column"] for col in plan["mapping_evidence"] if col["field"] == field] == [label]
    overlap._capture_numbers(plan, {"suffix": ".csv", "filename": name}, lambda *a, **kw: nullcontext(io.BytesIO(raw)))
    assert plan[overlap.NUMBER_MEMBERS] == ["table.csv"]
    cells = plan.get(overlap.NUMBER_CELLS, {}).get(overlap.number_key(None, "table.csv", 2))
    return [item["self_account"] for item in plan["rows"]], {
        name: literal for _, name, literal, _ in (cells[2] if cells else ())
        if name in {overlap.WRITTEN_MAIN, overlap.WRITTEN_BANK}}


@pytest.mark.parametrize("name", ["账号", "帐号", "本方账号", "本方帐号", "本端账号", "交易账号", "交易帐号",
                                  "账户", "客户账号", "查询账号", "调单账号", "账户账号"])
@pytest.mark.parametrize("reverse", [False, True])
def test_physical_account_roles(name, reverse):
    columns = [("主帐号" if reverse else "主账号", MAINS[0]), (name, SUB), BANK]
    actual, cells = _capture(columns[::-1] if reverse else columns)
    assert actual == [SUB]
    assert cells == {overlap.WRITTEN_MAIN: "主账号 " + MAINS[0], overlap.WRITTEN_BANK: BANKS[0] + " 1"}


@pytest.mark.parametrize("columns", [
    [MAIN, ("管理账号", SUB), BANK], [MAIN, ("所属账号", SUB), BANK], [MAIN, ("账号（隐藏）", SUB), BANK],
    [MAIN, ("本方卡号", SUB), BANK], [MAIN, ("对手账号", SUB), BANK], [("业主账号", MAINS[0]), OWN, BANK],
    [MAIN, ("账号", SUB), ("账号", MAINS[1]), BANK], [MAIN, ("主账号", MAINS[1]), OWN, BANK],
    [MAIN, OWN, ("交易账号", MAINS[1]), BANK], [("主账号", "6200***0001"), OWN, BANK],
    [("主账号", "001"), OWN, BANK], [("主账号", ""), OWN, BANK],
    [OWN, (overlap.WRITTEN_MAIN, "主账号 " + MAINS[0]), (overlap.WRITTEN_BANK, BANKS[0] + " 1")],
    [MAIN, ("本方账号", SUB), ("本方账号", SUB), BANK],
    [MAIN, ("本方账\u200b号", SUB), BANK], [("管理主账号", MAINS[0]), OWN, BANK],
    [("主账号（隐藏）", MAINS[0]), OWN, BANK], [("主账号", "6.2001199E+18"), OWN, BANK],
    [("主账号", "0000000000000000"), OWN, BANK],
])
def test_no_authority(columns):
    actual, cells = _capture(columns)
    assert len(actual) == 1
    assert cells == {}


def test_explicit_main_selection():
    assert _capture([MAIN, ("账号", SUB), BANK], mapping={"self_account": "主账号"}) == ([MAINS[0]], {})


@pytest.mark.parametrize("sub", ["00001", "620099******0001", "6.20099E+18"])
def test_a_short_or_damaged_account_stays_unresolved(sub):
    name, data = under("details.csv", MAINS[0], told=FORMS["both"], bank=BANKS[0], sub=sub)
    raw = data.replace("主账号,账号,".encode(), "主账号,本方账号,".encode())
    plan = table_import.parse(raw, suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name=name)
    assert plan["rows"] == [] and plan["stats"]["reason_counts"] == {"conflicting_field": 3}
    overlap._capture_numbers(plan, {"suffix": ".csv", "filename": name}, lambda *a, **kw: nullcontext(io.BytesIO(raw)))
    assert plan[overlap.NUMBER_MEMBERS] == [] and plan[overlap.NUMBER_CELLS] == {}


@pytest.mark.parametrize("extra", [("账号", ""), ("交易账号", SUB), ("管理账号", MAINS[1]),
                                    ("对方开户行", BANKS[1]), (overlap.WRITTEN_MAIN, "主账号 " + MAINS[1])])
def test_an_unrelated_or_agreeing_column_cannot_displace_registered_evidence(extra):
    actual, cells = _capture([MAIN, OWN, BANK, extra])
    assert actual == [SUB]
    assert cells == {overlap.WRITTEN_MAIN: "主账号 " + MAINS[0], overlap.WRITTEN_BANK: BANKS[0] + " 1"}


def _pair(kind="bank"):
    files = []
    for i in range(2):
        bank = BANKS[i] if kind == "bank" else BANKS[0] + ("中央支行" if i else "")
        holder = "合成丙丁" if kind == "holder" and i else "虚构本方"
        name, raw = under(f"book{i}.csv", MAINS[i], told=FORMS["both"], bank=bank, holder=holder)
        lines = list(csv.reader(io.StringIO(raw.decode())))
        lines[0][1] = ("本方账号", "交易帐号")[i]
        for row, currency in zip(lines, ("币种", "CNY", "USD", "CNY")):
            row.append(currency)
            if i:
                row.reverse()
        s = io.StringIO()
        csv.writer(s).writerows(lines)
        files.append((name, s.getvalue().encode()))
    return files


def _book(files, *, hidden=False):
    book = Workbook()
    for i, (_, raw) in enumerate(files):
        sheet = book.create_sheet() if i else book.active
        for n, line in enumerate(csv.reader(io.StringIO(raw.decode()))):
            if hidden:
                line = [*(["管理账号", "管理开户行"] if not n else [MAINS[1 - i], BANKS[1 - i]]), *line]
            sheet.append(line)
        if hidden:
            sheet.column_dimensions["A"].hidden = sheet.column_dimensions["B"].hidden = True
    stream = io.BytesIO()
    book.save(stream)
    return "book.xlsx", stream.getvalue()


def _load(client, case, carrier):
    name, data = carrier
    view = preview(client, case, data, name)
    task = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert task["stage"] == "done", task
    assert account_identity.wait_idle(60)
    result = task["result"]
    base = f"/api/v1/cases/{case}"
    assert client.get(f"{base}/sources/{result['source_id']}/file").raise_for_status().content == data
    return result


def _check(client, database, case, copies):
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    pending = 3 if copies == 2 else 0
    assert stats["flows"] == 3 * copies
    assert stats["amount_totals"] == ([], ONE, TWO)[copies]
    assert same_side_pairs.undecided_count(case) == pending
    totals = [{**item, "count": count} for item, count in zip(ONE, [2, 1])]
    assert stats["certainty"]["confirmed"] == {"cnt": 3 if copies else 0, "amount_totals": totals if copies else []}
    assert stats["certainty"]["open"] == {"cnt": pending, "amount_totals": totals if pending else []}


def _links(client, database, case, source):
    by_member = []
    for doc in source["table_summary"]["documents"]:
        sid, path = source["source_id"], doc["member_path"]
        rows = client.get(f"/api/v1/cases/{case}/imports/{sid}/records", params={
            "member_path": path, "include_preview": False, "page_size": 100}).raise_for_status().json()["items"]
        assert [entry["source_row"] for entry in rows] == [2, 3, 4]
        assert all(entry["disposition"] in ("imported", "duplicate") for entry in rows)
        ids = [int(entry["flow_id"]) for entry in rows]
        booked = database.q_raw("""
            select r.source_row,f.currency,f.amount,f.balance,f.id,f.self_account,f.payee_account
            from import_records r join flow_sources s
              on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            join flows f on f.case_id=s.case_id and f.id=s.flow_id
            where r.case_id=? and r.source_id=? and r.member_path=? order by r.source_row""", [case, sid, path])
        assert [tuple(row.values()) for row in booked] == [(*line, fid, SUB, SUB) for line, fid in zip(LINES, ids)]
        by_member.append(ids)
    return by_member


@pytest.mark.parametrize("mode", ["zip", "book", "separate"])
@pytest.mark.parametrize("kind", ["bank", "holder", "branch"])
@pytest.mark.parametrize("reverse", [False, True])
def test_joining(mode, kind, reverse, client, database, make_case):
    files = _pair(kind)
    if reverse:
        files.reverse()
    case = make_case()
    if mode == "zip":
        carriers = [("two.zip", archive(files))]
    elif mode == "book":
        carriers = [_book(files, hidden=reverse)]
    else:
        carriers = files
    sources = [_load(client, case, carrier) for carrier in carriers]
    _check(client, database, case, 1 if kind == "branch" else 2)
    left, right = [ids for source in sources for ids in _links(client, database, case, source)]
    if kind == "branch":
        assert left == right
        assert sum(source["rows_dup"] for source in sources) == 3
    else:
        assert set(left).isdisjoint(right)
        assert all(source["rows_dup"] == 0 for source in sources)


def test_lifetime(client, database, make_case):
    case = make_case()
    left, right = _pair()
    a = _load(client, case, left)
    b = _load(client, case, right)
    _check(client, database, case, 2)
    [one], [two] = _links(client, database, case, a), _links(client, database, case, b)
    assert set(one).isdisjoint(two)
    again = _load(client, case, ("again.csv", right[1]))
    _check(client, database, case, 2)
    assert again["rows_dup"] == 3
    assert _links(client, database, case, again) == [two]
    assert withdraw(client, case, b) == 200
    _check(client, database, case, 2)
    assert _links(client, database, case, again) == [two]
    assert withdraw(client, case, a) == 200
    _check(client, database, case, 1)
    assert withdraw(client, case, again) == 200
    _check(client, database, case, 0)


def test_case_restore(client, database, make_case):
    case = make_case()
    files = _pair()[::-1]
    bundle = _load(client, case, ("pair.zip", archive(files)))
    assert bundle["readings"]["posting_identity"] == "posting-identity-v27+unmapped-source-reference-v5"
    _check(client, database, case, 2)
    left, right = _links(client, database, case, bundle)
    assert set(left).isdisjoint(right)

    def written(cid):
        return database.q_raw("""select member_path,header_row,source_row,heading,literal from source_number_cells
            where case_id=? order by all""", [cid])

    cells = written(case)
    assert len(cells) == 12
    data = client.get(f"/api/cases/{case}/export").raise_for_status().content
    copy = client.post("/api/cases/import", files={"file": ("pair.fundcase", data)}).raise_for_status().json()["case_id"]
    _check(client, database, copy, 2)
    assert written(copy) == cells
    same = _load(client, copy, files[0])
    _check(client, database, copy, 2)
    assert same["rows_dup"] == 3
    assert withdraw(client, copy, same) == 200
    _check(client, database, copy, 2)
    _check(client, database, case, 2)


@pytest.mark.parametrize("column", [
    ("管理开户行", BANKS[1]), ("对方开户行", BANKS[1]), ("隐藏开户行", BANKS[1]),
    ("开户行（管理）", BANKS[1]), ("本方开户行", "未\u200b知银行"), ("本方开户行", "***银行"),
    ("本方开户行", "未知银行"), ("本方开户行", "XX银行"), ("本方开户行", "不详银行")])
def test_unrelated_or_unknown_bank(column):
    actual, cells = _capture([MAIN, OWN, column])
    assert actual == [SUB]
    assert cells == {overlap.WRITTEN_MAIN: "主账号 " + MAINS[0]}


@pytest.mark.parametrize("bank", ["本方银行", "本方开户行"])
def test_contradictory_banks(bank):
    actual, cells = _capture([MAIN, OWN, BANK, (bank, BANKS[1])])
    assert actual == [SUB]
    assert cells == {overlap.WRITTEN_MAIN: "主账号 " + MAINS[0]}


def test_mapped_other_role():
    actual, cells = _capture([MAIN, OWN, BANK], mapping={"counter_bank": "本方开户行"})
    assert actual == [SUB]
    assert cells == {overlap.WRITTEN_MAIN: "主账号 " + MAINS[0]}


@pytest.mark.parametrize("kind", ["bank", "holder", "branch"])
def test_two_regions(kind, client, database, make_case):
    first, second = _pair(kind)
    raw = first[1] + second[1]
    case = make_case()
    result = _load(client, case, ("regions.csv", raw))
    assert result["table_summary"]["documents"][0]["header_rows"] == [1, 5]
    assert result["ok"] + result["rows_dup"] == 6
    _check(client, database, case, 1 if kind == "branch" else 2)
    rows = database.q_raw("""
        select r.source_row, r.disposition, f.currency, f.amount, f.balance,
               json_extract_string(r.details_json, '$.reason') as why
        from import_records r join flow_sources s
          on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        join flows f on f.case_id=s.case_id and f.id=s.flow_id
        where r.case_id=? and r.source_id=? order by r.source_row""", [case, result["source_id"]])
    assert [(r["source_row"], r["currency"], r["amount"], r["balance"]) for r in rows] == [
        (n + offset, currency, amount, balance) for offset in (0, 4) for n, currency, amount, balance in LINES]
    assert [r["disposition"] for r in rows] == ["imported"] * 3 + ["duplicate" if kind == "branch" else "imported"] * 3
    for row in rows:
        assert overlap.WRITTEN_MAIN not in row["why"] and overlap.WRITTEN_BANK not in row["why"]
        if kind == "bank":
            n = row["source_row"]
            assert f"R{n}C{1 if n < 5 else 13}，" in row["why"]


@pytest.mark.parametrize("kind", ["bank", "holder", "branch"])
@pytest.mark.parametrize("separate", [False, True])
def test_repeated_management_columns(kind, separate, client, database, make_case):
    case = make_case()
    files = []
    for name, raw in _pair(kind):
        lines = list(csv.reader(io.StringIO(raw.decode())))
        stream = io.StringIO()
        csv.writer(stream).writerows([line + (["管理编号", "管理编号"] if not n else ["9302", "7619"])
                                      for n, line in enumerate(lines)])
        files.append((name, stream.getvalue().encode()))
    carriers = files[::-1] if separate else [("printed.zip", archive(files))]
    results = [_load(client, case, carrier) for carrier in carriers]
    _check(client, database, case, 1 if kind == "branch" else 2)
    left, right = [ids for result in results for ids in _links(client, database, case, result)]
    if kind == "branch":
        assert left == right
    else:
        assert set(left).isdisjoint(right)


def test_missing_or_masked_identity_does_not_split_a_proved_reprint(client, database, make_case):
    left, (name, raw) = _pair()
    header, *lines = csv.reader(io.StringIO(raw.decode()))
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow([*header, "管理开户行"])
    for row, bank, holder in zip(lines, ("未知银行", "***银行", ""), ("", "虚构**", "虚构本方"), strict=True):
        row[header.index("本方开户行")] = bank
        row[header.index("本方户名")] = holder
        writer.writerow([*row, BANKS[1]])
    case = make_case()
    result = _load(client, case, ("statements.zip", archive([left, (name, stream.getvalue().encode())])))
    _check(client, database, case, 1)
    original, repeated = _links(client, database, case, result)
    assert original == repeated and result["rows_dup"] == 3
