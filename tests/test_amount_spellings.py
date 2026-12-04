"""Ordinary amount spellings are read as written, through the public import flow.

Maintainer list F8 (2026-12-04): a full-width number or sign, a 元/RMB/CNY/¥
mark around the number, a trailing minus and space thousands separators are
normal spellings, and 金额（RMB）/金额（人民币） declares the amount column CNY.
A space grouping that is not a thousands grouping, a foreign mark and an RMB
mark contradicting the row's currency stay pending. Every expected amount is
written out independently below.
"""
import json
import time

import pytest

from app import db, table_import

HEAD = "交易流水号,交易时间,付款账号,收款账号,交易金额"


def _case(client, name):
    response = client.post("/api/v1/cases", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _preview(client, cid, text, name="spellings.csv"):
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (name, text.encode())})
    assert response.status_code == 200, response.text
    return response.json()


def _commit(client, cid, view):
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    assert client.post(base + "/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    return job


def _flows(client, cid):
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]
    return {item["trade_no"]: item for item in items}


def _totals(client, cid):
    return {item["currency"]: item["amount"] for item in client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"]}


# (cell as written, amount booked) for a table without a currency column.
SPELLINGS = [
    ("100.00元", "100.00"),
    ("100.00 元", "100.00"),
    ("RMB100.00", "100.00"),
    ("rmb 7.10", "7.10"),
    ("CNY2.30", "2.30"),
    ("8.40RMB", "8.40"),
    ("9.50 CNY", "9.50"),
    ("￥3.20", "3.20"),
    ("１００．００", "100.00"),
    ("１，２３４．５６", "1234.56"),
    ("1 000.00", "1000.00"),
    ("12 345 678.90", "12345678.90"),
    ("　6.60　", "6.60"),
]


def test_each_ordinary_amount_spelling_is_accepted_to_the_cent(client):
    cid = _case(client, "Synthetic amount spellings")
    rows = [f"SYN-{n:02d},2026-01-02 10:00:{n:02d},SYN-PAYER,SYN-PAYEE,\"{cell}\"" for n, (cell, _) in enumerate(SPELLINGS)]
    view = _preview(client, cid, "\n".join([HEAD, *rows]) + "\n")
    assert view["stats"]["accepted"] == len(SPELLINGS), view["stats"]
    assert view["stats"]["reason_counts"] == {"transaction_valid": len(SPELLINGS)}
    # 100+100+100+7.10+2.30+8.40+9.50+3.20+100+1234.56+1000+12345678.90+6.60
    assert view["stats"]["currency_totals"] == {"CNY": "12348350.56"}
    assert _commit(client, cid, view)["stage"] == "done"
    flows = _flows(client, cid)
    assert {trade_no: (flow["amount"], flow["currency"]) for trade_no, flow in flows.items()} == {
        f"SYN-{n:02d}": (amount, "CNY") for n, (_, amount) in enumerate(SPELLINGS)}
    assert _totals(client, cid) == {"CNY": "12348350.56"}


# A negative in a signed column is a payment out of the own account: each
# spelling of the minus reads like the ASCII one.
NEGATIVES = ["-25.00", "－25.00", "25.00-", "（25.00）", "(25.00)", "−25.00", "25.00元-", "-RMB25.00"]


def test_full_width_bracketed_and_trailing_minus_read_like_the_ascii_minus(client):
    cid = _case(client, "Synthetic negative spellings")
    rows = [f"SYN-N{n},2026-01-03 10:00:0{n},SYN-OWN,SYN-OTHER,\"{cell}\"" for n, cell in enumerate(NEGATIVES)]
    text = "\n".join(["交易流水号,交易时间,本方账号,对方账号,带符号金额", *rows]) + "\n"
    view = _preview(client, cid, text)
    assert view["stats"]["reason_counts"] == {"transaction_valid": len(NEGATIVES)}, view["stats"]
    assert view["stats"]["currency_totals"] == {"CNY": "200.00"}
    assert _commit(client, cid, view)["stage"] == "done"
    flows = _flows(client, cid)
    assert {(flow["amount"], flow["payer_account"], flow["payee_account"]) for flow in flows.values()} == {
        ("25.00", "SYN-OWN", "SYN-OTHER")}
    assert len(flows) == len(NEGATIVES)


@pytest.mark.parametrize("heading", ["金额（RMB）", "金额(rmb)", "交易金额（人民币）", "金额（CNY）"])
def test_a_cny_annotation_in_the_amount_heading_declares_the_column(client, heading):
    cid = _case(client, f"Synthetic heading {heading}")
    view = _preview(client, cid, f"交易时间,付款账号,收款账号,{heading}\n2026-01-02 10:00:00,SYN-A,SYN-B,12.34\n")
    assert view["mapping"]["amount"] == heading
    assert view["stats"]["reason_counts"] == {"transaction_valid": 1}, view["stats"]
    assert view["stats"]["currency_totals"] == {"CNY": "12.34"}
    # The declaration is a currency statement: a USD row contradicts it.
    other = _preview(client, cid, f"交易时间,付款账号,收款账号,{heading},币种\n2026-01-02 10:00:00,SYN-A,SYN-B,12.34,USD\n",
                     name="usd.csv")
    assert other["stats"]["reason_counts"] == {"currency_unit_conflict": 1}


# Counter-examples: no thousands grouping, a foreign mark, two signs, a
# misplaced mark or minus. They stay pending as unreadable amounts.
UNREADABLE = ["1 00.00", "1 0000.00", "10 00", "12.34 USD", "100.00美元", "--100.00", "-100.00-", "1.000.00",
              "100元.00", "RMB", "¥¥100", "(-100.00)", "1,000 000.00"]


@pytest.mark.parametrize("cell", UNREADABLE)
def test_a_spelling_with_another_meaning_stays_pending(client, cell):
    cid = _case(client, f"Synthetic unreadable {cell}")
    view = _preview(client, cid, f"{HEAD}\nSYN-X,2026-01-02 10:00:00,SYN-A,SYN-B,\"{cell}\"\n")
    assert view["stats"]["accepted"] == 0
    assert view["stats"]["reason_counts"] == {"invalid_amount": 1}, view["stats"]


def test_an_rmb_mark_contradicting_the_row_currency_stays_pending(client):
    cid = _case(client, "Synthetic RMB mark under USD")
    view = _preview(client, cid, f"{HEAD},币种\nSYN-1,2026-01-02 10:00:00,SYN-A,SYN-B,RMB12.34,USD\n"
                                 "SYN-2,2026-01-02 10:00:01,SYN-A,SYN-B,RMB5.00,人民币\n"
                                 "SYN-3,2026-01-02 10:00:02,SYN-A,SYN-B,5.00元,USD\n"
                                 "SYN-4,2026-01-02 10:00:03,SYN-A,SYN-B,¥2.00,USD\n")
    # 元 is the unit word (美元, 港元 end in it) and ¥ may be a display mark of
    # the locale (or the yen): only RMB/CNY name a currency.
    assert view["stats"]["reason_counts"] == {"currency_unit_conflict": 1, "transaction_valid": 3}
    assert view["stats"]["currency_totals"] == {"CNY": "5.00", "USD": "7.00"}


def test_a_blank_written_in_full_width_dashes_stays_a_missing_amount(client):
    cid = _case(client, "Synthetic full-width blank")
    view = _preview(client, cid, f"{HEAD}\nSYN-1,2026-01-02 10:00:00,SYN-A,SYN-B,－－\n")
    assert view["stats"]["reason_counts"] == {"missing_amount": 1}


def _former_ready(client, cid, text):
    """A ready saved before the amount spellings were read: its request has no reading version."""
    view = _preview(client, cid, text)
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    assert request[table_import.CELL_READING_KEY] == table_import.CELL_READING_VERSION
    del request[table_import.CELL_READING_KEY]
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    return view


def test_a_ready_saved_before_the_spellings_were_read_asks_for_a_new_preview(client):
    cid = _case(client, "Synthetic former amount ready")
    text = f"{HEAD}\nSYN-1,2026-01-02 10:00:00,SYN-A,SYN-B,100.00元\nSYN-2,2026-01-02 10:00:01,SYN-A,SYN-B,1.00\n"
    job = _commit(client, cid, _former_ready(client, cid, text))
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", "cell_reading_repreview", True), job
    assert _flows(client, cid) == {}
    again = _preview(client, cid, text)
    assert again["stats"]["accepted"] == 2 and _commit(client, cid, again)["stage"] == "done"
    assert _totals(client, cid) == {"CNY": "101.00"}


def test_a_former_ready_without_any_new_spelling_commits_as_previewed(client):
    cid = _case(client, "Synthetic former plain ready")
    text = f"{HEAD}\nSYN-1,2026-01-02 10:00:00,SYN-A,SYN-B,¥100.00\nSYN-2,2026-01-02 10:00:01,SYN-A,SYN-B,\"1,000.00\"\n"
    job = _commit(client, cid, _former_ready(client, cid, text))
    assert job["stage"] == "done", job
    assert _totals(client, cid) == {"CNY": "1100.00"}
