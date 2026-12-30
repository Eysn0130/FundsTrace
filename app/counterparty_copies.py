"""The other party of a posting as the prints of it that stand name it.

Two exports of one ledger may differ in what they print: one leaves the counterparty blank, the other names it.
The import books such a posting once, under the facts of the row read first, and keeps on every row that repeats it
the party that row writes itself where it is another (``import_reprints.adopt``). ``counterparty_copies`` holds the
postings whose party, read from all their active rows alike, is not the one booked, and the row that states it.
Every view of the counted records reads it through ``filled``, so the canvas, tracing, the statistics and the
exports name one party; the stored record keeps what it was booked with.

It depends on neither the order of the imports nor on a file since withdrawn. A party named this way proves
nothing: whether the posting is also a record of that party's own ledger is judged by the rules that judge every
other pair. A print that was booked as a record of its own and judged one payment with another (``same_side_folds``) names
the party of the record counted for both. Where the prints name different parties none is chosen: the end is blank, ``held`` keeps them and the
record is asked about (``source_ledger.reversal_suspects``).
"""
import json
import unicodedata
from functools import lru_cache

from . import counterparty, db
from .table_printed_party import clearer

SCHEMA = """create table if not exists counterparty_copies (
    case_id integer not null, flow_id bigint not null, side varchar not null, account varchar not null, name varchar not null,
    source_id varchar not null, record_no bigint not null, held varchar, others varchar, primary key (case_id, flow_id, side));
-- What the prints of one record write where it was booked otherwise, whatever those of another record counted with it do.
create table if not exists counterparty_own_prints (
    case_id integer not null, flow_id bigint not null, side varchar not null, account varchar not null, name varchar not null,
    primary key (case_id, flow_id, side))"""
_COLUMNS = "case_id,flow_id,side,account,name,source_id,record_no,held,others"


# The numbers that a print writes for a party drawn under another: a search for one finds the party's node.
OTHER_NUMBERS = """create or replace view counterparty_other_numbers as
    select n.case_id,n.flow_id,coalesce(l.ledger,a.account,s.account,n.account) account,n.other from (
        select case_id,flow_id,account,unnest(from_json(others,'["VARCHAR"]')) other from counterparty_copies where others is not null) n
    left join account_spellings s on s.case_id=n.case_id and s.raw=n.account
    left join card_account_aliases a on a.case_id=n.case_id and a.card=coalesce(s.account,n.account)
    left join standing_ledger_identities l on l.case_id=n.case_id and l.member=coalesce(a.account,s.account,n.account)"""


# (case_id, account, name): every number that a print writes for a party, the drawn ones and those that are not.
STATED = """(select case_id,account,"name" from counterparty_copies where account<>''
    union select case_id,unnest(from_json(others,'["VARCHAR"]')),"name" from counterparty_copies where others is not null
    union select case_id,party[1],party[2] from (
        select case_id,unnest(from_json(held,'[["VARCHAR"]]')) party from counterparty_copies where held is not null) where party[1]<>'')"""


def card_of(identity_rows):
    """``{CARD: card}`` of one row's identity cells (``table_import.identity_cell_rows``) that write a card for the other party."""
    for side, _, account, _, card, _, _, _, key_from, _ in identity_rows:
        if side == "counter" and counterparty.given(card) and len(card) <= CARD_LENGTH and (key_from == "card" or key_from == "account" and account != card):
            return {CARD: card}
    return {}


def filled(rows, *, alone=False):
    """The records of ``rows`` (a relation holding the columns of ``flows``) with the party their prints name.

    ``alone``: the party that the prints of the record itself name, whatever those of another record counted with it do."""
    named = "counterparty_own_prints" if alone else "counterparty_copies"
    ends = ",".join(f"case when named_{side}.side is not null then named_{side}.{field} else f.{side}_{field} end as {side}_{field}"
                    for side in ("payer", "payee") for field in ("account", "name"))
    return f"""(select f.* replace({ends}) from {rows} f
        left join {named} named_payer on named_payer.case_id=f.case_id and named_payer.flow_id=f.id and named_payer.side='payer'
        left join {named} named_payee on named_payee.case_id=f.case_id and named_payee.flow_id=f.id and named_payee.side='payee')"""


