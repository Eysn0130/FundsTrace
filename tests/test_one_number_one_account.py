"""One full account number is one account and one node, whatever file, carrier or bank text states it."""
import pytest

from test_cross_source_support import register
from test_ledger_mirror_pairs import track_all
from test_mirror_directory_carrier import _folder

OWN, LEFT, RIGHT = "6222000000000018", "6222000000000026", "6222000000000034"
HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,交易币种"


def _book(name, other, day, *, reference="", banks=None, own=OWN):
    extra = f",{reference}" * bool(reference) + ",本方开户银行,对方开户银行" * bool(banks)
    lines = [HEAD + extra] + [
        f"2026-01-{day:02} 10:0{turn}:00,{own},甲,{other},乙,借,{amount},CNY"
        + f",SYN{day}{turn}0001" * bool(reference) + ("," + ",".join(banks) if banks else "")
        for turn, amount in ((1, "100.01"), (2, "7.00"))]
    return name, ("\n".join(lines) + "\n").encode()


def _graph(client, cid):
    track_all(client, cid)
    return client.get("/api/graph", params={"case_id": cid}).json()


CARRIERS = {
    "singles": lambda client, cid, x, y: (register(client, cid, x), register(client, cid, y)),
    "folder": lambda client, cid, x, y: _folder(client, cid, x, y),
    "folders": lambda client, cid, x, y: (_folder(client, cid, x), _folder(client, cid, y)),
    "folder_then_single": lambda client, cid, x, y: (_folder(client, cid, x), register(client, cid, y)),
}


@pytest.mark.parametrize("carrier", CARRIERS)
@pytest.mark.parametrize("reference,banks", [
    ("", None), ("交易参考号", None), ("交易流水号", (("", ""), ("", ""))),
    ("", (("合成银行", "样例银行"), ("合成银行股份有限公司某支行", "样例银行"))), ("交易参考号", (("合成银行", "样例银行"), ("", "")))])
def test_one_number_in_two_files_is_one_node(client, make_case, carrier, reference, banks):
    cid = make_case(f"SYN one number {carrier} {reference} {bool(banks)}")
    first, second = banks or (None, None)
    CARRIERS[carrier](client, cid, _book("a.csv", LEFT, 2, reference=reference, banks=first),
                      _book("b.csv", RIGHT, 3, reference=reference, banks=second))
    graph = _graph(client, cid)
    assert sorted(node["account"] for node in graph["nodes"]) == [OWN, LEFT, RIGHT]
    # Every record keeps its amount and direction: only the node is shared.
    assert sorted((edge["source"], edge["target"], edge["cnt"], edge["total"]) for edge in graph["edges"]) == [
        (OWN, LEFT, 2, "107.01"), (OWN, RIGHT, 2, "107.01")]


def _facts(client, cid):
    """What the case shows, without which file a record came from."""
    graph = _graph(client, cid)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    return (sorted(node["account"] for node in graph["nodes"]), len(graph["mirror_pending"]), stats["amount_totals"],
            sorted((edge["source"], edge["target"], edge["cnt"], edge["total"]) for edge in graph["edges"]))


def test_a_record_in_two_files_counts_once(client, make_case):
    """The second file repeats the first one's two records and adds two."""
    name, first = _book("a.csv", LEFT, 2, reference="交易流水号")
    more = first + b"".join(_book("b.csv", RIGHT, 3, reference="交易流水号")[1].splitlines(keepends=True)[1:])
    shown = {}
    for carrier, load in CARRIERS.items():
        cid = make_case("SYN repeated " + carrier)
        load(client, cid, (name, first), ("b.csv", more))
        shown[carrier] = _facts(client, cid)
    assert shown["singles"] == ([OWN, LEFT, RIGHT], 0, [{"currency": "CNY", "amount": "214.02"}],
                                [(OWN, LEFT, 2, "107.01"), (OWN, RIGHT, 2, "107.01")])
    assert all(facts == shown["singles"] for facts in shown.values()), shown


@pytest.mark.parametrize("own", ["10086", "0012", "6222****0018", "6222XXXXXXXX0018", "6.222E+15"])
def test_a_short_or_partial_number_joins_no_accounts_of_two_folders(client, make_case, own):
    cid = make_case("SYN partial " + own)
    CARRIERS["folders"](client, cid, _book("a.csv", LEFT, 2, own=own), _book("b.csv", RIGHT, 3, own=own))
    nodes, _, totals, edges = _facts(client, cid)
    assert len(nodes) == 4 and totals == [{"currency": "CNY", "amount": "214.02"}]
    assert sorted((target, cnt, total) for _, target, cnt, total in edges) == [(LEFT, 2, "107.01"), (RIGHT, 2, "107.01")]


