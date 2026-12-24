"""Source-local accounts that can meet for a two-ledger comparison (F78).

Only the mirror rules see these coordinates. The original endpoint IDs and
each book's own account remain the keys of the graph and the balance chain.
"""
import re

from . import account_identity, account_keys, counterparty, db, table_import, table_mapping


def _plain_accounts(case_id):
    """An untyped table needs explicit own and counter account columns.

    A mapped card, or a mixed account/card column, can have the same raw
    text as the other ledger's account. Its text is not a reciprocal claim.
    """
    rows = db.q_raw("""select source_id, json_extract_string(columns_json,'$.self_account') own_heading,
            json_extract_string(columns_json,'$.counter_account') other_heading
        from (select source_id,try_cast(mapping_json as json) columns_json from import_sources where case_id=?)
        where json_extract_string(columns_json,'$.counter_card') is null
          and json_extract_string(columns_json,'$.self_card') is null""", [case_id])
    return [row["source_id"] for row in rows if all(
        table_mapping.reported_instrument_field(table_import._norm(row[key])) == field
        for key, field in (("own_heading", "self_account"), ("other_heading", "counter_account")))]


# What a bank prints for its own product where a holder's name goes. An organisation may bear such a word in its name.
_PRODUCT = re.compile(r"定期|活期|存款|存单|存折|一本通|零存整取|整存|存本取息|理财|大额存|子账户")
_ORGANISATION = re.compile(r"公司|银行|合作社|联社|中心|事务所|基金会|协会|学校|[店厂部社行院]$")


def _one_holder(names):
    """Whether the names stated for one number name a holder, and none names another.

    A blank, a placeholder and a product name state no holder. Two writings of
    one name (width, spaces, a masked part, a note in brackets) are one.
    """
    held = [name for name in sorted(names) if counterparty.given(name, name=True)
            and not (_PRODUCT.search(name) and not _ORGANISATION.search(name))]
    return bool(held) and not any(account_identity.names_apart({one}, {other})
                                  for at, one in enumerate(held) for other in held[:at])


def reciprocal_books(case_id):
    """Only two-sided, reciprocal claims may supply a candidate relation."""
    return ledger_claims(case_id)[0]


