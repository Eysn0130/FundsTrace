"""Whether the originals prove two identifiers one ledger, and on what.

A record names its own ledger and its counterparty by a number as written.
The case reads some numbers as another: one number spelled two ways, a card
written beside its account on a row, an answer that two records are one
payment. ``effective_flows`` holds the outcome. This module says, an endpoint
of a record at a time, on what the number is read as that ledger, and keeps
apart the readings a rule about one payment may rest on:

``ledger``
    The ledger the case shows and counts the endpoint under: the account of
    ``effective_flows``.
``premise_ledger``
    The same, by evidence of the originals alone. A reading that follows from
    a judgement that two records are one payment (an answer of the user or of
    a model, and what it makes of a card) is left out: such a judgement would
    otherwise rest on itself. A masked or damaged number read by its visible
    digits and a name, and a typed source entity, are left out as well until
    their share of real cases is known. A rule that groups records as one
    payment groups by this; a dot and a question show ``ledger``.

Read only. ``flow_ledgers`` gives the relation for a query over a case;
``readings`` and ``compare`` answer for records.
"""
from typing import NamedTuple

from . import analysis_snapshot, db

# The bases a reading states, weakest last in ``_WEIGHT``. A rule may rest on the first three alone:
# ``premise_ledger`` reads a number by them.
WRITTEN, SPELLING, SAME_ROW, TYPED_ENTITY = "written", "spelling", "same_row", "typed_entity"
USER_SAME, MODEL_SAME, ANSWER_READ, MASKED = "user_same", "model_same", "answer_read", "masked"
# The case reads the number as a ledger that none of the steps known here accounts for.
UNEXPLAINED = "unexplained"
_WEIGHT = (WRITTEN, SPELLING, SAME_ROW, TYPED_ENTITY, USER_SAME, MASKED, ANSWER_READ, MODEL_SAME, UNEXPLAINED)
# Why an endpoint, or a pair of them, is not settled.
NO_EVIDENCE, PLACEHOLDER, NOT_RECORDED = "no_evidence", "placeholder", "not_recorded"
CARD_SERVES_LEDGERS, MASKED_APART = "card_serves_ledgers", "masked_apart"

# A masked or damaged number, as account_keys.partial_number reads one: equal writing is not one number.
_PARTIAL = ("regexp_full_match(regexp_replace({0},'[\\s\\-'']','','g'),"
            "'[0-9]*[*＊]{{2,}}[0-9]*|[0-9](\\.[0-9]+)?[eE]\\+?[0-9]+')")


def _end(role):
    """The columns of one endpoint: its number, the ledgers it is read as and each step of the reading."""
    raw, read = f"e.raw_{role}_account", f"e.{role}_account"
    blank = f"(coalesce({raw},'')='' or coalesce({read},'')='')"
    stepped = f"coalesce({role}_p.account,{role}_s.account,{raw})"
    alias = f"""case when {blank} or {role}_t.entity_id is not null or {read} is not distinct from {stepped} then null
        when {role}_k.card is not null then '{SAME_ROW}' when {role}_a.card is null then '{UNEXPLAINED}'
        when {role}_a.model then '{MODEL_SAME}' else '{USER_SAME}' end"""
    partial = f"""case when {role}_p.account is null then null
        when position('·' in {role}_p.account)>0 then '{MASKED_APART}'
        when {_PARTIAL.format(raw)} then '{MASKED}' else '{ANSWER_READ}' end"""
    # Why the endpoint names no settled ledger. A card that rows or answers put beside two accounts is
    # neither of them where nothing reads this record on one.
    pending = f"""case when {blank} then '{PLACEHOLDER}' when {role}_t.entity_id is not null then null
        when position('·' in {role}_p.account)>0 then '{MASKED_APART}'
        when ({alias}) is null and {role}_v.card is not null then '{CARD_SERVES_LEDGERS}' end"""
    # By the originals alone: the number by its spelling, and the card's account where rows write it
    # beside that account and no other. A card rows write beside two accounts is a ledger to itself here.
    premise = f"""case when {blank} or {_PARTIAL.format(raw)} or {role}_b.accounts>1 then '?' || e.id || ':{role}'
        else coalesce({role}_b.account,{role}_s.account,{raw}) end"""
    return (f"{raw} {role}_written,{read} {role}_ledger,{premise} {role}_premise_ledger,{blank} {role}_blank,"
            f"{pending} {role}_open,"
            f"{role}_t.entity_id is not null {role}_typed,"
            f"{role}_s.account is not null and {role}_s.account<>{raw} {role}_spelled,"
            f"{partial} {role}_partial,{alias} {role}_alias,{stepped} {role}_stepped")


