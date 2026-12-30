"""Source ledger observations, distinct from economic transfer conclusions."""
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal, localcontext
from functools import cache
import hashlib
import json
import os
import re
import tempfile

import duckdb

from . import code_identity, db, native, table_direction_recheck
from .money import money_decimal

POLICY = "source-ledger-observations-v1"
UNORIENTED_POLICY = "source-ledger-unoriented-v1"
SOURCE_OBSERVATION_POLICY = "source-ledger-unoriented-v2"
FIELD = "source_ledger_evidence"
MAX_BYTES = 8 * 1024 * 1024
_COMMIT_CHUNK = 128
FLOW_FIELDS = ("trade_no", "trade_time", "payer_name", "payer_account", "payer_bank", "payee_name",
               "payee_account", "payee_bank", "amount", "balance", "currency", "summary", "channel",
               "self_account", "self_name", "trade_time_utc", "trade_time_original", "trade_time_offset")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def capture(fields, *, amount, balance, currency, source_currency, stamp, direction, raw_direction,
            card, issues, signed, mode, reported_status, before=None, zoned=None, allow_unoriented=False,
            allow_source_observation=False, original_direction=""):
    """Capture already validated source roles; a label never assigns net effect."""
    unoriented = (allow_unoriented and mode == "B" and amount is not None and amount >= 0
                  and not raw_direction and not any(fields.get("counter_" + key) for key in ("account", "name", "bank"))
                  and set(issues) == {"missing_direction"} and stamp is not None and bool(source_currency))
    source_observation = (allow_source_observation and mode == "B" and amount is not None and amount >= 0
        and direction not in {"in", "out"} and bool(issues) and set(issues) <= {"missing_direction", "invalid_direction"}
        and stamp is not None and bool(source_currency))
    unoriented = unoriented or source_observation
    if amount is None or not fields.get("self_account") or direction not in {"in", "out"} and not unoriented:
        return None
    if not unoriented and fields["self_account"] != fields.get("payer_account" if direction == "out" else "payee_account"):
        # The unresolved original stays in the import journal without a typed posting.
        return None
    errors = set(issues)
    allowed = {"negative_amount", "unknown_status", "balance_amount_conflict", "balance_direction_conflict",
               "sign_direction_conflict"}
    valid = stamp is not None and not (errors - allowed)
    financial = valid and not errors and amount != 0
    ledger = unoriented or valid and amount <= 0 and not financial
    row = {key: fields.get(key) or "" for key in FLOW_FIELDS if key not in {
        "trade_time", "amount", "balance", "currency", "trade_time_utc", "trade_time_original", "trade_time_offset"}}
    row.update(trade_time=stamp.isoformat(sep=" ") if stamp else None,
               amount=format(amount if ledger else abs(amount), ".2f"),
               balance=format(balance, ".2f") if balance is not None else None,
               currency=source_currency if ledger else currency,
               trade_time_utc=None, trade_time_original=None, trade_time_offset=None)
    if unoriented:
        for side in ("payer", "payee"):
            for field in ("account", "name", "bank"):
                row[side + "_" + field] = ""
    if zoned:
        row.update({key: value.isoformat(sep=" ") if isinstance(value, datetime) else value for key, value in zoned.items()})
    result = {"policy": SOURCE_OBSERVATION_POLICY if source_observation else UNORIENTED_POLICY if unoriented else POLICY, "kind": "ledger" if ledger else "financial" if financial else "context", "header_scope": 0,
              "row": row, "signed_amount": format(amount, ".2f"), "source_currency": source_currency,
              "source_direction": raw_direction, "direction": "unknown" if unoriented else direction, "own_card": card,
              "reported_status": reported_status or "unknown", "issues": sorted(errors),
              "balance_before": format(before, ".2f") if before is not None else None}
    if source_observation:
        result["source_direction"] = original_direction
        result["counterparty"] = {key: fields.get("counter_" + key) or "" for key in ("account", "name", "bank")}
    encoded = native.statement_json(result, sort_keys=True)
    if len(encoded.encode("utf-8")) > MAX_BYTES:
        raise ValueError("来源记账语义超出单条处理范围")
    return encoded


def validate(encoded):
    """Validate the package boundary before using a persisted source snapshot."""
    if not isinstance(encoded, str) or len(encoded.encode("utf-8")) > MAX_BYTES:
        raise ValueError("来源记账语义无效")
    value = json.loads(encoded)
    source_observation = isinstance(value, dict) and value.get("policy") == SOURCE_OBSERVATION_POLICY
    has_direction_heading = isinstance(value, dict) and "direction_heading" in value
    has_direction_literal = isinstance(value, dict) and "direction_literal" in value
    fields = {"policy", "kind", "row", "signed_amount", "source_currency", "header_scope",
              "source_direction", "direction", "own_card", "reported_status", "issues", "balance_before"}
    if source_observation:
        fields.add("counterparty")
    if has_direction_heading:
        fields.add("direction_heading")
    if has_direction_literal:
        fields.add("direction_literal")
    if (not isinstance(value, dict) or set(value) != fields
            or has_direction_heading and has_direction_literal
            or value["policy"] not in {POLICY, UNORIENTED_POLICY, SOURCE_OBSERVATION_POLICY} or value["kind"] not in {"ledger", "financial", "context"}
            or type(value["header_scope"]) is not int or value["header_scope"] < 1
            or value["direction"] not in ({"unknown"} if value["policy"] in {UNORIENTED_POLICY, SOURCE_OBSERVATION_POLICY} else {"in", "out"}) or not isinstance(value["issues"], list)
            or any(not isinstance(item, str) for item in value["issues"])):
        raise ValueError("来源记账语义无效")
    row = value["row"]
    unoriented = value["policy"] in {UNORIENTED_POLICY, SOURCE_OBSERVATION_POLICY}
    if source_observation and (not isinstance(value["counterparty"], dict)
            or set(value["counterparty"]) != {"account", "name", "bank"}
            or any(not isinstance(item, str) for item in value["counterparty"].values())):
        raise ValueError("来源对方字段无效")
    if (not isinstance(row, dict) or set(row) != set(FLOW_FIELDS)
            or any(not isinstance(item, str) for key, item in row.items() if key not in {
                "trade_time", "balance", "trade_time_utc", "trade_time_original", "trade_time_offset"})
            or not row["self_account"]
            or not unoriented and row["self_account"] != row["payer_account" if value["direction"] == "out" else "payee_account"]
            or any(not isinstance(value[key], str) for key in ("signed_amount", "source_currency", "source_direction",
                                                            "own_card", "reported_status"))):
        raise ValueError("来源记账字段无效")
    for key in ("trade_time", "balance", "trade_time_utc", "trade_time_original", "trade_time_offset"):
        if row[key] is not None and not isinstance(row[key], str):
            raise ValueError("来源记账字段无效")
    if value["balance_before"] is not None and not isinstance(value["balance_before"], str):
        raise ValueError("来源余额无效")
    signed = money_decimal(value["signed_amount"])
    canonical = money_decimal(row["amount"])
    allowed_direction_issues = {"missing_direction", "invalid_direction"} if source_observation else {"missing_direction"}
    if unoriented and (value["kind"] != "ledger" or signed < 0 or not source_observation and value["source_direction"]
            or not value["issues"] or set(value["issues"]) - allowed_direction_issues or not value["source_currency"]
            or any(row[side + "_" + field] for side in ("payer", "payee") for field in ("account", "name", "bank"))):
        raise ValueError("未知方向来源记账字段无效")
    if value["kind"] == "ledger" and (signed > 0 and not unoriented or canonical != signed or row["currency"] != value["source_currency"]):
        raise ValueError("来源记账符号或币种不一致")
    if value["kind"] == "financial" and (canonical <= 0 or canonical != abs(signed) or value["issues"]):
        raise ValueError("有效交易与来源金额或校验结论不一致")
    if value["source_currency"] and row["currency"] != value["source_currency"]:
        raise ValueError("来源币种与保留分录不一致")
    if value["kind"] == "ledger" and set(value["issues"]) - {
            "negative_amount", "unknown_status", "balance_amount_conflict", "balance_direction_conflict",
            "sign_direction_conflict", *(allowed_direction_issues if unoriented else set())}:
        raise ValueError("存在未解决的来源字段冲突")
    from . import table_amount_sign, table_import
    if unoriented and table_import._enum(value["source_direction"]) in table_import._IN | table_import._OUT:
        raise ValueError("已识别方向不能声明为未知")
    directions = table_import._IN if value["direction"] == "in" else table_import._OUT
    if has_direction_heading:
        declared = table_direction_recheck.directions(value["direction_heading"]).get(value["source_direction"])
        if value["policy"] != POLICY or value["kind"] != "financial" or value["direction"] != declared:
            raise ValueError("来源收付标题与记账方向不一致")
    elif has_direction_literal:
        proof = value["direction_literal"]
        if (value["policy"] != POLICY or value["kind"] not in {"financial", "context"} or signed <= 0
                or value["header_scope"] != 1 or value["direction"] != "in" or value["source_direction"] != "存款"
                or not isinstance(proof, dict) or set(proof) != {"policy", "column", "column_index"}
                or proof["policy"] != table_import.DEPOSIT_DIRECTION_POLICY
                or not isinstance(proof["column"], str) or table_import._norm(proof["column"]) not in table_import.DEPOSIT_DIRECTION_HEADINGS
                or type(proof["column_index"]) is not int or not 1 <= proof["column_index"] <= table_import.MAX_COLUMNS):
            raise ValueError("来源存款字面与记账方向不一致")
    elif (not unoriented and table_import._enum(value["source_direction"]) not in directions
            and table_amount_sign.flag_word(table_import._enum(value["source_direction"]), beside=True) != value["direction"]):
        # F6: a writing whose meaning is unique (存, 来账, 借（支出）) states its direction too.
        raise ValueError("来源标注方向不一致")
    if value["source_currency"] and value["source_currency"] not in table_import._ISO_CURRENCIES:
        raise ValueError("来源币种无效")
    for item in (row["balance"], value["balance_before"]):
        if item is not None:
            money_decimal(item)
    if value["kind"] != "context" and row["trade_time"] is None:
        raise ValueError("来源记账时间缺失")
    for key in ("trade_time", "trade_time_utc"):
        if row[key] is not None and datetime.fromisoformat(row[key]).tzinfo is not None:
            raise ValueError("来源壁钟与UTC瞬间须分别保留")
    for key in ("trade_time_utc", "trade_time_original", "trade_time_offset"):
        if row[key] is not None and not isinstance(row[key], str):
            raise ValueError("来源记账时间无效")
    return value


def _profiles(*, unoriented=False, extended=False):
    from . import table_import
    profiles = table_import.SOURCE_OBSERVATION_PROFILES if extended else table_import.UNORIENTED_PROFILES if unoriented else table_import.SOURCE_LEDGER_PROFILES
    return ",".join("'" + item + "'" for item in sorted(profiles))


