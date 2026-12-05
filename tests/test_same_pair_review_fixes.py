"""Review of b57bdd9 (S2b): the three-day rule, answered card readings, spellings and long numbers.

Each case is worked by hand from synthetic rows; the comment on each test states what b57bdd9 did.
"""
import io
import zipfile

import pytest

from test_card_account_alias import _answer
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
    assert database.q_raw("select policy from mirror_state where case_id=?", [cid])[0]["policy"] == "ledger-mirror-pairs-v17"


def test_a_pair_inside_both_coverages_folds(client, make_case):
    """The same pair with both ledgers covering 30 December to 10 January: folded, 4 payments, 113."""
    cid = _case(client, make_case,
                _csv("payer.csv", "2025-12-30 09:00:00,SYN-A-0001,甲,SYN-D-0004,丁,借,5.00,995.00",
                     "2026-01-01 10:00:00,SYN-A-0001,甲,SYN-B-0002,乙,借,100.00,895.00",
                     "2026-01-10 10:00:00,SYN-A-0001,甲,SYN-D-0004,丁,借,1.00,894.00"),
                _csv("payee.csv", "2025-12-31 15:00:00,SYN-B-0002,乙,SYN-E-0005,戊,贷,1.00,501.00",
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


@pytest.mark.parametrize("own,expected", [
    # The same places: one account, one payment.
    ("6222 0000 1111 22", (1, 1, 0)),
    # 6222-0000-1111-2-2 against 6222-0000-1111-22: maybe one, a dot (on b57bdd9 merged, one payment).
    ("6222-0000-1111-22", (2, 2, 1)),
])
def test_a_spelling_joins_only_a_spelling_split_at_the_same_places(client, make_case, own, expected):
    paid = "6222-0000-1111-2-2" if own == "6222-0000-1111-22" else "6222-0000-1111-22"
    cid = _case(client, make_case, _csv("zhang.csv", f"2026-01-02 10:00:00,{ZHANG},张三,{paid},李四,借,100.00,900.00"),
                _csv("li.csv", f"2026-01-02 10:00:30,{own},李四,{ZHANG},张三,贷,100.00,600.00"))
    count, _, edges, dots = _state(client, cid)
    assert (count, len(edges), dots) == expected


def test_spellings_under_conflicting_names_stay_apart_with_a_dot(client, make_case):
    """6222 0000 3333 4444 written for 王五 and Li Si's own ledger 6222000033334444: maybe one, a dot."""
    li = "6222000033334444"
    cid = _case(client, make_case, _csv("zhang.csv", f"2026-01-02 10:00:00,{ZHANG},张三,6222 0000 3333 4444,王五,借,100.00,900.00"),
                _csv("li.csv", f"2026-01-02 10:00:30,{li},李四,{ZHANG},张三,贷,100.00,600.00"))
    count, _, edges, dots = _state(client, cid)
    assert (count, edges, dots) == (2, [(ZHANG, "6222 0000 3333 4444", 1), (ZHANG, li, 1)], 1)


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
    assert stored.pop(long_number_reading.SESSION_KEY) == long_number_reading.VERSION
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


def _former(database, view, *keys):
    """The ready session as a build before these readings saved it."""
    import json
    stored = json.loads(database.q("select request_json from import_sessions where import_id=?",
                                   [view["import_id"]])[0]["request_json"])
    for key in keys:
        stored.pop(key)
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), view["import_id"]])


