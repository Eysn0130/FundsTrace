"""A reversal and its original in two files of one case (2026-12-24)."""
import itertools

import pytest

from app import case_reversals, db, mirror_pairs, same_side_pairs, source_ledger
from test_amount_direction_rules import A, B, C, _csv, _import, _money_flows

HEAD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种", "摘要", "交易流水号"]


def _row(time, way, amount, balance, other, summary, number, own=A):
    return [f"2026-{time}", own, "甲", other, "乙", way, amount, balance, "CNY", summary, number]


BEFORE = [_row("01-05 10:00:00", "进", "9000.00", "19000.00", C, "转账", "N1"),
          _row("01-06 10:00:00", "出", "500.00", "18500.00", B, "转账", "N2")]
PAID = _row("01-10 10:00:00", "出", "300.00", "18200.00", B, "转账", "N3")
BACK = _row("01-10 10:06:00", "进", "300.00", "18500.00", B, "冲正", "N4")
AFTER = [_row("01-15 10:00:00", "进", "33.00", "18533.00", C, "转账", "N5")]
WHOLE = [*BEFORE, PAID, BACK, *AFTER]
LEFT = [("0000SYNA", "0000SYNB", "500.00"), ("0000SYNC", "0000SYNA", "33.00"), ("0000SYNC", "0000SYNA", "9000.00")]


def _load(client, cid, **files):
    for name, rows in files.items():
        _import(client, cid, f"{name}.csv", _csv(HEAD, rows))


def _edges(client, cid):
    ids = [int(row["id"]) for row in client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    return client.get("/api/graph", params={"case_id": cid}).json()["edges"]


def _dots(client, cid):
    return sum(edge.get("possible_reversal", {}).get("count", 0) for edge in _edges(client, cid))


@pytest.mark.parametrize("order", list(itertools.permutations(("a", "b"))))
def test_a_reversal_in_the_next_file_takes_its_original_back(client, make_case, order):
    cid, files = make_case("跨文件冲正"), {"a": [*BEFORE, PAID], "b": [BACK, *AFTER]}
    _load(client, cid, **{name: files[name] for name in order})
    assert _money_flows(client, cid) == LEFT
    edges = _edges(client, cid)
    assert not any(edge.get("possible_reversal") for edge in edges) and sum(edge["cnt"] for edge in edges) == 3
    assert source_ledger.reversal_counts(int(cid))["possible_reversal"] == 0
    pairs = db.q_raw("select flow_id,role from case_reversals where case_id=? and paired", [int(cid)])
    assert sorted(row["role"] for row in pairs) == ["reversal", "reversed"]
    notes = [source_ledger.direction_question_note(int(cid), row["flow_id"]) for row in pairs]
    assert all("同一对冲正" in note for note in notes) and {"a.csv" in note for note in notes} == {True, False}


def test_the_original_imported_later_ends_the_question_and_its_withdrawal_asks_again(client, make_case):
    cid = make_case("补导入原件")
    _load(client, cid, b=[BACK, *AFTER])
    assert _dots(client, cid) == 1 and ("0000SYNB", "0000SYNA", "300.00") in _money_flows(client, cid)
    _load(client, cid, a=[*BEFORE, PAID])
    assert _money_flows(client, cid) == LEFT and _dots(client, cid) == 0
    batch = db.q_raw("""select distinct f.batch_id from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
        join import_sources p on p.case_id=s.case_id and p.source_id=s.source_id where f.case_id=? and p.filename='a.csv'""", [int(cid)])[0]["batch_id"]
    from app.services import imports
    imports.withdraw_batch(int(cid), batch)
    assert ("0000SYNB", "0000SYNA", "300.00") in _money_flows(client, cid) and _dots(client, cid) == 1


def _pack(kind, files, heads=None):
    """(name, bytes) of one upload that holds ``files``: members of an archive, or sheets of a workbook."""
    heads = heads or dict.fromkeys(files, HEAD)
    import io
    import zipfile
    held = io.BytesIO()
    if kind == "xlsx":
        import openpyxl
        book = openpyxl.Workbook()
        book.remove(book.active)
        for name, rows in files.items():
            sheet = book.create_sheet(name)
            for row in (heads[name], *rows):
                sheet.append(row)
        book.save(held)
    else:
        with zipfile.ZipFile(held, "w") as archive:
            for name, rows in files.items():
                archive.writestr(f"{name}月/{name}.csv", _csv(heads[name], rows))
    return f"pack.{kind}", held.getvalue()


def _counted(client, cid):
    """What the case counts and what it asks, whichever way its files came in."""
    return _money_flows(client, cid), _dots(client, cid), source_ledger.reversal_counts(int(cid))["possible_reversal"]


@pytest.mark.parametrize("kind", ["zip", "xlsx"])
@pytest.mark.parametrize("case,left,dots", [
    ("proved", LEFT, 0), ("repeated", LEFT, 0), ("no original", None, 1), ("another amount", None, 1)])
def test_files_of_one_upload_pair_as_uploads_of_their_own_do(client, make_case, kind, case, left, dots):
    """2026-12-25: the payment and its reversal in two files of one archive, or on two sheets of one workbook."""
    files = {"a": [*BEFORE, PAID], "b": [BACK, *AFTER]}
    if case == "repeated":
        files["w"] = WHOLE
    elif case == "no original":
        files["a"] = BEFORE
    elif case == "another amount":
        files["a"] = [*BEFORE, _row("01-10 10:00:00", "出", "301.00", "18199.00", B, "转账", "N3")]
    apart = make_case("分次上传")
    _load(client, apart, **files)
    expected = _counted(client, apart)
    assert expected[1] == dots and (left is None or expected[0] == left)
    for order in (list(files), list(files)[::-1]):
        cid = make_case("一次上传 " + "".join(order))
        _import(client, cid, *_pack(kind, {name: files[name] for name in order}))
        assert _counted(client, cid) == expected, order


@pytest.mark.parametrize("kind", ["zip", "xlsx"])
@pytest.mark.parametrize("headings,left", [
    (("存款账户余额", "余额", "余额"), 1), (("余额", "存款账户余额", "存款账户余额"), 3),
    (("余额", "存款账户余额", "余额"), 3), (("余额", "余额", "余额"), 1)])
def test_each_file_of_an_upload_is_asked_for_its_own_balance_heading(client, make_case, kind, headings, left):
    """A 冲账 is proved by the balance alone: whether that is a running balance is said by the file's own heading,
    not by that of the first file of the archive. A restored case, too, reads it so."""
    other = _row("01-03 10:00:00", "进", "7.00", "7.00", "0000SYNE", "转账", "M1", own="0000SYND")
    files = {"0": [other], "a": [PAID], "b": [[*BACK[:9], "冲账", "N4"]]}
    heads = {name: [heading if cell == "余额" else cell for cell in HEAD] for name, heading in zip(files, headings)}
    apart = make_case("分次上传 表头")
    for name, rows in files.items():
        _import(client, apart, f"{name}.csv", _csv(heads[name], rows))
    expected = _counted(client, apart)
    assert len(expected[0]) == left
    cid = make_case("一次上传 表头")
    _import(client, cid, *_pack(kind, files, heads))
    assert _counted(client, cid) == expected
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)}).json()["case_id"]
    assert _counted(client, restored) == expected


def test_a_source_read_before_the_rows_told_their_heading_goes_by_the_one_it_registers(client, make_case):
    heads = {name: [("存款账户余额" if cell == "余额" else cell) for cell in HEAD] for name in "ab"}
    cid = make_case("旧读法 表头")
    _import(client, cid, *_pack("zip", {"a": [*BEFORE, PAID], "b": [[*BACK[:9], "冲账", "N4"], *AFTER]}, heads))
    assert len(_money_flows(client, cid)) == 5
    db.x("update import_records set details_json=replace(details_json,'source_balance_aside','source_x') where case_id=?", [int(cid)])
    from app import event_resolution, table_amount_sign
    db.x("update import_sources set readings_json=replace(readings_json,?,'amount-sign-reading-v15') where case_id=?",
         [f"amount-sign-reading-v{table_amount_sign.VERSION}", int(cid)])
    with db.transaction():
        event_resolution.rebuild(int(cid), force_full=True)
    assert len(_money_flows(client, cid)) == 5


@pytest.mark.parametrize("first,second", [("存款账户余额", "余额"), ("余额", "存款账户余额")])
def test_two_headers_in_one_file_speak_each_for_their_own_rows(client, make_case, first, second):
    head = lambda name: [name if cell == "余额" else cell for cell in HEAD]
    table_ = _csv(head(first), [*BEFORE, head(second), PAID])
    back = _csv(HEAD, [[*BACK[:9], "冲账", "N4"]])
    apart, cid = make_case("分次上传 两段"), make_case("一次上传 两段")
    _import(client, apart, "a.csv", table_)
    _import(client, apart, "b.csv", back)
    import io
    import zipfile
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as archive:
        archive.writestr("a.csv", table_)
        archive.writestr("b.csv", back)
    _import(client, cid, "pack.zip", held.getvalue())
    assert _counted(client, cid) == _counted(client, apart)
    # 18,500 after the 冲账 is what the ordinary balances show before the payment: by the payment's own balance less its
    # amount, or by the row above it.
    assert len(_money_flows(client, cid)) == 2


