"""Real import path for independent vouchers, competing rows and repeated support."""
import pytest

from app import feedback_import, mirror_pairs
from test_automatic_table_import import preview
from test_feedback_import_api import complete
from test_feedback31_reference import payload
from test_folder_evidence import transaction


A, B, C = "000007101", "000007102", "000007103"
CA, CB, CC = "000009111", "000009112", "000009113"


def posting(account, card, peer, side, *, amount="18.73", stamp="2037-02-01",
            serial="SYN-SERIAL-MAIN1", voucher="SYN-VOUCHER-MAIN1", balance="100.00"):
    return transaction(**{"交易卡号": card, "交易账号": account, "交易对手账卡号": peer,
                          "收付标志": side, "交易金额": amount, "交易余额": balance, "交易时间": stamp,
                          "交易流水号": serial, "凭证号": voucher, "交易币种": "CNY",
                          "交易是否成功": "09", "查询反馈结果原因": "成功"})


def register(client, cid, records, filename):
    view = preview(client, cid, payload(records, feedback_import.COLUMNS), filename)
    result = complete(client, cid, view)
    assert result["stage"] == "done"
    return view["import_id"], result["result"]["ok"]


def money(client, cid):
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    return stats["funds"]["count"]["upper"], [v["amount"] for v in stats["amount_totals"]]


@pytest.mark.parametrize("kind,expected", [
    ("plain", True), ("masked-accounts", False), ("placeholder-accounts", False),
    ("voucher-stars", False), ("voucher-X", False), ("masked-cards", False),
    ("same-side-reused-composite", False), ("compatible-unresolved", False),
    ("unrelated-unresolved", True), ("unrelated-unresolved-other-region", True),
    ("related-composite-other-region", True), ("unrelated-composite-other-region", True),
])
def test_card_evidence_needs_distinct_identifiers_and_the_right_scope(client, database, make_case, kind, expected):
    cid = make_case("SYN case of original statements")
    left, right = ("XXXX9111", "XXXX9112") if kind == "masked-cards" else (CA, CB)
    voucher = {"voucher-stars": "****1234", "voucher-X": "XXXX1234"}.get(kind, "SYN-VOUCHER-MAIN1")
    own1, own2 = {"masked-accounts": ("XXXX7101", "XXXX7102"),
                  "placeholder-accounts": ("未知", "不详")}.get(kind, (A, B))
    rows = [posting(own1, left, right, "出", voucher=voucher),
            posting(own2, right, left, "入", voucher=voucher, balance="35.80")]
    if "other-region" in kind:
        rows.append({k: k for k in feedback_import.COLUMNS})
    if kind in {"same-side-reused-composite", "related-composite-other-region"}:
        rows.append(posting(A, CA, CB, "出", amount="9.37"))
    elif kind == "compatible-unresolved":
        rows.append(posting(B, CB, CA, "未释义", balance="70.00"))
    elif kind.startswith("unrelated-unresolved"):
        third = posting(C, CC, "000009114", "未释义", amount="123.45", stamp="2040-02-01")
        third["交易币种"] = "USD"
        rows.append(third)
    elif kind == "unrelated-composite-other-region":
        rows.append(posting(C, CC, "000009114", "入", amount="123.45", stamp="2040-02-01"))
    source, _ = register(client, cid, rows, "SYN-book.csv")
    raw = database.q_raw("""select r.source_row, s.flow_id,
        json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.header_scope') area
        from import_records r left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        where r.case_id=? and r.source_id=? order by r.source_row""", [cid, source])
    first, second = [r["flow_id"] for r in raw if r["source_row"] in (2, 3)]
    if "other-region" in kind:
        assert len({r["area"] for r in raw if r["area"]}) == 2
    pair = mirror_pairs.rule_pairs(cid, [first, second])
    if expected:
        assert pair[first]["peer_id"] == str(second) and pair[second]["peer_id"] == str(first)
    else:
        assert not pair


