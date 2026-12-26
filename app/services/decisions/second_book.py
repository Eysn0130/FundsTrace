"""Stand-in until the counting function of the research thread is merged: same shape, written for the tests of the check."""
from hashlib import sha256
import json
from typing import NamedTuple

from ... import db, table_import


class Count(NamedTuple):
    proved: int
    parties: int
    books: int
    against: int
    partial: int
    rows: tuple
    against_rows: tuple
    digest: str


def count(case_id, region, column):
    from . import import_queue
    uses = {role: n for n, role in region.decided.items()}
    if not {"trade_no", "trade_time", "amount", "direction"} <= uses.keys() or not uses.keys() & {"self_account", "self_card"}:
        return None
    own = region.cells[uses.get("self_account", uses.get("self_card"))]
    register = {row["raw"]: row["account"] for row in db.q_raw(
        "select raw_account raw,account from effective_account_subjects where case_id=?", [int(case_id)])}
    proved, against, partial, read = [], [], 0, []
    for index, row in enumerate(region.rows):
        cell = lambda role: str(region.cells[uses[role]][index] or "").strip()  # noqa: E731
        number, amount, side, time = cell("trade_no"), import_queue._chain_money(cell("amount")), import_queue._chain_flag(
            cell("direction")), table_import._time(cell("trade_time"))
        text = str(region.cells[column][index] or "").strip()
        full = bool(text) and "*" not in text and table_import._party_number(text)
        partial += not full
        if not number or amount is None or side is None or time is None:
            continue
        found = db.q_raw("""select id,self_account account from flows where case_id=? and trade_no=? and amount=?
            and self_account<>? and (payee_account=self_account)=? and abs(epoch(trade_time)-epoch(?::timestamp))<=120""",
            [int(case_id), number, abs(amount), str(own[index]).strip(), side == "out", time])
        if len(found) != 1 or not full:
            continue
        book = found[0]["account"]
        same = register.get(book, book) == register.get(text, text)
        (proved if same else against).append((row, register.get(book, book)))
        read.append([row, found[0]["id"], same])
    return Count(len(proved), len({book for _, book in proved}), len({book for _, book in proved}), len(against), partial,
                 tuple(row for row, _ in proved), tuple(row for row, _ in against), sha256(json.dumps(read).encode()).hexdigest())
