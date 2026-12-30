"""Membership checks for packages containing historical pair answers."""
from io import BytesIO
import json
import zipfile

import pytest
from fastapi import HTTPException

from app import analysis_snapshot, case_packages, db, duckdb_engine, mirror_pairs as mirror
from test_cross_source_support import register, withdraw, cold_reopen
from test_mirror_pending_groups import LATER, setup, pending, decide, upper, payee, export_import
from package_formats import package_meta, resealed
from test_funds_projection import flow
from test_mirror_missing_members import _remember


def _decision_case(make_case):
    cid = make_case("SYN historical decision layer")
    db.q_raw("select nextval('flow_seq') from range(6)")
    for i in (1, 2, 5, 6):
        flow(db, cid, i)
    _remember(cid, "prior", 1, [1], [2])
    _remember(cid, "replacement", 2, [1], [4])
    _remember(cid, "separate", 3, [5], [6], verdict="separate")
    analysis_snapshot.invalidate(cid, refresh_source_index=False)
    return cid


def _rewrite(package, tmp_path, *, meta_change=None, selected=None):
    with zipfile.ZipFile(BytesIO(package)) as src:
        data = {name: src.read(name) for name in src.namelist()}
    if meta_change:
        meta = json.loads(data["meta.json"])
        meta_change(meta)
        data["meta.json"] = json.dumps(meta).encode()
    if selected:
        key = "answer_links.parquet"
        before, after = tmp_path / "before.parquet", tmp_path / "after.parquet"
        before.write_bytes(data[key])
        with duckdb_engine.connect(config={"threads": 1}) as writer:
            writer.sql(f"select {selected} from read_parquet(?)", params=[str(before)]).write_parquet(str(after))
        data[key] = after.read_bytes()
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dest:
        for name, content in data.items():
            dest.writestr(name, content)
    return resealed(buf.getvalue())


def test_inconsistent_history_membership_is_refused_before_allocating_a_case(database, make_case, tmp_path):
    cid = _decision_case(make_case)
    package, _ = case_packages.export_package(cid)
    meta = package_meta(package)
    layer = "answer_journal_62d3_v2"
    assert meta["format"] == 13 and set(meta["layers"]) == {layer}
    before = db.q_raw("select id from cases order by id")
    for change in (lambda m: m.update(format=12),
                   lambda m: m["layers"].remove(layer),
                   lambda m: m["layers"].append("mirror"),
                   lambda m: m["layers"].append("mirror_history_62d3_v1")):
        with pytest.raises(HTTPException) as error:
            case_packages.import_package(_rewrite(package, tmp_path, meta_change=change))
        assert error.value.status_code == 400 and "层" in error.value.detail
    for expression in ("* exclude (former_record)", "* replace (false as former_record)",
                       "* replace (true as former_record)", "* replace (null::boolean as former_record)",
                       "* replace (cast(former_record as varchar) as former_record)"):
        with pytest.raises(HTTPException) as error:
            case_packages.import_package(_rewrite(package, tmp_path, selected=expression))
        assert error.value.status_code == 400 and "同笔" in error.value.detail
    assert db.q_raw("select id from cases order by id") == before
    assert mirror.valid_decision_ids(cid) == ["separate"]


def test_restoring_reserves_only_the_number_and_never_reuses_it_for_a_new_row(database, make_case):
    cid = _decision_case(make_case)
    restored = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
    missing, = db.q_raw("""select m.flow_id from mirror_history_members m
        anti join flows f on f.case_id=m.case_id and f.id=m.flow_id
        where m.case_id=? and m.decision_id='replacement'""", [restored])
    assert db.q_raw("select count(*) n from flows where case_id=?", [restored]) == [{"n": 4}]
    old = mirror._standing(restored)[0]
    assert len(old) == 1 and list(old.values()) == [("separate", "separate")]
    next_id = db.q_raw("select nextval('flow_seq') n")[0]["n"]
    assert next_id > missing["flow_id"]
    flow(db, restored, next_id)
    assert mirror._standing(restored)[0] == old
    assert not mirror._user_paired(restored, {next_id})


def test_a_missing_endpoint_may_have_displaced_another_missing_endpoint(database, make_case):
    cid = _decision_case(make_case)
    _remember(cid, "last", 4, [3], [4])
    assert not mirror._user_paired(cid, {1})
    content, _ = case_packages.export_package(cid)
    restored = case_packages.import_package(content)["case_id"]
    held = db.q_raw("select id from flows where case_id=?", [restored])
    assert len(held) == 4
    assert not mirror._user_paired(restored, {r["id"] for r in held})
    assert mirror.valid_decision_ids(restored) == ["separate"]


