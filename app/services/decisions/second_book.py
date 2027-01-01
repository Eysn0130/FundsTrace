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
from datetime import datetime, time, timedelta
from hashlib import sha256
import re
from typing import NamedTuple
import unicodedata

from ... import db, import_balance_proof, mirror_pairs, table_import, time_precision, transaction_time
from ...table_cancellation_links import active_support_sql

VERSION = "second-book-v4"
# Posting numbers looked up in one statement, and the columns the previewed table must have decided.
_BATCH = 2000
_OWN = ("self_account", "self_card")


class Counted(NamedTuple):
    proved: int  # rows whose partner is found and whose cell is that book's account by the case's register
    parties: int  # different accounts among the proved rows, after the register
    books: int  # different second files among them
    against: int  # rows with a partner whose cell writes another number, whole, masked or short
    partial: int  # rows with a partner whose cell tells nothing: blank, a word, a masked or cut form of its number
    rows: tuple  # the physical rows proved
    against_rows: tuple
    digest: str  # over the rows with a partner, their partners and what each was: the same case gives it again


class Partner(NamedTuple):
    """The one row of another book that is the same payment as a row of the table."""
    account: str  # that book's own account as it writes it
    subject: str  # and after the case's register
    holder: str  # the holder that book names, "" where it names none
    flow: int
    source: str
    record: int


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


def _fits(text, account):
    """Whether a cell that is no whole number may be the account masked, or cut to its beginning or end."""
    text, account = (unicodedata.normalize("NFKC", value) for value in (text, account))
    account = table_import._party_key(account)
    if "*" in text:
        first, *_, last = (table_import._party_key(part) for part in re.split(r"\*+", text))
        first, last = re.sub(r"^\D+", "", first), re.sub(r"\D+$", "", last)
        return len(first) + len(last) <= len(account) and account.startswith(first) and account.endswith(last)
    digits = "".join(re.findall(r"\d", text))
    return len(digits) >= 4 and (account.startswith(digits) or account.endswith(digits))


def count(case_id, region, column, found=None):
    """`Counted` for `column` of `region` (one heading row, as `import_queue._whole_region` returns it), or None
    where the table's posting number, amount and way, or time is not decided, so that no row can find a partner.
    `found`: what `partners` returned for this region, where several columns are judged."""
    found = partners(case_id, region) if found is None else found
    if found is None or column not in region.cells:
        return None
    if not found:
        return Counted(0, 0, 0, 0, 0, (), (), sha256(b"[]").hexdigest())
    cells = region.cells[column]
    written = {index: str(cells[index] or "").strip() for index in found}
    register = _register(case_id, {text for text in written.values() if text and "*" not in text})
    proved, against, partial = [], [], []
    for index, partner in sorted(found.items()):
        text = written[index]
        same = (register.get(text) or table_import._party_key(text)) == partner.subject or (
            table_import._party_key(text) == table_import._party_key(partner.account))
        if same and table_import.whole_party_number(text):
            proved.append(index)
        elif same or not re.search(r"\d", text) or table_import._identity_placeholder(text) or (
                not table_import.whole_party_number(text) and _fits(text, partner.account)):
            partial.append(index)
        else:
            against.append(index)
    kinds = {**dict.fromkeys(proved, "proved"), **dict.fromkeys(against, "against")}
    # What was read and what each row was, with the version and the column: a change of the register that joins two
    # parties, or of this function, gives another digest.
    read = [VERSION, int(column), *sorted(
        (int(region.rows[index]), partner.source, partner.record, partner.subject, kinds.get(index, "partial"))
        for index, partner in found.items())]
    return Counted(len(proved), len({found[index].subject for index in proved}),
                   len({found[index].source for index in proved if found[index].source}), len(against), len(partial),
                   tuple(int(region.rows[index]) for index in proved),
                   tuple(int(region.rows[index]) for index in against), sha256(repr(read).encode()).hexdigest())


def _register(case_id, spellings):
    spellings, register = sorted(spellings), {}
    for start in range(0, len(spellings), _BATCH):
        for item in db.q_raw("""select raw_account, account from effective_account_subjects
                where case_id=? and raw_account in (select unnest(?::varchar[]))""",
                             [case_id, spellings[start:start + _BATCH]]):
            register[item["raw_account"]] = item["account"]
    return register


