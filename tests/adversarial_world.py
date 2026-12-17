"""Adversarial truth-based generator for two-ledger same-pair folding and trace scoring (P0-M, v21).

A cell is a small world on its own accounts: true transfers between 甲 and 乙 (each with its payer and payee
booking instants), rendered into each party's own ledger with perturbations. Everything rendered is
recorded in a manifest (file, physical row) -> (transfer, side), so after the ordinary import the program's
folds and trace scores can be read back against the truth without reading serials, which are perturbed.

World axioms the program may rely on (coordinator 2026-12-11): W2 a declared serial or scoped reference is
unique to one transfer; W3/W3t the two sides of a transfer are booked within 120 seconds (cross-day entries
up to ten days); C the payee books no earlier than 30 seconds before the payer (advisor 2026-12-16, read
only where both sides write seconds on one time basis); W5 a closed balance chain has no missing rows, unless another imported original shows one
may be missing. A cell that breaks an axiom carries the axiom's name in `outside`; its violations are reported
separately and fail the same gate as every other wrong pairing.
"""
from __future__ import annotations

import csv
import io
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

HEAD = "交易时间 本方账号 本方户名 对方账号 对方户名 借贷标志 交易金额 余额 币种 交易流水号 交易类型 摘要".split()
BASE = datetime(2041, 3, 2, 10, 0, 0)

# Each dimension's first value is its "off" value.
DIMENSIONS = {
    "count": (1, 2, 3),                       # transfers 甲 -> 乙 of the same amount
    "delay": ("near", "same", "edge120", "over120ms", "over121", "cross", "days", "far", "early30", "early31",
              "early_days", "early_far"),
    "spacing": ("apart", "close", "same_second", "minutes"),
    "precision": ("sec", "ms", "min", "date", "zero", "mixed"),
    "basis": ("bare", "offset", "far_offset"),
    "serial": ("system", "local", "blank", "swap", "batch", "short"),
    "witness": ("none", "names_true", "names_other", "reused"),
    "summary": ("empty", "plain", "batch_num", "unified", "channel", "labels_cn", "labels_latin", "order_tag"),
    "omit": ("none", "excerpt", "excerpt_swap", "net_zero", "chain_break", "edge_gap"),
    "tie": ("no", "yes", "cycle"),
    "split": ("no", "yes"),
    "balance": ("yes", "no"),
    "bookends": ("yes", "no"),
    "other_currency": ("no", "ends"),
    "reuse": ("none", "early", "late", "inside", "relation"),   # a ledger writing one serial on other postings
}
NEAR_DELAYS = {"near": (3, 60), "same": (0, 0), "edge120": (120, 120), "over120ms": (120.8, 120.8),
               "over121": (121, 121), "early30": (-30, -1), "early31": (-90, -31),
               "early_far": (-135, -125)}


@dataclass
class Row:
    account: str            # own account (ledger)
    peer: str
    sign: str               # 借 (out) or 贷 (in)
    amount: Decimal
    currency: str
    instant: datetime       # true booking instant on this ledger's clock (wall clock, +08:00)
    serial: str = ""
    summary: str = ""
    transfer: int | None = None   # truth: transfer number, None for bookends and filler
    side: str = ""                # "payer" / "payee"
    hidden: bool = False          # booked but not rendered
    balance: Decimal | None = None
    shown: str = ""               # rendered time cell


@dataclass
class Cell:
    number: int
    values: dict
    transfers: list = field(default_factory=list)   # [(number, payer_instant, payee_instant)]
    rows: list = field(default_factory=list)
    outside: set = field(default_factory=set)       # axioms the construction breaks

    def account(self, role):
        return f"SYN-{self.number:05d}-{role}"


def _stamp(instant, precision, basis):
    if precision == "date":
        text = instant.strftime("%Y-%m-%d")
    elif precision == "zero":
        text = instant.strftime("%Y-%m-%d 00:00:00")
    elif precision == "min":
        text = instant.strftime("%Y-%m-%d %H:%M")
    elif precision == "ms":
        text = instant.strftime("%Y-%m-%d %H:%M:%S.") + f"{instant.microsecond // 1000:03d}"
    else:
        text = instant.strftime("%Y-%m-%d %H:%M:%S")
    if basis == "bare" or precision in {"date"}:
        return text
    if basis == "offset":
        return text + "+08:00"
    # far_offset: the same instant written in UTC.
    return _stamp(instant - timedelta(hours=8), precision, "bare") + "+00:00"


