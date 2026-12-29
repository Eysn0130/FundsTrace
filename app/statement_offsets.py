"""An explicit reversal whose original is in a different registered statement.

Only an unambiguous return to the prior balance is eligible. The ordered
calculation has no authority to take a row out of the financial view.
The active original positions and their declarations decide that here.
"""
from array import array
from collections import defaultdict
from datetime import datetime, time
import json
import re

from . import counterparty, db, native, source_ledger, table_amount_sign, table_contracts, time_precision
from .money import money_cents

POLICY = "statement-reversal-62d3-v3"


def _reference(rows):
    """Independent integer-cent check. Both outside clocks must be unique too."""
    found = []
    for i in range(2, len(rows) - 1):
        if not rows[i][4]:
            continue
        before, paid, offset, after = rows[i-2:i+2]
        if len({row[0] for row in (before, paid, offset, after)}) != 1:
            continue
        if (any(row[1] is None or row[3] is None for row in (before, paid, offset, after))
                or not before[1] < paid[1] < offset[1] < after[1]
                or i > 2 and rows[i-3][:2] == before[:2]
                or i+2 < len(rows) and rows[i+2][:2] == after[:2]):
            continue
        if before[3] == offset[3] and paid[2] and offset[2] and paid[2] == -offset[2]:
            if after[2] and paid[3] - before[3] == paid[2] and after[3] - offset[3] == after[2]:
                found.append(i)
    return found


def _windows(pages):
    """At most three rows before and two after a pivot. The keys
    are *exact* local book numbers, not hashes. No product of candidates.
    """
    carry = []
    scan = native.core.returning_movements if native.core else _reference
    for page in pages:
        data = carry + page
        # The last two pivots still need to see the next page.
        for i in scan([row[1:] for row in data]):
            if i >= len(carry) - 2 and i < len(data) - 2:
                yield tuple(row[0] for row in data[i-2:i+2])
        carry = data[-5:]
    for i in scan([row[1:] for row in carry]):
        if i == len(carry) - 2:
            yield tuple(row[0] for row in carry[i-2:i+2])


def _candidates(case):
    # Read the pre-projection case, including each already excluded row.
    # An old exclusion cannot hide a rival or manufacture adjacency.
    query = """with targets as materialized (
            select distinct l.flow_id from statement_reversal_marks m
            join flow_sources l on l.case_id=m.case_id and l.source_id=m.source_id and l.source_row=m.record_no
            where m.case_id=$1),
        books as materialized (
            select f.self_account,f.currency,min(f.id) book from flows f
            semi join targets t on f.id=t.flow_id
            where f.case_id=$1 and coalesce(f.self_account,'')<>'' and coalesce(f.currency,'')<>''
            group by f.self_account,f.currency),
        numbers as materialized (
            select distinct f.self_account,trim(f.trade_no) serial from flows f
            semi join targets t on f.id=t.flow_id where f.case_id=$1),
        twice as (
            select f.self_account,trim(f.trade_no) serial from flows f
            semi join numbers n on n.self_account=f.self_account and n.serial=trim(f.trade_no)
            where f.case_id=$1 group by f.self_account,trim(f.trade_no) having count(*)=2),
        blocked as (
            select distinct f.self_account from flows f where f.case_id=$1 and
               (coalesce(f.currency,'')='' or f.trade_time is null or not isfinite(f.trade_time)
                or f.trade_time_utc is not null or f.trade_time=date_trunc('day',f.trade_time)))
        select f.id,b.book,epoch_us(f.trade_time),
            case when f.amount>0 and f.payer_account<>f.payee_account then
                case f.self_account
                    when f.payer_account then -cast(f.amount::decimal(20,2)*100 as bigint)
                    when f.payee_account then cast(f.amount::decimal(20,2)*100 as bigint) end end,
            cast(f.balance::decimal(20,2)*100 as bigint),t.flow_id is not null and n.serial is not null
        from flows f join books b using(self_account,currency)
        left join targets t on t.flow_id=f.id
        left join twice n on n.self_account=f.self_account and n.serial=trim(f.trade_no)
        anti join blocked u on u.self_account=f.self_account
        where f.case_id=$1 order by b.book,f.trade_time,f.id"""
    ids = array("q")
    with db.raw_rows(query, [case], batches=True) as pages:
        for window in _windows(pages):
            ids.extend(window)
    return ids