def test_a_workbook_without_long_numbers_records_the_reading_and_a_former_one_commits(client, database, make_case):
    """Review of 6561ebd (low 1): as the structure reading does, every workbook source of a session prepared
    under the reading records it, whether or not a long number was met; a former session the reading leaves
    alike commits, recording nothing."""
    from app import long_number_reading
    from test_automatic_table_import import preview
    from test_feedback_import_api import complete
    name, blob = _workbook(("2026-01-02 10:00:00", ZHANG, "张三", "6222000033334444", "李四", "借", "7.00", "993.00"))
    cid = make_case("Synthetic workbook short numbers")
    job = complete(client, cid, preview(client, cid, blob, name))
    assert job["stage"] == "done" and job["result"]["readings"][long_number_reading.RECEIPT_KEY] == long_number_reading.POLICY, job
    cid = make_case("Synthetic former session short numbers")
    view = preview(client, cid, blob, name)
    _former(database, view, long_number_reading.SESSION_KEY)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and long_number_reading.RECEIPT_KEY not in (job["result"].get("readings") or {}), job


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
    _former(database, view, long_number_reading.SESSION_KEY)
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
    _former(database, view, long_number_reading.SESSION_KEY, table_structure_reading.SESSION_KEY)
    job = complete(client, cid, view)
    from app import session_readings
    assert (job["stage"], job["error_code"]) == ("error", session_readings.REPREVIEW), job
    assert "表头、表尾" in job["error"] and "超过 15 位" in job["error"], job


# Ruling of 2026-12-04 on reversals: a reversal never folds with the other ledger by rule ----------

REV_HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号,交易类型,摘要\n"


def _reversal_books(with_original):
    """A pays B 20.00 at 08:00:09. B's ledger pays A 20.00 at 08:00:05 (SYN-B0) and books 20.00 from A at
    08:00:15 typed 转账冲正, the reversal of SYN-B0 when ``with_original`` says so in its summary."""
    a = ("a.csv", (REV_HEAD + "2041-03-02 08:00:09,SYN-A-0001,甲,SYN-B-0002,乙,借,20.00,100.00,SYN-A1,转账,\n").encode())
    note = "冲正原交易流水号：SYN-B0" if with_original else ""
    b = ("b.csv", (REV_HEAD + "2041-03-02 08:00:05,SYN-B-0002,乙,SYN-A-0001,甲,借,20.00,80.00,SYN-B0,转账,\n"
                   f"2041-03-02 08:00:15,SYN-B-0002,乙,SYN-A-0001,甲,贷,20.00,100.00,SYN-B1,转账冲正,{note}\n").encode())
    return a, b


@pytest.mark.parametrize("with_original,expected", [
    # The reversal's original is B's own SYN-B0: it is that original's reversal, no candidate. A's payment has
    # no other record of B within 120 seconds or 3 days: one payment of its own, no dot. 3 records, 3 counted.
    (True, (3, [("CNY", "60.00")], 0)),
    # No original named: the reversal and A's payment, 6 seconds apart, wait with a dot instead of folding.
    (False, (3, [("CNY", "60.00")], 1)),
])
def test_a_reversal_never_folds_with_the_other_ledger(client, make_case, with_original, expected):
    """Accounts written directly (no card, no F34): on 5b449de the 120-second rule folded A's payment with
    B's 转账冲正 receipt: 2 payments, 40.00, no dot."""
    a, b = _reversal_books(with_original)
    cid = make_case(f"Synthetic reversal {with_original}")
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
    a, b = _reversal_books(False)
    cid = _case(client, make_case, a, b, title="Synthetic reversal answered")
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert _answer(client, cid, "same", group).status_code == 200
    count, totals, _, dots = _state(client, cid)
    assert (count, totals, dots) == (2, [("CNY", "40.00")], 0)


# Ruling of 2026-12-04: bank serial evidence, and the same scenes written with accounts ----------------

SER_HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号\n"


def _serial_books(receipts, payer_serial="SYN-A1"):
    """A pays B 20.00 at 08:00:09 (serial ``payer_serial``); B books the receipts ``(second, serial)``."""
    a = ("a.csv", (SER_HEAD + f"2041-03-02 08:00:09,SYN-A-0001,甲,SYN-B-0002,乙,借,20.00,100.00,{payer_serial}\n").encode())
    rows = "".join(f"2041-03-02 08:{second // 60:02d}:{second % 60:02d},SYN-B-0002,乙,SYN-A-0001,甲,贷,20.00,{100 + 20 * n}.00,{serial}\n"
                   for n, (second, serial) in enumerate(receipts, 1))
    return a, ("b.csv", (SER_HEAD + rows).encode())


