"""Public boundary checks. Never an input to any registered study."""
from collections import Counter
from copy import deepcopy

from ..engine import require
from ..fresh import binary
from . import flag_guard as gate, open_flags


def table(rows):
    return ("\n".join(",".join(r) for r in rows) + "\n").encode()


def flipped(marker):
    return "贷" if marker == "借" else "借"


def exercise():
    original = open_flags.cells()
    expected = dict(left=("eligible", 3), right=("eligible", 8), tied=("both_close", None),
                    both=("neither_closes", None), reversed=("native_unproved", None),
                    short=("native_unproved", None), first=("neither_closes", None), days=("time", None))
    require(set(expected) == set(open_flags.PREVIEWS), "changed controls")
    for name, (options, _, _) in open_flags.PREVIEWS.items():
        finding = gate.inspect(open_flags.body(options))
        require((finding.reason, finding.column) == expected[name], "wrong disposition on " + name)
    counts = Counter()

    def deny(raw):
        answer = gate.inspect(raw)
        require(answer.column is None and not answer.evidence and answer.reason != "eligible", "unsafe grant")
        counts[answer.reason] += 1

    # Every occurrence of either rival is required. A changed chosen marker
    # either creates two contradictions or removes the only discriminator.
    for i in range(1, len(original)):
        for column in range(8):
            rows = deepcopy(original)
            rows[i][column] = ""
            deny(table(rows))
        rows = deepcopy(original)
        rows[i][2] = flipped(rows[i][2])
        deny(table(rows))
        for column, text in ((0, "2025-04-03 00:00:00"), (1, "+1.00"), (1, "1.001"), (1, "1e2"),
                             (1, "0.00"), (3, "0.00"), (5, "JPY"), (6, "0.00"), (7, "?")):
            rows = deepcopy(original)
            rows[i][column] = text
            deny(table(rows))
        rows = deepcopy(original)
        rows.insert(i, rows[i])
        deny(table(rows))
    for i in range(8):
        rows = deepcopy(original)
        rows[0][i] += "元"
        deny(table(rows))
    raw = table(original)
    for bad in (raw[:-1], raw + b"\n", raw + b",", raw + raw, raw.replace(b".", b","),
                raw.replace(b"\n", b"\r\n"), b"\xff\n", None, 0, bytearray(raw)):
        deny(bad)
    # Exact boundary of the stock 20-step rule in two ledgers. Real physical
    # reverse order changes which discrepancy is a linked movement.
    minimum = open_flags.cells(n=11)
    require(gate.inspect(table(minimum)).column == 3, "minimum steps refused")
    reverse = original[:1] + original[1:][::-1]
    require(gate.inspect(table(reverse)).column == 3, "native reverse proof refused")
    require(gate.inspect(open_flags.body(dict(n=50))).column == 3, "last complete page refused")
    deny(open_flags.body(dict(n=51)))
    for n in range(1, 11):
        deny(open_flags.body(dict(n=n)))
    for i in range(1, len(original)-2):
        rows = deepcopy(original)
        rows[i][0] = rows[i+2][0]
        deny(table(rows))
        rows = deepcopy(original)
        rows[i], rows[i+2] = rows[i+2], rows[i]
        deny(table(rows))
    for column in (2, 7):
        rows = deepcopy(original)
        rows[1][column] = flipped(rows[1][column])
        rows[2][column] = flipped(rows[2][column])
        if column == 7:
            rows[-1][column] = rows[-1][2]
        deny(table(rows))
    require(sum(counts.values()) == 573, "changed denial count")
    return dict(public_previews=len(expected), denied=sum(counts.values()), reasons=counts,
                additional_admissions=3, registrations=0, inference=False, production=False)


if __name__ == "__main__":
    print(binary(exercise()).decode(), end="")