def _joins(role):
    raw, read = f"e.raw_{role}_account", f"e.{role}_account"
    return f"""left join resolved_endpoints {role}_t on {role}_t.case_id=e.case_id and {role}_t.flow_id=e.id
            and {role}_t.role='{role}'
        left join account_partials {role}_p on {role}_t.entity_id is null and {role}_p.case_id=e.case_id
            and {role}_p.flow_id=e.id and {role}_p.raw={raw}
        left join account_spellings {role}_s on {role}_s.case_id=e.case_id and {role}_s.raw={raw}
        left join bound {role}_b on {role}_b.card=coalesce({role}_s.account,{raw})
        left join bound {role}_k on {role}_k.accounts=1 and {role}_k.account={read}
            and {role}_k.card=coalesce({role}_p.account,{role}_s.account,{raw})
        left join answered {role}_a on {role}_a.account={read}
            and {role}_a.card=coalesce({role}_p.account,{role}_s.account,{raw})
        left join serving {role}_v on {role}_v.card={read}"""


_ROLES = ("payer", "payee", "self")
def flow_ledgers(case_id):
    """The relation of one case, as SQL without parameters: a row a record.

    For each endpoint (``payer_``, ``payee_``, ``self_``): the number as
    ``written``, the ``ledger`` it is read as, the ``premise_ledger`` a rule
    may rest on, ``open`` (why it names no settled ledger, or null) and the
    steps of the reading. The case stands in each inner relation, so that
    none is read for the other cases of the database.
    """
    case = int(case_id)
    # ``bound``: the accounts rows write beside each card. ``answered``: the cards an answer makes an
    # account's, and whether only a model gave it. ``serving``: the cards put beside two accounts.
    return (f"""with bound as materialized (select card,min(account) account,count(*) accounts
            from card_account_bindings where case_id={case} group by card),
        answered as materialized (select m.card,m.account,bool_and(d.actor='model') model
            from mirror_card_aliases m
            join mirror_decisions d on d.case_id=m.case_id and d.decision_id=m.decision_id
            where m.case_id={case} group by all),
        serving as materialized (select card from card_account_conflicts where case_id={case})
        select e.case_id,e.id,{','.join(map(_end, _ROLES))} from effective_flows e """
            + " ".join(map(_joins, _ROLES)) + f" where e.case_id={case}")


class Basis(NamedTuple):
    """One step from a number as written to its ledger."""
    code: str
    source: str  # 'rule', 'user' or 'model'; 'unknown' where the step is unexplained
    where: tuple  # up to three places that state it: (source_id, record_no), or ('decision', decision_id)
    count: int  # how many places state it


class Reading(NamedTuple):
    """How one endpoint of one record is read."""
    flow_id: int
    role: str
    written: str
    ledger: str
    premise_ledger: str
    steps: tuple  # of Basis; empty where the ledger is the number as written
    open: str | None  # why the endpoint names no settled ledger


class Verdict(NamedTuple):
    state: str  # 'same', 'different' or 'unknown'
    code: str  # same: the weakest basis; otherwise the reason
    premise: bool  # a rule about one payment may rest on it
    steps: tuple


def revision(case_id):
    """The analysis revision the readings of the case hold under."""
    return analysis_snapshot.revision(case_id)


def _source(code):
    return "user" if code == USER_SAME else "model" if code == MODEL_SAME else "rule"


