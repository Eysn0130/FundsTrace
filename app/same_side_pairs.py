"""Same-side pending relations: rows of one ledger side no rule proves one payment or two.

The import decides what the rules prove (ruling D3, 2026-12-04): two rows
of one file are two payments unless one issued number or a balance proves
them one, and files of one account align as multisets of equal rows (equal
facts and equal canonical spellings of every issued number,
``import_posting_overlap.number_relation`` "same"). Only one kind of row
keeps a flow of its own without proof that it is another payment: numbers
that may be one, ``PAY123`` beside ``PAY-1-23`` or ``PAY-12-3``,
``PAY-01-23`` beside ``PAY-1-23`` (``number_relation`` "possible"), and a
row beside one whose cells can no longer be read.

This module reads every active source row of the case with the number cells
registered for it, never the order the rows came in nor why an import kept
them apart. Two flows of equal facts (``importer._posting_key``, own account
and name) are linked when a row of each, both of ordinary single tables,
archive members (each one a file) or evidence tables, reads as possibly one
number and no issued number both state tells them apart. Not linked: rows of
sources that keep their own rules (``pending_kind``), rows carrying a
verified voucher, rows of institutions declared apart. Linked flows form a
pending group. Each flow counts as its rows state;
a canvas edge holding an open pair of a group carries the small yellow dot,
as for two-ledger groups.

Numbers are read by role (F47, coordinator ruling 2026-12-04): a row's own
numbers, parent numbers and related numbers
(``import_posting_overlap.number_role``). Two flows of other facts are
linked when a row of one states a related number that is an own number of a
row of the other, on the same ends, currency and own account (``_links``):
with equal amounts and times at most ``LINK_SECONDS`` apart, one to one,
they are two observations of one payment, joined by rule (``rule``, folded
like a "same" answer, never asked); a partial match is a pending pair
(``"related"``).

A user verdict is a fact about two flows, stored by the original rows each
held (source digest and size, member path and digest, physical row) and
applied to the rows of the same member bytes (member digest, physical row):
it applies again when the same bytes are uploaded after a withdrawal, in
another container, and after a package round trip. "same" counts the two as
one payment (``same_side_folds``, read by ``funds_projection``); "separate"
closes the pair; "open" withdraws the earlier answer. A group verdict
"separate" says no two payments of a group, as it stood, are one. Verdicts
apply in the order given; every one is kept.
"""
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import time
from decimal import Decimal
import datetime
import hashlib
import heapq
from itertools import chain, combinations, count, groupby, islice, product
import json
import re
from typing import NamedTuple

from . import account_keys, counterparty, db, evidence_resolution, importer, posting_prints, table_import
from .principal_ledger import KNOWN_CURRENCIES
from .services import import_posting_overlap
from .services.import_posting_overlap import vector_relation

# "shared" (2026-12-24) joins v10: it needs a mark only new imports write, so no registered case reads otherwise.
# v11: the currency another original names (``_book``). v12 (the same day): an export that writes the day alone beside one that writes the time (``_dated``).
# v13 (2026-12-25): two cards of one account in one file, asked where the import could not tell; ``_two_numbers`` goes by the
# number each table itself writes. v14 (2026-12-26): rows that write the day or 00:00:00 are asked as rows of any other time.
# v15: the party can be named from any copy that stands (counterparty_copies).
# v16 (the same day): one posting two files mark in opposite directions (``_marked_otherwise``); a row that writes the day or the minute alone beside one of the same day or minute that writes more
# (``_half_timed``); a balance of zero that no row of a table changes states nothing (``_zeros_alone``).
# v17 (the same day): ``_two_numbers`` compares the counterparty as one table's two numbers are (account_identity.same_party).
# v18 (the same day): the balances of one file prove its rows payments of their own, whatever is answered of rows matched with them
# (``_proved_apart``); a voucher booked as the number, and the zeros of a table without balances, tell nothing (``_numbers_apart``).
# v20 (2026-12-28; v19 was a candidate that did not join): the balances around a day or a minute tell whether a payment
# was made once in it (``interval_walk``); what the ledger comparison leaves as two is asked (``_held_apart``), and a
# pair of one own number settles that of the other.
# v21 (the same day): a third print of one payment, which another file writes by the day or the minute, is asked too (``_half_timed``).
# v23 (2026-12-29): two spellings of one own number whose rows bear one transaction number are asked, balances or none
# (``_one_number_written_two_ways``).
# v24 (the same day): their digits tell which two cells may write one number, not a list of spellings (``account_keys.one_by_writing``).
# v25 (the same day): two files that print one payment at different times, up to a day apart (``near_times``).
# v26 (the same day): equal rows of two own numbers that no rule joins are asked in every form (``_copied_rows``), and so are
# two rows of one moment of which one names the number and the other the counterparty.
# v27 (the same day): a counter, a batch or another short number proves no two payments (``_BankNumbers``); two own numbers
# that bear the bank's own number, or the same moving balances, less than a day apart are asked (``_run_alike``).
# v28 (the same day): five equal facts under two own numbers of one table count once only for two numbers proved one book.
# v29 (the same day): a row that takes a payment back is no late print of that payment (``near_times``).
# v32 (the same day): rows of two own numbers alike in all but a day are asked.
# v33 (the same day): one answer about a row that one table lists under two numbers holds for the rows the couple has alike (``_together``).
# v34 (the same day): numbers under headings of unlike kinds show no two payments (``_two_of_a_kind``).
# v35 (the same day): all of them together.
# v37 (the same day): the same rules in train 4, whose trials also bore v36.
# v39 (the same day; v38 stands on another branch): the rows a page prints again are one question (``_of_one_page``).
# v38 (the same day): asked about, too, are two own numbers that one row writes beside each other, 账号 and 主账号 (``_own_numbers_of_one_row``).
# v44 rechecks both a repeated page and two numbers named on a single row.
# v45: opposite marks at a stored midnight need compatible printed hours (_marked_otherwise).
# v46: check the physical instruction fields carried by posting identity v27 before joining exports.
# v47: a printed own identifier cannot waive the physical roles of a two-ended instruction.
# v48 rechecks v27 instruction gaps even without a direction or owner column.
# v49: one second or balance beside two counterparties is asked (``_two_named``);
# one answer is stored for each pair it was shown with (``_together``).
# v50: a balance that never moves tells no two payments apart (``_beside_a_still_balance``).
# v51: a currency that an original does not state tells no two rows apart (``assumed_currency``),
# nor does the other party's book (``lent_currencies``); one proven row makes its file ask for the rest.
# v52: a time with an offset is compared with one without (``near_times._one_clock``); a row whose own print stands some
# seconds away is asked beside that, not beside another counterparty of its second (``_two_named``).
# v53: of two prints that date one payment a day apart the balances choose the day (``posting_days``), no longer the fuller row.
# v54: of one own number too, two files that write one payment at one clock exactly a day apart (``near_times._next_day``).
# v55: that also joins the third of three days where the ledger comparison has joined two (``near_times._day_legs``).
# v56: two files that write one payment more than a day apart are asked (``near_times._far_apart``).
POLICY = "same-side-pending-v56"
# The share of either listing's rows that has to stand in the other for one answer to hold for all of them (``_alike_listed``).
ALIKE_SHARE = Decimal("0.9")
# Number cells read from the originals of rows imported before the cells
# were stored (``ensure``); bumped when the reading of the cells changes.
NUMBERS_VERSION = "3"
GROUP_LIMIT = 64
OPEN_PAIR_LIMIT = 4096
# Up to so many rows alike ``_two_ended`` asks about every pair a rule leaves open; of more, each row is asked about
# with one row of each other file and book.
CROWD_LIMIT = 2 * GROUP_LIMIT
# How often one ``_Lineup`` looks at a trait before it stops: some seconds. The rows it then leaves are asked about.
LOOK_LIMIT = 6_000_000
# How many rows in line one ``_Lineup`` remembers for those who ask again.
KEPT_LIMIT = 200_000
VERDICTS = ("same", "separate", "open")
# A stored pair no answer and no rule judged, whose rows the ledger comparison counts as one posting: shown as "same".
COUNTED = "counted"
# v6 (ruling D3): "ordinal", "same_number" and "historical" are gone; rows
# of one number are one payment or align as multisets, never a dot. v7
# (F47): numbers read by role, and "related": a row's related number names
# another row's own number while the other facts match only in part.
# v8 (coordinator ruling 2026-12-04, item 1): sources read through their
# originals and trial tables take part; "unproved": the same numbers on rows
# of two files that such a source's originals do not prove one row. v9 (F77,
# H1 of the review of 97af85f): the mapped transaction number is read beside
# the number cells, a placeholder as a blank: flows apart only by it group, a
# blank or placeholder beside a stated number is "possible", two stated
# numbers that differ are "distinct".
# v11 (coordinator ruling 2026-12-24): two rows of one table alike in every fact, to the second and with one
# balance, and two rows alike but for the own card or holder name, count and are asked ("unproved") where they
# state no number. The holder name written beside one own account keeps no two rows apart, nor does a summary:
# rows alike but for it are asked wherever rows with one summary would be.
RELATIONS = {"possible": "编号写法可能相同", "shared": "流水号还写在别的交易上，不能证明是不是同一笔", "related": "关联编号对应、事实部分相符",
             "unproved": "编号相同、原件比对未能证明是同一行"}
# F47 ruling item 4: two observations a related number links are one payment
# when the times are at most this many seconds apart (and the rest equal).
LINK_SECONDS = 120

_FACT_FIELDS = ("trade_no", "trade_time", "payer_name", "payer_account", "payer_bank", "payee_name", "payee_account",
                "payee_bank", "amount", "balance", "currency", "summary", "channel", "trade_time_utc",
                "trade_time_original", "trade_time_offset", "self_account", "self_name")


def _book(case_id, **asked):
    """The records of the case; a row whose original states no currency in the one it is compared in."""
    from . import assumed_currency
    from .source_ledger import settled_flows_sql
    book = settled_flows_sql(case_id, assumed=False, **asked)
    if compared := assumed_currency.of_case(case_id):
        return f"(select f.* replace(coalesce(assumed.currency,f.currency) as currency) from {book} f {compared})"
    return book


def _in_assumed_currency(case_id, bank=None):
    """``assumed_currency.read`` of the case, without what an event confirms or another number tells apart; with the rows."""
    from . import assumed_currency
    from .source_ledger import settled_flows_sql
    found = assumed_currency.read(case_id, _spelled(case_id, settled_flows_sql(case_id, assumed=False)), _standing_flows(case_id),
                                  bank or _BankNumbers(case_id))
    flows = sorted({flow_id for pair in (*found.once, *found.asked) for flow_id in pair})
    if not flows:
        return found, {}
    rows, confirmed = _rows(case_id, flows), _confirmed(case_id, flows)

    def usual(pair):
        return not confirmed.intersection(pair) and all(
            rows.get(flow_id) and not any(row["verified"] for row in rows[flow_id]) for flow_id in pair) and not _numbers_differ(
                *(rows[flow_id] for flow_id in pair), counted=True)

    found = found._replace(once=set(filter(usual, found.once)), asked={pair: files for pair, files in found.asked.items() if usual(pair)})
    return found, {flow_id: rows[flow_id] for pair in (*found.once, *found.asked) for flow_id in pair}


def _standing_flows(case_id):
    """The effective flows, and those a reversal of another file takes back: that pair rests on which records
    are one payment (case_reversals.py), so their groups and answers stand while it does."""
    return f"""(select case_id,id from {db.case_source_flows(case_id)}
        union all select case_id,flow_id from case_reversals where case_id={int(case_id)} and paired and flow_id is not null)"""


def _spelled(case_id, book):
    """``book`` with every account as the case reads it: a number written in groups and the plain one are one account."""
    if not db.q_raw("select 1 from account_spellings where case_id=? limit 1", [case_id]):
        return book
    sides = "self_account", "payer_account", "payee_account"
    return f"""(select f.* replace({",".join(f"coalesce({side}_s.account,f.{side}) as {side}" for side in sides)}) from {book} f
        {" ".join(f"left join account_spellings {side}_s on {side}_s.case_id=f.case_id and {side}_s.raw=f.{side}" for side in sides)})"""


def _written_own(case_id, flow_ids):
    """``{flow: own account as written}`` of the accounts the case writes in more than one way."""
    return {row["id"]: row["self_account"] for row in db.q_raw("""
        select f.id,f.self_account from flows f left join account_spellings s on s.case_id=f.case_id and s.raw=f.self_account
        where f.case_id=? and f.id in (select unnest(?::bigint[]))
          and coalesce(s.account,f.self_account) in (select account from account_spellings where case_id=?)""",
        [case_id, sorted(flow_ids), case_id])} if flow_ids else {}


def _candidates(case_id, balanced=None, holders=None, texts=None, known=None):
    """Effective flows sharing time, amount, currency, both ends and own ledger with another one.

    ``balanced`` receives ``{flow: balance}`` of those that move money, state the balance after it
    and meet no movement of their own account the other way at that time: one of two such flows with one balance
    is not a posting of its own. ``holders`` receives ``{flow: holder}`` as written beside the own account,
    ``texts`` ``{flow: (group, summary)}``, ``known`` the flows that state a balance.
    """
    holders, texts = {} if holders is None else holders, {} if texts is None else texts
    fields = ",".join("f." + name for name in _FACT_FIELDS)
    book = _spelled(case_id, _book(case_id))
    rows = db.q_raw(f"""with dup as materialized (
            select id from {book} where case_id=?
            qualify count(*) over (partition by trade_time_utc is not null,coalesce(trade_time_utc,trade_time),
                amount,currency,coalesce(payer_account,''),coalesce(payee_account,''),
                coalesce(self_account,''),case when coalesce(self_account,'')='' then coalesce(self_name,'') else '' end)>1)
        select f.id,{fields} from {book} f join dup d on d.id=f.id
        where f.case_id=? and f.id in (select id from {_standing_flows(case_id)} where case_id=? and id in (select id from dup))
        order by f.id""", [case_id, case_id, case_id])
    groups = defaultdict(lambda: defaultdict(list))
    for row in rows:
        # Midnight mostly means that the time is not known (ruling of 2026-12-26): no proof, and no reason not to ask.
        if balanced is not None and row["balance"] is not None and row["amount"]:
            balanced[row["id"]] = row["balance"]
        # The transaction number aside: it is read with the number cells (``_rows``). One account is one ledger
        # whatever holder name a row writes for it, and a summary tells no two payments apart (v11).
        own = row["self_account"] or ""
        if own:
            sides = [side for side in ("payer", "payee") if row[side + "_account"] == own]
            if row["self_name"]:
                holders[row["id"]] = row["self_name"]
            row = {**row, "self_name": "", **{side + "_name": "" for side in sides}}
        alike = importer._posting_key({**row, "summary": "", "channel": "", "payer_bank": "", "payee_bank": "", "balance": None}, default_currency="CNY")[1:], own, row["self_name"] or ""
        groups[alike][row["balance"]].append(row["id"])
        texts[row["id"]] = alike, row["summary"] or ""
        if known is not None and row["balance"] is not None:
            known.add(row["id"])
    # A row that states no balance may be any of the others; two balances are two postings.
    found = []
    for balances in groups.values():
        silent = balances.pop(None, [])
        found += [ids for ids in ([sorted(flow_id for ids in (silent, *balances.values()) for flow_id in ids)] if silent else balances.values())
                  if len(ids) > 1]
    for row in db.q_raw("""
            select distinct f.id from flows f join flows o on o.case_id=f.case_id and o.self_account=f.self_account
              and o.trade_time_utc is not distinct from f.trade_time_utc and o.trade_time=f.trade_time
              and o.amount<>0 and (o.payer_account=o.self_account)<>(f.payer_account=f.self_account)
            where f.case_id=? and f.id in (select unnest(?::bigint[]))""", [case_id, sorted(balanced)]) if balanced else ():
        del balanced[row["id"]]
    # A source read through its originals, or a trial table, meets another
    # file's rows by time, amount, currency and both ends, its own reading of
    # the other columns aside (``import_posting_overlap.held_rows``): a row it
    # leaves pending there is pending here too, so such flows group by those
    # fields alone (ruling 2026-12-04, item 1).
    special = db.q_raw(f"""with coarse as materialized (
            select id,trade_time_utc is not null as utc,coalesce(trade_time_utc,trade_time) as moment,amount,currency,
                   coalesce(payer_account,'') payer,coalesce(payee_account,'') payee
            from {book} where case_id=? and id in (select id from {_standing_flows(case_id)} where case_id=?)
            qualify count(*) over (partition by utc,moment,amount,currency,payer,payee)>1),
        flagged as (select distinct fs.flow_id from flow_sources fs
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
            where fs.case_id=? and s.parser_version in (select unnest(?::varchar[])))
        select c.id,c.utc,c.moment,c.amount,c.currency,c.payer,c.payee,c.id in (select flow_id from flagged) as special
        from coarse c order by c.id""", [case_id, case_id, case_id, sorted(import_posting_overlap.SPECIAL_PROFILES)])
    coarse = defaultdict(list)
    for row in special:
        coarse[row["utc"], row["moment"], row["amount"], row["currency"], row["payer"], row["payee"]].append(row)
    extra = [[row["id"] for row in members] for members in coarse.values() if any(row["special"] for row in members)]
    if not extra:
        return found
    joined = _Classes()
    for ids in (*found, *extra):
        for flow_id in ids:
            joined.union(ids[0], flow_id)
    merged = defaultdict(set)
    for flow_id in {flow_id for ids in (*found, *extra) for flow_id in ids}:
        merged[joined.find(flow_id)].add(flow_id)
    return [sorted(ids) for ids in merged.values() if len(ids) > 1]


def _rows(case_id, flow_ids):
    """``{flow id: [row]}``: each active table source row with its identity and number cells."""
    from .services.import_reprints import ALSO_STATES, OWN_NUMBER
    found = defaultdict(list)
    # Import transactions retain the declared build side. Joining an entire
    # journal on the right would build a hash table holding every row's JSON.
    # First select narrow active links, then stream the journal against them.
    for row in db.q_raw(f"""
            with links as materialized (
                select fs.case_id,fs.flow_id,fs.source_id,fs.source_row
                from flow_sources fs
                join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
                where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))
            ), selected as materialized (
                select k.*,fl.trade_no flow_trade_no from flows fl join links k
                  on k.case_id=fl.case_id and k.flow_id=fl.id where fl.case_id=?
            )
            select fs.flow_id,fs.source_id,r.member_path,r.source_row,m.sha256 member_sha256,m.size_bytes member_size,
                   fs.flow_trade_no,
                   {import_posting_overlap.INSTRUCTION_SQL} instruction_fields,
                   {import_posting_overlap.MISSING_INSTRUCTION_SQL} missing_instruction,
                   s.sha256 source_sha256,s.size_bytes source_size,s.filename,s.sheet,s.parser_version,
                   json_exists(r.details_json,'$.{table_import.VERIFIED_REFERENCE_OCCURRENCE}') verified,
                   json_extract_string(r.details_json,'$.occurrence_scope') as scope,
                   case when r.disposition='duplicate' and contains(r.details_json,'not_adopted') then
                     json_extract_string(json_extract_string(r.details_json,'$.{table_import.table_structure_reading.DETAIL_FIELD}'),
                                         '$.duplicate_support') end support,
                   json_extract_string(r.details_json,'$.{import_posting_overlap.ALIKE_ROWS}') alike,
                   json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.own_card') as own_card
            from import_records r
            join selected fs on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
            where r.case_id=? and r.disposition in ('imported','duplicate')
            order by fs.flow_id,fs.source_id,r.member_path,r.source_row""", [case_id, sorted(flow_ids), case_id, case_id]):
        row["identity"] = (row["source_sha256"], int(row["source_size"]), row["member_path"], row["member_sha256"],
                           int(row["source_row"]))
        row["kind"] = import_posting_overlap.same_side_kind(row["parser_version"])
        row["verified"] = bool(row["verified"])
        row["scope"] = row["scope"] if import_posting_overlap._declared(row["scope"]) else None
        found[row["flow_id"]].append(row)
    if not found:
        return found
    # The cells of these physical rows only, registered under any source of
    # the same member bytes (a re-upload, a restored package).
    wanted = sorted({(row["member_sha256"], int(row["source_row"])) for rows in found.values() for row in rows})
    by_source, by_bytes = defaultdict(dict), defaultdict(dict)
    for cell in db.q_raw("""
            select c.source_id,c.member_path,c.source_row,c.header_row,c.column_index,c.heading,c.literal,m.sha256
            from source_number_cells c
            join import_members m on m.case_id=c.case_id and m.source_id=c.source_id and m.member_path=c.member_path
            join (select unnest(?::varchar[]) sha,unnest(?::bigint[]) source_row) k
              on k.sha=m.sha256 and k.source_row=c.source_row
            where c.case_id=?""", [*map(list, zip(*wanted)), case_id]):
        for target, key in ((by_source, (cell["source_id"], cell["member_path"], cell["source_row"])),
                            (by_bytes, (cell["sha256"], cell["source_row"]))):
            entry = target.setdefault(key, {"header": cell["header_row"], "cells": {}})
            # The kind is read from the heading, never from what was stored.
            entry["cells"][cell["heading"]] = (
                import_posting_overlap.cell_kind(cell["heading"]), cell["literal"], cell["column_index"])
    shas = sorted({sha for sha, _ in wanted})
    complete, complete_bytes = set(), set()
    for row in db.q_raw("""select n.source_id,n.member_path,m.sha256 from source_number_members n
            join import_members m on m.case_id=n.case_id and m.source_id=n.source_id and m.member_path=n.member_path
            where n.case_id=? and m.sha256 in (select unnest(?::varchar[]))""", [case_id, shas]):
        complete.add((row["source_id"], row["member_path"]))
        complete_bytes.add(row["sha256"])
    # Members whose unnamed cells were read (H1, review of df74368): a member a
    # former build marked complete unread states unknown unnamed text.
    read_unnamed, read_unnamed_bytes = set(), set()
    readers = sorted(import_posting_overlap.unnamed_read_sources(case_id))
    for row in db.q_raw("""select u.source_id,u.member_path,m.sha256 from (
                select source_id,member_path from source_number_unnamed where case_id=?
                union select distinct source_id,member_path from source_number_cells where case_id=? and kind=?
                union select source_id,member_path from source_number_members
                where case_id=? and source_id in (select unnest(?::varchar[]))) u
            join import_members m on m.case_id=? and m.source_id=u.source_id and m.member_path=u.member_path
            where m.sha256 in (select unnest(?::varchar[]))""",
                        [case_id, case_id, import_posting_overlap.UNNAMED, case_id, readers, case_id, shas]):
        read_unnamed.add((row["source_id"], row["member_path"]))
        read_unnamed_bytes.add(row["sha256"])
    for rows in found.values():
        for row in rows:
            entry = (by_source.get((row["source_id"], row["member_path"], row["source_row"]))
                     or by_bytes.get((row["member_sha256"], row["source_row"])))
            known = entry is not None or (row["source_id"], row["member_path"]) in complete or row["member_sha256"] in complete_bytes
            row["cells"] = (entry or {"cells": {}})["cells"] if known else None
            row["region"] = (row["member_sha256"], entry["header"]) if entry else None
            # Keyed by heading and role (F47): a generic 交易单号 takes the
            # role of the column of its row stating the same number.
            row["issued"] = None if row["cells"] is None else import_posting_overlap.issued_readings({
                name: import_posting_overlap._number_reading(literal)
                for name, (kind, literal, _) in row["cells"].items() if kind == "issued"})
            # The flow's mapped transaction number (F77): one value of the
            # vector, a placeholder or blank stating none. Read for the pair
            # relation only (``_row_relation``, ``_bucket``).
            # A row that writes another number, or none, says so: what the flow was booked under may be withdrawn.
            booked, support = row.pop("flow_trade_no"), json.loads(row.pop("support") or "{}")
            if "trade_no" in support.get("not_adopted", ()):
                booked = support.get(OWN_NUMBER) or support.get(ALSO_STATES, {}).get("trade_no")
            trade = import_posting_overlap.stated_trade_no({"trade_no": booked})
            row["trade"] = import_posting_overlap._number_reading(trade) if trade else ()
            row["ordinals"] = None if row["cells"] is None else {
                name: import_posting_overlap._number_reading(literal)
                for name, (kind, literal, _) in row["cells"].items() if kind == "ordinal"}
            # What the cells no heading names state, in column order (H-b);
            # None when unknown: unread cells, or a member completed before its
            # unnamed cells were read (H1, review of df74368).
            unnamed_known = ((row["source_id"], row["member_path"]) in read_unnamed
                             or row["member_sha256"] in read_unnamed_bytes)
            row["unnamed"] = None if row["cells"] is None or not unnamed_known else tuple(
                literal for _, literal in sorted((column, literal) for kind, literal, column in row["cells"].values()
                                                 if kind == import_posting_overlap.UNNAMED))
    return found


def _link_number(reading):
    """Whether a number reading is long enough to link two materials: four letters or digits at least."""
    return sum(len(text) for _, text in reading) >= 4


def _links(case_id):
    """``(full, partial, rows)``: pairs of flows one row's related number links (F47 ruling item 4).

    A row of one flow states a related number (业务单号, 业务凭证号, 原交易号
    ..., ``import_posting_overlap.number_role``) that reads the same as an own
    number of a row of another flow (an own-role cell, or the transaction
    number when it plays that role), and the two flows share both ends, the
    currency and the own account. ``full``: the amounts are equal and the
    times, on one clock basis, at most ``LINK_SECONDS`` apart, and neither
    flow is so linked to a third: two observations of one payment, counted
    once without asking. ``partial``: any other such pair, or a full one that
    is not one to one: counted as the rows state, a pending pair (the dot).
    A fee to another account shares no end and links nothing. Rows of
    sources that keep their own rules, rows carrying a verified voucher and
    confirmed event members link nothing (M4), as for same-side pairs.
    ``rows``: ``_rows`` of every flow read.
    """
    headings = [row["heading"] for row in db.q_raw(
        "select distinct heading from source_number_cells where case_id=?", [case_id])
                if import_posting_overlap._issued(row["heading"])
                and (import_posting_overlap.number_role(row["heading"]) == import_posting_overlap.RELATED
                     or row["heading"] in import_posting_overlap._GENERIC_NUMBER)]
    if not headings:
        return set(), set(), {}
    # Flows holding an active row with such a cell, registered under the
    # row's own source or under another source of the same member bytes.
    linked = [row["flow_id"] for row in db.q_raw(f"""
            select distinct fs.flow_id from flow_sources fs
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            join import_members cm on cm.case_id=m.case_id and cm.sha256=m.sha256
            join source_number_cells c on c.case_id=cm.case_id and c.source_id=cm.source_id
              and c.member_path=cm.member_path and c.source_row=r.source_row
            where fs.case_id=? and r.disposition in ('imported','duplicate')
              and c.heading in (select unnest(?::varchar[]))
              and fs.flow_id in (select id from {_standing_flows(case_id)} where case_id=?)""",
                                                              [case_id, headings, case_id])]
    if not linked:
        return set(), set(), {}
    book = _book(case_id)
    flows = {row["id"]: row for row in db.q_raw(f"""
            with linked as materialized (
              select * from {book} where case_id=? and id in (select unnest(?::bigint[])))
            select distinct f.id,f.trade_no,f.trade_time,f.trade_time_utc,f.amount,f.currency,
                   coalesce(f.payer_account,'') payer,coalesce(f.payee_account,'') payee,coalesce(f.self_account,'') own
            from {book} f join linked l on f.case_id=l.case_id and f.currency=l.currency
              and coalesce(f.payer_account,'')=coalesce(l.payer_account,'')
              and coalesce(f.payee_account,'')=coalesce(l.payee_account,'')
              and coalesce(f.self_account,'')=coalesce(l.self_account,'')
            where f.id in (select id from {_standing_flows(case_id)} where case_id=?)""", [case_id, linked, case_id])}
    rows = _rows(case_id, list(flows))
    confirmed = _confirmed(case_id, list(flows))
    own, related, scopes = defaultdict(set), defaultdict(set), defaultdict(set)
    for flow_id, found in rows.items():
        if flow_id in confirmed:
            continue
        flow = flows[flow_id]
        for row in found:
            if row["issued"] is None or not row["kind"] or row["verified"]:
                continue
            if row["scope"]:
                scopes[flow_id].add(row["scope"])
            for key, reading in row["issued"].items():
                role = import_posting_overlap.key_role(key)
                if _link_number(reading) and role in (import_posting_overlap.OWN, import_posting_overlap.RELATED):
                    (own if role == import_posting_overlap.OWN else related)[flow_id].add(reading)
            if import_posting_overlap.trade_role(flow["trade_no"], row["issued"]) == import_posting_overlap.OWN:
                reading = import_posting_overlap._number_reading(flow["trade_no"])
                if _link_number(reading):
                    own[flow_id].add(reading)
    side = {flow_id: (flow["payer"], flow["payee"], flow["currency"], flow["own"]) for flow_id, flow in flows.items()}
    owners = defaultdict(set)
    for flow_id, readings in own.items():
        for reading in readings:
            owners[side[flow_id], reading].add(flow_id)
    pairs = set()
    for flow_id, readings in related.items():
        for reading in readings:
            for other in owners.get((side[flow_id], reading), ()):
                # Institutions declared apart keep their own books (M4).
                if other != flow_id and not (scopes[flow_id] and scopes[other] and not scopes[flow_id] & scopes[other]):
                    pairs.add((min(flow_id, other), max(flow_id, other)))

    def close(left, right):
        first, second = flows[left], flows[right]
        if first["amount"] != second["amount"] or (first["trade_time_utc"] is None) != (second["trade_time_utc"] is None):
            return False
        moments = (first["trade_time_utc"], second["trade_time_utc"]) if first["trade_time_utc"] is not None else (
            first["trade_time"], second["trade_time"])
        return None not in moments and abs((moments[0] - moments[1]).total_seconds()) <= LINK_SECONDS

    near = {pair for pair in pairs if close(*pair)}
    partners = defaultdict(set)
    for left, right in near:
        partners[left].add(right)
        partners[right].add(left)
    # One to one only: a payment two others may both observe is left to the user.
    full = {(left, right) for left, right in near if len(partners[left]) == 1 and len(partners[right]) == 1}
    return full, pairs - full, rows


def _halves(case_id):
    """``(full, partial, rows)``: one posting two files may each state half of, the balance after it and its number.

    Two flows of one own account, moment, amount, side and currency, one booked with a balance and no transaction
    number, the other with a number and no balance. ``full``: a further row that is one of them writes what the
    other was booked with (``import_reprints.ALSO_STATES``), and neither is so told to be a third: one payment by
    rule. ``partial``: the others, each asked, and a row that writes neither beside one with a balance: nothing it
    leaves blank tells it apart, and nothing proves it a copy. Not of two flows one file states, nor beside a verified voucher.
    """
    from .services import import_reprints
    slots = defaultdict(lambda: ([], []))
    for row in db.q_raw(f"""
            with active as materialized (
              select id,trade_no,balance,currency,amount,self_account own,payer_account=self_account paid,
                     trade_time_utc is not null utc,coalesce(trade_time_utc,trade_time) moment,
                     coalesce(case when payer_account=self_account then payee_account else payer_account end,'') other
              from {_book(case_id)} where case_id=? and coalesce(self_account,'')<>'' and amount<>0
                and coalesce(payer_account,'')<>coalesce(payee_account,'') and self_account in (payer_account,payee_account)
                and id in (select id from {_standing_flows(case_id)} where case_id=?)
            )
            select id,trade_no,balance,other,dense_rank() over (order by own,moment,utc,amount,currency,paid) slot from active
            window same as (partition by own,moment,utc,amount,currency,paid)
            qualify count(balance) over same>0 and count(balance) over same<count(*) over same""", [case_id, case_id]):
        row["number"] = import_posting_overlap.stated_trade_no(row)
        slots[row["slot"]][row["balance"] is None].append(row)
    if not slots:
        return set(), set(), {}
    flows = sorted(row["id"] for halves in slots.values() for half in halves for row in half)
    rows, confirmed, more = _rows(case_id, flows), _confirmed(case_id, flows), import_reprints.also_stated(case_id, flows)
    reading = import_posting_overlap._number_reading
    files = {flow_id: {row["member_sha256"] for row in rows.get(flow_id, ())} for flow_id in flows}
    fit = {flow_id for flow_id in flows if flow_id not in confirmed and rows.get(flow_id)
           and all(row["kind"] and not row["verified"] for row in rows[flow_id])}
    numbers = {flow_id: set(map(reading, more[flow_id].get("trade_no", ()))) for flow_id in flows if flow_id in more}
    balances = {flow_id: set(map(Decimal, more[flow_id].get("balance", ()))) for flow_id in flows if flow_id in more}

    def may_be_one(told, bare):
        return ((not bare["number"] or told["balance"] and not told["number"])
                and (not told["other"] or not bare["other"] or told["other"] == bare["other"])
                and files[told["id"]].isdisjoint(files[bare["id"]])
                and not any(None not in (left["issued"], right["issued"]) and vector_relation(left["issued"], right["issued"]) == "distinct"
                            for left in rows[told["id"]] for right in rows[bare["id"]]))

    def proved(told, bare):
        return bool(bare["number"] and reading(bare["number"]) in numbers.get(told["id"], ())
                    or told["balance"] and told["balance"] in balances.get(bare["id"], ()))

    full, partial = set(), set()
    for halves in slots.values():
        told, bare = ([row for row in half if row["id"] in fit] for half in halves)
        if len(told) * len(bare) <= OPEN_PAIR_LIMIT:
            for left in told:
                for right in bare:
                    if may_be_one(left, right):
                        (full if proved(left, right) else partial).add((min(left["id"], right["id"]), max(left["id"], right["id"])))
            continue
        # A crowd: the pairs a further file proves are looked up; every other row is asked beside one it may be.
        by_number, by_balance = defaultdict(list), defaultdict(list)
        for row in bare:
            if row["number"]:
                by_number[reading(row["number"])].append(row)
        for row in told:
            by_balance[row["balance"]].append(row)
        met = [(left, right) for left in told for number in numbers.get(left["id"], ()) for right in by_number.get(number, ())]
        met += [(left, right) for right in bare for balance in balances.get(right["id"], ()) for left in by_balance.get(balance, ())]
        sure = {(min(left["id"], right["id"]), max(left["id"], right["id"])) for left, right in met
                if proved(left, right) and may_be_one(left, right)}
        full |= sure
        gone = {flow_id for pair in sure for flow_id in pair}
        halves = [sorted((row for row in half if row["id"] not in gone), key=lambda row: (_stable(rows[row["id"]]), row["id"]))
                  for half in (told, bare)]
        for side, half in enumerate(halves):
            # Alike in file, counterparty and whether a number is written, rows are the same company: some of each are tried.
            company = defaultdict(lambda: defaultdict(list))
            for row in halves[1 - side]:
                if len(some := company[row["other"]][bool(row["number"]), frozenset(files[row["id"]])]) < GROUP_LIMIT:
                    some.append(row)
            for row in half:
                met = next((other for party in ((row["other"], "") if row["other"] else company)
                            for some in company.get(party, {}).values() for other in some
                            if may_be_one(*((row, other) if side == 0 else (other, row)))), None)
                if met:
                    partial.add((min(row["id"], met["id"]), max(row["id"], met["id"])))
    by_id = {row["id"]: row for halves in slots.values() for half in halves for row in half}
    weak = {pair: False for pair in full if not any(by_id[bare]["balance"] is None and by_id[bare]["number"]
                and reading(by_id[bare]["number"]) in numbers.get(told, ()) for told, bare in (pair, pair[::-1]))}
    back = weak.keys() - import_reprints.one_by_balance(case_id, weak)
    full, partial = full - back, partial | back
    partners = defaultdict(set)
    for left, right in full:
        partners[left].add(right)
        partners[right].add(left)
    single = {(left, right) for left, right in full if len(partners[left]) == 1 and len(partners[right]) == 1}
    settled = {flow_id for pair in single for flow_id in pair}
    return single, {pair for pair in partial | full - single if settled.isdisjoint(pair)}, rows


def _filled(case_id, rows):
    """Give the flows the number and the balance they were booked without and another row of theirs writes, so that
    no reading depends on which of the files came first."""
    from .services import import_reprints
    lacking = [row for row in rows if not row["number"] or row["balance"] is None]
    more = import_reprints.also_stated(case_id, {row["id"] for row in lacking}) if lacking else {}
    for row in lacking:
        states = more.get(row["id"], {})
        if not row["number"] and states.get("trade_no"):
            row["number"] = min(states["trade_no"]).strip()
        if row["balance"] is None and states.get("balance"):
            row["balance"] = min(map(Decimal, states["balance"]))


def _number_text(left, right):
    """``same``, ``distinct`` or None of two transaction numbers: None where one says nothing or only drops the
    leading zeros of the other, which neither proves one number nor two (ruling of 2026-12-24)."""
    reading, blank = import_posting_overlap._number_reading, import_posting_overlap.is_placeholder
    if not left or not right or blank(left) or blank(right):
        return None
    left, right = reading(left), reading(right)
    return "same" if left == right else None if _padded(left, right) else "distinct"


def _kind_of(cell):
    """What a cell read as the transaction number holds, by its heading: the bank's serial, a voucher's number, an order's, or
    what else the heading says (a plain 流水号 may be the customer's, and a 核心流水号 counts otherwise than a
    交易流水号); None where nothing says it."""
    from .account_identity import SERIAL_HEADINGS
    heading = table_import._norm(cell.get("column") or "")
    if cell.get("role") == "independent_voucher_reference" or "凭证" in heading or "传票" in heading:
        return "voucher"
    if cell.get("role") == "source_transaction_id" or heading in SERIAL_HEADINGS:
        return "serial"
    return "order" if "订单" in heading else heading or None


