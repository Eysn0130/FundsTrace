"""The decision table of ``docs/money-contract.md`` (posting-identity-v18): when two rows of one own account are one payment.

Every situation holds accounts and a day of its own, so one case reads them all. Each way of handing the files in, and
every order of them, has to count the same payments and ask the same questions. All rows are synthetic.
"""
from collections import defaultdict
from datetime import date, timedelta
from io import BytesIO
from itertools import permutations
from zipfile import ZipFile

import openpyxl
import pytest

from app import db
from test_automatic_table_import import preview
from test_card_ledger_direction import _csv, _import
from test_folder_evidence import complete
from test_mirror_pending_groups import export_import
from test_posting_prints import load
from test_same_side_pending import _upload, _withdraw

HEAD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "交易流水号", "币种", "摘要", "交易网点名称"]
PAID, CARD = "本笔支付唯一编号", "本方卡号"
OWN, OTHER, THIRD, OWN_CARD = "62220000111{:05d}", "62220000333{:05d}", "62227777777{:05d}", "62228888555{:05d}"


def row(at="10:00:00", amount="100.00", balance="900.00", number="1", side="出", other=(OTHER, "合成乙"), own=OWN, holder="合成甲",
        note="", branch="", paid="", card=""):
    return {"at": at, "amount": amount, "balance": balance, "number": number, "side": side, "other": other, "own": own,
            "holder": holder, "note": note, "branch": branch, "paid": paid, "card": card}


def but(entry, **changes):
    return {**entry, **changes}


PAY, BACK, NEXT = row(), row(balance="1000.00", side="进"), row("10:00:30", "50.00", "850.00", "2")
BEFORE = row("09:59:00", "7.00", "1000.00", "0")
NAMELESS, STRANGER = {"other": ("", "")}, {"other": (THIRD, "合成丁")}
OTHER_9 = row("11:00:00", "7.00", "893.00", "9")
BARE = but(PAY, number="", balance="")
LONG = "货" * 70, "款" * 70
# What a bank prints in a number's cell without a digit is no number (ruling of 2026-12-25).
WORD, OTHER_WORD = "网上银行", "柜面"


def unnumbered(entry):
    return but(entry, number="")


def dated(*entries):
    return [but(entry, at="") for entry in entries]