def test_a_payment_printed_twice_in_an_archive_leaves_whole(client, make_case):
    """Two files print a payment in one second, one of them without its number: a print, which leaves with the pair however the files
    come in (ruling of 2027-01-02, fault 34)."""
    plain = lambda row, number="": [*row[:7], "", *row[8:10], number]
    files = {"a": [plain(PAID)], "c": [[*plain(PAID, "77001")[:9], "购货", "77001"]], "b": [plain(BACK)]}
    apart, cid = make_case("分次上传 待核"), make_case("一次上传 待核")
    _load(client, apart, **files)
    _import(client, cid, *_pack("zip", files))
    assert _counted(client, cid) == _counted(client, apart) == ([], 0, 0)


def test_a_pair_within_one_archive_names_its_file_and_ends_with_the_archive(client, make_case):
    from app.services import imports
    cid = make_case("包内冲正")
    _import(client, cid, *_pack("zip", {"a": [*BEFORE, PAID], "b": [BACK, *AFTER]}))
    pairs = db.q_raw("select flow_id from case_reversals where case_id=? and paired", [int(cid)])
    notes = sorted(source_ledger.direction_question_note(int(cid), row["flow_id"]) for row in pairs)
    assert ["《pack.zip》内《a月/a.csv》第 4 行" in notes[0], "《pack.zip》内《b月/b.csv》第 2 行" in notes[1]] == [True, True], notes
    batch = db.q_raw("select distinct batch_id from flows where case_id=?", [int(cid)])[0]["batch_id"]
    _load(client, cid, b=[BACK, *AFTER])
    assert _money_flows(client, cid) == LEFT and _dots(client, cid) == 0
    imports.withdraw_batch(int(cid), batch)
    assert ("0000SYNB", "0000SYNA", "300.00") in _money_flows(client, cid) and _dots(client, cid) == 1


@pytest.mark.parametrize("order", list(itertools.permutations(("a", "b", "w"))))
def test_two_exports_of_one_ledger_hold_one_pair(client, make_case, order):
    cid, files = make_case("两份导出"), {"a": [*BEFORE, PAID], "b": [BACK, *AFTER], "w": WHOLE}
    _load(client, cid, **{name: files[name] for name in order})
    assert _money_flows(client, cid) == LEFT and _dots(client, cid) == 0


@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("order", ["ab", "ba"])
@pytest.mark.parametrize("twice", ["payment", "reversal", "both"])
def test_a_row_listed_under_a_second_number_leaves_with_the_pair(client, make_case, twice, order, turned):
    """One table repeats a row under another own number. Five equal facts do not prove that to be one payment (ruling of
    2026-12-29): the reversal takes one print back, and the other counts and is asked about, with its dot. Once the user
    says that the two are one, a pair takes both back. Each of two reversals under the two numbers takes its own payment."""
    issued = dict(zip(("N1", "N2", "N3", "N4", "N5"), (
        "8317264059182736", "5920417736250918", "7743901826450137", "3168825094471206", "9402651738820453")))
    def listed(row, wanted):
        again = [_row("01-10 " + row[0][11:], *row[5:8], B, row[9], row[10], own="0000SYND")] if twice in (wanted, "both") else []
        return [*again, row] if turned else [row, *again]
    cid = make_case("两个号码 冲正")
    files = {"a": [*BEFORE, *listed(PAID, "payment")], "b": [*listed(BACK, "reversal"), *AFTER]}
    _load(client, cid, **{name: [[*row[:-1], issued[row[-1]]] for row in files[name]] for name in order})
    more = [flow for flow in _money_flows(client, cid) if flow not in LEFT]
    if twice == "both":
        assert not more and _dots(client, cid) == 0
        return
    # The number the pair was found under is the first one's: only that one's book holds both.
    assert more == [("0000SYND", "0000SYNB", "300.00") if twice == "payment" else ("0000SYNB", "0000SYND", "300.00")]
    assert _dots(client, cid) == 1 and same_side_pairs.undecided_count(cid) == 1

    def answer(verdict):
        [pair] = db.q_raw("select group_key,left_id,right_id from same_side_group_pairs where case_id=?", [int(cid)])
        assert client.post(f"/api/v1/cases/{cid}/same-side-decisions", json={
            "group_key": pair["group_key"], "member_ids": [str(pair["left_id"]), str(pair["right_id"])], "verdict": verdict,
            "analysis_revision": client.get(f"/api/v1/cases/{cid}/stats").json()["analysis_revision"]}).status_code == 200
        return _money_flows(client, cid)
    assert answer("same") == LEFT and _dots(client, cid) == 0
    if turned:
        return
    assert answer("open") == sorted([*LEFT, *more]) and _dots(client, cid) == 1
    assert answer("separate") == sorted([*LEFT, *more])


def _copied(time="10:00:08", word="冲正", number="310020260103100008123", other=B):
    """A row of a bank that repeats flag, balance and number of the payment on its 冲正."""
    return _row(f"01-10 {time}", "出", "100.00", "0.00", other, word, number)


EQUAL = _copied("09:30:00", "", "310020260103093000777")


@pytest.mark.parametrize("order", ["ab", "ba", "abc", "cba", "one file"])
@pytest.mark.parametrize("word", ["冲正", "冲销"])
@pytest.mark.parametrize("before,back,left", [
    ([], _copied(), 0), ([EQUAL], _copied(), 1), ([], _copied(other=""), 0), ([EQUAL], _copied("10:05:09"), 1)],
    ids=["same second", "an equal payment before", "the reversal names nobody", "five minutes later"])
def test_a_reversal_that_copies_its_payment_is_no_second_print_of_it(client, make_case, before, back, left, word, order):
    """Alike but for the word, in two files: the pair leaves, and the equal payment beside it stays. Of one second and
    in two files it is asked about: the 冲正 may have taken that one back, printed again without its word."""
    cid, first = make_case("照抄的冲正"), _row("01-02 09:00:00", "进", "1000.00", "1000.00", C, "", "310020260102090000321")
    last = _row("01-12 11:00:00", "进", "30.00", "1030.00", C, "", "310020260104110000456")
    back = [*back[:9], word, back[10]]
    files = {"a": [first, *before, _copied(word="")], "b": [back, last], "c": [back]}
    _load(client, cid, **({"w": [*files["a"], *files["b"]]} if order == "one file" else {name: files[name] for name in order}))
    flows = _money_flows(client, cid)
    assert (len([flow for flow in flows if flow[2] == "100.00"]), len(flows), _dots(client, cid)) == (
        left, left + 2, int(bool(before) and "10:00:08" in back[0] and order != "one file"))


@pytest.mark.parametrize("order", ["ab", "ba"])
@pytest.mark.parametrize("why,paid,back,left,asked", [
    # The one earlier row is the payment, whatever else the 冲正 shares with it.
    ("its number and balance", [_copied(word="")], [_copied("10:05:09")], 0, False),
    ("no number", [_copied(word="", number="")], [_copied("10:05:09", number="")], 0, False),
    # The first file has settled its pair, and the 冲正 comes again at another time: it counts, and is asked about.
    ("the reversal twice", [_copied(word=""), _copied("10:05:09")], [_copied("10:05:41")], 1, True),
    # The nearer of two rows of one number may be the payment, or the 冲正 without its word: never settled in silence.
    ("two rows of one number", [_copied(word=""), _copied("10:04:30", "")], [_copied("10:05:09")], None, True)],
    ids=lambda value: value if isinstance(value, str) else "")
def test_a_reversal_minutes_after_its_payment_is_no_late_print_of_it(client, make_case, why, paid, back, left, asked, order):
    """The way, number and balance are the payment's own, five minutes later and in another file (``near_times``)."""
    cid, first = make_case("迟到的冲正"), _row("01-02 09:00:00", "进", "1000.00", "1000.00", C, "", "310020260102090000321")
    last = _row("01-12 11:00:00", "进", "30.00", "1030.00", C, "", "310020260104110000456")
    files = {"a": [first, *paid], "b": [*back, last]}
    _load(client, cid, **{name: files[name] for name in order})
    count = len([flow for flow in _money_flows(client, cid) if flow[2] == "100.00"])
    seen = _dots(client, cid)
    assert (left is None or count == left) and bool(seen) == asked, (why, count, seen)


@pytest.mark.parametrize("order", ["ab", "ba", "abc", "cba", "bca"])
@pytest.mark.parametrize("numbered,balance", [(True, "0.00"), (True, ""), (False, "")])
def test_a_copied_flag_printed_again_without_the_word_leaves_no_payment_unasked(client, make_case, order, numbered, balance):
    """The same rows are what a 冲正 of the first payment looks like: nothing tells the two apart."""
    cid = make_case("照抄方向，另一份没写")
    row = lambda time, word, number: [*_copied(time, word, number)[:7], balance, *_copied(time, word, number if numbered else "")[8:]]
    first = _row("01-02 09:00:00", "进", "1000.00", balance, C, "", "310020260102090000321" if numbered else "")
    paid, back = row("10:00:08", "", "310020260110100000777"), row("10:06:00", "冲正", "310020260110100600123")
    files = {"a": [first, paid, row("10:06:00", "转账", "310020260110100600123")], "b": [back], "c": [first, paid]}
    _load(client, cid, **{name: files[name] for name in order})
    left = len([flow for flow in _money_flows(client, cid) if flow[2] == "100.00"])
    assert left == 0 or _dots(client, cid) >= 1