def _serial(text):
    """A posting number as evidence of one payment, by the pairing rule: no blank, placeholder, one repeated
    character or short counter of digits (`mirror_pairs._evident_serial`)."""
    return mirror_pairs._evident_serial(text if isinstance(text, str) else None)


def _support(case_id, chosen):
    """A proof needs one actual linked row, not two unrelated column minima.

    Revalidate retained bytes on every pass. A vanished print can be a
    counterexample, so losing it cannot make the other matches stronger.
    """
    from .. import imports

    flows = {flow["id"]: flow for flow in chosen.values()}
    keys, sources, verified = sorted(flows), {}, set()
    for start in range(0, len(keys), _BATCH):
        for row in db.q_raw(f"""
                select s.flow_id,s.source_id,s.source_row,
                       json_extract_string(r.details_json,'$.source_time_evidence') time_evidence,
                       json_extract_string(r.details_json,'$.source_time_evidence_limited') time_evidence_limited
                  from flow_sources s
                  join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
                  join evidence_sources b on b.case_id=s.case_id and b.source_id=s.source_id and b.active
                 where s.case_id=? and s.flow_id in (select unnest(?::bigint[]))
                   and s.disposition in ('imported','duplicate') and r.disposition in ('imported','duplicate')
                   and {active_support_sql('s')}
                 order by s.flow_id,s.source_id,s.source_row""", [case_id, keys[start:start + _BATCH]]):
            flow = flows[row["flow_id"]]
            if time_precision.of(flow["trade_time"], row)[0] != "time":
                return None
            source = row["source_id"]
            if source not in verified:
                try:
                    imports._source(imports._source_session(case_id, source))
                except imports.ServiceError:
                    return None
                verified.add(source)
            if not time_precision.writes_seconds(row, stamp=flow["trade_time"]):
                flow["minute"] = True
            sources.setdefault(flow["id"], (source, int(row["source_row"])))
    return sources if sources.keys() == flows.keys() else None


