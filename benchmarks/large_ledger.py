"""Deterministic large-case probe, always in a fresh, synthetic private directory.

Run via python -B -m benchmarks.large_ledger. It exercises the full analysis
route, optionally the closed/reopened DB and real upload + withdrawal routes.
The SQL seed is deliberately not a substitute for importing archived journals.
"""
from __future__ import annotations

import argparse
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import threading
from contextlib import ExitStack

from .runner import environment, measure, require, source_fingerprint


def controls(n):
    """Block of four payments: A pays B, B passes to C, C returns to A,
    B also pays an outside recipient. Every seventh block is USD."""
    blocks, tail = divmod(n, 4)
    usd = blocks // 7
    units = (100011, 99999, 99901, 802)
    cents = {"USD": usd * sum(units), "CNY": (blocks - usd) * sum(units)}
    cents["USD" if blocks % 7 == 6 else "CNY"] += sum(units[:tail])
    return {key: format(Decimal(value).scaleb(-2), ".2f") for key, value in cents.items() if value}


def tied_controls(n):
    """13 of every 24 groups have three postings at exactly the same time."""
    groups, partial = divmod(n, 4)
    periods, last = divmod(groups, 24)
    return (periods * 13 + min(last, 13)) * 3 + (partial if last < 13 and partial >= 2 else 0)


def _fixture(con, cid, n, *, tied=False):
    batch = con.execute("insert into batches(case_id,filename) values (?,'SYN range') returning id", [cid]).fetchone()[0]
    # Exact cents, with a running balance per physical owner and unit.
    # Do not generate a day-only ambiguity at midnight in the equal-time run.
    at = ("timestamp '2041-01-01 00:00:01.125' + to_seconds(case when (i//4)%24<13 and j<3 then i-j else i end)"
          if tied else "timestamp '2041-01-01 00:00:01'+to_seconds(i)")
    balance = ("9000000000.00 - sum(price) over(partition by a,unit order by i rows unbounded preceding)"
               if tied else "null")
    con.execute(f"""insert into flows(case_id,batch_id,trade_no,trade_time,
        payer_account,payee_account,self_account,payer_name,payee_name,self_name,
        amount,balance,currency,summary,channel)
        with seq as (
            select i,i%4 j,'SYN-'||((i//4)%2048)::varchar||'-' stem from range(?) t(i)),
        parties as (
            select *,stem||case j when 0 then 'A' when 2 then 'C' else 'B' end a,
                stem||case j when 0 then 'B' when 1 then 'C' when 2 then 'A' else 'D' end b,
                case j when 0 then 1000.11 when 1 then 999.99 when 2 then 999.01 else 8.02 end price,
                case when (i//4)%7=6 then 'USD' else 'CNY' end unit
            from seq)
        select ?,?,'SYN-NO-'||i,{at}, a,b,a,'SYN payer '||a,'SYN recipient '||b,'SYN payer '||a,
              price,{balance},unit,'SYN sale','SYN transfer'
        from parties order by i""", [n, cid, batch])
    return batch