def _number_kinds(case_id, flow_ids):
    """``{flow: {(kind, reading)}}``: the numbers the original rows of these flows state, by what their headings call them
    (``_kind_of``). A flow is left out where no heading is known, or where what is kept of its cells was cut off."""
    found = defaultdict(set)
    for row in _stored(case_id, flow_ids, ("$.source_field_evidence", "$.source_field_evidence_limited")) if flow_ids else ():
        cells, limited = row["texts"]
        for cell in json.loads(cells or "[]") if limited != "true" else ():
            if (cell.get("field") == "trade_no" and (kind := _kind_of(cell))
                    and (number := import_posting_overlap.stated_trade_no({"trade_no": cell.get("raw")}))):
                found[row["flow_id"]].add((kind, import_posting_overlap._number_reading(number)))
    return {flow_id: frozenset(stated) for flow_id, stated in found.items()}


def _two_of_a_kind(ours, theirs, issued=False):
    """Whether the numbers of two rows show two payments: only two of one kind can differ (ruling of 2026-12-29). One file prints
    the bank's serial of a payment, another its voucher's or its order's number: these say nothing, neither for one payment
    nor for two. ``ours``, ``theirs``: from ``_number_kinds``, None where nothing is known. ``issued``: leave out numbers too
    short to be told from a counter."""
    from .account_identity import BANK_SERIALS, ISSUED_DIGITS
    held = [defaultdict(set), defaultdict(set)]
    for side, stated in zip(held, (ours or (), theirs or ())):
        for kind, reading in stated if not issued else [(kind, reading) for kind, reading in stated if sum(
                len(text.lstrip("0")) for form, text in reading if form == "9") >= ISSUED_DIGITS]:
            side[kind].add(reading)
    shared = held[0].keys() & held[1].keys()
    if any(held[0][kind] & held[1][kind] for kind in shared if kind == "serial" or kind in BANK_SERIALS):
        return False
    return any(not held[0][kind] & held[1][kind] for kind in shared)


class _BankNumbers:
    """Which of the stated transaction numbers the bank issued (``account_identity.issued_numbers``), told from all that a
    file lists under one own number. Two rows that write two numbers are two payments only where both are such numbers: a
    counter, a batch or a short number says nothing, neither for nor against (ruling of 2026-12-29), nor do two numbers of
    unlike kinds (``_two_of_a_kind``)."""

    def __init__(self, case_id):
        self.case_id, self.lists, self.kinds = case_id, {}, {}

    def read_kinds(self, flow_ids):
        """Take in what the headings call the numbers of these flows."""
        if fresh := set(flow_ids) - self.kinds.keys():
            self.kinds |= dict.fromkeys(fresh) | _number_kinds(self.case_id, fresh)

    def of_a_kind(self, one, other):
        """Whether two flows state two numbers of one kind (``_two_of_a_kind``)."""
        self.read_kinds((one, other))
        return _two_of_a_kind(self.kinds[one], self.kinds[other])

    def read(self, owns):
        """Take in what these own numbers list."""
        from .near_times import _FILES
        if not (owns := sorted(set(owns) - self.lists.keys())):
            return
        listed = defaultdict(lambda: defaultdict(list))
        for row in db.q_raw(f"""
                with wanted as materialized (
                  select id,self_account own,payer_account=self_account paid,coalesce(trade_time_utc,trade_time) moment,trim(trade_no) number
                  from {_spelled(self.case_id, _book(self.case_id))} where case_id=? and self_account in (select unnest(?::varchar[]))
                    and coalesce(trim(trade_no),'')<>'' and trade_time is not null
                    and id in (select id from {_standing_flows(self.case_id)} where case_id=?)
                ), filed as materialized ({_FILES})
                select distinct w.own,f.file,w.moment,w.paid,w.number from filed f join wanted w using(id)""",
                            [self.case_id, owns, self.case_id, self.case_id]):
            listed[row["own"]][row["file"]].append((row["moment"], row["paid"], row["number"]))
        from .account_identity import issued_numbers
        for own in owns:
            self.lists[own] = [({number for _, _, number in rows}, issued_numbers(rows)) for rows in listed[own].values()]

    def issued(self, own, number, moment=None):
        """Whether the bank issued it, in every file that lists it. A cell only a second print fills is told by itself."""
        from .account_identity import issued_numbers
        self.read([own])
        found = [number in issued for stated, issued in self.lists[own] if number in stated]
        return all(found) if found else number in issued_numbers([(moment, True, number)])

    def two(self, one, other):
        """Whether two rows (``own``, ``number``, ``moment``, ``id``) state two numbers of the bank's own."""
        return _number_text(one["number"], other["number"]) == "distinct" and all(
            self.issued(row["own"], row["number"], row.get("moment")) for row in (one, other)) and self.of_a_kind(one["id"], other["id"])


# One export of an account that writes the day alone beside another, with the time or without (coordinator ruling 2026-12-24):
# this share of the shorter one's rows, over the days both cover, stands in the other with day, direction, amount and
# balance alike, and they leave so many balances (``account_identity.LISTED_SHARE``, ``LISTED_BALANCES``): one number
# is one account, which leaves no balance twice in a day but where money returns.
def _dated(case_id, bank=None):
    """``(full, partial, rows, undated)``: one posting of one own account that a file dates and another dates or times.

    A cell one of the two leaves blank contradicts nothing; another number or counterparty account written on both
    makes two postings. ``full``: of two files that so state one book, one payment by rule. ``partial``: the same of
    files that show too little, or without a balance where the files state one book row for row: each asked.
    ``undated``: the flows of ``full`` that state no time.
    """
    from .account_identity import FAINTLY_COMPARED, LISTED_BALANCES, LISTED_SHARE
    if not db.q_raw("""select 1 from flows where case_id=? and trade_time_utc is null
            and trade_time=date_trunc('day',trade_time) limit 1""", [case_id]):
        return set(), set(), {}, set()
    lacking = db.q_raw("""select id,coalesce(trim(trade_no),'') number,balance from flows
        where case_id=? and trade_time_utc is null and (coalesce(trim(trade_no),'')='' or balance is null)
          and self_account in (select self_account from flows where case_id=? and trade_time_utc is null
                               and trade_time=date_trunc('day',trade_time))""", [case_id, case_id])
    _filled(case_id, lacking)
    lacking = [row for row in lacking if row["number"] or row["balance"] is not None]
    # Numbers the bank did not issue say nothing against a row that writes another.
    bank = bank or _BankNumbers(case_id)
    bank.read(row["own"] for row in db.q_raw(f"""select distinct own from (
            select self_account own from {_book(case_id)}
            where case_id=? and trade_time_utc is null and trade_time is not null and amount<>0 and coalesce(self_account,'')<>''
            group by self_account,currency,trade_time::date,payer_account=self_account,amount
            having count(distinct nullif(trim(trade_no),''))>1 and bool_or(trade_time=date_trunc('day',trade_time)))""", [case_id]))
    counters = sorted({(own, number) for own, lists in bank.lists.items() for stated, issued in lists for number in stated - issued})
    # A book may write one day and amount thousands of times: rows that state a balance meet by it, and only those that
    # state none, one of a file at most, meet every other. The few stand on the right, where the join keeps them.
    silent = "(select * from once where balance is null)"
    met = " union all ".join(f"""
                select a.own,a.currency,a.file dated_file,b.file timed_file,a.id dated_id,b.id timed_id,a.day,
                       a.other dated_other,b.other timed_other,a.stated dated_number,b.stated timed_number,
                       case when not b.undated then b.at end timed_at,{balance}::decimal(38,2) balance
                from {tables} on a.own=b.own and a.currency=b.currency and a.day=b.day and a.paid=b.paid and a.amount=b.amount
                  and a.file<>b.file{alike}
                where a.undated and (not b.undated or a.file<b.file) and a.id<>b.id and (a.number='' or b.number='' or a.number=b.number
                  or regexp_full_match(a.number || b.number,'[0-9]+') and ltrim(a.number,'0')=ltrim(b.number,'0'))
                  and (a.other='' or b.other='' or a.other=b.other)""" for tables, balance, alike in (
        ("once a join once b", "a.balance", " and a.balance=b.balance"), (f"once b join {silent} a", "null", ""),
        (f"(select * from once where balance is not null) a join {silent} b", "null", "")))
    found = db.q_raw(f"""
            with told as (
              select unnest(?::bigint[]) id,unnest(?::varchar[]) number,unnest(?::decimal(38,2)[]) balance
            ), counters as (
              select unnest(?::varchar[]) own,unnest(?::varchar[]) stated
            ), dated as materialized (
              select distinct own,currency from (
                select self_account own,currency from {_book(case_id)}
                where case_id=? and trade_time_utc is null and trade_time is not null and amount<>0 and coalesce(self_account,'')<>''
                group by self_account,currency,trade_time::date,payer_account=self_account,amount
                having count(*)>1 and bool_or(trade_time=date_trunc('day',trade_time)))
            ), legs as materialized (
              -- Only the books that write one day, side and amount twice, once without the time, hold such a pair.
              select f.id,f.self_account own,f.currency,f.trade_time::date as day,f.trade_time as at,f.payer_account=f.self_account paid,f.amount,
                     coalesce(f.balance,t.balance) balance,coalesce(nullif(trim(f.trade_no),''),t.number,'') number,f.trade_time=date_trunc('day',f.trade_time) undated,
                     coalesce(case when f.payer_account=f.self_account then f.payee_account else f.payer_account end,'') other
              from {_book(case_id)} f semi join dated d on d.own=f.self_account and d.currency is not distinct from f.currency
              left join told t on t.id=f.id
              where f.case_id=? and f.trade_time_utc is null and f.trade_time is not null and f.amount<>0
                and coalesce(f.self_account,'')<>'' and (f.payer_account=f.self_account)<>coalesce(f.payee_account=f.self_account,false)
                and f.id in (select id from {_standing_flows(case_id)} where case_id=?)
            ), flow_files as materialized (
              select distinct r.id,hash(m.sha256) as file from (
                select l.id,r.source_id,r.member_path from import_records r join (
                  select l.id,fs.source_id,fs.source_row from flow_sources fs join (select id from legs) l on l.id=fs.flow_id
                  join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
                  where fs.case_id=?) l on r.source_id=l.source_id and r.record_no=l.source_row
                where r.case_id=? and r.disposition in ('imported','duplicate')) r
              join import_members m on m.case_id=? and m.source_id=r.source_id and m.member_path=r.member_path
            ), filed as (
              select l.* exclude(number),l.number stated,case when c.own is null then l.number else '' end number,f.file
              from flow_files f join legs l on l.id=f.id left join counters c on c.own=l.own and c.stated=l.number
            ), once as materialized (
              select * from filed qualify count(*) over (partition by file,own,currency,day,paid,amount,balance)=1
            ), pairs as materialized (
              select * from ({met})
              qualify count(*) over (partition by dated_id,dated_file,timed_file)=1 and count(*) over (partition by timed_id,timed_file,dated_file)=1
            ), books as (
              select own,currency,file,min(day) first_day,max(day) last_day from filed group by all
            ), spans as (
              select p.own,p.currency,p.dated_file,p.timed_file,greatest(a.first_day,b.first_day) first_day,
                     least(a.last_day,b.last_day) last_day,p.balances,p.held,p.weighed
              from (select own,currency,dated_file,timed_file,count(distinct nullif(balance,0)) balances,count(*) held,
                      count(balance) weighed from pairs group by all) p
              join books a on a.own=p.own and a.currency=p.currency and a.file=p.dated_file
              join books b on b.own=p.own and b.currency=p.currency and b.file=p.timed_file
            ), sides as (
              select *,dated_file file,true dated from spans union all select *,timed_file,false from spans
            ), shares as (
              -- The file is a key of the join: of a book in hundreds of files each pair of them meets its own rows alone.
              -- A flow stands once in a file (``flow_files``).
              select s.own,s.currency,s.dated_file,s.timed_file,any_value(s.balances) balances,any_value(s.held) held,
                     any_value(s.weighed) weighed,
                     least(count(*) filter(where s.dated),count(*) filter(where not s.dated)) - count(o.id) needed
              from filed f join sides s on f.own=s.own and f.currency=s.currency and f.file=s.file
                and f.day between s.first_day and s.last_day
              left join flow_files o on s.dated and o.id=f.id and o.file=s.timed_file
              group by s.own,s.currency,s.dated_file,s.timed_file
            )
            select p.dated_id,p.timed_id,p.dated_other,p.timed_other,p.dated_number,p.timed_number,p.timed_at,p.balance,s.balances,s.held,s.weighed,s.needed from pairs p
            join shares s using(own,currency,dated_file,timed_file)""",
                      [[row["id"] for row in lacking], [row["number"] for row in lacking], [row["balance"] for row in lacking],
                       [own for own, _ in counters], [number for _, number in counters], *[case_id] * 6])
    if not found:
        return set(), set(), {}, set()
    flows = sorted({row[side] for row in found for side in ("dated_id", "timed_id")})
    rows, confirmed = _rows(case_id, flows), _confirmed(case_id, flows)
    full, partial = set(), set()
    for row in found:
        dated, timed = row["dated_id"], row["timed_id"]
        both = rows.get(dated, []), rows.get(timed, [])
        counted = _number_text(row["dated_number"], row["timed_number"]) == "distinct"
        if (dated in confirmed or timed in confirmed or not all(both)
                or any(not item["kind"] or item["verified"] for side in both for item in side)
                or (_numbers_differ(*both, counted=True) if counted else any(
                    None not in (left["issued"], right["issued"]) and vector_relation(left["issued"], right["issued"]) == "distinct"
                    for left in both[0] for right in both[1]))):
            continue
        whole = row["held"] >= LISTED_SHARE * row["needed"]
        pair = (min(dated, timed), max(dated, timed))
        if whole and not counted and row["balance"] is not None and row["balances"] >= LISTED_BALANCES:
            full.add(pair)
        elif row["balance"] or whole and row["held"] >= FAINTLY_COMPARED:
            partial.add(pair)
    # Several exports of one book meet in one payment: never two rows of one file, nor what two of them write otherwise.
    others = {row[side + "_id"]: row[side + "_other"] for row in found for side in ("dated", "timed")}
    numbers = {row[side + "_id"]: row[side + "_number"] for row in found for side in ("dated", "timed")}
    unlike = {frozenset((row["dated_id"], row["timed_id"])) for row in found if _number_text(row["dated_number"], row["timed_number"]) == "distinct"}
    clocks = {row["timed_id"]: row["timed_at"] for row in found if row["timed_at"] is not None}
    joined = _Classes()

    def one(left, right):
        left, right = (joined.members(flow_id) for flow_id in (left, right))
        return left is right or _files(rows, left).isdisjoint(_files(rows, right)) and len(
            {clocks[flow_id] for flow_id in (*left, *right) if flow_id in clocks}) < 2 and len(
            {others[flow_id] for flow_id in (*left, *right)} - {""}) < 2 and not any(
            frozenset((first, second)) not in unlike and (
                _numbers_differ(rows[first], rows[second]) or _number_text(numbers[first], numbers[second]) == "distinct")
            for first in left for second in right)

    settled = set()
    for pair in sorted(full, key=lambda pair: sorted((_stable(rows[flow_id]), flow_id) for flow_id in pair)):
        if one(*pair):
            joined.union(*pair)
            settled |= set(pair)
        else:
            partial.add(pair)
    full = {pair for pair in full if joined.find(pair[0]) == joined.find(pair[1])}
    return full, {pair for pair in partial - full if one(*pair)}, rows, {flow_id for flow_id in settled if clocks and flow_id not in clocks}


def _moved_in_both(case_id, groups, asked):
    """Of ``groups`` (one posting's flows ``{own: flow}`` under two numbers), the places of those that are two postings
    by their balances: before it, or after it, the books of two of the numbers each hold a row of their own that it
    follows on from, straight or through others of the groups. One book listed in part under each number goes on from
    the one to the other, and what comes in and goes out again between two of the groups leaves one book too: a number's
    own rows say nothing where the group also follows on from another group of that number that is one posting.
    ``asked``: rows that may be
    one posting with a row of another number, so no number's own."""
    place = {flow_id: index for index, group in enumerate(groups) for flow_id in group.values()}
    place.update((flow_id, -1 - turn) for turn, flow_id in enumerate(sorted(asked - place.keys())))
    books = defaultdict(lambda: defaultdict(list))
    beside = db.q_raw(f"""
            with legs as materialized (
              select id,self_account own,currency,trade_time_utc is not null utc,balance,coalesce(trim(trade_no),'') number,
                     case when payee_account=self_account then amount else -amount end moved,
                     dense_rank() over (partition by self_account,currency,trade_time_utc is not null
                                        order by coalesce(trade_time_utc,trade_time)) turn
              from {_book(case_id)} where case_id=? and self_account in (select unnest(?::varchar[]))
                and trade_time is not null and amount<>0 and self_account in (payer_account,payee_account)
                and coalesce(payer_account,'')<>coalesce(payee_account,'')
                and id in (select id from {_standing_flows(case_id)} where case_id=?)
            ), near as (
              select distinct own,currency,utc,turn+unnest([-1,0,1]) turn from legs where id in (select unnest(?::bigint[]))
            )
            select l.* from legs l join near n using(own,currency,utc,turn)""",
                        [case_id, sorted({own for group in groups for own in group}), case_id, sorted(place)])
    _filled(case_id, beside)
    for row in beside:
        if row["balance"] is not None:
            books[row["own"], row["currency"], row["utc"]][row["turn"]].append((row["id"], row["balance"] - row["moved"], row["balance"]))
    chains, straight = [], defaultdict(set)
    for (own, *_), moments in books.items():
        after, before = defaultdict(set), defaultdict(set)
        for turn in moments:
            for one, _, left in moments[turn]:
                for other, start, _ in moments[turn + 1] if turn + 1 in moments else ():
                    if left == start:
                        after[one].add(other)
                        before[other].add(one)
        for way, near in enumerate((after, before)):
            chains.append((own, way, near))
            for flow_id, others in near.items():
                if place.get(flow_id, -1) >= 0:
                    for other in others:
                        if other in place:
                            for number in groups[place[flow_id]]:
                                straight[place[other], way, number].add(place[flow_id])
    needed, twice, seen, blocked = defaultdict(set), set(), set(), defaultdict(list)
    waiting = [(chain, other) for chain, (_, _, near) in enumerate(chains) for flow_id in near if flow_id not in place
               for other in near[flow_id] if other in place]
    for step in waiting:
        chain, other = step
        own, way, _ = chains[chain]
        for index in straight.get((place[other], way, own), ()):
            blocked[index].append(step)

    def reach(steps):
        """Take the steps from row to row that each hold, and those a group found to be two postings sets free."""
        while steps:
            step = chain, flow_id = steps.pop()
            if step in seen:
                continue
            seen.add(step)
            own, way, near = chains[chain]
            index = place[flow_id]
            needed[index, way].add(own)
            steps += [(chain, other) for other in near.get(flow_id, ()) if other in place]
            if len(needed[index, way]) > 1 and index not in twice:
                twice.add(index)
                steps += [step for step in blocked[index] if free(step)]

    def free(step):
        own, way, _ = chains[step[0]]
        return straight.get((place[step[1]], way, own), set()) <= twice

    reach([step for step in waiting if free(step)])
    return twice


def _stored(case_id, flow_ids, paths):
    """What every active row of these flows keeps at ``paths`` of its details: ``{flow_id, balance (the flow's), texts}``.

    Joins may run in their written order: the few rows wanted are found first and are the side held in memory. The details
    of a large case take gigabytes, so ``import_records`` is only ever read past them."""
    return db.q_raw("""
            with wanted as materialized (
              select l.flow_id,l.source_id,l.source_row from flow_sources l
              join import_source_operations op on op.case_id=l.case_id and op.source_id=l.source_id and op.active
              where l.case_id=? and l.flow_id in (select unnest(?::bigint[]))
            ), booked as materialized (
              select f.id,f.balance from flows f where f.case_id=? and f.id in (select unnest(?::bigint[]))
            )
            select w.flow_id,b.balance,json_extract_string(r.details_json,?::varchar[]) texts
            from import_records r join wanted w on w.source_id=r.source_id and w.source_row=r.record_no
            join booked b on b.id=w.flow_id
            where r.case_id=? and r.disposition in ('imported','duplicate')""",
                    [case_id, sorted(flow_ids), case_id, sorted(flow_ids), list(paths), case_id])


def _opposite_marks(inward, outward, hours):
    """Opposite marks in stable source order, and whether another possible partner contests a fold.

    Only disjoint hours change the old one-to-one comparison. An unproved hour can meet any hour.
    Check alternatives before assigning a partner so a disjoint row cannot take a competitor's place.
    """
    def grouped(side):
        groups = defaultdict(list)
        for row in side:
            groups[hours.get(row["id"])].append(row)
        return groups

    left, right = grouped(inward), grouped(outward)
    if not any(a != b for a in left if a is not None for b in right if b is not None):
        for one, other in zip(inward, outward):
            yield one, other, False
        return

    def rivals(hour, groups):
        return sum(len(rows) for key, rows in groups.items() if hour is None or key in (None, hour)) > 1

    # Oversize groups store no individual pairs for case_reversals. In a crowd keep one-to-one
    # alignment within each compatible pair of hours, still weighing every rival on both sides.
    compare = product if len(inward) + len(outward) <= GROUP_LIMIT else zip
    for a, first in left.items():
        for b, second in right.items():
            if a is not None and b is not None and a != b:
                continue
            competing = rivals(a, right) or rivals(b, left)
            for one, other in compare(first, second):
                yield one, other, competing


def _marked_otherwise(case_id):
    """``(full, partial, rows, turned)``: one posting that two files mark in opposite directions: one own account, time,
    amount and transaction number, and no file that lists both ways (a payment and its return share a number too).

    ``full``: where the running balance of one file proves its direction (``table_amount_sign.RUNNING_BASIS``) and
    the other writes no balance or the same one, it is one payment in that direction (ruling of 2026-12-26); ``turned`` are the flows of
    the unproved one. ``partial``: without that proof each counts as its file writes it, and is asked, unless their balances
    follow one another: a payment and its return. Disjoint printed hours disprove the common time alone.
    Which payment a reversal takes back is still decided by case_reversals."""
    from . import same_side_clock_evidence, table_amount_sign
    from .services import import_reprints
    book = _book(case_id)
    slots = defaultdict(lambda: ([], []))
    # Few of a case's flows move one amount both ways at one time: those are found first, by their keys alone.
    for row in db.q_raw(f"""
            with keys as materialized (
              select self_account own,amount,trade_time from {book}
              where case_id=? and coalesce(self_account,'')<>'' and amount<>0 and trade_time is not null and coalesce(trade_no,'')<>''
              group by all having min(payer_account=self_account)<>max(payer_account=self_account)
            )
            select f.id,f.self_account own,f.currency,f.amount,f.trade_time,f.trade_time_utc,trim(f.trade_no) number,f.payer_account=f.self_account paid,
                   coalesce(case when f.payer_account=f.self_account then f.payee_account else f.payer_account end,'') other
            from {book} f semi join keys k on k.own=f.self_account and k.amount=f.amount and k.trade_time=f.trade_time
            where f.case_id=? and trim(coalesce(f.trade_no,''))<>'' and coalesce(f.payer_account,'')<>coalesce(f.payee_account,'') and f.self_account in (f.payer_account,f.payee_account)
              and f.id in (select id from {_standing_flows(case_id)} where case_id=?)
            window slot as (partition by f.self_account,f.currency,f.amount,f.trade_time,f.trade_time_utc,trim(f.trade_no))
            qualify min(f.payer_account=f.self_account) over slot<>max(f.payer_account=f.self_account) over slot
            order by f.id""", [case_id] * 3):
        if (import_posting_overlap.stated_trade_no({"trade_no": row["number"]}) or "").strip("0"):
            slots[row["own"], row["currency"], row["amount"], row["trade_time"], row["trade_time_utc"], row["number"]][row["paid"]].append(row)
    found = {row["id"]: row for sides in slots.values() for side in sides for row in side}
    if not found:
        return set(), set(), {}, set()
    hours = same_side_clock_evidence.hours(case_id, found, book)
    rows, confirmed = _rows(case_id, sorted(found)), _confirmed(case_id, found)
    told = defaultdict(list)
    for row in _stored(case_id, found, ("$.direction_basis", f"$.{table_amount_sign.ANSWER}")):
        row["basis"], row["answer"] = row["texts"]
        told[row["flow_id"]].append(row)
    # A flow keeps the balance of the file that came first; every file's own counts here, whatever the order.
    stated = {flow_id: {row["balance"] for row in prints} for flow_id, prints in import_reprints.stating(case_id, sorted(found)).items()}
    full, partial, turned = set(), set(), set()

    def proved(flow_id):
        return any(row["basis"] == table_amount_sign.RUNNING_BASIS for row in told[flow_id])

    def unproved(flow_id, balances):
        return stated.get(flow_id, set()) <= balances and all(
            row["balance"] in balances and row["basis"] != table_amount_sign.RUNNING_BASIS and not row["answer"] for row in told[flow_id])

    def follow(inward, outward):
        """Whether every balance printed of the two shows that one came after the other: two prints of one payment show one.
        A zero may stand for a balance the file does not know."""
        said = [stated.get(row["id"]) or {None} for row in (inward, outward)]
        return all(said[0] | said[1]) and all(after - before == inward["amount"] for after in said[0] for before in said[1])

    for sides in slots.values():
        inward, outward = ([row for row in side if rows.get(row["id"]) and row["id"] not in confirmed] for side in sides)
        if _files(rows, [row["id"] for row in inward]) & _files(rows, [row["id"] for row in outward]):
            continue
        # Every row must follow every other: which two are compared below is chosen by their cells alone.
        if all(follow(one, other) for one in inward for other in outward):
            continue
        for side in (inward, outward):
            side.sort(key=lambda row: _stable(rows[row["id"]]))
        for one, other, competing in _opposite_marks(inward, outward, hours):
            pair = min(one["id"], other["id"]), max(one["id"], other["id"])
            if competing or one["other"] and other["other"] and one["other"] != other["other"]:
                partial.add(pair)
                continue
            sure = [(here["id"], there["id"]) for here, there in ((one, other), (other, one)) if proved(here["id"])
                    and unproved(there["id"], {None, *(row["balance"] for row in told[here["id"]])})]
            if sure:
                full.add(pair)
                turned.add(sure[0][1])
            else:
                partial.add(pair)
    return full, partial, {flow_id: rows[flow_id] for pair in full | partial for flow_id in pair}, turned


def _half_timed(case_id, bank=None):
    """``(pairs, rows)``: rows of one own account, side and amount of which one writes the day alone and another a time of
    that day, or one the minute alone and another a second of that minute, in one file or two. They may be one
    payment printed twice or two: where they write one transaction number or one balance that is not zero, or one of
    them neither and both the same counterparty, each counts and is asked (ruling of 2026-12-26), unless
    ``_dated`` settles or asks about the row that writes the day in another file (``_groups``). Each row is asked beside
    one other, those of one minute first, in an order no import decides; a print of a further file is asked beside one
    of those asked already."""
    from . import time_precision
    book = _book(case_id)
    found = db.q_raw(f"""
            with keys as materialized (
              select self_account own,currency,trade_time::date as day,payer_account=self_account paid,amount from {book}
              where case_id=? and trade_time_utc is null and trade_time is not null and amount<>0 and coalesce(self_account,'')<>''
              group by all having min(trade_time)<>max(trade_time) and bool_or(second(trade_time)=0)
            )
            select f.id,f.self_account own,f.currency,f.payer_account=f.self_account paid,f.amount,f.trade_time as at,f.balance,
                   coalesce(trim(f.trade_no),'') number,
                   coalesce(case when f.payer_account=f.self_account then f.payee_account else f.payer_account end,'') other,
                   coalesce(trim(case when f.payer_account=f.self_account then f.payee_name else f.payer_name end),'') called
            from {book} f semi join keys k on k.own=f.self_account and k.currency is not distinct from f.currency
              and k.day=f.trade_time::date and k.paid=(f.payer_account=f.self_account) and k.amount=f.amount
            where f.case_id=? and f.trade_time_utc is null and (f.payer_account=f.self_account)<>coalesce(f.payee_account=f.self_account,false)
              and f.id in (select id from {_standing_flows(case_id)} where case_id=?)""", [case_id] * 3)
    if not found:
        return set(), {}
    _filled(case_id, found)
    zeros = _zeros_alone(case_id, {row["id"] for row in found if row["balance"] == 0})
    slots = defaultdict(lambda: ([], []))
    for row in found:
        row["number"] = import_posting_overlap.stated_trade_no({"trade_no": row["number"]}) or ""
        row["number"] = row["number"] if row["number"].strip("0") else ""
        row["left"] = None if row["id"] in zeros else row["balance"]
        key, at = (row["own"], row["currency"], row["paid"], row["amount"]), row["at"]
        day, minute = at.replace(hour=0, minute=0, second=0, microsecond=0), at.replace(second=0, microsecond=0)
        if at == day:
            slots[key, day, "day"][0].append(row)
        else:
            slots[key, day, "day"][1].append(row)
            slots[key, minute, "minute"][at != minute].append(row)

    def traits(row):
        """What another row has to write alike to be this one."""
        if row["number"]:
            yield "number", row["number"].lstrip("0")
        if row["left"]:
            yield "balance", row["left"]
        for field in ("other", "called"):
            if row[field]:
                yield field, row[field]

    near, counted, bank = set(), set(), bank or _BankNumbers(case_id)
    bank.read(row["own"] for vague, timed in slots.values() if len({row["number"] for row in (*vague, *timed)} - {""}) > 1 for row in vague[:1])
    bank.read_kinds(row["id"] for vague, timed in slots.values() if vague and len({row["number"] for row in (*vague, *timed)} - {""}) > 1
                    for row in (*vague, *timed) if row["number"])
    for vague, timed in slots.values():
        looked = defaultdict(list)
        for row in timed if vague else ():
            for trait in traits(row):
                looked[trait].append(row)
        for row in vague:
            for kind, value in traits(row):
                for peer in looked.get((kind, value), ())[:CROWD_LIMIT]:
                    unlike = row["number"] and peer["number"] and row["number"].lstrip("0") != peer["number"].lstrip("0")
                    if (unlike and all(bank.issued(entry["own"], entry["number"], entry["at"]) for entry in (row, peer)) and bank.of_a_kind(row["id"], peer["id"])
                            or None not in (row["left"], peer["left"]) and row["left"] != peer["left"]):
                        continue
                    neither = any((unlike or not entry["number"]) and entry["left"] is None for entry in (row, peer))
                    apart = row["other"] and peer["other"] and row["other"] != peer["other"]
                    if kind == "number" or not apart and (kind == "balance" or neither):
                        near.add((row["id"], peer["id"]))
                        if unlike:
                            counted.add((row["id"], peer["id"]))
    if not near:
        return set(), {}
    by_id = {row["id"]: row for row in found}
    flows = {flow_id for pair in near for flow_id in pair}
    rows, confirmed = _rows(case_id, sorted(flows)), _confirmed(case_id, flows)
    clocked = {row for row, _ in near if by_id[row]["at"].time() != time.min}
    minutes = time_precision.whole_minutes(case_id, {flow_id: by_id[flow_id]["at"] for flow_id in clocked})
    order = {flow_id: _stable(rows[flow_id]) for flow_id in flows if rows.get(flow_id)}
    pairs, asked, over = set(), _Classes(), []

    def sure(pair):
        one, other = (by_id[flow_id] for flow_id in pair)
        return (not (one["number"] and other["number"]), one["left"] is None or one["left"] != other["left"])

    for pair in sorted((pair for pair in near if pair[0] in order and pair[1] in order), key=lambda pair: (
            sure(pair), pair[0] not in clocked, order[pair[0]], order[pair[1]], pair)):
        one, other = pair
        if confirmed & set(pair) or one in clocked and one not in minutes or any(
                not row["kind"] or row["verified"] for flow_id in pair for row in rows[flow_id]):
            continue
        if (pair in counted or not (by_id[one]["number"] and by_id[other]["number"])) and _numbers_differ(
                rows[one], rows[other], counted=pair in counted):
            continue
        if asked.parent.keys() & set(pair):
            over.append(pair)
            continue
        asked.union(one, other)
        pairs.add((min(pair), max(pair)))

    def third(row, beside, whole):
        """Whether a row left over may be one more print of what is asked about: its file states none of it yet."""
        members = asked.members(beside)
        return not _files(rows, [row]) & _files(rows, members) and (
            not whole or all((row, member) in near or (member, row) in near for member in members))

    # First where it fits all that is asked together, then where it fits one of them.
    for whole in (True, False):
        for pair in over:
            for row, beside in (pair, pair[::-1]):
                if row not in asked.parent and beside in asked.parent and third(row, beside, whole):
                    asked.union(row, beside)
                    pairs.add((min(pair), max(pair)))
    return pairs, {flow_id: rows[flow_id] for pair in pairs for flow_id in pair}


