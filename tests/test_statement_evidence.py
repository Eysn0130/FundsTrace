"""Independent checks of explicit units, signs, negations and the saved reading."""
from contextlib import contextmanager
from contextvars import ContextVar
import csv
from decimal import Decimal
from io import StringIO
import json

import pytest

from app import statement_evidence, table_import
from app.services import imports, upgrade_reread
from test_cross_source_support import cold_reopen, register, withdraw
from test_mirror_pending_groups import export_import
from test_repayment_lifecycle import receipt
from test_review_direction_fixes import _commit, _zip
from test_reviewed_money_paths_37 import HEAD, OTHER, OWN, entry, read
from test_upgrade_reread import facts, revert_current, status


def encoded(rows):
    stream = StringIO()
    csv.writer(stream).writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


def scale(first="元", second="万元", *, third=None, owner=OWN, currency="人民币"):
    labels = [*HEAD, "币种", "摘要"]
    final = entry(4, "收", "1.23", currency, "合成货款")
    final[1] = owner
    return [["单位", first, "", "", "", "", ""], labels, entry(1, "付", "10.25", "人民币", "货款"),
            entry(2, "收", "11.00", "人民币", "货款"), ["单位", second, "", "", "", "", ""], labels,
            entry(3, "付", "12.34", "人民币", "货款"), *([["单位", third, "", "", "", "", ""]] if third else []),
            labels, final]


def denies(flag="否", words="冲正", columns=("冲正标志",)):
    head = HEAD + ["账户余额", *columns, "备注"]
    return [head, entry(1, "付", "100.00", "900.00", *(["否"] * len(columns)), "货款"), head,
            entry(2, "收", "100.00", "1000.00", *(flag if isinstance(flag, tuple) else [flag]), words),
            entry(3, "付", "50.00", "950.00", *(["否"] * len(columns)), "购物")]


def signed(direction="收", word="期末余额"):
    return [HEAD + ["账户余额", "摘要"], entry(1, "付", "100.00", "1800.00", "货款"),
            entry(2, direction, "900.00", "900.00", word, party=""), entry(3, "付", "50.00", "850.00", "货款")]


@pytest.mark.parametrize("first,second,third,expected", [
    ("万元", "元", None, [-102500, 110000, "-12.34", "1.23"]),
    ("元", "万元", None, ["-10.25", "11", -123400, 12300]),
    ("千元", "万元", "元", [-10250, 11000, -123400, "1.23"]),
    ("万元", "千元", None, [-102500, 110000, -12340, 1230]),
])
def test_scales_remain_local_to_the_current_header(first, second, third, expected):
    records, flows = read(*scale(first, second, third=third))
    assert [v for _, _, v in flows] == [Decimal(x) for x in expected]
    assert all(c == "CNY" for _, c, _ in flows)
    assert all(n in records for n in (3, 4, 7, 10 if third else 9))


@pytest.mark.parametrize("owner,currency", [(OTHER, "人民币"), ("", "人民币"), (OWN, "美元")])
def test_an_unproved_continuation_never_converts_another_ledger(owner, currency):
    records, flows = read(*scale(owner=owner, currency=currency))
    assert 9 not in [i for i, _, _ in flows]
    assert records[9]["disposition"] == "unresolved"


@pytest.mark.parametrize("heading", ["是否冲正", "冲正标志", "冲正标识", "冲正标记", "是否冲正交易"])
@pytest.mark.parametrize("negative", ["否", "非冲正", "未冲正", "N"])
def test_negative_header_overrules_a_customers_claim(heading, negative):
    records, flows = read(*denies(negative, columns=(heading,)))
    assert [i for i, _, _ in flows] == [2, 4, 5]
    assert "possible_reversal_reason" in records[4]["details"]
    assert not any("reversal_pair_row" in r["details"] for r in records.values())


def test_disagreeing_structured_indicators_are_not_picked_by_column_order():
    for flags in (("是", "否"), ("否", "是")):
        records, flows = read(*denies(flags, words="货款", columns=("是否冲正", "冲正标志")))
        assert [i for i, _, _ in flows] == [2, 4, 5]
        assert "possible_reversal_reason" in records[4]["details"]


def test_nonconflicting_reversal_controls():
    for flag, words in (("是", "货款"), ("", "冲正")):
        records, flows = read(*denies(flag, words))
        assert flows == [(5, "CNY", Decimal("-50"))]
        assert records[2]["reason_code"] == records[4]["reason_code"] == "reversal_pair"
    records, flows = read(*denies("否", "未冲正"))
    assert [i for i, _, _ in flows] == [2, 4, 5]
    assert "possible_reversal_reason" not in records[4]["details"]


@pytest.mark.parametrize("direction,admit", [("付", True), ("收", False)])
@pytest.mark.parametrize("descending", [False, True])
def test_a_signed_balance_step_only_proves_its_own_direction(direction, admit, descending):
    h, *rows = signed(direction)
    records, flows = read(h, *rows[:: -1 if descending else 1])
    assert (3 in {i for i, _, _ in flows}) is admit
    if not admit:
        assert records[3]["reason_code"] == "balance_line_pending"
    else:
        assert dict((i,v) for i,_,v in flows)[3] == Decimal("-900")


@contextmanager
def previous(monkeypatch):
    with monkeypatch.context() as old:
        old.setattr(statement_evidence, "_ACTIVE", ContextVar("former_evidence", default=False))
        old.setattr(upgrade_reread, "REREAD_GENERATION", 104)
        old.delitem(imports._READING_GATES, statement_evidence.RECEIPT_KEY)
        yield


