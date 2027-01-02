"""Independent source facts for two-ended instructions, through the actual import and count."""
from decimal import Decimal
import hashlib
import io
import json
from zipfile import ZipFile, ZipInfo

import pytest

from app import account_identity, analysis_snapshot, same_side_pairs
from app.services import import_posting_overlap as overlap, upgrade_reread
from test_cross_source_support import cold_reopen, withdraw
from test_identity_dedup_p0 import _flows, _import, _sources, _table
from test_mirror_pending_groups import export_import
from test_posting_prints import counted
from test_print_authority_218 import HEAD, _payment
from test_upgrade_reread import facts, revert_current, status


# Synthetic card-shaped identifiers with check digits. The two originals
# agree on both banks and on the payer. Only the printed payee card differs.
PAYER, PAYEE, OTHER = "9900000000000010", "9900000000000028", "9900000000000036"
BANK, ANOTHER = "合成甲银行", "合成三银行"
WIDE = ["付款卡号", "收款卡号", "付款方户名", "收款方户名", "付款方开户行", "收款方开户行", "业务活动", "处理状态",
        "本方开户银行", "收付标志", "本方卡号", "本方账号", "本方户名", "发卡行"]
CELLS = [PAYER, PAYEE, "合成甲", "合成乙", BANK, "合成乙银行", "支付", "交易成功", BANK, "付", PAYER, "SYN-PAY-A", "合成甲", BANK]
ROLES = ["payer_card", "payee_card", "payer_name", "payee_name", "payer_bank", "payee_bank", "activity", "status",
         "self_bank", "direction", "self_card", "self_account", "self_name", "issuer"]
READING = "posting-identity-v29+unmapped-source-reference-v5"


def _file(extra, *lines, hour=False, notes=None):
    headers = [*HEAD, *extra]
    if hour:
        headers[:1] = ["交易日期", "交易时间"]
    rows = []
    for i, line in enumerate(lines):
        row = [*_payment(notes[i] if notes else "附言", "PAY001"), *line]
        if hour:
            row[:1] = ["2026-03-04", "上午10时"]
        assert len(row) == len(headers)
        rows.append(row)
    return _table([headers, *rows], "csv")


def _packed(*parts):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        for i, data in enumerate(parts, 1):
            archive.writestr(ZipInfo(f"part{i}.csv", (2026, 3, 4, 9, 12, 0)), data)
    return stream.getvalue()


def _load(client, case, name, raw):
    result = _import(client, case, name, raw)
    assert account_identity.wait_idle(60)
    assert result["readings"]["posting_identity"] == READING
    assert client.get(f"/api/v1/cases/{case}/sources/{result['source_id']}/file").raise_for_status().content == raw
    return result


def _check(client, case, n, links):
    assert counted(client, case) == (n, [("CNY", str(Decimal("13.51") * n))] if n else [])
    flows = _flows(client, case)
    assert len(flows) == n
    assert all((f["currency"], f["amount"]) == ("CNY", "13.51") for f in flows)
    assert sorted(len(_sources(client, case, f["id"])) for f in flows) == sorted(links)


def _evidence(database, case):
    found = []
    for row in database.q_raw("""select r.details_json, f.flow_id from import_records r
            join import_source_operations o using(case_id,source_id)
            join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
            where r.case_id=? and o.active order by r.source_id,r.record_no""", [case]):
        details = json.loads(row["details_json"])
        text = details.get("table_structure_basis", "{}")
        assert len(text.encode()) <= 1024
        basis = json.loads(text)
        assert not ("instruction_fields" in basis and "instruction_fields" in details)
        fields = details.get("instruction_fields") or json.dumps(basis["instruction_fields"], separators=(",", ":"))
        assert len(fields.encode()) <= 1024
        found.append((row["flow_id"], basis, dict(overlap.instruction_fields(fields))))
    return found


def _digest(value):
    return hashlib.sha256(json.dumps([value]).encode()).hexdigest()