@pytest.mark.parametrize("order", ["ab", "ba"])
@pytest.mark.parametrize("currency,own", [("??", A), ("CNY", f"{A[:4]} {A[4:]}")], ids=["a currency nobody can read", "the account in groups"])
def test_the_equal_payment_beside_a_copied_reversal_is_asked_about_in_every_form(client, make_case, currency, own, order):
    """Whether the two prints stand on one posting or on two, and in a book whose currency is not known."""
    cid = make_case("照抄的冲正，另一种写法")
    first = _row("01-02 09:00:00", "进", "1000.00", "0.00", C, "", "310020260102090000321")
    files = {"a": [first, EQUAL, _copied(word="")], "b": [[_copied()[0], own, *_copied()[2:]]]}
    _load(client, cid, **{name: [[*row[:8], currency, *row[9:]] for row in files[name]] for name in order})
    assert len([flow for flow in _money_flows(client, cid) if flow[2] == "100.00"]) == 1 and _dots(client, cid) == 1


@pytest.mark.parametrize("order", ["abc", "cab"])
def test_an_equal_payment_whose_currency_another_file_names_stops_no_import(client, make_case, order):
    """Both payments were taken back, the first in the file that writes the currency."""
    cid = make_case("照抄的冲正，币种在另一份")
    unread = lambda row: [*row[:8], "??", *row[9:]]
    back = _row("01-10 09:40:00", "进", "100.00", "0.00", B, "冲正", "310020260103094000888")
    files = {"a": [*map(unread, (_row("01-02 09:00:00", "进", "1000.00", "0.00", C, "", "310020260102090000321"), EQUAL, _copied(word="")))],
             "b": [unread(_copied())], "c": [EQUAL, back]}
    _load(client, cid, **{name: files[name] for name in order})
    assert [flow[2] for flow in _money_flows(client, cid)] == ["1000.00"] and _dots(client, cid) == 0


@pytest.mark.parametrize("order", ["".join(order) for order in itertools.permutations("abc")])
def test_a_file_without_the_word_prints_the_reversal_whose_payment_moved_the_other_way(client, make_case, order):
    """The row it prints alike is the reversal itself: the payment has another direction."""
    cid = make_case("没写冲正的一份")
    files = {"a": [*BEFORE, PAID], "b": [BACK, *AFTER], "c": [[*BACK[:9], "转账", BACK[10]], *AFTER]}
    _load(client, cid, **{name: files[name] for name in order})
    assert _money_flows(client, cid) == LEFT and _dots(client, cid) == 0


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("balance,other,left,dots", [
    ("", None, 0, 0), ("", "", 1, 0), ("", "已冲正", 3, 3), ("99.00", None, 2, 2)],
    ids=["alone", "beside an unmarked one", "beside a marked one", "the balance denies it"])
def test_a_payment_marked_reversed_and_a_reversal_of_an_unknown_number_are_a_pair(client, make_case, balance, other, left, dots, split):
    """Both rows say it in words; the number no row of the case bears speaks against neither."""
    pay = lambda time: _row(time, "出", "20.00", "85.00" if balance else "", B, "转账", "")
    back = _row("01-10 10:06:00", "进", "20.00", balance, B, "冲正，原流水号2030060199998888777766665555", "")
    rows = [([*_row("01-05 10:00:00", "进", "5.00", "105.00", C, "转账", "")], ""), (pay("01-10 10:00:00"), "已冲正"), (back, "")]
    if other is not None:
        rows.insert(1, (pay("01-09 10:00:00"), other))
    cid = make_case("已冲正与冲正")
    for number, part in enumerate([rows[:-1], rows[-1:]] if split else [rows]):
        _import(client, cid, f"{number}.csv", _csv([*HEAD, "冲正状态"], [[*row, mark] for row, mark in part]))
    assert (len([flow for flow in _money_flows(client, cid) if flow[2] == "20.00"]), _dots(client, cid)) == (left, dots)


@pytest.mark.parametrize("part", ([*BEFORE, PAID], [BACK, *AFTER]))
def test_a_file_that_repeats_one_half_of_a_pair_adds_nothing(client, make_case, part):
    cid = make_case("只重复一半")
    _load(client, cid, w=WHOLE, part=part)
    assert _money_flows(client, cid) == LEFT and _dots(client, cid) == 0


def test_the_same_original_in_two_exports_is_taken_back_once(client, make_case):
    """A second payment of the amount, of another day, stands."""
    cid, other = make_case("两份原交易"), _row("01-07 09:00:00", "出", "300.00", "18200.00", B, "转账", "N2A")
    paid, back = [*PAID], [*BACK]
    paid[7], back[7] = "17900.00", "18200.00"
    _load(client, cid, a=[*BEFORE, other, paid], again=[other, paid], b=[back])
    assert _money_flows(client, cid).count(("0000SYNA", "0000SYNB", "300.00")) == 1
    assert ("0000SYNB", "0000SYNA", "300.00") not in _money_flows(client, cid) and _dots(client, cid) == 0


def test_a_payment_to_another_party_is_never_the_original_though_the_balance_returns_exactly(client, make_case):
    """18500 - 300 = 18200, + 300 = 18500: an equal amount always restores the balance, so it proves nothing where the two rows name two
    parties. Both count and the 冲正 asks (ruling of 2027-01-02 on F17, which ends that of 2026-12-27)."""
    cid = make_case("对方不同的原交易")
    _load(client, cid, a=[*BEFORE, _row("01-10 10:00:00", "出", "300.00", "18200.00", C, "转账", "N3")], b=[BACK, *AFTER])
    assert len([flow for flow in _money_flows(client, cid) if flow[2] == "300.00"]) == 2 and _dots(client, cid) == 1


@pytest.mark.parametrize("paid", (
    _row("01-10 10:00:00", "出", "300.00", "18210.00", C, "转账", "N3"),    # another party, and another balance
    _row("01-10 10:30:00", "出", "300.00", "18200.00", B, "转账", "N3"),    # after its reversal
    _row("01-10 10:00:00", "出", "301.00", "18199.00", B, "转账", "N3"),    # another amount
    _row("01-10 10:00:00", "进", "300.00", "18800.00", B, "转账", "N3"),    # the same way
))
def test_what_is_no_original_within_a_file_is_none_in_another(client, make_case, paid):
    cid, back = make_case("不是原交易"), [*BACK]
    if paid[5] == "进":
        back[7] = "19100.00"
    _load(client, cid, a=[*BEFORE, paid], b=[back, *AFTER])
    assert len(_money_flows(client, cid)) == 5 and _dots(client, cid) == 1


def test_another_account_answers_no_reversal(client, make_case):
    cid = make_case("别的账户")
    _load(client, cid, a=[_row("01-10 10:00:00", "出", "300.00", "18200.00", B, "转账", "N3", own="0000SYNZ")], b=[BACK, *AFTER])
    assert ("0000SYNB", "0000SYNA", "300.00") in _money_flows(client, cid) and _dots(client, cid) == 1


def test_an_unworded_return_in_another_file_counts(client, make_case):
    cid, back = make_case("没写冲正"), [*BACK]
    back[9] = "转账"
    _load(client, cid, a=[*BEFORE, PAID], b=[back, *AFTER])
    assert len(_money_flows(client, cid)) == 5 and _dots(client, cid) == 0


def test_a_reversal_that_names_its_original_finds_it_months_before(client, make_case):
    cid, back = make_case("写明原流水号"), _row("03-02 10:06:00", "进", "300.00", "", B, "冲正 原流水号 TX20260110003", "N44")
    paid = [*PAID[:-1], "TX20260110003"]
    _load(client, cid, b=[back], a=[*BEFORE, paid])
    assert _money_flows(client, cid) == LEFT[:1] + LEFT[2:]


def test_the_bare_print_of_one_half_leaves_with_the_pair(client, make_case):
    """Neither a balance nor a number, and the other file holds no more such rows: it prints the payment taken back (ruling of 2027-01-02, fault 34)."""
    cid, bare = make_case("证明不了同一笔"), lambda rows: [[*row[:7], "", *row[8:10], ""] for row in rows]
    _load(client, cid, w=bare(WHOLE), a=bare([PAID]))
    assert ("0000SYNA", "0000SYNB", "300.00") not in _money_flows(client, cid) and _dots(client, cid) == 0


@pytest.mark.parametrize("way,amount,balance", (("出", "-300.00", "18500.00"), ("出", "-300.00", ""), ("出", "300.00", "18500.00"),
                                               ("", "300.00", ""), ("进", "300.00", "")))
