"""The effective records of chosen accounts or IDs, computed from those records alone.

``effective_flows`` and ``effective_visible_flows`` name the ends of a record by its typed endpoints, the card
map, the partial numbers and the spellings. A condition on such a name cannot reach the stored rows, so a
question about one account made the engine compute every record of the case first: seconds each, and more
memory than the interactive budget when a case has millions of them.

Whether a record is effective, and what each of its columns says, depends on the record itself, its own
links and the maps, never on which other records are asked for. So the same view text over fewer records
gives the same rows. Table macros do that:

    effective_flows_among(case, ids)              the rows of effective_flows of the case with these IDs
    effective_visible_flows_among(case, ids)      likewise of effective_visible_flows
    visible_flow_rows(case, ids)                  the same, by the name the pages of the ledger read it under
    account_flow_ids(case, accounts)              the IDs of the records that may name one of the accounts

``of`` and ``of_written`` write the reading of whole accounts with them, for whoever puts it in a query.

An account's records are found by its number, a card that may be its own, a spelling or a partial number read
as either, a typed endpoint, a number proved one ledger with it, or the ends of the leg it repeats. That may find too many (a card stated beside two accounts belongs to neither),
which the condition on the computed names then drops, but never too few. A new way for a record to be read on
an account must be added to ``_ACCOUNT_IDS`` with the view: tests/test_scoped_flows.py compares the two for
every account of its cases.

Nothing is kept between questions: each reads the tables as they stand.
"""
import os
import re

from . import counterparty_copies, source_ledger

# Reading records alone finds them first and then looks each table up for them: past this share of the case,
# reading the case whole costs no more.
LARGEST_SHARE = 1 / 3
# A question about the computed names of every record is put to so many records at a time (``found``).
LARGEST_PART = 600_000
# More accounts than this are looked for in every record instead (``found_of``): ``of`` writes each into the query.
MANY_ACCOUNTS = 2_000


def _listed(accounts):
    return "[" + ",".join("'" + str(account).replace("'", "''") + "'" for account in accounts) + "]::varchar[]"


def _whole(case_id, accounts, view):
    """The case's rows of ``view``, when the accounts hold too much of it to be read alone; else None."""
    from . import db
    [held] = db.q_raw("""select (select count(*) from account_flow_ids(?,?)) wanted,
        (select count(*) from flows where case_id=?) records""", [case_id, list(accounts), case_id])
    if held["wanted"] <= held["records"] * LARGEST_SHARE:
        return None
    return f"{db.case_flows(case_id) if view == 'effective_flows' else view} where case_id={int(case_id)}"


def laid_out():
    """Whether this read has the case's rows in tables of the views' names (``case_book``): those are read as they are."""
    from . import db
    return "effective_flows" in db.snapshot_tables()


def among(case_id, ids, view="effective_flows"):
    """What to read in place of ``view`` when only these records are asked for."""
    return f"{view}_among({int(case_id)},[{','.join(str(int(item)) for item in ids)}]::bigint[])"


def of(case_id, accounts, view="effective_flows", ids=()):
    """What to read in place of ``view`` when only the records naming one of these accounts at either end or as
    own side are asked for, and those with these IDs."""
    case, listed, extra = int(case_id), _listed(accounts), ",".join(str(int(item)) for item in ids)
    named = " or ".join(f"{end} in (select unnest({listed}))" for end in ("payer_account", "payee_account", "self_account"))
    if extra:
        named += f" or id in ({extra})"
    if laid_out():
        return f"(select * from {view} where case_id={case} and ({named}))"
    if whole := _whole(case_id, accounts, view):
        return f"(select * from {whole} and ({named}))"
    wanted = f"select id from account_flow_ids({case},{listed})" + (f" union select unnest([{extra}]::bigint[])" if extra else "")
    return f"(select * from {view}_among({case},(select list(id) from ({wanted}))) where {named})"


def of_written(case_id, accounts):
    """``of``, less its condition on the names, with every record that writes at either end a number the
    accounts' records write as their own: a superset of both, for a reader that tells them apart itself."""
    if whole := _whole(case_id, accounts, "effective_flows"):
        return f"(select * from {whole})"
    return f"effective_flows_written({int(case_id)},{_listed(accounts)})"