NUMBERED = [but(BEFORE, paid="0"), but(PAY, paid="1"), but(BACK, paid="2"), but(PAY, paid="3"), but(NEXT, paid="4")]
TABLE = {
    # Row of the table and what is special: (files, payments, questions), and the last two where sheets of one workbook differ.
    "1 two numbers": ([[PAY, NEXT], [but(PAY, number="7")]], 3, 1),
    "1 two balances": ([[unnumbered(PAY)], [but(PAY, number="", balance="800.00")]], 2, 0),
    "1 two holders under one card": ([[but(PAY, card=OWN_CARD), but(NEXT, card=OWN_CARD)], [but(PAY, own=OWN_CARD, holder="合成丙")]], 3, 1),
    "2 number and balance": ([[but(PAY, note="货款", branch="一支行")], [but(PAY, note="往来", branch="二支行", **STRANGER)]], 1, 0),
    "2 paid, returned and paid again": ([NUMBERED, [but(PAY, paid="3")]], 5, 0),
    "2 the first of the two": ([NUMBERED, [but(PAY, paid="1")]], 5, 0),
    "2 the balance moved twice": ([[but(BEFORE, balance="1100.00"), but(PAY, paid="1"), but(PAY, paid="2"), NEXT], [but(PAY, paid="2")]], 4, 0),
    "2 a return in the other file only": ([[PAY, PAY], [PAY, BACK]], 2, 0),
    "2 between three files": ([[but(PAY, number="1")], [unnumbered(PAY)], [but(PAY, number="9")]], 2, 1),
    "2 between three files, two balances": ([[but(PAY, balance="")], [PAY], [but(PAY, balance="800.00")]], 2, 0),
    "2 a number column one file leaves blank": ([[but(PAY, paid="1"), but(NEXT, paid="2")], [PAY, NEXT]], 2, 0),
    "2 two payments, a return and a blank": ([[PAY, BACK], [but(PAY, paid="1", note="货款"), BACK], [but(PAY, paid="2", note="往来"), BACK]], 3, 1),
    "2 another payment number in the other file": ([[but(PAY, paid="1"), but(NEXT, paid="3")], [but(PAY, paid="2"), but(NEXT, paid="3")]], 3, 1),
    "3 a number column one file leaves blank": ([[but(PAY, paid="1", balance="")], [but(PAY, balance="")]], 1, 0),
    "2 the return in a file of its own": ([[but(PAY, paid="1")], [but(PAY, paid="2")], [BACK]], 3, 1),
    "2 three files, two counterparties": ([[but(PAY, **STRANGER)], [PAY], [but(PAY, balance="")]], 1, 0),
    "2 three names, two counterparties": ([[but(PAY, other=("", "合成丁"))], [but(PAY, other=("", "合成乙"))], [but(unnumbered(PAY), other=("", "合成乙"))]], 1, 0),
    "2 two numbers, each beside another payment": ([[PAY, but(PAY, number="9")], [but(PAY, **NAMELESS), row("11:00:00", "7.00", "893.00")],
                                                    [but(PAY, number="9", **NAMELESS)]], 3, 0),
    "2 two numbers and three summaries": ([[but(PAY, note="甲"), but(PAY, number="9", note="乙")], [PAY, row("11:00:00", "7.00", "893.00")],
                                           [but(PAY, number="9", note="丙")]], 3, 0),
    "4 a balance that a further file never moves": ([[PAY], [unnumbered(PAY)], [row("11:00:00", "7.00", "900.00", "5")]], 3, 1),
    "4 the day alone, the return in a file of its own": ([dated(PAY), dated(unnumbered(PAY)), dated(unnumbered(BACK), NEXT)], 4, 1),
    "4 a repeated number without a balance": ([[but(PAY, number="9"), OTHER_9], [but(PAY, balance="")]], 3, 1),
    "4 a number of its return too": ([[PAY, BACK], [but(PAY, number="2", balance="")]], 3, 1),
    "4 a repeated number, no counterparty": ([[but(PAY, number="9"), OTHER_9], [but(PAY, balance="", **NAMELESS)]], 3, 1),
    "4 a repeated number and two files": ([[PAY, BACK], [but(PAY, **NAMELESS), BACK], [but(PAY, number="2", balance="")]], 3, 1),
    "3 a number without a balance": ([[PAY, NEXT], [but(PAY, balance="")]], 2, 0),
    "4 a balance without a number": ([[PAY, NEXT], [unnumbered(PAY), unnumbered(NEXT)]], 2, 0),
    "4 an account written in groups": ([[PAY, NEXT], [but(PAY, number="", own="groups")]], 2, 0),
    "4 the card of the account": ([[but(PAY, card=OWN_CARD), but(NEXT, card=OWN_CARD)], [but(PAY, number="", own=OWN_CARD)]], 2, 0),
    "4 zero": ([[row("09:00:00", balance="100.00", side="进", number="5"), row(balance="0.00")], [row(balance="0.00", number="")]], 3, 1),
    "4 a balance that never moves": ([[PAY, but(NEXT, balance="900.00")], [unnumbered(PAY)]], 3, 1),
    "4 one number beside two payments": ([[but(PAY, number="9"), OTHER_9],
                                          [but(PAY, number="1"), row("11:00:00", "7.00", "893.00", "2")]], 4, 2),
    "4 between three files": ([[unnumbered(PAY)], [but(PAY, number="", **NAMELESS)], [but(PAY, number="", **STRANGER)]], 2, 1),
    "4 a repeated number between three files": ([[but(PAY, number="9"), OTHER_9], [but(PAY, number="1")], [but(PAY, number="2")]], 4, 3),
    "4 a repeated number and a blank": ([[but(PAY, number="9"), OTHER_9], [unnumbered(PAY)], [but(PAY, number="2")]], 3, 1),
    "4 a number column one file leaves blank": ([[but(PAY, number="", paid="1")], [unnumbered(PAY)]], 1, 0),
    "4 the day alone": ([dated(PAY, NEXT), dated(unnumbered(PAY), unnumbered(NEXT))], 2, 0),
    "4 the day alone, returned within it": ([dated(BEFORE, PAY), dated(*map(unnumbered, (BACK, PAY, NEXT)))], 5, 1),
    "4 the day alone, returned in parts": ([dated(BEFORE, PAY), dated(*map(unnumbered, (
        but(BACK, amount="60.00", balance="960.00"), but(BACK, amount="40.00"), PAY, NEXT)))], 6, 1),
    "4 the day alone, paid twice, two numbers": ([dated(BEFORE, PAY, BACK, but(PAY, number="3"), NEXT), dated(unnumbered(PAY))], 5, 0),
    "4 the day alone, paid twice, no number": ([dated(*map(unnumbered, (BEFORE, PAY, BACK, PAY, NEXT))), dated(unnumbered(PAY))], 5, 1, 5, 2),
    "4 the day alone, paid twice in both": ([dated(*map(unnumbered, (BEFORE, PAY, BACK, PAY, NEXT)))] * 2, 5, 1, 10, 9),
    "4 the day alone, paid twice in both, two numbers": ([dated(BEFORE, PAY, BACK, but(PAY, number="3"), NEXT),
                                                          dated(*map(unnumbered, (BEFORE, PAY, BACK, PAY, NEXT)))], 5, 0, 10, 8),
    "5 alike with a balance": ([[*map(unnumbered, (BEFORE, PAY, PAY, NEXT))]], 3, 0),
    "5 alike, the day alone": ([dated(*map(unnumbered, (BEFORE, PAY, PAY, NEXT)))], 4, 1),
    "6 alike without a balance": ([[BARE, BARE]], 2, 1),
    "6 alike without a balance, the day alone": ([dated(BARE, BARE)], 2, 1),
    "7 nothing written differs": ([[BARE], [BARE]], 1, 0, 2, 1),
    "7 the day alone, returned within it": ([dated(unnumbered(PAY)), dated(*map(unnumbered, (BACK, PAY, NEXT)))], 3, 0, 4, 1),
    # A print that names nobody, or masks the name, speaks neither for nor against the two named parties: they stay asked about
    # (ruling of 2026-12-30, 5988567ce).
    "7 a masked name": ([[but(BARE, other=("", name))] for name in ("合*", "合成乙", "合某丙")], 2, 1, 3, 3),
    "7 the fuller file": ([[BARE, BARE], [BARE]], 2, 1, 3, 3),
    "7 between three files": ([[BARE], [but(BARE, **NAMELESS)], [but(BARE, **STRANGER)]], 2, 1, 3, 3),
    "9 two summaries": ([[but(BARE, note="货款")], [but(BARE, note="转账")]], 2, 1),
    "9 between three files": ([[but(BARE, note="货款")], [BARE], [but(BARE, note="转账")]], 2, 1, 3, 3),
    "9 a shorter summary": ([[but(BARE, note=note)] for note in ("货款", "货款；二", "货款；三")], 2, 1, 3, 3),
    "9 two long summaries": ([[but(BARE, note=LONG[0])], [BARE], [but(BARE, note=LONG[1])]], 2, 1, 3, 3),
    "a word for a number: two payments of one second": ([[but(PAY, number=WORD), but(PAY, number=WORD, balance="800.00")]], 2, 0),
    "a word for a number: alike without a balance": ([[but(BARE, number=WORD), but(BARE, number=WORD)]], 2, 1),
    "a word for a number: paid and returned": ([[but(PAY, number=WORD), but(BACK, number=WORD)], [but(PAY, number=WORD)]], 2, 0),
    "a word for a number: a copy": ([[but(PAY, number=WORD), but(NEXT, number=WORD)], [but(PAY, number=WORD)]], 2, 0),
    "a word for a number: another word": ([[but(PAY, number=WORD)], [but(PAY, number=OTHER_WORD)]], 1, 0),
    "a word for a number: beside a real one": ([[PAY, NEXT], [but(PAY, number=WORD)]], 2, 0),
    "a word for a number: beside a real one, no balance": ([[PAY], [but(PAY, number=WORD, balance="")]], 2, 1),
    "a word for a number: in a column no field reads": ([[but(PAY, paid=WORD)], [but(PAY, paid=OTHER_WORD)]], 1, 0),
    "4 the card of the account, three files": ([[but(PAY, card=OWN_CARD), but(NEXT, card=OWN_CARD)], [but(PAY, number="", own=OWN_CARD)],
                                                [but(PAY, number="", own=OWN_CARD, **NAMELESS)]], 2, 0),
    "4 a balance names one of two counterparties": ([[but(PAY, **NAMELESS)], [unnumbered(PAY), NEXT], [but(PAY, **STRANGER)]], 3, 1),
    "4 two halves and a balance that never moves": ([[but(PAY, balance="")], [unnumbered(PAY)], [PAY, row("11:00:00", "7.00", "900.00", "5")]], 3, 1),
    "9 three summaries and a balance of zero": ([[but(BARE, balance="0.00", note=note)] for note in ("", "往来", "货款")], 2, 1, 3, 3),
    "9 two summaries and a balance that never moves": ([[unnumbered(PAY)], [but(PAY, number="", note="往来"), row("11:00:00", "7.00", "900.00", "5")],
                                                        [but(PAY, number="", note="货款")]], 3, 1, 4, 3),
    "10 one row states neither": ([[PAY], [BARE]], 2, 1),
    "10 a number and a balance": ([[unnumbered(PAY)], [but(PAY, balance="")]], 2, 1),
}


