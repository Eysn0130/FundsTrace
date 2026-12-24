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
    assert len({row["payer_account"] for row in rows}) == 2 and OWN in {row["payer_account"] for row in rows}
    assert {row["payee_account"] for row in rows} == {LEFT}


def test_a_case_imported_before_joins_when_it_opens(client, database, make_case, monkeypatch):
    from app import analysis_snapshot, evidence_resolution

    cid = make_case("SYN split before")
    with monkeypatch.context() as earlier:
        earlier.setattr(evidence_resolution, "_whole_number", lambda number: False)
        CARRIERS["folders"](client, cid, _book("a.csv", LEFT, 2), _book("b.csv", RIGHT, 3))
        assert len(_facts(client, cid)[0]) == 4
    database.x("update resolution_projection_versions set card_version='endpoint-cards-v7-counterparty-placeholders' where case_id=?", [cid])
    old = analysis_snapshot.revision(cid)
    with database._lock:
        database._con.close()
        database._con = None
        database.con()
    evidence_resolution.ensure_card_projection()
    assert analysis_snapshot.revision(cid) != old
    assert _facts(client, cid) == ([OWN, LEFT, RIGHT], 0, [{"currency": "CNY", "amount": "214.02"}],
                                   [(OWN, LEFT, 2, "107.01"), (OWN, RIGHT, 2, "107.01")])
