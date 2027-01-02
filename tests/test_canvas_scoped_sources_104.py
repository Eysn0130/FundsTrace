"""Explicit inputs and account identifiers in canvas answers and Office rows. Synthetic imports only."""
import re

import pytest

from app import analysis_snapshot
from app.services import case_database
from test_agent_file_ways import export
from test_canvas_confirmed import ask, office, reopen
from test_canvas_query import binding, desktop, register as grant, send  # noqa: F401
from test_canvas_selection_91 import shown, statement
from test_canvas_sums import asker
from test_cross_source_support import register, withdraw
from test_unread_files import bring_in, zipped

NUMBER = "SYN-210"
QUESTION = "查一下 wanted.csv 的流水号 SYN-210 的原件，哪个文件第几行？"
REQUEST = "把 wanted.csv 里的流水号 SYN-210 导出到 result.xlsx"
PAYER = "6222000000000018"
PAYEE = "6222000000000026"
OTHER = "6222000000000034"
TEN = statement(NUMBER, "10.00", "选中的付款")
NINETY = statement(NUMBER, "90.00", "另一笔付款", 2)


def exported(client, desktop, case, question, **conditions):
    scope = {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}
    key = grant(desktop, binding(client, scope))
    try:
        return export(desktop, key, question, conditions=conditions)
    finally:
        send(desktop, {"method": "revoke", "grant": key})


def repeated(client, case, reverse=False, other="unwanted.csv"):
    files = [("wanted.csv", TEN), (other, NINETY)]
    return {file[0]: register(client, case, file) for file in (reversed(files) if reverse else files)}


def check_ten(result, place="wanted.csv 第 2 行"):
    assert "sums" in result, (place, result)
    assert [row[-3:] for row in result["sums"]] == [["CNY", "1", "10.00"]]
    assert result["count"] == 1 and not result["more"]
    assert result["rows"] == [["2026-03-01 10:00:00", "合成甲", PAYER, "合成乙", PAYEE, "CNY",
                               "10.00", "选中的付款", NUMBER, place, ""]]
    assert "范围待核" not in result["title"], result["title"]


def listed(case, ids, **target):
    """The observation handles linked by case_db_summary, independent of the Office payload."""
    tool = asker(case)
    try:
        text = tool(**target)
        assert tool.facts.listed == ids, text
        return text
    finally:
        case_database.release(case)


@pytest.mark.parametrize("reverse", [False, True])
def test_explicit_input_and_suffix_collision(client, make_case, desktop, database, reverse):
    case = make_case("Synthetic suffix collision")
    repeated(client, case, reverse)
    reopen(database, case)
    said = shown(client, desktop, case, QUESTION)
    assert "| CNY | 1 | 10.00 |" in said and "90.00" not in said, said
    assert re.findall(r"ftrow:(\d+)", said) == ["2" if reverse else "1"]
    assert "原件 wanted.csv 第 2 行原格" in said and "交易金额 = 10.00" in said and "unwanted.csv" not in said
    check_ten(office(client, desktop, case, file="WANTED.CSV", trade_no=NUMBER))
    check_ten(exported(client, desktop, case, REQUEST, trade_no=NUMBER))
    check_ten(exported(client, desktop, case, "把“wanted.csv”里的流水号 SYN-210 导出到 unwanted.csv", trade_no=NUMBER))


@pytest.mark.parametrize("reverse", [False, True])
def test_withdrawn_input_cannot_turn_into_a_fragment(client, make_case, desktop, database, reverse):
    case = make_case("Synthetic withdrawn input")
    sources = repeated(client, case, reverse)
    assert withdraw(client, case, sources["wanted.csv"]) == 200
    reopen(database, case)
    said = shown(client, desktop, case, QUESTION)
    assert "没有查到符合条件的流水" in said and "原格" not in said and "90.00" not in said, said
    assert office(client, desktop, case, file="wanted.csv")["empty"]
    assert exported(client, desktop, case, REQUEST, trade_no=NUMBER)["empty"]
    assert "| CNY | 1 | 90.00 |" in ask(case, file="unwanted.csv")


def test_open_direction_is_qualified_by_the_exact_source(client, make_case, desktop):
    from test_canvas_confirmed import book

    case = make_case("Synthetic unresolved suffix")
    register(client, case, ("wanted.csv", TEN))
    register(client, case, ("unwanted.csv", book(("合成乙", "", "777.00", "成功"), ("合成丙", "出", "11.00", "成功"))))
    warning = "另有 1 笔 CNY 777.00 收付方向待定，没有计入"
    for file, expected in (("wanted.csv", False), ("unwanted.csv", True), ("wanted", True)):
        assert (warning in ask(case, file=file)) == expected
        assert (warning in "".join(office(client, desktop, case, file=file)["notes"])) == expected


