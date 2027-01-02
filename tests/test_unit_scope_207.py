"""A scale can be provisional for several payments while the review asks for it just once."""
import json
from decimal import Decimal

import pytest

from app import source_ledger, table_amount_sign as sign
from test_canvas_confirmed import ask
from test_confirmed_totals import read, shown
from test_cross_source_support import withdraw
from test_folder_evidence import archive
from test_mirror_pending_groups import export_import
from test_ownership_scope_207 import all_surfaces, cold, grouped, receipt, respond, sheet_bytes
from test_signed_amount_direction import _csv, _import
from test_unit_written_beside_the_table import HEAD, OWN, _rows


def test_one_sheet_has_no_unit(client, database, make_case):
    raw = sheet_bytes([("甲", [["单位：万元"], HEAD, *_rows()]), ("乙", [HEAD, *_rows(3)])])
    case = int(make_case("independent scale"))
    _, job = _import(client, case, "amounts.xlsx", raw)
    src = job["result"]["source_id"]
    cold(database, case)
    result = receipt(client, case, src, raw)
    [question] = source_ledger.open_questions(case)
    assert question["field"] == "unit"
    for path in ("worksheets/0001", "worksheets/0002"):
        rows = read(client, f"/api/v1/cases/{case}/imports/{src}/review", member_path=path)["items"]
        imported = [item for item in rows if item["flow_id"]]
        assert len(imported) == 3
        booked = "125000.00" if path.endswith("1") else "12.50"
        for item in imported:
            assert item["original"][2]["value"] == "12.50"
            assert item["preview"]["amount"] == json.loads(item["details"][source_ledger.FIELD])["row"]["amount"] == booked
        assert sum(sign.QUESTION in item["details"] for item in imported) == (path == "worksheets/0002")
    assert result["table_summary"]["currency_totals"] == {"CNY": "375037.50"}
    assert result["table_summary"]["currency_direction_totals"] == {"CNY": {"in": "375037.50", "out": "0.00"}}
    expected = 3, "375000.00", 3, "37.50"
    all_surfaces(client, case, OWN, expected, expected, None)
    assert "待认定 3 笔 CNY 37.50" in ask(case, party=OWN)
    grouped(case, "unit", 3, "37.50")
    assert source_ledger.question_export_note(case).count("1 条记录金额单位待判定") == 1
    _, restored = export_import(client, case)
    cold(database, restored)
    all_surfaces(client, int(restored), OWN, expected, expected, None, draw=False)
    # One original states yuan for exactly one posting. Even its two
    # equally sized neighbours still depend on the scale question.
    explicit = [*HEAD[:2], "交易金额(元)", *HEAD[3:]]
    _, known = _import(client, case, "supplement.csv", _csv(explicit, [_rows(3)[1]]))
    cold(database, case)
    assert shown(read(client, f"/api/v1/cases/{case}/stats")["certainty"]) == (4, "375012.50", 2, "25.00")
    grouped(case, "unit", 2, "25.00")
    assert shown(read(client, f"/api/v1/cases/{restored}/stats")["certainty"]) == expected
    assert withdraw(client, case, known["result"]) == 200
    cold(database, case)
    assert shown(read(client, f"/api/v1/cases/{case}/stats")["certainty"]) == expected
    assert withdraw(client, case, result) == 200
    assert read(client, f"/api/v1/cases/{case}/stats")["flows"] == 0


def test_sheet_order_and_independently_scaled_rows():
    from test_an_own_account_only_in_a_name import read as parse
    from app import table_question_scope as scope

    unmarked = _rows(3)
    unmarked[1][2] = "12.50元"
    explicit = ["交易时间", "本方账号", "交易金额(元)", *HEAD[3:]]
    pages = [("甲", [["单位：万元"], HEAD, *_rows()]), ("乙", [HEAD, *unmarked]),
             ("丙", [explicit, *_rows(6)])]
    for order in (pages, pages[::-1]):
        plan, _, _ = parse("units.xlsx", order)
        planned = {r["record_no"]: r for r in plan["records"]}
        result = [(planned[r["_source_row"]]["details"]["sheet"], r["amount"]) for r in plan["rows"]]
        assert sorted(result) == sorted([("甲", Decimal("125000.00"))] * 3 + [(sheet, Decimal("12.50")) for sheet in "乙丙" for _ in range(3)])
        assert [(r["details"]["sheet"], r["source_row"]) for r in plan["records"]
                if scope.SCALE in r["details"]] == [("乙", 2), ("乙", 4)]
        assert [(r["details"]["sheet"], r["source_row"]) for r in plan["records"]
                if json.loads(r["details"].get(sign.QUESTION, "{}")).get("field") == "unit"] == [("乙", 2)]


