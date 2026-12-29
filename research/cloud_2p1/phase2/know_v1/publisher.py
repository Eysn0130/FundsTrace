"""Standalone synthetic publisher. Not imported by the adapter, registry, worker or evaluator.

Ledger events exist before any CSV, and an exhaustive cent oracle provides the bounds.
Each row carries a deliberately distracting second amount, notes and a channel.
"""
from datetime import datetime, timedelta
from hashlib import sha256
from itertools import product
import json
import os
from pathlib import Path
from random import Random
import secrets

HERE = Path(__file__).resolve().parent
PRIVATE = HERE.parents[1] / ".local" / "phase2" / "know_v1"
VERSION = "ft2-know-v1"
FAMILIES = {
    "direction": ("intact", "reordered", "tail", "unit", "ambiguous", "missing", "polarity", "scale"),
    "issuer": ("intact", "reordered", "recall", "day", "lost", "duplicate", "rail", "refund"),
    "window": ("intact", "reordered", "prior", "balance", "incomplete", "repeated", "currency", "clock"),
}
BANK = "清算导出机构"
CHANNEL = "发起端"
NOTES = "交易附言"
STATE = "入账状态"
COMPARE = "试算值〔分〕"
MONEY = "账面发生〔分〕"
WHEN = "本地过账时刻"
OWNER = "账户键"
BAL = "终值〔分〕"
CUR = "结算币"
FLAG = "记号"
CODE = "业务简码"
PEER = "对端键"
TITLE = "本户抬头"
OTHER = "对端抬头"
ROUTES = ("企业网银", "手机银行", "柜面汇款")
MEMOS = ("合同尾款 12月批次", "代发工资 已入账", "代付物流服务费", "货款/应收账款结转", "采购保证金补缴")


def raw(obj):
    return (json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))+"\n").encode()


def digest(obj):
    return sha256(raw(obj)).hexdigest()


def units(n):
    assert type(n) is int and n >= 0
    return f"{n // 100}.{n % 100:02}"


def write(path, value):
    with path.open("xb") as out:
        out.write(raw(value))


def bounds(old, deposit, payments):
    """Enumerate every attribution in cents, including money remaining at the close."""
    routes = []
    for amounts in product(*(range(n+1) for n in payments)):
        x, y = old, deposit
        for debit, related in zip(payments, amounts, strict=True):
            x -= debit-related
            y -= related
            if min(x, y) < 0:
                break
        else:
            assert x + y == old + deposit - sum(payments)
            routes.append((*amounts, deposit-y))
    assert routes
    return [[units(min(xs)), units(max(xs))] for xs in zip(*routes, strict=True)]


