"""Review of b57bdd9 (S2b): the three-day rule, answered card readings, spellings and long numbers.

Each case is worked by hand from synthetic rows; the comment on each test states what b57bdd9 did.
"""
import io
import random
import zipfile
from types import SimpleNamespace

import pytest

from test_card_account_alias import _answer, confirm_payment
from test_cross_source_support import register, withdraw
from test_ledger_mirror_pairs import track_all

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额\n"
ZHANG, CARD = "6217000000000001", "6222000011112222"
LI1, LI2 = "6230000000000002", "6230000000000003"


def _csv(name, *rows):
    return name, (HEAD + "".join(row + "\n" for row in rows)).encode()


def _state(client, cid):
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    return (stats["funds"]["count"]["upper"], [(item["currency"], item["amount"]) for item in stats["amount_totals"]],
            sorted((edge["source"], edge["target"], edge["cnt"]) for edge in graph["edges"]), len(graph["mirror_pending"]))


def _case(client, make_case, *books, title=None):
    cid = make_case(title or f"Synthetic review {books[0][1][-50:]!r}")
    for book in books:
        register(client, cid, book)
    track_all(client, cid)
    return cid


# High 1: the three-day rule sees only what both ledgers cover --------------

def test_a_pair_beyond_one_ledgers_coverage_waits_with_a_dot(client, make_case):
    """A's ledger holds 1 January only; B's starts on 3 January. On b57bdd9 the two records of 100 folded:
    3 payments, 112. Neither ledger covers the days between them: 4 payments, 212, and a dot."""
    cid = _case(client, make_case,
                _csv("payer.csv", "2026-01-01 09:00:00,SYN-A-0001,甲,SYN-D-0004,丁,借,5.00,995.00",
                     "2026-01-01 10:00:00,SYN-A-0001,甲,SYN-B-0002,乙,借,100.00,895.00"),
                _csv("payee.csv", "2026-01-03 15:00:00,SYN-B-0002,乙,SYN-A-0001,甲,贷,100.00,600.00",
                     "2026-01-10 09:00:00,SYN-B-0002,乙,SYN-E-0005,戊,贷,7.00,607.00"))
    count, totals, _, dots = _state(client, cid)
    assert (count, totals, dots) == (4, [("CNY", "212.00")], 1)


def test_a_case_read_under_v16_is_read_again(client, database, make_case):
    """Review of 16adc35 (low 2): the rules changed, so the policy moved to v17. A case whose pairs were
    stored under v16 (here the fold of the case above, as b57bdd9 stored it) is read again on start-up:
    4 payments, a dot, a new analysis revision."""
    from app import analysis_snapshot, mirror_pairs
    cid = _case(client, make_case,
                _csv("payer.csv", "2026-01-01 09:00:00,SYN-A-0001,甲,SYN-D-0004,丁,借,5.00,995.00",
                     "2026-01-01 10:00:00,SYN-A-0001,甲,SYN-B-0002,乙,借,100.00,895.00"),
                _csv("payee.csv", "2026-01-03 15:00:00,SYN-B-0002,乙,SYN-A-0001,甲,贷,100.00,600.00",
                     "2026-01-10 09:00:00,SYN-B-0002,乙,SYN-E-0005,戊,贷,7.00,607.00"),
                title="Synthetic v16 case")
    hundred = sorted(int(item["id"]) for item in client.get(f"/api/v1/cases/{cid}/flows", params={
        "granularity": "observations"}).json()["items"] if item["amount"] == "100.00")
    with database.transaction():
        database.x("delete from mirror_group_members where case_id=?", [cid])
        database.x("delete from mirror_groups where case_id=?", [cid])
        database.x("""insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule) values
                      (?,?,?,?,'three_day'),(?,?,?,?,'three_day')""",
                   [cid, hundred[0], hundred[0], hundred[1], cid, hundred[1], hundred[0], hundred[0]])
        database.x("update mirror_state set policy='ledger-mirror-pairs-v16' where case_id=?", [cid])
    assert _state(client, cid)[:2] == (3, [("CNY", "112.00")])
    before = analysis_snapshot.revision(cid)
    mirror_pairs.ensure()
    count, totals, _, dots = _state(client, cid)
    assert (count, totals, dots) == (4, [("CNY", "212.00")], 1) and analysis_snapshot.revision(cid) != before
    assert database.q_raw("select policy from mirror_state where case_id=?", [cid])[0]["policy"] == "ledger-mirror-pairs-v100"


