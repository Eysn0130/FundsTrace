"""A currency written so that nobody can read it keeps no payment out (ruling of 2026-12-24): the row counts, its
currency stays open, and one question is put for each writing of a table. 01 and 001 are the yuan's where nothing
denies it (tests/test_exported_codes.py)."""
import json

import pytest

from test_table_structure_reading import carried
from test_transaction_status_rules import OWN, PEER, _csv, _import, _records

HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "余额", "币种", "摘要"]


def _rows(*codes):
    return [[f"2030-04-01 09:{at:02d}:00", OWN, PEER, "进", f"{at + 1}.00", f"{(at + 1) * (at + 2) // 2}.00", code, "转账"]
            for at, code in enumerate(codes)]


def _flows(client, case_id):
    return client.get(f"/api/v1/cases/{case_id}/flows?granularity=observations").json()["items"]


@pytest.mark.parametrize("code", ["02", "XYZ", "本外币"])
def test_an_unread_currency_counts_and_is_asked_once(client, make_case, code):
    case_id = make_case(f"open {code}")
    view, _ = _import(client, case_id, "a.csv", _csv(HEAD, _rows(code, code, code)))
    records = list(_records(client, case_id, view).values())
    assert [record["disposition"] for record in records] == ["imported"] * 3
    asked = [json.loads(record["details"]["amount_sign_question"]) for record in records if "amount_sign_question" in record["details"]]
    assert len(asked) == 1 and asked[0]["field"] == "currency"
    assert all(code in record["details"]["currency_basis"] for record in records)
    assert [row["currency"] for row in _flows(client, case_id)] == [code] * 3


@pytest.mark.parametrize("code", ["01", "02"])
def test_numbered_flags_the_balances_prove_count_under_an_unread_currency(client, make_case, code):
    """1 is in and 0 is out: three of the four balances say so, whatever the currency's code means."""
    case_id = make_case(f"open numbered flags {code}")
    rows, balance = [], 1000
    for at, (flag, amount) in enumerate((("1", 300), ("0", 120), ("1", 75), ("0", 40))):
        balance += amount if flag == "1" else -amount
        rows.append([f"2030-04-0{at + 1} 09:00:00", OWN, PEER, flag, f"{amount}.00", f"{balance}.00", code, "转账"])
    view, _ = _import(client, case_id, "a.csv", _csv(HEAD, rows))
    assert [record["disposition"] for record in _records(client, case_id, view).values()] == ["imported"] * 4
    assert sorted((row["trade_time"][:10], row["payer_account"], row["amount"], row["currency"]) for row in _flows(client, case_id)) == [
        ("2030-04-01", PEER, "300.00", code), ("2030-04-02", OWN, "120.00", code),
        ("2030-04-03", PEER, "75.00", code), ("2030-04-04", OWN, "40.00", code)]


def test_only_the_rows_nobody_can_read_stay_open(client, make_case):
    case_id = make_case("open beside named")
    view, _ = _import(client, case_id, "a.csv", _csv(HEAD, _rows("美元", "03", "", "02", "03")))
    assert sorted((row["amount"], row["currency"] or "") for row in _flows(client, case_id)) == [
        ("1.00", "USD"), ("2.00", "03"), ("3.00", "CNY"), ("4.00", "02"), ("5.00", "03")]
    assert sum("amount_sign_question" in record["details"] for record in _records(client, case_id, view).values()) == 2


def test_a_code_its_table_proves_is_yuan_is_not_open(client, make_case):
    case_id = make_case("open proven")
    view, _ = _import(client, case_id, "a.csv", _csv(HEAD, _rows("人民币", "01", "01")))
    assert [row["currency"] for row in _flows(client, case_id)] == ["CNY"] * 3
    assert not any("amount_sign_question" in record["details"] for record in _records(client, case_id, view).values())


@pytest.mark.parametrize("cell", ["人民币万元", "CNY万", "人民币分", "千元", "元/百", "USD thousand", "x1000"])
def test_a_cell_that_states_a_scale_too_leaves_the_amount_open(client, make_case, cell):
    """人民币万元 is no currency alone: counted, 1.00 would be a ten thousandth of what moved."""
    case_id = make_case(f"scale {cell}")
    _import(client, case_id, "a.csv", _csv(HEAD, _rows(cell, cell)))
    assert not _flows(client, case_id)