# What a record is booked with for its other party, or for both ends where it writes no own account.
_CELLS = ("hash(case when coalesce(f.self_account,'')='' then [f.payer_account,f.payer_name,f.payee_account,f.payee_name] else ["
          + ",".join(f"trim(coalesce(case when f.payer_account=f.self_account then f.payee_{field} else f.payer_{field} end,''))"
                     for field in ("account", "name")) + "] end)")
# In a record's journal: the card its row writes for the other party, beside the account or in its place (imports).
CARD = "counter_card"
# No number is longer.
CARD_LENGTH = 64
_SIGNS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz.-="


def number_sql(cell):
    """The SQL twin of ``_written``: without separators and a currency's suffix."""
    from .account_keys import CURRENCY_CODES
    wide = "".join(chr(ord(sign) + 0xFEE0) for sign in _SIGNS)
    plain = f"regexp_replace(translate({cell},'{wide}','{_SIGNS}'),'[\\s\\p{{Z}}\\p{{Cc}}\\p{{Cf}}''=\"-]','','g')"
    whole = f"case when regexp_full_match({plain},'[0-9]{{4,}}([.][0-9]+){{2,}}') then replace({plain},'.','') else {plain} end"
    return f"regexp_replace({whole},'^([0-9]{{8,}})(?i:{'|'.join(sorted(CURRENCY_CODES))})[0-9]$','\\1')"


def _classes(case_id):
    """(flow_id, kept_id): the records counted as one payment, those judged so and the prints of one posting in a
    currency that only one of them names (``source_ledger.open_currency_twins_sql``)."""
    from .source_ledger import open_currency_twins_sql, settled_flows_sql
    if settled_flows_sql(case_id) == "flows":
        return "(select flow_id,kept_id from same_side_folds where case_id=$case)"
    return f"""(select flow_id,kept_id from same_side_folds where case_id=$case
        union select t.flow_id,coalesce(s.kept_id,t.kept_id) from ({open_currency_twins_sql(int(case_id))}) t
            left join same_side_folds s on s.case_id=t.case_id and s.flow_id=t.kept_id)"""


def _folds(case_id, told):
    """Of ``_classes``, those in which some record may write another party than the one counted: their booked cells
    differ, or a copy of one is among ``told`` (a relation of flow_id)."""
    classes = _classes(case_id)
    return f"""with classes as materialized (from {classes}) select d.flow_id,d.kept_id from classes d join (
            select s.kept_id from classes s join flows f on f.case_id=$case and f.id=s.flow_id
            group by s.kept_id having min({_CELLS})<>max({_CELLS}) or bool_or(s.flow_id in ({told}))) k on k.kept_id=d.kept_id"""


def refresh_folded(case_id):
    """``refresh`` once more where records have just been judged one payment (``same_side_pairs``); True when it changed anything."""
    if not db.con().execute(_folds(case_id, "select flow_id from counterparty_copies where case_id=$case") + " limit 1", {"case": case_id}).fetchone():
        return False
    return refresh(case_id, folded=True)


def follow_folds(case_id):
    """``refresh_folded`` where the last reading stands and other records may have been one payment then."""
    if db.q_raw("""select 1 from counterparty_copies where case_id=?
            union all select 1 from counterparty_own_prints where case_id=? limit 1""", [case_id, case_id]):
        return refresh(case_id, folded=True)
    return refresh_folded(case_id)


def typed(case_id):
    """Whether a record judged one payment with another goes by a party of these in a case with typed evidence."""
    return bool(db.q_raw("""select 1 from counterparty_copies n join same_side_folds s on s.case_id=n.case_id and s.flow_id=n.flow_id
        join evidence_sources e on e.case_id=n.case_id where n.case_id=? limit 1""", [case_id]))