class Publisher:
    def __init__(self, rng):
        self.r = rng
        self.bank = f"LAB-{rng.getrandbits(48):012X}"
        self.time = datetime(2025, rng.randint(1, 12), rng.randint(2, 26), rng.randint(9, 15), 1, 3)
        self.currency = rng.choice(("CNY", "USD"))
        self.docs = []
        self.ids = []
        self.manifest = []

    def stamp(self, seconds):
        return str(self.time + timedelta(seconds=seconds))

    def export(self, rows, case):
        extras = (BANK, CHANNEL, NOTES, STATE, COMPARE)
        for i, record in enumerate(rows):
            record.setdefault(BANK, self.bank)
            record.setdefault(CHANNEL, self.r.choice(ROUTES))
            record.setdefault(NOTES, self.r.choice(MEMOS))
            record.setdefault(STATE, "已记账")
            # Profiling a prefix, frequency or magnitude cannot identify this competing column.
            record[COMPARE] = record[MONEY] + (1 if i == len(rows)-1 else 0)
        keys = [*rows[0]]
        assert len(set(keys)) == len(keys) and set(extras) <= set(keys)
        self.r.shuffle(keys)
        # Each book can order columns differently.
        if case == "reordered":
            keys.reverse()
        headings = list(keys)
        if case == "unit":
            headings[keys.index(MONEY)] = "账面发生〔厘〕"
        if case == "ambiguous":
            headings[keys.index(COMPARE)] = MONEY
        if case == "scale":
            rows[-1][MONEY] = str(rows[-1][MONEY]) + ".001"
        lines = [",".join(headings)]
        for row in rows:
            assert row.keys() == set(keys)
            lines.append(",".join(str(row[k]) for k in keys))
        self.docs.append("\n".join(lines)+"\n")

    def direction(self, case):
        books, movements, totals = [], [], {}
        owner = "0000" + str(self.r.randrange(100, 990))
        for j, currency in enumerate(("CNY", "USD")):
            account = owner if not j or self.r.randrange(2) else "0010"+str(self.r.randrange(100, 990))
            start = self.r.randrange(3000000, 9900000)
            stream = []
            for i in range(8):
                step = self.r.randint(101+1000*i, 985+1000*i) * (-1 if (i+j) % 2 else 1)
                stream.append((account, currency, step, start, start+step, self.stamp(i*180+j*17)))
                start += step
            if self.r.randrange(2):
                stream.reverse()
            books.append(stream)
        cells = []
        for i, (key, cur, delta, before, after, clock) in enumerate(
                (x for pair in zip(*books, strict=True) for x in pair), 2):
            flag = "借" if delta < 0 else "贷"
            movements.append([i, key, cur, flag, units(abs(delta)), units(after)])
            totals[cur] = totals.get(cur, 0) + abs(delta)
            cells.append({WHEN:clock, MONEY:abs(delta), FLAG:flag, BAL:after, OWNER:key, CUR:cur,
                          "起值〔分〕":before})
        if case in ("tail", "polarity"):
            for row in (cells[-1:] if case == "tail" else cells):
                row[FLAG] = "贷" if row[FLAG] == "借" else "借"
        if case == "missing":
            cells[-1][OWNER] = ""
        self.export(cells, case)
        # Column in the product posting projection. The physical index is separately verified.
        return dict(column=3, rows=movements, totals={c:units(n) for c,n in totals.items()})

    def issuer(self, case):
        payer = f"SYN-P-{self.r.randrange(1000, 9999)}"
        receiver = f"SYN-Q-{self.r.randrange(1000, 9999)}"
        tickets = self.r.sample(range(100000, 990000), self.r.choice((2,3)))
        sent = self.r.choice(tickets)
        amount = self.r.randint(137, 99876)
        origins = []

        def event(key, index):
            outgoing = index == 0
            account, peer = (payer, receiver) if outgoing else (receiver, payer)
            return {WHEN:self.stamp(index*8), OWNER:account, PEER:peer, FLAG:"借" if outgoing else "贷",
                    MONEY:amount, BAL:100000-amount if outgoing else "", CUR:self.currency,
                    "账簿编号":f"SYN-TX-{key}", "事件签发方":"SYN-BANK", "清算通道":"SYN-CLEAR",
                    "清算类型":"SYN-PAY", "跨簿键":f"SYN-REF-{key}", TITLE:"Holder-"+account,
                    OTHER:"Holder-"+peer, CODE:"转账"}

        sponsor = [event(sent, 0)]
        receipts = [event(ticket, i) for i,ticket in enumerate(tickets, 1)]
        winner = tickets.index(sent)
        other = (winner+1) % len(receipts)
        if case == "day":
            for row in receipts:
                row[WHEN] = row[WHEN][:10]
                row["跨簿键"] = ""
        if case == "lost":
            receipts[other]["跨簿键"] = ""
        if case == "duplicate":
            receipts[other]["跨簿键"] = receipts[winner]["跨簿键"]
        if case == "recall":
            receipts[winner][NOTES] = "原汇款退回 / 当日冲正"
        if case == "refund":
            receipts[other][STATE] = "已撤销"
        if case == "rail":
            receipts[winner]["清算通道"] = "SYN-LOCAL"
        origins.extend([sponsor, receipts])
        if self.r.randrange(2):
            origins.reverse()
        for block in origins:
            self.export(block, case)
        member = origins.index(receipts)
        return dict(payer=[1-member, 2], receiver=[member, winner+2],
                    rivals=[[member, i+2] for i in range(len(receipts)) if i != winner],
                    amount=units(amount), totals={self.currency:units(amount*len(receipts))})

    def window(self, case):
        old = self.r.randint(19, 40)
        principal = self.r.randint(11, 18)
        paid = [self.r.randint(1, 4), self.r.randint(5, 6), principal]
        self.r.shuffle(paid)
        limits = bounds(old, principal, paid)
        owner, *others = [str(6222000000000000+n) for n in self.r.sample(range(100000, 999999), 6)]
        self.ids = list(map(str, self.r.sample(range(1000, 9999), 1+len(paid))))
        self.manifest = self.ids.copy()
        rows, balance = [], old+100
        for i, amount in enumerate((-100, principal, *[-n for n in paid])):
            balance += amount
            rows.append({WHEN:self.stamp(-86400 if i==0 else 60*i), OWNER:owner, TITLE:"甲",
                         PEER:others[i], OTHER:"乙丙丁戊己"[i], FLAG:"进" if amount>0 else "出",
                         MONEY:abs(amount), CUR:self.currency, BAL:balance, CODE:"转账",
                         "行凭号":self.ids[i-1] if i else ""})
        if case == "prior":
            for row in rows:
                row[BAL] = ""
        if case == "balance":
            rows[-1][BAL] += 1
        if case == "incomplete":
            self.manifest.pop(1)
        if case == "repeated":
            self.manifest[-1] = self.manifest[1]
        if case == "currency":
            rows[-1][CUR] = "CNY" if self.currency != "CNY" else "USD"
        if case == "clock":
            rows[2][WHEN] = rows[1][WHEN]
        self.export(rows, case)
        return dict(kind="range", joint=limits[-1], currency=self.currency, targets=[
            dict(row=i+4, id=self.ids[i+1], peer=others[i+2], bounds=limits[i], amount=units(n))
            for i,n in enumerate(paid)])

    def generate(self, family, variant):
        answer = getattr(self, family)(variant)
        packet = dict(institution=self.bank, edition=1, format="清算对账联", kind=family,
                      documents=self.docs, ids=self.ids, manifest=self.manifest)
        if variant in ("intact", "reordered"):
            category, expected = "supported", dict(status="supported", **answer)
        else:
            # A negative is a request to preserve the unresolved state. It does not certify
            # different payments, no transfer, or a known alternative import mapping.
            if variant in ("day", "lost", "missing", "prior", "incomplete"):
                category = "missing_evidence"
            elif variant in ("unit", "rail", "ambiguous", "clock"):
                category = "incompatible_scope"
            else:
                category = "contradiction"
            expected = dict(status="withheld")
        return packet, dict(category=category, expectation=expected, factor=variant)


