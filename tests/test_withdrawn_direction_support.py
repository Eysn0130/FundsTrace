"""An answer belongs to its source. A withdrawal can replay a retained original, never an absent one."""
from app import account_identity
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen
from test_direction_values import reread, values
from test_folder_evidence import complete
from test_identity_dedup_p0 import _flows, _sources
from test_mirror_pending_groups import export_import
from test_posting_prints import counted
from test_row_direction_answer import HEAD, OTHER, OWN, line, settle
from test_withdrawal_rejudge import sources, unjudged, withdraw


FIRST = (line(2, "甲", "50.00"), line(3, "乙", "70.00"))
SECOND = (*FIRST, line(8, "乙", "9.13"))


def _load(client, case, name, lines):
    data = "\n".join((HEAD, *lines, "")).encode()
    view = preview(client, case, data, name)
    ready = reread(client, case, view, direction_values=values({"甲": "in", "乙": "out"}, column=6))
    job = complete(client, case, ready.raise_for_status().json(), ready=True)
    assert job["stage"] == "done", job
    return job["result"]


def _check(client, database, case, direction, support=None):
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    expected = [("SYN3", OWN, OTHER, "70.00", "CNY"), ("SYN8", OWN, OTHER, "9.13", "CNY")]
    if direction:
        payer, payee = (OTHER, OWN) if direction == "in" else (OWN, OTHER)
        expected.insert(0, ("SYN2", payer, payee, "50.00", "CNY"))
    assert counted(client, case) == (len(expected), [("CNY", "129.13" if direction else "79.13")])
    rows = sorted(_flows(client, case), key=lambda row: row["trade_no"])
    assert [(r["trade_no"], r["payer_account"], r["payee_account"], r["amount"], r["currency"])
            for r in rows] == expected
    if support is not None:
        assert support
        for number, row in enumerate(rows, 2):
            assert sorted((s["source_id"], s["member_row"]) for s in _sources(client, case, row["id"])) == [
                (source, number) for source in sorted(support)]


def test_withdrawal_replays_the_same_registration_only_with_its_original(client, database, make_case):
    case = int(make_case("Synthetic direction support"))
    base = f"/api/v1/cases/{case}"
    selected = _load(client, case, "a.csv", FIRST)
    active = settle(client, database, case, "out", row=2)
    second = _load(client, case, "b.csv", SECOND)
    assert second["table_summary"]["reason_counts"]["direction_answered_elsewhere"] == 1
    original = second["source_id"]
    metadata = f"{base}/sources/{original}/metadata"
    before = client.get(metadata).raise_for_status().json()
    # An answer changed the registration since selection, even though it kept the batch.
    assert client.get(f"{base}/sources/{active}/metadata").json()["active_batch_id"] == selected["batch_id"]
    stale = client.delete(f"{base}/sources/{selected['source_id']}/operation",
                          params={"expected_batch_id": selected["batch_id"]})
    assert stale.status_code == 409
    _check(client, database, case, "out")
    _, archived = export_import(client, case)
    archived = int(archived)

    assert "import_again" not in withdraw(client, database, case, "a")
    _check(client, database, case, "in", [original])
    assert unjudged(client, case) == (0, [])
    assert client.get(metadata).raise_for_status().json() == before
    result = client.get(f"{base}/imports/{original}").raise_for_status().json()["result"]
    assert (result["source_id"], result["batch_id"], result["ok"], result["rows_dup"],
            result["table_summary"]["unresolved"]) == (original, second["batch_id"], 3, 0, 0)
    answered = settle(client, database, case, "out", row=2)
    _check(client, database, case, "out", [answered])
    reverted = settle(client, database, case, None, row=2)
    _check(client, database, case, "in", [reverted])

    # Restoring before withdrawal has no b.csv bytes. Keep its hold visible, never invent a payment.
    _check(client, database, archived, "out")
    # A package carries the batch, but has no upload session for the original-source menu.
    [gone] = database.q_raw("""select batch_id from import_source_operations where case_id=? and active
        and source_id=?""", [archived, sources(database, archived)["a.csv"]])
    outcome = client.delete(f"/api/batches/{gone['batch_id']}", params={"case_id": archived})
    assert outcome.raise_for_status().json()["import_again"] == {"filenames": ["b.csv"]}
    _check(client, database, archived, None)
    assert unjudged(client, archived) == (1, [("b.csv", "source_judged_beside_withdrawn")])
    # A package says so too: the restored case cannot judge the file again either.
    _, again = export_import(client, archived)
    assert unjudged(client, again) == unjudged(client, archived)
    _check(client, database, case, "in", [reverted])


def test_two_later_uploads_of_the_same_rows_keep_both_supports_after_withdrawal(client, database, make_case):
    case = int(make_case("Synthetic repeated surviving file"))
    _load(client, case, "a.csv", FIRST)
    settle(client, database, case, "out", row=2)
    kept = [_load(client, case, name, SECOND)["source_id"] for name in ("b.csv", "copy.csv")]
    _check(client, database, case, "out")
    assert "import_again" not in withdraw(client, database, case, "a")
    _check(client, database, case, "in", kept)
    _, restored = export_import(client, case)
    restored_sources = sources(database, restored)
    assert set(restored_sources) == {"b.csv", "copy.csv"}
    _check(client, database, restored, "in", restored_sources.values())
    assert "import_again" not in withdraw(client, database, case, "b")
    _check(client, database, case, "in", kept[1:])
    withdraw(client, database, case, "copy")
    cold_reopen(database)
    assert counted(client, case) == (0, [])
    _check(client, database, restored, "in", restored_sources.values())
