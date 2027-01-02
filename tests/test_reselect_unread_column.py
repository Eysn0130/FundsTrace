"""The user names a column no rule reads: a CSV takes the choice as a workbook does, and every row shows it."""
import csv
import io
import time
from decimal import Decimal

import openpyxl
import pytest

OWN, CARD = "6200990000000000001", "6217000000000000019"
OTHERS = [f"60009900000000000{number}" for number in range(11, 20)]
UNREAD = "对方资金账号"


def table(headings, count, **columns):
    """``count`` rows on one day, each cell from ``columns`` (a value, or a function of the row's number)."""
    cells = {"账号": OWN, "本方账号": OWN, "卡号": CARD, "交易时间": lambda n: f"2024-03-05 {9 + n // 3600:02d}:{n // 60 % 60:02d}:{n % 60:02d}",
             "交易金额": lambda n: f"{n + 1}.25", "借贷标志": "借", "收付标志": "付", "余额": "", "对方户名": "虚构对方",
             UNREAD: lambda n: OTHERS[n % 9], **columns}
    return [headings, *([cell(n) if callable(cell := cells[heading]) else cell for heading in headings] for n in range(count))]


def as_csv(rows):
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return "a.csv", out.getvalue().encode("utf-8-sig")


def as_xlsx(rows):
    book, out = openpyxl.Workbook(), io.BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(out)
    return "a.xlsx", out.getvalue()


def upload(client, case, file):
    answer = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": file}, data={"mode": "B"})
    assert answer.status_code == 200, answer.text
    return answer.json()


def remap(client, case, view, mapping):
    """The dialog's next preview: the whole mapping, on the revision of the last one."""
    return client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview", json={
        "mode": view["mode"], "mapping": mapping, "ready_revision": view["ready_evidence"]["revision"]})


def choose(client, case, view, **fields):
    return remap(client, case, view, {**view["mapping"], **fields})


def commit(client, case, view):
    answer = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit", json={
        "mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [], "ready_revision": view["ready_evidence"]["revision"]})
    assert answer.status_code == 200, answer.text
    limit = time.monotonic() + 90
    while (item := client.get(f"/api/v1/cases/{case}/imports").json()["items"][0])["stage"] not in ("done", "error") and time.monotonic() < limit:
        time.sleep(.05)
    assert item["stage"] == "done", item


def booked(client, case):
    """{amount: (payer account, payee account, payee name)} of every payment the case holds."""
    found, page = {}, 1
    while True:
        answer = client.get(f"/api/v1/cases/{case}/flows", params={"page": page, "page_size": 200})
        assert answer.status_code == 200, answer.text
        for flow in answer.json()["items"]:
            assert flow["amount"] not in found
            found[flow["amount"]] = (flow["payer_account"], flow["payee_account"], flow["payee_name"])
        if len(found) >= answer.json()["total"]:
            return found
        page += 1


FORMS = {
    "account": ["账号", "交易时间", "交易金额", "借贷标志", UNREAD],
    "account, blank balance, name": ["本方账号", "交易时间", "交易金额", "收付标志", "余额", "对方户名", UNREAD],
    "account, name": ["账号", "交易时间", "交易金额", "借贷标志", "对方户名", UNREAD],
    "card": ["卡号", "交易时间", "交易金额", "借贷标志", UNREAD],
    "account, card": ["账号", "卡号", "交易时间", "交易金额", "借贷标志", UNREAD],
}


@pytest.mark.parametrize("form,write,count", [
    *((form, as_csv, 50) for form in FORMS), ("account", as_xlsx, 50), ("account, card", as_xlsx, 50), ("account, name", as_csv, 1000)])
def test_the_user_names_the_unread_account_column(client, make_case, form, write, count):
    headings = FORMS[form]
    rows = table(headings, count)
    case = make_case("SYN reselect")
    view = upload(client, case, write(rows))
    assert view["mapping"].get("counter_account") is None
    answer = choose(client, case, view, counter_account=UNREAD)
    assert answer.status_code == 200, answer.text
    again = answer.json()
    assert again["mapping"]["counter_account"] == UNREAD and again["table_summary"]["accepted"] == count
    assert [row["payee_account"] for row in again["preview"]] == [OTHERS[n % 9] for n in range(len(again["preview"]))]
    commit(client, case, again)
    cell = {heading: number for number, heading in enumerate(headings)}
    own = cell.get("账号", cell.get("本方账号", cell.get("卡号")))
    wanted = {str(Decimal(row[cell["交易金额"]])): (row[own], row[cell[UNREAD]], row[cell["对方户名"]] if "对方户名" in cell else "")
              for row in rows[1:]}
    assert booked(client, case) == wanted