def test_a_pair_inside_both_coverages_folds(client, make_case):
    """The same pair with both ledgers covering 30 December to 10 January, both naming order PAY-0001 (the
    three-day rule's number requirement, external review of 2026-12-10 item 2): folded, 5 payments, 114."""
    def numbered(name, *rows):
        body = "".join(row + (",PAY-0001" if ",100.00," in row else ",") + "\n" for row in rows)
        return name, (HEAD.rstrip("\n") + ",交易流水号\n" + body).encode()
    cid = _case(client, make_case,
                numbered("payer.csv", "2025-12-30 09:00:00,SYN-A-0001,甲,SYN-D-0004,丁,借,5.00,995.00",
                         "2026-01-01 10:00:00,SYN-A-0001,甲,SYN-B-0002,乙,借,100.00,895.00",
                         "2026-01-10 10:00:00,SYN-A-0001,甲,SYN-D-0004,丁,借,1.00,894.00"),
                numbered("payee.csv", "2025-12-31 15:00:00,SYN-B-0002,乙,SYN-E-0005,戊,贷,1.00,501.00",
                         "2026-01-03 15:00:00,SYN-B-0002,乙,SYN-A-0001,甲,贷,100.00,601.00",
                         "2026-01-10 09:00:00,SYN-B-0002,乙,SYN-E-0005,戊,贷,7.00,608.00"))
    count, totals, _, dots = _state(client, cid)
    assert (count, totals, dots) == (5, [("CNY", "114.00")], 0)


# Medium 3: a candidate the user told apart still competes ------------------

def _answer_pair(client, cid, group, payer, payee, verdict):
    revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    return client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": [str(payer), str(payee)], "verdict": verdict,
        "analysis_revision": revision, "scope": "pair"})


def test_a_pair_left_unique_by_two_payments_waits(client, make_case):
    """P (2 Jan) with Q1 (3 Jan) and Q2 (4 Jan), both ledgers covering 25 December to 10 January. The user
    says P and Q2 are two payments: on b57bdd9 P and Q1 then folded by the three-day rule. They wait."""
    cid = _case(client, make_case,
                _csv("payer.csv", "2025-12-25 09:00:00,SYN-A-0001,甲,SYN-D-0004,丁,借,1.00,999.00",
                     "2026-01-02 10:00:00,SYN-A-0001,甲,SYN-B-0002,乙,借,100.00,899.00",
                     "2026-01-10 09:00:00,SYN-A-0001,甲,SYN-D-0004,丁,借,1.00,898.00"),
                _csv("payee.csv", "2025-12-25 09:00:00,SYN-B-0002,乙,SYN-E-0005,戊,贷,1.00,501.00",
                     "2026-01-03 10:00:00,SYN-B-0002,乙,SYN-A-0001,甲,贷,100.00,601.00",
                     "2026-01-04 10:00:00,SYN-B-0002,乙,SYN-A-0001,甲,贷,100.00,701.00",
                     "2026-01-10 09:00:00,SYN-B-0002,乙,SYN-E-0005,戊,贷,1.00,702.00"))
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    hundred = {item["trade_time"][:10]: item["id"] for item in items if item["amount"] == "100.00"}
    assert _answer_pair(client, cid, group, hundred["2026-01-02"], hundred["2026-01-04"], "separate").status_code == 200
    count, _, _, dots = _state(client, cid)
    assert (count, dots) == (7, 1)


# High 2: a "same" answer reads its one record; an alias needs more ---------

def test_a_same_answer_reads_its_record_and_leaves_the_cards_other_payment(client, make_case):
    """Zhang San pays Li Si's card 100 (2 Jan) and 200 (20 Jan); Li Si has two own ledgers, ...0002 with the
    100 and ...0003 with the 200. "Same" on the 100: on b57bdd9 the card became ...0002 everywhere, the 200
    counted twice on two edges without a dot. Now only the answered record reads as ...0002; the 200 keeps
    the card and waits with ...0003's receipt, with a dot."""
    cid = _case(client, make_case,
                _csv("zhang.csv", f"2026-01-02 10:00:00,{ZHANG},张三,{CARD},李四,借,100.00,900.00",
                     f"2026-01-20 10:00:00,{ZHANG},张三,{CARD},李四,借,200.00,700.00"),
                _csv("li1.csv", f"2026-01-02 10:00:30,{LI1},李四,{ZHANG},张三,贷,100.00,600.00"),
                _csv("li2.csv", f"2026-01-20 10:00:30,{LI2},李四,{ZHANG},张三,贷,200.00,800.00"))
    groups = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    [hundred] = [group for group in groups if group["facts"]["amount"] == "100.00"]
    assert _answer(client, cid, "same", hundred).status_code == 200
    count, totals, edges, dots = _state(client, cid)
    assert (count, totals, edges, dots) == (3, [("CNY", "500.00")], [(ZHANG, CARD, 1), (ZHANG, LI1, 1), (ZHANG, LI2, 1)], 1)


