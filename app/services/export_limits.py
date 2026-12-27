"""Tables that may have been cut where a platform's export limit stops them. A clue, never a decision.

An account, or a whole member, whose ledger rows number an exact multiple of
STEP (at least LEAST) may have been exported up to a limit, with the rest left
out. Nothing here changes a row, a total or a question: the import's receipt
states it (`table_summary.export_limit_suspects`), and a reader of the case
(`open_ends`) takes care not to conclude anything past the last row.

An export stops at its last row. Listed from early to late, what is missing
lies after that row's time; listed from late to early, before it. Where the
order cannot be told, either side may be missing.

What the bank itself states (查询反馈结果原因：查询时间范围超限) is certain and
kept apart: `stated`, and `table_summary.query_limits` in the receipt.

Everything is computed from the stored journal and flows, so a case restored
from a package answers alike, and importing the rest of a table, or
withdrawing it, changes the answer at once. A source imported before the
journal kept what the bank states has no `stated` entry until it is read again.
"""
import json
import re

from app import account_keys, db, feedback_limits, source_ledger, table_structure_reading as structure, table_tiered_headers

STEP, LEAST = 1000, 2000
# Of the times that change from row to row, how many may run against the order of the list.
_AGAINST = 0.01
# How many journal rows of a case are numbered in one query, a larger source apart: enough for many small files at
# once, and few enough for the memory of a small machine.
_BATCH = 500_000
# Rows that are no posting of a ledger: headings, notes, totals.
_NOT_LEDGER = ("blank_record", "repeated_header", "preamble", "auxiliary_table", "feedback_only",
               table_tiered_headers.PARENT_REASON, structure.UPPER_HEADER_REASON, structure.ROW_GROUP_REASON,
               structure.SUMMARY_ROW_REASON, structure.FOOTER_REASON, structure.TOTAL_REASON,
               # Of a table not read as postings no count says anything of a ledger.
               "unknown_table", "ambiguous_region_header")

# A held row has no flow: its own account and time are what the row itself was read to state. The details are
# read for those rows alone; joined whole they outgrow the memory of a large case.
_ROWS = """
    kept as (
        select r.source_id, r.member_path, r.source_row, r.record_no, f.id as flow_id, f.self_account, f.trade_time
        from import_records r
        left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        left join flows f on f.case_id=s.case_id and f.id=s.flow_id
        where r.case_id=? and r.source_id in (select unnest(?::varchar[])) {where}
          and r.disposition not in ('auxiliary','attachment') and r.reason_code not in (select unnest(?::varchar[]))
    ), held as (
        select source_id, record_no, evidence->>'$.row.self_account' as self_account, evidence->>'$.row.trade_time' as trade_time
        from (select r.source_id, r.record_no, json_extract_string(r.details_json, '$.source_ledger_evidence')::json as evidence
        from import_records r where r.case_id=? and r.source_id in (select unnest(?::varchar[])) {where}
          and r.disposition not in ('imported','duplicate','auxiliary','attachment','non_transaction'))
    ), ledger_rows as (
        select k.source_id, k.member_path, k.source_row, k.flow_id,
               nullif(trim(coalesce(k.self_account, h.self_account,
                                    i.account_value, i.card_value, '')), '') as account,
               coalesce(k.trade_time, try_cast(h.trade_time as timestamp)) as stamp
        from kept k
        left join held h on k.flow_id is null and h.source_id=k.source_id and h.record_no=k.record_no
        left join import_identity_cells i on k.flow_id is null and i.case_id=? and i.source_id=k.source_id
             and i.record_no=k.record_no and i.side='self'
    )"""


def _rows(case_id, sources, member=None):
    """(the ``ledger_rows`` CTE of those sources, or of one member of theirs, its parameters)."""
    where, bound = ("and r.member_path=?", [member]) if member is not None else ("", [])
    scope = [int(case_id), list(sources), *bound]
    return _ROWS.format(where=where), [*scope, list(_NOT_LEDGER), *scope, int(case_id)]


def _spelling(account):
    return re.sub(r"[\s'-]", "", account)