# Every relation that can replace an end or supply a display value. A resolution entity needs
# an endpoint, a card binding needs a source card or a judgment, and a standing ledger needs
# a row of its underlying table. Test the whole case, never just the numbers of the page.
_MAPPING_TABLES = ("counterparty_copies", "resolved_endpoints", "flow_source_cards", "card_accounts",
                   "mirror_card_aliases", "mirror_card_ends", "account_spellings", "account_partials",
                   "own_transfers", "ledger_identities", "ledger_leg_folds")
_MAPPED = " union all ".join(f"select 1 from {name} where case_id=$1" for name in _MAPPING_TABLES)


class _CounterIds(str):
    """One bounded exact-counter result. Only a routing hint, never a substitute for the snapshot checks."""

    __slots__ = ()


def bounded_counter(ids):
    """Only an exact filter's single, small counted block, including an empty match."""
    from .funds_projection import _COUNTED_BY_IDS
    return isinstance(ids, _CounterIds) and (ids == "[]" or ids.count(",") < min(_COUNTED_BY_IDS, LARGEST_PART))


def _fits_one_part(case_id):
    from . import db
    [size] = db.q_raw("select count(*) n from flows where case_id=?", [case_id])
    return size["n"] <= LARGEST_PART


def plain_listing(case_id, *, ids=None):
    """Can this snapshot read every record as both visible and financial, with no account lookups?

    source_effective_sql only removes cancellations, paired reversals, nonfinancial ledger
    records and currency copies. Use the ledger's own test for a possible copy. A restored
    case without a journal still has to pass every other test. Keep no answer across reads.
    """
    from . import db
    if not db.in_read_snapshot() or db.snapshot_tables() or os.environ.get("FUNDS_TRACE_PLAIN_LISTING", "1") != "1":
        return False
    # Other projected filters have the same selection SQL once found() has run.
    # Keep their previous whole-case limit. An unfiltered page needs no ID block.
    if ids is not None and not bounded_counter(ids) and not _fits_one_part(case_id):
        return False
    if db.q_raw(f"""select 1 from import_records where case_id=$1 and disposition='cancelled'
            union all select 1 from case_reversals where case_id=$1 and paired
            union all select 1 from source_ledger_index where case_id=$1
            union all {_MAPPED} limit 1""", [case_id]):
        return False
    return source_ledger.settled_flows_sql(case_id) == "flows"


def plain_page_sql():
    """The columns of effective_visible_flows when plain_listing holds. Keep cells as written
    for raw and display values even where the placeholder rule clears an account key."""
    from . import db
    payer, payee = db.account_keys_sql(unmapped=True)
    return f"""select f.* exclude(payer_account,payee_account,self_account,payer_bank,payee_bank),
        '' source_counter_account,'' source_counter_name,'' source_counter_bank,'' source_own_card,
        {payer} payer_account,{payee} payee_account,f.self_account,f.payer_bank,f.payee_bank,
        f.payer_account raw_payer_account,f.payee_account raw_payee_account,f.self_account raw_self_account,
        null::varchar self_source_card,f.payer_account payer_display_account,f.payee_account payee_display_account,
        f.self_account self_display_account,null::varchar payer_card,null::varchar payee_card,null::varchar self_card,
        null::varchar payer_source_account,null::varchar payee_source_account,null::varchar self_source_account,
        null::varchar payer_card_state,null::varchar payee_card_state,null::varchar self_card_state,
        null::varchar resolution_policy,null::varchar own_transfer,'' source_counter_id
        from flows f where f.case_id=? and f.id in (select unnest(?::bigint[]))"""


# Only the legacy exact counter filter from visible_selection. An additional condition or a
# change of its counted/aside split goes through the general reader.
_EXACT_COUNTER = (
    "select string_agg(id,',') filter (where counted) counted,string_agg(id,',') filter (where not counted) aside\n"
    "        from (select id,coalesce((case_id = ? and ((payer_account = ? or payee_account = ?) or '' = ? or '' = ?)),"
    "false) counted from {flows} as flows where case_id = ? and ((payer_account = ? or payee_account = ?) "
    "or source_counter_account = ? or source_counter_id = ?))")

_RAW_COUNTER = "from flows where case_id=? and (payer_account=? or payee_account=?)"


