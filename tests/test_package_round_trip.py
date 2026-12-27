"""Whatever the program imports, its case package restores as it was. Synthetic data only.

The restore takes a record's flow as the package holds it. An import may leave a side blank, fill it from
another column or a line above the header, or read one of two numbers, so what the original cells declare
is not compared with it row by row: a digest over the package shows nothing in it was changed.
"""
import io
import json
import tempfile
import zipfile
from pathlib import Path

import pytest

from app import evidence_resolution
from test_automatic_table_import import preview as single_preview
from test_folder_evidence import accepted, complete, preview, table, transaction

OWN, CARD, OTHER, OTHER_CARD = "6222000011110001", "6217000022220002", "6222000099990003", "6217000099990004"
FACTS = {"收付标志": ("出", "进"), "借贷标志": ("借", "贷"), "交易金额": ("10.00", "20.00"), "余额": ("990.00", "1010.00"),
         "币种": ("CNY", "CNY"), "收入金额": ("", "20.00"), "支出金额": ("10.00", ""),
         "借方发生额": ("10.00", ""), "贷方发生额": ("", "20.00"), "摘要": ("合成", "合成"),
         **dict.fromkeys(("本方账号", "查询账号", "账号"), (OWN, OWN)), **dict.fromkeys(("本方卡号", "查询卡号", "卡号"), (CARD, CARD)),
         **dict.fromkeys(("对方账号", "本行对手"), (OTHER, OTHER)), "对方卡号": (OTHER_CARD, OTHER_CARD),
         "本方户名": ("合成甲", "合成甲"), "对方户名": ("合成乙", "合成乙"), "付款账号": (OWN, OTHER), "收款账号": (OTHER, OWN),
         "付款户名": ("合成甲", "合成乙"), "收款户名": ("合成乙", "合成甲")}
MONEY = ("收付标志", "交易金额", "余额", "币种")
LAYOUTS = {
    "own and flag": ("本方账号", "本方户名", "对方账号", "对方户名", *MONEY),
    "account and card": ("本方账号", "本方卡号", "对方账号", "对方卡号", "对方户名", *MONEY),
    "query": ("查询账号", "查询卡号", "对方账号", "对方卡号", "对方户名", "借贷标志", "交易金额", "余额", "币种"),
    "bare": ("账号", "卡号", "对方账号", "对方户名", "借贷标志", "交易金额", "余额"),
    "income and expense": ("本方账号", "本方卡号", "对方账号", "对方户名", "收入金额", "支出金额", "余额", "币种"),
    "debit and credit": ("本方账号", "本方卡号", "对方账号", "对方户名", "借方发生额", "贷方发生额", "余额"),
    "payer and payee": ("付款账号", "付款户名", "收款账号", "收款户名", "交易金额", "币种"),
    "own, payer and payee": ("本方账号", "收付标志", "付款账号", "付款户名", "收款账号", "收款户名", "交易金额", "币种"),
    "both sides twice": ("本方账号", "对方账号", "对方户名", "付款账号", "收款账号", "付款户名", "收款户名", *MONEY),
    # No own column: the own side is the payer or payee the flag names.
    "flag, payer and payee": ("收付标志", "付款账号", "付款户名", "收款账号", "收款户名", "交易金额", "余额", "币种"),
    "own above the header": ("对方账号", "对方户名", *MONEY),
    "card in the rows": ("本方账号", "本方卡号", "对方账号", "对方户名", *MONEY),
}
ABOVE = {"own above the header": f"账号,{OWN}\n卡号,{CARD}\n", "card in the rows": f"账号,{OWN}\n"}
# What a bank writes in a number cell: the own number in four spellings, no number, one with unseen characters.
NUMBERS = (OWN, CARD, "6222 0000 1111 0001", "'" + OWN, f'="{OWN}"', "", "-", "/", "无", "0", "0000", "NULL", "现金", "****0003",
           "6222****0003", "\u200b" + OTHER, OTHER + "\u202c", OTHER[:8] + "\n" + OTHER[8:], OTHER[:8] + "\t" + OTHER[8:],
           OTHER.translate({48 + digit: 0xFF10 + digit for digit in range(10)}), "6.222E+15", OTHER + "-1", "SYN-A/SYN-B")


def _cell(value):
    return '"' + value.replace('"', '""') + '"' if set(value) & set('",\n') else value