def test_a_reversal_written_any_way_finds_its_original(client, make_case, way, amount, balance):
    cid = make_case("冲正的写法")
    _load(client, cid, a=[*BEFORE, PAID], b=[_row("01-10 10:06:00", way, amount, balance, B, "冲正", "N4"), *AFTER])
    assert _money_flows(client, cid) == LEFT and _dots(client, cid) == 0
    counts = source_ledger.reversal_counts(int(cid))
    assert not source_ledger.open_questions(int(cid)) and not counts["possible_reversal"]


def test_a_restored_case_finds_the_pair_again(client, make_case):
    cid = make_case("案件包")
    _load(client, cid, a=[*BEFORE, PAID], b=[BACK, *AFTER])
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)}).json()["case_id"]
    assert _money_flows(client, restored) == LEFT and _dots(client, restored) == 0


@pytest.mark.parametrize("folds", [False, True])
def test_a_finding_of_an_earlier_program_is_made_again_at_the_start_without_the_originals(client, make_case, monkeypatch, folds):
    """A restored case has no original to read again: what an earlier version found or missed is found anew."""
    cid = make_case("旧版的冲正结论")
    _load(client, cid, a=[*BEFORE, PAID], b=[BACK, *AFTER])
    package = client.get(f"/api/cases/{cid}/export").content
    restored = int(client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package)}).json()["case_id"])
    found = "select flow_id,role,paired from case_reversals where case_id=? order by all"
    whole = db.q_raw(found, [restored])
    assert whole
    db.x("delete from case_reversals where case_id=?", [restored])
    db.x("update mirror_state set policy='ledger-mirror-pairs-v64' where case_id=?", [restored])
    if folds:  # The step before comes to the pairs first where the folds of one ledger changed, as after several versions.
        db.x("update same_side_state set policy='' where case_id=?", [restored])
        former = same_side_pairs.rebuild
        monkeypatch.setattr(same_side_pairs, "rebuild", lambda case_id: former(case_id) or True)
    same_side_pairs.ensure()
    assert db.q_raw("select policy from mirror_state where case_id=?", [restored]) == [
        {"policy": mirror_pairs.POLICY if folds else "ledger-mirror-pairs-v64"}]
    mirror_pairs.ensure()
    assert db.q_raw(found, [restored]) == whole and _money_flows(client, restored) == LEFT and _dots(client, restored) == 0


def test_a_payment_written_by_two_exports_leaves_whole_until_the_user_calls_it_two(client, make_case):
    """Two exports write the payment in one second, one without its number and balance: a print, which leaves with the pair (ruling of
    2027-01-02, fault 34). The user's own answer, two payments, comes before that rule: then the other one counts."""
    from app import analysis_snapshot
    cid, again = make_case("原交易两份编号不同"), [*PAID]
    again[7] = again[10] = ""
    _load(client, cid, a=[PAID], c=[*BEFORE, again], b=[BACK])
    assert _money_flows(client, cid) == [row for row in LEFT if row[2] != "33.00"]
    pending = db.q_raw("select left_id,right_id,group_key from same_side_group_pairs where case_id=? and judged is null", [int(cid)])
    for pair in pending:
        same_side_pairs.decide(int(cid), pair["group_key"], [pair["left_id"], pair["right_id"]], "separate", analysis_snapshot.revision(int(cid)))
    assert pending and _money_flows(client, cid).count(STANDS) == 1 and ("0000SYNB", "0000SYNA", "300.00") not in _money_flows(client, cid)


def test_the_questions_of_a_long_file_are_read_within_a_small_memory(client, make_case):
    """Each source is read once: never every row of a file beside every other row of it."""
    cid = int(make_case("长账本"))
    db.x("insert into flow_sources select ?,'long',n,n,'imported' from range(1,30001) t(n)", [cid])
    db.x("insert into flow_sources values (?,'next',1,30001,'imported')", [cid])
    db.x("""insert into same_side_group_pairs(case_id,group_key,left_id,right_id,relation) values
            (?,'a',7,30001,'same'),(?,'b',8,9,'same')""", [cid, cid])
    limit = db.q_raw("select current_setting('memory_limit') m")[0]["m"]
    db.x("set memory_limit='400MB'")
    try:
        with db.import_transaction():  # As an import reads them: joins in their declared order.
            assert case_reversals._undecided(cid, set(range(1, 30002))) == {7, 30001}
    finally:
        db.x(f"set memory_limit='{limit}'")


EARLIER = _row("01-07 09:00:00", "出", "300.00", "18200.00", B, "转账", "N2A")
TWICE = [*BEFORE, EARLIER, [*PAID[:7], "17900.00", *PAID[8:]], [*BACK[:7], "18200.00", *BACK[8:]],
         [*AFTER[0][:7], "18233.00", *AFTER[0][8:]]]
STANDS = ("0000SYNA", "0000SYNB", "300.00")


def _bare(rows, day=False):
    return [[row[0][:10] if day else row[0], *row[1:7], "", *row[8:10], ""] for row in rows]


@pytest.mark.parametrize("whole,part,dots", (
    (_bare(TWICE, True), _bare(TWICE[4:], True), 1), (TWICE, _bare(TWICE[4:], True), 0),
    (TWICE, [[row[0][:10], *row[1:]] for row in TWICE[4:]], 0)))
def test_a_reversal_another_file_repeats_takes_no_earlier_payment(client, make_case, whole, part, dots):
    """The payment of the 7th is genuine. The repeated 冲正 is a print wherever its file holds no more such rows (ruling of 2027-01-02, fault 34).
    Without balance and number the 冲正 may also mean the payment of the 7th, which counts and is asked."""
    cid = make_case("只重复冲正行")
    _load(client, cid, w=whole, part=part)
    assert _money_flows(client, cid).count(STANDS) == 1 and _dots(client, cid) == dots


SPLIT = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收入金额", "支出金额", "余额", "币种", "摘要", "交易流水号"]


@pytest.mark.parametrize("balances", (True, False))
def test_a_repeated_reversal_written_as_a_negative_payment_is_the_same(client, make_case, balances):
    cid = make_case("分列负数")
    more = [_row("01-16 10:00:00", "出", "20.00", "18213.00", C, "转账", "N6"), _row("01-17 10:00:00", "出", "13.00", "18200.00", C, "转账", "N7")]
    rows = [[*row[:5], *(("", "-" + row[6]) if row[9] == "冲正" else (row[6], "") if row[5] == "进" else ("", row[6])),
             row[7] if balances else "", *row[8:]] for row in [*TWICE, *more]]
    for name, part in (("w", rows), ("part", rows[4:])):
        _import(client, cid, f"{name}.csv", _csv(SPLIT, part))
    # Without balances nothing says which of the two equal payments came back: the earlier one counts and is asked.
    assert _money_flows(client, cid).count(STANDS) == 1 and _dots(client, cid) == (0 if balances else 1)
    assert ("0000SYNB", "0000SYNA", "300.00") not in _money_flows(client, cid)


@pytest.mark.parametrize("zipped", (False, True))
@pytest.mark.parametrize("balance", ("", "100.00"))
@pytest.mark.parametrize("half", ("original", "reversal"))
def test_a_half_the_strict_pairing_holds_is_known_in_another_file(client, make_case, zipped, balance, half):
    import io
    import zipfile

    from test_table_cancellations import COLUMNS, transaction

    def row(stamp, amount, left, number, **more):
        return transaction(**{"交易时间": f"2026-01-{stamp}", "交易金额": amount, "交易余额": left, "交易流水号": number, "对手户名": "乙", **more})

    def blob(rows):
        table = _csv(list(COLUMNS), [[item[column] for column in COLUMNS] for item in rows])
        if not zipped:
            return table
        held = io.BytesIO()
        with zipfile.ZipFile(held, "w") as archive:
            archive.writestr("synthetic.csv", table)
        return held.getvalue()
    genuine, witness = row("01 09:00:00", "10.00", "101.00", "SYN-P0"), row("01 10:00:00", "1.00", "100.00", "SYN-W")
    paid, back = row("01 10:01:00", "10.00", "90.00", "SYN-PAIR1"), row("01 10:02:00", "-10.00", balance, "SYN-PAIR1", 摘要说明="冲正")
    after = [row("02 10:02:00", "3.00", "97.00", "SYN-N"), row("02 11:02:00", "4.00", "93.00", "SYN-N2")]
    cid, suffix = make_case("严格配对"), "zip" if zipped else "csv"
    _import(client, cid, f"w.{suffix}", blob([genuine, witness, paid, back]))
    assert [amount for *_, amount in _money_flows(client, cid)].count("10.00") == 1
    _import(client, cid, f"part.{suffix}", blob([witness, paid] if half == "original" else [back, *after]))
    assert [amount for *_, amount in _money_flows(client, cid)].count("10.00") == 1 and _dots(client, cid) == 0


