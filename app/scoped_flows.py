"""The effective records of chosen accounts or IDs, computed from those records alone.

``effective_flows`` and ``effective_visible_flows`` name the ends of a record by its typed endpoints, the card
map, the partial numbers and the spellings. A condition on such a name cannot reach the stored rows, so a
question about one account made the engine compute every record of the case first: seconds each, and more
memory than the interactive budget when a case has millions of them.

Whether a record is effective, and what each of its columns says, depends on the record itself, its own
links and the maps, never on which other records are asked for. So the same view text over fewer records
gives the same rows. Four table macros do that:

    effective_flows_among(case, ids)              the rows of effective_flows of the case with these IDs
    effective_flows_of(case, accounts)            those that name one of the accounts at either end or as own side
    effective_visible_flows_among(case, ids)      likewise of effective_visible_flows
    effective_visible_flows_of(case, accounts)
    account_flow_ids(case, accounts)              the IDs of the records that may name one of the accounts

An account's records are found by its number, a card that may be its own, a spelling or a partial number read
as either, or a typed endpoint. That may find too many (a card stated beside two accounts belongs to neither),
which the condition on the computed names then drops, but never too few. A new way for a record to be read on
an account must be added to ``_ACCOUNT_IDS`` with the view: tests/test_scoped_flows.py compares the two for
every account of its cases.

Nothing is kept between questions: each reads the tables as they stand.
"""
import re

from . import source_ledger


def among(case_id, ids, view="effective_flows"):
    """What to read in place of ``view`` when only these records are asked for."""
    return f"{view}_among({int(case_id)},[{','.join(str(int(item)) for item in ids)}])"


def of(case_id, accounts, view="effective_flows"):
    """What to read in place of ``view`` when only records naming one of these accounts are asked for."""
    listed = ",".join("'" + str(account).replace("'", "''") + "'" for account in accounts)
    return f"{view}_of({int(case_id)},[{listed}])"


def of_written(case_id, accounts):
    """``of``, less its condition on the names, with every record that writes at either end a number the
    accounts' records write as their own: a superset of both, for a reader that tells them apart itself."""
    listed = ",".join("'" + str(account).replace("'", "''") + "'" for account in accounts)
    return f"effective_flows_written({int(case_id)},[{listed}])"


# What the projection reads, by its text in db.py, and the few rows of it that the wanted records need.
_READERS = (
    ("(select * from card_account_aliases)", "(select * from picked_aliases)", 1),
    ("left join flow_source_card_projection c on", "left join picked_cards c on", 1),
    ("left join resolved_endpoints ", "left join picked_endpoints ", 3),
    ("left join resolution_entities ", "left join picked_entities ", 3),
    ("left join account_spellings ", "left join picked_spellings ", 3),
    ("left join account_partials ", "left join picked_partials ", 3),
)


def _scoped(projection_sql, reader):
    for text, picked, count in _READERS:
        if projection_sql.count(text) != count:
            raise RuntimeError(f"scoped_flows: the effective projection no longer reads {text!r} {count} time(s)")
        projection_sql = projection_sql.replace(text, picked)
    text = "from source_effective_flows f"
    if projection_sql.count(text) != 1:
        raise RuntimeError("scoped_flows: the effective projection no longer reads source_effective_flows once")
    return projection_sql.replace(text, f"from {reader} f")


# The numbers a record may state for the account, then the records that state one. Card relations are taken
# before their competition: a card that turns out to name nobody only brings records the condition drops.
_ACCOUNT_IDS = """asked as materialized (select distinct unnest(accounts::varchar[]) account
        ), asked_spelled as materialized (
          select account from asked
          union select s.raw from account_spellings s where s.case_id=cid and s.account in (select account from asked)
        ), asked_cards as materialized (
          select distinct own_card card from flow_source_cards
          where case_id=cid and own_account in (select account from asked_spelled)
        ), asked_named as materialized (
          select account from asked
          union select card from asked_cards
          union select s.account from account_spellings s where s.case_id=cid and s.raw in (select card from asked_cards)
          union select m.card from mirror_card_aliases m where m.case_id=cid and m.account in (select account from asked)
        ), asked_written as materialized (
          select account from asked_named
          union select s.raw from account_spellings s where s.case_id=cid and s.account in (select account from asked_named)
        ), wanted as materialized (
          select f.id from flows f where f.case_id=cid and (f.payer_account in (select account from asked_written)
            or f.payee_account in (select account from asked_written) or f.self_account in (select account from asked_written))
          union select p.flow_id from account_partials p where p.case_id=cid and p.account in (select account from asked_named)
          union select e.flow_id from resolved_endpoints e where e.case_id=cid and e.entity_id in (select account from asked)
          -- An end is blank for many reasons, so a blank "account" is looked for in every record.
          union select f.id from flows f where f.case_id=cid and '' in (select account from asked))"""
_NAMES_ASKED = ("payer_account in (select account from asked) or payee_account in (select account from asked)"
                " or self_account in (select account from asked)")