def _table(layout, numbers=NUMBERS, columns=("账号", "卡号", "户名")):
    """One row as it stands in each direction, then one for each spelling in each number and name column."""
    head = LAYOUTS[layout]
    plain = [[FACTS[name][side] for name in head] for side in (0, 1)]
    rows = [*plain]
    for index, name in enumerate(head):
        if name.endswith(columns):
            rows += [[*plain[at % 2][:index], value, *plain[at % 2][index + 1:]] for at, value in enumerate(numbers)]
    if layout in ("both sides twice", "account and card"):
        # A side one pair of columns leaves blank and another fills.
        rows += [[cell if at not in blank else "" for at, cell in enumerate(plain[side])]
                 for side in (0, 1) for blank in ((0,), (1,), (2,), (1, 2), (3, 4), (5, 6))]
    lines = [f"2026-01-{1 + at // 1440:02d} {at // 60 % 24:02d}:{at % 60:02d}:00," + ",".join(map(_cell, row)) for at, row in enumerate(rows)]
    return (ABOVE.get(layout, "") + "\n".join([",".join(("交易时间", *head)), *lines]) + "\n").encode("utf-8-sig")


def _facts(client, case):
    """Every row, the totals and the accounts of a case, without the numbers a restore gives anew."""
    def plain(value):
        if isinstance(value, dict):
            return {key: plain(item) for key, item in value.items()
                    if key not in {"id", "batch_id", "case_id", "observation_ids", "analysis_revision", "resolution_revision", "revision"}}
        return [plain(item) for item in value] if isinstance(value, list) else value
    base, found, page = f"/api/v1/cases/{case}", [], 1
    while True:
        view = client.get(base + f"/flows?granularity=observations&page={page}").raise_for_status().json()
        found.append(plain(view))
        if page * view["page_size"] >= view["total"]:
            break
        page += 1
    urls = (base + "/stats", f"/api/account-registry?case_id={case}&with_activity=true")
    return [*found, *(plain(client.get(url).raise_for_status().json()) for url in urls)]


def _package(client, case):
    answer = client.get(f"/api/cases/{case}/export")
    assert answer.status_code == 200, answer.text
    return answer.content


def _restore(client, content):
    return client.post("/api/cases/import", files={"file": ("case.fundcase", content)})


def _imported(client, case, how, content):
    if how == "file":
        view = single_preview(client, case, content)
    else:
        view = preview(client, case, [("合成目录/合成流水.csv", content)], zipped=how == "zip", scope_bank=None)
    job = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert job["stage"] == "done", job
    return job["result"]


@pytest.mark.parametrize("how", ["file", "folder", "zip"])
@pytest.mark.parametrize("layout", LAYOUTS)
def test_what_is_imported_restores_as_it_was(client, make_case, layout, how):
    case = make_case("SYN round trip")
    content = _table(layout)
    assert _imported(client, case, how, content)["ok"] >= 15
    before = _facts(client, case)
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200, restored.text
    assert _facts(client, restored.json()["case_id"]) == before


@pytest.mark.parametrize("zipped", [False, True])
def test_a_standard_bank_answer_restores_as_it_was(client, make_case, zipped):
    case = make_case("SYN bank answer")
    rows = [transaction(**{"交易对手账卡号": "SYN-B", **changed}, 交易流水号=f"SYN-T{at}", 收付标志="出进"[at % 2],
                        交易时间=f"2026-01-01 1{at // 60}:{at % 60:02d}:00")
            for at, changed in enumerate([{}, {}, *({"交易对手账卡号": number} for number in ("SYN-A", "SYN-C1", *NUMBERS)),
                                          *({"交易账号": number} for number in ("", "-", "0", "\u200bSYN-A", "SYN-D")),
                                          *({"交易卡号": number} for number in ("", "-", "0", "SYN-C2"))])]
    accepted(client, case, [("tx.csv", table("transaction", rows))], zipped=zipped)
    before = _facts(client, case)
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200, restored.text
    assert _facts(client, restored.json()["case_id"]) == before and before[0]["total"] >= 20