@pytest.mark.parametrize("line,values,open_rows", [
    ("单位：万元 各数另行放大", "125000.00", 6), ("单位：元，按惯例折算", "12.50", 6),
    ("合计：75.00万元", "12.50", 6), ("期末余额：175.00万元", "12.50", 6),
    ("合计：0.0075万元", "12.50", 0), ("授信额度：75.00万元", "12.50", 0),
    ("单位：万元", "125000.00", 0), ("单位：元", "12.50", 0), ("", "12.50", 0)])
def test_caption_and_total_apply_to_the_physical_amounts(line, values, open_rows):
    from app import table_question_scope as scope
    from test_unit_written_beside_the_table import _plan

    plan = _plan([[line]] if line else [])
    assert [r["amount"] for r in plan["rows"]] == [Decimal(values)] * 6
    members = [r for r in plan["records"] if scope.SCALE in r["details"]]
    assert len(members) == open_rows
    assert all(r["disposition"] == "accepted" for r in members)
    questions = [json.loads(r["details"][sign.QUESTION]) for r in plan["records"] if sign.QUESTION in r["details"]]
    assert [q["field"] for q in questions] == ["unit"] * bool(open_rows)


@pytest.mark.parametrize("extra,cells,claim", [
    ("备注编号", ["200"] * 6, "1200"), ("交易币种", ["CNY"] * 3 + ["USD"] * 3, "75.00"),
])
def test_aggregate_cannot_be_proved_by_an_unrelated_numeric_column_or_by_mixing_currencies(extra, cells, claim):
    from app import table_question_scope as scope
    from test_an_own_account_only_in_a_name import read as parse

    body = [[*r, cell] for r, cell in zip([*_rows(), *_rows(3)], cells)]
    plan, _, asked = parse("ordinary.xlsx", [("明细", [[*HEAD, extra], *body, [f"合计：{claim}万元"]])])
    assert [r["amount"] for r in plan["rows"]] == [Decimal("12.50")] * 6
    assert not any(field == "unit" for field, _ in asked)
    assert all(scope.SCALE not in r["details"] for r in plan["records"])


def test_implicit_scale_and_unanswered_owner_remain_independent(client, database, make_case):
    from test_an_own_account_only_in_a_name import OWN as NAMED, HEAD as NAMED_HEAD, rows

    # A status takes the first place. One distinct row asks about the scale, another about the file name.
    plain = [[*line, "处理中" if n == 0 else "成功"] for n, line in enumerate(rows(11))]
    raw = sheet_bytes([("明细", [[*NAMED_HEAD, "交易状态"], *plain]), ("有单位", [["单位：万元"], HEAD, *_rows()])])
    case = int(make_case("scale and owner"))
    _, job = _import(client, case, NAMED + ".xlsx", raw)
    src = job["result"]["source_id"]
    path = "worksheets/0001"
    base = f"/api/v1/cases/{case}"

    def check(src, fields):
        cold(database, case)
        questions = source_ledger.open_questions(case)
        assert sorted(q["field"] for q in questions) == sorted(fields)
        assert len({q["record_no"] for q in questions}) == len(fields)
        assert shown(read(client, base + "/stats")["certainty"]) == (3, "375000.00", 6, "615.00")
        profile = read(client, "/api/account-registry/profile", case_id=case, account=NAMED)
        assert shown(profile["certainty"]) == (0, "0.00", 6, "615.00")
        items = read(client, f"{base}/imports/{src}/review", member_path=path)["items"]
        [owner] = [item for item in items if "table_account" in item]
        return owner

    owner = check(src, ["status", "unit", "account"])
    assert owner["source_row"] == 4 and owner["table_account"]["value"] is None
    assert respond(client, database, case, src, path, 3, "万元", status=422, field="unit") == "answer_invalid"
    src = respond(client, database, case, src, path, 4, "statement")
    assert check(src, ["status", "unit"])["table_account"]["value"] == "statement"
    src = respond(client, database, case, src, path, 4, None)
    restored = check(src, ["status", "unit", "account"])
    assert restored["flow_id"] != owner["flow_id"]
    assert {k: v for k, v in restored.items() if k != "flow_id"} == {k: v for k, v in owner.items() if k != "flow_id"}