@pytest.mark.parametrize("other", ["other.csv", "unwanted.csv"])
def test_export_destination_is_not_an_input(client, make_case, desktop, other):
    case = make_case("Synthetic input and output names")
    repeated(client, case, other=other)
    check_ten(exported(client, desktop, case, REQUEST, trade_no=NUMBER))
    check_ten(exported(client, desktop, case, REQUEST, trade_no=NUMBER, file=other))
    all_rows = exported(client, desktop, case, "把流水号 SYN-210 导出到 wanted.csv", trade_no=NUMBER)
    assert [(row[6], row[9]) for row in all_rows["rows"]] == [
        ("10.00", "wanted.csv 第 2 行"), ("90.00", f"{other} 第 2 行")]


def collision(account=PAYEE):
    first = TEN.decode().replace(PAYEE, account)
    second = NINETY.decode().split("\n", 1)[1].replace(PAYEE, OTHER).replace("合成乙", f"合成商户{account}号")
    return (first + second).encode()


def test_payee_identifier_is_not_part_of_another_name(client, make_case, desktop, database):
    case = make_case("Synthetic account in a name")
    register(client, case, ("accounts.csv", collision()))
    reopen(database, case)
    result = office(client, desktop, case, payee=PAYEE)
    assert [(row[4], row[6]) for row in result["rows"]] == [(PAYEE, "10.00")], result["sums"]
    check_ten(result, "accounts.csv 第 2 行")
    said = listed(case, {1}, payee=PAYEE, original=True)
    assert "| CNY | 1 | 10.00 |" in said and "交易金额 = 10.00" in said and "90.00" not in said, said
    said = shown(client, desktop, case, f"付给账号 {PAYEE} 的有几笔？", extra={"payee": PAYEE})
    assert "| CNY | 1 | 10.00 |" in said and "90.00" not in said and "(ftrow:1)" in said, said
    for name in ("合成商户", f"合成商户{PAYEE}号"):
        named = office(client, desktop, case, payee=name)
        assert [(row[4], row[6]) for row in named["rows"]] == [(OTHER, "90.00")]


def test_withdrawn_account_does_not_become_a_name_search(client, make_case, desktop, database):
    case = make_case("Synthetic typed withdrawal")
    source = register(client, case, ("account.csv", TEN))
    row = NINETY.decode().replace(PAYEE, OTHER).replace("合成乙", f"合成商户{PAYEE}号")
    register(client, case, ("merchant.csv", row.encode()))
    assert withdraw(client, case, source) == 200
    reopen(database, case)
    assert office(client, desktop, case, party=PAYEE)["empty"]
    assert "没有查到符合条件的流水" in listed(case, set(), payee=PAYEE)
    assert [(r[4], r[6]) for r in office(client, desktop, case, party="合成商户")["rows"]] == [(OTHER, "90.00")]


def test_card_precedence_is_local_to_the_case(client, make_case, desktop):
    # The first case has a card with this exact spelling. In the second it is solely a name.
    first, second = make_case("Synthetic posting card"), make_case("Synthetic literal name")
    card = "SYN-041"
    own = TEN.decode().replace("本方账号,", "本方账号,本方卡号,").replace(PAYER, f"{PAYER},{card}")
    other = NINETY.decode().replace(PAYER, OTHER).replace("合成甲", card)
    register(client, first, ("card.csv", own.encode()))
    for case in (first, second):
        register(client, case, ("name.csv", other.encode()))
    for case, account, amount in ((first, PAYER, "10.00"), (second, OTHER, "90.00"), (first, PAYER, "10.00")):
        result = office(client, desktop, case, payer=card)
        assert [(row[2], row[6]) for row in result["rows"]] == [(account, amount)]
        assert [row[-3:] for row in result["sums"]] == [["CNY", "1", amount]]


@pytest.mark.parametrize("account", ["0022000000000026", "SYN-041"])
@pytest.mark.parametrize("role,way,column", [("payer", "入", 2), ("payee", "出", 4)])
def test_identifiers_on_either_side_and_as_party(client, make_case, desktop, database, account, role, way, column):
    case = make_case("Synthetic typed identifier")
    data = collision(account).decode().replace(",出,", f",{way},")
    register(client, case, ("typed.csv", data.encode()))
    reopen(database, case)
    for field in (role, "party"):
        target = {field: account}
        result = office(client, desktop, case, **target)
        assert [row[-3:] for row in result["sums"]] == [["CNY", "1", "10.00"]]
        assert [(row[column], row[9]) for row in result["rows"]] == [(account, "typed.csv 第 2 行")]
        said = listed(case, {1}, original=True, **target)
        assert "交易金额 = 10.00" in said and "90.00" not in said
    if account.startswith("00"):
        assert office(client, desktop, case, party=account.lstrip("0"))["empty"]