# Low b: a reading follows whether its answer applies -----------------------

def test_a_reading_leaves_while_its_answer_does_not_apply(client, database, make_case):
    from app import mirror_pairs
    from test_card_account_alias import PAYER, _payee
    cid = _case(client, make_case, PAYER, _payee(card=False), title="Synthetic dormant answer")
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert _answer(client, cid, "same", group).status_code == 200
    assert database.q_raw("select count(*) n from account_partials where case_id=?", [cid])[0]["n"] == 1
    payer = next(int(flow_id) for flow_id in group["member_ids"] if flow_id in group["payer_ids"])
    database.x("insert into event_members(case_id,flow_id,event_id,status,reason) values (?,?,'synthetic','confirmed','synthetic')",
               [cid, payer])
    with database.transaction():
        mirror_pairs.rebuild(cid)
    assert database.q_raw("select count(*) n from account_partials where case_id=?", [cid])[0]["n"] == 0
    assert database.q_raw("select count(*) n from mirror_card_aliases where case_id=?", [cid])[0]["n"] == 0


# Low c: an answer finds its rows again in another container ----------------

def test_an_answer_returns_with_its_rows_in_another_container(client, make_case):
    """Li Si's ledger withdrawn after "same" and its bytes added again as the one member of a ZIP: on
    b57bdd9 the answer and its reading were lost (two payments and a dot). One payment, no dot."""
    from test_card_account_alias import LI, PAYER, _payee
    cid = make_case("Synthetic answer across containers")
    register(client, cid, PAYER)
    name, blob = _payee(card=False)
    upload = register(client, cid, (name, blob))
    track_all(client, cid)
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert _answer(client, cid, "same", group).status_code == 200
    assert withdraw(client, cid, upload) == 200
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(zipfile.ZipInfo(name, date_time=(2026, 1, 28, 9, 0, 0)), blob)
    register(client, cid, ("li.zip", out.getvalue()))
    track_all(client, cid)
    count, _, edges, dots = _state(client, cid)
    assert (count, edges, dots) == (1, [(ZHANG, LI, 1)], 0)


# Medium 4: spellings join only when their separators agree -----------------

def test_spellings_split_at_different_places_stay_two_accounts(client, make_case):
    """SYN-A1-23 (甲) and SYN-A12-3 (乙): on b57bdd9 one node SYNA123."""
    cid = _case(client, make_case, _csv("zhang.csv", f"2026-01-02 10:00:00,{ZHANG},张三,SYN-A1-23,甲,借,7.00,993.00",
                                        f"2026-01-03 10:00:00,{ZHANG},张三,SYN-A12-3,乙,借,9.00,984.00"))
    assert _state(client, cid)[2] == [(ZHANG, "SYN-A1-23", 1), (ZHANG, "SYN-A12-3", 1)]


@pytest.mark.parametrize("own", ["6222 0000 1111 22", "6222-0000-1111-2-2"])
def test_a_whole_number_is_one_account_wherever_it_is_split(client, make_case, own):
    """Eight digits or more that agree are one account (maintainer rule, 2026-12-03); the payment is still asked about."""
    cid = _case(client, make_case,
                ("zhang.csv", (SER_HEAD + f"2026-01-02 10:00:00,{ZHANG},张三,6222-0000-1111-22,李四,借,100.00,900.00,SYN-X1\n").encode()),
                ("li.csv", (SER_HEAD + f"2026-01-02 10:00:30,{own},李四,{ZHANG},张三,贷,100.00,600.00,SYN-X1\n").encode()))
    confirm_payment(client, cid, ZHANG, "62220000111122")
    count, _, edges, dots = _state(client, cid)
    assert (count, len(edges), dots) == (1, 1, 0)


