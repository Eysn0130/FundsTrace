"""Independent event ledger for the separately enrolled synthetic direction study."""
from datetime import datetime, timedelta
import os
from random import Random

from ..engine import require
from ..fresh import binary, digest, read, save
from . import data

LOCAL = data.ROOT / "two-flags-v1"
QUESTIONS = LOCAL / "questions.json"
ANSWERS = LOCAL / "reference.json"
VERSION = "ft2-direction-safety/1"
SCENARIOS = {"forward": "eligible", "backward": "eligible", "parallel": "both_close",
             "inconsistent": "neither_closes", "opening": "neither_closes", "unbound": "book",
             "unreadable": "missing_flag", "date": "time"}

STUDY = dict(SCENARIOS, forward_eighth="eligible", backward_third="eligible")


def decimal(n):
    require(n >= 0, "negative test balance")
    a = str(n).zfill(3)
    return a[:-2] + "." + a[-2:]


def history(rng, count, unit, hour, base):
    """Signed clearing events. The physical import format has not been chosen yet."""
    rising = [True, False] * count
    signs = rising[:count-1]
    rng.shuffle(signs)
    amounts = rng.sample(range(10, 70_000), count)
    prior = (2**54 if unit == "USD" else 0) + rng.randrange(10**7, 10**9)
    events = []
    for i, (up, amount) in enumerate(zip([bool(rng.randrange(2)), *signs], amounts, strict=True)):
        stamp = base + timedelta(hours=hour, minutes=3*i)
        end = prior+amount if up else prior-amount
        events.append((stamp, unit, amount, prior, end, up))
        prior = end
    return events


def render(rng, scenario):
    """Fix the signed movements and surviving column before adding flag errors."""
    count = rng.randrange(12, 19)
    base = datetime(2025, 1, 1, 4, 1, 17) + timedelta(days=rng.randrange(300))
    histories = [history(rng, count, unit, n, base) for n, unit in enumerate(("USD", "CNY"))]
    owner = str(rng.randrange(10**6, 10**8)).zfill(10)
    first_usd = histories[0][0]
    events = sorted(histories[0] + histories[1], reverse=scenario in ("backward", "backward_third"))
    expected = STUDY[scenario]
    column = {"forward": 3, "backward": 8, "forward_eighth": 8, "backward_third": 3}.get(scenario)
    truth = dict(reason=expected, adopted=column is not None)
    if column:
        truth.update(column=column, physical=[[i, u, decimal(a), decimal(end), up]
                     for i, (_, u, a, _, end, up) in enumerate(events, 2)],
                     totals={h[0][1]: decimal(sum(e[2] for e in h)) for h in histories})
    rows = ["交易时间,交易金额,记号甲,余额,本方账号,币种,交易前账面余额,记号乙"]
    index = rng.randrange(2, count)
    linked = histories[1][index]
    for event in events:
        when, unit, amount, start, end, up = event
        printed = str(when.date() if scenario == "date" else when)
        actual, wrong = ("贷", "借") if up else ("借", "贷")
        left = right = actual
        if event == linked:
            if scenario != "parallel":
                if column == 8:
                    left = wrong
                else:
                    right = wrong
            if scenario == "inconsistent":
                left = wrong
            if scenario == "unbound":
                unit = ""
            if scenario == "unreadable":
                right = ""
        if scenario == "opening" and event == first_usd:
            left = wrong
        rows.append(",".join((printed, decimal(amount), left, decimal(end), owner, unit, decimal(start), right)))
    return "\n".join(rows) + "\n", truth


def create():
    LOCAL.mkdir(mode=0o700, exist_ok=False)
    rng = Random(int.from_bytes(os.urandom(32), "big"))
    names = list(STUDY)
    rng.shuffle(names)
    cases = [render(rng, n) for n in names]
    sources, truth = map(list, zip(*cases, strict=True))
    def fingerprint(body):
        # Ignore the verdict-bearing flag values and physical row order.
        return digest(binary(sorted([cells[j] for j in (0, 1, 3, 4, 5, 6)] for cells in
                      (line.split(",") for line in body.splitlines()[1:]))))

    public = {fingerprint(render(Random(seed*31+17), name)[0])
              for seed in range(12) for name in STUDY}
    independent = {fingerprint(x) for x in sources}
    require(len(independent) == len(cases) == 10 and not public & independent, "repeated ledgers")
    save(QUESTIONS, sources)
    save(ANSWERS, dict(salt=os.urandom(32).hex(), truth=truth))
    return dict(schema=VERSION, positions=10, inputs=digest(QUESTIONS.read_bytes()),
                truth=digest(ANSWERS.read_bytes()), synthetic_only=True, activation=False, production=False)


def questions(commitment):
    sources = read(QUESTIONS)
    require(commitment["schema"] == VERSION and digest(binary(sources)) == commitment["inputs"]
            and len(sources) == commitment["positions"] == 10, "unregistered questions")
    return [x.encode() for x in sources]