@pytest.mark.parametrize("second", ["same-content", "one-sided", "extra-unrelated"])
def test_reimport_does_not_revoke_existing_proof(client, database, make_case, second):
    cid = make_case("SYN positive preserved across support")
    rows = [posting(A, CA, CB, "出"), posting(B, CB, CA, "入", balance="35.80")]
    register(client, cid, rows, "SYN-a.csv")
    ids = [r["id"] for r in database.q_raw("select id from flows where case_id=? order by id", [cid])]
    before = mirror_pairs.rule_pairs(cid, ids)
    assert len(before) == 2 and money(client, cid) == (1, ["18.73"])
    additional = posting(C, CC, CA, "入", amount="19.00", stamp="2038-01-01",
                         serial="SYN-OTHER1", voucher="SYN-SECONDARY1")
    extra = {"same-content": rows, "one-sided": rows[:1], "extra-unrelated": [*rows, additional]}[second]
    register(client, cid, extra, "SYN-b.csv")
    assert mirror_pairs.rule_pairs(cid, ids) == before
    assert money(client, cid) == ((2, ["37.73"]) if second == "extra-unrelated" else (1, ["18.73"]))


@pytest.mark.parametrize("competition", ["unknown-direction", "reused-composite"])
def test_a_second_excerpt_cannot_hide_a_competitor(client, database, make_case, competition):
    cid = make_case("SYN competitor in a longer source")
    pair = [posting(A, CA, CB, "出"), posting(B, CB, CA, "入", balance="35.80")]
    third = (posting(B, CB, CA, "未释义", balance="70.00") if competition == "unknown-direction"
             else posting(A, CA, CB, "出", amount="9.37"))
    register(client, cid, [*pair, third], "SYN-original.csv")
    ids = [r["id"] for r in database.q_raw("""select id from flows where case_id=? and amount=18.73
            and (payer_account<>'' or payee_account<>'')""", [cid])]
    assert len(ids) == 2 and not mirror_pairs.rule_pairs(cid, ids)
    before = money(client, cid)
    _, added = register(client, cid, pair, "SYN-excerpt.csv")
    assert added == 0 and money(client, cid) == before
    assert not mirror_pairs.rule_pairs(cid, ids)


@pytest.mark.parametrize("scope", ["other-year", "other-header-missing-amount"])
def test_unrelated_unresolved_row_does_not_revoke_card_matching(client, make_case, scope):
    cid = make_case("SYN different ledger period or table")
    pair = [posting(A, CA, CB, "出"), posting(B, CB, CA, "入", balance="35.80")]
    other = posting(C, CC, "000009114", "未释义", stamp="2040-02-01", balance="70.00")
    if scope == "other-header-missing-amount":
        pair.append({h: h for h in feedback_import.COLUMNS})
        other["交易金额"] = "not posted"
    register(client, cid, [*pair, other], "SYN-more.csv")
    assert money(client, cid) == (1, ["18.73"])


@pytest.mark.parametrize("variant", ["invalid-first-region", "other-owners", "remote-utc"])
def test_earlier_table_or_unrelated_ledger_is_not_a_competitor(client, make_case, variant):
    cid = make_case("SYN known physical scope")
    rows = [posting(A, CA, CB, "出"), posting(B, CB, CA, "入", balance="35.80")]
    extra = posting(C, CC, "000009114", "未释义", stamp="2037-02-01", balance="99.99")
    if variant == "invalid-first-region":
        extra["交易金额"] = "not posted"
        rows = [extra, {name: name for name in feedback_import.COLUMNS}, *rows]
    else:
        if variant == "remote-utc":
            extra["交易时间"] = "2040-02-01T10:00:01+03:00"
            extra["交易账号"], extra["交易卡号"], extra["交易对手账卡号"] = B, CB, CA
        rows.append(extra)
    register(client, cid, rows, "SYN-separate.csv")
    assert money(client, cid) == (1, ["18.73"])


@pytest.mark.parametrize("amounts", [("9.99", "18.73"), ("18.73", "9.99")])
@pytest.mark.parametrize("other_currency", ["CNY", "USD"])
def test_competing_amounts_are_independent_of_verified_currency(client, database, make_case, amounts, other_currency):
    import csv
    import io

    cid = make_case("SYN conflicting monetary columns")
    header = "本方账号 本方卡号 交易对手账卡号 收付标志 交易金额 发生金额 交易余额 交易时间 交易流水号 币种 交易是否成功".split()
    stamp = "2037-02-01 10:20:30"
    rows = [[A, CA, CB, "出", "18.73", "18.73", "60.00", stamp],
            [B, CB, CA, "入", "18.73", "18.73", "40.00", stamp],
            [A, CA, CB, "出", "9.37", "9.37", "32.00", "2037-01-20 10:10:10"],
            [B, CB, CA, "入", *amounts, "50.00", stamp]]
    stream = io.StringIO()
    csv.writer(stream).writerows([header, *[r + ["SYN-001", "CNY", "成功"] for r in rows]])
    raw = stream.getvalue().rsplit("CNY", 1)
    view = preview(client, cid, other_currency.join(raw).encode("utf-8-sig"), "SYN-conflict.csv")
    assert complete(client, cid, view)["stage"] == "done"
    assert database.q_raw("select disposition from import_records where case_id=? and source_row=5", [cid]) == [
        {"disposition": "unresolved"}]
    assert money(client, cid) == ((3, ["46.83"]) if other_currency == "CNY" else (2, ["28.10"]))