@pytest.mark.parametrize("order", list(itertools.permutations(("said", "bare"))))
@pytest.mark.parametrize("strict", [True, False], ids=["strict-pair", "read-pair"])
@pytest.mark.parametrize("change,counted,dots", [
    ({}, 0, 0), ({"余额": ""}, 0, 0),  # Alike as far as both write, and no more such rows: a print (ruling of 2027-01-02, fault 34).
    ({"交易流水号": ""}, 0, 0),  # One second, balance, way and other party prove the row without its number (fault 20).
    ({"交易流水号": "N9"}, 0, 0),  # In one second one field may differ.
    ({"余额": "8.00"}, 1, 0),
    # 10:06:00 is a minute as far as it is printed: with one number and one balance the same row (ruling of 2027-01-02). 10:07 is not.
    ({"交易时间": "2026-01-10 10:06:01"}, 0, 0), ({"交易时间": "2026-01-10 10:07:01"}, 1, 0)])
def test_a_reversal_another_file_prints_without_its_wording(client, make_case, order, strict, change, counted, dots):
    """One file says 冲正 and holds the pair; another prints the same two rows, the second with a blank summary.
    With one moment, number, amount and balance it is that very row; the order of import decides nothing."""
    cid, bare = make_case("没写冲正字样"), dict(zip(HEAD, BACK))
    bare.update({"摘要": "", **change})
    back = _row("01-10 10:06:00", "出", "-300.00", "18500.00", B, "冲正", "N3") if strict else BACK
    if strict and "交易流水号" not in change:
        bare["交易流水号"] = "N3"
    files = {"said": [*BEFORE, PAID, back], "bare": [*BEFORE, PAID, [bare[name] for name in HEAD]]}
    _load(client, cid, **{name: files[name] for name in order})
    flows = _money_flows(client, cid)
    assert flows.count(("0000SYNB", "0000SYNA", "300.00")) == counted and _dots(client, cid) == dots
    assert ("0000SYNA", "0000SYNB", "300.00") not in flows and len(flows) == 2 + counted


def _changed(row, **cells):
    return [cells.get(name, value) for name, value in zip(HEAD, row)]


def _dated(rows, **cells):
    return [_changed([row[0][:10], *row[1:]], **cells) for row in rows]


@pytest.mark.parametrize("order", list(itertools.permutations(("said", "bare"))))
@pytest.mark.parametrize("case,counted,dots", [
    # A day, where that is all one of the files prints, with one balance after each row: prints of the pair (ruling of 2027-01-02,
    # fault 34 a). Before it, such rows were asked about.
    ("days, no number", 0, 0), ("day beside a clock", 0, 0), ("a clock beside the day", 0, 0),
    # The four that prove it are written alike, and the bank writes the other party in another way.
    ("another account", 0, 0), ("another name", 0, 0), ("payment, another account", 0, 0), ("worded, another account", 0, 0)])
def test_a_reversal_without_its_wording_beside_a_day_or_another_party(client, make_case, order, case, counted, dots):
    cid, said, bare = make_case(case), [*BEFORE, PAID, BACK], [*BEFORE, PAID, _changed(BACK, 摘要="")]
    files = {"days, no number": (_dated(said, 交易流水号=""), _dated(bare, 交易流水号="")),
             "day beside a clock": (_dated(said), bare), "a clock beside the day": (said, _dated(bare)),
             "another account": (said, [*bare[:3], _changed(bare[3], 对方账号=C)]),
             "another name": (said, [*bare[:3], _changed(bare[3], 对方账号="", 对方户名="某清算户")]),
             "payment, another account": (said, [*BEFORE, _changed(PAID, 对方账号=C)]),
             "worded, another account": (said, [*BEFORE, PAID, _changed(BACK, 对方账号=C)])}[case]
    _load(client, cid, **{name: files[name == "bare"] for name in order})
    flows = _money_flows(client, cid)
    assert [flow[2] for flow in flows].count("300.00") == counted and _dots(client, cid) == dots


@pytest.mark.parametrize("order", list(itertools.permutations(("whole", "part"))))
@pytest.mark.parametrize("unread", ["whole", "part"])
def test_a_payment_taken_back_in_a_file_whose_currency_nobody_can_read(client, make_case, order, unread):
    """The pair stands in one file, its payment again in another; one of the two writes a currency no rule knows."""
    cid, files = make_case("币种认不出"), {"whole": [*BEFORE, PAID, BACK], "part": [*BEFORE, PAID]}
    files[unread] = [_changed(row, 币种="SYN-UNREAD") for row in files[unread]]
    _load(client, cid, **{name: files[name] for name in order})
    assert "300.00" not in [flow[2] for flow in _money_flows(client, cid)] and _dots(client, cid) == 0


@pytest.mark.parametrize("order", list(itertools.permutations(("whole", "part"))))
@pytest.mark.parametrize("currency", ["CNY", "SYN-UNREAD"])
@pytest.mark.parametrize("case,counted,dots", [
    ("pair without a balance", 0, 0), ("payment without a balance", 0, 0), ("payment by the day", 0, 0),
    # Alike as far as both print: a print where both name one currency (ruling of 2027-01-02, fault 34 b). Where nobody can read one of
    # the two currencies, nothing proves these one: asked about, never passed over.
    ("pair without a balance or number", 1, 1), ("payment without a balance or number", 1, 1)])
def test_an_unread_currency_hides_no_reversal_a_named_one_shows(client, make_case, order, currency, case, counted, dots):
    """2026-12-25: a pair whose currency nobody can read met the payment only where both wrote one clock and balance."""
    whole, part, bare, numberless = [*BEFORE, PAID, BACK], [PAID], {"余额": ""}, {"交易流水号": ""}
    whole, part = {"pair without a balance": ([_changed(row, **bare) for row in whole[2:]], part),
                   "payment without a balance": (whole, [_changed(PAID, **bare)]), "payment by the day": (whole, _dated(part)),
                   "pair without a balance or number": ([_changed(row, **bare, **numberless) for row in whole[2:]], [_changed(PAID, **numberless)]),
                   "payment without a balance or number": ([_changed(row, **numberless) for row in whole], [_changed(PAID, **bare, **numberless)])}[case]
    if case.startswith("payment without"):
        part = [_changed(row, 币种=currency) for row in part]
    else:
        whole = [_changed(row, 币种=currency) for row in whole]
    cid, files = make_case(case), {"whole": whole, "part": part}
    _load(client, cid, **{name: files[name] for name in order})
    if currency == "CNY":
        counted = dots = 0
    assert [flow[2] for flow in _money_flows(client, cid)].count("300.00") == counted and _dots(client, cid) == dots


_LATER = _row("01-10 15:00:00", "出", "300.00", "18200.00", B, "转账", "N7")


@pytest.mark.parametrize("order", list(itertools.permutations(("whole", "part"))))
@pytest.mark.parametrize("currency", ["CNY", "SYN-UNREAD"])
@pytest.mark.parametrize("case,counted,asked", [
    # Two payments may be the one taken back: both count.
    ("two payments of a day", 2, True), ("two payments of a clock", 2, True),
    # A placeholder is no number, and a blank is no balance.
    ("another account, placeholder numbers", 1, False), ("another account, no balance", 1, False),
    ("a later payment", 1, False), ("a refund", 2, False)])
def test_a_likeness_that_proves_nothing_takes_no_payment_away(client, make_case, order, currency, case, counted, asked):
    bare, whole = {"余额": "", "交易流水号": ""}, [*BEFORE, PAID, BACK]
    whole, part = {"two payments of a day": ([_changed(row, **bare) for row in whole[2:]], _dated([PAID, PAID], **bare)),
                   "two payments of a clock": ([_changed(row, **bare) for row in whole[2:]], [_changed(PAID, **bare)] * 2),
                   "another account, placeholder numbers": ([_changed(row, 交易流水号="-") for row in whole], [_changed(PAID, 对方账号=C, 交易流水号="-")]),
                   "another account, no balance": (whole, [_changed(PAID, 对方账号=C, 余额="")]),
                   "a later payment": (whole, [_LATER]),
                   "a refund": ([*BEFORE, PAID, _changed(BACK, 摘要="退款")], [_changed(PAID, 余额="")])}[case]
    cid, files = make_case(case), {"whole": [_changed(row, 币种=currency) for row in whole], "part": part}
    _load(client, cid, **{name: files[name] for name in order})
    assert [flow[2] for flow in _money_flows(client, cid)].count("300.00") == counted and _dots(client, cid) == asked


@pytest.mark.parametrize("kind", ["zip", "xlsx"])
@pytest.mark.parametrize("case,counted", [
    ("alike", 1), ("no number", 1), ("no balance", 1), ("taken back", 0), ("one file", 2), ("one file beside another", 2)])
def test_a_payment_two_files_of_one_upload_print_counts_once_where_one_currency_is_unread(client, make_case, kind, case, counted):
    """2026-12-25: each file of an upload is an original of its own, and two rows of one file are never one posting."""
    open_ = _changed(PAID, 币种="SYN-UNREAD", **{"no number": {"交易流水号": ""}, "no balance": {"余额": ""}}.get(case, {}))
    files = {"a": [*BEFORE, open_], "b": [PAID]}
    if case == "taken back":
        files["c"] = [BACK, *AFTER]
    elif case.startswith("one file"):
        files = {"a": [*BEFORE, open_, PAID], "b": AFTER if case == "one file" else [PAID, *AFTER]}
    seen = []
    for turn in (False, True):
        ordered = dict(sorted(files.items(), reverse=turn))
        apart, cid = make_case(f"分次上传 {turn}"), make_case(f"一次上传 {turn}")
        _load(client, apart, **ordered)
        name, raw = _pack(kind, ordered)
        _import(client, cid, name, raw)
        seen += [_counted(client, apart), _counted(client, cid)]
        for found in seen[-2:]:
            assert [flow[2] for flow in found[0]].count("300.00") == counted
    assert seen[0] == seen[1] and seen[2] == seen[3]


