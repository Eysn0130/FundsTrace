"""What the case's other books say about one column of a previewed table: is it the other party's account?

A table read for the first time may write the other party's account under a heading no rule knows. The table
alone cannot tell it from a guarantor's, a fee or a sub-account: they look the same. The case can. Where a row's
payment also stands in a second book of the case, on the only row there with the same posting number, amount and
currency, the opposite way and within the pairing tolerance, the other party of the row is that book. The column
that writes the other party's account then holds that book's own number on the row.

`count` reads the whole region and the case's booked payments and returns how many rows are proved so, by how
many different parties and second books, and how many rows speak against. The import's whole-column check and
the review's tool both call it, so that the two cannot differ. It returns counts and places only: no cell text,
no number, no name. The previewed table itself is not in the case yet, so every booked payment is another file's.

Not decided here: the least numbers, the name check, the rival columns and what a count allows. Those are the
import check's (`import_assessed`).
"""
from datetime import datetime
from hashlib import sha256
from typing import NamedTuple

from ... import db, import_balance_proof, mirror_pairs, table_import

VERSION = "second-book-v1"
# Posting numbers looked up in one statement, and the columns the previewed table must have decided.
_BATCH = 2000
_OWN = ("self_account", "self_card")


class Counted(NamedTuple):
    proved: int  # rows whose partner is found and whose cell is that book's account by the case's register
    parties: int  # different accounts among the proved rows, after the register
    books: int  # different second files among them
    against: int  # rows with a partner whose cell is a full number of someone else
    partial: int  # rows with a partner whose cell is no full number (blank, masked, short, text): neither way
    rows: tuple  # the physical rows proved
    against_rows: tuple
    digest: str  # over the rows with a partner, their partners and what each was: the same case gives it again


def _roles(region):
    roles = {}
    for column in sorted(region.decided):
        roles.setdefault(region.decided[column], column)
    return roles


def _text(cells, column, index):
    if column is None:
        return None
    value = cells[column][index]
    return None if value is None or not str(value).strip() else str(value).strip()


def _stamp(roles, cells, index):
    day = _text(cells, roles.get("trade_time"), index)
    if day is None:
        return None
    clock = _text(cells, roles.get("time_part"), index)
    read = table_import._time(f"{day} {clock}" if clock else day)
    return read if isinstance(read, datetime) else None