def test_two_named_currencies_that_differ_still_wait(client, make_case):
    case_id = make_case("two named")
    rows = [[*row, "美元"] for row in _rows("人民币")]
    view, _ = _import(client, case_id, "a.csv", _csv([*HEAD, "交易币种"], rows))
    assert not _flows(client, case_id)


def test_the_pages_show_an_open_currency_apart(client, make_case):
    """No total adds it to a known currency, and the pages that read the account open."""
    case_id = make_case("open pages")
    _import(client, case_id, "a.csv", _csv(HEAD, _rows("美元", "02", "02")))
    profile = client.get(f"/api/accounts/{OWN}/profile", params={"case_id": case_id})
    assert profile.status_code == 200, profile.text
    assert sorted((item["currency"] or "", item["amount"]) for item in profile.json()["in_totals"]) == [
        ("02", "5.00"), ("USD", "1.00")]
    for path in ("/api/graph", "/api/account-registry"):
        assert client.get(path, params={"case_id": case_id, "with_activity": True}).status_code == 200


def test_every_carrier_counts_it_alike(client, make_case):
    import csv
    import io
    text = io.StringIO()
    csv.writer(text).writerows([HEAD, *_rows("02", "02")])
    results = carried(client, make_case, "open.csv", text.getvalue().encode())
    assert all([flow[2] for flow in result[4]] == ["1.00", "2.00"] for result in results.values()), results


NAMED = [*HEAD, "交易流水号"]


def _print(case_id, client, name, codes, extra=()):
    rows = [[*row, f"SYN-NO-{at}"] for at, row in enumerate(_rows(*codes))]
    return _import(client, case_id, name, _csv(NAMED, [*rows, *extra]))[0]


def _effective(database, case_id):
    return sorted((format(row["amount"], ".2f"), row["currency"]) for row in database.q_raw(
        "select amount,currency from effective_flows where case_id=?", [case_id]))


@pytest.mark.parametrize("order", ["code first", "named first"])
def test_two_originals_of_one_ledger_count_once_whichever_names_the_currency(client, database, make_case, order):
    """One export writes 01 and another 人民币: each posting counts once, as the one that names it; withdrawn, the
    other counts again with its currency open."""
    case_id = make_case(f"two prints {order}")
    names = [("code.csv", ["01"] * 3), ("named.csv", ["人民币"] * 4)]
    views = {name: _print(case_id, client, name, codes) for name, codes in (names if order == "code first" else names[::-1])}
    assert _effective(database, case_id) == [(f"{n}.00", "CNY") for n in range(1, 5)]
    profile = client.get(f"/api/accounts/{OWN}/profile", params={"case_id": case_id}).json()
    assert [(item["currency"], item["amount"]) for item in profile["in_totals"]] == [("CNY", "10.00")]
    [batch] = database.q_raw("select id from batches where case_id=? and filename='named.csv'", [case_id])
    gone = client.delete(f"/api/batches/{batch['id']}", params={"case_id": case_id})
    assert gone.status_code == 200, gone.text
    assert _effective(database, case_id) == [(f"{n}.00", "01") for n in range(1, 4)]


def test_postings_that_differ_are_never_taken_for_one(client, database, make_case):
    """Another balance, or the same sum opening two accounts of one number on one day without a number or a clock."""
    case_id = make_case("not one posting")
    _print(case_id, client, "code.csv", ["01"])
    other = _rows("人民币")
    other[0][5] = "9.00"
    _import(client, case_id, "named.csv", _csv(NAMED, [[*other[0], "SYN-NO-0"]]))
    assert _effective(database, case_id) == [("1.00", "01"), ("1.00", "CNY")]
    day = make_case("one day")
    for name, code in (("a.csv", "01"), ("b.csv", "美元")):
        _import(client, day, name, _csv(HEAD, [["2030-04-01", OWN, PEER, "进", "5.00", "5.00", code, "开户"]]))
    assert _effective(database, day) == [("5.00", "01"), ("5.00", "USD")]