def test_repeated_basename_needs_the_member_path(client, make_case, desktop, database):
    case = make_case("Synthetic archive twins")
    archive = zipped(**{"one/wanted.csv": TEN, "two/wanted.csv": NINETY})
    source = bring_in(client, case, "bundle.zip", archive)["result"]
    reopen(database, case)
    check_ten(office(client, desktop, case, file="one/wanted.csv"), "bundle.zip · one/wanted.csv 第 2 行")
    ambiguous = office(client, desktop, case, file="wanted.csv", trade_no=NUMBER)
    assert "refused" in ambiguous and "rows" not in ambiguous and not ambiguous.get("empty"), ambiguous
    assert "refused" in exported(client, desktop, case, REQUEST, trade_no=NUMBER)
    said = shown(client, desktop, case, QUESTION)
    assert "同名" in said and "ftrow:" not in said and "原格" not in said, said
    question = QUESTION.replace("wanted.csv", "one/wanted.csv")
    said = shown(client, desktop, case, question)
    assert "bundle.zip · one/wanted.csv 第 2 行原格" in said and "90.00" not in said, said
    assert withdraw(client, case, source) == 200
    reopen(database, case)
    assert office(client, desktop, case, file="one/wanted.csv")["empty"]


def test_container_qualified_member_does_not_fall_back_after_withdrawal(client, make_case, desktop, database):
    case = make_case("Synthetic repeated member paths")
    source = bring_in(client, case, "one.zip", zipped(**{"items/wanted.csv": TEN}))["result"]
    bring_in(client, case, "two.zip", zipped(**{"items/wanted.csv": NINETY}))
    reopen(database, case)
    assert "refused" in office(client, desktop, case, file="items/wanted.csv")
    for path in ("one.zip/items/wanted.csv", "one.zip · items/wanted.csv"):
        check_ten(office(client, desktop, case, file=path), "one.zip · items/wanted.csv 第 2 行")
        check_ten(exported(client, desktop, case, REQUEST.replace("wanted.csv", path), trade_no=NUMBER),
                  "one.zip · items/wanted.csv 第 2 行")
    assert withdraw(client, case, source) == 200
    reopen(database, case)
    for path in ("one.zip/items/wanted.csv", "one.zip · items/wanted.csv"):
        assert exported(client, desktop, case, REQUEST.replace("wanted.csv", path), trade_no=NUMBER)["empty"]
    assert "| CNY | 1 | 90.00 |" in ask(case, file="two.zip/items/wanted.csv")


def test_duplicate_standalone_name_can_be_selected_by_material(client, make_case, desktop):
    from app.services import materials

    case = make_case("Synthetic standalone twins")
    one = register(client, case, ("wanted.csv", TEN))
    register(client, case, ("wanted.csv", NINETY))
    refused = office(client, desktop, case, file="wanted.csv")
    assert "同名" in refused["refused"] and not refused.get("empty")
    label = materials.source(case, one["source_id"])["material_name"]
    assert [row[6] for row in office(client, desktop, case, file=label)["rows"]] == ["10.00"]
    assert "交易金额 = 10.00" in listed(case, {1}, file=label, original=True)


def test_input_without_a_printed_number_and_fragment_control(client, make_case, desktop):
    case = make_case("Synthetic input without number")
    repeated(client, case)
    assert office(client, desktop, case, file="wanted")["count"] == 2
    assert office(client, desktop, case, file=".csv")["count"] == 2
    request = "把 wanted.csv 里的流水导出到 result.xlsx"
    check_ten(exported(client, desktop, case, request))
    said = shown(client, desktop, case, "wanted.csv 里付了多少？", extra={"file": "wanted"})
    assert "| CNY | 1 | 10.00 |" in said and "90.00" not in said, said


