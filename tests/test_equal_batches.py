"""Payrolls and fees book hundreds of equal payments in one second: comparing them must not grow with the square."""
import cProfile
import csv
import datetime as dt
import io
import random
import re
import time
import zipfile
from collections import defaultdict
from decimal import Decimal
from types import SimpleNamespace

import openpyxl
import pytest

from app import duckdb_engine
from app.services import import_posting_overlap, import_reprints
from test_automatic_table_import import preview as upload
from test_folder_evidence import complete

HEADERS = ("本方账号", "本方户名", "交易时间", "收付标志", "交易金额", "余额", "对方账号", "对方户名", "交易流水号", "摘要")
ROWS = 600
# Measured 1 to 3 s; the comparison of every row with every other took 15 to 40 s.
SECONDS = 10


def _batch(numbers, balances, start=10_000_000, log=None, summary=True, memo=False):
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow((*(HEADERS if summary else HEADERS[:-1]), *(("日志号",) if log else ()), *(("备注",) if memo else ())))
    for index in range(ROWS):
        start -= 100
        writer.writerow(("6222000000000000011", "合成甲", "2024-01-05 10:00:00", "出", "100.00",
                         f"{start}.00" if balances else "", "6222000000000000022", "合成乙",
                         f"{numbers}{index:06d}" if numbers else "", *(("代发",) if summary else ()),
                         *((f"{log}{index:06d}",) if log else ()), *(("合成备注",) if memo else ())))
    return text.getvalue().encode("utf-8-sig")


@pytest.mark.parametrize("first,second,kept", [
    pytest.param(("A", True), ("B", True, 20_000_000), ROWS, id="numbers and balances"),
    pytest.param(("A", False), ("B", False), ROWS, id="numbers"),
    pytest.param(("", True), ("", True, 20_000_000), ROWS, id="balances"),
    pytest.param(("A", True), ("", False), ROWS, id="one side writes neither"),
    pytest.param(("A", True), ("A", True), 0, id="the same rows")])
def test_a_second_file_of_equal_payments_is_compared_in_linear_time(client, database, make_case, monkeypatch, first, second, kept):
    held, spent = import_posting_overlap.held_rows, []

    def timed(*args, **kwargs):
        before = time.thread_time()
        try:
            return held(*args, **kwargs)
        finally:
            spent.append(time.thread_time() - before)
    monkeypatch.setattr(import_posting_overlap, "held_rows", timed)
    cid = make_case("SYN equal payments")
    for name, content in (("a.csv", _batch(*first)), ("b.csv", _batch(*second))):
        view = upload(client, cid, content, name)
        assert complete(client, cid, view, ready=True)["stage"] == "done"
    assert spent and max(spent) < SECONDS
    counted = database.q_raw("select count(*) n from import_records where case_id=? and source_id=? and disposition='imported'",
                             [cid, view["import_id"]])
    assert counted[0]["n"] == kept


@pytest.mark.parametrize("first,second", [
    pytest.param(("", False), ("", False), id="neither"),
    pytest.param(("", False), ("A", True), id="only the second writes both"),
    pytest.param(("A", True), ("", False), id="only the first writes both"),
    pytest.param(("", True), ("", True, 20_000_000), id="balances"),
    pytest.param(("", False, 0, "9"), ("", False, 0, "8"), id="a number that no field reads"),
    pytest.param(("", False), ("", False, 0, None, False), id="the second without summaries"),
    pytest.param(("A", True, 10_000_000, None, True, True), ("B", True, 20_000_000, None, True, True), id="a summary and a note"),
    pytest.param(("", False, 0, "9", True, True), ("", False, 0, "9", True, True), id="a summary, a note and a number that no field reads")])
