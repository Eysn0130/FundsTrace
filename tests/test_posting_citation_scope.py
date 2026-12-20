"""Synthetic source links require an uncited identifier in both physical regions."""
import pytest

from app import import_preview_cache
from app.services import import_posting_overlap as overlap, imports
from test_automatic_table_import import preview
from test_cross_source_support import (
    CNY_USD, base_rows, cold_reopen, csv_carrier, flows, funds, register, withdraw, workbook_carrier,
)
from test_folder_evidence import archive, complete
from test_table_contract_lifecycle import source_records


def _zip(rows, name):
    return name + ".zip", archive([(name + ".csv", csv_carrier(rows)[1])])


def _links(client, cid, fid):
    page = client.get(f"/api/v1/cases/{cid}/flows/{fid}/sources").raise_for_status().json()
    assert page["total"] == len(page["items"])
    return sorted((s["source_id"], s["member_row"], s["observation_flow_id"]) for s in page["items"])


def _row(client, cid, source, number):
    [record] = [r for r in source_records(client, cid, source["source_id"]) if r["source_row"] == number]
    return record["disposition"], record["reason_code"], record["flow_id"]


@pytest.mark.parametrize("excerpt_first", [False, True])
@pytest.mark.parametrize("suffix,note", [
    ("", ""), ("\t", ""), (" ", ""), ("", "PUBLIC-3仅用于查询前笔，不是本笔流水号"),
], ids=["clean", "tab", "space", "cited"])
def test_excerpt_checks_both_original_regions(client, database, make_case, excerpt_first, suffix, note):
    cid = make_case()
    rows = base_rows()
    rows[1]["交易流水号"] += suffix
    if note:
        rows[2]["备注"] = note  # Outside the excerpt and not a competing payment.
    full, part = _zip(rows, "all"), _zip(rows[:2], "part")
    first, second = (part, full) if excerpt_first else (full, part)
    prior = register(client, cid, first)
    incoming = register(client, cid, second)
    fid = prior["rows"][3]["flow_id"]
    assert fid
    expected = ("unresolved", "conflicting_field", None) if note else ("duplicate", "transaction_valid", fid)
    links = [(prior["source_id"], 3, fid)]
    if not note:
        links.append((incoming["source_id"], 3, fid))
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
        assert funds(client, cid) == (4, CNY_USD)
        payment = flows(client, cid)["PUBLIC-3"]
        assert (payment["id"], payment["currency"], payment["amount"]) == (fid, "CNY", "13.44")
        assert _row(client, cid, prior, 3) == ("imported", "transaction_valid", fid)
        assert (_row(client, cid, incoming, 3), _links(client, cid, fid)) == (expected, sorted(links))
        # The neighbouring, independently proved payment still gets both sources.
        other = prior["rows"][2]["flow_id"]
        assert other and other != fid
        assert _links(client, cid, other) == sorted((s["source_id"], 2, other) for s in (prior, incoming))

    assert withdraw(client, cid, incoming) == 200
    cold_reopen(database)
    assert _links(client, cid, fid) == [(prior["source_id"], 3, fid)]
    assert funds(client, cid) == ((2, [{"currency": "CNY", "amount": "53.65"}]) if excerpt_first else (4, CNY_USD))
    assert withdraw(client, cid, prior) == 200
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("suffix", ["\t", " "])
def test_padded_number_in_both_table_carriers(client, make_case, suffix):
    cid = make_case()
    rows = base_rows()
    for row in rows:
        row["交易流水号"] += suffix
    first = register(client, cid, csv_carrier(rows))
    second = register(client, cid, workbook_carrier(rows))
    assert funds(client, cid) == (4, CNY_USD)
    for n in (2, 3, 4, 5):
        fid = first["rows"][n]["flow_id"]
        assert _row(client, cid, second, n) == ("duplicate", "transaction_valid", fid)
        assert _links(client, cid, fid) == sorted((s["source_id"], n, fid) for s in (first, second))