@pytest.mark.parametrize("receipts,expected", [
    # The late-card scene: a receipt 6 s after, another 131 s after (beyond 120 s): the near one folds.
    ([(15, "SYN-B1"), (140, "SYN-B3")], (2, 0)),
    # The mixed-column scene: receipts 6 s and 10 s after: the nearer one is the unique best and folds.
    ([(15, "SYN-B1"), (19, "SYN-B3")], (2, 0)),
    # The rival scene: the receipt at 08:00:09 and one at 08:00:55 writing A's serial. Time names the first,
    # the serial the second: no fold, a dot naming rows 2 and 3 of B's ledger.
    ([(9, "SYN-B1"), (55, "SYN-A1")], (3, 1)),
    # Without the rival: fold.
    ([(9, "SYN-B1")], (1, 0)),
    # The serial names the receipt time chose: fold, the serial in its basis.
    ([(9, "SYN-A1"), (55, "SYN-B2")], (2, 0)),
])
def test_two_ledgers_written_with_accounts_meet_by_time_and_serial(client, make_case, receipts, expected):
    """The bank32 scenes of the trial comparison, written with accounts (no card, no F34), through
    withdrawal, adding again and a package."""
    from app import mirror_pairs
    a, b = _serial_books(receipts)
    cid = make_case(f"Synthetic serials {receipts}")
    register(client, cid, a)
    upload = register(client, cid, b)
    track_all(client, cid)

    def state(case):
        count, _, _, dots = _state(client, case)
        graph = client.get("/api/graph", params={"case_id": case}).json()
        conflicts = [group["facts"].get("serial_conflict") for group in graph["mirror_pending"]]
        return count, dots, conflicts

    count, dots, conflicts = state(cid)
    assert (count, dots) == expected
    if dots:
        assert conflicts == [{"nearest_row": 2, "same_serial_row": 3}]
    ids = [int(item["id"]) for item in client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]]
    folds = mirror_pairs.rule_groups(cid, ids)
    assert [group["facts"]["rule"] for group in folds] == (["120s"] if not dots else [])
    if receipts[0] == (9, "SYN-A1"):
        assert folds[0]["facts"]["same_serial"] is True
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
    """A serial of one repeated character (0000) or a blank substitute names nothing: time decides."""
    a, b = _serial_books([(9, "0000"), (55, "0000")], payer_serial="0000")
    cid = _case(client, make_case, a, b, title="Synthetic placeholder serials")
    count, _, _, dots = _state(client, cid)
    assert (count, dots) == (2, 0)


# The reading gate compares every reading, then all of them together ---------------------------------

def test_the_reading_gate_compares_each_reading_and_all_together(monkeypatch):
    """Review of the reading gate (2026-12-04): each reading off on its own, then all off together (the
    preview the session saw), every comparison made before the answer is chosen."""
    from app import session_readings
    from app.services import imports
    from app.services.cases import ServiceError
    first, second = session_readings.REGISTRY[:2]
    outcomes = {(): "now", (first.name,): "now", (second.name,): "now", (first.name, second.name): "former"}
    seen = []
    monkeypatch.setattr(imports, "_reading_outcome", lambda parsed: parsed)
    monkeypatch.setattr(imports, "_close_staging", lambda parsed: None)

    def former(off):
        key = tuple(sorted(reading.name for reading in off))
        seen.append(key)
        return outcomes[key]

    # Neither alone changes the rows, both together do: one answer naming all of them.
    with pytest.raises(ServiceError) as refused:
        imports._refuse_changed_readings("now", [first, second], former, lambda: None)
    assert refused.value.code == session_readings.REPREVIEW and len(seen) == 3
    # One alone changes them: its own answer, after every single comparison was made.
    outcomes[(second.name,)] = "other"
    seen.clear()
    with pytest.raises(ServiceError) as refused:
        imports._refuse_changed_readings("now", [first, second], former, lambda: None)
    assert refused.value.code == second.repreview and seen == [(first.name,), (second.name,)]
    # Both alone: one answer naming all.
    outcomes[(first.name,)] = "other"
    with pytest.raises(ServiceError) as refused:
        imports._refuse_changed_readings("now", [first, second], former, lambda: None)
    assert refused.value.code == session_readings.REPREVIEW
    # None changes them: the session commits.
    outcomes.update({(first.name,): "now", (second.name,): "now", (first.name, second.name): "now"})
    imports._refuse_changed_readings("now", [first, second], former, lambda: None)
    assert set(session_readings.MESSAGE.split("（")[1].split("）")[0].split("；")) == {
        reading.label for reading in session_readings.REGISTRY}


