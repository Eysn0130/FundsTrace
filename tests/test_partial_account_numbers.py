"""Masked and scientific-notation numbers are not full numbers (F15, F12).

``6222****4444`` hides digits; ``6.22200E+15`` is what a spreadsheet shows of a 16-digit number it
turned into a float. Neither may draw two people as one node, and neither may join a record to an
account on the digits alone: the record is read on the one full number of the case its visible digits
fit when that account's name is the name the record states (a rule, with its basis); otherwise it gets
its own node per name, number and source file, and a unique fit under another name waits with a yellow
dot. A "same" answer reads that one record on the account. All numbers and names are synthetic.
"""
import pytest

from test_card_account_alias import confirm_payment
from test_cross_source_support import register
from test_ledger_mirror_pairs import track_all

ZHANG, LI, OTHER = "6217000000000001", "6222000033334444", "6222001234567890"
HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"
PAYEE = ("li.csv", (HEAD + f"2026-01-02 10:00:30,{LI},李四,{ZHANG},张三,贷,100.00,600.00,SYN-PAY-002\n").encode())


def _payer(*rows):
    return ("zhang.csv", (HEAD + "".join(f"2026-01-0{day} 10:00:00,{ZHANG},张三,{number},{name},借,{amount},900.00,SYN-PAY-00{day}\n"
                                         for day, number, name, amount in rows)).encode())


def _digest(book):
    """The node suffix of a partial number from this one-member upload: its bytes' digest."""
    import hashlib
    return hashlib.sha256(book[1]).hexdigest()[:12]


def _graph(client, cid):
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    return (client.get(f"/api/v1/cases/{cid}/stats").json()["funds"]["count"]["upper"],
            sorted((edge["source"], edge["target"], edge["cnt"]) for edge in graph["edges"]),
            len(graph["mirror_pending"]))


def _case(client, make_case, *books):
    cid = make_case(f"Synthetic partial number {books[0][1][-60:]!r}")
    for book in books:
        register(client, cid, book)
    track_all(client, cid)
    return cid


def test_one_scientific_number_under_two_names_is_two_nodes(client, make_case):
    """F12: on a837b9e both rows were drawn to one node 6.22202E+15."""
    book = _payer((2, "6.22202E+15", "李四", "100.00"), (3, "6.22202E+15", "赵六", "7.00"))
    cid = _case(client, make_case, book)
    assert _graph(client, cid) == (2, [(ZHANG, f"6.22202E+15·李四·{_digest(book)}", 1),
                                       (ZHANG, f"6.22202E+15·赵六·{_digest(book)}", 1)], 0)


@pytest.mark.parametrize("number", ["6.22200E+15", "6.22200003333444E+15"])
def test_a_scientific_number_that_fits_one_account_of_that_name_is_that_account(client, make_case, number):
    """The node and the source detail explain the account match before any payment decision."""
    cid = _case(client, make_case, _payer((2, number, "李四", "100.00")), PAYEE)
    digits = number.split("E")[0].replace(".", "")
    sentence = f"按损坏号 {number} 的有效数字 {digits}（共 16 位）与户名李四，认定为账号 {LI}（规则）"
    nodes = {node["account"]: node for node in client.get("/api/graph", params={"case_id": cid}).json()["nodes"]}
    assert nodes[LI]["identity_basis"] == [sentence] and nodes[ZHANG]["identity_basis"] == []
    [record] = [item for item in client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
                if item["raw_payee_account"] == number]
    assert client.get(f"/api/v1/cases/{cid}/flows/{record['id']}/sources").json()["account_readings"] == [sentence]
    confirm_payment(client, cid, ZHANG, LI)
    assert _graph(client, cid) == (1, [(ZHANG, LI, 1)], 0)


def test_a_fit_under_another_name_waits_with_a_dot_and_an_answer_settles_it(client, make_case):
    from test_card_account_alias import _answer
    book = _payer((2, "6.22200E+15", "王五", "100.00"))
    cid = _case(client, make_case, book, PAYEE)
    node = f"6.22200E+15·王五·{_digest(book)}"
    assert _graph(client, cid) == (2, [(ZHANG, node, 1), (ZHANG, LI, 1)], 1)
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert _answer(client, cid, "same", group).status_code == 200
    assert _graph(client, cid) == (1, [(ZHANG, LI, 1)], 0)
    from app import mirror_pairs
    [answered] = mirror_pairs.fact_groups(cid, [int(value) for value in group["member_ids"]])
    assert _answer(client, cid, "separate", {**answered, "member_ids": group["member_ids"], "payer_ids": group["payer_ids"],
                                             "payee_ids": group["payee_ids"]}).status_code == 200
    assert _graph(client, cid) == (2, [(ZHANG, node, 1), (ZHANG, LI, 1)], 0)


def _workbook(number, name):
    import io
    from openpyxl import Workbook
    book = Workbook()
    book.active.append(HEAD.strip().split(","))
    book.active.append(["2026-01-02 10:00:00", ZHANG, "张三", number, name, "借", "100.00", "900.00", "SYN-PAY-002"])
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    return ("zhang.xlsx", stream.getvalue())


def test_a_long_number_a_workbook_stored_as_a_number_counts_and_is_read_on_its_account(client, make_case):
    """F12: on a837b9e the row was held as unsafe_account_number; only Li Si's record of it was there."""
    # Typed into a spreadsheet, the 16-digit number keeps 15 digits and ends in 0.
    cid = _case(client, make_case, _workbook(int(LI[:-1] + "0"), "李四"), PAYEE)
    records = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    assert sorted(item["payee_display_account"] for item in records) == ["6.22200003333444E+15", LI]
    confirm_payment(client, cid, ZHANG, LI)
    assert _graph(client, cid) == (1, [(ZHANG, LI, 1)], 0)


