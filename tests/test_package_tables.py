"""Every table of a case before its export and after the restore.

A table is carried in the package, worked out again by the restore, or left out on purpose. A table added to the
program belongs in one of the lists here: the first test fails until it stands in one. Synthetic data only."""
from collections import Counter
import datetime
import io
from pathlib import Path
import tempfile
import zipfile

import pytest

from app import account_identity, case_packages, db, duckdb_engine, mirror_pairs, source_ledger
from package_formats import resealed, without_cells
from test_card_ledger_direction import _import
from test_cross_source_support import register, withdraw
from test_feedback_parser import archive
from test_mirror_cards import A, B, CB, SHOP, _book, _holders
from test_mirror_pending_groups import export_import, pending

PAIRS = ("交易时间,付款账号,收款账号,交易金额,交易币种\n"
         f"2041-03-01 09:00:00,{A},{B},12.00,CNY\n2041-03-02 09:00:00,{B},{A},13.00,CNY\n").encode()
# Carried in meta.json or as files of the package, not as a table of it.
IN_META = {
    "account_photos": "the pictures",
    "import_materials": "numbered anew; the name that it had is kept beside", "import_material_groups": "numbered anew",
    "restored_own_cards": "listed_own_cards", "restored_without_cells": "sources_without_cells", "reversal_readbacks": "what a later reading of the original said of a reversal",
}
# Worked out again from what the package carries: the restored case holds the same.
REBUILT = {
    "account_partial_matches", "account_partials", "account_spelling_matches", "account_spellings", "assumed_currencies",
    "card_accounts", "case_reversals", "counterparty_copies", "counterparty_own_prints", "covered_payments", "event_members",
    "event_observation_cache", "flow_source_cards", "ledger_identities", "ledger_identity_pairs", "ledger_leg_folds",
    "lent_currencies", "mirror_card_aliases", "mirror_card_doubts", "mirror_card_ends", "mirror_chances", "mirror_fold_groups",
    "mirror_group_members", "mirror_groups", "mirror_pairs", "mirror_waiting", "own_transfers", "posting_days", "resolution_entities",
    "resolution_subject_aliases", "resolved_endpoints", "resolved_events", "same_side_folds", "same_side_group_members",
    "same_side_group_pairs", "same_side_groups", "same_side_own_prints", "source_ledger_index",
}
# Which program worked the tables above out, and from what: written again with them.
MARKS = {"analysis_state", "event_projection_cache_state", "event_state", "ledger_identity_state", "mirror_state", "own_transfer_marks",
         "resolution_projection_versions", "resolution_revisions", "resolution_state", "same_side_state", "source_index_marks"}
LEFT_OUT = {
    "import_sessions": "the work of an import, and its original file: a package carries none and says so",
    "import_intake_entries": "files waiting for their import", "import_intake_files": "files waiting for their import",
    "import_intake_sessions": "files waiting for their import",
    "import_column_decisions": "answers in a preview nobody has confirmed; those of a finished import stand in its records",
    "model_attempts": "tries of the models, bound to this library's own revisions; what they decided is carried",
    "case_rereads": "the reading of the kept originals after an update; its list of files to check again is in meta.json",
}
# Members of the package that are no table: the texts behind the marks of source_number_unnamed.
ONLY_IN_THE_PACKAGE = {"source_number_unnamed_cells"}
# They belong to the program or the computer, not to a case.
NO_CASE = {"cases", "import_column_memory", "import_column_rejections", "import_file_gc", "import_upload_staging", "material_day_counters",
           "paused_decision_units", "reread_folder_gc"}
# Numbers and times that a restore gives anew, and texts that contain such numbers.
ANEW = {
    "batches": {"id"}, "flows": {"id", "batch_id", "created_at"}, "evidence_sources": {"batch_id"}, "import_source_operations": {"batch_id"},
    "import_sources": {"origin"}, "canvases": {"id"}, "canvas_drafts": {"canvas_id", "revision"}, "tracked_flows": {"canvas_id"},
    "untracked_flows": {"canvas_id", "removed_at"}, "trace_pending": {"canvas_id", "candidate_ids", "recorded_at"},
    "trace_requests": {"canvas_id", "drawn_ids", "review_nonce", "requested_at"},
    "trace_verifications": {"analysis_revision", "receipt_json", "recorded_at"},
    "mirror_groups": {"location_json", "source_revision", "facts_json"}, "mirror_decisions": {"basis_json"},
}
# What is written otherwise for the same: a mark that a number column has no name stands only where the reading of the file
# does not say it already, and a restore notes that nothing is left to trace.
SAID_OTHERWISE = {"source_number_unnamed", "trace_status"}


