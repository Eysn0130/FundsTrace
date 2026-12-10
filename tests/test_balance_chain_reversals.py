"""The balance chain beside reversals (冲正), whatever carries the table.

Synthetic 32-column feedback rows (test_table_cancellations.transaction) for
one own account, imported as a ZIP, as a directory and as a single CSV. A row
the chain settles is never a reversal pair's witness or original, and a
reversal candidate (a negative amount with a 冲正 action) and the row sharing
its transaction number break the chain in place on every carrier. Expected
totals follow by hand from the rows.
"""
from decimal import Decimal
import io
import zipfile

import pytest

from test_feedback_import_api import complete
from test_table_cancellations import source, transaction

CARRIERS = ("zip", "directory", "csv")


def pair(before, original=None, after=None):
    """Witness 10:00 out 1.00 → 100.00; ``before`` at 10:00:30; the original
    SYN-PAIR at 10:01; its reversal at 10:02; ``after`` at 10:03; SYN-LAST."""
    rows = [transaction()]
    if before:
        rows.append(transaction(**{"交易时间": "2026-01-01 10:00:30", "交易流水号": "SYN-BEFORE", **before}))
    rows += [transaction(**{"交易时间": "2026-01-01 10:01:00", "交易流水号": "SYN-PAIR", **original}),
             transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00", "摘要说明": "冲正",
                            "交易流水号": "SYN-PAIR", "交易余额": original["reversed_to"]})]
    rows[-2].pop("reversed_to")
    if after:
        rows.append(transaction(**{"交易时间": "2026-01-01 10:03:00", "交易流水号": "SYN-AFTER", **after}))
    rows.append(transaction(**{"交易时间": "2026-01-01 10:04:00", "交易金额": "2.00", "交易流水号": "SYN-LAST",
                               "交易余额": str(Decimal(rows[-1]["交易余额"]) - 2)}))
    return rows


def carried(client, make_case, rows, carrier, label=""):
    cid = make_case(f"Synthetic reversal {carrier}{label}")
    if isinstance(rows, bytes):
        payload = rows
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("synthetic.csv", payload)
        package = package.getvalue()
    else:
        payload, package = source(rows)
    base = f"/api/v1/cases/{cid}/imports"
    if carrier == "zip":
        response = client.post(base + "/preview", files={"file": ("synthetic.zip", package)})
    elif carrier == "directory":
        response = client.post(base + "/directory/preview", files=[("files", ("export/synthetic.csv", payload))])
    else:
        response = client.post(base + "/preview", files={"file": ("synthetic.csv", payload)})
    assert response.status_code == 200, response.text
    view = response.json()
    job = complete(client, cid, view)
    assert job["stage"] == "done", job  # the commit never fails where the preview passed
    records = {(row["source_row"], row["disposition"], row["reason_code"])
               for row in client.get(f"{base}/{view['import_id']}/records").json()["items"]}
    totals = client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"]
    return records, totals


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize("before", [{"交易金额": "5.00", "交易余额": "95.00", "收付标志": ""},
                                    {"交易金额": "5.005", "交易余额": "95.00", "收付标志": "出"}],
                         ids=["direction-unwritten", "past-cents"])
def test_x1_a_chain_settled_row_is_never_a_reversal_witness(client, make_case, carrier, before):
    """100 → 95 settles SYN-BEFORE as out 5.00 by the chain alone; it then
    cannot witness the pair, which is never cancelled. A single CSV reads the
    same strict pairing (S0, F65: format, not carrier, decides). The reversal
    the strict pairing refuses goes on to the chain (S0, review B3, ruling of
    2026-12-04): its written original (out 10.00) is right before it, 85 → 95,
    so it is 10.00 received: 1 + 5 + 10 + 10 + 2 = 28.00."""
    rows = pair(before, {"交易金额": "10.00", "交易余额": "85.00", "reversed_to": "95.00"})
    records, totals = carried(client, make_case, rows, carrier)
    assert (3, "imported", "transaction_valid") in records and (4, "imported", "transaction_valid") in records
    assert not any(disposition == "cancelled" for _, disposition, _ in records)
    assert (5, "imported", "transaction_valid") in records
    assert totals == [{"currency": "CNY", "amount": "28.00"}]


