"""Small two-book cases have the same identity proof as larger ones."""
import pytest

from app import native, own_transfers as own


class _Reads:
    def __init__(self, connection):
        self.connection = connection
        self.sources = []
        self.keys = 0

    def execute(self, sql, *args):
        if "sum(hash(" in sql and "payer_name,payee_name" in sql:
            self.sources.append(sql.split("from ")[-1].split()[0].split("(")[0])
        if "ledger_key_flows" in sql:
            self.keys += 1
        return self.connection.execute(sql, *args)


def _insert(con, cid):
    con.execute("""insert into flows(case_id,id,payer_account,payee_account,self_account,
            trade_time,amount,balance,currency)
        select ?,i,'SYN-A','SYN-B',if(i>44,'SYN-A','SYN-B'),timestamp '2041-05-05',
               1.01,cast(i as decimal(18,2)),'CNY' from range(1,89) r(i)""", [cid])
    con.execute("insert into statement_reversal_links values (?,1,45),(?,45,1)", [cid, cid])
    con.execute("insert into source_ledger_index(case_id,flow_id) values (?,2)", [cid])
    con.execute("update flows set amount=-0.02 where case_id=? and id=2", [cid])


@pytest.mark.parametrize("library", [False, True])
def test_only_the_full_source_rule_can_skip_the_cancellation_joins(database, make_case, library, monkeypatch):
    cid, other = int(make_case("SYN compact")), int(make_case("SYN neighbour"))
    selected = None if library else cid
    with database.transaction() as con:
        _insert(con, cid)
        probe = _Reads(con)
        for step in range(3):
            if step:
                con.execute("""insert into import_records values
                    (?, ?, 1, 'SYN.csv', 1, 'SYN-record', 'cancelled', 'SYN-reason', '{}')""",
                            [other if step == 1 else cid, "SYN-void-" + str(step)])
            with monkeypatch.context() as control:
                control.setattr(native, "core", None)
                expected = own._facts(con, own._INPUTS, selected)
            assert own._facts(probe, own._INPUTS, selected) == expected
            assert [v.split()[:2] for v in expected[cid].split(";") if v.strip().startswith("flows ")] == [
                ["flows", "85"]]
            short = bool(native.core) and (step == 0 or step == 1 and not library)
            if library:
                assert probe.sources == ["uncancelled_source_flows" if short else "source_effective_flows"]
            else:
                assert probe.sources == ["case_uncancelled_flows" if short else "case_source_effective_flows"]
            probe.sources.clear()


def test_a_small_book_must_check_the_last_row_and_withdraw_a_stale_move(database, make_case):
    cid = int(make_case("SYN re-evaluate"))
    with database.transaction() as con:
        _insert(con, cid)
        probe = _Reads(con)
        assert not own._find(probe, cid)
        assert (probe.keys == 0) == bool(native.core)
        con.execute("update flows set payee_account=payer_account where case_id=? and id=88", [cid])
        assert own._find(probe, cid)
        assert probe.keys
        assert con.execute("select flow_id from own_transfers where case_id=?", [cid]).fetchall() == [(88,)]
        con.execute("update flows set payee_account='SYN-B' where case_id=? and id=88", [cid])
        probe.keys = 0
        assert own._find(probe, cid)
        assert (probe.keys == 0) == bool(native.core)
        assert not con.execute("select 1 from own_transfers where case_id=?", [cid]).fetchall()
        assert not own._find(probe, cid)
