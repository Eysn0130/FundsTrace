"""H1 (review of 8fd8bad; design in docs/import-lifecycle.md): answers of a case upgraded from 99d0198.

The reviewer's four reproductions, before and after the case is read anew:

1. one table, 支付唯一编号 SYN-A0001 on rows 行号 1 and 2, judged one payment;
2. the same two rows without a number (行号 only), judged one payment;
3. x with SYN-A0001 on two rows and y with SYN-A0001 on one row, one pair
   judged one payment;
4. case 1, then C.csv (SYN-A001, which may be SYN-A0001).

On 99d0198 they are 100, 100, 200 with a dot; df74368 opened them as 200, 200
and 300 without a dot (same_side_groups empty, the answers invisible), and
C.csv brought the hidden answer back. Before the reread the former rows keep
the relations (same-side policy v4) and the answers they had, so an upgrade
changes no money; after it ruling D3 decides, an answer that conflicts with
it or whose relation no longer forms is dormant and shown on the records
(``same_side_dormant`` of ``/api/context``), and C.csv never revives it.

The former database is built in the shape 99d0198 persisted (``app/db.py``
there), each table and column as follows; every row is synthetic:

- ``flows``, ``flow_sources``, ``import_records``, ``import_members``,
  ``import_sources``, ``import_source_operations``: written by this build's
  import with each physical row booked as its own posting, as 99d0198 kept
  rows told apart only by their ordinal (and equal rows of one file) apart;
  ``import_sources.readings_json`` is cleared, as 99d0198 had no readings;
- ``source_number_cells`` (case_id, source_id, member_path, source_row,
  header_row, header_width, column_index, heading, literal, kind) and
  ``source_number_members`` (case_id, source_id, member_path): read from the
  retained originals by the startup backfill, as 99d0198's import stored them;
- ``same_side_decisions`` (case_id, decision_id, seq, verdict, actor, policy,
  created_at_utc, supersedes, scope) and ``same_side_decision_members``
  (case_id, decision_id, side, source_sha256, source_size, member_path,
  member_sha256, source_row, flow_id): written directly, policy
  ``same-side-pending-v4``, each side naming its original row by source
  digest and size, member path and digest and physical row, as 99d0198 did;
- ``same_side_state`` (case_id, policy, numbers_version): ``same-side-pending-v4``
  and ``2``, so this build's startup (``same_side_pairs.ensure``) reads the case
  as an upgraded one.

The reread is the F44 mechanism, not merged yet: here each former source is
withdrawn and the same bytes imported again by this build (TODO: replace with
F44's reread once it is on main).
"""
import pytest

from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _flows, _import, _table
from test_recheck_carriers import _paid
from test_same_side_pending import _withdraw

LISTED = [*PAYMENT_HEAD, "支付唯一编号", "行号"]
X = ("x.csv", _table([LISTED, [*PAYMENT_ROW, "SYN-A0001", "1"], [*PAYMENT_ROW, "SYN-A0001", "2"]], "csv"))
BARE = ("x.csv", _table([[*PAYMENT_HEAD, "行号"], [*PAYMENT_ROW, "1"], [*PAYMENT_ROW, "2"]], "csv"))
Y = ("y.csv", _table([LISTED, [*PAYMENT_ROW, "SYN-A0001", "1"]], "csv"))
C = ("C.csv", _table([[*PAYMENT_HEAD, "支付唯一编号"], [*PAYMENT_ROW, "SYN-A001"]], "csv"))


def _former_import(client, case_id, file, monkeypatch):
    """Each physical row its own posting, as 99d0198 booked these rows."""
    from app import importer
    from app.services import import_posting_overlap

    def every_row_apart(case, plan, rows, *args, **options):
        for row in rows:
            position = row["_source_row"]
            plan.setdefault("_card_posting_keys", {})[position] = (
                importer.DISTINCT_REFERENCE, f"99d0198-{file[0]}-{position}", None, position)
        return set()

    with monkeypatch.context() as former:
        former.setattr(import_posting_overlap, "held_rows", every_row_apart)
        result = _import(client, case_id, *file)
    assert result["ok"] == result["total"]


def _as_former(database, case_id):
    database.x("update import_sources set readings_json=null where case_id=?", [case_id])
    database.x("""insert into same_side_state(case_id,policy,numbers_version) values (?,'same-side-pending-v4','2')
                  on conflict(case_id) do update set policy=excluded.policy,numbers_version=excluded.numbers_version""",
               [case_id])


def _start():
    from app import same_side_pairs
    same_side_pairs.ensure()


def _identity(database, case_id, file, row):
    """(source digest, size, member path, member digest, physical row, flow) of one original row."""
    [found] = database.q_raw("""select s.sha256,s.size_bytes,r.member_path,m.sha256 member_sha256,r.source_row,fs.flow_id
        from import_sources s join import_records r on r.case_id=s.case_id and r.source_id=s.source_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        where s.case_id=? and s.filename=? and r.source_row=?""", [case_id, file, row])
    return found