def _account(form, place):
    if form == "groups":
        written = OWN.format(10007 + place * 3)
        return " ".join(written[at:at + 4] for at in range(0, 16, 4))
    return form.format(10007 + place * 3) if form else ""


def _cells(entry, place, extra):
    day = date(2026, 1, 2) + timedelta(days=place)
    # A word is written as it is: every row of a table may carry the same one.
    number = f"SYN{100 + place}{entry['number']}" if entry["number"].isdigit() else entry["number"]
    cells = [f"{day} {entry['at']}".strip(), _account(entry["own"], place), entry["holder"], _account(entry["other"][0], place), entry["other"][1],
             entry["side"], entry["amount"], entry["balance"], number, "CNY", entry["note"], entry["branch"]]
    return cells + [f"PAY{100 + place}{entry['paid']}" if entry["paid"].isdigit() else entry["paid"], _account(entry["card"], place)][:2 if extra else 0]


def _files(names):
    """``[(name, table)]``: the first files of all situations are one table, and so on."""
    extra = any(entry["paid"] or entry["card"] for name in names for file in TABLE[name][0] for entry in file)
    count = max(len(TABLE[name][0]) for name in names)
    return [(f"SYN-{at}.csv", ([*HEAD, *([PAID, CARD] if extra else [])], [
        _cells(entry, place, extra) for place, name in enumerate(names) if at < len(TABLE[name][0]) for entry in TABLE[name][0][at]]))
        for at in range(count)]