def test_subaccounts_of_one_account_stay_apart(client, make_case):
    from test_folder_evidence import accepted, table, transaction

    cid = make_case("SYN subaccounts")
    children = ["622200000000001801", "622200000000001802"]
    accepted(client, cid, [
        ("tx.csv", table("transaction", [transaction(**{"交易卡号": "", "交易账号": number, "交易对手账卡号": LEFT, "交易流水号": f"SYN-{number}"})
                                         for number in (*children, OWN)])),
        ("sub.csv", table("subaccount", [{"银行名称": "Synthetic bank", "开户账号": OWN, "子账户账号": number} for number in children]))])
    nodes, _, _, edges = _facts(client, cid)
    assert len(nodes) == 4 and {OWN, LEFT} < set(nodes) and not set(children) & set(nodes)
    assert [edge[2] for edge in edges] == [1, 1, 1]


def test_the_own_number_as_counterparty_is_no_loop(client, make_case):
    from test_folder_evidence import accepted, table, transaction

    cid = make_case("SYN own as counterparty")
    accepted(client, cid, [("tx.csv", table("transaction", [
        transaction(**{"交易卡号": "", "交易账号": OWN, "交易对手账卡号": OWN, "对手开户银行": "Synthetic bank B"})]))])
    [row] = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert (row["payer_account"], row["payee_account"]) == (OWN, "")


@pytest.mark.parametrize("mixed", [False, True])
def test_a_card_of_two_ledgers_is_not_the_one_that_carries_its_number(client, make_case, mixed):
    """Written as a card, it may be either ledger's. A column for accounts and cards names the number itself,
    and one full number is one account (maintainer rule, 2026-12-03)."""
    from test_folder_evidence import accepted, account, table, transaction

    cid = make_case(f"SYN shared card {mixed}")
    # The card alone as the own number, or in the counterparty's column for either an account or a card.
    alone = ({"交易卡号": "", "交易账号": LEFT, "交易对手账卡号": OWN, "收付标志": "进"} if mixed
             else {"交易卡号": OWN, "交易账号": "", "交易对手账卡号": LEFT})
    accepted(client, cid, [
        ("tx.csv", table("transaction", [transaction(**alone),
                                         transaction(**{"交易卡号": "", "交易账号": OWN, "交易对手账卡号": LEFT, "交易流水号": "SYN-T2"})])),
        ("accounts.csv", table("account", [account(number=OWN, card=OWN), account(number=RIGHT, card=OWN)]))])
    rows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert len({row["payer_account"] for row in rows}) == (1 if mixed else 2) and OWN in {row["payer_account"] for row in rows}
    assert {row["payee_account"] for row in rows} == {LEFT}


BANKS = {"unwritten": (None, None), "differ": (("合成银行", "样例银行"), ("合成银行股份有限公司", "样例银行"))}


@pytest.mark.parametrize("written", BANKS)
def test_a_case_imported_before_joins_when_it_opens(client, database, make_case, monkeypatch, written):
    from app import analysis_snapshot, evidence_resolution

    cid = make_case("SYN split before " + written)
    with monkeypatch.context() as earlier:
        earlier.setattr(evidence_resolution, "_whole_number", lambda number: False)
        # The first ledger also writes the own number as the counterparty's, which names nobody.
        name, first = _book("a.csv", LEFT, 2, banks=BANKS[written][0])
        own_again = _book("a.csv", OWN, 9, banks=BANKS[written][0])[1].splitlines(keepends=True)[1:]
        CARRIERS["folders"](client, cid, (name, first + b"".join(own_again)), _book("b.csv", RIGHT, 3, banks=BANKS[written][1]))
        assert len([node for node in _facts(client, cid)[0] if node.startswith("fte_")]) == 4
    own = [row["entity_id"] for row in database.q_raw(
        "select distinct entity_id from resolved_endpoints where case_id=? and role='self'", [cid])]
    assert len(own) == 2
    for turn, node in enumerate(own):
        database.x("insert into main_accounts(case_id,account,name) values (?,?,'SYN')", [cid, node])
        database.x("insert into focus_nodes(case_id,account) values (?,?)", [cid, node])
        database.x("insert into account_ids(case_id,account,id_no,updated_at) values (?,?,?,make_timestamp(2026,1,?,0,0,0))",
                   [cid, node, f"SYN-DOC-{turn}", turn + 1])
    database.x("update resolution_projection_versions set card_version='endpoint-cards-v7-counterparty-placeholders' where case_id=?", [cid])
    old = analysis_snapshot.revision(cid)
    with database._lock:
        database._con.close()
        database._con = None
        database.con()
    evidence_resolution.ensure_card_projection()
    assert analysis_snapshot.revision(cid) != old
    nodes, pending, totals, edges = _facts(client, cid)
    assert (nodes[:3], len(nodes), pending, totals) == ([OWN, LEFT, RIGHT], 4, 0, [{"currency": "CNY", "amount": "321.03"}])
    assert edges[:2] == [(OWN, LEFT, 2, "107.01"), (OWN, RIGHT, 2, "107.01")] and len(edges) == 3
    for table in ("main_accounts", "focus_nodes"):
        assert database.q_raw(f"select account from {table} where case_id=?", [cid]) == [{"account": OWN}]
    # Two documents set for one account: the later one stands, as when it is set again.
    assert database.q_raw("select account,id_no from effective_account_ids where case_id=?", [cid]) == [
        {"account": OWN, "id_no": "SYN-DOC-1"}]
    assert [node["id_no"] for node in _graph(client, cid)["nodes"] if node["account"] == OWN] == ["SYN-DOC-1"]


