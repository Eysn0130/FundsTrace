"""One transfer under one bank number where a book leaves the other end blank (``serial``, v54).

``mirror_same_number`` folds two rows that each write the other's account. Here at least one of them writes none. The
number, the amount and the second then tell: a payment and a receipt of two books, of one amount and currency, written
at one instant to the second, under a serial that nothing else in the case bears. What a row does write of the other
end must be the other book's: its account in full, or the name of its known holder, and no other bank's name. A name
beside a holder the case does not know, a masked or unknown number, one the import did not trust and left out, a row that
writes its own number there, a book that numbers batches, and anything the balances or another row say against the pair leave it waiting. Where neither row writes anything of the other end, two transfers
with outsiders under one number, amount and second look the same; nothing in the records tells them apart.
Measured on real books of 2026-12-26: 601 such pairs name each other, and none of the two that name a third book folds.

It runs before the pending questions, on records no proof folds, and no remark is read. The end left blank is read as
the other book's account on that one record (``mirror_card_ends``), as after the user's answer.
"""
from __future__ import annotations

import unicodedata
from collections import defaultdict

from . import account_identity, account_keys, counterparty, db, mirror_cards, mirror_doubts, mirror_pairs, mirror_relations, mirror_same_number

RULE = "serial"
# The import's own words (table_import) for a row whose table gives no account of the other end. Any other reason it
# records for the blank left out something the original writes there.
_NOT_GIVEN = "来源未提供对手账号；保留为空，不以姓名代造账号"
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
             and all(_names(print_, other, links) for row, other in (pair, pair[::-1]) for print_ in row["prints"])]
    if not pairs:
        return []
    alone = mirror_same_number._written_once(case_id, pairs, classes)
    counting = mirror_same_number._own_counts(case_id, pairs, classes)
    pairs = [pair for pair in pairs if pair[0]["id"] in alone
             and (pair[0]["self_account"], pair[1]["self_account"]) not in counting]
    batching = _batching(case_id, pairs, classes)
    pairs = [pair for pair in pairs if batching.isdisjoint((one["self_account"], other["self_account"])
                                                           for one, other in (pair, pair[::-1]))]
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
    numbered = {row["id"] for row in found}
    if not numbered:
        return []
    # Every print of these payments is read: one without the number may write whom the numbered one leaves blank.
    ids = sorted(numbered.union(*(classes.members.get(classes.rep(flow_id), ()) for flow_id in numbered)))
    from . import scoped_flows
    rows = db.q_raw(f"""select {mirror_cards._COLUMNS},f.payer_bank,f.payee_bank,case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis,
            exists(select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                   and m.status in ('confirmed','conflict')) event
        from {scoped_flows.among(case_id, ids)} f where f.case_id=? order by f.id""", [case_id])
    # A payment judged one of several prints is read by the numbered print that names the other end most fully; what any
    # of its prints writes there must hold (``prints``).
    chosen, prints = {}, defaultdict(list)
    for row in rows:
        row["cls"] = classes.rep(row["id"])
        row["prints"] = prints[row["cls"]]
        row["prints"].append(row)
        if row["id"] not in numbered:
            continue
        rank = not _other(row)[0], classes.rank(row["id"])
        if row["cls"] not in chosen or rank < chosen[row["cls"]][0]:
            chosen[row["cls"]] = rank, row
    closed = {row["cls"] for row in rows if row["event"]}
    # A row that writes its own account's number as the other end may be a move inside it (own_transfers): it is nobody's
    # other end here, though it bears the number.
    closed |= {classes.rep(row["flow_id"]) for row in db.q_raw("select flow_id from own_transfers where case_id=?", [case_id])}
    # A blank the import made is none: the original writes a number there that the import did not trust, or its own account.
    closed |= {classes.rep(row["flow_id"]) for row in db.q_raw("""select s.flow_id from flow_sources s
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
        where s.case_id=? and s.flow_id in (select unnest(?::bigint[])) and contains(r.details_json,'"counterparty_basis"')
          and coalesce(json_extract_string(r.details_json,'$.counterparty_basis'),?)<>?""", [case_id, ids, _NOT_GIVEN, _NOT_GIVEN])}
    reused = classes.reused_numbers
    return [row for _, row in chosen.values() if row["cls"] not in closed and row["id"] not in reused]


