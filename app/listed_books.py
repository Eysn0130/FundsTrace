"""A single registered table that prints two entire running statements.

Use the committed, validated per-row evidence, never a preview, inferred
account spellings or a second parse. This is only an additional positive
witness for account_identity. The ordinary conflict checks still apply.
"""
from collections import Counter, defaultdict
from datetime import datetime, time
from decimal import Decimal
import json
from typing import NamedTuple

from . import counterparty, source_ledger, table_contracts, time_precision
from .money import money_cents


def _entry(item, owner, row_number, packaged):
    """One physical source row, with only its own account factored out."""
    from .account_identity import _transaction_serial
    from .services.import_posting_overlap import is_placeholder

    if item["k"] != owner or item["source_row"] != row_number:
        return
    # A package carries the mapped column and its registered role, not
    # import_identity_cells. Do not infer a column for a missing upload.
    if not packaged or item["identity_record"] is not None:
        if (item["key_from"] != "account" or item["account_value"] != owner or not item["account_column"]
                or item["card_value"] or item["joined_value"] or item["others_json"] not in (None, "", "[]")):
            return
    details = json.loads(item["details_json"])
    if (details.get("source_account_column") != "mapped_self_account"
            or not table_contracts.validate_details(details, item["disposition"])):
        return
    if (not details.get(source_ledger.FIELD) or details.get("direction_basis") != "explicit_direction"
            or details.get("source_field_evidence_limited") or details.get("source_time_evidence_limited")
            or details.get("cancellation_role") or details.get("trade_no_basis") not in (None, "source_transaction_id")):
        return
    value = source_ledger.validate(details[source_ledger.FIELD])
    row = value["row"]
    if (value["kind"] != "financial" or value["header_scope"] != 1 or value["own_card"]
            or not value["source_currency"] or value["balance_before"] is not None
            or value["reported_status"] not in ("unknown", "success") or value["issues"]
            or row["balance"] is None or row["trade_time_utc"] or row["trade_time_offset"]
            or row["self_account"] != owner or not row["self_name"]
            or any(word in row["summary"] or word in row["channel"] for word in ("撤销", "冲正", "退回", "退款"))):
        return
    outgoing = value["direction"] == "out"
    own, other = ("payer", "payee") if outgoing else ("payee", "payer")
    peer = row[other + "_account"]
    if (row[own + "_account"] != owner or not counterparty.given(peer) or peer == owner
            or row[own + "_name"] != row["self_name"]):
        return

    serial = row["trade_no"].strip()
    cells = json.loads(details.get("source_field_evidence", "[]"))
    if not is_placeholder(serial) and not _transaction_serial(cells, serial):
        return
    clock = details.get("source_time_evidence")
    at = datetime.fromisoformat(row["trade_time"])
    if not clock or at.time() != time.min and not time_precision.writes_seconds({"time_evidence": clock}, stamp=at):
        return
    direction = -1 if outgoing else 1
    key = (at, direction, Decimal(row["amount"]), Decimal(row["balance"]), row["currency"], peer, serial)
    # All declared fields, including parties, status, time role, optional
    # references and descriptions, must agree within the same table.
    row[own + "_account"] = row["self_account"] = ""
    return key, (item["account_column"], value, clock, cells)


def package_account(mapping_json):
    """Only an explicit mapped account can certify a packaged listing."""
    from . import table_import
    mapping = json.loads(mapping_json)
    return (isinstance(mapping, dict) and isinstance(mapping.get("self_account"), str)
            and table_import._norm(mapping["self_account"]) in {"本方账号", "本方帐号", "交易账号"}
            and not mapping.get("self_card"))