@pytest.mark.parametrize("verdict", ["same", "separate"])
def test_user_evidence_survives_a_package_between_withdrawal_and_reupload(
        client, database, make_case, verdict):
    cid, sources = setup(client, make_case, "SYN withdrawal between decisions", ["2026-01-02 10:00:00"], [LATER])
    group, = pending(client, cid)["mirror_pending"]
    assert decide(client, cid, group, verdict).status_code == 200
    key, = mirror.valid_decision_ids(cid)
    expected = (1, "100.00", 1) if verdict == "same" else (2, "200.00", 0)
    assert upper(client, cid) == expected
    assert withdraw(client, cid, sources[1]) == 200
    assert upper(client, cid) == (1, "100.00", 0)
    assert not mirror.valid_decision_ids(cid)
    content, restored = export_import(client, cid)
    meta = package_meta(content)
    assert meta["format"] == 13
    assert "answer_journal_62d3_v2" in meta["layers"] and "mirror" not in meta["layers"]
    assert not db.q_raw("select 1 from mirror_decision_members where case_id=?", [restored])
    assert db.q_raw("select count(distinct flow_id) n from mirror_history_members where case_id=?",
                    [restored]) == [{"n": 2}]
    cold_reopen(database)
    assert upper(client, restored) == (1, "100.00", 0)
    record, = db.q_raw("select id from flows where case_id=?", [restored])
    assert mirror._user_paired(restored, {record["id"]}) == (verdict == "same")
    assert not mirror.valid_decision_ids(restored)
    assert not pending(client, restored)["mirror_pending"]

    source = register(client, restored, payee(LATER))
    assert upper(client, restored) == expected
    assert mirror.valid_decision_ids(restored) == [key]
    assert not pending(client, restored)["mirror_pending"]
    # The answer was rebound by original position, not by a reused id.
    bindings = mirror.decision_members(restored, [key])
    assert len({i for _, i, *_ in bindings}) == 2
    assert {side for _, _, side, *_ in bindings} == {"payer", "payee"}
    assert any(row[3] == source["source_id"] and row[2] == "payee" for row in bindings)
    assert withdraw(client, restored, source) == 200
    assert upper(client, restored) == (1, "100.00", 0)
    assert not mirror.valid_decision_ids(restored)


def test_history_requires_the_recorded_source_and_the_right_original_position(
        client, database, make_case, tmp_path):
    cid, sources = setup(client, make_case, "SYN answer origins", ["2026-01-02 10:00:00"], [LATER])
    group, = pending(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    assert withdraw(client, cid, sources[1]) == 200
    data, _ = case_packages.export_package(cid)
    assert package_meta(data)["format"] == 13
    before = db.q_raw("select id from cases order by id")
    bad = {
        "digest": "case when former_record then repeat('0',64) else sha256 end as sha256",
        "position": "source_row+cast(former_record as integer) as source_row",
        "live position": "source_row+cast(not former_record as integer) as source_row",
        "reading": "case when former_record then 'different' else parser_version end as parser_version",
        "digest lost": "case when former_record then null else sha256 end as sha256",
        "live origin lost": ("case when former_record then source_id else '' end as source_id,"
                             "case when former_record then source_row else 0 end as source_row,"
                             "case when former_record then sha256 else '' end as sha256,"
                             "case when former_record then parser_version else '' end as parser_version"),
        "swapped": "case when former_record then max(source_id) filter (not former_record) over ()"
                   " else max(source_id) filter (former_record) over () end as source_id",
    }
    admitted = []
    for i, (name, change) in enumerate(bad.items()):
        folder = tmp_path / str(i)
        folder.mkdir()
        changed = _rewrite(data, tmp_path, selected=f"* replace ({change})")
        try:
            case_packages._validate_package(changed, folder)
        except HTTPException as error:
            assert error.status_code == 400 and "同笔" in error.detail
        else:
            admitted.append(name)
    assert db.q_raw("select id from cases order by id") == before
    assert admitted == []
    assert upper(client, cid) == (1, "100.00", 0)
    assert not mirror.valid_decision_ids(cid)


def test_inactive_answers_do_not_create_a_live_layer_or_extra_live_members(database, make_case):
    """A withdrawn source without a replacement. No original row binds."""
    cid = make_case("SYN one side")
    db.q_raw("select nextval('flow_seq') from range(3)")
    flow(db, cid, 1)
    _remember(cid, "on-hold", 1, [1], [2], verdict="separate")
    assert not mirror.valid_decision_ids(cid)
    data, _ = case_packages.export_package(cid)
    meta = package_meta(data)
    with zipfile.ZipFile(BytesIO(data)) as content:
        assert "mirror" not in meta.get("layers", ())
        assert not any(name.startswith("mirror_") for name in content.namelist())
    restored = case_packages.import_package(data)["case_id"]
    assert not mirror.valid_decision_ids(restored)
    assert not db.q_raw("select 1 from mirror_decision_members where case_id=?", [restored])
    assert db.q_raw("select count(*) n from flows where case_id=?", [restored]) == [{"n": 1}]


def test_a_partial_batch_keeps_just_the_current_exclusion_in_the_live_member_table(database, make_case):
    cid = make_case("SYN a separate neighbour left")
    db.q_raw("select nextval('flow_seq') from range(3)")
    for row in (1, 2):
        flow(db, cid, row)
    _remember(cid, "single", 1, [1], [2], verdict="separate")
    _remember(cid, "extended", 2, [1], [2, 3], verdict="separate")
    assert mirror.valid_decision_ids(cid) == ["extended"]
    for _ in range(2):
        cid = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
        assert mirror.valid_decision_ids(cid) == ["extended"]
        assert db.q_raw("""select decision_id,count(distinct flow_id) n from mirror_decision_members
            where case_id=? group by decision_id order by decision_id""", [cid]) == [{"decision_id": "extended", "n": 2}]
        assert list(mirror._standing(cid)[0].values()) == [("separate", "extended")]
