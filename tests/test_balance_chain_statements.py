"""A description's balance meaning, stored at import, and the balance chain (review N1).

Synthetic ledgers and scoped descriptions only. A description withdraws the
chain only where it explicitly names another balance, only for its own
account, currency and period, from facts stored with its record: never from
reopened originals, the order of imports, a package round trip or the other
accounts of one call.
"""
from decimal import Decimal
import json

import pytest

from app import case_packages, event_resolution
from test_cross_source_support import register
from test_trial_trace_decision import (AVAILABLE, BALANCE, DAY, LEDGER_PATH, NOTE_PATH, declaration, intake,
                                       intake_note, ledger)

AFFIRMED = ("表中“余额”为交易入账后的账面余额（非可用余额）。",
            "在上述范围内，表中“余额”指每笔交易记账后的账面余额。")
HEAD = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额\n"
# A pays B 100 three times in one second, a 50 to C after each of the first
# two; B books two receipts half a minute later. Only A's chain (900 → 850 →
# 750 → 700 → 600) orders A's three payments, so the one left over is a choice
# between records that differ and nothing folds: 7 records, 600.00. Without
# that chain the three are alike and two receipts fold: 5 records, 400.00.
PAYER = ("payer.csv", (HEAD + "".join(f"2026-07-09 10:00:00,SYN-A,{other},借,{amount},{balance}\n" for other, amount, balance in (
    ("SYN-B", "100.00", "900.00"), ("SYN-C", "50.00", "850.00"), ("SYN-B", "100.00", "750.00"),
    ("SYN-C", "50.00", "700.00"), ("SYN-B", "100.00", "600.00")))).encode())
PAYEE = ("payee.csv", (HEAD + "2026-07-09 10:00:30,SYN-B,SYN-A,贷,100.00,600.00\n"
                       "2026-07-09 10:00:31,SYN-B,SYN-A,贷,100.00,700.00\n").encode())
CHAINED = (7, [{"currency": "CNY", "amount": "600.00"}], 0)
# Withheld, the three payments to SYN-B have no posting order, yet they stand against two receipts in one
# window: from v19 (P0-M) none of them folds either way, so the totals are those of the chained reading.
WITHHELD = CHAINED


@pytest.fixture
def trial(client, monkeypatch):
    # Scoped descriptions are registered as such by the intake trial.
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)


def kind(client, case):
    flows = {row["trade_no"]: row for row in
             client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]}
    value = client.post("/api/analysis/principal", json={
        "case_id": str(case), "account": flows["SOURCE"]["self_account"], "currency": "CNY",
        "start": f"{DAY}T00:00:00", "end": f"{DAY}T23:59:59", "source_flow_id": flows["SOURCE"]["id"],
        "target_flow_ids": [flows["TARGET1"]["id"]]})
    assert value.status_code == 200, value.text
    return value.json()["conditions"]["balance_kind"]


def totals(client, case):
    value = client.get(f"/api/v1/cases/{case}/stats").json()
    return (value["funds"]["count"]["upper"], value["amount_totals"],
            value["funds"].get("folded_observation_count", 0))


@pytest.mark.parametrize("balance", AFFIRMED)
def test_an_affirming_description_in_any_words_vetoes_nothing(client, make_case, trial, balance):
    case = make_case()
    intake(client, case, {LEDGER_PATH: ledger(), NOTE_PATH: declaration(balance=balance)})
    assert kind(client, case) == "post_book"


@pytest.mark.parametrize(("balance", "expected"), [(BALANCE, "post_book"), (AVAILABLE, "unknown")])
def test_a_description_reading_survives_the_package_round_trip(client, make_case, trial, balance, expected):
    case = make_case()
    intake(client, case, {LEDGER_PATH: ledger(), NOTE_PATH: declaration(balance=balance)})
    assert kind(client, case) == expected
    restored = case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
    assert kind(client, restored) == expected