@pytest.mark.parametrize("width", [9, 10, 12, 14])
def test_printed_hour_keeps_every_role_through_restoration(client, database, make_case, width):
    case = make_case()
    first, second = CELLS[:width], CELLS[:width]
    second[1] = OTHER
    left, right = [_file(WIDE[:width], line, hour=True) for line in (first, second)]
    a = _load(client, case, "left.csv", left)
    [(fid, basis, proof)] = _evidence(database, case)
    # An extra own identifier can replace a printed end at booking.
    ends = {"payer_account": _digest("SYN-PAY-A"), "payee_account": _digest("SYN-PAY-B")} if width >= 11 else {}
    assert proof == {**ends, **dict(zip(ROLES, map(_digest, first)))}
    assert basis["clock_interval"] == {"column": 2, "precision": "hour", "start": "2026-03-04 10:00",
                                       "end_exclusive": "2026-03-04 11:00"}
    if width in (9, 10):
        # v27 put the hex digests under the time basis, called either bank
        # "issuer" and dropped all the fields when this exceeded 1024 bytes.
        old = {**proof, "issuer": proof["self_bank"]}
        del old["self_bank"]
        text = json.dumps({**basis, "instruction_fields": old}, ensure_ascii=False, separators=(",", ":"))
        assert len(text.encode()) == {9: 1021, 10: 1100}[width]
    _, recovered = export_import(client, case)
    for cid in (case, recovered):
        b = _load(client, cid, "right.csv", right)
        assert (b["ok"], b["rows_dup"], b["table_summary"]["unresolved"]) == (1, 0, 0)
        cold_reopen(database)
        _check(client, cid, 2, [1, 1])
        evidence = _evidence(database, cid)
        assert len({row[0] for row in evidence}) == 2
        assert {tuple(sorted(row[2].items())) for row in evidence} == {
            tuple(sorted({**ends, **dict(zip(ROLES, map(_digest, line)))}.items())) for line in (first, second)}
        if cid == case:
            assert fid in {row[0] for row in evidence}
            assert withdraw(client, case, a) == 200
            _check(client, case, 1, [1])
            assert _evidence(database, case)[0][2]["payee_card"] == _digest(OTHER)
            assert withdraw(client, case, b) == 200
            _check(client, case, 0, [])
    _, again = export_import(client, recovered)
    _check(client, again, 2, [1, 1])


@pytest.mark.parametrize("order", ["members", "csv-first", "zip-first", "copies"])
def test_card_conflicts_follow_member_bytes_not_carrier(client, database, make_case, order):
    left, right = [_file(["付款卡号"], [card]) for card in (PAYER, OTHER)]
    separate = [("one.csv", left), ("other.zip", _packed(right))]
    files = {"members": [("cards.zip", _packed(left, right))], "csv-first": separate, "zip-first": separate[::-1],
             "copies": [("twice.zip", _packed(left, left))]}[order]
    case = make_case()
    receipts = [_load(client, case, *file) for file in files]
    same = order == "copies"
    n, links = (1, [2]) if same else (2, [1, 1])
    assert sum(r["ok"] for r in receipts) == n
    assert sum(r["rows_dup"] for r in receipts) == 2 - n
    cold_reopen(database)
    _check(client, case, n, links)
    _, restored = export_import(client, case)
    _check(client, restored, n, links)
    if order == "members":
        assert {s["member_path"] for f in _flows(client, case) for s in _sources(client, case, f["id"])} == {
            "part1.csv", "part2.csv"}
        replay = _load(client, restored, "part2.csv", right)
        assert (replay["ok"], replay["rows_dup"]) == (0, 1)
        _check(client, restored, 2, [1, 2])
        assert withdraw(client, restored, replay) == 200
    assert withdraw(client, case, receipts[0]) == 200
    if len(receipts) == 2:
        _check(client, case, 1, [1])
        assert withdraw(client, case, receipts[1]) == 200
    _check(client, case, 0, [])
    _check(client, restored, n, links)