def _tables(having="", table="table_name"):
    return {row["name"] for row in db.q_raw(f"select distinct {table} as name from duckdb_columns() where not internal and {table} in "
                                            f"(select table_name from duckdb_tables() where not internal) {having}")}


def test_every_table_is_carried_worked_out_again_or_left_out_on_purpose(client):
    carried = set(case_packages._ALL_PKG_COLS) - ONLY_IN_THE_PACKAGE
    lists = [carried - IN_META.keys(), IN_META.keys(), REBUILT, MARKS, LEFT_OUT.keys()]
    twice = [name for name, times in Counter(name for names in lists for name in names).items() if times > 1]
    assert not twice
    of_a_case = _tables("and column_name='case_id'")
    assert of_a_case == set().union(*lists), "decide what a case package does with this table, and list it here"
    assert _tables() - of_a_case == NO_CASE, "a table without a case: list it here, or give it the case's number"
    assert all(reason.strip() for reason in (*IN_META.values(), *LEFT_OUT.values()))


def _contents(case, table):
    """The table's rows of the case, each record, file and group under a name that a restore keeps."""
    flows = {row["id"]: f"{row['place'] or ''}|{row['trade_time']}|{row['amount']}|{row['trade_no']}" for row in db.q_raw(
        """select f.id,f.trade_time,f.amount,f.trade_no,min(s.sha256[:12]||':'||r.member_path||':'||r.source_row) place from flows f
            left join flow_sources l on l.case_id=f.case_id and l.flow_id=f.id left join import_sources s on s.case_id=l.case_id and s.source_id=l.source_id
            left join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
            where f.case_id=? group by all""", [case])}
    names = {row["source_id"]: f"file {row['filename']} {row['sha256']}" for row in db.q_raw(
        "select source_id,filename,sha256 from import_sources where case_id=?", [case])}
    groups = {}
    for members in ("mirror_group_members", "mirror_fold_groups", "same_side_group_members"):
        for row in db.q_raw(f"select group_key,flow_id from {members} where case_id=?", [case]):
            groups.setdefault(row["group_key"], []).append(flows[row["flow_id"]])
    names |= {key: f"group {sorted(members)}" for key, members in groups.items()}
    by_number = {row["column_name"] for row in db.q_raw("""select column_name from duckdb_columns() where table_name=? and data_type='BIGINT'
            and (column_name in ('leg','beside') or column_name like '%\\_id' escape '\\')""", [table])} - {"case_id"}
    def said(column, value):
        return flows.get(value, value) if column in by_number else names.get(value, str(value)) if isinstance(value, str) else str(value)
    left = {"case_id", *ANEW.get(table, ())}
    return Counter(tuple((name, said(name, value)) for name, value in row.items() if name not in left)
                   for row in db.q_raw(f"select * from {table} where case_id=?", [case]))


def shared_card(client, make_case, count=16, around=True):
    """One person's two accounts, whose tables print one card number: ``count`` transfers between them, each row
    naming that card as the other party, and in each book receipts of 2.00
    before and after them (``_book`` adds two of 1.00). Not ``around``: no balance
    proves the first transfer and the last, which are asked about."""
    case, members = make_case("SYN one card on two accounts"), []
    for own, flag in ((A, "出"), (B, "进")):
        left, rows = 100000.0, []
        for number in range(-1, count + 1) if around else range(count):
            way, party, name, amount = (flag, CB, "合成戊", 300 + number) if 0 <= number < count else ("进", SHOP, "合成商户", 2)
            left += amount if way == "进" else -amount
            rows.append((str(datetime.datetime(2041, 3, 1, 9) + datetime.timedelta(days=number, minutes=7 * number)), way, party, f"{amount}.00",
                         {"交易余额": f"{left:.2f}", "对手户名": name}))
        members.append(_book(own, CB, *rows))
    raw = archive([*members, _holders((A, CB, "合成戊"), (B, CB, "合成戊"))]).getvalue()
    _import(client, case, "books.zip", raw)
    return int(case), raw


