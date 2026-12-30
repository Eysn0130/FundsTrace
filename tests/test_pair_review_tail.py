"""Dense synthetic review pages beyond the first million alternatives."""
from contextlib import nullcontext
from datetime import datetime
from decimal import Decimal
from hashlib import sha256

from benchmarks import upgrade_dense
from app import db, same_side_pairs
from test_booking_clocks import _settled
from test_cross_source_support import register
from test_mirror_free_text_orders import A, B, book


class _Totals:
    def __init__(self):
        self.totals = {}

    def write(self, key, **counts):
        self.totals[key] = counts

    def stage(self, name):
        return nullcontext()


def _limits(client, url, total):
    assert client.get(url, params={"offset": -1}).status_code == 422
    assert client.get(url, params={"limit": 65}).status_code == 422
    assert client.get(url, params={"offset": 2**53}).status_code == 422
    for offset in (total, 2**53-1):
        end = client.get(url, params={"offset": offset, "limit": 1}).raise_for_status().json()
        assert end["items"] == [] and end["total"] == total and end["offset"] == offset


def test_every_close_clock_remains_reachable(client, make_case):
    width = 1001
    case = int(make_case("SYN close clocks"))
    for sheet in upgrade_dense.tables("adjacent", width):
        register(client, case, sheet)
    _settled(case)
    totals = _Totals()
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert upgrade_dense.verify(case, client, {"variant": "adjacent", "width": width}, totals, stats) == 2002
    assert totals.totals["competition"] == {"questions": 1, "intended": 1_002_001}
    [group] = same_side_pairs.undecided_groups(case)
    url = f"/api/v1/cases/{case}/same-side-groups/{group['group_key']}/pairs"
    _limits(client, url, width*width)


def test_every_opposite_side_remains_reachable(client, make_case):
    case = int(make_case("SYN adjacent ledgers"))
    # Distinct postings on both sides, one more debit and no unique
    # partner. The complete relation outgrows the suggestion table.
    width = 2050
    sources = [
        book("SYN-out.csv", A, B, "借", [("2042-01-02 10:00:00", "100.00", f"{500000-100*i}.00", "转账")
                                       for i in range(width+1)]),
        book("SYN-in.csv", B, A, "贷", [("2042-01-02 10:10:00", "100.00", f"{100+100*i}.00", "转账")
                                      for i in range(width)])]
    for source in sources:
        register(client, case, source)
    _settled(case)
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert stats["flows"] == 2*width+1
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "410100.00"}]
    [group] = db.q_raw("select group_key,oversize from mirror_groups where case_id=?", [case])
    assert group["oversize"]
    rows = db.q_raw("""select l.flow_id,r.source_row,s.sha256,f.self_account,f.payer_account,f.payee_account,
            f.amount,f.balance,f.currency,f.trade_time,f.trade_no,g.side,z.kept_id
          from flow_sources l join import_source_operations o using (case_id,source_id)
          join import_sources s using (case_id,source_id)
          join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
          join flows f on f.id=l.flow_id and f.case_id=l.case_id
          join mirror_group_members g on g.flow_id=f.id and g.case_id=f.case_id
          left join fact_fold_members z on z.case_id=f.case_id and z.flow_id=f.id
          where o.active and l.case_id=? and g.group_key=? order by g.side,r.source_row""", [case, group["group_key"]])
    assert len(rows) == len({r["flow_id"] for r in rows}) == 2*width + 1
    ids = {"payer": [], "payee": []}
    digests = [sha256(data).hexdigest() for _, data in sources]
    for row in rows:
        payer = row["side"] == "payer"
        own, stamp, digest = (A, datetime(2042, 1, 2, 10), digests[0]) if payer else (
            B, datetime(2042, 1, 2, 10, 10), digests[1])
        members = ids[row["side"]]
        i = len(members)
        expected = 500000-100*i if payer else 100+100*i
        assert (row["source_row"], row["sha256"], row["self_account"], row["payer_account"], row["payee_account"],
                row["amount"], row["balance"], row["currency"], row["trade_time"], row["trade_no"], row["kept_id"]) == (
            i+2, digest, own, A, B, Decimal("100"), Decimal(expected), "CNY", stamp, f"{own}-LOCAL-{i+1:04d}", None)
        members.append(row["flow_id"])
    assert len(ids["payer"]) == width+1 and len(ids["payee"]) == width
    url = f"/api/v1/cases/{case}/mirror-groups/{group['group_key']}/pairs"
    total = width*(width+1)
    for offset in (0, 1_000_001, total-3):
        page = client.get(url, params={"offset": offset, "limit": 64}).raise_for_status().json()
        assert page["total"] == total and page["offset"] == offset
        assert len(page["items"]) == min(64, total-offset)
        for index, pair in enumerate(page["items"], offset):
            i, j = divmod(index, width)
            assert not pair["suggested"] and pair["judged"] is None
            assert [(int(pair[s]["id"]), pair[s]["source_row"]) for s in ("payer", "payee")] == [
                (ids["payer"][i], i+2), (ids["payee"][j], j+2)]
    _limits(client, url, total)