def refresh(case_id, folded=False):
    """Store the parties the case's active prints name; True when they changed. In the caller's transaction.

    ``folded``: a print may also be a record of its own, judged one payment with another (``same_side_folds``, which
    must be current), or a print in an unknown currency. All of them then go by the prints of all (``refresh_folded``)."""
    from .services.import_reprints import ALSO_STATES, PARTY
    from .table_structure_reading import DETAIL_FIELD
    con = db.con()
    # The journal is read once, for the rows that write another party than their posting. The links and the
    # postings, as large, are streamed past what was found.
    con.execute(f"""create or replace temp table _party_told as
        select source_id,record_no,json_extract_string(support,'$.not_adopted[*]') other,json_extract(support,'$.{ALSO_STATES}') also from (
            select r.source_id,r.record_no,json_extract(json_extract_string(r.details_json,'$.{DETAIL_FIELD}'),
                '$.duplicate_support') support from import_records r
            where r.case_id=? and r.disposition='duplicate' and contains(r.details_json,'\\"{PARTY}\\"')
              and r.source_id in (select source_id from import_source_operations where case_id=? and active))
        where json_extract(support,'$.{PARTY}') is not null""", [case_id, case_id])
    # The record that each row speaks for: its own, or the one counted for several whose rows may name another party.
    con.execute(f"""create or replace temp table _party_folds as {_folds(case_id, "select k.flow_id from flow_sources k join _party_told t on t.source_id=k.source_id and t.record_no=k.source_row where k.case_id=$case")}
        {"" if folded else "limit 0"}""", {"case": case_id})
    # A file goes by its place among the active ones, not by its long name.
    con.execute("""create or replace temp table _party_sources as
        select source_id,(row_number() over (order by source_id))::integer source from import_source_operations where case_id=? and active""", [case_id])
    con.execute("""create or replace temp table _party_links as
        select l.flow_id,s.source,l.source_row record_no from flow_sources l join _party_sources s on s.source_id=l.source_id
        where l.case_id=$case and l.flow_id in (select k.flow_id from flow_sources k join _party_told t on t.source_id=k.source_id and t.record_no=k.source_row
                            where k.case_id=$case union all select flow_id from _party_folds)""", {"case": case_id})
    # The end each record names its party at: across from the own account, for records counted as one that of the one counted.
    across = """from flows f {} where f.case_id=$case and {} and coalesce(f.self_account,'')<>''
        and (coalesce(f.payer_account,'')=f.self_account)<>(coalesce(f.payee_account,'')=f.self_account)"""
    con.execute(f"""create or replace temp table _party_ends as
        select f.id root,f.self_account own,case when f.payer_account=f.self_account then 'payee' else 'payer' end side
        {across.format("", "f.id in (select flow_id from _party_links) and f.id not in (select flow_id from _party_folds)")}
        union all select kept_id,said.own,said.side from (
            select d.kept_id,min_by(struct_pack(own:=f.self_account,side:=case when f.payer_account=f.self_account then 'payee' else 'payer' end),
                row(f.id<>d.kept_id,f.self_account,f.payer_account=f.self_account)) said
            {across.format("join _party_folds d on d.flow_id=f.id", "true")} group by d.kept_id)""", {"case": case_id})
    # Tables of payers and payees name no own account: each end that they write differently, or that only some write.
    for side, other in (("payer", "payee"), ("payee", "payer")):
        con.execute(f"""insert into _party_ends
            select d.kept_id,case when count(distinct nullif(trim(f.{other}_account),''))=1 then max(trim(f.{other}_account)) else '' end,'{side}'
            from _party_folds d join flows f on f.case_id=$case and f.id=d.flow_id group by d.kept_id
            having bool_and(coalesce(f.self_account,'')='') and (count(distinct trim(coalesce(f.{side}_account,'')))>1
                or count(distinct trim(coalesce(f.{side}_name,'')))>1)""", {"case": case_id})
    # A payment is judged once for each of those ends. Where both are, neither is the other's own account.
    con.execute("update _party_ends set own='' where root in (select root from _party_ends group by root having count(*)>1)")
    # What the prints of each record write is judged by itself as well, as if it were counted alone: which records are one
    # payment is read from that (``filled``). It has the root of its record, negative.
    con.execute(f"""insert into _party_ends select -f.id,f.self_account,case when f.payer_account=f.self_account then 'payee' else 'payer' end
        {across.format("", "f.id in (select flow_id from _party_folds)")}""", {"case": case_id})
    con.execute("alter table _party_ends add column place bigint")
    con.execute("update _party_ends set place=root*2+(side='payer')::integer")
    booked = """select f.id flow_id,e.place,e.own,e.side,coalesce(case e.side when 'payee' then f.payee_account else f.payer_account end,'') account,
            coalesce(case e.side when 'payee' then f.payee_name else f.payer_name end,'') "name"
        from flows f {} where f.case_id=$case
            and (coalesce(f.self_account,'')='' or f.self_account=case e.side when 'payee' then f.payer_account else f.payee_account end)"""
    con.execute(f"""create or replace temp table _party_booked as
        {booked.format("left join _party_folds d on d.flow_id=f.id join _party_ends e on e.root=coalesce(d.kept_id,f.id)")}
        union all {booked.format("join _party_ends e on e.root=-f.id")}""", {"case": case_id})
    # Every active row of these postings with the party it writes: its own, else the one booked.
    given = lambda cell, **kind: f"case when {counterparty.sql_given(cell, **kind)} then trim({cell}) else '' end"
    # A cell the row writes otherwise than its posting stands beside it in the journal, a blank one does not.
    own = lambda field: (f"case when list_contains(t.other,b.side||'_{field}') then "
                         f"coalesce(json_extract_string(t.also,'$.'||b.side||'_{field}'),'') else b.\"{field}\" end")
    con.execute(f"""create or replace temp table _party_prints as
        select flow_id,side,own,source,record_no,{given('account')} account,{given('"name"', name=True)} "name" from (
            select b.place flow_id,b.side,b.own,l.source,l.record_no,{own('account')} account,{own('name')} "name"
            from _party_links l join _party_booked b on b.flow_id=l.flow_id
            left join (select s.source,o.* from _party_told o join _party_sources s on s.source_id=o.source_id) t
              on t.source=l.source and t.record_no=l.record_no)""")
    # One party is taken here, whatever the number of records: one number, or none, and a holder no row contradicts.
    # The longest writing of its holder names it.
    con.execute("""create or replace temp table _party_found as
        select flow_id,max(side) side,max(account) account,coalesce(arg_max("name",row(length("name"),"name")),'') "name",
            null::varchar held,null::varchar others,false apart
        from _party_prints group by flow_id
        having coalesce(min(nullif(account,''))=max(account),true) and not bool_or(account=own)
          and (coalesce(min(nullif("name",''))=max("name"),true) or not bool_or(account='' and "name"<>''))""")
    _judge(con, case_id)
    con.execute("alter table _party_found add column place bigint")
    con.execute("update _party_found set place=flow_id")
    con.execute("""create or replace temp table _party_alone as
        select abs(place-(side='payer')::integer)//2 flow_id,side,account,"name" from _party_found
        where held is null and (place<0 or place//2 not in (select kept_id from _party_folds))""")
    # Kept where the record is booked otherwise, apart from what its payment is given: that may need nothing said.
    con.execute("""create or replace temp table _party_own as select ?::integer case_id,a.* from _party_alone a
        where exists (select 1 from _party_booked b where b.flow_id=a.flow_id and b.side=a.side
            and (a.account<>trim(b.account) or a."name"<>trim(b."name")))""", [case_id])
    con.execute("delete from _party_found where place<0")
    con.execute("update _party_found set flow_id=place//2")
    # What is counted as one payment names one party, on the records that are not counted as well.
    con.execute("""insert into _party_found by name select b.flow_id,n.* exclude(flow_id) from _party_found n
        join _party_booked b on b.place=n.place and b.flow_id<>n.flow_id""")
    # An end named by none of the prints, or by another of them, is not the one the typed evidence of the posting names.
    con.execute("""delete from resolved_endpoints e using _party_found n where e.case_id=? and e.flow_id=n.flow_id and e.role=n.side
        and (n.held is not null or e.entity_id='' and n.account<>'' or e.reason='conflicting_source_context'
            or n.apart and n.account not in (e.entity_id,e.endpoint_account,e.endpoint_card))""", [case_id])
    # A party booked as the prints name it needs no row.
    con.execute("""delete from _party_found n using _party_booked b where b.flow_id=n.flow_id and b.side=n.side and n.held is null and n.others is null
        and n.account=trim(b.account) and n."name"=trim(b."name")""")
    # The row that states each of them: the one with the number, then the fullest name, then the first.
    con.execute("""create or replace temp table _party_named as
        select ?::integer case_id,n.flow_id,n.side,n.account,n."name",s.source_id,p.record_no,n.held,n.others from _party_found n
        join (select q.flow_id,min_by(row(q.source,q.record_no),row(q.account<>f.account,-length(q."name"),q.source,q.record_no)) place
              from _party_prints q join (select distinct place,account from _party_found) f on f.place=q.flow_id group by q.flow_id) c on c.flow_id=n.place
        join _party_prints p on p.flow_id=n.place and p.source=c.place[1] and p.record_no=c.place[2]
        join _party_sources s on s.source=p.source""", [case_id])
    changed = False
    for table, read, columns in (("counterparty_copies", "_party_named", _COLUMNS), ("counterparty_own_prints", "_party_own", "case_id,flow_id,side,account,name")):
        stored = f"select {columns} from {table} where case_id=?"
        if db.q_raw(f"""select 1 from ((select {columns} from {read} except {stored})
                union all ({stored} except select {columns} from {read})) limit 1""", [case_id, case_id]):
            con.execute(f"delete from {table} where case_id=?", [case_id])
            con.execute(f"insert into {table}({columns}) select {columns} from {read}")
            changed = True
    for table in ("told", "folds", "sources", "links", "ends", "booked", "prints", "found", "alone", "own", "named"):
        con.execute(f"drop table _party_{table}")
    return changed