def partly_asked(client, make_case):
    return shared_card(client, make_case, count=4, around=False)[0]


def one_ledger_twice(client, make_case):
    import test_ledger_identity as ledgers
    case, rows = make_case("SYN one ledger under two numbers"), ledgers._busy(30)
    register(client, case, ledgers._book("account.csv", "本方账号", ledgers.ACCOUNT, rows))
    register(client, case, ledgers._book("card.csv", "本方卡号", ledgers.CARD, rows, serial=False))
    return case


def spelled_apart(client, make_case):
    import test_ledger_identity_conflict as ledgers
    case = make_case("SYN one account in two spellings")
    register(client, case, ledgers._book("a.csv", "本方账号", ledgers.ACCOUNT, ledgers._busy(6), holder="合成甲"))
    name, data = ledgers._book("b.csv", "本方账号", "6230-0000-0000-0101", ledgers._busy(6), holder="合成甲")
    register(client, case, (name, data.replace("合成甲".encode(), "合成乙".encode(), 5)))
    return case


def returned_and_silent(client, make_case):
    """A payment taken back in the next file, and two books, one of which writes no currency."""
    import test_assumed_currency as currencies
    import test_case_reversals as reversals
    case = int(make_case("SYN reversal and currency"))
    reversals._load(client, case, ra=[*reversals.BEFORE, reversals.PAID], rb=[reversals.BACK, *reversals.AFTER])
    payer, payee, found = currencies.account(0), currencies.account(1), currencies.rows(1)
    currencies.brought(client, case, {payer: currencies.written(payer, [{**found[0], "peer": payee}], "USD")},
                       {payee: currencies.mirrored(payee, payer, found, currencies.NONE, (), seconds=3 * 3600)})
    return case


def silent_currency(client, make_case):
    """Two files of two accounts write US dollars, and two later files of them write no currency."""
    import test_assumed_currency as currencies
    case = int(make_case("SYN no currency written"))
    books = [(currencies.account(at), currencies.rows(2, first=first), more) for at, (first, more) in enumerate([(1111, ()), (1144, (("number", "balance"),))])]
    currencies.brought(client, case, *({own: currencies.written(own, rows, unit, *more) for own, rows, more in books} for unit in ("USD", currencies.NONE)))
    return case


def traced(client, make_case):
    from test_destination_verification import traced_case
    case = int(traced_case(client, make_case, "SYN traced"))
    assert client.request("DELETE", "/api/track", json={"case_id": case, "canvas_id": 0, "flow_ids": [
        db.q_raw("select min(flow_id) id from tracked_flows where case_id=?", [case])[0]["id"]]}).status_code == 200
    import test_canvas_drafts as drafts
    assert drafts._named(client, case).status_code == 200 and drafts._keep(client, case)[0] == 200
    photos = db.DATA_DIR / "photos" / f"c{case}"
    photos.mkdir(parents=True)
    (photos / "synthetic.png").write_bytes(b"synthetic")
    db.x("insert into account_photos(case_id,account,fname) values (?,'SYNFOCUS','synthetic.png')", [case])
    db.x("insert into focus_nodes(case_id,account,scale) values (?,'SYNFOCUS',2)", [case])
    db.x("insert into account_ids(case_id,account,id_no) values (?,'SYNFOCUS','SYN-ID')", [case])
    return case


def decided(client, make_case):
    """A card that the user's answer made an account's, and a number written with its middle masked."""
    import test_card_account_alias as cards
    case = make_case("SYN answered")
    register(client, case, cards.PAYER)
    register(client, case, cards._payee(card=False))
    cards.track_all(client, case)
    [group] = pending(client, case)["mirror_pending"]
    assert cards._answer(client, case, "same", group).status_code == 200
    db.x("""insert into flows(case_id,trade_time,payer_account,payer_name,payee_account,payee_name,self_account,self_name,amount,balance,currency,trade_no)
            values (?,'2026-01-05 10:00:00',?,'张三',?,'李四',?,'张三',7,893,'CNY','SYN-PAY-003')""",
         [case, cards.ZHANG, cards.LI[:4] + "****" + cards.LI[-4:], cards.ZHANG])
    with db.transaction():
        mirror_pairs.rebuild(int(case))
    return case