@pytest.mark.parametrize("carrier", ["same", "files", "zip"])
def test_a_stated_own_identifier_never_waives_the_other_roles(client, database, make_case, carrier):
    # Each pair has a unique second and payment number. Its only differences
    # are those listed here. The two status columns are not interchangeable.
    changes = [
        {"本方开户银行": (BANK, ANOTHER)},
        {"发卡行": (BANK, ANOTHER)},
        {"本方户名": ("合成甲", "合成乙")},
        {"付款方户名": ("合成甲", "合成乙")},
        # The own account can be the booked endpoint for both lines,
        # yet the physical payer column states two different accounts.
        {"付款方账号": ("SYN-PAY-C", "SYN-PAY-D")},
        {"付款卡号": (PAYER, OTHER)},
        {"收款卡号": (PAYEE, OTHER)},
        {"本方卡号": (PAYER, OTHER)},
        {"本方开户银行": (BANK, ANOTHER), "发卡行": (ANOTHER, BANK)},
        {"支付状态": ("支付成功", "退款成功"), "处理状态": ("退款成功", "支付成功")},
        {"业务活动": ("转账", "手续费")},
        {"处理状态": ("支付成功", "退款成功")},
    ]
    columns = list(dict.fromkeys(["本方账号", "收付标志", "本方卡号", *(h for change in changes for h in change if h not in HEAD)]))
    head = [*HEAD, *columns]
    lines = [[], []]
    for i, change in enumerate(changes):
        for k in range(2):
            row = _payment("附言", f"PAY{i + 1:03}")
            row[0] = f"2026-03-04 09:10:{i + 1:02}"
            values = {"本方账号": "SYN-PAY-A", "收付标志": "付", "本方卡号": PAYER,
                      **{h: pair[k] for h, pair in change.items()}}
            if "付款方账号" in values:
                row[1] = values["付款方账号"]
            lines[k].append([*row, *(values.get(h, "") for h in columns)])
    parts = [_table([head, *rows], "csv") for rows in lines]
    if carrier == "same":
        files = [("one.csv", _table([head, *lines[0], *lines[1]], "csv"))]
    elif carrier == "zip":
        files = [("both.zip", _packed(*parts))]
    else:
        files = [("second.csv", parts[1]), ("first.csv", parts[0])]
    case = make_case()
    receipts = [_load(client, case, *file) for file in files]
    # Whose statement printed a row is no second payment where both write one payer and one payee (ca3eadf72): the own bank
    # alone, and the own card of two files. Two own cards in one file count twice and are asked (ruling of 2026-12-25).
    once = [list(change) in ([["本方开户银行"]] if carrier == "same" else [["本方开户银行"], ["本方卡号"]]) for change in changes]
    n = 2 * len(changes) - sum(once)
    assert (sum(r["ok"] for r in receipts), sum(r["rows_dup"] for r in receipts)) == (n, sum(once))
    assert all(r["table_summary"]["unresolved"] == 0 for r in receipts)
    _check(client, case, n, [1] * (n - sum(once)) + [2] * sum(once))
    assert [r["n"] for r in database.q_raw("""select count(*) n from effective_flows where case_id=?
            group by trade_time order by trade_time""", [case])] == [2 - one for one in once]


def test_an_empty_role_neither_contradicts_nor_connects_cards(client, database, make_case):
    case = make_case()
    left = _file(["付款卡号"], [PAYER], [""])
    result = _load(client, case, "blank.csv", left)
    assert (result["ok"], result["rows_dup"]) == (1, 1)
    _check(client, case, 1, [2])
    _, restored = export_import(client, case)
    _load(client, restored, "other.csv", _file(["付款卡号"], [OTHER]))
    _check(client, restored, 2, [2, 1])
    for carrier, blob in [
        ("three.csv", _file(["付款卡号"], [OTHER], [""], [PAYER])),
        ("three.zip", _packed(*(_file(["付款卡号"], [card]) for card in ("", PAYER, OTHER)))),
    ]:
        trial = make_case(carrier)
        _load(client, trial, carrier, blob)
        _check(client, trial, 2, [2, 1])


@pytest.mark.parametrize("reverse", [False, True])
def test_first_own_card_and_mixed_ledger_projection(client, database, make_case, reverse):
    # An own card that matches neither end cannot bind an unmarked line to the payer.
    card_case = make_case("card")
    for i, bank in enumerate([BANK, ANOTHER]):
        _load(client, card_case, f"card{i}.csv", _file(["本方开户银行", "本方卡号"], [bank, PAYER]))
    # Whose statement printed the row is no second payment where both write one payer and one payee (ca3eadf72).
    _check(client, card_case, 1, [2])
    case = make_case("mixed")
    data = [_file(["发卡行"], [BANK]), _file(["发卡行", "本方账号", "收付标志"], [ANOTHER, "SYN-PAY-A", "付"])]
    receipts = [_load(client, case, f"{i}.csv", raw) for i, raw in enumerate(data[::-1] if reverse else data)]
    _check(client, case, 2, [1, 1])
    # Simulate only the obsolete derived state. The current originals, source
    # evidence and links are unchanged. Opening must retire the stale fold.
    ids = [int(f["id"]) for f in _flows(client, case)]
    for fid in ids:
        database.x("insert into same_side_folds(case_id,flow_id,kept_id) values (?,?,?)", [case, fid, ids[0]])
    database.x("update same_side_state set policy='same-side-pending-v46' where case_id=?", [case])
    assert same_side_pairs.stale(case) == [case]
    revision = analysis_snapshot.revision(case)
    cold_reopen(database)
    _check(client, case, 2, [1, 1])
    assert not same_side_pairs.stale(case)
    assert analysis_snapshot.revision(case) != revision
    assert not database.q_raw("select 1 from same_side_folds where case_id=?", [case])
    _, restored = export_import(client, case)
    _check(client, restored, 2, [1, 1])
    assert withdraw(client, case, receipts[0]) == 200
    _check(client, case, 1, [1])
    assert withdraw(client, case, receipts[1]) == 200
    _check(client, case, 0, [])