def _former_answer(database, case_id, seq, left, right, verdict):
    decision_id = f"syn-99d0198-{seq}"
    database.x("""insert into same_side_decisions(case_id,decision_id,seq,verdict,actor,policy,created_at_utc,supersedes,scope)
                  values (?,?,?,?,'user','same-side-pending-v4',timestamp '2026-12-01 08:00:00',null,'pair')""",
               [case_id, decision_id, seq, verdict])
    for side, (file, row) in (("left", left), ("right", right)):
        found = _identity(database, case_id, file, row)
        database.x("""insert into same_side_decision_members(case_id,decision_id,side,source_sha256,source_size,member_path,
                          member_sha256,source_row,flow_id) values (?,?,?,?,?,?,?,?,?)""",
                   [case_id, decision_id, side, found["sha256"], found["size_bytes"], found["member_path"],
                    found["member_sha256"], found["source_row"], found["flow_id"]])


def _former_case(client, database, make_case, monkeypatch, files, answers):
    """A case 99d0198 wrote: ``files`` imported, ``answers`` ((file, row), (file, row), verdict) given."""
    case_id = make_case(f"Synthetic 99d0198 {'-'.join(file[0] for file in files)} {len(answers)}")
    for file in files:
        _former_import(client, case_id, file, monkeypatch)
    for seq, (left, right, verdict) in enumerate(answers, 1):
        _former_answer(database, case_id, seq, left, right, verdict)
    _as_former(database, case_id)
    _start()
    return case_id


def _reread(client, database, case_id, files):
    """TODO(F44): the reread replaces each former source by the same bytes read anew."""
    for source in database.q_raw("""select o.source_id,o.batch_id from import_source_operations o
            join import_sources s on s.case_id=o.case_id and s.source_id=o.source_id
            where o.case_id=? and o.active and s.readings_json is null""", [case_id]):
        _withdraw(client, case_id, ({"import_id": source["source_id"]}, {"batch_id": source["batch_id"]}))
    for file in files:
        _import(client, case_id, *file)


def _dormant(client, case_id):
    """``{(reason, verdict)}`` of the answers ``/api/context`` lists on the records as not applying now."""
    flows = [int(item["id"]) for item in _flows(client, case_id)]
    canvas = client.post("/api/canvases/from-flows", json={"case_id": case_id, "name": "synthetic review",
                                                          "flow_ids": flows, "snapshot": {}})
    assert canvas.status_code == 200, canvas.text
    found = set()
    for flow_id in flows:
        context = client.get(f"/api/context/{flow_id}", params={"case_id": case_id, "review": True,
                                                               "canvas_id": canvas.json()["canvas_id"]})
        assert context.status_code == 200, context.text
        found |= {(note["reason"], note["verdict"]) for note in context.json()["same_side_dormant"]}
    return found


CASES = {
    # case: (files, answers, before the reread, after it, dormant after it)
    "1-one-number-two-rows": ([X], [(("x.csv", 2), ("x.csv", 3), "same")],
                              (1, "100.00", []), (1, "100.00", []), set()),
    "2-two-rows-no-number": ([BARE], [(("x.csv", 2), ("x.csv", 3), "same")],
                             (1, "100.00", []), (2, "200.00", []), {("rule_changed", "same")}),
    "3-two-files": ([X, Y], [(("x.csv", 2), ("y.csv", 2), "same")],
                    (2, "200.00", [1]), (1, "100.00", []), set()),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_an_upgraded_case_keeps_its_money_until_it_is_read_anew_and_then_shows_what_changed(
        client, database, make_case, monkeypatch, case):
    files, answers, before, after, dormant = CASES[case]
    case_id = _former_case(client, database, make_case, monkeypatch, files, answers)
    assert _paid(client, case_id) == before
    assert _dormant(client, case_id) == set()
    _reread(client, database, case_id, files)
    assert _paid(client, case_id) == after
    assert _dormant(client, case_id) == dormant


def test_c_csv_beside_an_upgraded_case_forms_new_pairs_and_shows_the_answer_it_applies(
        client, database, make_case, monkeypatch):
    """Case 4 before the reread: the former answer applies to the relation it was given on, shown as
    judged; C.csv forms new open pairs (2 payments, 200, a dot), never a silent change of the answer."""
    case_id = _former_case(client, database, make_case, monkeypatch, [X], [(("x.csv", 2), ("x.csv", 3), "same")])
    _import(client, case_id, *C)
    count, total, pending = _paid(client, case_id)
    assert (count, total, len(pending)) == (2, "200.00", 1)
    assert _dormant(client, case_id) == set()


def test_c_csv_never_revives_a_dormant_former_answer(client, database, make_case, monkeypatch):
    """Case 2 read anew, then C.csv: C may hold the number either row lacks, so it pairs with both
    (3 payments, 300, a dot); the former "same" between the two rows stays dormant, shown with the
    relation it was given on, since that relation (rows of one list apart by their ordinal) is gone."""
    case_id = _former_case(client, database, make_case, monkeypatch, [BARE], [(("x.csv", 2), ("x.csv", 3), "same")])
    _reread(client, database, case_id, [BARE])
    _import(client, case_id, *C)
    count, total, pending = _paid(client, case_id)
    assert (count, total, len(pending)) == (3, "300.00", 1)
    assert _dormant(client, case_id) == {("rule_changed", "same")}
