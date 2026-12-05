"""A case package splits a table larger than the member limit into ordered parts (F61).

The member limit stays as it is: a table that would exceed it is written as
several Parquet members listed in meta.json with each part's rows, bytes and
digest, and an import checks the list and joins the parts in order. Parts are
one layer of the layered formats ("chunked_members", beside "mirror" and
"same_side"): declared in "layers", checked on their own, over a recorded
base format. A case within the limit is written exactly as before. Synthetic
statements only; the limits are lowered so a small case needs several parts.
"""
import hashlib
import io
import json
import zipfile

import pytest

from app import case_packages
from test_cross_source_support import register
from test_mirror_pending_groups import decide
from test_mirror_verdict_durability import into, out

HEADER = "交易时间,本方账号,对方账号,交易金额,收付标志,币种\n"


def statement(rows, start=0):
    lines = [f"2026-0{1 + (i // 28) % 9}-{1 + i % 28:02d} {i % 24:02d}:{i % 60:02d}:00,000SYN-A,000SYN-{i % 97:04d},"
             f"{1 + i % 900}.{i % 100:02d},{'收' if i % 2 else '支'},{'USD' if i % 11 == 0 else 'CNY'}"
             for i in range(start, start + rows)]
    return "statement.csv", (HEADER + "\n".join(lines) + "\n").encode()


def build(client, make_case, rows=1500):
    cid = make_case("Synthetic case too large for one member")
    register(client, cid, statement(rows))
    register(client, cid, out("payer.csv", ("2026-11-01 09:00:00", "1.00", "999.00"), ("2026-11-03", "100.00", "899.00")))
    register(client, cid, into("payee.csv", ("2026-11-01 09:30:00", "2.00", "502.00"), ("2026-11-03 15:00:00", "100.00", "602.00")))
    flows = [int(item["id"]) for item in client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": flows}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": "000SYN-A", "name": "合成本方"}).status_code == 200
    return cid


def facts(client, database, cid):
    """What a round trip must keep: counts, money by currency, sources, canvas and verdicts."""
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    sources = database.q_raw("""
        select cast(f.amount as varchar) amount,f.currency,f.trade_time,f.payer_account,f.payee_account,
               s.filename,r.member_path,r.source_row,r.disposition,fs.disposition link
        from flows f join flow_sources fs on fs.case_id=f.case_id and fs.flow_id=f.id
        join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        where f.case_id=? order by all""", [cid])
    records = database.q_raw("""select s.filename,r.member_path,r.source_row,r.disposition,r.reason_code,r.details_json
        from import_records r join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        where r.case_id=? order by all""", [cid])
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    return {"count": stats["funds"]["count"], "totals": stats["funds"]["totals"], "sources": sources, "records": records,
            "tracked": database.q("select count(*) n from tracked_flows where case_id=?", [cid])[0]["n"],
            "canvases": [row["name"] for row in database.q_raw("select name from canvases where case_id=? order by name", [cid])],
            "pending": len(graph["mirror_pending"]), "edges": len(graph["edges"]),
            "verdicts": database.q_raw("select verdict from mirror_decisions where case_id=? order by seq", [cid]),
            "mains": database.q_raw("select account,name from main_accounts where case_id=? order by all", [cid])}


@pytest.fixture
def small_members(monkeypatch):
    """A member limit a 1,500-row journal exceeds, so the journal needs several parts."""
    monkeypatch.setattr(case_packages, "MAX_PACKAGE_MEMBER_BYTES", 96 * 1024)
    monkeypatch.setattr(case_packages, "PART_BYTES", 48 * 1024)


def exported(client, cid):
    response = client.get(f"/api/cases/{cid}/export")
    assert response.status_code == 200, response.text
    return response.content


def contents(package):
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        return json.loads(archive.read("meta.json")), {info.filename: archive.read(info.filename) for info in archive.infolist()}


def rebuilt(meta, members, order=None):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("meta.json", json.dumps(meta, ensure_ascii=False))
        for name in order or [name for name in members if name != "meta.json"]:
            archive.writestr(name, members[name])
    return stream.getvalue()


def imported(client, package):
    return client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package)})


def test_a_table_beyond_the_member_limit_travels_in_ordered_parts_and_round_trips(
        client, database, make_case, small_members):
    cid = build(client, make_case)
    before = facts(client, database, cid)
    package = exported(client, cid)
    meta, members = contents(package)
    # The synthetic statements record the table structure reading: the readings layer travels too.
    assert (meta["format"], meta["layers"]) == (case_packages.CHUNKED_FORMAT, ["mirror", "readings", "chunked_members"])
    assert meta["base_format"] in (2, 3, 4, 5, 6, 7)
    parts = meta["parts"]["import_records"]
    assert len(parts) >= 3 and "import_records.parquet" not in members
    assert [part["name"] for part in parts] == [f"import_records.part-{n:04d}.parquet" for n in range(1, len(parts) + 1)]
    for part in parts:
        assert len(members[part["name"]]) <= case_packages.MAX_PACKAGE_MEMBER_BYTES
        assert hashlib.sha256(members[part["name"]]).hexdigest() == part["sha256"]
    assert sum(part["rows"] for part in parts) == len(before["records"])
    restored = imported(client, package)
    assert restored.status_code == 200, restored.text
    assert facts(client, database, int(restored.json()["case_id"])) == before
    # The restored case exports and imports again alike.
    again = imported(client, exported(client, int(restored.json()["case_id"])))
    assert again.status_code == 200, again.text
    assert facts(client, database, int(again.json()["case_id"])) == before