def _full(case_id, sources):
    """([(source, member, account or None for the whole member, rows)] numbering what an export may stop at,
    {account as spelled: its members})."""
    # No account has more rows than its member, and those are counted from the journal alone: most imports end here.
    members = db.q_raw("""select source_id, count(*) as n from import_records r where r.case_id=?
            and r.source_id in (select unnest(?::varchar[])) and r.disposition not in ('auxiliary','attachment')
            and r.reason_code not in (select unnest(?::varchar[]))
        group by source_id, member_path order by source_id""", [int(case_id), list(sources), list(_NOT_LEDGER)])
    if not any(row["n"] >= LEAST for row in members):
        return [], {}
    sizes = {}
    for row in members:
        sizes[row["source_id"]] = sizes.get(row["source_id"], 0) + row["n"]
    batches, held = [], _BATCH
    for source, n in sizes.items():
        if held + n > _BATCH:
            batches.append([])
            held = 0
        batches[-1].append(source)
        held += n
    counted = []
    for batch in batches:
        rows, bound = _rows(case_id, batch)
        counted += db.q_raw(f"""with {rows} select source_id, member_path, account, count(*) as n from ledger_rows
                group by source_id, member_path, account order by source_id, member_path, account""", bound)
    total, full, holders = {}, [], {}
    for row in counted:
        key = row["source_id"], row["member_path"]
        total[key] = total.get(key, 0) + row["n"]
        if row["account"] is not None:
            holders.setdefault(_spelling(row["account"]), set()).add(key)
        if row["account"] is not None and row["n"] >= LEAST and row["n"] % STEP == 0:
            full.append((*key, row["account"], row["n"]))
    named = {(source, member, n) for source, member, _account, n in full}
    # A member of one account is that account's.
    return full + [(*key, None, n) for key, n in total.items()
                   if n >= LEAST and n % STEP == 0 and (*key, n) not in named], holders


def _listing(case_id, source_id, member, accounts):
    """{account, or None for all its rows: first and last row, times and order} of a member's rows,
    for those accounts and the one its last row belongs to."""
    rows, bound = _rows(case_id, [source_id], member)

    def read(account, among, order, group, values):
        return db.q_raw(f"""with {rows}, steps as (
                select *, lag(stamp) over ({order}) as previous from ledger_rows {among})
            select {account} as account, min(source_row) as first_row, max(source_row) as last_row,
                   arg_min_null(stamp, source_row) as first_time, arg_max_null(stamp, source_row) as last_time,
                   arg_max_null(flow_id, source_row) as last_flow, arg_max_null(account, source_row) as last_account,
                   count(*) filter (where stamp > previous) as later, count(*) filter (where stamp < previous) as earlier,
                   quantile_disc(abs(epoch(stamp) - epoch(previous)), 0.95) filter (where stamp <> previous) as step
            from steps {group}""", [*bound, *values])

    [whole] = read("null", "", "order by source_row", "", [])
    named = sorted({account for account in (*accounts, whole["last_account"]) if account is not None})
    return {None: whole, **{row["account"]: row for row in read(
        "account", "where account in (select unnest(?::varchar[]))", "partition by account order by source_row",
        "group by account", [named])}}


def _listed(row):
    changes = row["later"] + row["earlier"]
    first, last = row["first_time"], row["last_time"]
    if not changes or first is None or last is None:
        return None
    if first < last and row["earlier"] <= changes * _AGAINST:
        return "forward"
    return "reverse" if first > last and row["later"] <= changes * _AGAINST else None


def _text_time(value):
    return value and value.isoformat(sep=" ")


