"""What the check of a pair (`pair_assessed`) reads of its case: once for many pairs, where each alone would scan
the whole case. Every answer is the one a reading for that pair alone gives: rows are shared, never conclusions.
"""
from collections import defaultdict
from functools import cached_property

from ... import balance_chain, db, mirror_pairs, native
from . import counterparty_numbers, evidence_pair, evidence_rows, unread_postings

# What the check asks of a ledger's row beside what `balance_chain` reads for itself.
_COLUMNS = ("payer_name", "payee_name")


def holder_names(case_id, accounts=None):
    """{own account: every name its ledger writes for itself, None among them}, of these accounts or of all."""
    found = defaultdict(set)
    for row in db.q_raw(f"""select distinct self_account,case when payer_account=self_account then payer_name
                else payee_name end as name from {db.case_flows(case_id)} where case_id=?""" + (
            "" if accounts is None else " and self_account in (select unnest(?::varchar[]))"),
            [case_id] if accounts is None else [case_id, sorted(accounts)]):
        found[row["self_account"]].add(row["name"])
    return dict(found)  # Looking a number up must not make it one with a ledger of its own.


class Case:
    """What the pairs of a case share, and the pairs' own rows, while `pair_assessed._standing` holds."""

    def __init__(self, case_id, pairs=(), revision=None):
        self.case_id, self.revision = case_id, revision
        self.ids = sorted({flow_id for pair in pairs for flow_id in pair})

    @cached_property
    def reversals(self):
        return mirror_pairs._reversals(self.case_id)

    @cached_property
    def names(self):
        """`holder_names` of every ledger of the case."""
        return holder_names(self.case_id)

    @cached_property
    def unread(self):
        """The `Reading` of every row the case could not enter. Raises `unread_postings.Unread`."""
        return unread_postings.readings(self.case_id)

    @cached_property
    def members(self):
        return mirror_pairs._PairRows(self.case_id, self.ids)

    @cached_property
    def records(self):
        rows = [row for row in evidence_rows.by_id(self.case_id, evidence_pair._ROW_SQL, self.ids)
                if row["trade_time"] is not None or row["trade_time_utc"] is not None]
        return {int(record.id): record for record in evidence_pair._records(self.case_id, rows, evidence_pair._ENDS)}

    @cached_property
    def _aliases(self):
        return counterparty_numbers._aliases(self.case_id)

    @cached_property
    def _own_rows(self):
        return counterparty_numbers.own_rows(self.case_id, self.ids)

    def own_numbers(self, record):
        """Every number of the record's own ledger that originals state."""
        return counterparty_numbers.own_numbers(self.case_id, record, originals_only=True, aliases=self._aliases,
                                                rows=self._own_rows)


class Books:
    """The ledgers around some pairs of one case, and those pairs' originals."""

    def __init__(self, case, pairs):
        self.case, self.case_id, self._pairs = case, case.case_id, tuple(pairs)
        self._ledgers, self._index = (None, None), (None, None)

    def group(self, pair):
        return mirror_pairs._GroupPairs(self.case_id, dict(zip(pair, ("payer", "payee"))), read=self.case.members)

    def records(self, pair):
        """The pair as `evidence_pair.load` gives it, or None where that refuses."""
        found = self.case.records
        return None if any(flow_id not in found for flow_id in pair) else evidence_pair.ordered(
            self.case_id, [found[flow_id] for flow_id in pair])

    @cached_property
    def _originals(self):
        """The original rows, each source opened once. A source refused for one row is left out: `originals` asks it
        again for the pair alone."""
        sources, found = defaultdict(list), {}
        for record in (self.case.records.get(flow_id) for pair in self._pairs for flow_id in pair):
            if record and record.source:
                sources[record.source[0]].append(record)
        for records in sources.values():
            found.update(evidence_pair.originals(self.case_id, records) or {})
        return found

    def originals(self, records):
        ids = [int(record.id) for record in records]
        if all(flow_id in self._originals for flow_id in ids):
            return {flow_id: self._originals[flow_id] for flow_id in ids}
        return evidence_pair.originals(self.case_id, records)

    @cached_property
    def _rows(self):
        rows = self.case.members.rows
        accounts = {rows[flow_id]["self_account"] for pair in self._pairs for flow_id in pair if flow_id in rows}
        return balance_chain.movement_rows(self.case_id, sorted(accounts - {None}), _COLUMNS)

    @cached_property
    def _positions(self):
        # Keep original row order, unknown clocks and cross-ledger
        # witnesses. The index is strictly local to this revision/share.
        if not native.core or len(self._pairs) < 2:
            return None
        table = native.core.BookRows()
        for start in range(0, len(self._rows), 4096):
            table.extend([None if r["id"] is None else (
                r["self_account"], r["payer_account"], r["payee_account"],
                r["raw_self_account"], r["raw_payer_account"], r["raw_payee_account"])
                for r in self._rows[start:start + 4096]])
        return table

    def _selected(self, accounts, *, written):
        if self._positions is None or None in accounts:
            if written:
                return balance_chain.rows_about(self._rows, accounts)
            return (row for row in self._rows if row["id"] is not None
                    and not accounts.isdisjoint((row["self_account"], row["payer_account"], row["payee_account"])))
        positions = self._positions.selected(list(accounts), written)
        if written:
            return [dict(self._rows[i]) for i in positions]
        return (self._rows[i] for i in positions)

    def ledgers(self, pair):
        """{own account: its records} of both ledgers, and under None what other ledgers book to or from either."""
        accounts = {row["self_account"] for row in pair}
        if self._ledgers[0] != accounts:
            found = {account: [] for account in accounts}
            for row in self._selected(accounts, written=False):
                found.setdefault(row["self_account"] if row["self_account"] in accounts else None, []).append(row)
            self._ledgers = accounts, found
        return self._ledgers[1]

    def index(self, ledgers):
        """`balance_chain._movement_index` of these (account, currency)."""
        if self._index[0] != ledgers:
            self._index = ledgers, balance_chain._movement_index(
                self.case_id, ledgers, records=self._selected({account for account, _ in ledgers}, written=True))
        return self._index[1]