@pytest.mark.parametrize("carrier", ["csv", "zip"])
def test_a_case_holding_open_currencies_is_packed_and_restored(client, database, make_case, carrier):
    import io
    import zipfile
    case_id = make_case(f"packed {carrier}")
    raw = _csv(HEAD, _rows("01", "本外币", "人民币"))
    if carrier == "zip":
        box = io.BytesIO()
        with zipfile.ZipFile(box, "w") as archive:
            archive.writestr("a.csv", raw)
        raw = box.getvalue()
    _import(client, case_id, f"a.{carrier}", raw)
    before = _effective(database, case_id)
    assert len(before) == 3
    package = client.get(f"/api/cases/{case_id}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("a.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    assert _effective(database, restored.json()["case_id"]) == before


def test_a_reversal_pairs_and_a_sign_is_read_as_with_a_known_currency(client, database, make_case):
    rows = [["2030-04-01 08:00:00", OWN, PEER, "进", "1000.00", "1000.00", "", "转账"],
            ["2030-04-01 09:00:00", OWN, PEER, "出", "100.00", "900.00", "", "转账"],
            ["2030-04-01 09:10:00", OWN, PEER, "进", "100.00", "1000.00", "", "冲正"],
            ["2030-04-01 10:00:00", OWN, PEER, "出", "30.00", "970.00", "", "转账"]]
    found = {}
    for code in ("CNY", "01"):
        case_id = make_case(f"reversal {code}")
        _import(client, case_id, "a.csv", _csv(HEAD, [[*row[:6], code, row[7]] for row in rows]))
        found[code] = [amount for amount, _ in _effective(database, case_id)]
    assert found["01"] == found["CNY"] == ["1000.00", "30.00"]
    # No flag at all: the sign and the balances tell the way.
    head, flat = [name for name in HEAD if name != "收付标志"], {}
    for code in ("CNY", "01"):
        case_id = make_case(f"signs {code}")
        body = [[row[0], row[1], row[2], ("-" if row[3] == "出" else "") + row[4], row[5], code, "转账"] for row in rows]
        _import(client, case_id, "a.csv", _csv(head, body))
        flat[code] = [(row["payer_account"], row["amount"]) for row in _flows(client, case_id)]
    assert flat["01"] == flat["CNY"] and len(flat["01"]) == 4


@pytest.mark.parametrize("second", ["币种名称", "货币名称", "交易币种", "币别"])
def test_another_column_of_the_row_that_names_the_currency_decides(client, database, make_case, second):
    case_id = make_case(f"beside {second}")
    rows = [[*row, name] for row, name in zip(_rows("01", "01", "14", "01"), ("人民币", "人民币", "美元", ""))]
    view, _ = _import(client, case_id, "a.csv", _csv([*HEAD, second], rows))
    assert _effective(database, case_id) == [("1.00", "CNY"), ("2.00", "CNY"), ("3.00", "USD"), ("4.00", "01")]


def test_a_money_heading_names_the_currency_of_the_code(client, database, make_case):
    case_id = make_case("heading names it")
    head = [f"{name}(人民币)" if name in ("交易金额", "余额") else name for name in HEAD]
    _import(client, case_id, "a.csv", _csv(head, _rows("01", "01")))
    assert _effective(database, case_id) == [("1.00", "CNY"), ("2.00", "CNY")]


def test_a_ledger_with_an_open_row_is_not_told_complete(client, make_case):
    from datetime import datetime

    from app import principal_ledger
    case_id = make_case("not complete")
    rows = _rows("人民币", "01", "人民币")
    rows[1][5] = ""  # No balance tells what the code stands for.
    _import(client, case_id, "a.csv", _csv(HEAD, rows))
    read = principal_ledger.read(case_id, OWN, "CNY", datetime(2030, 4, 1), datetime(2030, 4, 2))
    assert "currency_evidence_unknown" in read["reasons"], read
    assert principal_ledger.read(case_id, OWN, "01", datetime(2030, 4, 1), datetime(2030, 4, 2))["status"] == "unknown"


@pytest.mark.parametrize("cell", ["人民币W", "CNY K", "CNYK", "wan"])
def test_a_scale_by_a_letter_leaves_the_amount_open(client, make_case, cell):
    case_id = make_case(f"letter {cell}")
    _import(client, case_id, "a.csv", _csv(HEAD, _rows(cell)))
    assert not _flows(client, case_id)


def test_a_code_of_digits_is_no_scale_and_one_code_is_one_spelling(client, database, make_case):
    case_id = make_case("digits")
    view, _ = _import(client, case_id, "a.csv", _csv(HEAD, _rows("0001", "xyz", "ＸＹＺ")))
    assert _effective(database, case_id) == [("1.00", "0001"), ("2.00", "XYZ"), ("3.00", "XYZ")]
    assert sum("amount_sign_question" in record["details"] for record in _records(client, case_id, view).values()) == 2



@pytest.mark.parametrize("title", ["信用卡账单明细", ""])
@pytest.mark.parametrize("flag", ["进", "出"])
def test_an_unread_currency_reads_the_balances_as_a_known_one_does(client, make_case, title, flag):
    """One flag on every row and a minus: the balances settle the way, whatever the currency cell says."""
    def read(code):
        balance, rows = 90000, []
        for day, (amount, move) in enumerate([(300, -300), (-130, -130), (44, 44), (11, 11), (25, 25)], 1):
            balance += move
            rows.append([f"2030-04-{day:02d} 10:00:00", OWN, PEER, flag, f"{amount}.00", f"{balance}.00", code, "转账"])
        case_id = make_case(f"signed {code} {flag} {title}")
        _import(client, case_id, "a.csv", (f"{title}\n" if title else "").encode() + _csv(HEAD, rows))
        return sorted((row["amount"], row["payer_account"], row["payee_account"]) for row in _flows(client, case_id)
                      if not row["amount"].startswith("-"))  # 出 beside a minus waits in a plain ledger, whatever the currency
    known = read("USD")
    assert len(known) == (5 if title or flag == "进" else 4) and read("XYZ") == known


def test_an_unread_currency_between_yuan_rows_proves_nothing_by_itself(client, make_case):
    """One balance runs through both currencies: the unread rows alone would close by chance."""
    moves = [(5000, "CNY"), (-300, "外币"), (700, "CNY"), (800, "CNY"), (-750, "外币"), (-120, "外币"), (400, "CNY"), (-90, "外币")]
    balance, rows = 20000, []
    for day, (move, code) in enumerate(moves, 1):
        balance += move
        rows.append([f"2030-04-{day:02d} 10:00:00", OWN, PEER, "进" if move > 0 else "出", f"{move}.00", f"{balance}.00", code, "转账"])
    case_id = make_case("open mixed")
    _import(client, case_id, "a.csv", _csv(HEAD, rows))
    read = sorted((row["amount"], row["payer_account"] == OWN, row["currency"]) for row in _flows(client, case_id))
    assert read == sorted((f"{abs(move)}.00", move < 0, code) for move, code in moves)


def test_signed_amounts_of_two_currencies_in_one_table_all_count(client, make_case):
    """No flag column, some rows in yuan and some under a code: every row keeps its own sign."""
    head, moves = [name for name in HEAD if name != "收付标志"], [(500, "CNY"), (-30, "01"), (70, "CNY"), (-20, "01"), (-10, "CNY")]
    found = {}
    for code in ("USD", "01"):
        balance, rows = 1000, []
        for hour, (move, written) in enumerate(moves, 8):
            balance += move
            rows.append([f"2030-04-01 {hour:02d}:00:00", OWN, PEER, f"{move}.00", f"{balance}.00", code if written == "01" else written, "转账"])
        case_id = make_case(f"two signed {code}")
        _import(client, case_id, "a.csv", _csv(head, rows))
        found[code] = sorted((row["amount"], row["payer_account"] == OWN) for row in _flows(client, case_id))
    print(found)
    assert found["01"] == sorted((f"{abs(move)}.00", move < 0) for move, _ in moves), found


@pytest.mark.parametrize("booked,code,expected", [
    (None, "01", "01"), ("", "01", "01"), ("人民币", "01", "CNY"), ("美元", "01", "USD"), (None, "USD", "CNY"),
    ("本外币", "01", "本外币"), ("01", "14", "01"), ("01", "USD", "01"), ("01", "01", "01"), ("-", "01", "01"), ("人民币万元", "01", None)])
def test_a_booked_amount_without_a_stated_currency_keeps_the_open_one(client, database, make_case, booked, code, expected):
    """入账金额 beside a currency nobody can read is no yuan unless the table says so."""
    case_id = make_case(f"booked {booked} {code}")
    head = [*HEAD, "入账金额", *(["入账币种"] if booked is not None else [])]
    row = ["2030-04-01 09:00:00", OWN, PEER, "进", "5.00", "", code, "转账", "35.00", *([booked] if booked is not None else [])]
    view, _ = _import(client, case_id, "a.csv", _csv(head, [row]))
    found = _effective(database, case_id)
    assert found == ([("35.00", expected)] if expected else []), found
    [record] = _records(client, case_id, view).values()
    unread = expected not in ("CNY", "USD", None)
    assert ("amount_sign_question" in record["details"]) == unread
    assert not unread or expected in record["details"]["currency_basis"]


def _numbered(code, number, own=OWN):
    return [[*row[:1], own, *row[2:], number and f"{number}-{n}"] for n, row in enumerate(_rows(code, code))]


@pytest.mark.parametrize("prints,expected", [
    ([("01", "N"), ("本外币", "N"), ("人民币", "N")], 1), ([("人民币", "N"), ("本外币", "N"), ("01", "N")], 1),
    ([("01", "N"), ("人民币", "")], 1), ([("01", ""), ("人民币", "N")], 1), ([("01", "N"), ("人民币", "M")], 2),
    ([("01", "N"), ("人民币", "N"), ("美元", "N")], 3)], ids=["three", "three back", "named blank", "code blank", "two numbers", "two names"])
def test_prints_of_one_posting_count_once(client, database, make_case, prints, expected):
    case_id = make_case(f"prints {prints}")
    for at, (code, number) in enumerate(prints):
        _import(client, case_id, f"{at}.csv", _csv(NAMED, _numbered(code, number)))
    found = _effective(database, case_id)
    assert len(found) == 2 * expected and (expected > 1 or {currency for _, currency in found} == {"CNY"}), found


def test_one_account_written_two_ways_is_one_account(client, database, make_case):
    case_id = make_case("spaced")
    spaced = " ".join(OWN[at:at + 4] for at in range(0, len(OWN), 4))
    _import(client, case_id, "a.csv", _csv(NAMED, _numbered("01", "N", spaced)))
    _import(client, case_id, "b.csv", _csv(NAMED, _numbered("人民币", "N")))
    assert _effective(database, case_id) == [("1.00", "CNY"), ("2.00", "CNY")]


def test_what_is_on_the_canvas_stays_when_another_original_names_its_currency(client, database, make_case):
    """Drawn as 01, then the 人民币 print arrives: the same records stay drawn, now in yuan; withdrawn or restored alike."""
    case_id = make_case("drawn first")

    def drawn(case):
        edges = client.get("/api/graph", params={"case_id": case}).json()["edges"]
        rows = database.q_raw("""select f.id,f.currency,f.amount from effective_visible_flows f join tracked_flows t
            on t.case_id=f.case_id and t.flow_id=f.id where f.case_id=? order by f.amount""", [case])
        return len(edges), [(row["currency"], format(row["amount"], ".2f")) for row in rows], [row["id"] for row in rows]
    _print(case_id, client, "code.csv", ["01"] * 2)
    ids = [row["id"] for row in database.q_raw("select id from effective_flows where case_id=? order by amount", [case_id])]
    tracked = client.post("/api/track", json={"case_id": case_id, "flow_ids": ids})
    assert tracked.status_code == 200, tracked.text
    before = drawn(case_id)
    assert before[0] and before[1] == [("01", "1.00"), ("01", "2.00")]
    _print(case_id, client, "named.csv", ["人民币"] * 2)
    after = drawn(case_id)
    assert after == (before[0], [("CNY", "1.00"), ("CNY", "2.00")], ids)
    scoped = database.q_raw("select currency from effective_flows_among(?,?::bigint[])", [case_id, ids])
    assert [row["currency"] for row in scoped] == ["CNY", "CNY"]
    context = client.get(f"/api/context/{ids[0]}", params={"case_id": case_id})
    assert context.status_code == 200 and "CNY" in context.text, context.text
    assert client.get("/api/export/tracked.xlsx", params={"case_id": case_id}).status_code == 200
    package = client.get(f"/api/cases/{case_id}/export")
    restored = client.post("/api/cases/import", files={"file": ("a.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    assert drawn(restored.json()["case_id"])[:2] == after[:2]
    [batch] = database.q_raw("select id from batches where case_id=? and filename='named.csv'", [case_id])
    assert client.delete(f"/api/batches/{batch['id']}", params={"case_id": case_id}).status_code == 200
    assert drawn(case_id) == before


def test_the_named_print_makes_the_ledger_readable(client, make_case):
    from datetime import datetime

    from app import principal_ledger
    case_id = make_case("readable")
    _print(case_id, client, "code.csv", ["01"] * 2)
    _print(case_id, client, "named.csv", ["人民币"] * 2)
    read = principal_ledger.read(case_id, OWN, "CNY", datetime(2030, 4, 1), datetime(2030, 4, 2))
    assert "currency_evidence_unknown" not in read["reasons"] and len(read["rows"]) == 2, read


@pytest.mark.parametrize("order", [("01", "CNY", "next"), ("CNY", "01", "next"), ("01", "next", "CNY"), ("next", "01", "CNY")])
def test_a_reversal_in_another_file_pairs_whichever_print_came_first(client, database, make_case, order):
    """The payment is printed with 01 and with CNY, its reversal in the next month's CNY file: the pair counts nowhere."""
    case_id = make_case("across files")
    month = [["2030-04-30 09:00:00", OWN, PEER, "进", "100.00", "1100.00", "", "转账"],
             ["2030-04-30 10:00:00", OWN, PEER, "出", "30.00", "1070.00", "", "转账"]]
    later = [["2030-05-01 09:00:00", OWN, PEER, "进", "30.00", "1100.00", "", "冲正"],
             ["2030-05-01 10:00:00", OWN, PEER, "出", "5.00", "1095.00", "", "转账"]]
    for name in order:
        rows, code = (later, "CNY") if name == "next" else (month, name)
        _import(client, case_id, f"{name}.csv", _csv(HEAD, [[*row[:6], code, row[7]] for row in rows]))
    assert _effective(database, case_id) == [("100.00", "CNY"), ("5.00", "CNY")]


@pytest.mark.parametrize("written", ["01", "CNY"])
@pytest.mark.parametrize("order", [("next", "01", "CNY"), ("next", "CNY", "01"), ("01", "next", "CNY"), ("CNY", "01", "next")])
def test_a_reversal_written_on_one_print_alone_is_written(client, database, make_case, order, written):
    """May is printed with 01 and with CNY and only one of the two says 冲正: the payment and its reversal count nowhere."""
    case_id = make_case("one print says so")
    for name in order:
        rows = ([["2030-04-30 09:00:00", OWN, PEER, "进", "100.00", "1100.00", "CNY", "转账"],
                 ["2030-04-30 10:00:00", OWN, PEER, "出", "30.00", "1070.00", "CNY", "转账"]] if name == "next" else
                [["2030-05-01 09:00:00", OWN, PEER, "进", "30.00", "1100.00", name, "冲正" if name == written else "转账"],
                 ["2030-05-01 10:00:00", OWN, PEER, "出", "5.00", "1095.00", name, "转账"]])
        _import(client, case_id, f"{name}.csv", _csv(HEAD, rows))
    assert _effective(database, case_id) == [("100.00", "CNY"), ("5.00", "CNY")]


@pytest.mark.parametrize("order", [("april", "may", "long"), ("long", "april", "may"), ("april", "long", "may"), ("may", "april", "long")])
@pytest.mark.parametrize("word", ["转账", "冲正"])
def test_a_longer_print_without_the_word_answers_no_reversal(client, database, make_case, order, word):
    """April and May pair across their files; a third file with 01 prints both months, with the word or without it."""
    case_id = make_case("longer print")
    april = [["2030-04-30 09:00:00", OWN, PEER, "进", "100.00", "1100.00", "CNY", "转账"],
             ["2030-04-30 10:00:00", OWN, PEER, "出", "30.00", "1070.00", "CNY", "转账"]]

    def may(text):
        return [["2030-05-01 09:00:00", OWN, PEER, "进", "30.00", "1100.00", "CNY", text],
                ["2030-05-01 10:00:00", OWN, PEER, "出", "5.00", "1095.00", "CNY", "转账"]]
    files = {"april": april, "may": may("冲正"), "long": [[*row[:6], "01", row[7]] for row in [*april, *may(word)]]}
    for name in order:
        _import(client, case_id, f"{name}.csv", _csv(HEAD, files[name]))
    assert _effective(database, case_id) == [("100.00", "CNY"), ("5.00", "CNY")]


@pytest.mark.parametrize("order", [("april 01", "may CNY", "may 01"), ("april 01", "may 01", "may CNY"), ("may 01", "april 01", "may CNY"),
                                   ("may CNY", "may 01", "april 01")])
def test_both_ends_of_a_reversal_leave_or_stay_together(client, database, make_case, order):
    """The payment is printed with 01 alone, its reversal twice: the print not counted takes no payment along."""
    case_id = make_case("both ends")
    months = {"april": [["2030-04-30 09:00:00", OWN, PEER, "进", "100.00", "1100.00", "", "转账"],
                        ["2030-04-30 10:00:00", OWN, PEER, "出", "30.00", "1070.00", "", "转账"]],
              "may": [["2030-05-01 09:00:00", OWN, PEER, "进", "30.00", "1100.00", "", "冲正"],
                      ["2030-05-01 10:00:00", OWN, PEER, "出", "5.00", "1095.00", "", "转账"]]}
    for name in order:
        month, code = name.split()
        _import(client, case_id, f"{name}.csv", _csv(HEAD, [[*row[:6], code, row[7]] for row in months[month]]))
    amounts = [amount for amount, _ in _effective(database, case_id)]
    assert amounts == ["100.00", "30.00", "30.00", "5.00"]
    rows = _flows(client, case_id)
    assert sorted(row["amount"] for row in rows) == sorted(amounts)


@pytest.mark.parametrize("order", [("01", "CNY"), ("CNY", "01")])
def test_the_rows_of_an_account_name_the_currency_their_total_does(client, make_case, order):
    case_id = make_case("one account")
    for code in order:
        _print(case_id, client, f"{code}.csv", [code] * 2)
    for asked in ({"account": OWN}, {"account": OWN, "currency": "CNY"}):
        page = client.get(f"/api/v1/cases/{case_id}/flows", params=asked).raise_for_status().json()
        assert [row["currency"] for row in page["items"]] == ["CNY", "CNY"], asked
    listed = client.get("/api/flows", params={"case_id": case_id, "account": OWN}).raise_for_status().json()
    assert {row["currency"] for row in listed["rows" if "rows" in listed else "items"]} == {"CNY"}


@pytest.mark.parametrize("order", [("01", "CNY", "other"), ("CNY", "01", "other"), ("other", "01", "CNY")])
def test_a_possible_repeat_is_asked_whichever_print_came_first(client, database, make_case, order):
    """A third original holds the same movement without number or balance: one possible repeat, in yuan like the kept print."""
    case_id, groups = make_case("possible repeat"), "select count(*) n from same_side_groups where case_id=?"
    head = [name for name in HEAD if name != "余额"]
    full = ["2030-04-01 09:00:00", OWN, PEER, "出", "30.00", "970.00", "", "转账"]
    for name in order:
        if name == "other":
            _import(client, case_id, "other.csv", _csv(head, [[*full[:5], "CNY", "转账"]]))
        else:
            _import(client, case_id, f"{name}.csv", _csv(HEAD, [[*full[:6], name, full[7]]]))
    known = make_case("known currency")
    for name in ("a", "other"):
        _import(client, known, f"{name}.csv", _csv(head, [[*full[:5], "CNY", "转账"]]) if name == "other" else
                _csv(HEAD, [[*full[:6], "CNY", full[7]]]))
    assert database.q_raw(groups, [case_id]) == database.q_raw(groups, [known])
    assert _effective(database, case_id) == _effective(database, known)


def test_the_case_database_reads_the_currency_an_original_names(client, make_case):
    from app.services import case_database
    case_id = make_case("case database")
    _print(case_id, client, "code.csv", ["01"] * 2)
    _print(case_id, client, "named.csv", ["CNY"] * 2)
    snap = case_database.build(case_id)
    try:
        assert snap.connection.execute("select currency,amount::varchar from ledger_rows order by amount").fetchall() == [
            ("CNY", "1.00"), ("CNY", "2.00")]
        tables = [name for name, in snap.connection.execute("select table_name from information_schema.columns where column_name='currency'").fetchall()]
        for table in tables:
            assert "01" not in {value for value, in snap.connection.execute(f'select currency from "{table}"').fetchall()}, table
    finally:
        snap.close()