def _support(link, flow):
    """Validate one complete statement position before relying on it.
    Multiple readings of that position must agree with the stored row.
    """
    from .account_identity import _transaction_serial
    details = json.loads(link["details_json"])
    if (link["disposition"] not in ("imported", "duplicate") or not link["member_hash"]
            or not table_contracts.validate_details(details, link["disposition"])
            or details.get("source_account_column") != "mapped_self_account"
            or details.get("direction_basis") != "explicit_direction"
            or details.get("trade_no_basis") not in (None, "source_transaction_id")
            or not details.get(source_ledger.FIELD)
            or any(k in details for k in (
                "cancellation_role", "reversal_pair_row", "source_book_kind", "source_field_evidence_limited",
                "source_time_evidence_limited", "event_reference", "balance_statement"))):
        return
    if link["origin"] != "package" or link["identity_record"] is not None:
        if (link["key_from"] != "account" or link["account_value"] != flow["self_account"]
                or not link["account_column"] or link["card_value"] or link["joined_value"]
                or link["others_json"] not in (None, "", "[]")):
            return
    observation = source_ledger.validate(details[source_ledger.FIELD])
    row = observation["row"]
    if (observation["kind"] != "financial" or observation["issues"] or observation["own_card"]
            or observation["source_currency"] != row["currency"] or not row["currency"]
            or observation["header_scope"] != 1 or observation["balance_before"] is not None
            or observation["reported_status"] not in ("unknown", "success")
            or row["balance"] is None or row["trade_time_utc"] or row["trade_time_offset"]):
        return
    for field in source_ledger.FLOW_FIELDS:
        if field in ("amount", "balance"):
            if flow[field] is None or money_cents(row[field]) != money_cents(flow[field]):
                return
        elif field == "trade_time":
            if flow[field] != datetime.fromisoformat(row[field]):
                return
        elif (row[field] or "") != (flow[field] or ""):
            return
    own = row["self_account"]
    if (not counterparty.given(own) or not counterparty.given(row["payer_account"])
            or not counterparty.given(row["payee_account"]) or row["payer_account"] == row["payee_account"]
            or own != row["payer_account" if observation["direction"] == "out" else "payee_account"]
            or flow["trade_time"].time() == time.min or not time_precision.writes_seconds(
                {"time_evidence": details.get("source_time_evidence")}, stamp=flow["trade_time"])):
        return
    role, partner, paired = table_amount_sign.reversal_marks(details)
    if paired or partner or role not in (None, "reversal"):
        return
    text = "；".join((row["summary"] or "", row["channel"] or ""))
    if (role == "reversal") != table_amount_sign.reversal(text):
        return
    number = (row["trade_no"] or "").strip()
    cells = json.loads(details.get("source_field_evidence", "[]"))
    if number and not _transaction_serial(cells, number):
        return
    # An isolated mention of another original contradicts this number.
    if any(named != number for named in table_amount_sign._ORIGINAL_NUMBER.findall(text)):
        return
    return (role == "reversal", observation["direction"], number)


def _page(case, ids, retained):
    """One row per ID; require unanimous active source support. A carrier
    reupload can support a row, never count it or amplify its proof twice.
    """
    query = """select f.* from flows f where f.case_id=? and f.id in (select unnest(?::bigint[]))
              and not exists(select 1 from source_ledger_index l where l.case_id=f.case_id and l.flow_id=f.id)"""
    facts = {r["id"]: r for r in db.q_raw(query, [case, ids])}
    roles, files, available = {}, defaultdict(set), set()
    sql = """select l.flow_id,l.source_id,s.origin,r.details_json,r.disposition,m.sha256 member_hash,
                   i.record_no identity_record,i.key_from,i.account_value,i.account_column,
                   i.card_value,i.joined_value,i.others_json
              from flow_sources l left join import_sources s using(case_id,source_id)
              left join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
              left join import_members m on m.case_id=l.case_id and m.source_id=l.source_id and m.member_path=r.member_path
              left join import_identity_cells i on i.case_id=l.case_id and i.source_id=l.source_id
                and i.record_no=l.source_row and i.side='self'
             where l.case_id=? and l.flow_id in (select unnest(?::bigint[]))"""
    with db.raw_rows(sql, [case, ids]) as links:
        for link in links:
            key, source = link["flow_id"], link["source_id"]
            if key not in facts:
                continue
            role = _support(link, facts[key]) if source in retained else None
            if role is None or roles.setdefault(key, role) != role:
                del facts[key]
                continue
            files[key].add(link["member_hash"])
            if retained[source]:
                available.add(key)
    return {key: (row, roles[key], files[key]) for key, row in facts.items() if key in available}


