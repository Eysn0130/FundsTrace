"""A negative result only, for a new, separate ledger in a bank case.

First the bank journal must have proved its whole complement unchanged.
Then the new rows must have one owner, distinct directed pairs per currency, unique instants,
no shared ledger, spelling, card, holder, competing amount in the rule
window, source declaration or prior judgment. On any contact run the
ordinary same-side and mirror derivation. The ledger comparison also needs a
standing, independently checked prior reading. Trace review still runs.
"""
import hashlib

from . import account_keys, counterparty, db, native

_DERIVED = (
    "same_side_groups", "same_side_group_members", "same_side_group_pairs", "same_side_folds",
    "mirror_state", "mirror_pairs", "mirror_groups", "mirror_group_members",
    "account_spellings", "account_partials", "account_spelling_matches", "account_partial_matches",
    "flow_source_cards", "source_ledger_index", "own_transfers", "standing_ledger_identities",
    "standing_ledger_leg_folds",
)

# Lookup columns which can supply a name absent from the raw ends.
_LOOKUPS = (
    ("flow_source_cards", ("own_account", "own_card")),
    ("account_spellings", ("raw", "account")),
    ("account_spelling_matches", ("raw", "account")),
    ("account_partials", ("raw", "account")),
    ("account_partial_matches", ("raw", "account")),
    ("resolution_subject_aliases", ("raw_account", "account")),
    ("resolution_entities", ("entity_id", "account_number", "display_account")),
    ("resolved_endpoints", ("entity_id", "endpoint_account", "endpoint_card")),
    ("standing_ledger_identities", ("member", "ledger")),
    ("standing_ledger_leg_folds", ("payer", "payee", "ledger")),
)


def signature(cid):
    """Bind stored inputs and every result that would be retained by this
    optimization, including negative and still-unsettled decisions."""
    from . import mirror_pairs, same_side_pairs
    if not db.q_raw("""select 1 from mirror_state m join same_side_state s using(case_id)
            where m.case_id=? and m.policy=? and s.policy=?
              and not exists (select 1 from mirror_decisions where case_id=m.case_id)
              and not exists (select 1 from mirror_card_aliases where case_id=m.case_id)
              and not exists (select 1 from same_side_decisions where case_id=m.case_id)""",
            [cid, mirror_pairs.POLICY, same_side_pairs.POLICY]):
        return None
    # A startup may only mark number backfill complete. Check the actual
    # numbered cells, members and unlabelled positions in the manifest,
    # and the standing policy above, independently of this bookkeeping bit.
    parts = []
    for table in _DERIVED:
        row, = db.q_raw(f"select count(*) n, sum(hash(snapshot_row)::hugeint) h from {table} snapshot_row where case_id=?", [cid])
        parts.append((table, row["n"], row["h"]))
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def reading(cid):
    """Only the original, fully applied ledger result can be reused.
    A scheduled, failed or unfinished comparison never grants authority.
    """
    from . import account_identity
    if account_identity.mode() != "on":
        return None
    state = db.q_raw("""select print from ledger_identity_state where case_id=? and policy=?
                       and recheck is null and print is not null""", [cid, account_identity.POLICY])
    if not state:
        return None
    pairs, = db.q_raw("""select count(*) n,sum(hash(t)::hugeint) h
                       from ledger_identity_pairs t where t.case_id=?""", [cid])
    return [state[0]["print"], pairs["n"], pairs["h"]]


def _touches(cid, keys):
    for table, columns in _LOOKUPS:
        named = " or ".join(f"{c} in (select unnest($keys::varchar[]))" for c in columns)
        if db.q_raw(f"select 1 from {table} where case_id=$cid and ({named}) limit 1", {"cid": cid, "keys": keys}):
            return True
    return False


def separate(cid, source, ids):
    """Run after registration or immediately before a withdrawal. A
    withdrawn flow no longer exists when the guard is checked again."""
    rows = db.q_raw("""select id,payer_account,payee_account,self_account,
            cast(amount::decimal(20,2)*100 as bigint) cents,currency,epoch_us(trade_time) wall,
            epoch_us(trade_time_utc) utc,trade_no,trim(payer_name) p,trim(payee_name) q,trim(self_name) holder
        from flows where case_id=? and id in (select unnest(?::bigint[]))""", [cid, ids])
    if len(rows) != len(ids):
        return False
    fields = ("payer_account", "payee_account", "self_account", "cents", "currency", "wall", "utc", "trade_no")
    keys = native.core.independent_accounts([tuple(row[field] for field in fields) for row in rows])
    if not keys or any(not counterparty.given(n) or account_keys.partial_number(n) for n in keys):
        return False
    names = sorted({row[k] for row in rows for k in ("p", "q", "holder") if row[k]})
    if _touches(cid, keys):
        return False
    if db.q_raw("""select 1 from import_identity_cells c where c.case_id=$cid and c.source_id<>$source
            and (account_value in (select unnest($keys::varchar[])) or card_value in (select unnest($keys::varchar[]))
                or joined_value in (select unnest($keys::varchar[]))) limit 1""",
            {"cid": cid, "source": source, "keys": keys}):
        return False
    if db.q_raw("""select 1 from flows where case_id=$cid and id not in (select unnest($ids::bigint[]))
            and (payer_account in (select unnest($keys::varchar[])) or payee_account in (select unnest($keys::varchar[]))
                or self_account in (select unnest($keys::varchar[])) or trim(payer_name) in (select unnest($names::varchar[]))
                or trim(payee_name) in (select unnest($names::varchar[])) or trim(self_name) in (select unnest($names::varchar[])))
            limit 1""", {"cid": cid, "ids": ids, "keys": keys, "names": names}):
        return False
    # Also reject a close same-amount record even with wholly different
    # numbers and names. Check both clocks, with an extra day on either side.
    from . import mirror_pairs
    if db.q_raw("""select 1 from flows f join (select currency, amount, trade_time from flows
            where case_id=$cid and id in (select unnest($ids::bigint[]))) added
            on added.currency=f.currency and added.amount=f.amount
        where f.case_id=$cid and f.id not in (select unnest($ids::bigint[]))
          and (f.trade_time is null or abs(date_diff('day',f.trade_time,added.trade_time))<=$days
              or abs(date_diff('day',f.trade_time_utc,added.trade_time))<=$days) limit 1""",
            {"cid": cid, "ids": ids, "days": mirror_pairs.PENDING_DAYS.days + 2}):
        return False
    # Do not depend on a generated or completed number on any of the
    # incoming rows. Check all three roles, including an omitted posting.
    admitted, = db.q_raw("""select count(*) n from effective_flows_among(?,?::bigint[]) where
        payer_account=raw_payer_account and payee_account=raw_payee_account
        and self_account=raw_self_account and resolution_policy is null and own_transfer is null""", [cid, ids])
    return admitted["n"] == len(ids)