def ledger_claims(case_id):
    """Return reciprocal relations and the individual account claims for W5.

    A third book need only name one end to expose a missing movement. Its
    single claim may contest closure but never creates a mirror candidate.
    A directory may give one full account a different unscoped entity in
    each member. Restrict comparison to exact, reciprocal account columns,
    one own ledger and one holder per number across the case. A card read as
    the account, a contrary declaration or competing ledger leaves the source scopes intact.
    A line that states no holder contradicts none (``_one_holder``), nor does a
    card beside the account or the way its bank is written: one number is one
    account (2026-12-03).
    """
    if not db.q_raw("""select 1 from resolved_endpoints where case_id=? and state='unscoped'
                       and reason='explicit_account' limit 1""", [case_id]):
        return {}, {}

    # Both outputs require at least one eligible unscoped mention. Without
    # a plain source, every eligible mention must pass the typed branch of
    # the books predicate, including its card-state check. A conflicting
    # card alone cannot justify materializing all three sides of every row.
    plain_sources = _plain_accounts(case_id)
    if not plain_sources and not db.q_raw("""select 1 from resolved_endpoints
            where case_id=? and state='unscoped' and reason='explicit_account'
              and card_state<>'conflict' limit 1""", [case_id]):
        return {}, {}

    # The ends as the account keys read them: a move inside one account (own_transfers)
    # still writes that account's number, though it counts there without a counterparty.
    rows = db.q_raw("""with lines as (
        select f.id,f.payer_account,f.payee_account,f.self_account,
               f.raw_payer_account p,f.raw_payee_account q,f.raw_self_account own_number,
               f.payer_name,f.payee_name,f.self_name,
               t.flow_id is not null typed
        from ledger_key_flows f left join (select distinct flow_id from resolved_endpoints
            where case_id=? and role in ('payer','payee') and entity_id is not null) t on t.flow_id=f.id
        where f.case_id=?
    ), candidates as (
        select p,q from lines where p<>q and own_number in (p,q)
        group by p,q having count(distinct own_number)=2 and bool_or(typed)
            and count(distinct (payer_account,payee_account))>1
            and bool_and(self_account=case when own_number=p then payer_account else payee_account end)
    ), numbers as (
        select distinct own_number raw from lines where coalesce(own_number,'')<>''
    ), mentions as (
        -- The name at the other end of a move inside one account is its product's, or anyone's: it is set aside.
        select id,typed,p raw,payer_account node,trim(payer_name) stated,'payer' side,p=q or payer_account=payee_account inside from lines
        union all select id,typed,q,payee_account,trim(payee_name),'payee',p=q or payer_account=payee_account from lines
        union all select id,typed,own_number,self_account,trim(self_name),'self',false from lines
    ), plain as (
        select flow_id from flow_sources where case_id=?
        group by flow_id having bool_and(source_id in (select unnest(?::varchar[])))
    ), books as (
        select m.raw, min(m.node) filter(where m.side='self') ledger,
               list(distinct m.stated) filter(where not m.inside and coalesce(m.stated,'')<>'') stated,
               list(distinct m.stated) filter(where m.inside and coalesce(m.stated,'')<>'') aside,
               bool_or(e.state='unscoped') unscoped
        from mentions m join numbers n on n.raw=m.raw
        left join resolved_endpoints e on e.case_id=? and e.flow_id=m.id and e.role=m.side
        left join plain on plain.flow_id=m.id
        group by m.raw
        having count(distinct m.node) filter(where m.side='self')=1
           and bool_and(coalesce(case when m.typed then e.entity_id=m.node
                        and e.endpoint_account=m.raw and e.reason='explicit_account'
                        and e.state in ('unscoped','resolved') and e.card_state<>'conflict'
                      else m.node=m.raw and plain.flow_id is not null end,false))
    )
    select b.*,list(c.q) filter(where c.q is not null) peers
    from books b left join candidates c on c.p=b.raw group by all""",
        [case_id, case_id, case_id, plain_sources, case_id])
    if not rows:
        return {}, {}

    # Declarations without transactions also count against uniqueness.
    names = {row["raw"]: set(row["stated"] or ()) for row in rows}
    aside = {row["raw"]: set(row["aside"] or ()) - names[row["raw"]] for row in rows}
    blocked = set()
    for number, stated in names.items():
        key = account_keys.spelling_key(number)
        if (not key or not counterparty.given(number) or not _one_holder(stated)
                or account_keys.partial_number(number) or re.fullmatch(r"[0-9]*[Xx]{2,}[0-9]*", key)):
            blocked.add(number)
    for entity in db.q_raw("""select account_number,kind,json_extract_string(details_json,'$.status') status,
            json_extract_string(details_json,'$.names[*]') stated from resolution_entities
            where case_id=? and account_number in (select unnest(?::varchar[]))""", [case_id, sorted(names)]):
        number = entity["account_number"]
        if (entity["kind"] != "account" or entity["status"] not in ("unscoped", "resolved", "name_conflict")
                or not _one_holder(names[number] | {name.strip() for name in entity["stated"]} - aside[number])):
            blocked.add(number)
    eligible = {row["raw"]: row for row in rows if row["raw"] not in blocked}
    accounts = {number: row["ledger"] for number, row in eligible.items() if row["unscoped"]}
    pairs = {(p, q): (row["ledger"], eligible[q]["ledger"])
             for p, row in eligible.items() for q in row["peers"] or ()
             if q in eligible and (p in accounts or q in accounts) and row["ledger"] != eligible[q]["ledger"]}
    # Both coordinates of a reciprocal pair are needed to compare movements
    # even when only one endpoint had an unscoped declaration.
    for (payer, payee), (left, right) in pairs.items():
        accounts[payer], accounts[payee] = left, right
    return pairs, accounts


def comparison_source(books, case_id):
    """SQL and parameters for candidate selection only; never write a node alias. Reads one case's
    effective flows (``db.case_flows``)."""
    from . import db
    flows = db.case_flows(case_id)
    if not books:
        return flows, []
    records = [(*numbers, *ledgers) for numbers, ledgers in books.items()]
    return """(select f.* replace(coalesce(b.payer,f.payer_account) as payer_account,
                                  coalesce(b.payee,f.payee_account) as payee_account)
               from """ + flows + """ f left join (
                   select unnest(?::varchar[]) p,unnest(?::varchar[]) q,
                          unnest(?::varchar[]) payer,unnest(?::varchar[]) payee
               ) b on b.p=f.raw_payer_account and b.q=f.raw_payee_account)""", list(map(list, zip(*records)))
