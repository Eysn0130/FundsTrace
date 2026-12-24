"""Moves inside one account: both ends of a record are the same account (2026-12-24).

A term deposit or a wealth product bought from the current part of an account
is written under the account's own number, or a card's, as its counterparty.
Such a record is one posting of that account's ledger. The effective
projection (``sql_projection``) counts it once, the way the ledger booked it,
with no counterparty; a record that states no way, and no balance proves one,
is neither income nor expense and keeps its account alone. ``own_transfer``
is "out", "in" or "unknown" on the moves inside the account; a record whose
counterparty cell bears the own number beside another party's name, or for
cash, a fee or interest by the bank's own columns, is counted the same but
keeps that reading.

``own_transfers`` holds the finding per record, read from the original and the
account keys (``ledger_key_flows``). Whatever changes a key or a source calls
``refresh``: account_keys.refresh, the user's card aliases (mirror_pairs), the
source index (analysis_snapshot.invalidate), the identity cells an upgrade
writes in place (upgrade_reread) and the opening of the library.
"""
from . import counterparty

# What one row's journal states: a typed posting's direction, or the flag of a fixed bank format.
_STATED = """coalesce(json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.direction'),
    json_extract_string(r.details_json,'$.resolved_direction'),
    case json_extract_string(r.details_json,'$.source_direction') when '进' then 'in' when '入' then 'in' when '出' then 'out' end)"""
# 交易类型 of the bank that names a move inside the account. It names the line only, never an amount or a way.
_INSIDE_TYPES = "定期|活期|理财|通知存款|大额存单|结构性存款|子账户|智能存款"


def refresh(connection, case_id=None):
    """Find the records of all cases, or of one; ``ledger_key_flows`` stands. True when they changed."""
    where, scope = (" and f.case_id=?", [case_id]) if case_id is not None else ("", [])
    of_case = " where case_id=?" if scope else ""
    connection.execute("create or replace temp table _own_before as select * from own_transfers" + of_case, scope)
    connection.execute("delete from own_transfers" + of_case, scope)
    # Two numbers of one account at the ends: the end that is the own number says the way.
    connection.execute("""create or replace temp table _own_moves as
        select f.case_id,f.id flow_id,f.payer_account account,case
            when f.raw_payer_account is distinct from f.raw_payee_account and f.raw_self_account=f.raw_payer_account then 'out'
            when f.raw_payer_account is distinct from f.raw_payee_account and f.raw_self_account=f.raw_payee_account then 'in' end direction
        from ledger_key_flows f where f.payer_account=f.payee_account and f.payer_account<>''""" + where, scope)
    # The own number of the row, or its card, in its counterparty cell: the import reading left it out (F80)
    # or an earlier one kept it as another account.
    connection.execute("""insert into _own_moves
        select distinct f.case_id,f.id,coalesce(nullif(f.self_account,''),nullif(f.payer_account,''),f.payee_account),
            case when coalesce(f.payer_account,'')='' then 'in' when coalesce(f.payee_account,'')='' then 'out'
                when f.raw_self_account=f.raw_payer_account then 'out' else 'in' end
        from import_identity_cells c join import_identity_cells o
          on o.case_id=c.case_id and o.source_id=c.source_id and o.record_no=c.record_no and o.side='self'
        join flow_sources s on s.case_id=c.case_id and s.source_id=c.source_id and s.source_row=c.record_no
        join ledger_key_flows f on f.case_id=s.case_id and f.id=s.flow_id
        where c.side='counter' and coalesce(c.account_value,c.card_value,c.joined_value) in (o.account_value,o.card_value,o.joined_value)
          and (coalesce(f.payer_account,'')<>'' or coalesce(f.payee_account,'')<>'')
          and (coalesce(f.payer_account,'')='' or coalesce(f.payee_account,'')='' or f.raw_self_account in (f.raw_payer_account,f.raw_payee_account))
          and not exists(select 1 from _own_moves m where m.case_id=f.case_id and m.flow_id=f.id)""" + where, scope)
    connection.execute(f"""create or replace temp table _own_ways as
        select m.case_id,m.flow_id,s.source_id,r.member_path,m.account,{_STATED} direction,
            coalesce(json_extract_string(r.details_json,'$.source_book_kind'),'')='liability' owed
        from _own_moves m join flow_sources s on s.case_id=m.case_id and s.flow_id=m.flow_id
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
        where m.direction is null""")
    if connection.execute("select 1 from _own_ways where direction is null and not owed limit 1").fetchone():
        connection.execute("insert into _own_ways " + _BY_BALANCE)
    if connection.execute("select 1 from _own_moves limit 1").fetchone():
        connection.execute(f"""insert into own_transfers(case_id,flow_id,direction,own)
            with ways as (
                select case_id,flow_id,case when count(distinct direction)=1 then min(direction) end direction
                from _own_ways group by case_id,flow_id
            ), moves as materialized (
                select m.case_id,m.flow_id,m.account,coalesce(m.direction,w.direction,'unknown') direction,f.summary,f.channel,
                    coalesce(f.payer_account,'')<>'' and coalesce(f.payee_account,'')<>'' two_ended,
                    trim(coalesce(case coalesce(m.direction,w.direction) when 'out' then f.payee_name when 'in' then f.payer_name end,'')) other_name
                from _own_moves m join flows f on f.case_id=m.case_id and f.id=m.flow_id
                left join ways w on w.case_id=m.case_id and w.flow_id=m.flow_id
            ), holders as materialized (
                -- The names the case's records and the main accounts give the account.
                select distinct f.case_id,n.account,trim(n.name) as name from ledger_key_flows f,
                    lateral (values (f.payer_account,f.payer_name),(f.payee_account,f.payee_name),(f.self_account,f.self_name)) n(account,name)
                where n.account in (select account from moves) and coalesce(trim(n.name),'')<>''
                  and f.payer_account is distinct from f.payee_account{where}
                union select f.case_id,f.account,trim(f.name) from main_accounts f where coalesce(trim(f.name),'')<>''{where}
            ), named as (
                -- Another party's name, or cash, a fee or interest, keeps the reading it has without a number.
                select m.*,m.direction='unknown' or {counterparty.sql_terminal_kind('m.summary', 'm.channel')}='other' and (
                    not {counterparty.sql_given('m.other_name', name=True)} or h.held
                    or h.held is null and regexp_matches(coalesce(m.channel,''),'{_INSIDE_TYPES}')) own
                from moves m left join (
                    select m.case_id,m.flow_id,bool_or(h.name=m.other_name) held
                    from moves m join holders h on h.case_id=m.case_id and h.account=m.account group by m.case_id,m.flow_id
                ) h on h.case_id=m.case_id and h.flow_id=m.flow_id
            ) select case_id,flow_id,direction,coalesce(own,false) from named where own or two_ended""", scope * 2)
    changed = connection.execute(f"""select 1 from (from _own_before except from own_transfers{of_case})
        union all select 1 from (from own_transfers{of_case} except from _own_before) limit 1""", scope * 2).fetchone() is not None
    for name in ("_own_before", "_own_ways", "_own_moves"):
        connection.execute("drop table " + name)
    return changed


