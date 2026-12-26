"""One transfer under one bank number where a book leaves the other end blank (``serial``, v54).

``mirror_same_number`` folds two rows that each write the other's account. Here at least one of them writes none. The
number, the amount and the second then tell: a payment and a receipt of two books, of one amount and currency, written
at one instant to the second, under a serial that nothing else in the case bears. What a row does write of the other
end must be the other book's: its account in full, or the name of its known holder. A name beside a holder the case does
not know, a masked or unknown number, and anything the balances or another row say against the pair leave it waiting.
Measured on real books of 2026-12-26: 601 such pairs name each other, and none of the two that name a third book folds.

It runs before the pending questions, on records no proof folds, and no remark is read. The end left blank is read as
the other book's account on that one record (``mirror_card_ends``), as after the user's answer.
"""
from __future__ import annotations

from collections import defaultdict

from . import counterparty, db, mirror_cards, mirror_doubts, mirror_pairs, mirror_relations, mirror_same_number

RULE = "serial"
# Shorter ones are codes and row counts that repeat.
SHORTEST = 6


def folds(case_id, classes, settled, apart, withheld=frozenset()):
    """[(payer row, payee row)] this rule proves one transfer each, read on their relation; stores the ends it read.

    ``settled``: the records a user or another rule decided; ``apart``: the pairs told apart; ``withheld``: records
    whose balances already speak against their pair."""
    closed = set(settled) | withheld | set().union(*classes.reversals)
    rows = [row for row in _rows(case_id, classes) if row["cls"] not in closed and row["id"] not in closed]
    sides = defaultdict(lambda: ([], []))
    for row in rows:
        sides[row["trade_no"].strip()][row["self_account"] != row["payer_account"]].append(row)
    pairs = [(left[0], right[0]) for left, right in sides.values() if len(left) == len(right) == 1]
    if not pairs:
        return []
    from . import event_resolution
    dated = mirror_cards._dated(case_id, [row for pair in pairs for row in pair])
    references = event_resolution.declared_references(case_id, [row["id"] for pair in pairs for row in pair])
    links = mirror_cards._Links(case_id)
    pairs = [pair for pair in pairs if _one_moment(*pair, dated) and frozenset(row["id"] for row in pair) not in apart
             and not mirror_pairs._numbers_contradict(references, *(row["id"] for row in pair))
             and not any(mirror_same_number._only_time(row, dated) for row in pair)
             and not mirror_same_number.sent_back(*pair, classes.owed)
             and _names(*pair, links) and _names(*pair[::-1], links)]
    if not pairs:
        return []
    alone = mirror_same_number._written_once(case_id, pairs, classes)
    counting = mirror_same_number._own_counts(case_id, pairs, classes)
    pairs = [pair for pair in pairs if pair[0]["id"] in alone
             and (pair[0]["self_account"], pair[1]["self_account"]) not in counting]
    if not pairs:
        return []
    held = mirror_cards._held(case_id)
    # The rows around are read with the pairs on their own relation, as those of any other pair are.
    mirror_cards._write(case_id, {**_ends(pairs), **held})
    read = [mirror_cards._Step._read(*pair) for pair in pairs]
    against = mirror_doubts.doubted(case_id, [[pair] for pair in read], classes)
    against |= mirror_pairs._reciprocal_gaps(case_id, read, references, classes)
    broken = mirror_pairs._broken(case_id, read, dated, classes.unposted, owed=classes.owed,
                                  account_claims=classes.ledger_claims[1], strict=True)
    # A blank says less than an account: either book known to lack a row speaks against the pair.
    kept = [pair for pair, lacking in zip(pairs, broken) if pair[0]["id"] not in against and not any(lacking)]
    mirror_cards._write(case_id, {**_ends(kept), **held})
    return [mirror_cards._Step._read(*pair) for pair in kept]