def _eligible_source():
    from .table_cancellation_links import active_support_sql
    return f"p.parser_version in ({_profiles()}) and {active_support_sql('p')}"


def _ledger_records_sql(*, page=False):
    """Use the same active sources, members and parser permissions for both readers."""
    eligible = f"""_ledger_active_sources as materialized (
            select p.case_id,p.source_id,p.parser_version from import_sources p
            where {"p.case_id=? and p.source_id=? and" if page else ""}
                {_eligible_source()}
        )"""
    inputs = f"""from import_records r join _ledger_active_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        where contains(r.details_json,'"{FIELD}"')"""
    evidence, profile = f"json_extract_string(r.details_json,'$.{FIELD}')", "p.parser_version"
    if page:
        # Extract the inner evidence once. Keep the rest of the original
        # journal out of both the policy checks and the ordered payload.
        query = f"""with {eligible}, _current_page as materialized (
            select r.record_no,r.member_path,m.sha256 member_sha256,r.source_row,r.disposition,
                   p.parser_version,{evidence} ledger_evidence
            {inputs} and r.case_id=? and r.source_id=? and r.record_no between ? and ?)
            select record_no,member_path,member_sha256,source_row,disposition,ledger_evidence
            from _current_page where"""
        evidence, profile = "ledger_evidence", "parser_version"
    else:
        query = f"""with {eligible}
        select r.*,{evidence} ledger_evidence,m.sha256 member_sha256 {inputs} and"""
    return query + f""" {evidence} is not null
          and (json_extract_string({evidence},'$.policy')<>'{UNORIENTED_POLICY}'
               or {profile} in ({_profiles(unoriented=True)}))
          and (json_extract_string({evidence},'$.policy')<>'{SOURCE_OBSERVATION_POLICY}'
               or {profile} in ({_profiles(extended=True)}))"""


def install_source_views(connection):
    connection.execute("create or replace view source_ledger_records as " + _ledger_records_sql())
    connection.execute("""create table if not exists source_ledger_index (
        case_id bigint not null,flow_id bigint not null,primary key(case_id,flow_id))""")
    # Which way the own ledger booked a move inside one account (own_transfers.py).
    connection.execute("""create table if not exists own_transfers (
        case_id bigint not null,flow_id bigint not null,direction varchar not null,
        own boolean not null,primary key(case_id,flow_id))""")
    # The program that found each case's, the rows it found them from and what it stored (own_transfers.refresh).
    connection.execute("""create table if not exists own_transfer_marks (
        case_id bigint primary key,program varchar not null,inputs varchar not null,outputs varchar not null)""")
    for column in ("counter_account", "counter_name", "counter_bank"):
        connection.execute(f"alter table source_ledger_index add column if not exists {column} varchar")
    # A derived pair can leave the counted view without losing either
    # original observation. Keep this separate from the raw index and its mark.
    connection.execute("""create or replace view visible_ledger_index as
        select case_id,flow_id,counter_account,counter_name,counter_bank from source_ledger_index
        union all select x.case_id,x.flow_id,null,null,null from statement_reversal_links x
        anti join source_ledger_index i on i.case_id=x.case_id and i.flow_id=x.flow_id""")
    # Financial deduplication can link opposing own ledgers to one flow. Keep
    # each source role/account and every card, rather than max(card) per flow.
    columns = {row[0] for row in connection.execute("""select column_name from information_schema.columns
        where table_schema='main' and table_name='flow_source_cards'""").fetchall()}
    if columns and not {"role", "own_account"} <= columns:
        connection.execute("drop table flow_source_cards")
    connection.execute("""create table if not exists flow_source_cards (
        case_id bigint not null,flow_id bigint not null,role varchar not null,
        own_account varchar not null,own_card varchar not null,
        primary key(case_id,flow_id,role,own_account,own_card))""")
    # v6 (identity-cells-v1): each interpreted row's own and counterparty
    # account, card and joined cells, by physical column (table_import.
    # identity_cells), written with the import records and removed with them.
    connection.execute("""create table if not exists import_identity_cells (
        case_id integer not null,source_id varchar not null,record_no bigint not null,side varchar not null,
        account_column integer,account_value varchar,card_column integer,card_value varchar,
        joined_column integer,joined_value varchar,joined_shape varchar,key_from varchar,others_json varchar,
        primary key(case_id,source_id,record_no,side))""")
    # A counterparty account and card written on the same row, per flow: read
    # through the flows that stand, so a withdrawn source leaves nothing behind.
    # Co-occurrence only: nothing here binds the two numbers.
    connection.execute("""create or replace view flow_counter_cards as
        select distinct f.case_id,f.flow_id,
            case when w.payee_account in (c.account_value,c.card_value) then 'payee'
                when w.payer_account in (c.account_value,c.card_value) then 'payer' else 'counter' end role,
            c.account_value counter_account,c.card_value counter_card
        from import_identity_cells c join flow_sources f
          on f.case_id=c.case_id and f.source_id=c.source_id and f.source_row=c.record_no
        join flows w on w.case_id=f.case_id and w.id=f.flow_id
        where c.side='counter' and coalesce(c.account_value,'')<>'' and coalesce(c.card_value,'')<>''""")
    connection.execute("""create table if not exists source_index_marks (
        case_id bigint primary key,program varchar not null,inputs varchar not null,outputs varchar not null)""")
    rebuilt = _refresh_stale(connection)
    # The import planner builds the right side. Stream flows and build
    # only the card records, not all postings for each card view.
    connection.execute("""create or replace view flow_source_card_aliases as
        select c.*,coalesce(e.entity_id,c.own_account) account,
            coalesce(e.card_state,'')<>'conflict' and
              count(distinct c.own_card) over(partition by c.case_id,c.flow_id,c.role,c.own_account)=1 display_eligible
        from flows f join flow_source_cards c on f.case_id=c.case_id and f.id=c.flow_id
        left join resolved_endpoints e on e.case_id=c.case_id and e.flow_id=c.flow_id and e.role=c.role
        where c.own_card<>c.own_account and c.own_account=case c.role
            when 'payer' then f.payer_account when 'payee' then f.payee_account when 'self' then f.self_account end""")
    # A card a table states beside its own account, and beside no other
    # account, is that account's card (F34): flows naming the card are read on
    # the account. A card stated beside two accounts names neither (a binding,
    # F48). Sources with typed endpoints keep their own card relations
    # (evidence_resolution), so their rows state no alias here.
    # A user's "same" answer about a payment to such a number and the receipt
    # on an own account states the alias too (mirror_card_aliases, F34 ruling
    # of 2026-12-04); with the answer withdrawn or replaced, it is gone.
    # Both numbers are read by their spelling key (F15, account_keys).
    connection.execute("create or replace view card_account_bindings as" + card_bindings_sql())
    connection.execute("create or replace view card_account_aliases as" + card_aliases_sql())
    # A card stated beside two or more accounts names none of them (above); it
    # waits for review rather than silently staying its own node (I1). Read only.
    connection.execute("""create or replace view card_account_conflicts as
        select case_id,card,list(distinct account order by account) accounts from (
            select case_id,card,account from card_account_bindings
            union all select case_id,card,account from mirror_card_aliases)
        group by case_id,card having count(distinct account)>1""")
    # Aggregate before joining a flow reader: aliases must not multiply money
    # rows. Multiple cards for one posting/owner have no preferred card.
    # Each role of a posting has one account, so its display-eligible card
    # (flow_source_card_aliases) is the only card stated for the role. Counted
    # in one aggregate: a large case states a card per record, and ranking them
    # through the alias view for every page took most of its budget.
    connection.execute("create or replace view flow_source_card_projection as" + card_projection_sql())
    return rebuilt


# The texts of the views over cards and visible records. Each takes the relations it reads by name, so that one
# text serves both the view over every record and scoped_flows, which gives it the few records asked for.
def card_bindings_sql(flows="flows", cards="flow_source_cards", endpoints="resolved_endpoints"):
    return f"""
        select distinct c.case_id,coalesce(k.account,c.own_card) card,coalesce(a.account,c.own_account) account
        from (select * from {cards} where (case_id,flow_id) not in (select case_id,flow_id from {endpoints})) c
        join {flows} f on f.case_id=c.case_id and f.id=c.flow_id and f.self_account=c.own_account
        left join account_spellings k on k.case_id=c.case_id and k.raw=c.own_card
        left join account_spellings a on a.case_id=c.case_id and a.raw=c.own_account
        where coalesce(k.account,c.own_card)<>coalesce(a.account,c.own_account)"""


def card_aliases_sql(bindings="card_account_bindings", decided="mirror_card_aliases"):
    return f"""
        select case_id,card,min(account) account from (
            select case_id,card,account from {bindings}
            union all select case_id,card,account from {decided})
        group by case_id,card having count(distinct account)=1"""


def _stated_card(role):
    """The display-eligible card of one role: the only one stated for it, unless typed evidence disputes it."""
    of = f"filter(where c.role='{role}')"
    return f"""case when count(*) {of}=1 and not bool_or(coalesce(e.card_state,'')='conflict') {of}
                then min(c.own_card) {of} end"""


def card_projection_sql(flows="flows", cards="flow_source_cards", endpoints="resolved_endpoints"):
    return f"""
        select case_id,flow_id,payer_card,payee_card,
            -- The own account's card, unless two of its roles state different ones (null is no statement).
            case when least(own_payer,own_payee,stated_self)=greatest(own_payer,own_payee,stated_self)
                then least(own_payer,own_payee,stated_self) end self_card
        from (select *,case when payer_owns then payer_card end own_payer,case when payee_owns then payee_card end own_payee from (
            select c.case_id,c.flow_id,{_stated_card("payer")} payer_card,{_stated_card("payee")} payee_card,
                {_stated_card("self")} stated_self,
                bool_or(c.role='payer' and c.own_account=f.self_account) payer_owns,
                bool_or(c.role='payee' and c.own_account=f.self_account) payee_owns
            from {flows} f join {cards} c on f.case_id=c.case_id and f.id=c.flow_id
            left join {endpoints} e on e.case_id=c.case_id and e.flow_id=c.flow_id and e.role=c.role
            where c.own_card<>c.own_account and c.own_account=case c.role
                when 'payer' then f.payer_account when 'payee' then f.payee_account when 'self' then f.self_account end
            group by c.case_id,c.flow_id))
        where coalesce(payer_card,payee_card,stated_self) is not null"""


def _index_pages(connection, case_id, source_id):
    """The view can never produce a row from a different parser or
    a withdrawn source. Decide that once per source, before paging
    its journal. Other journal consumers have their own permissions.
    """
    filters = [_eligible_source()]
    params = []
    if case_id is not None or source_id is not None:
        filters.append("p.case_id=?")
        params.append(case_id)
    if source_id is not None:
        filters.append("p.source_id=?")
        params.append(source_id)
    sources = connection.execute(f"""select p.case_id,p.source_id from import_sources p
        where {" and ".join(filters)} order by p.case_id,p.source_id""", params).fetchall()
    for cid, sid in sources:
        yield from _source_record_pages(connection, cid, sid)