# The balances of the original decide where nothing states the way, and only where a run of rows proves them:
# the account is a party of every record of its table; the table's clocks run one way, so the row before is
# known, and each step of the run moves to a later clock (rows of one clock have no order of their own, nor has a
# bare date within its day), the record being alone at its own; the run
# holds a payment of the account before the record that moves the balance the right way, so the balance it starts
# from is the account's; no known payment of the table moves it the other way (a debt). A row of the original
# that is not counted breaks the run where it stands.
_BY_BALANCE = """
    with book as (
        select a.*,r.record_no,f.id flow_id,f.trade_time,f.amount,f.balance,f.currency,f.payer_account payer,f.payee_account payee,
            lag(f.trade_time ignore nulls) over (partition by a.case_id,a.source_id,a.member_path,a.account order by r.record_no) above
        from (select distinct case_id,source_id,member_path,account from _own_ways where direction is null and not owed) a
        join import_records r on r.case_id=a.case_id and r.source_id=a.source_id and r.member_path=a.member_path
        left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        left join ledger_key_flows f on f.case_id=s.case_id and f.id=s.flow_id
    ), shape as (
        select case_id,source_id,member_path,account,case when bool_or(trade_time<above) then -1 else 1 end way
        from book group by all
        having bool_and(coalesce(payer=account,false) or coalesce(payee=account,false)) filter(where flow_id is not null)
           and coalesce(bool_or(trade_time>above),false)<>coalesce(bool_or(trade_time<above),false)
    ), moved as (
        select b.*,b.record_no*s.way seq,b.payer=b.payee inside,
            lead(b.record_no) over before is null or coalesce(lead(b.clock_from) over before>b.clock_to,false) alone,
            case when lag(b.currency) over before=b.currency and lag(b.clock_to) over before<b.clock_from and b.amount>0
                then b.balance-lag(b.balance) over before end delta,
            case when b.payee=b.account then b.amount else -b.amount end stated
        from (select *,trade_time clock_from,
                case when trade_time=date_trunc('day',trade_time) then trade_time+interval 1 day-interval 1 microsecond else trade_time end clock_to
              from book) b join shape s using(case_id,source_id,member_path,account)
        window before as (partition by b.case_id,b.source_id,b.member_path,b.account order by b.record_no*s.way)
    ), fitted as (
        select *,coalesce(case when inside then abs(delta)=amount else delta=stated end,false) fits,
            bool_or(not inside and delta=-stated) over (partition by case_id,source_id,member_path,account) reversed
        from moved
    ), runs as (
        select *,sum(case when fits then 0 else 1 end) over (partition by case_id,source_id,member_path,account order by seq) run
        from fitted
    ), proven as (
        select *,bool_or(fits and not inside) over (partition by case_id,source_id,member_path,account,run order by seq) paid from runs
    )
    select case_id,flow_id,source_id,member_path,account,case when delta>0 then 'in' else 'out' end,false
    from proven where inside and alone and fits and paid and not coalesce(reversed,false)"""


def sql_projection(inner):
    """The keyed flows ``inner``, each record found here read once."""
    return f"""select k.* exclude(_moved,_own) replace(
            case when k._moved in ('in','unknown') then '' else k.payer_account end as payer_account,
            case when k._moved in ('out','unknown') then '' else k.payee_account end as payee_account,
            case when k._moved='unknown' and coalesce(k.self_account,'')='' then k.payer_account
                 else k.self_account end as self_account),
            case when k._own then k._moved end own_transfer
        from ({inner}) k"""