def _physical(case_id, info, query, step, claims):
    """Compare a page of the left block with its corresponding page on the right."""
    # Validate the full journal even if a retained upload has gone
    # missing. Such evidence can still support questions, never a fold.
    if info["origin"] not in ("upload", "package"):
        return
    packaged = info["origin"] == "package"
    if packaged and not package_account(info["mapping_json"]):
        return
    n = info["n"] // 2
    sequence = []
    for start in range(1, n + 1, 512):
        step()
        end = min(start + 511, n)
        page = query("""select l.k,l.id,l.source_row number_,r.source_row,r.disposition,r.details_json,i.record_no identity_record,
                          i.account_column,i.account_value,i.card_value,i.joined_value,i.key_from,i.others_json
            from import_records r
            join ledger_identity_rows l on l.source_id=r.source_id and l.source_row=r.record_no
            left join import_identity_cells i on i.case_id=r.case_id and i.source_id=r.source_id
                 and i.record_no=r.record_no and i.side='self'
            where r.case_id=? and r.source_id=? and r.member_path=? and r.disposition in ('imported','duplicate')
              and (r.record_no between ? and ? or r.record_no between ? and ?)
            order by r.record_no""", [case_id, info["source_id"], info["member_path"], start, end, n+start, n+end])
        width = end - start + 1
        if len(page) != 2 * width:
            return
        for number, (first, second) in enumerate(zip(page, page[width:]), start):
            if (first["number_"], second["number_"]) != (number, number+n):
                return
            a = _entry(first, info["a"], number+1, packaged)
            if not a or a != _entry(second, info["b"], n+number+1, packaged):
                return
            for item in (first, second):
                # One source may support an existing observation. A change
                # of description can instead create another observation.
                # Neither can add a second occurrence to the printed run.
                claim = (item["k"], a[0])
                if claims.setdefault(item["id"], claim) != claim:
                    return
            sequence.append(a[0])
    return sequence


def _runs(rows):
    """Whether each balance follows exactly, with a feasible clock order."""
    end = low = None
    for at, way, amount, balance, *_ in rows:
        high = at.replace(hour=23, minute=59, second=59, microsecond=999999) if at.time() == time.min else at
        if low is not None and low > high:
            return False
        low = at if low is None else max(low, at)
        after = money_cents(balance)
        if end is not None and end != after - way * money_cents(amount):
            return False
        end = after
    return True


def _complete(ordered):
    """An active two-sided book, excluding shared wages, batches and cycles.

    No single short number proves a posting. Require both lists to carry
    the same varied references, cash movements, distinct customers on
    both sides and a single continuous, oriented balance chain.
    """
    from . import account_identity as ledger
    from .services.import_posting_overlap import is_placeholder

    if not ordered or len(set(ordered)) != len(ordered) or len({row[4] for row in ordered}) != 1:
        return False
    numbered = [serial for *_, serial in ordered if not is_placeholder(serial)]
    if len(numbered) != len(set(numbered)) or len(numbered) < ledger.BAR.amounts:
        return False
    timed = [row for row in ordered if row[0].time() != time.min]
    if (len({row[0] for row in timed}) < ledger.WHOLE.moments
            or len({row[2] for row in timed}) < ledger.BAR.amounts
            or len({row[0].date() for row in timed}) < ledger.BAR.days
            or len({row[5] for row in timed}) < ledger.BAR.counters
            or any(len({row[5] for row in timed if row[1] == way}) < ledger.WHOLE_SHORT.sides
                   for way in (-1, 1))
            or min(Counter(row[1] for row in timed).get(way, 0) for way in (-1, 1)) < ledger.BAR.each_way):
        return False
    carried = {min(money_cents(end), money_cents(end) - way * money_cents(price))
               for _, way, price, end, *_ in ordered}
    return len(carried - {0}) >= ledger.BAR.carried and _runs(ordered) != _runs(reversed(ordered))


class ReviewedPairs(dict):
    """The ordinary pair decisions plus their temporary observation of
    which supporting uploads were still retained during this comparison."""

    def __init__(self):
        super().__init__()
        self.originals = {}


class Listing(NamedTuple):
    claims: dict
    review: bool
    originals: dict


_SUPPORT = ":verified-uploads="


def _observe(case_id, identifiers):
    # Only potential witnesses. Validate the retained bytes without
    # reinterpreting any cell or substituting an older registration.
    from .services import imports
    return {source: imports.statement_witness(case_id, source) for source in identifiers}


def _remembered(stamp):
    if not stamp or _SUPPORT not in stamp:
        return None
    try:
        value = json.loads(stamp.partition(_SUPPORT)[2])
    except (ValueError, RecursionError):
        return None
    if isinstance(value, dict) and all(isinstance(flag, bool) for flag in value.values()):
        return value


def _encode(originals):
    return _SUPPORT + json.dumps(originals, sort_keys=True, separators=(",", ":"))


class SupportChanged(RuntimeError):
    """A validated statement's retention changed before publication."""


def required_originals(stamp):
    return _remembered(stamp) if stamp and ":statement:" in stamp else {}