def _found(case_id, sources, documents):
    """[(suspect, the end of its last account's rows)]; ``documents`` maps (source, member) to its heading rows."""
    found, listings = [], {}
    full, holders = _full(case_id, sources)
    for source_id, member, account, n in full:
        if (source_id, member) not in listings:
            listings[source_id, member] = _listing(
                case_id, source_id, member, [other for *at, other, _n in full if at == [source_id, member]])
        listing = listings[source_id, member]
        row = listing[account]
        # Of a member of several accounts, the one its last row belongs to is the one it stops in.
        own = listing.get(row["last_account"], row)
        headers = [at for at in documents.get((source_id, member), ()) if at < row["first_row"]]
        found.append(({
            "source_id": source_id, "scope": "member" if account is None else "account", "member_path": member,
            "header_row": max(headers, default=None), "self_account": account, "rows": n,
            "first_row": row["first_row"], "last_row": row["last_row"],
            "first_time": _text_time(row["first_time"]), "last_time": _text_time(row["last_time"]),
            "listed": _listed(row)},
            {"source_id": source_id, "member_path": member, "self_account": row["last_account"], "listed": _listed(own),
             "flow": row["last_flow"], "step": own["step"],
             "elsewhere": len(holders.get(_spelling(row["last_account"] or ""), ())) > 1}))
    return found


def _headings(source_id, documents):
    return {(source_id, document["member_path"]): document.get("header_rows") or () for document in documents or ()}


def suspects(case_id, source_id, documents):
    """The receipt's entries for one source just written, in the caller's transaction.

    One that another member of the same source goes on from, in time or balance, is not listed."""
    return [{key: value for key, value in entry.items() if key != "source_id"}
            for entry, end in _found(case_id, [source_id], _headings(source_id, documents))
            if not any(_continued(case_id, end, [source_id]))]


def stated(case_id, sources=None):
    """The queries the bank says went past its limit, once per member and account. Certain, not a clue.

    Without an account, what the bank says is of the file. ``from`` and ``to`` are the days it did answer for."""
    found = {}
    for row in db.q_raw(f"""select r.source_id, r.member_path, r.source_row,
                json_extract_string(r.details_json, '$.{feedback_limits.DETAIL_FIELD}') as stated
            from import_records r where r.case_id=? and r.source_id in (select unnest(?::varchar[]))
              and r.disposition='non_transaction' and r.reason_code in (select unnest(?::varchar[]))
              and contains(r.details_json, ?) order by r.source_id, r.record_no""",
            [int(case_id), _active(case_id) if sources is None else list(sources),
             list(feedback_limits.REASONS), feedback_limits.DETAIL_FIELD]):
        if (limit := feedback_limits.read(row["stated"])) is None:
            continue
        found.setdefault((row["source_id"], row["member_path"], *limit.values()), {
            "source_id": row["source_id"], "member_path": row["member_path"], "source_row": row["source_row"],
            "self_account": limit["account"] or None, "self_card": limit["card"] or None, "reason": limit["reason"],
            "answered_from": limit["from"] or None, "answered_to": limit["to"] or None})
    return list(found.values())


def query_limits(case_id, source_id):
    """The receipt's entries of ``stated`` for one source."""
    return [{key: value for key, value in entry.items() if key != "source_id"} for entry in stated(case_id, [source_id])]


_SPELLED = "regexp_replace({}, '[\\s\\p{{Z}}''\\-]', '', 'g')"
_MOVED = """case when f.self_account=f.payee_account and f.self_account is distinct from f.payer_account then f.amount
                 when f.self_account=f.payer_account and f.self_account is distinct from f.payee_account then -f.amount end"""


def _one_account(left, right):
    """One number written alike, or split into groups on one side only; split elsewhere it is another."""
    places, other = account_keys._splits(left), account_keys._splits(right)
    return places == other or not places or not other


def _closes(row, last, after):
    """Whether the balances of two postings standing next to each other meet; None where either states none."""
    if any(value is None for side in (row, last) for value in (side["balance"], side["moved"])):
        return None
    return (row["balance"] - row["moved"] == last["balance"] if after
            else row["balance"] == last["balance"] - last["moved"])