def test_zip_total_has_its_own_account_and_currency(client, database, make_case):
    from app import table_question_scope as scope

    other = "6200990000000000046"
    head = ["交易时间", "本方账号", "交易金额", "收付标志", "对方账号", "交易币种"]
    details = [[f"2026-04-0{i} 09:05:00", who, money, "收", "6200880000000000019", code]
               for i, (who, money, code) in enumerate([(other, "1.01", "CNY"), (other, "2.02", "CNY"),
                   (OWN, "3.03", "USD"), (OWN, "4.04", "USD"), (OWN, "5.01", "CNY"), (OWN, "6.02", "CNY")], 1)]
    raw = archive([("甲/amounts.csv", _csv(head, [*details, ["合计：11.03万元", "", "", "", "", ""]])),
                   ("乙/amounts.csv", _csv(head, [["2026-05-01 09:00:00", OWN, "0.09", "收", "6200880000000000019", "CNY"]]))])
    case = int(make_case("two currency ledgers"))
    _, job = _import(client, case, "totals.zip", raw)
    src = job["result"]["source_id"]
    cold(database, case)
    summary = receipt(client, case, src, raw)["table_summary"]
    assert summary["currency_totals"] == {"CNY": "14.15", "USD": "7.07"}
    base = f"/api/v1/cases/{case}"
    items = read(client, base + f"/imports/{src}/records", page_size=100)["items"]
    assert [(r["member_path"], r["source_row"]) for r in items if scope.SCALE in r["details"]] == [
        ("甲/amounts.csv", 6), ("甲/amounts.csv", 7)]
    [question] = [r for r in items if sign.QUESTION in r["details"]]
    assert question["source_row"] == 6 and json.loads(question["details"][sign.QUESTION])["cells"][0]["raw"] == "5.01"
    expected = read(client, base + "/stats")["certainty"]
    assert expected["confirmed"] == {"cnt": 5, "amount_totals": [
        {"currency": "CNY", "amount": "3.12", "count": 3}, {"currency": "USD", "amount": "7.07", "count": 2}]}
    assert expected["open"] == {"cnt": 2, "amount_totals": [{"currency": "CNY", "amount": "11.03", "count": 2}]}
    assert shown(read(client, base + "/flows", currency="USD")["certainty"]) == (2, "7.07", 0, "0.00")
    assert shown(read(client, base + "/flows", account=other)["certainty"]) == (2, "3.03", 0, "0.00")
    assert shown(read(client, base + "/flows", account=OWN, currency="CNY")["certainty"]) == (1, "0.09", 2, "11.03")
    assert shown(read(client, base + f"/imports/{src}/report", member_path="甲/amounts.csv",
                      account=OWN, currency="CNY")["summary"]["in_certainty"]) == (0, "0.00", 2, "11.03")
    _, restored = export_import(client, case)
    cold(database, restored)
    assert read(client, f"/api/v1/cases/{restored}/stats")["certainty"] == expected


@pytest.mark.parametrize("order", [1, -1])
def test_unread_caption_does_not_change_the_explicit_next_table(order):
    from app import table_question_scope as scope
    from test_unit_written_beside_the_table import _plan

    captions = ["单位：万元 各数另行放大", "单位：元"][::order]
    plan = _plan([[captions[0]]], between=[[captions[1]], HEAD])
    expected = [[Decimal("125000.00")] * 3, [Decimal("12.50")] * 3][::order]
    assert [r["amount"] for r in plan["rows"]] == expected[0] + expected[1]
    uncertain = [r["source_row"] for r in plan["records"] if scope.SCALE in r["details"]]
    assert uncertain == ([3, 4, 5] if order == 1 else [8, 9, 10])
    assert [r["source_row"] for r in plan["records"] if sign.QUESTION in r["details"]] == uncertain[:1]