@pytest.mark.parametrize("way", ["zip", "xlsx", "apart"])
@pytest.mark.parametrize("names", list(itertools.permutations("abc")))
def test_a_posting_of_several_files_is_judged_beside_the_rows_of_each(client, make_case, way, names):
    """One file holds the payment alone, one beside another of that moment: a print without currency, balance and number
    may be either, whichever file comes first. In a file that also prints the payment it is a row of its own."""
    other = _changed(PAID, 余额="17900.00", 交易流水号="N9")
    open_ = _changed(PAID, 币种="SYN-UNREAD", 余额="", 交易流水号="")
    for case, files, counted in (("several", ([PAID], [PAID, other], [open_]), 3),
                                 ("beside its print", ([PAID], [PAID, _changed(PAID, 币种="SYN-UNREAD")], AFTER), 2)):
        cid, named = make_case(f"{case} {way}"), dict(sorted(zip(names, files)))
        if way == "apart":
            _load(client, cid, **named)
        else:
            name, raw = _pack(way, named)
            _import(client, cid, name, raw)
        assert [flow[2] for flow in _money_flows(client, cid)].count("300.00") == counted


def test_an_answer_that_let_a_pair_form_is_withdrawn(client, make_case):
    from app import analysis_snapshot, same_side_pairs
    from app.services import case_database
    cid, again = make_case("撤回认定"), [*PAID]
    again[7] = again[10] = ""
    _load(client, cid, a=[PAID], c=[*BEFORE, again], b=[BACK])
    before = _money_flows(client, cid), _dots(client, cid)
    [pair] = db.q_raw("select left_id,right_id,group_key from same_side_group_pairs where case_id=? and judged is null", [int(cid)])
    ids = [pair["left_id"], pair["right_id"]]
    for verdict in ("same", "open", "same", "open"):
        [group] = same_side_pairs.groups_for_rows(int(cid), ids[:1])
        same_side_pairs.decide(int(cid), group["group_key"], ids, verdict, analysis_snapshot.revision(int(cid)))
        paired = db.q_raw("select count(*) n from case_reversals where case_id=? and paired", [int(cid)])[0]["n"]
        assert paired == (3 if verdict == "same" else 0)
        snap = case_database.build(int(cid))
        try:
            assert snap.rows["pairs_known"] == 0
        finally:
            snap.close()
    assert (_money_flows(client, cid), _dots(client, cid)) == before


def test_a_card_an_import_takes_from_an_account_pairs_nothing_there(client, make_case):
    """The rows of one import may end the answer that read a card as an account."""
    from app import event_resolution
    from test_card_account_alias import CARD, LI, PAYER, _answer, _payee
    from test_cross_source_support import register
    from test_ledger_mirror_pairs import track_all
    cid, head = make_case("别名失效"), "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,摘要,交易流水号\n"
    register(client, cid, PAYER)
    register(client, cid, _payee(card=False))
    track_all(client, cid)
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert _answer(client, cid, "same", group).status_code == 200
    register(client, cid, ("account.csv", (head + f"2026-01-05 10:06:00,{LI},李四,6299000000000009,王五,贷,300.00,600.00,冲正,T2\n").encode()))
    register(client, cid, ("card.csv", (head + f"2026-01-05 10:00:00,{CARD},,6299000000000009,王五,借,300.00,300.00,转账,T1\n").encode()))
    found = db.q_raw("select record_no,role from case_reversals where case_id=? order by all", [int(cid)]), _money_flows(client, cid)
    with db.transaction():
        event_resolution.rebuild(int(cid))
    assert (db.q_raw("select record_no,role from case_reversals where case_id=? order by all", [int(cid)]), _money_flows(client, cid)) == found


@pytest.mark.parametrize("title", ("个人贷款账户明细", "信用卡账单明细 账单日：每月5日"))
def test_a_ledger_of_money_owed_pairs_across_files_as_within_one(client, make_case, title):
    from test_flags_against_balances import _titled
    rows = [[f"2026-01-{day} 09:00:00", A, B, amount, flag, balance, "CNY", text] for day, flag, amount, balance, text in (
        ("01", "出", "20.00", "120.00", "消费"), ("02", "出", "35.00", "155.00", "消费"), ("03", "进", "50.00", "105.00", "还款"),
        ("04", "出", "8.00", "113.00", "消费"), ("05", "出", "300.00", "413.00", "消费"), ("06", "进", "300.00", "113.00", "冲正"),
        ("07", "进", "9.00", "104.00", "还款"), ("08", "出", "15.00", "119.00", "消费"), ("09", "出", "16.00", "135.00", "消费"))]
    whole, split = make_case("欠款账整本"), make_case("欠款账分月")
    _import(client, whole, "w.csv", _titled(title, rows))
    for name, part in (("a", rows[:5]), ("b", rows[5:])):
        _import(client, split, f"{name}.csv", _titled(title, part))
    assert _money_flows(client, split) == _money_flows(client, whole) and _dots(client, split) == 0


def test_long_names_and_numbers_survive_a_package(client, make_case):
    cid, back = make_case("长户名"), [*BACK]
    back[3], back[4], back[9], back[10] = "X" * 34, "某" * 110, "冲正 原流水号 " + "8" * 200, "9" * 200
    _load(client, cid, b=[back, *AFTER])
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)})
    assert restored.status_code == 200, restored.text


def test_a_posting_of_any_other_shape_is_none():
    from app import table_amount_sign as sign
    fact = {"path": "", "header": 1, "row": 2, "own": A, "currency": "CNY", "amount": "3.00", "sign": "+", "flag": "in", "column": None,
            "held": False, "time": "2026-01-01 00:00:00", "midnight": True, "balance": None, "number": "", "counter": B,
            "counter_name": "乙", "reason": None}
    text = sign._posting(fact, {})
    assert sign.read_posting(text)["own"] == A
    for wrong in ("", "[]", "{}", text.replace('"3.00"', '"3"'), text.replace('"in"', '"up"'), text.replace("2026-01-01", "2026-13-01"),
                  text[:-1] + ',"more":1}'):
        assert sign.read_posting(wrong) is None


@pytest.mark.parametrize("serial", (False, True))
def test_an_upgrade_states_what_the_pairs_of_two_files_take(client, make_case, monkeypatch, serial):
    from app import table_amount_sign as sign
    from app.services import upgrade_reread
    cid = make_case("升级重读")
    with monkeypatch.context() as former:
        former.setattr(sign, "_posting", lambda *_: "")
        former.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION - 1)
        _load(client, cid, a=[*BEFORE, PAID], b=[BACK, *AFTER])
        assert len(_money_flows(client, cid)) == 5
    monkeypatch.setattr(upgrade_reread, "serial_write", lambda *_, **__: serial)
    upgrade_reread.run_pending()
    summary = client.get(f"/api/v1/cases/{cid}/reread").json()["summary"]
    assert _money_flows(client, cid) == LEFT and (summary["added"], summary["removed"]) == (0, 2)


def test_the_row_beside_a_reversal_is_asked_nothing_once_the_original_is_found(client, make_case):
    cid, plain = make_case("旁边的行"), lambda row: [*row[:7], "", *row[8:]]
    beside = plain(_row("01-10 10:20:00", "", "300.00", "", C, "其他", "Q9"))
    _load(client, cid, b=[plain(BACK), beside, *map(plain, AFTER)])
    assert source_ledger.reversal_counts(int(cid))["possible_reversal"] == 2
    _load(client, cid, a=[*map(plain, BEFORE), plain(PAID)])
    counts = source_ledger.reversal_counts(int(cid))
    assert counts["possible_reversal"] == 0 and source_ledger.question_counts(source_ledger.open_questions(int(cid)), "field") == {"direction": 1}