@pytest.mark.parametrize("order", ["note-first", "note-between", "note-last"])
@pytest.mark.parametrize(("balance", "expected"), [(BALANCE, CHAINED), (AVAILABLE, WITHHELD)], ids=["book", "available"])
def test_import_order_with_a_description_leaves_the_totals_alone(client, make_case, trial, order, balance, expected):
    case = make_case(f"Synthetic description order {order}")
    note = declaration(account="SYN-A", day="2026-07-09", balance=balance)
    steps = {"note-first": ("note", PAYER, PAYEE), "note-between": (PAYER, "note", PAYEE),
             "note-last": (PAYER, PAYEE, "note")}[order]
    for step in steps:
        if step == "note":
            intake_note(client, case, note)
        else:
            register(client, case, step)
    assert totals(client, case) == expected
    # An unrelated later import changes nothing either.
    register(client, case, ("other.csv", (HEAD + "2026-07-09 11:00:00,SYN-D,SYN-E,借,1.00,9.00\n").encode()))
    assert totals(client, case) == (expected[0] + 1, [{"currency": "CNY", "amount": format(
        Decimal(expected[1][0]["amount"]) + 1, ".2f")}], expected[2])


def test_a_description_of_one_account_withholds_only_that_account(client, make_case, trial):
    case = make_case("Synthetic description of the payee only")
    register(client, case, PAYER)
    register(client, case, PAYEE)
    intake_note(client, case, declaration(account="SYN-B", day="2026-07-09", balance=AVAILABLE))
    flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    metadata = event_resolution.ledger_metadata(case, [int(row["id"]) for row in flows])
    found = sorted((row["self_account"], metadata[row["id"]]["balance_kind"]) for row in flows)
    # One call over both ledgers: A keeps its chain, only B's gives way.
    assert found == [("SYN-A", "post_book")] * 5 + [("SYN-B", "unknown")] * 2
    assert totals(client, case) == CHAINED


# 17.21 breaks the ledger twice: SOURCE, OTHER-OUT (09:00-09:01) close as one
# segment, OTHER-IN stands alone, TARGET1, TARGET2 (09:05-09:06) another.
SEGMENTED = ledger("17.21")


def kinds(client, case):
    flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    metadata = event_resolution.ledger_metadata(case, [int(row["id"]) for row in flows])
    return {row["trade_no"]: metadata[row["id"]]["balance_kind"] for row in flows}


@pytest.mark.parametrize(("since", "until", "expected"), [
    # One covered record withholds its whole segment, never the other one.
    ("09:05", "09:05", {"SOURCE": "post_book", "OTHER-OUT": "post_book", "TARGET1": "unknown", "TARGET2": "unknown"}),
    ("09:00", "09:00", {"SOURCE": "unknown", "OTHER-OUT": "unknown", "TARGET1": "post_book", "TARGET2": "post_book"}),
], ids=["later-segment", "earlier-segment"])
@pytest.mark.parametrize("order", ["together", "note-first", "note-last", "package"])
def test_a_description_withholds_the_closed_segment_it_covers(client, make_case, trial, since, until, expected, order):
    case = make_case(f"Synthetic segment statement {order}")
    note = declaration(since=since, until=until, balance=AVAILABLE)
    if order == "together":
        intake(client, case, {LEDGER_PATH: SEGMENTED, NOTE_PATH: note})
    elif order == "note-first":
        intake_note(client, case, note)
        intake(client, case, {LEDGER_PATH: SEGMENTED})
    else:
        intake(client, case, {LEDGER_PATH: SEGMENTED})
        kinds(client, case)  # read (and cache) before the description arrives
        intake_note(client, case, note)
    if order == "package":
        case = case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
    found = kinds(client, case)
    assert found.pop("OTHER-IN") == "unknown"  # alone between two breaks
    assert found == expected