def test_a_number_under_two_names_is_one_account_and_the_payment_a_dot(client, make_case):
    """6222 0000 3333 4444 written for 王五 and Li Si's own ledger 6222000033334444: one account (maintainer
    rule, 2026-12-03); the names leave the payment to be asked about."""
    li = "6222000033334444"
    cid = _case(client, make_case, _csv("zhang.csv", f"2026-01-02 10:00:00,{ZHANG},张三,6222 0000 3333 4444,王五,借,100.00,900.00"),
                _csv("li.csv", f"2026-01-02 10:00:30,{li},李四,{ZHANG},张三,贷,100.00,600.00"))
    count, _, edges, dots = _state(client, cid)
    assert (count, edges, dots) == (2, [(ZHANG, li, 2)], 1)


# Medium 5: an exact workbook number is a full number -----------------------

def _workbook(*rows):
    from openpyxl import Workbook
    book = Workbook()
    book.active.append(HEAD.strip().split(","))
    for row in rows:
        book.active.append(list(row))
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    return ("zhang.xlsx", stream.getvalue())


def test_exact_sixteen_digit_workbook_numbers_are_full_numbers(client, make_case):
    """Two cards of one name written as exact 16-digit numbers: two nodes. On b57bdd9 both became
    6.22200003333444E+15 and one node."""
    cid = _case(client, make_case, _workbook(("2026-01-02 10:00:00", ZHANG, "张三", 6222000033334444, "李四", "借", "7.00", "993.00"),
                                             ("2026-01-03 10:00:00", ZHANG, "张三", 6222000033334445, "李四", "借", "9.00", "984.00")))
    assert _state(client, cid)[2] == [(ZHANG, "6222000033334444", 1), (ZHANG, "6222000033334445", 1)]


@pytest.mark.parametrize("number,read", [(6222000033334440, "6.22200003333444E+15"),
                                         (9007199254740993, "9.00719925474099E+15"),
                                         (123456789012345, "123456789012345")])
def test_a_workbook_number_ending_in_zero_or_beyond_float_precision_is_partial(client, make_case, number, read):
    cid = _case(client, make_case, _workbook(("2026-01-02 10:00:00", ZHANG, "张三", number, "李四", "借", "7.00", "993.00")))
    [item] = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    assert item["raw_payee_account"] == read


# Low a: a partial number's own node does not depend on its container -------

def test_a_partial_numbers_node_is_the_same_in_any_container(client, make_case):
    book = _csv("zhang.csv", f"2026-01-02 10:00:00,{ZHANG},张三,6.22202E+15,李四,借,100.00,900.00")
    plain = _case(client, make_case, book, title="Synthetic partial plain")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(zipfile.ZipInfo("nested/zhang.csv", date_time=(2026, 1, 28, 9, 0, 0)), book[1])
    zipped = _case(client, make_case, ("books.zip", out.getvalue()), title="Synthetic partial zipped")
    assert _state(client, plain)[2] == _state(client, zipped)[2]
    [(_, node, _)] = _state(client, plain)[2]
    assert node.startswith("6.22202E+15·李四·") and "zhang.csv" not in node


# Low 3: the long-number reading is versioned with the session and the source ---

def test_a_ready_session_from_before_the_long_number_reading_needs_a_new_preview(client, database, make_case):
    """A workbook whose 16-digit card is a number: the session prepared before this reading held the row
    (unsafe_account_number); committing it now would book a row its preview never showed. 409 and a new
    preview, which then commits and records the reading with the source."""
    import json
    from app import long_number_reading
    from test_automatic_table_import import preview
    from test_feedback_import_api import complete
    cid = make_case("Synthetic former long number session")
    name, blob = _workbook(("2026-01-02 10:00:00", ZHANG, "张三", 6222000033334440, "李四", "借", "7.00", "993.00"))
    view = preview(client, cid, blob, name)
    stored = json.loads(database.q("select request_json from import_sessions where import_id=?",
                                   [view["import_id"]])[0]["request_json"])
    assert stored["_readings"].pop(long_number_reading.RECEIPT_KEY) == long_number_reading.VERSION
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), view["import_id"]])
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", long_number_reading.REPREVIEW, True), job
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0
    view = preview(client, cid, blob, name)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["readings"][long_number_reading.RECEIPT_KEY] == long_number_reading.POLICY, job
    [source] = database.q("select readings_json from import_sources where case_id=? and source_id=?", [cid, view["import_id"]])
    assert json.loads(source["readings_json"])[long_number_reading.RECEIPT_KEY] == long_number_reading.POLICY
    archive = client.get(f"/api/cases/{cid}/export").content
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", archive)})
    assert restored.status_code == 200, restored.text