def _proved(facts, window):
    from .account_keys import partial_number
    from .services.import_posting_overlap import is_placeholder
    if any(i not in facts for i in window):
        return False
    before, paid, back, after = (facts[i] for i in window)
    a, b = paid[0], back[0]
    serial = paid[1][2]
    if (table_amount_sign.placeholder_number(serial) or is_placeholder(serial)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_/-]*", serial)
            or any(partial_number(v) or re.search(r"[xX]{3}|[*＊…]", v) for v in (
                serial, a["payer_account"], a["payee_account"]))):
        return False
    if (before[1][0] or paid[1][0] or not back[1][0] or after[1][0]
            or paid[1][1] == back[1][1] or a["amount"] != b["amount"]
            or serial != back[1][2]
            or before[0]["trade_time"].date() != after[0]["trade_time"].date()
            or a["payer_account"] != b["payee_account"] or b["payer_account"] != a["payee_account"]
            or not paid[2].isdisjoint(back[2])):
        return False
    for side, other in (("payer", "payee"), ("payee", "payer")):
        for field in ("_name", "_bank"):
            if (a[side+field] or "") != (b[other+field] or ""):
                return False
    return len({row[0]["self_name"] or "" for row in (before, paid, back, after)}) == 1


def partners(case, ids):
    """Only the derived relationship. Never edit an import receipt."""
    return {r["flow_id"]: r["other_id"] for r in db.q_raw(
        "select flow_id,other_id from statement_reversal_links where case_id=? "
        "and flow_id in (select unnest(?::bigint[]))", [case, list(map(int, ids))])} if ids else {}


def _current(case=None):
    # A registration is immutable. Every replacement gets a new source
    # ID. Never treat an inactive P5 backup as evidence for a new pair.
    from . import table_import
    return db.q_raw("""select p.case_id,p.source_id,p.origin
        from import_sources p join import_source_operations o using(case_id,source_id)
        join batches b on b.case_id=o.case_id and b.id=o.batch_id
        where o.active and p.row_kind='table_record' and p.parser_version in (select unnest(?::varchar[]))"""
        + (" and p.case_id=?" if case is not None else ""),
        [sorted(table_import.SOURCE_LEDGER_PROFILES)] + ([case] if case is not None else []))


def _availability(case, origins, sources):
    from .services import imports
    return {key: origins[key] == "package" or imports.source_is_available(case, key) for key in sources}


def _register(case, origins):
    known = {r["source_id"]: r["policy"] for r in db.q_raw(
        "select source_id,policy from statement_reversal_sources where case_id=?", [case])}
    stale = [key for key, value in known.items() if key not in origins or value != POLICY]
    if stale:
        for table in ("statement_reversal_marks", "statement_reversal_sources"):
            db.x(f"delete from {table} where case_id=? and source_id in (select unnest(?::varchar[]))", [case, stale])
    new = [key for key in origins if known.get(key) != POLICY]
    if new:
        # An exact negative needs no decoded JSON. A possible marker
        # still has to pass both row validators and the full competition.
        db.x("""insert into statement_reversal_marks(case_id,source_id,record_no)
            select case_id,source_id,record_no from import_records where case_id=?
              and source_id in (select unnest(?::varchar[])) and disposition in ('imported','duplicate')
              and contains(details_json, '"reversal_role"')""", [case, new])
        db.x("""insert into statement_reversal_sources(case_id,source_id,policy)
                select ?,unnest(?::varchar[]),?""", [case, new, POLICY])
    return bool(db.q_raw("select 1 from statement_reversal_marks where case_id=? limit 1", [case]))


def _unlocated(case, claims):
    """An unresolved original can break adjacency without having a flow ID.
    An unread owner or day can stand in any proposed book or day. No work
    grows with the product of unresolved rows and balance windows.
    """
    from . import balance_chain, table_time_formats
    from .listed_books import _serial
    from .table_cancellation_links import active_support_sql
    positions = {(book, day) for _, _, book, day in claims.values()}
    books = {book for book, _ in positions}
    dates = {day for _, day in positions}
    broken, named = set(), set()
    query = f"""select r.details_json from import_records r join import_sources p using(case_id,source_id)
                where r.case_id=? and r.disposition='unresolved' and p.row_kind='table_record'
                  and {active_support_sql('p')}"""
    with db.raw_rows(query, [case]) as rows:
        for row in rows:
            details = json.loads(row["details_json"])
            key, _ = balance_chain.pending_entry(details.get(balance_chain.PENDING_FIELD))
            day = None
            clocks = details.get("source_time_evidence")
            if (clocks and not details.get("source_time_evidence_limited")
                    and table_time_formats.validate_source_time_evidence(clocks)):
                value = json.loads(clocks)
                readings = [r for r in value["values"] if r["role"] in ("unspecified", "transaction")]
                if len(readings) == 1 and readings[0]["basis"] == "source_wall_clock" and readings[0]["wall_clock"]:
                    day = datetime.fromisoformat(readings[0]["wall_clock"]).date()
            if key is None and day is None:
                broken.add((None, None))
                break
            if ((key, day) in positions or key is None and day in dates or day is None and key in books):
                broken.add((key, day))
            for cell in json.loads(details.get("source_field_evidence", "[]")):
                number = _serial(cell.get("raw") or "")
                if number in claims:
                    named.add(number)
    for number, (_, _, book, day) in claims.items():
        if number in named or any((key, stamp) in broken for key in (book, None) for stamp in (day, None)):
            yield number