# Ways in which the prints of a posting may differ that are judged at a time. Postings that differ alike are judged once.
WAYS_TOGETHER = 20_000


def _judge(con, case_id):
    """Add to ``_party_found`` the postings whose prints write the party in more than one way."""
    if not con.execute("select 1 from _party_prints anti join _party_found using (flow_id) limit 1").fetchone():
        return
    # What each posting's rows write is sorted before it is put together: a set per posting costs a kilobyte each.
    con.execute(f"""create or replace temp table _party_cells as
        select flow_id,list(cell order by cell) cells from (
            select distinct p.flow_id,[case when p.account=r.card then '' else p.account end,r.card] cell
            from (select source_id,record_no,trim(json_extract_string(details_json,'$.{CARD}')) card from import_records
                  where case_id=? and contains(details_json,'"{CARD}"')) r
            join _party_sources s on s.source_id=r.source_id join _party_prints p on p.source=s.source and p.record_no=r.record_no
            where p.flow_id not in (select flow_id from _party_found)) group by flow_id""", [case_id])
    con.execute("""create or replace temp table _party_ways as
        with told as (
            select flow_id,side,own,list(print order by print) prints from (
                select distinct flow_id,side,own,[account,"name"] print from _party_prints anti join _party_found using (flow_id))
            group by flow_id,side,own)
        select t.flow_id,t.side,to_json([[[t.own]],t.prints,coalesce(c.cells,[])])::varchar way
        from told t left join _party_cells c on c.flow_id=t.flow_id""")
    con.execute("drop table _party_cells")
    con.execute("create or replace temp table _party_way as select way,row_number() over (order by way)-1 place from (select distinct way from _party_ways)")
    con.execute("create or replace temp table _party_placed as select w.flow_id,w.side,k.place from _party_ways w join _party_way k on k.way=w.way")
    con.execute("drop table _party_ways")
    linked = _case(con, case_id)
    con.execute("""create or replace temp table _party_ruled (
        place bigint,account varchar,"name" varchar,held varchar,others varchar,apart boolean)""")
    for start in range(0, con.execute("select count(*) from _party_way").fetchone()[0], WAYS_TOGETHER):
        span = [start, start + WAYS_TOGETHER]
        ways = [(place, *json.loads(way)) for way, place in con.execute("select way,place from _party_way where place>=? and place<?", span).fetchall()]
        keys = {_key(account, linked) for _, _, prints, _ in ways for account, _ in prints if account}
        holders = {}
        for key, name in con.execute("""select h.key,h."name" from _party_holders h join (select unnest(?::varchar[]) key) n on n.key=h.key""",
                                     [list(keys)]).fetchall():
            holders.setdefault(key, set()).add(name)
        ruled = [(place, *_party(own, prints, cells, linked, holders)) for place, own, prints, cells in ways]
        con.execute("delete from _party_ruled")
        con.execute(f"insert into _party_ruled select {','.join('unnest(?)' for _ in ruled[0])}", [list(column) for column in zip(*ruled)])
        con.execute("""insert into _party_found
            select w.flow_id,w.side,r.account,r."name",r.held,r.others,r.apart from _party_placed w join _party_ruled r on r.place=w.place""")
    for table in ("way", "placed", "ruled", "holders"):
        con.execute(f"drop table _party_{table}")