def test_no_free_row_keeps_both_questions_beside_the_currency():
    from app import table_question_scope as scope
    from test_an_own_account_only_in_a_name import OWN as NAMED, read as parse
    from test_ownership_scope_207 import busy

    plan, _, _ = parse(NAMED + ".xlsx", [("未说明", busy(3, 0)), ("已说明", [["单位：万元"], HEAD, *_rows()])])
    first, *rest = [r for r in plan["records"] if r["member_path"] == "worksheets/0001"]
    assert [json.loads(r["details"][sign.QUESTION])["field"] for r in (first, *rest)] == ["currency"] * 3
    details = first["details"]
    assert scope.account_question(details)["table"] == 1
    assert json.loads(details[scope.ALSO_SCALE])["field"] == "unit"
    assert all({scope.OWNER, scope.SCALE}.issubset(r["details"]) for r in (first, *rest))
    assert all(scope.ALSO_SCALE not in r["details"] and scope.ALSO_OWNER not in r["details"] for r in rest)
    assert scope.valid(details, first["source_row"])
    assert not scope.valid({**details, scope.OWNER: "1/file/6222000000000000041"}, first["source_row"])
    assert not scope.valid({**details, scope.SCALE: "2"}, first["source_row"])
    for key, change in ((scope.ALSO_SCALE, {"table": True}), (scope.ALSO_SCALE, {"reason": None}),
                        (scope.ALSO_OWNER, {"candidates": ["above", "stated"]}), (scope.ALSO_OWNER, {"candidates": [[]]})):
        assert not scope.valid({**details, key: json.dumps({**json.loads(details[key]), **change})}, first["source_row"])


def test_a_sheet_title_cannot_register_an_ownership_or_unit_question(client, database, make_case):
    from app import table_question_scope as scope

    # An original title is a value in the journal. Only actual keys describe a dependency.
    sheets = [(title, [HEAD, _rows(i)[0]]) for i, title in enumerate(sorted(scope.DETAILS))]
    case = int(make_case("marker words in ordinary sheet titles"))
    _, job = _import(client, case, "plain.xlsx", sheet_bytes(sheets))
    cold(database, case)
    base = f"/api/v1/cases/{case}"
    records = read(client, base + f"/imports/{job['result']['source_id']}/records", page_size=50)["items"]
    assert {item["details"]["sheet"] for item in records} == scope.DETAILS
    assert all(scope.DETAILS.isdisjoint(item["details"]) for item in records)
    assert not source_ledger.open_questions(case)
    assert shown(read(client, base + "/stats")["certainty"]) == (4, "50.00", 0, "0.00")
    assert shown(read(client, "/api/account-registry/profile", case_id=case, account=OWN)["certainty"]) == (4, "50.00", 0, "0.00")


def test_scale_reread_changes_only_certainty_and_can_return_to_the_earlier_receipt(client, database, make_case, monkeypatch):
    from app.services import upgrade_reread
    from test_printed_clock_118 import _before_hour_reading
    from test_row_direction_answer import source
    from test_upgrade_reread import revert_current, status

    raw = sheet_bytes([("甲", [["单位：万元"], HEAD, *_rows()]), ("乙", [HEAD, *_rows(3)])])
    case = int(make_case("previous scale receipt"))
    with monkeypatch.context() as prior:
        _before_hour_reading(prior, version=35, generation=124)
        _, job = _import(client, case, "amounts.xlsx", raw)
    old = job["result"]["source_id"]
    cold(database, case)
    earlier = receipt(client, case, old, raw)
    assert earlier["readings"]["table_structure"] == "table-structure-reading-v35"

    def split(cid):
        stats = read(client, f"/api/v1/cases/{cid}/stats")
        assert stats["flows"] == 6 and stats["amount_totals"] == [{"currency": "CNY", "amount": "375037.50"}]
        return shown(stats["certainty"])

    # Historical v35 has only the single anchor and no membership evidence.
    historical = 5, "375025.00", 1, "12.50"
    assert split(case) == historical
    _, packaged = export_import(client, case)
    assert upgrade_reread.run_pending()["reread"] == 1
    cold(database, case)
    new = source(database, case)
    assert new != old
    current = receipt(client, case, new, raw)
    assert current["table_summary"]["currency_totals"] == earlier["table_summary"]["currency_totals"]
    assert split(case) == (3, "375000.00", 3, "37.50")
    assert [item["field"] for item in source_ledger.open_questions(case)] == ["unit"]
    assert status(client, packaged)["state"] == "none" and split(packaged) == historical
    assert revert_current(client, case).raise_for_status().json()["state"] == "reverted"
    cold(database, case)
    assert source(database, case) == old and receipt(client, case, old, raw) == earlier
    assert split(case) == historical and upgrade_reread.run_pending()["reread"] == 0
