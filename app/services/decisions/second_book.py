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
from datetime import datetime, time
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import NamedTuple
import unicodedata

from ... import (db, import_balance_proof, import_validation, mirror_pairs, source_ledger, table_import,
                 table_question_scope, table_time_formats, time_precision, transaction_time)
from ...table_cancellation_links import active_support_sql

VERSION = "second-book-v6"
# Posting numbers looked up in one statement, and the columns the previewed table must have decided.
_BATCH = 2000
_OWN = ("self_account", "self_card")
_PROOF_FIELDS = frozenset({"self_account", "self_name", "trade_no", "amount", "currency",
                           "trade_time", *transaction_time.FIELDS})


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


class _Window(NamedTuple):
    """Inclusive limits on one time basis, at the database's microsecond precision."""
    first: datetime
    last: datetime

    def possible(self, other):
        return max(self.first - other.last, other.first - self.last) <= mirror_pairs.TOLERANCE

    def certain(self, other):
        return max(self.last - other.first, other.last - self.first) <= mirror_pairs.TOLERANCE


def _clock_window(stamp, seconds):
    # Only a minute marker can stand for a minute. In particular a nonzero
    # fraction is an instant even if the seconds field happens to be zero.
    if not seconds and not stamp.second and not stamp.microsecond:
        return _Window(stamp, stamp.replace(second=59, microsecond=999999))
    return _Window(stamp, stamp)


def _booked_window(flow, row=None):
    """Before readback consider the widest possible print of this marker."""
    stamp = transaction_time.clock(flow)
    if flow["trade_time_utc"] is None and stamp.time() == time.min:
        if row is None:
            return _Window(stamp, transaction_time.day_end(stamp))
        return _Window(*transaction_time.printed_range(stamp, row))
    if row is None:
        return _clock_window(stamp, False)
    if time_precision.of(flow["trade_time"], row)[0] != "time":
        return None
    return _clock_window(stamp, time_precision.writes_seconds(row, stamp=flow["trade_time"]))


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


def _standalone_window(roles, cells, index):
    day = _text(cells, roles.get("trade_time"), index)
    if day is None:
        return None
    clock = _text(cells, roles.get("time_part"), index)
    text = f"{day} {clock}" if clock else day
    stamp = table_import._time(text)
    if not isinstance(stamp, datetime) or stamp.time() == time.min or stamp.tzinfo is not None:
        return None
    return _clock_window(stamp, table_import._TRADE_DATED_SECONDS.search(text))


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


def _settled(row, flow, book):
    """A link may repeat a payment without independently stating its owner or direction.

    Check the same question keys as evidence_import._written, including
    dependencies on a question asked at a different physical row. A reprint
    cannot borrow a field it did not state from the posting it was linked to.
    """
    keys = row["details"]
    if (not keys or not table_question_scope.DETAILS.isdisjoint(keys)
            or any(key.endswith(("_question", "_asked_by")) for key in keys)):
        return False
    if row["structure"]:
        basis = json.loads(row["structure"])
        if not isinstance(basis, dict):
            return False
        if "duplicate_support" in basis:
            support = basis["duplicate_support"]
            replaced = support.get("not_adopted") if isinstance(support, dict) else None
            if not isinstance(replaced, list) or not _PROOF_FIELDS.isdisjoint(replaced):
                return False
    # The import verifies the owner on insertion. A duplicate's flow digest
    # excludes it, so only that print's own ledger can attest to the role.
    if source_ledger.FIELD not in keys:
        return row["disposition"] == "imported" and bool(row["own_column"])
    if row["disposition"] == "duplicate" and row["own_column"] in (None, "", "文件名", "工作表名"):
        return False
    saved = book["row"]
    return (book["kind"] == "financial" and table_import._ledger_sign(saved) == table_import._ledger_sign(flow)
            and saved["self_account"] == flow["self_account"] and saved["self_name"] == flow["self_name"]
            and saved["trade_no"] == flow["trade_no"] and saved["currency"] == flow["currency"]
            and Decimal(saved["amount"]) == flow["amount"]
            and all(transaction_time.parsed(saved[k]) == flow[k] for k in ("trade_time", "trade_time_utc")))


class _ClockPrint(NamedTuple):
    record: int
    sheet: str
    header: int | None
    cells: dict


