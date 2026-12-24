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
source index (analysis_snapshot.invalidate), the main accounts
(main_account_routes), the identity cells an upgrade writes in place
(upgrade_reread) and the opening of the library.
"""
from . import counterparty

# What one row's journal states: the way the import read it (table_import.OWN_ACCOUNT_DIRECTION_FIELD), a typed
# posting's direction, or the flag of a fixed bank format.
_STATED = """coalesce(case json_extract_string(r.details_json,'$.own_account_direction') when 'in' then 'in' when 'out' then 'out' end,
    json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.direction'),
    json_extract_string(r.details_json,'$.resolved_direction'),
    case json_extract_string(r.details_json,'$.source_direction') when '进' then 'in' when '入' then 'in' when '出' then 'out' end)"""
# 交易类型 of the bank that names a move inside the account. It names the line only, never an amount or a way.
_INSIDE_TYPES = "定期|活期|理财|通知存款|大额存单|结构性存款|子账户|智能存款"


# The import reading's own words where it left the own number out (table_import.OWN_ACCOUNT_COUNTERPARTY_BASIS).
_LEFT_OUT = '"counterparty_basis":"对手账号栏写的是本方账号或卡号，不作对手'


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
    # or an earlier one kept it as another account. A restored case has no identity cells: its records say it.
    connection.execute("""insert into _own_moves
        with said as (
            select c.case_id,c.source_id,c.record_no from import_identity_cells c join import_identity_cells o
              on o.case_id=c.case_id and o.source_id=c.source_id and o.record_no=c.record_no and o.side='self'
            where c.side='counter' and coalesce(c.account_value,c.card_value,c.joined_value) in (o.account_value,o.card_value,o.joined_value)
        ), bare as materialized (
            select case_id,source_id from import_sources anti join (select distinct case_id,source_id from import_identity_cells)
              using(case_id,source_id)
        ), told as (
            from said
            -- A bank table read by its own rules, whose record says so itself; its numbers may be read with their banks.
            union select f.case_id,f.source_id,f.record_no from import_records f
              where contains(f.details_json,'"own_account_direction"')""" + where + """
            union select r.case_id,r.source_id,r.record_no from bare join import_records r using(case_id,source_id)
              where contains(r.details_json,?)
            union select s.case_id,s.source_id,s.source_row from bare join flow_sources s using(case_id,source_id)
              join flows f on f.case_id=s.case_id and f.id=s.flow_id
              join flow_source_cards c on c.case_id=f.case_id and c.flow_id=f.id and c.own_account=f.self_account
              where c.own_card=case when f.payer_account=f.self_account then f.payee_account else f.payer_account end
        )
        select distinct f.case_id,f.id,coalesce(nullif(f.self_account,''),nullif(f.payer_account,''),f.payee_account),
            case when f.raw_payer_account=f.raw_payee_account then null
                when coalesce(f.payer_account,'')='' then 'in' when coalesce(f.payee_account,'')='' then 'out'
                when f.raw_self_account=f.raw_payer_account then 'out' else 'in' end
        from told c join flow_sources s on s.case_id=c.case_id and s.source_id=c.source_id and s.source_row=c.record_no
        join ledger_key_flows f on f.case_id=s.case_id and f.id=s.flow_id
        where (coalesce(f.payer_account,'')<>'' or coalesce(f.payee_account,'')<>'')
          and (coalesce(f.payer_account,'')='' or coalesce(f.payee_account,'')='' or f.raw_self_account in (f.raw_payer_account,f.raw_payee_account))
          and not exists(select 1 from _own_moves m where m.case_id=f.case_id and m.flow_id=f.id)""" + where, [*scope, _LEFT_OUT, *scope])
    # Another card the account table (账户资料表) gives this account, one account of one bank, alone: the account's
    # own, though the two ends are not read as one party, where the row names the holder every such table names. An
    # end already read as some other account (an answer, another bank's account of the number), a bank written on the
    # row that is not the registered one, a card any other source gives to someone else or one with a ledger of its
    # own stays as it is.
    if connection.execute("select 1 from resolution_entities f where f.kind='account' and f.bank<>''" + where + " limit 1", scope).fetchone():
        connection.execute("""insert into _own_moves
            with entities as materialized (
                select f.case_id,f.entity_id,f.kind,f.account_number number,coalesce(f.bank,'') bank,f.details_json
                from resolution_entities f where true""" + where + """
            ), registered as (
                select case_id,card,min(entity_id) entity,min(number) number,min(bank) bank from (
                    select case_id,entity_id,number,bank,unnest(json_extract_string(details_json,'$.reliable_cards[*]')) card
                    from entities where kind='account' and bank<>'' and number<>'')
                group by case_id,card having count(distinct entity_id)=1
            ), alone as (
                select case_id,number from entities where kind='account' and bank<>'' group by all having count(*)=1
            ), said as (
                select distinct case_id,number,regexp_replace(card,'[^0-9A-Za-z]','','g') card from (
                    select case_id,number,unnest(list_prepend(number,json_extract_string(details_json,'$.cards[*]'))) card
                    from entities where kind in ('account','subaccount')
                    union all select f.case_id,f.counter_account,f.counter_card from flow_counter_cards f where true""" + where + """)
            ), named as (
                select case_id,card,min(name) as name from (
                    select case_id,trim(said->>'$.name') as name,unnest([regexp_replace(coalesce(said->>'$.card',''),'[^0-9A-Za-z]','','g'),
                        regexp_replace(coalesce(said->>'$.account',''),'[^0-9A-Za-z]','','g')]) card
                    from (select f.case_id,json_extract_string(f.details_json,'$.resolution_evidence')::json said from import_records f
                          join evidence_sources b on b.case_id=f.case_id and b.source_id=f.source_id and b.active
                          where f.disposition='auxiliary' and contains(f.details_json,'"resolution_evidence"')""" + where + """)
                    where said->>'$.role'='account' and coalesce(trim(said->>'$.name'),'')<>'')
                group by case_id,card having count(distinct name)=1
            ), cards as (
                select c.*,n.name from registered c join named n on n.case_id=c.case_id and n.card=c.card
                where not exists(select 1 from said x where x.case_id=c.case_id and x.card=c.card and x.number<>c.number)
                  and not exists(select 1 from card_account_conflicts x where x.case_id=c.case_id and x.card=c.card)
                  and not exists(select 1 from card_account_bindings b where b.case_id=c.case_id and b.card=c.card and b.account<>c.number)
            ), keyed as materialized (
                select f.case_id,f.id,f.self_account,f.payer_account,f.payee_account,f.raw_self_account own,
                    f.raw_payer_account,f.raw_payee_account,trim(coalesce(f.payer_bank,'')) payer_bank,trim(coalesce(f.payee_bank,'')) payee_bank,
                    trim(coalesce(f.payer_name,'')) payer_name,trim(coalesce(f.payee_name,'')) payee_name
                from ledger_key_flows f where true""" + where + """
            ), kept as materialized (
                select distinct case_id,self_account account,regexp_replace(own,'[\\s-]','','g') number from keyed
            ), ends as (
                select case_id,id,own,self_account own_key,'out' way,raw_payee_account other,payee_account other_key,
                    payer_bank own_bank,payee_bank other_bank,payee_name other_name
                    from keyed where own=raw_payer_account and own<>raw_payee_account
                union all select case_id,id,own,self_account,'in',raw_payer_account,payer_account,payee_bank,payer_bank,payer_name
                    from keyed where own=raw_payee_account and own<>raw_payer_account
            )
            select e.case_id,e.id,e.own_key,e.way from ends e join cards c on c.case_id=e.case_id and c.card=e.other
                left join cards o on o.case_id=e.case_id and o.card=e.own
                left join entities own on own.case_id=e.case_id and own.entity_id=e.own_key
                left join entities far on far.case_id=e.case_id and far.entity_id=e.other_key
            where e.other_name=c.name and (e.own_bank='' or contains(e.own_bank,c.bank) or contains(c.bank,e.own_bank))
              and (e.other_bank='' or contains(e.other_bank,c.bank) or contains(c.bank,e.other_bank))
              and (e.other_key in (e.other,c.entity) or far.kind='identifier' and far.number=e.other)
              and (e.own_key=c.entity or (e.own=c.number or o.entity=c.entity)
                and (e.own_key in (e.own,c.number) or own.bank='' and own.number in (e.own,c.number))
                and exists(select 1 from alone a where a.case_id=e.case_id and a.number=c.number))
              and not exists(select 1 from kept k where k.case_id=e.case_id and (k.account in (e.other_key,e.other) or k.number=e.other))
              and not exists(select 1 from _own_moves m where m.case_id=e.case_id and m.flow_id=e.id)""", scope * 4)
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
                    trim(coalesce(case coalesce(m.direction,w.direction) when 'out' then f.payee_name when 'in' then f.payer_name end,'')) other_name
                from _own_moves m join flows f on f.case_id=m.case_id and f.id=m.flow_id
                left join ways w on w.case_id=m.case_id and w.flow_id=m.flow_id
            ), declared as materialized (
                select case_id,coalesce(nullif(said->>'$.account',''),said->>'$.card') number,said->>'$.bank' bank,trim(said->>'$.name') as name
                from (select f.case_id,json_extract_string(f.details_json,'$.resolution_evidence')::json said from import_records f
                      join evidence_sources b on b.case_id=f.case_id and b.source_id=f.source_id and b.active
                      where f.disposition='auxiliary' and contains(f.details_json,'"resolution_evidence"'){where})
                where said->>'$.role'='account' and coalesce(trim(said->>'$.name'),'')<>''
            ), holders as materialized (
                -- The names the case's records and the main accounts give the account.
                select distinct f.case_id,n.account,trim(n.name) as name from ledger_key_flows f,
                    lateral (values (f.payer_account,f.payer_name),(f.payee_account,f.payee_name),(f.self_account,f.self_name)) n(account,name)
                where n.account in (select account from moves) and coalesce(trim(n.name),'')<>''
                  and f.payer_account is distinct from f.payee_account{where}
                union select f.case_id,f.account,trim(f.name) from effective_main_accounts f where coalesce(trim(f.name),'')<>''{where}
                -- The account table of the case (账户资料表), where the fixed bank format names the holder: the entry
                -- of the account's own bank, or the one name every entry of the number that states no other bank gives.
                union select case_id,account,case when bool_or(same) then min(name) filter(where same) else min(name) end
                from (select m.case_id,m.account,d.name,coalesce(d.bank=nullif(e.bank,''),false) same
                      from (select distinct case_id,account from moves) m
                      left join resolution_entities e on e.case_id=m.case_id and e.entity_id=m.account
                      join declared d on d.case_id=m.case_id and d.number=coalesce(e.account_number,m.account)
                        and (coalesce(e.bank,'')='' or coalesce(d.bank,'')='' or d.bank=e.bank))
                group by case_id,account having case when bool_or(same) then count(distinct name) filter(where same)
                    else count(distinct name) end=1
            ), named as (
                -- Another party's name, or cash, a fee or interest, keeps the reading it has without a number.
                select m.*,m.direction='unknown' or {counterparty.sql_terminal_kind('m.summary', 'm.channel')}='other' and (
                    not {counterparty.sql_given('m.other_name', name=True)} or h.held
                    or h.held is null and regexp_matches(coalesce(m.channel,''),'{_INSIDE_TYPES}')) own
                from moves m left join (
                    select m.case_id,m.flow_id,bool_or(h.name=m.other_name) held
                    from moves m join holders h on h.case_id=m.case_id and h.account=m.account group by m.case_id,m.flow_id
                ) h on h.case_id=m.case_id and h.flow_id=m.flow_id
            ) select case_id,flow_id,direction,coalesce(own,false) from named""", scope * 3)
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
            case when k._moved='unknown' and k.payer_account=k.payee_account then k.payer_account else k.self_account end as self_account),
            case when k._own then k._moved end own_transfer
        from ({inner}) k"""