def _source_record_pages(connection, case_id, source_id=None):
    if source_id is not None:
        sources = [(case_id, source_id)]
    else:
        scope, parameters = (" where case_id=?", [case_id]) if case_id is not None else ("", [])
        sources = connection.execute("select case_id,source_id from import_sources" + scope +
                                     " order by case_id,source_id", parameters).fetchall()
    from . import journal_index
    for source_case, source_id in sources:
        # Keyset paging performs a fresh ordered scan of the remaining
        # journal on every iteration. Sort the narrow PK just once when
        # there are many pages. Payload and link pages keep the same bounds.
        count = connection.execute("select count(*) from import_records where case_id=? and source_id=?",
                                   [source_case, source_id]).fetchone()[0]
        if count >= journal_index._MIN_RECORDS:
            for first, last, size in journal_index.ranges(connection, source_case, source_id):
                yield source_case, source_id, journal_index.numbers(connection, source_case, source_id, first, last, size)
            continue
        lower = None
        while True:
            record_nos = [row[0] for row in connection.execute("""select record_no from import_records
                where case_id=? and source_id=? and (?::bigint is null or record_no>?::bigint)
                order by record_no limit 4096""", [source_case, source_id, lower, lower]).fetchall()]
            if not record_nos:
                break
            lower = record_nos[-1]
            yield source_case, source_id, record_nos


@cache
def _program():
    """The program that builds the index, or None when it cannot be told from another one."""
    identity = code_identity.load()
    return None if identity is None else _json({**identity, "duckdb": duckdb.__version__})


def _index_facts(connection, case_id=None, without=None):
    """{case: (inputs, outputs)}: row counts and order-free hash sums, by table.

    Inputs are every stored value the index and the cards are built from, except the
    text of import_records.details_json: a record's details are written once with its key
    and never changed. ``without`` leaves out one source, whose rows all name it.
    """
    from .table_cancellation_links import active_support_sql
    parts = (("cards", True, "flow_source_cards", "flow_id,role,own_account,own_card"),
             ("index", True, "source_ledger_index", "flow_id,counter_account,counter_name,counter_bank"),
             ("flows", False, "flow_sources", "source_id,source_row,flow_id"),
             ("members", False, "import_members", "source_id,member_path"),
             ("records", False, "import_records", "source_id,record_no,member_path,disposition"),
             ("sources", False, "import_sources", f"source_id,parser_version,{active_support_sql('t')}"))
    selects, parameters = [], []
    for name, built, table, values in parts:
        scope = []
        if case_id is not None:
            scope.append("t.case_id=?")
            parameters.append(case_id)
        if without is not None and not built:
            scope.append("t.source_id<>?")
            parameters.append(without)
        selects.append(f"""select t.case_id,'{name}' part,{built} built,count(*) n,sum(hash({values})::hugeint) digest
            from {table} t {"where " + " and ".join(scope) if scope else ""} group by t.case_id""")
    facts = defaultdict(lambda: ["", ""])
    for case, built, text in connection.execute(
            "select case_id,built,string_agg(part||' '||n||' '||digest,';' order by part) from ("
            + " union all ".join(selects) + ") group by case_id,built", parameters).fetchall():
        facts[case][built] = text
    return {case: tuple(value) for case, value in facts.items()}


def _index_marks(connection, case_id=None):
    scope, parameters = (" where case_id=?", [case_id]) if case_id is not None else ("", [])
    return {case: values for case, *values in connection.execute(
        "select case_id,program,inputs,outputs from source_index_marks" + scope, parameters).fetchall()}


def _is_marked(mark, facts):
    """Whether this program built the index from these inputs and it is unchanged since."""
    if facts == ("", ""):
        return mark is None or mark[1:] == ["", ""]
    return _program() is not None and mark == [_program(), *facts]


def _mark_index(connection, case_id=None):
    facts = _index_facts(connection, case_id) if _program() is not None else {}
    for case in _index_marks(connection, case_id).keys() - facts.keys():
        connection.execute("delete from source_index_marks where case_id=?", [case])
    for case, values in facts.items():
        connection.execute("""insert into source_index_marks(case_id,program,inputs,outputs) values (?,?,?,?)
            on conflict(case_id) do update set program=excluded.program,inputs=excluded.inputs,outputs=excluded.outputs""",
            [case, _program(), *values])


def _refresh_stale(connection):
    """At every start, rebuild the cases another program built or whose stored rows moved since.

    Reading every record's evidence again takes about as long as importing it into the
    index did, so a case with the same program, inputs and index is left as it stands.
    """
    rebuilt = set()
    marks, facts = _index_marks(connection), _index_facts(connection)
    for case in sorted(marks.keys() | facts.keys()):
        if not _is_marked(marks.get(case), facts.get(case, ("", ""))):
            # A catalog built by another reader may also have added
            # competition outside the set of statement registrations.
            connection.execute("update statement_reversal_sources set policy='' where case_id=?", [case])
            refresh_index(connection, case)
            rebuilt.add(case)
    return rebuilt


def current_index(connection, case_id):
    """Check both the complete source inputs and both derived projections."""
    return _is_marked(_index_marks(connection, case_id).get(case_id),
                      _index_facts(connection, case_id).get(case_id, ("", "")))


def refresh_index(connection, case_id=None, source_id=None):
    """Rebuild by default; a source scope only adds immutable source support."""
    # An added source keeps the mark only where the index was whole without it.
    whole = source_id is None or _is_marked(
        _index_marks(connection, case_id).get(case_id),
        _index_facts(connection, case_id, source_id).get(case_id, ("", "")))
    if source_id is None:
        scope, parameters = (" where case_id=?", [case_id]) if case_id is not None else ("", [])
        connection.execute("delete from source_ledger_index" + scope, parameters)
    from . import journal_index
    if not journal_index.refresh(connection, case_id, source_id):
        _ledger_pages(connection, _index_pages(connection, case_id, source_id))
        refresh_cards(connection, case_id, source_id)
    if whole:
        _mark_index(connection, case_id)


def _ledger_pages(connection, pages):
    for source_case, record_source, record_nos in pages:
        connection.execute("""insert into source_ledger_index(case_id,flow_id,counter_account,counter_name,counter_bank)
            with _index_inputs as materialized (
                select r.case_id,r.source_id,r.record_no,
                    json_extract_string(r.ledger_evidence,'$.counterparty.account') counter_account,
                    json_extract_string(r.ledger_evidence,'$.counterparty.name') counter_name,
                    json_extract_string(r.ledger_evidence,'$.counterparty.bank') counter_bank
                from source_ledger_records r
                where r.case_id=? and r.source_id=?
                  and r.record_no between ?::bigint and ?::bigint
                  and r.record_no in (select unnest(?::bigint[]))
                  and (json_extract_string(r.ledger_evidence,'$.kind')='ledger' or r.disposition='cancelled'))
            select f.case_id,f.flow_id,max(r.counter_account),max(r.counter_name),max(r.counter_bank)
            from _index_inputs r join flow_sources f
              on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
            where f.case_id=? and f.source_id=? and f.source_row between ?::bigint and ?::bigint
            group by f.case_id,f.flow_id
            on conflict(case_id,flow_id) do update set
                counter_account=greatest(source_ledger_index.counter_account,excluded.counter_account),
                counter_name=greatest(source_ledger_index.counter_name,excluded.counter_name),
                counter_bank=greatest(source_ledger_index.counter_bank,excluded.counter_bank)""",
            [source_case, record_source, record_nos[0], record_nos[-1], record_nos,
             source_case, record_source, record_nos[0], record_nos[-1]])


def refresh_cards(connection, case_id=None, source_id=None):
    """Keep source-owned card aliases independently of financial deduplication."""
    if source_id is None:
        scope, parameters = (" where case_id=?", [case_id]) if case_id is not None else ("", [])
        connection.execute("delete from flow_source_cards" + scope, parameters)
    _card_pages(connection, _index_pages(connection, case_id, source_id))


def _card_pages(connection, pages):
    for source_case, record_source, record_nos in pages:
        connection.execute("""insert into flow_source_cards(case_id,flow_id,role,own_account,own_card)
            with _card_inputs as materialized (
                select r.case_id,r.source_id,r.record_no,
                    json_extract_string(r.ledger_evidence,'$.direction') direction,
                    json_extract_string(r.ledger_evidence,'$.row.self_account') own_account,
                    json_extract_string(r.ledger_evidence,'$.own_card') own_card
                from source_ledger_records r
                where r.case_id=? and r.source_id=?
                  and r.record_no between ?::bigint and ?::bigint
                  and r.record_no in (select unnest(?::bigint[])))
            select distinct f.case_id,f.flow_id,
                case r.direction when 'out' then 'payer'
                    when 'in' then 'payee' else 'self' end,
                r.own_account,r.own_card
            from _card_inputs r join flow_sources f
              on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
            where nullif(r.own_card,'') is not null
              and nullif(r.own_account,'') is not null
              and f.case_id=? and f.source_id=?
              and f.source_row between ?::bigint and ?::bigint
            on conflict(case_id,flow_id,role,own_account,own_card) do nothing""",
            [source_case, record_source, record_nos[0], record_nos[-1], record_nos,
             source_case, record_source, record_nos[0], record_nos[-1]])


def withdrawing(connection, case_id, batch_id):
    """The closed set of records a withdrawal can affect, or None for full replay.

    Include re-attributed flows, every link of a retiring registration and
    all other IDs on a journal row that may change disposition. Test the
    complete index mark *before* the caller changes a link or its activity.
    The small-delta budget bounds memory only; overflow selects full replay.
    """
    if _program() is None:
        return None
    affected = connection.execute("""
        with touched as materialized (
            select id from flows where case_id=? and batch_id=?
            union select f.flow_id from flow_sources f join import_source_operations o using(case_id,source_id)
                  where o.case_id=? and o.batch_id=?
        ), places as (
            select source_id,source_row from flow_sources where case_id=? and flow_id in (select id from touched)
        )
        select id from touched union select f.flow_id from flow_sources f join places p using(source_id,source_row)
            where f.case_id=? limit 4097""", [case_id, batch_id, case_id, batch_id, case_id, case_id]).fetchall()
    if len(affected) > 4096 or not _is_marked(
            _index_marks(connection, case_id).get(case_id), _index_facts(connection, case_id).get(case_id, ("", ""))):
        return None
    return [row[0] for row in affected]