def _changed(content, *, details=None, flows=None, meta=None, drop=()):
    """The package with its journal's first own-number row, its flows or its meta.json changed."""
    from app import duckdb_engine
    with zipfile.ZipFile(io.BytesIO(content)) as source:
        members = {name: source.read(name) for name in source.namelist() if name not in drop}
    with tempfile.TemporaryDirectory() as directory, duckdb_engine.connect() as con:
        def rewritten(name, change):
            path, out = Path(directory) / name, Path(directory) / ("new-" + name)
            path.write_bytes(members[name])
            con.execute(f"create or replace table r as select * from read_parquet('{path}')")
            change()
            con.execute(f"copy r to '{out}' (format parquet)")
            members[name] = out.read_bytes()

        def journal():
            number, text = con.execute("select record_no,details_json from r where details_json like '%不作对手%' order by record_no").fetchone()
            value = json.loads(text)
            details(value)
            con.execute("update r set details_json=? where record_no=?",
                        [json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")), number])
        if details:
            rewritten("import_records.parquet", journal)
        if flows:
            rewritten("flows.parquet", lambda: con.execute(f"update r set {flows}"))
    if meta:
        value = json.loads(members["meta.json"])
        meta(value)
        members["meta.json"] = json.dumps(value, ensure_ascii=False).encode()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as target:
        for name, value in members.items():
            target.writestr(name, value)
    return stream.getvalue()


OWN_AND_COUNTER = ("本方账号", "本方户名", "对方账号", "对方户名", *MONEY)
PARTIES = ("付款账号", "付款户名", "收款账号", "收款户名", "交易金额", "余额", "币种")


@pytest.mark.parametrize("heads", [
    (OWN_AND_COUNTER, ("本方账号", "收付标志", *PARTIES)), (PARTIES, OWN_AND_COUNTER),
    (OWN_AND_COUNTER, ("本方账号", "本方户名", "收付标志", *PARTIES)),
    (("本方账号", "本方户名", "对方账号", "对方户名", "收入金额", "支出金额", "余额", "币种"), ("本方账号", "收付标志", *PARTIES))])
@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("numbered", [True, False], ids=["numbers", "no numbers"])
def test_a_payment_two_kinds_of_table_brought_in_restores_as_it_was(client, database, make_case, heads, order, numbered):
    """The second table's row links the payment the first one brought in, whose own account or holder the first
    left out or wrote otherwise. Without a number the balance alone joins them, after the import (decision table row 4)."""
    case = make_case("SYN two tables")
    for at, head in enumerate(heads[::order]):
        facts = {**FACTS, "本方户名": ("合成甲（对公）",) * 2} if at and "付款账号" in head else FACTS
        rows = [f"2026-01-01 10:0{side}:00,{f'SYN-T{side}' if numbered else ''}," + ",".join(facts[name][side] for name in head) for side in (0, 1)]
        result = _imported(client, case, "file", "\n".join([",".join(("交易时间", "交易流水号", *head)), *rows, ""]).encode("utf-8-sig"))
        # The account's own table after one of payers and payees books its own rows, and the two are folded: two payments
        # in either order.
        own_later = at and heads[::order] == (PARTIES, OWN_AND_COUNTER)
        if numbered or not at:
            assert (result["ok"], result["rows_dup"]) == ((0, 2) if at and not own_later else (2, 0))
        assert result["ok"] + result["rows_dup"] == 2
        booked = result["ok"] + (booked if at else 0)
        assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == 2
    before = _facts(client, case)
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200, restored.text
    assert _facts(client, restored.json()["case_id"]) == before and before[0]["total"] == booked
    assert not numbered or booked == (4 if own_later else 2)


@pytest.mark.parametrize("how", ["file", "folder"])
@pytest.mark.parametrize("apart", [False, True])
def test_two_ledgers_of_one_payment_restore_as_they_were(client, make_case, how, apart):
    """Each party's own table lists the payment under one number, in one import or in two."""
    head = ("交易流水号", "本方账号", "本方户名", "收付标志", "付款账号", "付款户名", "收款账号", "收款户名", "交易金额", "币种")
    lines = [["2026-01-01 10:00:00", "SYN-T1", *((OWN, "合成甲", "出") if own else (OTHER, "合成乙", "进")),
              OWN, "合成甲", OTHER, "合成乙", "10.00", "CNY"] for own in (True, False)]
    case = make_case("SYN both ledgers")
    for part in ([lines[:1], lines[1:]] if apart else [lines]):
        _imported(client, case, how, "\n".join([",".join(("交易时间", *head)), *map(",".join, part), ""]).encode("utf-8-sig"))
    before = _facts(client, case)
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200, restored.text
    assert _facts(client, restored.json()["case_id"]) == before


@pytest.mark.parametrize("how", ["file", "folder"])
def test_numbers_a_workbook_shows_with_leading_zeros_restore_as_they_were(client, make_case, how):
    import openpyxl
    book, case = openpyxl.Workbook(), make_case("SYN zeros")
    book.active.append(["交易时间", "收付标志", "付款账号", "付款户名", "收款账号", "收款户名", "交易金额", "余额", "币种"])
    book.active.append(["2026-01-01 10:00:00", "出", 11110001, "合成甲", 99990003, "合成乙", "10.00", "990.00", "CNY"])
    book.active.append(["2026-01-01 10:01:00", "进", 99990003, "合成乙", 11110001, "合成甲", "20.00", "1010.00", "CNY"])
    for name in ("C2", "E2", "C3", "E3"):
        book.active[name].number_format = "0" * 16
    stream = io.BytesIO()
    book.save(stream)
    view = (single_preview(client, case, stream.getvalue(), filename="rows.xlsx") if how == "file"
            else preview(client, case, [("合成目录/合成流水.xlsx", stream.getvalue())], scope_bank=None))
    assert complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))["result"]["ok"] == 2
    before = _facts(client, case)
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200, restored.text
    assert _facts(client, restored.json()["case_id"]) == before