def count(case_id, region, column):
    """`Counted` for `column` of `region` (one heading row, as `import_queue._whole_region` returns it), or None
    where the table's posting number, amount and way, or time is not decided, so that no row can find a partner."""
    from . import import_queue  # The import queue calls the check that calls this.

    roles = _roles(region)
    number, amount = roles.get("trade_no"), roles.get("amount")
    income, expense = roles.get("income_amt"), roles.get("expense_amt")
    if (number is None or roles.get("trade_time") is None or column not in region.cells
            or (amount is None) == (income is None or expense is None)):
        return None
    combination = import_balance_proof.Combination(
        amount, *((income, expense) if amount is None else (None, None)), 0,
        roles.get("direction") if amount is not None else None)
    own = {table_import._party_key(text) for field in _OWN if (at := roles.get(field)) is not None
           for text in region.cells[at] if text and str(text).strip()}
    asked = []  # (index, posting number, signed movement, currency, time)
    for index in range(len(region.rows)):
        serial = _text(region.cells, number, index)
        if serial is None:
            continue
        movement = import_balance_proof._movement(
            {at: texts[index] for at, texts in region.cells.items()}, combination,
            import_queue._chain_money, import_queue._chain_flag)
        stamp = _stamp(roles, region.cells, index)
        if movement is None or not movement or stamp is None:
            continue  # A row that does not read is neither proved nor against.
        # A blank currency is renminbi, as everywhere; a cell that names none or several does not read.
        currency = _text(region.cells, roles.get("currency"), index)
        codes = sorted(set(table_import._currency_codes(currency))) if currency else ["CNY"]
        if len(codes) != 1:
            continue
        asked.append((index, serial, movement, codes[0], stamp))
    if not asked:
        return Counted(0, 0, 0, 0, 0, (), (), sha256(b"[]").hexdigest())
    booked = {}
    serials = sorted({item[1] for item in asked})
    for start in range(0, len(serials), _BATCH):
        for flow in db.q_raw("""select id, trade_no, trade_time, amount, coalesce(currency,'CNY') currency,
                payer_account, payee_account, self_account from flows
                where case_id=? and trade_no in (select unnest(?::varchar[]))
                  and coalesce(self_account,'')<>''""", [case_id, serials[start:start + _BATCH]]):
            booked.setdefault(flow["trade_no"], []).append(flow)
    tolerance = mirror_pairs.TOLERANCE
    partners = {}
    for index, serial, movement, currency, stamp in asked:
        found = []
        for flow in booked.get(serial, ()):
            way = (1 if flow["self_account"] == flow["payee_account"] else
                   -1 if flow["self_account"] == flow["payer_account"] else 0)
            # The opposite way: money into this table's book left the other, and the reverse.
            if (way == 0 or (movement > 0) == (way > 0) or flow["amount"] != abs(movement)
                    or flow["currency"] != currency or flow["trade_time"] is None
                    or abs(flow["trade_time"] - stamp) > tolerance
                    or table_import._party_key(flow["self_account"]) in own):
                continue
            found.append(flow)
        if len(found) == 1:
            partners[index] = found[0]
    if not partners:
        return Counted(0, 0, 0, 0, 0, (), (), sha256(b"[]").hexdigest())
    cells = region.cells[column]
    written = {index: str(cells[index] or "").strip() for index in partners}
    spellings = sorted({flow["self_account"] for flow in partners.values()}
                       | {text for text in written.values() if text and "*" not in text})
    register = {}
    for start in range(0, len(spellings), _BATCH):
        for item in db.q_raw("""select raw_account, account from effective_account_subjects
                where case_id=? and raw_account in (select unnest(?::varchar[]))""",
                             [case_id, spellings[start:start + _BATCH]]):
            register[item["raw_account"]] = item["account"]

    def subject(text):
        return register.get(text) or table_import._party_key(text)

    proved, against, partial, parties = [], [], 0, set()
    for index, flow in sorted(partners.items()):
        text = written[index]
        if not text or "*" in text or not table_import._party_number(text):
            partial += 1
        elif subject(text) == subject(flow["self_account"]) or (
                table_import._party_key(text) == table_import._party_key(flow["self_account"])):
            proved.append(index)
            parties.add(subject(flow["self_account"]))
        else:
            against.append(index)
    sources = {}
    flows = sorted({partners[index]["id"] for index in (*proved, *against)} | {flow["id"] for flow in partners.values()})
    for start in range(0, len(flows), _BATCH):
        for item in db.q_raw("""select flow_id, min(source_id) source_id, min(source_row) record_no from flow_sources
                where case_id=? and flow_id in (select unnest(?::bigint[])) and disposition='imported'
                group by flow_id""", [case_id, flows[start:start + _BATCH]]):
            sources[item["flow_id"]] = (item["source_id"], int(item["record_no"]))
    kinds = {**dict.fromkeys(proved, "proved"), **dict.fromkeys(against, "against")}
    read = sorted((int(region.rows[index]), *sources.get(flow["id"], ("", 0)), kinds.get(index, "partial"))
                  for index, flow in partners.items())
    digest = sha256(repr(read).encode()).hexdigest()
    return Counted(len(proved), len(parties), len({sources[partners[index]["id"]][0] for index in proved
                                                 if partners[index]["id"] in sources}),
                   len(against), partial, tuple(int(region.rows[index]) for index in proved),
                   tuple(int(region.rows[index]) for index in against), digest)