# The reversal class comes from S0's amount-sign reading alone (review of
# 8537611, H1; F69): table_amount_sign.reversal_marks.


@pytest.mark.parametrize("carrier", CARRIERS)
def test_x2_a_reversed_original_is_never_settled_by_the_chain(client, make_case, carrier):
    """SYN-PAIR writes no direction; 100 → 90 would settle it as out 10.00,
    but a reversal names it: it stays pending, 1 + 2 = 3.00 on every carrier."""
    rows = pair(None, {"交易金额": "10.00", "交易余额": "90.00", "收付标志": "", "reversed_to": "100.00"})
    records, totals = carried(client, make_case, rows, carrier)
    assert (3, "unresolved", "missing_direction") in records
    assert not any(row == 4 and disposition != "unresolved" for row, disposition, _ in records)
    assert totals == [{"currency": "CNY", "amount": "3.00"}]


@pytest.mark.parametrize("carrier", CARRIERS)
def test_mid1_the_chain_breaks_at_a_reversal_on_every_carrier(client, make_case, carrier):
    """SYN-AFTER (no direction, 100 → 95) is never settled across the pair.
    Every carrier pairs the reversal (S0, F65: a single CSV states the strict
    pairing's pairs as D6 pairs): 1 + 2 = 3.00. The chain adds nothing."""
    rows = pair(None, {"交易金额": "10.00", "交易余额": "90.00", "reversed_to": "100.00"},
                {"交易金额": "5.00", "交易余额": "95.00", "收付标志": ""})
    records, totals = carried(client, make_case, rows, carrier)
    assert (5, "unresolved", "missing_direction") in records
    assert totals == [{"currency": "CNY", "amount": "3.00"}]


def test_a_pair_the_commit_would_refuse_is_revoked_alone(client, make_case, monkeypatch):
    """Two pairs in one member; the second one's witness (SYN-BEFORE, settled
    by the chain) is made to look verified, as before the X1 fix, so the
    preview's own proof check fails. Only that pair is revoked; the first
    stays cancelled, and the commit agrees."""
    from app import table_cancellations
    observation = table_cancellations._observation

    def unguarded(record, source, **kwargs):
        found = observation(record, source, **kwargs)
        if found["quality"] == "other" and record["disposition"] == "accepted" and record["source_row"] == 6:
            # SYN-BEFORE (row 6) only: the refused reversal the chain reads is
            # "other" too (S0, review B3), and is no witness candidate here.
            # Read as verified and written out, while the stored facts keep the
            # source's blank direction: the commit check refuses that witness.
            found.update(quality="accepted", direction="out")
            found["critical"]["cancellation_quality"] = "accepted"
        return found
    monkeypatch.setattr(table_cancellations, "_observation", unguarded)
    rows = [transaction(),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "90.00", "交易流水号": "SYN-PA"}),
            transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00", "交易余额": "100.00",
                           "摘要说明": "冲正", "交易流水号": "SYN-PA"}),
            transaction(**{"交易时间": "2026-01-01 10:02:30", "交易金额": "1.00", "交易余额": "99.00", "交易流水号": "SYN-MID"}),
            transaction(**{"交易时间": "2026-01-01 10:03:00", "交易金额": "5.00", "交易余额": "94.00", "收付标志": "",
                           "交易流水号": "SYN-BEFORE"}),
            transaction(**{"交易时间": "2026-01-01 10:04:00", "交易金额": "10.00", "交易余额": "84.00", "交易流水号": "SYN-PB"}),
            transaction(**{"交易时间": "2026-01-01 10:05:00", "交易金额": "-10.00", "交易余额": "94.00",
                           "摘要说明": "冲正", "交易流水号": "SYN-PB"}),
            transaction(**{"交易时间": "2026-01-01 10:06:00", "交易金额": "2.00", "交易余额": "92.00", "交易流水号": "SYN-LAST"})]
    records, totals = carried(client, make_case, rows, "zip")
    assert {(3, "cancelled", "matched_cancellation"), (4, "cancelled", "matched_cancellation"),
            (6, "imported", "transaction_valid")} <= records
    assert not any(row in {7, 8} and disposition == "cancelled" for row, disposition, _ in records)
    # The revoked pair goes on as any pair the strict pairing refuses (S0,
    # review B3): the original counts as written (out 10.00) and the reversal
    # by its own balance, 84 -> 94 (in 10.00): 1 + 1 + 5 + 10 + 10 + 2.
    assert {(7, "imported", "transaction_valid"), (8, "imported", "transaction_valid")} <= records
    assert totals == [{"currency": "CNY", "amount": "29.00"}]


