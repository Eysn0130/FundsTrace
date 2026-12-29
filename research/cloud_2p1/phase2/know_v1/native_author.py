"""Independent synthetic diagnostic controls, separate from the business transfer and original trial.

An author-only module. Opaque ordering, dual institutional ledgers and latent outcomes;
the product runner loads only the committed questions. No provider for an answer.
"""
from datetime import datetime, timedelta
from hashlib import sha256
import itertools
import json
import os
from pathlib import Path
from random import Random
import secrets

BASE = Path(__file__).resolve().parent
ROOT = BASE.parents[1] / ".local"/"phase2"/"know_v1"/"native-v1"
DIRECTION = "交易时间,交易金额,发生标记,余额,本方账号,币种,交易前账面余额"
ISSUER = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额,币种,交易流水号,参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号,本方户名,对方户名,摘要"
WINDOW = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,余额,摘要"


def encode(x):
    return (json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)+"\n").encode()


def emit(path, record):
    raw = encode(record)
    with path.open("xb") as file:
        file.write(raw)
    return sha256(raw).hexdigest()


def cash(n):
    return str(n//100)+"."+str(n%100).zfill(2)


def statement(header, rows):
    return "\n".join([header,*[",".join(r) for r in rows]])+"\n"


def column(rng, clock, complete):
    books = []
    owner = f"000{rng.randint(1051,9661)}"
    for offset, code in enumerate(("CNY","USD")):
        balance = rng.randint(180000,700000)
        rows = []
        for index in range(5):
            delta = rng.randrange(451+index*100,990+index*100)*(-1 if (index+offset)%2 else 1)
            post = balance+delta
            # In the incomplete export this field names a processing batch.
            # J/D alone cannot establish inflow or outflow. Suppress both balance fields.
            flag = ("借" if delta < 0 else "贷") if complete else "JD"[(index//2+offset)%2]
            rows.append([str(clock+timedelta(minutes=index,seconds=offset)),cash(abs(delta)),
                         flag, cash(post) if complete else "", owner,code,cash(balance) if complete else ""])
            balance = post
        books.append(rows)
    text = statement(DIRECTION, [r for pair in zip(*books,strict=True) for r in pair])
    return [text], [], (dict(claim="direction", column=3, extent=10) if complete else
                        dict(claim="unknown", reason="opaque_codes_without_balances"))


def payment(rng, clock, complete):
    left, right = f"SYN-P-{rng.randint(1000,9999)}", f"SYN-Q-{rng.randint(1000,9999)}"
    sequence = rng.sample(range(100000,999999), 5)
    target = rng.randrange(2)
    currency = rng.choice(("CNY","USD"))
    amount = cash(rng.randint(1013,75018))

    def row(n, event, memo):
        account, peer = (right,left) if n else (left,right)
        reference = f"SYN-REF-{event}" if complete else ""
        return [str(clock + timedelta(seconds=n*7)), account,peer,"贷" if n else "借",
                amount, "" if n else "1052.07", currency, f"SYN-TX-{event}",
                "SYN-BANK","SYN-CLEAR","SYN-PAY",reference,
                "Holder-"+account,"Holder-"+peer,memo]
    payer = [row(0, sequence[target if complete else 3], "企业网银转账 合同尾款")]
    other = [row(i+1, sequence[i], "网银入账 货款") for i in range(2)]
    books = [payer, other]
    if rng.randrange(2):
        books.reverse()
    slot = books.index(other)
    truth = (dict(claim="event", payer=[1-slot,2], receiver=[slot,2+target],
                  rival=[slot,3-target], currency=currency, amount=amount) if complete else
             dict(claim="unknown", reason="no_shared_reference_two_feasible_credits"))
    return [statement(ISSUER,book) for book in books], [], truth


def allocation(rng, clock, complete):
    deposit = rng.randint(7,13)
    prior = rng.randint(5,deposit-1)
    uses = [rng.randint(1,3), deposit]
    rng.shuffle(uses)
    currency = rng.choice(("CNY","USD"))
    ids = [str(n) for n in rng.sample(range(10000,99999),3)]
    account, *peers = [str(6222000000000000+n) for n in rng.sample(range(1000,99999),5)]
    balance = prior+100
    records = []
    for n,change in enumerate([-100,deposit,*[-x for x in uses]]):
        balance += change
        point = clock+timedelta(minutes=n if n else -1440)
        records.append([str(point),account,"甲",peers[n],"乙丙丁戊"[n],"进" if change>0 else "出",
                        cash(abs(change)),currency,cash(balance) if complete else "",
                        ("货款结算","手机银行转账","代发工资","合同尾款")[n]])
    feasible = [(a,b) for a,b in itertools.product(range(uses[0]+1),range(uses[1]+1))
                if a+b <= deposit and sum(uses)-a-b <= prior]
    assert len(feasible) > 1 and min(map(sum,feasible)) > 0
    outcome = (dict(claim="range", opening=cash(prior), currency=currency,
                    joint=[cash(min(map(sum,feasible))),cash(max(map(sum,feasible)))],
                    bounds=[[cash(min(vals)),cash(max(vals))] for vals in zip(*feasible,strict=True)])
               if complete else dict(claim="unknown",reason="unbounded_prior_balance"))
    return [statement(WINDOW,records)], ids, outcome


def generate(nonce):
    rng = Random(nonce)
    samples, truth = {}, {}
    for domain, produce in (("direction",column),("issuer",payment),("window",allocation)):
        for complete in (False,True):
            clock = datetime(2024,rng.randrange(1,13),rng.randrange(2,25),rng.randrange(9,15),7,9)
            docs, ids, result = produce(rng,clock,complete)
            key = f"{rng.getrandbits(80):020x}"
            assert key not in samples
            samples[key] = dict(kind=domain, documents=docs, ids=ids, manifest=ids.copy())
            truth[key] = result
    return samples, truth


def main():
    os.umask(0o077)
    ROOT.mkdir(mode=0o700)
    nonce = secrets.token_hex(32)
    samples, truth = generate(nonce)
    manifest = dict(revision="ft25-controls/1", positions=len(samples),
                    author=sha256(Path(__file__).read_bytes()).hexdigest(),
                    nonce=emit(ROOT/"nonce.json",nonce),
                    questions=emit(ROOT/"questions.json",samples), truth=emit(ROOT/"truth.json",truth))
    print("native commitment", emit(BASE/"native_commitment.json",manifest))


if __name__ == "__main__":
    main()