def _counter_block(case_id, query, params):
    """An exact, nonempty key can only lose raw matches when placeholder ends are blanked.

    Prove an upper bound in the same read before materializing even the narrow matches.
    A dense number keeps the original part-by-part reader, even if it is a placeholder.
    """
    from . import counterparty, db
    from .funds_projection import _COUNTED_BY_IDS
    raw = [case_id, params[1], params[1]]
    [size] = db.q_raw(f"""select n,{counterparty.sql_is_placeholder('asked')} placeholder
        from (select count(*) n {_RAW_COUNTER}), (select ?::varchar asked)""", [*raw, params[1]])
    # Above the old case limit, only take a block small enough to count by ID.
    if size["n"] > LARGEST_PART or (size["n"] > _COUNTED_BY_IDS and not _fits_one_part(case_id)):
        return None
    if size["placeholder"]:
        # Its own side may still keep a placeholder. Ask the original question of both actual keys.
        payer, payee = db.account_keys_sql(unmapped=True)
        source = f"""(with matches as materialized (
            select case_id,id,payer_account,payee_account,self_account,payer_name,payee_name,self_name
            {_RAW_COUNTER})
            select case_id,id,{payer} payer_account,{payee} payee_account,
                '' source_counter_account,'' source_counter_id from matches f)"""
        [part] = db.q_raw(query.replace("{flows}", source), [*params[:5], *raw, *params[5:]])
    else:
        # No raw end equal to this value can be cleared. Both source-only keys are empty.
        [part] = db.q_raw(f"select string_agg(id,',') counted,null::varchar aside {_RAW_COUNTER}", raw)
    if size["n"] <= _COUNTED_BY_IDS:
        part["counted"] = _CounterIds(part["counted"] or "")
    return [part]


def found(case_id, query, params, view="effective_visible_flows"):
    """The rows of ``query`` over every record of the case, one part of the case after another: ``{flows}`` in it
    stands for the rows of ``view`` of the part.

    Projecting all records of a large case at once holds most of the interactive budget, however few of them
    are wanted. What a record states does not depend on the others, so neither does which part it is found in."""
    from . import db
    if (view == "effective_visible_flows" and query == _EXACT_COUNTER and len(params) == 10
            and isinstance(params[1], str) and params[1] and params == [case_id, *([params[1]] * 4)] * 2
            and plain_listing(case_id)):
        if (block := _counter_block(case_id, query, params)) is not None:
            return block
    rows = []
    for flows in _parts(case_id, view):
        rows += db.q_raw(query.replace("{flows}", flows), params)
    return rows


def found_of(case_id, accounts, queries):
    """The rows of every ``(query, params)`` over the records naming one of the accounts (``of``), read part by part
    (``found``) where they hold too much of the case to be read alone.

    One query after another: the engine projects the records once for each place that reads them, and two at a time of
    the largest part do not fit into the interactive budget."""
    from . import db
    view = "effective_flows"
    many = len(accounts) > MANY_ACCOUNTS or _whole(case_id, accounts, view)
    parts = [of(case_id, accounts)] if laid_out() or not many else _parts(case_id, view)
    return [row for query, params in queries for flows in parts for row in db.q_raw(query.replace("{flows}", flows), params)]


def _parts(case_id, view):
    """What to read ``view`` from to have every record of the case, one part after another."""
    from . import db
    case = int(case_id)
    [records] = db.q_raw("select count(*) n from flows where case_id=?", [case])
    if records["n"] <= LARGEST_PART:
        return [db.case_flows(case) if view == "effective_flows" else f"(select * from {view} where case_id={case})"]
    parts = []
    for part in db.q_raw(f"""select min(id) first,max(id) last from (
            select id,ntile({-(-records["n"] // LARGEST_PART)}) over (order by id) part from flows where case_id=?)
            group by part order by part""", [case]):
        ids = f"(select list(id) from flows where case_id={case} and id between {part['first']} and {part['last']})"
        parts.append(f"{view}_among({case},{ids})")
    return parts


def listed(parts):
    """One parameter for ``unnest(?::bigint[])`` from the comma-separated ids that ``found`` read, part by part.

    As text: of a million ids it takes the engine a tenth of the time to write and Python none to hold."""
    parts = tuple(parts)
    if len(parts) == 1 and isinstance(parts[0], _CounterIds):
        return _CounterIds(f"[{parts[0]}]")
    return "[" + ",".join(filter(None, parts)) + "]"


