"""The other party of a posting as the prints of it that stand name it.

Two exports of one ledger may differ in what they print: one leaves the counterparty blank, the other names it.
The import books such a posting once, under the facts of the row read first, and keeps on every row that repeats it
the party that row writes itself where it is another (``import_reprints.adopt``). ``counterparty_copies`` holds the
postings whose party, read from all their active rows alike, is not the one booked, and the row that states it.
Every view of the counted records reads it through ``filled``, so the canvas, tracing, the statistics and the
exports name one party; the stored record keeps what it was booked with.

It depends on neither the order of the imports nor on a file since withdrawn. A party named this way proves
nothing: whether the posting is also a record of that party's own ledger is judged by the rules that judge every
other pair. Where the prints name different parties none is chosen: the end is blank, ``held`` keeps them and the
record is asked about (``source_ledger.reversal_suspects``).
"""
import json

from . import counterparty, db

SCHEMA = """create table if not exists counterparty_copies (
    case_id integer not null, flow_id bigint not null, side varchar not null, account varchar not null, name varchar not null,
    source_id varchar not null, record_no bigint not null, held varchar, primary key (case_id, flow_id))"""
_COLUMNS = "case_id,flow_id,side,account,name,source_id,record_no,held"


def filled(rows):
    """The records of ``rows`` (a relation holding the columns of ``flows``) with the party their prints name."""
    ends = ",".join(f"case when n.side='{side}' then n.{field} else f.{side}_{field} end as {side}_{field}"
                    for side in ("payer", "payee") for field in ("account", "name"))
    return f"""(select f.* replace({ends}) from {rows} f
        left join counterparty_copies n on n.case_id=f.case_id and n.flow_id=f.id)"""


def refresh(case_id):
    """Store the parties the case's active prints name; True when they changed. In the caller's transaction."""
    from .services.import_reprints import PARTY
    from .table_structure_reading import DETAIL_FIELD
    con = db.con()
    # The journal is read once, for the rows that write another party than their posting. The links and the
    # postings, as large, are streamed past what was found.
    con.execute(f"""create or replace temp table _party_told as
        select source_id,record_no,json_extract_string(support,'$[0]') account,json_extract_string(support,'$[1]') "name" from (
            select r.source_id,r.record_no,json_extract(json_extract_string(r.details_json,'$.{DETAIL_FIELD}'),
                '$.duplicate_support.{PARTY}') support from import_records r
            where r.case_id=? and r.disposition='duplicate' and contains(r.details_json,'\\"{PARTY}\\"')
              and r.source_id in (select source_id from import_source_operations where case_id=? and active))
        where support is not null""", [case_id, case_id])
    con.execute("""create or replace temp table _party_links as
        select l.flow_id,l.source_id,l.source_row record_no from flow_sources l
        where l.case_id=$case and l.source_id in (select source_id from import_source_operations where case_id=$case and active)
          and l.flow_id in (select k.flow_id from flow_sources k join _party_told t on t.source_id=k.source_id and t.record_no=k.source_row
                            where k.case_id=$case)""", {"case": case_id})
    con.execute("""create or replace temp table _party_booked as
        select f.id flow_id,f.self_account own,case when f.payer_account=f.self_account then 'payee' else 'payer' end side,
            coalesce(case when f.payer_account=f.self_account then f.payee_account else f.payer_account end,'') account,
            coalesce(case when f.payer_account=f.self_account then f.payee_name else f.payer_name end,'') "name"
        from flows f where f.case_id=$case and f.id in (select flow_id from _party_links) and coalesce(f.self_account,'')<>''
          and (f.payer_account=f.self_account)<>(coalesce(f.payee_account,'')=f.self_account)""", {"case": case_id})
    # Every active row of these postings with the party it writes: its own, else the one booked.
    given = lambda cell, **kind: f"case when {counterparty.sql_given(cell, **kind)} then trim({cell}) else '' end"
    con.execute(f"""create or replace temp table _party_prints as
        select l.flow_id,b.side,b.own,l.source_id,l.record_no,{given('coalesce(t.account,b.account)')} account,
            {given('coalesce(t."name",b."name")', name=True)} "name"
        from _party_links l join _party_booked b on b.flow_id=l.flow_id
        left join _party_told t on t.source_id=l.source_id and t.record_no=l.record_no""")
    # One party is taken here, whatever the number of records: one number, or none, and a holder no row contradicts.
    # The longest writing of its holder names it.
    con.execute("""create or replace temp table _party_found as
        select $case::integer case_id,flow_id,max(side) side,max(account) account,
            coalesce(arg_max("name",row(length("name"),"name")),'') "name",
            arg_min(source_id,row(account='',-length("name"),source_id,record_no)) source_id,
            arg_min(record_no,row(account='',-length("name"),source_id,record_no)) record_no,null::varchar held
        from _party_prints group by flow_id
        having count(distinct nullif(account,''))<=1 and not bool_or(account=own)
          and (count(distinct nullif("name",''))<=1 or not bool_or(account='' and "name"<>''))""", {"case": case_id})
    rows = {}
    for row in db.q_raw("""select * from _party_prints anti join _party_found using (flow_id)
            order by flow_id,account='',-length("name"),account,"name",source_id,record_no"""):
        rows.setdefault(row["flow_id"], []).append(row)
    if rows:
        # The cards the case reads as an account, and the numbers proved one ledger.
        linked = {row["number"]: row["account"] for row in db.q_raw("""select card number,account from card_account_aliases where case_id=?
            union all select member,ledger from standing_ledger_identities where case_id=?""", [case_id, case_id])}
        told = [(case_id, flow_id, *_party(prints, linked)) for flow_id, prints in rows.items()]
        con.execute(f"insert into _party_found select {','.join('unnest(?)' for _ in told[0])}", [list(column) for column in zip(*told)])
    # A party booked as the prints name it needs no row.
    con.execute("""delete from _party_found n using _party_booked b where b.flow_id=n.flow_id and n.held is null
        and n.account=trim(b.account) and n."name"=trim(b."name")""")
    stored = f"select {_COLUMNS} from counterparty_copies where case_id=?"
    changed = bool(db.q_raw(f"""select 1 from ((select {_COLUMNS} from _party_found except {stored})
        union all ({stored} except select {_COLUMNS} from _party_found)) limit 1""", [case_id, case_id]))
    if changed:
        con.execute("delete from counterparty_copies where case_id=?", [case_id])
        con.execute(f"insert into counterparty_copies({_COLUMNS}) select {_COLUMNS} from _party_found")
    for table in ("told", "links", "booked", "prints", "found"):
        con.execute(f"drop table _party_{table}")
    return changed


