"""Verify the public, entirely synthetic network. Python 3.10+, standard library only."""
from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "samples" / "S-1024.csv"
DIGEST = "c9ce97a463efecca25cf660524f760a730040130aabb871ddb95d44744fbc40b"
HUB, NEXT = "TW-40244", "TW-12583"


@dataclass(frozen=True)
class Payment:
    row: int
    ref: str
    time: datetime
    payer: str
    payee: str
    cents: int


def check(ok: bool, what: str) -> None:
    if not ok:
        raise ValueError(what)


def parse(data: bytes) -> tuple[dict[str, str], list[Payment]]:
    source = data.replace(b"\r\n", b"\n")
    check(hashlib.sha256(source).hexdigest() == DIGEST, "Unexpected synthetic CSV")
    reader = csv.reader(io.StringIO(source.decode("utf-8-sig")), strict=True)
    check(next(reader) == "交易流水号 交易时间 本方户名 本方账号 对方户名 对方账号 收支标志 交易金额 币种 摘要".split(), "Columns")
    names: dict[str, str] = {}
    payments = []
    for line, record in enumerate(reader, 2):
        ref, stamp, left, a, right, b, side, total, unit, _ = record
        check(line == reader.line_num and a != b, "Source row")
        time = datetime.fromisoformat(stamp)
        check(bool(re.fullmatch(f"TW-{time:%m%d}-[0-9]{{5}}", ref)), "Transaction reference")
        check(all(v and v[0] not in "=+-@\t" for v in record), "CSV cell")
        for key, label in ((a, left), (b, right)):
            check(bool(re.fullmatch("TW-[0-9]{5}", key)), "Synthetic account")
            check(names.setdefault(key, label) == label, "Unexpected alias")
        check(side in ("收入", "支出") and unit == "CNY", "Direction or currency")
        payer, payee = (a, b) if side == "支出" else (b, a)
        check(bool(re.fullmatch(r"[0-9]+\.[0-9]{2}", total)), "Precision")
        payments.append(Payment(line, ref, time, payer, payee, int(Decimal(total) * 100)))
    return names, payments


def verify(data: bytes) -> None:
    names, payments = parse(data)
    check(len(names) == len(set(names.values())) == 1024, "Accounts")
    check(len({p.ref for p in payments}) == len(payments) == 1202, "Transactions")
    check(len({(p.payer, p.payee) for p in payments}) == 1065, "Directed pairs")
    check(all(a.time < b.time for a, b in zip(payments, payments[1:])), "Time order")
    check(str(payments[0].time) == "2026-04-07 08:04:00", "First row")
    check(str(payments[-1].time) == "2026-04-28 17:10:09", "Last row")
    incoming: Counter[str] = Counter()
    outgoing: Counter[str] = Counter()
    for p in payments:
        incoming[p.payee] += p.cents
        outgoing[p.payer] += p.cents
    check(incoming.total() == outgoing.total() == 1_088_274_085, "CNY, one entry per payment")
    check((incoming + outgoing).most_common(2) == [(HUB, 327_166_747), (NEXT, 93_479_594)], "Turnover")
    check((names[HUB], names[NEXT]) == ("亭岫联运", "霜亭仓储"), "Focus")
    received = [p for p in payments if p.payee == HUB]
    sent = [p for p in payments if p.payer == HUB]
    check((len(received), len(sent)) == (6, 5), "Hub payments")
    check(len({p.payer for p in received} | {p.payee for p in sent}) == 10, "Counterparties")
    check((incoming[HUB], outgoing[HUB]) == (184_629_813, 142_536_934), "Hub totals")
    check(incoming[HUB] - outgoing[HUB] == 42_092_879, "Net inflow, not an account balance")
    sources: Counter[str] = Counter()
    targets: Counter[str] = Counter()
    for p in received:
        sources[names[p.payer]] += p.cents
    for p in sent:
        targets[names[p.payee]] += p.cents
    check(sources.most_common(1) == [("柏塘供应链", 52_057_760)], "Top payer")
    check([(p.row, p.cents) for p in received if p.payer == "TW-26275"] ==
          [(427, 47_987_862), (528, 4_069_898)], "Both source rows")
    check(targets.most_common() == [
        ("映泉冷链", 43_205_236), ("霜亭仓储", 36_127_992), ("翰河冷链", 30_648_201),
        ("滩河物联", 28_110_848), ("朔塘仓储", 4_444_657),
    ], "Payments by recipient")
    top = sum(value for _, value in targets.most_common(3))
    share = Decimal(top) * 100 / outgoing[HUB]
    check(top == 109_981_429 and round(share, 2) == Decimal("77.16"), "Share of outgoing value")
    leg = [p for p in payments if p.payee == NEXT]
    check(len(leg) == 1 and leg[0] in sent, "Single observed receipt")
    link = leg[0]
    check((link.row, link.ref, str(link.time)) == (443, "TW-0418-65446", "2026-04-18 08:26:36"), "Receipt")
    transfers = [p for p in payments if p.payer == NEXT]
    check((len(transfers), len({p.payee for p in transfers}), outgoing[NEXT]) ==
          (12, 9, 57_351_602), "Second account")
    before = [(p.row, p.cents) for p in transfers if p.time < link.time]
    check(before == [(432, 5_091_816)], "A payment predates the receipt")
    later = [p for p in transfers if p.time > link.time]
    check(len(later) == 11 and sum(p.cents for p in later) == 52_259_786, "Subsequent activity")
    print("1,202 transactions · 1,024 accounts · 1,065 directed pairs · CNY")
    print(f"亭岫联运 · top three recipients {top / 100:,.2f} / {outgoing[HUB] / 100:,.2f} = {share:.2f}%")
    print("霜亭仓储 · row 432 precedes row 443. The source of later payments is undetermined.")


if __name__ == "__main__":
    verify(SOURCE.read_bytes())