def _case(con, case_id):
    """The account the case reads a number as. ``_party_holders`` gets, by that account, the holders the case's records
    name for the numbers that stand beside another one, and null where one of them is an own account of the case."""
    # A card is an account's, and the account one of a ledger's.
    con.execute(f"""create or replace temp table _party_linked as
        select number,min(key) key from (
            select {number_sql('a.card')} number,{number_sql('coalesce(l.ledger,a.account)')} key from (select card,account from card_account_aliases where case_id=$case) a
                left join standing_ledger_identities l on l.case_id=$case and l.member=a.account
            union select {number_sql('member')},{number_sql('ledger')} from standing_ledger_identities where case_id=$case)
        -- A number read as two accounts is neither's.
        group by number having count(distinct key)=1""", {"case": case_id})
    linked = dict(con.execute("select number,key from _party_linked").fetchall())
    # Every number the case reads as one of these accounts, theirs included.
    con.execute(f"""create or replace temp table _party_numbers as
        with told as (select distinct {number_sql('p.account')} number from _party_prints p join (
                select w.flow_id from _party_placed w join _party_prints q on q.flow_id=w.flow_id
                group by w.flow_id having min(nullif(q.account,''))<>max(q.account)) d on d.flow_id=p.flow_id where p.account<>''),
            keys as (select distinct coalesce(k.key,t.number) key from told t left join _party_linked k on k.number=t.number)
        select k.number,k.key from _party_linked k join keys using (key) union select {number_sql('key')},key from keys""")
    named = lambda table, account, name, more="": f"""select n.key,trim({name}) "name" from {table}
        join _party_numbers n on n.number={number_sql(account)}{more}"""
    ends = " union ".join(named("flows", f"{end}_account", f"{end}_name", " where case_id=$case") for end in ("payer", "payee", "self"))
    con.execute(f"""create or replace temp table _party_holders as
        select key,"name" from ({ends}
            union {named("_party_prints", "account", '"name"')}
            union {named("effective_main_accounts", "account", '"name"', " where case_id=$case")}
            union {named("(select account_number,unnest(json_extract_string(details_json,'$.names[*]')) held from resolution_entities where case_id=$case)",
                         "account_number", "held")})
        where {counterparty.sql_given('"name"', name=True)}
        union all select distinct n.key,null from (
            select distinct self_account a from flows where case_id=$case union select distinct own_card from flow_source_cards where case_id=$case)
            join _party_numbers n on n.number={number_sql('a')}""", {"case": case_id})
    for table in ("numbers", "linked"):
        con.execute(f"drop table _party_{table}")
    return linked