def _unchallenged(case, candidates):
    """A positive row and its offset have to stand alone. A spelling
    collision elsewhere can only veto this evidence, never replace it.
    Stream every issued cell as well as the displayed transaction number:
    a late rival can lack a flow altogether. Keep at most one pair per key.
    """
    from .listed_books import _serial
    by_number = {}
    for left, right, number, book, day in candidates:
        key = _serial(number)
        if not key or key[0][0] == "x":
            continue
        entry = left, right, book, day
        if by_number.setdefault(key, entry) != entry:
            by_number[key] = None
    unique = {key: value for key, value in by_number.items() if value}
    del by_number
    if not unique:
        return []
    disputed = set(_unlocated(case, unique))
    active = {key: entry[:2] for key, entry in unique.items() if key not in disputed}
    del unique, disputed
    if not active:
        return []
    check = None
    if native.core:
        check = native.core.ReferenceFilter(["".join(word for _, word in key) for key in active])
    for query in ("""select id,trade_no from flows where case_id=? and coalesce(trade_no,'')<>''""",
                  """select l.flow_id,c.literal from source_number_cells c
                     join import_source_operations o using(case_id,source_id)
                     join import_records r on r.case_id=c.case_id and r.source_id=c.source_id
                         and r.member_path=c.member_path and r.source_row=c.source_row
                     left join flow_sources l on l.case_id=c.case_id and l.source_id=c.source_id
                         and l.source_row=r.record_no
                     where c.case_id=? and o.active and c.literal<>''"""):
        with db.raw_rows(query, [case], batches=True) as pages:
            for page in pages:
                eligible = (check.possible([(flow or 0, text) for flow, text in page])
                            if check is not None else range(len(page)))
                for i in eligible:
                    flow, value = page[i]
                    key = _serial(value)
                    if key in active and flow not in active[key]:
                        del active[key]
                if not active:
                    break
        if not active:
            break
    return list(active.values())


def _decided(case):
    """Only a live judgement can hold a row. Resolve the original positions
    first, before applying any of the earlier financial exclusions.
    """
    from . import mirror_pairs, same_side_pairs
    held = set()
    if db.q_raw("select 1 from mirror_decisions where case_id=? limit 1", [case]):
        # Use the same rebinding to an original row as the mirror reader.
        # A one-sided decision after withdrawal does not concern a pair.
        for item in mirror_pairs._decisions(case).values():
            if len(set(item["sides"].values())) > 1:
                held.update(item["sides"])
    if not db.q_raw("select 1 from same_side_decisions where case_id=? limit 1", [case]):
        return held
    # Only the identities of the rows named in a decision, including
    # their copies. Do not decode their entire journals to replay a vote.
    rows = defaultdict(list)
    for row in db.q_raw("""select l.flow_id,s.sha256,s.size_bytes,r.member_path,m.sha256 member_hash,r.source_row
           from flow_sources l join import_sources s using(case_id,source_id)
           join import_source_operations o using(case_id,source_id)
           join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
           join import_members m on m.case_id=l.case_id and m.source_id=l.source_id and m.member_path=r.member_path
           semi join same_side_decision_members a
             on a.case_id=l.case_id and a.member_sha256=m.sha256 and a.source_row=r.source_row
           where l.case_id=? and o.active and r.disposition in ('imported','duplicate')""", [case]):
        identity = row["sha256"], row["size_bytes"], row["member_path"], row["member_hash"], row["source_row"]
        rows[row["flow_id"]].append({"identity": identity})
    standing, groups, notes = same_side_pairs._standing(case, rows)
    for pair in standing:
        held.update(pair)
    for _, _, members in groups:
        held.update(members)
    for reason, _, members in notes.values():
        if reason == "ambiguous":
            held.update(members)
    return held