def refresh_withdrawn(connection, case_id, affected):
    """Rebuild both projections from *all* surviving supports of touched IDs."""
    if affected is None:
        refresh_index(connection, case_id)
        return
    if affected:
        for table in ("source_ledger_index", "flow_source_cards"):
            connection.execute(f"delete from {table} where case_id=? and flow_id in (select unnest(?::bigint[]))",
                               [case_id, affected])
        # A flow can have many source rows; keep the same page bound as
        # complete replay and never carry their JSON through an all-case join.
        def pages():
            lower = None
            while True:
                part = connection.execute("""select distinct source_id,source_row from flow_sources
                    where case_id=? and flow_id in (select unnest(?::bigint[]))
                      and (?::varchar is null or (source_id,source_row)>(?::varchar,?::bigint))
                    order by source_id,source_row limit 4096""",
                    [case_id, affected, lower[0] if lower else None, *(lower or (None, None))]).fetchall()
                if not part:
                    return
                lower = part[-1]
                by_source = defaultdict(list)
                for source, number in part:
                    by_source[source].append(number)
                for source, numbers in by_source.items():
                    yield case_id, source, numbers
                if len(part) < 4096:
                    return
        _ledger_pages(connection, pages())
        _card_pages(connection, pages())
    _mark_index(connection, case_id)


def install_visible_view(connection, projection_sql, ledger="source_ledger_index"):
    # Both branches used the same row from flows. Test membership by
    # case and ID instead of materializing every wide row in both books.
    # The ledger index is unique on (case_id, flow_id), so an observation
    # present in both sets still appears exactly once.
    connection.execute("create or replace view source_visible_flows as" + source_visible_sql(ledger=ledger))
    connection.execute("create or replace view effective_visible_flows as " + with_counter_sql(
        projection_sql.replace("from source_effective_flows f", "from source_visible_flows f")))


def source_visible_sql(flows="flows", ledger="visible_ledger_index", effective="source_effective_flows"):
    # The own card is the one the projection reads anyway (self_source_card, with_counter_sql);
    # joined here too, every reader of either view would derive it twice.
    return f"""
        select f.*,coalesce(l.counter_account,'') source_counter_account,
            coalesce(l.counter_name,'') source_counter_name,coalesce(l.counter_bank,'') source_counter_bank,
            ''::varchar source_own_card
        from {flows} f left join {ledger} l on l.case_id=f.case_id and l.flow_id=f.id
        where l.flow_id is not null or exists (
            select 1 from {effective} a where a.case_id=f.case_id and a.id=f.id)"""


def with_counter_sql(projection_sql, endpoints="resolved_endpoints"):
    return ("select f.* replace (coalesce(f.self_source_card,'') as source_own_card),coalesce(e.entity_id,'') source_counter_id from (" +
            projection_sql + f") f left join {endpoints} e on e.case_id=f.case_id and e.flow_id=f.id and e.role='counter'")


def _commit_records(case_id, source_id, batch_id, records):
    """Match and write one bounded set of distinct physical source positions."""
    import pandas as pd
    from . import table_import
    supported = {item["source_row"] for item in db.q_raw("""select source_row from flow_sources
        where case_id=? and source_id=? and source_row in (select unnest(?::bigint[]))""",
        [case_id, source_id, [record["record_no"] for record, _ in records]])}
    records = [(record, row) for record, row in records if record["record_no"] not in supported]
    if not records:
        return 0, 0
    expected = {record["record_no"]: table_import.flow_digest(row) for record, row in records}
    remaining = {record["record_no"]: record for record, _ in records}
    matched, after = {}, None
    # Exact source position is support identity. Bound candidate results too:
    # one position may have arbitrarily many historical links or changed facts.
    while remaining:
        requested = list(remaining.values())
        parameters = [[record[key] for record in requested]
                      for key in ("record_no", "member_path", "member_sha256", "source_row")]
        parameters.append(case_id)
        condition = ""
        if after is not None:
            condition = " and (requested.record_no,f.id)>(?,?)"
            parameters.extend(after)
        parameters.append(_COMMIT_CHUNK)
        candidates = db.q_raw("""select distinct requested.record_no matched_record_no,f.id,""" +
            ",".join("f." + field for field in FLOW_FIELDS) + """
            from (select unnest(?::bigint[]) record_no,unnest(?::varchar[]) member_path,
                         unnest(?::varchar[]) member_sha256,unnest(?::bigint[]) source_row) requested
            join import_records r on r.member_path=requested.member_path and r.source_row=requested.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
              and m.sha256=requested.member_sha256
            join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            join flows f on f.case_id=s.case_id and f.id=s.flow_id
            where r.case_id=?""" + condition + " order by matched_record_no,f.id limit ?", parameters)
        for prior in candidates:
            number = prior["matched_record_no"]
            if number in remaining and table_import.flow_digest(prior) == expected[number]:
                matched[number] = prior["id"]
                del remaining[number]
        if len(candidates) < _COMMIT_CHUNK:
            break
        after = candidates[-1]["matched_record_no"], candidates[-1]["id"]
    new = [(record, row) for record, row in records if record["record_no"] not in matched]
    ids = db.q_raw("select nextval('flow_seq') id from range(?)", [len(new)]) if new else []
    columns = ["id", "case_id", "batch_id", *FLOW_FIELDS]
    if new:
        data = [[item["id"], case_id, batch_id, *[row[key] for key in FLOW_FIELDS]]
                for item, (_, row) in zip(ids, new)]
        db.insert_dataframe("flows", pd.DataFrame(data, columns=columns, dtype=object), columns)
    assigned = {record["record_no"]: item["id"] for item, (record, _) in zip(ids, new)}
    columns = ["case_id", "source_id", "source_row", "flow_id", "disposition"]
    data = [[case_id, source_id, record["record_no"],
             matched.get(record["record_no"], assigned.get(record["record_no"])),
             "duplicate" if record["record_no"] in matched else "imported"] for record, _ in records]
    db.insert_dataframe("flow_sources", pd.DataFrame(data, columns=columns, dtype=object), columns)
    return len(new), len(matched)