def own_moves(client, make_case):
    """A bank's table that its own rules read, and the accounts it declares."""
    import test_own_account_transfers as moves
    from test_folder_evidence import accepted
    case = make_case("SYN moves inside one account")
    accepted(client, case, [("syn/流水.csv", moves._feedback(31, [
        ("2026-01-05 10:00:00", moves.SHOP, "丁", "进", "1000.00", "1000.00", "S1"),
        ("2026-01-06 10:00:00", moves.A, "甲", "出", "90.00", "910.00", "S2"),
        ("2026-01-07 10:00:00", moves.CARD, "甲", "进", "20.00", "930.00", "S3")])), moves._holders((moves.BANK, moves.CARD, "甲"))])
    return case


def exchanged(client, make_case):
    """Two payments and two receipts of which nobody can say which belongs to which; and one posting in two files, one of
    which names its other party."""
    import test_counterparty_copies as copies
    import test_mirror_group_folds as folds
    case = folds._case(client, make_case, *folds.TWO, whole=(folds.A,))
    for upload in copies.carried("csv", [copies.print_of(name) for name in ("blank", "C")]):
        copies.load(client, case, upload)
    return case


def judged_one_way(client, make_case):
    """Three files that may print one payment of one account twice, and the user's answers."""
    import test_same_side_pending as repeats
    case = make_case("SYN answered repeats")
    for name in ("A.csv", "B.csv", "C.csv"):
        repeats._upload(client, case, name, repeats._numbered(repeats.REVIEW_FILES[name]))
    assert repeats._decide(client, case, [repeats.A2[0], repeats.C2[0]], "same").status_code == 200
    return case


ALWAYS = {"batches", "evidence_sources", "flow_sources", "flows", "import_members", "import_records", "import_source_operations", "import_sources",
          "source_number_members"}
def a_day_apart(client, make_case):
    """One account under its card and its number; one of the two tables posts an evening payment on the next day."""
    import test_posting_days as days
    case, late = make_case("SYN a day apart"), days._at(3, "23:27:08")
    rows = days._rows([(late, days.Decimal("107.68"), "出")])
    for own, book in ((days.CARD, rows), (days.ACCOUNT, [(at + days.DAY if at == late else at, *rest) for at, *rest in rows])):
        days._commit(client, case, days.preview(client, case, days._book(own, book)))
    return case


def answered_step(client, make_case):
    """Nothing says which of two payments the money that came in paid, and the user chose one."""
    import test_trace_answer as answers
    case, anchor, first, *_ = answers.open_step.__wrapped__(client, make_case)
    answers._answer(client, case, anchor, "chosen", [first])
    return case


def payer_and_payee(client, make_case):
    """A table that names no own account: its rows have no cells to keep."""
    case = make_case("SYN payer and payee")
    register(client, case, ("pairs.csv", PAIRS))
    return case


def brought_together_by_chance(client, make_case):
    """Two books whose rows no number and no name ties: nobody is asked about them, and the pairs are listed."""
    from test_mirror_couples import _strangers
    from test_mirror_same_number import _case
    return _case(client, make_case, *_strangers(20, 35, 50))


