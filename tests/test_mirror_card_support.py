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
            serial="SYN-SERIAL-MAIN", voucher="SYN-VOUCHER-MAIN", balance="100.00"):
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
    voucher = {"voucher-stars": "****1234", "voucher-X": "XXXX1234"}.get(kind, "SYN-VOUCHER-MAIN")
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
                         serial="SYN-OTHER", voucher="SYN-SECONDARY")
    extra = {"same-content": rows, "one-sided": rows[:1], "extra-unrelated": [*rows, additional]}[second]
    register(client, cid, extra, "SYN-b.csv")
    assert mirror_pairs.rule_pairs(cid, ids) == before
    assert money(client, cid) == ((2, ["37.73"]) if second == "extra-unrelated" else (1, ["18.73"]))
