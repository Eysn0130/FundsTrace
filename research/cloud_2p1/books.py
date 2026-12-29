"""Synthetic two-sided source files. Every row is a distinct physical observation."""
from dataclasses import dataclass, replace

HEADER = ("交易时间", "本方账号", "对方账号", "借贷标志", "交易金额", "余额", "币种", "交易流水号",
          "参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号", "本方户名", "对方户名", "摘要")
A, B, C = "SYN-A-0001", "SYN-B-0002", "SYN-C-0003"


@dataclass(frozen=True)
class Posting:
    stamp: str
    owner: str
    peer: str
    flag: str
    balance: str
    serial: str
    ref: str
    currency: str = "CNY"
    amount: str = "12.34"
    memo: str = "转账"

    def cells(self):
        domain = ("SYN-BANK", "SYN-CLEAR", "SYN-PAY") if self.ref else ("", "", "")
        return (self.stamp, self.owner, self.peer, self.flag, self.amount, self.balance, self.currency,
                self.serial, *domain, self.ref, "Holder-"+self.owner, "Holder-"+self.peer if self.peer else "", self.memo)


def csv(rows):
    return ("\n".join(",".join(row) for row in [HEADER, *(p.cells() for p in rows)]) + "\n").encode()


P = Posting("2026-03-05 10:00:00", A, B, "借", "87.66", "SYN-TX-000001", "SYN-REF-000001")
Q = Posting("2026-03-05 10:00:03", B, A, "贷", "12.34", P.serial, P.ref)
D = replace(P, stamp="2026-03-05", ref="", serial="", balance="")
U = replace(P, ref="", serial="SYN-LOCAL-000001")
V = replace(Q, ref="", serial="SYN-LOCAL-000002")


def pairs():
    return {
        "p01": ((P,), (Q,)),
        "p02": ((U,), (V, replace(V, stamp="2026-03-05 10:00:06", serial="SYN-LOCAL-000003", balance="24.68"))),
        "p03": ((P,), (replace(Q, owner=C),)),
        "p04": ((U, replace(U, stamp="2026-03-05 10:00:02", serial="SYN-RETURN-01", balance="100.00",
                            flag="贷", memo="冲正"),
                 replace(U, stamp="2026-03-05 10:00:04", serial="SYN-REPAY-01", balance="87.66")), (V,)),
        "p05": ((D, D),),
        "p06": ((replace(D, serial="SYN-DAY-0001"), replace(D, serial="SYN-DAY-0002")),),
        "p07": ((P,), (replace(Q, currency="USD"),)),
        "p08": ((U,), (V,)),
        "p09": ((P,), (replace(Q, peer=""),)),
        "p10": ((P, replace(P, stamp="2026-03-05 10:00:05", balance="75.32")), (Q,)),
        "p11": ((P,), (replace(Q, stamp="2026-03-05 09:00:00"),)),
        "p12": ((replace(P, balance=""),), (replace(Q, balance=""),)),
    }
