"""Source-local accounts that can meet for a two-ledger comparison (F78).

Only the mirror rules see these coordinates. The original endpoint IDs and
each book's own account remain the keys of the graph and the balance chain.
"""
import re

from . import account_keys, counterparty, db, table_import, table_mapping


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


def reciprocal_books(case_id):
    """{(written payer, written payee): (payer's own ledger, payee's own ledger)}.

    A directory may give one full account a different unscoped entity in
    each member. Restrict comparison to exact, reciprocal account columns,
    one own ledger and one name per number across the case. A card reading,
    contrary declaration or competing ledger leaves the source scopes intact.
    """
    if not db.q_raw("""select 1 from resolved_endpoints where case_id=? and state='unscoped'
                       and reason='explicit_account' limit 1""", [case_id]):
        return {}

    rows = db.q_raw("""with lines as (
        select f.id,f.payer_account,f.payee_account,f.self_account,
               f.raw_payer_account p,f.raw_payee_account q,f.raw_self_account own_number,
               f.payer_name,f.payee_name,f.self_name,f.payer_bank,f.payee_bank,
               f.resolution_policy is not null typed
        from effective_flows f where f.case_id=?
    ), candidates as (
        select p,q from lines where p<>q and own_number in (p,q)
        group by p,q having count(distinct own_number)=2 and bool_or(typed)
            and count(distinct (payer_account,payee_account))>1
            and bool_and(self_account=case when own_number=p then payer_account else payee_account end)
    ), numbers as (
        select p as raw from candidates union select q from candidates
    ), mentions as (
        select id,typed,p raw,payer_account node,trim(payer_name) stated,payer_bank bank,'payer' side from lines
        union all select id,typed,q,payee_account,trim(payee_name),payee_bank,'payee' from lines
        union all select id,typed,own_number,self_account,trim(self_name),null,'self' from lines
    ), plain as (
        select flow_id from flow_sources where case_id=?
        group by flow_id having bool_and(source_id in (select unnest(?::varchar[])))
    ), books as (
        select m.raw, min(m.node) filter(where m.side='self') ledger, min(m.stated) stated,
               min(nullif(trim(m.bank),'')) bank,bool_or(e.state='unscoped') unscoped
        from mentions m join numbers n on n.raw=m.raw
        left join resolved_endpoints e on e.case_id=? and e.flow_id=m.id and e.role=m.side
        left join plain on plain.flow_id=m.id
        group by m.raw
        having count(distinct m.node) filter(where m.side='self')=1
           and count(distinct m.stated)=1 and bool_and(coalesce(m.stated,'')<>'')
           and count(distinct nullif(trim(m.bank),''))<=1
           and bool_and(coalesce(case when m.typed then e.entity_id=m.node
                        and e.endpoint_account=m.raw and e.reason='explicit_account'
                        and e.state in ('unscoped','resolved') and e.card_state='missing'
                      else m.node=m.raw and plain.flow_id is not null end,false))
    )
    select c.p,c.q,a.ledger payer,b.ledger payee,a.stated payer_name,b.stated payee_name,
           a.bank payer_bank,b.bank payee_bank
    from candidates c join books a on a.raw=c.p join books b on b.raw=c.q
    where a.ledger<>b.ledger and (a.unscoped or b.unscoped)""", [case_id, case_id, _plain_accounts(case_id), case_id])
    if not rows:
        return {}

    # Declarations without transactions also count against uniqueness.
    names = {row[key]: row[side + "_name"] for row in rows for key, side in (("p", "payer"), ("q", "payee"))}
    blocked = set()
    for number, name in names.items():
        key = account_keys.spelling_key(number)
        if (not key or not counterparty.given(number) or not counterparty.given(name, name=True)
                or account_keys.partial_number(number) or re.fullmatch(r"[0-9]*[Xx]{2,}[0-9]*", key)):
            blocked.add(number)
    banks = {row[key]: row[side + "_bank"] for row in rows for key, side in (("p", "payer"), ("q", "payee"))
             if row[side + "_bank"]}
    for entity in db.q_raw("""select account_number,kind,bank,json_extract_string(details_json,'$.status') status,
            json_extract_string(details_json,'$.names[*]') stated from resolution_entities
            where case_id=? and account_number in (select unnest(?::varchar[]))""", [case_id, sorted(names)]):
        number, bank = entity["account_number"], entity["bank"]
        if (entity["kind"] != "account" or entity["status"] not in ("unscoped", "resolved")
                or any(name.strip() != names[number] for name in entity["stated"])
                or bank and banks.setdefault(number, bank) != bank):
            blocked.add(number)
    return {(row["p"], row["q"]): (row["payer"], row["payee"]) for row in rows
            if row["p"] not in blocked and row["q"] not in blocked}


def comparison_source(books):
    """SQL and parameters for candidate selection only; never write a node alias."""
    if not books:
        return "effective_flows", []
    records = [(*numbers, *ledgers) for numbers, ledgers in books.items()]
    return """(select f.* replace(coalesce(b.payer,f.payer_account) as payer_account,
                                  coalesce(b.payee,f.payee_account) as payee_account)
               from effective_flows f left join (
                   select unnest(?::varchar[]) p,unnest(?::varchar[]) q,
                          unnest(?::varchar[]) payer,unnest(?::varchar[]) payee
               ) b on b.p=f.raw_payer_account and b.q=f.raw_payee_account)""", list(map(list, zip(*records)))
