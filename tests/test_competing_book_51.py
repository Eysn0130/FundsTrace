"""只用合成原件核对待核转账的金额、笔数和物理行。"""

from decimal import Decimal

from app import account_identity, db
from test_folder_evidence import accepted, account, table, transaction
from test_near_times import brought


def _check(client, cid, amount, expected, confirmed, disputed):
    page = client.get(f"/api/v1/cases/{cid}/flows", params={
        "min_amount": amount, "max_amount": amount,
    }).raise_for_status().json()
    # 来源关联用登记序号，核对原件用文件名和含表头的物理行号。
    rows = db.q_raw("""
        select f.id, r.member_path, r.source_row, f.self_account
        from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id
            and r.record_no=s.source_row
        where f.case_id=? and f.currency='CNY' and f.amount=?
    """, [cid, Decimal(amount)])
    assert sorted((r["member_path"], r["source_row"], r["self_account"]) for r in rows) == sorted(expected)
    assert sorted(int(item["id"]) for item in page["items"]) == sorted(r["id"] for r in rows)
    assert page["funds"]["observation_count"] == len(expected)
    assert page["cnt"] == confirmed + disputed
    assert page["amount_totals"] == [{"currency": "CNY", "amount": str(Decimal(amount) * (confirmed + disputed))}]
    assert page["certainty"]["state"] == "settled"
    for key, count in (("confirmed", confirmed), ("open", disputed)):
        part = page["certainty"][key]
        assert part["cnt"] == count
        [total] = part["amount_totals"]
        assert (total["currency"], total["amount"]) == ("CNY", str(Decimal(amount) * count))
    assert all(item.get("undecided") for item in page["items"])
    groups = db.q_raw("""
        select list(m.flow_id order by m.flow_id) ids
        from mirror_groups g join mirror_group_members m using(case_id, group_key)
        where g.case_id=? and g.verdict is null group by g.group_key
    """, [cid])
    assert [g["ids"] for g in groups] == [sorted(r["id"] for r in rows)]


def _receipts(client, make_case, *, third=False):
    cid = make_case("合成收款副本")
    payer, one, two = "6228480000000000011", "6228480000000000029", "6217000000000000037"
    head = "交易时间,本方账号,本方卡号,本方户名,对方账号,对方户名,借贷标志,交易金额,交易流水号,余额\n"
    paid = (f"2025-03-01,{payer},6217000000000000111,甲某,6228480000000000901,戊某,贷,9000.00,1101,9000.00\n"
            f"2025-03-03,{payer},6217000000000000111,甲某,6228480000000000101,乙某,借,500.00,1203,8500.00\n")

    def receipt(own, card):
        return (f"2025-03-02,{own},{card},乙某,6228480000000000902,己某,贷,70.00,2000,3000.00\n"
                f"2025-03-03,{own},{card},乙某,{payer},丁某,贷,500.00,1203,3500.00\n")

    received = receipt(one, "6217000000000000222") + receipt(two, "6217000000000000333")
    positions = [("付款-0.csv", 3, payer), ("收款-0.csv", 3, one), ("收款-0.csv", 5, two)]
    if third:
        received += receipt("6217000000000000045", "6217000000000000444")
        positions.append(("收款-0.csv", 7, "6217000000000000045"))
    brought(client, cid, {"付款": head + paid, "收款": head + received})
    return cid, positions


def test_payment_with_three_possible_receipts(client, make_case):
    cid, positions = _receipts(client, make_case, third=True)
    _check(client, cid, "500.00", positions, 1, 3)


def test_payment_with_two_possible_receipts(client, make_case):
    cid, positions = _receipts(client, make_case)
    _check(client, cid, "500.00", positions, 1, 2)

    # 只分开两行收款，不代表另有第三笔付款。撤销后恢复原下限。
    [pair] = db.q_raw("""
        select p.group_key, p.left_id, p.right_id from same_side_group_pairs p
        join flows f on f.case_id=p.case_id and f.id=p.left_id
        where p.case_id=? and f.amount=?
    """, [cid, Decimal("500.00")])
    for verdict, minimum in (("separate", 2), ("open", 1), ("same", 1)):
        revision = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["analysis_revision"]
        client.post(f"/api/v1/cases/{cid}/same-side-decisions", json={
            "analysis_revision": revision, "group_key": pair["group_key"], "verdict": verdict,
            "member_ids": [str(pair["left_id"]), str(pair["right_id"])],
        }).raise_for_status()
        account_identity.ensure_all()
        assert account_identity.wait_idle(120) and account_identity.unread(cid) is None
        _check(client, cid, "500.00", positions, minimum, (2 if verdict == "same" else 3) - minimum)


def test_card_printed_by_a_third_book(client, make_case):
    cid = make_case("合成卡号归属")
    payer, holder, receiver = "7000000000000101", "7000000000000202", "7000000000000303"
    card, shop = "6222000011110002", "7000000000000909"

    def book(own, printed, *moves):
        def row(at, side, peer, amount, number):
            return transaction(交易账号=own, 交易卡号=printed, 交易时间=at, 收付标志=side,
                               交易对手账卡号=peer, 对手户名="", 对手开户银行="", 交易金额=amount,
                               交易余额="", 交易流水号=number)

        return table("transaction", [
            row("2041-02-10 09:00:00", "进", shop, "1.00", "前" + own[-3:]),
            *(row("2041-03-15 " + clock, side, peer, "250.00", number) for clock, side, peer, number in moves),
            row("2041-04-20 09:00:00", "进", shop, "1.00", "后" + own[-3:]),
        ])

    # 乙的原件印卡号，丙仅有账户表列卡号。甲付给这张卡，丙的收款未印卡号。
    accepted(client, cid, [
        ("合成/甲付款.csv", book(payer, "6222000011110001", ("10:00:00", "出", card, "甲付"))),
        ("合成/乙持卡.csv", book(holder, card)),
        ("合成/丙收款.csv", book(receiver, "", ("10:00:30", "进", payer, "丙收"))),
        ("合成/账户.csv", table("account", [account(receiver, card, bank="", 账户开户名称="合成乙")])),
    ], scope_bank=None)
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and account_identity.unread(cid) is None
    positions = [("合成/甲付款.csv", 3, payer), ("合成/丙收款.csv", 3, receiver)]
    _check(client, cid, "250.00", positions, 1, 1)



def test_v87_rebuild_keeps_every_support_and_the_same_lower_bound(client, database, make_case):
    from app import mirror_pairs
    from test_cross_source_support import cold_reopen
    from test_mirror_pending_groups import export_import

    cid, positions = _receipts(client, make_case, third=True)
    _check(client, cid, "500.00", positions, 1, 3)
    # Simulate a cache from either of the incompatible v87 trials. A
    # policy stamp alone must never make omitted competitors permanent.
    db.x("update mirror_state set policy='ledger-mirror-pairs-v87' where case_id=?", [cid])
    assert mirror_pairs.stale(cid)
    cold_reopen(database)
    mirror_pairs.ensure(cid)
    assert not mirror_pairs.stale(cid)
    assert db.q_raw("select policy from mirror_state where case_id=?", [cid]) == [
        {"policy": "ledger-mirror-pairs-v101"}]
    _check(client, cid, "500.00", positions, 1, 3)
    _, restored = export_import(client, cid)
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and account_identity.unread(restored) is None
    _check(client, restored, "500.00", positions, 1, 3)
