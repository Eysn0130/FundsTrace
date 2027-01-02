"""Bind ``app.posting_prints`` to one upload: which rows print a posting that another row states already.

``held_rows`` asks twice. ``within`` reads the rows of each file of the upload: stretches listed again, and
one account listed once for each card or holder name. ``across`` reads them against the rows registered in
the case and those of the other files of the upload: the same original cells read otherwise at the time, or
the same own account, second, amount and direction with one balance or one transaction number where
nothing both rows write differs. Both name for a row the row or flow it prints. ``adopt`` then
gives the row the facts that posting is booked under and keeps its own reading's digest, so every
writer, check and package sees one set of facts.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict
from decimal import Decimal
from functools import lru_cache
from itertools import chain, islice, product
from math import prod
import datetime as dt
import json
import re

from app import balance_chain, counterparty, db, evidence_resolution, import_validation, importer, interval_walk, posting_prints, same_ledger_repeat, source_ledger, table_amount_sign as sign, table_import as table
from app import time_precision
from . import import_posting_overlap as overlap

PLAN_KEY = "_relisted_rows"
FIELDS = (*table.STORED_FLOW_FIELDS, "self_account", "self_name")
ALSO_STATES = "also_states"
# A duplicate whose file prints one balance after every payment (``mark_still``).
STANDS_STILL = "balance_stands_still"
# The longest summary kept there as it is, in bytes: the detail is bounded, and a longer one is kept as digests.
SUMMARY_KEPT = 200
# The holder a duplicate writes beside its own account where the posting was booked under another writing.
OWN_NAME = "own_name"
# And the transaction number it writes where the posting was booked under another one.
OWN_NUMBER = "own_number"
# Marks a row that writes another party than its posting was booked with, or a blank (counterparty_copies).
PARTY = "party"
# Columns that number the pages of a statement.
PAGE_NUMBERS = frozenset(("页码", "页号", "页次", "页数", "页"))
# Of one written time: how many ways to count its batches are all tried, and balances it may have opened with.
WALKS_TRIED, OPENINGS_TRIED = 64, 4


def second(row, details):
    """The row's written clock, None when it states a date or a whole minute only."""
    when = same_ledger_repeat.moment(row)
    if when is None or when[1]:
        return None
    clock = when[0][1]
    if not clock.second and not clock.microsecond and not time_precision.writes_seconds(
            {"time_evidence": details.get("source_time_evidence"),
             "time_evidence_limited": details.get("source_time_evidence_limited")}, stamp=clock):
        return None
    return when[0]


def _mapped(roles, member, original):
    return frozenset().union(*roles.get((member, original[0]), {}).values())


def _unnamed(original):
    """What the cells under no heading of a readable row state."""
    named = overlap._named_cells(original, frozenset())
    return overlap._unnamed_texts(named[1]) if named is not None else None


def _own_side(row):
    """``payer`` or ``payee``: the end of the posting the row's own account is, None when neither or both."""
    own = row.get("self_account") or ""
    ends = [side for side in ("payer", "payee") if own and row.get(side + "_account") == own]
    return ends[0] if len(ends) == 1 else None


def original_cells(original, aside=frozenset()):
    """What every cell of an original row writes (``posting_prints.written``) under its header, its place in the
    list aside; None where it cannot be read.

    ``aside``: columns left out as well.
    """
    if (read := overlap._repeat_cells(original)) is None:
        return None
    region, found = read
    headings = original[2][0]
    return region, tuple(None if index in aside or index < len(headings) and table._norm(headings[index]) in overlap._ROW_ORDINAL
                         else posting_prints.written(cell) for index, cell in enumerate(found))


def _names_own_number(heading):
    """Whether a heading says that its column holds the own account or card number."""
    own = ("self_account", "self_card")
    return (heading in table._IDENTITY_TIERS or heading in table._QUERY_OWNER_HEADINGS or table._own_identity_heading(heading) is not None
            or table._OWN_IDENTITY_FIELDS.get(heading) in own or table._ORDINARY_ROLES.get(heading) in own)


def beside_own_number(case, flows):
    """``{flow: {what one of its original rows writes}}``: every cell of the row under its header, but for the own
    account and card numbers and its place in the list. A flow no retained original states is left out."""
    places = defaultdict(lambda: defaultdict(dict))
    for row in db.q_raw("""select fs.flow_id,fs.source_id,r.member_path,r.source_row,m.sha256 from flow_sources fs
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))""", [case, sorted(flows)]):
        places[row["source_id"]][row["member_path"], row["sha256"]].setdefault(int(row["source_row"]), set()).add(row["flow_id"])
    found = defaultdict(set)
    from . import imports
    for source, members in sorted(places.items()):
        saved = db.q_raw("""select s.*,p.parser_version from import_sessions s
            join import_sources p on p.case_id=s.case_id and p.source_id=s.import_id
            where s.case_id=? and s.import_id=? and s.source_state='retained' and s.result_json is not null
                -- Written with the rows; the stage follows once the case has been read.
                and s.stage in ('done','importing')""", [case, source])
        summary = (json.loads(saved[0]["result_json"] or "{}").get("table_summary") or {}) if saved else {}
        if not summary.get("documents"):
            continue
        own = defaultdict(set)
        for column in summary.get("mapping_evidence") or ():
            if column.get("field") in ("self_account", "self_card") and column.get("column_index"):
                own[column.get("member_path"), int(column.get("header_row") or 0)].add(int(column["column_index"]) - 1)
        rows = {path: numbers for (path, _), numbers in members.items()}
        originals = overlap._original_rows(saved[0], {path: sha for path, sha in members}, {
            document["member_path"]: document for document in summary["documents"]}, {path: set(numbers) for path, numbers in rows.items()},
            saved[0]["parser_version"], imports._source)
        for (path, number), original in originals.items():
            if original and original[2] is not None and (cells := original_cells(original, own[path, original[0]] | {
                    index for index, heading in enumerate(original[2][0]) if _names_own_number(table._norm(heading))})) is not None:
                headings = tuple(map(table._norm, original[2][0]))
                for flow in rows[path].get(number, ()):
                    found[flow].add((source, path, headings, cells[1]))
    return found


def _described(original, columns, named):
    """The columns of a row that only describe the posting: names (``named``: the account tells whose), banks, texts."""
    fields = {"summary", "channel", "counter_bank", "payer_bank", "payee_bank", "self_name"}
    if named:
        fields |= {"counter_name", "payer_name", "payee_name"}
    return frozenset().union(*(found for field, found in columns.items() if field in fields)) | {
        index for index, heading in enumerate(original[2][0])
        if overlap._REMARK_HEADING.search(table._norm(heading)) and not any(index in found for found in columns.values())}


def _instant(row):
    return row.get("trade_time_utc") is not None, importer._tkey(row.get("trade_time_utc") or row["trade_time"])


STILL = "_still"
# The file a row stands in, its own account and its currency (``_Agreement``).
BOOK = "_book"


def _stand_still(rows):
    """The groups of ``(group, posting, balance)``, in the order of their file, whose every balance is one, two of them on
    neighbouring rows that state two postings: money moved and the balance did not, so it is not the balance after the
    payment. A row without a balance between two may have brought it back."""
    seen, before, stand = defaultdict(set), {}, set()
    for group, posting, balance in rows:
        if balance is not None:
            seen[group].add(balance)
            if group in before and before[group][0] == balance and before[group][1] != posting:
                stand.add(group)
        before[group] = balance, posting
    return {group for group in stand if len(seen[group]) == 1}


def _posting(row):
    return (*_instant(row), Decimal(str(row["amount"])), _own_side(row) == "payer")


class Rows(dict):
    """The rows of an upload by position, and in ``still`` those whose balance stands still in their file: beside another
    file's balance it is a blank cell (``posting_prints.balances``)."""
    still = frozenset()
    books, agree = {}, None


class _Accounts(set):
    """``still_accounts``, and the positions of ``Rows.still`` with the books of its rows."""
    rows = frozenset()
    books, agree = {}, None


def _local_day(row):
    """The day of a payment as the bank's clock showed it."""
    if (utc := row.get("trade_time_utc")) is None:
        return importer._tkey(row["trade_time"])[:10]
    return importer._tkey((utc if isinstance(utc, dt.datetime) else dt.datetime.fromisoformat(utc)) + dt.timedelta(hours=8))[:10]


class _Agreement:
    """Whether two books (one own account and currency in one file) list the same payments, one to one, on the days both
    cover, and more than one of them. Only then is a balance that stands still in one of them told to be no balance: an
    excerpt that leaves out the payments between shows an emptied account the same way, and its payments are its own."""
    def __init__(self, case, rows, excluded):
        self.case, self.excluded, self.days, self.known = case, sorted(excluded), defaultdict(Counter), {}
        for book, row in rows:
            self.days[book][_local_day(row), Decimal(str(row["amount"])), _own_side(row) == "payer"] += 1
        self.loaded = set()

    def _load(self, own):
        self.loaded.add(own)
        for row in db.q_raw("""
                select f.source_id,r.member_path,v.self_account own,coalesce(v.currency,'CNY') currency,
                       strftime(coalesce(v.trade_time_utc+interval 8 hour,v.trade_time),'%Y-%m-%d') as on_day,
                       v.amount,v.payer_account=v.self_account paid,count(*) n
                from flows v join flow_sources f on f.case_id=v.case_id and f.flow_id=v.id
                join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
                join import_source_operations op on op.case_id=f.case_id and op.source_id=f.source_id and op.active
                where v.case_id=? and v.self_account=? and v.amount<>0 and r.disposition in ('imported','duplicate')
                  and f.source_id not in (select unnest(?::varchar[])) group by all""", [self.case, own, self.excluded]):
            self.days[row["source_id"], row["member_path"], row["own"], row["currency"]][row["on_day"], row["amount"], row["paid"]] += row["n"]

    def __call__(self, one, other):
        if one is None or other is None or one == other:
            return False
        pair = frozenset((one, other))
        if pair not in self.known:
            for own in {one[2], other[2]} - self.loaded:
                self._load(own)
            left, right = self.days.get(one), self.days.get(other)
            if not left or not right:
                self.known[pair] = False
                return False
            first = max(min(day for day, *_ in book) for book in (left, right))
            last = min(max(day for day, *_ in book) for book in (left, right))
            left, right = (Counter({key: n for key, n in book.items() if first <= key[0] <= last}) for book in (left, right))
            self.known[pair] = left == right and left.total() > 1
        return self.known[pair]


def by_position(rows):
    """``rows`` as ``Rows``, their books not yet read (``read_books``)."""
    return Rows((row["_source_row"], row) for row in rows)


def read_books(case, plan, found, excluded=()):
    """What ``Rows`` tells of its books. Before any row takes the facts of another."""
    group = lambda pos, row: (plan["records"][pos - 1]["member_path"], row.get("self_account"), row.get("currency") or "CNY")
    paying = [(pos, row) for pos, row in sorted(found.items()) if row.get("self_account") and Decimal(str(row["amount"] or 0))]
    if still := _stand_still((group(pos, row), _posting(row), same_ledger_repeat.decimal(row.get("balance"))) for pos, row in paying):
        found.still = frozenset(pos for pos, row in paying if row.get("balance") is not None and group(pos, row) in still)
    found.books = {pos: (None, *group(pos, row)) for pos, row in paying}
    found.agree = _Agreement(case, ((found.books[pos], row) for pos, row in paying), excluded)


def still_flows(case, flows, excluded=()):
    """Those of the registered flows whose balance stands still in the file they were booked from."""
    if not flows:
        return set()
    support = f"json_extract_string(json_extract_string(r.details_json,'$.{table.table_structure_reading.DETAIL_FIELD}'),'$.duplicate_support')"
    rows = db.q_raw(f"""
            with asked as materialized (
              select f.flow_id,f.source_id,r.member_path,v.self_account own,v.currency
              from flow_sources f join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
              join import_source_operations op on op.case_id=f.case_id and op.source_id=f.source_id and op.active
              join flows v on v.case_id=f.case_id and v.id=f.flow_id
              where f.case_id=? and f.flow_id in (select unnest(?::bigint[])) and r.disposition='imported' and v.balance is not null
                and f.source_id not in (select unnest(?::varchar[]))
            ), books as (select distinct source_id,member_path,own,currency from asked
            ), listed as materialized (
              select b.*,r.record_no,r.disposition='duplicate' again,v.balance,v.trade_time_utc,v.trade_time,v.amount,v.payer_account,v.payee_account,v.self_account,
                     case when r.disposition='duplicate' then r.details_json end details
              from books b join import_records r on r.case_id=? and r.source_id=b.source_id and r.member_path=b.member_path
              join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
              join flows v on v.case_id=f.case_id and v.id=f.flow_id and v.self_account=b.own and v.currency=b.currency
              where r.disposition in ('imported','duplicate') and v.amount<>0
            )
            select r.* exclude(details),{support.replace("r.details_json", "r.details")} support from listed r
            order by source_id,member_path,record_no""", [case, sorted(flows), sorted(excluded), case])
    group = lambda row: (row["source_id"], row["member_path"], row["own"], row["currency"])
    told, stated = set(), []
    for row in rows:
        support = json.loads(row["support"] or "{}") if row["again"] else {}
        if support.get(STANDS_STILL):
            told.add(group(row))
        elif "balance" in support.get("not_adopted", ()):
            row["balance"] = same_ledger_repeat.decimal((support.get(ALSO_STATES) or {}).get("balance"))
        stated.append((group(row), _posting(row), row["balance"]))
    if not (still := told | _stand_still(stated)):
        return set()
    return {row["flow_id"] for row in db.q_raw("""
            select f.flow_id,f.source_id,r.member_path,v.self_account own,v.currency from flow_sources f
            join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
            join flows v on v.case_id=f.case_id and v.id=f.flow_id
            where f.case_id=? and f.flow_id in (select unnest(?::bigint[])) and r.disposition='imported'""", [case, sorted(flows)])
            if group(row) in still}


def sql_written_balance(record, balance):
    """SQL: the balance an import record writes itself, ``balance`` being that of the payment it is a row of. One that joined a
    payment another file booked keeps where it writes another, or none (``ALSO_STATES``)."""
    support = f"json_extract_string(json_extract_string({record}.details_json,'$.{table.table_structure_reading.DETAIL_FIELD}'),'$.duplicate_support')"
    return f"""(case when {record}.disposition='duplicate' and contains(coalesce(json_extract_string({support},'$.not_adopted'),''),'"balance"')
        then try_cast(json_extract_string({support},'$.{ALSO_STATES}.balance') as decimal(38,10)) else {balance} end)"""


def still_accounts(by_position, accounts, case, excluded=()):
    """The own accounts whose written balance never follows their postings, in this upload and in the case: always
    zero, or the same after every one. A posting listed again is one."""
    seen, moved = defaultdict(set), defaultdict(set)
    for row in by_position.values():
        account = row.get("self_account")
        if account in accounts and (balance := same_ledger_repeat.decimal(row.get("balance"))) is not None and Decimal(str(row["amount"] or 0)):
            if len(moved[account]) < 2:
                moved[account].add((*_instant(row), Decimal(str(row["amount"])), _own_side(row) == "payer"))
            if len(seen[account]) < 2:
                seen[account].add(balance)
    # Whichever file came first: what the case holds of an account that has one balance here tells as well.
    if asked := sorted(account for account, balances in seen.items() if len(balances) == 1):
        for row in db.q_raw("""
                select v.self_account account,min(v.balance) low,max(v.balance) high,{postings} from flows v
                where v.case_id=? and v.self_account in (select unnest(?::varchar[])) and v.balance is not null and v.amount<>0
                  and exists (select 1 from flow_sources f where f.case_id=v.case_id and f.flow_id=v.id
                              and f.source_id not in (select unnest(?::varchar[]))) group by 1""".replace("{postings}", ",".join(
                f"{pick}((v.trade_time_utc is not null,coalesce(v.trade_time_utc,v.trade_time),v.amount,v.payer_account=v.self_account)) {name}"
                for pick, name in (("min", "first"), ("max", "last")))), [case, asked, sorted(excluded)]):
            seen[row["account"]] |= {row["low"], row["high"]}
            for posting in (row["first"], row["last"]):
                utc, stamp, amount, paid = posting.values() if isinstance(posting, dict) else posting
                moved[row["account"]].add((utc, importer._tkey(stamp), amount, paid))
    found = _Accounts(account for account, balances in seen.items() if len(balances) == 1 and (len(moved[account]) > 1 or balances == {0}))
    if isinstance(by_position, Rows):
        found.rows, found.books, found.agree = by_position.still, by_position.books, by_position.agree
    return found