# Review of 8537611 (H1): however the reversal is written, the original it
# reverses (no direction written, 100 → 90) is never settled by the chain:
# 1 + 2 = 3.00 on every carrier. Recognition is S0's (F69). A positive
# reversal with a written direction is counted and dotted by S0's ruling
# (12-05 08:10Z: recognising and pairing are apart; a positive row counts):
# 1 + 10 + 2 = 13.00, its original still never settled.
WRITTEN_FORMS = {
    "own-number-citing-the-original": {"交易流水号": "SYN-R", "摘要说明": "冲正 原交易流水号:SYN-PAIR"},
    "own-number": {"交易流水号": "SYN-R"},
    "no-numbers": {"交易流水号": ""},
    "冲销": {"摘要说明": "冲销"},
    "抹账": {"摘要说明": "抹账"},
    "退汇": {"摘要说明": "退汇"},
    "沖正": {"摘要说明": "沖正"},
    "positive": {"交易金额": "10.00", "收付标志": "进"},
    "placeholder-numbers": {"交易流水号": "0000"},
}


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize("form", sorted(WRITTEN_FORMS))
def test_h1_every_written_reversal_keeps_its_original_from_the_chain(client, make_case, carrier, form):
    rows = pair(None, {"交易金额": "10.00", "交易余额": "90.00", "收付标志": "", "reversed_to": "100.00"})
    rows[2].update(WRITTEN_FORMS[form])
    if form in {"no-numbers", "placeholder-numbers"}:
        rows[1]["交易流水号"] = rows[2]["交易流水号"]
    records, totals = carried(client, make_case, rows, carrier)
    assert (3, "unresolved", "missing_direction") in records
    assert totals == [{"currency": "CNY", "amount": "13.00" if form == "positive" else "3.00"}]


@pytest.mark.parametrize("carrier", CARRIERS)
def test_h1_a_reversal_flag_column_keeps_its_original_from_the_chain(client, make_case, carrier):
    content = ("交易时间,交易流水号,本方账号,对方账号,收付标志,交易金额,余额,币种,是否冲正,摘要\n"
               "2026-01-01 10:00:00,SYN-W,SYN-OWN,SYN-COUNTER,出,1.00,100.00,CNY,否,转账\n"
               "2026-01-01 10:01:00,SYN-PAIR,SYN-OWN,SYN-COUNTER,,10.00,90.00,CNY,否,转账\n"
               "2026-01-01 10:02:00,SYN-PAIR,SYN-OWN,SYN-COUNTER,出,-10.00,100.00,CNY,是,转账\n"
               "2026-01-01 10:04:00,SYN-LAST,SYN-OWN,SYN-COUNTER,出,2.00,98.00,CNY,否,转账\n").encode()
    _, totals = carried(client, make_case, content, carrier)
    assert totals == [{"currency": "CNY", "amount": "3.00"}]


# Review of 2668a06 ------------------------------------------------------