def _goes_on(case_id, end, last, sources):
    """Whether another member holds the last row itself and, standing next to it, the posting that follows.

    The cut member's own rows prove nothing, wherever else they are listed: a
    second copy, or a shorter earlier export, ends where this one does or before."""
    after = end["listed"] == "forward"
    holders = db.q_raw("""select distinct r.source_id, r.member_path, r.source_row from flow_sources s
            join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            where s.case_id=? and s.flow_id=? and s.source_id in (select unnest(?::varchar[]))
              and (s.source_id<>? or r.member_path<>?)""",
        [int(case_id), end["flow"], sources, end["source_id"], end["member_path"]])
    for held in holders:
        rows, bound = _rows(case_id, [held["source_id"]], held["member_path"])
        for side, nearest in ((">", "min"), ("<", "max")):
            # The nearest ledger row of this account, or of none it states, on each side of the last row.
            beside = db.q_raw(f"""with {rows}, near as (
                    select * from ledger_rows where source_row {side} ?
                      and (account is null or {_SPELLED.format("account")}={_SPELLED.format("?::varchar")}))
                select f.trade_time, f.balance, f.currency, f.self_account, {_MOVED} as moved,
                       exists (select 1 from flow_sources s join import_records r on r.case_id=s.case_id
                               and r.source_id=s.source_id and r.record_no=s.source_row
                               where s.case_id=f.case_id and s.flow_id=f.id and s.source_id=? and r.member_path=?) as known
                from near left join {source_ledger.settled_flows_sql(case_id, every=True)} f on f.case_id=? and f.id=near.flow_id
                where near.source_row=(select {nearest}(source_row) from near)""",
                [*bound, held["source_row"], end["self_account"], end["source_id"], end["member_path"], int(case_id)])
            if len(beside) == 1 and not beside[0]["known"] and beside[0]["trade_time"] is not None:
                [row] = beside
                if (row["currency"] == last["currency"] and _one_account(row["self_account"], end["self_account"])
                        and (row["trade_time"] >= last["trade_time"] if after else row["trade_time"] <= last["trade_time"])
                        and _closes(row, last, after) is not False):
                    return True
    return False


_ELSEWHERE = f"""own as (
        select s.flow_id from flow_sources s
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
        where s.case_id=? and s.source_id=? and r.member_path=?
    ), other as (
        select distinct f.id, s.source_id, r.member_path, f.trade_time, f.balance, f.self_account, {_MOVED} as moved
        from {{book}} f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
        where f.case_id=? and s.source_id in (select unnest(?::varchar[]))
          and f.id not in (select flow_id from own where flow_id is not null)
          and {_SPELLED.format("f.self_account")}={_SPELLED.format("?::varchar")}
          and f.currency is not distinct from ?)"""


def _meets(case_id, end, last, sources):
    """Whether the nearest posting elsewhere has a balance that meets the last row's.

    It shows that whatever is missing between them nets to zero, not that nothing is. Where either states no balance,
    time decides: a member of the same source that takes the account up where this one stops, and holds none of it
    before, meets it; so does another original whose next posting is no further off than nearly all of this list's are."""
    after = end["listed"] == "forward"
    side, nearest = (">", "min") if after else ("<", "max")
    book = source_ledger.settled_flows_sql(case_id, every=True)
    bound = [int(case_id), end["source_id"], end["member_path"], int(case_id), sources, end["self_account"], last["currency"]]
    beside = [row for row in db.q_raw(f"""with {_ELSEWHERE.replace("{book}", book)}
            select source_id, member_path, trade_time, balance, moved, self_account
            from other where trade_time {side}= ? and (trade_time=?
                or trade_time=(select {nearest}(trade_time) from other where trade_time {side} ?))""",
            [*bound, *[last["trade_time"]] * 3]) if _one_account(row["self_account"], end["self_account"])]
    closes = [_closes(row, last, after) for row in beside]
    if any(closes):
        return True
    unstated = [row for row, met in zip(beside, closes) if met is None]
    # A posting at the last row's own time may be a copy of it.
    if end["step"] and any(row["source_id"] != end["source_id"]
                             and 0 < abs((row["trade_time"] - last["trade_time"]).total_seconds()) <= end["step"]
                             for row in unstated):
        return True
    members = {(row["source_id"], row["member_path"]) for row in unstated if row["source_id"] == end["source_id"]}
    if not members:
        return False
    before = {(row["source_id"], row["member_path"]) for row in db.q_raw(f"""with {_ELSEWHERE.replace("{book}", book)}
            select distinct source_id, member_path from other where trade_time {"<" if after else ">"} ?""",
            [*bound, last["trade_time"]])}
    return bool(members - before)