@lru_cache(maxsize=65536)
def _spelled(account):
    from .account_keys import spelling_key
    return spelling_key(account)


@lru_cache(maxsize=65536)
def _written(account):
    """A number as it is compared: without separators and a currency's suffix."""
    from .account_keys import currency_ledger
    return (currency_ledger(account) or (None, None))[1] or _spelled(account) or account


@lru_cache(maxsize=65536)
def _fold(name):
    """A holder as two tables are compared by it: full and half width characters and spaces are one writing."""
    return "".join(unicodedata.normalize("NFKC", name).split())


def _key(account, linked):
    """The account ``account`` is read as."""
    return linked.get(_written(account), _written(account))


# Words for a holder that name nobody in particular.
_ANYBODY = {"客户", "个人", "本人", "他人", "对方", "用户", "商户", "个人客户", "对公客户", "企业客户", "其他", "其它"}


def _hidden(name):
    return any(mark in name for mark in "*×#★●•?")


def _one_holder(names):
    """Whether these writings can be one holder's: one name, whatever its width and spaces, and what a mask leaves of it."""
    from .posting_prints import _masked
    full, hidden = {name for name in names if not _hidden(name)}, {name for name in names if _hidden(name)}
    return len(full) <= 1 and all(_masked(mask, name) for mask in hidden for name in full or hidden - {mask})