# What each example must fill, so that equal never means empty.
EXAMPLES = {
    partly_asked: {"import_identity_cells", "card_accounts", "flow_source_cards", "mirror_card_doubts", "mirror_card_ends", "mirror_group_members",
                   "mirror_groups", "mirror_pairs", "own_transfers"},
    one_ledger_twice: {"import_identity_cells", "ledger_identities", "ledger_identity_pairs", "ledger_leg_folds", "same_side_folds"},
    spelled_apart: {"account_spellings", "same_side_groups", "same_side_group_members", "same_side_group_pairs", "same_side_own_prints"},
    returned_and_silent: {"case_reversals", "lent_currencies"}, silent_currency: {"assumed_currencies"},
    traced: {"account_ids", "account_photos", "canvas_drafts", "canvases", "focus_nodes", "main_accounts", "trace_pending", "trace_requests",
             "trace_verifications", "tracked_flows", "untracked_flows"},
    decided: {"account_partial_matches", "account_partials", "mirror_card_aliases", "mirror_decisions", "mirror_decision_members"},
    own_moves: {"event_members", "resolution_entities", "resolution_subject_aliases", "resolved_endpoints"},
    exchanged: {"counterparty_copies", "counterparty_own_prints", "mirror_fold_groups"},
    judged_one_way: {"same_side_decisions", "same_side_decision_members", "source_number_cells"},
    a_day_apart: {"posting_days"}, answered_step: {"trace_judgments"}, payer_and_payee: set(),
    brought_together_by_chance: {"mirror_chances"},
}
# No example here fills these.
EMPTY_HERE = {"account_spelling_matches", "covered_payments", "event_observation_cache", "mirror_waiting", "resolved_events", "source_ledger_index",
              "trace_party_refusals", "trace_unfinished"}


def _compared():
    return set(case_packages._ALL_PKG_COLS) - ONLY_IN_THE_PACKAGE - SAID_OTHERWISE | REBUILT


def test_every_table_to_compare_stands_in_an_example_or_is_named_as_empty():
    filled = ALWAYS.union(*EXAMPLES.values())
    assert not filled & EMPTY_HERE and filled | EMPTY_HERE == _compared()


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda example: example.__name__)
def test_a_restored_case_holds_what_the_case_held(client, make_case, example):
    case = int(example(client, make_case))
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    _, restored = export_import(client, case)
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    before = {table: _contents(case, table) for table in sorted(_compared())}
    wrong = {table: (list((rows - after).items())[:2], list((after - rows).items())[:2])
             for table, rows in before.items() if (after := _contents(int(restored), table)) != rows}
    assert not wrong, "\n".join(f"{table}\n  before {lost}\n  after  {new}" for table, (lost, new) in wrong.items())
    assert _asked_again(client, case) == _asked_again(client, int(restored)) == []
    assert ALWAYS | EXAMPLES[example] <= {table for table, rows in before.items() if rows}


def _asked_again(client, case):
    """The files whose originals the case asks for."""
    return [item["filename"] for item in client.get(f"/api/v1/cases/{case}/reread").raise_for_status().json()["needs_review"]]


def _said(client, case):
    """(payments, their sum, pairs matched, questions open, files the case asks to import again)."""
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    stats = client.get("/api/stats", params={"case_id": case}).raise_for_status().json()
    return (stats["flows"], [total["amount"] for total in stats["amount_totals"]],
            db.q_raw("select count(*) n from mirror_pairs where case_id=? and flow_id<>kept_id", [case])[0]["n"],
            db.q_raw("select count(*) n from mirror_groups where case_id=? and verdict is null", [case])[0]["n"],
            _asked_again(client, case))


def test_matched_transfers_between_own_accounts_stay_matched(client, make_case):
    """16 transfers of 300 to 315, 4,920 in all, between two accounts of one person, and eight receipts, 12 in all."""
    case, original = shared_card(client, make_case)
    right = 24, ["4932.00"], 16, 0, []
    assert _said(client, case) == right
    content, restored = export_import(client, case)
    assert _said(client, int(restored)) == right

    # A package written before it carried the cells: the case says that the transfers may count twice, and which original
    # to import again. Importing it gives the figures back and counts nothing twice.
    former = int(client.post("/api/cases/import", files={"file": ("former.fundcase", without_cells(content))}).raise_for_status().json()["case_id"])
    payments, total, matched, asked, files = _said(client, former)
    assert (payments, total, matched) == (40, ["9852.00"], 0) and asked == 16
    assert files == ["books.zip"]
    _import(client, former, "books.zip", original)
    assert _said(client, former) == right