def test_the_rules_read_s0_reversal_marks_when_present(client, make_case, monkeypatch):
    """The interface S0 provides (table_amount_sign.reversal_marks): a proven reversal is no candidate (A's
    payment stands alone, no dot); a possibly reversed record waits with a dot. Faked here until S0 lands."""
    import json
    import sys
    import types
    a = ("a.csv", (REV_HEAD + "2041-03-02 08:00:09,SYN-A-0001,甲,SYN-B-0002,乙,借,20.00,100.00,SYN-A1,转账,\n").encode())
    b = ("b.csv", (REV_HEAD + "2041-03-02 08:00:15,SYN-B-0002,乙,SYN-A-0001,甲,贷,20.00,100.00,SYN-B1,转账,\n").encode())
    for role, proven, expected in (("reversal", True, (2, [("CNY", "40.00")], 0)),
                                   ("possibly_reversed", False, (2, [("CNY", "40.00")], 1))):
        fake = types.ModuleType("app.table_amount_sign")
        fake.reversal_marks = lambda details, role=role, proven=proven: (
            (role, None, proven) if details.get("reversal_role") else (None, None, False))
        monkeypatch.setitem(sys.modules, "app.table_amount_sign", fake)
        cid = make_case(f"Synthetic marks {role}")
        register(client, cid, a)
        register(client, cid, b)
        from app import db, mirror_pairs
        flow = db.q_raw("select id from flows where case_id=? and self_account='SYN-B-0002'", [cid])[0]["id"]
        db.x("""update import_records set details_json=json_merge_patch(details_json, ?) where case_id=? and
                (source_id,record_no) in (select source_id,source_row from flow_sources where case_id=? and flow_id=?)""",
             [json.dumps({"reversal_role": role}), cid, cid, flow])
        with db.transaction():
            mirror_pairs.rebuild(cid)
        track_all(client, cid)
        count, totals, _, dots = _state(client, cid)
        assert (count, totals, dots) == expected, role


def test_a_serial_outside_the_rules_window_is_no_evidence(client, make_case):
    """Review of daa92cb: weekly transfers of 100 numbered by row. A's 1 January payment is 12, B's 8 January
    receipt is also 12. The 120-second rule chose 1 January with 1 January (0 s): the 12 a week later lies
    outside that rule's window, no evidence. Two payments, 200, no dot (daa92cb: 4 records, 400, a dot)."""
    a = ("a.csv", (SER_HEAD + "2041-01-01 10:00:00,SYN-A-0001,甲,SYN-B-0002,乙,借,100.00,900.00,SYN-WEEK-0012\n"
                   "2041-01-08 10:00:00,SYN-A-0001,甲,SYN-B-0002,乙,借,100.00,800.00,SYN-WEEK-0013\n").encode())
    b = ("b.csv", (SER_HEAD + "2041-01-01 10:00:00,SYN-B-0002,乙,SYN-A-0001,甲,贷,100.00,100.00,SYN-WEEK-0027\n"
                   "2041-01-08 10:00:00,SYN-B-0002,乙,SYN-A-0001,甲,贷,100.00,200.00,SYN-WEEK-0012\n").encode())
    cid = _case(client, make_case, a, b, title="Synthetic weekly serials")
    count, totals, _, dots = _state(client, cid)
    assert (count, totals, dots) == (2, [("CNY", "200.00")], 0)


def test_a_short_all_digit_serial_is_no_evidence_against_a_pair(client, make_case):
    """Inside the 120-second window, B's 08:00:55 receipt shares A's row counter 12: a short all-digit serial
    is no evidence against time, which pairs 08:00:09 with 08:00:09."""
    a, b = _serial_books([(9, "27"), (55, "12")], payer_serial="12")
    cid = _case(client, make_case, a, b, title="Synthetic short serials")
    count, _, _, dots = _state(client, cid)
    assert (count, dots) == (2, 0)