def test_six_times_the_rows_take_six_times_the_steps(client, database, make_case, monkeypatch, first, second):
    """Counted in calls, not seconds: a comparison of each row with every other shows in both files."""
    held, find = import_posting_overlap.held_rows, import_posting_overlap._find_same_ledger_repeats

    def counted(*args, **kwargs):
        profile = cProfile.Profile()
        try:
            return profile.runcall(held, *args, **kwargs)
        finally:
            steps.append(sum(entry.callcount for entry in profile.getstats()))

    def one_set(*args):
        found, content, peers = find(*args)
        assert len({id(alike) for alike in peers.values()}) <= 1  # One for the table, not one for each of its rows.
        return found, content, peers
    monkeypatch.setattr(import_posting_overlap, "held_rows", counted)
    monkeypatch.setattr(import_posting_overlap, "_find_same_ledger_repeats", one_set)
    taken = []
    for rows in (100, 600):
        monkeypatch.setitem(globals(), "ROWS", rows)
        cid = make_case(f"SYN {rows} equal payments")
        for name, content in (("a.csv", _batch(*first)), ("b.csv", _batch(*second))):
            steps = []
            upload(client, cid, content, name) if name == "b.csv" else complete(client, cid, upload(client, cid, content, name), ready=True)
            taken.append(steps[0])
    assert taken[2] < 8 * taken[0] and taken[3] < 8 * taken[1], taken


@pytest.mark.parametrize("seed", range(6))
def test_a_crowd_gives_the_pairs_that_comparing_each_with_each_gives(monkeypatch, seed):
    """The pairs are counted by what rows write; the answer is that of the plain comparison, at the limit too."""
    draw, limit = random.Random(seed), (3, 20, 100)[seed % 3]
    monkeypatch.setattr(import_reprints, "PAIR_LIMIT", limit)
    con = duckdb_engine.connect()

    def q_raw(sql, params):
        cursor = con.execute(sql, params)
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]
    monkeypatch.setattr(import_reprints, "db", SimpleNamespace(q_raw=q_raw))
    kinds = {"id": "bigint", "balance": "decimal(38,2)", "amount": "decimal(38,2)", "trade_time": "timestamp", "trade_time_utc": "timestamp"}
    columns = [*dict.fromkeys(["id", "case_id", "currency", "self_account", "trade_no", "payer_account", "payee_account",
                               "balance", "amount", "trade_time", "trade_time_utc", *import_reprints.FIELDS])]
    con.execute(f"create table flows({','.join(name + ' ' + kinds.get(name, 'varchar') for name in columns)})")
    # Registered rows whose balance stands still are looked up here; this case has none.
    con.execute("create table flow_sources(case_id varchar,flow_id bigint,source_id varchar,source_row bigint)")
    con.execute("create table import_records(case_id varchar,source_id varchar,member_path varchar,record_no bigint,disposition varchar,details_json varchar)")
    con.execute("create table import_source_operations(case_id varchar,source_id varchar,active boolean)")
    exceeded = 0
    for _ in range(12):
        numbers, balances, ends = (draw.choice((1, 2, 30)) for _ in range(3))

        def written():
            # A party cell that holds nothing, a blank and a dash all name nobody.
            other, paid = draw.choice(("", None, "-", *(f"SYN-{end}" for end in range(ends)))), draw.random() < .8
            return {"self_account": "SYN", "payer_account": "SYN" if paid else other, "payee_account": other if paid else "SYN",
                    "trade_time": dt.datetime(2026, 1, 1, 10, 0, draw.randrange(2)), "trade_time_utc": None, "amount": Decimal("100.00"),
                    "currency": "CNY", "balance": draw.choice((None, *map(Decimal, range(balances)))),
                    "trade_no": draw.choice(("", None, *(f"N{number}" for number in range(numbers))))}
        flows = [{**written(), "id": number, "case_id": "c"} for number in range(1, draw.choice((8, 60)))]
        rows = [{**written(), "_source_row": number} for number in range(1, draw.choice((8, 60)))]
        con.execute("delete from flows")
        con.executemany(f"insert into flows values({','.join('?' * len(columns))})", [[flow.get(name) for name in columns] for flow in flows])

        def end(row):
            other = row["payee_account" if row["payer_account"] == "SYN" else "payer_account"]
            return "" if other in (None, "-") else other
        groups = defaultdict(list)
        for row in rows:
            for flow in flows:
                if flow["payer_account"] is None or any(row[name] != flow[name] for name in ("trade_time", "amount")) or (row["payer_account"] == "SYN") != (flow["payer_account"] == "SYN"):
                    continue
                number = bool(row["trade_no"]) and row["trade_no"] == flow["trade_no"]
                balance = row["balance"] is not None and row["balance"] == flow["balance"]
                if (balance or None in (row["balance"], flow["balance"])) and (
                        not end(row) or end(flow) in ("", end(row)) or number and balance):
                    groups[row["trade_time"], row["payer_account"] == "SYN"].append((row["_source_row"], flow["id"], number, balance))
        expected = set()
        for pairs in groups.values():
            exceeded += len(pairs) > limit
            for chosen in (pairs, [pair for pair in pairs if pair[2]], [pair for pair in pairs if pair[3]]):
                if len(chosen) <= limit:
                    expected.update(pair[:2] for pair in chosen)
        found = import_reprints.candidates("c", {0: rows}, {}, set())
        assert {(row, flow) for row, same in found.items() for flow in same} == expected
    assert exceeded