def test_ordinary_remarks_keep_the_payment_and_both_originals(client, database, make_case):
    case = make_case()
    raw = _file(WIDE[:9], CELLS[:9], CELLS[:9], notes=["甲", "乙"])
    result = _load(client, case, "notes.csv", raw)
    assert (result["ok"], result["rows_dup"]) == (1, 1)
    _, restored = export_import(client, case)
    for cid in (case, restored):
        _check(client, cid, 1, [2])
        rows = _evidence(database, cid)
        assert all(proof == dict(zip(ROLES, map(_digest, CELLS[:9]))) for _, _, proof in rows)
        assert rows[1][1]["duplicate_support"]["not_adopted"] == ["summary"]


def test_a_previous_owned_instruction_is_reread_and_can_be_returned(client, database, make_case, monkeypatch):
    case = make_case()
    raw = _file(["发卡行", "本方账号", "收付标志"], [BANK, "SYN-PAY-A", "付"], [ANOTHER, "SYN-PAY-A", "付"])
    # Stand in for v27's omission of own-account instructions. Run the
    # normal import, writing its actual prior version, operations and receipt.
    old = "posting-identity-v27+unmapped-source-reference-v5"
    with monkeypatch.context() as previous:
        previous.setattr(upgrade_reread, "REREAD_GENERATION", 124)
        previous.setattr(overlap, "POSTING_IDENTITY_VERSION", 27)
        previous.setattr(overlap, "POSTING_IDENTITY_READING", old)
        previous.setattr(overlap, "_instruction_layouts", lambda columns: {})
        receipt = _import(client, case, "owned.csv", raw)
        assert receipt["readings"]["posting_identity"] == old
        assert account_identity.wait_idle(60)
        _check(client, case, 1, [2])
    before = facts(database, case)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert status(client, case)["state"] == "current"
    _check(client, case, 2, [1, 1])
    assert client.get(f"/api/v1/cases/{case}/sources/{receipt['source_id']}/file").raise_for_status().content == raw
    restored = revert_current(client, case)
    assert restored.status_code == 200, restored.text
    assert facts(database, case) == before
    cold_reopen(database)
    _check(client, case, 1, [2])
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_v27_omission_stays_unknown_after_restore_and_keeps_the_receipts(client, database, make_case, monkeypatch):
    # This simulates only the v27 journal's overflow. The retained originals
    # and both money decisions still pass through the actual reader.
    case = make_case()
    left, right = [_file(WIDE[:10], [PAYER, card, *CELLS[2:10]], hour=True) for card in (PAYEE, OTHER)]
    with monkeypatch.context() as old:
        old.setattr(upgrade_reread, "REREAD_GENERATION", 124)
        old.setattr(overlap, "POSTING_IDENTITY_VERSION", 27)
        old.setattr(overlap, "POSTING_IDENTITY_READING", "posting-identity-v27+unmapped-source-reference-v5")
        old.setattr(overlap, "_keep_instruction_evidence", lambda details, fields: None)
        a = _import(client, case, "one.csv", left)
        _, alone = export_import(client, case)
        b = _import(client, case, "two.csv", right)
        assert (a["ok"], b["ok"]) == (1, 1)
    cold_reopen(database)
    _check(client, case, 2, [1, 1])
    _, restored = export_import(client, case)
    _check(client, restored, 2, [1, 1])
    held = _load(client, alone, "two.csv", right)
    assert (held["ok"], held["rows_dup"], held["table_summary"]["unresolved"]) == (0, 0, 1)
    assert held["table_summary"]["reason_counts"] == {"registered_original_unreadable": 1}
    _check(client, alone, 1, [1])
    for receipt in (a, b):
        job = client.get(f"/api/v1/cases/{case}/imports/{receipt['source_id']}").raise_for_status().json()
        assert job["result"] == receipt


