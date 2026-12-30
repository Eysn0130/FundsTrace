"""Create new signed synthetic account histories before presentation. No application or reader imports."""
from datetime import datetime, timedelta
from random import Random

HEADER = "交易时间,交易金额,记号甲,余额,本方账号,币种,交易前账面余额,记号乙"
UNITS = ("CNY", "USD")
OPENING = ("left_up", "left_down", "right_up", "right_down")
BASE = ("middle_left", "middle_right")
HOLD = ("opposite", "neither", "prior_cent", "discontinuity", "nineteen", "four_values")
PRACTICE = ("right_down", "middle_left", "opposite", "four_values")
REGISTERED = OPENING + BASE + HOLD
PUBLIC_SEED = 310291


def decimal_text(value):
    major, minor = divmod(value, 100)
    return f"{major}.{minor:02}"


def journal(rng, kind, day):
    """Two independent signed books. All amounts, running balances and opening stocks are cents."""
    values = rng.sample(range(113, 65000), 4 if kind == "four_values" else 5)
    books = []
    for stream, unit in enumerate(UNITS):
        n = 10 if stream == 0 and kind == "nineteen" else 11
        stock = rng.randrange(10**7, 10**9) + (2**54 if stream else 0)
        signs = [1, -1]*5 + [rng.choice([-1, 1])]
        rng.shuffle(signs)
        cycle = rng.sample(values, len(values))
        for i in range(n):
            when = day + timedelta(minutes=10*i + 4*stream, seconds=rng.randrange(1, 55))
            delta = signs[i] * cycle[i % len(cycle)]
            books.append((when, unit, i, stock, delta, stock+delta))
            stock += delta
    return books


def emit(rng, kind, *, practice):
    if kind not in REGISTERED or type(practice) is not bool:
        raise ValueError("unknown format")
    # Disjoint dates distinguish the two populations. Both predate the single-opening author.
    day = datetime(2023 if practice else 2024, 1, 1, 9) + timedelta(days=rng.randrange(340))
    account = str(rng.randrange(1100000, 9700000)).zfill(10)
    signs = journal(rng, kind, day)
    reverse = kind.endswith("_down") or kind == "middle_right"
    eligible = kind in OPENING + BASE
    field = (3 if "left" in kind else 8) if eligible else None
    physical = []
    totals = {currency:0 for currency in UNITS}
    lines = [HEADER]
    for when, unit, i, prior, delta, closing in sorted(signs, reverse=reverse):
        physical.append([len(lines)+1, unit, decimal_text(abs(delta)), decimal_text(closing), delta>0])
        totals[unit] += abs(delta)
        true_sign, rival = ("贷", "借") if delta>0 else ("借", "贷")
        left = right = true_sign
        disputed = i == (6 if kind in BASE else 0)
        if disputed:
            # Both streams differ. The incompatible split would require two mappings of one column.
            if field == 8 or (kind == "opposite" and unit == "CNY"):
                left = rival
            else:
                right = rival
            if kind == "neither" and unit == "USD":
                left = right = rival
        if kind == "prior_cent" and unit == "USD" and i == 0:
            prior += 1
        if kind == "discontinuity" and unit == "CNY" and i >= 5:
            prior += 1
            closing += 1
        lines.append(",".join((str(when), decimal_text(abs(delta)), left, decimal_text(closing),
                               account, unit, decimal_text(prior), right)))
    expected = dict(eligible=eligible, baseline=kind in BASE, column=field, physical=physical,
                    totals={k:decimal_text(v) for k,v in totals.items()})
    return "\n".join(lines)+"\n", expected


def draw(seed, *, practice):
    rng = Random(seed)
    order = list(PRACTICE if practice else REGISTERED)
    rng.shuffle(order)
    return [emit(rng,kind,practice=practice) for kind in order]