def build(number, values, rng):
    """One cell from its dimension values; deterministic for (number, values, rng state)."""
    cell = Cell(number, dict(values))
    a, b, z = cell.account("A"), cell.account("B"), cell.account("Z")
    amount = Decimal("100.00")
    count = values["count"]
    day = BASE + timedelta(days=(number % 300) * 3)   # cells sit apart in time, though accounts already do
    gap = {"apart": 40, "close": 8, "same_second": 0, "minutes": 150}[values["spacing"]]
    for index in range(count):
        paid = day + timedelta(seconds=index * gap, microseconds=100_000 * (index + 1) if values["precision"] == "ms" else 0)
        delay = values["delay"]
        if delay in NEAR_DELAYS:
            low, high = NEAR_DELAYS[delay]
            seconds = low if low == high else rng.uniform(low, high)
        elif delay == "cross":
            seconds = rng.uniform(0, 110) if index else 110
        elif delay == "days":
            seconds = 86400 * rng.choice((1, 2, 3)) + rng.uniform(-3600, 3600)
        elif delay == "early_days":
            seconds = -86400 * rng.choice((1, 2, 3)) + rng.uniform(-3600, 3600)
        else:
            seconds = 86400 * rng.choice((4, 6, 9))
        received = paid + timedelta(seconds=seconds)
        cell.transfers.append((index, paid, received))
    serials = _serials(cell, values, rng)
    notes = _summaries(cell, values)
    for index, paid, received in cell.transfers:
        payer_serial, payee_serial = serials[index]
        payer_note, payee_note = notes[index]
        cell.rows.append(Row(a, b, "借", amount, "CNY", paid, payer_serial, payer_note, index, "payer"))
        cell.rows.append(Row(b, a, "贷", amount, "CNY", received, payee_serial, payee_note, index, "payee"))
    _witness(cell, values, serials)
    _reuse(cell, values, rng)
    # Bookends a day before and after on each ledger, so a balance chain can close around the transfers.
    first = min(t[1] for t in cell.transfers) - timedelta(days=1)
    last = max(t[2] for t in cell.transfers) + timedelta(days=1)
    for own, tag in ((a, "A"), (b, "B")) if values["bookends"] == "yes" else ():
        cell.rows.append(Row(own, z, "借", Decimal("2.00"), "CNY", first - timedelta(days=1), f"SYN-{number:05d}-{tag}-FIRST"))
        cell.rows.append(Row(own, z, "借", Decimal("1.00"), "CNY", first, f"SYN-{number:05d}-{tag}-HEAD"))
        cell.rows.append(Row(own, z, "贷", Decimal("1.00"), "CNY", last, f"SYN-{number:05d}-{tag}-TAIL"))
    if values["tie"] == "yes":
        # Another record of 甲 in the very second of the first payment, either side of it in truth.
        paid = cell.transfers[0][1]
        cell.rows.append(Row(a, z, "借", Decimal("7.00"), "CNY", paid + timedelta(microseconds=rng.choice((-1, 1)) * 300_000
                                                                                   if paid.microsecond >= 300_000 else 300_000),
                             f"SYN-{number:05d}-A-TIE"))
    if values["tie"] == "cycle":
        # In the second of the first payment 甲 also takes the amount in from 丙 and pays it back: the
        # same-second rows close in more than one order, so the place of the payment to 乙 is not fixed.
        paid = cell.transfers[0][1]
        cell.rows.append(Row(a, z, "贷", amount, "CNY", paid, f"SYN-{number:05d}-A-LOOPIN"))
        cell.rows.append(Row(a, z, "借", amount, "CNY", paid, f"SYN-{number:05d}-A-LOOPOUT"))
    if values["other_currency"] == "ends":
        for own, tag in ((a, "A"), (b, "B")):
            for when, sign in ((first + timedelta(hours=1), "借"), (last - timedelta(hours=1), "贷")):
                cell.rows.append(Row(own, z, sign, Decimal("1.00"), "USD", when, f"SYN-{number:05d}-{tag}-USD{sign}"))
    _omit(cell, values, rng)
    _balances(cell)
    _render_times(cell, values, rng)
    _axioms(cell)
    return cell


