"""A cold refresh may prove no account loop before projecting endpoints."""
import pytest

from app import native, own_transfers


def _rows(case):
    return [
        (case, 1, "SYN-A", "SYN-B", "SYN-A"),
        (case, 2, "SYN-C", "SYN-A", "SYN-A"),
        (case, 3, "000", "SYN-Z", "SYN-Z"),
        (case, 4, "SYN-A", None, "SYN-A"),
        (case, 5, "", "", "SYN-ABSENT"),
    ]


def _add(con, rows):
    con.executemany("""insert into flows(case_id,id,payer_account,payee_account,self_account,
                       trade_time,amount,balance,currency)
      values(?,?,?,?,?,'2042-05-08 08:00:00',7.01,75.30,'CNY')""", rows)


def test_distinct_raw_ends_need_no_alias_view_before_the_first_read(database, make_case, monkeypatch):
    case = int(make_case("SYN original book"))
    other = int(make_case("SYN other book"))
    with database.transaction() as con:
        _add(con, _rows(case) + [(other, 7, "SYN-A", "SYN-A", "SYN-A")])
        con.execute("insert into flow_source_cards values(?,1,'payer','SYN-A','SYN-CARD')", [case])
        monkeypatch.setattr(own_transfers, "_RAW_PROBE_MIN", 1, raising=False)
        looked = []
        lookup = database.ledger_keys

        def observed(cid):
            looked.append(cid)
            return lookup(cid)

        monkeypatch.setattr(database, "ledger_keys", observed)
        assert not own_transfers._find(con, case)
        assert bool(looked) == (native.core is None)
        assert con.execute("select count(*) from own_transfers where case_id=?", [case]).fetchone() == (0,)
        looked.clear()
        own_transfers._find(con)
        assert looked and all(k is None for k in looked)


@pytest.mark.parametrize("alteration", ["direct", "payer", "payee", "spelling", "partial", "typed", "judged"])
def test_each_live_origin_of_equal_ends_still_requires_the_regular_lookup(
        database, make_case, monkeypatch, alteration):
    case = int(make_case("SYN live aliases"))
    monkeypatch.setattr(own_transfers, "_RAW_PROBE_MIN", 1)
    with database.transaction() as con:
        _add(con, _rows(case))
        assert own_transfers._distinct_ends(con, case)
        if alteration == "direct":
            _add(con, [(case, 8, "SYN-A", "SYN-A", "SYN-A")])
        elif alteration in ("payer", "payee"):
            card = "SYN-C" if alteration == "payer" else "SYN-B"
            con.execute("insert into flow_source_cards values(?,1,'payer','SYN-A',?)", [case, card])
        elif alteration == "spelling":
            con.execute("insert into account_spellings values(?,'SYN-B','SYN-A')", [case])
        elif alteration == "partial":
            con.execute("insert into account_partials values(?,1,'SYN-B','SYN-A','SYN')", [case])
        elif alteration == "typed":
            con.execute("""insert into resolved_endpoints(case_id,flow_id,role,entity_id,state,reason)
                values(?,1,'payee','SYN-A','accepted','SYN')""", [case])
        else:
            con.execute("insert into mirror_card_aliases values(?,'SYN-B','SYN-A','SYN-judgment')", [case])
        assert not own_transfers._distinct_ends(con, case)
        assert not own_transfers._distinct_ends(con, None)
        assert con.execute("""select count(*) from ledger_key_flows where case_id=?
           and payer_account=payee_account and payer_account<>''""", [case]).fetchone() == (1,)


def test_last_card_and_oversize_scope_are_not_samples(database, make_case, monkeypatch):
    case = int(make_case("SYN bounded card book"))
    monkeypatch.setattr(own_transfers, "_RAW_PROBE_MIN", 1)
    monkeypatch.setattr(own_transfers, "_PROBE_CARDS", 2)
    with database.transaction() as con:
        _add(con, _rows(case))
        for n in (1, 2, 3):
            con.execute("insert into flow_source_cards values(?,1,'payer','SYN-A',?)", [case, "SYN-CARD-"+str(n)])
            assert own_transfers._distinct_ends(con, case) == (n <= 2)
        con.execute("delete from flow_source_cards where case_id=? and own_card<>'SYN-CARD-1'", [case])
        con.execute("insert into flow_source_cards values(?,1,'payer','SYN-A','SYN-B')", [case])
        assert not own_transfers._distinct_ends(con, case)
        con.execute("delete from flow_source_cards where case_id=? and own_card='SYN-B'", [case])
        assert own_transfers._distinct_ends(con, case)