def _two_numbers(case_id):
    """``(full, partial, rows)``: one posting that one table lists under several own numbers of one holder.

    Coordinator ruling of 2026-12-29, 12:52Z, in place of that of 2026-12-24: a row alike in the second, direction,
    amount, balance and transaction number is one posting only where the two numbers are proved to be one book
    (``same`` or ``account_identity.ONCE``), or the case writes them as card and account (``written_as_one``). One run
    of a bank may pay two new accounts of a holder one amount under one number, and both then hold that amount.
    ``full``: the rows of such a book. ``partial``: the others, and where one of the five is not written (a zero
    balance says nothing either, nor do leading zeros), the time is no second, the holder is not written, or the
    balances show two postings (``_moved_in_both``): each counts, and is asked beside one it may be. So does each
    where the counterparty is not surely one, and two counterparties are two postings nobody asks about
    (``account_identity.same_party``, 2026-12-26): money may pass through two accounts of a holder in one second. Two
    holders are never one. Numbers read as one ledger are left to ``account_identity``.
    """
    from . import account_identity, table_structure_reading, time_precision
    from .services import import_reprints
    from .source_ledger import open_currency_twins_sql
    # One table writes one currency for all numbers of the posting, though another original names it for one alone
    # (``open_currency_twins_sql``): its rows are compared by the cell as written, a print not counted for the one kept.
    book = _book(case_id)
    prints, written = ("", "a.currency") if book == "flows" else (f"""
            join (select f.id flow_id,coalesce(t.kept_id,f.id) kept_id,f.currency written from flows f
                  left join ({open_currency_twins_sql(int(case_id))}) t on t.case_id=f.case_id and t.flow_id=f.id
                  where f.case_id={int(case_id)}) p on p.kept_id=a.id""", "p.written")
    printed = "p.flow_id" if prints else "a.id"
    # A case holds millions of flows and few of them share a table, moment and amount under two books: those are found by
    # their keys alone, and only then is anything else of them read.
    found = db.q_raw(f"""
            with legs as materialized (
              select f.id,hash(coalesce(l.ledger,f.self_account)) book,f.currency,f.amount,f.payer_account=f.self_account paid,
                     f.trade_time_utc is not null utc,coalesce(f.trade_time_utc,f.trade_time) moment
              from {book} f left join standing_ledger_identities l on l.case_id=f.case_id and l.member=f.self_account
              where f.case_id=? and coalesce(f.self_account,'')<>'' and f.amount<>0 and f.trade_time is not null
                and (f.payer_account=f.self_account)<>coalesce(f.payee_account=f.self_account,false)
            ), slots as materialized (
              select moment,utc,amount,{"currency," if book == "flows" else ""}paid from legs group by all having min(book)<>max(book)
            ), alike as materialized (
              select a.* from legs a semi join slots s on s.moment=a.moment and s.utc=a.utc and s.amount=a.amount and s.paid=a.paid
                {"and s.currency is not distinct from a.currency" if book == "flows" else ""}
              where a.id in (select id from {_standing_flows(case_id)} where case_id=?)
            ), listed as materialized (
              select a.*,r.source_id,r.member_path,r.record_no from import_records r join (
                select a.*,fs.source_id,fs.source_row from flow_sources fs join (
                  select a.*,{written} written,{printed} print from alike a{prints}) a on fs.flow_id=a.print
                join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
                where fs.case_id=?) a on r.source_id=a.source_id and r.record_no=a.source_row
              where r.case_id=? and r.disposition in ('imported','duplicate')
            ), tables as materialized (
              select source_id,member_path,moment,utc,amount,written,paid from listed group by all having min(book)<>max(book)
            ), chosen as materialized (
              select a.id,a.paid,a.utc,a.moment,a.source_id,a.member_path,a.record_no,a.written from listed a semi join tables t
                on t.source_id=a.source_id and t.member_path=a.member_path and t.moment=a.moment and t.utc=a.utc
                and t.amount=a.amount and t.written is not distinct from a.written and t.paid=a.paid
            ), placed as (
              select distinct f.id,f.self_account own,coalesce(l.ledger,f.self_account) book,
                     coalesce(case when contains(r.details_json,'{import_reprints.OWN_NAME}') then
                       trim(json_extract_string(json_extract_string(r.details_json,'$.{table_structure_reading.DETAIL_FIELD}'),
                                                '$.duplicate_support.{import_reprints.OWN_NAME}')) end,trim(coalesce(f.self_name,''))) holder,
                     f.currency,f.amount,f.paid,f.utc,f.moment,f.balance,f.trade_time,
                     coalesce(case when contains(r.details_json,'{import_reprints.OWN_NUMBER}') then
                       trim(json_extract_string(json_extract_string(r.details_json,'$.{table_structure_reading.DETAIL_FIELD}'),
                                                '$.duplicate_support.{import_reprints.OWN_NUMBER}')) end,trim(f.trade_no),'') number,
                     coalesce(case when f.paid then f.payee_account else f.payer_account end,'') other,
                     coalesce(case when f.paid then f.payee_name else f.payer_name end,'') other_name,
                     f.source_id,f.member_path,f.written
              from import_records r join (
                select a.*,f.* exclude (id) from {book} f join chosen a on a.id=f.id where f.case_id=?
              ) f on r.source_id=f.source_id and r.record_no=f.record_no
              left join standing_ledger_identities l on l.case_id=f.case_id and l.member=f.self_account
              where r.case_id=?
            )
            select * from placed window held as (partition by source_id,member_path,moment,utc,amount,written,paid),
              one as (partition by source_id,member_path,moment,utc,amount,written,paid,holder)
            qualify min(book) over one<>max(book) over one or min(holder) over held='' and min(book) over held<>max(book) over held""",
                      [case_id] * 6)
    if not found:
        return set(), set(), {}
    legs = {row["id"]: dict(row) for row in found}
    _filled(case_id, legs.values())
    rows, confirmed = _rows(case_id, sorted(legs)), _confirmed(case_id, legs)
    minutes = time_precision.whole_minutes(case_id, {flow_id: row["trade_time"] for flow_id, row in legs.items()})
    slots, lines_of = defaultdict(dict), defaultdict(dict)
    for place in found:
        # The number as this table writes it, whichever file booked the posting.
        row = legs[flow_id := place["id"]]
        row = {**row, "number": place["number"] or row["number"]}
        if flow_id in confirmed or not rows.get(flow_id) or any(not item["kind"] or item["verified"] for item in rows[flow_id]):
            continue
        # Zeros alone may stand for no number: they prove nothing here, and tell nothing apart.
        number = "" if import_posting_overlap.is_placeholder(row["number"]) or not row["number"].strip("0") else row["number"]
        reading = import_posting_overlap._number_reading(number) if number else None
        # What leading zeros alone tell apart is no conflict: such numbers are looked up together.
        row["reading"], row["digits"] = reading, number.lstrip("0") if number.isdecimal() else reading
        row["left"] = row["balance"] or None
        row["clocked"] = (row["utc"] or row["trade_time"].time() != time.min) and flow_id not in minutes
        slot = place["source_id"], place["member_path"], row["moment"], row["utc"], row["amount"], place["written"], row["paid"]
        held = slots[slot]
        if flow_id not in lines_of[slot] or row["number"] < lines_of[slot][flow_id]["number"]:
            lines_of[slot][flow_id] = row
        # The holder as this table writes it, whichever file booked the posting.
        held[flow_id] = max(held.get(flow_id, ""), place["holder"])
    if not slots:
        return set(), set(), {}
    order = {flow_id: (_stable(rows[flow_id]), flow_id) for flow_id in set().union(*slots.values())}
    owns = sorted({row["own"] for row in legs.values()})
    # A balance that never moves proves no posting, zero or not.
    still = {row["own"] for row in db.q_raw("""select self_account own from ledger_book_flows where case_id=?
        and self_account in (select unnest(?::varchar[])) group by self_account
        having count(balance)>1 and min(balance)=max(balance)""", [case_id, owns])}
    # What is a transaction number shows in the whole list of its own number.
    listed_numbers = defaultdict(list)
    for row in db.q_raw("""select distinct self_account own,trade_time stands,self_account=payer_account paid,trim(trade_no) number from ledger_book_flows where case_id=?
            and self_account in (select unnest(?::varchar[])) and coalesce(trim(trade_no),'')<>'' and trade_time is not null""", [case_id, owns]):
        listed_numbers[row["own"]].append((row["stands"], row["paid"], row["number"]))
    issued = {own: account_identity.issued_numbers(entries) for own, entries in listed_numbers.items()}
    for lines in lines_of.values():
        for row in lines.values():
            if row["own"] in still:
                row["left"] = None
    slots = sorted(((flows, lines_of[slot]) for slot, flows in slots.items()), key=lambda entry: sorted(map(order.get, entry[0])))
    joined, parties = _Classes(), {}
    beside = account_identity.batches(case_id, {number for lines in lines_of.values() for row in lines.values()
                                                if (number := row["number"].strip()) in issued.get(row["own"], ())})

    def posting_number(row, lines):
        """Whether the row's number is one the bank issued, and names no batch in the case."""
        number = row["number"].strip()
        return number in issued.get(row["own"], ()) and not (number in beside and account_identity.names_batch(
            beside[number], {line["own"] for line in lines.values() if line["number"].strip() == number and line["left"] == row["left"]},
            {(not row["paid"], row["amount"], row["balance"], row["moment"].date())}))

    def party(one, other):
        key = one["other"], one["other_name"], other["other"], other["other_name"]
        if key not in parties:
            parties[key] = account_identity.same_party(key[:2], key[2:])
        return parties[key]

    for flows, lines in slots:
        sure = defaultdict(lambda: defaultdict(list))
        for flow_id in sorted(flows, key=order.get):
            row = lines[flow_id]
            if flows[flow_id] and row["clocked"] and row["reading"] and posting_number(row, lines) and row["left"] is not None:
                sure[flows[flow_id], row["reading"], row["left"]][row["book"]].append(flow_id)
        of_one = []
        for books in sure.values():
            # The rows of one counterparty: those of another are other postings.
            parts = []
            for number, listed in books.items() if len(books) > 1 else ():
                for flow_id in listed:
                    part = next((part for part in parts if all(
                        party(lines[flow_id], lines[one]) == "same" for held in part.values() for one in held)), None)
                    if part is None:
                        parts.append(part := defaultdict(list))
                    part[number].append(flow_id)
            of_one += parts
        for books in of_one:
            # A number that states the posting twice states two: each of its rows meets one of every other number.
            for turn in range(max(map(len, books.values())) if len(books) > 1 else 0):
                first, *others = [listed[turn] for listed in books.values() if len(listed) > turn]
                for other in others:
                    members = {*joined.members(first), *joined.members(other)}
                    if len({legs[flow_id]["own"] for flow_id in members}) == len(members):
                        joined.union(first, other)
    group_of = {flow_id: set(joined.members(flow_id)) for flow_id in order}
    partial = set()

    def near(flows, lines, one, other):
        """Whether two rows may be one posting all the same."""
        left, right = lines[one], lines[other]
        if party(left, right) == "apart":
            return False
        if left["digits"] and right["digits"] and left["digits"] != right["digits"] or (
                None not in (left["left"], right["left"]) and left["left"] != right["left"]):
            return False
        # Without the holder on both, or beside another counterparty, a number or a balance has to be one.
        if not (left["digits"] and left["digits"] == right["digits"] or left["left"] is not None and left["left"] == right["left"]) and not (
                flows[one] and flows[one] == flows[other] and (not left["other"] or not right["other"] or left["other"] == right["other"])):
            return False
        return (any(row["number"] and not row["number"].strip("0") for row in (left, right))
                or left["reading"] is not None and left["reading"] == right["reading"]
                or not _numbers_differ(rows[one], rows[other]))

    anything = object()
    for flows, lines in slots:
        # Each payment left takes its place beside one it may be, one row of a number to each.
        payments, places, seen = [], defaultdict(list), set()
        for flow_id in sorted(flows, key=lambda flow_id: (
                lines[flow_id]["reading"] is None, lines[flow_id]["left"] is None, not flows[flow_id],
                any(item["issued"] for item in rows[flow_id]), order[flow_id])):
            if flow_id in seen:
                continue
            members = group_of[flow_id] & flows.keys()
            seen |= members
            books = {lines[member]["book"] for member in members}
            holder, digits, left, other = (value or None for value in (
                flows[flow_id], lines[flow_id]["digits"], lines[flow_id]["left"], lines[flow_id]["other"]))
            # Looked up by what is written alike or not at all, so that a batch of thousands stays a look-up each: by the
            # number, by the balance, and where neither is one by the counterparty.
            either = lambda value: (anything,) if value is None else (value, None)
            wanted = [*(product(either(holder), [digits], either(left), [anything]) if digits else ()),
                      *(product(either(holder), either(digits), [left], [anything]) if left is not None else ()),
                      *(product([holder], either(digits), either(left), either(other)) if holder else ())]
            met, tries = None, 0
            for at, peer in (place for key in wanted for place in places.get(key, ())):
                if tries >= GROUP_LIMIT:
                    break
                if payments[at].isdisjoint(books):
                    # Every row tried so far is told apart by another number the bank issued.
                    tries += 1
                    if near(flows, lines, flow_id, peer):
                        met = at, peer
                        break
            if met:
                payments[met[0]] |= books
                partial.add((min(flow_id, met[1]), max(flow_id, met[1])))
            else:
                payments.append(books)
            for key in product(*((value, anything) for value in (holder, digits, left, other))):
                places[key].append((met[0] if met else len(payments) - 1, flow_id))
    groups = [{legs[flow_id]["own"]: flow_id for flow_id in members}
              for members in sorted(joined.sets.values(), key=min) if len(members) > 1]
    twice = _moved_in_both(case_id, groups, {flow_id for pair in partial for flow_id in pair}) if groups else set()
    full = set()
    verdicts = {(row["left_key"], row["right_key"]): row["verdict"] for row in db.q_raw(
        "select left_key,right_key,verdict from standing_ledger_identity_pairs where case_id=?", [case_id])} if groups else {}

    as_one = account_identity.written_as_one(case_id, sorted({legs[flow_id]["own"] for group in groups for flow_id in group.values()})) if groups else set()

    def open_pair(one, other):
        """Whether the two accounts are not proved to be one book, nor written as one: five equal facts alone prove nothing."""
        pair = tuple(sorted((legs[one]["own"], legs[other]["own"])))
        return (verdict := verdicts.get(pair)) not in ("same", account_identity.ONCE) and (
            frozenset(pair) not in as_one or account_identity.speaks_against(verdict))

    for index, group in enumerate(groups):
        first, *others = sorted(group.values(), key=order.get)
        for other in others:
            (partial if index in twice or any(open_pair(one, other) for one in group.values() if one != other) else full).add((min(first, other), max(first, other)))
    # Two accounts whose book this table prints twice (``account_identity.ONCE``): such a row is one already.
    legs = {row["flow_id"]: row["leg"] for row in db.q_raw(
        "select flow_id,leg from standing_ledger_leg_folds where case_id=? and held is null", [case_id])} if partial else {}
    once = {pair for pair in partial if pair[0] in legs and legs[pair[0]] == legs.get(pair[1])}
    return full, partial - full - once, rows


def _numbers_differ(left_rows, right_rows, counted=False):
    """Whether two flows' rows both write a number and write it otherwise. ``counted``: the transaction number of one of
    them is a counter's or a short one and says nothing (``_BankNumbers``), nor does another column's short number."""
    if counted:
        from .account_identity import ISSUED_DIGITS

        def told(row):
            return {name: reading for name, reading in (row["issued"] or {}).items() if name != TRADE_KEY and sum(
                len(text.lstrip("0")) for kind, text in reading if kind == "9") >= ISSUED_DIGITS}
        return any(vector_relation({name: left[name] for name in left.keys() & right.keys()},
                                   {name: right[name] for name in left.keys() & right.keys()}) == "distinct"
                   for left in map(told, left_rows) for right in map(told, right_rows))
    return any(left.get("trade") and right.get("trade") and left["trade"] != right["trade"] and not _padded(left["trade"], right["trade"])
               or None not in (left["issued"], right["issued"]) and vector_relation(_vector(left), _vector(right)) == "distinct"
               for left in left_rows for right in right_rows)


def _files(rows, flow_ids):
    """The files whose rows state these flows; the sheets of one workbook are one."""
    return {_workbook(row) or row["member_sha256"] for flow_id in flow_ids for row in rows[flow_id]}


def _once_each(rows):
    """``rows`` with each line of a file under one flow: a file uploaded again may support the other flow its line
    agrees with, which makes the line no second payment. It stays with the flow that nothing else states."""
    line = lambda row: (row["member_sha256"], row["source_row"])
    alone = defaultdict(set)
    for flow_id, stated in rows.items():
        if len(lines := {line(row) for row in stated}) == 1:
            alone[lines.pop()].add(flow_id)
    return {flow_id: stated if len({line(row) for row in stated}) == 1 else
            [row for row in stated if line(row) not in alone] or stated for flow_id, stated in rows.items()}


class _Lineup:
    """Rows of one place in a fixed order, asked for the first that fits another row, without trying each.

    What decides is written in a row's ``trait`` (what it states and what it was joined with), so rows of one trait
    are answered by one of them. ``marks``: ``{name: values}``, of which two rows that fit share one of each name or
    one of the two states none, so only such traits are looked at. A row's trait changes as rows are joined and only
    ever fits less: it is read again when its turn comes. ``asks``: ``[(name, values)]`` to look a row up by.
    ``spent``: it looked ``LOOK_LIMIT`` times and answers no more."""

    def __init__(self, trait, marks, fits, asks=None):
        self.trait, self.marks, self.fits, self.asks = trait, marks, fits, asks or (lambda row: marks(row).items())
        # ``log``: the traits in the order rows came; ``asked``: by the asking trait, the rows next in line, which
        # row of each trait is there, how much of the log they cover and how many traits were near.
        self.queues, self.index, self.log, self.asked = {}, defaultdict(lambda: defaultdict(dict)), [], {}
        self.kept, self.answers, self.looks, self.spent, self.head, self.turns = 0, {}, 0, False, None, count()

    def add(self, place, row):
        trait, self.head = self.trait(row), self.head or row
        if trait not in self.queues:
            self.queues[trait] = []
            for name, values in self.marks(row).items():
                for value in values or (None,):
                    self.index[name][value][trait] = None
        heapq.heappush(self.queues[trait], (place, row["id"], row))
        self.log.append(trait)

    def _look(self, times):
        self.looks += times
        self.spent = self.looks > LOOK_LIMIT

    def _near(self, row):
        """The traits that may fit."""
        found = min(([self.index[name][value] for value in (*values, None)] if values else [self.queues]
                     for name, values in self.asks(row)), key=lambda some: sum(map(len, some)))
        return list(dict.fromkeys(chain.from_iterable(found)))

    def _head(self, trait):
        """The first row that still has the trait."""
        queue = self.queues[trait]
        while queue and self.trait(queue[0][2]) != trait:
            place, _, moved = heapq.heappop(queue)
            self.add(place, moved)
        return queue[0] if queue else None

    def _fit(self, mine, trait, row, other):
        if (mine, trait) not in self.answers:
            self._look(20)  # reading two rows takes about as long as so many answers read again
            self.answers[mine, trait] = self.fits(row, other)
        return self.answers[mine, trait]

    def first(self, row):
        """``(place, row)`` of the first that fits, or None."""
        if self.spent:
            return None
        mine = self.trait(row)
        line, listed, seen, size = self.asked.get(mine) or ([], {}, 0, -1)
        if len(self.log) - seen > size:
            line, listed, seen, look = [], {}, len(self.log), self._near(row)
            size = len(look)
        else:
            look = []
        while not self.spent:
            look += self.log[seen:]
            seen = len(self.log)
            self._look(len(look) + 1)
            for trait in look:
                # Whether the row still has the trait is read when its turn comes.
                queue = self.queues[trait]
                if queue and listed.get(trait) != (place := queue[0][:2]) and self.answers.get((mine, trait), True):
                    listed[trait] = place
                    heapq.heappush(line, (*place, next(self.turns), trait))
            look = []
            if len(self.log) > seen:
                continue
            if not line:
                break
            trait = line[0][3]
            head = self._head(trait)
            if not head or head[:2] != line[0][:2]:
                heapq.heappop(line)
                look = [trait]
            elif self._fit(mine, trait, row, head[2]):
                break
            else:
                heapq.heappop(line)
        # Kept from the second time on, up to a size: most rows that state a number of their own ask once.
        if self.asked.get(mine) is None and mine in self.asked:
            self.kept += len(line)
        self.asked[mine] = (line, listed, seen, size) if mine in self.asked and self.kept <= KEPT_LIMIT else None
        return None if self.spent or not line else (head[0], head[2])

    def fitting(self, row):
        """One row of each trait that fits; asked before any is joined."""
        mine, near = self.trait(row), () if self.spent else self._near(row)
        self._look(len(near))
        for trait in near:
            if not self.spent and self._fit(mine, trait, row, self.queues[trait][0][2]):
                yield self.queues[trait][0][2]

    def drop(self, row):
        """Take out the row ``first`` gave."""
        heapq.heappop(self.queues[self.trait(row)])