def _rows(case_id, classes):
    """The records under a number that one payment and one receipt of two books bear alone, one of them with its other
    end blank. ``_written_once`` has the last word on what else bears it."""
    source, params = mirror_relations.comparison_source(classes.books, case_id)
    found = db.q_raw(f"""with copies as (select unnest(?::bigint[]) copy,unnest(?::bigint[]) kept),
        numbered as materialized (
            select f.id,coalesce(c.kept,f.id) posting,trim(f.trade_no) number,f.self_account own,f.self_account=f.payer_account paying,
                f.amount,f.currency,coalesce(f.trade_time_utc,f.trade_time) clock,f.trade_time_utc is not null utc,
                coalesce(case when f.self_account=f.payer_account then f.payee_account else f.payer_account end,'')='' bare
            from {source} f left join copies c on c.copy=f.id
            where f.case_id=? and length(trim(f.trade_no))>={SHORTEST} and regexp_matches(f.trade_no,'[0-9]') and f.amount>0
              and f.currency in {mirror_pairs._CURRENCIES_SQL} and f.self_account<>'' and f.self_account in (f.payer_account,f.payee_account)
              and coalesce(f.trade_time_utc,f.trade_time) is not null
        ), sole as (
            select number from numbered group by number having count(distinct posting)=2 and count(distinct own)=2
                and count(distinct paying)=2 and count(distinct (amount,currency,clock,utc))=1 and bool_or(bare)
        ) select id from numbered join sole using(number)""", [list(classes.kept), list(classes.kept.values()), *params, case_id])
    ids = [row["id"] for row in found]
    if not ids:
        return []
    from . import scoped_flows
    rows = db.q_raw(f"""select {mirror_cards._COLUMNS},case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis,
            exists(select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                   and m.status in ('confirmed','conflict')) event
        from {scoped_flows.among(case_id, ids)} f where f.case_id=? order by f.id""", [case_id])
    # A payment judged one of several prints is read by the print that names the other end most fully.
    chosen = {}
    for row in rows:
        row["cls"] = classes.rep(row["id"])
        rank = not _other(row)[0], classes.rank(row["id"])
        if row["cls"] not in chosen or rank < chosen[row["cls"]][0]:
            chosen[row["cls"]] = rank, row
    events = {row["cls"] for row in rows if row["event"]}
    reused = classes.reused_numbers
    return [row for _, row in chosen.values() if row["cls"] not in events and row["id"] not in reused]


def _one_moment(payer, payee, dated):
    ids = payer["id"], payee["id"]
    return (payer["basis"] == payee["basis"] and mirror_pairs._clock(payer) == mirror_pairs._clock(payee)
            and dated.isdisjoint(ids) and dated.minute.isdisjoint(ids)
            and None not in (mirror_same_number._number(payer, dated), mirror_same_number._number(payee, dated)))


def _other(row):
    """(account, number as written, name) the row gives its other end."""
    side = "payee" if row["self_account"] == row["payer_account"] else "payer"
    return row[side + "_account"], row[f"raw_{side}_account"], row[side + "_name"]


def _names(row, other, links):
    """Whether all the row writes of its other end is the other book's."""
    account, written, name = _other(row)
    known = {mirror_cards._unmarked(one) for one in mirror_cards._holders(
        {*links.holders(other["self_account"]), other["self_name"] or "",
         other["payer_name" if other["self_account"] == other["payer_account"] else "payee_name"] or ""})}
    named = bool(mirror_cards._holders({name or ""}))
    if account:
        return account == other["self_account"] and not (named and known and mirror_cards._strange(name, known))
    if written and not counterparty.is_placeholder(written):
        return False  # A number the case cannot read whole.
    return not named or mirror_cards._unmarked(name) in known


def _ends(pairs):
    return {(row["id"], "payee" if row["self_account"] == row["payer_account"] else "payer"): (other["self_account"], (
        f"两本账的流水号 {row['trade_no'].strip()}、时刻、金额都相同，本案没有别的流水用这个号码；这一行没写对方账号，"
        f"读作账号 {other['raw_self_account']}（规则）"))
        for payer, payee in pairs for row, other in ((payer, payee), (payee, payer)) if not _other(row)[0]}