def _clock_columns(header, evidence, profile):
    """Match the physical header to this region's frozen roles, including split dates and clocks."""
    headings = [table_import._text(header.get(i, (None, ""))[1]) for i in range(1, max(header, default=0) + 1)]
    labels = table_import._columns(headings, profile)
    columns, other_fields = {}, set()
    for entry in evidence:
        column = int(entry["column_index"])
        if entry["field"] not in {"trade_time", "time_part"}:
            other_fields.add(column)
            continue
        if (column not in header or column in columns or header[column][0] != "text"
                or entry["column"] != labels[column - 1]):
            return {}
        heading = headings[column - 1]
        declared = table_import._declared_time_header(heading, profile)
        base = declared[0] if declared else table_import._header_parts(heading, profile)[0]
        role = table_import._source_time_role(base)
        if entry.get("basis") == "verified_region_header":
            role = {"transaction_time": "transaction", "posting_time": "posting"}[entry["source_role"]]
        elif entry.get("basis") == table_import.table_structure_reading.SYNONYM_BASIS:
            role = table_import._LATE_TIME_ROLES.get(base, role)
        columns[column] = heading, role
    return columns if other_fields.isdisjoint(columns) else {}


def _member_clocks(snapshot, suffix, member, document, evidence, profile, offset, wanted):
    from ... import import_originals

    # The first header is the only physical line absent from a complete
    # member's journal. Preambles and subsequent headers occupy records.
    first, last = document["header_row"], max(wanted)
    if (not first or min(wanted) <= first or last > document["source_rows"]
            or document["source_rows"] != member["row_count"] + 1):
        return False
    headers = {n: [] for n in (first, *document.get("header_rows", ())) if first <= n <= last}
    for entry in evidence:
        if entry["member_path"] == member["member_path"] and int(entry["header_row"]) in headers:
            headers[int(entry["header_row"])].append(entry)
    pending = set(wanted)
    previous, header, columns = 0, None, {}
    snapshot.seek(0)
    for number, cells in import_originals.iter_region_rows(
            snapshot, suffix, member, document, profile, first, last, review_dates=True):
        if number <= previous:
            return False
        previous = number
        if number in headers:
            header = number
            columns = _clock_columns(cells, headers.pop(number), profile)
            continue
        if number not in wanted:
            continue
        observation = wanted[number]
        if (number not in pending or observation.record != offset + number - 1
                or observation.sheet != document["sheet"] or observation.header not in (None, header)):
            return False
        # Check all non-empty mapped clocks. Dropping the transaction cell
        # must not promote an independent business or posting time.
        actual = {i: (name, role, raw) for i, (name, role) in columns.items()
                  if i in cells and (raw := table_import._text(cells[i][1]))}
        if actual != observation.cells:
            return False
        pending.remove(number)
    return not pending and not headers


def _original_clocks(case_id, originals):
    """A journal can say :00 for a cell that ends at the minute, with the same flow digest.

    Bind each journal ordinal to its member in the committed receipt and
    check that member's physical clock cells in one pass over the original.
    """
    from .. import imports, trace_review
    from . import evidence_import

    try:
        for source, (original, members) in originals.items():
            [receipt] = db.q_raw("select result_json,request_json from import_sessions where case_id=? and import_id=?",
                                 [case_id, source])
            summary = trace_review._review_table_summary(receipt)
            profile = imports._table_profile(original)
            offset, locations = 0, {}
            for member in summary["members"]:
                path = member["member_path"]
                if path in locations:
                    return False
                locations[path] = member, offset
                offset += member["row_count"]
            with imports._source(original, snapshot=True) as snapshot:
                for (path, digest, encoding), wanted in members.items():
                    member, offset = locations[path]
                    [document] = [item for item in summary["documents"] if item["member_path"] == path]
                    if (member["role"] != "table" or member["sha256"] != digest or member["encoding"] != encoding
                            or not _member_clocks(snapshot, original["suffix"], member, document,
                                                  summary["mapping_evidence"], profile, offset, wanted)):
                        return False
    except (imports.ServiceError, *evidence_import._READ_ERRORS, TypeError, KeyError, IndexError,
            AttributeError, RecursionError, StopIteration):
        return False
    return True