def publish(seed):
    rng = Random(seed)
    used, output = set(), {}
    for split in ("discovery", "validation", "unseen"):
        pairs = {}
        for family, variants in FAMILIES.items():
            for variant in variants[:1] if split == "discovery" else variants:
                subject = Publisher(rng)
                assert subject.bank not in used
                used.add(subject.bank)
                tag = f"{rng.getrandbits(80):020x}"
                assert tag not in pairs
                pairs[tag] = subject.generate(family, variant)
        output[split] = ({k:v[0] for k,v in pairs.items()}, {k:v[1] for k,v in pairs.items()})
    return output


def commit():
    os.umask(0o077)
    assert PRIVATE.resolve() == PRIVATE and PRIVATE.is_dir()
    folder = PRIVATE / "publication-v1"
    folder.mkdir(mode=0o700)
    seed = secrets.token_hex(32)
    design = publish(seed)
    write(folder/"nonce.json", seed)
    proofs = {}
    for name,(questions, key) in design.items():
        write(folder/(name+"-packets.json"), questions)
        write(folder/(name+"-truth.json"), key)
        proofs[name] = dict(packets=digest(questions), truth=digest(key), count=len(key))
    statement = dict(version=VERSION, nonce=digest(seed), digests=proofs,
                     source=sha256(Path(__file__).read_bytes()).hexdigest())
    write(HERE/"publication.json", statement)
    print(VERSION, digest(statement), sum(p["count"] for p in proofs.values()))


if __name__ == "__main__":
    commit()
