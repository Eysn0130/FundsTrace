"""F78: one transfer recorded in both ledgers counts once, whatever carries the ledgers.

A pays B 100.00 at 10:00:00 and 50.00 at 11:00:00; B's ledger books each 30 seconds later. Four records,
two transfers: the 120-second rule folds each pair, 2 payments, 150.00 (with the four 1.00 records that
open and close the ledgers: 6 payments, 154.00), no dot, in every carrier and order.
A full account number is one node in every carrier. A short number (SYN-A1) keeps a node of its own in each
directory member; exact reciprocal account declarations allow such ledgers to meet for comparison without
changing any of the source-local nodes.
"""
import pytest

from test_cross_source_support import register
from test_folder_evidence import complete as folder_complete, preview as folder_preview

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额\n"
# Each ledger opens a day before and closes a day after (with 丙), so both balance chains close
# around the transfers in time order (W5, v21); without that the pairs would wait for 2+1.
PAYER = ("payer.csv", (HEAD + "2026-01-01 09:00:00,SYN-A-0001,甲,SYN-C-0003,丙,贷,1.00,1000.00\n"
                       "2026-01-02 10:00:00,SYN-A-0001,甲,SYN-B-0002,乙,借,100.00,900.00\n"
                       "2026-01-02 11:00:00,SYN-A-0001,甲,SYN-B-0002,乙,借,50.00,850.00\n"
                       "2026-01-03 09:00:00,SYN-A-0001,甲,SYN-C-0003,丙,借,1.00,849.00\n").encode())
PAYEE = ("payee.csv", (HEAD + "2026-01-01 09:00:00,SYN-B-0002,乙,SYN-C-0003,丙,贷,1.00,500.00\n"
                       "2026-01-02 10:00:30,SYN-B-0002,乙,SYN-A-0001,甲,贷,100.00,600.00\n"
                       "2026-01-02 11:00:30,SYN-B-0002,乙,SYN-A-0001,甲,贷,50.00,650.00\n"
                       "2026-01-03 09:00:00,SYN-B-0002,乙,SYN-C-0003,丙,借,1.00,649.00\n").encode())


def _folder(client, cid, *books, zipped=False):
    view = folder_preview(client, cid, list(books), zipped=zipped, scope_bank=None)
    job = folder_complete(client, cid, view)
    assert job["stage"] == "done", job
    return job["result"]


CARRIERS = {
    "single_twice": lambda client, cid, x, y: (register(client, cid, x), register(client, cid, y)),
    "zip": lambda client, cid, x, y: _folder(client, cid, x, y, zipped=True),
    "directory_once": lambda client, cid, x, y: _folder(client, cid, x, y),
    "directory_twice": lambda client, cid, x, y: (_folder(client, cid, x), _folder(client, cid, y)),
    "directory_then_single": lambda client, cid, x, y: (_folder(client, cid, x), register(client, cid, y)),
}