@pytest.mark.parametrize("name", ("a.pdf", "a.csv"))
def test_a_pair_leaves_the_totals_but_not_the_list_of_records(client, make_case, name):
    """The payment of a PDF statement, taken back in a table, is still found among the records."""
    cid = make_case("原交易在 PDF")
    if name == "a.pdf":
        pytest.importorskip("pypdfium2")
        from test_pdf_bank_import import ACCOUNT, OTHER, entries, signed_grid
        items = entries(14)
        ledger, rows = signed_grid(items)
        blob, own, other = ledger.raw(rows), ACCOUNT, OTHER
        time, change, balance = items[-1]
        assert change > 0
        back = [f"{time:%Y-%m-%d} 23:59:00", own, "测试甲", other, "", "出", f"{change / 100:.2f}", f"{(balance - change) / 100:.2f}",
                "CNY", "冲正", "R1"]
    else:
        # The other party appears in the pair alone.
        blob, back = _csv(HEAD, [BEFORE[0], [*PAID[:3], "0000SYNZ", *PAID[4:]]]), [*BACK[:3], "0000SYNZ", *BACK[4:]]
    _import(client, cid, name, blob)
    counted = len(_money_flows(client, cid))
    _import(client, cid, "b.csv", _csv(HEAD, [back]))
    pair = {str(row["flow_id"]) for row in db.q_raw("select flow_id from case_reversals where case_id=? and paired", [int(cid)])}
    assert len(pair) == 2 and len(_money_flows(client, cid)) == counted - 1
    listed = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations", "limit": 100}).json()["items"]
    assert pair <= {item["id"] for item in listed}
    shown = {item["id"]: item["source_ledger"] for item in listed}
    assert all(shown[item]["economic_effect"] == "paired_cancellation" for item in pair)
    # Nothing that counts money, draws or traces takes them for money again.
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["flows"] == counted - 1
    from app.services import accounts
    assert stats["accounts"] == accounts.list_registry(cid)["total"]
    chosen = {"case_id": int(cid), "flow_ids": sorted(map(int, pair))}
    assert client.post("/api/track", json=chosen).json() == {"ok": True, "added": 0, "offset": {"count": 2}}
    assert client.post("/api/track/bulk", json={**chosen, "direction": "target", "x": 5}).status_code == 422
    assert not client.get("/api/graph", params={"case_id": cid}).json()["edges"]


def test_a_pair_drawn_before_it_was_known_leaves_the_workbook_with_the_canvas(client, make_case):
    import io
    import openpyxl
    cid = make_case("先上图后冲正")
    _import(client, cid, "a.csv", _csv(HEAD, [*BEFORE, PAID]))
    ids = [row["id"] for row in db.q_raw("select id from flows where case_id=?", [int(cid)])]
    assert client.post("/api/track", json={"case_id": int(cid), "flow_ids": ids}).json()["added"] == 3

    def listed(sheet):
        book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": cid}).content))
        head, *rows = book[sheet].values
        return sorted(float(row[head.index("交易金额")]) for row in rows if row[head.index("交易金额")] is not None)

    assert listed("追踪流水") == [300.0, 500.0, 9000.0]
    _import(client, cid, "b.csv", _csv(HEAD, [BACK]))
    assert listed("追踪流水") == [500.0, 9000.0]