def _gap_rows(timed):
    """High 1: SYN-P (no direction, 100 → 90), one row between, then its
    reversal under the same number (87 → 97)."""
    stamp = (lambda minute: f"2026-01-01 10:0{minute}:00") if timed else (lambda minute: "2026-01-01")
    return [transaction(**{"交易时间": stamp(0), "交易金额": "7.00", "交易余额": "100.00", "交易流水号": "SYN-W"}),
            transaction(**{"交易时间": stamp(1), "交易金额": "10.00", "收付标志": "", "交易余额": "90.00",
                           "交易流水号": "SYN-P"}),
            transaction(**{"交易时间": stamp(2), "交易金额": "3.00", "交易余额": "87.00", "交易流水号": "SYN-X"}),
            transaction(**{"交易时间": stamp(3), "交易金额": "-10.00", "摘要说明": "冲正", "交易余额": "97.00",
                           "交易流水号": "SYN-P"}),
            transaction(**{"交易时间": stamp(4), "交易金额": "2.00", "交易余额": "95.00", "交易流水号": "SYN-L"})]


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize("timed", [True, False], ids=["timed", "date-only"])
def test_a_named_original_one_row_away_is_never_settled_by_the_chain(client, make_case, carrier, timed):
    """The reversal names SYN-P by its number; a row between them changes
    nothing: SYN-P stays pending. With times the reversal reads its own
    87 → 97 from SYN-X (received 10.00): 7 + 3 + 10 + 2 = 22.00; with dates
    only no row is strictly earlier, so it waits too: 7 + 3 + 2 = 12.00."""
    records, totals = carried(client, make_case, _gap_rows(timed), carrier)
    assert (3, "unresolved", "missing_direction") in records
    assert totals == [{"currency": "CNY", "amount": "22.00" if timed else "12.00"}]


def _tied_rows():
    """High 2: four rows of one date (no posting order written); the
    reversal brings 90 back to 100."""
    return [transaction(**{"交易时间": "2026-01-01", "交易金额": "1.00", "交易余额": "100.00", "交易流水号": "SYN-W"}),
            transaction(**{"交易时间": "2026-01-01", "交易金额": "10.00", "交易余额": "90.00", "交易流水号": "SYN-A"}),
            transaction(**{"交易时间": "2026-01-01", "交易金额": "-10.00", "摘要说明": "冲正", "交易余额": "100.00",
                           "交易流水号": "SYN-R"}),
            transaction(**{"交易时间": "2026-01-01", "交易金额": "2.00", "交易余额": "98.00", "交易流水号": "SYN-L"})]


@pytest.mark.parametrize("carrier", CARRIERS)
def test_rows_sharing_a_clock_read_alike_in_either_written_order(client, make_case, carrier):
    """Rows sharing a clock are tried on both sides: written ascending or
    descending, the reversal pairs SYN-A alike: 1 + 2 = 3.00."""
    seen = []
    for label, rows in ((" ascending", _tied_rows()), (" descending", _tied_rows()[::-1])):
        records, totals = carried(client, make_case, rows, carrier, label)
        assert sorted(reason for _, _, reason in records).count("reversal_pair") == 2
        seen.append(totals)
    assert seen == [[{"currency": "CNY", "amount": "3.00"}]] * 2


_PLAIN = "交易时间,交易流水号,本方账号,对方账号,收付标志,交易金额,余额,币种,摘要\n"


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize("written", [",-10.00", "进,10.00", "出,-10.00"], ids=["no-flag", "flag-in", "flag-out"])
def test_a_reversal_the_chain_proves_pairs_its_original_by_the_balance(client, make_case, carrier, written):
    """High 4: different numbers; the reversal brings 90 back to 100. With no
    flag its sign alone would read out like its original; the chain proves
    it received, so the balance pairs the two: 1 + 2 = 3.00."""
    content = (_PLAIN + "2026-01-01 10:00:00,SYN-W,SYN-OWN,SYN-COUNTER,出,1.00,100.00,CNY,转账\n"
               "2026-01-01 10:01:00,SYN-A,SYN-OWN,SYN-COUNTER,出,10.00,90.00,CNY,转账\n"
               f"2026-01-01 10:02:00,SYN-R,SYN-OWN,SYN-COUNTER,{written},100.00,CNY,冲正\n"
               "2026-01-01 10:03:00,SYN-L,SYN-OWN,SYN-COUNTER,出,2.00,98.00,CNY,转账\n").encode()
    records, totals = carried(client, make_case, content, carrier)
    assert {(3, "non_transaction", "reversal_pair"), (4, "non_transaction", "reversal_pair")} <= records
    assert totals == [{"currency": "CNY", "amount": "3.00"}]