def readings(case_id, flow_ids):
    """``{(flow_id, role): Reading}`` for the three endpoints of each record, read in pages of records."""
    flow_ids = sorted({int(flow_id) for flow_id in flow_ids})
    rows, stated, answered, places = [], {}, {}, {}
    with db.read_lock():
        # The relation reads the card tables of the case once a page.
        for start in range(0, len(flow_ids), 65536):
            page = flow_ids[start:start + 65536]
            rows += db.q_raw(f"""select * from ({flow_ledgers(case_id)}) where id between ?::bigint and ?::bigint
                and id in (select unnest(?::bigint[]))""", [page[0], page[-1], page])
            for row in db.q_raw("""select flow_id,list(struct_pack(s:=source_id,r:=source_row)
                    order by source_id,source_row)[1] place from flow_sources
                where case_id=? and flow_id in (select unnest(?::bigint[])) group by flow_id""", [case_id, page]):
                places[row["flow_id"]] = ((row["place"]["s"], row["place"]["r"]),)
        cards = sorted({row[f"{role}_stepped"] for row in rows for role in _ROLES if not row[f"{role}_blank"]})
        if cards:
            # The rows that write a card beside its account, and the answers that make a card an account's.
            for row in db.q_raw("""select coalesce(k.account,c.own_card) card,coalesce(a.account,c.own_account) account,
                    count(*) n,list(struct_pack(s:=fs.source_id,r:=fs.source_row)
                        order by fs.source_id,fs.source_row)[1:3] places
                from flow_source_cards c
                join flows f on f.case_id=c.case_id and f.id=c.flow_id and c.own_account=f.self_account
                join flow_sources fs on fs.case_id=c.case_id and fs.flow_id=c.flow_id
                left join account_spellings k on k.case_id=c.case_id and k.raw=c.own_card
                left join account_spellings a on a.case_id=c.case_id and a.raw=c.own_account
                where c.case_id=? and coalesce(k.account,c.own_card) in (select unnest(?::varchar[]))
                group by all""", [case_id, cards]):
                stated[(row["card"], row["account"])] = (
                    tuple((place["s"], place["r"]) for place in row["places"]), row["n"])
            for row in db.q_raw("""select card,account,list(decision_id order by decision_id) decisions
                from mirror_card_aliases where case_id=? and card in (select unnest(?::varchar[]))
                group by all""", [case_id, cards]):
                answered[(row["card"], row["account"])] = row["decisions"]
        # The standing "same" answers on the records an answer reads, and who gave them.
        judged = {}
        read = sorted({row["id"] for row in rows for role in _ROLES if row[f"{role}_partial"] == ANSWER_READ})
        if read:
            for row in db.q_raw("""select m.flow_id,bool_and(d.actor='model') model,
                    list(distinct d.decision_id order by d.decision_id) decisions
                from mirror_decision_members m
                join mirror_decisions d on d.case_id=m.case_id and d.decision_id=m.decision_id
                where m.case_id=? and d.verdict='same' and m.flow_id in (select unnest(?::bigint[]))
                    and not exists(select 1 from mirror_decisions later where later.case_id=d.case_id
                        and later.supersedes=d.decision_id)
                group by m.flow_id""", [case_id, read]):
                judged[row["flow_id"]] = ("model" if row["model"] else "user", row["decisions"])
    found = {}
    for row in rows:
        here = places.get(row["id"], ())
        for role in _ROLES:
            ledger, steps, pending = row[f"{role}_ledger"] or "", [], row[f"{role}_open"]
            partial, alias = row[f"{role}_partial"], row[f"{role}_alias"]
            if pending in (PLACEHOLDER, MASKED_APART):
                pass
            elif row[f"{role}_typed"]:
                steps.append(Basis(TYPED_ENTITY, "rule", here, 1))
            else:
                if partial == ANSWER_READ:
                    by, decisions = judged.get(row["id"], ("unknown", []))
                    steps.append(Basis(ANSWER_READ, by, tuple(("decision", one) for one in decisions[:3]),
                                       len(decisions)))
                elif partial:
                    steps.append(Basis(partial, "rule", here, 1))
                elif row[f"{role}_spelled"]:
                    steps.append(Basis(SPELLING, "rule", here, 1))
                pair = (row[f"{role}_stepped"], ledger)
                if alias == SAME_ROW:
                    steps.append(Basis(SAME_ROW, "rule", *stated.get(pair, ((), 0))))
                elif alias == UNEXPLAINED:
                    steps.append(Basis(UNEXPLAINED, "unknown", (), 0))
                elif alias:
                    decisions = answered.get(pair, [])
                    steps.append(Basis(alias, _source(alias), tuple(("decision", one) for one in decisions[:3]),
                                       len(decisions)))
            found[(row["id"], role)] = Reading(row["id"], role, row[f"{role}_written"] or "", ledger,
                                               row[f"{role}_premise_ledger"], tuple(steps), pending)
    return found


def compare(one, other):
    """Whether two endpoints are proved one ledger: a ``Verdict``.

    ``same`` where both are read as one ledger, with the weakest basis on
    the way; ``premise`` where the evidence of the originals alone reads
    them as one as well. ``unknown`` where nothing ties them, or
    one of them names no settled ledger: a card rows write beside two
    accounts is neither of them until the row is placed, and two blanks are
    not one ledger. A reading the steps known here do not account for is
    ``same`` with the code ``unexplained``, never a premise by that step.
    The bases a case holds today prove no two ledgers apart,
    so ``different`` is not returned yet.
    """
    if one is None or other is None:
        return Verdict("unknown", NOT_RECORDED, False, ())
    steps = one.steps + other.steps
    for reading in (one, other):
        if reading.open is not None:
            return Verdict("unknown", reading.open, False, steps)
    if one.ledger != other.ledger:
        return Verdict("unknown", NO_EVIDENCE, False, steps)
    return Verdict("same", max((step.code for step in steps), key=_WEIGHT.index, default=WRITTEN),
                   one.premise_ledger == other.premise_ledger, steps)
