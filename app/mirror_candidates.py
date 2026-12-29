"""One narrow ledger scan for one mirror decision, in its existing transaction.

Rust identifies *candidates*, not mergers. It keeps exact accounts/amounts
and both clock domains. Every selected record still goes through the normal
scope, time, order, balance, decisions and competition checks.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from functools import cached_property

from . import db, mirror_relations, native

_PAGE = 16384
_MIN_LEDGER = 32768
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
        self._transaction = None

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
        source, params = mirror_relations.comparison_source(self, cid)
        return bool(db.q_raw(f"""select 1 from {source} f
            where f.case_id=? and f.amount>0
            group by f.amount,f.currency
            having bool_or(f.self_account=f.payer_account) and bool_or(f.self_account=f.payee_account)
               and min(f.self_account)<>max(f.self_account)
            limit 1""", [*params, cid]))

    def retained(self, case_id):
        # Each roster belongs to the non-writing candidate phase of one
        # mirror rebuild. No suppressed reader may escape the outer write.
        if (self.case_id == int(case_id) and self._transaction is not None
                and self._transaction is getattr(db._transaction_state, "after", None)
                and db._lock._is_owned() and getattr(db._transaction_state, "depth", 0)):
            return self._numbers


    @cached_property
    def selection(self):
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
        self._numbers = roster
        if populated and together:
            self._transaction = db._transaction_state.after
        return output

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
        ids = self.selection[3]
        representatives = {key: kept for key in ids if (kept := rep(key)) != key}
        ignored = {k for k, value in self._numbers.literals().items()
                   if _plain_serial({"trade_no": value}) is None}
        return frozenset(self._numbers.reused(representatives, ignored))