def test_a_standalone_32_column_table_with_a_refused_reversal_round_trips_a_package(client, make_case):
    """High 3: a single CSV keeps the strict pairing's finding on a reversal
    it refused (cancellation_*); its case package exports and imports."""
    from app import case_packages
    rows = [transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00", "摘要说明": "冲正",
                           "交易流水号": "SYN-ALONE"})]
    cid = make_case("Synthetic standalone refused reversal")
    payload, _ = source(rows)
    base = f"/api/v1/cases/{cid}/imports"
    view = client.post(base + "/preview", files={"file": ("synthetic.csv", payload)}).json()
    assert complete(client, cid, view)["stage"] == "done"
    reasons = {row["reason_code"] for row in client.get(f"{base}/{view['import_id']}/records").json()["items"]}
    assert any(reason.startswith("cancellation_") for reason in reasons), reasons
    restored = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
    assert client.get(f"/api/v1/cases/{restored}/stats").json()["amount_totals"] == \
        client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"]


# Review of da73867 ------------------------------------------------------

def _dated(rows, head=_PLAIN):
    """A plain table of one date (no posting order written), one own account."""
    return (head + "".join(f"2026-01-01,{number},SYN-OWN,SYN-COUNTER,{flag},{amount},{balance},CNY,{summary}\n"
                           for number, flag, amount, balance, summary in rows)).encode()


_FAR = [("SYN-A0", "进", "5.00", "115.00", "转账"), ("SYN-M", "出", "20.00", "95.00", "转账"),
        ("SYN-X", "进", "10.00", "105.00", "转账"), ("SYN-N", "进", "20.00", "125.00", "转账"),
        ("SYN-R", "进", "-10.00", "115.00", "冲正"), ("SYN-L", "出", "2.00", "113.00", "转账")]
_TWO_PAIRS = [("SYN-W", "出", "1.00", "100.00", "转账"), ("SYN-A", "出", "10.00", "90.00", "转账"),
              ("SYN-R1", "", "-10.00", "100.00", "冲正"), ("SYN-B", "出", "10.00", "90.00", "转账"),
              ("SYN-R2", "", "-10.00", "100.00", "冲正"), ("SYN-L", "出", "2.00", "98.00", "转账")]
_DECOYS = [("SYN-W", "出", "1.00", "100.00", "转账"), ("SYN-X", "出", "10.00", "90.00", "转账"),
           ("SYN-Y", "进", "10.00", "100.00", "转账"), ("SYN-A", "出", "10.00", "90.00", "转账"),
           ("SYN-R", "", "-10.00", "100.00", "冲正"), ("SYN-L", "出", "2.00", "98.00", "转账")]


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize("rows,total,pairs", [(_FAR, "67.00", 0), (_TWO_PAIRS, "3.00", 4), (_DECOYS, "23.00", 2)],
                         ids=["far-row", "two-pairs", "decoys"])