@pytest.mark.parametrize("field", ["clock", "currency"])
def test_competition_uses_all_original_time_and_currency_cells(client, database, make_case, field):
    import csv
    import io

    cid = make_case("SYN alternate competing physical cell")
    main, earlier = "2037-02-01 10:20:30", "2037-01-20 10:10:10"
    columns = "本方账号 本方卡号 交易对手账卡号 收付标志 交易金额 交易余额 交易时间 交易流水号 币种 交易是否成功".split()
    columns.append("交易日期时间" if field == "clock" else "交易币种")
    rows = [[A, CA, CB, "出", "18.73", "60.00", main], [B, CB, CA, "入", "18.73", "40.00", main],
            [A, CA, CB, "出", "9.37", "32.00", earlier], [B, CB, CA, "入", "18.73", "50.00", main]]
    for item in rows:
        item.extend(["SYN-001", "CNY", "成功", item[6] if field == "clock" else "CNY"])
    if field == "clock":
        rows[-1][6] = "2040-02-01 10:20:30"
    else:
        rows[-1][8] = "USD"
    stream = io.StringIO()
    csv.writer(stream).writerows([columns, *rows])
    view = preview(client, cid, stream.getvalue().encode("utf-8-sig"), "SYN-alternatives.csv")
    assert complete(client, cid, view)["stage"] == "done"
    assert database.q_raw("select disposition from import_records where case_id=? and source_row=5", [cid]) == [
        {"disposition": "unresolved"}]
    assert money(client, cid) == (3, ["46.83"])


@pytest.mark.parametrize("currency,folded", [("人民币", True), ("", True), ("XYZ", False)], ids=["written", "blank", "unreadable"])
def test_a_blank_currency_pairs_as_rmb(client, database, make_case, currency, folded):
    """The maintainer's rule: what writes no currency counts in CNY. Only one written and not readable stays open."""
    cid = make_case(f"SYN card pair in currency {currency}")
    rows = [{**posting(A, CA, CB, "出"), "交易币种": currency}, {**posting(B, CB, CA, "入", balance="35.80"), "交易币种": currency}]
    register(client, cid, rows, "SYN-book.csv")
    ids = [row["id"] for row in database.q_raw("select id from flows where case_id=? order by id", [cid])]
    assert (len(ids) == 2 and len(mirror_pairs.rule_pairs(cid, ids)) == 2) is folded
    assert not folded or money(client, cid) == (1, ["18.73"])


def test_a_table_without_a_currency_column_pairs_as_the_same_table_in_rmb(client, database, make_case):
    """Two books in plain tables: one transfer the rules fold, and one that waits."""
    found = []
    for currency in ("人民币", "", None):
        cid = make_case(f"SYN plain tables in currency {currency}")
        lines = [["交易时间", "本方账号", "本方卡号", "对方账号", "收付标志", "交易金额", "交易余额", "交易流水号", "币种"]]
        for own, card, other, flag, start, sign in ((A, CA, CB, "出", 1000, -1), (B, CB, A, "进", 500, 1)):
            for day, amount in ((2, 300), (9, 41)):
                start += sign * amount
                second = "00" if flag == "出" else "02"
                lines.append([f"2037-02-{day:02d} 10:{'00' if flag == '出' or day == 2 else '30'}:{second}", own, card, other, flag,
                              f"{amount}.00", f"{start}.00", f"SYN{own}{day}", currency or ""])
        text = "\n".join(",".join(line if currency is not None else line[:-1]) for line in lines) + "\n"
        assert complete(client, cid, preview(client, cid, text.encode(), "SYN-plain.csv"))["stage"] == "done"
        found.append((money(client, cid), sorted((row["rule"], str(row["amount"])) for row in database.q_raw(
            "select p.rule,f.amount from mirror_pairs p join flows f on f.id=p.flow_id where p.case_id=?", [cid])),
            database.q_raw("select count(*) n from mirror_groups where case_id=? and verdict is null", [cid])))
    assert found[0][1] and found[0][2] == [{"n": 1}] and found[1] == found[2] == found[0]