def test_a_long_number_a_workbook_stored_under_another_name_counts_on_its_own_node(client, make_case):
    cid = _case(client, make_case, _workbook(int(LI[:-1] + "0"), "王五"), PAYEE)
    count, edges, dots = _graph(client, cid)
    assert (count, dots, edges[1]) == (2, 1, (ZHANG, LI, 1)) and edges[0][2] == 1
    assert edges[0][1].startswith("6.22200003333444E+15·王五·") and len(edges[0][1].rsplit("·", 1)[1]) == 12


AMBIGUOUS = "6.22200E+15 不是完整号：可能对应多个本方账户（6222000033334444、6222001234567890），不折叠也不配对，单独成点"


def test_digits_that_fit_two_own_accounts_wait_unpaired_with_a_dot(client, make_case):
    """Li Si's and another own account both fit 6.22200E+15 (ruling of 2026-12-04): ambiguous. The record keeps
    its own node and waits with Li Si's receipt, with a dot, no suggested pair and no whole-group answer; the
    user may still say which record it is, pair by pair. On b57bdd9 it was linked to Li Si's ledger as the
    only one holding a receipt, with that pair suggested."""
    from test_card_account_alias import _answer
    other = ("other.csv", (HEAD + f"2026-01-05 09:00:00,{OTHER},李四,6299000000000009,王五,贷,7.00,7.00,SYN-OTHER-005\n").encode())
    book = _payer((2, "6.22200E+15", "李四", "100.00"))
    cid = _case(client, make_case, book, PAYEE, other)
    node = f"6.22200E+15·李四·{_digest(book)}"
    count, edges, dots = _graph(client, cid)
    assert (count, dots) == (3, 1) and (ZHANG, node, 1) in edges and (ZHANG, LI, 1) in edges
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert group["facts"]["ambiguous_accounts"] is True and group["facts"]["pair_count"] == 0
    pairs = client.get(f"/api/v1/cases/{cid}/mirror-groups/{group['group_key']}/pairs").json()["items"]
    assert [item["suggested"] for item in pairs] == [False]
    revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    whole = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={"group_key": group["group_key"],
        "member_ids": group["member_ids"], "verdict": "same", "analysis_revision": revision})
    assert whole.status_code == 409 and whole.json()["error"]["code"] == "mirror_pair_scope_required", whole.text
    # Review of 16adc35 (low 1): the refusal names the ambiguity, not an earlier "two payments" answer.
    assert whole.json()["error"]["message"].startswith("号码可能对应多个本方账户"), whole.text
    nodes = {item["account"]: item for item in client.get("/api/graph", params={"case_id": cid}).json()["nodes"]}
    assert nodes[node]["identity_basis"] == [AMBIGUOUS]
    assert _answer(client, cid, "same", group).status_code == 200
    assert _graph(client, cid) == (2, [(ZHANG, LI, 1), ("6299000000000009", OTHER, 1)], 0)


def test_digits_that_fit_two_own_accounts_each_with_a_receipt_wait_together(client, make_case):
    """Both own ledgers hold a receipt of 100 from Zhang San: the record waits with both, paired with neither."""
    other = ("other.csv", (HEAD + f"2026-01-03 09:00:00,{OTHER},李四,{ZHANG},张三,贷,100.00,100.00,SYN-OTHER-003\n").encode())
    book = _payer((2, "6.22200E+15", "李四", "100.00"))
    cid = _case(client, make_case, book, PAYEE, other)
    assert _graph(client, cid) == (3, sorted([(ZHANG, f"6.22200E+15·李四·{_digest(book)}", 1), (ZHANG, LI, 1), (ZHANG, OTHER, 1)]), 1)
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert (group["facts"]["payer_count"], group["facts"]["payee_count"], group["facts"]["pair_count"]) == (1, 2, 0)
    assert group["facts"]["ambiguous_accounts"] is True


def _masked(client, database, make_case, name):
    from app import mirror_pairs
    cid = make_case(f"Synthetic masked number {name}")
    register(client, cid, PAYEE)
    # The table importer keeps no masked counterparty yet: a record written to one, as another reader
    # might keep it, is inserted directly.
    database.x("""insert into flows(case_id,trade_time,payer_account,payer_name,payee_account,payee_name,self_account,
            self_name,amount,balance,currency,trade_no) values (?,'2026-01-02 10:00:00',?,'张三','6222****4444',?,?,'张三',100,900,'CNY','SYN-PAY-002')""",
               [cid, ZHANG, name, ZHANG])
    with database.transaction():
        mirror_pairs.rebuild(cid)
    track_all(client, cid)
    return cid


def test_a_masked_number_that_fits_one_account_of_that_name_is_that_account(client, database, make_case):
    cid = _masked(client, database, make_case, "李四")
    assert database.q_raw("select basis from account_partials where case_id=?", [cid]) == [
        {"basis": f"按可见位 6222…4444 与户名李四，认定为账号 {LI}（规则）"}]
    confirm_payment(client, cid, ZHANG, LI)
    assert _graph(client, cid) == (1, [(ZHANG, LI, 1)], 0)


def test_a_masked_number_under_another_name_is_its_own_node_with_a_dot(client, database, make_case):
    cid = _masked(client, database, make_case, "王五")
    assert _graph(client, cid) == (2, [(ZHANG, "6222****4444·王五·", 1), (ZHANG, LI, 1)], 1)