def check_print(case_id, stamp):
    originals = required_originals(stamp)
    if originals is None or originals != _observe(case_id, originals):
        raise SupportChanged("Ledger support changed before publication")


def current(case_id, pairs):
    """Check the actual observations used by this read again at publication."""
    originals = getattr(pairs, "originals", {})
    return not originals or originals == _observe(case_id, originals)


def changed_cases():
    """Cold open before any public read. Only decisions with a statement
    proof depend on retention. A package has its own recorded witness."""
    from . import account_identity, db
    stale = set()
    for row in db.q_raw("""select distinct s.case_id,s.policy,s.print from ledger_identity_state s
            semi join ledger_identity_pairs p on s.case_id=p.case_id and ends_with(p.detail,'=statement')
            where s.policy=? or starts_with(s.policy,?)""", [account_identity.POLICY, "ledger-identity-v2+62d3-listing-"]):
        case = row["case_id"]
        originals = _remembered(row["print"])
        if (row["policy"] != account_identity.POLICY or originals is None
                or originals != _observe(case, originals)):
            stale.add(case)
    return stale


def _serial(text):
    """Even a possible spelling elsewhere weakens a short identifier."""
    from .services import import_posting_overlap as overlap
    return overlap._merged(overlap._number_reading(text))


def unchallenged(case, claims):
    """Only a claim's own observations can repeat its reference.

    Check all mapped flows and all active numbered cells, including
    unresolved positions. Native filtering rejects only impossible matches.
    The caller decides what an uncontested claim can establish.
    """
    from . import db, native
    active = dict(claims)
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


def _competing_ids(case_id, indexed, known, query, step):
    """Scan just (id, serial). Release the read lock between ID ranges.

    Skip only exact negative ASCII keys. Labels, compatibility characters,
    all matching keys and all fallback input go to the same reference
    reader. The latter retains the run boundaries and leading-zero rules.
    """
    from . import comparison_keys, native

    check = None
    if native.core is not None:
        check = native.core.ReferenceFilter(["".join(text for _, text in key) for key in indexed])
    width = 65536
    blocks = query(f"""select min(id) lo,max(id) hi from flows where case_id=?
                and trade_no is not null and trade_no<>'' group by id//{width},id<0""", [case_id])
    for block in blocks:
        possible = {}
        with comparison_keys.rows("""select id,trim(trade_no) from flows
                where case_id=? and id between ? and ? and trade_no is not null and trade_no<>''""",
                [case_id, block["lo"], block["hi"]], batches=True) as pages:
            for rows in pages:
                step()
                for index in check.possible(rows) if check is not None else range(len(rows)):
                    flow, raw = rows[index]
                    word = indexed.get(_serial(raw))
                    if word and known.get(flow) not in word[0]:
                        possible[flow] = word
        if possible:
            yield possible


def _competitors(case_id, indexed, claims, query, step):
    from . import comparison_keys, native
    from .account_identity import _OWN
    if native.core is None:
        # Keep the original full projection as an independent control.
        with comparison_keys.rows(f"""select k,serial,dir,counter,trade_time,trade_time_utc,amount,currency
                from ({_OWN}) where serial<>''""", [case_id]) as other:
            for i, row in enumerate(other):
                if i % 2048 == 0:
                    step()
                if word := indexed.get(_serial(row["serial"])):
                    yield row, word
        return
    # Each claim came from the same _OWN projection. Its owner only
    # excuses it from its own pair. A link to a different source row
    # may carry an observation's number under a third owner.
    known = {flow: owner for book in claims for flow, (owner, _) in book.items()}
    for possible in _competing_ids(case_id, indexed, known, query, step):
        step()
        for row in query(f"""select id,k,dir,counter,trade_time,trade_time_utc,amount,currency
                from ({_OWN}) where id in (select unnest(?::bigint[]))""", [case_id, sorted(possible)]):
            yield row, possible[row["id"]]


def _unposted_sources():
    from .table_cancellation_links import active_support_sql
    return f"""from import_records r join import_sources p using(case_id,source_id)
        where r.case_id=? and r.disposition='unresolved' and p.row_kind='table_record'
          and {active_support_sql('p')}"""