@pytest.mark.parametrize("name,tail", [("合成付款.csv", "款.csv"), ("my wanted.csv", "wanted.csv")])
def test_quoted_input_keeps_the_entire_name(client, make_case, desktop, database, name, tail):
    case = make_case("Synthetic quoted original")
    source = register(client, case, (name, TEN))
    register(client, case, (tail, NINETY))
    question = QUESTION.replace("wanted.csv", f"“{name}”")
    request = REQUEST.replace("wanted.csv", f"“{name}”")
    said = shown(client, desktop, case, question)
    assert f"{name} 第 2 行原格" in said and "90.00" not in said, said
    assert "没有用作查询条件" not in said, said
    check_ten(exported(client, desktop, case, request, trade_no=NUMBER), f"{name} 第 2 行")
    if name == "合成付款.csv":
        check_ten(exported(client, desktop, case, REQUEST.replace("wanted.csv", name), trade_no=NUMBER),
                  "合成付款.csv 第 2 行")
    assert withdraw(client, case, source) == 200
    reopen(database, case)
    assert exported(client, desktop, case, request, trade_no=NUMBER)["empty"]


def test_two_named_inputs_are_not_one_file_or_the_entire_case(client, make_case, desktop):
    case = make_case("Synthetic ambiguous request")
    repeated(client, case)
    register(client, case, ("third.csv", statement(NUMBER, "70.00", "第三笔", 3)))
    request = REQUEST.replace("wanted.csv", "wanted.csv 和 unwanted.csv")
    result = exported(client, desktop, case, request, trade_no=NUMBER)
    assert "refused" in result and "rows" not in result, result


def test_excluding_an_account_leaves_the_unrelated_merchant(client, make_case, desktop):
    case = make_case("Synthetic exclusion")
    register(client, case, ("accounts.csv", collision()))
    question = f"不算账号 {PAYEE}，其余的付款有几笔？"
    said = shown(client, desktop, case, question, extra={"payer": "本方"})
    assert "| CNY | 1 | 90.00 |" in said and re.findall(r"ftrow:(\d+)", said) == ["2"], said
    key = grant(desktop, binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}))
    try:
        # As for exclusions by name, Office asks for each side of the split separately.
        split = export(desktop, key, question, conditions={"payer": "本方"})["split"]
        assert [part["conditions"] for part in split] == [{"payer": "本方"}, {"payee": "本方"}]
        result, incoming = [export(desktop, key, question, conditions=part["conditions"], each=True) for part in split]
        assert incoming["empty"]
    finally:
        send(desktop, {"method": "revoke", "grant": key})
    assert f"不含：{PAYEE}" in result["title"]
    assert [row[-3:] for row in result["sums"]] == [["CNY", "1", "90.00"]]
    assert [(row[4], row[6]) for row in result["rows"]] == [(OTHER, "90.00")]


@pytest.mark.parametrize("source", ["wanted.csv 里的", "本方的"])
def test_account_exclusion_intersects_any_selected_file(client, make_case, desktop, source):
    case = make_case("Synthetic combined restrictions")
    register(client, case, ("wanted.csv", collision()))
    register(client, case, ("unwanted.csv", statement("SYN-220", "70.00", "第三笔", 3).replace(PAYEE.encode(), OTHER.encode())))
    question = f"把 {source}付款导出到 result.xlsx，不含账号 {PAYEE}"
    key = grant(desktop, binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}))
    try:
        result = export(desktop, key, question, conditions={"payer": "本方"}, each=True)
        expected = [(OTHER, "90.00", "wanted.csv 第 3 行")]
        if source == "本方的":
            expected.append((OTHER, "70.00", "unwanted.csv 第 2 行"))
        assert [(row[4], row[6], row[9]) for row in result["rows"]] == expected, result
        assert [row[-3:] for row in result["sums"]] == [["CNY", "2", "160.00"] if source == "本方的" else ["CNY", "1", "90.00"]]
        assert f"不含：{PAYEE}" in result["title"] and "没有去掉" not in "".join(result["notes"])
    finally:
        send(desktop, {"method": "revoke", "grant": key})


@pytest.mark.parametrize("number", [PAYER, "SYN-A"])
def test_two_bank_scopes(client, make_case, desktop, database, number):
    from test_folder_evidence import accepted, account, table, transaction

    case = make_case("Synthetic bank scopes")
    for bank, amount in (("Alpha", "10.00"), ("Beta", "90.00")):
        payment = transaction(交易账号=number, 交易卡号="", 交易金额=amount, 交易流水号=f"SYN-{bank}-777")
        accepted(client, case, [("tx.csv", table("transaction", [payment])),
                                ("accounts.csv", table("account", [account(number=number, card="", bank=bank)]))], scope_bank=bank)
    reopen(database, case)
    # Only the short number is institution-scoped (folder-evidence-import, rule 1).
    rows = client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["items"]
    assert len({row["payer_account"] for row in rows}) == (1 if number == PAYER else 2)
    for bank, amount, flow in (("Alpha", "10.00", 1), ("Beta", "90.00", 2)):
        target = {"payer": number, "file": f"{bank}交易明细信息.csv"}
        scoped = office(client, desktop, case, **target)
        assert [(row[6], row[8]) for row in scoped["rows"]] == [(amount, f"SYN-{bank}-777")]
        assert f"| CNY | 1 | {amount} |" in listed(case, {flow}, **target)
    result = office(client, desktop, case, payer=number)
    if number == PAYER:
        assert [row[-3:] for row in result["sums"]] == [["CNY", "2", "100.00"]]
    else:
        assert "refused" in result and "rows" not in result, result
        assert "多个账户" in listed(case, set(), payer=number)