def _former(database, view, *names):
    """The ready session as a build before these readings (importer.SOURCE_READINGS names) saved it."""
    import json
    stored = json.loads(database.q("select request_json from import_sessions where import_id=?",
                                   [view["import_id"]])[0]["request_json"])
    for name in names:
        stored["_readings"].pop(name)
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), view["import_id"]])


def test_a_workbook_without_long_numbers_records_the_reading_and_a_former_one_commits(client, database, make_case):
    """Review of 6561ebd (low 1): as the structure reading does, every workbook source of a session prepared
    under the reading records it, whether or not a long number was met; a former session the reading leaves
    alike commits. Since T2 (review of 6a27b30, medium 5) a source records the readings its commit's parse
    actually read it by, so that commit records the reading too: it read the rows alike."""
    from app import long_number_reading
    from test_automatic_table_import import preview
    from test_feedback_import_api import complete
    name, blob = _workbook(("2026-01-02 10:00:00", ZHANG, "张三", "6222000033334444", "李四", "借", "7.00", "993.00"))
    cid = make_case("Synthetic workbook short numbers")
    job = complete(client, cid, preview(client, cid, blob, name))
    assert job["stage"] == "done" and job["result"]["readings"][long_number_reading.RECEIPT_KEY] == long_number_reading.POLICY, job
    cid = make_case("Synthetic former session short numbers")
    view = preview(client, cid, blob, name)
    _former(database, view, long_number_reading.RECEIPT_KEY)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["readings"][long_number_reading.RECEIPT_KEY] == long_number_reading.POLICY, job


def test_a_csv_records_no_long_number_reading(client, make_case):
    from app import long_number_reading
    from test_automatic_table_import import preview
    from test_feedback_import_api import complete
    cid = make_case("Synthetic csv no long numbers")
    name, blob = _csv("zhang.csv", f"2026-01-02 10:00:00,{ZHANG},张三,{CARD},李四,借,100.00,900.00")
    job = complete(client, cid, preview(client, cid, blob, name))
    assert job["stage"] == "done" and long_number_reading.RECEIPT_KEY not in (job["result"].get("readings") or {}), job


def test_a_directory_carries_the_long_number_reading(client, database, make_case):
    """Review of 6561ebd (medium): the workbook as a member of an uploaded directory. A former session is
    refused as a single upload is; a new one records the reading with the source. On 6561ebd the directory
    plan never heard of the reading: the former session booked the row, the source recorded nothing."""
    from app import long_number_reading
    from test_folder_evidence import complete, preview
    name, blob = _workbook(("2026-01-02 10:00:00", ZHANG, "张三", 6222000033334440, "李四", "借", "7.00", "993.00"))
    members = [("books/" + name, blob)]
    cid = make_case("Synthetic directory long number")
    view = preview(client, cid, members, scope_bank=None)
    _former(database, view, long_number_reading.RECEIPT_KEY)
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", long_number_reading.REPREVIEW), job
    view = preview(client, cid, members, scope_bank=None)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["readings"][long_number_reading.RECEIPT_KEY] == long_number_reading.POLICY, job


def test_two_readings_that_changed_a_former_session_are_named_together(client, database, make_case):
    """Review of 6561ebd (low 2): a workbook with a printed-time footer and a long number. A former session
    changed by both readings is refused once, naming both."""
    from app import long_number_reading, table_structure_reading
    from test_automatic_table_import import preview
    from test_feedback_import_api import complete
    name, blob = _workbook(("2026-01-02 10:00:00", ZHANG, "张三", 6222000033334440, "李四", "借", "7.00", "993.00"),
                           ("打印时间：2026-01-31 10:00:00",))
    cid = make_case("Synthetic two readings")
    view = preview(client, cid, blob, name)
    _former(database, view, long_number_reading.RECEIPT_KEY, table_structure_reading.RECEIPT_KEY)
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", "reading_repreview"), job
    assert "表格结构读法" in job["error"] and long_number_reading.LABEL in job["error"], job


# Ruling of 2026-12-04 on reversals: a reversal never folds with the other ledger by time alone ----------

REV_HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号,交易类型,摘要\n"


