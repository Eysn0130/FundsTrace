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
source index (analysis_snapshot.invalidate), the records judged one payment
(same_side_pairs.rebuild), the main accounts' names (main_account_routes) and the
identity cells an upgrade writes in place (upgrade_reread), and the opening of the
library. A case whose stored rows are those its finding was made from keeps it: a large
case's journals take about a minute to read again.
"""
from collections import defaultdict

from . import counterparty, counterparty_copies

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


def _whole(cell):
    """Whether a cell holds a number written whole, with whatever suffix its bank gives it: a blank, a placeholder, a
    masked number or one cut to scientific notation is none that two cells share, though both are written alike."""
    return (f"({counterparty.sql_given(cell)} and regexp_matches({cell},'[0-9]')"
            f" and not regexp_matches({cell},'[*＊×●•…]|[xX]{{2,}}|\\.{{2,}}')"
            f" and not regexp_full_match(regexp_replace({cell},'[\\s-]','','g'),'[0-9]+([xXyY]+[0-9]+|[yY]{{2,}})')"
            f" and not regexp_full_match(trim({cell}),'[0-9](\\.[0-9]+)?[eE]\\+?[0-9]+'))")


def _program():
    from . import source_ledger
    return source_ledger._program()


# What a finding is made from, per case, but for the text of import_records.details_json: a record's details are
# written once with its key (source_ledger._index_facts). The keys an account goes by are read through the view.
_INPUTS = (("bindings", "card_account_bindings", "card,account"),
           ("conflicts", "card_account_conflicts", "card,accounts"),
           ("cards", "flow_source_cards", "flow_id,own_account,own_card"),
           ("cells", "import_identity_cells", "source_id,record_no,side,account_value,card_value,joined_value"),
           ("entities", "resolution_entities", "entity_id,kind,account_number,bank,details_json"),
           ("evidence", "evidence_sources", "source_id,active"),
           ("flows", "ledger_key_flows", """id,payer_account,payee_account,self_account,raw_payer_account,raw_payee_account,
               raw_self_account,payer_name,payee_name,self_name,summary,channel,trade_time,amount,balance,currency,payer_bank,payee_bank"""),
           ("folds", "same_side_folds", "flow_id,kept_id"),
           ("links", "flow_sources", "source_id,source_row,flow_id"),
           ("mains", "effective_main_accounts", "account,name"),
           ("parties", "counterparty_copies", "flow_id,side,name,held"),
           ("records", "import_records", "source_id,record_no,member_path,disposition"),
           ("sources", "import_sources", "source_id,parser_version"))
_OUTPUTS = (("own", "own_transfers", "flow_id,direction,own"),)


def _facts(connection, parts, case_id):
    """{case: row counts and order-free hash sums, by table}."""
    scope, parameters = ("where case_id=?", [case_id]) if case_id is not None else ("", [])
    facts = defaultdict(list)
    for name, table, values in parts:
        for case, count, digest in connection.execute(f"""select case_id,count(*),sum(hash({values})::hugeint)
                from {table} {scope} group by case_id""", parameters).fetchall():
            facts[case].append(f"{name} {count} {digest}")
    return {case: ";".join(texts) for case, texts in facts.items()}


def refresh(connection, case_id=None):
    """Bring the finding of all cases, or of one, up to date; ``ledger_key_flows`` stands. True when it changed."""
    program = _program()
    inputs, outputs = _facts(connection, _INPUTS, case_id), _facts(connection, _OUTPUTS, case_id)
    marks = {case: mark for case, *mark in connection.execute("select case_id,program,inputs,outputs from own_transfer_marks"
             + (" where case_id=?" if case_id is not None else ""), [case_id] if case_id is not None else []).fetchall()}
    cases = sorted(inputs.keys() | outputs.keys() | marks.keys())
    stale = [case for case in cases if program is None
             or marks.get(case) != [program, inputs.get(case, ""), outputs.get(case, "")]]
    # One pass over the library: a case found alone costs a good part of it.
    together = case_id is None and (len(stale) > 2 or len(stale) == len(cases))
    changed = [_find(connection, case) for case in (([None] if together else stale) if stale else ())]
    outputs = _facts(connection, _OUTPUTS, case_id) if any(changed) else outputs
    for case in stale:
        connection.execute("delete from own_transfer_marks where case_id=?", [case])
        if program is not None and case in inputs:
            connection.execute("insert into own_transfer_marks(case_id,program,inputs,outputs) values (?,?,?,?)",
                               [case, program, inputs[case], outputs.get(case, "")])
    return any(changed)


def _find(connection, case_id=None):
    """Find the records of all cases, or of one, from their stored rows. True when they changed.

    What it reads is listed in ``_INPUTS``: a table or a column added here goes there too."""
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
    # or an earlier one kept it as another account. Its records say the first, however the number is spelled; the cells
    # the second, where the first that names anything is a whole number. Files of an earlier package have no cells.
    # The accounts of a case are read (ledger_key_flows) with no more than a small table beside them, once a statement:
    # the view itself takes a third of the budget of an opening with 1.5 million records.
    counter = "coalesce(" + ",".join(f"case when {counterparty.sql_given('c.' + cell)} then c.{cell} end"
                                      for cell in ("account_value", "card_value", "joined_value")) + ")"
    connection.execute(f"""create or replace temp table _own_told as
        with said as (
            select c.case_id,c.source_id,c.record_no from import_identity_cells c join import_identity_cells o
              on o.case_id=c.case_id and o.source_id=c.source_id and o.record_no=c.record_no and o.side='self'
            where c.side='counter' and {_whole(counter)} and {counter} in (o.account_value,o.card_value,o.joined_value)
        ), bare as materialized (
            select case_id,source_id from import_sources anti join (select distinct case_id,source_id from import_identity_cells)
              using(case_id,source_id)
        ), told as (
            from said
            -- A bank table read by its own rules, whose record says so itself; its numbers may be read with their banks.
            union select f.case_id,f.source_id,f.record_no from import_records f
              where (contains(f.details_json,'"own_account_direction"') or contains(f.details_json,?)){where}
            union select s.case_id,s.source_id,s.source_row from bare join flow_sources s using(case_id,source_id)
              join flows f on f.case_id=s.case_id and f.id=s.flow_id
              join flow_source_cards c on c.case_id=f.case_id and c.flow_id=f.id and c.own_account=f.self_account
              where {_whole('c.own_card')} and c.own_card=case when f.payer_account=f.self_account then f.payee_account else f.payer_account end
        ) select distinct s.case_id,s.flow_id from flow_sources s
          join told c on c.case_id=s.case_id and c.source_id=s.source_id and c.record_no=s.source_row
          where not exists(select 1 from _own_moves m where m.case_id=s.case_id and m.flow_id=s.flow_id)""", [_LEFT_OUT, *scope])
    connection.execute("""insert into _own_moves
        select f.case_id,f.id,coalesce(nullif(f.self_account,''),nullif(f.payer_account,''),f.payee_account),
            case when f.raw_payer_account=f.raw_payee_account then null
                when coalesce(f.payer_account,'')='' then 'in' when coalesce(f.payee_account,'')='' then 'out'
                when f.raw_self_account=f.raw_payer_account then 'out' else 'in' end
        from ledger_key_flows f join _own_told s on s.case_id=f.case_id and s.flow_id=f.id
        where (coalesce(f.payer_account,'')<>'' or coalesce(f.payee_account,'')<>'')
          and (coalesce(f.payer_account,'')='' or coalesce(f.payee_account,'')='' or f.raw_self_account in (f.raw_payer_account,f.raw_payee_account))""" + where, scope)
    _other_cards(connection, where, scope)
    # The records whose way the ends do not say, before their journals: a journal is a few KB a record, so only the
    # few are held (the right side of the join, which an import builds as written) and the case's own stream past.
    connection.execute("""create or replace temp table _own_open as
        select s.case_id,s.source_id,s.source_row record_no,m.flow_id,m.account from flow_sources s
        join (select * from _own_moves where direction is null) m on m.case_id=s.case_id and m.flow_id=s.flow_id""")
    connection.execute(f"""create or replace temp table _own_ways as
        select o.case_id,o.flow_id,o.source_id,r.member_path,o.account,{_STATED} direction,
            coalesce(json_extract_string(r.details_json,'$.source_book_kind'),'')='liability' owed
        from import_records r join _own_open o on o.case_id=r.case_id and o.source_id=r.source_id and o.record_no=r.record_no""")
    if connection.execute("select 1 from _own_ways where direction is null and not owed limit 1").fetchone():
        _by_balance(connection)
    if connection.execute("select 1 from _own_moves limit 1").fetchone():
        # The names of each record, the way it is settled to have gone.
        far = "trim(coalesce(case m.direction when 'out' then f.payee_name when 'in' then f.payer_name end,''))"
        connection.execute(f"""create or replace temp table _own_settled as
            with ways as (
                select case_id,flow_id,case when count(distinct direction)=1 then min(direction) end direction
                from _own_ways group by case_id,flow_id
            ), stated as materialized (
                select m.case_id,m.flow_id,m.account,coalesce(m.direction,w.direction) direction
                from _own_moves m left join ways w on w.case_id=m.case_id and w.flow_id=m.flow_id
            ), judged as (
                -- Records judged one payment move one way: the one way any of them states, and none where two differ.
                select s.case_id,s.flow_id,k.direction,k.ways from same_side_folds s join (
                    select j.case_id,j.kept_id,min(m.direction) direction,count(distinct m.direction) ways
                    from same_side_folds j join stated m on m.case_id=j.case_id and m.flow_id=j.flow_id
                    group by j.case_id,j.kept_id) k on k.case_id=s.case_id and k.kept_id=s.kept_id
            ), settled as (
                select m.case_id,m.flow_id,m.account,case coalesce(j.ways,0) when 0 then m.direction when 1 then j.direction end direction
                from stated m left join judged j on j.case_id=m.case_id and j.flow_id=m.flow_id
            ) select * exclude(names),unnest(names) other_name from (
                select m.case_id,m.flow_id,m.account,coalesce(m.direction,'unknown') direction,f.summary,f.channel,
                    -- An equal move of the account the other way at that moment of the day, whose cell bears the same name,
                    -- and no third under its own number then, of this account or another. The name its own row was booked
                    -- with: one that only a copy writes is no proof (counterparty_copies).
                    count(distinct coalesce(j.kept_id,m.flow_id)) over twin=2 and count(distinct m.direction) over twin=2
                        and count(distinct m.account) over twin=1 and count(distinct {far}) over twin=1
                        and f.trade_time::time<>time '00:00:00' twinned,
                    -- Prints that disagree: one that states the move inside is enough, unless another writes a
                    -- number that is not the own one.
                    case when n.held is not null then list_distinct(list_transform(from_json(n.held,'[["VARCHAR"]]'),lambda x: trim(x[2])))
                        when n.side is not null then [trim(n.name)] else [{far}] end "names",
                    coalesce(len(list_filter(from_json(n.held,'[["VARCHAR"]]'),lambda x: x[1]<>''
                        and {counterparty_copies.number_sql('x[1]')}<>{counterparty_copies.number_sql('f.self_account')}))>0,false) parties_open
                from flows f join settled m on m.case_id=f.case_id and m.flow_id=f.id
                left join same_side_folds j on j.case_id=m.case_id and j.flow_id=m.flow_id
                left join counterparty_copies n on n.case_id=m.case_id and n.flow_id=m.flow_id
                    and n.side=case m.direction when 'out' then 'payee' when 'in' then 'payer' end
                window twin as (partition by m.case_id,f.amount,f.currency,f.trade_time))""")
        # The names the case's records give each of these accounts: that there are any, and those a record above bears.
        connection.execute(f"""create or replace temp table _own_holders as
            select distinct n.case_id,n.said.account account,m.other_name as name from (
                select f.case_id,unnest([{{'account':f.payer_account,'name':f.payer_name}},{{'account':f.payee_account,'name':f.payee_name}},
                    {{'account':f.self_account,'name':f.self_name}}]) said
                from ledger_key_flows f where f.payer_account is distinct from f.payee_account{where}) n
            join (select distinct account from _own_settled) a on a.account=n.said.account
            left join (select distinct case_id,account,other_name from _own_settled) m
              on m.case_id=n.case_id and m.account=n.said.account and m.other_name=trim(n.said.name)
            where coalesce(trim(n.said.name),'')<>''""", scope)
        connection.execute(f"""insert into own_transfers(case_id,flow_id,direction,own)
            with declared as materialized (
                select case_id,coalesce(nullif(said->>'$.account',''),said->>'$.card') number,said->>'$.bank' bank,trim(said->>'$.name') as name
                from (select f.case_id,json_extract_string(f.details_json,'$.resolution_evidence')::json said from import_records f
                      join evidence_sources b on b.case_id=f.case_id and b.source_id=f.source_id and b.active
                      where f.disposition='auxiliary' and contains(f.details_json,'"resolution_evidence"'){where})
                where said->>'$.role'='account' and coalesce(trim(said->>'$.name'),'')<>''
            ), holders as materialized (
                -- The names the case's records and the main accounts give the account.
                from _own_holders
                union select f.case_id,f.account,trim(f.name) from effective_main_accounts f where coalesce(trim(f.name),'')<>''{where}
                -- The account table of the case (账户资料表), where the fixed bank format names the holder: the entry
                -- of the account's own bank, or the one name every entry of the number that states no other bank gives.
                union select case_id,account,case when bool_or(same) then min(name) filter(where same) else min(name) end
                from (select m.case_id,m.account,d.name,coalesce(d.bank=nullif(e.bank,''),false) same
                      from (select distinct case_id,account from _own_settled) m
                      left join resolution_entities e on e.case_id=m.case_id and e.entity_id=m.account
                      join declared d on d.case_id=m.case_id and d.number=coalesce(e.account_number,m.account)
                        and (coalesce(e.bank,'')='' or coalesce(d.bank,'')='' or d.bank=e.bank))
                group by case_id,account having case when bool_or(same) then count(distinct name) filter(where same)
                    else count(distinct name) end=1
            ), named as (
                -- Another party's name, or cash, a fee or interest, keeps the reading it has without a number.
                select m.* exclude(held,twinned,parties_open),m.direction='unknown' or {counterparty.sql_terminal_kind('m.summary', 'm.channel')}='other' and not m.parties_open and (
                    not {counterparty.sql_given('m.other_name', name=True)} or m.held
                    -- One out and one in at once under the account's own number, where nobody is known as its holder.
                    or m.held is null and m.twinned
                    or m.held is null and regexp_matches(coalesce(m.channel,''),'{_INSIDE_TYPES}')) own
                from (
                    -- One lookup by the name itself: an account may bear thousands of names, and have as many moves.
                    select m.*,case when k.account is not null then h.name is not null end held from _own_settled m
                    left join (select distinct case_id,account from holders) k on k.case_id=m.case_id and k.account=m.account
                    left join holders h on h.case_id=m.case_id and h.account=m.account and h.name=m.other_name
                ) m
            ) select case_id,flow_id,direction,bool_or(coalesce(own,false)) from named group by all""", scope * 2)
        for name in ("_own_settled", "_own_holders"):
            connection.execute("drop table " + name)
    changed = connection.execute(f"""select 1 from (from _own_before except from own_transfers{of_case})
        union all select 1 from (from own_transfers{of_case} except from _own_before) limit 1""", scope * 2).fetchone() is not None
    for name in ("_own_before", "_own_ways", "_own_open", "_own_told", "_own_moves"):
        connection.execute("drop table " + name)
    return changed


def _other_cards(connection, where, scope):
    """Another card the account table (账户资料表) gives this account, one account of one bank, alone: the account's own.

    So it is though the two ends are not read as one party, where the row names the holder every such table names. An
    end already read as some other account (an answer, another bank's account of the number), a bank written on the
    row that is not the registered one, an own name that is not the holder's, a card any other source or row gives to
    someone else, a number not written whole or one with a ledger of its own stays as it is.
    """
    if not connection.execute("select 1 from resolution_entities f where f.kind='account' and f.bank<>''" + where + " limit 1", scope).fetchone():
        return
    connection.execute("""create or replace temp table _own_cards as
        with registered as (
            select case_id,card,min(entity_id) entity,min(number) number,min(bank) bank from (
                select f.case_id,f.entity_id,f.account_number number,f.bank,unnest(json_extract_string(f.details_json,'$.reliable_cards[*]')) card
                from resolution_entities f where f.kind='account' and f.bank<>'' and f.account_number<>''""" + where + """)
            where regexp_full_match(regexp_replace(card,'[\\s-]','','g'),'[0-9]{8,}')  -- written whole: no mask, tail or exponent
            group by case_id,card having count(distinct entity_id)=1
        ), names as (
            select distinct case_id,card,name from (
                select case_id,trim(said->>'$.name') as name,unnest([regexp_replace(coalesce(said->>'$.card',''),'[^0-9A-Za-z]','','g'),
                    regexp_replace(coalesce(said->>'$.account',''),'[^0-9A-Za-z]','','g')]) card
                from (select f.case_id,json_extract_string(f.details_json,'$.resolution_evidence')::json said from import_records f
                      join evidence_sources b on b.case_id=f.case_id and b.source_id=f.source_id and b.active
                      where f.disposition='auxiliary' and contains(f.details_json,'"resolution_evidence"')""" + where + """)
                where said->>'$.role'='account' and coalesce(trim(said->>'$.name'),'')<>'')
        ), named as (
            select case_id,card,min(name) as name from names group by case_id,card having count(*)=1
        ) select c.*,n.name from registered c join named n on n.case_id=c.case_id and n.card=c.card
          -- No table gives the account itself another holder.
          where not exists(select 1 from names a where a.case_id=c.case_id and a.card=regexp_replace(c.number,'[^0-9A-Za-z]','','g')
            and a.name<>n.name)""", scope * 2)
    # The few cards stand on the right of each join, so what the case says of all its numbers is only passed over.
    for said in ("""select f.case_id,unnest(list_prepend(f.account_number,json_extract_string(f.details_json,'$.cards[*]'))) card,f.account_number number
                    from resolution_entities f where f.kind in ('account','subaccount')""",
                 "select f.case_id,f.counter_card card,f.counter_account number from flow_counter_cards f where true",
                 "select f.case_id,f.card,f.account number from card_account_bindings f where true",
                 "select f.case_id,f.card,null number from card_account_conflicts f where true"):
        connection.execute(f"""delete from _own_cards where (case_id,card) in (select c.case_id,c.card from ({said}{where}) x
            join _own_cards c on c.case_id=x.case_id and c.card=regexp_replace(x.card,'[^0-9A-Za-z]','','g')
              and (x.number is null or x.number<>c.number))""", scope)
    if connection.execute("select 1 from _own_cards limit 1").fetchone():
        # The rows that put such a card, with its holder's name, against their own number.
        connection.execute("""create or replace temp table _own_ends as
            select e.*,c.entity,c.number,c.bank from (
                select case_id,id,own,own_key,way,if(way='out',payee,payer) other,if(way='out',payee_key,payer_key) other_key,
                    trim(coalesce(if(way='out',payer_bank,payee_bank),'')) own_bank,trim(coalesce(if(way='out',payee_bank,payer_bank),'')) other_bank,
                    trim(coalesce(if(way='out',payee_name,payer_name),'')) other_name,trim(coalesce(if(way='out',payer_name,payee_name),'')) own_label,
                    trim(coalesce(self_name,'')) own_name
                from (select f.case_id,f.id,f.raw_self_account own,f.self_account own_key,f.raw_payer_account payer,f.raw_payee_account payee,
                        f.payer_account payer_key,f.payee_account payee_key,f.payer_bank,f.payee_bank,f.payer_name,f.payee_name,f.self_name,
                        if(f.raw_self_account=f.raw_payer_account,'out','in') way
                      from ledger_key_flows f where f.raw_payer_account<>f.raw_payee_account
                        and f.raw_self_account in (f.raw_payer_account,f.raw_payee_account)""" + where + """)
            ) e join _own_cards c on c.case_id=e.case_id and c.card=e.other and c.name=e.other_name""", scope)
        # What speaks against a card: an account that keeps its number, or another name a row gives it.
        connection.execute("""create or replace temp table _own_heard as
            select distinct f.case_id,f.said.number number,f.said.kind kind from (
                select f.case_id,unnest([{'kind':'key','number':f.self_account,'name':''},
                    {'kind':'kept','number':regexp_replace(f.raw_self_account,'[^0-9A-Za-z]','','g'),'name':''},
                    {'kind':'named','number':regexp_replace(f.raw_payer_account,'[^0-9A-Za-z]','','g'),'name':trim(coalesce(f.payer_name,''))},
                    {'kind':'named','number':regexp_replace(f.raw_payee_account,'[^0-9A-Za-z]','','g'),'name':trim(coalesce(f.payee_name,''))}]) said
                from ledger_key_flows f where true""" + where + """) f
            join (select case_id,other number,other_name as name from _own_ends union select case_id,other_key,null from _own_ends) e
              on e.case_id=f.case_id and e.number=f.said.number
            where f.said.kind='key' or f.said.kind='kept' and e.name is not null or f.said.name<>'' and f.said.name<>e.name""", scope)
        connection.execute("""insert into _own_moves
            select e.case_id,e.id,e.entity,e.way from _own_ends e
                left join _own_cards o on o.case_id=e.case_id and o.card=e.own
                left join (select case_id,entity_id,account_number number,coalesce(bank,'') bank from resolution_entities) own
                  on own.case_id=e.case_id and own.entity_id=e.own_key
                left join (select case_id,entity_id,kind,account_number number from resolution_entities) far
                  on far.case_id=e.case_id and far.entity_id=e.other_key
            where e.own_name in ('',e.other_name) and e.own_label in ('',e.other_name)
              and (e.own_bank='' or contains(e.own_bank,e.bank) or contains(e.bank,e.own_bank))
              and (e.other_bank='' or contains(e.other_bank,e.bank) or contains(e.bank,e.other_bank))
              and (e.other_key in (e.other,e.entity) or far.kind='identifier' and far.number=e.other)
              and (e.own_key=e.entity or (e.own=e.number or o.entity=e.entity)
                and (e.own_key in (e.own,e.number) or own.bank='' and own.number in (e.own,e.number))
                and (select count(*) from resolution_entities a where a.case_id=e.case_id and a.account_number=e.number and a.kind='account' and a.bank<>'')=1)
              and not exists(select 1 from _own_heard x where x.case_id=e.case_id and x.number=e.other)
              and not exists(select 1 from _own_heard x where x.case_id=e.case_id and x.number=e.other_key and x.kind='key')
              and not exists(select 1 from _own_moves m where m.case_id=e.case_id and m.flow_id=e.id)""")
        for name in ("_own_ends", "_own_heard"):
            connection.execute("drop table " + name)
    connection.execute("drop table _own_cards")


def unstated(case_id, flow_ids=None):
    """The records found here (among ``flow_ids``, when given) whose way no original states: the balances tell it, or
    nothing does."""
    from . import db
    if flow_ids is not None:
        # The accounts of a case are slow to read (ledger_key_flows): only for those neither the row's own cells
        # nor its journal gives a way.
        flow_ids = [int(row["flow_id"]) for row in db.q_raw("""select m.flow_id from own_transfers m
            join flows f on f.case_id=m.case_id and f.id=m.flow_id where m.case_id=? and m.flow_id in (select unnest(?::bigint[]))
              and not (f.payer_account is distinct from f.payee_account and coalesce(f.self_account in (f.payer_account,f.payee_account),false))""",
                                                            [case_id, sorted(flow_ids)])]
        flow_ids = flow_ids and [int(row["flow_id"]) for row in db.q_raw(f"""select w.flow_id from (select unnest(?::bigint[]) flow_id) w
            where not exists (select 1 from flow_sources s join import_records r
                on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
                where s.case_id=? and s.flow_id=w.flow_id and {_STATED} is not null)""", [flow_ids, case_id])]
        if not flow_ids:
            return set()
    return {int(row["flow_id"]) for row in db.q_raw(f"""select m.flow_id from own_transfers m
        join ledger_key_flows f on f.case_id=m.case_id and f.id=m.flow_id
        where m.case_id=? and coalesce(f.payer_account,'')<>'' and coalesce(f.payee_account,'')<>''
          and not (f.raw_payer_account is distinct from f.raw_payee_account
                   and coalesce(f.raw_self_account in (f.raw_payer_account,f.raw_payee_account),false))
          and not exists (select 1 from flow_sources s join import_records r
              on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
              where s.case_id=m.case_id and s.flow_id=m.flow_id and {_STATED} is not null)
          {"" if flow_ids is None else "and m.flow_id in (select unnest(?::bigint[]))"}""",
                                                   [case_id, *([] if flow_ids is None else [sorted(flow_ids)])])}


# The balances of the original decide where nothing states the way, and only where a run of rows proves them:
# the account is a party of every record of its table; the table's clocks run one way, so the row before is
# known, and each step of the run moves to a later clock (rows of one clock have no order of their own, nor has a
# bare date within its day), the record being alone at its own; the run
# holds a payment of the account before the record that moves the balance the right way, so the balance it starts
# from is the account's; no known payment of the table moves it the other way (a debt). A row of the original
# that is not counted breaks the run where it stands.
#
# A table may hold hundreds of accounts, and an account is asked about only where it is a party of every record:
# those are found by counting, one pass over the table, before any row is laid out for an account. At most the two
# parties of one row are left per table, and the tables are read some rows at a time (one table is read whole).
_ROWS_AT_A_TIME = 200_000


def _by_balance(connection):
    connection.execute("""create or replace temp table _own_asked as
        select *,dense_rank() over(order by case_id,source_id,member_path) tab
        from (select distinct case_id,source_id,member_path,account from _own_ways where direction is null and not owed)""")
    connection.execute("""create or replace temp table _own_whole as
        with held as (
            -- Each table's records, counted once for each party asked about and once for the table itself.
            select e.tab,e.said.party party,e.said.whole whole,count(*) n from (
                select w.tab,unnest(case when f.payee_account is distinct from f.payer_account
                    then [{'party':f.payer_account,'whole':false},{'party':f.payee_account,'whole':false},{'party':null,'whole':true}]
                    else [{'party':f.payer_account,'whole':false},{'party':null,'whole':true}] end) said
                from ledger_key_flows f join (
                    select s.case_id,s.flow_id,r.tab from flow_sources s join (
                        select t.tab,r.case_id,r.source_id,r.record_no from import_records r
                        join (select distinct case_id,source_id,member_path,tab from _own_asked) t
                          on t.case_id=r.case_id and t.source_id=r.source_id and t.member_path=r.member_path
                    ) r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
                ) w on w.case_id=f.case_id and w.flow_id=f.id
            ) e left join _own_asked a on a.tab=e.tab and a.account=e.said.party
            where e.said.whole or a.tab is not null group by all
        ) select a.*,h.n from _own_asked a join held h on h.tab=a.tab and h.party=a.account and not h.whole
          join held t on t.tab=h.tab and t.whole and t.n=h.n""")
    if connection.execute("select 1 from _own_whole limit 1").fetchone():
        connection.execute("""create or replace temp table _own_book as
            select w.tab,w.account,r.record_no,f.id flow_id,f.trade_time,f.amount,f.balance,f.currency,
                f.payer_account=f.payee_account inside,coalesce(f.payee_account=w.account,false) paid_to
            from import_records r join _own_whole w on w.case_id=r.case_id and w.source_id=r.source_id and w.member_path=r.member_path
            left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            left join (select case_id,id,trade_time,amount,balance,currency,payer_account,payee_account from ledger_key_flows) f
              on f.case_id=s.case_id and f.id=s.flow_id""")
        first = seen = None
        tables = connection.execute("select tab,count(*) from _own_book group by tab order by tab").fetchall()
        for position, (tab, rows) in enumerate(tables):
            first, seen = (tab, rows) if first is None else (first, seen + rows)
            if position + 1 == len(tables) or seen + tables[position + 1][1] > _ROWS_AT_A_TIME:
                connection.execute("insert into _own_ways " + _BY_BALANCE, [first, tab])
                first = None
        connection.execute("drop table _own_book")
    for name in ("_own_asked", "_own_whole"):
        connection.execute("drop table " + name)


_BY_BALANCE = """
    with book as (
        select *,lag(trade_time ignore nulls) over (partition by tab,account order by record_no) above
        from _own_book where tab between ? and ?
    ), shape as (
        select tab,account,case when bool_or(trade_time<above) then -1 else 1 end way from book group by all
        having coalesce(bool_or(trade_time>above),false)<>coalesce(bool_or(trade_time<above),false)
    ), moved as (
        select b.*,b.record_no*s.way seq,
            lead(b.record_no) over before is null or coalesce(lead(b.clock_from) over before>b.clock_to,false) alone,
            case when lag(b.currency) over before=b.currency and lag(b.clock_to) over before<b.clock_from and b.amount>0
                then b.balance-lag(b.balance) over before end delta,
            case when b.paid_to then b.amount else -b.amount end stated
        from (select * exclude(above),trade_time clock_from,
                case when trade_time=date_trunc('day',trade_time) then trade_time+interval 1 day-interval 1 microsecond else trade_time end clock_to
              from book) b join shape s using(tab,account)
        window before as (partition by b.tab,b.account order by b.record_no*s.way)
    ), fitted as (
        select *,coalesce(case when inside then abs(delta)=amount else delta=stated end,false) fits,
            bool_or(not inside and delta=-stated) over (partition by tab,account) reversed
        from moved
    ), runs as (
        select *,sum(case when fits then 0 else 1 end) over (partition by tab,account order by seq) run
        from fitted
    ), proven as (
        select *,bool_or(fits and not inside) over (partition by tab,account,run order by seq) paid from runs
    )
    select w.case_id,p.flow_id,w.source_id,w.member_path,w.account,case when p.delta>0 then 'in' else 'out' end,false
    from proven p join _own_whole w on w.tab=p.tab and w.account=p.account where inside and alone and fits and paid and not coalesce(reversed,false)"""


def sql_projection(inner):
    """The keyed flows ``inner``, each record found here read once."""
    return f"""select k.* exclude(_moved,_own) replace(
            case when k._moved in ('in','unknown') then '' else k.payer_account end as payer_account,
            case when k._moved in ('out','unknown') then '' else k.payee_account end as payee_account,
            case when k._moved='unknown' and k.payer_account=k.payee_account then k.payer_account else k.self_account end as self_account),
            case when k._own then k._moved end own_transfer
        from ({inner}) k"""