def test_a_file_without_cells_is_asked_for_only_where_nobody_knows_why_it_has_none(client, make_case):
    case = payer_and_payee(client, make_case)
    content = without_cells(client.get(f"/api/cases/{case}/export").raise_for_status().content)
    restore = lambda package: int(client.post("/api/cases/import", files={"file": ("former.fundcase", package)}).raise_for_status().json()["case_id"])
    former = restore(content)
    # A file imported here does not hide the one the earlier package brought, in this case or in a package of it.
    register(client, former, ("other.csv", PAIRS.replace(b"12.00", b"14.00").replace(b"2041-03-0", b"2041-04-0")))
    later = restore(client.get(f"/api/cases/{former}/export").raise_for_status().content)
    for kept, name, again in ((former, "pairs.csv", PAIRS), (later, "again.zip", archive([("syn/pairs.csv", PAIRS)]).getvalue())):
        assert _asked_again(client, kept) == ["pairs.csv"]
        account_identity.ensure_all()
        before = _said(client, kept)[:4]
        taken = register(client, kept, (name, again))
        assert _asked_again(client, kept) == [] and _said(client, kept)[:4] == before == (4, ["52.00"], 0, 0)
        assert withdraw(client, kept, taken) == 200
        assert _asked_again(client, kept) == ["pairs.csv"]


def test_a_case_restored_before_the_list_was_kept_is_asked_once(client, make_case):
    case = payer_and_payee(client, make_case)
    content = client.get(f"/api/cases/{case}/export").raise_for_status().content
    restore = lambda package: int(client.post("/api/cases/import", files={"file": ("case.fundcase", package)}).raise_for_status().json()["case_id"])

    def opened_again():
        with db._lock:
            source_ledger.install_source_views(db.con())
    earlier = restore(without_cells(content))
    db.x("drop table restored_without_cells")
    opened_again()
    assert _asked_again(client, case) == [] and _asked_again(client, earlier) == ["pairs.csv"]
    assert _asked_again(client, restore(client.get(f"/api/cases/{earlier}/export").raise_for_status().content)) == ["pairs.csv"]
    current = restore(content)
    opened_again()
    assert _asked_again(client, current) == [] and _asked_again(client, earlier) == ["pairs.csv"]


def _cells_changed(content, change):
    """The package with its cells changed in SQL (``cells``: the table), or without them (None)."""
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        members = {name: package.read(name) for name in package.namelist()}
    name = "import_identity_cells.parquet"
    if change is None:
        del members[name]
    else:
        with tempfile.TemporaryDirectory() as directory, duckdb_engine.connect() as con:
            source, target = Path(directory) / "in.parquet", Path(directory) / "out.parquet"
            source.write_bytes(members[name])
            con.execute(f"create table cells as select * from read_parquet('{source}')")
            con.execute(change)
            con.execute(f"copy cells to '{target}' (format parquet)")
            members[name] = target.read_bytes()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as package:
        for member, data in members.items():
            package.writestr(member, data)
    return resealed(stream.getvalue())


def test_a_package_whose_cells_do_not_fit_its_rows_is_refused_and_a_deleted_case_leaves_nothing(client, make_case):
    case, _ = shared_card(client, make_case, count=2)
    content = client.get(f"/api/cases/{case}/export").raise_for_status().content
    cases = db.q_raw("select count(*) n from cases")[0]["n"]
    changes = {
        "the member is missing": None,
        "a row stands twice": "insert into cells select * from cells limit 1",
        "a side nobody knows": "update cells set side='third' where record_no=1 and side='self'",
        "a row no file has": "update cells set record_no=record_no+1000 where side='self'",
        "a file the package lacks": "update cells set source_id='synthetic'",
        "a column no sheet has": "update cells set card_column=20000",
        "other numbers that are no list": "update cells set others_json='{}'",
        "another number within a list": """update cells set others_json='[{"kind":"account","value":"1","more":[1]}]'""",
    }
    for what, change in changes.items():
        answer = client.post("/api/cases/import", files={"file": ("changed.fundcase", _cells_changed(content, change))})
        assert answer.status_code == 400 and ("账号原格" in answer.text or "import_identity_cells" in answer.text), (what, answer.text)
    assert db.q_raw("select count(*) n from cases")[0]["n"] == cases

    restored = int(client.post("/api/cases/import", files={"file": ("whole.fundcase", content)}).raise_for_status().json()["case_id"])
    for number in (case, restored):
        account_identity.ensure_all()
        assert account_identity.wait_idle(60)
        assert client.delete(f"/api/cases/{number}").status_code == 200
        kept = {table for table in _tables("and column_name='case_id'") if db.q_raw(f"select 1 from {table} where case_id=? limit 1", [number])}
        assert not kept