def _workbook(numbers):
    """Rows equal in every mapped field; the raw numeric cells of a column that no field reads."""
    book = openpyxl.Workbook()
    book.active.append([*HEADERS, "日志号"])
    for index in range(len(numbers)):
        book.active.append(["6222000000000000011", "合成甲", "2024-01-05 10:00:00", "出", "100.00", None, "6222000000000000022",
                            "合成乙", None, "代发", 987654000 + index])
    saved, changed = io.BytesIO(), io.BytesIO()
    book.save(saved)
    with zipfile.ZipFile(saved) as source, zipfile.ZipFile(changed, "w") as target:
        for name in source.namelist():
            content = source.read(name)
            if name == "xl/worksheets/sheet1.xml":
                for index, number in enumerate(numbers):
                    assert content.count(b"<v>%d</v>" % (987654000 + index)) == 1
                    content = content.replace(b"<v>%d</v>" % (987654000 + index), b"<v>%s</v>" % number.encode())
            target.writestr(name, content)
    return changed.getvalue()


@pytest.mark.parametrize("numbers,kept", [
    (("1001", "1001.0", "1001"), 2), (("1001.0", "1001", "1001"), 2), (("1001", "1001", "1001.0"), 2), (("1001", "1001", "1001"), 1)])
def test_cells_that_python_calls_equal_are_read_as_they_are_written(client, make_case, numbers, kept):
    cid = make_case("SYN numbers of a workbook")
    job = complete(client, cid, upload(client, cid, _workbook(numbers), "a.xlsx"), ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == kept


def test_rows_of_two_books_meet_a_file_whose_original_is_gone(client, database, make_case):
    """What one registered row states does not take the place of the numbers stored for all of them."""
    rows = [_paid(own, number, "代发") for own, number in ((True, 9002), (True, 9001), (False, 9001), (False, 9002), (True, 9003))]
    cid = make_case("SYN original gone")
    view = upload(client, cid, _two_texts([(*row[:-1], "") for row in rows]), "a.csv")
    assert complete(client, cid, view, ready=True)["stage"] == "done"
    with database._lock:
        database.con().execute("update import_sessions set source_state='cleaned' where case_id=? and import_id=?", [cid, view["import_id"]])
    view = upload(client, cid, _two_texts([(*row[:-1], "") for row in rows[::-1]]), "b.csv")
    assert complete(client, cid, view, ready=True)["stage"] == "done"
    assert database.q_raw("select count(*) n from flows where case_id=?", [cid])[0]["n"] == 5


def _mixed(seed, rows=60):
    """One second and amount; numbers, balances, names and summaries differ, are blank or cannot be read."""
    draw, text = random.Random(seed), io.StringIO()
    writer = csv.writer(text)
    writer.writerow((*HEADERS, "凭证号", "父流水号"))
    for index in range(rows):
        writer.writerow(("6222000000000000011", draw.choice(("合成甲", "")), draw.choice(("2024-01-05 10:00:00", "2024-01-05T10:00:00")),
                         "出", "100.00", draw.choice(("", f"{9000 - index}.00", "5000.00")), draw.choice(("6222000000000000022", "")),
                         draw.choice(("合成乙", "合成丙", "")), draw.choice(("", "", f"A{index:03d}", "A001")),
                         draw.choice(("代发", "工资", "")), draw.choice(("", f"{index % 9:04d}", str(index % 9), "合成号")),
                         draw.choice(("", "", "P1"))))
    return text.getvalue().encode("utf-8-sig")


def _two_texts(rows):
    text = io.StringIO()
    csv.writer(text).writerows([(*HEADERS[:5], "对方账号", "对方户名", "日志号", "摘要", "备注"), *rows])
    return text.getvalue().encode("utf-8-sig")


def _paid(paid, number, summary):
    book, other = ("6222000000000000011", "合成甲"), ("6222000000000000022", "合成乙")
    return (*(book if paid else other), "2024-01-05 10:00:00", "出" if paid else "进", "100.00", *(other if paid else book), number, summary, "合成备注")


@pytest.mark.parametrize("content,name", [
    pytest.param(_two_texts([_paid(True, 900000 + index, ("代发", "退款")[index % 2]) for index in range(8)]), "a.csv", id="two summaries"),
    pytest.param(_two_texts([_paid(index < 3, 900000 + index, "代发") for index in range(6)]), "a.csv", id="both books"),
    pytest.param(_workbook(("2002", "1001", "1001.0")), "a.xlsx", id="one number written twice")])
def test_a_row_keeps_its_note_beside_rows_that_say_nothing(client, make_case, monkeypatch, content, name):
    """A row of other facts, or of cells that Python calls equal, is not the last row that this one is told apart from."""
    held, noted = import_posting_overlap.held_rows, []

    def read(case, plan, *args, **kwargs):
        result = held(case, plan, *args, **kwargs)
        noted.append((sorted(result), {name: plan.get(name) for name in ("_source_reference_notes", "_card_posting_keys", "_card_conflict_notes")},
                      sorted(plan.get("_former_fold_rows", ())), [record["details"].get("reason") for record in plan["records"]]))
        return result
    monkeypatch.setattr(import_posting_overlap, "held_rows", read)
    upload(client, make_case("SYN by kind"), content, name)
    monkeypatch.setattr(import_posting_overlap._Alike, "meeting", lambda self, _own, others: sorted({*self._places, *others}))
    monkeypatch.setattr(import_posting_overlap._OtherFacts, "beside", lambda self, _entry: list(self._places))
    upload(client, make_case("SYN one by one"), content, name)
    assert noted[0] == noted[-1] and all(noted[0][3])


@pytest.mark.parametrize("seed", range(2))
def test_leaving_rows_out_by_group_changes_no_outcome(client, database, make_case, monkeypatch, seed):
    """Against the same check that meets every registered row and every class of registered flows one by one."""
    def outcome(title):
        cid, stored = make_case(title), []
        for name, content in (("a.csv", _mixed(seed)), ("b.csv", _mixed(seed, 40) if seed else _mixed(100))):
            view = upload(client, cid, content, name)
            assert complete(client, cid, view, ready=True)["stage"] == "done"
            stored.append([(row["disposition"], row["reason_code"], re.sub(r"[0-9a-f]{32}(?![0-9a-f])", "ID", row["details_json"]), row["place"])
                           for row in database.q_raw(
                """select r.disposition,r.reason_code,r.details_json,f.flow_id-(select min(id) from flows where case_id=r.case_id) place
                   from import_records r left join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
                   where r.case_id=? and r.source_id=? order by r.record_no""", [cid, view["import_id"]])])
        return stored

    grouped = outcome("SYN grouped")
    assert len({row[0] for source in grouped for row in source}) > 1
    monkeypatch.setattr(import_posting_overlap._Competitors, "of", lambda self, *_row: list(self._entries))
    monkeypatch.setattr(import_posting_overlap._Alike, "meeting", lambda self, _own, others: sorted({*self._places, *others}))
    monkeypatch.setattr(import_posting_overlap._OtherFacts, "beside", lambda self, _entry: list(self._places))
    monkeypatch.setattr(import_posting_overlap._Standing, "meeting", lambda self, _numbers: range(len(self.classes)))
    assert grouped == outcome("SYN one by one")
