"""Build both derived source indexes from the same bounded journal page."""
from . import native

# Below two full pages the original set queries avoid building the PK
# ranges. Even medium wallet journals have wide nested evidence: share
# the read before either index has to materialize that evidence twice.
_MIN_RECORDS = 2 * 4096


def ranges(connection, case_id, source_id):
    """Order the narrow primary keys once. Each inclusive range contains
    at most 4096 keys, including on sparse, zero and negative sequences."""
    yield from connection.execute("""select min(record_no),max(record_no),count(*) from (
            select record_no,row_number() over(order by record_no) n
            from import_records where case_id=? and source_id=?)
            group by (n-1)//4096 order by min(record_no)""", [case_id, source_id]).fetchall()


def numbers(connection, case_id, source_id, first, last, count):
    if last - first + 1 == count:
        return list(range(first, last + 1))
    return [r[0] for r in connection.execute("""select record_no from import_records
        where case_id=? and source_id=? and record_no between ? and ? order by record_no""",
        [case_id, source_id, first, last]).fetchall()]


def _blocks(connection, case_id, source_id, profile):
    from . import source_ledger, table_import
    unsupported = (None if profile in table_import.UNORIENTED_PROFILES else source_ledger.UNORIENTED_POLICY,
                   None if profile in table_import.SOURCE_OBSERVATION_PROFILES else source_ledger.SOURCE_OBSERVATION_POLICY)
    for first, last, count in ranges(connection, case_id, source_id):
        rows = connection.execute(f"""with page as materialized (
                select r.record_no,r.disposition='cancelled' cancelled,
                       json_extract_string(r.details_json,'$.{source_ledger.FIELD}') evidence
                from import_records r
                where r.case_id=? and r.source_id=? and r.record_no between ? and ?
                  and contains(r.details_json,'"{source_ledger.FIELD}"')
                  and exists(select 1 from import_members m where m.case_id=r.case_id
                    and m.source_id=r.source_id and m.member_path=r.member_path))
            select f.flow_id,p.cancelled,p.evidence from page p
            join flow_sources f on f.source_row=p.record_no
            where f.case_id=? and f.source_id=? and f.source_row between ? and ?
              and p.evidence is not null limit 4097""", [case_id, source_id, first, last] * 2).fetchall()
        if rows:
            result = native.core.ledger_index_page(rows, *unsupported) if len(rows) <= 4096 else None
            if result is not None:
                yield result
                continue
            # A page with an unusual encoding, or with many links per PK,
            # goes through the same versioned views as a standalone rebuild.
            page = [(case_id, source_id, numbers(connection, case_id, source_id, first, last, count))]
            source_ledger._ledger_pages(connection, page)
            source_ledger._card_pages(connection, page)


def _write(connection, case_id, entries, cards):
    if entries:
        connection.execute("""insert into source_ledger_index(case_id,flow_id,counter_account,counter_name,counter_bank)
            select ?,id,max(account),max(name),max(bank) from (
                select unnest(?::bigint[]) id,unnest(?::varchar[]) account,
                       unnest(?::varchar[]) as name,unnest(?::varchar[]) bank)
            group by id on conflict(case_id,flow_id) do update set
                counter_account=greatest(source_ledger_index.counter_account,excluded.counter_account),
                counter_name=greatest(source_ledger_index.counter_name,excluded.counter_name),
                counter_bank=greatest(source_ledger_index.counter_bank,excluded.counter_bank)""",
            [case_id, *map(list, zip(*entries))])
    if cards:
        connection.execute("""insert into flow_source_cards(case_id,flow_id,role,own_account,own_card)
            select distinct ?,unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::varchar[])
            on conflict(case_id,flow_id,role,own_account,own_card) do nothing""",
            [case_id, *map(list, zip(*cards))])


def refresh(connection, case_id, source_id):
    """Caller has already emptied the posting index for a full rebuild.
    A source-only append merges into both existing indexes as before."""
    if not native.core:
        return False
    scope = " where case_id=?" if case_id is not None else ""
    params = [case_id] if case_id is not None else []
    if source_id is not None:
        scope += " and source_id=?"
        params.append(source_id)
    n, = connection.execute("select count(*) from import_records" + scope, params).fetchone()
    if n < _MIN_RECORDS:
        return False
    from . import table_import
    from .table_cancellation_links import active_support_sql
    if source_id is None:
        connection.execute("delete from flow_source_cards" + scope, params)
    sources = connection.execute(f"""select case_id,source_id,parser_version from import_sources p
        {scope} {"and" if scope else "where"} {active_support_sql("p")}
        order by case_id,source_id""", params).fetchall()
    for cid, sid, profile in sources:
        if profile not in table_import.SOURCE_LEDGER_PROFILES:
            continue
        for entries, cards in _blocks(connection, cid, sid, profile):
            _write(connection, cid, entries, cards)
    return True