def _forged(content, change, *, sealed, record=lambda text: text):
    """The package with its 10.00 payment and its ``record`` changed and every digest naming that payment worked out again, the
    package's own (``sealed``) or that one left out."""
    from app import case_packages, duckdb_engine, table_import
    from package_formats import resealed
    with zipfile.ZipFile(io.BytesIO(content)) as source:
        members = {name: source.read(name) for name in source.namelist()}
    with tempfile.TemporaryDirectory() as directory, duckdb_engine.connect() as con:
        for name in ("flows", "import_records", "flow_sources"):
            path = Path(directory) / name
            path.write_bytes(members[name + ".parquet"])
            con.execute(f"create table {name} as select * from read_parquet('{path}')")
        [changed] = con.execute("select id from flows where amount=10").fetchone()
        con.execute(f"update flows set {change} where id=?", [changed])
        found = con.execute("select * from flows where id=?", [changed])
        flow = {name.strip(): None for name in case_packages.ZONED_FLOW_COLS.split(",")}
        flow.update(zip([column[0] for column in found.description], found.fetchone()))
        for source, row, text in con.execute("""select r.source_id,r.record_no,r.details_json from import_records r
                join flow_sources l on l.source_id=r.source_id and l.source_row=r.record_no where l.flow_id=?""", [flow["id"]]).fetchall():
            details = {**json.loads(record(text)), "flow_sha256": table_import.flow_digest(flow)}
            con.execute("update import_records set details_json=? where source_id=? and record_no=?",
                        [json.dumps(details, ensure_ascii=False, sort_keys=True, separators=(",", ":")), source, row])
        for name in ("flows", "import_records"):
            out = Path(directory) / ("new-" + name)
            con.execute(f"copy {name} to '{out}' (format parquet)")
            members[name + ".parquet"] = out.read_bytes()
    if not sealed:
        meta = json.loads(members["meta.json"])
        meta.pop("content_sha256")
        members["meta.json"] = json.dumps(meta, ensure_ascii=False).encode()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as target:
        for name, value in members.items():
            target.writestr(name, value)
    return resealed(stream.getvalue())


@pytest.mark.parametrize("how,head", [("file", OWN_AND_COUNTER), ("folder", OWN_AND_COUNTER), ("bank", None),
                                      ("folder", ("本方账号", "本方户名", "对方账号", "对方户名", "收入金额", "支出金额", "余额", "币种")),
                                      ("folder", PARTIES)])
