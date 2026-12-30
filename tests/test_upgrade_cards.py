"""The two synthetic range profiles have different, exact card expectations."""
from types import SimpleNamespace
import json

import pytest

from benchmarks import upgrade_cards, upgrade_open
from benchmarks.runner import CorrectnessError


@pytest.mark.parametrize("n", (1, 4096, 8193, 100_003, 1_600_000))
def test_cards_on_both_sides_of_sheet_and_page_boundaries(n):
    expected = [i for i in range(1, n+1) if i == 1 or i == n or
                i % 4096 in (4095, 0, 1) and i > 1 or i % 100_000 in (99_999, 0, 1) and i > 1]
    assert upgrade_cards.boundaries(n) == expected


def test_opt_in_only_for_new_synthetic_tied_ranges(tmp_path):
    opts = SimpleNamespace(store=tmp_path/"control", make=True, indexed=False, tied=True, variant="range",
                           background=8193, width=0)
    _, plain = upgrade_open._store(opts)
    assert "indexed" not in plain
    opts.store = tmp_path/"indexed"
    opts.indexed = True
    for name, invalid in (("make", False), ("variant", "short"), ("tied", False)):
        with pytest.raises(CorrectnessError, match="Indexed generation"):
            upgrade_open._store(SimpleNamespace(**{**vars(opts), name: invalid}))
        assert not opts.store.exists()
    _, decorated = upgrade_open._store(opts)
    assert decorated == {**plain, "indexed": upgrade_cards.KIND}


def test_native_instrumentation_counts_only_completed_pages(tmp_path):
    class Reading:
        def __init__(self, minimum, maximum):
            self.positions = []

        def extend(self, page):
            if not page:
                raise ValueError()
            self.positions += page

        def finish(self):
            return self.positions

    path = tmp_path/"aggregates"
    log = upgrade_open.Recorder(path, None)
    try:
        core = SimpleNamespace(StatementScan=Reading, ledger_index_page=lambda page, name: name)
        log.watch_pages(core)
        assert core.ledger_index_page([1, 2], "result") == "result"
        scan = core.StatementScan(8, 3)
        scan.extend(["A", "B"])
        with pytest.raises(ValueError):
            scan.extend([])
        scan.extend(["C"])
        assert scan.finish() == ["A", "B", "C"]
        assert log.pages == {"statement_scan": 2, "ledger_index_page": 1}
        assert log.rows == {"statement_scan": 3, "ledger_index_page": 2}
    finally:
        log.file.close()
    assert not path.read_bytes()


@pytest.mark.parametrize("mistake", ["swapped_party", "swapped_position", "member", "extra"])
def test_equal_totals_cannot_substitute_for_each_source(database, make_case, mistake):
    from benchmarks.large_ledger import with_supports

    case = int(make_case("SYN per-record truth"))
    with database.import_transaction(single_thread=True) as con:
        batch = with_supports(con, case, 9)
    source = f"SYN-range-{case}-{batch}"
    spec = {"batch": batch, "background": 9, "tied": False}
    log = SimpleNamespace(write=lambda *a, **kw: None)

    def strict():
        upgrade_open._background(case, spec, log, with_journal=True)
        upgrade_open._range_postings(case, batch, 9, log)

    def totals():
        return database.q_raw("""select currency, count(*) n, sum(amount) amount from flows
            where case_id=? group by 1 order by 1""", [case])

    strict()
    before = totals()
    with database.transaction():
        if mistake == "swapped_party":
            database.x("""update flows set payee_account=case when trade_no='SYN-NO-0' then 'SYN-1-B' else 'SYN-0-B' end
                where case_id=? and batch_id=? and trade_no in ('SYN-NO-0','SYN-NO-4')""", [case, batch])
        elif mistake == "swapped_position":
            database.x("""update import_records set source_row=8-source_row
                where case_id=? and source_id=? and record_no in (1,5)""", [case, source])
        elif mistake == "member":
            database.x("update import_members set row_count=8 where case_id=? and source_id=?", [case, source])
        else:
            database.x("""insert into import_records(case_id,source_id,record_no,member_path,source_row,record_key,
                disposition,reason_code,details_json) values (?, ?, 10,'SYN range 0',11,'SYN-row-10','imported','','{}')""",
                [case, source])
    assert before == totals()
    with pytest.raises(CorrectnessError):
        strict()