@pytest.mark.parametrize("case", ["same-row", "address", "in-number", "padded-group", "partial-group", "group-veto"])
def test_only_the_physical_identifier_occurrence_is_exempt(client, make_case, case):
    cid = make_case()
    rows = base_rows()
    rows[1]["交易流水号"] = "00a_B/3-9.7"
    if case == "same-row":
        rows[1]["备注"] = "00a_B/3-9.7"
    elif case == "address":
        rows[3]["备注"] = "第3行流水号仅用于查询上一笔"
    elif case == "in-number":
        rows[3]["交易流水号"] = "OTHER-5（另见00a_B/3-9.7）"
    else:
        if case == "padded-group":
            rows[1]["交易流水号"] = " 00a_B/3-9.7\t"
        rows[0]["交易流水号"] = rows[1]["交易流水号"]
        if case == "group-veto":
            rows[3]["备注"] = "第2行流水号仅用于查询上一笔"
    prior = register(client, cid, _zip(rows, "full"))
    part = rows[1:2] if case == "partial-group" else rows[:2]
    incoming = register(client, cid, _zip(part, "excerpt"))
    assert funds(client, cid) == (4, CNY_USD)
    if case == "padded-group":
        assert prior["rows"][2]["flow_id"] != prior["rows"][3]["flow_id"]
        url = f"/api/v1/cases/{cid}/imports/{incoming['source_id']}/review"
        page = client.get(url, params={"member_path": "excerpt.csv", "view": "all"}).raise_for_status().json()
        assert [[c["value"] for c in r["original"] if c["column"] == 17] for r in page["items"]] == [
            [" 00a_B/3-9.7\t"], [" 00a_B/3-9.7\t"]]
    for n in ((2, 3) if case in ("padded-group", "group-veto") else (3,)):
        fid = prior["rows"][n]["flow_id"]
        pos = n - 1 if case == "partial-group" else n
        expected = [(prior["source_id"], n, fid)]
        if case == "padded-group":
            assert _row(client, cid, incoming, pos) == ("duplicate", "transaction_valid", fid)
            expected.append((incoming["source_id"], pos, fid))
        else:
            assert _row(client, cid, incoming, pos) == ("unresolved", "conflicting_field", None)
        assert _links(client, cid, fid) == sorted(expected)


@pytest.mark.parametrize("kind", ["full-first", "excerpt-first", "identical"])
def test_citation_does_not_disprove_a_physical_replay(client, make_case, kind):
    cid = make_case()
    rows = base_rows()
    rows[2]["备注"] = "PUBLIC-3仅用于查询前笔，不是本笔流水号"
    prior = register(client, cid, csv_carrier(rows[:2] if kind == "excerpt-first" else rows))
    other = rows[:2] if kind == "full-first" else rows
    incoming = register(client, cid, ("another.csv", csv_carrier(other)[1]))
    fid = prior["rows"][3]["flow_id"]
    assert funds(client, cid) == (4, CNY_USD)
    if kind == "identical":
        assert _row(client, cid, incoming, 3) == ("duplicate", "transaction_valid", fid)
        assert _links(client, cid, fid) == sorted((s["source_id"], 3, fid) for s in (prior, incoming))
    else:
        assert _row(client, cid, incoming, 3) == ("unresolved", "conflicting_field", None)
        assert _links(client, cid, fid) == [(prior["source_id"], 3, fid)]


def test_completed_number_index_cannot_attest_to_changed_original(client, database, make_case):
    cid = make_case()
    rows = base_rows()
    name, raw = _zip(rows, "full")
    prior = register(client, cid, (name, raw))
    sid = prior["source_id"]
    fid = prior["rows"][3]["flow_id"]
    assert database.q_raw("select 1 from source_number_members where case_id=? and source_id=?", [cid, sid])
    path = imports._path(sid, ".zip")
    assert path.read_bytes() == raw
    part_name, part = _zip(rows[:2], "excerpt")
    # Only this test's isolated synthetic copy changes. The stored index
    # cannot attest to the intact table or the absence of other citations.
    path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    try:
        view = preview(client, cid, part, part_name)
        assert view["table_summary"]["reason_counts"] == {"registered_original_unreadable": 2}
        import_preview_cache.discard(view["import_id"])
        job = complete(client, cid, view)
        assert job["stage"] == "done"
        result = job["result"]
        assert (result["ok"], result["rows_dup"]) == (0, 0)
        cold_reopen(database)
        assert _row(client, cid, result, 3) == ("unresolved", "registered_original_unreadable", None)
        assert _links(client, cid, fid) == [(sid, 3, fid)]
        assert funds(client, cid) == (4, CNY_USD)
    finally:
        path.write_bytes(raw)
    assert withdraw(client, cid, result) == 200
    current = register(client, cid, (part_name, part))
    assert _row(client, cid, current, 3) == ("duplicate", "transaction_valid", fid)
    assert _links(client, cid, fid) == sorted((s["source_id"], 3, fid) for s in (prior, current))
    assert funds(client, cid) == (4, CNY_USD)


def test_unindexed_carrier_still_contributes_its_other_rows(client, database, make_case):
    cid = make_case()
    rows = base_rows()
    rows[3]["备注"] = "PUBLIC-3仅用于查询前笔，不是本笔流水号"
    prior = register(client, cid, _zip(rows, "full"))
    sid = prior["source_id"]
    for table in ("source_number_members", "source_number_cells", "source_number_unnamed"):
        database.x(f"delete from {table} where case_id=? and source_id=?", [cid, sid])
    incoming = register(client, cid, _zip(rows[:2], "excerpt"))
    fid = prior["rows"][3]["flow_id"]
    assert funds(client, cid) == (4, CNY_USD)
    assert _row(client, cid, incoming, 3) == ("unresolved", "conflicting_field", None)
    assert _links(client, cid, fid) == [(sid, 3, fid)]
    assert _row(client, cid, incoming, 2) == ("duplicate", "transaction_valid", prior["rows"][2]["flow_id"])


