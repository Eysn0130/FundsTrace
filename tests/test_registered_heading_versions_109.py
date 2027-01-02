"""The printed cells of a saved preview cannot gain a new meaning while it is being checked."""
from decimal import Decimal
from io import BytesIO

import pytest

from app import importer, table_archive, table_amount_sign as sign, table_import, table_structure_reading as structure
from app.services import imports
from test_review_direction_fixes import _zip
from test_reviewed_money_paths_37 import HEAD, OTHER, OWN, entry
from test_staged_binding_costs import close
from test_statement_evidence import encoded


def _saved(version):
    return {imports.READINGS_KEY: {**imports._current_readings(),
                                   structure.RECEIPT_KEY: version, sign.RECEIPT_KEY: 29}}


def _replay(lines, version, archive=False):
    request = _saved(version) if version else {imports.READINGS_KEY: imports._current_readings()}
    data, suffix, profile = encoded(lines), ".csv", table_import.PROFILE
    if archive:
        data, suffix, profile = _zip("part.csv", data), ".zip", table_archive.PROFILE
    opts = imports._reading_options({"filename": "synthetic" + suffix}, request)
    parsed = imports._parse(BytesIO(data), suffix=suffix, table_profile=profile, **opts)
    plan = parsed[0].attrs["table_plan"]
    try:
        original = {row["record_no"]: row["source_row"] for row in plan["records"]}
        readings = table_import.source_readings(plan)
        assert importer.valid_readings(readings)
        assert readings[structure.RECEIPT_KEY] == f"table-structure-reading-v{version or structure.VERSION}"
        assert readings[sign.RECEIPT_KEY] == ("amount-sign-reading-v29" if version else sign.READING)
        return [(original[r["_source_row"]], Decimal(r["amount"]), r["currency"],
                 r["payer_account"], r["payee_account"]) for r in plan["rows"]]
    finally:
        close(plan)


@pytest.mark.parametrize("archive", [False, True])
@pytest.mark.parametrize("version", [24, 25, 26])
@pytest.mark.parametrize("label", ["银行附言", "摘要"])
def test_earlier_amount_rules_still_see_exactly_their_own_reversals(archive, version, label):
    # Dated rows, all money out. The reversal on the first day has no earlier
    # partner. The third can only reverse the second. An old reader saw that
    # instruction in 摘要, never in 银行附言.
    lines = [[*HEAD, label], *[entry(i, "出", "12.34", "冲正" if i in (1, 3) else "交易成功") for i in range(1, 5)]]
    plain = [(i, Decimal("12.34"), "CNY", OWN, OTHER) for i in (2, 3, 4, 5)]
    reversed_rows = [plain[0], plain[-1]]
    earlier = plain if label == "银行附言" else reversed_rows
    assert _replay(lines, version, archive) == earlier
    assert _replay(lines, None, archive) == reversed_rows
    assert _replay(lines, version, archive) == earlier


@pytest.mark.parametrize("version", [25, 26])
@pytest.mark.parametrize("index,word", [(3, "收款付款标志"), (4, "打印交易金额"), (4, "业务金额"), (4, "交易金額")])
def test_new_single_role_names_do_not_fill_a_hole_in_a_saved_preview(index, word, version):
    names = HEAD.copy()
    names[index] = word
    lines = [names, *[entry(i, "出", "12.34") for i in range(1, 5)]]
    assert _replay(lines, version) == []
    assert _replay(lines, None) == [(i, Decimal("12.34"), "CNY", OWN, OTHER) for i in (2, 3, 4, 5)]


@pytest.mark.parametrize("version", [25, 26])
def test_two_side_amounts_keep_the_direction_and_line_of_every_new_payment(version):
    lines = [[*HEAD[:3], "付出金额", "存入金额"],
             *[entry(i, "出", "0")[:3] + ([str(i), ""] if i % 2 == 0 else ["", str(i)]) for i in range(1, 5)]]
    assert _replay(lines, version) == []
    assert _replay(lines, None) == [(i + 1, Decimal(i), "CNY", *((OWN, OTHER) if i % 2 == 0 else (OTHER, OWN)))
                                    for i in range(1, 5)]


def test_a_clock_word_cannot_enable_an_earlier_day_without_a_new_preview():
    lines = [["日期", "时间", *HEAD[1:]], *[[f"2026-05-{i:02d}", "上午10时", OWN, OTHER, "出", "1.25"]
                                            for i in range(1, 5)]]
    assert _replay(lines, 26) == []
    assert _replay(lines, None) == [(i, Decimal("1.25"), "CNY", OWN, OTHER) for i in (2, 3, 4, 5)]


@pytest.mark.parametrize("value", [True, False, 29.0, 31.0, "29", "31", None])
def test_an_unregistered_type_cannot_select_a_balance_policy(value):
    assert sign.session_read({imports.READINGS_KEY: {sign.RECEIPT_KEY: value}}) is False


@pytest.mark.parametrize("field,version", [(sign.RECEIPT_KEY, 31.0), (structure.RECEIPT_KEY, 28.0)])
def test_malformed_identity_cannot_elide_the_comparison(field, version):
    current = {imports.READINGS_KEY: {**imports._current_readings(), field: version}}
    assert imports._pending_readings(current) == [field]
    assert structure.session_reading(version) is False


def test_each_saved_reading_and_its_preview_comparison_agree():
    q = _saved(26)
    assert set(imports._pending_readings(q)) == {sign.RECEIPT_KEY, structure.RECEIPT_KEY}
    opts = imports._readings_off(imports._pending_readings(q), q)
    assert opts["amount_sign"] == 29 and opts["structure_reading"] == 26