def _event(name, own, name_own, bank, other, name_other, other_bank, way, amount="100.00", scope="SYN-I,SYN-C,SYN-B,SYN-R1", clock="02 10:00:00"):
    head = "交易时间,本方账号,本方户名,本方开户银行,对方账号,对方户名,对方开户银行,借贷标志,交易金额,交易币种,参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号"
    row = f"2026-01-{clock},{own},{name_own},{bank},{other},{name_other},{other_bank},{way},{amount},CNY,{scope}"
    return name, f"{head}\n{row}\n".encode()


@pytest.mark.parametrize("reopened", [False, True])
def test_another_writing_of_the_bank_leaves_a_confirmed_event(client, database, make_case, monkeypatch, reopened):
    from app import evidence_resolution

    cid = make_case(f"SYN event {reopened}")
    with monkeypatch.context() as earlier:
        if reopened:
            earlier.setattr(evidence_resolution, "_whole_number", lambda number: False)
        name, book = _event("b.csv", LEFT, "乙", "样例银行", OWN, "甲", "合成银行", "贷")
        near = _event("", LEFT, "乙", "样例银行", OWN, "甲", "合成银行", "贷", scope=",,,", clock="02 10:00:30")[1]
        _folder(client, cid, _event("a.csv", OWN, "甲", "合成银行", LEFT, "乙", "样例银行", "借"),
                (name, book + near.splitlines(keepends=True)[1]))
        _folder(client, cid, _event("c.csv", RIGHT, "丙", "另一银行", OWN, "甲", "合成银行股份有限公司", "借", "5.00", ",,,", "09 10:00:00"))
    if reopened:
        database.x("update resolution_projection_versions set card_version='' where case_id=?", [cid])
        evidence_resolution.ensure_card_projection()
    track_all(client, cid)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["funds"]["confirmed_event_count"] == 1
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "205.00"}]


@pytest.mark.parametrize("heading", ["account_or_card", "card"])
def test_a_card_of_one_account_is_that_account_whatever_bank_text(client, make_case, heading):
    from test_folder_evidence import accepted, account, table, transaction

    cid, card = make_case("SYN card of one account " + heading), "6222000000000099"
    banks = ["Synthetic bank", "Synthetic bank branch", ""]
    if heading == "card":
        head = "交易时间,本方账号,本方户名,对方卡号,对方户名,对方开户银行,借贷标志,交易金额,交易币种"
        tx = (head + "\n" + "".join(f"2026-01-0{turn + 2} 10:00:00,{RIGHT},丙,{card},甲,{bank},借,10.25,CNY\n"
                                    for turn, bank in enumerate(banks))).encode()
    else:
        tx = table("transaction", [transaction(**{"交易卡号": "", "交易账号": RIGHT, "交易对手账卡号": card, "对手开户银行": bank,
                                                  "交易流水号": f"SYN-T{turn}"}) for turn, bank in enumerate(banks)])
    accepted(client, cid, [("tx.csv", tx), ("accounts.csv", table("account", [account(number=OWN, card=card)]))])
    assert _facts(client, cid)[3] == [(RIGHT, OWN, 3, "30.75")]


def test_a_real_counterparty_beside_the_own_card_is_kept(client, make_case):
    card = "6222000000000099"
    blob = ("交易时间,本方账号,本方卡号,本方户名,对方账号,对方卡号,对方户名,借贷标志,交易金额,交易币种\n"
            f"2026-01-02 10:00:00,{OWN},{card},甲,{LEFT},{card},乙,借,100.01,CNY\n").encode()
    for load in (register, _folder):
        cid = make_case("SYN own card beside " + load.__name__)
        load(client, cid, ("a.csv", blob))
        [row] = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
        assert (row["payer_account"], row["payee_account"]) == (OWN, LEFT)