def test_padding_only_exempts_the_identifier_itself_in_the_posting_reading():
    # The old reading and the summary mapping proof treat the padding as
    # note text. New posting proofs must still see the other token inside it.
    rows = [["00a_B/3-9.7"], ["\tX-00a_B/3-9.7 "], [" 0A_4.5 "], ["P2 "], [" 0A_4.5仅供查询 "]]

    def statuses(**options):
        index = overlap._RegionCitations(rows, 1, len(rows), {0}, **options)
        return [index.status(n, r, 0, [(0, r[0])]) for n, r in enumerate(rows, 1)]

    assert statuses(legacy_citations=False) == [
        "reference_in_note", "exclusive", "reference_in_note", "short_reference", "reference_in_note"]
    assert statuses() == statuses(legacy_citations=True) == [
        "reference_in_note", "reference_in_note", "reference_in_note", "short_reference", "reference_in_note"]


@pytest.mark.parametrize("separate", [False, True], ids=["one-container", "two-uploads"])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("padding", [("", ""), (" ", ""), ("\t", " \t")])
def test_opposite_books_keep_their_own_number_balance_and_source(
        client, make_case, database, separate, reverse, padding):
    from test_cross_source_support import posting
    from test_source_ledger import add_source

    cid = make_case()
    sides = [("one.csv", "000810", "000820", "001-Aa/81", "支", "43.44"),
             ("two.csv", "000820", "000810", "001-Bb/19", "收", "19.01")]
    members = []
    for (name, own, peer, ref, direction, balance), pad in zip(sides, padding):
        row = posting(ref + pad, "2032-06-07 09:00:00", "13.44", direction, counter=peer,
                      本方账号=own, 本方卡号="", 交易余额=balance)
        members.append((name, csv_carrier([row])[1]))
    if reverse:
        members.reverse()
    for i, bundle in enumerate([[m] for m in members] if separate else [members]):
        add_source(client, cid, archive(bundle), f"part-{i}.zip")
    # These are observations. The separate mirror decision may still be open.
    actual = database.q_raw("""select r.member_path,r.disposition,f.trade_no,f.self_account,f.payer_account,
            f.payee_account,f.amount,f.balance,f.currency
        from import_records r left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id
            and s.source_row=r.record_no
        left join flows f on f.id=s.flow_id and f.case_id=s.case_id where r.case_id=? order by r.member_path""",[cid])
    assert [(r["member_path"], r["disposition"], r["trade_no"], r["self_account"], r["payer_account"],
             r["payee_account"], str(r["amount"]), str(r["balance"]), r["currency"]) for r in actual] == [
        (name, "imported", ref, own, "000810", "000820", "13.44", balance, "CNY")
        for name, own, _, ref, _, balance in sides]


def test_only_the_recorded_number_can_explain_padding():
    def apart(a, b, *, left="交易流水号", right="交易流水号", recorded=None, status="exclusive"):
        def cell(h, v):
            return (1, False, (), (h, v), None, None, None, 1, status, (None, 1, v.strip()), (), (), status)
        return overlap._distinct({"trade_no": a.strip() if recorded is None else recorded}, cell(left, a),
                                 {"trade_no": b.strip()}, cell(right, b))

    assert apart(" 0001-A a", "0001-Aa\t")
    assert apart(" 0001-Aa", "0001-aa")
    assert not apart(" 0001-Aa", "0001-Aa\t")
    assert not apart(" 0001-Aa", "0001-Bb", recorded="1-Aa")
    assert not apart(" 0001-Aa", "0001-Bb", right="凭证号")
    assert not apart(" 0001-Aa", "0001-Bb", status="reference_in_note")
    for invalid in ("", "\t", "N/A", "P2", "----"):
        assert not apart(invalid, "0001-Aa\t")


def _export(rows, label, wide=False, zipped=False):
    import csv
    import io
    from test_cross_source_support import CSV_HEADERS

    fields = [h for h in CSV_HEADERS if wide or h != "交易摘要"]
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fields)
    writer.writeheader()
    writer.writerows(rows)
    member = label + ".csv", stream.getvalue().encode()
    return (label + ".zip", archive([member])) if zipped else member