def _blocks(groups, by_position, actual, records):
    """``{position: position}`` of the stretches a sheet lists again (``posting_prints.blocks``)."""
    sheets = defaultdict(set)
    for group in groups:
        for member, positions in group.items():
            if len(positions) > 1:
                sheets[member].update(positions)
    sheets = {member: sorted(found) for member, found in sheets.items() if len(found) >= 2 * posting_prints.SHOWN}
    if not sheets:
        return {}
    order = {pos: turn for turn, pos in enumerate(sorted(by_position))}
    found = {}
    for member, positions in sheets.items():
        lines, before = [], None
        for pos in positions:
            if before is not None and order[pos] != order[before] + 1:
                # Rows stated once lie between: no stretch reaches across them.
                lines.append(posting_prints.Line(0, -pos, None, None, False, None, None))
            before, row, original = pos, by_position[pos], actual.get((member, records[pos].number))
            clock = records[pos].clock
            lines.append(posting_prints.Line(pos, records[pos].number, original_cells(original), clock, clock is not None,
                                             same_ledger_repeat.decimal(row.get("balance")), same_ledger_repeat.movement(row)))
        found.update(posting_prints.blocks(lines))
    return found


def _tables_of(plan, by_position, noted=None):
    """``{(member, header row): [position]}`` of the upload's tables, ``{member: [header row]}`` and ``{position: row}``.
    ``noted`` is told each position with its record's details, which are read here anyway."""
    headed = {document["member_path"]: sorted(document.get("header_rows") or ()) for document in plan["documents"]}
    tables, lines = defaultdict(list), {}
    for pos in sorted(by_position):
        entry = plan["records"][pos - 1]
        lines[pos] = entry["source_row"]
        if noted is not None:
            noted(pos, entry["details"])
        headers = headed.get(entry["member_path"], ())
        if index := bisect_left(headers, entry["source_row"]):
            tables[entry["member_path"], headers[index - 1]].append(pos)
    return tables, headed, lines


def _lines(rows, ordinals=()):
    """What each line of a sheet writes, but for the columns ``ordinals``."""
    lines = [tuple("" if index in ordinals else (table._text(cell), getattr(cell, "formula", False), table._text(getattr(cell, "stored", None)))
                   for index, cell in enumerate(line)) for line in rows]
    # Blank lines and cells at the end say nothing.
    lines = [line[:max((place + 1 for place, cell in enumerate(line) if cell and cell[0]), default=0)] for line in lines]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _ordinals(rows, header, numbers):
    """The columns of a table that only count its rows (``numbers``: their lines)."""
    return {index for index, name in enumerate(overlap._row_numbers_named(tuple(map(table._text, rows[header - 1])), rows, header, (), numbers))
            if table._norm(name) in overlap._ROW_ORDINAL}


def table_prints(plan, by_position, sheets_of, noted=None):
    """Whole tables and repeated page heads of this one reading of the journal."""
    layout = _tables_of(plan, by_position, noted)

    def originals(members):
        nonlocal layout
        # Never carry the journal projection across a call out to the original reader.
        layout = None
        return sheets_of(members)

    twice = same_tables(plan, by_position, originals, layout)
    return twice, *page_heads(plan, by_position, sheets_of, twice, layout)


def same_tables(plan, by_position, sheets_of, layout=None):
    """``{position: (position, note)}``: the rows of a table the upload holds twice, the same in every cell.

    One of them counts, whatever its rows write (ruling of 2026-12-24, 14:17 and 15:49): it is told from the whole
    table as the original writes it, before any row is compared. Two sheets, or files of one archive or folder, are
    the same with all that stands above and below their rows. Below another heading of one sheet a table is the same
    with its title, and has to list more than one kind of row. ``sheets_of(members)``: ``[(member, rows)]``, asked
    only for tables whose rows were read alike.
    """
    tables, headed, lines_of = layout or _tables_of(plan, by_position)
    row_of = lines_of.__getitem__

    def scope(pos):
        # Where the user declared no bank, the scope names the file alone.
        stated = by_position[pos].get("_occurrence_scope")
        return stated if overlap._declared(stated) else ""

    def alike(groups, *, varied=False):
        """The groups of tables, each a list of ``(header row, positions)``, whose rows were read the same."""
        found = defaultdict(list)
        for name, parts in groups:
            found[tuple((row_of(pos) - header, scope(pos), _facts(by_position[pos])) for header, positions in parts
                        for pos in positions)].append((name, [pos for _, positions in parts for pos in positions]))
        # Every table in a group has this exact tuple of facts in order.
        # For a repeated section, check variation before releasing the tuple.
        return [group for said, group in found.items() if len(group) > 1 and said
                and (not varied or any(facts != said[0][2] for _, _, facts in said))]

    members = defaultdict(list)
    for (member, header), positions in tables.items():
        members[member].append((header, positions))
    whole = alike(members.items())
    parts = []
    for member, sections in members.items():
        if len(sections) > 1:
            groups = (((member, header), [(header, positions)]) for header, positions in sections)
            parts.extend(alike(groups, varied=True))
    wanted = {name for group in whole for name, _ in group} | {name[0] for group in parts for name, _ in group}
    if not wanted:
        return {}
    said, written = {}, _lines
    for member, rows in sheets_of(wanted):
        said[member] = written(rows)
        ends = [0]
        for header in headed[member]:
            ends.append(row_of(tables[member, header][-1]) if (member, header) in tables else header)
        tail = written(rows[ends[-1]:])
        for header, start, end in zip(headed[member], ends, ends[1:]):
            above = written(rows[start:header])
            # What closes the table before stands above the next one's title.
            if start and tail and above[:len(tail)] == tail:
                above = above[len(tail):]
            ordinals = _ordinals(rows, header, [*map(row_of, tables.get((member, header), ()))])
            while above and not above[0]:
                above.pop(0)
            said[member, header] = above, written(rows[header:end], ordinals)
    found = {}
    for groups, note in ((whole, "另一张表"), (parts, "前一张相同的表")):
        for group in groups:
            firsts = {}
            for name, positions in group:
                # An original that cannot be read again: every field read of so many rows, line by line, says as much.
                if name not in said and len({_facts(by_position[pos]) for pos in positions}) < posting_prints.SECONDS_SHOWN:
                    continue
                kept = firsts.setdefault(repr(said.get(name)), positions)
                for pos, first in zip(positions, kept):
                    if pos != first and pos not in found and first not in found:
                        found[pos] = first, (f"本行与同一次导入内{note}第{row_of(first)}行逐格相同，是同一张表再列一遍，"
                                             "与该行是同一笔，不新增资金。")
    return found


def _prefix_lengths(joined):
    """The longest proper prefix ending at each position, including overlapping repeats."""
    lengths = [0]
    for item in joined[1:]:
        length = lengths[-1]
        while length and joined[length] != item:
            length = lengths[length - 1]
        lengths.append(length + (joined[length] == item))
    return lengths


def _overlap(first, second):
    """How many of the last of ``first`` are the first of ``second``, in the same order: the most that are."""
    return _prefix_lengths([*second, None, *first[-len(second):]])[-1]


def page_heads(plan, by_position, sheets_of, taken, layout=None):
    """``(proved, asked)`` of the first rows under a repeated header that are the last rows before it once more, the same in
    every cell and in the same order (coordinator rulings of 2026-12-29): a page that begins with the end of the page before.

    ``proved``: ``{position: (position, note)}``. The balances run on through these rows, and together the rows move the account:
    paid once more, they would leave other balances. They count once, whatever their clock. ``asked``: ``{position:
    (position, header row)}``, where the rows add up to nothing or no balance tells: both count, and one question is asked for the
    page. Rows equal to earlier ones that do not stand right before the header are not looked at. ``taken``: rows of a table told
    to be another's copy.
    """
    if all(len(document.get("header_rows") or ()) < 2 for document in plan["documents"]):
        return {}, {}
    tables, headed, lines_of = layout or _tables_of(plan, by_position)
    found = []
    for member, headers in headed.items():
        for before, header in zip(headers, headers[1:]):
            first, second = (tables.get((member, at), ()) for at in (before, header))
            if not first or not second or not taken.keys().isdisjoint((first[-1], second[0])):
                continue
            facts = [[(by_position[pos].get("_occurrence_scope") if overlap._declared(by_position[pos].get("_occurrence_scope")) else "",
                       _facts(by_position[pos])) for pos in positions] for positions in (first[-len(second):], second)]
            if many := _overlap(*facts):
                found.append((member, before, header, first, second, many))
    if not found:
        return {}, {}
    sheets, unread = dict(sheets_of({member for member, *_ in found})), defaultdict(list)
    for record in plan["records"]:
        if record["disposition"] in ("unresolved", "review") and record["source_row"] is not None:
            unread[record["member_path"]].append(record["source_row"])
    headings = defaultdict(list)
    for column in plan.get("mapping_evidence") or ():
        if column.get("field") == "balance":
            headings[column.get("member_path")].append(column.get("column"))
    proved, asked = {}, {}
    for member, before, header, first, second, many in found:
        tail, head, told = first[-many:], second[:many], True
        if rows := sheets.get(member):
            if _lines([rows[before - 1]]) != _lines([rows[header - 1]]):
                continue
            aside = set().union(*(_ordinals(rows, at, [lines_of[pos] for pos in positions]) for at, positions in ((before, first), (header, second))))
            aside |= {index for index, cell in enumerate(rows[header - 1]) if table._norm(table._text(cell)) in PAGE_NUMBERS}
            told = all(_lines([rows[lines_of[pos] - 1]], aside) == _lines([rows[lines_of[kept] - 1]], aside) for pos, kept in zip(head, tail))
        # A line nobody read between them may be a payment, but for one that writes a single cell, as a page's number.
        missing = any(lines_of[tail[0]] < line < lines_of[head[-1]] and (not rows or sum(bool(cell[0]) for cells in _lines([rows[line - 1]]) for cell in cells) > 1)
                      for line in unread[member])
        proof = (not missing and bool(headings[member]) and all(map(balance_chain.eligible_heading, headings[member]))
                 and _runs_on(plan, by_position, first, second[many:], tail))
        if proof and told and rows:
            proved.update({pos: (kept, f"本行是重复表头下面再印的上一页末行，与同表第{lines_of[kept]}行逐格相同，交易后余额也相同，账户只变动过一次，"
                                 "与该行是同一笔，不新增资金。") for pos, kept in zip(head, tail)})
        elif proof or told:
            # A cell nobody read that differs shows two rows, unless the balance says that the account moved once.
            asked.update({pos: (kept, header) for pos, kept in zip(head, tail)})
    return proved, asked


def told_two(case, plan, pairs):
    """Those of ``pairs`` (positions of two rows of the upload) that the user's standing answer calls two payments."""
    if not pairs:
        return set()
    from app import same_side_pairs
    decisions = same_side_pairs._decisions(case)
    replaced = {decision["supersedes"] for decision in decisions}
    decisions = [decision for decision in decisions if decision["decision_id"] not in replaced and decision["actor"] == "user"]
    digests = {member["member_path"]: member["sha256"] for member in plan["members"]} if decisions else {}
    found = set()
    for pair in pairs:
        one, other = ((digests.get(entry["member_path"]), entry["source_row"]) for pos in pair for entry in [plan["records"][pos - 1]])
        said = None
        for decision in decisions:
            left, right, group = ({identity[3:] for identity in decision[side]} for side in ("left", "right", "group"))
            if one in left and other in right or one in right and other in left:
                said = decision["verdict"]
            elif {one, other} <= group and decision["verdict"] == "separate":
                said = "separate"
        if said == "separate":
            found.add(pair)
    return found


def _runs_on(plan, by_position, first, rest, tail):
    """Whether the balances prove that the rows ``tail``, the last of ``first``, were not paid a second time right after.

    ``rest``: the rows that follow the repeated ones. Of every account the balance after each row of the tail is the
    one before it, moved by its amount, in one of the two orders a statement is printed in: a bank that prints the balance of the day
    beside each row proves nothing. And the tail moves the account, so that rows paid once more would start from another balance."""
    ledgers, wanted = defaultdict(list), set(tail)
    for pos in (*first, *rest):
        row, details = by_position[pos], plan["records"][pos - 1]["details"]
        change, balance = same_ledger_repeat.movement(row), same_ledger_repeat.decimal(row.get("balance"))
        if change is not None and details.get(balance_chain.BOOK_KIND_FIELD) == balance_chain.LIABILITY_BOOK:
            change = -change    # The balance states what is owed.
        if pos in wanted and (not change or balance is None or not row.get("self_account")):
            return False
        ledgers[row.get("self_account") or "", row.get("currency") or ""].append((pos, change, balance))
    for lines in ledgers.values():
        places = [place for place, (pos, *_) in enumerate(lines) if pos in wanted]
        if not places:
            continue

        # Verify both boundaries and every row of a tied moment. A debit, a
        # return and another debit can straddle the header with identical figures.
        times = [same_ledger_repeat.moment(by_position[pos]) for pos, _, _ in lines]
        low, high = places[0], places[-1]
        while low and times[low] == times[low - 1]:
            low -= 1
        while high + 1 < len(lines) and times[high] == times[high + 1]:
            high += 1
        low, high = max(0, low - 1), min(len(lines) - 1, high + 1)
        if high == low or any(t is None for t in times[low:high + 1]):
            return False

        def runs(step):
            for i in range(low, high):
                one, other = (i, i + 1) if step == 1 else (i + 1, i)
                if times[one][0][0] != times[other][0][0] or times[one][0][1] > times[other][0][1]:
                    return False
                if (None in (lines[one][2], lines[other][1], lines[other][2])
                        or lines[one][2] + lines[other][1] != lines[other][2]):
                    return False
            # A missing boundary can leave two walks: debit, return; or debit,
            # return, debit. Check whether all prints can fit at that tied instant.
            for edge, step_in in ((0, 1), (len(lines) - 1, -1)):
                if edge not in (low, high) or times[edge] != times[edge + step_in]:
                    continue
                end = edge
                while 0 <= end < len(lines) and times[end] == times[edge]:
                    end += step_in
                tied = range(edge, end, step_in)
                if not any(lines[i][0] in wanted for i in tied):
                    continue
                # Walk from the known side, reversing each movement if necessary.
                back = step == step_in
                opening = None
                if 0 <= end < len(lines):
                    _, move, held = lines[end]
                    if held is None or back and move is None:
                        return False
                    opening = held - move if back else held
                walk = []
                for i in tied:
                    pos, move, held = lines[i]
                    if move is None or held is None:
                        return False
                    change = (held, held - move) if back else (held - move, held)
                    walk.append(change)
                    if pos in wanted:
                        walk.append(change)
                if _open_ends(walk, opening)[0] <= int(opening is None):
                    return False
            return True
        if not (runs(-1) or runs(1)) or not sum(lines[place][1] for place in places):
            return False
    # A payment, its return and the payment again may be printed again whole, or by their last row alone with a return and a
    # payment that were made after it: where the first rows of the tail are its last ones too and what stands behind them adds
    # up to nothing, the balances run on either way.
    facts, moved = [_facts(by_position[pos]) for pos in tail], {pos: (key, change) for key, lines in ledgers.items() for pos, change, _ in lines}
    lengths = _prefix_lengths(facts)
    many, through, net = lengths[-1], len(tail), {}
    while many:
        for index in range(many, through):
            key, change = moved[tail[index]]
            net[key] = net.get(key, 0) + change
            if not net[key]:
                del net[key]
        if not net:
            return False
        through, many = many, lengths[many - 1]
    return True


def _holders(case, accounts):
    """``{account: holder}`` the case registers."""
    return {row["account"]: row["name"] for row in db.q_raw(
        "select account,name from main_accounts where case_id=? and coalesce(name,'')<>'' and account in (select unnest(?::varchar[]))",
        [case, sorted(accounts)])}