def partners(case_id, region):
    """{row index: `Partner`} of the rows whose payment stands once in another book, or None where the table's posting
    number, amount and way, or time is not decided.

    A partner is the only booked row with the row's posting number, amount and currency, the opposite way and within
    the pairing tolerance. Three things keep a wrong row out. The way must be decided: an unsigned amount without a
    direction column names no movement, and every such row would read as money in. The posting number must be one
    the pairing rule takes as evidence, written on one row of the table only; and a booked row is the partner of one
    row only. And a booked row of the table's own book is never a partner: its own account is compared with the
    row's own number through the case's register, not by its spelling alone. Everything is read under one lock, so
    that a withdrawal between the reads cannot prove a row on a payment that is gone."""
    from . import import_queue  # The import queue calls the check that calls this.

    roles = _roles(region)
    number, amount = roles.get("trade_no"), roles.get("amount")
    income, expense = roles.get("income_amt"), roles.get("expense_amt")
    if (number is None or roles.get("trade_time") is None
            or (amount is None) == (income is None or expense is None)):
        return None
    if amount is not None and roles.get("direction") is None and not any(
            str(text).strip().startswith("-") for text in region.cells[amount] if text):
        return None
    combination = import_balance_proof.Combination(
        amount, *((income, expense) if amount is None else (None, None)), 0,
        roles.get("direction") if amount is not None else None)
    own_columns = [at for field in _OWN if (at := roles.get(field)) is not None]
    asked, seen = [], {}  # (index, posting number, signed movement, currency, time, the row's own numbers)
    for index in range(len(region.rows)):
        serial = _serial(_text(region.cells, number, index))
        if serial is None:
            continue
        seen[serial] = seen.get(serial, 0) + 1
        own = tuple(text for at in own_columns if (text := _text(region.cells, at, index)) is not None)
        if region.postings is not None:
            # The preview has already applied the header, table and cell
            # scales, status, sign and currency. Never parse those cells a
            # second time at factor one. A rejected row gives no proof.
            entry = region.postings.get(region.rows[index])
            if entry is not None and _serial(entry.number) == serial:
                asked.append((index, serial, entry.amount, entry.currency, entry.utc or entry.wall,
                              own + (entry.account,), entry.utc is not None, entry.seconds))
            continue
        # A standalone column investigation without a preview can use
        # literal base amounts only. It cannot certify an annotated scale.
        if any(region.headings[at] not in table_import._ALIASES[field] and
               table_import._norm(region.headings[at]) not in table_import._ALIASES[field]
               for field, at in (("amount", amount), ("income_amt", income), ("expense_amt", expense))
               if at is not None):
            return None
        row = {at: texts[index] for at, texts in region.cells.items()}
        if amount is None and any(
                (read := import_queue._chain_money(row.get(at))) is not None and read < 0 for at in (income, expense)):
            continue  # A negative figure in an income or expense column turns the way round: the row does not read.
        movement = import_balance_proof._movement(row, combination, import_queue._chain_money, import_queue._chain_flag)
        stamp = _stamp(roles, region.cells, index)
        if movement is None or not movement or stamp is None or stamp.time() == time.min or stamp.tzinfo is not None:
            continue  # A row that does not read is neither proved nor against.
        # A blank currency is renminbi, as everywhere; a cell that names none or several does not read.
        currency = _text(region.cells, roles.get("currency"), index)
        codes = sorted(set(table_import._currency_codes(currency))) if currency else ["CNY"]
        if len(codes) != 1:
            continue
        asked.append((index, serial, movement, codes[0], stamp, own, False, True))
    # A number written on several rows of the table is a batch's, not one payment's.
    asked = [item for item in asked if seen[item[1]] == 1]
    if not asked:
        return {}
    tolerance = mirror_pairs.TOLERANCE
    amounts = sorted({abs(item[2]) for item in asked})
    first, last = min(item[4] for item in asked), max(item[4] for item in asked)
    first -= min(tolerance, first - datetime.min)
    last += min(tolerance, datetime.max - last)
    with db.read_lock():
        booked = {}
        for start in range(0, len(amounts), _BATCH):
            for flow in db.q_raw("""select id, trade_no, trade_time, trade_time_utc, amount, currency,
                    payer_account, payee_account, self_account, coalesce(self_name,'') self_name from source_effective_flows
                    where case_id=? and amount in (select unnest(?::decimal(18,2)[]))
                      and coalesce(trade_time_utc,trade_time) between ? and ?
                      and coalesce(self_account,'')<>'' and coalesce(trade_no,'')<>''""",
                                 [case_id, amounts[start:start + _BATCH], first, last]):
                if (serial := _serial(flow["trade_no"])) is not None:
                    booked.setdefault(serial, []).append(flow)
        register = _register(case_id, {flow["self_account"] for flows in booked.values() for flow in flows}
                             | {text for item in asked for text in item[5]})

        def subject(text):
            return register.get(text) or table_import._party_key(text)

        chosen = {}
        for index, serial, movement, currency, stamp, own, zoned, seconds in asked:
            ours = {subject(text) for text in own} | {table_import._party_key(text) for text in own}
            found = []
            for flow in booked.get(serial, ()):
                way = (1 if flow["self_account"] == flow["payee_account"] else
                       -1 if flow["self_account"] == flow["payer_account"] else 0)
                # The opposite way: money into this table's book left the other, and the reverse.
                if (way == 0 or (movement > 0) == (way > 0) or flow["amount"] != abs(movement)
                        or flow["currency"] != currency or flow["trade_time"] is None
                        or (flow["trade_time_utc"] is not None) != zoned
                        or abs(transaction_time.clock(flow) - stamp) > tolerance
                        or subject(flow["self_account"]) in ours
                        or table_import._party_key(flow["self_account"]) in ours):
                    continue
                found.append(flow)
            if len(found) == 1:
                chosen[index] = found[0]
        # One booked row is the same payment as one row of the table, never as two.
        used = {}
        for index, flow in chosen.items():
            used.setdefault(flow["id"], []).append(index)
        chosen = {index: flow for index, flow in chosen.items() if len(used[flow["id"]]) == 1}
        sources = _support(case_id, chosen)
        if sources is None:
            return None
        # Every possible second in either printed minute must fit, not
        # just the :00 used by the database for its lower bound.
        minute = timedelta(minutes=1) - timedelta(microseconds=1)
        for index, _, _, _, stamp, _, _, seconds in asked:
            if (flow := chosen.get(index)) is None:
                continue
            delta = transaction_time.clock(flow) - stamp
            if (delta > tolerance - (minute if flow.get("minute") else timedelta())
                    or -delta > tolerance - (timedelta() if seconds else minute)):
                del chosen[index]
    return {index: Partner(flow["self_account"], subject(flow["self_account"]), flow["self_name"], int(flow["id"]),
                           *sources[flow["id"]])
            for index, flow in chosen.items()}