@pytest.mark.parametrize("zipped", [False, True], ids=["csv", "zip"])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("wide", [False, True], ids=["narrow", "wide"])
def test_empty_summary_does_not_decide_number_support(client, database, make_case, zipped, reverse, wide):
    cid = make_case()
    rows = base_rows()
    rows[2]["备注"] = "PUBLIC-3仅用于查询前笔，不是本笔流水号"
    pair = [_export(rows, "all", wide, zipped), _export(rows[:2], "part", wide, zipped)]
    prior, later = [register(client, cid, source) for source in pair[::(-1 if reverse else 1)]]
    cold_reopen(database)
    assert funds(client, cid) == (4, CNY_USD)
    fid = prior["rows"][3]["flow_id"]
    assert (_row(client, cid, later, 3), _links(client, cid, fid)) == (
        ("unresolved", "conflicting_field", None), [(prior["source_id"], 3, fid)])
    other = prior["rows"][2]["flow_id"]
    assert _links(client, cid, other) == sorted((s["source_id"], 2, other) for s in (prior, later))


@pytest.mark.parametrize("kind", ["same-cell", "same-serial", "address", "partial", "group-veto", "group-clean"])
def test_narrow_number_group(client, make_case, kind):
    cid = make_case()
    rows = base_rows()
    if kind == "same-cell":
        rows[1]["备注"] = "PUBLIC-3"
    elif kind == "same-serial":
        rows[1]["传票号"] = "PUBLIC-3"
    elif kind == "address":
        rows[2]["备注"] = "第3行流水号仅用于查询上一笔"
    else:
        rows[0]["交易流水号"] = "PUBLIC-3"
        if kind == "group-veto":
            rows[3]["备注"] = "第2行流水号仅用于查询上一笔"
    prior = register(client, cid, _export(rows, "all"))
    subset = rows[1:2] if kind == "partial" else rows[:2]
    part = register(client, cid, _export(subset, "part"))
    assert funds(client, cid) == (4, CNY_USD)
    for n in (2, 3):
        fid = prior["rows"][n]["flow_id"]
        expected = [(prior["source_id"], n, fid)]
        if kind == "group-clean" or n == 2 and kind in ("address", "same-cell", "same-serial"):
            expected.append((part["source_id"], n, fid))
        elif n == 3 or kind != "partial":
            assert _row(client, cid, part, 2 if kind == "partial" else n) == ("unresolved", "conflicting_field", None)
        assert _links(client, cid, fid) == sorted(expected)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("wide", [False, True])
def test_number_support_across_members(client, make_case, reverse, wide):
    from test_source_ledger import add_source

    cid = make_case()
    rows = base_rows()
    rows[2]["备注"] = "PUBLIC-3仅用于查询前笔，不是本笔流水号"
    members = [_export(rows, "all", wide), _export(rows[:2], "part", wide)]
    if reverse:
        members.reverse()
    view, _ = add_source(client, cid, archive(members), "both.zip")
    records = {(r["member_path"], r["source_row"]): r for r in source_records(client, cid, view["import_id"])}
    assert funds(client, cid) == (4, CNY_USD)
    a, b = (m[0] for m in members)
    assert records[a, 3]["disposition"] == "imported"
    assert (records[b, 3]["disposition"], records[b, 3]["flow_id"]) == ("unresolved", None)
    assert records[a, 2]["flow_id"]
    assert records[b, 2]["flow_id"] == records[a, 2]["flow_id"]
    assert records[b, 2]["disposition"] == "duplicate"


@pytest.mark.parametrize("missing", [False, True])
def test_copy_of_dependent_excerpt_needs_its_origin(client, make_case, monkeypatch, missing):
    from functools import partial

    cid = make_case()
    rows = base_rows()
    rows[2]["备注"] = "PUBLIC-3仅用于查询前笔，不是本笔流水号"
    full = _export(rows, "full", zipped=True)
    part = _export(rows[:2], "part", zipped=True)
    owner = register(client, cid, full)
    fid = owner["rows"][3]["flow_id"]
    with monkeypatch.context() as former:
        former.setattr(overlap, "held_rows", partial(overlap.held_rows, legacy_support=True))
        old = register(client, cid, part)
    assert old["rows"][3]["flow_id"] == fid
    path = imports._path(owner["source_id"], ".zip")
    if missing:
        path.rename(path.with_suffix(".offline"))
    try:
        copy = register(client, cid, ("copy.zip", part[1]))
        reason = "registered_original_unreadable" if missing else "conflicting_field"
        assert _row(client, cid, copy, 3) == ("unresolved", reason, None)
        assert all(sid != copy["source_id"] for sid, _, _ in _links(client, cid, fid))
    finally:
        if missing:
            path.with_suffix(".offline").rename(path)
    replay = register(client, cid, ("original.zip", full[1]))
    assert _row(client, cid, replay, 3) == ("duplicate", "transaction_valid", fid)
    assert funds(client, cid) == (4, CNY_USD)