@pytest.mark.parametrize("factory", [scale, denies, signed])
def test_saved_preview_cannot_commit_changed_money(client, database, make_case, monkeypatch, factory):
    case = make_case("合成已保存预览")
    raw = encoded(factory())
    with previous(monkeypatch):
        view = client.post(f"/api/v1/cases/{case}/imports/preview",
                           files={"file": ("synthetic.csv", raw)}).raise_for_status().json()
    done = _commit(client, case, view)
    assert done["stage"] == "error" and statement_evidence.REPREVIEW in json.dumps(done)
    assert not facts(database, case)["flows"]


def total(database, cid):
    rows = facts(database, cid)["flows"]
    return sorted((x["currency"], Decimal(x["amount"]), x["payee_account"] == OWN) for x in rows)


@pytest.mark.parametrize("archive", [False, True])
def test_current_units_survive_restart_and_remain_reversible(client, database, make_case, archive):
    case = make_case("合成单位原件")
    raw = encoded(scale())
    src = ("packet.zip", _zip("example.csv", raw)) if archive else ("example.csv", raw)
    first = register(client, case, src)
    expected = [("CNY", Decimal(a), incoming) for a, incoming in (("10.25", False), ("11", True),
                                                                  ("12300", True), ("123400", False))]
    assert total(database, case) == expected
    original = receipt(database, case)
    assert original[statement_evidence.RECEIPT_KEY] == statement_evidence.POLICY
    cold_reopen(database)
    assert total(database, case) == expected
    _, copy = export_import(client, case)
    assert total(database, copy) == expected and receipt(database, copy) == original
    assert withdraw(client, case, first) == 200
    assert total(database, case) == [] and total(database, copy) == expected


def test_reread_uses_current_scale_and_one_click_return(client, database, make_case, monkeypatch):
    case = make_case("合成历史单位")
    with previous(monkeypatch):
        register(client, case, ("original.csv", encoded(scale())))
    before = facts(database, case)
    old = receipt(database, case)
    assert statement_evidence.RECEIPT_KEY not in old
    assert total(database, case)[-1][1] == Decimal("12.34")
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert total(database, case)[-1][1] == Decimal("123400")
    assert receipt(database, case)[statement_evidence.RECEIPT_KEY] == statement_evidence.POLICY
    cold_reopen(database)
    assert total(database, case)[-1][1] == Decimal("123400")
    assert status(client, case)["revert_available"]
    assert upgrade_reread.run_pending()["reread"] == 0
    revert_current(client, case).raise_for_status()
    assert facts(database, case) == before and receipt(database, case) == old


@pytest.mark.parametrize("version", [None, 0, True, 1.0, "1", -1, 2])
def test_current_only_with_an_exact_reading(version):
    stored = {imports.READINGS_KEY: {**imports._current_readings(), statement_evidence.RECEIPT_KEY: version}}
    assert imports._pending_readings(stored) == [statement_evidence.RECEIPT_KEY]
    assert not statement_evidence.saved(version) and statement_evidence.saved(1)


@pytest.mark.parametrize("broken", ["foreign", "other", "masked", "conflict"])
def test_no_revival_of_a_multiplier_after_an_unproved_section(broken):
    rows = scale()
    if broken == "foreign":
        rows[-1][5] = "美元"
    elif broken == "other":
        rows[-1][1] = OTHER
    elif broken == "masked":
        rows[-1][1] = "6200******0001"
    elif broken == "conflict":
        rows[-2:-2] = [["单位", "元"], ["单位", "万元"]]
    again = entry(5, "收", "1.00", "人民币", "合成货款")
    explicit = entry(6, "收", "2.00", "人民币", "合成货款")
    labels = rows[1]
    records, flows = read(*rows, labels, again, ["单位", "元"], labels, explicit)
    assert {n for n, _, _ in flows} == {3, 4, 7, len(rows) + 5}
    assert records[len(rows)]["disposition"] == records[len(rows) + 2]["disposition"] == "unresolved"
    assert flows[-1] == (len(rows) + 5, "CNY", Decimal("2.00"))


@pytest.mark.parametrize("prior", [False, True])
def test_direction_reconstruction_follows_the_registered_reading(client, make_case, monkeypatch, prior):
    from contextlib import nullcontext
    from test_automatic_table_import import preview
    from test_import_posting_role_trial import no_models
    from test_ordinary_role_headers import HEAD as heading, ROW as row
    from test_table_structure_reading import lines
    no_models(client, monkeypatch)
    cid = make_case("合成收付回读")
    with previous(monkeypatch) if prior else nullcontext():
        view = preview(client, cid, lines([*heading, "摘要描述"], [*row, "转账"]))
    imports.import_preview_cache.discard(view["import_id"])
    seen = []
    parse = table_import.parse

    def observe(*args, **kwargs):
        if "_explicit_statement" in kwargs:
            seen.append((kwargs["_explicit_statement"], kwargs["_return_interval"]))
        return parse(*args, **kwargs)

    monkeypatch.setattr(table_import, "parse", observe)
    path = f"/api/v1/cases/{cid}/imports/{view['import_id']}/layout-review/model-trial"
    body = {"revision": view["layout_review"]["revision"], "member_path": "table.csv",
            "header_row": 1, "source_row": 2, "field": "own_direction_amount"}
    reply = client.post(path, json=body).raise_for_status().json()
    assert reply["state"] == "rule" and reply["reason"] == "source_posting_roles_rule"
    assert reply["packet"]["facts"]["source_posting_roles"]["rows"] == [
        {"source_row": 2, "direction": "out", "amount_column": 5}]
    assert seen and all(item == (not prior, True) for item in seen)