# What the projection reads, by its text in db.py, and the few rows of it that the wanted records need.
_READERS = (
    ("(select * from card_account_aliases)", "(select * from picked_aliases)", 1),
    ("left join flow_source_card_projection c on", "left join picked_cards c on", 1),
    ("left join resolved_endpoints ", "left join picked_endpoints ", 3),
    ("left join resolution_entities ", "left join picked_entities ", 3),
    ("left join account_spellings ", "left join picked_spellings ", 3),
    ("left join account_partials ", "left join picked_partials ", 3),
    ("left join mirror_card_ends ", "left join picked_card_ends ", 2),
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
_ACCOUNT_IDS = """asked as materialized (
          -- With every number proved one ledger with an account asked for (account_identity).
          select distinct unnest(accounts::varchar[]) account
          union select l.member from standing_ledger_identities l
            where l.case_id=cid and l.ledger in (select unnest(accounts::varchar[]))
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
          union select j.card from card_accounts j where j.case_id=cid and j.account in (select account from asked)
          union select m.card from mirror_card_aliases m where m.case_id=cid and m.account in (select account from asked)
        ), asked_written as materialized (
          select account from asked_named
          union select s.raw from account_spellings s where s.case_id=cid and s.account in (select account from asked_named)
        ), wanted as materialized (
          -- A party another print of the posting names (counterparty_copies).
          select n.flow_id id from counterparty_copies n where n.case_id=cid and n.account in (select account from asked_written)
          union select f.id from flows f where f.case_id=cid and (f.payer_account in (select account from asked_written)
            or f.payee_account in (select account from asked_written) or f.self_account in (select account from asked_written))
          union select p.flow_id from account_partials p where p.case_id=cid and p.account in (select account from asked_named)
          union select m.flow_id from mirror_card_ends m where m.case_id=cid and m.account in (select account from asked)
          union select e.flow_id from resolved_endpoints e where e.case_id=cid and e.entity_id in (select account from asked)
          -- A record counted with another as one leg has the ends that one states.
          union select l.flow_id from standing_ledger_leg_folds l where l.case_id=cid
            and (l.payer in (select account from asked) or l.payee in (select account from asked))
          -- An end is blank for many reasons, so a blank "account" is looked for in every record.
          union select f.id from flows f where f.case_id=cid and '' in (select account from asked))"""


# What the maps, the cards and db.py's source_effective_sql read of a record. That text fails to bind when it needs more.
_READ_AGAIN = ",".join("f." + name for name in (
    "case_id", "id", "payer_account", "payee_account", "self_account", "self_name", "currency", "amount"))
_WANTED_FLOWS = "(select * from flows where case_id=cid and id in (select id from {}))"


def _picked_sql(source_effective_sql):
    """The rows of every table that bear on the wanted records.

    What is read more than once is held in the columns those readings need, never as whole records: the records
    and their endpoints stream through the projection as those of the whole case do (_WANTED_FLOWS)."""
    return f"""picked_flows as materialized (
          select {_READ_AGAIN} from flows f where f.case_id=cid and f.id in (select id from wanted)
        ), picked_endpoints as not materialized (
          select e.* from resolved_endpoints e where e.case_id=cid and e.flow_id in (select id from wanted)
        ), picked_entities as materialized (
          select e.* from resolution_entities e
          where e.case_id=cid and e.entity_id in (select entity_id from picked_endpoints)
        ), picked_partials as materialized (
          select p.* from account_partials p where p.case_id=cid and p.flow_id in (select id from wanted)
        ), picked_card_ends as materialized (
          select m.* from mirror_card_ends m where m.case_id=cid and m.flow_id in (select id from wanted)
        ), picked_numbers as materialized (
          select distinct unnest([payer_account,payee_account,self_account]) raw from picked_flows
          union select n.account from counterparty_copies n where n.case_id=cid and n.flow_id in (select id from wanted)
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
        ), picked_judged as materialized (
          select j.* from card_accounts j where j.case_id=cid and j.card in (select card from picked_keys)
        ), picked_bindings as materialized ({
          source_ledger.card_bindings_sql(cards="picked_card_rows", judged="picked_judged")}
        ), picked_decided as materialized (
          select * from mirror_card_aliases where case_id=cid
        ), picked_aliases as materialized (
          -- The rows above hold every binding of a wanted card, so its competing accounts are all counted.
          select * from ({source_ledger.card_aliases_sql("picked_bindings", "picked_decided")})
          where card in (select card from picked_keys)
        ), picked_own_cards as materialized (
          select c.* from flow_source_cards c where c.case_id=cid and c.flow_id in (select id from wanted)
        ), picked_cards as materialized ({
          source_ledger.card_projection_sql("picked_flows", "picked_own_cards", "picked_endpoints")}
        ), picked_effective as materialized (
          select case_id,id,currency from ({source_effective_sql("cid", rows="picked_flows")}))"""


def qualified(connection, sql):
    """Name the stored tables by schema: a macro reads the names of whoever calls it, so that a caller's own
    ``with flows as`` would otherwise stand in for the table."""
    stored = {row[0] for row in connection.execute(
        "select table_name from information_schema.tables where table_schema='main'").fetchall()}
    if taken := stored & set(re.findall(r"\b(\w+)(?:\([\w,\s]*\))? as (?:(?:not )?materialized )?\(", sql)):
        raise RuntimeError(f"scoped_flows: names of stored tables are also defined in the query: {sorted(taken)}")
    return re.sub(r"\b(from|join)(\s+)(\w+)\b(?!\.)", lambda found: found[0] if found[3] not in stored
                  else f"{found[1]}{found[2]}main.{found[3]}", sql)


def visible_original(case_id, flow_id):
    """Check visibility of one original without deriving all display fields.

    A decision changing the original, canvas or scope must be tested again
    independently after file I/O. No membership result is cached.
    """
    from . import db
    if not -(1 << 63) <= flow_id < (1 << 63):
        return False
    with db.brief_reading():
        cancelled = db.q_raw("select 1 from import_records where case_id=? and disposition='cancelled' limit 1", [case_id])
        table = "visible_original_with_cancellations" if cancelled else "visible_original_without_cancellations"
        return len(db.q_raw(f"select id from {table}(?,?)", [case_id, flow_id])) == 1


def install(connection, projection_sql, source_effective_sql):
    def macro(name, sql):
        connection.execute(f"create or replace macro {name} as table " + qualified(connection, sql))

    macro("account_flow_ids(cid,accounts)", f"with {_ACCOUNT_IDS} select id from wanted")
    # Presence of an ID in the visible source relation cannot depend on
    # display-name joins. Keep the ledger-only, paired and currency-copy
    # exceptions in the same predicates as the ordinary full view.
    for variant, cancel in (("with", True), ("without", False)):
        macro(f"visible_original_{variant}_cancellations(cid,fid)", f"""
            with wanted as materialized (select fid::bigint id),
            picked_flows as materialized (select {_READ_AGAIN} from flows f where f.case_id=cid and f.id=fid),
            picked_effective as materialized (select case_id,id from
              ({source_effective_sql("cid", rows="picked_flows", cancellations=cancel)}))
            select f.id from picked_flows f
            left join source_ledger_index l on l.case_id=f.case_id and l.flow_id=f.id
            where {source_ledger._visible_condition("picked_effective")}""")
    picked = _picked_sql(source_effective_sql)
    visible = f"""picked_ledger as materialized (
          select l.* from source_ledger_index l where l.case_id=cid and l.flow_id in (select id from wanted))"""
    for view, rows, projection in (
            ("effective_flows", picked, _scoped(projection_sql, f"""(select f.* replace(e.currency as currency)
                from {counterparty_copies.filled(_WANTED_FLOWS.format("picked_effective"))} f join picked_effective e on e.case_id=f.case_id and e.id=f.id)""")),
            ("effective_visible_flows", f"{picked}, {visible}", source_ledger.with_counter_sql(_scoped(
                projection_sql, f"({source_ledger.source_visible_sql(_WANTED_FLOWS.format('wanted'), 'picked_ledger', 'picked_effective', case='cid')})"),
                "picked_endpoints"))):
        macro(f"{view}_among(cid,ids)",
              f"with wanted as materialized (select distinct unnest(ids::bigint[]) id), {rows} select * from ({projection})")
    macro("visible_flow_rows(cid,ids)", "select * from effective_visible_flows_among(cid,ids)")
    macro("effective_flows_written(cid,accounts)", """with asked_ids as materialized (
          select id from account_flow_ids(cid,accounts)
        ), asked_numbers as materialized (
          select distinct self_account number from flows where case_id=cid and id in (select id from asked_ids)
        ), written as (
          select id from asked_ids
          union select f.id from flows f where f.case_id=cid and (f.payer_account in (select number from asked_numbers)
            or f.payee_account in (select number from asked_numbers))
        ) select * from effective_flows_among(cid,(select list(id) from written))""")