# Review of 8537611 (H2): 26 sentences and what they say. Kind nouns decide,
# never moments (交易后 ...); the main predicate decides when both kinds are
# affirmed; negations end at 而是/而为/而系 (an object negation also at 的).
# Sentence 18 is ruled unspecified, 21 other; 3 and 24 are read by 账面余额.
MEANINGS = [
    (BALANCE, "post_book", None),
    (AVAILABLE, "other", None),
    ("表中“余额”为记账后的账面余额，不含授信额度。", "post_book", "账面余额"),
    ("表中“余额”是账面余额，不包括可用额度。", "post_book", None),
    ("表中“余额”是账面余额，本账户无透支。", "post_book", None),
    ("表中“余额”是可用余额（含授信或冻结金额）。", "other", None),
    ("表中“余额”是非账面的可用余额。", "other", None),
    ("表中“余额”不是可用余额而是账面余额。", "post_book", None),
    ("表中“余额”不是账面余额而是可用余额。", "other", None),
    ("表中“余额”并非账面余额，而是可用余额。", "other", None),
    ("表中“余额”是账面余额（不含冻结）。", "post_book", None),
    ("表中“余额”是可用或账面余额。", "unspecified", None),
    ("表中“余额”是交易后可用余额。", "other", None),
    ("表中“余额”是每笔交易后的可用余额。", "other", None),
    ("表中“余额”为可用余额，即账面余额扣除冻结金额后的余额。", "other", None),
    ("表中“余额”是可用余额（账面余额减冻结金额）。", "other", None),
    ("表中“余额”是账面余额（含冻结金额）。", "post_book", None),
    ("表中“余额”含冻结金额。", "unspecified", None),
    ("表中“余额”非账面余额，系可用余额。", "other", None),
    ("表中“余额”并非可用余额。", "unspecified", None),
    ("表中“余额”是账面余额加授信额度。", "other", None),
    ("表中“余额”为记账后可用余额。", "other", None),
    ("表中“余额”可能指账面余额或可用余额，本资料未说明采用哪一种。", "unspecified", None),
    ("表中“余额”为交易入账后的账面余额（非可用余额）。", "post_book", "账面余额"),
    ("表中“余额”是无透支的账面余额。", "post_book", None),
    ("表中“余额”是没有扣除冻结的可用余额。", "other", None),
]


@pytest.mark.parametrize(("balance", "meaning", "phrase"), MEANINGS, ids=[f"s{number}" for number in range(1, 27)])
def test_the_meaning_is_what_the_main_predicate_affirms(balance, meaning, phrase):
    from app import balance_chain
    from app.services import trial_trace_decision
    data = balance_chain.read_statement(trial_trace_decision.balance_statement(declaration(balance=balance)))
    assert data["meaning"] == meaning
    assert data["extractor"] == trial_trace_decision.MEANING_EXTRACTOR == "balance-meaning-v3"
    assert phrase is None or data["phrase"] == phrase
    assert not any(char.isdigit() for char in data["phrase"])


@pytest.mark.parametrize(("variant", "since", "until"), [
    ("date-only", "09:00", "09:30"),  # a date-only record covers its whole day
    ("zoned", "09:00", "09:10"),      # its written local time, not its UTC instant
])
def test_a_statement_period_reads_the_records_own_day_and_clock(client, make_case, trial, variant, since, until):
    raw = ledger().decode()
    raw = (raw.replace(f"{DAY} 09:00:00", DAY).replace(f"{DAY} 09:01:00", DAY).replace(f"{DAY} 09:02:00", DAY)
           .replace(f"{DAY} 09:05:00", DAY).replace(f"{DAY} 09:06:00", DAY) if variant == "date-only"
           else "\n".join(line.replace(":00,", ":00+08:00,", 1) if line.startswith(("SOURCE", "OTHER", "TARGET"))
                           else line for line in raw.split("\n")))
    case = make_case(f"Synthetic statement period {variant}")
    intake(client, case, {LEDGER_PATH: raw.encode(), NOTE_PATH: declaration(since=since, until=until, balance=AVAILABLE)})
    found = kinds(client, case)
    assert set(found) == {"SOURCE", "OTHER-OUT", "OTHER-IN", "TARGET1", "TARGET2"}
    assert set(found.values()) == {"unknown"}


def test_the_meaning_reading_is_recorded_with_its_source_and_travels(client, make_case, trial):
    from app import db
    case = make_case("Synthetic meaning reading")
    stored = intake(client, case, {LEDGER_PATH: ledger(), NOTE_PATH: declaration(balance=AVAILABLE)})
    page = client.get(f"/api/v1/cases/{case}/imports/{stored['source_id']}/records").json()
    assert page["readings"]["balance_meaning"] == "balance-meaning-v3"
    restored = case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
    [row] = db.q_raw("select readings_json from import_sources where case_id=?", [restored])
    assert json.loads(row["readings_json"])["balance_meaning"] == "balance-meaning-v3"
    assert set(kinds(client, restored).values()) == {"unknown"}