@pytest.mark.parametrize("third", ["account", "card"])
def test_two_exports_of_one_ledger_stay_one_where_a_later_file_takes_a_payment_back(client, make_case, third):
    """The payment stands in both exports, its reversal in a third file: both prints leave, and the rest counts once."""
    from datetime import timedelta
    from decimal import Decimal
    from test_cross_source_support import register
    from test_ledger_identity import ACCOUNT, CARD, _book, _busy
    from test_ledger_identity import _read as identities
    rows, seen = _busy(), {}
    last = rows[-1]
    paid = (last[0] + timedelta(hours=1), "6217000000000009", "借", Decimal("777.00"), last[4] - 777, "SYN-PAY")
    back = (paid[0] + timedelta(minutes=5), paid[1], "贷", paid[3], last[4], "SYN-BACK")
    after = [(paid[0] + timedelta(hours=n), "6217000000000017", "借", Decimal(n), last[4] - n * (n + 1) // 2, f"SYN-M{n}") for n in (1, 2, 3)]
    own = {"account": ("本方账号", ACCOUNT), "card": ("本方卡号", CARD)}
    for word in ("冲正", "转账"):
        cid = make_case(f"两份导出 {word}")
        for name, kind, held in (("a.csv", "account", [*rows, paid]), ("c.csv", "card", [*rows, paid]), ("later.csv", third, [back, *after])):
            _, blob = _book(name, *own[kind], held)
            head, *lines = blob.decode().splitlines()
            register(client, cid, (name, "\n".join([head + ",摘要", *(
                line + "," + (word if row is back else "转账") for line, row in zip(lines, held))]).encode()))
        joined, open_pairs, _ = identities(cid)
        funds = client.get(f"/api/v1/cases/{cid}/stats").json()
        seen[word] = funds["funds"]["count"]["upper"]
        assert len(joined) == 1 and not open_pairs, word
        pairs = db.q_raw("select paired from case_reversals where case_id=?", [int(cid)])
        assert [row["paired"] for row in pairs] == ([True] * 3 if word == "冲正" else [])
        assert not source_ledger.reversal_counts(int(cid))["possible_reversal"]
    assert (seen["转账"], seen["冲正"]) == (65, 63), seen


STATUS = [*HEAD, "是否成功"]


@pytest.mark.parametrize("failed", ["2", "失败"])
@pytest.mark.parametrize("why,number,balance,counted,paired", [
    ("its number is that of the row not successful", "SYN0000003", "", ["out 300.00"], 1),
    ("nothing tells which of the two", "SYN0000007", "", ["in 300.00", "out 300.00"], 0),
    ("the balance shows that money came back", "SYN0000007", "9500.00", [], 2),
])
def test_a_row_not_successful_is_asked_before_a_payment_that_went_through(client, make_case, failed, why, number, balance, counted, paired):
    done = "1" if failed == "2" else "成功"
    first = [[*_row("01-05 10:00:00", "出", "9.00", "", C, "转账", "SYN0000000"), done],
             [*_row("01-08 10:00:00", "出", "300.00", "9200.00" if balance else "", B, "转账", "SYN0000001"), done],
             [*_row("01-10 10:00:00", "出", "300.00", "9200.00" if balance else "", B, "转账", "SYN0000003"), failed]]
    second = [[*_row("01-10 10:06:00", "进", "300.00", balance, B, "冲正", number), done],
              [*_row("01-15 10:00:00", "进", "33.00", "", C, "转账", "SYN0000009"), done]]
    for order in itertools.permutations([("a.csv", first), ("b.csv", second)]):
        cid = make_case(f"未成功在前 {order[0][0]}")
        for name, rows in order:
            _import(client, cid, name, _csv(STATUS, rows))
        ways = sorted(("in" if payee == A else "out") + f" {amount}" for payer, payee, amount in _money_flows(client, cid) if B in (payer, payee))
        assert ways == counted, why
        rows = db.q_raw("select paired from case_reversals where case_id=?", [int(cid)])
        assert sum(row["paired"] for row in rows) == paired, why
        assert source_ledger.reversal_counts(int(cid))["possible_reversal"] == (0 if paired else 1), why


def test_the_reversal_of_a_row_not_successful_says_so_and_counts_again_without_it(client, make_case):
    cid = make_case("未成功的那份撤回")
    failed = [*_row("01-10 10:00:00", "出", "300.00", "", B, "转账", "SYN0000003"), "失败"]
    other = [*_row("01-05 10:00:00", "出", "9.00", "", C, "转账", "SYN0000000"), "成功"]
    _import(client, cid, "b.csv", _csv(STATUS, [[*_row("01-10 10:06:00", "进", "300.00", "", B, "冲正", "SYN0000003"), "成功"]]))
    _import(client, cid, "a.csv", _csv(STATUS, [other, failed]))
    [row] = db.q_raw("select flow_id,paired from case_reversals where case_id=?", [int(cid)])
    assert row["paired"] and "写明没有成功" in case_reversals.note(int(cid), row["flow_id"])
    assert len(_money_flows(client, cid)) == 1
    from app.services import imports
    batch = db.q_raw("""select distinct s.batch_id from flow_sources fs join flows s on s.case_id=fs.case_id and s.id=fs.flow_id
        join import_sources p on p.case_id=fs.case_id and p.source_id=fs.source_id where fs.case_id=? and p.filename='a.csv'""", [int(cid)])[0]["batch_id"]
    imports.withdraw_batch(int(cid), batch)
    assert _money_flows(client, cid) == [(B, A, "300.00")] and source_ledger.reversal_counts(int(cid))["possible_reversal"] == 1


@pytest.mark.parametrize("why,back,counted,dots", [
    ("the balance returns to what it was", _row("01-10 10:06:00", "进", "300.00", "18500.00", B, "冲账", "N4"), 0, 0),
    ("its number", _row("01-10 10:06:00", "进", "300.00", "", B, "冲账", "SYN0000300"), 0, 0),
    ("neither", _row("01-10 10:06:00", "进", "300.00", "", B, "冲账", "N4"), 2, 1),  # Counted, and never in silence (2027-01-02).
    ("the other party written otherwise", _row("01-10 10:06:00", "进", "300.00", "18500.00", C, "冲账", "N4"), 2, 1),
])
def test_an_offset_pairs_across_files_as_it_does_in_one(client, make_case, why, back, counted, dots):
    paid = [*PAID[:-1], "SYN0000300"]
    for files in ({"w": [*BEFORE, paid, back]}, {"a": [*BEFORE, paid], "b": [back]}, {"b": [back], "a": [*BEFORE, paid]}):
        cid = make_case(f"冲账 {'-'.join(files)}")
        _load(client, cid, **files)
        assert sum(flow[2] == "300.00" for flow in _money_flows(client, cid)) == counted, (why, *files)
        assert source_ledger.reversal_counts(int(cid))["possible_reversal"] == dots, (why, *files)
        if dots and len(files) == 2:
            [row] = db.q_raw("select flow_id from case_reversals where case_id=?", [int(cid)])
            assert "不能确定是否冲回《a.csv》" in case_reversals.note(int(cid), row["flow_id"])


@pytest.mark.parametrize("why,number,left,counted", [
    ("the balance returns to what it was", "N4", "18500.00", 0), ("its number", "SYN0000300", "", 0), ("neither", "N4", "", 2)])
@pytest.mark.parametrize("word", ["冲账", "冲正"])
def test_a_minus_beside_the_flag_of_the_payment_is_read_as_its_file_writes_it(client, make_case, word, why, number, left, counted):
    """出 -300.00 takes 出 300.00 back; alone in its file it may count as paid, which is not what it writes."""
    paid = [*PAID[:-1], "SYN0000300"]
    back = _row("01-10 10:06:00", "出", "-300.00", left, B, word, number)
    after = [_row("01-15 10:00:00", "出", "33.00", "", C, "转账", "N5"), _row("01-16 10:00:00", "出", "34.00", "", C, "转账", "N6")]
    seen = []
    for files in ({"w": [*BEFORE, paid, back, *after]}, {"a": [*BEFORE, paid], "b": [back, *after]}, {"b": [back, *after], "a": [*BEFORE, paid]}):
        cid = make_case(f"负号 {word} {'-'.join(files)}")
        _load(client, cid, **files)
        seen.append(sum(flow[2] == "300.00" for flow in _money_flows(client, cid)))
    assert len(set(seen)) == 1, why
    if word == "冲账" or left or number == paid[-1]:
        assert seen == [counted] * 3, why


@pytest.mark.parametrize("number", ["SYN0000003", "SYN0000007", ""])
def test_a_table_of_two_amount_columns_reads_a_reversal_beside_a_row_not_successful(client, make_case, number):
    head = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收入金额", "支出金额", "币种", "摘要", "交易流水号", "是否成功"]

    def row(time, way, amount, summary, number, done, other=B):
        return [f"2026-{time}", A, "甲", other, "乙", amount if way == "进" else "", amount if way == "出" else "", "CNY", summary, number, done]
    cid = make_case(f"分列 {number}")
    _import(client, cid, "w.csv", _csv(head, [
        row("01-05 10:00:00", "出", "9.00", "转账", "SYN0000000", "1", C), row("01-08 10:00:00", "出", "300.00", "转账", "SYN0000001", "1"),
        row("01-10 10:00:00", "出", "300.00", "转账", "SYN0000003", "2"), row("01-10 10:06:00", "进", "300.00", "冲正", number, "1")]))
    flows = _money_flows(client, cid)
    assert (A, B, "300.00") in flows and ((B, A, "300.00") in flows) == (number != "SYN0000003")


def test_a_placeholder_names_no_party_across_files_either(client, make_case):
    """Two rows that both write - or 无 are of parties nobody knows: three days apart they are no pair."""
    counts = []
    for files in ("w", "ab"):
        cid = make_case(f"占位对方 {files}")
        paid, back = _row("01-10 10:00:00", "出", "300.00", "", "-", "转账", "N3"), _row("01-13 10:06:00", "进", "300.00", "", "-", "冲正", "N4")
        paid[4] = back[4] = "无"
        rows = [_row("01-05 10:00:00", "出", "9.00", "", C, "转账", "N1"), paid], [back, _row("01-15 10:00:00", "出", "7.00", "", C, "转账", "N5")]
        _load(client, cid, **({"w": [*rows[0], *rows[1]]} if files == "w" else {"a": rows[0], "b": rows[1]}))
        counts.append(sum(flow[2] == "300.00" for flow in _money_flows(client, cid)))
    assert counts == [2, 2]


@pytest.mark.parametrize("parts", [1, 2])
@pytest.mark.parametrize("why,rows,left", [
    ("its number is another payment's", [("10:00:00", "出", "400.00", "SYN0000003", "成功"), ("10:01:00", "出", "300.00", "SYN0000001", "成功"),
                                         ("10:06:00", "进", "300.00", "SYN0000003", "成功")], 3),
    ("another payment waits", [("10:00:00", "出", "300.00", "SYN0000001", "成功"), ("10:01:00", "出", "300.00", "SYN0000003", "处理中"),
                               ("10:06:00", "进", "300.00", "SYN0000007", "成功")], 3),
    ("one waited before the payment", [("10:00:00", "出", "300.00", "SYN0000003", "处理中"), ("10:01:00", "出", "300.00", "SYN0000001", "成功"),
                                       ("10:06:00", "进", "300.00", "SYN0000007", "成功")], 3),
    ("its own number", [("10:00:00", "出", "300.00", "SYN0000003", "处理中"), ("10:01:00", "出", "300.00", "SYN0000001", "成功"),
                        ("10:06:00", "进", "300.00", "SYN0000001", "成功")], 1),
])
def test_a_reversal_that_may_be_of_another_row_waits_in_two_files_as_in_one(client, make_case, why, rows, left, parts):
    cid, head = make_case("跨文件待判"), [*HEAD, "交易状态"]
    table = [[*_row(f"01-10 {at}", way, amount, "", B, "冲正" if way == "进" else "转账", number), status] for at, way, amount, number, status in rows]
    for at, part in enumerate([table] if parts == 1 else [table[:2], table[2:]]):
        _import(client, cid, f"{at}.csv", _csv(head, part))
    assert len(_money_flows(client, cid)) == left, why
    assert left == 1 or source_ledger.reversal_counts(int(cid))["possible_reversal"] == 1, why


SAID = {  # What a second print writes five minutes later, and how many of the two rows count and are asked about.
    "冲正": (0, 0), "转账冲正": (0, 0), "冲正交易": (0, 0), "抹账": (0, 0),
    "": (2, 1), "冲正后重发": (2, 1), "冲正重发": (2, 1), "已冲正重汇": (2, 1), "冲正业务手续费": (2, 1), "冲销借款": (2, 1), "冲账": (2, 1)}


@pytest.mark.parametrize("order", ["ab", "ba"])
def test_only_a_row_that_says_the_reversal_alone_is_no_late_print(client, make_case, order):
    """A wording that also stands on payments keeps the question whether the two rows are one: no payment is taken back,
    and none counts twice, without a word of it. Each wording is an account of its own."""
    from app import account_identity
    cid, files, owns = make_case("只写冲正"), {"a": [], "b": []}, {}
    for turn, word in enumerate(SAID):
        own, number = f"6200990{turn * 7919 + 13:012}", f"3100202601031{turn * 7919 + 10081:08}"
        owns[own] = word
        files["a"] += [_row("01-02 09:00:00", "进", "1000.00", "1000.00", C, "", f"3100202601020{turn * 6007 + 321:08}", own),
                       _row("01-10 10:00:08", "出", "100.00", "0.00", B, "", number, own)]
        files["b"] += [_row("01-10 10:05:09", "出", "100.00", "0.00", B, word, number, own),
                       _row("01-12 11:00:00", "进", "30.00", "1030.00", C, "", f"3100202601041{turn * 5003 + 456:08}", own)]
    # Of a payment two days before and its 冲正, printed once more without the word, one number says that three rows are two.
    early = "6200990900000000013"
    files["a"] += [_row("01-08 10:00:08", "出", "100.00", "0.00", B, "", "310020260109900001234", early),
                   _row("01-10 10:05:09", "出", "100.00", "0.00", B, "", "310020260109900001234", early)]
    files["b"] += [_row("01-10 10:09:41", "出", "100.00", "0.00", B, "冲正", "310020260109900001234", early)]
    _load(client, cid, **{name: files[name] for name in order})
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    flows = _money_flows(client, cid)
    asked = {row["own"]: row["n"] for row in db.q_raw("""select f.self_account own,count(*) n from same_side_group_pairs p
        join flows f on f.case_id=p.case_id and f.id=p.left_id where p.case_id=? and p.judged is null group by 1""", [int(cid)])}
    seen = {word: (sum(flow[0] == own and flow[2] == "100.00" for flow in flows), asked.get(own, 0)) for own, word in owns.items()}
    assert seen == SAID
    assert asked.get(early) == 1


@pytest.mark.parametrize("order", ["ab", "ba"])
def test_of_two_originals_under_one_number_the_nearest_leaves(client, make_case, order):
    from app import account_identity
    cid, own, serial = make_case("Synthetic two originals"), "6200990900000000013", "310020260109900001234"
    files = {"a": [_row("01-08 10:00:08", "出", "100.00", "0.00", B, "", serial, own),
                   _row("01-10 10:05:09", "出", "100.00", "0.00", B, "", serial, own)],
             "b": [_row("01-10 10:09:41", "出", "100.00", "100.00", B, "冲正", serial, own)]}
    _load(client, cid, **{name: files[name] for name in order})
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and account_identity.unread(int(cid)) is None
    # Both bear the number the return repeats, and its balance says that the money came back: the nearest of them (ruling of
    # 2027-01-02, F19). Before it, all three counted.
    left = db.q_raw("select trade_time from effective_flows where case_id=? and amount=100", [cid])
    assert [str(row["trade_time"])[:10] for row in left] == ["2026-01-08"]