def test_a_declared_subaccount_is_one_whatever_bank_text(client, make_case):
    from test_folder_evidence import accepted, table, transaction

    cid, child = make_case("SYN child bank text"), "622200000000001801"
    rows = [transaction(**{"交易卡号": "", "交易账号": RIGHT, "交易对手账卡号": child, "对手开户银行": bank, "交易流水号": f"SYN-T{turn}"})
            for turn, bank in enumerate(["Synthetic bank", "Synthetic bank branch", ""])]
    accepted(client, cid, [("tx.csv", table("transaction", rows)), ("sub.csv", table("subaccount", [
        {"银行名称": "Synthetic bank", "开户账号": OWN, "子账户账号": child}]))])
    nodes, _, _, edges = _facts(client, cid)
    assert len(nodes) == 2 and child not in nodes and [edge[2] for edge in edges] == [3]


def _marked(database, cid, own, turn):
    """An automatic and a manual mark on the halves of one account, in both orders."""
    for half, node in enumerate(own):
        by_hand = half == turn
        database.x("insert into main_accounts(case_id,account,name,source) values (?,?,?,?)",
                   [cid, node, "SYN 甲" if by_hand else "", "manual" if by_hand else "auto"])
        database.x("insert into focus_nodes(case_id,account,scale) values (?,?,?)", [cid, node, 2.5 if by_hand else 1.6])


@pytest.mark.parametrize("turn", [0, 1])
@pytest.mark.parametrize("way", ["opened", "restored"])
def test_the_mark_set_by_hand_is_kept(client, database, make_case, monkeypatch, turn, way):
    from app import evidence_resolution

    cid = make_case(f"SYN marks {way} {turn}")
    with monkeypatch.context() as earlier:
        earlier.setattr(evidence_resolution, "_whole_number", lambda number: False)
        CARRIERS["folders"](client, cid, _book("a.csv", LEFT, 2, banks=BANKS["differ"][0]),
                            _book("b.csv", RIGHT, 3, banks=BANKS["differ"][1]))
        own = [row["entity_id"] for row in database.q_raw(
            "select distinct entity_id from resolved_endpoints where case_id=? and role='self' order by 1", [cid])]
        assert len(own) == 2
        _marked(database, cid, own, turn)
        package = client.get(f"/api/cases/{cid}/export").content
    if way == "opened":
        database.x("update resolution_projection_versions set card_version='' where case_id=?", [cid])
        evidence_resolution.ensure_card_projection()
    else:
        assert client.post("/api/cases/import", files={"file": ("s.fundcase", package)}).status_code == 200
        [cid] = [row["id"] for row in database.q_raw("select max(id) id from cases")]
    assert database.q_raw("select account,name,source from effective_main_accounts where case_id=?", [cid]) == [
        {"account": OWN, "name": "SYN 甲", "source": "manual"}]
    assert database.q_raw("select account,scale from focus_nodes where case_id=?", [cid]) == [{"account": OWN, "scale": 2.5}]


@pytest.mark.parametrize("bank", ["Synthetic bank", "Synthetic bank branch"])
def test_a_number_that_is_a_card_here_and_an_account_there_is_that_account(client, database, make_case, bank):
    from test_folder_evidence import accepted, account, table, transaction

    cid, card = make_case("SYN both " + bank), "6222000000000099"
    accepted(client, cid, [("tx.csv", table("transaction", [transaction(**{
        "交易卡号": "", "交易账号": RIGHT, "交易对手账卡号": card, "对手开户银行": bank, "交易流水号": "SYN-T1"})])),
        ("accounts.csv", table("account", [account(number=OWN, card=card)]))])
    _folder(client, cid, _event("own.csv", card, "甲", "Synthetic bank", LEFT, "乙", "样例银行", "借", "3.00", ",,,", "09 10:00:00"))
    [end] = database.q_raw("""select e.entity_id,e.state from resolved_endpoints e join flows f on f.id=e.flow_id and f.case_id=e.case_id
        where e.case_id=? and e.role<>'self' and f.self_account=? and e.entity_id<>?""", [cid, RIGHT, RIGHT])
    # Never the account the register gives the card to: the payment names the number that keeps a ledger of its own.
    assert end == {"entity_id": card, "state": "resolved"}