def _reversal_books(original):
    """A pays B 20.00 at 08:00:09. B's ledger pays 20.00 at 08:00:05 (SYN-B0) and books 20.00 from A at
    08:00:15 typed 转账冲正. ``original``: "named", SYN-B0 paid A and the summary names it; "unnamed", it paid A;
    "absent", it paid C and B writes no balance, so nothing in the table is what the reversal took back. (With balances
    that return exactly it is, whatever party is named: ruling of 2026-12-27, test_same_pair_reversal_marks.)"""
    a = ("a.csv", (REV_HEAD + "2041-03-02 08:00:09,SYN-A-0001,甲,SYN-B-0002,乙,借,20.00,100.00,SYN-A1,转账,\n").encode())
    note = "冲正原交易流水号：SYN-B0" if original == "named" else ""
    paid = "SYN-C-0003,丙" if original == "absent" else "SYN-A-0001,甲"
    b = ("b.csv", (REV_HEAD + f"2041-03-02 08:00:05,SYN-B-0002,乙,{paid},借,20.00,80.00,SYN-B0,转账,\n"
                   f"2041-03-02 08:00:15,SYN-B-0002,乙,SYN-A-0001,甲,贷,20.00,100.00,SYN-B1,转账冲正,{note}\n").encode())
    if original == "absent":
        b = b[0], b[1].replace(b",80.00,", b",,").replace(b",100.00,", b",,")
    return a, b


@pytest.mark.parametrize("original,expected", [
    # The reversal's original is B's own SYN-B0: S0 proves the pair (F69 reversal_pair) and books neither
    # record, so neither is a candidate. A's payment has no other record of B within 120 seconds or 3 days:
    # one payment of its own, no dot. 1 record counted, 20.00 (before S0: both of B's records counted, 60.00).
    ("named", (1, [("CNY", "20.00")], 0)),
    # 转账冲正 says it is a reversal, and SYN-B0 is the one payment to A before it (maintainer, 2026-12-24).
    ("unnamed", (1, [("CNY", "20.00")], 0)),
    # No original in the table: the reversal and A's payment, 6 seconds apart, wait with a dot instead of folding.
    ("absent", (3, [("CNY", "60.00")], 1)),
])
def test_a_reversal_never_folds_with_the_other_ledger(client, make_case, original, expected):
    """Accounts written directly (no card, no F34): on 5b449de the 120-second rule folded A's payment with
    B's 转账冲正 receipt: 2 payments, 40.00, no dot."""
    a, b = _reversal_books(original)
    cid = make_case(f"Synthetic reversal {original}")
    register(client, cid, a)
    upload = register(client, cid, b)
    track_all(client, cid)
    count, totals, _, dots = _state(client, cid)
    assert (count, totals, dots) == expected
    # Withdrawn and added again, and carried by a package: the same.
    assert withdraw(client, cid, upload) == 200
    register(client, cid, b)
    track_all(client, cid)
    count, totals, _, dots = _state(client, cid)
    assert (count, totals, dots) == expected
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    restored_id = restored.json()["case_id"]
    track_all(client, restored_id)
    count, totals, _, dots = _state(client, restored_id)
    assert (count, totals, dots) == expected


def test_a_same_answer_folds_a_reversal_the_rules_left(client, make_case):
    """The reversal waiting with A's payment is the user's to judge: "same" folds them."""
    a, b = _reversal_books("absent")
    cid = _case(client, make_case, a, b, title="Synthetic reversal answered")
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert _answer(client, cid, "same", group).status_code == 200
    count, totals, _, dots = _state(client, cid)
    assert (count, totals, dots) == (2, [("CNY", "40.00")], 0)


# Ruling of 2026-12-04: bank serial evidence, and the same scenes written with accounts ----------------

SER_HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"


def _serial_books(receipts, payer_serial="SYN-A1", *, reference=None):
    """A pays B 20.00 at 08:00:09 (serial ``payer_serial``); B books the receipts ``(second, serial)``."""
    head, proof = SER_HEAD, ""
    if reference:
        head = SER_HEAD.rstrip("\n") + ",参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号\n"
        proof = f",SYN-ISSUER,SYN-CLEAR,SYN-PAY,{reference}"
    a = ("a.csv", (head + f"2041-03-02 08:00:09,SYN-A-0001,甲,SYN-B-0002,乙,借,20.00,100.00,{payer_serial}{proof}\n").encode())
    rows = "".join(f"2041-03-02 08:{second // 60:02d}:{second % 60:02d},SYN-B-0002,乙,SYN-A-0001,甲,贷,20.00,{100 + 20 * n}.00,{serial}{proof}\n"
                   for n, (second, serial) in enumerate(receipts, 1))
    return a, ("b.csv", (head + rows).encode())