def ends(view):
    return [(row["payer_account"], row["payee_account"], row["payee_name"]) for row in view["preview"]]


BASE = ["账号", "交易时间", "交易金额", "借贷标志"]


@pytest.mark.parametrize("headings,cells,choice,wanted", [
    # A number and a name in one cell: the account is the number and the name the name.
    ([*BASE, UNREAD], {UNREAD: lambda n: f"虚构甲 {OTHERS[n]}"}, {"counter_account": UNREAD, "counter_name": UNREAD}, lambda n: (OWN, OTHERS[n], "虚构甲")),
    ([*BASE, UNREAD], {UNREAD: lambda n: f"虚构甲 {OTHERS[n]}"}, {"counter_name": UNREAD, "counter_account": UNREAD}, lambda n: (OWN, OTHERS[n], "虚构甲")),
    ([*BASE, "对方"], {"对方": lambda n: f"{OTHERS[n]}（虚构甲）"}, {"counter_account": "对方"}, lambda n: (OWN, OTHERS[n], "虚构甲")),
    ([*BASE, UNREAD], {UNREAD: lambda n: f"虚构甲 {OTHERS[n]}" if n else "6000****0011虚构"}, {"counter_account": UNREAD},
     lambda n: (OWN, f"虚构甲 {OTHERS[n]}" if n else "6000****0011虚构", "")),
    ([*BASE, UNREAD], {UNREAD: lambda n: f"虚构甲 {OTHERS[n]}"}, {"counter_account": UNREAD}, lambda n: (OWN, OTHERS[n], "")),
    ([*BASE, UNREAD], {UNREAD: "虚构甲"}, {"counter_name": UNREAD}, lambda n: (OWN, "", "虚构甲")),
    # Named only as the name, the cell stays whole: its number is read nowhere else.
    ([*BASE, UNREAD], {UNREAD: lambda n: "虚构加油站" if n else f"虚构加油站 {OTHERS[n]}"}, {"counter_name": UNREAD},
     lambda n: (OWN, "", "虚构加油站" if n else f"虚构加油站 {OTHERS[n]}")),
    ([*BASE, UNREAD], {}, {"counter_card": UNREAD}, lambda n: (OWN, OTHERS[n], "")),
    ([*BASE, "对方单位卡号", UNREAD], {"对方单位卡号": CARD}, {"counter_account": UNREAD, "counter_card": "对方单位卡号"},
     lambda n: (OWN, OTHERS[n], "")),
    # A column a rule reads as the same says the same or nothing: each fills the other.
    ([*BASE, "对方账号", UNREAD], {"对方账号": lambda n: "-" if n % 2 else ""}, {"counter_account": UNREAD}, lambda n: (OWN, OTHERS[n], "")),
    ([*BASE, "对方账号", UNREAD], {"对方账号": lambda n: OTHERS[n], UNREAD: lambda n: "" if n % 2 else OTHERS[n]},
     {"counter_account": UNREAD}, lambda n: (OWN, OTHERS[n], "")),
])
def test_what_the_user_names_is_read_on_every_row(client, make_case, headings, cells, choice, wanted):
    case = make_case("SYN reselect")
    view = upload(client, case, as_csv(table(headings, 6, **cells)))
    answer = choose(client, case, view, **choice)
    assert answer.status_code == 200, answer.text
    again = answer.json()
    assert {field: again["mapping"].get(field) for field in choice} == choice
    assert ends(again) == [wanted(n) for n in range(6)]
    # The choice can be taken back.
    undone = remap(client, case, again, view["mapping"])
    assert undone.status_code == 200 and ends(undone.json()) == ends(view)


@pytest.mark.parametrize("headings,cells,choice", [
    ([*BASE, "对方账号", UNREAD], {"对方账号": lambda n: "6000990000000000099" if n == 2 else ""}, {"counter_account": UNREAD}),
    ([*BASE, "对方账号", UNREAD], {"对方账号": lambda n: OTHERS[n]}, {"self_account": UNREAD}),
    ([*BASE, "对方账号", UNREAD], {"对方账号": lambda n: OTHERS[n]}, {"counter_card": "对方账号"}),
    ([*BASE, "对方查询账号"], {"对方查询账号": lambda n: OTHERS[n]}, {"counter_account": "对方查询账号"}),
    ([*BASE, UNREAD], {}, {"counter_account": "交易金额"}),
    ([*BASE, UNREAD], {}, {"counter_account": "账号"}),
])
def test_a_column_a_rule_reads_keeps_what_it_says(client, make_case, headings, cells, choice):
    case = make_case("SYN reselect")
    view = upload(client, case, as_csv(table(headings, 6, **cells)))
    answer = choose(client, case, view, **choice)
    assert answer.status_code == 400 and "不能改作其他端点" in answer.text