@pytest.mark.parametrize("bank", ["Synthetic bank", "Synthetic bank branch", ""])
def test_a_card_written_as_another_books_counterparty_account_stays_with_its_account(client, make_case, bank):
    """Only a ledger of its own makes the card's number an account: another file's column of counterparties does not."""
    from test_folder_evidence import accepted, account, table, transaction

    cid, card = make_case("SYN card opposite " + bank), "6222000000000099"
    accepted(client, cid, [("tx.csv", table("transaction", [
        transaction(**{"交易卡号": card, "交易账号": OWN, "交易对手账卡号": LEFT, "收付标志": "进", "交易流水号": "SYN-T1"}),
        transaction(**{"交易卡号": "", "交易账号": LEFT, "交易对手账卡号": card, "对手开户银行": bank, "交易流水号": "SYN-T2",
                       "交易时间": "2026-01-01 10:00:20"})])),
        ("accounts.csv", table("account", [account(number=OWN, card=card)]))])
    before = _facts(client, cid)
    _folder(client, cid, _book("other.csv", card, 9, own=RIGHT))
    nodes, pending, _, edges = _facts(client, cid)
    assert [edge for edge in edges if edge[0] == LEFT] == before[3] == [(LEFT, OWN, 2, "20.50")]
    assert pending == before[1] == 1 and nodes == sorted([OWN, LEFT, RIGHT, card])


@pytest.mark.parametrize("holder,beside", [("child", ""), ("short", ""), ("parent", ""), ("several", ""),
                                           ("child", "Synthetic bank"), ("short", "Synthetic bank")])
def test_a_card_written_as_another_books_counterparty_account_changes_nothing(client, make_case, holder, beside):
    """The register gives the card to a subaccount, a short number, a main account or two accounts: whatever that
    leaves a column of accounts and cards at, another file's column of counterparties does not change it."""
    from test_folder_evidence import accepted, account, table, transaction

    cid, card = make_case("SYN card of " + holder + beside), "6222000000000099"
    ledger = "SYN-A" if holder == "short" else OWN
    main, child = (OWN, LEFT + "1") if holder == "parent" else (RIGHT + "1", OWN)
    accounts = [account(number=ledger, card=card)] + [account(number=RIGHT + "2", card=card)] * (holder == "several")
    accepted(client, cid, [("tx.csv", table("transaction", [
        transaction(**{"交易卡号": card, "交易账号": ledger, "交易对手账卡号": LEFT, "收付标志": "进", "交易流水号": "SYN-T1"}),
        transaction(**{"交易卡号": "", "交易账号": LEFT, "交易对手账卡号": card, "对手开户银行": "Synthetic bank", "交易流水号": "SYN-T2",
                       "交易时间": "2026-01-01 10:00:20"})])), ("accounts.csv", table("account", accounts))]
        + [("sub.csv", table("subaccount", [{"银行名称": "Synthetic bank", "开户账号": main, "子账户账号": child}]))] * (holder in ("child", "parent")))
    before = _facts(client, cid)
    if holder in ("child", "short"):
        assert [edge[2:] for edge in before[3] if edge[0] == LEFT] == [(2, "20.50")]
    _folder(client, cid, _book("other.csv", card, 9, own=RIGHT, banks=beside and (beside, beside)))
    after = _facts(client, cid)
    assert [edge for edge in after[3] if edge[0] == LEFT] == [edge for edge in before[3] if edge[0] == LEFT]
    assert after[1] == before[1]


def test_a_mark_on_a_mixed_column_goes_to_the_ledger_of_that_number(client, database, make_case, monkeypatch):
    """A restored case: the register gives a card of the same number to another account, which takes no mark."""
    from app import evidence_resolution
    from test_folder_evidence import accepted, account, table, transaction

    cid, card = make_case("SYN mixed mark"), "6222000000000099"
    with monkeypatch.context() as earlier:
        earlier.setattr(evidence_resolution, "_whole_number", lambda number: False)
        accepted(client, cid, [("tx.csv", table("transaction", [
            transaction(**{"交易卡号": "", "交易账号": RIGHT, "交易对手账卡号": card, "对手开户银行": "Synthetic bank", "交易流水号": "SYN-T1"}),
            transaction(**{"交易卡号": "", "交易账号": card, "交易对手账卡号": LEFT, "交易流水号": "SYN-T2"})])),
            ("accounts.csv", table("account", [account(number=OWN, card=card)]))])
        [node] = [row["entity_id"] for row in database.q_raw(
            "select entity_id from resolution_entities where case_id=? and account_number=? and kind='identifier'", [cid, card])]
        database.x("insert into main_accounts(case_id,account,name) values (?,?,'SYN')", [cid, node])
        database.x("insert into focus_nodes(case_id,account,scale) values (?,?,2)", [cid, node])
        _set_document(database, cid, node, "SYN-DOC", 2)
        package = client.get(f"/api/cases/{cid}/export").content
    cid = _reopened(client, database, cid, "restored", package)
    for name in ("effective_main_accounts", "effective_account_ids", "focus_nodes"):
        assert database.q_raw(f"select account from {name} where case_id=?", [cid]) == [{"account": card}], name