def _continued(case_id, end, sources):
    """(whether another member goes on from the last row, whether the nearest posting elsewhere meets it)."""
    if not end["elsewhere"] or end["flow"] is None or end["listed"] is None:
        return False, False
    [last] = db.q_raw(f"select f.trade_time, f.balance, f.currency, {_MOVED} as moved from {source_ledger.settled_flows_sql(case_id, every=True)} f where f.case_id=? and f.id=?",
                      [int(case_id), end["flow"]])
    if last["trade_time"] is None:
        return False, False
    if _goes_on(case_id, end, last, sources):
        return True, True
    return False, _meets(case_id, end, last, sources)


def _active(case_id):
    """The case's sources in force."""
    return [row["source_id"] for row in db.q_raw("""select s.source_id from import_sources s where s.case_id=?
            and not exists (select 1 from import_source_operations o
                            where o.case_id=s.case_id and o.source_id=s.source_id and not o.active)
            order by s.source_id""", [int(case_id)])]


def _canvas_keys(case_id, numbers, flows=()):
    """{number: the accounts the canvas shows it as}, from every place the case writes it: an end, or an own card.
    Written in one piece on one side and in groups on the other it is the same number."""
    found = {number: set() for number in numbers}
    if not numbers:
        return found
    for row in db.q_raw(f"""with wanted as (select unnest(?::varchar[]) as number),
                ends as (select raw_self_account as number, self_account as account from ledger_key_flows where case_id=?
                    union select raw_payer_account, payer_account from ledger_key_flows where case_id=?
                    union select raw_payee_account, payee_account from ledger_key_flows where case_id=?
                    union select c.own_card, f.self_account from flow_source_cards c
                        join ledger_key_flows f on f.case_id=c.case_id and f.id=c.flow_id where c.case_id=?)
            select distinct w.number, e.number as written, e.account from wanted w
            join ends e on {_SPELLED.format("e.number")}={_SPELLED.format("w.number")} where e.account<>''""",
            [list(numbers), *[int(case_id)] * 4]):
        if _one_account(row["written"], row["number"]):
            found[row["number"]].add(row["account"])
    return found


def open_ends(case_id, account=None):
    """The suspected cuts of the case's sources in force that nothing else in the case goes on from.
    With ``account``, as the canvas shows it, only those of the sources that write its own ledger; an entry of
    another account they list is then not looked for in the rest of the case.

    Each is a receipt entry with its ``source_id``, ``last_account`` (the own
    account of the last row, as the file writes it) and ``missing``: "after" or
    "before" the last row's time, or "either". Only a member that lists the
    last row and the posting next to it closes an account's cut. A table
    beginning after the last row leaves it open, with ``meets`` true where the
    two balances meet, or, one not being stated, the postings go on in time
    (`_meets`): rows may still be missing between them. A member's
    own cut says nothing about which of its accounts lost rows, so it is never
    taken as closed; ``meets`` is then of its last account.
    """
    sources = _active(case_id)
    if not sources:
        return []
    read = sources if account is None else [row["source_id"] for row in db.q_raw("""select distinct s.source_id
            from flow_sources s join ledger_key_flows f on f.case_id=s.case_id and f.id=s.flow_id
            where s.case_id=? and f.self_account=? and s.source_id in (select unnest(?::varchar[])) order by s.source_id""",
        [int(case_id), account, sources])]
    found = _found(case_id, read, {}) if read else []
    if found:
        named = sorted({entry["source_id"] for entry, _end in found})
        documents = {}
        for row in db.q_raw("""select import_id, json_extract(result_json, '$.table_summary.documents') as documents
                from import_sessions where case_id=? and import_id in (select unnest(?::varchar[]))""", [int(case_id), named]):
            documents.update(_headings(row["import_id"], json.loads(row["documents"] or "[]")))
        for entry, _end in found:
            headers = documents.get((entry["source_id"], entry["member_path"]), ())
            entry["header_row"] = max((at for at in headers if at < entry["first_row"]), default=None)
    opened = []
    for entry, end in found:
        goes_on, meets = _continued(case_id, end, sources)
        if not goes_on or entry["scope"] == "member":
            opened.append({**entry, "missing": {"forward": "after", "reverse": "before"}.get(entry["listed"], "either"),
                           "meets": meets, "last_account": end["self_account"]})
    return opened