def with_supports(con, cid, n, *, tied=False):
    """A generated journal, never treated as verified original material.

    Independently imported control rows keep the actual original files.
    Several large sheets use different physical ordinals from record numbers.
    """
    batch = _fixture(con, cid, n, tied=tied)
    source = f"SYN-range-{cid}-{batch}"
    con.execute("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,
        mapping_json,sheet,parser_version,origin,row_kind)
        values (?,?,'SYN range.csv',repeat('0',64),0,'table','{}','SYN range','SYN','package','table_record')""",
                [source, cid])
    con.execute("""insert into import_source_operations(case_id,source_id,batch_id,active) values (?,?,?,true)""",
                [cid, source, batch])
    width = 100_000 if tied else n
    con.execute("""insert into import_members(case_id,source_id,member_path,role,sha256,size_bytes,encoding,row_count)
        select ?,?,'SYN range '||i,'table',sha256('SYN range '||i),0,'utf-8',least(?,?-i*?)
        from range(?) r(i)""", [cid, source, width, n, width, -(-n // width)])
    con.execute("""insert into flow_sources(case_id,source_id,source_row,flow_id,disposition)
        select ?,?,row_number() over(order by id),id,'imported' from flows where case_id=? and batch_id=?""",
                [cid, source, cid, batch])
    con.execute("""insert into import_records(case_id,source_id,record_no,member_path,source_row,record_key,
        disposition,reason_code,details_json)
        select ?,?,i,'SYN range '||((i-1)//?),(i-1)%?+2,'SYN-row-'||i,'imported','','{}'
        from range(1,?+1) r(i)""", [cid, source, width, width, n])
    return batch


def _append(client, cid, *, setup=False, stages=None):
    payload = ("交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,币种,交易流水号,交易类型,摘要\n"
               "2044-01-01 12:01:00,SYN-NEW,合成本方,SYN-OTHER,合成对方,借,301.11,,CNY,SYN-E1,转账,合成\n"
               "2044-01-01 12:01:01,SYN-NEW,合成本方,SYN-OTHER,合成对方,贷,10.10,,CNY,SYN-E2,转账,合成\n"
               "2044-01-01 12:01:02,SYN-NEW,合成本方,SYN-ELSE,合成其他,借,0.01,,USD,SYN-E3,转账,合成\n")
    if setup:
        payload = payload.replace("SYN-E", "SYN-PRIOR-")
    url = f"/api/v1/cases/{cid}/imports"
    def preview():
        return client.post(url + "/preview", files={"file": ("SYN-add.csv", payload.encode())}).raise_for_status().json()

    v = preview() if stages is None else measure(stages, "append_preview", preview)
    body = {"mode": v["mode"], "mapping": v["mapping"], "mark_accounts": []}
    if ready := v.get("ready_evidence") or v.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    url += "/" + v["import_id"]
    def commit():
        client.post(url + "/commit", json=body).raise_for_status()

    if stages is None:
        commit()
    else:
        measure(stages, "append_submit", commit)
    deadline = time.monotonic() + 7200
    while time.monotonic() < deadline:
        receipt = client.get(url).raise_for_status().json()
        if receipt["stage"] in {"done", "error"}:
            break
        time.sleep(.1)
    require(receipt["stage"] == "done", "Three-row import did not complete")
    return int(receipt["result"]["batch_id"]), v["import_id"]


def _accepted_identity(case_id):
    """A finished worker can still leave a pending, failed or unapplied reading."""
    from app import account_identity, db
    require(account_identity.wait_idle(7200), "Ledger comparison did not finish")
    with db.read_lock():
        done = db.q_raw("""select 1 from ledger_identity_state where case_id=? and policy=?
                and recheck is null and nullif(print,'') is not null""", [case_id, account_identity.POLICY])
        require(account_identity.mode() == "on" and done and account_identity.unread(case_id) is None,
                "Ledger comparison not accepted")


def _run(args, root):
    for key in tuple(os.environ):
        if key.startswith(("FUNDS_TRACE_", "FUND_")):
            del os.environ[key]
    os.environ.update(FUND_DATA_DIR=str(root / "data"), MPLCONFIGDIR=str(root / "mpl"),
                      FUNDS_TRACE_NATIVE="0" if args.reference else "1", FUND_DB_LOCK_CHECKS="raise",
                      FUNDS_TRACE_LICENSE_SECRET="synthetic-benchmark-key-not-for-use")
    for var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "POLARS_MAX_THREADS", "RAYON_NUM_THREADS"):
        os.environ[var] = "1"
    from fastapi.testclient import TestClient
    from app import db, main, native, account_identity, code_identity
    require(not db.DB_PATH.exists() and db.DB_PATH.resolve().is_relative_to(root), "Unsafe database root")
    def identity_of_run():
        return (source_fingerprint()["sha256"], code_identity.build_manifest(),
                sha256(Path(__file__).read_bytes()).hexdigest())

    identity = identity_of_run()
    stages = {}
    connect = db._connect

    def limited(*a, **k):
        con = connect(*a, **k)
        con.execute(f"set threads={args.threads}")
        return con

    db._connect = limited
    db._start_ckpt = lambda: None
    con = measure(stages, "empty_open", db.con)
    con.execute(f"set threads={args.threads}")
    cid = con.execute("insert into cases(name) values ('SYN generated large case') returning id").fetchone()[0]
    client = TestClient(main.app)
    lifecycle = ExitStack()

    def setup_registry():
        # The first registration publishes the empty identity revision even
        # after its withdrawal. Start both sides with that same audit history
        # so the full response, including this revision, must match exactly.
        batch, _ = _append(client, cid, setup=True)
        require(account_identity.wait_idle(7200), "Pending setup write")
        client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
        require(account_identity.wait_idle(7200), "Pending setup withdrawal")
        require(not db.q_raw("select 1 from flows where case_id=?", [cid]), "Setup left a posting")
        require(db.q_raw("select 1 from resolution_state where case_id=?", [cid]), "Setup did not establish a revision")

    if args.lifecycle:
        measure(stages, "empty_registry", setup_registry)
    if args.tied_ledgers:
        measure(stages, "generate", lambda: with_supports(con, cid, args.rows, tied=True))
        simultaneous = con.execute("""select count(*) from (select id from flows where case_id=?
            qualify count(*) over(partition by trade_time)>1)""", [cid]).fetchone()[0]
        require(simultaneous == tied_controls(args.rows), "Unexpected number of tied records")
        links = con.execute("""select count(*),count(distinct l.flow_id),count(f.balance)
            from flow_sources l join flows f on f.case_id=l.case_id and f.id=l.flow_id
            join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            where l.case_id=?""", [cid]).fetchone()
        require(links == (args.rows,) * 3, "Missing generated sources or balances")
    else:
        measure(stages, "generate", lambda: _fixture(con, cid, args.rows))
        simultaneous = 0
    db.x("checkpoint")

    def open_again():
        with db._lock:
            from app import balance_chain
            balance_chain.release(db._con)
            db._con.close()
            db._con = None
            conn = db.con()
            conn.execute(f"set threads={args.threads}")
            return conn

    # Observe completed dispatches, not just extension availability. A
    # successful module import alone cannot prove that the API used Rust.
    from app import analysis_book, event_resolution
    dispatches = []
    orders = getattr(event_resolution, "analysis_orders", None)
    physical_order_pages = 0

    def observed_orders(*a, **kw):
        nonlocal physical_order_pages
        proof = orders(*a, **kw)
        if proof is not None:
            require(isinstance(proof, native.core.PhysicalOrders), "Unexpected posting order reader")
            physical_order_pages += 1
        return proof

    if orders is not None:
        event_resolution.analysis_orders = observed_orders

    run = analysis_book.Book.run

    def observed(book, algorithm, key, options):
        answer = run(book, algorithm, key, options)
        require(isinstance(book.core, native.core.AnalysisBook) and len(book.core) == args.rows,
                "Unexpected native ledger or row count")
        dispatches.append("fast_flows" if key == "pairs" else key)
        return answer

    analysis_book.Book.run = observed

    def read():
        previous, prior_pages = len(dispatches), physical_order_pages
        result = client.post("/api/analysis/run", json={"case_id": cid}).raise_for_status().json()
        result.pop("analysis_revision")
        actual = dispatches[previous:]
        expected = [] if args.reference else result["algorithms"]
        require(sorted(actual) == sorted(expected), "Analysis dispatch changed")
        if orders is not None and args.tied_ledgers and not (args.reference or args.lifecycle or args.startup):
            require(physical_order_pages > prior_pages, "The tied journal missed the physical order reader")
        snapshot = result["source_snapshot"]
        require(snapshot["flows"] == args.rows, "Observation count changed")
        require({v["currency"]: v["amount"] for v in snapshot["amount_totals"]} == controls(args.rows),
                "Incorrect exact currency totals")
        return {"digest": sha256(json.dumps(result, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                "amount_totals": snapshot["amount_totals"], "records": snapshot["flows"],
                "algorithms": {name: result[name]["count"] for name in result["algorithms"]}}

    def finish_identity():
        _accepted_identity(cid)

    def start_service():
        # Measure the first physical open inside the actual lifespan.
        # Recursive con() calls while installing views still belong to it.
        previous = db.con
        first = True

        def opening():
            nonlocal first
            if first:
                first = False
                return measure(stages, "startup_database", previous)
            return previous()

        db.con = opening
        try:
            lifecycle.enter_context(client)
        finally:
            db.con = previous
        require(not first, "The lifespan did not open the closed database")
        view = client.get("/api/v1/cases", params={"with_counts": "false"}).raise_for_status().json()
        require(any(str(row["id"]) == str(cid) for row in view["items"]), "Case absent at first read")

    def first_page():
        response = client.get(f"/api/v1/cases/{cid}/flows",
                              params={"granularity": "observations", "page_size": 20})
        page = response.raise_for_status().json()
        require(page["total"] == args.rows and len(page["items"]) == 20, "First ledger page incomplete")
        require(all(isinstance(item["id"], str) and isinstance(item["amount"], str)
                    for item in page["items"]), "Ledger precision contract changed")

    def background():
        from app.services import tracing, upgrade_reread
        # Startup enqueues comparisons asynchronously. Do not mistake the
        # interval before the startup thread enqueues anything for idle.
        for task in threading.enumerate():
            if task.name == "trace-refresh":
                task.join(7200)
                require(not task.is_alive(), "Startup trace refresh did not finish")
        upgrade_reread.wait_idle(7200)
        worker = upgrade_reread._worker
        require(worker is None or not worker.is_alive(), "Startup reread did not finish")
        finish_identity()
        require(not tracing.needs_refresh(cid), "Startup still owes trace work")

    try:
        if args.startup:
            # Start the real application lifespan against a closed seed.
            # No setup upload or old ledger state exists in this mode.
            with db._lock:
                from app import balance_chain
                balance_chain.release(db._con)
                db._con.close()
                db._con = None
            # Nested measurements can overlap the first read. Process CPU
            # includes activity on all threads. No timing replaces checking
            # the committed identity policy and the pending trace state.
            from app.services import tracing
            compare = account_identity._read_case
            refresh = tracing.refresh_all

            def compare_case(case):
                if case != cid:
                    return compare(case)
                return measure(stages, "startup_ledger_worker", lambda: compare(case))

            def refresh_cases(*a, **kw):
                return measure(stages, "startup_trace_refresh", lambda: refresh(*a, **kw))

            account_identity._read_case = compare_case
            tracing.refresh_all = refresh_cases
            try:
                measure(stages, "startup_to_case_list", start_service)
                measure(stages, "startup_first_page", first_page)
                measure(stages, "startup_background", background)
                measure(stages, "startup_settled_page", first_page)
            finally:
                account_identity._read_case = compare
                tracing.refresh_all = refresh
        if args.lifecycle:
            measure(stages, "database_open_generated", open_again)
            measure(stages, "database_reopen_unchanged", open_again)
        before = measure(stages, "analysis", read)
        if args.lifecycle:
            batch, source = measure(stages, "append", lambda: _append(client, cid, stages=stages))
            measure(stages, "identity_after_append", finish_identity)
            after = db.q_raw("""select count(*) n,count(l.source_id) linked,count(*) filter(where f.batch_id=?) added
                from flows f left join flow_sources l on l.case_id=f.case_id and l.flow_id=f.id and l.source_id=?
                where f.case_id=?""", [batch, source, cid])
            require(after == [{"n": args.rows + 3, "linked": 3, "added": 3}], "Append was not exclusive and linked")
            measure(stages, "reopen_after_append", open_again)
            require(db.q_raw("select count(*) n from flows where case_id=? and batch_id=?", [cid, batch]) == [{"n": 3}],
                    "Appended data changed when reopened")
            measure(stages, "withdraw", lambda: client.delete(f"/api/batches/{batch}",
                    params={"case_id": cid}).raise_for_status())
            measure(stages, "identity_after_withdraw", finish_identity)
            measure(stages, "reopen_after_withdraw", open_again)
            require(not db.q_raw("select 1 from flow_sources where case_id=? and source_id=?", [cid, source]),
                    "Retired link still present")
            require(measure(stages, "analysis_after_withdraw", read) == before,
                    "Withdrawal did not restore the complete analysis")
        require(identity == identity_of_run(), "Sources changed during measurement")
        return {"schema": "fundstrace.synthetic-ledger.v1", "artificial_input": True,
                "journaled_base": args.tied_ledgers, "same_instant_records": simultaneous,
                "source": identity, "environment": environment(),
                "native": getattr(native.module, "SOURCES", None), "threads": args.threads,
                "native_dispatches": dispatches, "native_order_pages": physical_order_pages,
                "database_budget": db.q_raw("select current_setting('memory_limit') as cap")[0]["cap"],
                "application_lifespan": args.startup,
                "measurement": "process high-water RSS is cumulative, not a per-step allocation",
                "results": before, "stages": stages}
    finally:
        analysis_book.Book.run = run
        if orders is not None:
            event_resolution.analysis_orders = orders
        lifecycle.close()
        client.close()
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1_600_000)
    parser.add_argument("--threads", type=int, choices=range(1, 9), default=1)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tied-ledgers", action="store_true",
                        help="Generate registered records, running balances and dense simultaneous postings")
    parser.add_argument("--reference", action="store_true", help="Independent Python reader (source checkout only)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--lifecycle", action="store_true", help="Include database reopen, three-row append and withdrawal")
    mode.add_argument("--startup", action="store_true", help="Open the generated database through application startup and check its background work")
    args = parser.parse_args()
    if not 100 <= args.rows <= 10_000_000 or args.output.exists() or not args.output.parent.is_dir():
        parser.error("choose 100 to 10,000,000 rows and a new output in an existing directory")
    if "app.db" in sys.modules:
        parser.error("run as a separate process")
    with tempfile.TemporaryDirectory(prefix="synthetic-large-") as work:
        record = _run(args, Path(work).resolve())
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(record, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
