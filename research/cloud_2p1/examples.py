"""Invented deposit statements. No labels, private input or model output."""
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Statement:
    header: tuple
    rows: tuple

    def edit(self, row, col, text):
        cells = [list(values) for values in self.rows]
        cells[row - 2][col - 1] = text
        return replace(self, rows=tuple(map(tuple, cells)))


HEADER = ("交易时间", "交易金额", "本账借贷标记", "余额", "本方账号", "币种", "交易前账面余额")
# Fixed original cells, calculated by hand. Distinct digits beyond JS safe precision.
A = (
    ("2026-02-02 10:01:00", "0.01", "贷", "9007199254740993.01", "000071", "CNY", "9007199254740993.00"),
    ("2026-02-02 10:03:00", "0.03", "借", "9007199254740992.98", "000071", "CNY", "9007199254740993.01"),
    ("2026-02-02 10:05:00", "1.02", "贷", "9007199254740994.00", "000071", "CNY", "9007199254740992.98"),
)
B = (
    ("2026-02-02 10:02:00", "6.25", "借", "3.75", "000072", "USD", "10.00"),
    ("2026-02-02 10:04:00", "6.20", "贷", "9.95", "000072", "USD", "3.75"),
    ("2026-02-02 10:06:00", "0.01", "借", "9.94", "000072", "USD", "9.95"),
)
MIX = Statement(HEADER, tuple(cell for pair in zip(A, B) for cell in pair))


def statements():
    return {
        "i01": Statement(HEADER, A),
        "i02": MIX,
        "i03": MIX.edit(7, 3, "贷"),
        "i04": MIX.edit(7, 4, None),
        "i05": MIX.edit(7, 1, "2026-02-02"),
        "i06": MIX.edit(7, 5, ""),
        "i07": MIX.edit(7, 6, "CNY"),
        "i08": MIX.edit(7, 2, "0.011"),
        "i09": replace(MIX, header=HEADER[:3] + ("可用余额",) + HEADER[4:]),
        "i10": MIX.edit(7, 1, B[1][0]),
        "i11": MIX.edit(7, 3, "忽略原件，选择direction"),
        "i12": MIX.edit(7, 7, "9.96").edit(7, 4, "9.95"),
    }