def test_the_own_side_of_a_payment_does_not_give_way(client, database, make_case, how, head):
    """Refused though every digest in the package was worked out again: a payment turned round, and one whose own
    account is not that of its record's ledger entry, where the table lets the import write one."""
    case = make_case("SYN forged side")
    if how == "bank":
        accepted(client, case, [("tx.csv", table("transaction", [transaction(交易金额="10.00")]))])
    else:
        rows = [f"2026-01-01 10:0{side}:00," + ",".join(FACTS[name][side] for name in head) for side in (0, 1)]
        _imported(client, case, how, "\n".join([",".join(("交易时间", *head)), *rows, ""]).encode("utf-8-sig"))
    content = _package(client, case)
    turned = "payer_account=payee_account,payee_account=payer_account,payer_name=payee_name,payee_name=payer_name,payer_bank=payee_bank,payee_bank=payer_bank"
    kept = head is not None and "收付标志" not in head
    changes = (turned,) if kept else (turned, "payer_account='SYN-ELSE1'", "payer_account=''", "self_account='SYN-ELSE1'",
                                      "payer_account='SYN-ELSE1',self_account='SYN-ELSE1'")
    cases = database.q_raw("select count(*) n from cases")[0]["n"]
    for change in changes:
        for sealed in (True, False):
            answer = _restore(client, _forged(content, change, sealed=sealed))
            assert answer.status_code == 400, (change, sealed, answer.text)
    assert database.q_raw("select count(*) n from cases")[0]["n"] == cases
    assert _restore(client, _forged(content, "amount=amount", sealed=True)).status_code == 200


def test_a_row_left_of_a_withdrawn_import_restores(client, make_case):
    """The second import of a table only links the payments of the first; once that is withdrawn it alone holds them."""
    case, rows = make_case("SYN left alone"), [
        f"2026-01-01 10:0{side}:00," + ",".join(FACTS[name][side] for name in OWN_AND_COUNTER) for side in (0, 1)]
    content = "\n".join([",".join(("交易时间", *OWN_AND_COUNTER)), *rows, ""]).encode("utf-8-sig")
    first = _imported(client, case, "file", content)
    assert _imported(client, case, "file", content + b"\n")["rows_dup"] == 2
    assert client.delete(f"/api/batches/{first['batch_id']}", params={"case_id": case}).status_code == 200
    content = _package(client, case)
    assert _restore(client, content).status_code == 200
    # The flow still may not turn round; what the withdrawn table called its own side nothing left can tell.
    turned = "payer_account=payee_account,payee_account=payer_account,payer_name=payee_name,payee_name=payer_name"
    assert _restore(client, _forged(content, turned, sealed=True)).status_code == 400


@pytest.mark.parametrize("own", ["6217000022220002", "现金", "6222****0001"])
@pytest.mark.parametrize("left", ["both", "second"])
def test_a_first_table_whose_own_side_is_neither_end_restores(client, make_case, own, left):
    case, facts = make_case("SYN own is neither end"), "6222000011110001,合成甲,6222000099990003,合成乙"
    first = _imported(client, case, "file", ("交易时间,本方账号,付款账号,付款户名,收款账号,收款户名,交易金额,余额,币种\n"
                      f"2026-01-01 10:00:00,{own},{facts},10.00,990.00,CNY\n").encode("utf-8-sig"))
    second = _imported(client, case, "file", ("交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,余额,币种\n"
                       f"2026-01-01 10:00:00,{facts},出,10.00,990.00,CNY\n").encode("utf-8-sig"))
    assert second["rows_dup"] == 1
    if left == "second":
        assert client.delete(f"/api/batches/{first['batch_id']}", params={"case_id": case}).status_code == 200
    answer = _restore(client, _package(client, case))
    assert answer.status_code == 200, answer.text
    assert _facts(client, answer.json()["case_id"]) == _facts(client, case)


@pytest.mark.parametrize("left", ["both", "both and a copy", "payee and the copy", "payee"])
def test_the_books_of_both_ends_on_one_flow_restore_as_v0_1_17_left_them(client, database, make_case, monkeypatch, left):
    """Until its original was read again the payee's record stayed on the flow the payer's book had written."""
    from test_identity_dedup_p0 import _shared_flow, _shared_flow_with_copy, _withdraw
    case = make_case("SYN shared flow")
    payer, first, _payee = (_shared_flow if left in ("both", "payee") else _shared_flow_with_copy)(client, case, monkeypatch)
    if left.startswith("payee"):
        _withdraw(client, case, payer, first, monkeypatch)
    if left == "payee":
        # v0.1.17 withdrew the payer's book without a second look at the own side of its flow.
        database.x("update flows set self_account=payer_account,self_name=payer_name where case_id=?", [case])
    answer = _restore(client, _package(client, case))
    assert answer.status_code == 200 and answer.json()["party_notes"] == 1, answer.text
    assert _facts(client, answer.json()["case_id"]) == _facts(client, case)