@pytest.mark.parametrize("order", ["ab", "ba"])
def test_a_source_that_leaves_the_counterparty_blank_does_not_contradict_the_other(database, make_case, order):
    """One record in two sources, one of which writes no number for the other side: whichever is read first."""
    from app import evidence_resolution as e
    from test_resolution_delta import Case, _paid

    cid = make_case("SYN blank beside " + order)
    case = Case(database, cid, 0)
    for source, other in zip(order, (LEFT, "")):
        item = {**_paid(OWN, other, 1, family=source), "no": 1}
        case.put(source, [item], [item["path"]])
    with database.transaction():
        e.rebuild(cid)
    [end] = database.q_raw("select entity_id,state from resolved_endpoints where case_id=? and role='payee'", [cid])
    assert end["entity_id"] == LEFT and end["state"] != "conflict"
    # A third record that writes another number still contradicts the first.
    item = {**_paid(OWN, RIGHT, 1, family="c"), "no": 1}
    case.put("c", [item], [item["path"]])
    with database.transaction():
        e.rebuild(cid)
    assert database.q_raw("select state,reason from resolved_endpoints where case_id=? and role='payee'", [cid]) == [
        {"state": "conflict", "reason": "conflicting_source_context"}]


def test_a_later_material_leaves_the_node_of_a_subaccount(client, database, make_case):
    from test_folder_evidence import accepted, table, transaction

    cid, child = make_case("SYN child key"), "622200000000001801"
    declared = {"开户账号": OWN, "子账户账号": child}
    accepted(client, cid, [("tx.csv", table("transaction", [transaction(**{
        "交易卡号": "", "交易账号": RIGHT, "交易对手账卡号": child, "交易流水号": "SYN-T1"})])),
        ("sub.csv", table("subaccount", [{"银行名称": "Synthetic bank", **declared}]))])
    nodes = _facts(client, cid)[0]
    accepted(client, cid, [("sub2.csv", table("subaccount", [{"银行名称": "A bank", **declared}]))], scope_bank=None)
    assert _facts(client, cid)[0] == nodes and len(nodes) == 2


@pytest.mark.parametrize("way", ["opened", "restored"])
def test_marks_on_a_card_and_on_a_mixed_column_follow(client, database, make_case, monkeypatch, way):
    """The standard headings of a folder: 交易卡号 alone on the own side, 交易对手账卡号 opposite."""
    from app import evidence_resolution
    from test_folder_evidence import accepted, table, transaction

    cid, card = make_case("SYN card marks " + way), "6222000000000099"
    with monkeypatch.context() as earlier:
        earlier.setattr(evidence_resolution, "_whole_number", lambda number: False)
        accepted(client, cid, [("tx.csv", table("transaction", [transaction(**{
            "交易卡号": card, "交易账号": "", "交易对手账卡号": LEFT, "对手开户银行": "Synthetic other bank", "交易流水号": "SYN-T1"})]))])
        nodes = [row["entity_id"] for row in database.q_raw("select entity_id from resolution_entities where case_id=?", [cid])]
        assert len(nodes) == 2 and all(node.startswith("fte_") for node in nodes)
        for node in nodes:
            database.x("insert into main_accounts(case_id,account,name) values (?,?,'SYN')", [cid, node])
            database.x("insert into focus_nodes(case_id,account) values (?,?)", [cid, node])
            database.x("insert into account_ids(case_id,account,id_no) values (?,?,'SYN-DOC')", [cid, node])
            database.x("insert into account_photos(case_id,account,fname) values (?,?,'SYN.png')", [cid, node])
        package = None
        if way == "restored":
            database.x("delete from account_photos where case_id=?", [cid])
            package = client.get(f"/api/cases/{cid}/export").content
    if package:
        assert client.post("/api/cases/import", files={"file": ("s.fundcase", package)}).status_code == 200
        [cid] = [row["id"] for row in database.q_raw("select max(id) id from cases")]
    else:
        database.x("update resolution_projection_versions set card_version='' where case_id=?", [cid])
        evidence_resolution.ensure_card_projection()
    for name in ("effective_main_accounts", "effective_account_ids", "focus_nodes", *["effective_account_photos"] * (way == "opened")):
        assert database.q_raw(f"select account from {name} where case_id=? order by 1", [cid]) == [{"account": LEFT}, {"account": card}], name


def _reopened(client, database, cid, way, package):
    from app import evidence_resolution

    if way == "opened":
        database.x("update resolution_projection_versions set card_version='' where case_id=?", [cid])
        evidence_resolution.ensure_card_projection()
        return cid
    assert client.post("/api/cases/import", files={"file": ("s.fundcase", package)}).status_code == 200
    return database.q_raw("select max(id) id from cases")[0]["id"]