def _hand_in(client, case, carrier, files):
    if carrier == "files":
        for name, table in files:
            _import(client, case, name, _csv(*table))
        return
    if carrier == "one, then a zip":
        _hand_in(client, case, "files", files[:1])
        carrier, files = "zip", files[1:]
    held = BytesIO()
    if carrier == "zip":
        with ZipFile(held, "w") as archive:
            for name, table in files:
                archive.writestr(name, _csv(*table))
        view = preview(client, case, held.getvalue(), "SYN.zip")
    elif carrier == "folder":
        answer = client.post(f"/api/v1/cases/{case}/imports/directory/preview", files=[
            ("files", (f"SYN/{place}-{name}", _csv(*table), "text/csv")) for place, (name, table) in enumerate(files)])
        assert answer.status_code == 200, answer.text
        view = answer.json()
    else:
        book = openpyxl.Workbook()
        book.remove(book.active)
        for name, (head, rows) in files:
            sheet = book.create_sheet(name.removesuffix(".csv"))
            for cells in (head, *rows):
                sheet.append([cell or None for cell in cells])
        book.save(held)
        view = preview(client, case, held.getvalue(), "SYN.xlsx")
    assert complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))["stage"] == "done"


def _state(case, names):
    """``{name: (payments, questions, rows held)}``, each situation by its day."""
    found = defaultdict(lambda: [0, 0, 0])
    counted = f"""select trade_time moment,0 kind from flows where case_id=? and id in (select id from {db.case_source_flows(case)} where case_id=?)
        and id not in (select flow_id from same_side_folds where case_id=? and flow_id<>kept_id)"""
    asked = """select f.trade_time,1 from same_side_group_pairs p join flows f on f.id=p.left_id where p.case_id=? and p.judged is null"""
    for entry in db.q_raw(f"{counted} union all {asked}", [case] * 4):
        found[(entry["moment"].date() - date(2026, 1, 2)).days][entry["kind"]] += 1
    held = db.q_raw("select count(*) n from import_records where case_id=? and disposition='unresolved'", [case])[0]["n"]
    assert held == 0
    return {name: tuple(found[place][:2]) for place, name in enumerate(names)}