def _unposted_disputes(case_id, indexed, query, step):
    """A mapped transaction number survives even when its row cannot post.

    Such a row cannot prove a matching opposite posting. It can contradict
    the exclusivity of a number, without adding an amount. Use the physical
    field role, never the filename, a note or an arbitrary numeric field.
    Leave the writer lock between bounded portions of a long registration.
    """
    from . import native
    from .account_identity import _transaction_serial

    spans = query(f"""select r.source_id,min(r.record_no) lo,max(r.record_no) hi
            {_unposted_sources()} group by r.source_id,r.record_no//512,r.record_no<0""", [case_id])
    check = None
    if spans and native.core is not None:
        check = native.core.ReferenceFilter(["".join(word for _, word in key) for key in indexed])
    incomplete = False
    for span in spans:
        step()
        # The revision is checked again before the comparison can stand.
        # Fetch only the column evidence, without the rest of the journal.
        cells = query("""select json_extract_string(details_json,'$.source_field_evidence') fields_,
                     json_extract_string(details_json,'$.source_field_evidence_limited') limited
              from import_records where case_id=? and source_id=? and record_no between ? and ?
              and disposition='unresolved'""", [case_id, span["source_id"], span["lo"], span["hi"]])
        if not incomplete and any(row["limited"] for row in cells):
            # The compact excerpt can omit the issued number altogether.
            # None of these books can rely on exclusivity in that case.
            # Keep all observations and existing answers available.
            incomplete = True
            yield from {pair for pair, _ in indexed.values()}
        if check is not None:
            keep = check.possible_fields("trade_no", [row["fields_"] for row in cells])
        else:
            keep = range(len(cells))
        for i in keep:
            for cell in json.loads(cells[i]["fields_"] or "[]"):
                text = (cell.get("raw") or "").strip()
                if text and _transaction_serial((cell,), text):
                    if match := indexed.get(_serial(text)):
                        yield match[0]


def _disputed(case_id, books, claims, query, step):
    """Additional evidence can only veto a proof, never supply one.

    A reference under any other number may be shared. A receipt on the
    actual opposite side at the same clock and amount is consistent. Do
    not form a cross product of payments with a common reference.
    """
    indexed = {}
    disputed = set()
    for pair, entries in books.items():
        for entry in entries:
            number = _serial(entry[-1])
            if not number:
                continue
            if number in indexed:
                disputed.update((indexed[number][0], pair))
            else:
                indexed[number] = pair, entry
    if not indexed:
        return disputed
    disputed.update(_unposted_disputes(case_id, indexed, query, step))
    for row, (pair, entry) in _competitors(case_id, indexed, (claims[pair] for pair in books), query, step):
        at, way, price, _, unit, peer, _ = entry
        if (row["k"] not in pair and
                (row["k"] != peer or row["counter"] not in pair or row["trade_time_utc"] is not None
                 or (row["trade_time"], row["dir"], row["amount"], row["currency"]) != (at, -way, price, unit))):
            disputed.add(pair)
    return disputed


def _answered(case_id, claims):
    """Do not make a previous answer dormant by removing its question."""
    from . import db, same_side_pairs
    with db.read_lock():
        if not db.q_raw("select 1 from same_side_decisions where case_id=? limit 1", [case_id]):
            return False
        rows = same_side_pairs._rows(case_id, claims)
        standing, cliques, _ = same_side_pairs._standing(case_id, rows)
    return bool(standing or cliques)


def fingerprint(case_id, originals=None):
    """Statement proofs also depend on uses under entirely different keys.

    A new, changed or withdrawn reference must retire the old result
    before the changing write commits. Include unresolved books too.
    """
    from . import db
    if not db.q_raw("""select 1 from ledger_identity_pairs where case_id=?
            and ends_with(detail,'=statement') limit 1""", [case_id]):
        return ""
    result, = db.q_raw("""select count(*) n,sum(hash(id,trade_no,self_account,payer_account,payee_account,
              trade_time,trade_time_utc,amount,currency)::hugeint) signature
            from flows where case_id=? and coalesce(trim(trade_no),'')<>''""", [case_id])
    if originals is None:
        # Rechecking a previous result during a write. A missing seal
        # cannot keep a statement proof standing.
        states = db.q_raw("select print from ledger_identity_state where case_id=?", [case_id])
        previous = _remembered(states[0]["print"]) if states else None
        if previous is None:
            return ":statement:unattested"
        originals = _observe(case_id, previous)
    # An upload can change only a held row and leave the flow set intact.
    # Cover the same original positions and active sources as the veto.
    held, = db.q_raw(f"""select count(*) n,
            sum(hash(r.source_id,r.record_no,r.member_path,r.source_row,r.details_json)::hugeint) signature
            {_unposted_sources()}""", [case_id])
    return (f":statement:{result['n']}:{result['signature']}:{held['n']}:{held['signature']}"
            + _encode(originals))


