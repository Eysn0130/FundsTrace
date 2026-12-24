"""Moves inside one account: both ends of a record are the same account (2026-12-24).

A term deposit or a wealth product bought from the current part of an account
is written under the account's own number, or a card's, as its counterparty.
Such a record is one posting of that account's ledger. The effective
projection (``sql_projection``) counts it once, the way the ledger booked it,
with no counterparty; a record that states no way, and no balance proves one,
is neither income nor expense and keeps its account alone. Both carry
``own_transfer``: "out", "in" or "unknown". Whether two numbers are one account
is read from the projection's own keys, so a later identity decision applies.

``own_transfers`` keeps, for the records whose own ends do not say it, what
their original states: the flag of a fixed bank format, the direction of a
typed posting, else the balances of the rows beside them in the original. It
derives from the import journal alone and is rebuilt with the account keys (account_keys.refresh).
"""

# What one row's journal states: a typed posting's direction, or the flag of a fixed bank format.
_STATED = """coalesce(json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.direction'),
    json_extract_string(r.details_json,'$.resolved_direction'),
    case json_extract_string(r.details_json,'$.source_direction') when '进' then 'in' when '入' then 'in' when '出' then 'out' end)"""


def refresh(connection, case_id=None):
    """Record the moves of all cases, or of one; ``ledger_key_flows`` stands."""
    where, scope = (" and f.case_id=?", [case_id]) if case_id is not None else ("", [])
    connection.execute("delete from own_transfers" + (" where case_id=?" if scope else ""), scope)
    connection.execute("create or replace temp table _own_moves as select f.case_id,f.id flow_id from flows f"
                       " where coalesce(f.payer_account,'')<>'' and trim(f.payer_account)=trim(f.payee_account)" + where, scope)
    if connection.execute("select 1 from flows f where coalesce(f.self_account,'')=''" + where + " limit 1", scope).fetchone():
        # A two-ended record between two numbers of one account.
        connection.execute("""insert into _own_moves select f.case_id,f.id from ledger_key_flows f
            where coalesce(f.raw_self_account,'')='' and coalesce(f.payer_account,'')<>'' and f.payer_account=f.payee_account
              and trim(f.raw_payer_account)<>trim(f.raw_payee_account)""" + where, scope)
    if connection.execute("select 1 from _own_moves limit 1").fetchone():
        connection.execute(f"""insert into own_transfers(case_id,flow_id,direction)
            with stated as (
                select m.case_id,m.flow_id,s.source_id,s.source_row,{_STATED} direction,
                    coalesce(json_extract_string(r.details_json,'$.source_book_kind'),'')='liability' owed
                from _own_moves m join flow_sources s on s.case_id=m.case_id and s.flow_id=m.flow_id
                join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            ), beside as (
                -- The record before it in time is the row above or below it.
                select t.case_id,t.flow_id,case when b.balance+f.amount=f.balance then 'in' else 'out' end direction
                from stated t join flows f on f.case_id=t.case_id and f.id=t.flow_id
                join flow_sources n on n.case_id=t.case_id and n.source_id=t.source_id and n.source_row in (t.source_row-1,t.source_row+1)
                join flows b on b.case_id=n.case_id and b.id=n.flow_id
                where t.direction is null and not t.owed and f.amount>0 and b.currency=f.currency and b.trade_time<=f.trade_time
                  and (b.balance+f.amount=f.balance or b.balance-f.amount=f.balance)
                  and (f.payer_account in (b.payer_account,b.payee_account) or f.payee_account in (b.payer_account,b.payee_account))
            ), found as (
                select case_id,flow_id,min(direction) direction,count(distinct direction) ways from (
                    select case_id,flow_id,direction from stated union all select case_id,flow_id,direction from beside)
                group by case_id,flow_id
            ) select case_id,flow_id,case when ways=1 then direction end from found
            on conflict(case_id,flow_id) do nothing""")
    connection.execute("drop table _own_moves")
    # A number of the own account in the counterparty cell, which the import reading already left out (F80).
    connection.execute("""insert into own_transfers(case_id,flow_id,direction)
        select distinct f.case_id,f.id,case when coalesce(f.payer_account,'')='' then 'in' else 'out' end
        from import_identity_cells c join import_identity_cells o
          on o.case_id=c.case_id and o.source_id=c.source_id and o.record_no=c.record_no and o.side='self'
        join flow_sources s on s.case_id=c.case_id and s.source_id=c.source_id and s.source_row=c.record_no
        join flows f on f.case_id=s.case_id and f.id=s.flow_id
        where c.side='counter' and (coalesce(f.payer_account,'')='')<>(coalesce(f.payee_account,'')='')
          and coalesce(c.account_value,c.card_value,c.joined_value) in (o.account_value,o.card_value,o.joined_value)"""
        + where + " on conflict(case_id,flow_id) do nothing", scope)


_ONE = "coalesce(k.payer_account,'')<>'' and k.payer_account=k.payee_account"


def sql_projection(inner):
    """The keyed flows ``inner`` (payer_account, payee_account, self_account and their raw_*), each move inside one
    account read once."""
    return f"""select k.* exclude(_moved,_way) replace(
            case when k._way in ('in','unknown') then '' else k.payer_account end as payer_account,
            case when k._way in ('out','unknown') then '' else k.payee_account end as payee_account,
            case when k._way='unknown' and coalesce(k.self_account,'')='' then k.payer_account
                 else k.self_account end as self_account),
            coalesce(k._way,case when k._moved is not null and (coalesce(k.payer_account,'')='')<>(coalesce(k.payee_account,'')='')
                then k._moved end) own_transfer
        from (select k.*,case when {_ONE} then case
                when k.raw_payer_account is distinct from k.raw_payee_account and k.raw_self_account=k.raw_payer_account then 'out'
                when k.raw_payer_account is distinct from k.raw_payee_account and k.raw_self_account=k.raw_payee_account then 'in'
                else coalesce(k._moved,'unknown') end end _way
            from ({inner}) k) k"""