def _like_card(number):
    """A number written as the cards of the country are: 16 to 19 digits from 62 with their check digit."""
    if not (16 <= len(number) <= 19 and number.startswith("62") and number.isascii() and number.isdigit()):
        return False
    return sum(sum(divmod(int(digit) * (1 + place % 2), 10)) for place, digit in enumerate(reversed(number))) % 10 == 0


def _party(own, prints, cells, linked, holders_of):
    """``(account, name, held, others, apart)`` of a posting whose prints write its party in more than one way.

    One number is one party, whatever the rows call its holder, under several spellings, with a currency's suffix,
    masked or cut short: the whole one is taken. So are the account and the card that one row writes for this end,
    and numbers the case already reads as one account (``linked``).

    The copies of one posting are proved by the own account's side, and it has one payee: two whole numbers that they
    write under one and the same full name are that payee's, for this posting alone. Not where the case gives one of
    the numbers another holder, or where two are own accounts of the case. A row that names only a holder must name
    the one the numbered rows do. ``others``: the numbers not drawn."""
    from .account_keys import FULL_DIGITS, partial_number
    [[own]] = own
    # A payment company that one print names is no other party beside the one another names (posting_prints.agree).
    if any(name and not clearer(name) for _, name in prints) and (companies := {(account, name) for account, name in prints if name and clearer(name)}):
        through = {account for account, _ in companies}
        prints = [(account, name) for account, name in prints if (account, name) not in companies and (name or account not in through)]

    def owned(account):
        """Whether it is an own account of the case."""
        return None in holders_of.get(account, ())

    keyed = {account: _key(account, linked) for account in {own, *(account for account, _ in prints), *(card for _, card in cells)} if account}
    key = keyed.get

    def part_of(account):
        """Whether a whole number may be the one ``account`` writes in part, or None where it writes all of it."""
        if part := partial_number(account):
            return part[2]
        short = _spelled(account) or ""
        return (lambda whole: whole.startswith(short) or whole.endswith(short)) if 4 <= len(short) < FULL_DIGITS and short.isdigit() else None

    # A number equal to the own one names nobody.
    numbered = [(account, name) for account, name in prints if account and key(account) != key(own)]
    partial = {account: part_of(account) for account, _ in numbered}
    whole = {_written(account) for account, _ in numbered if partial[account] is None}
    told = [(account, name) for account, name in numbered if partial[account] is None or not any(map(partial[account], whole))]
    keys = {key(account) for account, _ in told}
    holders = {_fold(name) for _, name in numbered if name}
    loose = {_fold(name) for _, name in prints if name} - holders

    def one_payee():
        apart = {number: number for number in keys}
        for account, card in cells:  # what one row writes for this end
            if account and card and key(account) in apart and key(card) in apart:
                left, right = apart[key(account)], apart[key(card)]
                apart = {number: left if root == right else root for number, root in apart.items()}
        if len(set(apart.values())) <= 1:
            return True
        # A number written in part may be anybody's.
        if any(partial[account] for account, _ in told) or len(holders) != 1 or not {key(account) for account, name in told if name} >= keys:
            return False
        [name] = holders
        if _hidden(name) or len(name) < 2 or name in _ANYBODY:
            return False
        return (_one_holder({name, *(_fold(other) for number in keys for other in holders_of.get(number, ()) if other)})
                and sum(map(owned, keys)) <= 1)

    if len(keys) > 1 and not one_payee() or not (any(_one_holder({name, *loose}) for name in holders) if holders else _one_holder(loose)):
        return "", "", json.dumps(sorted(map(list, {(account, name) for account, name in prints if account or name})), ensure_ascii=False), None, True
    cards = {key(card) for _, card in cells}

    def rank(entry):
        account, name = entry
        number = key(account)
        return (not owned(number), number in cards, _like_card(number), len(number), number,
                account != number, len(account), account, -len(name), name)

    drawn = min(told, key=rank)[0] if told else ""
    names = {name for _, name in numbered if name} | {name for _, name in prints if name and (not holders or _fold(name) in loose)}
    name = max(names or {""}, key=lambda text: (not _hidden(_fold(text)), len(text), text))
    others = sorted({account for account, _ in told if key(account) != key(drawn)})
    return drawn, name, None, json.dumps(others) if others else None, len({account for account, _ in numbered}) > 1


