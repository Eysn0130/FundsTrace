"""Identical printed rows still mean individual payments absent other evidence."""
from decimal import Decimal
import json

import pytest

from app import db, native, same_side_pairs
from app.services import import_posting_overlap as overlap
from test_booking_clocks import EPOCH, _burst, _count, _id, _source
from test_cross_source_support import cold_reopen, register


@pytest.mark.skipif(native.core is None, reason="requires the current compute module")
def test_last_cell_of_the_last_page_matters(monkeypatch):
    def entry(i, *, member="SYN", region=1, columns=frozenset(), name="流水号", value="0001"):
        original = (region, False, ((name, ""), (value, None)), *([None]*7), columns)
        return {}, member, i, original

    first = [entry(i) for i in range(1024)]
    read = native.core.same_statement_page
    calls = []

    def page(anchor, rows):
        calls.append(len(rows))
        return read(anchor, rows)

    monkeypatch.setattr(native.core, "same_statement_page", page)
    assert overlap._identical_region(first + [entry(1024)])
    assert calls == [1024, 1]
    for change in (dict(member="SYN-other"), dict(region=2), dict(columns=frozenset([1])),
                   dict(name="指令号"), dict(value="1"), dict(value="0001 "), dict(value="０００１"),
                   dict(value=1), dict(value=None), dict(value="0001\0"), dict(name="")):
        assert not overlap._identical_region(first + [entry(1024, **change)])
    assert not overlap._identical_region(first + [({}, "SYN", 1024, None)])
    anchor = (("流水号", ""), ("0001", None))
    assert not read(anchor, [(anchor[0], ("0001",))])
    with pytest.raises(native.core.Declined):
        read(anchor, [anchor] * 1025)

    class Special(str):
        def __eq__(self, other):
            pytest.fail("must not invoke equality on foreign values")

    with pytest.raises(native.core.Declined):
        read(anchor, [(anchor[0], (Special("0001"), None))])


def test_same_instant_distinct_payments_have_every_source(client, make_case, database, monkeypatch):
    case = int(make_case("SYN repeated payments"))
    count = 33
    file = _source("burst", _burst(0, count, 0, 0))
    calls, pairs = [], []
    if native.core is not None:
        real = native.core.same_statement_page

        def page(anchor, rows):
            answer = real(anchor, rows)
            calls.append((answer, len(rows)))
            return answer

        monkeypatch.setattr(native.core, "same_statement_page", page)
    read = overlap._unmapped_relation

    def observe(*args):
        result = read(*args)
        pairs.append(result[0] if result else None)
        return result

    monkeypatch.setattr(overlap, "_unmapped_relation", observe)

    def check(sources):
        assert _count(client, case) == (33, {"CNY": "407.22"})
        assert same_side_pairs.undecided_count(case) == 0
        links = db.q_raw("""select l.source_id, l.source_row, r.source_row printed, r.details_json,
                f.id, f.trade_time, f.self_account, f.payer_account, f.payee_account, f.currency, f.amount
            from flow_sources l join import_records r on r.case_id=l.case_id and r.source_id=l.source_id
                and r.record_no=l.source_row
            join flows f on f.case_id=l.case_id and f.id=l.flow_id
            where l.case_id=? order by l.source_id,l.source_row""", [case])
        assert len(links) == len(sources)*count
        positions = {}
        for sid in sources:
            mine = [r for r in links if r["source_id"] == sid]
            assert [r["source_row"] for r in mine] == list(range(1, count+1))
            for n, r in enumerate(mine, 1):
                assert r["printed"] == n+1
                assert positions.setdefault(n, r["id"]) == r["id"]
                assert (r["trade_time"], r["self_account"], r["payer_account"], r["payee_account"],
                        r["currency"], r["amount"]) == (EPOCH, _id(1650), _id(1650), _id(1700), "CNY", Decimal("12.34"))
                if sid == sources[0]:
                    reason = json.loads(r["details_json"])["reason"]
                    assert reason.count("按各自原行分别登记") == 1
        assert len(set(positions.values())) == count
        return positions

    first = register(client, case, file)["source_id"]
    positions = check([first])
    assert set(pairs) == {"apart"}
    if native.core is not None:
        assert calls and set(calls) == {(True, count)}
        assert len(pairs) == len(calls)*count
    else:
        assert len(pairs) >= count*(count-1)
    cold_reopen(database)
    assert check([first]) == positions
    second = register(client, case, file)["source_id"]
    assert first != second
    assert check([first, second]) == positions


@pytest.mark.parametrize("kind", ["one", "first", "last", "remark"])
def test_every_late_rival_and_proven_reprint_keeps_its_exact_rows(client, make_case, kind):
    from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _table

    case = int(make_case("SYN rival after a burst"))
    size = 21
    rival = {"first": 0, "last": size-1}.get(kind)
    labels = ["PAY0002" if i == rival else "PAY0001" for i in range(size)]
    if kind == "remark":
        header = [*PAYMENT_HEAD, "摘要", "客户备注"]
        items = [[*PAYMENT_ROW, "SYN", "different" if i == size-1 else "same"] for i in range(size)]
        expected = list(range(size))
    else:
        header = [*PAYMENT_HEAD, "本笔支付唯一编号"]
        items = [[*PAYMENT_ROW, serial] for serial in labels]
        expected = labels
    data = _table([header, *items], "csv")
    upload = register(client, case, ("SYN-instructions.csv", data))
    count = len(set(expected))
    assert _count(client, case) == (count, {"CNY": f"{100*count}.00"})
    assert same_side_pairs.undecided_count(case) == 0
    rows = db.q_raw("""select l.source_row, r.source_row printed, f.id, f.amount, f.payer_account,
               f.payee_account, f.currency from flow_sources l
        join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
        join flows f on f.case_id=l.case_id and f.id=l.flow_id
        where l.case_id=? and l.source_id=? order by l.source_row""", [case, upload["source_id"]])
    by_label = {}
    assert len(rows) == size
    for i, (label, r) in enumerate(zip(expected, rows, strict=True)):
        assert by_label.setdefault(label, r["id"]) == r["id"]
        assert (r["source_row"], r["printed"], r["amount"], r["payer_account"], r["payee_account"], r["currency"]) == (
            i+1, i+2, Decimal("100.00"), "SYN-PAY-A", "SYN-PAY-B", "CNY")
    assert len(set(by_label.values())) == count
