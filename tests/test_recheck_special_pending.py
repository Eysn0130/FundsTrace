"""Coordinator ruling 2026-12-04, item 1: a row left pending is visible, also beside a special source.

A source read through its originals (direct CSV v179, bank 39-column workbook
v181) or a trial table (v95) proves its own rows copies of registered rows by
comparing originals. Beside a plain table's row under the same numbers that
it does not prove a copy, the later row was held in silence (no payment, no
dot); under numbers that may be one, both rows counted without a dot. Both
are pending now, like any other pending pair: each row counted, a dot on the
pair (2+1 later). Every row is synthetic.
"""
import pytest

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
    Now both give (2, 1, 0) in either order: two payments, one pending pair, nothing held."""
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
    assert _outcome(database, case_id) == (2, 1, 0)


@pytest.mark.parametrize("kind", ["direct", "bank39"])
def test_a_special_source_uploaded_again_stays_one_payment_without_a_dot(client, database, make_case, kind):
    """Control: the same bytes again are proved copies of their own rows; nothing pending."""
    case_id = make_case(f"Synthetic special again {kind}")
    special, _ = _by_original("direct" if kind == "direct" else "bank39", "same")
    _import(client, case_id, *special)
    _import(client, case_id, *special)
    assert _outcome(database, case_id) == (1, 0, 0)