def _party(prints, linked):
    """``(side, account, name, source, record, held)`` of a posting whose prints write its party in more than one way.

    One number is one party, whatever the rows call its holder, under several spellings, with a currency's suffix,
    masked or cut short: the whole one is taken. Two whole numbers are one party only where the case already reads
    them as one account (``linked``): one holder's name proves nothing, two people can share it. A row that names
    only a holder must name the one the numbered rows do."""
    from .account_keys import FULL_DIGITS, currency_ledger, partial_number, spelling_key

    def key(account):
        number = (currency_ledger(account) or (None, None))[1] or spelling_key(account) or account
        return linked.get(number, linked.get(account, number))

    def part_of(account):
        """Whether a whole number may be the one ``account`` writes in part, or None where it writes all of it."""
        if part := partial_number(account):
            return part[2]
        short = spelling_key(account) or ""
        return (lambda whole: whole.startswith(short) or whole.endswith(short)) if 4 <= len(short) < FULL_DIGITS and short.isdigit() else None

    # A number equal to the own one names nobody.
    numbered = [row for row in prints if row["account"] and key(row["account"]) != key(row["own"])]
    partial = {row["account"]: part_of(row["account"]) for row in numbered}
    whole = {(currency_ledger(row["account"]) or (None, None))[1] or spelling_key(row["account"]) or row["account"]
             for row in numbered if partial[row["account"]] is None}
    told = [row for row in numbered if partial[row["account"]] is None or not any(map(partial[row["account"]], whole))]
    accounts, holders = {key(row["account"]) for row in told}, {row["name"] for row in numbered if row["name"]}
    loose = {row["name"] for row in prints if row["name"]} - holders
    if len(accounts) > 1 or (loose if holders else len(loose) > 1):
        parties = sorted({(row["account"], row["name"]) for row in prints if row["account"] or row["name"]})
        return prints[0]["side"], "", "", prints[0]["source_id"], prints[0]["record_no"], json.dumps(parties, ensure_ascii=False)
    ranked = sorted(told, key=lambda row: (row["account"] != key(row["account"]), len(row["account"]), row["account"], -len(row["name"]), row["name"],
                                           row["source_id"], row["record_no"]))
    first = (ranked or [row for row in prints if row["name"]] or prints)[0]
    name = max(holders or loose or {""}, key=lambda text: (len(text), text))
    return first["side"], first["account"] if ranked else "", name, first["source_id"], first["record_no"], None


def held_flows(case_id, flow_ids=None):
    """The records whose prints name different parties. ``flow_ids``: only among these."""
    chosen, params = ("", []) if flow_ids is None else (" and flow_id in (select unnest(?::bigint[]))", [sorted(map(int, flow_ids))])
    return {str(row["flow_id"]) for row in db.q_raw(
        "select flow_id from counterparty_copies where case_id=? and held is not null" + chosen, [case_id, *params])}


def note(case_id, flow_id):
    """Where the other party of this record is read from, or which ones its prints name."""
    rows = db.q_raw("""select n.account,n.name,n.held,s.filename,coalesce(r.source_row,n.record_no) source_row,
            case when i.account_value=n.account then i.account_column when i.card_value=n.account then i.card_column
                when i.joined_value<>'' and n.account<>'' then i.joined_column end at_column
        from counterparty_copies n join import_sources s on s.case_id=n.case_id and s.source_id=n.source_id
        left join import_records r on r.case_id=n.case_id and r.source_id=n.source_id and r.record_no=n.record_no
        left join import_identity_cells i on i.case_id=n.case_id and i.source_id=n.source_id and i.record_no=n.record_no and i.side='counter'
        where n.case_id=? and n.flow_id=?""", [case_id, int(flow_id)])
    if not rows or not (rows[0]["held"] or rows[0]["account"] or rows[0]["name"]):
        return None
    [row] = rows
    if row["held"]:
        parties = "、".join(" ".join(filter(None, party)) for party in json.loads(row["held"]))
        return f"同一笔的几份原件写的对方不是同一个（{parties}），定不出是哪一个。本行金额和方向照常计入，对方待判定。"
    cell = f"第 {row['at_column']} 列" if row["at_column"] else ""
    party = " ".join(filter(None, (row["account"], row["name"])))
    return f"对方「{party}」取自这一笔的原件 {row['filename']} 第 {row['source_row']} 行{cell}。"