def _two_ended(case_id):
    """``(full, partial, rows, repeats)``: a payment a table of payers and payees states, and the row of either
    one's own book.

    A table without an own account leaves a column out, which contradicts nothing (coordinator rulings of
    2026-12-24): where both write both ends whole and alike, the time as written, amount and currency too, and no
    number, balance or transaction number both write differs, its row is the one the book holds. Rows alike in all
    of it are matched by their count, each file's with the book, and what either states more often is another payment.
    The payer's book is asked first: which of its rows the payee's book holds as well is ``mirror_pairs``' to say.
    Two such tables of one case are matched with one another as well. Where one of the two writes the day alone, the transaction number has to be one. ``partial``: that number is
    lacking, or an end is blank or masked in one of the two, and nothing else speaks against it: both count, and are asked.
    ``repeats``: the flows of the tables.
    """
    from . import account_keys, counterparty
    if not db.q_raw("""select 1 from flows where case_id=? and coalesce(self_account,'')=''
            and (coalesce(payer_account,'')<>'' or coalesce(payee_account,'')<>'') limit 1""", [case_id]):
        return set(), set(), {}, set()
    found = db.q_raw(f"""
            with legs as materialized (
              -- A number written in groups is that number.
              select f.id,coalesce(os.account,f.self_account,'') own,coalesce(ps.account,f.payer_account,'') payer,coalesce(es.account,f.payee_account,'') payee,
                     f.payer_name,f.payee_name,f.summary,f.amount,f.currency,f.balance,coalesce(trim(f.trade_no),'') number,f.trade_time,f.trade_time_utc
              from {_book(case_id)} f
              left join account_spellings os on os.case_id=f.case_id and os.raw=f.self_account
              left join account_spellings ps on ps.case_id=f.case_id and ps.raw=f.payer_account
              left join account_spellings es on es.case_id=f.case_id and es.raw=f.payee_account
              where f.case_id=? and f.trade_time is not null and f.amount<>0
                and coalesce(f.payer_account,'')<>coalesce(f.payee_account,'')
                and f.id in (select id from {_standing_flows(case_id)} where case_id=?)
            )
            select l.*,dense_rank() over (order by amount,currency,trade_time::date) moment,
                   trade_time_utc is null and trade_time=date_trunc('day',trade_time) undated from legs l
            where own in ('',payer,payee)
            window same as (partition by amount,currency,trade_time::date)
            qualify bool_or(own='') over same and count(*) over same>1""", [case_id, case_id])
    if not found:
        return set(), set(), {}, set()
    _filled(case_id, found)
    whole = {number: account_keys.whole_number(number) for row in found for number in (row["payer"], row["payee"])}
    moments = defaultdict(lambda: ([], []))
    for row in found:
        moments[row["moment"]][bool(row["own"])].append(row)

    def one_end(one, other, side):
        """Whether two rows may name one party, one of the two in part or not at all."""
        left, right = one[side], other[side]
        if whole[left] and whole[right]:
            return left == right
        names = one[side + "_name"], other[side + "_name"]
        if all(counterparty.given(name, name=True) for name in names) and names[0].strip() != names[1].strip():
            return False
        for part, full in ((left, right), (right, left)):
            if whole[full] and (shown := account_keys.partial_number(part)) and not shown[2](full):
                return False
        return True

    clock = lambda row: (row["trade_time"], row["trade_time_utc"])
    # Only rows that may be one another's are read: a batch pays many accounts one amount at one moment.
    # ``met``: a row of a table, the rows alike at its time (it among them), those an end or a time leaves open, and
    # those alike of which one writes the day alone. Rows alike share one list: a file may state thousands.
    met = []
    for listed, booked in moments.values():
        ends, at = defaultdict(list), defaultdict(list)
        for row in (*booked, *listed):
            row["whole"] = whole[row["payer"]] and whole[row["payee"]]
            at[clock(row), row["whole"]].append(row)
            if row["whole"]:
                ends[row["payer"], row["payee"]].append(row)
        clocked, timed = defaultdict(list), defaultdict(list)
        for ending, alike_rows in ends.items():
            for row in alike_rows:
                clocked[ending, clock(row)].append(row)
                timed[ending, row["undated"]].append(row)
        everyone = [*booked, *listed]
        days = [row for row in everyone if row["undated"]]
        partly, partly_days = ([row for row in some if not row["whole"]] for some in (everyone, days))
        for turn, row in enumerate(listed):
            ending = row["payer"], row["payee"]
            alike, crossing = (clocked[ending, clock(row)], timed[ending, not row["undated"]]) if row["whole"] else ((), ())
            # An end that is blank or masked in one of the two, and a time that only one of them writes.
            open_to = [partly if row["whole"] else everyone] if row["undated"] else [
                at[clock(row), False], () if row["whole"] else at[clock(row), True], partly_days if row["whole"] else days]
            many = sum(map(len, open_to))
            if many * len(listed) > OPEN_PAIR_LIMIT:
                # So many of one amount: each is compared with some of the others, those of its own turn first.
                turn, some = turn % many, min(many, max(1, OPEN_PAIR_LIMIT // len(listed)))
                before = [sum(map(len, open_to[:place])) for place in range(len(open_to))]
                open_to = [[open_to[place := bisect_right(before, number) - 1][number - before[place]]
                            for number in ((turn + step) % many for step in range(some))]]
            near = [other for other in chain.from_iterable(open_to) if other is not row
                    and one_end(row, other, "payer") and one_end(row, other, "payee")
                    and (not other["own"] or other["own"] in ending)]
            if len(alike) > 1 or near or crossing:
                met.append((row, alike, near, crossing))
    shared = {id(some): some for _, alike, _, crossing in met for some in (alike, crossing)}
    facts = {flow["id"]: flow for some in (*shared.values(), *([row, *near] for row, _, near, _ in met)) for flow in some}
    flows = sorted(facts)
    if not flows:
        return set(), set(), {}, set()
    read, confirmed = _rows(case_id, flows), _confirmed(case_id, flows)
    rows = _once_each(read)
    reading, blank = import_posting_overlap._number_reading, import_posting_overlap.is_placeholder

    checks, incomplete = defaultdict(set), set()
    for fid, records in read.items():
        for record in records:
            fields = import_posting_overlap.instruction_fields(record.get("instruction_fields"))
            if fields is None or record.get("missing_instruction"):
                incomplete.add(fid)
            else:
                checks[fid].update(fields)

    def agrees(one, other):
        if import_posting_overlap.instruction_conflict(checks[one["id"]], checks[other["id"]]):
            return False
        return ((one["balance"] is None or other["balance"] is None or one["balance"] == other["balance"])
                and _number_text(one["number"], other["number"]) != "distinct"
                and not any(None not in (left["issued"], right["issued"])
                            and vector_relation(left["issued"], right["issued"]) == "distinct"
                            for left in rows[one["id"]] for right in rows[other["id"]]))

    def proved(one, other):
        """Whether no number both write is one that may be read as either (``possible``): that is the user's to say."""
        # A role the former reader dropped is not an empty cell. Keep this
        # pair open until a complete re-read, including in a restored case.
        if (one["id"] in incomplete or other["id"] in incomplete
                or import_posting_overlap.instruction_unknown(checks[one["id"]], checks[other["id"]])):
            return False
        return not any(vector_relation({name: left["issued"][name] for name in left["issued"].keys() & right["issued"].keys()},
                                       {name: right["issued"][name] for name in left["issued"].keys() & right["issued"].keys()}) != "same"
                       for left in rows[one["id"]] for right in rows[other["id"]] if None not in (left["issued"], right["issued"]))

    def stated(row):
        # The rows that write a number or a balance are placed first, in an order no import decides.
        return not row["number"], row["balance"] is None, _stable(rows[row["id"]]), row["id"]

    def pair(one, other):
        return min(one["id"], other["id"]), max(one["id"], other["id"])

    usable = {flow_id for flow_id in flows if flow_id not in confirmed and rows.get(flow_id)
              and all(row["kind"] and not row["verified"] for row in rows[flow_id])}
    # Each class is one payment: never two rows of one file, nor what any two of them write otherwise.
    joined, booked_in = _Classes(), set()

    def one(row, other, test=proved):
        left, right = (joined.members(flow["id"]) for flow in (row, other))
        return left is not right and _files(rows, left).isdisjoint(_files(rows, right)) and all(
            agrees(facts[first], facts[second]) and test(facts[first], facts[second]) for first in left for second in right)

    def bind(row, other):
        for flow in (row, other):
            if flow["own"]:
                booked_in.add(flow["id"])
        joined.union(row["id"], other["id"])

    def stands(row):
        """Whether a row of a book is this payment already."""
        return not booked_in.isdisjoint(joined.members(row["id"]))

    files = {flow_id: frozenset(_files(rows, [flow_id])) if rows.get(flow_id) else frozenset() for flow_id in flows}
    readings = {number: number and not blank(number) and reading(number) for number in {flow["number"] for flow in facts.values()}}
    numbered = lambda row: readings[row["number"]]
    said = lambda row: frozenset(part.strip() for part in (row["summary"] or "").split("；")) - {""}
    # ``left``: the rows a line too long to be looked through left.
    stating, torn, left = {}, set(), set()

    def states(flow_id):
        """All that ``one`` and ``even`` read of a row."""
        if flow_id not in stating:
            flow = facts[flow_id]
            evidence = flow_id in incomplete, frozenset(checks[flow_id])
            stating[flow_id] = files[flow_id], flow["number"], flow["balance"], evidence, frozenset(
                (None if row["issued"] is None else frozenset(row["issued"].items()), row["unnamed"]) for row in rows[flow_id])
        return stating[flow_id]

    def trait(row):
        members = joined.members(row["id"])
        return (states(row["id"]), row["own"], frozenset(map(states, members)) if len(members) > 1 else None,
                stands(row), row["id"] in torn)

    def marks(row, loose=False):
        """What another row has to state alike, or not at all, to be this one. ``loose``: or to be asked about, where a
        number may be written with other zeros and separators, and two texts that are no usable number are never told apart."""
        members, merged = joined.members(row["id"]), import_posting_overlap._merged
        found = {"balance": {facts[flow_id]["balance"] for flow_id in members} - {None},
                 "number": {merged(number) for flow_id in members if (number := numbered(facts[flow_id]))}}
        for name in columns:
            numbers = {number for flow_id in members for source in rows[flow_id] if (number := (source["issued"] or {}).get(name))}
            found[name] = numbers if not loose else set() if any(number[0][0] == "x" for number in numbers) else set(map(merged, numbers))
        return found

    def worded_marks(row):
        return {**marks(row), "summary": {*said(row), said(row)}}

    def worded_asks(row):
        """A summary that holds all parts of this one is found under its rarest part, one it holds itself under its whole."""
        parts, found = said(row), list(marks(row).items())
        # Of two rows of one number the summary does not matter; a blank one is part of any.
        if numbered(row) or not parts:
            return found
        within = {frozenset(some) for size in range(len(parts) + 1) for some in combinations(parts, size)} if len(parts) < 5 else {*parts, frozenset()}
        return [*found, *(("summary", {part, *within}) for part in parts)]

    columns = sorted({name for found in rows.values() for row in found for name in row["issued"] or ()} - {"number", "balance"}, key=str)
    places = {}
    for row, alike, _, _ in met:
        if row["id"] in usable and row["whole"]:
            places.setdefault(id(alike), []).append(row)
    # One file states each of its rows once: a place only one file writes has nothing to match.
    places = [(everyone, booked) for place, everyone in places.items()
              for booked in [[peer for peer in shared[place] if peer["own"] and peer["id"] in usable]]
              if len(frozenset().union(*(files[row["id"]] for row in (*everyone, *booked)))) > 1]
    for everyone, booked in places:
        everyone, booked = sorted(everyone, key=stated), sorted(booked, key=stated)
        for file in sorted(_files(rows, [row["id"] for row in everyone]), key=str):
            listed, used = [row for row in everyone if file in files[row["id"]]], 0
            for side in ("payer", "payee"):
                held = {flow_id for row in listed for flow_id in joined.members(row["id"])}
                free = _Lineup(trait, marks, one)
                for place, peer in enumerate([peer for peer in booked if peer["own"] == peer[side] and peer["id"] not in held][used:]):
                    free.add(place, peer)
                used += sum(peer["id"] in held for peer in booked if peer["own"] == peer[side])
                for row in listed:
                    if not stands(row) and (found := free.first(row)):
                        free.drop(found[1])
                        used += 1
                        bind(row, found[1])
                if free.spent:
                    left |= {row["id"] for row in listed if not stands(row)}
                    torn |= left
    # A time only one of the two writes needs one transaction number: of the payer's book, the payee's, another table.
    # Two rows whose ends are whole and alike: ``near`` holds none of them.
    told = {}
    for row, _, _, crossing in sorted((item for item in met if item[0]["id"] in usable), key=lambda item: stated(item[0])):
        if stands(row) or not row["whole"] or not numbered(row):
            continue
        if id(crossing) not in told:
            told[id(crossing)] = defaultdict(lambda: _Lineup(trait, marks, one))
            for place, peer in enumerate(sorted((other for other in crossing if other["id"] in usable and numbered(other)), key=lambda other: (
                    not other["own"], other["own"] != other["payer"], stated(other)))):
                told[id(crossing)][numbered(peer)].add(place, peer)
        while (peers := told[id(crossing)].get(numbered(row))) and (found := peers.first(row)):
            bind(row, found[1])
            if found[1]["own"]:
                break
        if peers and peers.spent and not stands(row):
            left.add(row["id"])
    # Tables of one case are exports of one another, matched the same way: by the second, by the number, or where a
    # summary only has the text of one more column.
    # A row that may be one of several payments other files tell apart by number is none of them by rule (``torn``), nor
    # is one that a line too long to be looked through (``_Lineup.spent``) left: it is asked about.
    def two_payments(some, others):
        """Whether a row of ``some`` and one of ``others`` tell each other apart: ``agrees`` and ``proved``, column by column."""
        for name in ("balance", "number", *columns):
            here, there = (set().union(*(values(row, name) for row in side)) for side in (some, others))
            if here and there and len(here | there) > 1:
                return True
        return False

    def values(row, name):
        if name == "balance":
            return {row["balance"]} - {None}
        if name == "number":
            number = numbered(row)
            return {number if [kind for kind, _ in number] != ["9"] else (("9", number[0][1].lstrip("0")),)} if number else set()
        return {found["issued"][name] for found in rows[row["id"]] if found["issued"] and name in found["issued"]}

    for everyone, _ in places:
        kinds, line = {}, _Lineup(trait, marks, one)
        for place, row in enumerate(everyone := sorted(everyone, key=stated)):
            line.add(place, row)
        # Only files that share no row with it, nor with one another, can hold two such payments.
        held = {files[row["id"]] for row in everyone}
        several = {mine: any(one_file.isdisjoint(other_file) for one_file, other_file in combinations(
            [some for some in held if some.isdisjoint(mine)], 2)) for mine in held}
        for row in everyone:
            if not several[files[row["id"]]]:
                continue
            if (mine := trait(row)) not in kinds:
                may = defaultdict(list)
                for other in line.fitting(row):
                    if not stands(other):
                        may[files[other["id"]]].append(other)
                kinds[mine] = line.spent and not stands(row) or any(
                    one_file.isdisjoint(other_file) and two_payments(may[one_file], may[other_file])
                    for one_file, other_file in combinations(may, 2))
            if kinds[mine]:
                torn.add(row["id"])
                left |= {row["id"]} if line.spent else set()

    def by_the_second(row):
        return not row["undated"] and (row["trade_time"].second or row["trade_time"].microsecond)

    def even(row, other):
        """Whether neither table states a number the other lacks, or the balance after both is one."""
        if row["balance"] is not None and row["balance"] == other["balance"]:
            return True
        return (numbered(row) or None) == (numbered(other) or None) and all(
            None not in (left["issued"], right["issued"]) and left["unnamed"] == right["unnamed"]
            and vector_relation(left["issued"], right["issued"]) == "same"
            for left in rows[row["id"]] for right in rows[other["id"]])

    # A number that one of the two tables alone writes proves no one payment, unless one of them lists so many of the
    # other's again, each at a second of its own.
    lists = defaultdict(set)
    for everyone, _ in places:
        held = {files[row["id"]] for row in everyone}
        if len(held) == 1 or not by_the_second(everyone[0]):
            continue
        wanted = {frozenset(two) for some, others in combinations(held, 2) if some.isdisjoint(others) for two in product(some, others)}
        line, kinds = _Lineup(trait, marks, one), {}
        for place, row in enumerate(everyone := sorted(everyone, key=stated)):
            kinds.setdefault(trait(row), row)
            line.add(place, row)
        for row in kinds.values():
            for other in line.fitting(row) if wanted else ():
                for two in map(frozenset, product(files[row["id"]], files[other["id"]])):
                    lists[two].add(clock(row))
                    wanted.discard(two)
                if not wanted:
                    break

    def again(row, other):
        return even(row, other) or any(len(lists[frozenset(two)]) >= posting_prints.SECONDS_SHOWN
                                       for two in product(files[row["id"]], files[other["id"]]))

    def exported(row, other):
        return other["id"] not in torn and (by_the_second(row) or numbered(row) and numbered(row) == numbered(other)
                                            or said(row) <= said(other) or said(other) <= said(row)) and one(row, other) and again(row, other)

    def worded(row):
        return trait(row), said(row)

    for everyone, _ in places:
        before = _Lineup(trait, marks, exported) if by_the_second(everyone[0]) else _Lineup(worded, worded_marks, exported, worded_asks)
        for turn, row in enumerate(sorted(everyone, key=stated)):
            while row["id"] not in torn and (found := before.first(row)):
                bind(row, found[1])
            before.add(turn, row)
            if before.spent:
                torn.add(row["id"])
                left.add(row["id"])

    def open_at_one_time(row, other):
        return (not torn.isdisjoint((row["id"], other["id"])) or not proved(row, other)
                or not other["own"] and not again(row, other)) and open_at_all(row, other)

    def partial_marks(row):
        return marks(row, loose=True)

    def open_at_all(row, other):
        return (other["own"] or not stands(other)) and one(row, other, lambda *_: True)

    # Of a crowd each row is asked about with one of each other file and book: the one asked about least so far.
    partial, crowds = set(), {}
    for row, alike, near, crossing in sorted((item for item in met if item[0]["id"] in usable), key=lambda item: stated(item[0])):
        if stands(row):
            continue
        for some, still_open in ((near, open_at_all), (crossing, open_at_all), (alike, open_at_one_time)):
            if some is near or len(some) <= CROWD_LIMIT:
                partial |= {pair(row, other) for other in some if other is not row and other["id"] in usable and still_open(row, other)}
                continue
            if id(some) not in crowds:
                crowds[id(some)] = defaultdict(lambda fits=still_open: _Lineup(trait, partial_marks, fits))
                for place, other in enumerate(sorted((other for other in some if other["id"] in usable), key=stated)):
                    crowds[id(some)][tuple(sorted(files[other["id"]], key=str)), other["own"]].add(place, other)
            lines = crowds[id(some)]
            for held, line in sorted(lines.items(), key=lambda item: str(item[0])):
                # A file that states this payment already has no other row for it.
                if not _files(rows, joined.members(row["id"])).isdisjoint(held[0]):
                    continue
                if found := line.first(row):
                    line.drop(found[1])
                    line.add(found[0] + len(some), found[1])
                    partial.add(pair(row, found[1]))
                elif line.spent:
                    partial.add(pair(row, line.head))
    # A row left without an answer whose one partner is another's by now is asked about as well.
    asked, beside = {flow_id for two in partial for flow_id in two}, {}
    for row, alike, _, crossing in met:
        if row["id"] in left and row["id"] not in asked and not stands(row):
            place = id(crossing), id(alike), frozenset(_files(rows, joined.members(row["id"])))
            if place not in beside:
                beside[place] = heapq.nsmallest(CROWD_LIMIT, (other for other in chain(crossing, alike) if other["id"] in usable
                                                              and files[other["id"]].isdisjoint(place[2])), key=stated)
            if others := beside[place]:
                partial.add(pair(row, min(others, key=lambda other: (not agrees(row, other), stated(other)))))
    full = {pair(facts[members[0]], facts[flow_id]) for members in joined.sets.values() for flow_id in members[1:]}
    return full, partial, read, {row["id"] for row, _, _, _ in met}


def _shared_numbers(case_id):
    """``(pairs, rows)``: flows of equal facts whose differing transaction numbers prove no second payment.

    The import marks such a row (``import_posting_overlap.NUMBER_QUESTION``): its number, or the registered row's,
    stands beside other payments too, or is a voucher's, and no balance says more. Both count, a pending pair.
    Two flows one file states apart are two payments (ruling D3), whatever their numbers."""
    marked = db.q_raw("""
            select distinct fs.flow_id,json_extract_string(r.details_json,?) said from import_records r
            join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            where r.case_id=? and r.disposition in ('imported','duplicate') and contains(r.details_json,?)""",
                      [f"$.{import_posting_overlap.NUMBER_QUESTION}", case_id, f'"{import_posting_overlap.NUMBER_QUESTION}"'])
    asked = {(row["flow_id"], item[0], int(item[1]), item[2]) for row in marked for said in (row["said"] or "").split()
             for item in (said.split(":"),) if len(item) == 3 and item[1].isascii() and item[1].isdigit() and len(item[1]) < 10}
    if not asked:
        return set(), {}
    book = _book(case_id)
    found = db.q_raw(f"""
            with asked as materialized (select unnest(?::bigint[]) id,unnest(?::varchar[]) sha,unnest(?::bigint[]) source_row,
                unnest(?::varchar[]) number),
            named as (select distinct k.id as asked,k.sha,k.source_row,k.number,fs.flow_id from asked k
                join import_members m on m.case_id=? and m.sha256=k.sha
                join import_records r on r.case_id=m.case_id and r.source_id=m.source_id and r.member_path=m.member_path
                  and r.source_row=k.source_row
                join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
                join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active),
            -- A named row whose material was withdrawn: another file may still state its flow, found by its facts and number.
            placed as (select asked,flow_id,number from named
                union select k.id,f.id,k.number from asked k join {book} a on a.case_id=? and a.id=k.id
                join {book} f on f.case_id=a.case_id and f.amount=a.amount and f.currency=a.currency
                  and coalesce(f.trade_time_utc,f.trade_time)=coalesce(a.trade_time_utc,a.trade_time)
                  and left(sha256(coalesce(f.trade_no,'')),12)=k.number
                  and (coalesce(f.self_account,'')='' or coalesce(a.self_account,'')='' or f.self_account=a.self_account)
                where not exists (select 1 from named n where n.asked=k.id and n.sha=k.sha and n.source_row=k.source_row))
            select a.id as asked,f.id,p.number from placed p join {book} a on a.case_id=? and a.id=p.asked
            join {book} f on f.case_id=a.case_id and f.id=p.flow_id and f.id<>a.id
              and f.amount=a.amount and f.currency=a.currency
              and (f.trade_time_utc is not null)=(a.trade_time_utc is not null)
              and coalesce(f.trade_time_utc,f.trade_time)=coalesce(a.trade_time_utc,a.trade_time)
              and (coalesce(f.payer_account,'')=coalesce(a.payer_account,'') and coalesce(f.payee_account,'')=coalesce(a.payee_account,'')
                or p.number='{import_posting_overlap.SAME_FILE}' and f.self_account=a.self_account and a.self_account<>''
                  and (a.payer_account=a.self_account and f.payer_account=a.self_account and '' in (coalesce(a.payee_account,''),coalesce(f.payee_account,''))
                    or a.payee_account=a.self_account and f.payee_account=a.self_account and '' in (coalesce(a.payer_account,''),coalesce(f.payer_account,''))))
            where f.id in (select id from {_standing_flows(case_id)} where case_id=?)
              and a.id in (select id from {_standing_flows(case_id)} where case_id=?)""",
                    [*map(list, zip(*sorted(asked))), case_id, case_id, case_id, case_id, case_id])
    pairs = {(min(row["asked"], row["id"]), max(row["asked"], row["id"])) for row in found}
    rows = _rows(case_id, {flow_id for pair in pairs for flow_id in pair}) if pairs else {}
    files = {flow_id: {row["member_sha256"] for row in listed} for flow_id, listed in rows.items()}
    confirmed = _confirmed(case_id, list(rows))
    # But for the rows of one account on two cards, and those printed again under a repeated header: the file itself leaves
    # open whether they are one.
    printed = {(row["asked"], row["id"]) for row in found if row["number"] == import_posting_overlap.SAME_FILE
               or row["number"].startswith(import_posting_overlap.SAME_PAGE)}
    printed |= {(right, left) for left, right in printed}
    pairs = {(left, right) for left, right in pairs if left in files and right in files
             and ((left, right) in printed or not files[left] & files[right]) and not {left, right} & set(confirmed)}
    return pairs, {flow_id: rows[flow_id] for pair in pairs for flow_id in pair}


def _zeros_alone(case_id, flow_ids):
    """Those of the flows whose balance of zero states nothing: no table that writes one of them so writes its account
    another balance than zero. A row that joined a payment another table booked tells what it writes itself."""
    if not flow_ids:
        return set()
    from .services import import_reprints
    writes = import_reprints.sql_written_balance("r", "f.balance")
    return {row["flow_id"] for row in db.q_raw(f"""
            with listed as materialized (
              select distinct fs.flow_id,fs.source_id,r.member_path,f.self_account own from flow_sources fs
              join (select id,self_account,balance from {_book(case_id)} where case_id=? and id in (select unnest(?::bigint[]))) f on f.id=fs.flow_id
              join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
              join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
              where fs.case_id=? and {writes}=0
            ), moving as (
              select distinct r.source_id,r.member_path,f.self_account own from import_records r
              join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
              join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
              where r.case_id=? and r.source_id in (select source_id from listed) and f.self_account in (select own from listed)
                and {writes}<>0
            )
            select flow_id from listed l left join moving m using (source_id,member_path,own)
            group by flow_id having count(m.own)=0""", [case_id, sorted(flow_ids), case_id, case_id])}


def _vouched(case_id, flow_ids):
    """Those of the flows whose number every row of theirs reads from a voucher column, for want of a transaction number."""
    if not flow_ids:
        return set()
    found = defaultdict(list)
    for row in _stored(case_id, flow_ids, ("$.source_field_evidence",)):
        [cells] = row["texts"]
        read = {table_import._norm(cell.get("column") or "") for cell in json.loads(cells or "[]")
                if cell.get("field") == "trade_no" and import_posting_overlap.stated_trade_no({"trade_no": cell.get("raw")})}
        found[row["flow_id"]].append(bool(read) and read <= import_posting_overlap._VOUCHER_HEADINGS)
    return {flow_id for flow_id, told in found.items() if all(told)}


def _named_whole(row):
    """A row's counterparty without a masked number, one of zeros or one cut short: such a one names nobody."""
    return row if evidence_resolution._whole_number(row["account"]) else {**row, "account": ""}


def _party(account, name):
    """A counterparty as ``posting_prints.named_apart`` reads it: a cell that only stands for none (an exported null) names nobody."""
    return {"account": account if counterparty.given(account) else "", "name": name if counterparty.given(name, name=True) else ""}


def _named_two(here, there):
    """Whether two flows name two counterparties (what each of their rows writes, ``import_reprints.stating``). A row that names nobody,
    or masks the name, joins either and speaks neither for nor against it (ruling of 2026-12-30)."""
    return any(posting_prints.named_apart(_party(left["account"], left["name"]), _party(right["account"], right["name"])) for left in here for right in there)


def _two_named(case_id, found, rows, files, single, asked, timed):
    """Those of the pairs ``found`` (two files, one own account, moment, amount and side, two counterparties, nothing else against
    one payment) that are asked (rulings of 2026-12-29). One file may name the payment company and the other the shop.

    A moving balance that is one after both is asked in any case: the account can be left with it twice only where the bank prints the
    last balance of the moment beside each, and then either file lists both. So is a second that both write. A day or a minute alone
    is asked where the two files agree in ``ALIKE_SHARE`` of the rows of the days both cover. No pair is asked whose own amount came back
    between the two in the order both files list them, nor is a row that has its own print in the other file, or a question beside one.
    Without that balance a print of the same counterparty some seconds away in the other file goes before (``near_times``).
    """
    from . import near_times
    from .services import import_reprints
    if not found:
        return []
    found = {pair: both for pair, both in found.items() if pair not in single and pair not in asked}
    still = import_reprints.unmoved(case_id, {one["own"] for one, _ in found.values()}) if found else ()
    met = defaultdict(set)
    for pair in chain(single, asked):
        for flow_id, other in (pair, pair[::-1]):
            met[flow_id] |= files[other]
    returned, chosen, weak = _returned_between(case_id, found, rows), [], []
    told = {pair: 0 if one["balance"] and one["balance"] == other["balance"] and one["own"] not in still else 1 if timed.issuperset(pair) else 2
            for pair, (one, other) in found.items()}
    beside = defaultdict(set)
    if any(told[pair] for pair in found.keys() - returned):
        near, near_rows = near_times.own_prints(case_id)
        for left, right in near:
            beside[left] |= _files(near_rows, [right])
            beside[right] |= _files(near_rows, [left])
    for pair in sorted(found.keys() - returned, key=lambda pair: (told[pair], sorted((_stable(rows[flow_id]), flow_id) for flow_id in pair))):
        if all(met[flow_id].isdisjoint(files[other]) and not (told[pair] and beside[flow_id] & files[other]) for flow_id, other in (pair, pair[::-1])):
            (chosen if told[pair] < 2 else weak).append(pair)
            for flow_id, other in (pair, pair[::-1]):
                met[flow_id] |= files[other]
    if not weak:
        return chosen
    places = lambda flow_id: {(row["source_id"], row["member_path"], flows[flow_id]["own"]) for row in rows[flow_id]}
    flows = {row["id"]: row for both in found.values() for row in both}
    couples = {pair: {frozenset((one, other)) for one in places(pair[0]) for other in places(pair[1])} for pair in (*chosen, *weak)}
    beside, wanted = Counter(couple for those in couples.values() for couple in those), {couple for pair in weak for couple in couples[pair]}
    agree = {couple for couple, (ours, theirs, common) in _common_rows(case_id, wanted).items()
             if common + beside[couple] >= ALIKE_SHARE * max(ours, theirs)}
    return [*chosen, *(pair for pair in weak if not agree.isdisjoint(couples[pair]))]


def _common_rows(case_id, couples):
    """``{couple: (rows of one list, rows of the other, rows both list)}`` in the days both cover. A list: ``(source, member, own account)``."""
    lists = {place: turn for turn, place in enumerate(sorted({place for couple in couples for place in couple}))}
    if not lists:
        return {}
    turns = [(couple, *sorted(lists[place] for place in couple)) for couple in couples if len(couple) == 2]
    return {turns[row["k"]][0]: (row["ours"], row["theirs"], row["common"]) for row in db.q_raw("""
        with l as (select unnest(?::integer[]) n,unnest(?::varchar[]) source_id,unnest(?::varchar[]) member_path,unnest(?::varchar[]) own),
        c as (select unnest(?::integer[]) k,unnest(?::integer[]) a,unnest(?::integer[]) b),
        listed as materialized (
          select distinct l.n,f.id,f.trade_time::date as day from l join flow_sources fs on fs.case_id=? and fs.source_id=l.source_id
          join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row and r.member_path=l.member_path
          join ledger_book_flows f on f.case_id=fs.case_id and f.id=fs.flow_id and f.self_account=l.own where f.trade_time is not null
        ), span as (select n,min(day) low,max(day) high from listed group by n),
        both_cover as (select c.*,greatest(x.low,y.low) low,least(x.high,y.high) high from c join span x on x.n=c.a join span y on y.n=c.b),
        sides as (select k,a n,true ours,low,high from both_cover union all select k,b,false,low,high from both_cover)
        select s.k,count(*) filter (s.ours) ours,count(*) filter (not s.ours) theirs,count(*)-count(distinct t.id) common
        from sides s join listed t on t.n=s.n and t.day between s.low and s.high group by s.k""",
        [list(lists.values()), *map(list, zip(*lists)), list(range(len(turns))), [a for _, a, _ in turns], [b for _, _, b in turns], case_id])} if turns else {}


def _returned_between(case_id, found, rows):
    """Those of the pairs whose amount came back between them: a receipt of both files that stands after the one and before the other,
    each in the order of its own file. A file whose first and last moment are one shows no order."""
    if not found:
        return set()
    slots = [(turn, one["own"], bool(one["utc"]), one["moment"], one["amount"], one["currency"], bool(one["paid"])) for turn, (one, _) in enumerate(found.values())]
    back = defaultdict(lambda: defaultdict(dict))
    for row in db.q_raw(f"""
            with w as (select unnest(?::integer[]) turn,unnest(?::varchar[]) own,unnest(?::boolean[]) utc,unnest(?::timestamp[]) moment,
                unnest(?::decimal(38,2)[]) amount,unnest(?::varchar[]) currency,unnest(?::boolean[]) paid)
            select w.turn,v.id,fs.source_id,r.member_path,r.source_row from w
            join {_spelled(case_id, _book(case_id))} v on v.case_id=? and v.self_account=w.own and (v.trade_time_utc is not null)=w.utc
              and coalesce(v.trade_time_utc,v.trade_time)=w.moment and v.amount=w.amount and v.currency=w.currency and (v.payer_account=v.self_account)<>w.paid
            join flow_sources fs on fs.case_id=v.case_id and fs.flow_id=v.id
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row""", [*map(list, zip(*slots)), case_id]):
        back[row["turn"]][row["id"]][row["source_id"], row["member_path"]] = int(row["source_row"])
    if not back:
        return set()
    order = {(row["source_id"], row["member_path"]): (row["last"] > row["first"]) - (row["last"] < row["first"]) for row in db.q_raw("""
        select r.source_id,r.member_path,arg_min(f.trade_time,r.source_row) as first,arg_max(f.trade_time,r.source_row) as last
        from import_records r join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        where r.case_id=? and f.trade_time is not null and r.source_id in (select unnest(?::varchar[])) group by 1,2""",
        [case_id, sorted({place[0] for those in back.values() for listed in those.values() for place in listed})])}

    def stands(flow_id, receipt):
        """The sides, 1 after and -1 before, on which the receipt stands to the payment."""
        return {order.get(place, 0) * ((receipt[place] > row["source_row"]) - (receipt[place] < row["source_row"]))
                for row in rows[flow_id] if (place := (row["source_id"], row["member_path"])) in receipt}
    return {pair for turn, pair in enumerate(found) for receipt in back.get(turn, {}).values()
            if {frozenset(stands(flow_id, receipt)) for flow_id in pair} == {frozenset((1,)), frozenset((-1,))}}


def _numbers_apart(case_id):
    """``(full, partial, rows)`` of flows of one own account, moment, amount and side that no file states both of.

    ``partial``: their numbers differ and prove no second payment, each a question: the balance after both is one (a
    balance proves nothing against two numbers either, ruling of 2026-12-25), or one of the two states none and the numbers
    are of unlike kinds (``_two_of_a_kind``) or a file writes one of them beside a different payment too. So are two rows of
    two files that differ in the counterparty alone (``_two_named``). Read from what the case holds now, whichever file came first. ``full``: a row of each writes one number and one balance; or rows of one flow name two counterparties, those
    two having told them to be one posting, and the other flow states the number or, to the second, the balance and
    names either of the two.
    """
    from . import time_precision
    from .services import import_reprints
    slots = defaultdict(list)
    for row in db.q_raw(f"""
            with active as materialized (
              select id,trade_no,balance,currency,amount,self_account own,payer_account=self_account paid,trade_time,
                     trade_time_utc is not null utc,coalesce(trade_time_utc,trade_time) moment
              from {_spelled(case_id, _book(case_id))} where case_id=? and coalesce(self_account,'')<>'' and amount<>0
                and coalesce(payer_account,'')<>coalesce(payee_account,'') and self_account in (payer_account,payee_account)
                and id in (select id from {_standing_flows(case_id)} where case_id=?)
              qualify count(*) over (partition by own,moment,utc,amount,currency,paid)>1
            ), filed as materialized (
              select a.id,list_sort(list(distinct fs.source_id)) sources,bool_or(fs.disposition='duplicate') copied from flow_sources fs
              join active a on a.id=fs.flow_id
              join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
              where fs.case_id=? group by a.id
            )
            select a.*,f.copied,f.sources,dense_rank() over (order by own,moment,utc,amount,currency,paid) slot
            from active a join filed f using(id)""", [case_id, case_id, case_id]):
        slots[row["slot"]].append(row)
    lacking = [row for found in slots.values() for row in found if row["copied"] and (not (row["trade_no"] or "").strip() or row["balance"] is None)]
    for row in lacking:
        row["number"] = row["trade_no"] or ""
    _filled(case_id, lacking)
    zeros = _zeros_alone(case_id, {row["id"] for found in slots.values() for row in found if row["balance"] == 0})
    for found in slots.values():
        for row in found:
            if row["id"] in zeros:
                row["balance"] = None
            row["number"] = import_posting_overlap.stated_trade_no({"trade_no": row.get("number") or row["trade_no"]})

    def meet(one, other):
        """Whether the two may be asked, as far as number and balance tell."""
        if not (one["number"] or other["number"] or one["balance"] or other["balance"]):
            return True
        if None not in (one["balance"], other["balance"]):
            return one["balance"] == other["balance"] != 0
        # The import read the zeros of a table that knows no balance as another balance.
        return (one["id"] in zeros) != (other["id"] in zeros) or bool(one["number"] and other["number"]) and (
            one["number"] != other["number"] or one["copied"] or other["copied"])

    def unopposed(one, other):
        """Whether neither balance says anything against one payment: they are one, or a row writes none."""
        return None in (one["balance"], other["balance"]) or one["balance"] == other["balance"]

    near, beside = {}, []
    for slot, found in slots.items():
        # A row that every file of the moment lists has its own print in each. A crowd is paired without those.
        some = found if len(found) <= GROUP_LIMIT else [row for row in found if len(row["sources"]) < len({name for one in found for name in one["sources"]})]
        if len(some) <= GROUP_LIMIT:
            beside += [(one, other) for turn, one in enumerate(some) for other in some[turn + 1:] if unopposed(one, other) and set(one["sources"]) != set(other["sources"])]
        if len(found) <= GROUP_LIMIT:
            near[slot] = [(one, other) for turn, one in enumerate(found) for other in found[turn + 1:] if meet(one, other)]
        else:
            # A crowd: rows of one balance are looked up, a few of each.
            alike, blank = defaultdict(list), any(row["id"] in zeros for row in found)
            for row in found:
                if row["balance"]:
                    alike[row["balance"]].append(row)
                if row["number"] and blank:
                    alike["number", row["number"]].append(row)
            near[slot] = list({(one["id"], other["id"]): (one, other) for same in alike.values() if len(same) <= GROUP_LIMIT
                          for turn, one in enumerate(same) for other in same[turn + 1:]
                          if meet(one, other)}.values())
    flows = {row["id"]: row for pairs in (*near.values(), beside) for pair in pairs for row in pair}
    if not flows:
        return set(), set(), {}
    rows, confirmed = _rows(case_id, flows), _confirmed(case_id, flows)
    files = {flow_id: {(*_workbook(row), row["member_path"]) if _workbook(row) else row["member_sha256"] for row in listed}
             for flow_id, listed in rows.items()}
    fit = {flow_id for flow_id, listed in rows.items() if flow_id not in confirmed and all(row["kind"] and not row["verified"] for row in listed)}
    pairs, beside = ([(one, other) for one, other in found if one["id"] in fit and other["id"] in fit and files[one["id"]].isdisjoint(files[other["id"]])]
                     for found in (chain.from_iterable(near.values()), beside))
    silent = {row["number"] for pair in pairs if None in (pair[0]["balance"], pair[1]["balance"]) for row in pair if row["number"]}
    repeated = import_posting_overlap.repeated_numbers(case_id, silent)
    stating = import_reprints.stating(case_id, sorted({row["id"] for pair in chain(pairs, beside) for row in pair}))
    minutes = time_precision.whole_minutes(case_id, {row["id"]: row["trade_time"] for pair in chain(pairs, beside) for row in pair})
    # A voucher number booked for want of a transaction number is of another kind: it contradicts none and proves nothing.
    vouched = _vouched(case_id, {row["id"] for one, other in chain(pairs, beside) if one["number"] and other["number"] and one["number"] != other["number"]
                                 for row in (one, other)})
    for flow_id, prints in stating.items():
        for said in prints:
            if flow_id in zeros and said["balance"] == 0:
                said["balance"] = None

    kinds = _number_kinds(case_id, {row["id"] for one, other in chain(pairs, beside) if one["number"] and other["number"] and one["number"] != other["number"]
                                    for row in (one, other)})
    full, partial, open_pairs, two_kinds = set(), set(), {}, set()
    for one, other in pairs:
        pair = (min(one["id"], other["id"]), max(one["id"], other["id"]))
        here, there = stating.get(one["id"], ()), stating.get(other["id"], ())
        if any(left["scope"] and right["scope"] and left["scope"] != right["scope"] for left in rows[one["id"]] for right in rows[other["id"]]):
            continue
        listed = rows[one["id"]], rows[other["id"]]
        if (one["id"] in vouched) != (other["id"] in vouched):
            if None in (one["balance"], other["balance"]) and _two_of_a_kind(kinds.get(one["id"]), kinds.get(other["id"]), issued=True):
                continue  # The other file writes a voucher too, and another one.
            two_kinds.add(pair)
            listed = [[{**row, "trade": ()} for row in some] if flow["id"] in vouched else some for flow, some in zip((one, other), listed)]
            here, there = ([posting_prints.numberless(said) for said in some] if flow["id"] in vouched else some
                           for flow, some in ((one, here), (other, there)))
        if _numbers_differ(*listed):
            if None not in (one["balance"], other["balance"]):
                partial.add(pair)
            elif (one["number"] and other["number"] and not _two_of_a_kind(kinds.get(one["id"]), kinds.get(other["id"]))
                  or any((row["source_id"], reading) in repeated for flow in pair for row in rows[flow] if (reading := row["trade"]))) and not any(
                    posting_prints.named_apart(left, right) for left in here for right in there):
                partial.add(pair)
            continue
        told = {posting_prints.agree(left, right) for left in here for right in there}
        if any(import_reprints.meet_two_holders(left["own"], right["own"]) for left in here for right in there) or any(
                import_reprints.two_customers(left, there, row["issued"], [other_row["issued"] for other_row in rows[other["id"]]])
                for left in here for row in rows[one["id"]]):
            # Two holders and no whole account number of both, or that number under two 主账号: nothing proves one posting, and nothing is silent.
            if told - {None}:
                partial.add(pair)
            continue
        if told and told <= {"blank", "text"}:
            # Nothing tells them apart any more: the file that did, by a counterparty say, is withdrawn.
            partial.add(pair)
            continue
        if "posting" in told:
            full.add(pair)
        elif any(posting_prints.named_apart(left, right) for listed in (here, there) for turn, left in enumerate(listed) for right in listed[turn + 1:]):
            if "number" in told or "balance" in told and one["trade_time"].time() != time.min and one["id"] not in minutes:
                full.add(pair)
        if pair not in full and told and (one["id"] in zeros) != (other["id"] in zeros) and (
                one["number"] and one["number"] == other["number"]
                or not all(posting_prints.named_apart(left, right) and posting_prints.named_apart(_named_whole(left), _named_whole(right))
                           for left in here for right in there)):
            # As beside a blank balance: one number is one payment, unless a file writes it beside a different payment too.
            again = any((row["source_id"], row["trade"]) in repeated for flow in pair for row in rows[flow] if row["trade"])
            (partial if again or told != {"number"} else full).add(pair)
        if pair not in full and one["balance"] == other["balance"] != 0 and None not in (one["balance"], other["balance"]) and "balance" in told:
            open_pairs[pair] = all(None not in (left["issued"], right["issued"]) and vector_relation(left["issued"], right["issued"]) == "same"
                                   and (_workbook(left) is None or _workbook(left) != _workbook(right))
                                   for left in rows[one["id"]] for right in rows[other["id"]])
        if pair in two_kinds and None in (one["balance"], other["balance"]) and not any(
                posting_prints.named_apart(left, right) for left in here for right in there):
            partial.add(pair)
    full |= import_reprints.one_by_balance(case_id, open_pairs, vouched)
    # Flows that are one posting each with each are one. One that may be either of two that are not is one of them: it
    # joins the first, those that write most coming first, in an order no import decides.
    near, group_of, groups = defaultdict(set), {}, []
    for left, right in full:
        near[left].add(right)
        near[right].add(left)
    empty = (None, "", ())
    order = {flow_id: (-max(sum(row[field] not in empty for field in ("number", "account", "name")) for row in stating[flow_id]),
                       _stable(rows[flow_id]), flow_id) for flow_id in near}
    for flow_id in sorted(near, key=order.get):
        group = next((group_of[other] for other in sorted(near[flow_id] & group_of.keys(), key=order.get) if near[flow_id] >= group_of[other]), None)
        if group is None:
            groups.append(group := set())
        group.add(flow_id)
        group_of[flow_id] = group
    single = {(min(pair), max(pair)) for group in groups for pair in combinations(group, 2)}
    # What a file states beside a posting is no copy of it, nor of the flows that are one with it; two postings are asked once.
    asked = {}
    for pair in sorted(partial | open_pairs.keys() - full, key=lambda pair: sorted((_stable(rows[flow_id]), flow_id) for flow_id in pair)):
        both = [group_of.get(flow_id, {flow_id}) for flow_id in pair]
        if both[0] is not both[1] and set().union(*(files[flow_id] for flow_id in both[0])).isdisjoint(
                set().union(*(files[flow_id] for flow_id in both[1]))):
            asked.setdefault(frozenset(map(min, both)), pair)
    def named_two(one, other):
        """Whether nothing but the counterparty tells the two apart: no number of one kind that differs, no other holder or book."""
        here, there = stating.get(one["id"], ()), stating.get(other["id"], ())
        return (_named_two(here, there) and not any(import_reprints.meet_two_holders(left["own"], right["own"]) for left in here for right in there)
                and not any(left["scope"] and right["scope"] and left["scope"] != right["scope"] for left in rows[one["id"]] for right in rows[other["id"]])
                and not (_numbers_differ(rows[one["id"]], rows[other["id"]]) and _two_of_a_kind(
                    kinds.get(one["id"]), kinds.get(other["id"]), issued=(one["id"] in vouched) != (other["id"] in vouched))))

    timed = {flow_id for pair in chain(pairs, beside) for row in pair if (flow_id := row["id"]) not in minutes and row["trade_time"].time() != time.min}
    found = {(min(one["id"], other["id"]), max(one["id"], other["id"])): (one, other) for one, other in chain(pairs, beside) if unopposed(one, other)}
    for pair in _two_named(case_id, {pair: both for pair, both in found.items() if named_two(*both)}, rows, files, single, set(asked.values()), timed):
        asked[frozenset(pair)] = pair
    partial = set(asked.values())
    shown = {flow_id for pair in single | partial for flow_id in pair}
    return single, partial, {flow_id: rows[flow_id] for flow_id in shown}


# The key the mapped transaction number takes in a row's number vector (F77):
# an own number, as an unmapped 交易流水号 cell of another file would be.
TRADE_KEY = "交易流水号"


def _vector(row):
    """A row's issued numbers with its mapped transaction number, None when its cells are unknown."""
    if row["issued"] is None:
        return None
    if not row.get("trade") or TRADE_KEY in row["issued"]:
        return row["issued"]
    return {**row["issued"], TRADE_KEY: row["trade"]}


def _padded(left, right):
    """Whether only the leading zeros a kind of file drops tell two numbers of digits apart (ruling of 2026-12-24)."""
    return [kind for kind, _ in left] == [kind for kind, _ in right] == ["9"] and left[0][1].lstrip("0") == right[0][1].lstrip("0")


def _workbook(row):
    """The workbook of a source that a row's sheet belongs to, None for another table."""
    found = re.fullmatch(r"(|.+/)worksheets/[0-9]{4}", row["member_path"])
    return (row["source_id"], found[1]) if found else None


def _row_relation(left, right, aligned=()):
    """``"distinct"``, ``"possible"``, or ``None`` when nothing links the two rows.

    Read from the two rows' registered cells only, so the answer does not
    depend on which arrived first: numbers that differ part by part are
    ``"distinct"``; numbers that may be one, or a row beside one whose cells
    can no longer be read, are ``"possible"``. One number on two rows (or
    none) links nothing (ruling D3): in one file such rows are one payment or
    two by rule, across files the multiset alignment decides. A member of an
    archive is a file: its rows relate as a standalone table's (review of
    4720ea7, item 3). A source read through its originals or a trial table
    (``same_side_kind`` "special") takes part (ruling 2026-12-04, item 1):
    beside a row of another file under the same numbers it is ``"unproved"``,
    its originals having not proved that row a copy (a proved copy is on the
    same flow). Rows a rule keeps apart on other grounds link nothing (M4): a
    verified voucher, institutions declared apart.
    """
    if left["issued"] is None and right["issued"] is None:
        return None
    left_numbers, right_numbers = _vector(left), _vector(right)
    if left.get("trade") and right.get("trade") and left["trade"] != right["trade"] and not _padded(left["trade"], right["trade"]):
        # Two stated transaction numbers that differ (F77): the stored facts
        # decide, whatever cells are unknown, as before they were grouped.
        return "distinct"
    if left["issued"] is None or right["issued"] is None:
        # Cells that cannot be read are unknown, never the same: beside a row
        # whose cells are read they may be one number (ruling 2026-12-04,
        # Codex recheck of 99d0198 items 6 and 11). Two unread rows link
        # nothing (a format-6 restore, a known limit).
        relation = "possible"
    else:
        relation = vector_relation(left_numbers, right_numbers)
        if relation == "distinct":
            return "distinct"
        if (relation == "same" and left["unnamed"] != right["unnamed"]
                and not import_posting_overlap.own_readings(left_numbers)):
            # Cells no heading names state different text (review of 3beacb1,
            # H-b): in one file two payments by rule (H3), across files rows
            # that may hold one number. A number of their own decides (M-b).
            # Unknown text (None, H1 of df74368) beside known text may be any
            # text: possible, never the same.
            if left["member_sha256"] != right["member_sha256"]:
                relation = "possible"
            elif left["balanced"] is None or left["balanced"] != right["balanced"]:
                return None
    if (not left["kind"] or not right["kind"] or left["verified"] or right["verified"]
            or left["scope"] and right["scope"] and left["scope"] != right["scope"]):
        return None
    if left["member_sha256"] != right["member_sha256"] and left.get("own") != right.get("own"):
        return None    # One account written in groups and plain: ``_one_account`` tells and asks.
    if relation == "possible":
        return "possible"
    if _workbook(left) is not None and _workbook(left) == _workbook(right) and left["member_path"] != right["member_path"]:
        # Two sheets of one workbook are one file (H2): nothing aligned their rows, and a sheet may list another's again.
        return None if import_posting_overlap.own_readings(left_numbers) else "unproved"
    if left["member_sha256"] != right["member_sha256"]:
        # Files align the rows they write alike; another summary hides that two of them may be one.
        return "unproved" if "special" in (left["kind"], right["kind"]) or (
            not aligned and not import_posting_overlap.own_readings(left_numbers) and left["text"] and right["text"]
            and left["text"][0] == right["text"][0] and left["text"] != right["text"]) else None
    # Two rows of one table alike under one number count twice only where the balances around them moved twice.
    if import_posting_overlap.own_readings(left_numbers):
        if left["own_card"] != right["own_card"]:
            # Two cards that each keep a balance; the import marks what it could not tell ("shared"), but in no trial table.
            return "unproved" if "special" in (left["kind"], right["kind"]) else None
        return "unproved"
    # Two rows of one table with no number of their own: one balance after both, or two cards or two holder
    # names of one account, is more likely one posting listed again than two (v11). Alike at one second in every
    # cell (``import_posting_overlap.ALIKE_ROWS``), they may be either where no balance proves them (ruling of 2026-12-25): both count, and one is asked.
    if (left["alike"] is not None and left["alike"] == right["alike"] and left["text"] == right["text"]
            or left["balanced"] is not None and left["balanced"] == right["balanced"]
            or left["own_card"] and right["own_card"] and left["own_card"] != right["own_card"]
            or left["holder"] and right["holder"] and left["holder"] != right["holder"]):
        return "unproved"
    return None


_RANK = {"possible": 1, "unproved": 2}


def _flow_relation(left_rows, right_rows):
    """The pending relation of two flows, ``"distinct"`` or ``None``."""
    found = None
    # A file that states both flows, matched with the others row by row, tells how many there are.
    aligned = {row["member_sha256"] for row in left_rows} & {row["member_sha256"] for row in right_rows}
    for left in left_rows:
        for right in right_rows:
            relation = _row_relation(left, right, aligned)
            if relation == "distinct":
                return "distinct"
            if relation is not None and (found is None or _RANK[relation] > _RANK[found]):
                found = relation
    return found


def _bucket(row):
    """Rows of one bucket relate alike to every other row: everything ``_row_relation`` reads."""
    if row["issued"] is None:
        return ("unread", row["identity"])
    return ("cells", row["region"], tuple(sorted(_vector(row).items())), row["kind"],
            row["verified"], row["scope"],
            row["member_sha256"] if (row["kind"] == "special" or row["unnamed"] or row["own_card"] or row["holder"]
                                     or row["text"] or row["own"] or row["alike"] is not None or row["balanced"] is not None) else None,
            row["unnamed"], row["balanced"], row["known"], row["own_card"] or "", row["holder"], row["text"], row["own"], row["alike"],
            (_workbook(row), row["member_path"]) if _workbook(row) else None)


def _number_key(reading):
    """What two readings share whenever they may be one number (``_reading_relation`` not "distinct").

    Runs of one kind merged, digits without any zero: ``pay|1|23``,
    ``pay|123`` and ``pay|01|23`` all key ``pay|123``. None for a text that
    is no number, which may be any number.
    """
    if reading[:1] and reading[0][0] == "x":
        return None
    merged = []
    for kind, text in reading:
        if merged and merged[-1][0] == kind:
            merged[-1] = (kind, merged[-1][1] + text)
        else:
            merged.append((kind, text))
    return tuple((kind, text.replace("0", "") if kind == "9" else text) for kind, text in merged)


def _candidate_pairs(entries):
    """``{(a, b)}``, ``a <= b``: signatures some rows of which may state one number.

    ``entries``: ``(signature, issued readings)`` of eligible rows. Rows are
    indexed by the headings they state and the keys of the numbers under the
    headings two rows share; only rows meeting in that index are compared,
    so many rows of differing numbers stay linear.
    """
    by_heads = defaultdict(list)
    for signature, issued in entries:
        by_heads[frozenset(issued)].append((signature, {name: _number_key(reading) for name, reading in issued.items()}))
    found = set()
    heads = list(by_heads)
    for index, left_heads in enumerate(heads):
        for right_heads in heads[index:]:
            shared = sorted(left_heads & right_heads)
            keyed, loose = defaultdict(set), set()
            for signature, keys in by_heads[right_heads]:
                if any(keys[name] is None for name in shared):
                    loose.add(signature)
                else:
                    keyed[tuple(keys[name] for name in shared)].add(signature)
            everyone = None
            for signature, keys in by_heads[left_heads]:
                if any(keys[name] is None for name in shared):
                    if everyone is None:
                        everyone = {other for other, _ in by_heads[right_heads]}
                    others = everyone
                else:
                    others = keyed.get(tuple(keys[name] for name in shared), set()) | loose
                for other in others:
                    found.add((signature, other) if signature <= other else (other, signature))
    return found


class _Classes:
    def __init__(self):
        self.parent = {}
        self.sets = {}
        self.joined = []
        # Pairs a related number links (F47): two materials' own numbers
        # differ by nature, so their numbers never tell such a pair apart.
        self.linked = set()
        # Flows a rule matched file by file (``_groups``' "rule").
        self.placed = set()
        # Pairs a rule would join against the user's "separate" (``_told_two``): open until answered again.
        self.contested = set()

    def find(self, item):
        if item not in self.parent:
            self.parent[item] = item
            self.sets[item] = [item]
            return item
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[item] != root:
            self.parent[item], item = root, self.parent[item]
        return root

    def union(self, left, right):
        left, right = self.find(left), self.find(right)
        if left != right:
            keep, gone = min(left, right), max(left, right)
            self.parent[gone] = keep
            self.sets[keep] += self.sets.pop(gone)

    def members(self, item):
        return self.sets[self.find(item)]


def _groups(case_id, printed=None):
    """``(groups, rows)``: linked flows of equal facts with their pair relations.

    Flows a related number links (``_links``, F47) join the groups of either
    side: a partial match is a pending pair (``links``), a full one a rule
    that counts the two as one payment (``rule``, applied by ``_resolve``). ``printed`` takes the records printed under
    several numbers of one account (``_one_account``).
    """
    unstated, unstated_rows = _in_assumed_currency(case_id)
    balanced, holders, texts, known = {}, {}, {}, set()
    candidates = _candidates(case_id, balanced, holders, texts, known)
    full, partial, link_rows = _links(case_id)
    shared, shared_rows = _shared_numbers(case_id)
    named, renumbered, numbered_rows = _numbers_apart(case_id)
    shared, shared_rows = shared | renumbered, {**shared_rows, **numbered_rows}
    halves, unproved, half_rows = _halves(case_id)
    bank = _BankNumbers(case_id)
    dates, undecided, dated_rows, undated = _dated(case_id, bank)
    unproved = unproved | undecided
    listed, near, listed_rows, repeats = _two_ended(case_id)
    carded, open_cards, carded_rows = _two_numbers(case_id)
    copies, loose, account_rows = _one_account(case_id, named)
    vague, vague_rows = _half_timed(case_id, bank)
    opposed, opposed_open, opposed_rows, turned = _marked_otherwise(case_id)
    # A row whose direction another file disproves tells no second number which way the money went, nor do the rows the
    # same table lists with it: they are asked, unless the rows of the file that proves it join them, and none of them
    # is the one that counts beside a proved one.
    if turned and carded:
        printed_as = _Classes()
        for one, other in carded:
            printed_as.union(one, other)
        disproved = {member for flow_id in turned for member in printed_as.members(flow_id)}
        against = {pair for pair in carded if not disproved.isdisjoint(pair)}
        carded, open_cards, turned = carded - against, open_cards | against, turned | disproved
    met = {flow_id for pair in dates | undecided for flow_id in pair}
    vague = {pair for pair in vague if met.isdisjoint(pair) or _files(vague_rows, pair[:1]) & _files(vague_rows, pair[1:])}
    if printed is not None:
        printed += copies
    halves, unproved, half_rows = halves | opposed, unproved | opposed_open, {**half_rows, **opposed_rows}
    unproved = (unproved | near | open_cards | loose - listed - carded | vague - full - halves - dates - listed - carded) - named
    answered, _links_full = _copies_told_two(case_id, copies, account_rows), full
    full, links = full | halves | dates | listed | carded | named | answered, {**dict.fromkeys(unproved, "unproved"), **dict.fromkeys(shared, "shared"), **dict.fromkeys(partial, "related")}
    link_rows = {**shared_rows, **link_rows}
    rows = _rows(case_id, [flow_id for ids in candidates for flow_id in ids]) if candidates else {}
    for flow_id, found in (*link_rows.items(), *half_rows.items(), *dated_rows.items(), *listed_rows.items(), *carded_rows.items(), *vague_rows.items(),
                           *((flow_id, account_rows[flow_id]) for pair in loose | answered for flow_id in pair)):
        rows.setdefault(flow_id, found)

    def describe(rows):
        """What ``_row_relation`` and the choice of the row that counts read beside the cells of each row."""
        book, unread, owns = _book(case_id), set(), _written_own(case_id, rows)
        if book != "flows":
            unread = {row["id"] for row in db.q_raw(f"""select id from {book} where case_id=? and id in (select unnest(?::bigint[]))
                and upper(trim(coalesce(currency,''))) not in (select unnest(?::varchar[]))""", [case_id, sorted(rows), list(KNOWN_CURRENCIES)])}
        for flow_id, found in rows.items():
            for row in found:
                row["lesser"] = flow_id in unread or flow_id in unstated.assumed, flow_id in undated or flow_id in repeats or flow_id in turned
                row["balanced"], row["holder"], row["text"] = balanced.get(flow_id), holders.get(flow_id, ""), texts.get(flow_id)
                row["known"], row["turned"] = flow_id in known, flow_id in turned
                row["own"] = owns.get(flow_id)

    describe(rows)
    groups = []
    for ids in candidates:
        # Flows whose rows read alike relate alike: compare one flow per
        # signature, and only signatures whose numbers may meet.
        signature, by_signature = {}, defaultdict(list)
        for flow_id in ids:
            if rows.get(flow_id):
                readings = tuple(sorted({_bucket(row) for row in rows[flow_id]}, key=repr))
                signature[flow_id] = readings
                by_signature[signature[flow_id]].append(flow_id)
        keys = list(by_signature)
        entries = [(index, _vector(row)) for index, key in enumerate(keys) for row in rows[by_signature[key][0]]
                   if row["issued"] is not None and row["kind"]]
        # A signature with an unread row may meet any signature with a read
        # one (``_row_relation``): its numbers are unknown.
        unread = {index for index, key in enumerate(keys)
                  if any(row["issued"] is None and row["kind"] for row in rows[by_signature[key][0]])}
        read = {index for index, _ in entries}
        pairs = _candidate_pairs(entries) | {(min(left, right), max(left, right))
                                             for left in unread for right in read if left != right}
        relation, linked, alone = {}, _Classes(), set()
        for left, right in sorted(pairs):
            if left == right and len(by_signature[keys[left]]) < 2:
                continue
            first, second = rows[by_signature[keys[left]][0]], rows[by_signature[keys[right]][0]]
            found = _flow_relation(first, second)
            if found in (None, "distinct"):
                continue
            relation[keys[left], keys[right]] = relation[keys[right], keys[left]] = found
            if left == right:
                alone.add(left)
            linked.union(left, right)
        for root, signatures in list(linked.sets.items()):
            if len(signatures) < 2 and root not in alone:
                continue
            members = sorted(flow_id for index in signatures for flow_id in by_signature[keys[index]])
            shown = {keys[index] for index in signatures}
            identities = sorted({row["identity"] for flow_id in members for row in rows[flow_id]})
            groups.append({"members": members, "signature": {flow_id: signature[flow_id] for flow_id in members},
                           "relation": {pair: value for pair, value in relation.items() if pair[0] in shown},
                           "key": hashlib.sha256(json.dumps(identities).encode()).hexdigest()[:32],
                           "links": {}, "rule": set()})
    asked, held_rows = _held_apart(case_id, groups, full, links)
    alike, alike_rows = _alike_in_two_books(case_id, bank)
    written, written_rows = _one_number_written_two_ways(case_id)
    copied, copied_rows = _copied_rows(case_id, bank)
    shared, shared_rows = _one_number_under_two(case_id, bank)
    alike, alike_rows = alike | written | copied | shared, {**shared_rows, **copied_rows, **written_rows, **alike_rows}
    told = alike | full | links.keys()
    beside, own = defaultdict(set), _owns(case_id, {flow_id for pair in told for flow_id in pair})
    for one, other in told:
        beside[one].add(own.get(other))
        beside[other].add(own.get(one))
    running, running_rows = _run_alike(case_id, bank, beside)
    alike, alike_rows = alike | running, {**running_rows, **alike_rows}
    asked, held_rows = asked | alike - full - links.keys(), {**alike_rows, **held_rows}
    links.update(dict.fromkeys(asked, "unproved"))
    once, open_near, near_rows = _nearly_timed(case_id, groups, full, links.keys(), {**held_rows, **rows}, bank)
    full, held_rows = full | once | unstated.once, {**unstated_rows, **near_rows, **held_rows}
    # What one original counts in no stated currency is one question for the two files, whatever else is asked of its rows.
    links = {pair: relation for pair, relation in links.items() if pair not in unstated.once}
    links.update(dict.fromkeys(unstated.asked.keys() - full, "unproved"))
    links.update(dict.fromkeys(open_near, "unproved"))
    if added := {flow_id: found for flow_id, found in held_rows.items() if flow_id not in rows}:
        describe(added)
        rows.update(added)
    if full or links:
        together = defaultdict(set)
        for pair, files in unstated.asked.items():
            if pair not in full:
                together[files].update(pair)
        groups = _with_links(groups, full, links, rows, together.values())
        taken_over = answered - (halves | dates | listed | carded | named | _links_full)
        for group in groups:
            group["copied"] = group["rule"] & taken_over
    groups.sort(key=lambda group: group["members"][0])
    return groups, rows


def _nearly_timed(case_id, groups, one_payment, linked, rows, bank):
    """``(full, partial, rows)`` of ``near_times.compared`` and ``_number_or_party``, but for a row that is joined
    (``one_payment``) or asked (``linked``, ``groups``) already beside a row of the same file, and a payment of several files asked beside one of them,
    not beside each. Two rows of one file that are asked beside each other may be two: each may still have its second print."""
    from . import near_times
    once, asked, found = near_times.compared(case_id, bank)
    torn, torn_rows = _number_or_party(case_id)
    stood, stood_rows = _beside_a_still_balance(case_id, bank)
    torn, torn_rows = torn | stood, {**stood_rows, **torn_rows}
    # A payment written more than a day later is asked last: the print of the same day or the next is the nearer one.
    far = {pair: apart for pair, apart in asked.items() if apart > near_times.WITHIN}
    asked, found = asked.keys() | torn - once, {**torn_rows, **found}
    if not found:
        return set(), set(), {}
    beside, joined = defaultdict(set), _Classes()
    # What the ledger comparison joined belongs together here too: a print it holds may stand in the file of the next.
    legs = defaultdict(set)
    for row in db.q_raw("""select flow_id,leg from standing_ledger_leg_folds where case_id=? and held is null
            and leg in (select leg from standing_ledger_leg_folds where case_id=? and flow_id in (select unnest(?::bigint[])))""",
                        [case_id, case_id, sorted(found)]):
        legs[row["leg"]] |= {row["flow_id"], row["leg"]}
    extra = sorted({flow_id for leg in legs.values() for flow_id in leg} - found.keys())
    # A record of an older import may have no row of a table.
    held = {**dict.fromkeys(extra, ()), **_rows(case_id, extra), **found} if extra else found
    for leg in legs.values():
        first, *others = sorted(leg)
        for other in others:
            joined.union(first, other)
    leg_of = {flow_id: leg for leg, flow_ids in legs.items() for flow_id in flow_ids}
    pairs = {*one_payment, *linked, *((left, right) for group in groups if not found.keys().isdisjoint(group["members"]) for left in group["members"]
                     for right in group["members"] if left != right and (group["signature"][left], group["signature"][right]) in group["relation"])}
    for left, right in pairs:
        for one, other in ((left, right), (right, left)):
            if one in found and (stated := rows.get(other) or found.get(other)):
                places = _files({other: stated}, [other])
                if (left, right) in one_payment or places.isdisjoint(_files(found, [one])):
                    beside[one] |= places
    order = {flow_id: _stable(stated) for flow_id, stated in found.items()}
    full, partial = set(), set()
    for pair in sorted(once | asked, key=lambda pair: (pair not in once, pair in far, far.get(pair, near_times.WITHIN), sorted((order[flow_id], flow_id) for flow_id in pair))):
        left, right = pair
        if not (beside[left].isdisjoint(_files(found, [right])) and beside[right].isdisjoint(_files(found, [left]))
                and (left in leg_of and leg_of[left] == leg_of.get(right) or joined.find(left) != joined.find(right)
                     and _files(held, joined.members(left)).isdisjoint(_files(held, joined.members(right))))):
            continue
        joined.union(left, right)
        (full if pair in once else partial).add(pair)
    return full, partial, {flow_id: found[flow_id] for pair in full | partial for flow_id in pair}


def _beside_a_still_balance(case_id, bank):
    """``(pairs, rows)``: rows of two files of one own account, time, side, amount and currency whose balances differ, one of
    them the balance its file prints after every payment (``import_reprints.still_flows``). It tells nothing, so nothing
    keeps the rows apart unless the bank issued each its own number. Each counts, and is asked. A row may write its day alone."""
    from .services import import_reprints
    found = db.q_raw(f"""
            with legs as materialized (
              select id,self_account own,coalesce(currency,'') currency,amount,balance,payer_account=self_account paid,
                     trim(coalesce(trade_no,'')) number,trade_time_utc is not null utc,coalesce(trade_time_utc,trade_time) moment
              from {_spelled(case_id, _book(case_id))} where case_id=? and amount<>0 and balance is not null and trade_time is not null
                and coalesce(self_account,'')<>'' and id in (select id from {_standing_flows(case_id)} where case_id=?)
            ), met as (
              select a.id one,b.id other from legs a join legs b using (own,currency,amount,paid,utc,moment) where a.id<b.id and a.balance<>b.balance
              union select a.id,b.id from legs a join legs b using (own,currency,amount,paid) where not a.utc and not b.utc
                and a.moment=date_trunc('day',a.moment) and b.moment<>a.moment and date_trunc('day',b.moment)=a.moment and a.balance<>b.balance)
            select m.one,m.other,a.own,a.number,b.number number2,a.moment,b.moment moment2
            from met m join legs a on a.id=m.one join legs b on b.id=m.other order by a.moment<>b.moment,m.one,m.other""", [case_id, case_id])
    still = import_reprints.still_flows(case_id, sorted({row[side] for row in found for side in ("one", "other")})) if found else set()
    found = [row for row in found if row["one"] in still or row["other"] in still]
    if not found:
        return set(), {}
    stated_no = lambda number: import_posting_overlap.stated_trade_no({"trade_no": number}) or ""
    bank.read({row["own"] for row in found})
    flows = sorted({row[side] for row in found for side in ("one", "other")})
    rows, confirmed = _rows(case_id, flows), _confirmed(case_id, flows)
    pairs = set()
    for row in found:
        one, other = pair = row["one"], row["other"]
        numbers = stated_no(row["number"]).lstrip("0"), stated_no(row["number2"]).lstrip("0")
        if (all(numbers) and numbers[0] != numbers[1] and bank.issued(row["own"], row["number"], row["moment"]) and bank.issued(row["own"], row["number2"], row["moment2"])
                or not confirmed.isdisjoint(pair) or not all(rows.get(flow_id) and all(item["kind"] and not item["verified"] for item in rows[flow_id]) for flow_id in pair)
                or not _files(rows, [one]).isdisjoint(_files(rows, [other]))):
            continue
        pairs.add((min(pair), max(pair)))
    return pairs, {flow_id: rows[flow_id] for pair in pairs for flow_id in pair}


def _number_or_party(case_id):
    """``(pairs, rows)``: rows of two files of one own account, moment, side, amount and currency without a balance, of which
    one alone names a transaction number and one alone, the same or the other, a counterparty: nothing both write tells them
    apart, and nothing proves them one (row 10 of the table in docs/money-contract.md). Each counts, and is asked."""
    slots = defaultdict(lambda: defaultdict(list))
    for row in db.q_raw(f"""
            with legs as materialized (
              select id,self_account own,coalesce(currency,'') currency,amount,payer_account=self_account paid,trim(coalesce(trade_no,'')) trade_no,
                     trade_time_utc is not null utc,coalesce(trade_time_utc,trade_time) moment,
                     coalesce(case when payer_account=self_account then payee_account else payer_account end,'') other,
                     coalesce(case when payer_account=self_account then payee_name else payer_name end,'') called
              from {_book(case_id)} where case_id=? and coalesce(self_account,'')<>'' and amount<>0 and balance is null and trade_time is not null
                and coalesce(payer_account,'')<>coalesce(payee_account,'') and self_account in (payer_account,payee_account)
                and id in (select id from {_standing_flows(case_id)} where case_id=?)
            )
            select id,trade_no,other,called,dense_rank() over (order by own,moment,utc,amount,currency,paid) slot from legs
            window same as (partition by own,moment,utc,amount,currency,paid)
            qualify min(trade_no) over same='' and max(trade_no) over same<>''""", [case_id, case_id]):
        number = bool(import_posting_overlap.stated_trade_no(row).strip("0"))
        party = counterparty.given(row["other"]) or counterparty.given(row["called"], name=True)
        slots[row["slot"]][number, bool(party)].append(row["id"])
    slots = [(held[False, party], held[True, not party]) for held in slots.values() for party in (True, False)
             if held.get((False, party)) and held.get((True, not party))]
    flows = {flow_id for sides in slots for side in sides for flow_id in side}
    if not flows:
        return set(), {}
    rows, confirmed = _rows(case_id, flows), _confirmed(case_id, flows)
    fit = {flow_id for flow_id in flows - confirmed if rows.get(flow_id) and all(row["kind"] and not row["verified"] for row in rows[flow_id])}
    pairs = set()
    for sides in slots:
        free, named = ([*sorted(fit.intersection(side), key=lambda flow_id: (_stable(rows[flow_id]), flow_id))] for side in sides)
        for one in named:
            files = _files(rows, [one])
            if (other := next((other for other in free if files.isdisjoint(_files(rows, [other]))), None)) is not None:
                free.remove(other)
                pairs.add((min(one, other), max(one, other)))
    return pairs, {flow_id: rows[flow_id] for pair in pairs for flow_id in pair}


def _owns(case_id, flow_ids):
    """``{flow: own number}`` as the case reads it."""
    return {row["id"]: row["own"] for row in db.q_raw(f"""select id,self_account own from {_spelled(case_id, _book(case_id))}
        where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, sorted(flow_ids)])} if flow_ids else {}


def _alike_in_two_books(case_id, bank):
    """``(pairs, rows)``: rows of two own numbers in two files that write one side, amount and balance, one time as far as
    both state it, and no two transaction numbers, where the two exports are not shown to be one book and nothing speaks
    against it (``account_identity.speaks_against``). Each counts, and is asked. A balance of zero, or none, stands on many accounts:
    there one second, one number that stands on no other row of either, and one other end have to say the same. Rows that
    one book writes several times meet those of the other one to one, those of one second first."""
    if not db.q_raw("""select 1 from standing_ledger_identity_pairs where case_id=? and regexp_matches(verdict,'^(class_)?copy_')
            limit 1""", [case_id]):
        return set(), {}
    near = db.q_raw(f"""
            with near as materialized (
              select left_key,right_key from standing_ledger_identity_pairs where case_id=? and regexp_matches(verdict,'^(class_)?copy_')
            ), legs as materialized (
              select id,self_account own,coalesce(currency,'') currency,amount,balance,payer_account=self_account paid,trim(coalesce(trade_no,'')) number,
                     trade_time_utc is not null utc,coalesce(trade_time_utc,trade_time) moment,coalesce(trade_time_utc,trade_time)::date as day,
                     trade_time_utc is null and trade_time=trade_time::date dated,
                     coalesce(case when payer_account=self_account then payee_account else payer_account end,'') peer,
                     count(*) over (partition by self_account,trim(coalesce(trade_no,'')))=1 lone
              from {_spelled(case_id, _book(case_id))} where case_id=? and amount<>0 and trade_time is not null
                and self_account in (select left_key from near union select right_key from near)
                and id in (select id from {_standing_flows(case_id)} where case_id=?)
              qualify row_number() over (partition by own,currency,amount,balance,paid,utc,day order by moment,number,id)<={GROUP_LIMIT}
            )
            select a.id one,b.id other,a.number,b.number number2,coalesce(a.balance,0)=0 zero,a.moment<>b.moment coarse,a.dated or b.dated dated,a.own,b.own own2,
                   a.peer,b.peer peer2,a.paid,a.amount,a.moment,b.moment moment2
            from near join legs a on a.own=near.left_key join legs b on b.own=near.right_key and b.day=a.day and b.utc=a.utc
              and b.amount=a.amount and b.balance is not distinct from a.balance and b.paid=a.paid and b.currency=a.currency
            where case when coalesce(a.balance,0)=0 then a.moment=b.moment and not a.dated and a.number=b.number and a.lone and b.lone and a.peer=b.peer
                       else a.moment=b.moment or a.dated or b.dated or date_trunc('minute',a.moment)=date_trunc('minute',b.moment)
                         and (second(a.moment)=0 or second(b.moment)=0) end
            order by coarse,dated,a.moment,b.moment,a.number<>b.number,a.number,b.number,a.id,b.id""", [case_id] * 3)
    found, met = [], set()
    for row in _read_ends(bank, _not_passed_on(case_id, near)):
        numbers = [import_posting_overlap.stated_trade_no({"trade_no": row[side]}) for side in ("number", "number2")]
        if bank.two(*_ends(row)) or row["zero"] and not all(numbers):
            continue
        # One row may be asked beside each further book, and beside one row of it.
        ends = (row["one"], row["own2"]), (row["other"], row["own"])
        if met.isdisjoint(ends):
            met.update(ends)
            found.append(row)
    flows = sorted({row[side] for row in found for side in ("one", "other")})
    rows, confirmed = (_rows(case_id, flows), _confirmed(case_id, flows)) if flows else ({}, set())
    pairs = {(min(pair), max(pair)) for row in found if not confirmed.intersection(pair := (row["one"], row["other"]))
             and all(rows.get(flow_id) and all(item["kind"] and not item["verified"] for item in rows[flow_id]) for flow_id in pair)
             and _files(rows, pair[:1]).isdisjoint(_files(rows, pair[1:]))
             and not _numbers_differ(*(rows[flow_id] for flow_id in pair), counted=_number_text(row["number"], row["number2"]) == "distinct")}
    return pairs, {flow_id: rows[flow_id] for pair in pairs for flow_id in pair}


def _read_ends(bank, found):
    """Take in at once what the own numbers of ``found`` list where two numbers have to be weighed."""
    bank.read(own for row in found if row["number"] and row["number2"] and row["number"] != row["number2"] for own in (row["own"], row["own2"]))
    bank.read_kinds(row[side] for row in found if _number_text(row["number"], row["number2"]) == "distinct" for side in ("one", "other"))
    return found


def _ends(row):
    """The two rows of a found pair as ``_BankNumbers.two`` takes them."""
    return ({"own": row["own"], "number": row["number"], "moment": row["moment"], "id": row["one"]},
            {"own": row["own2"], "number": row["number2"], "moment": row["moment2"], "id": row["other"]})


def _not_passed_on(case_id, found):
    """``found`` (pairs of rows of two own numbers on one side) without those that are two payments because the money went
    from the one number to the other: one of the two rows is that transfer. It names the other's own number beside a row that
    names somebody else; where one of the two names nobody, the other book states the transfer too, for that amount on the
    other side, less than a day away. (Where one book under two numbers names one of them, the other shows nobody there: an
    account is never its own party.) What comes to one account of a holder and goes on to the next in one second leaves two
    receipts alike in all but that (ruling of 2026-12-29). Two rows that both name one party, be it one of the two numbers,
    are prints of one payment as far as that tells. Nor are the rows of two own numbers that name two currencies one payment."""
    units = {own: (account_keys.written_number(own) or ("", ()))[1] for own in {row[side] for row in found for side in ("own", "own2")}}
    found = [row for row in found if not units[row["own"]] or not units[row["own2"]] or units[row["own"]] & units[row["own2"]]]
    found = [row for row in found if row["peer"] == row["peer2"] or not row["peer"] or not row["peer2"]
             or row["peer"] != row["own2"] and row["peer2"] != row["own"]]
    owns = sorted({row[side] for row in found if not row["peer"] or not row["peer2"] for side in ("own", "own2")})
    if not owns:
        return found
    dealt = defaultdict(list)
    for row in db.q_raw(f"""select distinct self_account own,case when payer_account=self_account then payee_account else payer_account end peer,
                payer_account=self_account paid,amount,coalesce(trade_time_utc,trade_time) moment
            from {_spelled(case_id, _book(case_id))} where case_id=? and trade_time is not null and self_account in (payer_account,payee_account)
              and self_account in (select unnest(?::varchar[]))
              and case when payer_account=self_account then payee_account else payer_account end in (select unnest(?::varchar[]))
              and payer_account<>payee_account""", [case_id, owns, owns]):
        dealt[row["own"], row["peer"], row["paid"], row["amount"]].append(row["moment"])
    day = datetime.timedelta(days=1)

    def passed(row, own, peer, moment, other, others):
        """Whether the row of ``own`` is the transfer with ``other``, as the other book states it."""
        return (row[peer] == row[other] and not row[others] or not row[peer] and row[others] not in ("", row[own])) and any(
            abs(at - row[moment]) < day for at in dealt.get((row[other], row[own], not row["paid"], row["amount"]), ()))

    return [row for row in found if not passed(row, "own", "peer", "moment", "own2", "peer2")
            and not passed(row, "own2", "peer2", "moment2", "own", "peer")]


def _copied_rows(case_id, bank):
    """``(pairs, rows)``: the equal rows of two own numbers whose books state a stretch of rows alike
    (``account_identity.RUN``), or could not be compared (``BROKEN``, ``UNREAD_CELLS``), and are not shown to be one book, in
    two files or under both numbers of one table, whatever they write of a number, a balance or a counterparty as long as
    both do not write two. Each counts, and is asked."""
    from . import account_identity
    near = db.q_raw(f"""
            with near as materialized (
              select left_key,right_key from standing_ledger_identity_pairs where case_id=? and regexp_matches(verdict,'^(class_)?copy_')
                and (ends_with(detail,?) or verdict in (?,?))
            ), legs as materialized (
              select id,self_account own,coalesce(currency,'') currency,amount,balance,payer_account=self_account paid,trim(coalesce(trade_no,'')) number,
                     trade_time_utc is not null utc,coalesce(trade_time_utc,trade_time) moment,
                     coalesce(case when payer_account=self_account then payee_account else payer_account end,'') peer,
                     coalesce(case when payer_account=self_account then payee_name else payer_name end,'') called
              from {_spelled(case_id, _book(case_id))} where case_id=? and amount<>0 and trade_time is not null
                and self_account in (select left_key from near union select right_key from near)
                and id in (select id from {_standing_flows(case_id)} where case_id=?)
              qualify row_number() over (partition by own,currency,amount,balance,paid,utc,moment order by number,id)<={GROUP_LIMIT}
            )
            select a.id one,b.id other,a.own,b.own own2,a.number,b.number number2,a.peer,a.called,b.peer peer2,b.called called2,
                   a.paid,a.amount,a.moment,b.moment moment2
            from near join legs a on a.own=near.left_key join legs b on b.own=near.right_key and b.moment=a.moment and b.utc=a.utc
              and b.amount=a.amount and b.paid=a.paid
            where (a.currency=b.currency or a.currency='' or b.currency='') and (a.balance=b.balance or a.balance is null or b.balance is null)
            order by a.moment,a.number<>b.number,a.peer<>b.peer,a.balance is distinct from b.balance,a.number,b.number,a.id,b.id""",
                    [case_id, account_identity.RUN, account_identity.BROKEN, account_identity.UNREAD_CELLS, case_id, case_id])
    found, met = [], set()
    for row in _read_ends(bank, _not_passed_on(case_id, near)):
        ends = (row["one"], row["own2"]), (row["other"], row["own"])
        if (not met.isdisjoint(ends) or bank.two(*_ends(row))
                or account_identity.same_party((row["peer"], row["called"]), (row["peer2"], row["called2"])) == "apart"):
            continue
        met.update(ends)
        found.append((min(row["one"], row["other"]), max(row["one"], row["other"])))
    flows = sorted({flow_id for pair in found for flow_id in pair})
    rows, confirmed = (_rows(case_id, flows), _confirmed(case_id, flows)) if flows else ({}, set())
    pairs = {pair for pair in found if not confirmed.intersection(pair) and all(
        rows.get(flow_id) and not any(item["verified"] for item in rows[flow_id]) for flow_id in pair)}
    return pairs, {flow_id: rows[flow_id] for pair in pairs for flow_id in pair}


def _own_numbers_of_one_row(case_id, owns):
    """The pairs of ``owns`` that a row of the case writes beside each other as its own accounts: 账号 beside another 主账号.
    They stay two accounts; another file may write a payment of the one under the other."""
    by_key = defaultdict(set)
    for own in owns:
        by_key[account_keys.spelling_key(own) or own].add(own)
    pairs = set()
    for row in db.q_raw("""select distinct account_value own,others_json from import_identity_cells
            where case_id=? and side='self' and account_value<>'' and contains(others_json,'"account"')""", [case_id]):
        for other in json.loads(row["others_json"]):
            if other["kind"] == "account" and other["value"] != row["own"] and all(map(account_keys.whole_number, (row["own"], other["value"]))):
                ends = [by_key.get(account_keys.spelling_key(value) or value, ()) for value in (row["own"], other["value"])]
                pairs |= {(min(left, right), max(left, right)) for left in ends[0] for right in ends[1] if left != right}
    return pairs


def _one_number_written_two_ways(case_id):
    """``(pairs, rows)``: rows of two tables that bear one transaction number, amount, side, currency and day, under two own
    numbers that one export may write for the other (``account_keys.one_by_writing``: the digits
    of one are those of the other, or their beginning or end), where neither the holders nor two balances tell them apart. A number a bank gives out may
    return and two accounts may be written that near: nothing is joined, each counts and is asked (2026-12-29). Rows of one
    other end and time meet first, one to one."""
    from . import account_identity
    owns = [row["own"] for row in db.q_raw(f"""select distinct self_account own from {_spelled(case_id, "flows")}
        where case_id=? and coalesce(self_account,'')<>''""", [case_id])]
    if not (near := {*account_keys.one_by_writing(owns), *_own_numbers_of_one_row(case_id, owns)}):
        return set(), {}
    known = {(row["left_key"], row["right_key"]): row["verdict"] for row in db.q_raw(
        "select left_key,right_key,verdict from standing_ledger_identity_pairs where case_id=?", [case_id])}
    ledger = {row["member"]: row["ledger"] for row in db.q_raw("select member,ledger from standing_ledger_identities where case_id=?", [case_id])}
    near = sorted(pair for pair in near if ledger.get(pair[0], pair[0]) != ledger.get(pair[1], pair[1]) and known.get(pair) not in {"same", account_identity.ONCE, *account_identity._TWO_LEDGERS})
    found = db.q_raw(f"""
            with near as materialized (select unnest(?::varchar[]) one,unnest(?::varchar[]) other), legs as materialized (
              select id,self_account own,coalesce(self_name,'') holder,nullif(trim(currency),'') currency,amount,balance,payer_account=self_account paid,
                     trim(trade_no) number,coalesce(trade_time_utc,trade_time) moment,
                     coalesce(case when payer_account=self_account then payee_account else payer_account end,'') peer
              from {_spelled(case_id, _book(case_id))} where case_id=? and amount<>0 and trade_time is not null and coalesce(trim(trade_no),'')<>''
                and self_account in (select one from near union select other from near)
                and id in (select id from {_standing_flows(case_id)} where case_id=?)
              qualify row_number() over (partition by own,number,amount,paid,moment::date order by moment,id)<={GROUP_LIMIT}
            )
            select a.id one,b.id other,a.own,b.own own2,a.holder,b.holder holder2,a.number
            from near join legs a on a.own=near.one join legs b on b.own=near.other and b.number=a.number and b.amount=a.amount and b.paid=a.paid
              and b.moment::date=a.moment::date and coalesce(b.currency=a.currency,true) and coalesce(b.balance=a.balance,true)
            order by a.peer<>b.peer,a.moment<>b.moment,a.moment,b.moment,a.id,b.id""",
                      [[one for one, _ in near], [other for _, other in near], case_id, case_id]) if near else []
    return _of_two_tables(case_id, found)


def _settled_books(case_id):
    """Whether the ledger comparison shows two own numbers to be one ledger, or two: ``(one, other) -> bool``."""
    from . import account_identity
    told = {frozenset((row["left_key"], row["right_key"])) for row in db.q_raw("""select left_key,right_key from standing_ledger_identity_pairs
        where case_id=? and verdict in (select unnest(?::varchar[]))""", [case_id, ["same", account_identity.ONCE, *account_identity._TWO_LEDGERS]])}
    ledger = {row["member"]: row["ledger"] for row in db.q_raw("select member,ledger from standing_ledger_identities where case_id=?", [case_id])}
    return lambda one, other: frozenset((one, other)) in told or ledger.get(one, one) == ledger.get(other, other)


def _one_number_under_two(case_id, bank):
    """``(pairs, rows)``: rows of two tables, or of two times, that bear one transaction number, amount, side and currency
    under two own numbers however unlike, less than a day apart, where that number stands under no third (then it may be a batch), and
    neither the holders, the counterparties nor two balances tell them apart. Where their times differ, the number has to be
    one the bank issued on both (``_BankNumbers``). Two rows are enough: nothing is joined, each counts and is asked (2026-12-29)."""
    from . import account_identity
    found = db.q_raw(f"""
            with legs as materialized (
              select id,self_account own,coalesce(self_name,'') holder,coalesce(currency,'') currency,amount,balance,payer_account=self_account paid,
                     trim(trade_no) number,trade_time_utc is not null utc,coalesce(trade_time_utc,trade_time) moment,
                     coalesce(case when payer_account=self_account then payee_account else payer_account end,'') peer,
                     coalesce(case when payer_account=self_account then payee_name else payer_name end,'') called
              from {_spelled(case_id, _book(case_id))} where case_id=? and amount<>0 and trade_time is not null
                and coalesce(self_account,'')<>'' and length(regexp_replace(trim(trade_no),'[^0-9]','','g'))>=?
                and id in (select id from {_standing_flows(case_id)} where case_id=?)
            ), shared as (
              select number,paid from legs group by number,paid
              having count(distinct own)=2 and max(moment)-min(moment)<interval 1 day and min(amount)=max(amount) and min(utc)=max(utc)
                and count(*)<={GROUP_LIMIT}
            )
            select a.id one,b.id other,a.own,b.own own2,a.holder,b.holder holder2,a.number,b.number number2,a.peer,a.called,b.peer peer2,b.called called2,
                   a.paid,a.amount,a.moment,b.moment moment2
            from shared join legs a using (number,paid) join legs b on b.number=a.number and b.paid=a.paid and b.own>a.own
              and (a.currency=b.currency or a.currency='' or b.currency='') and coalesce(b.balance=a.balance,true)
            order by a.moment<>b.moment,a.peer<>b.peer,a.id,b.id""", [case_id, account_identity.ISSUED_DIGITS, case_id])
    settled = _settled_books(case_id)
    bank.read(own for row in found if row["moment"] != row["moment2"] for own in (row["own"], row["own2"]))
    return _of_two_tables(case_id, [row for row in _not_passed_on(case_id, found) if not settled(row["own"], row["own2"]) and account_identity.same_party(
        (row["peer"], row["called"]), (row["peer2"], row["called2"])) != "apart"
        and (row["moment"] == row["moment2"] or all(bank.issued(end["own"], end["number"], end["moment"]) for end in _ends(row)))])


# Rows of two own numbers are asked about by their balances alone where the two write so many alike, each less than a day apart.
RUN_BALANCES = 3


class _Stated(NamedTuple):
    """A row as ``account_identity._alike_stretch`` takes it."""
    clock: tuple
    direction: bool
    amount: Decimal


def _run_alike(case_id, bank, asked):
    """``(pairs, rows)``: rows of two own numbers, in two files or under both in one table, that no other rule asks about
    (``asked``: {flow: the own numbers beside which it is asked or joined already}), where the two books run alike and nothing tells them apart: they share
    ``RUN_BALANCES`` moving balances with side, amount and currency, less than a day apart, or a stretch of rows with time, side
    and amount (``account_identity._alike_stretch``), to the minute where one of the two writes no seconds. A balance of
    zero or of the amount itself (money that comes to an empty account) says nothing. One listing may give the day the bank
    booked a payment, the other the day it was made: rows exactly one day apart that are alike in all else, the balance and the
    number included, are asked as well where they bear a number or the books share those balances (ruling of 2026-12-29); what is paid every day
    leaves another balance. Two numbers of the bank's own, two
    counterparties, two holders, or money that went from the one number to the other make two payments. Each row counts, and is asked."""
    from . import account_identity
    base = f"""
            with legs as materialized (
              select id,self_account own,coalesce(self_name,'') holder,coalesce(currency,'') currency,amount,balance,payer_account=self_account paid,
                     trim(coalesce(trade_no,'')) number,trade_time_utc is not null utc,coalesce(trade_time_utc,trade_time) moment,
                     coalesce(case when payer_account=self_account then payee_account else payer_account end,'') peer,
                     coalesce(case when payer_account=self_account then payee_name else payer_name end,'') called
              from {_spelled(case_id, _book(case_id))} where case_id=? and amount<>0 and trade_time is not null and coalesce(self_account,'')<>''
                and self_account in (payer_account,payee_account) and coalesce(payer_account,'')<>coalesce(payee_account,'')
                and id in (select id from {_standing_flows(case_id)} where case_id=?)
            )"""
    pair = f"""select a.id one,b.id other,a.own,b.own own2,a.holder,b.holder holder2,a.number,b.number number2,a.peer,a.called,b.peer peer2,
                   b.called called2,a.paid,a.amount,a.balance,a.moment,b.moment moment2
            from legs b join (select a.* from legs a join shared using ({{keys}})) a using ({{keys}})  -- The few stand right, where an import holds them.
            where a.own<b.own and (a.currency=b.currency or a.currency='' or b.currency='') and {{near}}
            qualify count(distinct {{told}}) over (partition by a.own,b.own)>={{least}}"""
    settled = _settled_books(case_id)
    by_balance = db.q_raw(base + f""", shared as (
              select paid,utc,amount,balance from legs where balance<>0 and balance<>amount group by all
              having count(distinct own) between 2 and {account_identity.PAIR_FAN} and count(*)<={GROUP_LIMIT}
            ) """ + pair.format(keys="paid,utc,amount,balance", near="abs(epoch(a.moment)-epoch(b.moment))<86400", told="a.balance", least=RUN_BALANCES),
                          [case_id, case_id])
    by_time = db.q_raw(base.replace("with legs as materialized", "with clocked as not materialized").rstrip() + f""", legs as materialized (
              select *,date_trunc('minute',moment) minute_of from clocked where utc or moment<>date_trunc('day',moment)
            ), shared as (
              select paid,utc,amount,minute_of from legs group by all
              having count(distinct own) between 2 and {account_identity.PAIR_FAN} and count(*)<={GROUP_LIMIT}
            ) """ + pair.format(keys="paid,utc,amount,minute_of", near="""(a.moment=b.moment or second(a.moment)=0 or second(b.moment)=0)
              and coalesce(a.balance=b.balance,true)""", told="a.amount", least=account_identity.RUN_AMOUNTS), [case_id, case_id])
    by_day = db.q_raw(base + """, shared as (
              select paid,utc,amount,balance,number,peer,called from legs where balance is not null and (number<>'' or balance<>0 and balance<>amount) group by all
              having count(distinct own) between 2 and """ + f"""{account_identity.PAIR_FAN} and count(*)<={GROUP_LIMIT}
            ) """ + pair.format(keys="paid,utc,amount,balance,number,peer,called", near="abs(epoch(a.moment)-epoch(b.moment))=86400", told="a.id", least=1),
                       [case_id, case_id])
    books = defaultdict(lambda: ([], [], []))
    for kind, found in enumerate((by_balance, by_time, by_day)):
        for row in _read_ends(bank, _not_passed_on(case_id, found)):
            if (not settled(row["own"], row["own2"])
                    and account_identity.same_party((row["peer"], row["called"]), (row["peer2"], row["called2"])) != "apart"
                    and not account_identity._holder_conflict({row["holder"], row["holder2"]}) and not bank.two(*_ends(row))):
                books[row["own"], row["own2"]][kind].append(row)
    timed = {own for couple, (_, by_clock, _) in books.items() if by_clock for own in couple}
    legs, whole = defaultdict(list), set()
    for row in db.q_raw(f"""select self_account own,payer_account=self_account paid,amount,coalesce(trade_time_utc,trade_time) moment
            from {_spelled(case_id, _book(case_id))} where case_id=? and self_account in (select unnest(?::varchar[])) and amount<>0
              and trade_time is not null and self_account in (payer_account,payee_account) and coalesce(payer_account,'')<>coalesce(payee_account,'')
              and id in (select id from {_standing_flows(case_id)} where case_id=?)""", [case_id, sorted(timed), case_id]) if timed else ():
        legs[row["own"]].append(row)
    for own, rows in legs.items():
        if all(row["moment"].second == 0 for row in rows):
            whole.add(own)

    def stretch(couple):
        minute = not whole.isdisjoint(couple)
        return account_identity._alike_stretch(*([_Stated(
            (None, row["moment"].replace(second=0, microsecond=0) if minute else row["moment"]), row["paid"], row["amount"])
            for row in legs[own]] for own in couple))

    taken = []
    for couple, (by_held, by_clock, by_day) in books.items():
        alike = len({row["balance"] for row in (*by_held, *by_day)} - {0}) >= RUN_BALANCES
        taken += [*(by_held if alike else ()), *(row for row in by_day if alike or row["number"])]
        if by_clock and stretch(couple):
            taken += by_clock
    taken = [row for row in taken if row["own2"] not in asked.get(row["one"], ()) and row["own"] not in asked.get(row["other"], ())]
    taken.sort(key=lambda row: (row["own"], row["own2"], abs(row["moment"] - row["moment2"]), row["number"] != row["number2"],
                                row["peer"] != row["peer2"], row["moment"], row["one"], row["other"]))
    return _of_two_tables(case_id, taken, numbered=False)


def _of_two_tables(case_id, found, numbered=True):
    """``(pairs, rows)`` of the rows ``found`` that bear one transaction number under two own numbers (``numbered``: of two
    tables, or at two times; the rows of one second in one table are ``_two_numbers``'), or run alike: of holders that may
    be one, each beside one row of each further number."""
    from . import account_identity
    found = [row for row in found if (not numbered or import_posting_overlap.stated_trade_no({"trade_no": row["number"]}))
             and not account_identity._holder_conflict({row["holder"], row["holder2"]})]
    flows = sorted({row[side] for row in found for side in ("one", "other")})
    rows, confirmed = (_rows(case_id, flows), _confirmed(case_id, flows)) if flows else ({}, set())
    table = {flow_id: {(row["source_id"], row["member_path"]) for row in stated} for flow_id, stated in rows.items()}
    pairs, met = set(), set()
    for row in found:
        one, other = pair = row["one"], row["other"]
        # One row may be asked beside each further account it may belong to, and beside one row of it.
        ends = (one, row["own2"]), (other, row["own"])
        if (met.isdisjoint(ends) and confirmed.isdisjoint(pair) and all(
                rows.get(flow_id) and all(item["kind"] and not item["verified"] for item in rows[flow_id]) for flow_id in pair)
                and (not numbered or table[one].isdisjoint(table[other]) or row.get("moment") != row.get("moment2"))):
            met.update(ends)
            pairs.add((min(pair), max(pair)))
    return pairs, {flow_id: rows[flow_id] for pair in pairs for flow_id in pair}


def _held_apart(case_id, groups, full, links):
    """``(pairs, rows)``: what the ledger comparison leaves as several postings that may be one (``beside`` of
    ``ledger_leg_folds``), one of each asked beside the first unless the two are asked already. What one listing (a file
    under one own number) states several times is left to the import, which asks about it or proves it."""
    stated = defaultdict(lambda: defaultdict(list))
    for row in db.q_raw("""select l.beside,case when l.held is null then l.leg else l.flow_id end part,l.flow_id,f.self_account own
            from standing_ledger_leg_folds l join flows f on f.case_id=l.case_id and f.id=l.flow_id
            where l.case_id=? and l.beside is not null""", [case_id]):
        stated[row["beside"]][row["part"]].append((row["flow_id"], row["own"]))
    stated = {beside: parts for beside, parts in stated.items() if len(parts) > 1}
    if not stated:
        return set(), {}
    flows = sorted({flow_id for parts in stated.values() for part in parts.values() for flow_id, _ in part})
    rows, confirmed = _rows(case_id, flows), _confirmed(case_id, flows)
    usual = {flow_id for flow_id in flows if flow_id not in confirmed and rows.get(flow_id)
             and all(row["kind"] and not row["verified"] for row in rows[flow_id])}
    of, one = {flow_id: group for group in groups for flow_id in group["members"]}, _Classes()
    for pair in full:
        one.union(*pair)
    known = {frozenset(map(one.find, pair)) for pair in links}

    def met(left, right):
        return (one.find(left) == one.find(right) or frozenset((one.find(left), one.find(right))) in known
                or (group := of.get(left)) is not None and group is of.get(right)
                and (group["signature"][left], group["signature"][right]) in group["relation"])

    asked = set()
    for parts in stated.values():
        parts = sorted(([(flow_id, own) for flow_id, own in part if flow_id in usual] for part in parts.values()), key=lambda part: min(
            ((_stable(rows[flow_id]), flow_id) for flow_id, _ in part), default=(("",), 0)))
        parts = [part for part in parts if part]
        listings = [{(file, own) for flow_id, own in part for file in _files(rows, [flow_id])} for part in parts]
        for at, part in enumerate(parts):
            for before in range(at):
                if listings[at].isdisjoint(listings[before]):
                    if not any(met(left, right) for left, _ in parts[before] for right, _ in part):
                        # Of one own number where both state it, so that the two rows read alike.
                        pair = min(product(parts[before], part), key=lambda pair: (
                            pair[0][1] != pair[1][1], *((_stable(rows[flow_id]), flow_id) for flow_id, _ in pair)))
                        asked.add((min(pair[0][0], pair[1][0]), max(pair[0][0], pair[1][0])))
                    break
    return asked, {flow_id: rows[flow_id] for pair in asked for flow_id in pair}


def _copies_told_two(case_id, copies, rows):
    """The pairs of each record printed under several numbers of one account (``_one_account``) of which the user answered
    two rows as two: ``_resolve`` weighs them as any pair a rule joins, so that the answer stands and is asked again."""
    if not copies or not db.q_raw("select 1 from same_side_decisions where case_id=? and verdict='separate' limit 1", [case_id]):
        return set()
    record_of = {flow_id: index for index, record in enumerate(copies) for flow_id, _ in record}
    standing, cliques, _ = _standing(case_id, {flow_id: rows[flow_id] for flow_id in record_of})
    apart = {tuple(sorted(pair)) for pair, (verdict, _, _) in standing.items() if verdict == "separate"}
    for _, _, flows in cliques:
        apart.update(combinations(sorted(flows), 2))
    told = {record_of[left] for left, right in apart if record_of[left] == record_of[right]}
    return {pair for index in told for pair in combinations(sorted(flow_id for flow_id, _ in copies[index]), 2)}


def _with_links(groups, full, partial, rows, together=()):
    """Groups joined by related-number links (F47): each connected set of flows is one group.

    Signatures keep the fact group they came from, so two flows of two fact
    groups never relate by their signatures; a flow only a link brings has a
    signature of its own. ``links``: the partial pairs and the relation each
    is pending as; ``rule``: the full pairs, one payment by rule. ``together``: sets of flows asked about as one group.
    """
    joined = _Classes()
    for group in groups:
        for flow_id in group["members"]:
            joined.union(group["members"][0], flow_id)
    for left, right in full | partial.keys():
        joined.union(left, right)
    for flows in together:
        first = min(flows)
        for flow_id in flows:
            joined.union(first, flow_id)
    parts = defaultdict(list)
    for index, group in enumerate(groups):
        parts[joined.find(group["members"][0])].append((index, group))
    linked, ruled = defaultdict(dict), defaultdict(set)
    for pair, relation in partial.items():
        linked[joined.find(pair[0])][frozenset(pair)] = relation
    for pair in full:
        ruled[joined.find(pair[0])].add(pair)
    for root in (*linked, *ruled):
        parts.setdefault(root, [])
    merged = []
    for root, found in parts.items():
        members = sorted(joined.members(root))
        signature, relation = {}, {}
        for index, group in found:
            signature.update({flow_id: (index, value) for flow_id, value in group["signature"].items()})
            relation.update({((index, left), (index, right)): value for (left, right), value in group["relation"].items()})
        for flow_id in members:
            signature.setdefault(flow_id, ("link", flow_id))
        identities = sorted({row["identity"] for flow_id in members for row in rows[flow_id]})
        merged.append({"members": members, "signature": signature, "relation": relation,
                       "key": hashlib.sha256(json.dumps(identities).encode()).hexdigest()[:32],
                       "links": linked.get(root, {}), "rule": ruled.get(root, set())})
    return merged


def _pair_relation(group, left, right, rows=None):
    """The pending relation of two members, or None. ``rows`` is no longer read (v6 has no ``historical``)."""
    return group["links"].get(frozenset((left, right))) or group["relation"].get(
        (group["signature"][left], group["signature"][right]))


def _decisions(case_id):
    """Every decision, in order, with the original rows of each side (``group``: all of them)."""
    decisions = {row["decision_id"]: {**row, "left": set(), "right": set(), "group": set()} for row in db.q_raw(
        """select decision_id,seq,verdict,actor,created_at_utc,supersedes,coalesce(scope,'pair') as scope
           from same_side_decisions where case_id=? order by seq""", [case_id])}
    for row in db.q_raw("""select decision_id,side,source_sha256,source_size,member_path,member_sha256,source_row
            from same_side_decision_members where case_id=?""", [case_id]):
        if row["decision_id"] in decisions and row["side"] in ("left", "right", "group"):
            decisions[row["decision_id"]][row["side"]].add(
                (row["source_sha256"], int(row["source_size"]), row["member_path"], row["member_sha256"], int(row["source_row"])))
    return sorted(decisions.values(), key=lambda item: item["seq"])


# Why a standing decision does not apply now (shown in the modal).
DORMANT = {
    "absent": "原行目前不在本案有效记录中，补回后自动生效",
    "ambiguous": "一侧的原行现分属多条记录，须重新认定",
    "same_flow": "两侧原行现已是同一条记录",
    "other_group": "两条记录现已不在同一待核组",
    "event": "参考号已确认为事件，按事件计",
    "proved": "账本余额已逐笔证明这是不同的付款，不能并为同一笔",
    "conflict": "与编号逐段不同的记录或“不是同一笔”的认定相冲突，须先撤回那项认定",
}


def _standing(case_id, rows):
    """``(standing, cliques, notes)`` from the decisions no later one replaced (``supersedes``).

    ``standing``: ``{frozenset((flow, flow)): (verdict, decision id, seq)}``,
    the latest pair fact about two current flows, "open" left out.
    ``cliques``: ``[(decision id, seq, flows)]`` of group verdicts, over the
    flows holding their rows now. A side names a flow when its original rows
    lie on exactly one flow of the pending candidates now (M6); otherwise the
    fact is dormant and ``notes`` says why: ``{decision id: (reason, verdict,
    flows it touches)}``.

    A stored row is the row of that full identity while it exists, as before
    (review of e1ad329): byte-identical members of one archive are other
    rows, never this one. Only a row whose full identity no longer exists
    (withdrawn and added again in another container or by the directory
    entry, or restored from a package) is found through the rows of the same
    member bytes (member digest and physical row; the digest fixes the size,
    which the stored format does not carry), each of them then holding it
    (recheck of 99d0198, item 7 follow-up C). A side is ambiguous when its
    rows now lie on different flows; two sides sharing a flow are dormant,
    never expanded over their copies.
    """
    owner, copies = defaultdict(set), defaultdict(set)
    for flow_id, found in rows.items():
        for row in found:
            owner[row["identity"]].add(flow_id)
            copies[row["identity"][3], row["identity"][4]].add(flow_id)
    decisions = _decisions(case_id)
    stored = {identity for decision in decisions for side in ("left", "right", "group") for identity in decision[side]}
    existing = _existing(case_id, stored - owner.keys())

    def holders(identities):
        """The flows holding each of these rows now, one set per row held anywhere."""
        found = set()
        for identity in identities:
            held = owner.get(identity) or (copies.get((identity[3], identity[4])) if identity not in existing else None)
            if held:
                found.add(frozenset(held))
        return found

    replaced = {decision["supersedes"] for decision in decisions if decision["supersedes"]}
    standing, cliques, notes = {}, [], {}
    for decision in decisions:
        if decision["decision_id"] in replaced or decision["verdict"] == "open":
            continue
        if decision["scope"] == "group":
            flows = sorted(set().union(*holders(decision["group"])))
            if len(flows) > 1:
                cliques.append((decision["decision_id"], decision["seq"], flows))
            elif flows:
                notes[decision["decision_id"]] = ("absent", decision["verdict"], flows)
            continue
        held = [holders(decision[side]) for side in ("left", "right")]
        sides = [set().union(*found) for found in held]
        touched = sorted(sides[0] | sides[1])
        if not sides[0] or not sides[1]:
            reason = "absent"
        elif len(held[0]) > 1 or len(held[1]) > 1:
            reason = "ambiguous"
        elif sides[0] & sides[1]:
            reason = "same_flow"
        else:
            for left in sides[0]:
                for right in sides[1]:
                    standing[frozenset((left, right))] = (decision["verdict"], decision["decision_id"], decision["seq"])
            continue
        if touched:
            notes[decision["decision_id"]] = (reason, decision["verdict"], touched)
    return standing, cliques, notes


def _existing(case_id, identities):
    """Those of these stored row identities that an active source of the case still holds."""
    if not identities:
        return set()
    wanted = sorted(identities)
    return {(row["source_sha256"], int(row["source_size"]), row["member_path"], row["member_sha256"], int(row["source_row"]))
            for row in db.q_raw("""
        select s.sha256 source_sha256,s.size_bytes source_size,r.member_path,m.sha256 member_sha256,r.source_row
        from (select unnest(?::varchar[]) k_sha,unnest(?::bigint[]) k_size,unnest(?::varchar[]) k_path,
                     unnest(?::varchar[]) k_member,unnest(?::bigint[]) k_row) k
        join import_sources s on s.case_id=? and s.sha256=k.k_sha and s.size_bytes=k.k_size
        join import_source_operations op on op.case_id=s.case_id and op.source_id=s.source_id and op.active
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.member_path=k.k_path
            and r.source_row=k.k_row
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            and m.sha256=k.k_member""", [*map(list, zip(*wanted)), case_id])}


class _Apart:
    """Flows told apart: pairs, and group verdicts over the classes the flows had then."""

    def __init__(self):
        self.pairs = {}
        self.cliques = []
        self.of = defaultdict(list)
        self.runs = {}

    def add_pair(self, left, right, decision_id):
        self.pairs[frozenset((left, right))] = decision_id

    def add_clique(self, decision_id, roots):
        for flow_id in roots:
            self.of[flow_id].append(len(self.cliques))
        self.cliques.append((decision_id, roots))

    def proved(self, left, right):
        """Whether the balances of one file prove these two rows of it two payments (``_proved_apart``)."""
        return left != right and not self.runs.get(left, frozenset()).isdisjoint(self.runs.get(right, ()))

    def between(self, left, right):
        """The decision telling two flows apart, or None."""
        found = self.pairs.get(frozenset((left, right)))
        if found:
            return found
        for index in self.of.get(left, ()):
            decision_id, roots = self.cliques[index]
            if right in roots and roots[left] != roots[right]:
                return decision_id
        return None


def _confirmed(case_id, flow_ids):
    return {row["flow_id"] for row in db.q_raw(
        "select flow_id from event_members where case_id=? and status='confirmed' and flow_id in (select unnest(?::bigint[]))",
        [case_id, sorted(flow_ids)])} if flow_ids else set()


def _trades(rows):
    return {row["trade"] for row in rows}


def _one_line(steps):
    """Whether these ``(balance before, balance after)`` make one line that takes each step once, in some order."""
    turns, joined = defaultdict(int), _Classes()
    for before, after in steps:
        turns[before] -= 1
        turns[after] += 1
        joined.union(before, after)
    return all(abs(turn) < 2 for turn in turns.values()) and sum(map(abs, turns.values())) <= 2 and len(set(map(joined.find, turns))) == 1


def _proved_apart(case_id, flow_ids):
    """``{flow: runs}``: rows alike of one file, own account, second, side and amount whose balances prove each a payment of
    its own: they follow one another by that amount, or with every other row the file holds of that second. No answer
    about a row matched with one of them makes two of them one. Every file's own balances count, whichever came first."""
    from .services import import_reprints
    if not flow_ids:
        return {}

    def written(flow_ids):
        """``{(file, account, currency, second): {flow: (side, amount, balance)}}``."""
        priors = {row["flow_id"]: row for row in db.q_raw(f"""select id flow_id,{",".join(import_reprints.FIELDS)},trade_time_utc from flows
            where case_id=? and id in (select unnest(?::bigint[])) and amount<>0 and self_account in (payer_account,payee_account)
              and coalesce(payer_account,'')<>coalesce(payee_account,'')""", [case_id, sorted(flow_ids)])}
        member = {(row["source_id"], row["source_row"]): row["member_path"] for row in db.q_raw("""select l.source_id,l.source_row,r.member_path
            from flow_sources l join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
            where l.case_id=? and l.flow_id in (select unnest(?::bigint[]))""", [case_id, sorted(priors)])}
        found = defaultdict(dict)
        for flow, entries in import_reprints._stating(case_id, priors, priors, ()).items():
            for place, row in entries:
                balance = None if row["balance"] in (None, "") else Decimal(str(row["balance"]))
                found[place[0], member[place], row["self_account"], row["currency"], row["trade_time"], row["trade_time_utc"]].setdefault(
                    flow, (row["payer_account"] == row["self_account"], abs(Decimal(str(row["amount"]))), balance))
        return found

    found, alike, rest = defaultdict(set), defaultdict(list), set()
    for place, listed in written(flow_ids).items():
        for flow, (paid, amount, balance) in listed.items():
            if balance is not None:
                alike[place, paid, amount].append((balance, flow))
    for run, listed in alike.items():
        said = sorted(balance for balance, _ in listed)
        if len(said) > 1 and all(after - before == run[2] for before, after in zip(said, said[1:])):
            for _, flow in listed:
                found[flow].add(run)
        elif len(set(said)) == len(said) > 1:
            # Two rows that leave one balance may be one, however the rows between them came back to it.
            rest.add(run)
    if rest:
        sources, accounts, times = (sorted({place[at] for place, *_ in rest}) for at in (0, 2, 4))
        beside = {row["id"] for row in db.q_raw("""select distinct f.id from flows f join flow_sources l on l.case_id=f.case_id and l.flow_id=f.id
            where f.case_id=? and l.source_id in (select unnest(?::varchar[])) and f.self_account in (select unnest(?::varchar[]))
              and f.trade_time in (select unnest(?::timestamp[]))""", [case_id, sources, accounts, times])}
        whole = written(beside)
        for run in rest:
            steps = whole.get(run[0], {}).values()
            if all(balance is not None for *_, balance in steps) and _one_line(
                    [(balance + amount if paid else balance - amount, balance) for paid, amount, balance in steps]):
                for _, flow in alike[run]:
                    found[flow].add(run)
    return found


def _conflicts(rows, classes, left, right, apart):
    """``(reason, decision ids)`` why joining the classes of two flows would be wrong, or ``None``.

    ``proved``: two of their flows are payments that the balances of one file prove two (``_proved_apart``);
    ``separate``: a verdict tells two of their flows apart (that verdict);
    ``distinct``: two of their flows state numbers that differ part by part
    (the "same" verdicts that formed the two classes).
    """
    for x in classes.members(left):
        for y in classes.members(right):
            if decision_id := apart.between(x, y):
                return "separate", [decision_id]
            if apart.proved(x, y):
                return "proved", []
            if frozenset((x, y)) not in classes.linked and _flow_relation(rows[x], rows[y]) == "distinct":
                roots = {classes.find(left), classes.find(right)}
                return "distinct", [decision_id for decision_id, first, _ in classes.joined if classes.find(first) in roots]
    return None


def _told_two(case_id, rows, standing, cliques, pairs, copied=frozenset()):
    """``told(x, y)``: whether the user answered these two flows as two payments, which no later file undoes (ruling of
    2026-12-26), and ``renewed(x, y)``: whether a row that answer did not know states either now. ``pairs``: the rule's;
    ``copied``: those of them that only ``_copies_told_two`` adds, which no rule had joined."""
    apart = {pair: decision_id for pair, (verdict, decision_id, _) in standing.items() if verdict == "separate"}
    if not pairs or not (apart or cliques):
        return (lambda x, y: False), (lambda x, y: False)
    known = {decision["decision_id"]: decision["left"] | decision["right"] | decision["group"] for decision in _decisions(case_id)}
    balances = {row["id"]: row["balance"] for row in db.q_raw(
        "select id,balance from flows where case_id=? and id in (select unnest(?::bigint[]))", [case_id, sorted({flow for pair in pairs for flow in pair})])}

    joined = _Classes()
    for left, right in pairs:
        joined.union(left, right)

    def fresh(decision_id, *flows):
        return any(row["identity"] not in known[decision_id] for flow in flows for row in rows[flow])

    def proved_then(decision_id, x, y):
        """Whether the rows of a group answer showed one number and one balance: a rule had joined the two before it."""
        seen = [[row for row in rows[flow] if row["identity"] in known[decision_id]] for flow in (x, y)]
        trades = [{row["trade"] for row in side if row["trade"]} for side in seen]
        if _numbers_differ(*seen):
            return False  # Another number of theirs differed, so they were asked (``_one_account``).
        return bool(trades[0] & trades[1]) and balances.get(x) is not None and balances.get(x) == balances.get(y)

    before = {}

    def joined_then(decision_id, x, y):
        """Whether rules had joined the two by rows that answer knew: a new row elsewhere tells nothing of them."""
        if decision_id not in before:
            before[decision_id] = _Classes()
            for left, right in pairs - copied:
                if not fresh(decision_id, left, right):
                    before[decision_id].union(left, right)
        return before[decision_id].find(x) == before[decision_id].find(y)

    def answers(x, y):
        return [found for found in (apart.get(frozenset((x, y))), *(
            decision_id for decision_id, _, flows in cliques if x in flows and y in flows)) if found]

    def undone(decision_id, x, y):
        # The new row may be a flow of its own that the rule joins with both.
        return not proved_then(decision_id, x, y) and (fresh(decision_id, x, y) or (
            fresh(decision_id, *joined.members(x), *joined.members(y)) and not joined_then(decision_id, x, y)))

    def told(x, y):
        return frozenset((x, y)) in apart or any(undone(found, x, y) for found in answers(x, y))
    # Answered again after the later file, by the pair or by its group, it is settled: that answer knew every row.
    return told, lambda x, y: all(fresh(found, x, y) for found in answers(x, y))


def _alike_listed(case_id, groups, pairs, cliques=()):
    """``{couple of own numbers: the asked pairs one answer decides}`` for the couples ``pairs`` stand in, where one table lists
    nearly the same rows under two own numbers (coordinator rulings of 2026-12-29): ``ALIKE_SHARE`` of either's rows stand in the
    other, cell for cell but for the own number, and no two rows are alike but for two different transaction numbers. A row
    one day from the other's, alike in all else with its balance, is that row: one listing gives the day of the payment, the other
    the day it was booked. Rows that stand as often in either go along where each is asked beside one of the other's; whether the two of one list
    are one payment stays a question of its own. An odd one is no copy of
    anything, and keeps its own question."""
    members = {flow_id for group in groups if len(group["members"]) <= GROUP_LIMIT for flow_id in group["members"]}
    own = {row["id"]: row["own"] for row in db.q_raw("""select id,self_account own from flows where case_id=? and coalesce(self_account,'')<>''
        and id in (select unnest(?::bigint[]))""", [case_id, sorted(members | {flow_id for pair in pairs for flow_id in pair})])}
    couples = {couple for pair in pairs if len(couple := frozenset(map(own.get, pair)) - {None}) == 2}
    keys = sorted(set().union(*couples))
    if not keys:
        return {}
    listed, tables, cells = defaultdict(Counter), defaultdict(set), {}
    for row in db.q_raw("""select id,self_account own,trim(coalesce(trade_no,'')) number,trade_time,trade_time_utc,amount,balance,coalesce(currency,'') currency,
              payer_account=self_account paid,case when payer_account=self_account then payee_account else payer_account end peer
            from ledger_book_flows where case_id=? and self_account in (select unnest(?::varchar[]))""", [case_id, keys]):
        flow_id, key, *cells[row["id"]] = row.values()
        cells[flow_id] = tuple(cells[flow_id])
        listed[key][cells[flow_id]] += 1
    for row in db.q_raw("""select distinct f.self_account own,fs.source_id,r.member_path from flows f join flow_sources fs on fs.case_id=f.case_id and fs.flow_id=f.id
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row and r.disposition in ('imported','duplicate')
            where f.case_id=? and f.self_account in (select unnest(?::varchar[]))""", [case_id, keys]):
        tables[row["own"]].add((row["source_id"], row["member_path"]))
    found, beside = {}, {}
    for couple in couples:
        ours, theirs = (listed[key] for key in couple)
        odd, shifted = (ours - theirs, theirs - ours), set()
        for cell in odd[0]:
            number, at, utc, _, balance, *_ = cell
            for step in (datetime.timedelta(days=1), datetime.timedelta(days=-1)) if balance is not None and (number or balance) and at is not None else ():
                other = number, at + step, utc and utc + step, *cell[3:]
                if (ours[cell], theirs[cell], theirs[other], ours[other]) == (1, 0, 1, 0) and shifted.isdisjoint({cell, other}):
                    shifted |= {cell, other}
                    beside[couple, cell], beside[couple, other] = other, cell
        numbers = [defaultdict(set), defaultdict(set)]
        for held, odd in zip(numbers, odd):
            for number, *rest in odd:
                held[tuple(rest)].add(number)
        if (tables[min(couple)] == tables[max(couple)] and (ours & theirs).total() + len(shifted) // 2 >= ALIKE_SHARE * max(ours.total(), theirs.total())
                and not any(numbers[0][rest] - {""} and numbers[1][rest] - {""} for rest in numbers[0].keys() & numbers[1].keys())):
            found[couple] = set()
    asked, clumps = set(), defaultdict(lambda: defaultdict(set))
    for group in groups:
        if len(group["members"]) > GROUP_LIMIT:
            continue
        for left, right in combinations(sorted(group["members"]), 2):
            couple, pair = frozenset((own.get(left), own.get(right))), frozenset((left, right))
            if (cells.get(left) is None or cells.get(right) is None or _pair_relation(group, left, right) is None
                    or any(left in flows and right in flows for _, _, flows in cliques)):
                continue
            asked.add(pair)
            if couple not in found:
                continue
            if beside.get((couple, cells[left])) == cells[right]:
                found[couple].add(pair)
            elif cells[left] == cells[right] and len(times := {listed[key][cells[left]] for key in couple}) == 1:
                if times == {1}:
                    found[couple].add(pair)
                else:
                    for flow_id in pair:
                        clumps[couple, cells[left]][own[flow_id]].add(flow_id)
    for (couple, cell), rows in clumps.items():
        ours, theirs = (sorted(rows[key]) for key in sorted(couple))
        if not len(ours) == len(theirs) == listed[min(couple)][cell]:
            continue
        linked = {pair for pair in map(frozenset, product(ours, theirs)) if pair in asked}
        if len(linked) == len(ours) and len(frozenset().union(*linked)) == 2 * len(ours):
            found[couple] |= linked
    return found


def _alike_by_kind(case_id, groups, pairs, cliques=()):
    """``{couple of lists: the asked pairs one answer decides}`` for the couples ``pairs`` stand in, where two files write one
    amount and side each under numbers of unlike kinds (``_two_of_a_kind``; coordinator ruling of 2026-12-29), or beside two
    counterparties (``_two_named``). A list is what one table writes under one own number. ``ALIKE_SHARE`` of either's rows in the days
    both cover are listed by both or stand in such a pair, each row in one alone: a
    row that may be either of two keeps its own question, as do the pairs of files that share fewer."""
    asked = {frozenset(pair) for group in groups if len(group["members"]) <= GROUP_LIMIT for pair in combinations(sorted(group["members"]), 2)
             if _pair_relation(group, *pair) is not None and not any(pair[0] in flows and pair[1] in flows for _, _, flows in cliques)}
    if not (pairs := asked.intersection(pairs)):
        return {}
    stated, places = {}, defaultdict(set)
    for row in db.q_raw("""select f.id,f.self_account own,trim(coalesce(f.trade_no,'')) number,f.amount,coalesce(f.currency,'') currency,f.payer_account=f.self_account paid,
              coalesce(f.trade_time_utc,f.trade_time) moment,
              fs.source_id,r.member_path from ledger_book_flows f join flow_sources fs on fs.case_id=f.case_id and fs.flow_id=f.id
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            where f.case_id=? and f.id in (select unnest(?::bigint[]))""", [case_id, sorted({flow_id for pair in asked for flow_id in pair})]):
        stated[row["id"]] = row["number"], (row["amount"], row["currency"], row["paid"]), row["moment"]
        places[row["id"]].add((row["source_id"], row["member_path"], row["own"]))
    from .services import import_reprints
    alike = {pair for pair in asked if pair <= stated.keys() and len({stated[flow_id][1] for flow_id in pair}) == 1}
    moments = {pair for pair in alike if len({stated[flow_id][2] for flow_id in pair}) == 1
               and _number_text(*(stated[flow_id][0] for flow_id in pair)) != "distinct"}
    prints = import_reprints.stating(case_id, sorted({flow_id for pair in moments for flow_id in pair}))
    named = {pair for pair in moments if _named_two(*(prints.get(flow_id, ()) for flow_id in pair))}

    def lists(pair):
        """The couples of lists that a pair of rows of one amount and side stands in, by two numbers or, at one moment, by two counterparties."""
        if pair not in alike or pair not in named and _number_text(*(stated[flow_id][0] for flow_id in pair)) != "distinct":
            return set()
        ours, theirs = (places[flow_id] for flow_id in pair)
        if pair not in named and len(ours) + len(theirs) > 2:
            return set()
        return {frozenset((one, other)) for one in ours for other in theirs if one[:2] != other[:2]}
    couples = set().union(*map(lists, pairs))
    found = defaultdict(set)
    for pair in asked if couples else ():
        for couple in lists(pair) & couples:
            found[couple].add(pair)
    kinds = _number_kinds(case_id, {flow_id for alike in found.values() for pair in alike for flow_id in pair})
    whole, listed = {}, _common_rows(case_id, found)
    for couple, alike in found.items():
        alike = {pair for pair in alike if not _two_of_a_kind(*(kinds.get(flow_id) for flow_id in pair))}
        met = Counter(flow_id for pair in alike for flow_id in pair)
        alike = {pair for pair in alike if all(met[flow_id] == 1 for flow_id in pair)}
        ours, theirs, common = listed.get(couple, (0, 0, 0))
        if alike and common + len(alike) >= ALIKE_SHARE * max(ours, theirs):
            whole[couple] = alike
    return whole


def _of_one_page(case_id, groups, pairs, cliques=()):
    """``{(member digest, header row): the asked pairs one answer decides}`` for the rows one page prints again from the end of the
    page before (``import_reprints.page_heads``), of the pages ``pairs`` stand on."""
    mark = f"$.{import_posting_overlap.NUMBER_QUESTION}"
    found = defaultdict(set)
    for row in db.q_raw(f"""
            with marked as (select fs.flow_id,unnest(string_split(json_extract_string(r.details_json,?),' ')) said from import_records r
              join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
              join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
              where r.case_id=? and r.disposition in ('imported','duplicate') and contains(r.details_json,':{import_posting_overlap.SAME_PAGE}')),
            named as (select distinct flow_id asked,split_part(said,':',1) sha,try_cast(split_part(said,':',2) as bigint) source_row,split_part(said,':',3) page
              from marked where starts_with(split_part(said,':',3),'{import_posting_overlap.SAME_PAGE}'))
            select distinct n.asked,n.sha,n.page,fs.flow_id from named n
            join import_members m on m.case_id=? and m.sha256=n.sha
            join import_records r on r.case_id=m.case_id and r.source_id=m.source_id and r.member_path=m.member_path and r.source_row=n.source_row
            join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active""", [mark, case_id, case_id]):
        if row["asked"] != row["flow_id"]:
            found[row["sha"], row["page"]].add(frozenset((row["asked"], row["flow_id"])))
    found = {page: alike for page, alike in found.items() if not alike.isdisjoint(pairs)}
    asked = {frozenset(pair) for group in groups if found and len(group["members"]) <= GROUP_LIMIT for pair in combinations(sorted(group["members"]), 2)
             if _pair_relation(group, *pair) is not None and not any(pair[0] in flows and pair[1] in flows for _, _, flows in cliques)}
    return {page: alike & asked for page, alike in found.items()}


def _one_answer(case_id, groups, pairs, cliques):
    """The sets of asked pairs that one answer each decides: by one table (``_alike_listed``), by two files (``_alike_by_kind``),
    by one page (``_of_one_page``)."""
    return [*_alike_listed(case_id, groups, pairs, cliques).values(), *_alike_by_kind(case_id, groups, pairs, cliques).values(),
            *_of_one_page(case_id, groups, pairs, cliques).values()] if pairs else []


def _together(case_id, groups, rows, classes, apart, standing, cliques, pairs):
    """``{pair: every pair one answer about it decides}``, itself among them (rulings of 2026-12-29 and 30).

    An open question goes with the others that are open now between the same two lists (``_one_answer``). The answer is stored for
    each of them, so a pair that comes later is asked. An answer, taken back or changed on any of its pairs, is so on all.
    """
    acts = {decision["decision_id"]: decision["created_at_utc"] for decision in _decisions(case_id)}
    given = defaultdict(set)
    for pair, (_, decision_id, _) in standing.items():
        given[acts[decision_id]].add(pair)

    def is_open(pair):
        return pair not in standing and _judged(rows, classes, *sorted(pair), apart) is None
    unanswered = {pair for pair in pairs if is_open(pair)}
    found = {pair: given[acts[standing[pair][1]]] if pair in standing else {pair} for pair in pairs}
    for alike in _one_answer(case_id, groups, unanswered, cliques):
        alike = {pair for pair in alike if is_open(pair)}
        for pair in alike & unanswered:
            found[pair] = found[pair] | alike
    return found


def _covered(case_id, rows, together):
    """``{(left, right): {covers_rows, covers_accounts, covers_amounts}}`` for the listed pairs whose answer decides others as well
    (``_together``). The accounts where one table lists both rows, none where two files do."""
    together = {pair: alike for pair, alike in together.items() if len(alike) > 1}
    flows = {row["id"]: row for row in db.q_raw("""select id,coalesce(nullif(raw_self_account,''),self_account) raw,coalesce(currency,'') currency,amount
        from ledger_book_flows where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, sorted({flow_id for alike in together.values() for pair in alike for flow_id in pair})])}
    found, summed = {}, {}
    for pair, alike in together.items():
        left, right = sorted(pair)
        if (key := frozenset(alike)) not in summed:
            amounts = defaultdict(Decimal)
            for one in alike:
                if (row := flows.get(min(one))) and row["amount"] is not None:
                    amounts[row["currency"]] += row["amount"]
            summed[key] = {currency: format(amounts[currency], "f") for currency in sorted(amounts)}
        one_table = not {row["identity"][:4] for row in rows[left]}.isdisjoint(row["identity"][:4] for row in rows[right])
        found[left, right] = {"covers_rows": len(alike), "covers_amounts": summed[key],
                              "covers_accounts": [*dict.fromkeys(flows[flow_id]["raw"] for flow_id in (left, right))] if one_table else None}
    return found


def _resolve(case_id, groups, rows):
    """Apply the standing facts in the order given: ``(classes, apart, standing, notes)``.

    ``classes`` joins the flows judged one payment: a "same" that conflicts
    with the classes and separations formed so far, or touches a confirmed
    event member (the event counts first), stays unapplied and is noted. A
    group verdict tells apart the flows of different classes it held then.
    A rule that would join two flows the user told apart joins nothing: the
    answer stands and the pair is asked again (``classes.contested``).
    """
    standing, cliques, notes = _standing(case_id, rows)
    in_group = {flow_id: group for group in groups for flow_id in group["members"]}
    confirmed = _confirmed(case_id, in_group)
    classes, apart = _Classes(), _Apart()
    apart.runs = _proved_apart(case_id, in_group)
    vouched = _vouched(case_id, {flow_id for group in groups if "shared" in group.get("links", {}).values() for flow_id in group["members"]})
    # Two observations of one payment a related number links (F47 ruling
    # item 4) are one by rule, before any answer: no answer is asked of them.
    told, renewed = _told_two(case_id, rows, standing, cliques, {pair for group in groups for pair in group.get("rule", ())},
                              {pair for group in groups for pair in group.get("copied", ())})
    for group in groups:
        classes.linked.update(frozenset(pair) for pair in (*group.get("rule", ()), *group.get("links", ())))
        # By the original rows, so that a payment that may be either of two joins the same one whatever the order of import.
        for left, right in sorted(group.get("rule", ()), key=lambda pair: sorted((_stable(rows[flow]), flow) for flow in pair)):
            if classes.find(left) != classes.find(right) and any(
                    told(x, y) for x in classes.members(left) for y in classes.members(right)):
                pair = frozenset((left, right))
                group["links"] = {**group.get("links", {}), pair: _pair_relation(group, left, right) or "related"}
                if renewed(left, right):
                    classes.contested.add(pair)
                continue
            classes.union(left, right)
            classes.placed |= {left, right}
    for group in groups:
        for pair, relation in group.get("links", {}).items():
            if relation == "shared":
                # The question stands for every row the rule reads as one with either end and that writes its number.
                left, right = pair
                classes.linked.update(frozenset((x, y)) for x in classes.members(left) if _trades(rows[x]) == _trades(rows[left])
                                      for y in classes.members(right) if _trades(rows[y]) == _trades(rows[right]))
                classes.linked.update(frozenset((x, y)) for x in classes.members(left) for y in classes.members(right)
                                      if (x in vouched) != (y in vouched))
    facts = sorted([(seq, "pair", pair, verdict, decision_id) for pair, (verdict, decision_id, seq) in standing.items()]
                   + [(seq, "group", flows, "separate", decision_id) for decision_id, seq, flows in cliques],
                   key=lambda item: item[0])
    applied, twins = set(), _twins(case_id) if any(verdict == "separate" for *_, verdict, _ in facts) else None
    for _, scope, subject, verdict, decision_id in facts:
        if scope == "group":
            roots = {flow_id: classes.find(flow_id) for flow_id in subject}
            told = Counter(twins.leg.get(flow_id) for flow_id in subject)
            apart.add_clique(decision_id, {**{twin: roots[flow_id] for flow_id in subject if told[twins.leg.get(flow_id)] == 1
                                              for twin in twins.of(flow_id)}, **roots})
            continue
        left, right = sorted(subject)
        if verdict == "separate":
            apart.add_pair(left, right, decision_id)
            # The same two postings under another own number of the account: one answer tells both.
            if twins.leg.get(left) != twins.leg.get(right):
                for pair in product(twins.of(left), twins.of(right)):
                    if frozenset(pair) != frozenset(subject):
                        apart.add_pair(*pair, decision_id)
            continue
        reason = ("other_group" if in_group.get(left) is None or in_group.get(left) is not in_group.get(right) else
                  "event" if left in confirmed or right in confirmed else
                  {"proved": "proved"}.get(found[0], "conflict") if (found := _conflicts(rows, classes, left, right, apart)) else None)
        if reason:
            notes.setdefault(decision_id, (reason, verdict, [left, right]))
        else:
            classes.union(left, right)
            classes.joined.append((decision_id, left, right))
            applied.add(decision_id)
    # A verdict read on several copies of its rows that applies to one of them is in effect.
    return classes, apart, standing, {key: value for key, value in notes.items() if key not in applied}


def _joined_by_twins(case_id, classes, left, right):
    """The answers "same" about the same two postings, given under another own number of the account."""
    twins = _twins(case_id)
    legs = {twins.leg.get(left), twins.leg.get(right)}
    return [decision_id for decision_id, *pair in classes.joined if None not in legs and {twins.leg.get(flow_id) for flow_id in pair} == legs]


class _Twins(NamedTuple):
    """The rows that the ledger comparison counts as one posting, of those it leaves beside another (``beside``)."""
    leg: dict
    members: dict

    def of(self, flow_id):
        return self.members.get(self.leg.get(flow_id), (flow_id,))


def _twins(case_id):
    leg, members = {}, defaultdict(list)
    for row in db.q_raw("""select flow_id,leg from standing_ledger_leg_folds
            where case_id=? and held is null and beside is not null order by flow_id""", [case_id]):
        leg[row["flow_id"]] = row["leg"]
        members[row["leg"]].append(row["flow_id"])
    return _Twins(leg, members)


def _judged(rows, classes, left, right, apart):
    """``same``, ``separate``, ``excluded`` or ``None`` (open) for one pair.

    A pair a later file speaks against the user's "separate" for is open again, and counts as answered.
    ``excluded``: the user judged one of them the same payment as a record
    whose number differs from the other's part by part, or the balances of one
    file prove the two payments they were matched with, or a rule matched the
    two with two payments of one file, so the pair can no longer be one
    payment and asks nothing.
    """
    if classes.find(left) == classes.find(right):
        return "same"
    if frozenset((left, right)) in classes.contested:
        return None
    found = _conflicts(rows, classes, left, right, apart)
    if found is None and {left, right} <= classes.placed and _files(rows, [left]).isdisjoint(_files(rows, [right])) and not (
            _files(rows, classes.members(left)).isdisjoint(_files(rows, classes.members(right)))):
        # One file states both payments, and each of these rows was matched with one of them by the count.
        return "excluded"
    return None if found is None else {"separate": "separate", "distinct": "excluded", "proved": "excluded"}[found[0]]


def _withdrawable(standing, left, right, judged):
    """Whether the pair's own answer is what decides it (not a chain of others or a group verdict, L11)."""
    return judged in ("same", "separate") and standing.get(frozenset((left, right)), (None,))[0] == judged


def _open_left(group, rows, classes, apart):
    """Whether an oversized group still holds an open pair (its pairs are never stored)."""
    roots = defaultdict(list)
    for flow_id in group["members"]:
        roots[classes.find(flow_id)].append(flow_id)
    if len(roots) < 2:
        return False
    if not classes.contested.isdisjoint(group["links"]):
        return True
    # One group verdict covering every class, each under its own class then.
    for _, snapshot in apart.cliques:
        seen = [{snapshot[flow_id] for flow_id in members if flow_id in snapshot} for members in roots.values()]
        single = [next(iter(found)) for found in seen if len(found) == 1]
        if all(seen) and len(set(single)) == len(single):
            return False
    if any(_judged(rows, classes, *sorted(pair), apart) is None for pair in group.get("links", ())):
        return True
    signatures = defaultdict(set)
    for root, members in roots.items():
        for flow_id in members:
            signatures[root].add(group["signature"][flow_id])
    found = sorted(roots)
    for index, left in enumerate(found):
        for right in found[index + 1:]:
            if (any((x, y) in group["relation"] for x in signatures[left] for y in signatures[right])
                    and _judged(rows, classes, left, right, apart) is None):
                return True
    return False


def _any_open(group, rows, classes, apart):
    """Whether a group holds a pair no answer decides."""
    if len(group["members"]) > GROUP_LIMIT:
        return _open_left(group, rows, classes, apart)
    return any(_judged(rows, classes, left, right, apart) is None
               for index, left in enumerate(group["members"]) for right in group["members"][index + 1:]
               if _pair_relation(group, left, right) is not None)


def _stable(rows):
    """A flow's first original row by content: member digest and size, physical row, member path.

    Never the source a member came in (an archive's digest changes with a
    member's time), the import order or an internal ID (recheck of 99d0198,
    item 7)."""
    return min((row["member_sha256"], int(row["member_size"]), int(row["source_row"]), row["member_path"])
               for row in rows)


def stable_keys(case_id, flow_ids):
    """``{flow: _stable}`` of these flows from their active original rows, without number cells.

    The record kept for a payment judged one is the class member of the
    smallest key, so the two-ledger rule picks among a class's records on one
    relation the same way, and breaks any other tie between records by it."""
    keys = {}
    if not flow_ids:
        return keys
    for row in db.q_raw("""
            select fs.flow_id,m.sha256 member_sha256,m.size_bytes member_size,r.source_row,r.member_path
            from flow_sources fs
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])) and r.disposition in ('imported','duplicate')""",
            [case_id, sorted(flow_ids)]):
        key = _stable([row])
        keys[row["flow_id"]] = min(keys.get(row["flow_id"], key), key)
    return keys


def _one_account(case_id, named=()):
    """``(copies, partial, rows)``: the records of one account that its bank printed under several of its numbers.

    One ledger comes once headed by the account and once by its card, or by one number written in groups and plain.
    Rows of the two at one moment, of one direction and amount, that name no two counterparties and no two holders
    are one record where they state one transaction number, or files that write the second one balance (not zero, of
    an account whose balance changes) and no two numbers: what tells two exports of one number apart tells these.
    Each row of a number stands for one record, so what the bank printed twice under each counts twice.
    ``copies``: ``[[(flow, order)]]``, the records of each such group; the least ``order`` is kept, one that names its
    counterparty's number, then the account's own. ``partial``: pairs that nothing proves nor tells apart: both count,
    and are asked.
    """
    from . import time_precision
    from .services import import_reprints
    from .table_import import table_structure_reading as structure
    if not db.q_raw("""select 1 from flows f left join account_spellings s on s.case_id=f.case_id and s.raw=f.self_account
            left join card_account_aliases a on a.case_id=f.case_id and a.card=coalesce(s.account,f.self_account)
            where f.case_id=? and (a.card is not null or s.raw is not null) limit 1""", [case_id]):
        return [], set(), {}
    blank = counterparty.sql_is_placeholder
    found = db.q_raw(f"""
        with aliases as materialized (select card,account from card_account_aliases where case_id=$case),
        -- What another print of the row states where the booked one says nothing: no reading depends on which came first.
        stated as materialized (
            select id,min(json_extract_string(states,'$.trade_no')) trade_no,min(try_cast(json_extract_string(states,'$.balance') as decimal(38,2))) balance
            from (select f.id,json_extract_string(json_extract_string(r.details_json,
                        '$.{structure.DETAIL_FIELD}'),'$.duplicate_support.{import_reprints.ALSO_STATES}') states
                from import_records r join flow_sources o on o.case_id=r.case_id and o.source_id=r.source_id and o.source_row=r.record_no
                join import_source_operations op on op.case_id=o.case_id and op.source_id=o.source_id and op.active
                join flows f on f.case_id=o.case_id and f.id=o.flow_id
                where f.case_id=$case and (trim(coalesce(f.trade_no,''))='' or f.balance is null)
                  and r.disposition='duplicate' and contains(r.details_json,'{import_reprints.ALSO_STATES}')) group by id),
        owned as materialized (
            select f.id,f.self_account spelled,coalesce(s.account,f.self_account) printed,
                coalesce(e.entity_id,a.account,s.account,f.self_account) own
            from {_book(case_id)} f left join account_spellings s on s.case_id=f.case_id and s.raw=f.self_account
            left join aliases a on a.card=coalesce(s.account,f.self_account)
            left join resolved_endpoints e on e.case_id=f.case_id and e.flow_id=f.id and e.role='self'
            where f.case_id=$case and coalesce(f.self_account,'')<>'' and f.trade_time is not null and f.amount<>0
              and (coalesce(e.entity_id,a.account,s.account,f.self_account) in (select account from aliases)
                or coalesce(s.account,f.self_account) in (select account from account_spellings where case_id=$case))),
        legs as materialized (
            select o.*,f.trade_time,f.trade_time_utc,f.amount,f.currency,f.self_account is not distinct from f.payer_account pays,
                count(distinct nullif(f.balance,0)) over (partition by o.own,f.currency) balances
            from owned o join {_book(case_id)} f on f.id=o.id where f.case_id=$case
              and f.id in (select id from {db.case_source_flows(case_id)} where case_id=$case)
              and not exists(select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id and m.status='confirmed')),
        met as materialized (
            select *,dense_rank() over (order by own,trade_time,trade_time_utc,pays,amount,currency) slot from legs
            qualify min(spelled) over (partition by own,trade_time,trade_time_utc,pays,amount,currency)
                 <> max(spelled) over (partition by own,trade_time,trade_time_utc,pays,amount,currency)),
        written as (
            select m.*,coalesce(nullif(trim(f.trade_no),''),t.trade_no,'') number,coalesce(f.balance,t.balance) balance,coalesce(f.self_name,'') holder,
                case when m.pays then f.payee_account else f.payer_account end account,trim(case when m.pays then f.payee_name else f.payer_name end) called
            from met m join flows f on f.id=m.id left join stated t on t.id=m.id where f.case_id=$case)
        select f.id,f.slot,f.spelled,f.printed<>f.own card,f.printed,f.trade_time,f.number,f.balance,f.balances,f.holder,
            case when coalesce(f.account,'')<>'' and not {blank('f.account')} then coalesce(nullif(oe.entity_id,''),oa.account,os.account,f.account) end other,
            case when coalesce(f.called,'')<>'' and not {blank('f.called', name=True)} then translate(regexp_replace(f.called,'\\s','','g'),'（）','()') end called
        from written f left join account_spellings os on os.case_id=$case and os.raw=f.account
        left join aliases oa on oa.card=coalesce(os.account,f.account)
        left join resolved_endpoints oe on oe.case_id=$case and oe.flow_id=f.id and oe.role=case when f.pays then 'payee' else 'payer' end
        order by f.slot,f.id""", {"case": case_id})
    if not found:
        return [], set(), {}
    rows, minutes = _rows(case_id, [row["id"] for row in found]), time_precision.whole_minutes(
        case_id, {row["id"]: row["trade_time"] for row in found})
    slots = defaultdict(lambda: defaultdict(list))
    for row in found:
        if rows.get(row["id"]):
            row["clocked"] = row["trade_time"].time() != time.min and row["id"] not in minutes
            # Two sheets of one workbook are read against one another as two files are (``import_reprints.between_sheets``).
            row["files"] = {(*_workbook(line), line["member_path"]) if _workbook(line) else line["member_sha256"] for line in rows[row["id"]]}
            slots[row["slot"]][row["spelled"]].append(row)

    def differ(one, other):
        """Whether two rows name two counterparties, or two numbers or balances."""
        if None not in (one["other"], other["other"]):
            parties = one["other"] != other["other"]
        else:
            parties = one["called"] and other["called"] and one["called"] != other["called"]
        return bool(parties) or _number_text(one["number"], other["number"]) == "distinct" or (
            None not in (one["balance"], other["balance"]) and one["balance"] != other["balance"])

    def holders(one, other):
        names = [re.sub(r"\s", "", row["holder"]) for row in (one, other)]
        return all(counterparty.given(name, name=True) for name in names) and names[0] != names[1] and not posting_prints._masked(*names)

    def renumbered(one, other):
        """Whether two files write two numbers of one kind on it."""
        return not one["files"] & other["files"] and (
            _number_text(one["number"], other["number"]) == "distinct" or _numbers_differ(rows[one["id"]], rows[other["id"]]))

    def open_beside(one, other):
        """Whether nothing proves the two one record, nor two. Two numbers are two, and asked about beside one balance."""
        if renumbered(one, other):
            return bool(one["balance"]) and one["balance"] == other["balance"]
        return not one["files"] & other["files"] and not differ(one, other)

    def proof(one, other):
        """0 for one number and balance, 1 for one balance, 2 for one number; None where neither proves one record."""
        number = _number_text(one["number"], other["number"]) == "same"
        if number and one["balance"] is not None and one["balance"] == other["balance"]:
            return None if renumbered(one, other) else 0
        if one["files"] & other["files"] or _numbers_differ(rows[one["id"]], rows[other["id"]]):
            return None
        if number:
            return 2
        return 1 if one["balance"] and one["balance"] == other["balance"] and one["balances"] > 1 and one["clocked"] and other["clocked"] else None

    copies, partial = [], set()
    for spelled in slots.values():
        if sum(map(len, spelled.values())) > OPEN_PAIR_LIMIT:
            continue
        records = []
        # The number written the most fully first: what each states does not depend on the order of import.
        order = lambda row: (not row["number"], row["balance"] is None, _stable(rows[row["id"]]), row["id"])
        for number in sorted(spelled, key=lambda number: (-len(spelled[number]), number)):
            one_of = _Classes()
            for left, right in named:
                if {left, right} <= {row["id"] for row in spelled[number]}:
                    one_of.union(left, right)
            units = {}
            for row in sorted(spelled[number], key=order):
                units.setdefault(one_of.find(row["id"]), []).append(row)
            listed, edges, reasons = list(units.values()), {}, {}
            for place, unit in enumerate(listed):
                for at, record in enumerate(records):
                    if any(differ(row, peer) or holders(row, peer) for row in unit for peer in record):
                        continue
                    if (reason := min((said for row in unit for peer in record if (said := proof(row, peer)) is not None), default=None)) is not None:
                        reasons[place, at] = reason
            for place, row in enumerate(listed):
                # Two payments leave one balance where the amount came back between: it tells them only where both list as many.
                edges[place] = sorted((at for (mine, at), reason in reasons.items() if mine == place and (
                    reason != 1 or sum(other == at for (_, other), said in reasons.items() if said == 1)
                    == sum(mine == other for (other, _), said in reasons.items() if said == 1))), key=lambda at: (reasons[place, at], at))
            taken = posting_prints.paired(dict(sorted(edges.items(), key=lambda item: min((reasons[item[0], at] for at in item[1]), default=9))))
            for place, row in enumerate(listed):
                if place in taken:
                    records[taken[place]].extend(row)
                else:
                    records.append(list(row))
        copies += [[(row["id"], (row["other"] is None, row["card"], row["printed"], row["spelled"])) for row in record]
                   for record in records if len(record) > 1]
        # Each record nothing else stands for is asked beside one it may be.
        free = dict.fromkeys(range(len(records)))
        for place, record in enumerate(records):
            for at in free if place in free else ():
                if at < place and {row["spelled"] for row in record}.isdisjoint(row["spelled"] for row in records[at]) and all(
                        open_beside(row, peer) for row in record for peer in records[at]):
                    left, right = record[0]["id"], records[at][0]["id"]
                    partial.add((min(left, right), max(left, right)))
                    del free[at], free[place]
                    break
    return copies, partial, rows


def _printed_again(copies, asked):
    """``[(flow, kept)]`` of ``_one_account``: of each record the row a group of the case asks about (``asked``) is
    kept before the others that name the counterparty as well."""
    found = []
    for record in copies:
        kept = min(record, key=lambda entry: (entry[1][0], entry[0] not in asked, entry[1]))[0]
        found += [(flow_id, kept) for flow_id, _ in record]
    return sorted(found)


def _with_copies(case_id, folds, copies, apart):
    """``folds`` with the records printed again: a copy joins the class of the record it repeats, never
    against a verdict that tells two of their members apart. Of such a class a record that names its
    counterparty's number is kept, so the counterparty's ledger still pairs with it."""
    if not copies:
        return folds
    held = dict(folds)
    classes = defaultdict(set)
    for flow_id, kept in folds:
        classes[kept].add(flow_id)
    for flow_id, kept in copies:
        left, right = held.get(flow_id, flow_id), held.get(kept, kept)
        if left == right:
            continue
        mine, theirs = classes.get(left) or {left}, classes.get(right) or {right}
        if any(apart.between(x, y) for x in mine for y in theirs):
            continue
        # A class an answer or a rule already formed keeps its record.
        if len(mine) > 1 and len(theirs) == 1:
            left, right = right, left
        classes[right] = mine | theirs
        classes.pop(left, None)
        held.update(dict.fromkeys(classes[right], right))
    joined = {held[flow_id] for flow_id, _ in copies if flow_id in held}
    blank = counterparty.sql_is_placeholder
    named = {row["id"] for row in db.q_raw(f"""select id from (select id,case when self_account is not distinct from payer_account
                then payee_account else payer_account end other from flows where case_id=? and id in (select unnest(?::bigint[])))
            where coalesce(other,'')<>'' and not {blank('other')}""",
        [case_id, sorted(flow_id for root in joined for flow_id in classes[root])])}
    first = {}
    for flow_id, kept in copies:
        root = held.get(kept)
        if root is not None and root not in named and kept in named:
            first[root] = min(first.get(root, kept), kept)
    for root in joined - named:
        # Never by the import order where a printed record names it; else any record of the class that does.
        found = first.get(root) or min(classes[root] & named, default=None)
        if found is not None:
            held.update(dict.fromkeys(classes[root], found))
    return sorted(held.items())


def ledger_parts(case_id, legs, renumbered=frozenset()):
    """``{leg: (parts, broken)}`` of the proposed ledger legs that are not one posting as they stand.

    ``legs``: ``{flow: leg}``. A same-side pair of the leg not judged the same payment, or two registered numbers that
    differ (not of the legs ``renumbered``, whose two exports were proved one book under two numberings), keeps two of
    its records apart. What one table lists under several own numbers and what a same-side pair judges one stays
    together all the same, so an open question between two exports leaves two postings, never one for each record.
    ``parts``: the records each part holds, in an order no import decides. ``broken``: those of a part that holds two
    records told apart, of which nothing is proved.
    """
    if not legs:
        return {}
    apart, same, owned, never = defaultdict(set), defaultdict(set), defaultdict(list), set()
    for row in db.q_raw("""select g.group_key,g.flow_id,f.self_account own from same_side_group_members g
            join flows f on f.case_id=g.case_id and f.id=g.flow_id where g.case_id=?""", [case_id]):
        if (leg := legs.get(row["flow_id"])) is not None:
            owned[row["group_key"], leg, row["own"]].append(row["flow_id"])
    for row in db.q_raw("select left_id,right_id,judged from same_side_group_pairs where case_id=? and judged<>?", [case_id, COUNTED]):
        if (leg := legs.get(row["left_id"])) is None or leg != legs.get(row["right_id"]):
            continue
        pair = frozenset((row["left_id"], row["right_id"]))
        if row["judged"] == "same":
            same[leg].add(pair)
        else:
            apart[leg].add(pair)
            never.add(pair)
    # A pair of one own number that is not judged the same, open or never stored, is no proof. A question about one row
    # under two own numbers (``_two_numbers``) is open only while the numbers are two accounts.
    for (_, leg, _), flows in owned.items():
        for pair in combinations(flows, 2):
            if frozenset(pair) not in same[leg]:
                apart[leg].add(frozenset(pair))
    numbers, clashing = defaultdict(dict), set()
    ids = sorted(legs) if db.q_raw("select 1 from source_number_cells where case_id=? and kind='issued' limit 1", [case_id]) else ()
    # The mapped trade_no was compared by the ledger reader. These are the additional original columns, by heading and
    # role, never row ordinals.
    for start in range(0, len(ids), 4096):
        for flow, records in _rows(case_id, ids[start:start + 4096]).items():
            if (leg := legs[flow]) in renumbered:
                continue
            for record in records:
                for key, reading in (record["issued"] or {}).items():
                    numbers[leg].setdefault(key, {}).setdefault(reading, set()).add(flow)
            if any(len(stated) > 1 for stated in numbers[leg].values()):
                clashing.add(leg)
    split = sorted({leg for leg, pairs in apart.items() if pairs} | clashing)
    if not split:
        return {}
    by_leg, result = defaultdict(list), {}
    for flow, leg in legs.items():
        by_leg[leg].append(flow)
    rows = _rows(case_id, [flow for leg in split for flow in by_leg[leg]])
    for leg in split:
        differing = [set(map(frozenset, product(one, other))) for stated in numbers[leg].values()
                     for one, other in combinations(stated.values(), 2)]
        against = apart[leg].union(*differing)
        told = never.union(*differing)
        order = {flow: (_stable(rows[flow]) if rows.get(flow) else ("",), flow) for flow in by_leg[leg]}
        classes, listed = _Classes(), defaultdict(list)
        for pair in same[leg]:
            classes.union(*sorted(pair))
        for flow in sorted(by_leg[leg], key=order.get):
            for row in rows.get(flow, ()):
                listed[row["source_id"], row["member_path"]].append(flow)
        own = {row["id"]: row["self_account"] for row in db.q_raw(
            "select id,self_account from flows where case_id=? and id in (select unnest(?::bigint[]))", [case_id, by_leg[leg]])}
        for flows in listed.values():
            for one, other in combinations(dict.fromkeys(flows), 2):
                if own[one] != own[other]:
                    classes.union(one, other)
        parts = {}
        for flow in sorted(by_leg[leg], key=order.get):
            parts.setdefault(classes.find(flow), []).append(flow)
        broken = {flow for part in parts.values() if any(frozenset(pair) in told for pair in combinations(part, 2)) for flow in part}
        joined = []
        for part in parts.values():
            home = next((other for other in joined if broken.isdisjoint((*part, *other)) and not any(
                frozenset(pair) in against for pair in product(part, other))), None)
            if home is None:
                joined.append(list(part))
            else:
                home.extend(part)
        if len(joined) > 1 or broken:
            result[leg] = joined, broken
    return result


def _with_ledger_legs(case_id, folds, apart=None):
    """``folds`` with the records that state one leg of one ledger more than once (two exports of the
    ledger, ``account_identity``): one payment for every reader of ``same_side_folds``, kept under the
    record that states it most fully. A class that holds such a leg and records judged one here is one
    class, kept under the record kept here (the user's answer or the rule), so that what was judged
    shows as before."""
    legs = [(row["flow_id"], row["leg"]) for row in db.q_raw(
        "select flow_id,leg from standing_ledger_leg_folds where case_id=? and held is null order by leg,flow_id",
        [case_id])]
    if not legs:
        return folds
    separated = apart and (apart.pairs or apart.cliques)
    if not folds and not separated:
        return legs
    parent = {}

    def find(flow_id):
        while parent.setdefault(flow_id, flow_id) != flow_id:
            parent[flow_id] = flow_id = parent[parent[flow_id]]
        return flow_id

    for flow_id, kept in (*folds, *legs):
        parent[find(flow_id)] = find(kept)
    # Two otherwise legal joins can bridge a pair or group ruled separate.
    # Reject the conflicting ledger component as a whole, keeping the original
    # same-side decisions and their chosen representatives intact.
    blocked = set()
    if separated:
        blocked = {find(left) for left, right in apart.pairs
                   if left in parent and right in parent and find(left) == find(right)}
        for _, roots in apart.cliques:
            seen = {}
            for flow_id, original in roots.items():
                if flow_id not in parent:
                    continue
                root = find(flow_id)
                if seen.setdefault(root, original) != original:
                    blocked.add(root)
    kept = {}
    for flow_id, leg in (*folds, *legs):
        kept.setdefault(find(flow_id), leg)
    return ([(flow, rep) for flow, rep in folds if find(flow) in blocked]
            + [(flow, kept[find(flow)]) for flow in sorted(parent) if find(flow) not in blocked])


def _own_prints(case_id, folds, rows):
    """Of ``folds`` the records that state their payment in the ledger of an account that is not the kept record's: one
    an account, chosen as the kept one is (``rebuild``), never by import order."""
    apart = [flow_id for flow_id, kept in folds if flow_id != kept]
    if not apart:
        return []
    account = {row["id"]: row["account"] for row in db.q_raw("""
        select f.id,coalesce(l.ledger,r.entity_id,f.self_account,'') account from flows f
        left join resolved_endpoints r on r.case_id=f.case_id and r.flow_id=f.id and r.role='self'
        left join standing_ledger_identities l on l.case_id=f.case_id and l.member=coalesce(r.entity_id,f.self_account)
        where f.case_id=? and f.id in (select unnest(?::bigint[]))""", [case_id, sorted({*apart, *(kept for _, kept in folds)})])}
    stated = defaultdict(set)
    for flow_id, kept in folds:
        # A record of no account of its own is in no other ledger.
        if account.get(flow_id) and account.get(kept) and account[flow_id] != account[kept]:
            stated[kept, account[flow_id]].add(flow_id)
    several = {flow_id for found in stated.values() if len(found) > 1 for flow_id in found}
    # The rows of a group are at hand, those of a leg two files repeat are not.
    read = {flow_id: rows[flow_id] for flow_id in several if flow_id in rows and rows[flow_id]}
    if missing := sorted(several - read.keys()):
        read.update(_rows(case_id, missing))
    return sorted(min(found, key=lambda flow_id: (read[flow_id][0].get("lesser", (False, False)), _stable(read[flow_id]), flow_id)
                      if read.get(flow_id) else ((False, False), ("",), flow_id)) if len(found) > 1 else min(found) for found in stated.values())


def rebuild(case_id):
    """Recompute groups, pair states and folds from the active rows; True when counts or groups changed, or the pairs of
    two books are to be read again."""
    from . import case_derivation
    case_derivation.require(case_id)
    from . import assumed_currency
    # What the two-book rules read of rows without a currency goes with this and has to be read again.
    lent = any(row["lent"] or row["file"] for row in assumed_currency.state(case_id))
    assumed_currency.take_back(case_id)
    unstated, _ = _in_assumed_currency(case_id)
    assumed_currency.store(case_id, unstated.compared)
    printed = []
    groups, rows = _groups(case_id, printed)
    classes, apart, _, _ = _resolve(case_id, groups, rows)
    folds, members, pairs, stored = [], [], [], []
    for group in groups:
        oversize = len(group["members"]) > GROUP_LIMIT
        roots = defaultdict(list)
        for flow_id in group["members"]:
            roots[classes.find(flow_id)].append(flow_id)
        for root, found in roots.items():
            if len(found) > 1:
                # The kept record by its original rows, never by import order (ruling on 4e3a1a2): the one with a
                # currency, a time, or an own account, where the other export writes none.
                kept = min(found, key=lambda flow_id: (rows[flow_id][0]["lesser"], _stable(rows[flow_id]), flow_id))
                folds += [(flow_id, kept) for flow_id in found]
        if not group["relation"] and not group["links"]:
            # Only observations a related number links by rule (F47): counted
            # once, nothing to ask, no group stored.
            continue
        members += [(group["key"], flow_id) for flow_id in group["members"]]
        if oversize:
            stored.append((group["key"], True, not _open_left(group, rows, classes, apart)))
            continue
        stored.append((group["key"], False, False))
        # Two postings a link asks about are asked once, whatever other rows are folded into either.
        linked = {frozenset(map(classes.find, pair)) for pair in group["links"]}
        for index, left in enumerate(group["members"]):
            for right in group["members"][index + 1:]:
                relation = _pair_relation(group, left, right, rows)
                if relation is None or frozenset((left, right)) not in group["links"] and len(
                        ends := {classes.find(left), classes.find(right)}) > 1 and ends in linked:
                    continue
                pairs.append((group["key"], left, right, relation, _judged(rows, classes, left, right, apart)))
    folds = _with_copies(case_id, folds, _printed_again(printed, {flow_id for group in groups for flow_id in group["members"]}), apart)
    # A separately booked print retains its own balance and ID. Count
    # only verified active prints together, respecting decisions and events.
    from . import reversal_support
    repeated = reversal_support.disputed_copies(case_id)
    if repeated:
        fixed = _confirmed(case_id, {fid for pair in repeated for fid in pair})
        copies = [(a, b) for a, b in repeated if a not in fixed and b not in fixed and not apart.proved(a, b)]
        folds = _with_copies(case_id, folds, copies, apart)
    folds = _with_ledger_legs(case_id, folds, apart)
    from . import posting_days
    folds, days = posting_days.settle(case_id, folds, lambda ids: {
        flow_id: (found[0].get("lesser", (False, False)), _stable(found)) if found else ((True, True), ()) for read in (_rows(case_id, ids),)
        for flow_id in ids for found in (read.get(flow_id),)})
    days_before = [tuple(row.values()) for row in db.q_raw("select flow_id,other_id,why from posting_days where case_id=? order by all", [case_id])]
    db.x("delete from posting_days where case_id=?", [case_id])
    if days:
        db.x("insert into posting_days(case_id,flow_id,other_id,why) select ?,unnest(?::bigint[]),unnest(?::bigint[]),unnest(?::varchar[])",
             [case_id, *map(list, zip(*days))])
    assumed_currency.settle(case_id, unstated.assumed, folds)
    # The ledger may count two rows once by what was judged of the same posting under its other number: nothing is left to ask.
    # Stored as such, never as judged: the ledger is read again from what was judged alone (``ledger_parts``). A row
    # whose direction another file disproves stays asked about: the ledger does not tell which way its other number had it.
    counted, turned = dict(folds), {flow_id for flow_id, found in rows.items() if any(row.get("turned") for row in found)}
    pairs = [(*pair, COUNTED if judged is None and pair[1] in counted and counted[pair[1]] == counted.get(pair[2])
              and turned.isdisjoint(pair[1:3]) else judged) for *pair, judged in pairs]
    amount_index = _amount_index(case_id, pairs, counted, rows, classes, apart)
    before = (
        {(row["group_key"], row["flow_id"]) for row in db.q_raw(
            "select group_key,flow_id from same_side_group_members where case_id=?", [case_id])},
        {(row["group_key"], row["left_id"], row["right_id"], row["relation"], row["judged"]) for row in db.q_raw(
            "select group_key,left_id,right_id,relation,judged from same_side_group_pairs where case_id=?", [case_id])},
        {(row["flow_id"], row["kept_id"]) for row in db.q_raw(
            "select flow_id,kept_id from same_side_folds where case_id=?", [case_id])},
        {(row["group_key"], bool(row["settled"]), row["amount_links"]) for row in db.q_raw(
            "select group_key,coalesce(settled,false) settled,amount_links from same_side_groups where case_id=?", [case_id])})
    for table in ("same_side_groups", "same_side_group_members", "same_side_group_pairs", "same_side_folds"):
        db.x(f"delete from {table} where case_id=?", [case_id])
    if stored:
        db.x("""insert into same_side_groups(case_id,group_key,oversize,settled,policy,amount_links)
                select ?,unnest(?::varchar[]),unnest(?::boolean[]),unnest(?::boolean[]),?,unnest(?::varchar[])""",
             [case_id, *map(list, zip(*stored)), POLICY, [amount_index.get(key) for key, _, _ in stored]])
        db.x("""insert into same_side_group_members(case_id,group_key,flow_id)
                select ?,unnest(?::varchar[]),unnest(?::bigint[])""", [case_id, *map(list, zip(*members))])
    if pairs:
        db.x("""insert into same_side_group_pairs(case_id,group_key,left_id,right_id,relation,judged)
                select ?,unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::varchar[])""",
             [case_id, *map(list, zip(*pairs))])
    if folds:
        db.x("insert into same_side_folds(case_id,flow_id,kept_id) select ?,unnest(?::bigint[]),unnest(?::bigint[])",
             [case_id, *map(list, zip(*folds))])
    db.x("delete from same_side_own_prints where case_id=?", [case_id])
    if own_prints := _own_prints(case_id, folds, rows):
        db.x("insert into same_side_own_prints(case_id,flow_id) select ?,unnest(?::bigint[])", [case_id, own_prints])
    # Only ``backfill`` marks the cells of older rows read: a case first
    # rebuilt by another startup step still gets that read (review item 4).
    db.x("""insert into same_side_state(case_id,policy,numbers_version) values (?,?,'')
            on conflict(case_id) do update set policy=excluded.policy""", [case_id, POLICY])
    after = ({(key, flow_id) for key, flow_id in members}, set(pairs), set(folds),
             {(key, settled, amount_index.get(key)) for key, _, settled in stored})
    changed = sorted({flow_id for flow_id, _ in before[2] ^ after[2]})
    if changed and db.q_raw("""select 1 from own_transfers where case_id=? and flow_id in (select unnest(?::bigint[]))
            limit 1""", [case_id, changed]):
        # Records judged one payment inside an account share the way one of them states.
        from . import own_transfers
        own_transfers.refresh(db.con(), case_id)
    return lent or before != after or days != days_before


def backfill(case_id):
    """Read, once, the number cells of rows imported before they were stored.

    Only members holding a row of a flow that shares its facts with another
    flow are read, whole, from retained originals; such a member is then
    complete. A row whose original cannot be read keeps no cells and links
    nothing (a package-restored source, a cleaned upload). The analysis
    derives every pending relation from the cells, so rows an earlier rule
    kept apart are pending as new ones are.
    """
    from .services import imports
    candidates = _candidates(case_id)
    if candidates:
        rows = _rows(case_id, [flow_id for ids in candidates for flow_id in ids])
        wanted, unknown = defaultdict(dict), defaultdict(set)
        for found in rows.values():
            for row in found:
                if row["cells"] is None:
                    wanted[row["source_id"]][row["member_path"]] = row["member_sha256"]
                elif row["unnamed"] is None:
                    unknown[row["source_id"]].add(row["member_path"])
        # Version 3 (H1, review of df74368): a member a former build marked
        # complete unread is known to state no unnamed text when its receipt's
        # header names every column once; otherwise its unnamed text stays
        # unknown (possible beside known text) until the original is read again.
        for source_id, members in sorted(unknown.items()):
            saved = db.q_raw("select result_json from import_sessions where case_id=? and import_id=? and stage='done'",
                             [case_id, source_id])
            receipt = json.loads(saved[0]["result_json"] or "{}") if saved else {}
            documents = {d["member_path"]: d for d in (receipt.get("table_summary") or {}).get("documents", ())}
            named = sorted(path for path in members if path in documents
                           and not import_posting_overlap.may_hold_unnamed(documents[path].get("columns") or ()))
            if named:
                db.x("""insert or ignore into source_number_unnamed(case_id,source_id,member_path)
                        select ?,?,unnest(?::varchar[])""", [case_id, source_id, named])
        for source_id, members in sorted(wanted.items()):
            saved = db.q_raw("""select s.*,p.parser_version from import_sessions s
                join import_sources p on p.case_id=s.case_id and p.source_id=s.import_id
                where s.case_id=? and s.import_id=? and s.stage='done' and s.source_state='retained'""", [case_id, source_id])
            if not saved:
                continue
            positions = defaultdict(set)
            for record in db.q_raw("""select member_path,source_row from import_records
                    where case_id=? and source_id=? and member_path in (select unnest(?::varchar[]))""",
                                   [case_id, source_id, sorted(members)]):
                positions[record["member_path"]].add(int(record["source_row"]))
            receipt = json.loads(saved[0]["result_json"] or "{}")
            documents = {d["member_path"]: d for d in (receipt.get("table_summary") or {}).get("documents", ())}
            found = import_posting_overlap._original_rows(saved[0], members, documents, positions,
                                                          saved[0]["parser_version"], imports._source)
            cells, counted = {}, defaultdict(int)
            for (path, number), original in found.items():
                if (read := import_posting_overlap._named_cells(original, frozenset())) is None:
                    continue
                counted[path] += 1
                if numbers := import_posting_overlap.number_cells(*read):
                    cells[import_posting_overlap.number_key(source_id, path, number)] = [
                        original[0], len(original[2][0]), [list(cell) for cell in numbers]]
            import_posting_overlap.record_number_cells(case_id, source_id, {
                import_posting_overlap.NUMBER_CELLS: cells,
                import_posting_overlap.NUMBER_MEMBERS: sorted(path for path, numbers in positions.items()
                                                              if counted[path] == len(numbers))})
    db.x("""insert into same_side_state(case_id,policy,numbers_version) values (?,'',?)
            on conflict(case_id) do update set numbers_version=excluded.numbers_version""", [case_id, NUMBERS_VERSION])


def stale(case_id=None):
    """The cases (or this one) written before this policy, or whose number cells were not read."""
    return [row["case_id"] for row in _stale(case_id)]


def unread():
    """The cases whose groups follow this policy and whose number cells were not looked for yet, as a new case is until
    the start after its first import."""
    return [row["case_id"] for row in _stale(None) if row["ruled"]]


def _stale(case_id):
    return db.q_raw("""select c.id case_id,coalesce(s.numbers_version,'')<>? backfill,coalesce(s.policy,'')=? ruled from cases c
        left join same_side_state s on s.case_id=c.id
        where (coalesce(s.policy,'')<>? or coalesce(s.numbers_version,'')<>?) and (?::integer is null or c.id=?)
          and exists(select 1 from flows f where f.case_id=c.id)""", [NUMBERS_VERSION, POLICY, POLICY, NUMBERS_VERSION, case_id, case_id])


def ensure(only=None):
    """Startup (``case_derivation``): read missing number cells once and compute groups for cases written before this
    policy; of the case ``only`` inside its caller's transaction."""
    from . import account_keys, analysis_snapshot, counterparty_copies, mirror_pairs
    if stale := _stale(only):
        # One case per transaction: a startup stopped midway keeps the cases done.
        for row in stale:
            with db.case_headroom("same_side_policy", row["case_id"]), db.case_transaction(row["case_id"]):
                if row["backfill"]:
                    backfill(row["case_id"])
                changed = rebuild(row["case_id"])
                if counterparty_copies.follow_folds(row["case_id"]):
                    account_keys.refresh(row["case_id"])
                    changed = True
                if changed:
                    mirror_pairs.derive(row["case_id"])
                    analysis_snapshot.invalidate(row["case_id"], refresh_source_index=False)
        if only is None:
            with db._lock:
                db.con().execute("checkpoint")


def pending_on_canvas(case_id, canvas_id, *, flow_ids=None):
    """Groups with an open pair between members shown on this canvas (or among ``flow_ids``).

    ``open_pairs`` lists those pairs; None for an oversized group not yet
    settled, whose shown members the canvas marks when two of them are not
    one payment.
    """
    shown_ids = None if flow_ids is None else sorted({int(value) for value in flow_ids})
    rows = db.q_raw("""select g.group_key,g.oversize,coalesce(g.settled,false) settled,m.flow_id,
            t.flow_id is not null and (?::bigint[] is null or list_contains(?::bigint[],m.flow_id)) shown
        from same_side_groups g join same_side_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
        left join tracked_flows t on t.case_id=m.case_id and t.canvas_id=? and t.flow_id=m.flow_id
        where g.case_id=? and g.group_key in (select m2.group_key from same_side_group_members m2 join tracked_flows t2
            on t2.case_id=m2.case_id and t2.flow_id=m2.flow_id and t2.canvas_id=? where m2.case_id=?)
        order by g.group_key,m.flow_id""", [shown_ids, shown_ids, canvas_id, case_id, canvas_id, case_id])
    return _pending(case_id, rows)


def _pending(case_id, rows):
    groups = {}
    for row in rows:
        item = groups.setdefault(row["group_key"], {"oversize": row["oversize"], "settled": row["settled"],
                                                    "members": [], "shown": set()})
        item["members"].append(row["flow_id"])
        if row["shown"]:
            item["shown"].add(row["flow_id"])
    groups = {key: item for key, item in groups.items() if len(item["shown"]) > 1 and not item["settled"]}
    if not groups:
        return []
    pairs = defaultdict(list)
    for row in db.q_raw("""select group_key,left_id,right_id from same_side_group_pairs
            where case_id=? and judged is null and group_key in (select unnest(?::varchar[])) order by left_id,right_id""",
                        [case_id, sorted(groups)]):
        pairs[row["group_key"]].append((row["left_id"], row["right_id"]))
    folds = {row["flow_id"]: row["kept_id"] for row in db.q_raw(
        "select flow_id,kept_id from same_side_folds where case_id=?", [case_id])}
    result = []
    for key, item in sorted(groups.items()):
        # A pair is shown when each of its two payments (a record, or the
        # records judged one) has a record on the canvas (L6).
        shown = {}
        # The kept record stands for a payment where it is shown: IDs follow the order of import.
        for flow_id in sorted(item["shown"], key=lambda flow_id: (flow_id in folds and folds[flow_id] != flow_id, flow_id)):
            shown.setdefault(folds.get(flow_id, flow_id), flow_id)
        if item["oversize"]:
            found = None if len(shown) > 1 else []
        else:
            found = sorted({tuple(sorted((shown[folds.get(left, left)], shown[folds.get(right, right)])))
                            for left, right in pairs[key]
                            if folds.get(left, left) in shown and folds.get(right, right) in shown})
            found = None if len(found) > OPEN_PAIR_LIMIT else [[str(left), str(right)] for left, right in found]
        if found is None or found:
            result.append({"group_key": key, "oversize": bool(item["oversize"]),
                           "member_ids": [str(flow_id) for flow_id in sorted(item["members"])], "open_pairs": found})
    return result


def undecided_count(case_id, canvas_id=None, flow_ids=None):
    """Groups with an open pair among the records a canvas or an export shows (case-wide without either)."""
    if canvas_id is not None:
        return len(pending_on_canvas(case_id, canvas_id, flow_ids=flow_ids))
    return len(undecided_groups(case_id, flow_ids))


def waiting_members(case_id, canvas_id):
    """The records on this canvas that stand in a group nobody has decided."""
    return {row["flow_id"] for row in db.q_raw("""select m.flow_id from same_side_group_members m
        join same_side_groups g on g.case_id=m.case_id and g.group_key=m.group_key and not coalesce(g.settled,false)
        join tracked_flows t on t.case_id=m.case_id and t.flow_id=m.flow_id and t.canvas_id=?
        where m.case_id=?""", [canvas_id, case_id])}


def undecided_groups(case_id, flow_ids=None):
    """The case's groups with an open pair, or those with one among the records an export shows."""
    shown = None if flow_ids is None else sorted({int(value) for value in flow_ids})
    rows = db.q_raw("""select g.group_key,g.oversize,coalesce(g.settled,false) settled,m.flow_id,
            (?::bigint[] is null or list_contains(?::bigint[],m.flow_id)) shown
        from same_side_groups g join same_side_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
        where g.case_id=? order by g.group_key,m.flow_id""", [shown, shown, case_id])
    return _pending(case_id, rows)


def _indirect_candidates(open_pairs):
    """Missing edges within a connected set of visible, still-open same-side choices.

    A listed group has at most GROUP_LIMIT records. Oversized groups already
    contribute one compact block and never pass through this enumeration.
    """
    if len(open_pairs) < 2:
        return
    adjacent = defaultdict(set)
    for first, second in open_pairs:
        first, second = int(first), int(second)
        adjacent[first].add(second)
        adjacent[second].add(first)
    unseen = set(adjacent)
    while unseen:
        todo, component = [unseen.pop()], set()
        while todo:
            current = todo.pop()
            component.add(current)
            new = adjacent[current] & unseen
            unseen.difference_update(new)
            todo.extend(new)
        if len(component) > 2 and any(len(adjacent[x]) < len(component) - 1 for x in component):
            for first, second in combinations(sorted(component), 2):
                if second not in adjacent[first]:
                    yield first, second


def _amount_stamp(case_id, key, edges, mask):
    """Bind the derived mask to this exact question graph. Never a decision or a source."""
    values = ["copy-overlap-v1", POLICY, int(case_id), key, sorted(edges), mask]
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()


def _amount_index(case_id, pairs, folded, rows, classes, apart):
    """Record the same-side barriers while the original classes are available.

    A folded member may have a different representative in a displayed set.
    Keep those groups and oversized sets on their original calculation.
    """
    # rebuild produces consecutive entries per group. Do not allocate a
    # second case-wide copy of the open edges to process an occasional gap.
    index = {}
    for key, entries in groupby(pairs, key=lambda item: item[0]):
        edges = []
        for _, left, right, _, judged in entries:
            if left in folded or right in folded:
                edges.clear()
                break
            if judged is None:
                edges.append((min(left, right), max(left, right)))
        if len(edges) < 2:
            continue
        missing = sorted(_indirect_candidates(edges))
        if not missing:
            continue
        mask = "".join("0" if _conflicts(rows, classes, left, right, apart) else "1" for left, right in missing)
        index[key] = _amount_stamp(case_id, key, edges, mask) + mask
    return index


def _read_amount_index(case_id):
    # A later mirror answer can impose an additional constraint. This index never
    # represents the other ledger. Keep the live two-ledger check in that case.
    from . import mirror_pairs
    if mirror_pairs._standing(case_id)[0]:
        return {}
    return {row["group_key"]: row["amount_links"] for row in db.q_raw("""
        select group_key, amount_links from same_side_groups
         where case_id=? and policy=? and amount_links is not null""", [case_id, POLICY])}


def _compatible_copy_paths(edges, missing, forbidden):
    """Only a path whose members can all be the same payment can imply an overlap.

    A forbidden pair cannot be bypassed by an intermediate copy. On an
    unusually complex graph a bounded search can leave an overlap possible,
    but it must never claim a separation without proving the absence of a path.
    """
    if not forbidden:
        yield from missing
        return
    vertices = sorted({i for edge in edges for i in edge})
    bits = {value: 1 << place for place, value in enumerate(vertices)}
    neighbours = defaultdict(int)
    denied = defaultdict(int)
    for a, b in edges:
        neighbours[bits[a]] |= bits[b]
        neighbours[bits[b]] |= bits[a]
    for a, b in forbidden:
        denied[bits[a]] |= bits[b]
        denied[bits[b]] |= bits[a]
    budget = 8192

    def possible(vertex, target, allowed):
        nonlocal budget
        next_steps = neighbours[vertex] & allowed
        if next_steps & target:
            return True
        if budget <= 0:
            return True
        budget -= 1
        while next_steps:
            step = next_steps & -next_steps
            next_steps ^= step
            if possible(step, target, allowed & ~step & ~denied[step]):
                return True
        return False

    available = (1 << len(vertices)) - 1
    for pair in missing:
        if pair in forbidden:
            continue
        a, b = (bits[member] for member in pair)
        if possible(a, b, available & ~a & ~denied[a] & ~denied[b]):
            yield pair


def indirect_amount_overlaps(case_id, pending, *, separations=None):
    """Possible overlap for the confirmed floor only. Never a new question or a fold.

    A--B and B--C can become one payment even if no question directly
    connects A to C. Use the same source barriers as the decision handler.
    No case, owner or revision can lend a result to another reader.
    """
    classes, index = None, None
    for group in pending:
        pairs = group["open_pairs"] or ()
        if len(pairs) < 2:
            continue
        missing = sorted(_indirect_candidates(pairs))
        if not missing:
            continue
        if index is None:
            index = _read_amount_index(case_id)
        key = group["group_key"]
        code = index.get(key, "")
        mask = code[64:]
        edges = [(int(left), int(right)) for left, right in pairs]
        # A cached refusal could increase confirmed money when an old
        # barrier disappeared. Recheck every refusal on the live snapshot.
        if (len(mask) == len(missing) and set(mask) == {"1"}
                and code[:64] == _amount_stamp(case_id, key, edges, mask)):
            yield from (edge for edge, bit in zip(missing, mask) if bit == "1")
            continue
        if classes is None:
            groups, rows = _groups(case_id)
            classes, apart, _, _ = _resolve(case_id, groups, rows)
            check_mirror = _mirror_checker(case_id, groups, rows, classes, apart)
        # A missing observation cannot certify a second payment.
        forbidden = {(left, right) for left, right in missing if left in rows and right in rows and (
            _conflicts(rows, classes, left, right, apart) or check_mirror(left, right))}
        if not forbidden:
            yield from missing
            continue
        possible = set(_compatible_copy_paths(edges, missing, forbidden))
        for pair in missing:
            if pair in possible:
                yield pair
            elif separations is not None:
                separations.add(pair)


def outside_count(case_id, canvas_id=None, flow_ids=None):
    """Groups whose open pairs all have one record shown and the other not (final review of d95b76e, mid 1).

    ``undecided_count`` counts the groups with an open pair between shown
    records; these show one record of a pair whose other record is off the
    canvas or out of the export.
    """
    shown_ids = None if flow_ids is None else sorted({int(value) for value in flow_ids})
    if canvas_id is not None:
        rows = db.q_raw("""select g.group_key,g.oversize,coalesce(g.settled,false) settled,m.flow_id,
                t.flow_id is not null and (?::bigint[] is null or list_contains(?::bigint[],m.flow_id)) shown
            from same_side_groups g join same_side_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
            left join tracked_flows t on t.case_id=m.case_id and t.canvas_id=? and t.flow_id=m.flow_id
            where g.case_id=?""", [shown_ids, shown_ids, canvas_id, case_id])
    elif shown_ids is not None:
        rows = db.q_raw("""select g.group_key,g.oversize,coalesce(g.settled,false) settled,m.flow_id,
                list_contains(?::bigint[],m.flow_id) shown
            from same_side_groups g join same_side_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
            where g.case_id=?""", [shown_ids, case_id])
    else:
        return 0
    groups = {}
    for row in rows:
        item = groups.setdefault(row["group_key"], {"oversize": row["oversize"], "settled": row["settled"],
                                                    "members": set(), "shown": set()})
        item["members"].add(row["flow_id"])
        if row["shown"]:
            item["shown"].add(row["flow_id"])
    groups = {key: item for key, item in groups.items() if item["shown"] and not item["settled"]}
    if not groups:
        return 0
    folds = {row["flow_id"]: row["kept_id"] for row in db.q_raw(
        "select flow_id,kept_id from same_side_folds where case_id=?", [case_id])}
    pairs = defaultdict(list)
    for row in db.q_raw("""select group_key,left_id,right_id from same_side_group_pairs
            where case_id=? and judged is null and group_key in (select unnest(?::varchar[]))""", [case_id, sorted(groups)]):
        pairs[row["group_key"]].append((row["left_id"], row["right_id"]))
    found = 0
    for key, item in groups.items():
        shown = {folds.get(flow_id, flow_id) for flow_id in item["shown"]}
        everyone = {folds.get(flow_id, flow_id) for flow_id in item["members"]}
        if item["oversize"]:
            found += len(shown) == 1 and len(everyone) > 1
            continue
        ends = [(folds.get(left, left) in shown, folds.get(right, right) in shown) for left, right in pairs[key]]
        found += bool(ends) and not any(all(end) for end in ends) and any(any(end) for end in ends)
    return found


def note(count, outside=0):
    """The export sentence for same-side groups still open, or ""."""
    parts = []
    if count:
        parts.append(f"另有同侧可能重复的记录 {count} 组（编号写法可能相同，关联编号对应而事实部分相符，编号相同而原件比对未能证明是同一行，或流水号还写在别的交易上），暂按原始记录分别计，待认定")
    if outside:
        parts.append(f"另有 {outside} 组同侧可能重复的记录只有一条在本图中，与之可能重复的记录不在本图，暂按原始记录分别计，待认定")
    return "；".join(parts)


def _records(case_id, flow_ids, rows=None):
    """One record per flow for the pair list: its facts, first original row and number cells."""
    if not flow_ids:
        return {}
    from . import assumed_currency
    from .source_ledger import settled_flows_sql
    notes = assumed_currency.notes(case_id, flow_ids)
    flows = {row["id"]: row for row in db.q_raw(
        f"""select id,trade_time,amount,currency,summary,trade_no,balance from {settled_flows_sql(case_id, every=True)}
           where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, sorted(flow_ids)])}
    if rows is None or any(flow_id not in rows for flow_id in flow_ids):
        rows = _rows(case_id, flow_ids)
    records = {}
    for flow_id, flow in flows.items():
        first = (rows.get(flow_id) or [None])[0]
        cells = sorted((first["cells"] or {}).items(), key=lambda item: item[1][2]) if first else []
        records[flow_id] = {
            "id": str(flow_id), "trade_time": flow["trade_time"].isoformat(sep=" ") if flow["trade_time"] else None,
            "amount": format(flow["amount"], ".2f"), "currency": flow["currency"] or "", "summary": flow["summary"] or "",
            **({"currency_note": notes[flow_id][1]} if flow_id in notes else {}),
            "trade_no": flow["trade_no"] or None,
            "balance": format(flow["balance"], ".2f") if flow["balance"] is not None else None,
            "source_file": first["filename"] if first else None, "source_sheet": (first["sheet"] or None) if first else None,
            "source_row": int(first["source_row"]) if first else None,
            "number_cells": [{"heading": "无列名" if kind == import_posting_overlap.UNNAMED else name, "column": column,
                              "value": literal, "kind": kind}
                             for name, (kind, literal, column) in cells]}
    return records


def _oversize_page(group, anchor, offset, limit):
    """``(total, [(left, right)])`` of an oversized group's pending pairs, the anchor's first.

    Members relate as their signatures do, so the total is counted per
    signature and only this page's pairs are listed (review item 7).
    """
    order = sorted(group["members"], key=lambda flow_id: (flow_id != anchor, flow_id))
    signature = group["signature"]
    partners = defaultdict(set)
    for left, right in group["relation"]:
        partners[left].add(right)
    positions = defaultdict(list)
    for index, flow_id in enumerate(order):
        positions[signature[flow_id]].append(index)
    size = {key: len(found) for key, found in positions.items()}
    total = (sum(size[left] * size[right] for left in size for right in partners[left] if right != left and right in size) // 2
             + sum(size[key] * (size[key] - 1) // 2 for key in size if key in partners[key]))
    page, skip = [], offset
    for index, left in enumerate(order):
        mine = [positions[key] for key in partners[signature[left]] if key in positions]
        later = sum(len(found) - bisect_right(found, index) for found in mine)
        if skip >= later:
            skip -= later
            continue
        for position in islice(heapq.merge(*(found[bisect_right(found, index):] for found in mine)), skip, None):
            page.append((left, order[position]))
            if len(page) == limit:
                return total, page
        skip = 0
    return total, page


def pair_page(case_id, group_key, offset=0, limit=20, anchor=None, analysis=None):
    """One page of a group's pairs: both records, their relation and any standing answer.

    ``analysis``: ``(groups, rows, resolved)`` already computed for the case.
    """
    stored = db.q_raw("select oversize from same_side_groups where case_id=? and group_key=?", [case_id, group_key])
    if not stored:
        return None
    anchor = None if anchor is None else int(anchor)
    groups, rows, resolved = analysis or (*_groups(case_id), None)
    group = next((item for item in groups if item["key"] == group_key), None)
    if group is None:
        return None
    classes, apart, standing, _ = resolved or _resolve(case_id, groups, rows)
    if stored[0]["oversize"]:
        total, window = _oversize_page(group, anchor, offset, limit)
        page = []
        for pair in window:
            left, right = min(pair), max(pair)
            judged = _judged(rows, classes, left, right, apart)
            page.append({"left_id": left, "right_id": right, "relation": _pair_relation(group, left, right, rows),
                         "judged": judged, "withdrawable": _withdrawable(standing, left, right, judged)})
    else:
        candidates = db.q_raw("""select left_id,right_id,relation,judged from same_side_group_pairs
            where case_id=? and group_key=? order by left_id,right_id""", [case_id, group_key])
        if anchor is not None:
            candidates.sort(key=lambda item: anchor not in (item["left_id"], item["right_id"]))
        total, page = len(candidates), candidates[offset:offset + limit]
        for item in page:
            item["judged"] = "same" if item["judged"] == COUNTED else item["judged"]
            item["withdrawable"] = _withdrawable(standing, item["left_id"], item["right_id"], item["judged"])
    records = _records(case_id, sorted({flow_id for item in page for flow_id in (item["left_id"], item["right_id"])}), rows)
    kept = _kept_amounts(case_id, page, records)
    covered = _covered(case_id, rows, _together(case_id, groups, rows, classes, apart, standing, _standing(case_id, rows)[1],
                                                {frozenset((item["left_id"], item["right_id"])) for item in page}))
    return {"group_key": group_key, "anchor": None if anchor is None else str(anchor), "total": total,
            "offset": offset, "limit": limit,
            "items": [{"left": records[item["left_id"]], "right": records[item["right_id"]],
                       "relation": item["relation"], "judged": item["judged"], "withdrawable": item["withdrawable"],
                       **kept.get((item["left_id"], item["right_id"]), {"kept": None, "amount_difference": None}),
                       **covered.get((item["left_id"], item["right_id"]), {"covers_rows": None, "covers_accounts": None, "covers_amounts": None})}
                      for item in page]}


def _kept_amounts(case_id, page, records):
    """``{(left, right): {kept, amount_difference}}`` for listed pairs whose amounts differ (F47, item 3).

    A related pair may differ in amount. Judged one payment, the record kept
    (the class member of the smallest stable key, as the rebuild chooses it,
    or the kept record of a standing fold) is counted with its own amount and
    the other's is not: "left" or "right", or "other" when a standing fold
    keeps a third record of the class. The difference is exact, per currency.
    """
    differing = [item for item in page if Decimal(records[item["left_id"]]["amount"])
                 != Decimal(records[item["right_id"]]["amount"])]
    if not differing:
        return {}
    ids = sorted({flow_id for item in differing for flow_id in (item["left_id"], item["right_id"])})
    keys = stable_keys(case_id, ids)
    folds = {row["flow_id"]: row["kept_id"] for row in db.q_raw(
        "select flow_id,kept_id from same_side_folds where case_id=? and flow_id in (select unnest(?::bigint[]))",
        [case_id, ids])}
    found = {}
    for item in differing:
        left, right = item["left_id"], item["right_id"]
        if item["judged"] == "same" and left in folds:
            chosen = folds[left]
        else:
            chosen = min((left, right), key=lambda flow_id: (keys.get(flow_id, ()), flow_id))
        first, second = records[left], records[right]
        found[left, right] = {
            "kept": "left" if chosen == left else "right" if chosen == right else "other",
            "amount_difference": (format(abs(Decimal(first["amount"]) - Decimal(second["amount"])), ".2f")
                                  if first["currency"] == second["currency"] else None)}
    return found


def _group_verdicts(case_id, rows, members):
    """Standing group verdicts holding two of these flows apart, latest first."""
    _, cliques, _ = _standing(case_id, rows)
    created = {row["decision_id"]: row["created_at_utc"] for row in db.q_raw(
        "select decision_id,created_at_utc from same_side_decisions where case_id=? and scope='group'", [case_id])}
    members = set(members)
    return [{"decision_id": decision_id, "seq": seq,
             "created_at": created[decision_id].isoformat(sep=" ", timespec="minutes")}
            for decision_id, seq, flows in sorted(cliques, key=lambda item: -item[1]) if len(members & set(flows)) > 1]


def groups_for_rows(case_id, flow_ids):
    """Groups touching these records, each with its first page of pairs (context modal)."""
    if not flow_ids:
        return []
    keys = [row["group_key"] for row in db.q_raw("""select distinct group_key from same_side_group_members
        where case_id=? and flow_id in (select unnest(?::bigint[])) order by group_key""",
        [case_id, sorted({int(value) for value in flow_ids})])]
    if not keys:
        return []
    groups, rows = _groups(case_id)
    resolved = _resolve(case_id, groups, rows)
    notes = resolved[3]
    result = []
    for key in keys:
        members = [str(row["flow_id"]) for row in db.q_raw(
            "select flow_id from same_side_group_members where case_id=? and group_key=? order by flow_id", [case_id, key])]
        stored = db.q_raw("""select oversize,coalesce(settled,false) settled from same_side_groups
            where case_id=? and group_key=?""", [case_id, key])
        anchor = next((int(value) for value in sorted(flow_ids, key=int) if str(value) in members), None)
        page = pair_page(case_id, key, anchor=anchor, analysis=(groups, rows, resolved))
        # Standing answers that do not apply now, with the reason (M6, L5).
        dormant = [{"decision_id": decision_id, "verdict": verdict, "reason": reason, "message": DORMANT[reason],
                    "member_ids": [str(flow_id) for flow_id in touched]}
                   for decision_id, (reason, verdict, touched) in sorted(notes.items())
                   if {str(flow_id) for flow_id in touched} & set(members)]
        if stored and stored[0]["oversize"]:
            open_left = not stored[0]["settled"]
        else:
            open_left = bool(db.q_raw("""select 1 from same_side_group_pairs where case_id=? and group_key=?
                and judged is null limit 1""", [case_id, key]))
        result.append({"group_key": key, "member_ids": members, "open": open_left, "oversize": bool(stored and stored[0]["oversize"]),
                       "pair_page": page, "dormant": dormant,
                       "group_verdicts": _group_verdicts(case_id, rows, [int(flow_id) for flow_id in members])})
    return result


def _mirror_conflict(case_id, groups, rows, classes, left, right, apart):
    """Why joining two same-side classes contradicts the user's same-pair answers, or None (B2).

    One payment cannot be the same transfer as two payments of the other
    ledger, nor both the same transfer as a record and not it. The other
    ledger's records are read through its own same-side classes as they
    stand: two of its records judged one payment are one, and two still
    open in one pending group may yet be one (final review of d95b76e, low
    2), so the answers on both ledgers can be given in any order. Records
    the user told apart, or that no pending group joins, are two payments.
    """
    return _mirror_checker(case_id, groups, rows, classes, apart)(left, right)


def _mirror_checker(case_id, groups, rows, classes, apart):
    """Read standing decisions once when checking more than one possible overlap."""
    from . import mirror_pairs
    facts, _, _ = mirror_pairs._standing(case_id)
    same, told_apart = defaultdict(set), defaultdict(set)
    for pair, (relation, _) in facts.items():
        first, second = sorted(pair)
        target = same if relation == "same" else told_apart
        target[first].add(second)
        target[second].add(first)
    in_group = {flow_id: group["key"] for group in groups for flow_id in group["members"]}

    def partners(table, root):
        return {classes.find(flow_id) for member in classes.members(root) for flow_id in table.get(member, ())}

    def may_be_one(first, second):
        return first == second or (in_group.get(first) is not None and in_group.get(first) == in_group.get(second)
                                   and _judged(rows, classes, first, second, apart) is None)

    def check(left, right):
        left_same, right_same = partners(same, left), partners(same, right)
        if any(not may_be_one(first, second) for first in left_same for second in right_same):
            return "这两条已分别与对侧账本的两笔不同付款认定为同一笔转账（同笔认定），不能再是同一笔；请先撤回那项同笔认定"
        if left_same & partners(told_apart, right) or right_same & partners(told_apart, left):
            return "其中一条与对侧账本某条记录已认定为同一笔转账，另一条已认定与它不是同一笔（同笔认定）；请先撤回那项认定"
        return None

    return check


def _named(case_id, decision_ids):
    """``（第 N 项认定，time）`` for the decisions a refusal points to (L11), in this computer's time zone as the group shows it."""
    if not decision_ids:
        return ""
    found = db.q_raw("""select seq,created_at_utc,coalesce(scope,'pair') as scope from same_side_decisions
        where case_id=? and decision_id in (select unnest(?::varchar[])) order by seq""", [case_id, sorted(set(decision_ids))])
    return "（" + "、".join(f"第 {row['seq']} 项{'整组' if row['scope'] == 'group' else ''}认定，"
                           f"{row['created_at_utc'].replace(tzinfo=datetime.timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M')}" for row in found[:4]) + "）"


def decide(case_id, group_key, member_ids, verdict, expected_revision, *, scope="pair", actor="user"):
    """Record one answer about two flows (or every pair) of a pending group and refresh the counts.

    ``same`` counts two flows as one payment, ``separate`` closes the pair
    (``scope="group"``: every pair of the group, ``member_ids`` naming all
    its members), ``open`` withdraws the earlier answer (for a group, its
    latest group verdict). Refusals: ``analysis_revision_stale`` and
    ``same_side_group_changed`` (409), ``same_side_pair_invalid`` (422),
    ``same_side_pair_already_judged`` and ``same_side_conflict`` (409, a
    "same" that would join two flows whose numbers differ part by part or
    that the user told apart, a "separate" of two flows other answers join:
    the message names those answers; withdraw them first).
    """
    from datetime import datetime, timezone
    from uuid import uuid4
    from . import analysis_snapshot, mirror_pairs
    from .services import tracing
    from .services.cases import ServiceError
    if verdict not in VERDICTS or scope not in ("pair", "group"):
        raise ServiceError(422, "same_side_pair_invalid", "认定只能是同一笔、不是同一笔或撤回认定")
    if scope == "group" and verdict == "same":
        raise ServiceError(422, "same_side_pair_invalid", "整组只能认定“都不是同一笔”或撤回该认定")
    named = sorted({int(value) for value in member_ids})
    if scope == "pair" and (len(named) != 2 or len(member_ids) != 2):
        raise ServiceError(422, "same_side_pair_invalid", "须恰好指定同一组的两条记录")
    with db.case_headroom("same_side_decision", case_id), tracing.following(case_id), db._lock, db.case_transaction(case_id):
        if analysis_snapshot.revision(case_id) != expected_revision:
            raise ServiceError(409, "analysis_revision_stale", "分析已更新，请重新打开追踪核对后再认定")
        members = {row["flow_id"] for row in db.q_raw(
            "select flow_id from same_side_group_members where case_id=? and group_key=?", [case_id, group_key])}
        if not members or not set(named) <= members or scope == "group" and set(named) != members:
            raise ServiceError(409, "same_side_group_changed", "同侧待核分组已变化，请重新打开追踪核对")
        groups, rows = _groups(case_id)
        group = next((item for item in groups if item["key"] == group_key), None)
        if group is None:
            raise ServiceError(409, "same_side_group_changed", "同侧待核分组已变化，请重新打开追踪核对")
        classes, apart, standing, _ = _resolve(case_id, groups, rows)
        along = []
        if scope == "group":
            supersedes = None
            if verdict == "open":
                found = _group_verdicts(case_id, rows, group["members"])
                if not found:
                    raise ServiceError(409, "same_side_pair_already_judged", "这一组没有整组认定可撤回")
                supersedes = found[0]["decision_id"]
            elif not _any_open(group, rows, classes, apart):
                raise ServiceError(409, "same_side_pair_already_judged", "这一组已没有待认定的一对")
            side_rows = sorted({("group", *row["identity"], flow_id) for flow_id in group["members"] for row in rows[flow_id]})
        else:
            left, right = named
            if _pair_relation(group, left, right) is None:
                raise ServiceError(422, "same_side_pair_invalid", "这两条记录的编号已能区分，不是待核的一对")
            pair = frozenset((left, right))
            current = standing.get(pair, ("open", None, None))
            along = _together(case_id, groups, rows, classes, apart, standing, _standing(case_id, rows)[1], {pair})[pair] - {pair}
            if verdict == "separate" and current[0] == "same" and any(standing[other][2] < current[2] for other in along):
                # The answer stands on another row of the couple: that one is taken back first.
                current = ("open", None, None)
            joined = classes.find(left) == classes.find(right)
            if verdict == "separate" and joined and current[0] != "same":
                chain = [decision_id for decision_id, first, _ in classes.joined if classes.find(first) == classes.find(left)]
                raise ServiceError(409, "same_side_conflict",
                                   f"这两条已由其他认定{_named(case_id, chain)}并为同一笔；请先撤回那项认定" if chain else
                                   "这两条按关联编号规则是同一笔的两条观察（编号对应、两端与金额相同），不能认定为两笔")
            if verdict == "separate" and current[0] != "same" and (found := _joined_by_twins(case_id, classes, left, right)):
                raise ServiceError(409, "same_side_conflict", f"这两条已由其他认定{_named(case_id, found)}并为同一笔；请先撤回那项认定")
            contested = frozenset((left, right)) in classes.contested
            if verdict == "same" and joined or verdict == "separate" and current[0] == "separate" and not contested:
                raise ServiceError(409, "same_side_pair_already_judged",
                                   "这一对已认定为同一笔" if verdict == "same" else "这一对已认定不是同一笔")
            if verdict == "open" and current[0] == "open":
                raise ServiceError(409, "same_side_pair_already_judged", "这一对尚无认定可撤回；整组认定请在组上撤回")
            if verdict == "same" and (message := _mirror_conflict(case_id, groups, rows, classes, left, right, apart)):
                raise ServiceError(409, "same_side_conflict", message)
            if contested and current[0] == "separate":
                # Answered "same" this time: its own earlier answer is the one replaced.
                apart.pairs.pop(frozenset((left, right)), None)
            if verdict == "same" and (found := _conflicts(rows, classes, left, right, apart)):
                reason, blocking = found
                if reason == "proved":
                    raise ServiceError(409, "same_side_conflict", DORMANT[reason])
                raise ServiceError(409, "same_side_conflict",
                                   f"其中一条已与编号逐段不同的记录认定为同一笔{_named(case_id, blocking)}；请先撤回那项认定"
                                   if reason == "distinct" else
                                   f"两组记录之间已有“不是同一笔”的认定{_named(case_id, blocking)}；请先撤回那项认定")
            supersedes = current[1]
            side_rows = _sides(rows, left, right)
        seq = db.q_raw("select coalesce(max(seq),0) n from same_side_decisions where case_id=?", [case_id])[0]["n"] + 1
        decision_id = uuid4().hex
        # One answer about several pairs is stored for each of them, at one moment: a decision that stands for two pairs once.
        answers, replaced = [(decision_id, supersedes, side_rows)], {supersedes} - {None}
        for other in sorted(map(sorted, along)):
            earlier = standing.get(frozenset(other), (None, None))[1]
            if earlier is None or earlier not in replaced:
                replaced.add(earlier)
                answers.append((uuid4().hex, earlier, _sides(rows, *other)))
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        db.x("""insert into same_side_decisions(case_id,decision_id,seq,verdict,actor,policy,created_at_utc,supersedes,scope)
                select ?,unnest(?::varchar[]),unnest(?::bigint[]),?,?,?,?,unnest(?::varchar[]),?""",
             [case_id, [each for each, *_ in answers], [*range(seq, seq + len(answers))], verdict, actor, POLICY, now, [earlier for _, earlier, _ in answers], scope])
        db.x("""insert into same_side_decision_members(case_id,decision_id,side,source_sha256,source_size,member_path,
                    member_sha256,source_row,flow_id)
                select ?,unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::varchar[]),
                    unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::bigint[])""",
             [case_id, *map(list, zip(*((each, *row) for each, _, listed in answers for row in listed)))])
        # An answer that cannot take effect now is refused, never accepted dormant (review of e1ad329).
        notes = _resolve(case_id, *_groups(case_id))[3]
        if (dormant := notes.get(decision_id)) is not None:
            raise ServiceError(409, "same_side_conflict", f"这项认定现在不能生效：{DORMANT[dormant[0]]}")
        # Nor is it for one of the other pairs: that one stays asked.
        if idle := [each for each, *_ in answers if each in notes]:
            for table in ("same_side_decision_members", "same_side_decisions"):
                db.x(f"delete from {table} where case_id=? and decision_id in (select unnest(?::varchar[]))", [case_id, idle])
        from . import account_identity, account_keys, case_reversals, counterparty_copies, evidence_resolution
        # Which records of a ledger state one leg goes by the answers too: that is read again, and what was read stands until then.
        told = db.q_raw("""select 1 from ledger_leg_folds
            where case_id=? and flow_id in (select unnest(?::bigint[])) limit 1""", [case_id, sorted(members)])
        if told:
            account_identity.read_again(case_id)
        if typed := counterparty_copies.typed(case_id):
            # The end that typed evidence names was set aside for the party the copies name: read again.
            evidence_resolution.rebuild(case_id)
        if typed or case_reversals.concerned(case_id):
            # Which records are one payment decides which original a reversal of another file takes back.
            from . import event_resolution
            event_resolution.rebuild(case_id, force_full=typed)
        else:
            rebuild(case_id)
            if counterparty_copies.follow_folds(case_id):
                account_keys.refresh(case_id)
            mirror_pairs.rebuild(case_id)
        analysis_snapshot.invalidate(case_id, refresh_source_index=False)
        revision = analysis_snapshot.revision(case_id)
    return {"decision_id": decision_id, "group_key": group_key, "verdict": verdict, "analysis_revision": revision}


def _sides(rows, left, right):
    """The original rows of a pair's two flows, as an answer stores them."""
    return sorted({(side, *row["identity"], flow_id) for side, flow_id in (("left", left), ("right", right)) for row in rows[flow_id]})


def valid_decision_ids(case_id):
    """Decisions a package carries (M7): every one no later decision replaced, dormant or not.

    Their rows always belong to the case's sources, withdrawn ones included,
    which the package carries too.
    """
    return [row["decision_id"] for row in db.q_raw("""
        select d.decision_id from same_side_decisions d where d.case_id=?
          and not exists (select 1 from same_side_decisions e where e.case_id=d.case_id and e.supersedes=d.decision_id)
          and not exists (
            select 1 from same_side_decision_members m where m.case_id=d.case_id and m.decision_id=d.decision_id
              and not exists (select 1 from import_sources s join import_members im
                on im.case_id=s.case_id and im.source_id=s.source_id
                where s.case_id=m.case_id and s.sha256=m.source_sha256 and s.size_bytes=m.source_size
                  and im.member_path=m.member_path and im.sha256=m.member_sha256))
        order by d.seq""", [case_id])]