def questions(case_id):
    """One question per shared movement. Keep all competing observations
    on each side as blocks, never a materialized product of the copies.
    """
    from . import db
    from .account_identity import _OWN
    pairs = db.q_raw("""select left_key,right_key from standing_ledger_identity_pairs where case_id=?
            and ends_with(detail,' review=statement')""", [case_id])
    if not pairs:
        return []
    keys = sorted({k for pair in pairs for k in pair.values()})
    sides = defaultdict(lambda: defaultdict(list))
    for row in db.q_raw(f"""select id,k,trade_time,trade_time_utc,amount,currency,balance,dir,counter,serial
            from ({_OWN}) where k in (select unnest(?::varchar[])) order by id""", [case_id, keys]):
        flow, owner = row.pop("id"), row.pop("k")
        sides[owner][tuple(row.values())].append(flow)
    found = []
    for pair in pairs:
        a, b = sides[pair["left_key"]], sides[pair["right_key"]]
        for key in a.keys() & b.keys():
            found.append((a[key], b[key]))
    return found


def registered(case_id, pairs, query, step):
    """Complete witnesses only, inside the lifetime of ledger_identity_rows.

    The two blocks exhaust the registered table. It is insufficient to
    find them by first filtering to a pair or by excluding rejected rows.
    A third owner, a single extra source with partial coverage, or a
    posting claimed elsewhere makes this witness unavailable.
    """
    from .account_identity import WHOLE

    possible = {pair for pair, common in pairs.items() if common >= WHOLE.moments}
    if not possible:
        return {}
    members = query("""with sources as (
                select source_id, count(*) n, min(source_row) lo, max(source_row) hi,
                       min(k) a, max(k) b, count(distinct k) owners, count(distinct source_row) positions,
                       first(k order by source_row) leading_
                from ledger_identity_rows group by source_id)
            select t.*,s.origin,s.mapping_json,m.member_path,m.row_count,m.role from sources t
            join import_sources s on s.source_id=t.source_id and s.case_id=?
            left join import_members m on m.case_id=s.case_id and m.source_id=s.source_id""", [case_id])
    sources = Counter(item["source_id"] for item in members)
    used = defaultdict(set)
    for row in query("select distinct k,source_id from ledger_identity_rows"):
        used[row["k"]].add(row["source_id"])
    found, excluded, claims, uploads = {}, set(), defaultdict(dict), defaultdict(set)
    for info in members:
        pair = info["a"], info["b"]
        if pair not in possible or pair in excluded:
            continue
        n = info["n"]
        if (info["owners"] != 2 or sources[info["source_id"]] != 1 or info["role"] != "table"
                or n % 2 or info["lo"] != 1 or info["hi"] != n or info["positions"] != n
                or info["row_count"] != n or used[pair[0]] != used[pair[1]]):
            excluded.add(pair)
            continue
        if info["leading_"] != info["a"]:
            info["a"], info["b"] = info["b"], info["a"]
        ordered = _physical(case_id, info, query, step, claims[pair])
        if not _complete(ordered):
            excluded.add(pair)
            continue
        if info["origin"] == "upload":
            uploads[pair].add(info["source_id"])
        keys = frozenset(ordered)
        if found.setdefault(pair, keys) != keys:
            excluded.add(pair)
    clean = {pair: entries for pair, entries in found.items() if pair not in excluded}
    disputed = _disputed(case_id, clean, claims, query, step)
    listings = {}
    for pair in clean:
        originals = _observe(case_id, uploads[pair])
        review = not all(originals.values()) or pair in disputed or _answered(case_id, claims[pair])
        listings[pair] = Listing(claims[pair], review, originals)
    return listings


def matches(claims, pair, flows):
    """Every observation, including later copies, must belong to an original
    and every printed movement must still have all its observations.
    """
    if not claims:
        return False
    seen = 0
    for owner in pair:
        for leg, records in flows.get(owner, {}).items():
            key = (leg.clock[1], leg.direction, leg.amount, leg.balance, leg.currency,
                   leg.counter, (leg.serial or "").strip())
            for flow in records:
                if claims.get(flow) != (owner, key):
                    return False
                seen += 1
    return seen == len(claims)