@pytest.mark.parametrize("payee_first", [False, True])
@pytest.mark.parametrize("carrier", CARRIERS)
def test_two_ledgers_of_one_transfer_count_once_in_every_carrier(client, make_case, carrier, payee_first):
    cid = make_case(f"Synthetic F78 {carrier} {payee_first}")
    x, y = (PAYEE, PAYER) if payee_first else (PAYER, PAYEE)
    CARRIERS[carrier](client, cid, x, y)
    ids = [int(item["id"]) for item in client.get(f"/api/v1/cases/{cid}/flows",
                                                  params={"granularity": "observations"}).json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert (len(ids), stats["funds"]["count"]["upper"], stats["amount_totals"][0]["amount"], len(graph["mirror_pending"])) == (
        8, 6, "154.00", 0)
    assert graph["funds"] == stats["funds"]
    assert sorted(graph["tracked_ids"]) == sorted(ids)
    assert sum(edge["cnt"] for edge in graph["edges"]) == 6
    assert {node["account"] for node in graph["nodes"]} == {"SYN-A-0001", "SYN-B-0002", "SYN-C-0003"}
    assert not any(edge.get("counted_elsewhere") for edge in graph["edges"])
    [payment] = [edge for edge in graph["edges"] if edge["cnt"] == 2]
    assert payment["amount_totals"] == [{"currency": "CNY", "amount": "150.00"}]


NUMBERED = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,交易币种,交易流水号,本方开户银行,对方开户银行\n"
PAY = "2026-01-02 10:00:05,SYN-A1,甲,SYN-B2,乙,借,100.01,CNY,SYN-XFER-001"
RECEIVE = "2026-01-02 10:00:35,SYN-B2,乙,SYN-A1,甲,贷,100.01,CNY,SYN-XFER-001"


def _book(name, *rows, header=NUMBERED):
    return name, (header + "\n".join(rows) + "\n").encode()


def _settled(name, *rows):
    header = NUMBERED.rstrip() + ",参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号\n"
    return _book(name, *(f"{r},SYN-BANK,SYN-CLEAR,SYN-PAY,SYN-ORDER-{i:03}" for i, r in enumerate(rows, 1)), header=header)


def _graph(client, cid):
    return client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()


def test_reciprocal_books_keep_each_edge_and_its_own_physical_rows(client, make_case):
    """Earlier side alternates. CNY belongs to the payer's edge, USD to the payee's."""
    from test_folder_evidence import assert_unresolved_funds
    from test_ledger_mirror_pairs import listing, track_all

    cid = make_case("Synthetic crossed directory edges")
    _folder(client, cid,
            _settled("payer.csv", PAY + ",,", "2026-01-02 11:00:30,SYN-A1,甲,SYN-B2,乙,借,0.07,USD,SYN-XFER-002,,"),
            _settled("payee.csv", RECEIVE + ",,", "2026-01-02 11:00:00,SYN-B2,乙,SYN-A1,甲,贷,0.07,USD,SYN-XFER-002,,"))
    track_all(client, cid)
    graph = _graph(client, cid)
    assert_unresolved_funds(graph["funds"], 4, [("CNY", "100.01"), ("USD", "0.07")], folded=2)
    rows = listing(client, cid)["items"]
    assert len(rows) == 4 and len(graph["edges"]) == 2 and len(graph["nodes"]) == 4
    assert {node["account"] for node in graph["nodes"]} == {
        row[field] for row in rows for field in ("payer_account", "payee_account")}
    for row in rows:
        payer = row["raw_self_account"] == "SYN-A1"
        assert row["mirror_role"] == ("kept" if payer == (row["currency"] == "CNY") else "folded")
        [cell] = client.get(f"/api/v1/cases/{cid}/flows/{row['id']}/sources").raise_for_status().json()["items"]
        assert (cell["member_path"], cell["member_row"], cell["observation_flow_id"]) == (
            "payer.csv" if payer else "payee.csv", 2 if row["currency"] == "CNY" else 3, row["id"])
        assert (cell["observation_currency"], cell["observation_amount"]) == (row["currency"], row["amount"])
    for edge, other in (graph["edges"], graph["edges"][::-1]):
        own = [row for row in rows if (row["payer_account"], row["payee_account"]) == (edge["source"], edge["target"])]
        assert len(own) == 2 and set(map(str, edge["ids"])) == {row["id"] for row in own}
        kept = ("CNY", "100.01") if own[0]["raw_self_account"] == "SYN-A1" else ("USD", "0.07")
        assert (edge["cnt"], edge["total"], edge["currencies"], edge["counted_elsewhere"]) == (1, kept[1], [kept[0]], 1)
        assert edge["counted_on"] == [{"source": other["source"], "target": other["target"]}]
        # A visible edge alone counts both of its rows, never an unselected representative.
        view = client.post("/api/graph/view", json={"case_id": cid, "canvas_id": 0, "scope": "visible",
            "visible_accounts": [edge["source"], edge["target"]],
            "visible_edges": [{"source": edge["source"], "target": edge["target"]}]}).raise_for_status().json()
        [visible] = view["edges"]
        assert visible["cnt"] == 2 and not visible.get("counted_elsewhere")
        assert_unresolved_funds(view["funds"], 2, [("CNY", "100.01"), ("USD", "0.07")])


@pytest.mark.parametrize("variant", ["different_name", "other_partnership", "other_of_a_products_letters", "other_beside_a_product", "other_masked", "declared_name",
                                     "other_account", "nobody_named", "no_serial", "unclosed", "masked_x"])
def test_a_shared_number_or_name_alone_does_not_bridge_two_books(client, make_case, variant):
    from test_ledger_mirror_pairs import counted, track_all

    cid = make_case("Synthetic F78 guard " + variant)
    a, b = PAY + ",,", RECEIVE + ",,"
    if variant == "different_name":
        b = b.replace("甲", "丙")
    elif variant.startswith("other_") and variant != "other_account":
        # Every other name is one, though a product's word stands in it or a part of it is masked.
        ours, theirs = {"other_partnership": ("甲", "合成财富理财合伙企业（有限合伙）"), "other_beside_a_product": ("甲", "丙活期"), "other_of_a_products_letters": ("甲", "三一"),
                        "other_masked": ("甲*", "丙*")}[variant]
        a, b = a.replace("甲", ours), b.replace("甲", theirs)
    elif variant == "other_account":
        b = b.replace("SYN-A1", "SYN-A4")
    elif variant == "nobody_named":
        a, b = (text.replace("甲", "不详") for text in (a, b))
    elif variant == "masked_x":
        a, b = (text.replace("SYN-A1", "6222XXXX4444") for text in (a, b))
    elif variant == "no_serial":
        b = b.replace("SYN-XFER-001", "SYN-LOCAL-002")
    elif variant == "unclosed":
        a, b = a.replace("SYN-XFER-001", ""), b.replace("SYN-XFER-001", "")
    if variant == "declared_name":
        # The account table names another holder of A, and so does the product's place on a move inside A.
        from test_feedback_parser import table
        from test_folder_evidence import account, accepted
        accepted(client, cid, [("syn/账户.csv", table("account", [account("SYN-A1", "", bank="", **{"账户开户名称": "丙"})]))], scope_bank=None)
        a = a + "\n2026-01-09 10:00:00,SYN-A1,甲,SYN-A1,丙,借,0.01,CNY,SYN-IN-1,,"
        a = a.replace("0.01,CNY,SYN-IN-1", "3.00,CNY,SYN-IN-1")
    _folder(client, cid, _settled("payer.csv", *a.split("\n")) if variant != "no_serial" and variant != "unclosed" else _book("payer.csv", a))
    _folder(client, cid, _settled("payee.csv", b) if variant != "no_serial" and variant != "unclosed" else _book("payee.csv", b))
    track_all(client, cid)
    if variant == "declared_name":
        assert counted(client, cid) == (3, [{"currency": "CNY", "amount": "203.02"}], 0)
        return
    assert counted(client, cid) == (2, [{"currency": "CNY", "amount": "200.02"}], 0)
    graph = _graph(client, cid)
    assert sorted((edge["cnt"], edge["total"]) for edge in graph["edges"]) == [(1, "100.01")] * 2
    if variant in {"no_serial", "unclosed"}:
        [group] = graph["mirror_pending"]
        assert set(map(int, group["member_ids"])) == set(graph["tracked_ids"])


@pytest.mark.parametrize("variant", ["bank_written_otherwise", "unknown_name", "no_name"])
def test_a_missing_name_or_another_writing_of_the_bank_contradicts_nothing(client, make_case, variant):
    """One number is one account whatever its bank is written (2026-12-03); an absent name names nobody else."""
    from test_ledger_mirror_pairs import counted, track_all

    cid = make_case("Synthetic F78 absent " + variant)
    a, b = PAY + ",,", RECEIVE + ",,"
    if variant == "bank_written_otherwise":
        a, b = PAY + ",SYN Bank A,", RECEIVE + ",SYN Bank B,SYN Bank X"
    else:
        b = b.replace("甲", "不详" if variant == "unknown_name" else "")
    _folder(client, cid, _settled("payer.csv", a))
    _folder(client, cid, _settled("payee.csv", b))
    track_all(client, cid)
    assert counted(client, cid) == (1, [{"currency": "CNY", "amount": "100.01"}], 1)


@pytest.mark.parametrize("heading", ["对方卡号", "交易对手账卡号"])
def test_a_plain_card_column_never_supplies_the_counter_account(client, make_case, heading):
    from test_ledger_mirror_pairs import counted, listing, track_all

    cid = make_case("Synthetic F78 instrument role " + heading)
    payer, payee = (text.replace(b"SYN-A-0001", b"SYN-A1").replace(b"SYN-B-0002", b"SYN-B2") for _, text in (PAYER, PAYEE))
    _folder(client, cid, ("payer.csv", payer))
    register(client, cid, ("payee.csv", payee.replace("对方账号".encode(), heading.encode())))
    track_all(client, cid)
    rows = [row for row in listing(client, cid)["items"] if row["amount"] in {"100.00", "50.00"}]
    # The registered raw text is reciprocal, but the original heading on the
    # receiving statement makes no claim that this is the payer's account.
    assert len(rows) == 4 and {row["raw_payer_account"] for row in rows} == {"SYN-A1"}
    assert counted(client, cid) == (8, [{"currency": "CNY", "amount": "304.00"}], 0)
    edges = [edge for edge in _graph(client, cid)["edges"] if edge["cnt"] == 2]
    assert [edge["total"] for edge in edges] == ["150.00", "150.00"]


def test_a_competing_own_book_revokes_the_fold_until_withdrawn(client, make_case):
    from test_cross_source_support import withdraw
    from test_ledger_mirror_pairs import counted, track_all

    cid = make_case("Synthetic competing directory ledger")
    _folder(client, cid, _settled("payer.csv", PAY + ",,"), _settled("payee.csv", RECEIVE + ",,"))
    track_all(client, cid)
    assert counted(client, cid) == (1, [{"currency": "CNY", "amount": "100.01"}], 1)
    before = _graph(client, cid)
    # A different member claims B as its own account, even though the amount differs.
    other = _folder(client, cid, _book("other.csv", "2026-02-03 12:00:00,SYN-B2,乙,SYN-C3,丙,贷,3.00,CNY,SYN-OTHER,,"))
    assert counted(client, cid) == (3, [{"currency": "CNY", "amount": "203.02"}], 0)
    assert _graph(client, cid)["transaction_count"] == 2
    assert withdraw(client, cid, other) == 200
    after = _graph(client, cid)
    assert before["funds"] == after["funds"] and before["analysis_revision"] != after["analysis_revision"]
    assert {node["account"] for node in after["nodes"]} == {node["account"] for node in before["nodes"]}


def test_directory_verdict_survives_reopen_and_package_without_migrating_nodes(client, database, make_case):
    from app import analysis_snapshot, mirror_pairs
    from test_canvas_management import create_canvas
    from test_ledger_mirror_pairs import counted, track_all
    from test_mirror_pending_groups import decide, export_import

    cid = make_case("Synthetic v21 directory upgrade")
    _folder(client, cid, _settled("payer.csv", PAY + ",,"), _settled("payee.csv", RECEIVE + ",,"))
    ids = track_all(client, cid)
    original = _graph(client, cid)
    [node, *others] = sorted(row["account"] for row in original["nodes"])
    assert len(others) == 3
    create_canvas(client, cid, "Pinned", {"nodes": [{"id": node, "x": 17, "y": 41}], "edges": []})
    database.x("insert into main_accounts(case_id,account,name) values (?,?,'Synthetic')", [cid, node])
    database.x("insert into focus_nodes(case_id,account) values (?,?)", [cid, node])
    database.x("insert into account_ids(case_id,account,id_no) values (?,?,'SYN-DOC-001')", [cid, node])

    def preserved():
        return [database.q_raw(f"select * from {table} where case_id=? order by all", [cid])
                for table in ("flows", "flow_sources", "resolved_endpoints", "resolution_entities", "tracked_flows",
                              "focus_nodes", "main_accounts", "account_ids", "canvases")]

    frozen = preserved()
    database.x("delete from mirror_pairs where case_id=?", [cid])
    database.x("update mirror_state set policy='ledger-mirror-pairs-v21' where case_id=?", [cid])
    assert counted(client, cid) == (2, [{"currency": "CNY", "amount": "200.02"}], 0)
    old = analysis_snapshot.revision(cid)
    with database._lock:
        database._con.close()
        database._con = None
        database.con()
    assert analysis_snapshot.revision(cid) != old and preserved() == frozen
    assert counted(client, cid) == (1, [{"currency": "CNY", "amount": "100.01"}], 1)
    [group] = mirror_pairs.rule_groups(cid, ids)
    assert decide(client, cid, group, "separate").status_code == 200
    assert counted(client, cid) == (2, [{"currency": "CNY", "amount": "200.02"}], 0)
    [group] = mirror_pairs.groups_for_rows(cid, ids)
    assert decide(client, cid, group, "same").status_code == 200
    assert preserved() == frozen
    _, restored = export_import(client, cid)
    for case in (cid, restored):
        assert counted(client, case) == (1, [{"currency": "CNY", "amount": "100.01"}], 1)
        assert _graph(client, case)["funds"] == original["funds"]
        assert database.q_raw("select verdict from mirror_decisions where case_id=? order by seq desc limit 1",
                              [case]) == [{"verdict": "same"}]



def test_a_directory_answer_stands_when_another_ledger_says_nothing_against_it(client, make_case):
    """A further ledger of the same short number arrives. It has no such receipt, so it contradicts nothing."""
    from test_cross_source_support import withdraw
    from test_ledger_mirror_pairs import counted, track_all
    from test_mirror_pending_groups import decide

    cid = make_case("Synthetic directory verdict with a new ledger")
    _folder(client, cid, _book("payer.csv", PAY + ",,"), _book("payee.csv", RECEIVE.replace("SYN-XFER-001", "") + ",,"))
    ids = track_all(client, cid)
    [pending] = _graph(client, cid)["mirror_pending"]
    assert decide(client, cid, pending, "same").status_code == 200
    assert counted(client, cid) == (1, [{"currency": "CNY", "amount": "100.01"}], 1)
    other = _folder(client, cid, _book("other.csv", "2026-02-03 12:00:00,SYN-B2,乙,SYN-C3,丙,贷,3.00,CNY,SYN-OTHER,,"))

    def answer():
        [group] = client.get(f"/api/context/{ids[0]}", params={"case_id": cid, "review": True}).raise_for_status().json()["mirror_groups"]
        assert group["verdict"] == "same" and set(group["member_ids"]) == set(ids) and not group["facts"].get("dormant")

    answer()
    assert counted(client, cid) == (2, [{"currency": "CNY", "amount": "103.01"}], 1)
    assert withdraw(client, cid, other) == 200
    answer()
    assert counted(client, cid) == (1, [{"currency": "CNY", "amount": "100.01"}], 1)


def test_a_directory_answer_is_asked_again_when_another_ledger_has_the_receipt_too(client, make_case):
    from test_cross_source_support import withdraw
    from test_ledger_mirror_pairs import counted, track_all
    from test_mirror_pending_groups import decide, export_import

    cid = make_case("Synthetic directory verdict with a competing ledger")
    _folder(client, cid, _book("payer.csv", PAY + ",,"), _book("payee.csv", RECEIVE.replace("SYN-XFER-001", "") + ",,"))
    ids = track_all(client, cid)
    [pending] = _graph(client, cid)["mirror_pending"]
    assert decide(client, cid, pending, "same").status_code == 200
    late = _folder(client, cid, _book("other.csv", RECEIVE.replace("10:00:35", "10:00:41").replace("SYN-XFER-001", "SYN-OTHER") + ",,"))
    assert counted(client, cid) == (3, [{"currency": "CNY", "amount": "300.03"}], 0)
    # Asked again; the answer may be given again and changed at will, and stands beside what the user has seen.
    [again] = _graph(client, cid)["mirror_pending"]
    assert set(again["member_ids"]) == set(ids) and again["facts"]["answer_contradicted"]
    for verdict, folded in (("same", 1), ("separate", 0), ("same", 1)):
        assert decide(client, cid, again, verdict).status_code == 200
        assert counted(client, cid)[2] == folded
    _, restored = export_import(client, cid)
    assert counted(client, restored) == counted(client, cid) == (2, [{"currency": "CNY", "amount": "200.02"}], 1)
    assert withdraw(client, cid, late) == 200
    assert counted(client, cid) == (1, [{"currency": "CNY", "amount": "100.01"}], 1)


@pytest.mark.parametrize("serial,expected", [("SYN-XFER-001", (5, "104.01", 1)), ("SYN-LOCAL-002", (6, "204.02", 0))])
def test_directory_comparison_keeps_the_three_day_proof_requirements(client, make_case, serial, expected):
    from test_ledger_mirror_pairs import counted, track_all

    cid = make_case("Synthetic F78 two-day payment " + serial)
    header = NUMBERED.rstrip() + ",余额\n"
    _folder(client, cid,
            _book("payer.csv", "2026-01-01 09:00:00,SYN-A1,甲,SYN-C3,丙,贷,1.00,CNY,,,,1000.00",
                  PAY + ",,,899.99", "2026-01-05 11:00:00,SYN-A1,甲,SYN-C3,丙,借,1.00,CNY,,,,898.99", header=header),
            _book("payee.csv", "2026-01-01 09:00:00,SYN-B2,乙,SYN-C3,丙,贷,1.00,CNY,,,,500.00",
                  RECEIVE.replace("01-02", "01-04").replace("SYN-XFER-001", serial) + ",,,600.01",
                  "2026-01-05 11:00:00,SYN-B2,乙,SYN-C3,丙,借,1.00,CNY,,,,599.01", header=header))
    track_all(client, cid)
    count, amount, folded = expected
    assert counted(client, cid) == (count, [{"currency": "CNY", "amount": amount}], folded)
    assert len(_graph(client, cid)["mirror_pending"]) == 1 - folded


def test_unscoped_claim_needs_a_usable_mention_even_without_a_reciprocal_pair(
        client, database, make_case, monkeypatch):
    from app import mirror_relations

    cid = make_case("SYN one directory book")
    _folder(client, cid, PAYER)
    # No plain table mapping backs these typed declarations.
    database.x("update import_sources set mapping_json='{}' where case_id=?", [cid])
    assert not mirror_relations._plain_accounts(cid)
    pairs, claims = mirror_relations.ledger_claims(cid)
    assert not pairs and "SYN-A-0001" in claims

    # A conflicting card on every typed endpoint disqualifies these
    # mentions. Other cases cannot reopen this account comparison.
    other = make_case("SYN separate directory book")
    _folder(client, other, PAYEE)
    database.x("update resolved_endpoints set card_state='conflict' where case_id=?", [cid])
    read = database.q_raw

    def bounded(sql, params=None):
        assert "from effective_flows" not in sql
        return read(sql, params)

    with monkeypatch.context() as limited:
        limited.setattr(database, "q_raw", bounded)
        assert mirror_relations.ledger_claims(cid) == ({}, {})
    assert "SYN-B-0002" in mirror_relations.ledger_claims(other)[1]


@pytest.mark.parametrize("one", [True, False])
def test_the_names_of_one_number_are_told_apart_only_by_a_person(one):
    """A product's name states no holder; the brackets behind it may, and a name of a product's letters is a name."""
    from app.mirror_relations import _apart, _one_holder
    alike = [("甲", "定期一本通"), ("甲", "7天通知存款"), ("甲", "子账户"), ("甲", "不详"), ("甲", "本人"), ("甲", "甲活期"), ("甲", "甲（活期）"),
             ("李四", "理财产品（李四）"), ("天一", "理财产品（天一）"), ("李四", "定期（一年）"), ("李四", "理财产品（A款）"),
             ("李四", "理财产品（三期）"), ("王五", "理财产品（王五存款）"), ("李四", "（李四）"), ("李四", "定期存款（一年期）"), ("李四", "3年期大额存单"),
             ("天一", "天一存款"), ("张三", "张*"),
             ("李四", "定期存款（自动转存）"), ("李四", "理财产品（赎回）"), ("李四", "定期存款（0001）"), ("李四", "定期存款（2024年1月1日）"),
             ("李四", "定期存款（人民币）（一年）"), ("李四", "大额存单（3年）（李四）"), ("李四（东城支行）", "李四活期（一年）"),
             ("合成中心（有限合伙）", "合成中心（有限合伙）定期存款（一年）")]
    other = [("甲", "三一"), ("甲", "12345"), ("甲", "丙活期"), ("张三", "理财产品（李四）"), ("三一", "理财产品（天一）"), ("李*", "王*"),
             ("甲", "合成财富理财合伙企业（有限合伙）"), ("合成公司（甲店）", "合成公司（乙店）活期"),
             ("李四", "理财产品（王五存款）"), ("李四", "理财产品(王五存款)"), ("李四", "定期一本通（王五东城支行）"), ("李四", "理财产品-王五"),
             ("李四", "理财产品王五"), ("李四", "王五理财产品"), ("李四", "王五（理财产品）"), ("李四", "天一存款"), ("李四", "理财产品（天一存款）"),
             ("李四", "理财产品（一年）（王五存款）"), ("李四", "定期一本通（东城支行）"),
             ("合成超市（1号）", "合成超市（2号）活期"), ("合成超市（一期）", "合成超市（二期）定期存款"), ("李四", "（王五）"), ("李四", "***（王五）")]
    wrong = [names for names in (alike if one else other) if _one_holder(names) is not one or _apart(*names) is not _apart(*names[::-1])]
    assert not wrong
    assert not _one_holder(["定期"])


def test_a_product_that_names_the_holder_in_brackets_keeps_a_proved_payment_one(client, make_case):
    """100.00 written by both ledgers under one clearing reference, and 30.00 the payer's ledger alone writes."""
    head = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,交易币种,交易流水号,参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号\n"
    ours, theirs = "SYN-A-0001,甲", "SYN-B-0002,李四"
    cid = make_case("Synthetic product naming its holder")
    register(client, cid, ("a.csv", (head + f"2041-01-05 10:00:00,{ours},{theirs},借,100.00,CNY,S1,SYN-BANK,CLR,PAY,R1\n"
                                     f"2041-01-08 10:00:00,{ours},SYN-B-0002,理财产品（李四）,借,30.00,CNY,S2,,,,\n").encode()))
    register(client, cid, ("b.csv", (head + f"2041-01-05 10:00:05,{theirs},{ours},贷,100.00,CNY,S3,SYN-BANK,CLR,PAY,R1\n").encode()))
    stats = client.get("/api/stats", params={"case_id": cid}).json()
    assert (stats["flows"], stats["amount_totals"]) == (2, [{"currency": "CNY", "amount": "130.00"}])


@pytest.mark.parametrize("name", ["丙", "合成财富理财合伙企业（有限合伙）", "丙活期", "丙*", "不详"])
def test_the_name_the_other_ledger_writes_parts_no_two_books(client, make_case, name):
    """One whole number is one account: what the payee's ledger calls the payer is that ledger's own writing."""
    from test_ledger_mirror_pairs import counted, track_all

    pay, receive = (row.replace("SYN-A1", "SYN-A-0001").replace("SYN-B2", "SYN-B-0002") for row in (PAY, RECEIVE))
    cid = make_case("Synthetic F78 name " + name)
    _folder(client, cid, _settled("payer.csv", pay + ",,"))
    _folder(client, cid, _settled("payee.csv", receive.replace("甲", name) + ",,"))
    track_all(client, cid)
    assert counted(client, cid) == (1, [{"currency": "CNY", "amount": "100.01"}], 1)
    # Without a number both books write, the time and the amount alone leave the two for judgment.
    bare = make_case("Synthetic F78 name alone " + name)
    _folder(client, bare, _book("payer.csv", pay + ",,"))
    _folder(client, bare, _book("payee.csv", receive.replace("甲", name).replace("SYN-XFER-001", "SYN-LOCAL-002") + ",,"))
    track_all(client, bare)
    assert counted(client, bare) == (2, [{"currency": "CNY", "amount": "200.02"}], 0)
    assert len(_graph(client, bare)["mirror_pending"]) == 1


@pytest.mark.parametrize("name", ["理财产品（王五存款）", "定期一本通（王五东城支行）"])
@pytest.mark.parametrize("order,expected", [("R1", (2, "130.00", 0)), ("", (3, "230.00", 1))])
def test_another_persons_name_beside_one_number_folds_nothing_without_a_shared_reference(client, make_case, name, order, expected):
    """100.00 in both ledgers and 30.00 in the payer's, whose line names somebody else for the payee's whole number.
    The number is the payee's account. The shared reference proves the 100.00 one payment; the time and the
    amount alone leave the two records waiting for judgment."""
    head = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,交易币种,交易流水号,参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号\n"
    ours, theirs, scope = "SYN-A-0001,甲", "SYN-B-0002,李四", f"SYN-BANK,CLR,PAY,{order}" if order else ",,,"
    cid = make_case(f"Synthetic other name {name} {order}")
    register(client, cid, ("a.csv", (head + f"2041-01-05 10:00:00,{ours},{theirs},借,100.00,CNY,S1,{scope}\n"
                                     f"2041-01-08 10:00:00,{ours},SYN-B-0002,{name},借,30.00,CNY,S2,,,,\n").encode()))
    register(client, cid, ("b.csv", (head + f"2041-01-05 10:00:05,{theirs},{ours},贷,100.00,CNY,S3,{scope}\n").encode()))
    from test_ledger_mirror_pairs import track_all
    track_all(client, cid)
    stats, count = client.get("/api/stats", params={"case_id": cid}).json(), expected[0]
    assert (stats["flows"], stats["amount_totals"]) == (count, [{"currency": "CNY", "amount": expected[1]}])
    assert len(_graph(client, cid)["mirror_pending"]) == expected[2]


@pytest.mark.parametrize("closed", [True, False])
def test_two_whole_balances_prove_a_payment_whatever_name_the_other_ledger_writes(client, make_case, closed):
    from test_ledger_mirror_pairs import counted, track_all
    cid = make_case(f"Synthetic balances beside another name {closed}")
    header = NUMBERED.rstrip() + ",余额\n"
    edge = lambda day, own, amount, balance, way: f"2026-01-0{day} 09:00:00,{own},SYN-C-0003,戊,{way},{amount},CNY,,,,{balance}"
    _folder(client, cid, _book("payer.csv", edge(1, "SYN-A-0001,甲", "1.00", "1000.00", "贷"), PAY.replace("SYN-A1", "SYN-A-0001").replace("SYN-B2", "SYN-B-0002") + ",,,899.99",
                               edge(3, "SYN-A-0001,甲", "1.00", "898.99", "借"), header=header))
    received = RECEIVE.replace("SYN-A1", "SYN-A-0001").replace("SYN-B2", "SYN-B-0002").replace("甲", "丙").replace("SYN-XFER-001", "SYN-LOCAL-002") + ",,,600.01"
    rows = [edge(1, "SYN-B-0002,乙", "1.00", "500.00", "贷"), received, edge(3, "SYN-B-0002,乙", "1.00", "599.01" if closed else "590.01", "借")]
    _folder(client, cid, _book("payee.csv", *rows, header=header))
    track_all(client, cid)
    assert (counted(client, cid)[2], len(_graph(client, cid)["mirror_pending"])) == ((1, 0) if closed else (0, 1))