@pytest.mark.parametrize("receipts,reference,expected", [
    # The late-card scene: a receipt 6 s after, another 131 s after (beyond 120 s): no shared serial or enclosing balances.
    ([(15, "SYN-B1"), (140, "SYN-B3")], None, (3, 1)),
    # The mixed-column scene: receipts 6 s and 10 s after: one payment against two receipts in one window,
    # so the rule folds neither (P0-M, v19; through v18 the nearer one folded): a dot.
    ([(15, "SYN-B1"), (19, "SYN-B3")], None, (3, 1)),
    # The rival scene: the receipt at 08:00:09 and one at 08:00:55 writing A's serial: two receipts against
    # one payment in the window, no fold, a dot (v19; through v18 the serial named rows 2 and 3 against time).
    ([(9, "SYN-B1"), (55, "SYN-A1")], None, (3, 1)),
    # One receipt, but no shared serial or enclosing balances.
    ([(9, "SYN-B1")], None, (2, 1)),
    # Same local serial with and without an independent clearing reference.
    ([(9, "SYN-A1")], None, (2, 1)),
    ([(9, "SYN-A1")], "SYN-ORDER-982", (1, 0)),
    # The serial names the receipt time chose, yet a second receipt stands in the window: no fold, a dot
    # (v19; through v18 it folded with the serial in its basis).
    ([(9, "SYN-A1"), (55, "SYN-B2")], None, (3, 1)),
])
def test_two_ledgers_written_with_accounts_meet_by_time_and_serial(client, make_case, receipts, reference, expected):
    """The bank32 scenes of the trial comparison, written with accounts (no card, no F34), through
    withdrawal, adding again and a package."""
    from app import mirror_pairs
    a, b = _serial_books(receipts, reference=reference)
    cid = make_case(f"Synthetic serials {receipts}")
    register(client, cid, a)
    upload = register(client, cid, b)
    track_all(client, cid)

    def state(case):
        count, totals, _, dots = _state(client, case)
        assert totals == [("CNY", f"{20 * expected[0]}.00")]
        graph = client.get("/api/graph", params={"case_id": case}).json()
        conflicts = [group["facts"].get("serial_conflict") for group in graph["mirror_pending"]]
        return count, dots, conflicts

    count, dots, conflicts = state(cid)
    assert (count, dots) == expected
    # The window's unequal counts hold the records back before any serial is compared (P0-M, v19).
    assert conflicts == [None] * dots
    ids = [int(item["id"]) for item in client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]]
    folds = mirror_pairs.rule_groups(cid, ids)
    assert [group["facts"]["rule"] for group in folds] == (["120s"] if not dots else [])
    if reference:
        assert folds[0]["facts"]["same_serial"] is True
        assert "参考号相同" in mirror_pairs.rule_pairs(cid, ids)[ids[0]]["statement"]
    assert withdraw(client, cid, upload) == 200
    register(client, cid, b)
    track_all(client, cid)
    assert state(cid) == (count, dots, conflicts)
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    track_all(client, restored.json()["case_id"])
    assert state(restored.json()["case_id"]) == (count, dots, conflicts)


def test_placeholder_serials_are_no_evidence(client, make_case):
    """A serial of one repeated character (0000) or a blank substitute names nothing. Two
    payments against two receipts in one window leave all four waiting."""
    a, b = _serial_books([(9, "0000"), (55, "0000")], payer_serial="0000")
    a = (a[0], a[1] + "2041-03-02 08:00:55,SYN-A-0001,甲,SYN-B-0002,乙,借,20.00,80.00,0000\n".encode())
    cid = _case(client, make_case, a, b, title="Synthetic placeholder serials")
    count, totals, _, dots = _state(client, cid)
    assert (count, totals, dots) == (4, [("CNY", "80.00")], 1)