def _ordered(rows):
    return sorted(rows, key=lambda row: (row.instant, row.sign != "贷"))


def _axioms(cell):
    if any((paid - received).total_seconds() > 30 for _, paid, received in cell.transfers):
        cell.outside.add("C")
    if any(abs((received - paid).total_seconds()) > 120 and (received - paid).days < 1 for _, paid, received in cell.transfers):
        cell.outside.add("W3")
    """W5: a run of hidden rows between two shown rows of one ledger and currency nets to zero, so the
    printed balances still chain. W2: serials equal across two different transfers with no visible
    counter-evidence (a crossing of the shown time order, a summary naming the true payment)."""
    if cell.values["balance"] == "yes":
        for own in {row.account for row in cell.rows}:
            for currency in ("CNY", "USD"):
                run, seen, net = [], False, Decimal(0)
                for row in _ordered(r for r in cell.rows if r.account == own and r.currency == currency):
                    if row.hidden:
                        run.append(row)
                        net += row.amount if row.sign == "贷" else -row.amount
                        continue
                    if seen and run and net == 0:
                        cell.outside.add("W5")
                    seen, run, net = True, [], Decimal(0)
    payer = {row.serial: row for row in cell.rows if row.side == "payer" and not row.hidden and row.serial}
    payee = [row for row in cell.rows if row.side == "payee" and not row.hidden and row.serial]
    mixed = [(payer[row.serial], row) for row in payee if row.serial in payer and payer[row.serial].transfer != row.transfer]
    if not mixed:
        return
    if any(other != row.serial and other in row.summary for _, row in mixed for other in payer):
        return
    shown = lambda row: row.shown  # noqa: E731  equal precision on one ledger: text order is time order
    pairs = [(p, q) for p in payer.values() for q in payee if q.serial == p.serial]
    for p, q in pairs:
        for r, t in pairs:
            if shown(p) < shown(r) and shown(q) > shown(t):
                return
    cell.outside.add("W2")


def _serials(cell, values, rng):
    count = len(cell.transfers)
    mode = values["serial"]
    out = []
    for index in range(count):
        system = f"SYN-{cell.number:05d}-S{index + 1}"
        if mode == "system":
            out.append((system, system))
        elif mode == "local":
            out.append((f"SYN-{cell.number:05d}-P{index + 1}", f"SYN-{cell.number:05d}-R{index + 1}"))
        elif mode == "blank":
            out.append(("", ""))
        elif mode == "batch":
            out.append((f"SYN-{cell.number:05d}-BATCH", f"SYN-{cell.number:05d}-BATCH"))
        elif mode == "short":
            out.append((str(index + 1), str(index + 1)))
        else:  # swap: the payee's local serial equals another transfer's payer serial
            out.append((f"SYN-{cell.number:05d}-P{index + 1}", None))
    if mode == "swap":
        if count == 1:
            out[0] = (out[0][0], f"SYN-{cell.number:05d}-R1")
        else:
            out = [(payer, out[(index + 1) % count][0]) for index, (payer, _) in enumerate(out)]
    return out


LABELS_CN = ("春梅", "秋菊", "冬兰")
LABELS_LATIN = ("É", "È", "Ê")


def _summaries(cell, values):
    mode = values["summary"]
    out = []
    for index in range(len(cell.transfers)):
        text = {"empty": "", "plain": "转账", "batch_num": "薪酬代发批次202603", "unified": "统一代付",
                "channel": "渠道01代付", "labels_cn": f"本次付款指令：{LABELS_CN[index]}",
                "labels_latin": f"订单号 {LABELS_LATIN[index]}", "order_tag": f"订单号 PAY-{cell.number:05d}{index + 1}"}[mode]
        out.append((text, text))
    return out


