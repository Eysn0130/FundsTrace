"""A rule-proven destination is checked against its original before adoption (F32), through the public API.

The product reads the destination's original row and the column its
counterparty came from, with the same verdict as the manual check. The
result is written back to the record: when the original supports it the
record is verified, with no request from the review. The manual check stays
for viewing and gives the same answer.
"""
from contextlib import contextmanager
from pathlib import Path
import tempfile
import pytest

from package_formats import uncelled, without_cells
from test_counterparty_terminals import LI, WANG, ZHANG, statement as terminal_statement
from test_counterparty_terminals import imported as terminal_imported
from test_proven_destinations import A, B, C, D, closed, imported, rows_by, statement, trace


def record(client, cid, anchor, flow_id):
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"})
    assert review.status_code == 200, review.text
    token = review.json()["review"]["token"]
    response = client.get(f"/api/context/{anchor}/record/{flow_id}", params={"case_id": cid},
                          headers={"X-FundsTrace-Review": token})
    assert response.status_code == 200, response.text
    return response.json(), token, review.json()["analysis_revision"]


def test_a_proven_destination_is_verified_without_a_request(client, make_case):
    cid = make_case("SYN verified destination")
    imported(client, cid, closed(A, ("2026-05-07 09:00:00", B, "进", "100.00"),
                                 ("2026-05-07 11:00:00", D, "出", "100.00"),
                                 ("2026-05-07 12:00:00", B, "进", "30.00"),
                                 ("2026-05-07 13:00:00", C, "出", "30.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    anchor, destination = ids[(B, A, "100.00")], ids[(A, D, "100.00")]
    assert trace(client, cid, anchor)["picked_ids"] == [destination]
    value, token, revision = record(client, cid, anchor, destination)
    written = value["verification"]
    assert (written["business_status"], written["evidence_status"], written["candidate"]) == (
        "verified", "supported", "account")
    assert (written["citation"]["source_row"], written["citation"]["column"]) == (4, 4)
    # The manual check of the same column agrees; another column is refuted and stays pending.
    path = f"/api/context/{anchor}/record/{destination}/verify"
    body = {"case_id": cid, "analysis_revision": revision, "candidate": "account", "citation": written["citation"]}
    same = client.post(path, json=body, headers={"X-FundsTrace-Review": token})
    assert same.status_code == 200, same.text
    assert (same.json()["business_status"], same.json()["evidence_status"]) == ("verified", "supported")
    wrong = client.post(path, json={**body, "citation": {**written["citation"], "column": 5}},
                        headers={"X-FundsTrace-Review": token})
    assert (wrong.json()["business_status"], wrong.json()["evidence_status"]) == ("pending", "refuted")
    # An unproved candidate was never adopted, so nothing was written for it.
    assert record(client, cid, anchor, ids[(A, C, "30.00")])[0].get("verification") is None


def test_a_terminal_without_a_counterparty_column_stays_pending(client, make_case, monkeypatch):
    cid = make_case("SYN terminal verification")
    terminal_imported(client, cid, terminal_statement(
        ["2026-03-03 09:00:00", ZHANG, "张三", WANG, "王五", "进", "100.00", "CNY", "转入"],
        ["2026-03-03 10:00:00", ZHANG, "张三", "", "", "出", "80.00", "CNY", "ATM取现"],
        ["2026-03-03 12:00:00", ZHANG, "张三", LI, "李四", "出", "20.00", "CNY", "转账"],
    ))
    client.post("/api/main-accounts", json={"case_id": cid, "account": ZHANG})
    ids = rows_by(client, cid)
    anchor = ids[(WANG, ZHANG, "100.00")]
    from test_proven_destinations import drawn_by_amount
    # No balances: the payments are drawn by their sum, as before v38.
    with drawn_by_amount(monkeypatch):
        assert set(trace(client, cid, anchor)["picked_ids"]) == {ids[(ZHANG, "", "80.00")], ids[(ZHANG, LI, "20.00")]}
        cash = record(client, cid, anchor, ids[(ZHANG, "", "80.00")])[0]["verification"]
        assert (cash["business_status"], cash["evidence_status"]) == ("pending", "insufficient")
        account = record(client, cid, anchor, ids[(ZHANG, LI, "20.00")])[0]["verification"]
        assert account["business_status"] == "verified"


def traced_case(client, make_case, name):
    """A proven destination (verified on adoption) and an undecided step (a dot) on the default canvas."""
    from test_proven_destinations import E
    cid = make_case(name)
    imported(client, cid, closed(A, ("2026-05-10 09:00:00", B, "进", "100.00"),
                                    ("2026-05-10 10:00:00", D, "出", "100.00"),
                                    ("2026-05-10 11:00:00", E, "进", "50.00"),
                                    ("2026-05-10 12:00:00", C, "出", "50.00"),
                                    ("2026-05-10 13:00:00", D, "出", "50.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    traced = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(ids[(B, A, "100.00")]), int(ids[(E, A, "50.00")])],
                                                   "direction": "target", "x": 5})
    assert traced.status_code == 200, traced.text
    return cid


def state(client, case):
    """Canvas membership, dots and the marks of the drawn records, by original facts rather than IDs."""
    from test_proven_destinations import graph
    rows = rows_by(client, case)
    names = {value: key for key, value in rows.items()}
    value = graph(client, case)
    dots = sorted(names[item["anchor_id"]] for item in value["trace_pending"])
    anchor = rows[(B, A, "100.00")]
    marks = {}
    for flow_id in map(str, value["tracked_ids"]):
        if flow_id != anchor:
            written = record(client, case, anchor, flow_id)[0].get("verification")
            marks[names[flow_id]] = written and (written["business_status"], written["evidence_status"], written["reason"])
    return sorted(names[str(key)] for key in value["tracked_ids"]), dots, marks


def restore(client, content):
    response = client.post("/api/cases/import", files={"file": ("derived.fundcase", content)})
    assert response.status_code == 200, response.text
    return response.json()["case_id"]


def rewrite(content, change):
    import io
    import zipfile
    source, target = zipfile.ZipFile(io.BytesIO(content)), io.BytesIO()
    with zipfile.ZipFile(target, "w") as archive:
        for item in source.infolist():
            data = change(item.filename, source.read(item.filename))
            if data is not None:
                archive.writestr(item.filename, data)
    from package_formats import resealed
    return resealed(target.getvalue())


def receipts(content):
    """The carried receipts of a package, without the case's own IDs."""
    import io
    import json
    import zipfile
    from app import duckdb_engine
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        meta = json.loads(archive.read("meta.json"))
        if "trace_verifications.parquet" not in archive.namelist():
            return meta, []
        data = archive.read("trace_verifications.parquet")
    with _spill(data) as path, duckdb_engine.connect() as con:
        rows = con.execute("select verifier,source_sha256,member_path,member_sha256,source_row,receipt_json "
                           "from read_parquet(?)", [path]).fetchall()
    return meta, sorted((verifier, sha, member, member_sha, row, json.loads(text)["evidence_status"],
                         json.loads(text)["candidate"], json.loads(text)["citation"]["column"])
                        for verifier, sha, member, member_sha, row, text in rows)


@contextmanager
def _spill(data):
    """A package member as a temporary Parquet file, removed afterwards."""
    with tempfile.TemporaryDirectory(prefix="syn-receipts-") as directory:
        path = Path(directory) / "member.parquet"
        path.write_bytes(data)
        yield str(path)


VERIFIED = ("verified", "supported", "registered_counterparty_column")
UNAVAILABLE = ("pending", "insufficient", "original_unavailable")


def test_a_package_round_trip_keeps_dots_marks_and_membership(client, make_case):
    """Verification evidence travels in the package (the trace_state layer); the dot is derived again."""
    from test_proven_destinations import E
    cid = traced_case(client, make_case, "SYN carried verification")
    before = state(client, cid)
    assert before == (sorted([(B, A, "100.00"), (A, D, "100.00"), (E, A, "50.00")]), [(E, A, "50.00")],
                      {(A, D, "100.00"): VERIFIED, (E, A, "50.00"): None})
    package = client.get(f"/api/cases/{cid}/export").content
    meta, carried = receipts(package)
    assert uncelled(meta)[0] == 11 and "trace_state" in meta["layers"] and meta["base_format"] in range(2, 8) and len(carried) == 1
    restored = restore(client, package)
    assert state(client, restored) == before
    restored_ids = rows_by(client, restored)
    written = record(client, restored, restored_ids[(B, A, "100.00")], restored_ids[(A, D, "100.00")])[0]["verification"]
    assert written["restored_from_package"] is True and written["anchor_id"] == restored_ids[(B, A, "100.00")]
    # Export -> restore -> export carries the same evidence again.
    again = client.get(f"/api/cases/{restored}/export").content
    assert receipts(again) == (receipts(again)[0], carried) and receipts(again)[0]["layers"] == meta["layers"]
    assert state(client, restore(client, again)) == before


TRACE_MEMBERS = {"trace_verifications.parquet", "trace_pending.parquet", "untracked_flows.parquet", "trace_judgments.parquet",
                 "trace_requests.parquet", "trace_status.parquet", "trace_unfinished.parquet", "trace_party_refusals.parquet"}


def older_package(content):
    """The same case as a package before the trace_state layer: no tracing tables, its other layers kept."""
    import json

    def older(name, data):
        if name in TRACE_MEMBERS:
            return None
        if name == "meta.json":
            from app.case_packages import PACKAGE_LAYERS
            meta = json.loads(data)
            layers = [layer for layer in meta.pop("layers", []) if layer != "trace_state"]
            if layers:
                meta.update(layers=layers, format=max(PACKAGE_LAYERS[layer] for layer in layers))
            else:
                meta["format"] = meta.pop("base_format", meta["format"])
            return json.dumps(meta).encode()
        return data
    return rewrite(content, older)


def test_an_older_package_restores_exactly_its_saved_canvas(client, make_case):
    """B4: a package before format 10 restores its canvas as saved; nothing is drawn, marked or decided again."""
    cid = traced_case(client, make_case, "SYN older package")
    before = state(client, cid)
    restored = restore(client, older_package(client.get(f"/api/cases/{cid}/export").content))
    tracked, dots, marks = state(client, restored)
    assert tracked == before[0]
    # An older package carries no dots and no verification evidence.
    assert (dots, marks) == ([], {key: None for key in before[2]})


def test_a_tampered_receipt_is_not_trusted(client, make_case, database):
    """A receipt whose original row identity no longer matches reads pending; the restore still succeeds."""
    from app import duckdb_engine
    cid = traced_case(client, make_case, "SYN tampered receipt")
    before = state(client, cid)

    def tampered(name, data):
        if name != "trace_verifications.parquet":
            return data
        with _spill(data) as source, duckdb_engine.connect() as con:
            target = source + ".out.parquet"
            # The receipt now claims another physical row of the same original.
            con.execute(f"copy (select * replace (source_row + 1 as source_row) from read_parquet('{source}')) to '{target}' (format parquet)")
            return Path(target).read_bytes()
    cases = database.q_raw("select count(*) n from cases")[0]["n"]
    restored = restore(client, rewrite(client.get(f"/api/cases/{cid}/export").content, tampered))
    assert database.q_raw("select count(*) n from cases")[0]["n"] == cases + 1
    tracked, dots, marks = state(client, restored)
    assert (tracked, dots) == before[:2]
    assert marks == {**before[2], (A, D, "100.00"): UNAVAILABLE}


def test_tracing_state_is_a_declared_layer(client, make_case, database):
    """H3: the trace_state layer is declared in meta.json; declared, it brings all its tables,
    undeclared, none; a number below its own, an unknown layer, a missing declaration from
    format 10 on and a format newer than this program are refused."""
    import json
    cid = traced_case(client, make_case, "SYN trace layer")
    package = client.get(f"/api/cases/{cid}/export").content

    def meta_change(**values):
        def change(name, data):
            if name != "meta.json":
                return data
            meta = json.loads(data)
            for key, value in values.items():
                if value is None:
                    meta.pop(key, None)
                else:
                    meta[key] = value
            return json.dumps(meta).encode()
        return change

    def without(members):
        return lambda name, data: None if name in members else data
    cases = database.q_raw("select count(*) n from cases")[0]["n"]
    broken = [rewrite(package, meta_change(format=9)), rewrite(package, meta_change(layers=None)),
              rewrite(package, meta_change(layers=["trace_state", "unknown"])),
              rewrite(package, meta_change(layers=[])),
              rewrite(package, without(TRACE_MEMBERS)), rewrite(package, without({"trace_judgments.parquet"}))]
    for content in broken:
        response = client.post("/api/cases/import", files={"file": ("broken.fundcase", content)})
        assert response.status_code == 400, response.text
    from app.case_packages import LATEST_FORMAT
    newer = client.post("/api/cases/import", files={"file": ("newer.fundcase", rewrite(package, meta_change(format=LATEST_FORMAT + 1)))})
    assert newer.status_code == 400 and "较新" in newer.json()["detail"]
    assert database.q_raw("select count(*) n from cases")[0]["n"] == cases
    # The layer's own number carries it.
    assert client.post("/api/cases/import", files={"file": ("ahead.fundcase", rewrite(without_cells(package), meta_change(format=11)))}).status_code == 200


def chain_case(client, make_case, name):
    """B and C are main accounts; after C's import A→B→C is on the default canvas."""
    from test_proven_destinations import imported as own_imported, main_book
    cid = make_case(name)
    own_imported(client, cid, main_book(B, "2026-05-05"), "b.csv", mark_own=True)
    own_imported(client, cid, main_book(C, "2026-05-05"), "c.csv", mark_own=True)
    return cid


def canvas(client, case):
    from test_proven_destinations import graph
    names = {value: key for key, value in rows_by(client, case).items()}
    value = graph(client, case)
    return sorted(names[str(key)] for key in value["tracked_ids"]), sorted(names[item["anchor_id"]] for item in value["trace_pending"])


def test_a_restore_never_draws_what_the_saved_canvas_does_not_show(client, make_case):
    """B4 (a): the user cleared the default canvas before export; the restore keeps it empty."""
    cid = chain_case(client, make_case, "SYN cleared canvas")
    assert canvas(client, cid)[0]
    assert client.delete("/api/graph", params={"case_id": cid}).status_code == 200
    restored = restore(client, client.get(f"/api/cases/{cid}/export").content)
    assert canvas(client, restored) == canvas(client, cid) == ([], [])


def test_a_restore_adds_no_dot_the_case_did_not_have(client, make_case):
    """B4 (b): an undecided inflow the user only put on the canvas, never traced, gets no dot from a restore."""
    from test_proven_destinations import E
    cid = make_case("SYN untraced inflow")
    imported(client, cid, statement(A, ("2026-05-17 09:00:00", B, "进", "100.00"),
                                    ("2026-05-17 10:00:00", D, "出", "100.00"),
                                    ("2026-05-17 11:00:00", E, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    anchor = int(rows_by(client, cid)[(B, A, "100.00")])
    assert client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [anchor]}).status_code == 200
    before = canvas(client, cid)
    assert before[1] == []
    for content in (client.get(f"/api/cases/{cid}/export").content, older_package(client.get(f"/api/cases/{cid}/export").content)):
        assert canvas(client, restore(client, content)) == before


def test_a_carried_dot_that_no_longer_matches_is_decided_again(client, make_case):
    """B4: a dot bound to other original rows is not trusted; the restored ledger decides it again."""
    from app import duckdb_engine
    cid = traced_case(client, make_case, "SYN tampered dot")
    before = canvas(client, cid)

    def tampered(name, data):
        if name != "trace_pending.parquet":
            return data
        with _spill(data) as source, duckdb_engine.connect() as con:
            target = source + ".out.parquet"
            con.execute(f"copy (select * replace ('{{}}' as identities, 'no_exact_amount' as reason) "
                        f"from read_parquet('{source}')) to '{target}' (format parquet)")
            return Path(target).read_bytes()
    restored = restore(client, rewrite(client.get(f"/api/cases/{cid}/export").content, tampered))
    from test_proven_destinations import graph
    assert canvas(client, restored) == before
    # Decided again: the real reason, not the tampered one.
    assert [item["reason"] for item in graph(client, restored)["trace_pending"]] == ["several_exact_amounts"]


def test_a_verified_mark_holds_while_its_original_row_does(client, make_case):
    """Low 6: a later, unrelated import changes the analysis revision, not the receipt's original row."""
    cid = traced_case(client, make_case, "SYN receipt survives writes")
    before = state(client, cid)
    imported(client, cid, statement(C, ("2026-05-18 09:00:00", D, "进", "7.00")), "other.csv")
    assert state(client, cid)[2] == before[2]


def test_a_large_batch_of_long_rows_is_verified_row_for_row(client, database, make_case):
    """Mid 2: the destinations' rows together exceed one read's page budget; each is still read and verified."""
    from test_proven_destinations import HEADER
    cid = make_case("SYN long rows")
    long_text = "长" * 16000
    lines = [HEADER + ",备注,余额", f"2026-05-18 08:00:00,{A},甲,{B},乙,进,1.00,CNY,转入,,0.00"]
    for index in range(70):
        counter = f"62220000{90000000 + index}"
        lines.append(f"2026-05-19 {index // 60 + 8:02d}:{index % 60:02d}:00,{A},甲,{B},乙,进,{100 + index}.00,CNY,转入,,{100 + index}.00")
        lines.append(f"2026-05-19 {index // 60 + 8:02d}:{index % 60:02d}:30,{A},甲,{counter},丁,出,{100 + index}.00,CNY,{long_text},{long_text},0.00")
    imported(client, cid, ("\n".join(lines) + "\n").encode(), "long.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    anchors = [row["id"] for row in database.q_raw("select id from flows where case_id=? and payee_account=? and amount>1 order by id", [cid, A])]
    assert len(anchors) == 70
    response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": anchors, "direction": "target", "x": 1})
    assert response.status_code == 200, response.text
    detail = response.json()["detail"]
    assert all(item["decision"]["status"] == "proven" for item in detail)
    destinations = [item["picked_ids"][0] for item in detail]
    statuses = {record(client, cid, str(item["anchor_id"]), item["picked_ids"][0])[0]["verification"]["business_status"]
                for item in detail[:3] + detail[-3:]}
    assert statuses == {"verified"} and len(set(destinations)) == 70


def test_a_two_ended_destination_is_verified_against_its_original(client, make_case, monkeypatch):
    """Low 2: a two-ended table's destination reads its own payee column; never "original unavailable".
    Such a table has no balances: the payment is one drawn by its amount before v38."""
    from test_two_ended_tracing import A as P, B as Q, C as R, imported as two_imported, two_ended, flow_ids
    from test_proven_destinations import drawn_by_amount
    cid = make_case("SYN two-ended verification")
    two_imported(client, cid, two_ended())
    client.post("/api/main-accounts", json={"case_id": cid, "account": Q})
    ids = flow_ids(client, cid)
    with drawn_by_amount(monkeypatch):
        detail = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(ids[(P, Q)])], "direction": "target",
                                                       "x": 1}).json()["detail"][0]
        assert detail["picked_ids"] == [ids[(Q, R)]]
        written = record(client, cid, ids[(P, Q)], ids[(Q, R)])[0]["verification"]
        assert (written["business_status"], written["citation"]["column"], written["citation"]["source_row"]) == ("verified", 4, 3)


def test_a_malformed_receipt_refuses_the_package(client, make_case, database):
    """Low 3: a null or array receipt is no receipt; the package is refused whole, as format 9 refuses nulls."""
    from app import duckdb_engine
    cid = traced_case(client, make_case, "SYN malformed receipt")
    package = client.get(f"/api/cases/{cid}/export").content
    cases = database.q_raw("select count(*) n from cases")[0]["n"]
    for value in ("null", "'[1]'"):
        def broken(name, data, value=value):
            if name != "trace_verifications.parquet":
                return data
            with _spill(data) as source, duckdb_engine.connect() as con:
                target = source + ".out.parquet"
                con.execute(f"copy (select * replace ({value}::varchar as receipt_json) from read_parquet('{source}')) "
                            f"to '{target}' (format parquet)")
                return Path(target).read_bytes()
        response = client.post("/api/cases/import", files={"file": ("broken.fundcase", rewrite(package, broken))})
        assert response.status_code == 400, response.text
    assert database.q_raw("select count(*) n from cases")[0]["n"] == cases


def test_a_package_with_readings_and_tracing_state_round_trips(client, database, make_case):
    """Both declared layers in one package: the readings and the tracing state come back, and again."""
    import json
    cid = traced_case(client, make_case, "SYN readings and trace")
    before = state(client, cid)
    readings = sorted(row["readings_json"] for row in database.q_raw(
        "select readings_json from import_sources where case_id=? and readings_json is not null", [cid]))
    assert readings, "the synthetic statement records how it was read"
    package = client.get(f"/api/cases/{cid}/export").content
    meta, carried = receipts(package)
    assert uncelled(meta) == (11, ["readings", "trace_state"])
    restored = restore(client, package)
    assert state(client, restored) == before
    assert sorted(row["readings_json"] for row in database.q_raw(
        "select readings_json from import_sources where case_id=? and readings_json is not null", [restored])) == readings
    again = client.get(f"/api/cases/{restored}/export").content
    assert receipts(again) == (receipts(again)[0], carried) and receipts(again)[0]["layers"] == meta["layers"]
    # Without the tracing layer, the same case is a readings package (format 10).
    older = older_package(package)
    assert uncelled(json.loads(__import__("zipfile").ZipFile(__import__("io").BytesIO(older)).read("meta.json"))) == (10, ["readings"])
    assert restore(client, older)


@pytest.mark.parametrize("value,registered,expected", [
    ("SYN-6222-0001", "SYN-6222-0001", "same"),
    ("6222 0000 1111 2222", "6222000011112222", "same"),
    ("'6222000011112222", "6222000011112222", "same"),
    ('="6222000011112222"', "6222000011112222", "same"),
    ("6222-0000-1111-22", "6222-0000-1111-2-2", "unknown"),
    ("6222000011112222", "6222000011113333", "other"),
    ("6222********2222", "6222000011112222", "unknown"),
    ("6.222E+15", "6222000011112222", "unknown"),
    ("000000", "6222000011112222", "unknown"),
    ("合成丙公司", "合成丁公司", "other"),
    ("000123456789", "123456789", "unknown"),            # leading zeros a display format may write
    ("pay.user@SYN.example", "pay.user@syn.example", "unknown"),
    ("pay_user.1", "pay-user-1", "unknown"),
    ("'SYN_ID_9", "SYN_ID_9", "same"),
    ('="SYN/ID/9"', "SYN/ID/9", "same"),
    ("SYN_ID_9", "SYN_ID_8", "other"),
])
def test_an_original_counterparty_cell_supports_refutes_or_leaves_open(value, registered, expected):
    """v11: a different number written in full refutes; a spelling of the same number supports."""
    from app.services import trace_review
    assert trace_review._identifier_match(value, registered) == expected


@pytest.mark.parametrize("number,kind", [(D, "account"), ("4111111111111111", "card")])
def test_a_joint_account_or_card_column_verifies_by_the_written_shape(client, make_case, number, kind):
    """A counterparty column headed 交易对方账卡号 writes an account or a card: the cell's shape names it."""
    cid = make_case(f"SYN joint counterparty column {kind}")
    content = closed(A, ("2026-05-07 09:00:00", B, "进", "100.00"),
                     ("2026-05-07 11:00:00", D, "出", "100.00"))
    content = content.replace("对方账号".encode(), "交易对方账卡号".encode(), 1).replace(D.encode(), number.encode())
    imported(client, cid, content, "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    anchor, destination = ids[(B, A, "100.00")], ids[(A, number, "100.00")]
    assert trace(client, cid, anchor)["picked_ids"] == [destination]
    written = record(client, cid, anchor, destination)[0]["verification"]
    assert (written["evidence_status"], written["candidate"]) == ("supported", kind)