def test_identical_card_and_other_account(client, make_case, desktop, database):
    case = make_case("Synthetic card account overlap")
    register(client, case, ("account.csv", TEN))
    second = NINETY.decode().replace("本方账号,", "本方账号,本方卡号,").replace(PAYER, f"{OTHER},{PAYER}").replace("合成甲", "合成丙")
    source = register(client, case, ("card.csv", second.encode()))
    reopen(database, case)
    # A single supported card relation resolves both to the same endpoint (rule 9).
    rows = client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["items"]
    assert {row["payer_account"] for row in rows} == {OTHER}
    result = office(client, desktop, case, payer=PAYER)
    assert [(row[2], row[6]) for row in result["rows"]] == [(PAYER, "10.00"), (OTHER, "90.00")]
    assert [(row[2], row[6]) for row in office(client, desktop, case, payer=PAYER, file="card.csv")["rows"]] == [(OTHER, "90.00")]
    assert withdraw(client, case, source) == 200
    reopen(database, case)
    check_ten(office(client, desktop, case, payer=PAYER), "account.csv 第 2 行")
    assert office(client, desktop, case, payer=OTHER)["empty"]


def test_shared_card_does_not_select_both_accounts(client, make_case, desktop, database):
    case = make_case("Synthetic shared card")
    card = "6222000000000042"
    for name, row, account in (("one.csv", TEN, PAYER), ("two.csv", NINETY, OTHER)):
        data = row.decode().replace("本方账号,", "本方账号,本方卡号,").replace(PAYER, f"{account},{card}")
        register(client, case, (name, data.encode()))
    reopen(database, case)
    rows = client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["items"]
    assert {row["payer_account"] for row in rows} == {PAYER, OTHER}
    assert [row[6] for row in office(client, desktop, case, payer=card, file="one.csv")["rows"]] == ["10.00"]
    ambiguous = office(client, desktop, case, payer=card)
    assert "refused" in ambiguous and "rows" not in ambiguous, ambiguous
    assert "多个账户" in listed(case, set(), party=card)


@pytest.mark.parametrize("delivery", ["payer first", "receipt first"])
def test_unequal_receipt_excludes_a_name_containing_the_card(client, make_case, desktop, database, delivery):
    from test_canvas_confirmed import CARD, receipt_books
    from test_mirror_unequal import PAYEE as recipient, PAYER as sender
    from test_mirror_unequal_answers import answer

    case, group, _ = receipt_books(client, make_case, "fee in its own column", delivery)
    assert set(map(int, group["ids"])) == {7, 21}
    assert answer(client, case, group, "same").status_code == 200
    nuisance = NINETY.decode().replace(PAYER, sender).replace("合成甲", "合成甲木").replace("合成乙", f"合成商户{CARD}号")
    register(client, case, ("other.csv", nuisance.encode()))
    reopen(database, case)
    for target in ({"payee": recipient}, {"payee": CARD}, {"party": CARD}):
        result = office(client, desktop, case, payer=sender, **target)
        assert [row[-3:] for row in result["sums"]] == [["CNY", "1", "1000.00"]], result
        assert "付款方账上多记的 CNY 5.00" in "".join(result["notes"])
        assert sorted(row[6] for row in result["rows"]) == ["1000.00", "1005.00"]
        assert {row[9] for row in result["rows"]} == {"payer.csv 第 8 行", "receipt.csv 第 8 行"}
        said = listed(case, {7, 21}, payer=sender, **target)
        assert "共 1 笔，合计 CNY 1,000.00" in said and "付款方账上多记的 CNY 5.00" in said and "90.00" not in said
    assert answer(client, case, group, "open").status_code == 200
    reopen(database, case)
    said = listed(case, {7, 21}, payer=sender, payee=CARD)
    assert "已确认 1 笔 CNY 1,000.00，待认定 1 笔 CNY 1,005.00" in said and "90.00" not in said
