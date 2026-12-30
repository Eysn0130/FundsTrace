"""Only the first stated counterparty number can support an internal movement."""

from app import native, own_transfers


def test_whole_mentions_keep_the_order_of_the_original_cells(database, make_case, monkeypatch):
    case, other = int(make_case("SYN cells")), int(make_case("SYN neighbour"))
    # Account, card, joined and their three counterparts. The independent
    # expectation is a set of row positions, never a decision to fold.
    cells = [
        (("SYN1", "", None), ("SYN1", "", None)),
        (("SYN2", "SYN1", ""), ("SYN1", "", None)),
        (("N/A", "SYN2", "SYN3"), ("", "SYN2", "SYN3")),
        (("0-0", " / ", "SYN3"), (None, "SYN4", "SYN3")),
        (("SYN**5", "SYN5", None), ("SYN**5", "SYN5", None)),
        (("1.2E+5", "SYN6", None), ("1.2E+5", "SYN6", None)),
        (("无", None, "SYN7"), ("SYN7", None, "")),
        ((None, "", "SYN8"), ("syn8", "SYN9", None)),
        (("SYN9", None, "SYN8"), ("", "SYN8", None)),
        (("SYN", "SYN2", None), ("SYN", "SYN2", None)),
        (("0.00", "0.00", ""), (None, "0.00", None)),
        (("SYN12", "", "SYN12"), ("SYN12", "SYN12", "SYN12")),
    ]
    with database.transaction() as con:
        def add(cid, src, pos, pair):
            con.executemany("""insert into import_identity_cells(case_id,source_id,record_no,side,
                               account_value,card_value,joined_value) values (?,?,?,?,?,?,?)""",
                            [(cid, src, pos, side, *row) for side, row in zip(("counter", "self"), pair)])
            con.execute("insert into flow_sources values (?,?,?,?,'accepted')", [cid, src, pos, pos])
        for i, item in enumerate(cells, 1):
            add(case, "SYN-A", i, item)
        add(other, "SYN-B", 2, cells[0])
        # Self cells from another file at position two cannot qualify the
        # first file. A second witness for position one is still one row.
        add(case, "SYN-C", 2, (("SYN4", "", ""), ("SYN2", "", "")))
        add(case, "SYN-C", 1, cells[0])
        con.execute("""insert into flow_sources values (?, 'SYN-A', 13, 13, 'accepted')""", [case])
        con.execute("""insert into import_records values
            (?, 'SYN-A', 13, 'SYN.csv', 13, 'SYN-13', 'accepted', '', '{"own_account_direction":"out"}')""", [case])

        def mentions(cid):
            own_transfers._reported(con, cid)
            return con.execute("select case_id,flow_id from _own_reported order by all").fetchall()

        expected = [(case, n) for n in (1, 3, 4, 7, 12, 13)]
        for cid, wanted in ((case, expected), (None, sorted(expected + [(other, 2)]))):
            with monkeypatch.context() as control:
                control.setattr(native, "core", None)
                assert mentions(cid) == wanted
            assert mentions(cid) == wanted
        con.execute("update import_identity_cells set account_value='SYN2' where case_id=? and side='counter'"
                    " and record_no=1", [case])
        assert mentions(case) == expected[1:]
