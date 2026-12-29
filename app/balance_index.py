"""Stream a complete movement domain to the Rust balance-window reader.

No new write, second connection or snapshot is opened. The original proof
of large simultaneous groups (ledger_sequences), the time readers and the
issuer/statement vetoes are shared with all other balance-chain consumers.
"""
from datetime import datetime, time, timedelta
from decimal import Decimal, localcontext

from . import db, native, scoped_flows, time_precision

_EPOCH = datetime(1970, 1, 1)
_US = timedelta(microseconds=1)
_CHUNK = 8192


def _stamp(us):
    return _EPOCH + timedelta(microseconds=us)


def _inputs(case_id, scopes, account_claims, same_side, ledger=None):
    from . import balance_chain, mirror_relations
    if ledger is not None:
        reader = ledger.window(scopes)
    else:
        reader = native.core.BalanceBook(scopes)
        source = scoped_flows.of_written(case_id, sorted({account for account, _ in scopes}))
        # The native book performs the second predicate in movement_rows:
        # both the raw spelling and the projected party are needed to select
        # evidence. An unlinked other ledger can expose a missing movement.
        with db.raw_rows(f"""select id,payer_account,payee_account,self_account,
            cast(amount::decimal(20,2)*100 as bigint),cast(balance::decimal(20,2)*100 as bigint),
            epoch_us(trade_time),epoch_us(trade_time_utc),currency,raw_payer_account,raw_payee_account,
            row(raw_self_account,resolution_policy is not null) from {source}""", batches=True) as rows:
            for batch in rows:
                reader.extend(batch)
    typed = reader.select()
    if account_claims is None and typed:
        account_claims = mirror_relations.ledger_claims(case_id)[1]
    claims = account_claims or {}
    undated = set()
    with db.raw_rows(balance_chain.UNTIMED_SQL, [case_id]) as rows:
        for item in balance_chain.untimed_records(rows):
            if item.get("payer_account") == item.get("payee_account"):
                continue
            for side in ("payer_account", "payee_account"):
                raw, unit = item.get(side), item.get("currency") or ""
                if isinstance(raw, str) and isinstance(unit, str):
                    undated.add((raw, unit))
                    if raw in claims:
                        undated.add((claims[raw], unit))
    reader.apply(list(claims.items()), list(undated))
    # Whole minutes may be sparse across a million postings. Fill a
    # locator page with those entries, not with every intervening second.
    zero, start = {}, 0
    for offset in range(0, len(reader), _CHUNK):
        zero.update((key, _stamp(at)) for key, at in reader.precision(offset, _CHUNK))
        if zero and (len(zero) >= time_precision.CHUNK or offset + _CHUNK >= len(reader)):
            originals = time_precision.evidence(case_id, zero)
            dates, minutes = [], []
            for key, stamp in zero.items():
                record = originals.get(key) or {}
                if stamp.time() == time.min and time_precision.of(stamp, record)[0] != "time":
                    dates.append(key)
                if not time_precision.writes_seconds(record, stamp=stamp):
                    minutes.append(key)
            reader.mark_precision(start, offset + _CHUNK - start, dates, minutes)
            zero, start = {}, offset + _CHUNK
    reader.seal(list((same_side or {}).items()))
    statements = balance_chain._statements(case_id)
    if statements:
        _veto(case_id, reader, scopes, statements)
    return reader


def _veto(case_id, reader, scopes, statements):
    """Check only the raw accounts named by a balance statement, but
    follow it through the whole ledger segment, even past a window."""
    from . import balance_chain
    targets = {(s["account"], s["currency"]) for s in statements}
    matching = {(a, u): balance_chain.account_key(a) for a, u in reader.origins()
                if (balance_chain.account_key(a), u) in targets}
    if not matching:
        return
    denied, affected = set(), []
    for n in range(len(scopes)):
        for start in range(0, reader.count(n), _CHUNK):
            segments = {key: (matching[raw, unit], unit, [(_stamp(low), _stamp(high), key)])
                        for key, raw, unit, low, high in reader.spans_for(list(matching), n, start, _CHUNK)}
            if segments:
                denied.update(balance_chain._withheld_segments(case_id, segments, statements))
                affected.extend(segments)
    if affected:
        _, positions, _, chains = balance_chain._ledger_segments(case_id, affected)
        blocked = balance_chain._withheld_segments(case_id, chains, statements)
        denied.update(int(key) for key, (linked, _) in positions.items()
                      if any(scope in blocked for scope, _ in linked))
    reader.withhold(list(denied))


def _sequences(reader, index):
    from . import ledger_sequences
    with localcontext() as context:
        context.prec = 50
        for start in range(0, reader.count(index), _CHUNK):
            for key, low, high, value, balance, paying, unknown in reader.sequences(index, start, _CHUNK):
                amount = Decimal(value).scaleb(-2)
                moves = (amount, -amount) if unknown else (-amount,) if paying else (amount,)
                after = None if balance is None else Decimal(balance).scaleb(-2)
                yield ledger_sequences.Row(key, _stamp(low), _stamp(high), moves, after)


@db.read_lock()
def closed(case_id, spans, by_ledger, *, account_claims, named_pairs, same_side, rebuilt, ledger=None):
    from . import balance_chain, ledger_sequences, mirror_pairs
    scopes = sorted(by_ledger)
    ids = {key: n for n, key in enumerate(scopes)}
    reader = _inputs(case_id, scopes, account_claims, same_side, ledger)
    checked = reader.check([(ids[a, u], (start - _EPOCH) // _US, (end - _EPOCH) // _US,
                             list(named_pairs[i // 2]) if named_pairs else [])
                            for i, (a, u, start, end) in enumerate(spans)], balance_chain.TIE_ORDERS,
                           (mirror_pairs.TOLERANCE // _US, mirror_pairs._BARE_BEHIND // _US,
                            mirror_pairs._BARE_AHEAD // _US))
    # A time component above the small-permutation limit must go through
    # the ordinary, whole-ledger proof. Keep only one such ledger at once.
    results = [choice == 1 for choice in checked]
    saved = {} if rebuilt is None else rebuilt
    for i in sorted((i for i, state in enumerate(checked) if state == 2), key=lambda i: spans[i][:2]):
        account, unit, start, end = spans[i]
        scope = ids[account, unit]
        name = case_id, account, unit
        if name not in saved:
            saved.clear()
            saved[name] = (ledger_sequences.rebuild(_sequences(reader, scope))
                           if reader.count(scope) <= balance_chain.REBUILT_ROWS else None)
        ledger = saved[name]
        results[i] = ledger is not None and ledger.span(start, end).state == ledger_sequences.CLOSED
    return results