def test_legacy_and_bounded_role_encodings_preserve_full_digests():
    old = {"payer_card": _digest(PAYER), "payee_card": _digest(PAYEE)}
    assert dict(overlap.instruction_fields(json.dumps(old))) == old
    # A bounds check, separate from the printed-hour imports.
    roles = {name: _digest(name) for name in overlap._INSTRUCTION_ROLES}
    basis = json.dumps({"other": "示" * 330})
    details = {"table_structure_basis": basis}
    overlap._keep_instruction_evidence(details, tuple(roles.items()))
    assert details["table_structure_basis"] == basis
    assert len(details["instruction_fields"].encode()) <= 1024
    assert dict(overlap.instruction_fields(details["instruction_fields"])) == roles


def test_corrupt_or_double_recorded_role_proof_refuses_the_package(client, database, make_case, tmp_path):
    from test_feedback_package import _archive, _members, _mutate

    case = make_case()
    _load(client, case, "valid.csv", _file(["付款卡号"], [PAYER]))
    package = client.get(f"/api/cases/{case}/export").raise_for_status().content
    for patch in [{"table_structure_basis": json.dumps({"instruction_fields": {"payer_card": "short"}})},
                  {"instruction_fields": json.dumps({"payer_card": _digest(OTHER)})}]:
        members = _members(package)
        _mutate(members, "import_records", f"""update entries set details_json=json_merge_patch(
                details_json,'{json.dumps(patch)}')""", tmp_path)
        refused = client.post("/api/cases/import", files={"file": ("invalid.fundcase", _archive(members))})
        assert refused.status_code == 400 and "收付指令" in refused.text
    _check(client, case, 1, [1])


def test_an_old_bank_digest_is_not_a_named_bank_after_restore(client, database, make_case, monkeypatch):
    from app import table_structure_reading

    case = make_case()
    # No joined remarks. A hold here must be due to the missing bank role.
    def bank_file(bank):
        return _table([[*HEAD[:5], "支付唯一编号", "本方开户银行"],
                       [*_payment("", "PAY001")[:5], "PAY001", bank]], "csv")

    def old_bank(details, fields):
        assert dict(fields) == {"self_bank": _digest(BANK)}
        details["table_structure_basis"] = table_structure_reading.detail({"instruction_fields": {"issuer": _digest(BANK)}})

    with monkeypatch.context() as old:
        old.setattr(upgrade_reread, "REREAD_GENERATION", 124)
        old.setattr(overlap, "POSTING_IDENTITY_VERSION", 27)
        old.setattr(overlap, "POSTING_IDENTITY_READING", "posting-identity-v27+unmapped-source-reference-v5")
        old.setattr(overlap, "_keep_instruction_evidence", old_bank)
        _import(client, case, "one.csv", bank_file(BANK))
    _, restored = export_import(client, case)
    _load(client, case, "two.csv", bank_file(ANOTHER))
    _check(client, case, 2, [1, 1])
    held = _load(client, restored, "two.csv", bank_file(ANOTHER))
    assert (held["ok"], held["rows_dup"], held["table_summary"]["unresolved"]) == (0, 0, 1)
    assert held["table_summary"]["reason_counts"] == {"registered_original_unreadable": 1}
    _check(client, restored, 1, [1])


@pytest.mark.parametrize("size", [1023, 1024, 1025])
def test_instruction_boundary_measures_utf8_without_losing_the_last_role(size):
    import base64
    from app import table_structure_reading as structure

    proof = {"payer_card": _digest(PAYER), "payee_card": _digest(PAYEE)}
    encoded = {name: base64.b64encode(bytes.fromhex(digest)).decode("ascii") for name, digest in proof.items()}
    note = {"other": "时刻"}
    room = size - len(structure.detail({**note, "instruction_fields": encoded}).encode("utf-8"))
    assert room > 0
    note["other"] += "x" * room
    original = structure.detail(note)
    details = {structure.DETAIL_FIELD: original}
    overlap._keep_instruction_evidence(details, tuple(proof.items()))
    basis = json.loads(details[structure.DETAIL_FIELD])
    assert basis["other"] == note["other"]
    if size <= 1024:
        assert len(details[structure.DETAIL_FIELD].encode("utf-8")) == size
        assert "instruction_fields" not in details
        fields = json.dumps(basis["instruction_fields"])
    else:
        assert details[structure.DETAIL_FIELD] == original
        fields = details["instruction_fields"]
    assert dict(overlap.instruction_fields(fields)) == proof


def _old_card_export(card, hour, width):
    columns = ["交易日期", "交易时间", "付款方账号", "收款方账号", "交易金额", "交易币种", "支付唯一编号"]
    fixed = ["2026-03-04", hour, "SYN-PAY-A", "SYN-PAY-B", "13.51", "CNY", "PAY001"]
    return _table([[*columns, *WIDE[:width]], [*fixed, PAYER, card, *CELLS[2:width]]], "csv")