def _picked_sql(source_effective_sql):
    """The rows of every table that bear on the wanted records."""
    return f"""picked_flows as materialized (
          select f.* from flows f where f.case_id=cid and f.id in (select id from wanted)
        ), picked_endpoints as materialized (
          select e.* from resolved_endpoints e where e.case_id=cid and e.flow_id in (select id from wanted)
        ), picked_entities as materialized (
          select e.* from resolution_entities e
          where e.case_id=cid and e.entity_id in (select entity_id from picked_endpoints)
        ), picked_partials as materialized (
          select p.* from account_partials p where p.case_id=cid and p.flow_id in (select id from wanted)
        ), picked_numbers as materialized (
          select distinct unnest([payer_account,payee_account,self_account]) raw from picked_flows
        ), picked_spellings as materialized (
          select s.* from account_spellings s where s.case_id=cid and s.raw in (select raw from picked_numbers)
        ), picked_keys as materialized (
          -- Every number the card map can be asked for.
          select raw card from picked_numbers where raw is not null
          union select account from picked_spellings union select account from picked_partials
        ), picked_card_rows as materialized (
          select c.* from flow_source_cards c where c.case_id=cid and c.own_card in (
            select card from picked_keys
            union select s.raw from account_spellings s where s.case_id=cid and s.account in (select card from picked_keys))
        ), picked_bindings as materialized ({source_ledger.card_bindings_sql(cards="picked_card_rows")}
        ), picked_decided as materialized (
          select * from mirror_card_aliases where case_id=cid
        ), picked_aliases as materialized (
          -- The rows above hold every binding of a wanted card, so its competing accounts are all counted.
          select * from ({source_ledger.card_aliases_sql("picked_bindings", "picked_decided")})
          where card in (select card from picked_keys)
        ), picked_own_cards as materialized (
          select c.* from flow_source_cards c where c.case_id=cid and c.flow_id in (select id from wanted)
        ), picked_card_aliases as materialized ({
          source_ledger.source_card_aliases_sql("picked_flows", "picked_own_cards", "picked_endpoints")}
        ), picked_cards as materialized ({source_ledger.card_projection_sql("picked_flows", "picked_card_aliases")}
        ), picked_effective as materialized (select * from ({source_effective_sql("cid", rows="picked_flows")}))"""


def _qualified(connection, sql):
    """Name the stored tables by schema: a macro reads the names of whoever calls it, so that a caller's own
    ``with flows as`` would otherwise stand in for the table."""
    stored = {row[0] for row in connection.execute(
        "select table_name from information_schema.tables where table_schema='main'").fetchall()}
    if taken := stored & set(re.findall(r"\b(\w+)(?:\([\w,\s]*\))? as (?:materialized )?\(", sql)):
        raise RuntimeError(f"scoped_flows: names of stored tables are also defined in the query: {sorted(taken)}")
    return re.sub(r"\b(from|join)(\s+)(\w+)\b(?!\.)", lambda found: found[0] if found[3] not in stored
                  else f"{found[1]}{found[2]}main.{found[3]}", sql)


def install(connection, projection_sql, source_effective_sql):
    def macro(name, sql):
        connection.execute(f"create or replace macro {name} as table " + _qualified(connection, sql))

    macro("account_flow_ids(cid,accounts)", f"with {_ACCOUNT_IDS} select id from wanted")
    picked = _picked_sql(source_effective_sql)
    visible = f"""), picked_ledger as materialized (
          select l.* from source_ledger_index l where l.case_id=cid and l.flow_id in (select id from wanted)
        ), picked_visible as materialized ({
          source_ledger.source_visible_sql("picked_flows", "picked_ledger", "picked_cards", "picked_effective")})"""
    for view, rows, projection in (
            ("effective_flows", picked, _scoped(projection_sql, "picked_effective")),
            ("effective_visible_flows", picked[:-1] + visible,
             source_ledger.with_counter_sql(_scoped(projection_sql, "picked_visible"), "picked_endpoints"))):
        macro(f"{view}_among(cid,ids)",
              f"with wanted as materialized (select distinct unnest(ids::bigint[]) id), {rows} select * from ({projection})")
        macro(f"{view}_of(cid,accounts)", f"""with asked as (select unnest(accounts::varchar[]) account)
            select * from {view}_among(cid,(select list(id) from account_flow_ids(cid,accounts))) where {_NAMES_ASKED}""")
    macro("effective_flows_written(cid,accounts)", """with asked_ids as materialized (
          select id from account_flow_ids(cid,accounts)
        ), asked_numbers as materialized (
          select distinct self_account number from flows where case_id=cid and id in (select id from asked_ids)
        ), written as (
          select id from asked_ids
          union select f.id from flows f where f.case_id=cid and (f.payer_account in (select number from asked_numbers)
            or f.payee_account in (select number from asked_numbers))
        ) select * from effective_flows_among(cid,(select list(id) from written))""")