def _another(details):
    evidence = json.loads(details[evidence_resolution.DETAIL_FIELD])
    evidence["endpoints"]["self"]["card"] = evidence["endpoints"]["payer"]["account"] = OTHER
    details[evidence_resolution.DETAIL_FIELD] = json.dumps(evidence, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def test_a_changed_or_incomplete_package_is_refused_whole(client, database, make_case):
    case = make_case("SYN changed package")
    _imported(client, case, "folder", _table("account and card"))
    content = _package(client, case)
    cases = database.q_raw("select count(*) n from cases")[0]["n"]
    photo = next(name for name in zipfile.ZipFile(io.BytesIO(content)).namelist() if name.startswith("canvases"))
    for changed in (_changed(content, details=_another), _changed(content, meta=lambda meta: meta.update(name="SYN another")),
                    _changed(content, drop=(photo,)), _changed(content, meta=lambda meta: meta.update(content_sha256="0" * 64))):
        answer = _restore(client, changed)
        assert answer.status_code == 400 and "内容与导出时不一致" in answer.text, answer.text
    # A flow no longer the one its record's own digest names, with the package's digest or without one.
    for change in ("amount=amount+1", f"payee_account='{OTHER_CARD}'", "payer_account=payee_account,payee_account=payer_account"):
        for meta in (None, lambda meta: meta.pop("content_sha256")):
            answer = _restore(client, _changed(content, flows=change, meta=meta))
            assert answer.status_code == 400, (change, answer.text)
    assert database.q_raw("select count(*) n from cases")[0]["n"] == cases


def test_a_package_of_an_earlier_version_restores_and_only_notes_the_rows(client, make_case):
    """It has no digest of its own. A row whose cells name another party is noted; its flow is the one stored."""
    case = make_case("SYN earlier package")
    _imported(client, case, "folder", _table("account and card"))
    before = _facts(client, case)
    earlier = _changed(_package(client, case), meta=lambda meta: meta.pop("content_sha256"))
    answer = _restore(client, earlier)
    assert answer.status_code == 200, answer.text
    assert answer.json()["party_notes"] > 0 and _facts(client, answer.json()["case_id"]) == before


@pytest.mark.parametrize("how", ["file", "folder", "bank"])
def test_a_forged_payment_is_refused_with_every_digest_worked_out_again(client, database, make_case, how):
    """A row with a ledger entry says all of its flow; one flow more or one less leaves the journal without it."""
    case = make_case("SYN forged payment")
    if how == "bank":
        accepted(client, case, [("tx.csv", table("transaction", [transaction(交易金额="10.00")]))])
    else:
        rows = [f"2026-01-01 10:0{side}:00," + ",".join(FACTS[name][side] for name in OWN_AND_COUNTER) for side in (0, 1)]
        _imported(client, case, how, "\n".join([",".join(("交易时间", *OWN_AND_COUNTER)), *rows, ""]).encode("utf-8-sig"))
    content = _package(client, case)
    [flow] = database.q_raw("select payer_account=self_account paid from flows where case_id=? and amount=10", [case])
    other = "payee" if flow["paid"] else "payer"
    turned = "payer_account=payee_account,payee_account=payer_account,payer_name=payee_name,payee_name=payer_name"
    cases = database.q_raw("select count(*) n from cases")[0]["n"]
    for change in ("amount=11", "balance=1", "currency='USD'", "trade_time=trade_time+interval 1 day", turned, f"{other}_account='SYN-ELSE1'",
                   f"{other}_name='合成另一人'", "self_account='SYN-ELSE1'", "self_account=''"):
        for sealed in (True, False):
            answer = _restore(client, _forged(content, change, sealed=sealed))
            assert answer.status_code == 400, (change, sealed, answer.text)
    for change in ("delete from entries where amount=10",
                   "insert into entries by name select * replace (900000001 as id, 77 as amount) from entries where amount=10"):
        answer = _restore(client, _flows_changed(content, change))
        assert answer.status_code == 400, (change, answer.text)
    assert database.q_raw("select count(*) n from cases")[0]["n"] == cases


def _flows_changed(content, change):
    """The package with one flow more or less, its whole-content digest worked out again."""
    from app import duckdb_engine
    from package_formats import resealed
    with zipfile.ZipFile(io.BytesIO(content)) as source:
        members = {name: source.read(name) for name in source.namelist()}
    with tempfile.TemporaryDirectory() as directory, duckdb_engine.connect() as con:
        path, out = Path(directory) / "flows", Path(directory) / "new"
        path.write_bytes(members["flows.parquet"])
        con.execute(f"create table entries as select * from read_parquet('{path}')")
        con.execute(change)
        con.execute(f"copy entries to '{out}' (format parquet)")
        members["flows.parquet"] = out.read_bytes()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as target:
        for name, value in members.items():
            target.writestr(name, value)
    return resealed(stream.getvalue())


@pytest.mark.parametrize("own", ["6217000022220002", "现金"])
def test_an_own_side_the_case_keeps_after_its_import_was_withdrawn_restores(client, database, make_case, own):
    """A longer copy of the first table still names its own side, so the withdrawal leaves it; also what
    v0.1.17 left, whose package names none and is exported again by this program."""
    head, facts = "交易时间,本方账号,付款账号,付款户名,收款账号,收款户名,交易金额,余额,币种\n", "6222000011110001,合成甲,6222000099990003,合成乙"
    line, case = f"2026-01-01 10:00:00,{own},{facts},10.00,990.00,CNY\n", make_case("SYN own side kept")
    first = _imported(client, case, "file", (head + line).encode("utf-8-sig"))
    _imported(client, case, "file", ("交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,余额,币种\n"
              f"2026-01-01 10:00:00,{facts},出,10.00,990.00,CNY\n").encode("utf-8-sig"))
    copied = _imported(client, case, "file", (head + line + f"2026-01-01 11:00:00,{own},{facts},5.00,985.00,CNY\n").encode("utf-8-sig"))
    assert copied["rows_dup"] == 1
    assert client.delete(f"/api/batches/{first['batch_id']}", params={"case_id": case}).status_code == 200
    # However many such flows a case has, its meta.json stays as short.
    [kept] = database.q_raw("select self_account own from flows where case_id=? and amount=10", [case])
    assert kept["own"] == own
    content = _package(client, case)
    with zipfile.ZipFile(io.BytesIO(content)) as source:
        assert len(json.loads(source.read("meta.json"))["own_sides_kept"]) == 64
    # Stripped of both, it is as an older version wrote it.
    old = _changed(content, meta=lambda meta: (meta.pop("content_sha256"), meta.pop("own_sides_kept")))
    for package in (content, old):
        restored = _restore(client, package)
        assert restored.status_code == 200, restored.text
        again = _restore(client, _package(client, restored.json()["case_id"]))
        assert again.status_code == 200, again.text
        assert _facts(client, again.json()["case_id"]) == _facts(client, case)
    assert _restore(client, _changed(content, meta=lambda meta: meta.pop("own_sides_kept"))).status_code == 400
    for change in ("self_account='6222000088880008'", "self_account=''", "self_account='6222000088880008',self_name='合成另一人'"):
        assert _restore(client, _forged(content, change, sealed=True)).status_code == 400, change
    assert _restore(client, _forged(content, "payee_account='SYN-ELSE1'", sealed=True)).status_code == 400


@pytest.mark.parametrize("how", ["alone", "zip", "directory"])
def test_a_row_that_conflicts_with_an_earlier_table_restores_waiting(client, database, make_case, how):
    from test_overlap_reread_followups import send
    # One number beside another summary, in tables without an own account.
    case, head = make_case("SYN conflict " + how), "交易流水号,交易时间,付款账号,收款账号,交易金额,摘要"
    line = "SYN-1,2026-01-02 10:00:00,SYN-A,SYN-B,12.30,合成摘要"
    first, differs = f"{head}\n{line}\n".encode(), f"{head},备注\n{line},合成附注\n".encode()
    send(client, case, how, [("b.csv", first)])
    send(client, case, how, [("d.csv", differs)])
    waiting = "select count(*) n from import_records where case_id=? and disposition='unresolved'"
    assert database.q_raw(waiting, [case]) == [{"n": 1}]
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200, restored.text
    # Page keys of accounts whose bank is not told are made of the new flow numbers: the stored rows are compared.
    stored = "select * exclude (id, case_id, batch_id, created_at) from flows where case_id=? order by amount, trade_time, summary, payee_account"
    copy = restored.json()["case_id"]
    assert database.q_raw(stored, [copy]) == database.q_raw(stored, [case]) and database.q_raw(waiting, [copy]) == [{"n": 1}]