def test_a_case_within_the_member_limit_keeps_its_format_and_members(client, database, make_case):
    cid = build(client, make_case, rows=40)
    meta, members = contents(exported(client, cid))
    # As the exporter without parts writes it: the same-pair and readings layers, no parts.
    assert (meta["format"], meta["layers"]) == (case_packages.READINGS_FORMAT, ["mirror", "readings"]) and "parts" not in meta
    assert "import_records.parquet" in members and not any(".part-" in name for name in members)


def tamper(meta, members, how):
    meta = json.loads(json.dumps(meta))
    members = dict(members)
    parts = meta["parts"]["import_records"]
    if how == "missing":
        members.pop(parts[1]["name"])
    elif how == "extra":
        members[f"import_records.part-{len(parts) + 1:04d}.parquet"] = members[parts[0]["name"]]
    elif how == "unlisted":
        parts.pop()
    elif how == "reordered":
        parts[0], parts[1] = parts[1], parts[0]
    elif how == "renamed":
        parts[0]["name"], parts[1]["name"] = parts[1]["name"], parts[0]["name"]
    elif how == "swapped":
        first, second = parts[0]["name"], parts[1]["name"]
        members[first], members[second] = members[second], members[first]
    elif how == "digest":
        parts[0]["sha256"] = "0" * 64
    elif how == "rows":
        parts[0]["rows"] += 1
    elif how == "whole":
        members["import_records.parquet"] = members[parts[0]["name"]]
    elif how == "unknown_table":
        meta["parts"]["synthetic_table"] = [dict(parts[0], name="synthetic_table.part-0001.parquet")]
        members["synthetic_table.part-0001.parquet"] = members[parts[0]["name"]]
    elif how == "single_part":
        meta["parts"]["import_records"] = parts[:1]
        for part in parts[1:]:
            members.pop(part["name"])
    elif how == "plain_format":
        meta["format"] = 8
        meta.pop("layers")
    elif how == "no_base_format":
        meta.pop("base_format")
    elif how == "undeclared":
        meta["layers"].remove("chunked_members")
    elif how == "declared_without_list":
        meta.pop("parts")
    elif how == "unknown_layer":
        meta["layers"].append("synthetic_layer")
    elif how == "low_format":
        meta["format"] = case_packages.READINGS_FORMAT
    elif how == "no_layers":
        meta.pop("layers")
    elif how == "too_many_parts":
        meta["parts"]["import_records"] = (parts * case_packages.MAX_TABLE_PARTS)[:case_packages.MAX_TABLE_PARTS + 1]
    elif how == "bytes":
        parts[0]["bytes"] += 1
    return rebuilt(meta, members)


@pytest.mark.parametrize("how", ["missing", "extra", "unlisted", "reordered", "renamed", "swapped", "digest", "rows",
                                 "whole", "unknown_table", "single_part", "plain_format", "no_base_format",
                                 "undeclared", "declared_without_list", "unknown_layer", "low_format", "too_many_parts",
                                 "bytes", "no_layers"])
def test_a_package_whose_parts_do_not_match_their_list_is_refused_whole(
        client, database, make_case, small_members, how):
    cid = build(client, make_case)
    meta, members = contents(exported(client, cid))
    cases = database.q("select count(*) n from cases")[0]["n"]
    refused = imported(client, tamper(meta, members, how))
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"].startswith("案件包无效")
    assert database.q("select count(*) n from cases")[0]["n"] == cases


def test_a_package_from_a_newer_version_says_so(client, database, make_case):
    cid = build(client, make_case, rows=40)
    meta, members = contents(exported(client, cid))
    meta = {**meta, "format": case_packages.CHUNKED_FORMAT + 1}
    refused = imported(client, rebuilt(meta, members))
    assert refused.status_code == 400
    assert "较新版本生成" in refused.json()["detail"]


def test_a_member_beyond_the_limit_is_refused(client, database, make_case, small_members, monkeypatch):
    cid = build(client, make_case)
    package = exported(client, cid)
    cases = database.q("select count(*) n from cases")[0]["n"]
    monkeypatch.setattr(case_packages, "MAX_PACKAGE_MEMBER_BYTES", 1024)
    refused = imported(client, package)
    assert refused.status_code == 400 and "成员大小" in refused.json()["detail"]
    assert database.q("select count(*) n from cases")[0]["n"] == cases