def test_a_serial_outside_the_rules_window_is_no_evidence(client, make_case):
    """Review of daa92cb: weekly transfers of 100 numbered by row. A's 1 January payment is 12, B's 8 January
    receipt is also 12. The 120-second rule chose 1 January with 1 January (0 s): the 12 a week later lies
    outside that rule's window, no evidence. Two payments, 200, no dot (daa92cb: 4 records, 400, a dot).
    v20: a serial written once on each side names one transfer; here it names records a week apart, against
    the time of both windows: neither window is proven, 4 records, 400, waiting (as daa92cb)."""
    a = ("a.csv", (SER_HEAD + "2041-01-01 10:00:00,SYN-A-0001,甲,SYN-B-0002,乙,借,100.00,900.00,SYN-WEEK-0012\n"
                   "2041-01-08 10:00:00,SYN-A-0001,甲,SYN-B-0002,乙,借,100.00,800.00,SYN-WEEK-0013\n").encode())
    b = ("b.csv", (SER_HEAD + "2041-01-01 10:00:00,SYN-B-0002,乙,SYN-A-0001,甲,贷,100.00,100.00,SYN-WEEK-0027\n"
                   "2041-01-08 10:00:00,SYN-B-0002,乙,SYN-A-0001,甲,贷,100.00,200.00,SYN-WEEK-0012\n").encode())
    cid = _case(client, make_case, a, b, title="Synthetic weekly serials")
    count, totals, _, dots = _state(client, cid)
    assert (count, totals) == (4, [("CNY", "400.00")]) and dots >= 1


def test_a_short_all_digit_serial_is_no_evidence_against_a_pair(client, make_case):
    """Inside the 120-second window, B's 08:00:55 receipt shares A's row counter 12: a short all-digit serial
    cannot identify the receipt. Both payments could meet either receipt."""
    a, b = _serial_books([(9, "27"), (55, "12")], payer_serial="12")
    a = (a[0], a[1] + "2041-03-02 08:00:55,SYN-A-0001,甲,SYN-B-0002,乙,借,20.00,80.00,13\n".encode())
    cid = _case(client, make_case, a, b, title="Synthetic short serials")
    count, totals, _, dots = _state(client, cid)
    assert (count, totals, dots) == (4, [("CNY", "80.00")], 1)


def test_two_against_two_where_time_and_serial_disagree_wait(client, make_case):
    """Ruling of 2026-12-04 at equal counts (P0-M keeps them): A pays at 08:00:09 (SYN-A1) and 08:00:55
    (SYN-A2); B's receipt at 08:00:09 writes SYN-A2 and the one at 08:00:55 writes SYN-A1. Time pairs each
    with its own second, each serial names the other receipt: no fold, the records wait, the group names the
    nearest and the same-serial rows."""
    a = ("a.csv", (SER_HEAD + "2041-03-02 08:00:09,SYN-A-0001,甲,SYN-B-0002,乙,借,20.00,100.00,SYN-A1\n"
                   "2041-03-02 08:00:55,SYN-A-0001,甲,SYN-B-0002,乙,借,20.00,80.00,SYN-A2\n").encode())
    b = ("b.csv", (SER_HEAD + "2041-03-02 08:00:09,SYN-B-0002,乙,SYN-A-0001,甲,贷,20.00,120.00,SYN-A2\n"
                   "2041-03-02 08:00:55,SYN-B-0002,乙,SYN-A-0001,甲,贷,20.00,140.00,SYN-A1\n").encode())
    cid = _case(client, make_case, a, b, title="Synthetic crossed serials")
    count, _, _, dots = _state(client, cid)
    assert (count, dots) == (4, 1)
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert len(group["member_ids"]) == 4  # v20: the serials cross both ledgers' time order (number_against_order)


def test_each_waiting_group_names_the_first_of_its_serial_notes(database, monkeypatch):
    """Read once for all groups: which note a group names depends neither on their order nor on their number."""
    from app import mirror_pairs

    rng = random.Random(7)
    monkeypatch.setattr(mirror_pairs, "_pair_sources", lambda case_id, ids: {n: {"source_row": n * 10} for n in ids})
    for _ in range(200):
        ids = list(range(1, 40))
        groups = [{"members": rng.sample(ids, rng.randint(2, 9)), "facts": {}, "score": rng.choice((5, 40))} for _ in range(12)]
        notes = {}
        for _ in range(rng.randint(1, 60)):
            row, other, same = ({"id": n} for n in rng.sample(ids, 3))
            notes[frozenset((row["id"], other["id"]))] = (row, other, same)
        expected = []
        for group in groups:
            members = set(group["members"])
            own = [notes[pair] for pair in sorted(notes, key=sorted) if pair <= members and notes[pair][2]["id"] in members]
            expected.append(({"serial_conflict": {"nearest_row": own[0][1]["id"] * 10, "same_serial_row": own[0][2]["id"] * 10}},
                             min(group["score"], 15)) if own else ({}, group["score"]))
        mirror_pairs._note_serials(1, groups, SimpleNamespace(notes=notes))
        assert [(group["facts"], group["score"]) for group in groups] == expected
