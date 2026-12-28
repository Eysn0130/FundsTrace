"""A case's totals, lists and account pages say the same on both sides of the border up to which its records are
read once (case_book), and one answer never mixes two states of the case."""
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import pytest

from app import case_book
from test_context_snapshot import ledgers
from test_cross_source_support import withdraw
from test_folder_evidence import accepted


@pytest.fixture
def case(client, make_case):
    cid = make_case("SYN pages laid out")
    accepted(client, cid, ledgers(), scope_bank=None)
    return cid


def pages(client, database, case_id):
    account = quote(database.q_raw("""select payer_account account from effective_flows where case_id=? and payer_account<>''
        group by 1 order by count(*) desc,1 limit 1""", [case_id])[0]["account"], safe="")
    listed = f"/api/v1/cases/{case_id}/flows"
    asked = [f"/api/v1/cases/{case_id}/stats", f"/api/stats?case_id={case_id}", f"/api/flows?case_id={case_id}",
             listed, f"{listed}?granularity=observations", f"{listed}?account=SYN-A&sort=amount_desc&currency=CNY",
             f"{listed}?min_amount=5&page_size=2&page=2", f"/api/accounts/{account}/profile?case_id={case_id}",
             f"/api/account-registry/profile?case_id={case_id}&account={account}"]
    found = {}
    for path in asked:
        response = client.get(path)
        assert response.status_code == 200, (path, response.text)
        found[path] = response.json()
    return found


def counts(client, case_id):
    return next(item for item in client.get("/api/v1/cases?with_counts=true").json()["items"] if item["id"] == str(case_id))


def alike(client, database, case_id, monkeypatch):
    """The pages with the case at the border, laid out, and one record above it, from the views."""
    from app import account_identity
    from app.services import cases
    # Files wait to be checked until their books are compared (tests/test_ledger_identity.py): read once that has ended.
    assert account_identity.wait_idle(60)
    records = database.q_raw("select count(*) n from flows where case_id=?", [case_id])[0]["n"]
    answers = []
    for most in (records, records - 1):
        laid = []
        with monkeypatch.context() as border:
            border.setattr(case_book, "MOST_RECORDS", most)
            lay_out = case_book.lay_out

            def seen(asked, *args):
                done = lay_out(asked, *args)
                if asked == case_id:
                    laid.append(done)
                return done

            border.setattr(case_book, "lay_out", seen)
            cases._COUNTS.clear()
            answers.append((pages(client, database, case_id), counts(client, case_id)))
        assert laid and set(laid) == {most == records}
    assert answers[0] == answers[1]
    return answers[0][0]


def test_pages_say_the_same_at_the_border_after_every_change(client, database, case, monkeypatch):
    stats = f"/api/v1/cases/{case}/stats"
    seen = [alike(client, database, case, monkeypatch)[stats]]
    # An import that brings a new record and repeats another file.
    from test_event_import import csv_rows, transaction
    from app import event_resolution
    blank = {header: "" for header in event_resolution.HEADERS.values()}
    accepted(client, case, [("later.csv", csv_rows([transaction("SYN-D", **blank, **{
        "付款账号": "SYN-A", "收款账号": "SYN-D", "交易流水号": "SYN-D1", "交易金额": "41.00",
        "交易时间": "2026-01-09 09:00:00"})]))], scope_bank=None)
    seen.append(alike(client, database, case, monkeypatch)[stats])
    # The user's answer on an open pair.
    group = database.q_raw("select group_key from mirror_groups where case_id=? and verdict is null order by 1", [case])[0]["group_key"]
    members = [str(row["flow_id"]) for row in database.q_raw(
        "select flow_id from mirror_group_members where case_id=? and group_key=? order by 1", [case, group])]
    answer = client.post(f"/api/v1/cases/{case}/mirror-decisions", json={
        "group_key": group, "member_ids": members, "verdict": "same", "analysis_revision": seen[-1]["analysis_revision"]})
    assert answer.status_code == 200, answer.text
    seen.append(alike(client, database, case, monkeypatch)[stats])
    # A withdrawal.
    [last] = database.q_raw("select batch_id from import_source_operations where case_id=? order by batch_id desc limit 1", [case])
    assert withdraw(client, case, last) == 200
    seen.append(alike(client, database, case, monkeypatch)[stats])
    assert len({item["analysis_revision"] for item in seen}) == len(seen)
    assert [item["flows"] for item in seen] == [seen[0]["flows"], seen[0]["flows"] + 1, seen[1]["flows"] - 1, seen[2]["flows"] - 1]


@pytest.mark.parametrize("laid_out", [True, False])
def test_a_write_during_a_read_shows_in_no_part_of_it(client, database, case, monkeypatch, laid_out):
    from app import funds_projection
    from app.services import cases
    monkeypatch.setattr(case_book, "MOST_RECORDS", case_book.MOST_RECORDS if laid_out else 0)
    for read in (lambda: cases.stats(str(case)), lambda: cases.flows(str(case), "", "", 1, 50)):
        before, during = read(), []
        name = "summaries" if not during and "tmin" in before else "ledger_page"
        real = getattr(funds_projection, name)

        def written_between(*args, **options):
            result = real(*args, **options)
            if not during:
                during.append(True)

                def write():
                    with database.transaction():
                        database.x("delete from flows where case_id=? and id=(select max(id) from flows where case_id=?)", [case, case])
                        from app import analysis_snapshot
                        analysis_snapshot.invalidate(case)
                with ThreadPoolExecutor(1) as other:
                    other.submit(write).result(60)
            return result

        with monkeypatch.context() as patched:
            patched.setattr(funds_projection, name, written_between)
            assert read() == before
        assert during and read()["analysis_revision"] != before["analysis_revision"]


def test_pages_say_the_same_where_there_is_no_memory_to_lay_the_case_out(client, database, case, monkeypatch):
    from app.services import cases
    expected = pages(client, database, case), counts(client, case)
    keep, refused = database.snapshot_table, []

    def short(name, *args):
        if name == "effective_flows":
            refused.append(name)
            raise database.duckdb.OutOfMemoryException("synthetic")
        return keep(name, *args)

    monkeypatch.setattr(database, "snapshot_table", short)
    cases._COUNTS.clear()
    assert (pages(client, database, case), counts(client, case)) == expected
    assert refused