def _when(entry):
    if entry["missing"] == "after":
        return f"{entry['last_time']} 之后"
    return f"{entry['last_time']} 之前" if entry["missing"] == "before" else "前后"


def said(entry):
    """What the bank states, for the pending list, with the days it did answer for where the words are cut."""
    answered = (f"，已查到的区间为 {entry['answered_from']} 至 {entry['answered_to']}"
                if entry["answered_from"] and "只查询" not in entry["reason"] else "")
    return f"银行反馈：{entry['reason']}{answered}，本人流水不全"


def ledger_open(case_id, account, side, at):
    """Whether rows of this account's own ledger may be missing "after" the time ``at``, or "before" it: a
    suspected cut nothing goes on from, where the balances meet too, or a query the bank says went past its limit.
    What a list may lack before its last row can lie after ``at``, between two originals of one ledger.

    A member cut as a whole does not say whose rows are gone, so it leaves every ledger it lists open; a limit
    stated for no account, or for a card alone that the case knows no account of, is of the source."""
    def reaches(entry):
        if entry["missing"] in (side, "either") or not entry["last_time"] or at is None:
            return True
        # By whole days: a row may state no more than its date.
        end, day = entry["last_time"][:10], str(at)[:10]
        return end >= day if side == "after" else end <= day

    cuts = [entry for entry in open_ends(case_id, account) if reaches(entry)]
    limits = stated(case_id)
    cards = _canvas_keys(case_id, sorted({entry["self_card"] for entry in limits if entry["self_card"] and not entry["self_account"]}))
    places = [(entry["source_id"], entry["member_path"]) for entry in cuts if entry["scope"] == "member"]
    places += [(entry["source_id"], None) for entry in limits if not entry["self_account"] and not cards.get(entry["self_card"])]
    if places and db.q_raw("""select 1 from flow_sources s
            join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            join ledger_key_flows f on f.case_id=s.case_id and f.id=s.flow_id
            join (select unnest(?::varchar[]) as source_id, unnest(?::varchar[]) as member_path) p
              on p.source_id=s.source_id and (p.member_path is null or p.member_path=r.member_path)
            where s.case_id=? and f.self_account=? limit 1""",
            [*map(list, zip(*places)), int(case_id), account]):
        return True
    numbers = {entry["last_account"] for entry in cuts if entry["last_account"]}
    numbers |= {number for entry in limits for number in (entry["self_account"], entry["self_card"]) if number}
    return any(account in keys for keys in _canvas_keys(case_id, sorted(numbers)).values())


def incomplete_ledgers(case_id):
    """({canvas account: notes} to ask for again, the ``stated`` entries that name no account)."""
    limits = stated(case_id)
    cuts = [entry for entry in open_ends(case_id) if not entry["meets"] and entry["last_account"]]
    named = [entry for entry in limits if entry["self_account"] or entry["self_card"]]
    numbers = ({number for entry in named for number in (entry["self_account"], entry["self_card"]) if number}
               | {entry["last_account"] for entry in cuts})
    keys = _canvas_keys(case_id, sorted(numbers))
    notes = {}

    def add(note, *stated_as):
        """Of the first of those numbers the case knows, or of the first."""
        for account in next(filter(None, (keys[number] for number in stated_as)), {stated_as[0]}):
            if note not in notes.setdefault(account, []):
                notes[account].append(note)

    for entry in named:
        # The account where the row states one: a card may since have been moved to another.
        add(said(entry), *filter(None, (entry["self_account"], entry["self_card"])))
    for entry in cuts:
        add(f"本人流水疑似截断：一份原件恰为 {entry['rows']} 行，{_when(entry)}可能有缺", entry["last_account"])
    return notes, [entry for entry in limits if entry not in named]
