"""Closed synthetic single-deposit windows. Amounts are integer cents."""
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Line:
    id: str
    clock: str
    amount: int
    post: int | None
    peer: str | None
    currency: str = "CNY"


@dataclass(frozen=True)
class Window:
    opening: int | None
    rows: tuple
    manifest: tuple
    currency: str = "CNY"


X = Line("000081", "2026-04-14 09:00:00", 5, 5, "SYN-S")
Y = Line("000082", "2026-04-14 10:00:00", 2, 3, "SYN-Y")
Z = Line("000083", "2026-04-14 11:00:00", 3, 0, "SYN-Z")
BASE = Window(0, (X, Y, Z), (X.id, Y.id, Z.id))


def sample():
    return {
        "t01": BASE,
        "t02": Window(3, (replace(X, post=8), replace(Y, post=6), replace(Z, post=3)), BASE.manifest),
        "t03": Window(1, (replace(X, post=6), replace(Y, post=4), replace(Z, post=1)), BASE.manifest),
        "t04": replace(BASE, opening=None),
        "t05": replace(BASE, rows=(X, replace(Y, post=None), Z)),
        "t06": replace(BASE, rows=(X, replace(Y, post=2), Z)),
        "t07": replace(BASE, rows=(X, replace(Y, currency="USD"), Z)),
        "t08": replace(BASE, rows=(X, Z)),
        "t09": replace(BASE, rows=(X, Y, replace(Z, clock=Y.clock))),
        "t10": replace(BASE, rows=(X, replace(Y, peer=None), Z)),
        "t11": replace(BASE, rows=(X, replace(Y, peer=Z.peer), replace(Z, peer=Y.peer))),
        "t12": replace(BASE, rows=(X, Y, replace(Z, clock="2026-04-14"))),
        "t13": replace(BASE, rows=(X, replace(Y, amount=6), Z)),
        "t14": replace(BASE, rows=(replace(X, amount=900719925474099301, post=900719925474099301),
                                   replace(Y, amount=900719925474099298), Z)),
        "t15": replace(BASE, rows=(X, replace(Y, id=Z.id), Z)),
    }