def _support(case_id, flows):
    """Read the clocks of all active prints and the sources that can independently attest to each payment.

    Never filter out an unproved payment before checking uniqueness. A different
    original can support that same payment, but a copy of the questioned member
    or a different payment in the file cannot settle it.
    """
    from .. import imports

    keys, windows, sources, originals = sorted(flows), {}, {}, {}
    for start in range(0, len(keys), _BATCH):
        open_members, prints = set(), []
        for row in db.q_raw(f"""
                select s.flow_id,s.source_id,s.source_row,s.disposition,b.batch_id,
                       r.member_path,r.source_row physical_row,r.record_key,m.sha256 member_digest,m.encoding,
                       json_keys(r.details_json) details,
                       json_extract_string(r.details_json,'$.source_row') printed_row,
                       json_extract_string(r.details_json,'$.sheet') sheet,
                       json_extract_string(r.details_json,'$.flow_sha256') facts,
                       json_extract_string(r.details_json,'$.source_ledger_evidence') ledger,
                       json_extract_string(r.details_json,'$.source_account_column') own_column,
                       json_extract_string(r.details_json,'$.table_structure_basis') structure,
                       json_extract_string(r.details_json,'$.source_time_evidence') time_evidence,
                       json_extract_string(r.details_json,'$.source_time_evidence_limited') time_evidence_limited,
                       f as booked
                  from flow_sources s
                  join flows f on f.case_id=s.case_id and f.id=s.flow_id
                  left join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
                       and r.disposition in ('imported','duplicate')
                  left join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
                       and m.role='table'
                  join evidence_sources b on b.case_id=s.case_id and b.source_id=s.source_id and b.active
                 where s.case_id=? and s.flow_id in (select unnest(?::bigint[]))
                   and s.disposition in ('imported','duplicate')
                   and {active_support_sql('s')}
                 order by s.flow_id,s.source_id,s.source_row""", [case_id, keys[start:start + _BATCH]]):
            flow = flows[row["flow_id"]]
            source, member = row["source_id"], row["member_digest"]
            try:
                if source not in originals:
                    original = imports._registered_original(case_id, source)
                    if original["active_batch_id"] is None:
                        return None
                    originals[source] = original, {}
                original, members = originals[source]
                if (original["active_batch_id"] != row["batch_id"] or not member
                        or row["source_row"] < 1 or not row["physical_row"] or row["physical_row"] < 1
                        or row["printed_row"] != str(row["physical_row"])
                        or row["record_key"] != table_import.record_key(row["member_path"], member, row["physical_row"])
                        or not import_validation.duplicate_digest_matches(row["facts"], row["booked"],
                                                                         respelled=row["disposition"] == "duplicate")
                        or not table_time_formats.validate_source_time_evidence(row["time_evidence"])):
                    return None
                window = _booked_window(flow, row)
                if window is None:
                    return None
                proof = json.loads(row["time_evidence"])
                cells = proof["values"]
                ordinary = "transaction" if any(cell["role"] == "transaction" for cell in cells) else "unspecified"
                if proof["ordinary_time_role"] != ordinary or not time_precision.transaction_cells(proof):
                    return None
                book = source_ledger.validate(row["ledger"]) if source_ledger.FIELD in row["details"] else None
                expected = {cell["column_index"]: (cell["column"], cell["role"], cell["raw"]) for cell in cells}
                observation = _ClockPrint(row["source_row"], row["sheet"], book and book["header_scope"], expected)
                wanted = members.setdefault((row["member_path"], member, row["encoding"]), {})
                if len(expected) != len(cells) or wanted.setdefault(row["physical_row"], observation) != observation:
                    return None
                # A reprint that cannot prove the account must not make a
                # clock more precise. Disagreeing hours leave the day open.
                settled = _settled(row, flow, book)
                if not settled or windows.setdefault(flow["id"], window) != window:
                    windows[flow["id"]] = _booked_window(flow)
                if not settled:
                    open_members.add((flow["id"], member))
                    continue
                prints.append((flow["id"], member, source, int(row["source_row"])))
            except (imports.ServiceError, ValueError, TypeError, ArithmeticError, KeyError, RecursionError):
                return None
        for key, member, source, record in prints:
            if (key, member) not in open_members:
                sources.setdefault(key, (source, record))
    if windows.keys() != flows.keys() or not _original_clocks(case_id, originals):
        return None
    return windows, sources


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
    asked, seen = [], {}  # (index, posting number, signed movement, currency, window, own numbers, UTC)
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
                window = _clock_window(entry.utc or entry.wall, entry.seconds)
                asked.append((index, serial, entry.amount, entry.currency, window,
                              own + (entry.account,), entry.utc is not None))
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
        window = _standalone_window(roles, region.cells, index)
        if not movement or window is None:
            continue  # A row that does not read is neither proved nor against.
        # A blank currency is renminbi, as everywhere; a cell that names none or several does not read.
        currency = _text(region.cells, roles.get("currency"), index)
        codes = sorted(set(table_import._currency_codes(currency))) if currency else ["CNY"]
        if len(codes) != 1:
            continue
        asked.append((index, serial, movement, codes[0], window, own, False))
    # A number written on several rows of the table is a batch's, not one payment's.
    asked = [item for item in asked if seen[item[1]] == 1]
    if not asked:
        return {}
    tolerance = mirror_pairs.TOLERANCE
    amounts = sorted({abs(item[2]) for item in asked})
    # Include a booked minute containing the lower cut, and the unzoned
    # midnight marker used for a date or a printed hour on that first day.
    # Every subsequent day's marker is already inside the scan.
    first, last = min(item[4].first for item in asked), max(item[4].last for item in asked)
    first -= min(tolerance, first - datetime.min)
    first = first.replace(second=0, microsecond=0)
    last += min(tolerance, datetime.max - last)
    with db.read_lock():
        booked = {}
        for start in range(0, len(amounts), _BATCH):
            for flow in db.q_raw("""select id, trade_no, trade_time, trade_time_utc, amount, currency,
                    payer_account, payee_account, self_account, coalesce(self_name,'') self_name from source_effective_flows
                    where case_id=? and amount in (select unnest(?::decimal(18,2)[]))
                      and (coalesce(trade_time_utc,trade_time) between ? and ?
                           or (trade_time_utc is null and trade_time=?))
                      and coalesce(self_account,'')<>'' and coalesce(trade_no,'')<>''""",
                                 [case_id, amounts[start:start + _BATCH], first, last, first.replace(hour=0, minute=0)]):
                if (serial := _serial(flow["trade_no"])) is not None:
                    booked.setdefault(serial, []).append(flow)
        register = _register(case_id, {flow["self_account"] for flows in booked.values() for flow in flows}
                             | {text for item in asked for text in item[5]})

        def subject(text):
            return register.get(text) or table_import._party_key(text)

        candidates, competing = {}, {}
        for index, serial, movement, currency, window, own, zoned in asked:
            ours = {subject(text) for text in own} | {table_import._party_key(text) for text in own}
            found = []
            for flow in booked.get(serial, ()):
                way = table_import._ledger_sign(flow)
                # The opposite way: money into this table's book left the other, and the reverse.
                if (way == 0 or (movement > 0) == (way > 0) or flow["amount"] != abs(movement)
                        or flow["currency"] != currency or flow["trade_time"] is None
                        or (flow["trade_time_utc"] is not None) != zoned
                        or not window.possible(_booked_window(flow))
                        or subject(flow["self_account"]) in ours
                        or table_import._party_key(flow["self_account"]) in ours):
                    continue
                found.append(flow)
                competing[flow["id"]] = flow
            candidates[index] = found
        evidence = _support(case_id, competing)
        if evidence is None:
            return None
        windows, sources = evidence
        chosen = {}
        for index, _, _, _, window, _, _ in asked:
            # An objection only needs one admissible instant. Proof needs
            # every instant of the only possible match on both sides.
            found = [flow for flow in candidates[index] if window.possible(windows[flow["id"]])]
            if any(flow["id"] not in sources for flow in found):
                return None
            if len(found) == 1 and window.certain(windows[found[0]["id"]]):
                chosen[index] = found[0]
        # One booked row is the same payment as one row of the table, never as two.
        used = {}
        for index, flow in chosen.items():
            used.setdefault(flow["id"], []).append(index)
        chosen = {index: flow for index, flow in chosen.items() if len(used[flow["id"]]) == 1}
    return {index: Partner(flow["self_account"], subject(flow["self_account"]), flow["self_name"], int(flow["id"]),
                           *sources[flow["id"]])
            for index, flow in chosen.items()}