def held_flows(case_id, flow_ids=None):
    """The records whose prints name different parties. ``flow_ids``: only among these."""
    chosen, params = ("", []) if flow_ids is None else (" and flow_id in (select unnest(?::bigint[]))", [sorted(map(int, flow_ids))])
    return {str(row["flow_id"]) for row in db.q_raw(
        "select flow_id from counterparty_copies where case_id=? and held is not null" + chosen, [case_id, *params])}


def note(case_id, flow_id):
    """Where the other party of this record is read from, or which ones its prints name."""
    # The few rows asked for are found first: an import holds what is joined to them.
    places = "select (source_id,record_no) from counterparty_copies where case_id=$case and flow_id=$flow"
    rows = db.q_raw(f"""select n.flow_id,n.side,n.account,n.name,n.held,n.others,s.filename,coalesce(r.source_row,n.record_no) source_row,
            case when i.account_value=n.account then i.account_column when i.card_value=n.account then i.card_column
                when i.joined_value<>'' and n.account<>'' then i.joined_column end at_column
        from counterparty_copies n join import_sources s on s.case_id=n.case_id and s.source_id=n.source_id
        left join (select source_id,record_no,source_row from import_records where case_id=$case and (source_id,record_no) in ({places})) r
            on r.source_id=n.source_id and r.record_no=n.record_no
        left join (select * from import_identity_cells where case_id=$case and side='counter' and (source_id,record_no) in ({places})) i
            on i.source_id=n.source_id and i.record_no=n.record_no
        where n.case_id=$case and n.flow_id=$flow order by n.side""", {"case": case_id, "flow": int(flow_id)})
    return " ".join(_said(case_id, row) for row in rows if row["held"] or row["account"] or row["name"]) or None


def _places(case_id, flow_id, side):
    """``{(account, name): row}``: the first active row of the payment that writes each party at this end, as ``refresh`` reads it."""
    from .services.import_reprints import ALSO_STATES, PARTY
    from .table_structure_reading import DETAIL_FIELD
    found = {}
    for row in db.q_raw(f"""with folds as materialized (from {_classes(case_id)}), alike as (
                select $flow flow_id union select o.flow_id from folds f join folds o on o.kept_id=f.kept_id where f.flow_id=$flow)
            select r.source_id,r.record_no,r.source_row,r.member_path,s.filename,f.{side}_account account,f.{side}_name "name",
                case when r.disposition='duplicate' then json_extract(json_extract_string(r.details_json,'$.{DETAIL_FIELD}'),'$.duplicate_support') end support
            from import_records r
            join (select f.*,l.source_id,l.source_row from flow_sources l join (select * from flows where case_id=$case and id in (select flow_id from alike)) f
                on l.case_id=f.case_id and l.flow_id=f.id) f on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
            join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
            join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
            order by s.imported_at,r.source_id,r.record_no""", {"case": case_id, "flow": int(flow_id)}):
        support = json.loads(row["support"] or "{}")
        support = support if PARTY in support else {}
        other, also = support.get("not_adopted") or (), support.get(ALSO_STATES) or {}
        written = [(also.get(f"{side}_{field}") if f"{side}_{field}" in other else row[field]) or "" for field in ("account", "name")]
        account, name = written
        party = account.strip() if counterparty.given(account) else "", name.strip() if counterparty.given(name, name=True) else ""
        found.setdefault(party, row)
    return found


def _said(case_id, row):
    if row["held"]:
        from .case_reversals import _name
        places = _places(case_id, row["flow_id"], row["side"])
        said = "、".join(" ".join(filter(None, party)) + (
            f"，见{_name(case_id, place)}第 {place['source_row']} 行" if (place := places.get(tuple(party))) else "") for party in json.loads(row["held"]))
        return f"同一笔的几处原件写的对方不是同一个（{said}），定不出是哪一个。本行金额和方向照常计入，对方待判定。"
    cell = f"第 {row['at_column']} 列" if row["at_column"] else ""
    party = " ".join(filter(None, (row["account"], row["name"])))
    others = f"这一笔的另一份原件写的对方号码是 {'、'.join(json.loads(row['others']))}，户名相同。" if row["others"] else ""
    return f"对方「{party}」取自这一笔的原件 {row['filename']} 第 {row['source_row']} 行{cell}。{others}"