def _expected(names, carrier):
    return {name: tuple(TABLE[name][-2:] if carrier == "workbook" else TABLE[name][1:3]) for name in names}


PLAIN = [name for name, (files, *_) in TABLE.items() if len(files) < 3]
THREE = [name for name in TABLE if name not in PLAIN]


@pytest.mark.parametrize("names,order,carrier", [
    *((PLAIN, order, carrier) for order in permutations(range(2)) for carrier in ("files", "zip", "folder", "workbook")),
    *((THREE, order, carrier) for order in permutations(range(3)) for carrier in ("files", "zip", "one, then a zip", "workbook"))],
    ids=lambda value: "".join(map(str, value)) if isinstance(value, tuple) else value if isinstance(value, str) else f"{len(value)} situations")
def test_every_carrier_and_order_answers_by_the_table(client, make_case, names, order, carrier):
    case, files = make_case(f"SYN table {carrier}"), _files(names)
    _hand_in(client, case, carrier, [files[at] for at in order])
    found, wanted = _state(case, names), _expected(names, carrier)
    assert {name: found[name] for name in names if found[name] != wanted[name]} == {}


@pytest.mark.parametrize("names", [PLAIN, THREE], ids=["two files", "three files"])
def test_the_same_files_again_change_nothing(client, make_case, names):
    case, files = make_case("SYN again"), _files(names)
    _hand_in(client, case, "files", files)
    first = _state(case, names)
    _hand_in(client, case, "zip", files)
    assert _state(case, names) == first == _expected(names, "zip")


def test_a_return_beside_rows_that_name_a_counterparty_or_none_reads_beside_other_repeats(client, make_case):
    # The rows of a payment and its return under one number are no rows the overlap check reads by itself.
    names = ["a payment, its return and another counterparty", "two rows alike"]
    TABLE_HERE = {names[0]: ([[but(PAY, **NAMELESS), PAY, BACK]],), names[1]: ([[BARE, BARE]],)}
    case = make_case("SYN beside")
    TABLE.update(TABLE_HERE)
    try:
        _hand_in(client, case, "files", _files(names))
    finally:
        for name in names:
            del TABLE[name]
    assert _state(case, names)[names[0]][0] == 3


# What a balance alone joins is read from what the case holds now: the last file of each shows that it proved nothing.
LATE = ["4 a balance that a further file never moves", "4 the day alone, the return in a file of its own", "2 between three files"]


@pytest.mark.parametrize("order", permutations(range(3)), ids=lambda order: "".join(map(str, order)))
def test_a_file_that_takes_a_balance_back_is_withdrawn_and_packed(client, make_case, order):
    case, files = make_case("SYN late"), _files(LATE)
    uploads = {at: _upload(client, case, files[at][0], _csv(*files[at][1])) for at in order}
    whole = _state(case, LATE)
    assert whole == _expected(LATE, "files")
    _, restored = export_import(client, case)
    assert _state(restored, LATE) == whole
    _withdraw(client, case, uploads[2])
    # The payment alone in each: one, told by its balance, and nothing is asked.
    assert _state(case, LATE) == dict.fromkeys(LATE, (1, 0))
    _, restored = export_import(client, case)
    _import(client, restored, files[2][0], _csv(*files[2][1]))
    assert _state(restored, LATE) == whole


@pytest.mark.parametrize("dated_only", [True, False], ids=["the day alone", "a balance that never moves"])
def test_an_original_read_again_with_a_further_column_is_the_same_rows(client, make_case, dated_only):
    head = [*HEAD[:8], "核心记账号", *HEAD[9:]]
    entries = dated(PAY, BACK, NEXT) if dated_only else [PAY, but(NEXT, balance="900.00")]
    case, blob = make_case("SYN read again"), _csv(head, [_cells(entry, 0, False) for entry in entries])
    load(client, case, ("SYN.csv", blob))
    before = _state(case, LATE[:1])
    load(client, case, ("SYN-again.csv", blob), {"trade_no": "核心记账号"})
    assert _state(case, LATE[:1]) == before
