"""case_effective_flows(case) is effective_flows filtered to that case, computed from the case alone."""
from app import db


def _same(case_id):
    view = db.q_raw("select * from effective_flows where case_id=? order by id", [case_id])
    macro = db.q_raw("select * from case_effective_flows(?) order by id", [case_id])
    source = db.q_raw("select * from source_effective_flows where case_id=? order by id", [case_id])
    scoped = db.q_raw("select * from case_source_effective_flows(?) order by id", [case_id])
    return view == macro and source == scoped, len(view)


def test_one_case_reads_as_the_whole_filtered(database, make_case):
    first, second = make_case("SYN scope one"), make_case("SYN scope two")
    for cid, amount in ((first, 10), (second, 20)):
        database.x("""insert into flows(case_id,trade_time,payer_account,payee_account,self_account,amount,currency)
            values (?,timestamp '2026-01-01 09:00:00','SYN-A','SYN-B','SYN-A',?,'CNY'),
                   (?,timestamp '2026-01-01 10:00:00','','','SYN-A',?,'CNY')""", [cid, amount, cid, amount])
    for cid in (first, second):
        same, count = _same(cid)
        assert same and count == 2