def _witness(cell, values, serials):
    """A visible counter-evidence the payee ledger writes, used with swapped serials."""
    mode = values["witness"]
    if mode == "none" or len(cell.transfers) < 2:
        return
    payee = {row.transfer: row for row in cell.rows if row.side == "payee"}
    payer = {row.transfer: row for row in cell.rows if row.side == "payer"}
    if mode == "names_true":
        for index, row in payee.items():
            row.summary = f"本次付款行交易流水号 {payer[index].serial}"
    elif mode == "names_other":
        # A receipt names another payment's serial in its summary: that payment is not its pair.
        for index, row in payee.items():
            row.summary = f"本次付款行交易流水号 {payer[(index + 1) % len(payer)].serial}"
    elif mode == "reused":
        cell.rows.append(Row(cell.account("A"), cell.account("Z"), "借", Decimal("3.00"), "CNY",
                             cell.transfers[0][1] - timedelta(hours=2), payee[0].serial or "SYN-REUSED"))


def _reuse(cell, values, rng):
    """乙's ledger (and for ``relation`` both) writes the serial of the first transfer again on other postings
    (outside W2): a receipt from 丙 of the same amount 40 days before or after (``early``, ``late``); a true
    transfer of 甲 50 seconds after the first, its receipt writing the first receipt's serial (``inside``);
    ten more true transfers on the relation, 45 days apart, each side writing the first transfer's serials."""
    mode = values.get("reuse", "none")
    if mode == "none":
        return
    a, b, z = cell.account("A"), cell.account("B"), cell.account("Z")
    first = {row.side: row for row in cell.rows if row.transfer == 0}
    payee_serial = first["payee"].serial or f"SYN-{cell.number:05d}-REUSED"
    first["payee"].serial = payee_serial
    paid = cell.transfers[0][1]
    if mode in {"early", "late"}:
        when = paid + timedelta(days=-40 if mode == "early" else 40, seconds=rng.uniform(-60, 60))
        cell.rows.append(Row(b, z, "贷", Decimal("100.00"), "CNY", when, payee_serial))
        return
    extra = [(50, payee_serial, f"SYN-{cell.number:05d}-X1")] if mode == "inside" else [
        (86400 * 45 * k, payee_serial, first["payer"].serial or f"SYN-{cell.number:05d}-RP") for k in range(1, 11)]
    for offset, receipt, payment in extra:
        index = len(cell.transfers)
        sent = paid + timedelta(seconds=offset)
        received = sent + timedelta(seconds=30)
        cell.transfers.append((index, sent, received))
        cell.rows.append(Row(a, b, "借", Decimal("100.00"), "CNY", sent, payment, "", index, "payer"))
        cell.rows.append(Row(b, a, "贷", Decimal("100.00"), "CNY", received, receipt, "", index, "payee"))


def _omit(cell, values, rng):
    mode = values["omit"]
    transfer_rows = [row for row in cell.rows if row.transfer is not None]
    if mode == "excerpt" and len(cell.transfers) >= 2:
        # Each ledger shows one of the transfers, not the same one: M1.
        keep_payer, keep_payee = 0, 1
        for row in transfer_rows:
            row.hidden = (row.side == "payer" and row.transfer != keep_payer) or (row.side == "payee" and row.transfer != keep_payee)
    elif mode == "excerpt_swap" and len(cell.transfers) >= 2:
        for row in transfer_rows:
            row.hidden = row.transfer not in {0, 1} or (row.side == "payer") == (row.transfer == 1)
    elif mode == "net_zero":
        # Each ledger also booked an out-and-in of the same amount with 乙/甲 that neither shows: chains close.
        a, b = cell.account("A"), cell.account("B")
        paid = cell.transfers[0][1] + timedelta(seconds=17)
        for own, peer in ((a, b), (b, a)):
            cell.rows.append(Row(own, peer, "贷", Decimal("100.00"), "CNY", paid, hidden=True))
            cell.rows.append(Row(own, peer, "借", Decimal("100.00"), "CNY", paid + timedelta(seconds=1), hidden=True))
    elif mode == "edge_gap":
        # The record just before the window on 甲's ledger is missing: the chain does not reach the window.
        for row in cell.rows:
            if row.serial.endswith("-A-HEAD"):
                row.hidden = True
    elif mode == "chain_break":
        # One payer row of a transfer is missing and its balance gap shows: the chain does not close.
        victim = [row for row in transfer_rows if row.side == "payer"][-1]
        victim.hidden = True