def _one_moment(payer, payee, dated):
    ids = payer["id"], payee["id"]
    return (payer["basis"] == payee["basis"] and mirror_pairs._clock(payer) == mirror_pairs._clock(payee)
            and dated.isdisjoint(ids) and dated.minute.isdisjoint(ids)
            and None not in (mirror_same_number._number(payer, dated), mirror_same_number._number(payee, dated)))


def _batching(case_id, pairs, classes):
    """The (book, other book) of these pairs whose first one writes some number on several different records of one way that
    name the other book or nobody (a masked number names nobody): it numbers batches, and its number tells of no one transfer."""
    books = {(one["self_account"], other["self_account"]) for pair in pairs for one, other in (pair, pair[::-1])}
    rows = db.q_raw(f"""with n as materialized (
            select id,self_account own,trim(trade_no) number,self_account=payer_account paying,
                coalesce(case when self_account=payer_account then payee_account else payer_account end,'') other
            from {db.case_flows(case_id)} where case_id=? and self_account in (select unnest(?::varchar[])) and trim(coalesce(trade_no,''))<>''
        ) select * from n where (own,number,paying) in (select (own,number,paying) from n group by own,number,paying having count(*)>1)""",
                    [case_id, sorted({own for own, _ in books})])
    towards, nobody = defaultdict(set), defaultdict(set)
    for row in rows:
        if mirror_pairs._plain_serial({"trade_no": row["number"]}) is not None:
            blank = not row["other"] or counterparty.is_placeholder(row["other"]) or account_keys.masked(row["other"])
            (nobody[row["own"], row["number"], row["paying"]] if blank else
             towards[row["own"], row["other"], row["number"], row["paying"]]).add(classes.rep(row["id"]))
    found = {own for (own, *_), records in nobody.items() if len(records) > 1}
    return {book for book in books if book[0] in found} | {(own, other) for (own, other, number, paying), records in towards.items()
                                                           if len(records | nobody.get((own, number, paying), set())) > 1}


def _other(row):
    """(account, number as written, name) the row gives its other end."""
    side = "payee" if row["self_account"] == row["payer_account"] else "payer"
    return row[side + "_account"], row[f"raw_{side}_account"], row[side + "_name"]


def _names(row, other, links):
    """Whether all the row writes of its other end is the other book's."""
    account, written, name = _other(row)
    side = "payee" if row["self_account"] == row["payer_account"] else "payer"
    if _two_banks(row[side + "_bank"], other[side + "_bank"]):
        return False
    known = {mirror_cards._unmarked(one) for one in {*links.holders(other["self_account"]), other["self_name"], other[side + "_name"]}
             if counterparty.given(one, name=True)}
    named = counterparty.given(name, name=True)  # a bank's or a payment house's name too: it is not the other book's holder
    if account:
        return account == other["self_account"] and not (named and (held := mirror_cards._holders(known)) and mirror_cards._strange(name, held))
    if written and not counterparty.is_placeholder(written):
        return False  # A number the case cannot read whole.
    return not named or mirror_cards._unmarked(name) in known


def _two_banks(one, other):
    """Whether the two name two banks for certain: neither name, up to 银行, is the other with characters left out."""
    one, other = ("".join(unicodedata.normalize("NFKC", text or "").split()).partition("银行") for text in (one, other))
    if not (one[1] and other[1]):
        return False
    one, other = sorted((one[0], other[0]), key=len)
    # 中国银行 is one bank, and no short form of 中国工商银行; nor is 农业银行 one of 农业发展银行, as 浦发银行 is of 浦东发展银行.
    return one != other and ("中国" in (one, other) or not one or "发展" in other and "发" not in one or ("村镇" in one) != ("村镇" in other) or not account_identity._abridges(one, other))


def _ends(pairs):
    return {(row["id"], "payee" if row["self_account"] == row["payer_account"] else "payer"): (other["self_account"], (
        f"两本账的流水号 {row['trade_no'].strip()}、时刻、金额都相同，本案没有别的流水用这个号码；这一行没写对方账号，"
        f"读作账号 {other['raw_self_account']}（规则）"))
        for payer, payee in pairs for row, other in ((payer, payee), (payee, payer)) if not _other(row)[0]}