def test_sparse_balance_truth_agrees_with_one_forward_ledger():
    from datetime import datetime, timedelta
    from decimal import Decimal

    from app import source_ledger

    n = 1_600_000
    wanted = set(upgrade_cards.boundaries(n))
    balances = {}
    for i in range(n):
        own = (i % 8192)//4, (0, 1, 2, 1)[i % 4]
        currency = "USD" if i % 28 >= 24 else "CNY"
        charge = (100011, 99999, 99901, 802)[i % 4]
        key = own, currency
        balances[key] = balances.get(key, 900_000_000_000) - charge
        if i+1 not in wanted:
            continue
        cell = upgrade_cards._evidence(i+1)
        assert source_ledger.validate(json.dumps(cell)) == cell
        row = cell["row"]
        assert row["currency"] == currency and row["self_account"] == f"SYN-{own[0]}-{'ABC'[own[1]]}"
        assert row["payee_account"] == f"SYN-{own[0]}-{'BCAD'[i%4]}"
        assert Decimal(row["amount"]) == Decimal(charge).scaleb(-2)
        assert Decimal(row["balance"]) == Decimal(balances[key]).scaleb(-2)
        ticks = i - i%4 if i%96 < 52 and i%4 < 3 else i
        assert datetime.fromisoformat(row["trade_time"]) == datetime(2041, 1, 1)+timedelta(
            seconds=ticks+1, microseconds=125000)
        wanted.remove(i+1)
    assert not wanted


def test_an_existing_plain_copy_needs_no_new_generation_options(tmp_path):
    old = SimpleNamespace(store=tmp_path/"old", make=True, tied=False, variant="range", background=8, width=0)
    root, spec = upgrade_open._store(old)
    assert "indexed" not in spec
    (root/"data").mkdir()
    (root/"upgrade-021.json").write_text(json.dumps(spec), encoding="utf-8")
    target = SimpleNamespace(store=tmp_path/"copy", make=False, resume=False, from_seed=root)
    copy, saved = upgrade_open._store(target)
    assert copy != root and saved == spec