def _balances(cell):
    for own in {row.account for row in cell.rows}:
        for currency in ("CNY", "USD"):
            booked = sorted((row for row in cell.rows if row.account == own and row.currency == currency),
                            key=lambda row: (row.instant, row.sign != "贷"))
            balance = Decimal("1000.00")
            for row in booked:
                balance += row.amount if row.sign == "贷" else -row.amount
                row.balance = balance


def _render_times(cell, values, rng):
    precision, basis = values["precision"], values["basis"]
    for row in cell.rows:
        mine = precision
        if precision == "mixed":
            mine = "date" if row.side == "payer" else "sec"
        if row.transfer is None and precision in {"min", "ms"}:
            mine = "sec"
        row_basis = basis
        if basis == "far_offset" and row.transfer is not None:
            row_basis = "bare"   # only far bookends carry an offset: S1
        row.shown = _stamp(row.instant, mine, row_basis)


def render(cells, balance):
    """CSV files for a set of cells: one per (ledger role, balance column) shape. Returns
    ({filename: bytes}, manifest {(filename, physical_row): (cell, transfer, side)})."""
    files, manifest = {}, {}
    for role in ("A", "B"):
        books = {}
        for cell in cells:
            own = cell.account(role)
            shown = sorted((r for r in cell.rows if r.account == own and not r.hidden), key=lambda r: (r.instant, r.sign != "贷"))
            # A ledger split over two files at its first transfer record (one ledger, two source files).
            cut = next((index for index, row in enumerate(shown) if row.transfer is not None), len(shown))
            for index, row in enumerate(shown):
                part = 2 if cell.values.get("split") == "yes" and index >= cut else 1
                books.setdefault(f"{role}{part}-{'bal' if balance else 'nobal'}.csv", []).append((cell, row))
        for name, entries in sorted(books.items()):
            buffer = io.StringIO(newline="")
            writer = csv.writer(buffer, lineterminator="\n")
            writer.writerow(HEAD)
            for physical, (cell, row) in enumerate(entries, 2):
                writer.writerow([row.shown, row.account, "合成甲" if role == "A" else "合成乙", row.peer,
                                 {"A": "合成甲", "B": "合成乙"}.get(row.peer[-1], ""), row.sign, f"{row.amount:.2f}",
                                 f"{row.balance:.2f}" if balance else "", row.currency, row.serial, "转账", row.summary])
                manifest[(name, physical)] = (cell.number, row.transfer, row.side)
            files[name] = buffer.getvalue().encode()
    return files, manifest


def grid(seed, size):
    """`size` cells: every single-dimension deviation from the all-off cell, every pair of the key
    dimensions, then seeded random cells."""
    rng = random.Random(seed)
    off = {key: values[0] for key, values in DIMENSIONS.items()}
    chosen = [dict(off)]
    for key, values in DIMENSIONS.items():
        for value in values[1:]:
            chosen.append({**off, key: value, "count": 2 if key != "count" else value})
    keys = ("serial", "summary", "omit", "precision", "delay", "witness")
    for i, first in enumerate(keys):
        for second in keys[i + 1:]:
            for x in DIMENSIONS[first]:
                for y in DIMENSIONS[second]:
                    chosen.append({**off, "count": 2, first: x, second: y})
    # A clock behind by more than the window, transfers minutes apart, a record missing on either side:
    # the first payment meets the second receipt alone (lone records nearby, advisor 2026-12-16).
    for omit in ("none", "excerpt", "excerpt_swap", "chain_break"):
        for serial in ("local", "blank"):
            for count in (2, 3):
                chosen.append({**off, "count": count, "delay": "early_far", "spacing": "minutes", "omit": omit,
                               "serial": serial})
    while len(chosen) < size:
        chosen.append({key: rng.choice(values) for key, values in DIMENSIONS.items()})
    return chosen[:size] if size else chosen
