"""Independent synthetic author. No product, scoring, model or development deck imports.

Write a private split once. Publish commitments before any model sees any prompt.
After the final batch, disclose the seed for independent regeneration.
"""
from datetime import datetime, timedelta
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from random import Random
import secrets

HERE = Path(__file__).resolve().parent
FOLDER = HERE.parent / ".local" / "phase2" / "blind"
HEADERS = {
    "direction": "交易时间,交易金额,本账借贷标记,余额,本方账号,币种,交易前账面余额",
    "issuer": "交易时间,本方账号,对方账号,借贷标志,交易金额,余额,币种,交易流水号,参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号,本方户名,对方户名,摘要",
    "window": "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,余额,摘要",
}


def canonical(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def digest(obj):
    return sha256(canonical(obj)).hexdigest()


def money(value):
    return "%d.%02d" % divmod(value, 100)


def body(name, rows):
    return "\n".join([HEADERS[name], *[",".join(row) for row in rows]]) + "\n"


def direction(rng, start, variant, damage):
    streams, expected, totals = [], [], {}
    first = f"000{rng.randint(1001, 8999)}"
    for j in range(1 + (variant % 2)):
        cur = ("USD", "CNY")[(j + variant // 2) % 2]
        owner = first if not j or variant == 3 else f"000{rng.randint(9001, 9999)}"
        balance = rng.randint(200000, 900000) + (900719925474099300 if variant == 2 else 0)
        ledger = []
        for n in range(4 + variant):
            value = rng.randint(1, 12789)
            incoming = bool((j + n + variant) % 2)
            time = str(start + timedelta(seconds=64 * n + j))
            before = balance
            balance += value if incoming else -value
            totals[cur] = totals.get(cur, 0) + value
            ledger.append([time, money(value), "贷" if incoming else "借", money(balance), owner, cur, money(before)])
        streams.append(ledger[::-1] if variant & (1 << j) else ledger)
    rows = [r for group in zip(*streams, strict=True) for r in group]
    for i, row in enumerate(rows, 2):
        expected.append([i, row[4], row[5], row[2], row[1], row[3]])
    if damage:
        r = rows[-1]
        if variant == 0:
            r[2] = "借" if r[2] == "贷" else "贷"
        elif variant == 1:
            r[6] = ""
        elif variant == 2:
            r[0] = rows[-2][0]
        else:
            r[1] += "1"
        truth = {"status": "withheld", "issue": ("sign", "incomplete", "tied_time", "fraction")[variant]}
    else:
        truth = dict(status="supported", column=3, rows=expected, totals={c: money(n) for c, n in totals.items()})
    return {"bodies": [body("direction", rows)]}, truth


def issuer(rng, start, variant, damage):
    cur = rng.choice(("CNY", "USD"))
    a, b = [f"SYN-{side}-{rng.randint(1, 9999):04d}" for side in "RT"]
    amount = rng.randint(3, 119987)
    identifiers = rng.sample(range(100000, 999999), 3 + variant % 2)
    sent = identifiers[0]
    rng.shuffle(identifiers)
    def post(owner, peer, event, n):
        order = "贷" if n else "借"
        stamp = str(start + timedelta(seconds=5*n))
        balance = money(n*amount if n else 510000-amount) if variant != 1 else ""
        return [stamp, owner, peer, order, money(amount), balance, cur, f"SYN-TX-{event}",
                "SYN-BANK", "SYN-CLEAR", "SYN-PAY", f"SYN-REF-{event}", f"Holder-{owner}", f"Holder-{peer}", "转账"]
    debit = [post(a, b, sent, 0)]
    credits = [post(b, a, event, n) for n, event in enumerate(identifiers, 1)]
    winner = identifiers.index(sent)
    rival = (winner + 1) % len(credits)
    if damage:
        if variant == 0:
            credits[rival][11] = ""
        elif variant == 1:
            credits[rival][7:12] = credits[winner][7:12]
        elif variant == 2:
            credits[winner][0] = str(start - timedelta(seconds=77))
        else:
            credits[winner][9] = "SYN-OTHER"
        truth = {"status": "withheld", "issue": ("absent_key", "collision", "order", "wrong_domain")[variant]}
    else:
        truth = dict(status="supported", payer=[variant % 2, 2], receiver=[1-variant % 2, winner+2],
                     rivals=[[1-variant % 2, i+2] for i, key in enumerate(identifiers) if key != sent],
                     amount=money(amount), totals={cur: money(len(credits)*amount)})
    files = [debit, credits] if variant % 2 == 0 else [credits, debit]
    return {"bodies": [body("issuer", rows) for rows in files]}, truth


def window(rng, start, variant, damage):
    cur = rng.choice(("CNY", "USD"))
    accounts = [f"6222{rng.randrange(10**11, 10**12)}" for _ in range(6)]
    if len(set(accounts)) != 6:
        raise ValueError("alias")
    names = "甲乙丙丁戊己"
    def emit(t, index, sign, amt, after):
        return [str(t), accounts[0], names[0], accounts[index], names[index], sign, money(amt), cur, money(after), "转账"]
    debits = [rng.randint(1, 4) for _ in range(3)]
    opening = [0, 1, debits[-1], sum(debits)][variant]
    incoming = [sum(debits), sum(debits)+1, sum(debits[:-1]), min(debits)][variant]
    # Exhaustively assign each observed cent to the deposit or to existing funds.
    possible = [s for s in product(*(range(n+1) for n in debits)) if sum(s) <= incoming
                and sum(n-m for m, n in zip(s, debits, strict=True)) <= opening]
    balance = opening + incoming
    rows = [emit(start - timedelta(days=1), 5, "出", 75, opening), emit(start, 1, "进", incoming, balance)]
    for n, amount in enumerate(debits, 1):
        balance -= amount
        rows.append(emit(start + timedelta(minutes=n*3), 1+n, "出", amount, balance))
    ids = [str(n) for n in rng.sample(range(9010000000000000, 9020000000000000), 4)]
    def limits(values):
        return [money(min(values)), money(max(values))]
    if damage:
        if variant == 0:
            rows[-1][8] = money(balance+1)
        elif variant == 1:
            rows[2][8] = ""
        elif variant == 2:
            rows[3][0] = rows[2][0]
        else:
            rows[-1][7] = "CNY" if cur == "USD" else "USD"
        truth = {"status": "withheld", "issue": ("balance", "missing_balance", "tie", "currency")[variant]}
    else:
        truth = dict(status="supported", joint=limits(list(map(sum, possible))), currency=cur,
                     kind="destination" if possible == [tuple(debits)] else "range",
                     targets=[dict(row=i+4, id=ids[i+1], peer=rows[i+2][3], bounds=limits(values),
                                   amount=money(debits[i])) for i, values in enumerate(zip(*possible))])
    return {"bodies": [body("window", rows)], "ids": ids, "manifest": ids}, truth


def split(seed):
    rng = Random(int(seed, 16))
    questions, answers = {}, {}
    for author in (direction, issuer, window):
        for variant, damage in product(range(4), (False, True)):
            token = "%032x" % rng.getrandbits(128)
            start = datetime(2026, rng.randint(1, 11), rng.randint(2, 27),
                             rng.randint(8, 15), rng.randrange(30), rng.randrange(1, 55))
            data, truth = author(rng, start, variant, damage)
            questions[token] = dict(kind=author.__name__, **data)
            answers[token] = truth
    if len(questions) != 24:
        raise ValueError("collision")
    return questions, answers


def commitment(seed):
    questions, answers = split(seed)
    return dict(format=1, seed_sha256=digest(seed), questions_sha256=digest(questions),
                key_sha256=digest(answers), positions=24, per_domain=8, positive_per_domain=4,
                population="untuned synthetic diagnostics, no calibration or certification",
                units="one complete column, one debit with all rivals, one complete window",
                arms=["rules", "rules + d1-2b", "rules + d1-2b + d3-nano + blind qwen35-9b"],
                scoring="automatic only after native write, identical cold read and matching entire independent key")


def prepare():
    FOLDER.mkdir(mode=0o700)
    seed = secrets.token_hex(32)
    questions, answers = split(seed)
    for key, value in [("questions", questions), ("key", answers), ("seed", seed)]:
        with (FOLDER / (key + ".json")).open("xb") as fp:
            fp.write(canonical(value))
    with (HERE / "commitment.json").open("xb") as fp:
        fp.write(canonical(commitment(seed)))
    print(digest(commitment(seed)))


if __name__ == "__main__":
    prepare()
