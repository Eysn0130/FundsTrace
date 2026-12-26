"""Coordinator ruling 2026-12-04, item 1: a row left pending is visible, also beside a special source.

A source read through its originals (direct CSV v179, bank 39-column workbook
v181) or a trial table (v95) proves its own rows copies of registered rows by
comparing originals. Beside a plain table's row under the same numbers that
it does not prove a copy, the later row was held in silence (no payment, no
dot); under numbers that may be one, both rows counted without a dot. Both
are pending now, like any other pending pair: each row counted, a dot on the
pair (2+1 later). Every row is synthetic.

Since posting-identity-v14 (ruling of 2026-12-24, 06:21Z) the rows of the bank
workbook need no such pair: one account, second, amount, side, transaction
number and balance after the posting are one posting, whichever file prints
it. The direct CSV states neither number nor balance and keeps its pair.
"""
import pytest

from earlier_program import earlier_program
from test_identity_dedup_p0 import _import
from test_same_side_pending import _by_original


def _outcome(database, case_id):
    """(payments counted, open same-side pairs, rows held unresolved)."""
    from app import same_side_pairs
    count = database.q_raw("""select count(*) n from flows where case_id=?
        and id in (select id from source_effective_flows where case_id=?)""", [case_id, case_id])[0]["n"]
    held = database.q_raw("""select count(*) n from import_records where case_id=?
        and disposition not in ('imported','duplicate') and reason_code='conflicting_field'""", [case_id])[0]["n"]
    return count, same_side_pairs.undecided_count(case_id), held


def _trial(client, case_id, blob, monkeypatch):
    from test_automatic_table_import import complete, preview
    with monkeypatch.context() as patch:
        patch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
        view = preview(client, case_id, blob, "SYN-trial.xlsx")
        assert view["table_summary"]["profile"] == "funds-trace-table-v95"
        assert complete(client, case_id, view)["stage"] == "done"


@pytest.mark.parametrize("variant", ["same", "possible"])
@pytest.mark.parametrize("special_first", [True, False], ids=["special-first", "table-first"])
@pytest.mark.parametrize("kind", ["direct", "bank39", "trial"])
def test_a_row_a_special_source_cannot_prove_a_copy_is_counted_and_pending(
        client, database, make_case, monkeypatch, kind, special_first, variant):
    """On 27b3468: "same" gave (1, 0, 1) (the later row held, no dot), "possible" (2, 0, 0) (no dot).
    Now both give one payment in either order, nothing pending or held: the direct rows by rule. The bank rows share
    their transaction number and their balance: one payment, nothing pending."""
    if kind in ("direct", "bank39"):  # v179 and v181 are an earlier program's readings
        earlier_program(monkeypatch)
    case_id = make_case(f"Synthetic special pending {kind} {special_first} {variant}")
    special, table = _by_original("direct" if kind == "direct" else "bank39", variant)

    def load_special():
        if kind == "trial":
            _trial(client, case_id, special[1], monkeypatch)
        else:
            _import(client, case_id, *special)

    steps = [load_special, lambda: _import(client, case_id, *table)]
    for step in steps if special_first else steps[::-1]:
        step()
    # A number that only the table writes proves no one payment of two tables without an own account: both count, asked
    # (ruling of 2026-12-25).
    assert _outcome(database, case_id) == (((2, 0, 0) if variant == "same" else (2, 1, 0)) if kind == "direct" else (1, 0, 0))
    if kind == "direct" and variant == "same":
        # Both ends written in full on both, no own account: one payment by rule (ruling of 2026-12-24 on tables of payers).
        assert database.q_raw("select count(*) n,count(distinct kept_id) kept from same_side_folds where case_id=?", [case_id]) == [
            {"n": 2, "kept": 1}]