def _set_document(database, cid, node, number, day):
    database.x("insert into account_ids(case_id,account,id_no,updated_at) values (?,?,?,make_timestamp(2026,1,?,0,0,0))", [cid, node, number, day])


@pytest.mark.parametrize("later", ["folder", "single"])
@pytest.mark.parametrize("way", ["opened", "restored"])
def test_the_later_document_of_a_number_stands_also_on_its_own_key(client, database, make_case, monkeypatch, way, later):
    from app import evidence_resolution

    cid = make_case(f"SYN later {way} {later}")
    with monkeypatch.context() as earlier:
        earlier.setattr(evidence_resolution, "_whole_number", lambda number: False)
        CARRIERS["folders"](client, cid, _book("a.csv", LEFT, 2, banks=BANKS["differ"][0]),
                            _book("b.csv", RIGHT, 3, banks=BANKS["differ"][1]))
        register(client, cid, _book("c.csv", LEFT, 5))
        nodes = {row["self_account"] for row in database.q_raw("select distinct self_account from effective_flows where case_id=?", [cid])}
        assert len(nodes) == 3 and OWN in nodes
        folder = min(nodes - {OWN})
        _set_document(database, cid, OWN, "SYN-SINGLE", 2)
        _set_document(database, cid, folder, "SYN-FOLDER", 3 if later == "folder" else 1)
        package = client.get(f"/api/cases/{cid}/export").content
    cid = _reopened(client, database, cid, way, package)
    assert database.q_raw("select account,id_no from effective_account_ids where case_id=?", [cid]) == [
        {"account": OWN, "id_no": "SYN-" + later.upper()}]


@pytest.mark.parametrize("way", ["opened", "restored"])
def test_marks_of_a_subaccount_and_of_a_card_now_read_as_its_account(client, database, make_case, monkeypatch, way):
    from app import evidence_resolution
    from test_folder_evidence import accepted, account, table, transaction

    cid, card, child = make_case("SYN child marks " + way), "6222000000000099", "622200000000001801"
    banks = ("A bank", "B bank")
    with monkeypatch.context() as earlier:
        earlier.setattr(evidence_resolution, "_whole_number", lambda number: False)
        accepted(client, cid, [
            ("tx.csv", table("transaction", [transaction(**{"交易卡号": "", "交易账号": RIGHT, "交易对手账卡号": other, "对手开户银行": bank,
                                                            "交易流水号": f"SYN-{bank}{other}"}) for bank in banks for other in (child, card)])),
            ("accounts.csv", table("account", [account(number=OWN, card=card)])),
            ("sub.csv", table("subaccount", [{"银行名称": bank, "开户账号": "6222000000000115", "子账户账号": child} for bank in banks]))], scope_bank=None)
        for number, title in ((child, "SYN-CHILD"), (card, "SYN-CARD")):
            nodes = [row["entity_id"] for row in database.q_raw(
                "select entity_id from resolution_entities where case_id=? and account_number=? order by 1", [cid, number])]
            assert len(nodes) == 2
            for day, node in enumerate(nodes, 1):
                database.x("insert into focus_nodes(case_id,account,scale) values (?,?,2)", [cid, node])
                if number == child:
                    _set_document(database, cid, node, f"{title}-{day}", day)
        package = client.get(f"/api/cases/{cid}/export").content
    cid = _reopened(client, database, cid, way, package)
    [node] = [row["entity_id"] for row in database.q_raw(
        "select entity_id from resolution_entities where case_id=? and account_number=?", [cid, child])]
    assert database.q_raw("select account,id_no from effective_account_ids where case_id=?", [cid]) == [{"account": node, "id_no": "SYN-CHILD-2"}]
    assert {row["account"] for row in database.q_raw("select account from focus_nodes where case_id=?", [cid])} == {node, OWN}


