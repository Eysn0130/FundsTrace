"""One narrow ledger scan for one mirror decision, in its existing transaction.

Rust identifies *candidates*, not mergers. It keeps exact accounts/amounts
and both clock domains. Every selected record still goes through the normal
scope, time, order, balance, decisions and competition checks.
"""
from datetime import datetime, timedelta
from decimal import Decimal

from . import db, mirror_relations, native

_PAGE = 16384
_MIN_LEDGER = 32768
_MAX_SPARSE = 16_384
_EPOCH = datetime(1970, 1, 1)
_COMMON = """f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,
    f.trade_time,f.trade_time_utc,f.summary,f.trade_no,f.raw_payer_account,f.raw_payee_account,
    f.raw_self_account,f.payer_card,f.payee_card,f.self_card,f.self_source_card,f.payer_display_account,
    f.payee_display_account,f.self_display_account,
    case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis"""
_CONFLICT = """,exists(select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                  and m.status='conflict')"""


def _eligible(cid):
    """Space for the retained postings and another bounded selection."""
    if not getattr(db._transaction_state, "depth", 0) or not db._lock._is_owned():
        return False
    budget = db.memory_bytes(db._limit_text(db._con))
    if budget < 768 * 1024**2:
        return False
    row, = db.q_raw("""select count(*) n, coalesce(sum(strlen(coalesce(payer_account,''))+
        strlen(coalesce(payee_account,''))+strlen(coalesce(self_account,''))+strlen(coalesce(currency,''))),0) chars
        from flows where case_id=?""", [cid])
    return row["n"] >= _MIN_LEDGER and row["n"] * 132 + row["chars"] <= min(budget // 6, 384 * 1024**2)


def _probe_plan(books, cid):
    """Only for amount, holder and direction probes. Include any map
    private to the comparison by using its ordinary source in that case.

    Without substitutions, standing ledger keys, restated sides or
    own movements, the scoped physical projection already has the final
    endpoints. Inline its narrow scans rather than materializing all
    holder names, IDs, amounts and both roles at once. Check the live
    relations at each probe, even twice inside one rebuild.
    """
    from .financial_membership import scoped, unmapped
    if not books and (keys := unmapped(cid, mirror=True)):
        if not db.q_raw("""select 1 from standing_ledger_identities where case_id=?
                union all select 1 from standing_ledger_leg_folds where case_id=?
                union all select 1 from own_transfers where case_id=? limit 1""", [cid] * 3):
            return scoped(cid, "scoped_source_rows"), [], "not materialized"
        return keys, [], "materialized"
    source, params = mirror_relations.comparison_source(books, cid)
    return source, params, "materialized"


def _probe(books, cid):
    source, params, _ = _probe_plan(books, cid)
    return source, params


def _sparse(books, cid):
    """A complete candidate set when few ledgers can meet.

    Use the same interpreted endpoints as the ordinary comparison. Even
    a possible link by name or digits needs two opposite postings of
    distinct owners with the same currency and amount. Include all owners
    and every name they state, including on records without an amount.
    """
    if db.q_raw("select count(*) n from flows where case_id=?", [cid])[0]["n"] < _MIN_LEDGER:
        return
    if db.q_raw("""select 1 from flows where case_id=?
            and (not isfinite(trade_time) or not isfinite(trade_time_utc)) limit 1""", [cid]):
        return
    limit = _MAX_SPARSE + 1
    # A reused serial can be stated on another day, currency or side.
    # Only a serial not repeated even on the original physical rows can
    # safely be omitted here. Keep every occurrence for the normal reader.
    numbered = db.q_raw(f"""with repeated as materialized (
            select trim(trade_no) serial from flows where case_id=? and trim(trade_no)<>''
            group by all having count(*)>1 limit {limit})
        select f.id from flows f semi join repeated r on trim(f.trade_no)=r.serial
        where f.case_id=? limit {limit}""", [cid, cid])
    if len(numbered) >= limit:
        return
    source, params, plan = _probe_plan(books, cid)
    # Each selected key supplies at least two rows. Hitting any bound
    # chooses the full pass, never a prefix of the competitive domain.
    data = db.q_raw(f"""with entries as {plan} (
            select f.id,f.self_account as account,trim(f.self_name) as holder,f.amount,f.currency,
                   f.self_account=f.payer_account as paid,f.self_account=f.payee_account as received
            from {source} f where f.case_id=? and coalesce(f.self_account,'')<>''),
        amounts as (
            select amount,currency from entries where amount>0 and (paid or received)
            group by all having bool_or(paid) and bool_or(received) and min(account)<>max(account)
            limit {limit}),
        chosen as (
            select id from entries e semi join amounts a on e.amount=a.amount
                and e.currency is not distinct from a.currency
            where paid or received limit {limit}),
        holders as (select distinct account,holder from entries limit {limit})
        select id,null as account,null as holder from chosen
        union all select null,account,holder from holders""", [*params, cid])
    owners = [(row["account"], row["holder"]) for row in data if row["id"] is None]
    ids = {row["id"] for row in data if row["id"] is not None}
    ids.update(row["id"] for row in numbered)
    if max(len(owners), len(ids)) < limit:
        return sorted(ids), owners


def _stamp(value):
    return _EPOCH + timedelta(microseconds=value) if value is not None else None


def _amount(value):
    # Never scale a signed 18-digit balance under the caller's float or decimal context.
    return Decimal(f"{value}e-2") if value is not None else None


def movements(ledger, accounts):
    """The same order and values as mirror_pairs._reciprocal_gaps reads."""
    for offset in range(0, ledger.locate(accounts), _PAGE):
        for key, own, payer, payee, amount, currency, balance, wall, utc in ledger.movements(offset, _PAGE):
            yield dict(id=key, self_account=own, payer_account=payer, payee_account=payee,
                       amount=_amount(amount), currency=currency, balance=_amount(balance),
                       trade_time=_stamp(wall), trade_time_utc=_stamp(utc),
                       basis="unqualified" if utc is None else "utc")


def coverage(ledger, accounts):
    return {name: (_stamp(a).date(), _stamp(b).date()) for name, a, b in ledger.coverage(sorted(accounts))}


class Roster(dict):
    """The comparison-only account map and its four selections. Private
    to a single rebuild, never stored on an application or connection."""

    def __init__(self, case_id, accounts):
        super().__init__(accounts)
        self.case_id = int(case_id)

    def may_meet(self):
        """Negative proof for an unjudged case, before building the roster.

        Even a name link or an ambiguous partial number must meet a real
        opposite posting from a different ledger for the same amount and
        unit. Even a masked counterparty must link to a real opposite row
        with distinct endpoints. A debit and credit on the same resolved
        ledger cannot supply both sides. Keep every clock and conflict.
        Reused serials can change the proof of a pair, never create one.
        """
        cid = self.case_id
        if db.q_raw("select count(*) n from flows where case_id=?", [cid])[0]["n"] < _MIN_LEDGER:
            return True
        source, params = _probe(self, cid)
        return bool(db.q_raw(f"""select 1 from {source} f
            where f.case_id=? and f.amount>0
            group by f.amount,f.currency
            having bool_or(f.self_account=f.payer_account) and bool_or(f.self_account=f.payee_account)
               and min(f.self_account)<>max(f.self_account)
            limit 1""", [*params, cid]))

    def retained(self, case_id):
        # Each roster belongs to the non-writing candidate phase of one
        # mirror rebuild. No suppressed reader may escape the outer write.
        reading = vars(self).get("_reading")
        if (self.case_id == int(case_id) and reading is not None and reading[2] is not None
                and reading[2] is getattr(db._transaction_state, "after", None)
                and db._lock._is_owned() and getattr(db._transaction_state, "depth", 0)):
            return reading[1]

    @property
    def selection(self):
        return self._reading[0]

    @db.cached_read
    def _reading(self):
        from .mirror_pairs import _CURRENCIES_SQL
        cid = self.case_id
        roster = native.core.MirrorRoster()
        with db.raw_rows("""select flow_id,case when status='confirmed' then 1
                when reason<>'conflicting_event_facts' then 3 else 2 end
            from event_members where case_id=? and status in ('confirmed','conflict')""", [cid], batches=True) as stream:
            for batch in stream:
                roster.decisions(batch)
        with db.raw_rows("""select flow_id,raw,account from account_partial_matches where case_id=?
                union all select null,raw,account from account_spelling_matches where case_id=?""",
                [cid, cid], batches=True) as stream:
            for batch in stream:
                roster.aliases(batch)
        together = _eligible(cid)
        if together and (selection := _sparse(self, cid)) is not None:
            ids, holders = selection
            roster.holders(holders)
            source, params = mirror_relations.comparison_source(self, cid, ids=ids)
            # The narrowed comparison supplies no balance or coverage
            # authority. Those readers still use complete books.
            together = False
        else:
            source, params = mirror_relations.comparison_source(self, cid, originals=together)
        # All ledger owners and their stated names are in scope, including
        # a record that is not itself a candidate. Do not trim identifiers.
        fields = f"""f.id,f.payer_account,f.payee_account,f.self_account,trim(f.self_name),
             trim(case when f.self_account=f.payer_account then f.payee_name else f.payer_name end),
             case when f.self_account=f.payer_account then f.raw_payee_account else f.raw_payer_account end,
             case when f.amount>0 and f.currency in {_CURRENCIES_SQL}
                  then cast(cast(f.amount as decimal(20,2))*100 as bigint) end,f.currency,
             (f.trade_time is not null)::int + 2*(f.trade_time_utc is not null)::int,trim(f.trade_no),
             row(epoch_us(f.trade_time),epoch_us(f.trade_time_utc),
                 cast(f.amount::decimal(20,2)*100 as bigint),cast(f.balance::decimal(20,2)*100 as bigint))"""
        if together:
            originals = "f.original_sides" if self else "NULL"
            fields = f"""row({fields}), row(f.raw_payer_account,f.raw_payee_account,f.raw_self_account,
                 f.resolution_policy is not null,{originals})"""
        collect = roster.collect if together else roster.extend
        populated = False
        with db.raw_rows(f"select {fields} from {source} f where f.case_id=?", [*params, cid], batches=True) as stream:
            for batch in stream:
                collect(batch)
                populated = True
        output = roster.complete()
        # A concurrent first read may have completed in the meantime.
        # Publish its result, serial index and owner as a single value.
        transaction = db._transaction_state.after if populated and together else None
        return output, roster, transaction

    def _read(self, ids, fields):
        found = []
        # Project only the survivors, while keeping every alias and source
        # the complete comparison view uses. No whole-case wide hash join.
        for start in range(0, len(ids), _PAGE):
            page = ids[start:start + _PAGE]
            source, params = mirror_relations.comparison_source(self, self.case_id, ids=page)
            batch = db.q_raw(f"select {fields} from {source} f where f.case_id=?", [*params, self.case_id])
            if (len(batch) != len(page) or {r["id"] for r in batch} != set(page)):
                raise ValueError("Mirror candidate projection changed during rebuild")
            found.extend(batch)
        return found

    def observations(self, cross_basis):
        ids = self.selection[0 if cross_basis else 1]
        rows = self._read(ids, _COMMON + ",f.balance" + (_CONFLICT + " in_conflict" if cross_basis else ""))
        rows.sort(key=lambda r: (r["trade_time_utc"] or r["trade_time"], r["id"]))
        return rows

    def pending(self):
        metadata = {fid: (payer, payee, rivals, ambiguous) for fid, payer, payee, rivals, ambiguous in self.selection[2]}
        rows = self._read(sorted(metadata), _COMMON + ",f.payer_name,f.payee_name" + _CONFLICT + " event_conflict")
        for row in rows:
            payer, payee, opposite, ambiguous = metadata[row["id"]]
            row.update(link_payer=payer, link_payee=payee, ambiguous_partners=opposite, ambiguous=ambiguous)
        rows.sort(key=lambda row: (row["trade_time"], row["id"]))
        return rows

    def repeated(self, rep):
        from .mirror_pairs import _plain_serial
        selection, numbers, _ = self._reading
        ids = selection[3]
        representatives = {key: kept for key in ids if (kept := rep(key)) != key}
        ignored = {k for k, value in numbers.literals().items()
                   if _plain_serial({"trade_no": value}) is None}
        return frozenset(numbers.reused(representatives, ignored))