def test_a_package_the_disk_cannot_hold_is_refused_with_the_space_it_needs(client, database, make_case, monkeypatch):
    import shutil
    cid = build(client, make_case, rows=40)
    package = exported(client, cid)
    cases = database.q("select count(*) n from cases")[0]["n"]
    monkeypatch.setattr(shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(10 ** 12, 10 ** 12 - 1024, 1024))
    refused = imported(client, package)
    assert refused.status_code == 409 and refused.json()["detail"].startswith("磁盘剩余空间不足：导入此案件包约需 ")
    assert database.q("select count(*) n from cases")[0]["n"] == cases
    assert not list((database.DATA_DIR / "package-work").iterdir())  # its workspace is gone


def test_parts_travel_beside_the_mirror_and_same_side_layers(client, database, make_case, small_members, monkeypatch):
    """Every layer this version knows, in one package: parts, same-pair and same-side decisions, readings.

    The trace state layer (U2) joins this regression when it merges.
    """
    import test_same_side_pending
    from test_same_side_pending import A2, C2, REVIEW_FILES, _decide, _import, _numbered
    # The numbered payments only: the case has more flows than one page.
    monkeypatch.setattr(test_same_side_pending, "_flows", lambda client, cid: client.get(
        f"/api/v1/cases/{cid}/flows", params={"account": "SYN-PAY-A", "page_size": 100}).json()["items"])
    cid = build(client, make_case)
    for name in ("A.csv", "B.csv", "C.csv"):
        _import(client, cid, name, _numbered(REVIEW_FILES[name]))
    assert _decide(client, cid, [A2[0], C2[0]], "separate").status_code == 200
    judged = database.q_raw("select verdict,scope from same_side_decisions where case_id=? order by seq", [cid])
    before = facts(client, database, cid)
    meta, members = contents(exported(client, cid))
    assert meta["layers"] == ["mirror", "same_side", "readings", "chunked_members"]
    restored = imported(client, rebuilt(meta, members))
    assert restored.status_code == 200, restored.text
    new_case = int(restored.json()["case_id"])
    assert facts(client, database, new_case) == before
    assert database.q_raw("select verdict,scope from same_side_decisions where case_id=? order by seq", [new_case]) == judged
    cases = database.q("select count(*) n from cases")[0]["n"]
    # Each layer on its own: same-side tables without their declaration, or the declaration without them;
    # the readings column without its declaration.
    undeclared = {**meta, "layers": ["mirror", "readings", "chunked_members"]}
    missing = {name: data for name, data in members.items() if not name.startswith(("same_side_", "source_number_"))}
    unread = {**meta, "layers": ["mirror", "same_side", "chunked_members"]}
    for broken in (rebuilt(undeclared, members), rebuilt(meta, missing), rebuilt(unread, members)):
        refused = imported(client, broken)
        assert refused.status_code == 400, refused.text
    assert database.q("select count(*) n from cases")[0]["n"] == cases


def test_a_workspace_a_stopped_process_left_is_removed_at_the_next_start(database):
    root = database.DATA_DIR / "package-work"
    root.mkdir(exist_ok=True)
    left = root / "import-synthetic1"
    left.mkdir()
    (left / "flows.parquet").write_bytes(b"synthetic")
    stray = root / "not-registered"
    stray.mkdir()
    database.x("insert into package_workspaces(name,run_id,created_at) values ('import-synthetic1','earlier-run',current_timestamp)")
    case_packages.recover_workspaces()
    assert not left.exists() and stray.exists()  # only what was registered
    assert database.q("select count(*) n from package_workspaces")[0]["n"] == 0


def test_a_newer_package_is_named_newer_before_its_members_are_checked(client, database, make_case):
    """A later version's package may carry members this one does not know: it is answered as newer."""
    import io
    import zipfile
    cid = build(client, make_case, rows=40)
    meta, members = contents(exported(client, cid))
    cases = database.q("select count(*) n from cases")[0]["n"]
    newer = {**meta, "format": case_packages.LATEST_FORMAT + 1}
    for payload in (rebuilt(newer, {**members, "synthetic_future.parquet": b"x"}),
                    rebuilt({**meta, "layers": [*meta.get("layers", []), "synthetic_future"]},
                            {**members, "synthetic_future.parquet": b"x"})):
        refused = imported(client, payload)
        assert refused.status_code == 400 and "案件包由较新版本生成，请升级后再导入" in refused.text, refused.text
        assert "格式之外的文件" not in refused.text
    # Missing or broken metadata stays an invalid package.
    for meta_bytes in (None, b"{broken"):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            if meta_bytes is not None:
                archive.writestr("meta.json", meta_bytes)
            for name, data in members.items():
                if name != "meta.json":
                    archive.writestr(name, data)
            archive.writestr("synthetic_future.parquet", b"x")
        refused = imported(client, stream.getvalue())
        assert refused.status_code == 400 and refused.json()["detail"].startswith("案件包无效")
        assert "较新版本" not in refused.text
    assert database.q("select count(*) n from cases")[0]["n"] == cases