@pytest.mark.parametrize("indexed", [False, True])
def test_bad_effective_rows_with_the_same_totals_are_caught(database, make_case, monkeypatch, indexed):
    from app import funds_projection, source_ledger
    from benchmarks.large_ledger import with_supports

    case = int(make_case("SYN effective row control"))
    n = 29
    with database.import_transaction(single_thread=True) as con:
        batch = with_supports(con, case, n, tied=True)
        if indexed:
            upgrade_cards.decorate(con, case, batch, n)
            source_ledger.refresh_index(con, case)
    log = SimpleNamespace(write=lambda *a, **kw: None)

    def verify():
        upgrade_open._range_postings(case, batch, n, log, indexed=indexed)

    def totals(view):
        return database.q_raw(f"""select currency,count(*) n,sum(amount) amount from {view}
          where case_id=? and batch_id=? group by 1 order by 1""", [case, batch])

    verify()
    before = totals("effective_flows")
    original = funds_projection.cte
    # Swap complete observed fields under unchanged IDs. Even the raw
    # endpoint aliases in this faulty view move with their projection.
    mistakes = {
        "amount": ("amount",),
        "parties": ("payer_account", "raw_payer_account", "payee_account", "raw_payee_account",
                    "self_account", "raw_self_account", "payer_display_account",
                    "payee_display_account", "self_display_account", "self_source_card"),
        "display": ("payee_display_account",),
        "clock": ("trade_time", "trade_no"),
        "balance": ("balance",),
    }
    for mistake, fields in mistakes.items():
        # Rows 4 and 5 are the same currency with unequal amounts,
        # different endpoints, separate balances and distinct clocks.
        columns = ", ".join(f"other_.{name} as {name}" for name in fields)
        view = f"""(select f.* replace ({columns}) from effective_flows f
           join effective_flows other_ on other_.case_id=f.case_id and other_.batch_id=f.batch_id
             and other_.trade_no=case f.trade_no when 'SYN-NO-3' then 'SYN-NO-4'
                     when 'SYN-NO-4' then 'SYN-NO-3' else f.trade_no end)"""
        assert before == totals(view), mistake

        def tamper(sql, **kwargs):
            assert sql.count("from effective_flows") == 1
            return original(sql.replace("from effective_flows", f"from {view}"), **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(funds_projection, "cte", tamper)
            with pytest.raises(CorrectnessError, match="financial postings"):
                verify()
    verify()


@pytest.mark.parametrize("layer", ["stored", "effective", "evidence"])
def test_money_can_agree_while_an_original_or_clock_is_wrong(database, make_case, monkeypatch, layer):
    from app import funds_projection, source_ledger
    from benchmarks.large_ledger import with_supports

    case = int(make_case("SYN journal controls"))
    n = 28
    with database.import_transaction(single_thread=True) as con:
        batch = with_supports(con, case, n, tied=True)
        upgrade_cards.decorate(con, case, batch, n)
        source_ledger.refresh_index(con, case)
    log = SimpleNamespace(write=lambda *a, **kw: None)
    spec = {"batch": batch, "background": n, "indexed": upgrade_cards.KIND, "tied": True}

    def check():
        upgrade_open._background(case, spec, log)
        upgrade_open._range_postings(case, batch, n, log, indexed=True)
        upgrade_cards.verify(case, spec, log)

    def balances():
        return database.q_raw("""select currency,count(*) n,sum(amount) amount from effective_flows
            where case_id=? group by 1 order by 1""", [case])

    check()
    totals = balances()
    if layer == "evidence":
        # The last card is the second debit by this owner in USD.
        source = f"SYN-range-{case}-{batch}"
        [record] = database.q_raw("""select details_json from import_records
            where case_id=? and source_id=? and record_no=?""", [case, source, n])
        for field, wrong in (("balance", "100.00"), ("payee_account", "SYN-spare")):
            details = json.loads(record["details_json"])
            cell = json.loads(details[source_ledger.FIELD])
            assert cell["row"]["currency"] == "USD" and cell["row"][field] != wrong
            cell["row"][field] = wrong
            details[source_ledger.FIELD] = json.dumps(cell, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            assert source_ledger.validate(details[source_ledger.FIELD]) == cell
            with database.transaction():
                database.x("""update import_records set details_json=?
                    where case_id=? and source_id=? and record_no=?""", [json.dumps(details), case, source, n])
            assert balances() == totals
            with pytest.raises(CorrectnessError, match="source or card"):
                check()
        return

    cte = funds_projection.cte
    for column, expression in (("trade_time_utc", "trade_time"), ("trade_time_offset", "'+00:00'"),
                               ("trade_time_original", "'2041-01-01 00:00:01.125Z'")):
        if layer == "stored":
            def put(value):
                with database.transaction():
                    database.x(f"""update flows set {column}={value}
                        where case_id=? and batch_id=? and trade_no='SYN-NO-0'""", [case, batch])
            put(expression)
            assert balances() == totals
            with pytest.raises(CorrectnessError, match="ledger rows"):
                check()
            put("null")
        else:
            def changed(sql, **kwargs):
                assert sql.count("from effective_flows") == 1
                view = f"(select * replace ({expression} as {column}) from effective_flows)"
                return cte(sql.replace("from effective_flows", f"from {view}"), **kwargs)

            with monkeypatch.context() as patch:
                patch.setattr(funds_projection, "cte", changed)
                with pytest.raises(CorrectnessError, match="financial postings"):
                    check()
    check()