def _pairs(case, origins):
    from . import balance_chain
    candidates = _candidates(case)
    if not candidates:
        return []
    available, pairs = {}, []
    decisions = _decided(case)
    for start in range(0, len(candidates), 512):
        part = candidates[start:start+512].tolist()
        sources = {r["source_id"] for r in db.q_raw("""select distinct source_id from flow_sources
            where case_id=? and flow_id in (select unnest(?::bigint[]))""", [case, part])}
        available.update(_availability(case, origins, (sources & origins.keys()) - available.keys()))
        facts = _page(case, part, available)
        for answered in decisions.intersection(part):
            facts.pop(answered, None)
        for pos in range(0, len(part), 4):
            window = part[pos:pos+4]
            if _proved(facts, window):
                row, role, _ = facts[window[1]]
                book = balance_chain.account_key(row["self_account"]), row["currency"]
                pairs.append((window[1], window[2], role[2], book, row["trade_time"].date()))
    pairs = _unchallenged(case, pairs)
    if available:
        if available != _availability(case, origins, available):
            # No exclusion on a moving witness. Repeat on the next open.
            db.x("update statement_reversal_sources set policy='' where case_id=?", [case])
            return []
        db.x("""update statement_reversal_sources as s set retained=x.kept from
            (select unnest(?::varchar[]) sid, unnest(?::boolean[]) kept) x
            where s.case_id=? and s.source_id=x.sid""", [list(available), list(available.values()), case])
    return pairs


def _same(case, pairs):
    """Each row can have only one partner (primary key). Verify both
    orientations and multiplicity without retaining the old projection.
    """
    if not pairs:
        return not db.q_raw("select 1 from statement_reversal_links where case_id=? limit 1", [case])
    partners, seen = dict(pairs), 0
    with db.raw_rows("select flow_id,other_id from statement_reversal_links where case_id=?",
                     [case], batches=True) as pages:
        for page in pages:
            seen += len(page)
            if any(partners.get(a) != b and partners.get(b) != a for a, b in page):
                return False
    return seen == 2 * len(pairs)


def refresh(case):
    """Inside the source transaction, before events, aliases and both folds."""
    origins = {r["source_id"]: r["origin"] for r in _current(case)}
    db.x("update statement_reversal_sources set retained=null where case_id=? and retained is not null", [case])
    pairs = _pairs(case, origins) if _register(case, origins) else []
    if _same(case, pairs):
        return False
    db.x("delete from statement_reversal_links where case_id=?", [case])
    for start in range(0, len(pairs), 4096):
        left, right = map(list, zip(*pairs[start:start+4096]))
        db.x("""insert into statement_reversal_links(case_id,flow_id,other_id)
                select ?,unnest(?::bigint[]),unnest(?::bigint[])""", [case, left+right, right+left])
    return True


def moved(case):
    """Check the retained evidence again after deriving the public views."""
    if not db.q_raw("select 1 from statement_reversal_links where case_id=? limit 1", [case]):
        return False
    held = {item["source_id"]: item["retained"] for item in db.q_raw(
        "select source_id,retained from statement_reversal_sources where case_id=? and retained is not null", [case])}
    origins = {r["source_id"]: r["origin"] for r in _current(case)}
    return not held or not held.keys() <= origins.keys() or held != _availability(case, origins, held)


def restore(case):
    """Cold upgrade or P5 rollback. Derive again if a file moved while
    projecting. A second move invalidates this transaction.
    """
    from . import account_identity, listed_books
    if refresh(case):
        account_identity.retire_statement(case)
    if moved(case) and refresh(case):
        account_identity.retire_statement(case)
    if moved(case):
        raise listed_books.SupportChanged("Statement support changed before publication")


def ensure():
    """Cold upgrade and witness changes. Check retention only for
    sources used in a potential window. Do not reread a statement.
    """
    current, known, retained = defaultdict(dict), defaultdict(set), defaultdict(dict)
    for row in _current():
        current[row["case_id"]][row["source_id"]] = row["origin"]
    stale = set()
    for item in db.q_raw("select * from statement_reversal_sources"):
        case, source = item["case_id"], item["source_id"]
        known[case].add(source)
        if item["policy"] != POLICY:
            stale.add(case)
        if item["retained"] is not None:
            retained[case][source] = item["retained"]
    for case in sorted(current.keys() | known.keys()):
        if (case not in stale and known[case] == current[case].keys()
                and retained[case] == _availability(case, current[case], retained[case])):
            continue
        with db.case_headroom("statement_reversal", case), db.transaction():
            restore(case)