def within(case, plan, incoming, by_position, actual, records, roles, file_of, apart, excluded):
    """``{position: (position, note)}``: rows of one file that print a posting an earlier row states. ``apart`` tells why
    two rows on two cards are not one posting (``held_rows``); only a whole listing proves the ``partial``."""
    groups = []
    for group in incoming.values():
        if len(group) > 1:
            members = defaultdict(list)
            for row in group:
                members[records[row["_source_row"]].member].append(row["_source_row"])
            groups.append(members)
    if not groups:
        return {}
    number = lambda pos: records[pos].number
    links = _blocks(groups, by_position, actual, records)
    notes = {pos: f"本行与同表第{number(kept)}行逐格相同，所在的整段在表内重复列出，与该行是同一笔，不新增资金。"
             for pos, kept in links.items()}
    alike, holders = {}, set()
    for group in groups:
        found = defaultdict(list)
        for member, positions in group.items():
            for pos in positions:
                row, original = by_position[pos], actual.get((member, number(pos)))
                if pos in links or not original or original[2] is None or records[pos].verified or not (side := _own_side(row)):
                    continue
                literals = original[2][1]
                card = tuple(overlap._cell_literal(literals[index]) for index in sorted(
                    roles.get((member, original[0]), {}).get("self_card", ())) if index < len(literals))
                blank = {**row, "self_name": "", side + "_name": ""}
                found[file_of(member), row["self_account"], side, importer._posting_key(blank, default_currency="CNY")].append(
                    (pos, (card, row.get("self_name") or "")))
        for key, rows in found.items():
            if len({listing for _, listing in rows}) > 1:
                alike[key] = rows
                if len({name for _, (_, name) in rows}) > 1:
                    holders.add(key[1])
    holders = _holders(case, holders) if holders else {}
    still = still_accounts(by_position, {key[1] for key in alike}, case, excluded)
    undated = defaultdict(list)

    joined = defaultdict(set)

    def link(pos, kept):
        # A row that names no card is on one of two cards that keep a book each: it joins no record of both. Nor does one
        # that names no holder, or a masked one, join the rows of two.
        kept = posting_prints._root(links, kept)
        together = joined[kept] | {kept}
        if any(apart(pos, at) in ("books", "holder") for at in together):
            return
        joined[kept] = together | joined.pop(pos, set()) | {pos}
        links[pos] = kept
        other = (by_position[pos].get("self_name") or "") != (by_position[kept].get("self_name") or "")
        notes[pos] = (f"同表第{number(kept)}行是同一账户的同一笔，"
                      + ("两行户名不一致" if other else "只是列在另一张卡下") + "，只计一次，不新增资金。")

    listing_of = {pos: listing for rows in alike.values() for pos, listing in rows}
    for key, rows in alike.items():
        named = holders.get(key[1])
        order = [listing for _, listing in rows if named and listing[1] == named]
        for pos, kept in posting_prints.listings(rows, order):
            if (parted := apart(pos, kept)) == "books":
                continue
            row, peer = by_position[pos], by_position[kept]
            mine, theirs = records[pos], records[kept]
            original, other = actual[mine.member, mine.number], actual[theirs.member, theirs.number]
            relation = (overlap._unmapped_relation(row, original, other, _mapped(roles, mine.member, original))
                        if mine.member == theirs.member and original[0] == other[0] else
                        overlap._regions_relation(row, original, other, _mapped(roles, mine.member, original),
                                                  _mapped(roles, theirs.member, other)))
            if parted:
                if parted == "partial" and (relation is None or relation[0] in ("one", "balance") or (
                        row.get("balance") is None and _unnamed(original) == _unnamed(other))):
                    undated[key[0], key[1], listing_of[pos], listing_of[kept]].append((pos, kept))
            elif relation is None or relation[0] == "one":
                link(pos, kept)
            elif relation[0] == "balance" and row["self_account"] not in still:
                clocks = [second(by_position[at], plan["records"][at - 1]["details"]) for at in (pos, kept)]
                if None not in clocks and Decimal(row["amount"]):
                    link(pos, kept)
                else:
                    undated[key[0], key[1], listing_of[pos], listing_of[kept]].append((pos, kept))
            elif (relation[0] == "balance" or row.get("balance") is None) and _unnamed(original) == _unnamed(other):
                undated[key[0], key[1], listing_of[pos], listing_of[kept]].append((pos, kept))
    for pairs in undated.values():
        # One day may bring an account back to a balance, and one second may pay two cards alike; neither
        # does so for a whole listing.
        clocks = {second(by_position[pos], plan["records"][pos - 1]["details"]) for pos, _ in pairs} - {None}
        balances = {by_position[pos].get("balance") for pos, _ in pairs} - {None}
        # One card under two names is one instrument: nothing pays it twice for its names.
        cards = {listing_of[pos][0] for pair in pairs for pos in pair}
        if len(balances) >= posting_prints.SHOWN or len(clocks) >= (
                posting_prints.SECONDS_SHOWN if len(cards) > 1 else posting_prints.SHOWN):
            for pos, kept in pairs:
                link(pos, kept)
    return {pos: (posting_prints._root(links, pos), notes[pos]) for pos in links}