@pytest.mark.parametrize("kind", ["direct", "bank39"])
def test_a_special_source_uploaded_again_stays_one_payment_without_a_dot(
        client, database, make_case, monkeypatch, kind):
    """Control: the same bytes again are proved copies of their own rows; nothing pending."""
    if kind in ("direct", "bank39"):  # v179 and v181 are an earlier program's readings
        earlier_program(monkeypatch)
    case_id = make_case(f"Synthetic special again {kind}")
    special, _ = _by_original("direct" if kind == "direct" else "bank39", "same")
    _import(client, case_id, *special)
    _import(client, case_id, *special)
    assert _outcome(database, case_id) == (1, 0, 0)


# Review of 3beacb1, B1: once the pair is pending, the same bytes of either file again are copies of
# their own rows, through any carrier: nothing new, the one dot stays (3beacb1: 300, then 400). A
# carrier that refuses or reads the file otherwise adds nothing either (F62: a direct CSV is read as a
# plain table, 0 rows, outside the v1 single upload; a bank workbook is refused in a ZIP; the directory
# entry refuses an original a case already holds a source range of).
REFUSED = {"invalid_table_file", "evidence_context_overlap", "historical_evidence_overlap"}


def _again(client, case_id, carrier, name, blob):
    from test_folder_evidence import complete, preview
    from test_recheck_carriers import _zip
    from test_recheck_routes import _legacy
    if carrier == "table":
        return _import(client, case_id, name, blob)
    if carrier == "legacy":
        return _legacy(client, case_id, name, blob)
    if carrier == "zip":
        response = client.post(f"/api/v1/cases/{case_id}/imports/preview",
                               files={"file": ("SYN-again.zip", _zip([(name, blob)]))})
        if response.status_code != 200:
            assert response.json()["error"]["code"] in REFUSED, response.text
            return None
        from test_identity_dedup_p0 import _commit
        return _commit(client, case_id, response.json())
    try:
        return complete(client, case_id, preview(client, case_id, [(name, blob)], scope_bank=None))
    except AssertionError as error:
        assert any(code in str(error) for code in REFUSED), str(error)[:400]
        return None


@pytest.mark.parametrize("carrier", ["table", "zip", "directory", "legacy"])
@pytest.mark.parametrize("special_first", [True, False], ids=["special-first", "table-first"])
@pytest.mark.parametrize("kind", ["direct", "bank39"])
def test_the_same_bytes_of_a_pending_pair_again_add_nothing_through_any_carrier(
        client, database, make_case, monkeypatch, kind, special_first, carrier):
    if kind in ("direct", "bank39"):  # v179 and v181 are an earlier program's readings
        earlier_program(monkeypatch)
    case_id = make_case(f"Synthetic special again {kind} {special_first} {carrier}")
    special, table = _by_original("direct" if kind == "direct" else "bank39", "same")
    files = [special, table] if special_first else [table, special]
    outcome = (2, 0, 0) if kind == "direct" else (1, 0, 0)
    for name, blob in files:
        _import(client, case_id, name, blob)
    assert _outcome(database, case_id) == outcome
    held = 0
    for name, blob in files:
        _again(client, case_id, carrier, name, blob)
        # An archive reads the bank workbook's own name otherwise than the file alone (F62): its row waits, no money added.
        # So does the other file's where the workbook holds the payment both write; where the table holds it, neither.
        held += kind == "bank39" and carrier in ("zip", "directory") and special_first
        assert _outcome(database, case_id) == (*outcome[:2], held), (carrier, name)


@pytest.mark.parametrize("earlier", [False, True], ids=["current", "earlier-program"])
def test_a_bank_workbook_through_the_directory_then_alone_adds_nothing(client, database, make_case, monkeypatch, earlier):
    """B1: the same bytes through the directory entry, which resolves the accounts (F62), then as a
    single upload: one physical row of one original, never two payments (3beacb1: 2, no dot). Both
    entries read it alike now (F85) and the later row is a duplicate; the readings of v181 and the
    directory differed, and the row was held there until its number and balance told it."""
    from test_folder_evidence import accepted
    if earlier:
        earlier_program(monkeypatch)
    case_id = make_case("Synthetic bank workbook directory then alone")
    special, _ = _by_original("bank39", "same")
    accepted(client, case_id, [special], scope_bank=None)
    _import(client, case_id, *special)
    assert _outcome(database, case_id) == (1, 0, 0)