@pytest.mark.parametrize("disputed", [False, True])
@pytest.mark.parametrize("way", ["opened", "restored"])
def test_a_mark_on_a_card_never_reaches_the_account_of_the_same_number(client, database, make_case, monkeypatch, way, disputed):
    """The number is an account of its own at one bank and, elsewhere, the card of another account."""
    from app import evidence_resolution
    from test_folder_evidence import accepted, account, table, transaction

    cid, card, second, third = make_case(f"SYN card and account {way} {disputed}"), "6222000000000099", "6222000000000107", "6222000000000115"
    with monkeypatch.context() as earlier:
        earlier.setattr(evidence_resolution, "_whole_number", lambda number: False)
        rows = [{"交易卡号": card, "交易账号": ""}, {"交易卡号": "", "交易账号": card}, {"交易卡号": second if disputed else "", "交易账号": OWN}]
        accepted(client, cid, [("tx.csv", table("transaction", [transaction(**{**row, "交易对手账卡号": LEFT, "交易流水号": f"SYN-T{turn}"})
                                                               for turn, row in enumerate(rows)])),
                               ("second.csv", table("account", [account(number=third, card=second)]))])
        accepted(client, cid, [("accounts.csv", table("account", [account(number=OWN, card=card, bank="Y bank")]))], scope_bank=None)
        [node] = [row["entity_id"] for row in database.q_raw(
            "select entity_id from resolution_entities where case_id=? and account_number=? and kind='card'", [cid, card])]
        database.x("insert into main_accounts(case_id,account,name) values (?,?,'SYN')", [cid, node])
        database.x("insert into focus_nodes(case_id,account,scale) values (?,?,2)", [cid, node])
        _set_document(database, cid, node, "SYN-DOC", 2)
        package = client.get(f"/api/cases/{cid}/export").content
    cid = _reopened(client, database, cid, way, package)
    # A restored case has no former endpoints to follow: under a disputed account the mark stays on its former key.
    expected = [{"account": node if disputed and way == "restored" else OWN}]
    for name in ("effective_main_accounts", "effective_account_ids", "focus_nodes"):
        assert database.q_raw(f"select account from {name} where case_id=?", [cid]) == expected, name


@pytest.mark.parametrize("registered", [False, True])
@pytest.mark.parametrize("bank", ["Synthetic bank", "Synthetic bank branch", ""])
def test_only_the_account_register_makes_another_number_the_own_account(client, database, make_case, registered, bank):
    """A second card opposite its own account: a ledger row that writes both numbers side by side does not join them.

    Joined, the record is a move inside the account: counted once, and no node or loop of its own.
    """
    from test_folder_evidence import accepted, account, table, transaction

    cid, card = make_case(f"SYN own card opposite {registered} {bank}"), "6222000000000099"
    rows = [transaction(**{"交易卡号": card, "交易账号": OWN, "交易对手账卡号": LEFT, "交易流水号": "SYN-T1"}),
            transaction(**{"交易卡号": "", "交易账号": OWN, "交易对手账卡号": card, "对手开户银行": bank, "对手户名": "", "交易流水号": "SYN-T2"})]
    files = [("tx.csv", table("transaction", rows))]
    if registered:
        files.append(("accounts.csv", table("account", [account(number=OWN, card=card)])))
    accepted(client, cid, files)
    nodes, _, totals, edges = _facts(client, cid)
    others = [LEFT] if registered else [LEFT, card]
    assert sorted(edges) == sorted((OWN, other, 1, "10.25") for other in others)
    assert nodes == sorted([OWN, *others])
    assert database.q_raw("select raw_payee_account from effective_flows where case_id=? and own_transfer='out'", [cid]) == (
        [{"raw_payee_account": card}] if registered else [])
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["flows"] == 2 and totals == [{"currency": "CNY", "amount": "20.50"}]


@pytest.mark.parametrize("also_account", [False, True])
@pytest.mark.parametrize("way", ["opened", "restored"])
def test_a_mark_on_an_unregistered_card_stays_on_the_card(client, database, make_case, monkeypatch, way, also_account):
    """One row writes the card beside the account; no account register gives it to that account."""
    from app import evidence_resolution
    from test_folder_evidence import accepted, table, transaction

    cid, card = make_case(f"SYN unregistered {way} {also_account}"), "6222000000000099"
    with monkeypatch.context() as earlier:
        earlier.setattr(evidence_resolution, "_whole_number", lambda number: False)
        rows = [{"交易卡号": card, "交易账号": OWN, "交易对手账卡号": LEFT},
                {"交易卡号": "", "交易账号": OWN, "交易对手账卡号": card, "对手开户银行": "Synthetic bank"},
                *[{"交易卡号": "", "交易账号": card, "交易对手账卡号": LEFT}] * also_account]
        accepted(client, cid, [("tx.csv", table("transaction", [transaction(**{**row, "交易流水号": f"SYN-T{turn}"})
                                                               for turn, row in enumerate(rows)]))])
        [node, *_] = [row["entity_id"] for row in database.q_raw(
            "select entity_id from resolution_entities where case_id=? and account_number=? order by kind", [cid, card])]
        database.x("insert into main_accounts(case_id,account,name) values (?,?,'SYN')", [cid, node])
        database.x("insert into focus_nodes(case_id,account,scale) values (?,?,2)", [cid, node])
        _set_document(database, cid, node, "SYN-DOC", 2)
        package = client.get(f"/api/cases/{cid}/export").content
    cid = _reopened(client, database, cid, way, package)
    for name in ("effective_main_accounts", "effective_account_ids", "focus_nodes"):
        assert database.q_raw(f"select account from {name} where case_id=?", [cid]) == [{"account": card}], name