def circled(plan, incoming, by_position, numbers):
    """``{position: (position, note)}``: rows of a payment and its return under one number and written time that a table
    lists over again as a whole, in the same turn and with the same facts or balances, and the row of the first list each repeats."""
    alike, listed = defaultdict(list), defaultdict(list)
    for key, group in incoming.items():
        for row in group:
            if (number := overlap.stated_trade_no(row)) and key[2] and _own_side(row):
                alike[key[:3], row.get("currency") or "", row["self_account"], overlap._number_reading(number)].append(row["_source_row"])
    # The journal is read in its order, and only for rows that may be such a list.
    for pos, shared in sorted((pos, shared) for shared, positions in enumerate(alike.values()) if len(positions) > 3 for pos in positions):
        listed[plan["records"][pos - 1]["member_path"], shared].append(pos)
    found = {}
    for positions in listed.values():
        if len(positions) < 4 or len({_own_side(by_position[pos]) for pos in positions}) < 2:
            continue
        positions.sort()
        for turn in range(2, len(positions) // 2 + 1):
            if len(positions) % turn == 0 and all(
                    _own_side(by_position[pos]) == _own_side(by_position[peer]) and _told("number", numbers(pos), [numbers(peer)])
                    and (_facts(by_position[pos]) == _facts(by_position[peer]) or _sure(by_position[pos])
                         and same_ledger_repeat.decimal(by_position[pos]["balance"]) == same_ledger_repeat.decimal(by_position[peer].get("balance")))
                    for pos, peer in zip(positions[turn:], positions)):
                found.update((pos, (positions[at % turn], (
                    f"本行所在的付款与退回整段在表内重复列出，与同表第{plan['records'][positions[at % turn] - 1]['source_row']}行是同一笔，只计一次。")))
                    for at, pos in enumerate(positions) if at >= turn)
                break
    return found


def restated(plan, incoming, by_position, paid_back=None):
    """``[[position]]``: rows of one table (a sheet of a workbook meets the others in ``between_sheets``) that write one own account, second, amount, side and transaction number.
    A number that the amount also moved back under within the second may have paid it twice: ``paid_back`` takes
    those rows where the file lists the two sides unequally often, so that no list printed twice explains them.
    A row without a transaction number comes together with every row of the balance after it."""
    found, bare = defaultdict(list), set()
    for key, group in incoming.items():
        for row in group:
            if (number := overlap.stated_trade_no(row)) and key[2] and (side := _own_side(row)):
                found[key[:4], row["self_account"], side, overlap._number_reading(number)].append(row["_source_row"])
            elif key[2] and not same_ledger_repeat.moment(row)[1] and (balance := same_ledger_repeat.decimal(row.get("balance"))) and (side := _own_side(row)):
                bare.add((key[:4], row["self_account"], side, balance))
    for key, group in incoming.items() if bare else ():
        for row in group:
            if key[2] and (balance := same_ledger_repeat.decimal(row.get("balance"))) and (at := (key[:4], row["self_account"], _own_side(row), balance)) in bare:
                found[at].append(row["_source_row"])
    files = defaultdict(list)
    for group, positions in found.items():
        moment, account, side, number = group
        back = () if isinstance(number, Decimal) else found.get((moment, account, "payee" if side == "payer" else "payer", number), ())
        if len(positions) < 2:
            continue
        where = lambda pos: plan["records"][pos - 1]["member_path"]
        if back and paid_back is not None:
            here, there = Counter(map(where, positions)), Counter(map(where, back))
            paid_back.update(pos for pos in positions if here[where(pos)] > max(there[where(pos)], 1))
        # Another file that lists the return says nothing of how often this one lists the payment.
        returned = set(map(where, back))
        for pos in positions:
            if where(pos) not in returned:
                files[where(pos), group].append(pos)
    return [positions for positions in files.values() if len(positions) > 1]


def at_one_moment(plan, incoming):
    """``[[position]]``: rows of one table that write one own account, moment, amount and side."""
    found = defaultdict(list)
    for key, group in incoming.items():
        for row in group:
            if key[2] and row.get("self_account") and (side := _own_side(row)):
                found[key[:4], row["self_account"], side].append(row["_source_row"])
    alike = [positions for positions in found.values() if len(positions) > 1]
    # Only of those is the journal asked for the table, and in its own order: two rows of one key can be many pages apart.
    member = {pos: plan["records"][pos - 1]["member_path"] for pos in sorted(chain.from_iterable(alike))}
    tables = defaultdict(list)
    for group, positions in enumerate(alike):
        for pos in positions:
            tables[group, member[pos]].append(pos)
    return [positions for positions in tables.values() if len(positions) > 1]


def unproved_beside(groups, by_position, numbers, still, taken, apart):
    """``{position: [position]}``: rows of ``at_one_moment`` that nothing proves to be one posting, or two: nothing both write
    differs but texts. Rows of the very same facts are compared, and asked, by their cells. Each is asked beside one row."""
    asked, stated = {}, {}

    def facts(pos):
        if pos not in stated:
            stated[pos] = _facts(by_position[pos])
        return stated[pos]

    def told_apart(pos, peer, row, other):
        return (bool(row["digits"] and other["digits"] and row["digits"] != other["digits"])
                or None not in (row["balance"], other["balance"]) and row["balance"] != other["balance"]
                or posting_prints.named_apart(row, other) or facts(pos) == facts(peer)
                or not _told("number", numbers(pos), [numbers(peer)]) or apart(pos, peer) not in (None, "partial", "holder")
                # Rows of one number are told, and asked, by it.
                or bool(row["digits"] and row["digits"] == other["digits"] and apart(pos, peer) is None))

    for positions in groups:
        wrote = {pos: _written(by_position[pos], still) for pos in sorted(positions) if pos not in taken}
        # Looked up by the balance and the counterparty's number, each written alike or not at all, so that a day of
        # thousands of payments stays a look-up each. Of many that may be the row, the first ones answer for all.
        places = defaultdict(dict)
        for pos, row in wrote.items():
            either = [(balance, account)
                      for balance in dict.fromkeys((row["balance"], ANY if row["balance"] is None else None))
                      for account in dict.fromkeys((row["account"], ANY if not row["account"] else ""))]
            met = next((peer for peer in islice(chain.from_iterable(places.get(key, ()) for key in either), PEERS_TRIED)
                        if not told_apart(pos, peer, row, wrote[peer])), None)
            keys = list(product((row["balance"], ANY), (row["account"], ANY)))
            if met is None:
                for key in keys:
                    places[key][pos] = None
            else:
                asked[pos] = [met]
                for key in product((wrote[met]["balance"], ANY), (wrote[met]["account"], ANY)):
                    # Asked beside once, it stands behind the rows nothing is asked beside yet.
                    places[key][met] = places[key].pop(met, None)
    return asked


def _open_ends(edges, opening):
    """``(how many walks, balances they start from)`` of what ``opening`` (None: not known) does not lead to: the
    postings of one moment are ``(balance it starts from, balance it leaves)``. 0 where one walk takes up all."""
    lead, step = Counter(), {}

    def root(node):
        while step.setdefault(node, node) != node:
            step[node] = node = step[step[node]]
        return node

    for start, left in edges:
        lead[start] += 1
        lead[left] -= 1
        step[root(start)] = root(left)
    if opening is not None:
        lead[opening] -= 1
        root(opening)
    waiting = Counter()
    for node, count in lead.items():
        waiting[root(node)] += max(count, 0)
    # What only turns round in itself is taken up by nothing either.
    held = None if opening is None else root(opening)
    return sum(count or int(part != held) for part, count in waiting.items()), {node for node, count in lead.items() if count > 0}


def _times(edges, stated, openings, closings=(None,)):
    """``{(number, change, balance): times}``: how often the account moved for each posting that ``stated`` rows of one
    moment write under one number, amount and balance, where a bank prints the balance after all of a batch beside
    each of it. The fewest that leave the least without a balance to start from, or without the balance that the time
    after goes on from (``closings``; None: not known); ``edges`` are the other postings. An account that makes a payment
    again after the money came back leaves one balance too: such times are tried as negative numbers."""
    keys = sorted(stated, key=str)
    moved = sum(left - start for start, left in edges)

    def count(times):
        walk = edges + [step for (_, change, balance), many in zip(keys, times)
                        for step in ([(balance - many * change, balance)] if many > 0 else [(balance - change, balance)] * -many)]
        ends = moved + sum(abs(many) * change for (_, change, _), many in zip(keys, times))
        found = []
        for opening in openings:
            open_ends, starts = _open_ends(walk, opening)
            # Where nothing earlier tells it, one walk starts from the one balance that nothing leads to.
            first = opening if opening is not None else next(iter(starts)) if len(starts) == 1 else None
            found.append((open_ends + (first is not None and None not in closings and first + ends not in closings), starts))
        return min(found, key=lambda one: one[0])

    times = [1] * len(keys)
    least, starts = count(times)
    best = int(None in openings)
    if least <= best:
        return dict(zip(keys, times))
    ways = {key: [1, *(many * way for many in range(2, stated[key] + 1) for way in (1, -1))] for key in keys}
    if prod(map(len, ways.values())) <= WALKS_TRIED:
        _, _, times = min((count(tried)[0], sum(map(abs, tried)), tried) for tried in product(*ways.values()))
        return dict(zip(keys, map(abs, times)))
    for place, key in enumerate(keys):
        if least <= best:
            break
        if key[2] - key[1] not in starts:
            continue
        for many in ways[key][1:]:
            tried = [*times[:place], many, *times[place + 1:]]
            if (found := count(tried))[0] < least:
                (least, starts), times = found, tried
    return dict(zip(keys, map(abs, times)))


def _several(plan, groups, by_position, numbers):
    """``(position, position, positions kept already) -> bool``: whether the balances show that two rows of one number,
    second, amount and balance are two postings all the same (``_times``). Or the amount came back in between, and
    another number the bank issued differs."""
    books, wanted = defaultdict(lambda: defaultdict(list)), {by_position[pos]["self_account"] for positions in groups for pos in positions}
    grouped, known = {pos for positions in groups for pos in positions}, {}
    # Beside a row that writes no number the balance alone names the posting.
    unnumbered = {pos for positions in groups if any(not overlap.stated_trade_no(by_position[pos]) for pos in positions) for pos in positions}

    def moved(row):
        amount, balance = Decimal(str(row["amount"] or 0)), same_ledger_repeat.decimal(row.get("balance"))
        side = _own_side(row)
        return balance, None if side is None or balance is None else amount if side == "payee" else -amount

    def book(pos):
        return plan["records"][pos - 1]["member_path"], by_position[pos]["self_account"], by_position[pos].get("currency") or ""

    def posting(pos):
        balance, change = moved(by_position[pos])
        return None if pos in unnumbered else overlap._number_reading(overlap.stated_trade_no(by_position[pos])), change, balance

    for pos, row in by_position.items():
        if row.get("self_account") in wanted and row.get("trade_time") and moved(row)[1]:
            books[book(pos)][str(row["trade_time"])].append(pos)
    order = {key: sorted(moments) for key, moments in books.items()}

    def moment(key, at):
        """The postings of one written time: those under a number several rows write, and the others."""
        stated, edges = Counter(), []
        for pos in books[key][at]:
            if pos in grouped:
                stated[posting(pos)] += 1
            else:
                balance, change = moved(by_position[pos])
                edges.append((balance - change, balance))
        return edges, stated

    def openings(key, at):
        """The balances the time before may have ended with."""
        place = bisect_left(order[key], at)
        if not place:
            return [None]
        edges, stated = moment(key, order[key][place - 1])
        edges += [(balance - many * change, balance) for (_, change, balance), many in _times(edges, stated, [None]).items()]
        ends = Counter(left for _, left in edges)
        ends.subtract(Counter(start for start, _ in edges))
        return sorted(left for left, count in ends.items() if count > 0) or sorted({left for _, left in edges})

    def closings(key, at):
        """The balances the time after may have begun with; a row that writes the day alone stands anywhere in it."""
        place = bisect_left(order[key], at) + 1
        if place >= len(order[key]) or any(same_ledger_repeat.moment(by_position[pos])[1] for pos in books[key][at]) and (
                order[key][place][:10] == at[:10]):
            return [None]
        edges, stated = moment(key, order[key][place])
        edges += [(balance - many * change, balance) for (_, change, balance), many in _times(edges, stated, [None]).items()]
        starts = Counter(start for start, _ in edges)
        starts.subtract(Counter(left for _, left in edges))
        return sorted(start for start, count in starts.items() if count > 0) or sorted({start for start, _ in edges})

    def told(one, other, kept):
        balance, change = moved(by_position[one])
        if not change:
            return False
        key, at = book(one), str(by_position[one]["trade_time"])
        if (key, at) not in known:
            edges, stated = moment(key, at)
            known[key, at] = (_times(edges, stated, openings(key, at)[:OPENINGS_TRIED], closings(key, at)[:OPENINGS_TRIED]),
                              {moved(by_position[pos]) for pos in books[key][at]})
        times, moves = known[key, at]
        if sum(posting(at) == posting(one) for at in kept) < times[posting(one)]:
            return True
        return (balance - change, -change) in moves and None not in (mine := numbers(one), theirs := numbers(other)) and (
            overlap._shared_relation(mine, theirs) == "distinct")

    def once(pos):
        """Whether the balances lead to this row: one printed before it, or within its time, is what stood before it. Then there is
        room for one posting. At the head of a file, or behind a gap, nothing says how often the amount was paid."""
        balance, change = moved(by_position[pos])
        key, at = book(pos), str(by_position[pos]["trade_time"])
        return bool(change) and balance - change in {*openings(key, at), *(left for _, left in moment(key, at)[0])}

    told.once = once
    return told


def _two_parties(one, other):
    """Whether two rows name two holders on the other side: two accounts, and no one name beside both."""
    facts = [{"own": row.get("self_account"), "counter": _party_account(row), "counter_name": row.get(("payee" if _own_side(row) == "payer" else "payer") + "_name")}
             for row in (one, other)]
    names = [sign._party_text(fact["counter_name"]) for fact in facts]
    return bool(facts[0]["counter"] and facts[1]["counter"]) and not (names[0] and names[0] == names[1]) and not sign._may_be_one(*facts)


def two_payees(row, peers):
    """Whether a row asked beside others bears their transaction number and names another holder than each."""
    number = overlap.stated_trade_no(row)
    return bool(number) and all(overlap.stated_trade_no(peer) == number and _two_parties(row, peer) for peer in peers)


def told_twice(case, plan, groups, by_position, records, numbers, taken, moved, apart, by_balance, unproved, excluded):
    """``{position: (position, note)}`` of ``restated``: the number is one, and nothing else both rows write tells
    them apart but names and texts, nor the other account where the balance after both is one. Without a balance
    both have to write the second. Where a transaction number is missing the balance tells (``by_balance``); where it
    does not, ``unproved`` takes the row and those it may print, ``{position: [position]}``:
    each counts, and is asked. The row that writes most of them is the posting. ``moved`` takes the rows that the
    balances around them prove to be postings all the same."""
    found = {}
    still = still_accounts(by_position, {by_position[pos]["self_account"] for positions in groups for pos in positions}, case, excluded)
    clock = lambda pos: second(by_position[pos], plan["records"][pos - 1]["details"])
    # A bank may print a reversal under the number, moment and side of what it takes back: no second print of it.
    takes_back = lambda pos: any(sign.reversal(text, later=True) or sign.offset(text, later=True) for text in (by_position[pos].get("summary"), by_position[pos].get("channel")) if text)
    # A balance that never follows its account brings no rows together.
    groups = [positions for positions in groups if by_position[positions[0]]["self_account"] not in still
              or all(overlap.stated_trade_no(by_position[pos]) for pos in positions)]
    several = _several(plan, groups, by_position, numbers) if groups else None
    for positions in groups:
        stands = defaultdict(list)
        kept, wrote = [], {pos: _written(by_position[pos], still) for pos in positions if pos not in taken and pos not in found}
        full = {pos: sum(map(bool, (row["account"], row["name"], *row["texts"]))) for pos, row in wrote.items()}
        for pos in sorted(wrote, key=lambda pos: (-full[pos], pos)):
            peer = next((peer for peer in kept if ((reason := posting_prints.agree(wrote[pos], wrote[peer])) in ("posting", "number")
                                                   or reason == "balance" and by_balance(pos, peer))
                         and (reason == "posting" or None not in (clock(pos), clock(peer)) and takes_back(pos) == takes_back(peer))
                         and (reason == "posting" or _told(reason, numbers(pos), [numbers(peer)])) and not several(pos, peer, kept)
                         and all(posting_prints.agree(wrote[pos], wrote[at]) and _told(reason, numbers(pos), [numbers(at)]) for at in stands[peer])
                         and not apart(pos, peer) and not any(apart(pos, at) == "holder" for at in stands[peer])), None)
            # Two payees under one number, and no balance before them that leaves room for one payment alone: both count, and are
            # asked (ruling of 2027-01-02). A batch paid at the head of a file is no second print.
            if peer is not None and reason == "posting" and _two_parties(by_position[pos], by_position[peer]) and not several.once(pos):
                unproved[pos] = [peer]
                kept.append(pos)
                continue
            if peer is not None:
                stands[peer].append(pos)
            if peer is None:
                # Rows of one number only: without one the balances around a repeat are read below (``reprint``).
                if several and overlap.stated_trade_no(by_position[pos]) and any(_facts(by_position[pos]) == _facts(by_position[peer]) and several(pos, peer, kept) for peer in kept):
                    moved |= {pos, *(peer for peer in kept if _facts(by_position[pos]) == _facts(by_position[peer]))}
                # Rows of the very same facts are compared, and asked, by their cells.
                if may_be := [peer for peer in kept if posting_prints.agree(wrote[pos], wrote[peer]) == "balance"
                              and not same_facts(by_position[pos], by_position[peer]) and apart(pos, peer) in (None, "partial", "holder")
                              and _told("balance", numbers(pos), [numbers(peer)]) and not several(pos, peer, kept)]:
                    unproved[pos] = may_be
                kept.append(pos)
            elif peer in moved or _facts(by_position[pos]) != _facts(by_position[peer]) or reason == "posting" and _told_apart(numbers(pos), numbers(peer)):
                shared = ("交易后余额" if reason == "balance" else
                          "交易流水号" if wrote[pos]["balance"] is None else "交易流水号和交易后余额都")
                found[pos] = peer, (f"与同表第{records[peer].number}行同账户、同一时刻、同金额、同方向，{shared}相同，"
                                    "是同一笔，只计一次。")
    return found


def adopt(plan, by_position, pos, facts, note):
    """Book the row under the facts of the posting it prints; the reading of its own cells keeps its digest."""
    row, details = by_position[pos], plan["records"][pos - 1]["details"]
    taken = {field: facts.get(field) for field in FIELDS if _stated(row, field) != _stated(facts, field)}
    if taken and "flow_sha256" in details:
        observed = table.flow_digest(row)
        if details["flow_sha256"] != observed:
            raise import_validation.IntegrityError("observation changed before its posting was found")
        basis = json.loads(details.get(table.table_structure_reading.DETAIL_FIELD) or "{}")
        basis["duplicate_support"] = {"reading": overlap.POSTING_IDENTITY_READING, "not_adopted": sorted(taken),
                                      "observed_sha256": observed}
        if "balance" in taken and pos in getattr(by_position, "still", ()):
            basis["duplicate_support"][STANDS_STILL] = True
        # What the row writes and the posting was booked without still tells the next export of the ledger.
        if more := {field: _plain(field, row[field]) for field in ("balance", "trade_no") if field in taken
                    and (_stated(facts, field) in (None, "") or field == "balance" and facts.get(STILL))}:
            basis["duplicate_support"][ALSO_STATES] = more
        # Another row that names a counterparty is told from the one this row names, not from a blank.
        own = _own_side(row)
        kept = {field: _plain(field, row[field]) for end in ("payer", "payee") for field in (end + "_account", end + "_name")
                if field in taken and row.get(field) and (end != own or not facts.get(field))}
        # So is a row with neither number nor balance by its summary (posting_prints.agree).
        if "summary" in taken and row.get("summary") and not overlap.stated_trade_no(row):
            text = row["summary"]
            kept["summary"] = text if len(text.encode("utf-8")) <= SUMMARY_KEPT else posting_prints.digested(text)
        if "trade_no" in taken and _stated(facts, "trade_no") and (number := overlap.stated_trade_no(row)):
            basis["duplicate_support"][OWN_NUMBER] = number
        if "self_name" in taken:
            # Blank too: this table names nobody here, whoever the posting was booked with.
            basis["duplicate_support"][OWN_NAME] = row.get("self_name") or ""
        # Where the detail has no room for these the row is that posting all the same.
        plain = table.table_structure_reading.detail(basis)
        # A wide two-ended instruction can coexist with a duplicate receipt.
        # Move its entire evidence out before considering optional descriptions.
        separate = None
        if "instruction_fields" in basis and len(plain.encode("utf-8")) > 1024:
            separate = json.dumps(basis.pop("instruction_fields"), separators=(",", ":"), sort_keys=True)
            plain = table.table_structure_reading.detail(basis)
        # The other party this row writes is read from ALSO_STATES, a cell of it that is not there as blank (counterparty_copies).
        counter = {"payer": "payee", "payee": "payer"}.get(_own_side(facts))
        if counter and taken.keys() & {counter + "_account", counter + "_name"}:
            basis["duplicate_support"][PARTY] = []
        if kept:
            basis["duplicate_support"][ALSO_STATES] = {**more, **kept}
        text = table.table_structure_reading.detail(basis)
        # Too long a name goes before the number does: two numbers with a name missing are asked about.
        own = {"payer": "payee", "payee": "payer"}.get(counter)
        for field in (f"{counter}_name", f"{own}_name", "summary") if PARTY in basis["duplicate_support"] else ():
            if len(text.encode("utf-8")) > 1024 and kept.pop(field, None):
                basis["duplicate_support"][ALSO_STATES] = {**more, **kept}
                text = table.table_structure_reading.detail(basis)
        if len(text.encode("utf-8")) > 1024 and f"{counter}_account" not in taken:
            text = plain
        if len(text.encode("utf-8")) > 1024:
            return False
        if encoded := details.get(source_ledger.FIELD):
            ledger = source_ledger.validate(encoded)
            ledger["row"].update({field: _plain(field, value) for field, value in taken.items()})
            if "currency" in taken:
                # The observation states its own currency and cannot carry the booked one.
                del details[source_ledger.FIELD]
            else:
                details[source_ledger.FIELD] = json.dumps(ledger, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if separate is not None:
            details["instruction_fields"] = separate
        row.update(taken)
        details.update({"flow_sha256": table.flow_digest(row), table.table_structure_reading.DETAIL_FIELD: text})
    elif taken:
        row.update(taken)
    if note not in (details.get("reason") or ""):
        details["reason"] = ((details.get("reason") or "") + " " + note).strip()
    return True


def _plain(field, value):
    """A flow's value as the source observation writes it (``source_ledger.capture``)."""
    if value is None:
        return None if field in ("trade_time", "balance", "trade_time_utc", "trade_time_original", "trade_time_offset") else ""
    if field in ("amount", "balance"):
        return format(Decimal(str(value)), ".2f")
    return value.isoformat(sep=" ") if hasattr(value, "isoformat") else str(value)


def _stated(row, field):
    value = row.get(field)
    if field == "balance":
        return None if value is None or value == "" else Decimal(str(value))
    if field == "amount":
        return Decimal(str(value or 0))
    if field in ("trade_time", "trade_time_utc"):
        return importer._tkey(value) if value is not None else None
    return value or ""


def _headers(columns):
    names = (posting_prints.written(str(name).removesuffix(f" [列{place}]")) for place, name in enumerate(columns or (), 1))
    return tuple(sorted(name for name in names if name))


def _layouts(documents, evidence):
    """``{member: (headings, fields read from them)}`` of the tables a parse read."""
    fields = defaultdict(set)
    for entry in evidence or ():
        fields[entry.get("member_path")].add((entry.get("field"), table._norm(str(entry.get("column") or ""))))
    return {document["member_path"]: (_headers(document.get("columns")), frozenset(fields[document["member_path"]]))
            for document in documents or () if document.get("header_rows")}


def read_otherwise(case, plan, excluded):
    """``{source: {member: (session, documents, {members of this upload})}}``: registered tables of the
    same headings as a table of this upload, whose columns were read otherwise."""
    mine = defaultdict(dict)
    for member, (headings, fields) in _layouts(plan.get("documents"), plan.get("mapping_evidence")).items():
        if headings:
            mine[headings][member] = fields
    found = defaultdict(dict)
    if not mine:
        return found
    for row in db.q_raw("""
            select s.import_id,cast(json_extract(s.result_json,'$.table_summary.documents') as varchar) documents,
                   cast(json_extract(s.result_json,'$.table_summary.mapping_evidence') as varchar) evidence
            from import_sessions s join import_source_operations op on op.case_id=s.case_id and op.source_id=s.import_id and op.active
            where s.case_id=? and s.stage='done' and s.source_state='retained' and s.result_json is not null""", [case]):
        if row["import_id"] in excluded or not row["documents"]:
            continue
        for member, (headings, fields) in _layouts(json.loads(row["documents"]), json.loads(row["evidence"] or "[]")).items():
            if others := {path for path, read in mine.get(headings, {}).items() if read != fields}:
                found[row["import_id"]][member] = others
    return found


def _facts(row):
    return importer._posting_key(row, default_currency="CNY"), row.get("self_account") or "", row.get("self_name") or ""


def same_facts(row, other):
    return _facts(row) == _facts(other)


def _day(row):
    stamp = same_ledger_repeat.moment(row)
    return (stamp[0][1].date(), Decimal(str(row["amount"]))) if stamp else None


def _by_cells(case, plan, by_position, session, snapshot, excluded):
    """``{position: (flow, its facts)}``: rows an earlier import of the same cells read otherwise."""
    sources = read_otherwise(case, plan, excluded)
    if not sources:
        return {}
    members = {path for tables in sources.values() for others in tables.values() for path in others}
    rows = defaultdict(list)
    for pos, row in sorted(by_position.items()):
        record = plan["records"][pos - 1]
        if record["member_path"] in members and (day := _day(row)):
            rows[record["member_path"]].append((pos, record["source_row"], day))
    days = sorted({day for found in rows.values() for _, _, day in found})
    if not days:
        return {}
    prior, stored = {}, {}
    for source, tables in sources.items():
        [saved] = db.q_raw("select * from import_sessions where case_id=? and import_id=?", [case, source])
        receipt = json.loads(saved["result_json"])["table_summary"]
        positions, flows, digests = defaultdict(set), {}, {}
        for entry in db.q_raw(f"""
                select r.member_path,r.source_row,m.sha256,v.id,{",".join("v." + name for name in FIELDS)}
                from import_records r join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
                join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
                join flows v on v.case_id=f.case_id and v.id=f.flow_id
                join (select unnest(?::date[]) as day,unnest(?::decimal(38,2)[]) amount) w
                  on cast(v.trade_time as date)=w.day and v.amount=w.amount
                where r.case_id=? and r.source_id=? and r.member_path in (select unnest(?::varchar[]))
                  and r.disposition in ('imported','duplicate')""",
                [*map(list, zip(*days)), case, source, sorted(tables)]):
            place = entry["member_path"], entry["source_row"]
            positions[place[0]].add(place[1])
            digests[place[0]] = entry["sha256"]
            flows[place] = entry["id"]
            stored[entry["id"]] = entry
        if not flows:
            continue
        read = overlap._original_rows(saved, digests, {doc["member_path"]: doc for doc in receipt["documents"]}, positions,
                                      receipt["profile"], snapshot, readings=overlap._registered_readings(saved),
                                      merged=overlap.source_merged_columns(case, source))
        for member, others in tables.items():
            entries = [(posting_prints.cells(*read[place][2]), flows[place]) for place in sorted(flows)
                       if place[0] == member and read.get(place) and read[place][2] is not None]
            for path in others:
                prior.setdefault(path, {})[source, member] = entries
    if not prior:
        return {}
    here = overlap._original_rows(session, {m["member_path"]: m["sha256"] for m in plan["members"]},
                                  {d["member_path"]: d for d in plan["documents"]},
                                  {path: {number for _, number, _ in rows[path]} for path in prior if rows[path]},
                                  plan["profile"], snapshot, readings=table.source_readings(plan),
                                  merged=overlap.plan_merged_columns(plan))
    found = {}
    for path, entries in prior.items():
        mine = [(pos, posting_prints.cells(*here[path, number][2])) for pos, number, _ in rows[path]
                if here.get((path, number)) and here[path, number][2] is not None]
        told = {pos: flow for pos, flow in posting_prints.same_cells(mine, entries).items()
                if _own_side(by_position[pos]) == _own_side(stored[flow])}
        # A further row of the file that states the facts of a flow as it was read is that flow by those facts,
        # and one flow is one row of the file.
        exact = Counter(_facts(by_position[pos]) for pos, _, _ in rows[path] if pos not in told)
        alike = {pos: flow for pos, flow in told.items() if same_facts(by_position[pos], stored[flow])}
        others = {}
        for pos, flow in sorted(told.items()):
            if pos not in alike:
                if exact[facts := _facts(stored[flow])]:
                    exact[facts] -= 1
                else:
                    others[pos] = flow
        # Beside a row booked by its cells each of the others keeps the flow of its own cells.
        found.update({pos: (flow, stored[flow]) for pos, flow in {**others, **(alike if others else {})}.items()})
    return found


def _party_account(row):
    """The other party's account of a row. A cell that stands for none (an exported null, 无, -) names nobody, as a blank one."""
    account = row.get("payee_account" if _own_side(row) == "payer" else "payer_account") or ""
    return account if counterparty.given(account) else ""


def _written(row, still=frozenset()):
    """What a row writes beside its own account, moment, amount and side (``posting_prints.agree``)."""
    other = "payee" if _own_side(row) == "payer" else "payer"
    balance, number = row.get("balance"), overlap._number_reading(overlap.stated_trade_no(row))
    # A cell that stands for none (an exported null, 无, -) names nobody, as a blank one (counterparty.given).
    name = row.get(other + "_name") or ""
    return {"own": {own_of(row)}, "instruction": row.get("_instruction_fields", ()),
            "number": number, "digits": overlap._merged(number), "account": _party_account(row), "name": name if counterparty.given(name, name=True) else "",
            "balance": None if balance is None or balance == "" or row.get("self_account") in still else Decimal(str(balance)), "moves": bool(Decimal(str(row["amount"]))),
            "still": bool(row.get(STILL)) or row.get("_source_row") in getattr(still, "rows", ()),
            "book": row.get(BOOK) or getattr(still, "books", {}).get(row.get("_source_row")), "agree": getattr(still, "agree", None),
            "texts": (row.get("summary") or "", row.get("channel") or "", row.get(other + "_bank") or "")}


_SURE = {"posting": 0, "balance": 1, "number": 2, "blank": 3, "text": 4}
# Rows of one account, second, amount and side compared with one another; beyond it nothing is matched.
PAIR_LIMIT = 10_000
# Rows of one moment looked at to find one that a row under another card may print.
PEERS_TRIED = 64
ANY = object()


def own_of(row):
    return row.get("self_account") or "", row.get("self_name") or ""


def meet_two_holders(mine, theirs):
    """Whether any two of these ``own_of`` are ``two_holders``: what a posting's rows write, a blank or masked one with them."""
    return any(two_holders(own, other) for own in mine for other in theirs)


@lru_cache(4096)
def two_holders(own, other):
    """Whether two rows, each ``(own account, holder)``, name plainly two holders and do not write one whole account
    number: a card they share, a masked or a short number makes them no one ledger (ruling of 2026-12-26)."""
    return own[1] != other[1] and not (own[0] == other[0] and evidence_resolution._whole_number(own[0])) and two_names(own[1], other[1])


@lru_cache(4096)
def two_names(one, other):
    """Whether two written holders are plainly two: neither blank, a masked or a shorter writing of the other."""
    return bool(one and other and one != other and evidence_resolution._two_people({one, other}))


def _by_holder(positions, by_position):
    """The positions in lists of which none holds ``two_holders``."""
    lists = []
    for pos in sorted(positions):
        own = own_of(by_position[pos])
        for one, owners in lists:
            if not meet_two_holders({own}, owners):
                one.append(pos)
                owners.add(own)
                break
        else:
            lists.append(([pos], {own}))
    return [one for one, _ in lists]


def _partly(mine, theirs, reason):
    """Whether only one of two rows that ``agree`` states an end or the balance, and their proof leaves it open."""
    if reason == "posting":
        return False
    return (any(bool(mine[end]) != bool(theirs[end]) for end in ("account", "name"))
            or (mine["balance"] is None) != (theirs["balance"] is None))


def _told_apart(numbers, others):
    """Whether numbers no field reads would keep two rows of the same facts two postings."""
    return numbers is None or others is None or overlap.vector_relation(numbers, others) != "same"


def _told(reason, numbers, others):
    """Whether the numbers no field reads leave two rows that agree one posting."""
    alone = reason in ("blank", "text")
    relations = {overlap._shared_relation(numbers, other) if not alone else
                 "distinct" if None in (numbers, other) else overlap.vector_relation(numbers, other) for other in others}
    return relations <= {"same"} if alone else "distinct" not in relations


def candidates(case, incoming, history, replays, still_rows=(), excluded=()):
    """``{position: {flow: facts}}``: registered flows of a row's own account, moment, amount and side that no
    balance contradicts, nor another end unless number and balance are one, for the rows beyond the registered
    flows of their very facts. Of those a row that states a number or a balance is given its flows as well: a further
    number that no field reads, on one of the two alone, does not make it a second posting (``_by_facts``). ``replays`` takes the others of those: they are such a
    flow again, and print no other row of the upload."""
    wanted, paid, found = [], [], defaultdict(dict)
    empty = Counter()
    for key, group in incoming.items():
        # As many rows as the case holds flows of their very facts are matched by those; a further one is not.
        # Don't build a counter and two indexes for each empty history. The
        # lookup still converts and hashes the whole row, including its balance.
        known = empty
        if entries := history.get(key):
            flows = defaultdict(dict)
            for entry in entries:
                flows[_facts(entry[1])][entry[0]] = entry[1]
            known, stated = Counter({flow: facts for facts, same in flows.items() for flow in same}.values()), {}
        for row in group:
            if known[facts := _facts(row)]:
                known[facts] -= 1
                if _own_side(row) and _tells(row):
                    if facts not in stated:
                        stated[facts] = {flow: {name: prior.get(name) for name in FIELDS} for flow, prior in flows[facts].items()}
                    found[row["_source_row"]] = stated[facts]
                else:
                    replays.add(row["_source_row"])
            elif side := _own_side(row):
                wanted.append(row)
                paid.append(side == "payer")
    if not wanted:
        return found
    columns = [[row["_source_row"] for row in wanted], [row.get("trade_time_utc") is not None for row in wanted],
               [row.get("trade_time_utc") or row["trade_time"] for row in wanted], [row["amount"] for row in wanted],
               [importer._currency_or(row.get("currency"), "CNY") for row in wanted], [row["self_account"] for row in wanted],
               [row.get("balance") for row in wanted],
               [_party_account(row) for row in wanted],
               paid, [overlap.stated_trade_no(row) for row in wanted]]
    asked = """w as (select unnest(?::bigint[]) pos,unnest(?::boolean[]) utc,unnest(?::timestamp[]) tm,
                     unnest(?::decimal(38,2)[]) amt,unnest(?::varchar[]) cur,unnest(?::varchar[]) own,
                     unnest(?::decimal(38,2)[]) bal,unnest(?::varchar[]) other,unnest(?::boolean[]) paid,
                     unnest(?::varchar[]) number)"""
    booked = """(v.trade_time_utc is not null)=w.utc and coalesce(v.trade_time_utc,v.trade_time)=w.tm
              and v.amount=w.amt and v.currency=w.cur and v.self_account=w.own and (v.payer_account=v.self_account)=w.paid"""
    there = "case when w.paid then v.payee_account else v.payer_account end"
    there = f"(case when {counterparty.sql_given(f'({there})')} then {there} else '' end)"
    # A crowd: rows and flows of one account, moment, amount and side that could make more pairs than are compared.
    # They are never paired in the database, whose work would grow with the square of their number.
    still = still_flows(case, [row["id"] for row in db.q_raw(f"""
            with {asked} select distinct v.id from flows v join w on {booked} where v.case_id=? and v.balance<>w.bal""", [*columns, case])], excluded)
    standing = {row["_source_row"] for row in wanted if row["_source_row"] in still_rows}
    held = "case when v.id in (select unnest(?::bigint[])) then null else v.balance end"
    crowds = {row["crowd"]: row["rows_of"] for row in db.q_raw(f"""
            with {asked}, same as (select utc,tm,amt,cur,own,paid,min(pos) crowd,list(pos) rows_of from w group by all)
            select w.crowd,any_value(w.rows_of) rows_of from flows v join same w on {booked}
            where v.case_id=? group by w.crowd having count(*)*len(any_value(w.rows_of))>{PAIR_LIMIT}""", [*columns, case])}
    crowded = {pos for rows in crowds.values() for pos in rows}
    if crowded:
        apart = [[value for pos, value in zip(columns[0], column) if pos in crowded] for column in columns]
        columns = [[value for pos, value in zip(columns[0], column) if pos not in crowded] for column in columns]
        pairs = _crowd_pairs(
            crowds, {row["pos"]: {**row, "bal": None if row["pos"] in standing else row["bal"]} for row in db.q_raw(f"with {asked} select pos,bal,other,number from w", apart)},
            db.q_raw(f"""with {asked}, same as (select utc,tm,amt,cur,own,paid,min(pos) crowd from w group by all)
                         select w.crowd,v.id,{held} bal,{there} other,v.trade_no number
                         from flows v join same w on {booked} where v.case_id=? order by v.id""", [*apart, sorted(still), case]))
        flows = {row["id"]: row for row in db.q_raw(
            f"select id,{','.join(FIELDS)} from flows where case_id=? and id in (select unnest(?::bigint[]))",
            [case, sorted({flow for _, flow in pairs})])} if pairs else {}
        for pos, flow in pairs:
            found[pos][flow] = dict(flows[flow])
    if columns[0]:
        for row in db.q_raw(f"""
                with {asked}, standing as (select unnest(?::bigint[]) pos)
                select w.pos,v.id,{",".join("v." + name for name in FIELDS)}
                from flows v join w on {booked}
                where v.case_id=? and (v.balance is null or w.bal is null or v.balance=w.bal
                    or w.pos in (select pos from standing) or v.id in (select unnest(?::bigint[])))
                  and (w.other='' or {there} in ('',w.other) or w.number<>'' and v.trade_no=w.number and v.balance=w.bal)""",
                            [*columns, sorted(standing), case, sorted(still)]):
            found[row.pop("pos")][row["id"]] = row
    for flows in found.values():
        for flow in flows.keys() & still:
            flows[flow] = {**flows[flow], STILL: True}
    return found


def _crowd_pairs(crowds, rows, flows):
    """``[(position, flow)]`` of the pairs of each crowd that no balance contradicts, nor another end unless number and
    balance are one: all of them, or where they exceed ``PAIR_LIMIT`` those of one number, and those of one balance, as
    long as these do not exceed it. Counted by what the rows and flows write, never pair by pair."""
    members, pairs = defaultdict(list), []
    for flow in flows:
        members[flow["crowd"]].append(flow)
    for crowd, positions in crowds.items():
        index = defaultdict(list)
        for flow in members[crowd]:
            # ``...`` stands for any value.
            for key in product((flow["bal"], ...), (flow["other"], ...), (flow["number"], ...)):
                index[key].append(flow["id"])

        def met(balance, other, number, balances, numbers):
            """The flows, none twice, that agree with a row of these values through one of ``balances``."""
            ends = ("", other) if other else (...,)
            same = [flow for found in balances for end in ends for flow in index.get((found, end, numbers), ())]
            if other and number and balance is not None:
                # One number and one balance name one posting, whatever other end is written.
                same += [flow for flow in index.get((balance, ..., number), ()) if ends_of[flow] not in ends]
            return same

        ends_of = {flow["id"]: flow["other"] for flow in members[crowd]}
        alike = defaultdict(list)  # Rows that write the same meet the same flows.
        for pos in positions:
            alike[rows[pos]["bal"], rows[pos]["other"], rows[pos]["number"]].append(pos)
        chosen = {}
        for by_number, by_balance in ((False, False), (True, False), (False, True)):
            total, some = 0, []
            for (balance, other, number), those in alike.items():
                if by_number and not number or by_balance and balance is None:
                    continue
                balances = (...,) if balance is None else (balance,) if by_balance else (None, balance)
                same = met(balance, other, number, balances, number if by_number else ...)
                total += len(same) * len(those)
                if total > PAIR_LIMIT:
                    break
                some.append((those, same))
            else:
                chosen.update(((pos, flow), None) for those, same in some for pos in those for flow in same)
        pairs += chosen
    return pairs


def also_stated(case, flows, excluded=()):
    """``{flow: {field: {value}}}``: what active rows of these flows write that the flows lack (``adopt``)."""
    found = defaultdict(lambda: defaultdict(set))
    for row in db.q_raw(f"""
            select f.flow_id,json_extract_string(json_extract_string(r.details_json,
                       '$.{table.table_structure_reading.DETAIL_FIELD}'),'$.duplicate_support.{ALSO_STATES}') states
            from import_records r
            join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
            join import_source_operations op on op.case_id=f.case_id and op.source_id=f.source_id and op.active
            where f.case_id=? and f.flow_id in (select unnest(?::bigint[])) and r.disposition='duplicate'
              and contains(r.details_json,'{ALSO_STATES}') and f.source_id not in (select unnest(?::varchar[]))""",
                        [case, sorted(flows), sorted(excluded)]):
        for field, value in json.loads(row["states"] or "{}").items():
            found[row["flow_id"]][field].add(value)
    return found


def _registered(case, flows, excluded):
    """``{flow: [(source, member, physical row)]}`` of the active rows that state these flows."""
    found = defaultdict(list)
    for row in db.q_raw("""
            select f.flow_id,r.source_id,r.member_path,r.source_row from flow_sources f
            join import_source_operations op on op.case_id=f.case_id and op.source_id=f.source_id and op.active
            join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
            where f.case_id=? and f.flow_id in (select unnest(?::bigint[])) and r.disposition in ('imported','duplicate')
              and f.source_id not in (select unnest(?::varchar[]))""", [case, sorted(flows), sorted(excluded)]):
        found[row["flow_id"]].append((row["source_id"], row["member_path"], row["source_row"]))
    return found


_NOTES = {"posting": "与已登记来源同账户、同一时间、同金额、同方向，交易流水号和交易后余额都相同，是同一笔的另一份导出，不新增资金。",
          "balance": overlap.BALANCE_COPY_NOTE,
          "number": "与已登记来源同账户、同一时间、同金额、同方向且交易流水号相同，是同一笔的另一份导出，不新增资金。",
          "blank": "与已登记来源同账户、同一时间、同金额、同方向，两行都写了的各栏全部相同，只是一方有的栏没有写，是同一笔的另一份导出，不新增资金。",
          "text": "与已登记来源同账户、同一秒、同金额、同方向、同一对方，只有渠道、开户行写法不同或摘要多写了一栏，是同一笔的另一份导出，不新增资金。",
          "cells": "本行原格与已登记来源的一行逐格相同，只是当时有的列没有认出，是同一行，不新增资金。"}


_ENDS = {"account": ("account", "card"), "name": ("name",)}


def _columns(documents, evidence):
    """``{member: {heading: {fields read from it}}}`` of the tables a parse read."""
    found = {document["member_path"]: {heading: set() for heading in _headers(document.get("columns"))}
             for document in documents or () if document.get("header_rows")}
    for entry in evidence or ():
        heading = posting_prints.written(str(entry.get("column") or "").removesuffix(f" [列{entry.get('column_index')}]"))
        if heading in found.get(entry.get("member_path"), ()):
            found[entry["member_path"]][heading].add(entry.get("field"))
    return found


def _written_apart(case, plan, pairs, rows, by_position, originals, snapshot):
    """``{(position, flow): {kind}}``: pairs whose original cells differ under a heading that one of the two
    imports read as the other end or the balance and the other import left aside."""
    here = _columns(plan.get("documents"), plan.get("mapping_evidence"))
    wanted = defaultdict(list)
    for pos, flow in pairs:
        for source, member, number in rows[flow]:
            wanted[source].append((pos, flow, member, number))
    found = defaultdict(set)
    for source, entries in wanted.items():
        saved = db.q_raw("""select * from import_sessions where case_id=? and import_id=? and stage='done'
                            and source_state='retained' and result_json is not null""", [case, source])
        summary = json.loads(saved[0]["result_json"]).get("table_summary") if saved else None
        if not summary or not summary.get("documents"):
            continue
        there, asked = _columns(summary["documents"], summary.get("mapping_evidence")), []
        for pos, flow, member, number in entries:
            mine, theirs = here.get(plan["records"][pos - 1]["member_path"], {}), there.get(member, {})
            other = "payee" if _own_side(by_position[pos]) == "payer" else "payer"
            kinds = {f"{end}_{field}": kind for kind, fields in _ENDS.items() for field in fields for end in ("counter", other)}
            kinds["balance"] = "balance"
            headings = {heading: {kinds[field] for field in mine[heading] ^ theirs[heading] if field in kinds}
                        for heading in mine.keys() & theirs.keys()}
            if headings := {heading: kind for heading, kind in headings.items() if kind}:
                asked.append((pos, flow, member, number, headings))
        if not asked:
            continue
        positions = defaultdict(set)
        for _, _, member, number, _ in asked:
            positions[member].add(number)
        digests = {row["member_path"]: row["sha256"] for row in db.q_raw(
            "select member_path,sha256 from import_members where case_id=? and source_id=?", [case, source])}
        read = overlap._original_rows(saved[0], digests, {doc["member_path"]: doc for doc in summary["documents"]}, positions,
                                      summary["profile"], snapshot, readings=overlap._registered_readings(saved[0]),
                                      merged=overlap.source_merged_columns(case, source))
        for pos, flow, member, number, headings in asked:
            both = [dict(posting_prints.cells(*original[2])) if original and original[2] is not None else {}
                    for original in (originals(pos), read.get((member, number)))]
            for heading, kind in headings.items():
                one, other = (cells.get(heading) for cells in both)
                if one and other and one != other:
                    found[pos, flow] |= kind
    return found


def _stating(case, priors, rows, excluded):
    """``{flow: [((source, record), row)]}``: what each active row of these flows writes itself, the row it was booked from first
    (``adopt`` keeps where another differs)."""
    found = {flow: [] for flow in priors}
    # The journal stands on the left: an import holds the right side of a join in memory (mirror_pairs._pair_sources).
    for entry in db.q_raw(f"""
            select f.flow_id,f.source_id,f.source_row,r.member_path,{overlap.INSTRUCTION_SQL} instruction_fields,
                   json_extract_string(json_extract_string(r.details_json,
                       '$.{table.table_structure_reading.DETAIL_FIELD}'),'$.duplicate_support') support
            from import_records r
            join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
            join import_source_operations op on op.case_id=f.case_id and op.source_id=f.source_id and op.active
            where f.case_id=? and f.flow_id in (select unnest(?::bigint[])) and r.disposition in ('imported','duplicate')
              and f.source_id not in (select unnest(?::varchar[]))
            order by f.flow_id,r.disposition<>'imported',f.source_id,r.member_path,r.source_row,r.record_no""", [case, sorted(priors), sorted(excluded)]):
        row, support = dict(priors[entry["flow_id"]]), json.loads(entry["support"] or "{}")
        if entry["instruction_fields"]:
            row["_instruction_fields"] = overlap.instruction_fields(entry["instruction_fields"])
        states = support.get(ALSO_STATES) or {}
        other = "payee" if _own_side(row) == "payer" else "payer"
        for field in {"trade_no", "balance", "summary", "channel", other + "_account", other + "_name", other + "_bank"} & set(
                support.get("not_adopted", ())):
            if field == "balance":
                row.pop(STILL, None)
            row[field] = states.get(field) or (support.get(OWN_NUMBER) if field == "trade_no" else None) or (None if field == "balance" else "")
        if OWN_NAME in support:
            row["self_name"] = support[OWN_NAME]
        if support.get(STANDS_STILL):
            row[STILL] = True
        row[BOOK] = entry["source_id"], entry["member_path"], row.get("self_account"), row.get("currency") or "CNY"
        found[entry["flow_id"]].append(((entry["source_id"], entry["source_row"]), row))
    return {flow: stating for flow, stating in found.items() if flow in rows and stating}


def stating(case, flows):
    """``{flow: [what each active row of it writes]}``, as ``posting_prints.agree`` reads them."""
    if not flows:
        return {}
    priors = {row["flow_id"]: row for row in db.q_raw(f"""select id flow_id,{",".join(FIELDS)},trade_time_utc from flows
        where case_id=? and id in (select unnest(?::bigint[]))""", [case, flows])}
    for flow in still_flows(case, flows):
        priors[flow][STILL] = True
    return {flow: [_written(row, ()) for _, row in rows] for flow, rows in _stating(case, priors, priors, ()).items()}


def _by_facts(case, plan, found, settled, by_position, incoming, numbers, file_of, originals, snapshot, excluded, parted, replays, owns, columned):
    """``{position: (flow, facts, note)}`` of ``candidates``: each file's rows matched one to one with the flows."""
    found = {pos: flows for pos, flows in found.items() if pos not in settled}
    if not found:
        return {}
    priors = {flow: prior for flows in found.values() for flow, prior in flows.items()}
    rows = _registered(case, priors, excluded)
    stored = overlap._stored_numbers(case, [place for places in rows.values() for place in places])
    minutes = time_precision.whole_minutes(case, {flow: prior["trade_time"] for flow, prior in priors.items()})

    def apart(pos, flow):
        """Whether an unread number keeps the row off a flow of its very facts."""
        own = numbers(pos)
        return own is not None and all(
            place in stored and stored[place][1] is not None and overlap._shared_relation(own, stored[place][1]) == "distinct"
            for place in rows.get(flow, ()))

    # The rows whose numbers let them be a flow of their very facts are matched by those, one to each in a file; one
    # beyond them may be a flow whose text alone differs, whichever file came first.
    met, grouped = defaultdict(int), {}

    def alike_rows(key, facts):
        """The rows of the upload under one key that state the same facts, in their order."""
        if key not in grouped:
            grouped[key] = defaultdict(list)
            for row in incoming.get(key, ()):
                grouped[key][_facts(row)].append(row["_source_row"])
        return grouped[key].get(facts, ())

    for pos in sorted(found):
        same = [flow for flow, prior in found[pos].items() if same_facts(by_position[pos], prior) and not apart(pos, flow)]
        if same and not _tells(by_position[pos]) or any(
                all(place in stored and not _told_apart(numbers(pos), stored[place][1]) for place in rows.get(flow, ())) for flow in same):
            row, path = by_position[pos], file_of(plan["records"][pos - 1]["member_path"])
            kind = path, overlap._key(row), _facts(row)
            if kind not in met:
                met[kind] = sum(other not in found for other in alike_rows(*kind[1:])
                                if file_of(plan["records"][other - 1]["member_path"]) == path)
            met[kind] += 1
            if met[kind] <= len(same):
                del found[pos]
                replays.add(pos)
    if not found:
        return {}
    still = still_accounts(by_position, {by_position[pos]["self_account"] for pos in found}, case, excluded)
    # Every row that states a flow, those of this upload added file by file: a further one meets them all.
    stating = {flow: [(source, row, _written(row, still)) for source, row in entries] for flow, entries in _stating(case, priors, rows, excluded).items()}
    texts = {flow: posting_prints.joined([written for *_, written in entries]) for flow, entries in stating.items()}
    issued = {flow: [stored[place][1] if place in stored else None for place in rows[flow]] for flow in texts}
    # One reading of each journal record: a large plan keeps them packed.
    clocks, paths = {}, {}
    for pos in found:
        record = plan["records"][pos - 1]
        clocks[pos], paths[pos] = second(by_position[pos], record["details"]), file_of(record["member_path"])

    def member(pos):
        if pos not in paths:
            paths[pos] = file_of(plan["records"][pos - 1]["member_path"])
        return paths[pos]

    alike = defaultdict(list)
    for flow in sorted(texts):
        alike[overlap._key(priors[flow]), _facts(priors[flow])].append(flow)
    files = defaultdict(dict)
    for pos in sorted(found):
        files[member(pos)][pos] = None
    booked, doubt = {}, _Doubt(case, plan, by_position, found, excluded)

    for path, positions in files.items():
        # A row of the very facts of a flow is that posting already, and so is one told by its cells.
        claimed = {entry[0] for pos, entry in settled.items() if member(pos) == path}
        for (key, facts), flows in alike.items():
            mine = [pos for pos in alike_rows(key, facts) if pos not in positions and member(pos) == path]
            for flow in flows:
                if (taker := next((pos for pos in mine if not apart(pos, flow)), None)) is not None:
                    claimed.add(flow)
                    mine.remove(taker)
                    if flow in issued:
                        issued[flow].append(numbers(taker))
        edges, reasons, wrote = {}, {}, {pos: {**_written(by_position[pos], still), **owns(pos)} for pos in positions}
        waiting, returns = set(), set()
        for pos in sorted(positions):
            for flow in sorted(found[pos]):
                if flow in texts and _payment_and_return(by_position[pos], priors[flow]):
                    returns.add(pos)
                    continue
                if flow not in texts or flow in claimed:
                    continue
                reason = _reason(wrote[pos], [written for *_, written in stating[flow]], numbers(pos), issued[flow], clocks[pos] is not None and flow not in minutes, lambda pos=pos: doubt.turned(pos))
                if reason == "balance" and not priors[flow].get(STILL):
                    waiting.add(pos)
                elif reason and not (reason in ("blank", "text") and columned(pos, flow, None)):
                    reasons[pos, flow] = reason
        for pos in positions:
            # What a balance alone tells here a later file may take back: the row is counted on its own, and
            # ``same_side_pairs._numbers_apart`` reads from the whole case whether the two are one. Beside a posting booked
            # with a balance that stands still it could not: the balance another print gave it tells here.
            # So is a payment beside its return: two postings, of which ``case_reversals`` reads whether they leave.
            if pos in waiting | returns and not any((pos, flow) in reasons for flow in found[pos]):
                parted[pos] = None
            # Two numbers of one kind are two postings until something else proves them one: both count, and are asked.
            met = [flow for flow in found[pos] if flow in texts and flow not in claimed]
            if met and not any((pos, flow) in reasons for flow in met) and all(_renumbered(
                    wrote[pos], [written for *_, written in stating[flow]], numbers(pos), issued[flow]) for flow in met):
                parted[pos] = None
        for (pos, flow), kinds in _written_apart(case, plan, [
                pair for pair, reason in reasons.items() if _partly(wrote[pair[0]], texts[pair[1]], reason)],
                rows, by_position, originals, snapshot).items():
            if kinds & {"account", "balance"} or reasons[pos, flow] in ("blank", "text"):
                del reasons[pos, flow]
        for pos in sorted(positions):
            edges[pos] = sorted((flow for flow in found[pos] if (pos, flow) in reasons),
                                key=lambda flow: (_SURE[reasons[pos, flow]], flow))
        for pos, flow in posting_prints.paired(dict(sorted(edges.items(), key=lambda item: min(
                (_SURE[reasons[item[0], flow]] for flow in item[1]), default=9)))).items():
            booked[pos] = flow, priors[flow], _NOTES[reasons[pos, flow]]
            stating[flow].append((None, by_position[pos], wrote[pos]))
            issued[flow].append(numbers(pos))
            texts[flow] = posting_prints.joined([written for *_, written in stating[flow]])
    return booked


def two_customers(mine, rows, told=None, others=()):
    """Whether one account number stands under two 主账号 and under plainly two holders or at two banks: two customers',
    whatever number or balance the rows share. Registered rows carry this evidence with the numbers.
    New rows supply it independently even when another column leaves their numbers unknown."""
    told = told or mine.get("companion") or {}
    if not (main := told.get(overlap.WRITTEN_MAIN)):
        return False
    written = chain(others, (row.get("companion") for row in rows))
    apart = [other for other in written if other and other.get(overlap.WRITTEN_MAIN, main) != main]
    return bool(apart) and (any(two_banks(told.get(overlap.WRITTEN_BANK), other.get(overlap.WRITTEN_BANK)) for other in apart)
                            or any(two_names(own[1], other[1]) for row in rows for own in mine["own"] for other in row["own"]))


def two_banks(one, other):
    """Whether two written banks are plainly two: each named up to 银行 or 信用社, and neither name within the other
    (工商银行, 中国工商银行甲支行). Two branches, or a short form (工行), are not."""
    # A cell's reading is kept in parts, each its kind and its text (_number_reading).
    said = [" ".join(part for _kind, part in reading or ()) for reading in (one, other)]
    heads = [found[0] for text in said if (found := re.match(r".*?(?:银行|信用(?:合作)?社|信用联社)", re.sub(r"\s|股份|有限|公司", "", text)))]
    return len(heads) == 2 and heads[0] not in heads[1] and heads[1] not in heads[0]


def _renumbered(mine, rows, told, others):
    """Whether one of ``rows`` writes another transaction number than ``mine``, or another issued number of one kind, or
    is of another holder (``two_holders``)."""
    return two_customers(mine, rows, told, others) or any(meet_two_holders(mine["own"], row["own"]) or mine["digits"] and row["digits"] and mine["digits"] != row["digits"] for row in rows) or not _told("number", told, others)


def _reason(mine, rows, told, others, timed, turned, sheets=False):
    """Why a row is the posting that ``rows`` state, or None (``posting_prints.agree_all``). ``told``, ``others``: the
    issued numbers no field reads. ``timed``: both write the second. ``turned()``: whether the account may have come
    back to the balance within the day or the minute. ``sheets``: see ``between_sheets``."""
    if any(overlap.instruction_unknown(mine["instruction"], row["instruction"])
           or overlap.instruction_conflict(mine["instruction"], row["instruction"]) for row in rows):
        return None
    if any(meet_two_holders(mine["own"], row["own"]) for row in rows) or two_customers(mine, rows, told, others):
        return None
    account, accounts = mine["account"], posting_prints.joined(rows)["account"]
    reason = posting_prints.agree_all(mine, rows)
    if reason == "balance" and not timed and turned():
        # That balance says nothing: what is left is a row with neither, or with a number the other lacks.
        reason = posting_prints.agree_all({**mine, "balance": None}, [{**row, "balance": None} for row in rows])
    fits = timed or reason in ("posting", "number") or account == accounts and (reason == "balance" or reason == "blank" and not sheets)
    # One number and one balance: a file that prints the posting under two log numbers has the row that writes the same one.
    return reason if reason and fits and (_told(reason, told, others) or reason == "posting" and None not in (told, *others) and any(
        overlap.own_readings(told) and overlap._shared_relation(told, other) == "same" for other in others)) else None


class _Doubt:
    """What the rows and flows around a time say against a balance, read once for all rows of the upload that may ask."""

    def __init__(self, case, plan, by_position, positions, excluded):
        self._asked = case, plan, by_position, positions, excluded
        self._turned = None

    def turned(self, pos):
        """Whether the account may have come back to the balance within the day or the minute the row writes."""
        case, plan, by_position, positions, excluded = self._asked
        if self._turned is None:
            self._turned = _turned_back(case, plan, by_position, sorted(at for at in positions if by_position[at].get("balance") is not None), excluded)
        return pos in self._turned


def printed_again(row, flows, beside, order, *, seconds, still=frozenset(), told=lambda flow: True):
    """``(flow, reason)``: the registered flow a row states again by its transaction number, its balance or both.

    ``flows``: ``{flow: facts}`` of the row's own moment, amount and ends, taken in ``order``. ``beside``: the other
    rows of the upload like it. ``seconds``: the flows that write the second as the row does; two postings share a
    balance with the amount moved back between them, so the balance alone needs the second and tells only one of
    each. ``told``: whether the numbers no field reads allow a flow.
    """
    mine, side = _written(row, still), _own_side(row)

    def alike(other):
        return posting_prints.agree(mine, _written(other, still)) if side and _own_side(other) == side and (
            other["self_account"] == row["self_account"]) else None

    reasons = {flow: alike(facts) for flow, facts in flows.items()}
    for reason in ("posting", "number", "balance"):
        found = [flow for flow in order(reasons) if reasons[flow] == reason and (reason == "posting" or told(flow))]
        if found and (reason != "balance" or len(found) == 1 and found[0] in seconds and not any(map(alike, beside))):
            return found[0], reason
    return None


def _turned_back(case, plan, by_position, positions, excluded=()):
    """Of these rows, those whose account took in (or paid out) as much as the row's amount again within the day or the
    minute the row writes, by one file of the upload or by the case: two postings may then have left one balance. Without
    that they cannot, and the balance tells one posting although no second is written."""
    wanted = {}
    for pos in positions:
        row = by_position[pos]
        (basis, stamp), dated = same_ledger_repeat.moment(row)
        wanted[pos] = (row["self_account"], importer._currency_or(row.get("currency"), "CNY"), _own_side(row) != "payer", basis == "utc",
                       *interval_walk.span(stamp, dated))
    if not wanted:
        return set()
    spans = defaultdict(set)
    for span in wanted.values():
        spans[span[:4]].add(span[4:])
    totals = defaultdict(Counter)    # {span: {(instant, amount): times}}, the most of any one file
    files = defaultdict(lambda: defaultdict(Counter))
    for pos, row in by_position.items():
        key = row.get("self_account"), importer._currency_or(row.get("currency"), "CNY"), _own_side(row) == "payer", row.get("trade_time_utc") is not None
        if key in spans and _own_side(row) and row.get("trade_time"):
            stamp = same_ledger_repeat.moment(row)[0][1]
            for span in (interval_walk.span(stamp, True), interval_walk.span(stamp, False)):
                if span in spans[key]:
                    files[plan["records"][pos - 1]["member_path"]][(*key, *span)][stamp, Decimal(str(row["amount"]))] += 1
    for found in files.values():
        for span, postings in found.items():
            totals[span] |= postings
    own, currency, paid, utc, first, end = map(list, zip(*dict.fromkeys(wanted.values())))
    registered = defaultdict(Counter)
    for row in db.q_raw("""
            with w as (select unnest(?::varchar[]) own,unnest(?::varchar[]) currency,unnest(?::boolean[]) paid,unnest(?::boolean[]) utc,
                unnest(?::timestamp[]) lo,unnest(?::timestamp[]) hi)
            select w.*,coalesce(v.trade_time_utc,v.trade_time) stamp,v.amount,count(*) times from w join flows v
              on v.self_account=w.own and v.currency=w.currency and (v.trade_time_utc is not null)=w.utc
                and coalesce(v.trade_time_utc,v.trade_time)>=w.lo
                and (w.hi is null or coalesce(v.trade_time_utc,v.trade_time)<w.hi)
            where v.case_id=? and v.payer_account is distinct from v.payee_account and (v.payer_account=v.self_account)=w.paid
              and exists (select 1 from flow_sources f where f.case_id=v.case_id and f.flow_id=v.id
                          and f.source_id not in (select unnest(?::varchar[]))) group by all""",
            [own, currency, paid, utc, first, end, case, sorted(excluded)]):
        registered[row["own"], row["currency"], row["paid"], row["utc"], row["lo"], row["hi"]][row["stamp"], row["amount"]] = row["times"]
    for span, postings in registered.items():
        totals[span] |= postings
    return {pos for pos, span in wanted.items() if sum(
        amount * times for (_, amount), times in totals[span].items()) >= Decimal(str(by_position[pos]["amount"]))}


def _once_within(case, flows, pairs):
    """Of ``pairs`` of ``flows`` that write one day or one minute alone, those whose book runs through it with what
    the file that states the payment most often states of it (``interval_walk``)."""
    keys = {}
    # A book goes by the number the case reads it as, however a table writes it.
    book = {row["id"]: row["self_account"] for row in db.q_raw(
        "select id,self_account from ledger_book_flows where case_id=? and id in (select unnest(?::bigint[]))",
        [case, sorted({pair[0] for pair in pairs})])} if pairs else {}
    for pair in pairs:
        row = flows[pair[0]]
        if row["balance"] is None or not row["currency"] or pair[0] not in book:
            continue
        (basis, stamp), dated = same_ledger_repeat.moment(row)
        way = -1 if row["payer_account"] == row["self_account"] else 1
        keys[pair] = ((book[pair[0]], row["currency"], basis == "utc", *interval_walk.span(stamp, dated)),
                      (row["balance"] - way * row["amount"], row["balance"]))
    if not keys:
        return set()
    from app import account_identity
    intervals = interval_walk.read(case, {key for key, _ in keys.values()}, withheld=account_identity._covered_balances(case))
    return {pair for pair, (key, move) in keys.items() if intervals[key].one(move, pair)}


def one_by_balance(case, pairs, vouched=()):
    """Of these pairs of flows of one own account, moment, amount and side that state one balance, those that are one
    posting as the case stands now, read as ``_reason`` reads a row beside a flow: by the balance, or where it tells
    nothing (it never follows the account, or the amount came back within the day or the minute that is all they write)
    by what is left of them. ``pairs``: ``{(flow, flow): whether they may be one without the balance}``; ``vouched``: the
    flows whose number is a voucher's, which tells nothing beside a transaction number."""
    if not pairs:
        return set()
    flows = {row["flow_id"]: row for row in db.q_raw(f"""select id flow_id,{",".join(FIELDS)},trade_time_utc from flows
        where case_id=? and id in (select unnest(?::bigint[]))""", [case, sorted({flow for pair in pairs for flow in pair})])}
    by_position = dict(enumerate(flows.values(), 1))
    still = still_accounts(by_position, {row["self_account"] for row in flows.values()}, case)
    minutes = time_precision.whole_minutes(case, {flow: row["trade_time"] for flow, row in flows.items()})
    coarse = {flow for flow, row in flows.items() if same_ledger_repeat.moment(row)[1] or flow in minutes}
    turned = _turned_back(case, {"records": [{"member_path": ""}] * len(flows)}, by_position, [pos for pos, row in by_position.items() if row["flow_id"] in coarse])
    turned = {by_position[pos]["flow_id"] for pos in turned}
    written = {flow: [_written(row, still) for _, row in entries] for flow, entries in _stating(case, flows, flows, ()).items()}

    # What a day or a minute hides, the balances around it tell: they run through it with the payment taken once.
    settled = _once_within(case, flows, sorted(pair for pair in pairs if coarse & set(pair)))

    def one(left, right):
        two_kinds = (left in vouched) != (right in vouched)
        rows = {flow: list(map(posting_prints.numberless, written[flow])) if two_kinds and flow in vouched else written[flow] for flow in (left, right)}
        timed = (left, right) in settled or not coarse & {left, right}
        met = {row["account"] for row in rows[left]} & {row["account"] for row in rows[right]}
        for here, there in ((left, right), (right, left)):
            mine, theirs = posting_prints.joined(rows[here]), rows[there]
            reason = posting_prints.agree_all(mine, theirs)
            if reason == "balance" and not timed and turned & {left, right}:
                reason = posting_prints.agree_all({**mine, "balance": None}, [{**row, "balance": None} for row in theirs])
            if (timed or met and reason != "text") and (reason == "balance" or reason in ("blank", "text") and pairs[left, right]):
                return True
        return False
    return {pair for pair in pairs if written.keys() >= set(pair) and one(*pair)}


def unmoved(case, accounts):
    """Own accounts of the case whose written balance never follows their postings (``still_accounts``)."""
    return {row["own"] for row in db.q_raw("""select self_account own from flows where case_id=? and self_account in (select unnest(?::varchar[]))
        and balance is not null and amount<>0 group by 1 having min(balance)=max(balance) and (max(balance)=0
          or count(distinct (trade_time_utc is not null,coalesce(trade_time_utc,trade_time),amount,payer_account=self_account))>1)""", [case, sorted(accounts)])}


def balance_tells_nothing(case, by_position, positions, excluded=()):
    """Of these rows, those whose balance proves no one posting: their account's never moves, or the same amount moved
    the other way at the written time (a day where the row writes the day alone), here or among the registered flows."""
    still = still_accounts(by_position, {by_position[pos].get("self_account") for pos in positions}, case, excluded)

    def slot(row, side):
        return (row.get("trade_time_utc") is not None, row.get("trade_time_utc") or row["trade_time"], Decimal(str(row["amount"] or 0)),
                importer._currency_or(row.get("currency"), "CNY"), row.get("self_account") or "", side)
    back = {slot(row, _own_side(row)) for row in by_position.values()}
    wanted = {pos: slot(by_position[pos], "payee" if _own_side(by_position[pos]) == "payer" else "payer") for pos in positions}
    utc, moment, amount, currency, own, side = map(list, zip(*wanted.values()))
    back |= {(row["utc"], row["moment"], row["amount"], row["currency"], row["own"], "payer" if row["paid"] else "payee") for row in db.q_raw("""
            with w as (select distinct unnest(?::boolean[]) utc,unnest(?::timestamp[]) moment,unnest(?::decimal(38,2)[]) amount,
                unnest(?::varchar[]) currency,unnest(?::varchar[]) own,unnest(?::boolean[]) paid)
            select w.* from w where exists (select 1 from flows v join flow_sources f on f.case_id=v.case_id and f.flow_id=v.id
                where v.case_id=? and v.self_account=w.own and (v.trade_time_utc is not null)=w.utc
                  and coalesce(v.trade_time_utc,v.trade_time)=w.moment and v.amount=w.amount and v.currency=w.currency
                  and (v.payer_account=v.self_account)=w.paid and f.source_id not in (select unnest(?::varchar[])))""",
        [utc, moment, amount, currency, own, [end == "payer" for end in side], case, sorted(excluded)])}
    return {pos for pos, key in wanted.items() if key in back or by_position[pos].get("self_account") in still}


def registered(case, waiting, by_position, incoming, history, numbers, stored, plan, order, excluded=()):
    """``{position: (flow, note)}``: rows the originals leave open beside registered flows, and the flow each of them
    states again (``printed_again``). ``stored``: the numbers of a registered row; ``order``: flows in their stable order."""
    minutes = time_precision.whole_minutes(case, {
        entry[0]: entry[1]["trade_time"] for pos in waiting for entry in history[overlap._key(by_position[pos])]}) if waiting else ()
    still = still_accounts(by_position, {by_position[pos].get("self_account") for pos in waiting}, case, excluded) if waiting else ()

    def told(pos, prints):
        return _told("number", numbers(pos), [(stored(entry) or (None, None))[1] for entry in prints])

    found = {}
    for pos in sorted(waiting):
        row, entries = by_position[pos], defaultdict(list)
        for entry in history[overlap._key(row)]:
            entries[entry[0]].append(entry)
        timed = second(row, plan["records"][pos - 1]["details"]) is not None
        entries = {flow: prints for flow, prints in entries.items() if told(pos, prints) and not _payment_and_return(row, prints[0][1])}
        same = printed_again(
            row, {flow: overlap.as_written(prints[0][1]) for flow, prints in entries.items()},
            [other for other in incoming.get(overlap._key(row), ()) if other["_source_row"] != pos], order,
            seconds=entries.keys() - set(minutes) if timed else (), still=still,
            told=lambda flow: told(pos, entries[flow]))
        if same:
            found[pos] = same[0], _NOTES[same[1]]
    return found


def _payment_and_return(row, prior):
    """Whether the texts make one of two rows the reversal and the other the payment it takes back: one names a reversal, the
    other's summary says something else, and no balance but 0 stands beside them (rulings of 2026-12-30 and 2027-01-02). A bank may
    print both under one number, moment and side. With a balance printed alike they are two prints of one row."""
    if row.get("balance") and prior.get("balance") or not (row.get("summary") and prior.get("summary")):
        return False
    one, other = (any(sign.reversal(text, later=True) or sign.offset(text, later=True) for text in (each["summary"], each.get("channel")) if text)
                  for each in (row, prior))
    return one != other


def _sure(row):
    """Whether a row states a transaction number and the balance after it: with its second enough to be told by."""
    return bool(overlap.stated_trade_no(row) and row.get("balance") is not None and Decimal(str(row["balance"])))


def shared(plan, incoming, by_position, file_of):
    """Groups of rows of one own account, moment, amount and side that several files of the upload state
    under other endpoints, facts or numbers: ``[{file: [position]}]``."""
    loose = defaultdict(list)
    for key, group in incoming.items():
        for row in group:
            if side := _own_side(row):
                loose[key[:4], row["self_account"], side].append(row["_source_row"])
    groups = []
    for positions in loose.values():
        # Rows of one set of facts meet by those, but where a number or a balance tells a further number may differ.
        if len(positions) > 1 and (len({_facts(by_position[pos]) for pos in positions}) > 1
                                   or any(_tells(by_position[pos]) for pos in positions)):
            files = defaultdict(list)
            for pos in positions:
                files[file_of(plan["records"][pos - 1]["member_path"])].append(pos)
            if len(files) > 1:
                groups.append(files)
    return groups


def sheets(plan, incoming, file_of):
    """Groups of rows of one own account, moment, amount and side that several sheets of one workbook state:
    ``[{sheet: [position]}]``."""
    books = Counter(file_of(entry["member_path"]) for entry in plan["members"])
    if max(books.values(), default=0) < 2:
        return []
    groups = defaultdict(lambda: defaultdict(list))
    for key, group in incoming.items():
        for row in group:
            member = plan["records"][row["_source_row"] - 1]["member_path"]
            if books[file_of(member)] > 1 and (side := _own_side(row)):
                groups[file_of(member), key[:4], row["self_account"], side][member].append(row["_source_row"])
    return [found for found in groups.values() if len(found) > 1]


def between_sheets(case, plan, groups, by_position, numbers, taken, moved, apart, parted, excluded, unproved, owns):
    """``{position: (position, note)}``: rows of a sheet that print a posting an earlier sheet of the workbook states.

    The sheets of one workbook are one file (H2), whose rows are matched one to one as those of two files are where a
    number or the balance after the posting tells; without them only so many seconds alike show a sheet listed again.
    ``unproved`` takes the others, ``{position: [position]}``: they count, and are asked, each beside every row of an
    earlier sheet it may print.
    """
    order = {entry["member_path"]: turn for turn, entry in enumerate(plan["members"])}
    found, alike = _between(
        case, plan, groups, taken, by_position, numbers, order, moved, apart, parted, excluded, owns, sheets=True), defaultdict(list)
    note = lambda reason: _NOTES[reason].replace("已登记来源", "同一工作簿的另一张表").replace("的另一份导出", "")
    member = lambda pos: plan["records"][pos - 1]["member_path"]
    for pos, (peer, reason) in found.items():
        if reason in ("blank", "text"):
            alike[member(pos), member(peer)].append(pos)
    for positions in alike.values():
        if len({second(by_position[pos], plan["records"][pos - 1]["details"]) for pos in positions}) < posting_prints.SECONDS_SHOWN:
            unproved.update((pos, [found.pop(pos)[0]]) for pos in positions)
    still = still_accounts(by_position, {by_position[pos]["self_account"] for pos in unproved}, case, excluded) if unproved else ()
    for files in groups if unproved else ():
        rows = sorted((order[path], pos) for path, positions in files.items() for pos in positions if pos not in found and pos not in taken)
        if not any(pos in unproved for _, pos in rows) or len(rows) ** 2 > 4 * PAIR_LIMIT:
            continue
        written = {pos: _written(by_position[pos], still) for _, pos in rows}
        for at, pos in rows:
            unproved[pos] = list(dict.fromkeys([*unproved.get(pos, ()), *(
                peer for before, peer in rows if before < at and posting_prints.agree(written[pos], written[peer]) in ("blank", "text")
                and _told("blank", numbers(pos), [numbers(peer)]))]))
    kept = {}
    for pos, (peer, reason) in found.items():
        if (why := apart(pos, peer)) is None or why == "partial" and reason in ("blank", "text"):
            kept[pos] = peer, note(reason)
        elif why == "holder":
            unproved.setdefault(pos, [peer])
    return kept


def _tells(row):
    """Whether a row writes a number or a balance that can tell its posting."""
    return bool(overlap.stated_trade_no(row) or same_ledger_repeat.decimal(row.get("balance")))


def _known(row):
    """The number and the balance a row writes, to look it up by."""
    number, balance = overlap.stated_trade_no(row), same_ledger_repeat.decimal(row.get("balance"))
    return [said for said in (("number", number or None), ("balance", balance)) if said[1] is not None]


def _between(case, plan, groups, settled, by_position, numbers, order, moved, apart, parted, excluded, owns, sheets=False, columned=None):
    """``{position: (position, reason)}``: rows of one file of the upload that print a posting of an earlier one.

    ``sheets``: the files are sheets of one workbook, whose rows of the very same facts nothing has matched."""
    found = {}
    clock = lambda pos: second(by_position[pos], plan["records"][pos - 1]["details"])
    still = still_accounts(by_position, {by_position[pos]["self_account"] for files in groups for rows in files.values() for pos in rows}, case, excluded)
    doubt = _Doubt(case, plan, by_position, {pos for files in groups for rows in files.values() for pos in rows}, excluded)
    for files in groups:
        # Of a crowd, only the rows of one number or balance are compared.
        crowd = sum(map(len, files.values())) ** 2 > 4 * PAIR_LIMIT
        # Of each posting kept, the rows told to state it, its own first.
        kept, stands = [], defaultdict(list)
        written = {pos: {**_written(by_position[pos], still), **owns(pos)} for rows in files.values() for pos in rows}

        for path in sorted(files, key=lambda path: order.get(path, 0)):
            free, mine, alike, near = dict.fromkeys(kept), [], defaultdict(list), defaultdict(list)
            for peer in kept:
                alike[_facts(by_position[peer])].append(peer)
            for pos in files[path]:
                # A row of the very facts of an earlier one is matched by those facts already, unless one of the two
                # writes a further number: then what both write tells.
                same = None if sheets else next((peer for peer in alike.get(_facts(by_position[pos]), ()) if peer in free
                                                 and not _told_apart(numbers(pos), numbers(peer))
                                                 and (not _tells(by_position[pos]) or numbers(pos) == numbers(peer))), None)
                if same is not None:
                    del free[same]
                    stands[same].append(pos)
                elif pos not in settled:
                    mine.append(pos)
            for peer in free if crowd else ():
                for said in _known(by_position[peer]):
                    near[said].append(peer)
            edges, reasons, waiting = {}, {}, {}
            for pos in mine:
                for peer in dict.fromkeys(peer for said in _known(by_position[pos]) if len(near.get(said, ())) ** 2 <= PAIR_LIMIT
                                          for peer in near.get(said, ())) if crowd else free:
                    one = (peer, *stands[peer])
                    reason = _reason(written[pos], [written[at] for at in one],
                                     numbers(pos), list(map(numbers, one)), None not in (clock(pos), clock(peer)), lambda pos=pos: doubt.turned(pos), sheets)
                    if reason == "balance":
                        waiting[pos] = peer    # As ``_by_facts`` reads it.
                    elif reason and not (columned and reason in ("blank", "text") and columned(pos, None, peer)):
                        reasons[pos, peer] = reason
            parted.update((pos, peer) for pos, peer in waiting.items() if not any(edge[0] == pos for edge in reasons))
            for pos in mine:
                # As ``_by_facts`` reads it.
                peer = next(iter(free), None)
                if peer is not None and not any((pos, peer) in reasons for peer in free) and all(_renumbered(
                        written[pos], [written[at] for at in (peer, *stands[peer])], numbers(pos), [numbers(at) for at in (peer, *stands[peer])]) for peer in free):
                    parted[pos] = peer
            for pos in mine:
                edges[pos] = sorted((peer for peer in free if (pos, peer) in reasons),
                                    key=lambda peer: (_SURE[reasons[pos, peer]], peer))
            pairs = posting_prints.paired(dict(sorted(edges.items(), key=lambda item: min(
                (_SURE[reasons[item[0], peer]] for peer in item[1]), default=9))))
            # What the file prints twice, number and all, is the one posting its first row was told to be.
            again = _said_again(plan, {pos: by_position[pos] for pos in mine}, pairs, numbers, lambda path: "", moved, apart, parted)
            for pos in mine:
                if (told := pos if pos in pairs else again.get(pos, (None,))[0]) is not None:
                    found[pos] = pairs[told], reasons[told, pairs[told]]
                    stands[pairs[told]].append(pos)
                else:
                    kept.append(pos)
    return found


def _said_again(plan, rows, booked, numbers, file_of, moved, apart, parted):
    """``{position: (position, note)}``: further rows of a file with the very facts and every number of a row told to
    be a registered posting. Booked under the facts of that posting, it takes them with it. ``parted`` takes those that
    ``moved`` or ``apart`` tells are not one posting on their own, and the row each stands beside (None: a flow)."""
    def said(pos):
        record = plan["records"][pos - 1]
        return file_of(record["member_path"]), _facts(rows[pos]), overlap._number_reading(overlap.stated_trade_no(rows[pos]))

    kept = defaultdict(list)
    for pos in sorted(booked):
        read = numbers(pos)
        if read is not None and overlap.states_own_number(rows[pos].get("trade_no"), read) and second(
                rows[pos], plan["records"][pos - 1]["details"]) is not None:
            kept[said(pos)].append((pos, read))
    found = {}
    for pos in rows if kept else ():
        read = numbers(pos) if pos not in booked and said(pos) in kept else None
        peer = next((peer for peer, other in kept.get(said(pos), ()) if overlap.vector_relation(read, other) == "same"),
                    None) if read is not None else None
        if peer is not None and (pos in moved or apart(pos, peer)):
            parted[pos] = peer
        elif peer is not None:
            found[pos] = peer, (f"与同表第{plan['records'][peer - 1]['source_row']}行同账户、同一时刻、同金额、同方向，"
                                "本笔编号相同，是同一笔，只计一次。")
    return found


def across(case, plan, incoming, by_position, found, groups, numbers, originals, file_of, session, snapshot, excluded, moved, apart, parted, replays, owns, columned):
    """``(booked, prints)``: ``{position: (flow, facts, note)}`` and ``{position: (position, note)}``. ``parted``: see
    ``_said_again``. ``columned(pos, flow, peer)``: whether a column nobody has read tells a row from one of a flow or of the upload."""
    rows = {row["_source_row"]: row for group in incoming.values() for row in group}
    booked = {pos: (flow, facts, "" if same_facts(rows[pos], facts) else _NOTES["cells"]) for pos, (flow, facts) in _by_cells(
        case, plan, rows, session, snapshot, excluded).items()}
    booked.update(_by_facts(case, plan, {pos: flows for pos, flows in found.items() if pos in rows},
                            booked, by_position, incoming, numbers, file_of, originals, snapshot, excluded, parted, replays, owns, columned))
    again = _said_again(plan, rows, booked, numbers, file_of, moved, apart, parted)
    order = {}
    for place, entry in enumerate(plan["members"]):
        order.setdefault(file_of(entry["member_path"]), place)
    groups = [{path: [pos for pos in positions if pos in rows and pos not in again] for path, positions in files.items()}
              for files in groups]
    prints = {pos: (peer, _NOTES[reason].replace("已登记来源", "本次上传的另一份文件")) for pos, (peer, reason) in _between(
        case, plan, groups, booked.keys() | replays, by_position, numbers, order, moved, apart, parted, excluded, owns, columned=columned).items()}
    return booked, {**prints, **again}


def left_out(plan, by_position):
    """``{position: row}``: what the rows that count nothing say of the balance (ruling of 2026-12-26: balances close with
    every row in its place, whatever its status). A payment paired with its reversal moved the balance and moved it back;
    of any other row the printed balance alone is read, as of a row that moves nothing."""
    found = {}
    for pos, record in enumerate(plan["records"], 1):
        if pos in by_position or record["disposition"] != "non_transaction" or record["source_row"] is None:
            continue
        details = record["details"]
        # A failed row keeps there what it would have moved: only a payment paired with its reversal did move.
        if (posting := details.get(sign.POSTING_FIELD)) and record["reason_code"] == sign.PAIRED:
            said = json.loads(posting)
            own, when, amount, currency, balance = (said.get(field) for field in ("own", "time", "amount", "currency", "balance"))
            paid = said.get("flag") == "out"
            amount = amount if said.get("flag") in ("in", "out") else None
        elif noted := details.get(source_ledger.FIELD):
            said = json.loads(noted).get("row") or {}
            own, when, currency, balance = (said.get(field) for field in ("self_account", "trade_time", "currency", "balance"))
            paid, amount = True, "0"
            balance = balance if balance and Decimal(balance) else None    # A failed row often prints 0.00.
        else:
            continue
        if not own or not when or amount is None or (when := dt.datetime.fromisoformat(str(when))).tzinfo:
            continue
        found[pos] = {"_source_row": pos, "self_account": own, "currency": currency or "", "trade_time": when,
                      "trade_time_utc": None, "amount": Decimal(str(amount)), "balance": Decimal(str(balance)) if balance not in (None, "") else None,
                      "payer_account": own if paid else "", "payee_account": "" if paid else own}
    return found


def relisted(plan, incoming, by_position, actual, records, roles, prints, moved, numbers, unposted=None):
    """``{position: position}``: rows an original lists again (``posting_prints.relisted``), and the row each repeats.

    ``unposted``: the rows of ``left_out``. ``prints``: rows told to print another row's posting already. ``moved``: rows of one number whose amount came back
    under it: one balance after them makes them alike whatever else they write, and the balances around tell how many.
    """
    alike, again = {}, defaultdict(list)
    # A row of the table that is not booked may be what the balances show.
    unread = {record["member_path"] for record in plan["records"] if record["disposition"] == "unresolved"} if moved else ()
    for group in incoming.values() if moved else ():
        for row in group:
            if (pos := row["_source_row"]) in moved and _sure(row) and (member := plan["records"][pos - 1]["member_path"]) not in unread:
                again[member, overlap._key(row)[:4], row["self_account"], _own_side(row),
                      overlap._number_reading(overlap.stated_trade_no(row)), Decimal(str(row["balance"]))].append(pos)
    for first, *others in (one for positions in again.values() for one in _by_holder(positions, by_position)):
        if same := [pos for pos in others if _told("number", numbers(pos), [numbers(first)])]:
            alike.update(dict.fromkeys((first, *same), first))
    for group in incoming.values():
        found = defaultdict(list)
        for row in group if len(group) > 1 else ():
            pos = row["_source_row"]
            original = actual.get((records[pos].member, records[pos].number))
            if pos not in alike and row.get("self_account") and original_cells(original):
                aside = _described(original, roles.get((records[pos].member, original[0]), {}),
                                   row.get("payer_account") and row.get("payee_account"))
                found[records[pos].member, original_cells(original, aside), row["self_account"], _own_side(row)].append(pos)
        for positions in (one for listed in found.values() for one in _by_holder(listed, by_position)):
            if len(positions) > 1:
                alike.update(dict.fromkeys(positions, positions[0]))
    if not alike:
        return {}
    headings = defaultdict(list)
    for column in plan.get("mapping_evidence") or ():
        if column.get("field") == "balance":
            headings[column.get("member_path")].append(column.get("column"))

    def ledger(pos):
        row = unposted.get(pos) or by_position[pos]
        return plan["records"][pos - 1]["member_path"], row.get("self_account") or "", row.get("currency") or ""

    members = {plan["records"][pos - 1]["member_path"] for pos in alike}
    members = {member for member in members if headings[member] and all(map(balance_chain.eligible_heading, headings[member]))}
    sheets, whole = defaultdict(lambda: defaultdict(list)), defaultdict(list)
    unposted = unposted or {}

    def printed(pos):
        """The first of the rows equal to this one in every cell, those told to be prints already among them."""
        first, passed = pos, {pos}
        while first in prints and prints[first][0] not in passed:
            first = prints[first][0]
            passed.add(first)
        if first == pos:
            return alike.get(pos, -pos)
        return alike.get(first, -first) if equal(pos, first) else -pos

    def equal(*positions):
        # A row told before the others to be a print, of a table or a page, was compared there in every cell and is not among them.
        same = {original_cells(actual.get((records[at].member, records[at].number))) for at in positions if at in records}
        return len(same) == 1 and None not in same
    for pos in sorted((*by_position, *unposted)) if members else ():
        if (key := ledger(pos))[0] not in members or not key[1]:
            continue
        row, details = unposted.get(pos) or by_position[pos], plan["records"][pos - 1]["details"]
        if (when := same_ledger_repeat.moment(row)) is None:
            whole[key].append(posting_prints.Line(pos, 0, None, None, False, None, None))
            continue
        basis, stamp = when[0]
        last = stamp.replace(hour=23, minute=59, second=59, microsecond=999_999) if when[1] else same_ledger_repeat.latest(stamp, details)
        change = same_ledger_repeat.movement(row)
        if change is not None and details.get(balance_chain.BOOK_KIND_FIELD) == balance_chain.LIABILITY_BOOK:
            change = -change    # The balance states what is owed.
        line = posting_prints.Line(
            pos, plan["records"][pos - 1]["source_row"], printed(pos), when[0],
            last - stamp < dt.timedelta(seconds=1), same_ledger_repeat.decimal(row.get("balance")), change, (basis, last))
        whole[key].append(line)
        if pos not in prints:
            sheets[key[0]][key[1:]].append(line)
    found = {}
    for ledgers in sheets.values():
        # A time without an offset has no place among times that state one: of a ledger that writes both, any row
        # may stand between two others, and none is told to repeat one.
        found.update(posting_prints.relisted([
            lines if len({line.moment[0] for line in lines}) == 1 else [line._replace(cells=-line.pos) for line in lines]
            for lines in ledgers.values()]))
    for lines in whole.values():
        if alike.keys().isdisjoint(line.pos for line in lines):
            continue
        told, kept = posting_prints.listed_whole(lines), {}
        if not all(equal(pos, first) for pos, first in told.items()):
            continue
        for pos in sorted({*told, *told.values()}):
            if pos not in prints and (first := kept.setdefault(told.get(pos, pos), pos)) != pos:
                found.setdefault(pos, first)
    return found


def relisted_note(records, kept):
    return (f"本行与同表第{records[kept].number}行同一时刻、同金额、同方向、同一对方，交易后余额也相同，账户只变动过一次，"
            "是同一笔在原件内重复列出，不新增资金。")


def settle(plan, repeats, by_position, records, held, hold_reasons):
    """Write each row of ``repeats`` as the posting of the row it repeats: of rows that are one posting one counts.

    That posting is the registered flow any of them met, else that of the first of them nothing holds. Where every
    one is held they stay so.
    """
    aliases, existing = plan.get("_card_posting_keys", {}), plan.get("_card_existing_postings", {})
    postings = defaultdict(list)
    for pos, kept in sorted(repeats.items()):
        postings[kept].append(pos)
    for kept, again in postings.items():
        rows = [pos for pos in (kept, *again) if pos not in held]
        leader = next((pos for pos in rows if pos in existing), rows[0] if rows else None)
        if leader is None:
            continue
        first = by_position[leader]
        overlap._drop_apart_notes(plan["records"][leader - 1]["details"])
        for pos in (kept, *again):
            if pos == leader:
                continue
            held.discard(pos)
            hold_reasons.pop(pos, None)
            for name in ("_card_conflict_notes", overlap._REFERENCE_HOLDS):
                plan.get(name, {}).pop(pos, None)
            plan.setdefault("_card_posting_keys", aliases)[pos] = aliases.get(leader) or (
                first.get("_source_posting_record_key", first.get("_record_key")), first.get("_occurrence_key"),
                first.get("_occurrence_scope"), leader)
            if leader in existing:
                existing[pos] = existing[leader]
            details = plan["records"][pos - 1]["details"]
            if (apart := plan.get("_source_reference_notes", {}).pop(pos, None)):
                details["reason"] = (details.get("reason") or "").replace(apart, "").strip()
            overlap._drop_apart_notes(details)
            if same_ledger_repeat.DETAIL_FIELD in details:
                continue    # The rows beside it proved as much (I7).
            note = relisted_note(records, leader)
            details["reason"] = ((details.get("reason") or "") + " " + note).strip()
            plan.setdefault(PLAN_KEY, {})[pos] = note
    if former := plan.get("_former_fold_rows"):
        plan["_former_fold_rows"] = [pos for pos in former if pos not in repeats]


def forget(plan):
    """Undo the notes of an earlier binding of this plan."""
    for pos, note in (plan.pop(PLAN_KEY, None) or {}).items():
        details = plan["records"][int(pos) - 1]["details"]
        details["reason"] = (details.get("reason") or "").replace(note, "").strip()
