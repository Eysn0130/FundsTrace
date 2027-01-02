"""Every kind of question the program can write is still asked after the pair rules ran again and the program was
closed and started again, and restores with its case package as it was asked. Synthetic data only.

A question the restore doesn't know refuses the whole package. So a kind without an example here fails the first test:
each place that writes a row's question, each question kept with a row, and each kind asked between two books.
"""
import ast
import io
import json
import re
import sys
import threading
from collections import Counter
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import Workbook
import pytest

from app import account_identity, confirmed_totals, db, mirror_pairs, mirror_unequal, source_ledger, table_amount_sign, table_import, table_structure_reading
from app.main import app
from app.services import imports, upgrade_reread
import test_loan_ledger_balances as loans
import test_mirror_unequal as unequal
import test_original_currency as originals
import test_second_table_under_an_unknown_heading as second_tables
from test_cross_source_support import posting, two_sheets
from test_identity_complement import HEAD as GROUPED_HEAD, interleaved
from test_near_times import bring_in, zipped
from test_package_round_trip import _facts, _package, _restore
from test_row_direction_answer import waited

APP = Path(__file__).resolve().parents[1] / "app"
OWN, PEER, OTHER = "6222000000000018", "6222000000000026", "6222000000000034"


def _lines(*rows):
    return "\n".join(",".join(map(str, row)) for row in rows) + "\n"


def _ledger(headings, *rows):
    return _lines(("交易时间", "本方账号", "对方账号", "收付标志", "交易金额", *headings),
                  *((f"2030-03-0{day} 09:10:11", OWN, *row) for day, row in enumerate(rows, 4)))


def _accounts():
    first, second = originals.ledger(), originals.ledger(rows=6, equal=False)
    return _lines((f"账号：{originals.OWN}", *[""] * 6), *([row[0], *row[2:]] for row in first),
                  (f"账号：{originals.OTHER}", "", "", "", "", "9000.00", "90000.00"), *([row[0], *row[2:]] for row in second[1:]))


def _beside():
    right = second_tables.ledger(second_tables.LATER, year=2025, swap="money")
    return _lines([*second_tables.HEAD, *[""] * 8], *([*one, "", *two] for one, two in zip(second_tables.ledger(second_tables.OWN), right)))


