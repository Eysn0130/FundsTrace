"""Disjoint synthetic bank exports with known cross-file competition."""
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256

from .runner import require

MODES = ("adjacent", "simultaneous", "distinct")
HEADER = "交易时间,本方账号,对方账号,借贷标志,交易金额,交易流水号,余额,币种"
OWN, PEER = "9902000000010071", "9902000000010072"
EPOCH = datetime(2042, 9, 10, 12, 0, 1)


def _when(i, side, mode):
    if mode == "simultaneous":
        return EPOCH + timedelta(seconds=41*side)
    if mode == "distinct":
        return EPOCH + timedelta(seconds=i//8)
    # All cross-source separations are positive and under 15 minutes.
    # Even/odd seconds keep the two clocks apart, with no partial second
    # at a whole second. Each document contains each instant only once.
    return EPOCH + timedelta(seconds=2*(i % 400)+side, milliseconds=i//400+1)


def _ref(i, side):
    return str(731569334567789011 + 21797*(2*i+side))


def tables(mode, width):
    require(mode in MODES and 1 <= width <= 390000, "Invalid synthetic clock range")
    for source in range(2):
        rows = [HEADER]
        for i in range(width):
            clock = _when(i, source, mode)
            serial = balance = ""
            if mode == "distinct":
                serial = _ref(i, source)
                cents = 1000000000 - (2*i + 1 + source)*1234
                balance = f"{cents // 100}.{cents % 100:02d}"
            rows.append(f"{clock},{OWN},{PEER},借,12.34,{serial},{balance},CNY")
        yield f"SYN-clock-{source}.csv", ("\n".join(rows)+"\n").encode("utf-8")


def verify(case, client, spec, log, stats):
    """Every source row, every distinct effective ID and both pagination ends."""
    from app import db, same_side_pairs

    width, mode = spec["width"], spec["variant"]
    documents = {sha256(data).hexdigest(): side for side, (_, data) in enumerate(tables(mode, width))}
    amount = Decimal(1234*2*width)/100
    require((stats["flows"], stats["funds"]["observation_count"]) == (2*width, 2*width), "Lost payments")
    require([(x["currency"], Decimal(x["amount"])) for x in stats["amount_totals"]] == [("CNY", amount)],
            "Wrong payment total")
    source_ids = [[], []]
    with db.read_lock(), db.raw_rows("""select s.sha256,r.source_row,f.id,f.self_account,f.trade_time,
                f.amount,f.currency,f.balance,f.payer_account,f.payee_account,f.trade_no,coalesce(m.kept_id,f.id) kept
            from flow_sources fs join import_source_operations op using(case_id,source_id)
            join import_sources s using(case_id,source_id)
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
            left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id
            where fs.case_id=? and op.active order by r.source_row""", [case]) as rows:
        for row in rows:
            side = documents[row["sha256"]]
            ids = source_ids[side]
            i = len(ids)
            ids.append(row["id"])
            require(i < width and row["source_row"] == i+2 and row["id"] == row["kept"], "Source identity mismatch")
            ordinal = 2*i+side
            reference, balance = "", None
            if mode == "distinct":
                reference = str(731569334567789011+ordinal*21797)
                balance = Decimal("10000000.00") - Decimal("12.34")*(ordinal+1)
            require((row["self_account"], row["payer_account"], row["payee_account"], row["currency"], row["amount"],
                     row["trade_time"], row["trade_no"] or "", row["balance"]) ==
                    (OWN, OWN, PEER, "CNY", Decimal("12.34"), _when(i,side,mode), reference, balance),
                    "Payment differs from original")
    a, b = source_ids
    require(len(a)==len(b)==width and len(set(a+b))==2*width, "Lost physical observation")
    groups = same_side_pairs.undecided_groups(case)
    pairs = 0 if mode == "distinct" else width**2
    log.write("competition", questions=len(groups), intended=pairs)
    require(len(groups) == int(pairs>0), "Incorrect number of pending groups")
    if pairs:
        key = groups[0]["group_key"]
        url = f"/api/v1/cases/{case}/same-side-groups/{key}/pairs"
        members = db.q_raw("select flow_id from same_side_group_members where case_id=? and group_key=?", [case,key])
        require({r["flow_id"] for r in members} == set(a+b), "Incomplete pending group")
        # Under the product order the anchor is first. The other entries
        # follow stable flow IDs. Build only the expected page.
        owner = {flow:j for j,items in enumerate(source_ids) for flow in items}
        for anchor, offset in ((a[-1],0),(b[0],pairs//2),(None,max(0,pairs-2))):
            params = {"offset":offset, "limit":20}
            if anchor is not None:
                params["anchor"] = anchor
            with log.stage("review_page"):
                page = client.get(url, params=params).raise_for_status().json()
            require(page["total"]==pairs, "Incomplete competition")
            order = sorted(a+b, key=lambda k:(k!=anchor,k))
            sides = [[k for k in order if owner[k]==side] for side in range(2)]
            start, skip, expected = [0,0], offset, []
            for first in order:
                side = owner[first]
                start[side] += 1
                size = width - start[1-side]
                if size <= skip:
                    skip -= size
                    continue
                lo = start[1-side]+skip
                for second in sides[1-side][lo:lo+20-len(expected)]:
                    expected.append({first,second})
                if len(expected) == 20:
                    break
                skip = 0
            actual = [{int(item["left"]["id"]), int(item["right"]["id"])} for item in page["items"]]
            require(actual == expected and all(item["judged"] is None for item in page["items"]), "Wrong review page")
    log.write("truth", observations=2*width, payments=2*width, questions=len(groups), totals={"CNY":str(amount)},
              exposure=stats["funds"]["count"], exact=True)
    return 2*width


def _measure(width):
    """Microbenchmark only. Use upgrade_open for end-to-end timing."""
    import sys
    import time
    from unittest.mock import patch
    from app import booking_clocks as clocks, native

    def peak():
        if sys.platform.startswith("linux"):
            import resource
            return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
        return None

    require(0 < width <= 390000, "Invalid synthetic width")
    rows = [dict(own=OWN, peer=PEER, named="", amount=Decimal("12.34"), currency="CNY", paid=True,
                 utc=False, serial="", balance=None, moving=False, documents=frozenset((side,)),
                 moment=_when(i, side, "adjacent"), id=i+1+width*side, note="")
            for side in (0,1) for i in range(width)]
    rows.sort(key=lambda r:r["moment"])
    # Only skip the input queries and the source eligibility stage.
    # Never substitute the window function or the pair builder.
    with patch.multiple(clocks, _slots=lambda *a:[rows], _documents=lambda *a:True,
                        _midnight=lambda *a:None, _context=lambda *a:({},{})):
        before = peak()
        start = time.perf_counter(), time.process_time()
        options, runs = clocks.compare(1)
        wall, cpu = time.perf_counter()-start[0], time.process_time()-start[1]
        after = peak()
    represented = sum(len(runs.get(a,(a,))) * len(runs.get(b,(b,))) for a,b in options)
    require(represented == width*width and not any(options.values()), "Changed possible pairs")
    return dict(native=native.core is not None, width=width, blocks=len(options), pairs=represented,
                seconds=wall, cpu=cpu, process_peak_bytes=after,
                peak_growth_bytes=after-before if after is not None else None)


if __name__ == "__main__":
    import argparse
    import json

    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("--width", type=int, required=True)
    print(json.dumps(_measure(arguments.parse_args().width), sort_keys=True))