def test_a_shared_date_is_no_adjacency_and_reads_alike_in_either_order(client, make_case, carrier, rows, total, pairs):
    """High A and medium 1: one date proves no posting order, and makes no
    two rows adjacent. SYN-X is three rows before the reversal and never its
    original: 5 + 20 + 10 + 20 + 10 + 2 = 67.00, as with times. Two equal
    pairs each pair their own row before: 1 + 2 = 3.00. Equal decoys stay
    counted: 1 + 10 + 10 + 2 = 23.00. Written ascending or descending alike."""
    for label, written in ((" ascending", rows), (" descending", rows[::-1])):
        records, totals = carried(client, make_case, _dated(written), carrier, label)
        assert sum(reason == "reversal_pair" for _, _, reason in records) == pairs, (label, records)
        assert totals == [{"currency": "CNY", "amount": total}], label


@pytest.mark.parametrize("carrier", CARRIERS)
def test_a_32_column_reversal_without_a_flag_pairs_by_the_balance(client, make_case, carrier):
    """High B: the strict pairing refuses the unsigned negative before reading
    any original (cancellation_validation_failed beside negative_amount and
    missing_direction); that is no evidence against a pair, so the balance
    pairs SYN-R with SYN-A (90 back to 100): 1 + 2 = 3.00."""
    rows = [transaction(),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "90.00",
                           "交易流水号": "SYN-A"}),
            transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00", "收付标志": "", "摘要说明": "冲正",
                           "交易余额": "100.00", "交易流水号": "SYN-R"}),
            transaction(**{"交易时间": "2026-01-01 10:03:00", "交易金额": "2.00", "交易余额": "98.00",
                           "交易流水号": "SYN-L"})]
    records, totals = carried(client, make_case, rows, carrier)
    assert {(3, "non_transaction", "reversal_pair"), (4, "non_transaction", "reversal_pair")} <= records
    assert totals == [{"currency": "CNY", "amount": "3.00"}]


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize("summary", ["冻结", "预授权"])
def test_a_reversal_never_reads_its_movement_from_a_row_of_unknown_effect(client, make_case, carrier, summary):
    """Medium 2: the row right before the reversal is a hold whose effect on
    the money is unknown (unknown_status); its balance is no reference, so
    the reversal of SYN-P waits as SYN-P does: 7 + 2 = 9.00."""
    rows = _gap_rows(True)
    rows[2]["摘要说明"] = summary
    records, totals = carried(client, make_case, rows, carrier)
    assert (4, "unresolved", "unknown_status") in records
    assert not any(row == 5 and disposition == "imported" for row, disposition, _ in records)
    assert totals == [{"currency": "CNY", "amount": "9.00"}]


# Review of 7d7da5a ------------------------------------------------------

_FIRST = [("SYN-R", "出", "-10.00", "150.00", "冲正"), ("SYN-N1", "出", "10.00", "140.00", "转账"),
          ("SYN-N2", "进", "10.00", "150.00", "转账"), ("SYN-L", "出", "2.00", "148.00", "转账")]


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize("opening", [False, True], ids=["first-row", "after-a-break"])
@pytest.mark.parametrize("written", ["ascending", "descending", "timed"])
def test_a_reversal_first_in_its_proven_segment_pairs_no_later_row(client, make_case, carrier, opening, written):
    """High 1: the chain proves the reversal is the first posting of its
    segment (the file's first row, or right after a break: SYN-W 7.00 → 100,
    then 150). No row was posted before it, so it pairs none, least of all
    SYN-N1 posted after it: 10 + 10 + 2 = 22.00, with SYN-W 29.00."""
    rows = ([("SYN-W", "出", "7.00", "100.00", "转账")] if opening else []) + _FIRST
    if written == "timed":
        content = (_PLAIN + "".join(f"2026-01-01 10:0{minute}:00,{number},SYN-OWN,SYN-COUNTER,{flag},{amount},"
                                    f"{balance},CNY,{summary}\n"
                                    for minute, (number, flag, amount, balance, summary) in enumerate(rows))).encode()
    else:
        content = _dated(rows if written == "ascending" else rows[::-1])
    records, totals = carried(client, make_case, content, carrier)
    assert not any(reason == "reversal_pair" for _, _, reason in records), records
    assert totals == [{"currency": "CNY", "amount": "29.00" if opening else "22.00"}]