def _stands_still():
    return _lines(("交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "余额", "交易状态"),
                  *((f"2030-04-01 09:0{at}:00", own, PEER, side, amount, balance, state) for at, (own, side, amount, balance, state) in enumerate([
                      (OTHER, "进", "1000.00", "1000.00", "成功"), (OTHER, "出", "100.00", "900.00", "成功"), (OTHER, "出", "50.00", "850.00", "成功"),
                      (OTHER, "出", "51.00", "799.00", "成功"), (OWN, "出", "310.00", "1000.00", "9"), (OWN, "出", "320.00", "1000.00", "9"),
                      (OWN, "出", "330.00", "1000.00", "9")])))


def _disputed_return():
    """One possible debit remains after a reversal. The repeated section disagrees on the closing balance."""
    from test_return_interval_boundaries import _rows, _statement
    second = _rows("offset")
    second[2:6] = [second[3], second[2], second[5], second[4]]
    return _statement([*_rows("copy"), *second]).decode("utf-8-sig")


def _original_amounts():
    rows = [("付", "700.00", "CNY", "700.00"), ("收", "111.00", "USD", "737.00"), ("付", "122.00", "USD", "774.00"),
            ("收", "811.00", "CNY", "811.00"), ("付", "144.00", "USD", "848.00"), ("收", "155.00", "USD", "885.00")]
    return _lines((f"账号：{OWN}", *[""] * 6), ("交易时间", "对方账号", "收付标志", "原币金额", "币种", "变动金额", "余额"),
                  *((f"2026-01-0{day} 10:00:00", PEER, *row, "") for day, row in enumerate(rows, 1)))


def _like_a_balance():
    """The last row's amount is the balance the book stands at; it names nobody and says nothing of a balance."""
    return _lines(("交易时间", "本方账号", "交易金额", "收付标志", "对方账号", "对方户名", "账户余额", "备注"),
                  ("2024-03-01 09:30:05", OWN, "5000.00", "进", PEER, "合成甲", "5000.00", "转账"),
                  ("2024-03-02 09:30:05", OWN, "90.00", "出", PEER, "合成甲", "4910.00", "转账"),
                  ("2024-03-03 09:30:05", OWN, "400.00", "进", PEER, "合成甲", "5310.00", "转账"),
                  ("2024-03-09 09:30:05", OWN, "5310.00", "进", "", "", "5310.00", "月结"))


def _two_clocks():
    rows = [("00:00:01", "2024/1/04 23:59", "0.00", "1200.00", "1200.00"), ("11:11:12", "2024/1/04 11:11", "300.50", "0.00", "899.50"),
            ("09:11:12", "2024/1/05 9:11", "0.00", "100.50", "1000.00"), ("13:11:00", "2024/1/06 13:11", "45.00", "0.00", "955.00")]
    return _lines(("交易时间", "交易时间", "明细号", "交易账号", "摘要", "借方发生额", "贷方发生额", "账户余额", "对方账号", "对方户名", "交易流水号"),
                  *((clock, moment, at, OWN, "转账", out, came, left, PEER, "合成甲", f"ABCD00000000000000{at}")
                    for at, (clock, moment, out, came, left) in enumerate(rows, 1)))


def _units(above=(), between=()):
    rows = [(f"2026-05-0{at} 08:01:02", OWN, "12.50", "收", str(100 + 12.5 * at), PEER, "虚构甲", "货款") for at in range(1, 7)]
    return [*above, ("交易时间", "本方账号", "交易金额", "收付标志", "余额", "对方账号", "对方户名", "摘要"), *rows[:3], *between, *rows[3:]]


def _workbook(*sheets):
    book, held = Workbook(), io.BytesIO()
    for number, lines in enumerate(sheets, 1):
        page = book.active if number == 1 else book.create_sheet(f"表{number}")
        for line in lines:
            page.append(line)
    book.save(held)
    return held.getvalue()


def _short_row():
    """The third payment lacks a cell: USD stands where the remarks stand, or the remark itself is missing."""
    return _ledger(("余额", "备注", "币种"), (PEER, "出", "10.00", "90.00", "", "CNY"), (PEER, "出", "11.00", "79.00", "货款", "CNY"),
                   (PEER, "出", "12.00", "67.00", "USD"), (PEER, "出", "13.00", "54.00", "", "CNY"), (PEER, "出", "14.00", "40.00", "货款", "CNY"))


# What is imported, one file after the other: a text or a workbook.
CASES = {
    "direction": [_ledger((), (PEER, "", "7.00"), (PEER, "出", "5.00"))],
    "party": [_lines(("交易时间", "交易金额", "借贷标志", "账号", "对方"), ("2024-03-01 09:30:05", "100.25", "贷", OWN, PEER),
                     ("2024-03-02 09:30:05", "101.25", "借", OWN, "虚构乙"), ("2024-03-03 09:30:05", "102.25", "贷", OWN, "-"))],
    "party, two numbers": [_lines(("交易时间", "本方账号", "对方账号", "交易对手账号", "收付标志", "交易金额"),
                                  ("2030-03-04 09:10:11", OWN, PEER, OTHER, "出", "100.00"), ("2030-03-05 09:10:11", OWN, PEER, PEER, "出", "30.00"))],
    "party, another table beside": [_beside()],
    "orientation": [_lines(("交易时间", "付款方账号", "收款方账号", "交易金额", "交易币种"), ("2030-03-04 09:10:11", OWN, PEER, "-100.00", "CNY"),
                           ("2030-03-05 09:10:11", OWN, PEER, "30.00", "CNY"))],
    "currency": [_ledger(("币种",), (PEER, "出", "100.00", "某币"), (PEER, "出", "30.00", "CNY"))],
    "currency, no payment without it": [_ledger(("币种",), (PEER, "出", "100.00", "人民币万元"), (PEER, "出", "30.00", "CNY"))],
    "currency, two amounts": [_original_amounts()],
    "currency, the booked one": [_ledger(("交易币种", "入账金额", "入账币种"), (PEER, "出", "100.00", "USD", "700.00", "某币"),
                                         (PEER, "出", "30.00", "CNY", "30.00", "CNY"))],
    "currency, named above": ["币种说明：外币账户请见附表\n" + _lines(("交易时间", "付款账号", "收款账号", "交易金额"), ("2026-01-02 10:00:00", OWN, PEER, "12.34"))],
    "status": [_ledger(("交易状态",), (PEER, "出", "100.00", "9"), (PEER, "出", "31.00", "成功"))],
    "status, a code": [_ledger(("币种", "交易状态"), (PEER, "出", "10.00", "人民币", "I"), (PEER, "出", "11.00", "人民币", "A"))],
    "status, a type of the bank": [_ledger(("交易类型",), (PEER, "出", "5.00", "消费"), (PEER, "", "7.00", "预授权冻结"))],
    "status, the balance stands still": [_stands_still()],
    "status, a return with conflicting closing balances": [_disputed_return()],
    "status, a balance carried over": [_lines(("交易时间", "本方账号", "摘要", "收付标志", "交易金额", "余额"),
                                              ("2030-01-01 08:00:00", OWN, "结转", "进", "1000.00", "1000.00"),
                                              ("2030-01-02 09:00:00", OWN, "消费", "出", "100.00", "900.00"))],
    "status, a line that states only a balance": [_lines(("交易时间", "本方账号", "收付标志", "交易金额", "余额", "摘要"),
                                                         ("2030-01-01 08:00:00", OWN, "进", "1000.00", "1000.00", "工资"), ("", "", "", "", "950.00", "本页余额"),
                                                         ("2030-01-02 09:00:00", OWN, "出", "100.00", "850.00", "消费"), ("2030-01-03 09:00:00", OWN, "出", "50.00", "800.00", "消费"))],
    "status, a row short of a cell": [_short_row()],
    "direction, a debt": ["\n".join(["贷款账户明细", *loans._table()]) + "\n"],
    "account": [_accounts()],
    "account, printed above a ledger": [_lines(("供应商往来明细账", *[""] * 4), (f"开户银行：中国银行  账号：{OWN}", *[""] * 4),
                                               ("交易时间", "摘要", "借方金额", "贷方金额", "余额"),
                                               ("2030-01-01 08:00:00", "采购材料", "", "1000.00", "1000.00"), ("2030-01-02 09:00:00", "支付货款", "400.00", "", "600.00"),
                                               ("2030-01-03 09:00:00", "采购材料", "", "250.00", "850.00"), ("2030-01-04 09:00:00", "支付货款", "300.00", "", "550.00"))],
    "a line like a total": [_lines(("交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "交易流水号", "摘要"),
                                   ("2026-01-05 10:00:00", OWN, PEER, "出", "14.37", "CNY", "SYN-01", "合成消费甲"),
                                   ("2026-01-05 10:01:00", OWN, PEER, "出", "2.81", "USD", "SYN-02", "合成消费乙"),
                                   ("2026-01-05 10:02:00", OWN, "", "出", "17.18", "CNY", "", "本页合计"))],
    "a row like a balance": [_like_a_balance()],
    "two clocks": [_two_clocks()],
    "status, an hour that cannot order a return": [_lines(
        ("日期", "时间", "本方账号", "对方账号", "收付标志", "交易金额", "摘要"),
        ("2025-08-31", "上午10时", OWN, PEER, "出", "12.34", "转账"), ("2025-08-31", "上午10时", OWN, PEER, "进", "12.34", "冲正"))],
    "a last row cut short": [_lines(("交易日期", "本方账号", "支出", "账户余额", "收入"), ("2024-01-03", OWN, "", "1000.00", "1000.00"),
                                    ("2024-01-04", OWN, "50.00", "950.00", ""), ("2024-01-05", OWN, "50.00", "900.00"))],
    "status, another table without a heading": [_lines(*_units(between=[("万元",)]))],
    "status, a row like a balance": [_lines(("账号", "交易时间", "交易金额", "借贷标志", "对方账号", "对方户名", "账户余额", "摘要"),
                                            (OWN, "2024-03-05 09:30:00", "100.00", "进", PEER, "虚构公司", "5100.00", "转账"),
                                            (OWN, "2024-03-06 09:30:00", "40.00", "出", PEER, "虚构公司", "5060.00", "转账"),
                                            (OWN, "2024-03-07 09:30:00", "5060.00", "进", "", "", "5060.00", "其他"))],
    "unit, of another sheet": [_workbook(_units(above=[("单位：万元",)]), _units())],
    "unit, unread words beside it": [_lines(*_units(above=[("单位：元 1000",)]))],
    "unit, a total in another": [_lines(*_units(above=[("合计：75.00万元",)]))],
    "party, a number cut to a figure": [_lines(("交易时间", "交易金额", "借贷标志", "账号", "对方账号"),
                                               ("2024-03-01 09:30:05", "100.25", "贷", OWN, "6.20099E+18"), ("2024-03-02 09:30:05", "30.00", "借", OWN, PEER))],
    "account, a column nobody names the owner of": [_lines(("交易时间", "交易金额", "收付标志", "相关账号", "对方账号", "余额"), *(
        (f"2026-05-0{at} 08:01:02", "100.00", "收", OWN, PEER, f"{100 * at}.00") for at in range(1, 9)))],
    "account, a line between the rows": [_lines((f"账号：{OWN}", *[""] * 4), ("交易时间", "交易金额", "收付标志", "对方账号", "余额"),
                                                ("2026-05-01 08:01:02", "100.00", "收", PEER, "100.00"), ("2026-05-02 08:01:02", "100.00", "付", PEER, "0.00"),
                                                (f"账户代码：{OTHER}", *[""] * 4), ("2026-05-03 08:01:02", "4000.00", "收", PEER, "4000.00"),
                                                ("2026-05-04 08:01:02", "50.00", "付", PEER, "3950.00"))],
    "accounts of one balance": [_lines(GROUPED_HEAD, *interleaved())],
    "two sheets with one row": [two_sheets(*([posting("", "2032-06-07 09:00:00", "50.00", "支", 本方卡号="", 交易余额=left)] for left in ("100.00", "")))],
}


# Asked by comparing rows with what is registered, not by reading the table.
ASKED_AT_THE_IMPORT = {"two sheets with one row": {"shared_number_question"}}

# The reading before v36 put these questions at another place. A case keeps the files that it read so.
BEFORE_SCOPES = ("unit, of another sheet", "unit, unread words beside it", "unit, a total in another", "account, a column nobody names the owner of")


@pytest.fixture
def read_before_scopes(monkeypatch):
    """Files are read and recorded as the program did before it bound an account or unit question to its rows (v36)."""
    of = table_structure_reading
    monkeypatch.setattr(of, "_since", lambda version: (35 if of._ACTIVE.get() is True else of._ACTIVE.get()) >= version)
    monkeypatch.setattr(of, "VERSION", 35)
    monkeypatch.setattr(of, "POLICY", "table-structure-reading-v35")
    monkeypatch.setitem(imports._READING_GATES, of.RECEIPT_KEY, (of.VERSION, of.REPREVIEW))


def _kinds(form):
    return unequal.ASKED[form][0]


BOOKS = {kind: next(form for form in unequal.ASKED if _kinds(form) == kind) for kind in dict.fromkeys(map(_kinds, unequal.ASKED))}


def _writing_places():
    """Every call that writes a row's question, as file and line."""
    found = set()
    for path in APP.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "table_amount_sign" not in text and path.name != "table_amount_sign.py":
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call) and (
                    isinstance(node.func, ast.Attribute) and node.func.attr == "question" and ast.unparse(node.func.value).endswith("table_amount_sign")
                    or path.name == "table_amount_sign.py" and isinstance(node.func, ast.Name) and node.func.id == "question"):
                found.add((path.name, node.lineno))
    return found


def _kept_fields():
    """The names under which a row keeps a question of its own."""
    return {value for path in APP.rglob("*.py")
            for value in re.findall(r'^[A-Z_]+ = "([a-z]\w*_question)"', path.read_text(encoding="utf-8"), re.M)}


def _bring(client, case, texts):
    for turn, text in enumerate(texts):
        bring_in(client, case, f"{turn}.zip", zipped(**{f"流水{turn}.{'csv' if isinstance(text, str) else 'xlsx'}": text}))
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and account_identity.unread(case) is None


def _asked(case):
    """Everything the case asks and every row that carries it, named by the original rows, which a restore keeps."""
    place = {row["flow_id"]: (row["path"], row["row"], row["amount"]) for row in db.q_raw(
        """select s.flow_id,min(r.member_path) path,min(r.source_row) as row,min(f.amount)::varchar amount from flow_sources s join import_records r
            on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row join flows f on f.id=s.flow_id
            where s.case_id=? group by 1""", [case])}
    rows = db.q_raw("select member_path,source_row,disposition,reason_code,details_json from import_records where case_id=? order by 1,2", [case])
    kept = [(row["member_path"], row["source_row"], row["disposition"], row["reason_code"],
             {key: value for key, value in json.loads(row["details_json"] or "{}").items() if key.endswith("_question")}) for row in rows]
    opened = Counter((item["field"], item["state"], item["currency"], place.get(item["flow_id"] and int(item["flow_id"])))
                     for item in source_ledger.open_questions(case))
    pairs = {(tuple(sorted((place[row["left_id"]], place[row["right_id"]]))), row["relation"], row["judged"])
             for row in db.q_raw("select left_id,right_id,relation,judged from same_side_group_pairs where case_id=?", [case])}
    groups = {}
    for row in db.q_raw("""select g.group_key,g.verdict,g.question,g.facts_json,m.flow_id,m.side from mirror_groups g
            join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key where g.case_id=?""", [case]):
        lead = json.loads(row["facts_json"]).get("lead") or {}
        groups.setdefault(row["group_key"], [row["verdict"], lead.get("kind"), set()])[2].add((row["side"], place[row["flow_id"]]))
    stands_open = {place[flow] for flow in place if confirmed_totals.is_open(case, flow)}
    return {"rows": kept, "open": opened, "pairs": pairs, "groups": sorted((str(verdict), str(kind), sorted(members)) for verdict, kind, members in groups.values()),
            "stand open": stands_open}


def _differences(one, other, at=""):
    if isinstance(one, dict) and isinstance(other, dict):
        return [line for key in one.keys() | other.keys() for line in _differences(one.get(key), other.get(key), f"{at}.{key}")]
    if isinstance(one, list) and isinstance(other, list) and len(one) == len(other):
        return [line for number, pair in enumerate(zip(one, other)) for line in _differences(*pair, f"{at}[{number}]")]
    return [] if one == other else [f"{at}: {one!r} became {other!r}"]


def _start_again(case):
    """The program ends and starts on the same library: its whole start runs, the re-read and the tracing included."""
    assert account_identity.stop(120)
    with db._lock:
        db._con.close()
        db._con = None
    with TestClient(app) as started:
        upgrade_reread.wait_idle(30)
        for thread in threading.enumerate():
            if thread.name.startswith("trace-refresh"):
                thread.join(timeout=120)
        account_identity.ensure_all()
        assert account_identity.wait_idle(120) and account_identity.unread(case) is None
        return _facts(started, case), _asked(case)


def _round_trip(client, case):
    before, asked = _facts(client, case), _asked(case)
    with db.case_transaction(case):
        mirror_pairs.rebuild(int(case))
    for part, said in _asked(case).items():
        assert said == asked[part], f"{part} after the pair rules ran again"
    found, still = _start_again(case)
    for part, said in still.items():
        assert said == asked[part], f"{part} after a start"
    assert found == before, _differences(before, found)
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200, restored.text
    again = restored.json()["case_id"]
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and account_identity.unread(again) is None
    for part, said in _asked(again).items():
        assert said == asked[part], part
    found = _facts(client, again)
    assert found == before, _differences(before, found)
    return asked


@pytest.fixture
def written(monkeypatch):
    """The places that wrote a question while the test ran."""
    places, question = set(), table_amount_sign.question

    def noted(*args, **kwargs):
        frame = sys._getframe(1)
        places.add((Path(frame.f_code.co_filename).name, frame.f_lineno))
        return question(*args, **kwargs)
    monkeypatch.setattr(table_amount_sign, "question", noted)
    return places


@pytest.mark.parametrize("name", CASES)
def test_what_is_asked_of_a_row_restores_with_its_case(client, make_case, name):
    case = make_case(f"question {name}")
    _bring(client, case, CASES[name])
    asked = {key for *_, notes in _round_trip(client, case)["rows"] for key in notes}
    assert asked and ASKED_AT_THE_IMPORT.get(name, asked) <= asked


@pytest.mark.parametrize("name", BEFORE_SCOPES)
def test_what_an_earlier_reading_asked_restores_with_its_case(client, make_case, read_before_scopes, written, name):
    case = make_case(f"earlier question {name}")
    _bring(client, case, CASES[name])
    assert {file for file, _ in written} == {"table_import.py"}
    asked = {key for *_, notes in _round_trip(client, case)["rows"] for key in notes}
    assert asked == {table_amount_sign.QUESTION}


def _told(case):
    return [(row["source_row"], json.loads(row["details_json"])[table_amount_sign.USER_ANSWERS]) for row in db.q_raw(
        "select source_row,details_json from import_records where case_id=? and contains(details_json,?) order by 1", [case, f'"{table_amount_sign.USER_ANSWERS}"'])]


@pytest.mark.parametrize("value", ["statement", "dealings"])
def test_the_answer_whose_account_it_is_restores_with_its_case(client, make_case, value):
    case = make_case(f"answered account {value}")
    _bring(client, case, CASES["account, a column nobody names the owner of"])
    [asking] = db.q_raw("select source_id,member_path,source_row from import_records where case_id=? and contains(details_json,?)",
                        [case, f'"{table_amount_sign.QUESTION}"'])
    said = client.post(f"/api/v1/cases/{case}/imports/{asking['source_id']}/answers", json={"answers": [
        {"member_path": asking["member_path"], "source_row": asking["source_row"], "field": "account", "value": value}]})
    assert said.status_code == 200, said.text
    job = waited(db, said.json()["import_id"])
    assert (job["stage"], job["error_code"]) == ("done", None)
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    told = _told(case)
    assert [row for row, _ in told] == [asking["source_row"]] and value in told[0][1]
    asked = _round_trip(client, case)
    assert not [item for item in asked["open"] if item[0] == "account"]   # The row keeps the question beside its answer, which can be taken back.
    assert _told(db.q_raw("select max(id) id from cases")[0]["id"]) == told


def _read(name):
    """The names under which the rows of a case keep their questions."""
    kept = set()
    for text in CASES[name]:
        raw, suffix = (text.encode(), ".csv") if isinstance(text, str) else (text, ".xlsx")
        plan = table_import.parse(io.BytesIO(raw), suffix=suffix, _auto_event_profile=True, _retain_physical_csv=True, _ordinary_source_posting=True,
                                  _structure_reading=True, _amount_sign=True, _source_name="流水" + suffix)
        kept |= {key for record in plan["records"] for key in record["details"] if key.endswith("_question")}
    return kept


def test_every_kind_of_question_has_an_example(written, request):
    kept = set().union(*ASKED_AT_THE_IMPORT.values(), *map(_read, CASES.keys() - ASKED_AT_THE_IMPORT.keys()))
    assert _kept_fields() - kept == set(), "add a case to CASES whose row keeps each of these"
    request.getfixturevalue("read_before_scopes")
    for name in BEFORE_SCOPES:
        _read(name)
    assert _writing_places() - written == set(), "add a case to CASES that is asked at each of these lines"


def test_every_kind_of_question_between_two_books_restores_with_its_case(client, make_case):
    assert set(BOOKS) == set(mirror_unequal.KINDS), "add books of the new kind to test_mirror_unequal.ASKED"
    case, found = unequal.several(client, make_case, {form: unequal.ASKED[form][1] for form in BOOKS.values()})
    assert {items[0]["facts"]["lead"]["kind"] for items in found.values()} == set(BOOKS)
    asked = _round_trip(client, case)
    assert {kind for _, kind, _ in asked["groups"]} == set(BOOKS) and len(asked["stand open"]) >= 2 * len(BOOKS)
