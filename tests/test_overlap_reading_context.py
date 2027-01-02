"""Two exports of the same transactions, one with a 交易说明 column, are one set of money.

The structure reading reads 交易说明 as the summary. The cross-file overlap
check re-reads the registered original and this upload's headers; it must
read each as it was imported (its recorded structure reading), or the copy
differing only in its summary is booked again. Expected values are counted by
hand from the synthetic rows: three transactions of 10.01, 20.02 and 30.03
(60.06), and a fourth of 40.04 when the second export overlaps rows 2-4.
"""
import pytest

from test_automatic_table_import import preview
from test_feedback_import_api import complete

ROWS = [("SYN-T1", "2025-01-03 10:00:00", "SYN-PAYER", "SYN-PAYEE", "10.01", "货款", "合成说明甲"),
        ("SYN-T2", "2025-01-03 11:00:00", "SYN-PAYER", "SYN-PAYEE", "20.02", "货款", "合成说明乙"),
        ("SYN-T3", "2025-01-03 12:00:00", "SYN-PAYER", "SYN-PAYEE", "30.03", "货款", "合成说明丙"),
        ("SYN-T4", "2025-01-03 13:00:00", "SYN-PAYER", "SYN-PAYEE", "40.04", "货款", "合成说明丁")]


def export(rows, *, extra=None, numbered=True):
    """CSV bytes: [交易流水号,]交易时间,付款账号,收款账号,交易金额,摘要[,extra]."""
    head = ["交易流水号", "交易时间", "付款账号", "收款账号", "交易金额", "摘要"] + ([extra] if extra else [])
    lines = [head] + [list(row[:6]) + ([row[6]] if extra else []) for row in rows]
    if not numbered:
        lines = [line[1:] for line in lines]
    return ("\n".join(",".join(line) for line in lines) + "\n").encode()


def single(client, case, name, payload):
    job = complete(client, case, preview(client, case, payload, name))
    assert job["stage"] == "done", job


def directory(client, case, *files):
    response = client.post(f"/api/v1/cases/{case}/imports/directory/preview", files=[("files", item) for item in files])
    assert response.status_code == 200, response.text
    job = complete(client, case, response.json())
    assert job["stage"] == "done", job


def money(client, case):
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    return stats["flows"], stats["amount_totals"]


def scenarios(first, second):
    a, b = ("a.csv", first), ("b.csv", second)
    return {
        "single a then b": lambda client, case: (single(client, case, *a), single(client, case, *b)),
        "single b then a": lambda client, case: (single(client, case, *b), single(client, case, *a)),
        "directory a then b": lambda client, case: (directory(client, case, a), directory(client, case, b)),
        "directory b then a": lambda client, case: (directory(client, case, b), directory(client, case, a)),
        "one directory upload": lambda client, case: directory(client, case, a, b),
        "single a then directory b": lambda client, case: (single(client, case, *a), directory(client, case, b)),
        "directory a then single b": lambda client, case: (directory(client, case, a), single(client, case, *b)),
    }


def outcomes(client, make_case, first, second, labels, tag):
    found = {}
    for label, run in scenarios(first, second).items():
        if label in labels:
            case = make_case(f"{tag} {label}")
            run(client, case)
            found[label] = money(client, case)
    return found


SEQUENTIAL = ("single a then b", "single b then a", "directory a then b", "directory b then a",
              "single a then directory b", "directory a then single b")


@pytest.mark.parametrize("numbered", [True, False])
def test_two_exports_of_the_same_rows_are_one_set_of_money(client, make_case, numbered):
    """A 交易说明 column reads like 备注 here: never a second booking of the same three rows."""
    first = export(ROWS[:3], numbered=numbered)
    described = outcomes(client, make_case, first, export(ROWS[:3], extra="交易说明", numbered=numbered),
                         (*SEQUENTIAL, "one directory upload"), "described")
    remarked = outcomes(client, make_case, first, export(ROWS[:3], extra="备注", numbered=numbered),
                        (*SEQUENTIAL, "one directory upload"), "remarked")
    for label in SEQUENTIAL:
        assert described[label] == (3, [{"currency": "CNY", "amount": "60.06"}]), (label, numbered, described[label])
    # One upload holding both copies: the same outcome as the 备注 control.
    assert described == remarked, (numbered, described, remarked)


@pytest.mark.parametrize("numbered", [True, False])
@pytest.mark.parametrize("extra", ["交易说明", "备注"])
def test_an_overlapping_export_adds_only_its_new_row(client, make_case, numbered, extra):
    first, second = export(ROWS[:3], numbered=numbered), export(ROWS[1:], extra=extra, numbered=numbered)
    for label in ("single a then b", "directory a then b", "single a then directory b"):
        case = make_case(f"{label} overlap {extra} {numbered}")
        scenarios(first, second)[label](client, case)
        assert money(client, case) == (4, [{"currency": "CNY", "amount": "100.10"}]), (label, extra, numbered)


@pytest.mark.parametrize("order", ["described first", "plain first"])
def test_a_source_imported_before_the_reading_is_reread_by_the_former_reading(client, database, make_case, monkeypatch, order):
    """A registered source that records no structure reading is re-read as it was imported."""
    import json
    from app import table_amount_sign, table_structure_reading as structure
    from app.services import import_posting_overlap, imports

    # Select the former parse before it derives fixed headings, day handling,
    # reversal spelling and the readings recorded on the plan.
    standalone = imports._standalone_table

    def former(source, *, _structure_reading, _amount_sign, **options):
        return standalone(source, _structure_reading=False, _amount_sign=False, **options)

    described, plain = ("a.csv", export(ROWS[:3], extra="交易说明")), ("b.csv", export(ROWS[:3]))
    earlier, later = (described, plain) if order == "described first" else (plain, described)
    case = make_case(order)
    with monkeypatch.context() as patch:
        patch.setattr(imports, "_standalone_table", former)
        single(client, case, *earlier)
    # Check the actual import before simulating a source predating the readings registry.
    [source] = database.q_raw("select readings_json from import_sources where case_id=?", [case])
    readings = json.loads(source["readings_json"] or "{}")
    assert {structure.RECEIPT_KEY, structure.DECODING_KEY, table_amount_sign.RECEIPT_KEY}.isdisjoint(readings)
    database.x("update import_sources set readings_json=null where case_id=?", [case])

    # Observe the actual headers inside the overlap check, without changing either reading.
    original_header = import_posting_overlap._region_header
    seen = set()

    def observed_header(document, rows, first):
        seen.add((structure.source_name(), structure.active(), structure.fixed_headings(),
                  structure.day_before_clock(), structure.reversal_words()))
        return original_header(document, rows, first)

    monkeypatch.setattr(import_posting_overlap, "_region_header", observed_header)
    single(client, case, *later)
    assert money(client, case) == (3, [{"currency": "CNY", "amount": "60.06"}]), order
    assert seen == {(earlier[0], False, False, False, False), (later[0], True, True, True, True)}