def _register_v27(client, case, monkeypatch, clock, width, amount_bytes, card):
    # Simulate only the earlier journal writer. Its unabridged hex fields
    # combined the two own bank headings. Count the actual UTF-8 bytes first.
    prior = "posting-identity-v27+unmapped-source-reference-v5"
    raw = _old_card_export(card, clock, width)
    sizes = []

    def save(details, fields):
        values = dict(fields)
        assert values == dict(zip(ROLES, map(_digest, (PAYER, card, *CELLS[2:width]))))
        assert details["direction_basis"] == ("explicit_parties" if width == 9 else "explicit_direction")
        values["issuer"] = values.pop("self_bank")
        basis = json.loads(details["table_structure_basis"])
        text = json.dumps({**basis, "instruction_fields": values}, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        sizes.append(len(text.encode("utf-8")))
        if sizes[-1] <= 1024:
            details["table_structure_basis"] = text

    with monkeypatch.context() as old:
        old.setattr(upgrade_reread, "REREAD_GENERATION", 124)
        old.setattr(overlap, "POSTING_IDENTITY_VERSION", 27)
        old.setattr(overlap, "POSTING_IDENTITY_READING", prior)
        old.setattr(overlap, "_keep_instruction_evidence", save)
        first = _import(client, case, "prior.csv", raw)
    assert first["ok"] == 1 and first["readings"]["posting_identity"] == prior
    assert sizes and set(sizes) == {amount_bytes}
    assert account_identity.wait_idle(60)
    return first, raw


@pytest.mark.parametrize("clock,size", [("下午11时", 1027), ("上午１０时", 1025)])
@pytest.mark.parametrize("reverse", [False, True])
def test_v27_opposed_untold_party_roles_keep_two_with_the_original(client, database, make_case, monkeypatch,
                                                                 clock, size, reverse):
    case = make_case()
    old, new = (OTHER, PAYEE) if reverse else (PAYEE, OTHER)
    first, raw = _register_v27(client, case, monkeypatch, clock, 9, size, old)
    second = _old_card_export(new, clock, 9)
    b = _load(client, case, "next.csv", second)
    assert (b["ok"], b["rows_dup"], b["table_summary"]["unresolved"]) == (1, 0, 0)
    cold_reopen(database)
    _check(client, case, 2, [1, 1])
    _, restored = export_import(client, case)
    _check(client, restored, 2, [1, 1])
    assert withdraw(client, case, b) == 200
    _check(client, case, 1, [1])
    back = _load(client, case, "again.csv", second)
    _check(client, case, 2, [1, 1])
    assert client.get(f"/api/v1/cases/{case}/sources/{first['source_id']}/file").raise_for_status().content == raw
    assert withdraw(client, case, first) == 200
    _check(client, case, 1, [1])
    assert withdraw(client, case, back) == 200
    _check(client, case, 0, [])
    _check(client, restored, 2, [1, 1])


@pytest.mark.parametrize("clock,size,carrier", [("上午１０时", 1025, "csv"), ("下午11时", 1027, "zip")])
def test_v27_lost_roles_cannot_support_a_duplicate_in_a_package(client, database, make_case, monkeypatch,
                                                               clock, size, carrier):
    case = make_case()
    _register_v27(client, case, monkeypatch, clock, 9, size, PAYEE)
    _, copy = export_import(client, case)
    [flow] = _flows(client, copy)
    [source] = _sources(client, copy, flow["id"])
    assert client.get(f"/api/v1/cases/{copy}/sources/{source['source_id']}/file").status_code == 404
    other = _old_card_export(OTHER, clock, 9)
    held = _load(client, copy, "opposed." + carrier, _packed(other) if carrier == "zip" else other)
    assert (held["ok"], held["rows_dup"], held["table_summary"]["unresolved"]) == (0, 0, 1)
    assert held["table_summary"]["reason_counts"] == {"registered_original_unreadable": 1}
    cold_reopen(database)
    _check(client, copy, 1, [1])
    _check(client, case, 1, [1])


@pytest.mark.parametrize("width,hour", [(0, False), (1, False), (10, True)])
def test_ordered_parties_keep_a_supported_copy_when_the_flag_agrees(client, database, make_case, width, hour):
    case = make_case("Same issued instruction with an unchanged flag")
    columns = WIDE[:width] if width != 1 else ["收付标志"]
    values = CELLS[:width] if width != 1 else ["付"]
    original = _file(columns, values, values, hour=hour, notes=["甲", "乙"])
    receipt = _load(client, case, "two.csv", original)
    assert (receipt["ok"], receipt["rows_dup"]) == (1, 1)
    _, copy = export_import(client, case)
    for cid in (case, copy):
        cold_reopen(database)
        _check(client, cid, 1, [2])
        [flow] = _flows(client, cid)
        assert sorted(v["member_row"] for v in _sources(client, cid, flow["id"])) == [2, 3]
        if width == 10:
            proofs = _evidence(database, cid)
            assert len(proofs) == 2
            assert all(digests == dict(zip(ROLES, map(_digest, values))) for _, _, digests in proofs)
            assert proofs[1][1]["duplicate_support"]["not_adopted"] == ["summary"]
    assert withdraw(client, case, receipt) == 200
    _check(client, case, 0, [])


def test_equal_payment_number_and_different_flags_are_not_a_repeat(client, database, make_case):
    case = make_case()
    raw = _file(["收付标志"], ["付"], ["收"], notes=["甲", "乙"])
    receipt = _load(client, case, "opposed.csv", raw)
    assert receipt["rows_dup"] == 0
    _check(client, case, 2, [1, 1])


def test_two_different_hours_and_identical_issued_references_are_not_a_repeat(client, database, make_case):
    case = make_case()
    header = ["交易日期", "交易时间", *HEAD[1:], "收付标志"]
    raw = _table([header, *[["2026-03-04", hour, *_payment(note, "PAY001")[1:], "付"]
                            for hour, note in (("上午10时", "甲"), ("下午1时", "乙"))]], "csv")
    receipt = _load(client, case, "hours.csv", raw)
    assert (receipt["ok"], receipt["rows_dup"]) == (2, 0)
    cold_reopen(database)
    _check(client, case, 2, [1, 1])


def test_current_literal_utf8_boundary_is_inclusive_and_restores_all_roles(client, database, make_case):
    from base64 import b64encode

    indices = [*range(10), 12, 13]
    header = ["交易日期", "交易时间", "付款方账号", "收款方账号", "交易金额", "交易币种", "支付唯一编号"]
    cells = [[*header, *(WIDE[i] for i in indices)]]
    for day, time in enumerate(("上午 １０时", "下午11时", "下午 11时"), 4):
        cells.append([f"2026-03-{day:02d}", time, "SYN-PAY-A", "SYN-PAY-B", "13.51", "CNY",
                      f"SYN-{day:04d}", *(CELLS[i] for i in indices)])
    case = make_case()
    _load(client, case, "limits.csv", _table(cells, "csv"))
    _, copy = export_import(client, case)
    expected = {ROLES[i]: _digest(CELLS[i]) for i in indices}
    for cid in (case, copy):
        cold_reopen(database)
        _check(client, cid, 3, [1, 1, 1])
        seen = []
        for _, basis, actual in _evidence(database, cid):
            assert actual == expected
            encoded = {name: b64encode(bytes.fromhex(digest)).decode("ascii") for name, digest in actual.items()}
            text = json.dumps({**basis, "instruction_fields": encoded}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            seen.append((len(text.encode()), "instruction_fields" in basis))
        assert sorted(seen) == [(1023, True), (1024, True), (1025, False)]


@pytest.mark.parametrize("size,width,clock", [(1021, 9, "上午10时"), (1024, 9, "上午\u300010时"), (1100, 10, "上午10时")])
def test_v27_print_size_changes_available_proof_never_the_payment(client, database, make_case, monkeypatch,
                                                                 size, width, clock):
    # Compare both paths independently from the original single payment.
    # A registered payee card refutes identity even if a bank role is ambiguous.
    case = make_case("Printed v27 role boundary")
    prior, raw = _register_v27(client, case, monkeypatch, clock, width, size, PAYEE)
    _, no_original = export_import(client, case)
    change = _old_card_export(OTHER, clock, width)
    for cid in (no_original, case):
        cold_reopen(database)
        _check(client, cid, 1, [1])
        [one] = _flows(client, cid)
        [source] = _sources(client, cid, one["id"])
        response = client.get(f"/api/v1/cases/{cid}/sources/{source['source_id']}/file")
        if cid == case:
            assert response.raise_for_status().content == raw
        else:
            assert response.status_code == 404
        enough = cid == case or size <= 1024
        for name in ("new.csv", "readded.csv"):
            item = _load(client, cid, name, change)
            assert (item["ok"], item["rows_dup"], item["table_summary"]["unresolved"]) == (
                (1, 0, 0) if enough else (0, 0, 1))
            if not enough:
                assert item["table_summary"]["reason_counts"] == {"registered_original_unreadable": 1}
            cold_reopen(database)
            _check(client, cid, 2 if enough else 1, [1, 1] if enough else [1])
            assert one["id"] in {flow["id"] for flow in _flows(client, cid)}
            assert withdraw(client, cid, item) == 200
            cold_reopen(database)
            _check(client, cid, 1, [1])
    assert client.get(f"/api/v1/cases/{case}/imports/{prior['source_id']}").raise_for_status().json()["result"] == prior
    assert withdraw(client, case, prior) == 200
    _check(client, case, 0, [])


def test_a_bound_hour_never_hides_a_difference_beside_the_remark(client, database, make_case):
    # Every pair differs in the supplementary note and one other factual cell.
    # Reversing the row order must not make either fact disappear.
    first = _file(WIDE[:10], CELLS[:10], CELLS[:10], hour=True, notes=["甲", "乙"])
    headers, left, right = [line.split(",") for line in first.decode().splitlines()]
    rows = [headers]
    for i, (column, value) in enumerate([(9, OTHER), (10, OTHER), (18, "收"), (1, "下午1时"),
                                         (8, "PAY993"), (17, ANOTHER)]):
        a, b = left[:], right[:]
        a[0] = b[0] = f"2026-03-{10 + i:02d}"
        a[8] = b[8] = f"PAY{101 + i}"
        b[column] = value
        assert [k for k in range(len(headers)) if a[k] != b[k]] == sorted([7, column])
        rows.extend([b, a] if i % 2 else [a, b])
    case = make_case("Opposing simultaneous instructions")
    posted = _load(client, case, "opposed.csv", _table(rows, "csv"))
    assert (posted["ok"], posted["rows_dup"], posted["table_summary"]["unresolved"]) == (12, 0, 0)
    _, copy = export_import(client, case)
    for cid in (case, copy):
        cold_reopen(database)
        _check(client, cid, 12, [1] * 12)
        assert sorted(s["member_row"] for f in _flows(client, cid) for s in _sources(client, cid, f["id"])) == list(range(2, 14))
    assert withdraw(client, case, posted) == 200
    _check(client, case, 0, [])
    _check(client, copy, 12, [1] * 12)


def test_printed_hour_copies_retain_the_full_proof_on_replay(client, database, make_case, monkeypatch):
    case = make_case("Reversed supplemental remarks")
    original = _file(WIDE[:10], CELLS[:10], CELLS[:10], hour=True, notes=["乙", "甲"])
    original_key = overlap._instruction_key
    checks = []

    def guarded(row, source, numbers, layout, **options):
        result = original_key(row, source, numbers, layout, **options)
        if result is None or not options.get("written_clock"):
            return result
        names, values = source[2]
        assert len(source[11]) == 19 and len(names) == len(values) == 20
        assert names[-1] == overlap.WRITTEN_CLOCK and values[-1] == options["written_clock"]
        for n, v, raw in [(names, values, source[11][:-1]), (names, values[:-1], source[11]),
                          ((*names[:-1], "未登记列"), values, source[11]),
                          (names, (*values[:-1], "时刻 18:00"), source[11]),
                          (("", *names[1:]), values, source[11]),
                          ((names[1], *names[1:]), values, source[11])]:
            changed = list(source)
            changed[2], changed[11] = (n, v), raw
            assert original_key(row, changed, numbers, layout, **options) is None
        assert original_key(row, source, numbers, layout, flagged=True) is None
        checks.append(True)
        return result

    with monkeypatch.context() as current:
        current.setattr(overlap, "_instruction_key", guarded)
        first = _load(client, case, "first.csv", original)
        assert checks and (first["ok"], first["rows_dup"], first["table_summary"]["unresolved"]) == (1, 1, 0)
    cold_reopen(database)
    second = _load(client, case, "again.csv", original)
    assert (second["ok"], second["rows_dup"], second["table_summary"]["unresolved"]) == (0, 2, 0)
    _check(client, case, 1, [4])
    assert withdraw(client, case, first) == 200
    cold_reopen(database)
    _check(client, case, 1, [2])
    _, restored = export_import(client, case)
    readded = _load(client, restored, "restored.csv", original)
    assert (readded["ok"], readded["rows_dup"]) == (0, 2)
    cold_reopen(database)
    _check(client, restored, 1, [4])
    assert withdraw(client, restored, readded) == 200
    _check(client, restored, 1, [2])
    assert withdraw(client, case, second) == 200
    _check(client, case, 0, [])