def _snapshot_line(columns, values):
    record = dict(zip(columns, values))
    if native.core is not None:
        try:
            return native.core.statement_json(record, False, True) + b"\n"
        except native.core.Declined:
            pass
    return (json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def _publication_cursors(connection, case_id, source_id):
    """Order only the narrow primary keys globally for a large uncommitted source.

    Each payload sort covers at most four 4096-key ranges. The source is
    frozen in the same transaction until *all* ranges reach the private
    spool. Never publish a prefix while reading a later range.
    """
    from . import journal_index
    params = [case_id, source_id]
    if (native.core is not None and getattr(db._transaction_state, "depth", 0) and db._lock._is_owned()
            and connection.execute("select count(*) from import_records where case_id=? and source_id=?",
                                   params).fetchone()[0] >= 8192):
        pages = list(journal_index.ranges(connection, case_id, source_id))
        query = _ledger_records_sql(page=True) + " order by record_no"
        for offset in range(0, len(pages), 4):
            first, last = pages[offset][0], pages[min(offset + 3, len(pages) - 1)][1]
            yield connection.execute(query, [*params, *params, first, last])
        return
    yield connection.execute("""select record_no,member_path,member_sha256,source_row,disposition,ledger_evidence
        from source_ledger_records where case_id=? and source_id=? order by record_no""", params)


@contextmanager
def _commit_snapshot(case_id, source_id):
    """Drain the transaction's shared cursor before source publication writes."""
    from .import_staging import MAX_SPOOL_BYTES
    from .import_validation import IntegrityError

    with tempfile.TemporaryFile(mode="w+b", prefix="funds-trace-ledger-", dir=db.DATA_DIR) as stream:
        if hasattr(os, "fchmod"):
            os.fchmod(stream.fileno(), 0o600)
        digest, count, size = hashlib.sha256(), 0, 0
        for cursor in _publication_cursors(db.con(), case_id, source_id):
            columns = [column[0] for column in cursor.description]
            while batch := cursor.fetchmany(_COMMIT_CHUNK):
                for values in batch:
                    encoded = _snapshot_line(columns, values)
                    size += len(encoded)
                    if size > MAX_SPOOL_BYTES:
                        raise IntegrityError("source ledger snapshot exceeds temporary storage limit")
                    if stream.write(encoded) != len(encoded):
                        raise IntegrityError("incomplete source ledger snapshot write")
                    digest.update(encoded)
                    count += 1
        # No raw ledger value or fetched batch overlaps the decoded write batch.
        values = encoded = None
        stream.flush()
        stream.seek(0)

        def records():
            actual, read = hashlib.sha256(), 0
            for encoded in stream:
                actual.update(encoded)
                read += 1
                if read > count:
                    raise IntegrityError("incomplete source ledger snapshot")
                try:
                    record = json.loads(encoded)
                except (UnicodeError, json.JSONDecodeError):
                    raise IntegrityError("incomplete source ledger snapshot") from None
                if not isinstance(record, dict) or record.keys() != set(columns):
                    raise IntegrityError("incomplete source ledger snapshot")
                yield record
            if read != count or actual.digest() != digest.digest():
                raise IntegrityError("incomplete source ledger snapshot")

        yield records()


def commit(case_id, source_id, batch_id):
    """Publish typed observations in the same transaction as their journal."""
    added = duplicates = 0
    pending, positions = [], set()
    def publish():
        nonlocal added, duplicates
        if pending:
            new, reused = _commit_records(case_id, source_id, batch_id, pending)
            added += new
            duplicates += reused
            pending.clear()
            positions.clear()
    with _commit_snapshot(case_id, source_id) as records:
        for record in records:
            try:
                evidence = validate(record.pop("ledger_evidence"))
            except (ValueError, TypeError, ArithmeticError):
                # Preserve sequence consumption by the valid prefix; the caller's
                # enclosing import transaction still rolls all its writes back.
                publish()
                raise
            if evidence["kind"] != "ledger" and record["disposition"] != "cancelled":
                continue
            position = record["member_path"], record["member_sha256"], record["source_row"]
            if position in positions:
                # Read a repeated position only after the earlier write is visible,
                # using its actual persisted facts and the established digest.
                publish()
            pending.append((record, evidence["row"]))
            positions.add(position)
            if len(pending) == _COMMIT_CHUNK:
                publish()
    publish()
    # The import writer registers one fresh source and only adds its links.
    # Retirement, restoration and other mutations retain the full refresh path.
    refresh_index(db.con(), case_id, source_id)
    return {"added": added, "duplicates": duplicates}


def _named_pages(connection, case_id, flow_ids, members, originals):
    """``(source_id, record numbers)`` of the records these flows, members and records name, by ranges of 4096 numbers.

    Found by what names them: a few rows of a large case are not worth a walk through its whole journal. A
    page is read by its range of numbers, so its range is what bounds the read: a few records from both ends
    of one large source would otherwise bring every note between them into memory."""
    named = connection.execute("""select r.source_id,r.record_no from import_records r
        join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        semi join (
            select source_id,source_row record_no from flow_sources
            where case_id=? and flow_id in (select unnest(?::bigint[]))
            union select unnest(?::varchar[]),unnest(?::bigint[])
            union select source_id,record_no from import_records where case_id=?
                and (source_id,member_path) in (select (unnest(?::varchar[]),unnest(?::varchar[])))
        ) n on n.source_id=r.source_id and n.record_no=r.record_no
        where r.case_id=? order by r.source_id,r.record_no""", [
            case_id, sorted(flow_ids), [source for source, _ in originals], [number for _, number in originals],
            case_id, [source for source, _ in members], [path for _, path in members], case_id]).fetchnumpy()
    sources, numbers = named["source_id"], named["record_no"]
    first = 0
    while first < len(numbers):
        last = first + 1
        end = min(first + 4096, len(numbers))
        while last < end and sources[last] == sources[first] and int(numbers[last]) - int(numbers[first]) < 4096:
            last += 1
        yield str(sources[first]), numbers[first:last].tolist()
        first = last


@contextmanager
def _record_pages(case_id, ids, *, members=(), originals=()):
    """Validate full snapshots before retaining only source-read fields.

    Every payload uses an exact source PK page; 4096 bounds its range of record numbers, not bytes.
    Yield only after its borrowed result is exhausted so consumers may query.
    """
    wanted, members, originals = set(ids), set(members), set(originals)
    with db.read_lock():
        connection = getattr(db._read_state, "connection", None)
        if connection is None:
            connection = db.con()

        def iterate():
            for source_id, numbers in _named_pages(connection, case_id, wanted, members, originals):
                bounds = [case_id, source_id, numbers[0], numbers[-1], numbers]
                rows = []
                with db.raw_rows("""select r.case_id,r.source_id,r.record_no,r.member_path,r.source_row,
                    r.disposition,r.reason_code,r.ledger_evidence,s.flow_id,
                    case when r.disposition='cancelled' and r.reason_code='matched_cancellation'
                        then json_object('cancellation_role',json_extract_string(r.details_json,'$.cancellation_role'),
                            'paired_record_no',json_extract_string(r.details_json,'$.paired_record_no'))
                        else '{}' end details_json
                    from source_ledger_records r left join (
                        select case_id,source_id,source_row,flow_id from flow_sources
                        where case_id=? and source_id=? and source_row between ?::bigint and ?::bigint
                          and source_row in (select unnest(?::bigint[]))) s
                      on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
                    where r.case_id=? and r.source_id=? and r.record_no between ?::bigint and ?::bigint
                      and r.record_no in (select unnest(?::bigint[]))""", [*bounds, *bounds]) as raw:
                    for row in raw:
                        if (row["flow_id"] not in wanted and (source_id, row["member_path"]) not in members
                                and (source_id, row["record_no"]) not in originals):
                            continue
                        evidence = validate(row.pop("ledger_evidence"))
                        row["evidence"] = {key: evidence[key] for key in (
                            "policy", "kind", "header_scope", "source_currency", "direction", "own_card",
                            "signed_amount", "source_direction", "balance_before", "reported_status")}
                        row["evidence"]["row"] = {key: evidence["row"][key] for key in (
                            "self_account", "balance", "trade_time", "trade_time_utc")}
                        if "counterparty" in evidence:
                            row["evidence"]["counterparty"] = evidence["counterparty"]
                        rows.append(row)
                        del evidence
                yield rows

        pages = iterate()
        try:
            yield pages
        finally:
            pages.close()


# The records of a member in the books (``_scope``) of its targets, with nothing of them but their clocks.
_CHRONOLOGY = """with targets as materialized (
        select unnest(?::varchar[]) source_id,unnest(?::varchar[]) member_path,unnest(?::varchar[][]) scope,unnest(?::timestamp[]) clock
    ), parsed as (
        select r.source_id,r.member_path,r.record_no,json_extract_string(r.ledger_evidence,
            ['$.header_scope','$.source_currency','$.row.self_account','$.own_card','$.direction','$.kind','$.row.trade_time','$.row.trade_time_utc']) e
        from source_ledger_records r where r.case_id=? and (r.source_id,r.member_path) in (select (source_id,member_path) from targets)
    ), book as materialized (
        select source_id,member_path,e[1:4] scope,record_no,e[6]='context' context,
            coalesce(e[7],'')='' untimed,coalesce(e[8],'')<>'' zoned,coalesce(nullif(e[8],''),e[7]) stated
        from parsed where e[5]<>'unknown'
            and (source_id,member_path,e[1:4]) in (select (source_id,member_path,scope) from targets)
    ), clocks as materialized (
        select source_id,member_path,scope,cast(stated as timestamp) clock,min(record_no) first_no,max(record_no) last_no
        from book where regexp_full_match(stated,'\\d{4}-\\d\\d-\\d\\d[ T]\\d\\d:\\d\\d:\\d\\d(\\.\\d{1,6})?') group by all
    ), found as (
        select source_id,unnest([min(record_no) filter (where context),min(record_no) filter (where untimed),
            min(record_no) filter (where zoned),min(record_no) filter (where not zoned)]) record_no
        from book group by source_id,member_path,scope
        union select source_id,unnest([first_no,last_no]) from clocks semi join targets using (source_id,member_path,scope,clock)
        union select c.source_id,unnest([c.first_no,c.last_no]) from targets t asof join clocks c
            on c.source_id=t.source_id and c.member_path=t.member_path and c.scope=t.scope and c.clock<t.clock
    ) select source_id,record_no,false odd from found where record_no is not null
    union all (select source_id,record_no,true from book where not untimed
        and not regexp_full_match(stated,'\\d{4}-\\d\\d-\\d\\d[ T]\\d\\d:\\d\\d:\\d\\d(\\.\\d{1,6})?') limit 1)"""


def _neighbours(case_id, targets):
    """The records ``_balance_change`` answers each target by, as it would by the target's whole book.

    What it asks of a book is whether a record without a place or a time is among them, whether they state one time
    basis, who shares the target's clock, and who stands at the latest clock before it: one witness of each of the
    first, two of each of the last, are enough. None when a clock is written some other way: then the book is read."""
    if not targets:
        return set()
    clock = lambda row: row["trade_time_utc"] or row["trade_time"]
    scope = lambda e: [str(e["header_scope"]), e["source_currency"], e["row"]["self_account"], e["own_card"]]
    if not all(re.fullmatch(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(\.\d{1,6})?", clock(item["evidence"]["row"])) for item in targets):
        return None
    rows = db.q_raw(_CHRONOLOGY, [[item["source_id"] for item in targets], [item["member_path"] for item in targets],
        [scope(item["evidence"]) for item in targets], [clock(item["evidence"]["row"]) for item in targets], case_id])
    return None if any(row["odd"] for row in rows) else {(row["source_id"], row["record_no"]) for row in rows}


def _records(case_id, ids):
    """Load selected observations and what of their source context they are answered by, per read.

    Where chronology is needed, context records, incomparable clocks and equal-time competitors must still
    block a witness (``_neighbours``); a book of a million records is not read whole to find them, so a
    damaged record is met here only when it is one of those.
    Unoriented/same-entry observations need no preceding financial ledger.
    """
    with db.read_lock():
        with _record_pages(case_id, ids) as pages:
            rows = [row for page in pages for row in page]
        members, originals, targets = set(), set(), []
        for row in rows:
            evidence = row["evidence"]
            if (evidence["direction"] != "unknown" and evidence["kind"] != "context"
                    and evidence["source_currency"] and evidence["row"]["balance"] is not None
                    and evidence["row"]["trade_time"] and evidence["balance_before"] is None):
                targets.append(row)
            if row["disposition"] == "cancelled" and row["reason_code"] == "matched_cancellation":
                details = json.loads(row["details_json"])
                if details["cancellation_role"] != "original":
                    originals.add((row["source_id"], int(details["paired_record_no"])))
        neighbours = _neighbours(case_id, targets)
        if neighbours is None:
            members = {(row["source_id"], row["member_path"]) for row in targets}
        else:
            originals |= neighbours
        if members or originals:
            del rows, targets
            with _record_pages(case_id, ids, members=members, originals=originals) as pages:
                rows = [row for page in pages for row in page]
        rows.sort(key=lambda row: (row["source_id"], row["member_path"], row["source_row"]))
        return rows


def _scope(record):
    e = record["evidence"]
    row = e["row"]
    return (record["source_id"], record["member_path"], e["header_scope"], e["source_currency"], row["self_account"], e["own_card"])


class PostingOrder:
    """One set of immutable, complete books for one projection.

    Do not share an index across user decisions, imports or even successive
    projections of the same transaction. A changed header scope, reversal
    or newly active witness changes which preceding balance is unique.
    """
    def __init__(self):
        self.books = {}

    @staticmethod
    def _instant(row):
        stamp = datetime.fromisoformat(row["trade_time_utc"] or row["trade_time"])
        return ((stamp.toordinal() * 86400 + stamp.hour * 3600 + stamp.minute * 60 + stamp.second)
                * 1_000_000 + stamp.microsecond)

    def _index(self, group):
        first = {}
        times, bases = [], set()
        for i, item in enumerate(group):
            row = item["evidence"]["row"]
            if item["evidence"]["kind"] == "context" or not row["trade_time"]:
                return "unlocated_source_record", None, None
            bases.add(bool(row["trade_time_utc"]))
            times.append(self._instant(row))
            first.setdefault(item["source_row"], i)
        if len(bases) != 1:
            return "time_basis_incomparable", None, None
        return None, native.core.PostingOrder(times), first

    def previous(self, target, group):
        key = _scope(target)
        if key not in self.books:
            self.books[key] = self._index(group)
        reason, order, _ = self.books[key]
        if reason:
            return None, reason
        index = order.previous(self._instant(target["evidence"]["row"]))
        if index < 0:
            return None, "no_preceding_source_balance" if index == -1 else "posting_order_unknown"
        return group[index], None

    def witness(self, target, group, previous):
        return group[self.books[_scope(target)][2][previous]]


def _balance_change(target, group, *, unlocated=False, order=None):
    e = target["evidence"]
    row = e["row"]
    result = {"status": "unknown", "difference": None, "before": None, "after": row["balance"],
              "basis": None, "reason": None, "source_id": target["source_id"], "previous_source_row": None}
    if e["direction"] == "unknown":
        return {**result, "reason": "direction_unknown"}
    if not e["source_currency"]:
        return {**result, "reason": "currency_unknown"}
    if row["balance"] is None:
        return {**result, "reason": "balance_missing"}
    if e["balance_before"] is not None:
        with localcontext() as ctx:
            ctx.prec = 50
            delta = money_decimal(row["balance"]) - money_decimal(e["balance_before"])
        return {**result, "status": "observed", "difference": format(delta, ".2f"),
                "before": e["balance_before"], "basis": "same_entry_source_balances"}
    if order is not None:
        if unlocated or not row["trade_time"]:
            return {**result, "reason": "unlocated_source_record"}
        previous, reason = order.previous(target, group)
        if reason:
            return {**result, "reason": reason}
    else:
        if unlocated or any(item["evidence"]["kind"] == "context" for item in group):
            return {**result, "reason": "unlocated_source_record"}
        if not row["trade_time"] or any(not item["evidence"]["row"]["trade_time"] for item in group):
            return {**result, "reason": "unlocated_source_record"}
        bases = {bool(item["evidence"]["row"]["trade_time_utc"]) for item in group}
        if len(bases) != 1:
            return {**result, "reason": "time_basis_incomparable"}
        def clock(item):
            source = item["evidence"]["row"]
            return datetime.fromisoformat(source["trade_time_utc"] or source["trade_time"])
        stamp = clock(target)
        peers = [item for item in group if clock(item) == stamp]
        if len(peers) != 1:
            return {**result, "reason": "posting_order_unknown"}
        earlier = [item for item in group if clock(item) < stamp]
        if not earlier:
            return {**result, "reason": "no_preceding_source_balance"}
        latest = max(map(clock, earlier))
        previous = [item for item in earlier if clock(item) == latest]
        if len(previous) != 1:
            return {**result, "reason": "posting_order_unknown"}
        previous = previous[0]
    before = previous["evidence"]["row"]["balance"]
    if before is None:
        return {**result, "reason": "preceding_balance_missing"}
    with localcontext() as ctx:
        ctx.prec = 50
        delta = money_decimal(row["balance"]) - money_decimal(before)
    return {**result, "status": "observed", "difference": format(delta, ".2f"), "before": before,
            "basis": "unique_preceding_source_time", "previous_source_row": previous["source_row"]}


def _returns(case_id, ids):
    from . import statement_offsets
    return statement_offsets.partners(case_id, ids)


def information(case_id, ids):
    wanted = {str(value) for value in ids}
    if not wanted:
        return {}
    indexed = {str(row["flow_id"]) for row in db.q_raw(
        "select flow_id from visible_ledger_index where case_id=? and flow_id in (select unnest(?::bigint[]))",
        [case_id, list(map(int, wanted))])}
    if not indexed:
        return {}
    financial = {str(row["id"]) for row in db.q_raw(
        "select id from source_effective_flows where case_id=? and id in (select unnest(?::bigint[]))",
        [case_id, list(map(int, indexed))])}
    visible = indexed - financial
    if not visible:
        return {}
    returns = _returns(case_id, visible)
    records = _records(case_id, sorted(map(int, visible)))
    groups = defaultdict(list)
    for record in records:
        if record["evidence"]["direction"] != "unknown":
            groups[_scope(record)].append(record)
    from .table_cancellation_links import active_support_sql
    members = sorted({(record["source_id"], record["member_path"]) for record in records})
    unlocated = {(row["source_id"], row["member_path"]) for row in db.q_raw(f"""
        select distinct r.source_id,r.member_path from import_records r
        join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        where r.case_id=? and (r.source_id,r.member_path) in
          (select unnest(?::varchar[]),unnest(?::varchar[]))
          and p.parser_version in ({_profiles()}) and {active_support_sql('p')}
          and r.disposition='unresolved' and (not contains(r.details_json,'\"{FIELD}\"')
            or json_extract_string(json_extract_string(r.details_json,'$.{FIELD}'),'$.policy') in ('{UNORIENTED_POLICY}','{SOURCE_OBSERVATION_POLICY}'))""",
        [case_id, [item[0] for item in members], [item[1] for item in members]])}
    result = {}
    for record in records:
        fid = str(record["flow_id"])
        if fid not in wanted or fid not in visible or fid in result:
            continue
        e = record["evidence"]
        cancelled = record["flow_id"] in returns or _current_pair(case_id, record, records)
        effect = "paired_cancellation" if cancelled else "no_movement" if money_decimal(e["signed_amount"]) == 0 else "unknown"
        result[fid] = {"policy": e["policy"], "signed_amount": e["signed_amount"],
            "source_direction": e["source_direction"], "direction": e["direction"],
            "economic_effect": effect, "economic_amount": "0.00" if effect != "unknown" else None,
            "reported_status": e["reported_status"], "balance_change": _balance_change(record, groups[_scope(record)],
                unlocated=(record["source_id"], record["member_path"]) in unlocated),
            "self_account": e["row"]["self_account"],
            **{"counter_" + key: e.get("counterparty", {}).get(key, "") for key in ("account", "name", "bank")},
            "source_id": record["source_id"], "member_path": record["member_path"], "source_row": record["source_row"]}
    return result


def _pair_original(record, records):
    """The original record a current cancellation pair names, or None."""
    if record["disposition"] != "cancelled" or record["reason_code"] != "matched_cancellation":
        return None
    details = json.loads(record["details_json"])
    number = record["record_no"] if details.get("cancellation_role") == "original" else int(details["paired_record_no"])
    original = next((item for item in records if item["source_id"] == record["source_id"] and item["record_no"] == number), None)
    return original if original and original["flow_id"] is not None else None


def _effective_ids(case_id, ids):
    """Which of these flows the effective view still counts, in one read."""
    ids = sorted(set(ids))
    return {row["id"] for row in db.q_raw("""select id from source_effective_flows
        where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, ids])} if ids else set()


def _current_pair(case_id, record, records):
    original = _pair_original(record, records)
    return bool(original and original["flow_id"] not in _effective_ids(case_id, [original["flow_id"]]))


def decorate(case_id, rows):
    entries = information(case_id, [row["id"] for row in rows])
    for row in rows:
        if str(row["id"]) in entries:
            row["source_ledger"] = entries[str(row["id"])]
    return rows


# The columns whose value the effective projection sets (db.py): every other one is the record's own.
_PROJECTED = re.compile(r"account|bank|card|counter|resolution|own_transfer")


def visible_page(case_id, where, params, size, offset, *, observations, order=None):
    """List and count before leaving the caller's committed view.

    Physical columns suffice for the ordering, membership and facts.
    Mapped filters still require the full, live identity projection.
    """
    from contextlib import nullcontext
    from . import financial_membership, funds_projection

    case = int(case_id)
    projected = _PROJECTED.search(where)
    with nullcontext() if projected else financial_membership.fixed(case):
        scope = None if projected else financial_membership.physical_page(case)
        if scope:
            listed, counted = scope
            chosen = f"select * from ({listed}) as flows where {where}"
            financial = funds_projection.Financial(
                f"select * from {counted} as flows where {where}", None,
                f"select * from {counted} where id in (select unnest(?::bigint[]))", [])
        else:
            chosen, params, financial = visible_selection(case, where, params)
        return funds_projection.ledger_page(
            chosen, params, size, offset, payload=("select * from visible_flow_rows(?,?::bigint[])", [case]),
            observations=observations, order=order, financial=financial)


def visible_selection(case_id, where, params):
    """The records of ``effective_visible_flows as flows`` that meet ``where``, for a reader of their own columns only:
    their SQL, its parameters, and how their totals are read (funds_projection.Financial): from the financial
    records that meet the filter without the counterparty only the source ledger states.

    Unless the filter reads a projected column, the projection is not joined: its lookups hold a row per
    record, which a large case cannot afford once per page. Where it does, the projection is asked beforehand,
    once and in parts, which records meet it; the listing is then read from the records by their ids."""
    from . import scoped_flows
    from .funds_projection import Financial
    case, stated = int(case_id), re.sub(r"\b(?:flows\.)?source_counter_(?:account|name|bank|id)\b", "''", where)
    if not _PROJECTED.search(where):
        return f"select * from source_visible_flows as flows where {where}", params, Financial(
            f"select * from source_effective_flows as flows where {stated}", None,
            "select * from case_source_effective_flows(?) where id in (select unnest(?::bigint[]))", [case])
    differs = stated != where
    found = scoped_flows.found(case, f"""select string_agg(id,',') filter (where counted) counted,string_agg(id,',') filter (where not counted) aside
        from (select id,{f"coalesce(({stated}),false)" if differs else "true"} counted from {{flows}} as flows where {where})""",
        [*(params if differs else ()), *params])
    counted, aside = (scoped_flows.listed(part[name] for part in found) for name in ("counted", "aside"))
    # Both lists for both readings of the listing's parameters: what is listed, and what of it is counted.
    return (f"""select * from flows where case_id={case}
            and id in (select unnest(?::bigint[]) union all select unnest(?::bigint[]))""", [counted, aside], Financial(
        f"""select * from {db.case_source_flows(case)}
            where id in (select unnest(?::bigint[])) and id not in (select unnest(?::bigint[]))""", None,
        """select * from case_source_effective_flows(?)
            where id in (select unnest(?::bigint[])) and id in (select unnest(?::bigint[]))""", [case, counted]))


def any_zoned(case_id, where, params):
    """Whether a record that meets the filter states its time with an offset."""
    if not db.q_raw("select 1 from flows where case_id=? and trade_time_utc is not null limit 1", [case_id]):
        return False
    chosen, chosen_params, _ = visible_selection(case_id, f"{where} and trade_time_utc is not null", params)
    return bool(db.q_raw(f"{chosen} limit 1", chosen_params))


# Also excludes positive, unoriented source observations from the legacy
# count of financial rows removed by cancellation.
_NONPOSITIVE = """select count(*) n from flows f join source_ledger_index l
    on l.case_id=f.case_id and l.flow_id=f.id where f.case_id=? and (f.amount<=0
    or coalesce(f.payer_account,'')='' and coalesce(f.payee_account,'')='')"""


def nonpositive_count(case_id):
    return db.q_raw(_NONPOSITIVE, [case_id])[0]["n"]


def excluded_count(case_id):
    """How many financial rows of the case the effective view leaves out."""
    # The effective projection only renames columns by unique left
    # lookups. Its membership is exactly the original financial view's.
    # Counting the latter avoids building every bank and alias lookup.
    return db.q_raw(f"""select (select count(*) from flows where case_id=?)
        -(select count(*) from case_source_effective_flows(?))-({_NONPOSITIVE}) n""", [case_id] * 3)[0]["n"]


def label(info):
    effect = {"unknown": "资金影响未确定", "no_movement": "零额", "paired_cancellation": "已匹配抵销"}[info["economic_effect"]]
    direction = "方向未提供" if info["direction"] == "unknown" else "来源标注" + info["source_direction"]
    return f"{direction} · 原值 {info['signed_amount']} · {effect}"


def selected_rows(case_id, *, canvas_id=None, account=None):
    selection = "select l.flow_id from visible_ledger_index l where l.case_id=?"
    selected_params = [case_id]
    if canvas_id is not None:
        selection += " and exists(select 1 from tracked_flows t where t.case_id=l.case_id and t.canvas_id=? and t.flow_id=l.flow_id)"
        selected_params.append(canvas_id)
    ids = [row["flow_id"] for row in db.q_raw(selection, selected_params)]
    if not ids:
        return []
    query = "select f.* from visible_flow_rows(?,?::bigint[]) f where true"
    params = [case_id, ids]
    if account is not None:
        query += " and (f.payer_account=? or f.payee_account=? or f.self_account=? or f.source_counter_id=?)"
        params += [account] * 4
    rows = db.q_raw(query + " order by f.trade_time,f.id", params)
    entries = information(case_id, [row["id"] for row in rows])
    rows = [row for row in rows if str(row["id"]) in entries]
    for row in rows:
        row["source_ledger"] = entries[str(row["id"])]
    return rows


def _summary_counts(case_id, ids):
    result = {"count": 0, "unknown_effect_count": 0, "zero_count": 0, "paired_count": 0}
    if not ids:
        return result, set()
    first, originals = {}, set()
    with _record_pages(case_id, ids) as pages:
        for page in pages:
            for row in page:
                original = None
                if row["disposition"] == "cancelled" and row["reason_code"] == "matched_cancellation":
                    details = json.loads(row["details_json"])
                    original = (row["source_id"], row["record_no"] if details["cancellation_role"] == "original"
                                else int(details["paired_record_no"]))
                    originals.add(original)
                order = row["source_id"], row["member_path"], row["source_row"]
                previous = first.get(row["flow_id"])
                if previous is None or order < previous[0]:
                    record = {key: row[key] for key in (
                        "source_id", "record_no", "disposition", "reason_code", "details_json", "flow_id")}
                    first[row["flow_id"]] = (order, money_decimal(row["evidence"]["signed_amount"]) == 0,
                                             original, record)
    original_records = defaultdict(list)
    if originals:
        with _record_pages(case_id, (), originals=originals) as pages:
            for page in pages:
                for row in page:
                    original_records[row["source_id"], row["record_no"]].append(
                        {key: row[key] for key in ("source_id", "record_no", "flow_id")})
    # One read of the effective view for every pair, not one per pair.
    named = {flow_id: _pair_original(record, original_records[original]) if original is not None else None
             for flow_id, (_, _, original, record) in first.items()}
    counted = _effective_ids(case_id, [item["flow_id"] for item in named.values() if item is not None])
    returns = _returns(case_id, first)
    for flow_id, (_, zero, _, _) in first.items():
        paired = flow_id in returns or named[flow_id] is not None and named[flow_id]["flow_id"] not in counted
        result["paired_count" if paired else "zero_count" if zero else "unknown_effect_count"] += 1
    result["count"] = len(first)
    return result, set(first)


def summary(case_id, *, account=None, include_rows=False):
    # Counts need source effects, not a balance neighborhood for every posting.
    # Keep selection, current cancellation authority and optional full details
    # in one lock or the caller's existing committed private snapshot.
    with db.read_lock():
        indexed = [row["flow_id"] for row in db.q_raw(
            "select flow_id from visible_ledger_index where case_id=?", [case_id])]
        query = "select f.id from visible_flow_rows(?,?::bigint[]) f where true"
        params = [case_id, indexed]
        if account is not None:
            query += " and (f.payer_account=? or f.payee_account=? or f.self_account=? or f.source_counter_id=?)"
            params += [account] * 4
        ids = [row["id"] for row in db.q_raw(query + " order by f.trade_time,f.id", params)] if indexed else []
        # Retain the original independent effective-flow read boundary: joining
        # both expanded views here can fail DuckDB's column-binding rewrite.
        financial = {row["id"] for row in db.q_raw("""select id from source_effective_flows
            where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, ids])} if ids else set()
        ids = [value for value in ids if value not in financial]
        result, retained = _summary_counts(case_id, ids)
        if include_rows:
            tail = [value for value in ids if value in retained][-50:]
            rows = db.q_raw("select f.* from visible_flow_rows(?,?::bigint[]) f order by f.trade_time,f.id",
                            [case_id, tail]) if tail else []
            entries = information(case_id, tail)
            result["records"] = [{"id": str(row["id"]), "trade_no": row["trade_no"] or "",
                "trade_time": str(row["trade_time"]), "amount": format(money_decimal(row["amount"]), ".2f"),
                "currency": row["currency"] or "", "summary": row["summary"] or "",
                "source_ledger": entries[str(row["id"])]} for row in rows]
            result["has_more"] = result["count"] > 50
        return result


def frame_rows(case_id, canvas_id, view, rows=None):
    """The canvas's source postings a time view holds, and those its point reaches without proving.

    The second list holds postings whose source proves no time of day of the
    point's own day or of the day the window ends inside (time_precision.unsettled):
    the frame leaves them out, as it leaves out money records of the kind.
    """
    rows = selected_rows(case_id, canvas_id=canvas_id) if rows is None else rows
    unsettled = []
    if view is None or not rows:
        return rows, unsettled
    from . import transaction_time, time_precision
    clause, params, _ = transaction_time.window(view.start, view.end, "f")
    if getattr(view, "until", None) is not None:
        # A playback frame holds the window's postings up to its point, as for money edges.
        scope = "select f.* from effective_visible_flows f where f.case_id=? and f.id in (select unnest(?::bigint[]))"
        unsettled = time_precision.unsettled(case_id, view.until, scope + (f" and ({clause})" if clause else ""),
                                             [case_id, [int(row["id"]) for row in rows], *params], end=view.end)
        point, point_params = transaction_time.sql_not_after(view.until, "f")
        clause, params = (f"({clause}) and {point}" if clause else point), [*params, *point_params]
    left_out = {str(flow_id) for flow_id in unsettled}
    unsettled = [row for row in rows if str(row["id"]) in left_out]
    if clause:
        permitted = {str(row["id"]) for row in db.q_raw(
            "select f.id from effective_visible_flows f where f.case_id=? and ((" + clause + ")" +
            (" or f.trade_time is null)" if view.include_undated else ")"), [case_id, *params])} - left_out
        rows = [row for row in rows if str(row["id"]) in permitted]
    shown = _shown(view)
    return [row for row in rows if shown(row)], [row for row in unsettled if shown(row)]


def _shown(view):
    """Whether a visible-scope view draws a source posting; every posting for the full canvas."""
    if view.scope != "visible":
        return lambda row: True
    accounts = set(view.visible_accounts)
    pairs = {(edge.source, edge.target) for edge in view.visible_edges}

    def shown(row):
        return ((row["source_ledger"]["direction"] != "unknown" or row["self_account"] in accounts)
                and all(not row[side] or row[side] in accounts for side in ("payer_account", "payee_account"))
                and (not row["payer_account"] or not row["payee_account"] or (row["payer_account"], row["payee_account"]) in pairs))
    return shown


def open_count(case_id, canvas_id, view):
    """How many of the canvas's source postings with no proved time of day a frame leaves uncounted.

    Those are frame_rows' second list, of the point's own day and of the day the
    window ends inside, and those of the day a bare window starts inside, which
    the window leaves out.

    Only the candidates are read: unqualified records whose source proves no time
    of day, stored at the midnight of the point's own day or of the day the window
    ends inside, inside the window (transaction_time.open_days), or of the day a
    bare window starts inside (transaction_time.open_start). A point that is an
    instant, or a day's end with neither edge day, reads none.
    """
    from . import transaction_time, time_precision
    days = sorted(transaction_time.open_days(view.end, view.until))
    edge = transaction_time.open_start(view.start, view.until)
    conditions, values = [], []
    if days:
        clause, params, _ = transaction_time.window(view.start, view.end, "f")
        conditions.append("(f.trade_time in (select unnest(?::timestamp[]))" + (f" and ({clause})" if clause else "") + ")")
        values += [days, *params]
    if edge is not None:
        # Stored before the window's start, which lies inside that day.
        conditions.append("f.trade_time=?")
        values.append(edge)
    if not conditions:
        return 0
    candidates = db.q_raw("""select f.* from source_ledger_index l
        join effective_visible_flows f on f.case_id=l.case_id and f.id=l.flow_id
        where l.case_id=? and exists(select 1 from tracked_flows t where t.case_id=l.case_id and t.canvas_id=? and t.flow_id=l.flow_id)
            and f.trade_time_utc is null and (""" + " or ".join(conditions) + ")",
        [case_id, canvas_id, *values])
    dated = time_precision.day_only(case_id, {row["id"]: row["trade_time"] for row in candidates})
    rows = [row for row in candidates if row["id"] in dated]
    entries = information(case_id, [row["id"] for row in rows]) if rows else {}
    rows = [{**row, "source_ledger": entries[str(row["id"])]} for row in rows if str(row["id"]) in entries]
    return sum(map(_shown(view), rows))


def direction_questions(case_id, flow_ids):
    """Observations whose direction no rule decided and the decision channel
    (2+1) has not admitted: the rows the canvas marks with the yellow dot."""
    ids = sorted({int(value) for value in flow_ids})
    if not ids:
        return set()
    from .table_amount_sign import QUESTION
    from .table_cancellation_links import active_support_sql
    return {str(row["flow_id"]) for row in db.q_raw(f"""
        select distinct fs.flow_id from flow_sources fs
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))
          and r.disposition='unresolved' and contains(r.details_json,'"{QUESTION}"')
          and {active_support_sql('p')}""", [case_id, ids])}


def direction_question_count(case_id, canvas_id=None, flow_ids=None):
    """Rows with an undecided direction an export shows: among its records, on its canvas, or case-wide."""
    if flow_ids is not None:
        ids = flow_ids
    elif canvas_id is not None:
        ids = [row["flow_id"] for row in db.q_raw(
            "select flow_id from tracked_flows where case_id=? and canvas_id=?", [case_id, canvas_id])]
    else:
        ids = [row["flow_id"] for row in db.q_raw("select flow_id from flow_sources where case_id=?", [case_id])]
    return len(direction_questions(case_id, ids))


def reversal_suspects(case_id, flow_ids):
    """Counted observations whose existing review dot opens a source note.

    Unpaired reversals and an unbound payment beside this one need the
    same original-row lookup. Only the former is a reversal in statistics.
    """
    ids = sorted({int(value) for value in flow_ids})
    if not ids:
        return set()
    from .table_amount_sign import SUSPECT_FIELD
    from .table_structure_reading import BESIDE_FIELD
    from .table_cancellation_links import active_support_sql
    return {str(row["flow_id"]) for row in db.q_raw(f"""
        select distinct fs.flow_id from flow_sources fs
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))
          and (contains(r.details_json,'"{SUSPECT_FIELD}"') or contains(r.details_json,'"{BESIDE_FIELD}"'))
          and {active_support_sql('p')}
          and not exists(select 1 from statement_reversal_links x
              where x.case_id=fs.case_id and x.flow_id=fs.flow_id)""", [case_id, ids])}


def attach_reversal_suspects(case_id, result):
    """Mark money edges holding a possible reversal pair (yellow dot)."""
    edges = [edge for edge in result.get("edges", ()) if edge.get("kind") != "source_ledger" and edge.get("ids")]
    marked = reversal_suspects(case_id, [flow_id for edge in edges for flow_id in edge["ids"]])
    for edge in edges:
        ids = [str(flow_id) for flow_id in edge["ids"] if str(flow_id) in marked]
        if ids:
            edge["possible_reversal"] = {"count": len(ids), "ids": ids}
    return result


def question_counts(case_id):
    """Case-wide pending questions of active sources by kind (L2): an own
    direction, a two-ended orientation, or whether a row moved money."""
    from .table_amount_sign import QUESTION
    from .table_cancellation_links import active_support_sql
    counts = {"direction": 0, "orientation": 0, "status": 0, "possible_reversal": 0}
    for row in db.q_raw(f"""
            select json_extract_string(json_extract_string(r.details_json,'$.{QUESTION}'),'$.field') field,
                   count(*) n
            from import_records r join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
            where r.case_id=? and r.disposition='unresolved' and contains(r.details_json,'"{QUESTION}"')
              and {active_support_sql('p')} group by 1""", [case_id]):
        if row["field"] in counts:
            counts[row["field"]] += row["n"]
    from .table_amount_sign import SUSPECT_FIELD
    counts["possible_reversal"] = db.q_raw(f"""
        select count(*) n from import_records r join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        where r.case_id=? and contains(r.details_json,'"{SUSPECT_FIELD}"') and {active_support_sql('p')}
          and not exists(select 1 from flow_sources fs join statement_reversal_links x using(case_id,flow_id)
              where fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no)""",
        [case_id])[0]["n"]
    counts["own_transfer"] = db.q_raw(
        "select count(*) n from effective_flows where case_id=? and own_transfer='unknown'", [case_id])[0]["n"]
    return counts


def direction_question_export_note(count, counts=None):
    """count: rows of this export whose own direction waits; counts: the
    case's two-ended and status questions, stated apart."""
    parts = [f"{count} 条记录收付方向未能认定"] if count else []
    counts = counts or {}
    if counts.get("orientation"):
        parts.append(f"本案 {counts['orientation']} 条两端式记录付收方向未能认定")
    if counts.get("status"):
        parts.append(f"本案 {counts['status']} 条记录是否动账未能认定")
    note = ("另有 " + "，".join(parts) + "，均待判定，未计入资金统计") if parts else ""
    if counts.get("possible_reversal"):
        suspect = (f"本案 {counts['possible_reversal']} 条记录可能为冲正（含未配对的冲正行）、未能证明，"
                   "已按证明的方向计入或待判定")
        note = f"{note}；{suspect}" if note else suspect
    if counts.get("own_transfer"):
        own = f"本案 {counts['own_transfer']} 条本人账户内划转收付方向未能认定，未计入收支，单列待判定"
        note = f"{note}；{own}" if note else own
    return note


_QUESTION_ROLES = {"status": "状态格", "amount": "金额格", "income": "收入格", "expense": "支出格", "flag": "标志格",
                   "payer": "付款方格", "payee": "收款方格",
                   "balance_before": "交易前余额格", "balance": "余额格", "summary": "摘要格", "channel": "交易类型格",
                   "currency": "币种格"}


def direction_question_note(case_id, flow_id):
    """The explanation the yellow dot opens: the original row, its cells and why."""
    from .table_amount_sign import QUESTION, valid_question
    from .table_cancellation_links import active_support_sql
    rows = db.q_raw(f"""
        select r.source_row,r.member_path,r.details_json from flow_sources fs
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        where fs.case_id=? and fs.flow_id=? and r.disposition='unresolved'
          and contains(r.details_json,'"{QUESTION}"') and {active_support_sql('p')}
        order by r.source_id,r.record_no limit 1""", [case_id, int(flow_id)])
    if not rows:
        return own_transfer_note(case_id, flow_id) or reversal_suspect_note(case_id, flow_id)
    details = json.loads(rows[0]["details_json"])
    if not valid_question(details.get(QUESTION)):
        return None
    question = json.loads(details[QUESTION])
    cells = "、".join(f"{_QUESTION_ROLES.get(cell['role'], '原格')}第 {cell['column']} 列「{cell['raw'] or '空'}」"
                     for cell in question["cells"] if cell["role"] != "summary" or cell["raw"])
    subject = {"status": "是否动账", "currency": "币种"}.get(question.get("field"), "收付方向")
    return f"原第 {rows[0]['source_row']} 行：{cells}。{question['reason']}。规则未能认定{subject}，待判定；本行未计入资金统计。"


def own_transfer_note(case_id, flow_id):
    """Why a move inside one account counts on neither side (own_transfers)."""
    rows = db.q_raw("""select s.source_row from effective_flows f
        left join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
        where f.case_id=? and f.id=? and f.own_transfer='unknown' order by s.source_id,s.source_row limit 1""",
                    [case_id, int(flow_id)])
    if not rows:
        return None
    row = f"原第 {rows[0]['source_row']} 行：" if rows[0]["source_row"] is not None else ""
    return f"{row}付款方与收款方是同一账户，原件的收付标志和余额定不出方向。本行是本人账户内划转，未计入收支，待判定。"


def reversal_suspect_note(case_id, flow_id):
    """Name both issues if two registrations mark the same counted row."""
    from .table_structure_reading import BESIDE_FIELD, BESIDE_NOTE
    from .table_amount_sign import SUSPECT_FIELD, SUSPECT_REASON_FIELD
    from . import statement_offsets
    if peer := statement_offsets.partners(case_id, [flow_id]):
        return (f"与另一份明细的流水 {peer[int(flow_id)]} 配对。原件写明冲正，流水号一致，"
                "收付相反且余额复原。两行保留原值和来源，均未计入资金统计。")
    from .table_cancellation_links import active_support_sql
    rows = db.q_raw(f"""
        select r.source_row,r.details_json from flow_sources fs
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        where fs.case_id=? and fs.flow_id=? and {active_support_sql('p')}
          and (contains(r.details_json,'"{SUSPECT_FIELD}"') or contains(r.details_json,'"{BESIDE_FIELD}"'))
        order by r.source_id,r.record_no""", [case_id, int(flow_id)])
    notes = {}
    for row in rows:
        details = json.loads(row["details_json"])
        label = f"原第 {row['source_row']} 行"
        if BESIDE_FIELD in details:
            notes.setdefault(BESIDE_FIELD, f"{label}。{BESIDE_NOTE}")
        if SUSPECT_FIELD in details:
            reason = details.get(SUSPECT_REASON_FIELD, "")
            # An unmatched reversal has no partner row: only this row is stated.
            counted = "两条都" if details.get(SUSPECT_FIELD) else "本行"
            notes.setdefault(SUSPECT_FIELD, f"{label}：{reason}。{counted}按余额等证明的方向计入（证明不了的待判定）。")
    return " ".join(notes.values()) or None


def attach_graph(case_id, canvas_id, result, view=None):
    """Attach source relationships without modifying existing money edges."""
    rows = selected_rows(case_id, canvas_id=canvas_id)
    if not rows:
        return result
    rows, _ = frame_rows(case_id, canvas_id, view, rows)
    by_node = {node["account"]: node for node in result["nodes"]}
    by_edge = {(edge["source"], edge["target"]): edge for edge in result["edges"]}
    declarations = db.q_raw("select account,name from effective_main_accounts where case_id=?", [case_id])
    main_accounts = {item["account"] for item in declarations}
    main_names = defaultdict(set)
    for item in declarations:
        if item["name"]:
            main_names[item["name"]].add(item["account"])
    added_nodes = set()
    for row in rows:
        present_accounts = set()
        sides = ("self", "source_counter") if row["source_ledger"]["direction"] == "unknown" else ("payer", "payee")
        for side in sides:
            account = row["source_counter_id"] if side == "source_counter" else row[side + "_account"]
            if not account or account in present_accounts:
                continue
            present_accounts.add(account)
            if account not in by_node:
                node = {"account": account, "name": row[side + "_name"] or "", "is_main": int(account in main_accounts), "is_same_name": 0,
                        "in_cnt": 0, "out_cnt": 0, "in_amt": "0.00", "out_amt": "0.00", "in_totals": [], "out_totals": []}
                result["nodes"].append(node)
                by_node[account] = node
                added_nodes.add(account)
            if account in added_nodes and any(other != account for other in main_names.get(row[side + "_name"], ())):
                by_node[account]["is_same_name"] = 1
            by_node[account].setdefault("source_ledger", {"count": 0, "unknown_effect_count": 0})
            by_node[account]["source_ledger"]["count"] += 1
            by_node[account]["source_ledger"]["unknown_effect_count"] += row["source_ledger"]["economic_effect"] == "unknown"
        if not row["payer_account"] or not row["payee_account"]:
            continue
        key = row["payer_account"], row["payee_account"]
        if key not in by_edge:
            edge = {"source": key[0], "target": key[1], "source_name": row["payer_name"] or "",
                    "target_name": row["payee_name"] or "", "cnt": 0, "total": None, "amount_totals": [],
                    "currencies": [], "ids": [], "summaries": [], "kind": "source_ledger"}
            result["edges"].append(edge)
            by_edge[key] = edge
        edge = by_edge[key]
        edge.setdefault("source_ledger", {"count": 0, "records": []})
        edge["source_ledger"]["count"] += 1
        edge["source_ledger"]["records"].append({"id": str(row["id"]), "amount": format(money_decimal(row["amount"]), ".2f"),
            "currency": row["currency"] or "", "summary": row["summary"] or "", **row["source_ledger"]})
        edge["ids"] = list(dict.fromkeys([*edge["ids"], int(row["id"])]))
    questions = direction_questions(case_id, [row["id"] for row in rows])
    for edge in result["edges"]:
        if "source_ledger" in edge:
            records = edge["source_ledger"]["records"]
            pending = [item["id"] for item in records if item["id"] in questions]
            if pending and edge.get("kind") == "source_ledger":
                # The yellow dot of a row the rules and 2+1 left undecided.
                edge["direction_question"] = {"count": len(pending), "ids": pending}
            edge["source_ledger_label"] = "来源记账 " + "；".join(label(item) for item in records[:3])
            if len(records) > 3:
                edge["source_ledger_label"] += f" 等{len(records)}条"
    if added_nodes:
        from . import evidence_resolution
        evidence_resolution.decorate_accounts(case_id, [by_node[key] for key in added_nodes],
            source_sql="select * from effective_visible_flows where case_id=? and id in (select unnest(?::bigint[]))",
            params=[case_id, [int(row["id"]) for row in rows]])
    result["source_ledger"] = {"count": len(rows), "unknown_effect_count": sum(row["source_ledger"]["economic_effect"] == "unknown" for row in rows)}
    return result
