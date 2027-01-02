"""Source ledger observations, distinct from economic transfer conclusions."""
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal, localcontext
from functools import cache, cached_property, lru_cache
import hashlib
import json
import os
import re
import tempfile

import duckdb

from . import code_identity, db, flow_remarks, table_direction_recheck, table_time_formats, transaction_time
from .money import money_decimal

POLICY = "source-ledger-observations-v1"
UNORIENTED_POLICY = "source-ledger-unoriented-v1"
SOURCE_OBSERVATION_POLICY = "source-ledger-unoriented-v2"
FIELD = "source_ledger_evidence"
# The own account and card a row writes, where it keeps no snapshot (own_card).
OWN_CARD_FIELD = "own_card_beside"
OWN_CARD_BYTES = 1024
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
    encoded = _json(result)
    if len(encoded.encode("utf-8")) > MAX_BYTES:
        raise ValueError("来源记账语义超出单条处理范围")
    return encoded


# What the journal says of a row whose original writes no currency at all: no such column, or the cell left blank.
# The last is also said of a row whose currency nobody could read, which then carries the issue ``invalid_currency``.
BLANK_CURRENCY = ("沿用普通表格历史默认币种CNY；来源未提供币种", "原表币种栏本行为空，按人民币计", "来源币种未明确，按原始记录保留")


def currency_of(evidence, basis=None):
    """The posting's currency: as its original writes it, else the CNY that a table without a currency column or a
    blank cell counts in (the maintainer's rule). "" where the original writes one nobody could read.

    A row that moves no money keeps its currency as written; the journal's ``basis`` says that nothing was."""
    kept = evidence["row"]["currency"] if evidence["kind"] != "ledger" else ""
    if evidence["source_currency"] or kept in _iso():
        return evidence["source_currency"] or kept
    return "CNY" if basis in BLANK_CURRENCY and "invalid_currency" not in evidence["issues"] else ""


def unread_currency_members(case_id, sources):
    """The tables of these sources that write a currency somewhere nobody could read, such as a foreign one above the
    header, as {(source_id, member_path)}: a blank of theirs says nothing. The import asks that of the rows that move
    money only, and keeps the plain default on the zero ones."""
    from .table_import import UNBOUND_CURRENCY_BASIS
    return {(row["source_id"], row["member_path"]) for row in db.q_raw("""select distinct source_id,member_path from import_records
        where case_id=? and source_id in (select unnest(?::varchar[])) and json_extract_string(details_json,'$.currency_basis')=?""",
        [case_id, sorted(sources), UNBOUND_CURRENCY_BASIS])} if sources else set()


def _iso():
    from . import table_import
    return table_import._ISO_CURRENCIES


def own_card(account, card):
    """The own card of a row that keeps no snapshot, such as one whose income and expense stand in two columns.

    A cell that writes none ("--", 无) or more than a number names no card.
    """
    encoded = _json({"account": account, "card": card})
    try:
        return validate_own_card(encoded)
    except ValueError:
        return None


def validate_own_card(encoded):
    """Validate the package boundary before using a persisted own card."""
    from . import counterparty
    value = json.loads(encoded) if isinstance(encoded, str) and len(encoded.encode("utf-8")) <= OWN_CARD_BYTES else None
    if (not isinstance(value, dict) or set(value) != {"account", "card"}
            or not all(counterparty.given(item) for item in value.values()) or value["account"] == value["card"]):
        raise ValueError("来源本方卡号无效")
    return encoded


@lru_cache(4096)
def states_direction(text, direction):
    """Whether a flag as written says that its row moved so: the one test of the table reading and of validate()."""
    from . import table_amount_sign, table_import
    word = table_import._enum(text)
    return (word in (table_import._IN if direction == "in" else table_import._OUT)
            or direction in (table_amount_sign.flag_word(word, beside=True), table_amount_sign.coded_direction(text)))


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
            and not states_direction(value["source_direction"], value["direction"])):
        # F6: a writing whose meaning is unique (存, 来账, 借（支出）) states its direction too, and so does a bank's code.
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


def _ordinary(encoded):
    """Whether the module finds ordinary evidence of a payment that counts, which ``validate`` accepts.

    False says nothing: ``validate`` judges it. The words of direction and currency are looked up here."""
    from . import native, table_import
    if native.module is None:
        return False
    try:
        flag, direction, currency = native.module.ordinary_evidence(encoded, POLICY, MAX_BYTES)
    except (native.module.Declined, TypeError, UnicodeError):
        return False
    return (not currency or currency in table_import._ISO_CURRENCIES) and states_direction(flag, direction)


def _profiles(*, unoriented=False, extended=False):
    from . import table_import
    profiles = table_import.SOURCE_OBSERVATION_PROFILES if extended else table_import.UNORIENTED_PROFILES if unoriented else table_import.SOURCE_LEDGER_PROFILES
    return ",".join("'" + item + "'" for item in sorted(profiles))


def install_source_views(connection):
    from .table_cancellation_links import active_support_sql
    # Program readbacks of pre-v33 originals are case revision evidence.
    # They are never injected into the historical registration or receipt.
    connection.execute("""create table if not exists reversal_readbacks (
        case_id integer not null, source_id varchar not null, record_no bigint not null,
        record_key varchar not null, journal_sha256 varchar not null, proof varchar not null,
        primary key(case_id,source_id,record_no))""")
    connection.execute(f"""create or replace view source_ledger_records as
        with _ledger_active_sources as materialized (
            select p.case_id,p.source_id,p.parser_version from import_sources p
            where p.parser_version in ({_profiles()}) and {active_support_sql('p')}
        )
        select r.*,json_extract_string(r.details_json,'$.{FIELD}') ledger_evidence,
            m.sha256 member_sha256
        from import_records r join _ledger_active_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        where contains(r.details_json,'\"{FIELD}\"')
          and json_extract_string(r.details_json,'$.{FIELD}') is not null
          and (json_extract_string(json_extract_string(r.details_json,'$.{FIELD}'),'$.policy')<>'{UNORIENTED_POLICY}'
               or p.parser_version in ({_profiles(unoriented=True)}))
          and (json_extract_string(json_extract_string(r.details_json,'$.{FIELD}'),'$.policy')<>'{SOURCE_OBSERVATION_POLICY}'
               or p.parser_version in ({_profiles(extended=True)}))""")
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
    # The own cards a restored case's originals listed under a heading that does not say whose they are (mirror_cards),
    # where its package was written before the cells above travelled with it.
    connection.execute("""create table if not exists restored_own_cards (
        case_id integer not null,account varchar not null,card varchar not null,primary key(case_id,account,card))""")
    # And the files of such a package that may have had cells: the case asks for their originals (upgrade_reread).
    if not connection.execute("select 1 from duckdb_tables() where database_name=current_database() and table_name='restored_without_cells'").fetchone():
        from . import table_import
        connection.execute("create table restored_without_cells (case_id integer not null,source_id varchar not null,primary key(case_id,source_id))")
        # Once, for the cases restored before this was kept: of their files without a cell nobody knows why they have none.
        connection.execute("""insert into restored_without_cells select case_id,source_id from import_sources s
            where origin='package' and parser_version in (select unnest(?::varchar[]))
                and not exists(select 1 from import_identity_cells c where c.case_id=s.case_id and c.source_id=s.source_id)""",
                           [sorted(table_import.READING_PROFILES)])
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
    connection.execute(flow_remarks.VIEW_SQL)
    connection.execute("""create table if not exists source_index_marks (
        case_id bigint primary key,program varchar not null,inputs varchar not null,outputs varchar not null)""")
    _refresh_stale(connection)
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
    # F48).
    # A case with typed sources judges each number once for every table
    # (card_accounts, evidence_resolution), so its rows are read there.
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


# The texts of the views over cards and visible records. Each takes the relations it reads by name, so that one
# text serves both the view over every record and scoped_flows, which gives it the few records asked for.
def card_bindings_sql(flows="flows", cards="flow_source_cards", judged="card_accounts"):
    return f"""
        select case_id,card,account from {judged}
        union all select distinct c.case_id,coalesce(k.account,c.own_card) card,coalesce(a.account,c.own_account) account
        from (select * from {cards} where case_id not in (select case_id from resolution_state)) c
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


def _source_record_pages(connection, case_id, source_id=None):
    if source_id is not None:
        sources = [(case_id, source_id)]
    else:
        scope, parameters = (" where case_id=?", [case_id]) if case_id is not None else ("", [])
        sources = connection.execute("select case_id,source_id from import_sources" + scope +
                                     " order by case_id,source_id", parameters).fetchall()
    for source_case, source_id in sources:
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
    marks, facts = _index_marks(connection), _index_facts(connection)
    for case in sorted(marks.keys() | facts.keys()):
        if not _is_marked(marks.get(case), facts.get(case, ("", ""))):
            refresh_index(connection, case)


@contextmanager
def index_unmoved(connection, case_id):
    """Around the removal of sources no flow rests on: the index holds nothing of theirs, so its mark stays with it."""
    marked = _is_marked(_index_marks(connection, case_id).get(case_id), _index_facts(connection, case_id).get(case_id, ("", "")))
    yield
    if marked:
        _mark_index(connection, case_id)


def refresh_index(connection, case_id=None, source_id=None):
    """Rebuild by default; a source scope only adds immutable source support."""
    # An added source keeps the mark only where the index was whole without it.
    whole = source_id is None or _is_marked(
        _index_marks(connection, case_id).get(case_id),
        _index_facts(connection, case_id, source_id).get(case_id, ("", "")))
    if source_id is None:
        scope, parameters = (" where case_id=?", [case_id]) if case_id is not None else ("", [])
        connection.execute("delete from source_ledger_index" + scope, parameters)
    for source_case, record_source, record_nos in _source_record_pages(connection, case_id, source_id):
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
    refresh_cards(connection, case_id, source_id)
    if whole:
        _mark_index(connection, case_id)


def refresh_cards(connection, case_id=None, source_id=None):
    """Keep source-owned card aliases independently of financial deduplication."""
    from .table_cancellation_links import active_support_sql
    if source_id is None:
        scope, parameters = (" where case_id=?", [case_id]) if case_id is not None else ("", [])
        connection.execute("delete from flow_source_cards" + scope, parameters)
    stating = None
    for source_case, record_source, record_nos in _source_record_pages(connection, case_id, source_id):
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
        # The rows without a snapshot; the record they book says which end is their own. Most sources have none.
        if stating is None or stating[0] != (source_case, record_source):
            stating = (source_case, record_source), connection.execute(f"""select 1 from import_records
                where case_id=? and source_id=? and contains(details_json,'"{OWN_CARD_FIELD}"') limit 1""",
                [source_case, record_source]).fetchone()
        if stating[1] is None:
            continue
        connection.execute(f"""insert into flow_source_cards(case_id,flow_id,role,own_account,own_card)
            with stated as materialized (
                select r.record_no,json_extract_string(r.details_json,'$.{OWN_CARD_FIELD}') own from import_records r
                where r.case_id=? and r.source_id=? and r.record_no between ?::bigint and ?::bigint
                  and contains(r.details_json,'"{OWN_CARD_FIELD}"')
                  and exists(select 1 from import_sources p where p.case_id=r.case_id and p.source_id=r.source_id
                             and {active_support_sql('p')})
            ), written as materialized (
                select f.flow_id,json_extract_string(s.own,'$.account') own_account,json_extract_string(s.own,'$.card') own_card
                from stated s join flow_sources f on f.source_row=s.record_no
                where f.case_id=? and f.source_id=? and f.source_row between ?::bigint and ?::bigint)
            select distinct f.case_id,f.id,case w.own_account when f.payer_account then 'payer'
                when f.payee_account then 'payee' else 'self' end,w.own_account,w.own_card
            from written w join flows f on f.id=w.flow_id and f.case_id=? and f.self_account=w.own_account
            on conflict(case_id,flow_id,role,own_account,own_card) do nothing""",
            [source_case, record_source, record_nos[0], record_nos[-1],
             source_case, record_source, record_nos[0], record_nos[-1], source_case])


def install_visible_view(connection, projection_sql):
    # Both branches used the same row from flows. Test membership by
    # case and ID instead of materializing every wide row in both books.
    # The ledger index is unique on (case_id, flow_id), so an observation
    # present in both sets still appears exactly once.
    connection.execute("create or replace view source_visible_flows as" + source_visible_sql())
    connection.execute("create or replace view effective_visible_flows as " + with_counter_sql(
        projection_sql.replace("from source_effective_flows f", "from source_visible_flows f")))


def open_currency_twins_sql(case=None):
    """(case_id, flow_id, kept_id, currency): the prints of one posting of which some write a currency nobody can
    read (01) and another original names it. The one read first is kept, so that what the user drew or judged of it
    stands, and reads the currency named; the others are not counted.

    The same own account, moment, amount, balance and way, out of no common original, and a transaction number or a
    clock to tell it by: two accounts of one number may open with the same sum on one day. A file of an archive and a
    table of a workbook are originals of their own, as they are uploaded one by one. One without a number is
    one with a number where nothing else is alike, and one without a balance is one with a balance where the other
    party and the summary are as well, as between prints of one currency (import_posting_overlap). Several alike in
    one original are matched one to one within the same printed hour. A whole day can overlap
    an hour, but cannot mediate between different hours. A damaged competitor is still a
    competitor. Read from the records as they stand, so that withdrawing one gives the others back."""
    from . import own_transfers
    from .currency_twin_proof import open_spelling_sql, print_evidence_sql
    from .principal_ledger import KNOWN_CURRENCIES
    from .table_cancellation_links import active_support_sql
    known = "(" + ",".join(f"'{name}'" for name in KNOWN_CURRENCIES) + ")"
    chosen = f"and f.case_id={case}" if case is not None else ""
    sources = f"and s.case_id={case}" if case is not None else ""
    facts = ("coalesce(trade_time_utc,trade_time) moment,trade_time_utc is not null zoned,amount,balance,"
             "f.self_account=f.payer_account paid,coalesce(trade_no,'') number,"
             "trade_time<>date_trunc('day',trade_time) clocked,f.payer_account,f.payee_account,"
             "coalesce(f.payer_name,'') payer,coalesce(f.payee_name,'') payee,coalesce(f.summary,'') said")
    keys = "case_id,own,moment,zoned,amount,paid"
    spelled = "left join account_spellings s on s.case_id=f.case_id and s.raw=f.self_account"
    records = f"(select * from import_records where case_id={case})" if case is not None else "import_records"
    # A posting printed in several files is judged beside the rows of each of them: alone where it is so in all.
    placed = f"""select * exclude(source_id,member_path,nth,alone,single,earliest,latest,intact,declaration),
            max(nth) nth,bool_and(alone) alone,bool_and(single) single,max(latest) printed_hour,max(declaration) declaration,
            bool_and(intact) and coalesce(min(earliest),-1)=max(latest)
                and min(declaration) is not distinct from max(declaration) proved
          from (select *,row_number() over (partition by {keys},balance,number,named,source_id,member_path,latest order by id) nth,
            count(*) over (partition by {keys},balance,named,source_id,member_path)=1 alone,
            count(*) over (partition by {keys},named,source_id,member_path)=1 single
          from (select p.*,o.* exclude(case_id,flow_id) from"""
    printed = """print_files o on o.case_id=p.case_id and o.flow_id=p.id)) group by all"""
    # Each file of an upload, each table of a workbook is an original of its own. The files come by the flows' own
    # links, never by source: every record of one would meet every record of it. The records stream past the links.
    return f"""
        with open_rows as materialized (
          select f.case_id,f.id,coalesce(s.account,f.self_account) own,'' named,upper(trim(f.currency)) written,{facts} from flows f {spelled}
            where upper(trim(coalesce(f.currency,''))) not in {known} and trim(coalesce(f.currency,''))<>'' and amount>0
              and coalesce(f.self_account,'')<>'' and trade_time is not null
              and (coalesce(trade_no,'')<>'' or trade_time<>date_trunc('day',trade_time)) {chosen}
        ), named_rows as materialized (
          select p.* from (select f.case_id,f.id,coalesce(s.account,f.self_account) own,f.currency named,{facts} from flows f {spelled}
            where f.currency in {known} and exists (select 1 from open_rows) {chosen}) p
            semi join open_rows w using({keys})
        ), print_links as materialized (
          select l.case_id,l.flow_id,l.source_id,l.source_row,case when not p.zoned and not p.clocked then p.moment end marker
          from flow_sources l
          join (select case_id,id,zoned,clocked,moment from open_rows semi join named_rows using({keys})
                union all select case_id,id,zoned,clocked,moment from named_rows) p
            on p.case_id=l.case_id and p.id=l.flow_id
          semi join (select s.case_id,s.source_id from import_sources s where {active_support_sql('s')} {sources}) s
            on s.case_id=l.case_id and s.source_id=l.source_id
        ), print_files as materialized (
          {print_evidence_sql(records)}
        ), open_prints as materialized (
          {placed} open_rows p join {printed}
        ), named_prints as materialized (
          {placed} named_rows p join {printed}
        ), print_pairs as materialized (
          select o.case_id,o.id flow_id,n.id named_id,n.named currency,greatest(o.printed_hour,n.printed_hour) printed_hour,
                 o.proved and n.proved and o.declaration is not distinct from n.declaration supported
          from open_prints o join named_prints n using({keys})
          where {own_transfers._whole('o.own')} and {open_spelling_sql('o.written')}
            and (o.clocked or {own_transfers._whole('o.number')})
            and (o.balance=n.balance and (o.number=n.number and (
                  not o.proved or not n.proved or o.printed_hour=n.printed_hour and o.nth=n.nth
                  or (o.printed_hour=-1 or n.printed_hour=-1) and o.alone and n.alone)
              or (o.number='')<>(n.number='') and o.clocked and o.alone and n.alone)
            or (o.balance is null)<>(n.balance is null) and o.clocked and o.single and n.single
              and (o.number=n.number or o.number='' or n.number='') and (o.payer_account,o.payee_account,o.payer,o.payee,o.said)
                is not distinct from (n.payer_account,n.payee_account,n.payer,n.payee,n.said))
        ), print_origins as materialized (
          select p.case_id,p.flow_id,p.named_id,a.source_id,a.member_path from print_pairs p
          join print_files a on a.case_id=p.case_id and a.flow_id=p.flow_id
        ), one_original as materialized (
          select distinct p.case_id,p.flow_id,p.named_id from print_origins p
          join print_files b on b.case_id=p.case_id and b.flow_id=p.named_id and b.source_id=p.source_id and b.member_path=p.member_path
        ), one_posting as materialized (
          select case_id,flow_id,min(named_id) named_id,min(currency) currency,max(printed_hour) printed_hour from print_pairs p
          anti join one_original s using(case_id,flow_id,named_id)
          group by case_id,flow_id having bool_and(supported) and count(distinct currency)=1 and count(distinct named_id)=1
        ), compatible as materialized (
          -- A date alone cannot connect copies at two different hours through a common print.
          select * from one_posting qualify count(distinct nullif(printed_hour,-1)) over (partition by case_id,named_id)<=1
        ), its_prints as materialized (
          select case_id,named_id,flow_id,currency from compatible
          union select case_id,named_id,named_id,currency from compatible
        )
        select case_id,flow_id,min(flow_id) over (partition by case_id,named_id) kept_id,currency from its_prints"""


def settled_flows_sql(case_id, *, every=False, assumed=True):
    """The records of a case for a reader of ``flows`` itself: each posting once, in the currency an original names.

    ``every``: with the prints that are not counted, as they are written. Whoever compares, groups or shows the
    currency of a stored row reads this: the row kept of two prints may be the one whose own cell nobody can read.
    ``assumed``: a row whose original states no currency, counted by one that does, in the currency stated there."""
    from . import assumed_currency
    if assumed and (shown := assumed_currency.of_case(case_id, settled=True)):
        book = settled_flows_sql(case_id, every=every, assumed=False)
        return f"(select f.* replace(coalesce(assumed.currency,f.currency) as currency) from {book} f {shown} where f.case_id={int(case_id)})"
    from .principal_ledger import KNOWN_CURRENCIES
    if not db.q_raw("""select 1 from flows where case_id=? and trim(coalesce(currency,''))<>''
            and upper(trim(currency)) not in (select unnest(?::varchar[])) limit 1""", [case_id, list(KNOWN_CURRENCIES)]):
        return "flows"
    if every:
        return f"""(select f.* replace(coalesce(twin.currency,f.currency) as currency) from flows f
            left join ({open_currency_twins_sql(int(case_id))}) twin on twin.case_id=f.case_id and twin.flow_id=f.id
              and twin.flow_id=twin.kept_id where f.case_id={int(case_id)})"""
    return f"""(select f.* replace(coalesce(twin.currency,f.currency) as currency) from flows f
        left join ({open_currency_twins_sql(int(case_id))}) twin on twin.case_id=f.case_id and twin.flow_id=f.id
        where f.case_id={int(case_id)} and (twin.flow_id is null or twin.flow_id=twin.kept_id))"""


def _visible_condition(effective):
    """Membership shared by full display and the single-row original reader."""
    return f"""l.flow_id is not null or exists (
            select 1 from {effective} a where a.case_id=f.case_id and a.id=f.id)
          -- A pair of two files counts nowhere, and stays among the records it can be looked up in.
          or exists(select 1 from case_reversals x where x.case_id=f.case_id and x.flow_id=f.id and x.paired)"""


def source_visible_sql(flows="flows", ledger="source_ledger_index", effective="source_effective_flows", case=None):
    # The own card is the one the projection reads anyway (self_source_card, with_counter_sql);
    # joined here too, every reader of either view would derive it twice.
    from . import counterparty_copies
    return f"""
        select f.* replace(coalesce(twin.currency,assumed.currency,lent.currency,f.currency) as currency),coalesce(l.counter_account,'') source_counter_account,
            coalesce(l.counter_name,'') source_counter_name,coalesce(l.counter_bank,'') source_counter_bank,
            ''::varchar source_own_card
        from {counterparty_copies.filled(flows)} f left join {ledger} l on l.case_id=f.case_id and l.flow_id=f.id
        left join ({open_currency_twins_sql(case)}) twin on twin.case_id=f.case_id and twin.flow_id=f.id and twin.flow_id=twin.kept_id
        left join assumed_currencies assumed on assumed.case_id=f.case_id and assumed.flow_id=f.id and assumed.settled
        left join lent_currencies lent on lent.case_id=f.case_id and lent.flow_id=f.id
        where {_visible_condition(effective)}"""


def with_counter_sql(projection_sql, endpoints="resolved_endpoints"):
    return ("select f.* replace (coalesce(f.self_source_card,'') as source_own_card),coalesce(e.entity_id,'') source_counter_id from (" +
            projection_sql + f") f left join {endpoints} e on e.case_id=f.case_id and e.flow_id=f.id and e.role='counter'")


def _commit_records(case_id, source_id, batch_id, records, *, verified_links=None):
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
    # A disputed pair may reuse only the live prints just verified in this rebuild.
    remaining = {record["record_no"]: record for record, _ in records} if verified_links is None else {}
    matched, after = dict(verified_links or {}), None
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


@contextmanager
def _commit_snapshot(case_id, source_id):
    """Drain the transaction's shared cursor before source publication writes."""
    from .import_staging import MAX_SPOOL_BYTES
    from .import_validation import IntegrityError

    with tempfile.TemporaryFile(mode="w+b", prefix="funds-trace-ledger-", dir=db.DATA_DIR) as stream:
        if hasattr(os, "fchmod"):
            os.fchmod(stream.fileno(), 0o600)
        cursor = db.con().execute("""select record_no,member_path,member_sha256,source_row,disposition,ledger_evidence
            from source_ledger_records where case_id=? and source_id=? order by record_no""",
                                  [case_id, source_id])
        columns = [column[0] for column in cursor.description]
        digest, count, size = hashlib.sha256(), 0, 0
        while batch := cursor.fetchmany(_COMMIT_CHUNK):
            for values in batch:
                encoded = (json.dumps(dict(zip(columns, values)), ensure_ascii=False,
                                      separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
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


def reopen_numbered_return(case_id, originals, *, verified_links=None):
    """Publish only previously unlinked originals of a disputed pair.

    These are the original positive observations, under the batch that
    supplied the proof. The import decision and receipt stay unchanged.
    The caller holds the case rebuild transaction and has just checked
    both physical rows. A subsequent rebuild uses the same links and IDs.
    """
    from . import import_validation, two_ended_reversals
    source = originals[0]["source_id"]
    operations = db.q_raw("""select distinct o.batch_id from import_source_operations o
            join batches b on b.case_id=o.case_id and b.id=o.batch_id
            where o.case_id=? and o.source_id=? and o.active""", [case_id, source])
    if len(operations) != 1 or any(row["source_id"] != source for row in originals):
        raise import_validation.IntegrityError("missing original operation for a disputed reversal")
    records = [({"record_no": row["record_no"], "member_path": row["member_path"],
                 "member_sha256": row["member_sha256"], "source_row": row["position"]}, row) for row in originals]
    _commit_records(case_id, source, operations[0]["batch_id"], records, verified_links=verified_links)
    actual = {r["source_row"]: r for r in db.q_raw(f"""select s.source_row,s.flow_id,
            {','.join('f.' + k for k in FLOW_FIELDS)} from flow_sources s join flows f
              on f.case_id=s.case_id and f.id=s.flow_id
            where s.case_id=? and s.source_id=? and s.source_row in (select unnest(?::bigint[]))""",
            [case_id, source, [row["record_no"] for row in originals]])}
    for original in originals:
        stored = actual.get(original["record_no"])
        if not stored or two_ended_reversals.print_identity(stored) != two_ended_reversals.print_identity(original):
            raise import_validation.IntegrityError("disputed reversal observation changed")
        original["id"] = stored["flow_id"]
    if any(row.get("identity") for row in originals):
        from . import evidence_resolution
        evidence_resolution.rebuild(case_id)


def reopen_held(case_id, legs, copies):
    """Attach a held row to its unique, exact active print or publish its own retained observation."""
    from . import reversal_support, two_ended_reversals as endpoints
    from .table_cancellation_links import active_support_sql
    missing = [leg for leg in legs if leg["id"] is None]
    if not missing:
        return
    ids = sorted(set().union(*(copies[leg["record_no"]] for leg in missing)))
    live = db.q_raw(f"""select f.id,{','.join('f.' + k for k in FLOW_FIELDS)}
            from flows f join batches b on b.case_id=f.case_id and b.id=f.batch_id
            where f.case_id=? and f.id in (select unnest(?::bigint[])) and exists (
                select 1 from flow_sources s join import_sources p using(case_id,source_id)
                join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
                where s.case_id=f.case_id and s.flow_id=f.id and r.disposition<>'removed' and {active_support_sql('p')})""",
            [case_id, ids]) if ids else []
    matched = {}
    for leg in missing:
        number = leg["record_no"]
        if not copies[number]:
            continue
        candidates = [row for row in live if row["id"] in copies[number]]
        exact = [row["id"] for row in candidates if endpoints.print_identity(row) == endpoints.print_identity(leg)]
        if len(exact) == 1:
            matched[number] = exact[0]
        elif (len(copies[number]) != 1 or len(candidates) != 1
              or not reversal_support.separate_print(case_id, leg, candidates[0])):
            return  # No unique, verified print. Never invent an observation or fill in a missing balance.
    reopen_numbered_return(case_id, missing, verified_links=matched)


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
            if record["disposition"] != "cancelled" and _ordinary(record["ledger_evidence"]):
                continue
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


# Only the registered time evidence decides this. A mention in a description or note does not.
_BOUND_CLOCK = f"""case when contains(r.details_json,'{table_time_formats.DAY_BOUND_POLICY}')
    then json_extract_string(json_extract_string(r.details_json,'$.source_time_evidence'),'$.policy')
        ='{table_time_formats.DAY_BOUND_POLICY}' else false end"""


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
            unread = {}
            for source_id, numbers in _named_pages(connection, case_id, wanted, members, originals):
                bounds = [case_id, source_id, numbers[0], numbers[-1], numbers]
                rows, blank = [], []
                with db.raw_rows(f"""select r.case_id,r.source_id,r.record_no,r.member_path,r.source_row,
                    r.disposition,r.reason_code,r.ledger_evidence,s.flow_id,{_BOUND_CLOCK} bound_clock,
                    json_extract_string(r.details_json,'$.currency_basis') currency_basis,
                    case when r.disposition='cancelled' and r.reason_code='matched_cancellation'
                        then json_object('cancellation_role',json_extract_string(r.details_json,'$.cancellation_role'),
                            'paired_record_no',json_extract_string(r.details_json,'$.paired_record_no'))
                        else '{{}}' end details_json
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
                        row["evidence"]["currency"] = currency_of(evidence, row.pop("currency_basis"))
                        if row["evidence"]["currency"] and not currency_of(evidence):
                            blank.append(row)
                        row["evidence"]["row"] = {key: evidence["row"][key] for key in (
                            "self_account", "balance", "trade_time", "trade_time_utc")}
                        if "counterparty" in evidence:
                            row["evidence"]["counterparty"] = evidence["counterparty"]
                        rows.append(row)
                        del evidence
                if blank and source_id not in unread:
                    unread[source_id] = unread_currency_members(case_id, {source_id})
                for row in blank:
                    if (source_id, row["member_path"]) in unread[source_id]:
                        row["evidence"]["currency"] = ""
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
            ['$.header_scope','$.source_currency','$.row.self_account','$.own_card','$.direction','$.kind','$.row.trade_time','$.row.trade_time_utc',
             '$.row.currency','$.issues']) e,json_extract_string(r.details_json,'$.currency_basis') basis,
             """ + _BOUND_CLOCK + """ bound_clock
        from source_ledger_records r where r.case_id=? and (r.source_id,r.member_path) in (select (source_id,member_path) from targets)
    ), read as (
        -- The currency as ``currency_of`` reads it: a blank cell and 人民币 are one book.
        select source_id,member_path,record_no,e,bound_clock,[e[1],case when e[2]<>'' then e[2]
            when e[6]<>'ledger' and e[9] in (select unnest(?::varchar[])) then e[9]
            when basis in (select unnest(?::varchar[])) and not contains(e[10],'"invalid_currency"')
                and (source_id,member_path) not in (select (unnest(?::varchar[]),unnest(?::varchar[]))) then 'CNY'
            else '' end,e[3],e[4]] scope from parsed
    ), book as materialized (
        select source_id,member_path,scope,record_no,bound_clock,e[6]='context' context,
            coalesce(e[7],'')='' untimed,coalesce(e[8],'')<>'' zoned,coalesce(nullif(e[8],''),e[7]) stated
        from read where e[5]<>'unknown'
            and (source_id,member_path,scope) in (select (source_id,member_path,scope) from targets)
    ), clocks as materialized (
        select source_id,member_path,scope,cast(stated as timestamp) clock,min(record_no) first_no,max(record_no) last_no,
               min(record_no) filter (where bound_clock) bound_no
        from book where regexp_full_match(stated,'\\d{4}-\\d\\d-\\d\\d[ T]\\d\\d:\\d\\d:\\d\\d(\\.\\d{1,6})?') group by all
    ), found as (
        select source_id,unnest([min(record_no) filter (where context),min(record_no) filter (where untimed),
            min(record_no) filter (where zoned),min(record_no) filter (where not zoned)]) record_no
        from book group by source_id,member_path,scope
        union select source_id,unnest([first_no,last_no]) from clocks semi join targets using (source_id,member_path,scope,clock)
        union select c.source_id,unnest([c.first_no,c.last_no]) from targets t asof join clocks c
            on c.source_id=t.source_id and c.member_path=t.member_path and c.scope=t.scope and c.clock<t.clock
        -- An exact clock between midnight and the target can hide an overlapping source hour.
        union select c.source_id,c.bound_no from targets t asof join (select * from clocks where bound_no is not null) c
            on c.source_id=t.source_id and c.member_path=t.member_path and c.scope=t.scope and c.clock<=t.clock
    ) select source_id,record_no,false odd from found where record_no is not null
    union all (select source_id,record_no,true from book where not untimed
        and not regexp_full_match(stated,'\\d{4}-\\d\\d-\\d\\d[ T]\\d\\d:\\d\\d:\\d\\d(\\.\\d{1,6})?') limit 1)"""


def _neighbours(case_id, targets):
    """The records ``_balance_change`` answers each target by, as it would by the target's whole book.

    What it asks of a book is whether a record without a place or a time is among them, whether they state one time
    basis, who shares the target's clock, and who stands at the latest clock before it. Include the latest
    day-bound marker as well: it may occur between two known times even though it sorts before both.
    None when a clock is written some other way: then the book is read."""
    if not targets:
        return set()
    clock = lambda row: row["trade_time_utc"] or row["trade_time"]
    scope = lambda e: [str(e["header_scope"]), e["currency"], e["row"]["self_account"], e["own_card"]]
    if not all(re.fullmatch(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(\.\d{1,6})?", clock(item["evidence"]["row"])) for item in targets):
        return None
    unread = sorted(unread_currency_members(case_id, {item["source_id"] for item in targets}))
    rows = db.q_raw(_CHRONOLOGY, [[item["source_id"] for item in targets], [item["member_path"] for item in targets],
        [scope(item["evidence"]) for item in targets], [clock(item["evidence"]["row"]) for item in targets], case_id,
        sorted(_iso()), list(BLANK_CURRENCY), [source for source, _ in unread], [member for _, member in unread]])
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
                    and evidence["currency"] and evidence["row"]["balance"] is not None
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


def _book_currency(evidence):
    """As ``_record_pages`` read it. The bank pairs bring rows of their own, compared by what is written alone."""
    return evidence["currency"] if "currency" in evidence else evidence["source_currency"]


def _scope(record):
    e = record["evidence"]
    row = e["row"]
    return (record["source_id"], record["member_path"], e["header_scope"], _book_currency(e), row["self_account"], e["own_card"])


class Book(tuple):
    """The complete rows of one ledger (``_scope``). What every row's balance change asks of all of them is worked out once.

    Asked again for each row, an account of 100,000 rows took hours. ``validate`` keeps the stored times free of an offset,
    so that they compare as written.
    """

    @classmethod
    def of(cls, rows):
        return rows if isinstance(rows, cls) else cls(rows)

    @staticmethod
    def _clock(row):
        source = row["evidence"]["row"]
        return datetime.fromisoformat(source["trade_time_utc"] or source["trade_time"])

    @cached_property
    def obstacle(self):
        """Why no row of this ledger can be placed after another, or None."""
        if any(row["evidence"]["kind"] == "context" or not row["evidence"]["row"]["trade_time"] for row in self):
            return "unlocated_source_record"
        if len({bool(row["evidence"]["row"]["trade_time_utc"]) for row in self}) != 1:
            return "time_basis_incomparable"
        return None

    @cached_property
    def _preceding(self):
        """For each source time that one row alone has, the single row at the latest earlier time or why there is none."""
        alone, bound = {}, {}
        for row in self:
            stamp = self._clock(row)
            alone[stamp] = None if stamp in alone else row
            if row.get("bound_clock"):
                bound[stamp.date()] = min(stamp, bound.get(stamp.date(), stamp))
        found, latest = {}, None
        for stamp in sorted(alone):
            # A bound clock leaves the order of its day open.
            if alone[stamp] is None or stamp.date() in bound:
                found[stamp] = "posting_order_unknown"
            elif latest is None:
                found[stamp] = "no_preceding_source_balance"
            elif alone[latest] is None or latest.date() in bound and bound[latest.date()] < latest:
                found[stamp] = "posting_order_unknown"
            else:
                found[stamp] = alone[latest]
            latest = stamp
        return found

    def preceding(self, row):
        """The row before ``row``, which may be another copy of one held here, or the reason there is none."""
        return self._preceding.get(self._clock(row), "posting_order_unknown")

    @cached_property
    def _places(self):
        places = {}
        for row in self:
            places.setdefault(row["source_row"], row)
        return places

    def at(self, source_row):
        """The first row held for this physical row."""
        return self._places[source_row]


def _balance_change(target, group, *, unlocated=False):
    e = target["evidence"]
    row = e["row"]
    result = {"status": "unknown", "difference": None, "before": None, "after": row["balance"],
              "basis": None, "reason": None, "source_id": target["source_id"], "previous_source_row": None}
    if e["direction"] == "unknown":
        return {**result, "reason": "direction_unknown"}
    if not _book_currency(e):
        return {**result, "reason": "currency_unknown"}
    if row["balance"] is None:
        return {**result, "reason": "balance_missing"}
    if e["balance_before"] is not None:
        with localcontext() as ctx:
            ctx.prec = 50
            delta = money_decimal(row["balance"]) - money_decimal(e["balance_before"])
        return {**result, "status": "observed", "difference": format(delta, ".2f"),
                "before": e["balance_before"], "basis": "same_entry_source_balances"}
    book = Book.of(group)
    if unlocated or not row["trade_time"]:
        return {**result, "reason": "unlocated_source_record"}
    if book.obstacle:
        return {**result, "reason": book.obstacle}
    previous = book.preceding(target)
    if type(previous) is str:
        return {**result, "reason": previous}
    before = previous["evidence"]["row"]["balance"]
    if before is None:
        return {**result, "reason": "preceding_balance_missing"}
    with localcontext() as ctx:
        ctx.prec = 50
        delta = money_decimal(row["balance"]) - money_decimal(before)
    return {**result, "status": "observed", "difference": format(delta, ".2f"), "before": before,
            "basis": "unique_preceding_source_time", "previous_source_row": previous["source_row"]}


def information(case_id, ids):
    wanted = {str(value) for value in ids}
    if not wanted:
        return {}
    indexed = {str(row["flow_id"]) for row in db.q_raw(
        "select flow_id from source_ledger_index where case_id=? and flow_id in (select unnest(?::bigint[]))",
        [case_id, list(map(int, wanted))])}
    across = _paired_across(case_id, wanted - indexed)
    if not indexed:
        return across
    financial = {str(row["id"]) for row in db.q_raw(
        "select id from source_effective_flows where case_id=? and id in (select unnest(?::bigint[]))",
        [case_id, list(map(int, indexed))])}
    visible = indexed - financial
    if not visible:
        return across
    records = _records(case_id, sorted(map(int, visible)))
    groups = defaultdict(list)
    for record in records:
        if record["evidence"]["direction"] != "unknown":
            groups[_scope(record)].append(record)
    groups = defaultdict(Book, ((scope, Book(rows)) for scope, rows in groups.items()))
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
    result, reversed_here = {}, _reversed_ids(case_id, visible)
    for record in records:
        fid = str(record["flow_id"])
        if fid not in wanted or fid not in visible or fid in result:
            continue
        e = record["evidence"]
        cancelled = fid in reversed_here or _current_pair(case_id, record, records)
        effect = "paired_cancellation" if cancelled else "no_movement" if money_decimal(e["signed_amount"]) == 0 else "unknown"
        result[fid] = {"policy": e["policy"], "signed_amount": e["signed_amount"],
            "source_direction": e["source_direction"], "direction": e["direction"],
            "economic_effect": effect, "economic_amount": "0.00" if effect != "unknown" else None,
            "reported_status": e["reported_status"], "balance_change": _balance_change(record, groups[_scope(record)],
                unlocated=(record["source_id"], record["member_path"]) in unlocated),
            "self_account": e["row"]["self_account"],
            **{"counter_" + key: e.get("counterparty", {}).get(key, "") for key in ("account", "name", "bank")},
            "source_id": record["source_id"], "member_path": record["member_path"], "source_row": record["source_row"]}
    return {**across, **result}


def _paired_across(case_id, ids):
    """A re-excluded D6 observation retains its own signed amount, printed flag and source status."""
    ids = sorted(map(int, _reversed_ids(case_id, ids)))
    if not ids:
        return {}
    return {str(row["id"]): {
        "policy": POLICY, "signed_amount": row["signed"] or format(row["amount"] if row["way"] != "out" else -row["amount"], ".2f"),
        "source_direction": row["flag"] or {"in": "进", "out": "出"}.get(row["way"], ""), "direction": row["way"],
        "economic_effect": "paired_cancellation", "economic_amount": "0.00",
        "reported_status": row["reported"] or "", "balance_change": {
            "status": "unknown", "difference": None, "before": None, "basis": None, "reason": "posting_order_unknown",
            "after": None if row["balance"] is None else format(row["balance"], ".2f"),
            "source_id": row["source_id"], "previous_source_row": None},
        "self_account": row["own"], "counter_account": row["counter_account"] or "", "counter_name": row["counter_name"] or "",
        "counter_bank": row["counter_bank"] or "",
        "source_id": row["source_id"], "member_path": row["member_path"], "source_row": row["source_row"]}
        for row in db.q_raw("""with ends as (
                select id,amount,balance,coalesce(self_account,'') own,
                    case when self_account=payee_account then 'in' when self_account=payer_account then 'out' else 'unknown' end way,
                    payer_account,payer_name,payer_bank,payee_account,payee_name,payee_bank
                from flows where case_id=? and id in (select unnest(?::bigint[])))
            select e.id,e.amount,e.balance,e.own,e.way,
                case e.way when 'in' then e.payer_account when 'out' then e.payee_account end counter_account,
                case e.way when 'in' then e.payer_name when 'out' then e.payee_name end counter_name,
                case e.way when 'in' then e.payer_bank when 'out' then e.payee_bank end counter_bank,
                r.source_id,r.member_path,r.source_row,
                json_extract_string(held,'$.signed_amount') as signed,
                json_extract_string(held,'$.source_direction') as flag,
                json_extract_string(held,'$.reported_status') as reported
            from ends e join case_reversals x on x.case_id=? and x.flow_id=e.id and x.paired
            join import_records r on r.case_id=x.case_id and r.source_id=x.source_id and r.record_no=x.record_no
            left join reversal_readbacks v on v.case_id=r.case_id and v.source_id=r.source_id and v.record_no=r.record_no
            cross join lateral (select json_extract(coalesce(v.proof,json_extract_string(r.details_json,'$.reversal_support')),
                                                   '$.data.ledger') held)
            qualify row_number() over (partition by e.id order by held is null,x.source_id,x.record_no)=1""",
            [case_id, ids, case_id])}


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


def _reversed_ids(case_id, ids):
    """Which of these flows a reversal of another file takes back, or is one (case_reversals.py)."""
    return {str(row["flow_id"]) for row in db.q_raw("""select flow_id from case_reversals
        where case_id=? and paired and flow_id in (select unnest(?::bigint[]))""", [case_id, sorted(map(int, ids))])} if ids else set()


def paired_outside(case_id, ids):
    """Those of these flows a pair of two files takes out: no canvas draws them."""
    return {row["flow_id"] for row in db.q_raw("""select distinct flow_id from case_reversals
        where case_id=? and paired and flow_id in (select unnest(?::bigint[]))""",
        [case_id, sorted(set(map(int, ids)))])} if ids else set()


def hold_unordered_returns(case_id):
    """Check the case-wide reversal proposals before the final ledger decisions, in the rebuild transaction.

    A pair across files was proposed on scalar stamps. Only new day-bound readings can veto it here.
    Keep all prints of both sides together and retain their links for review. Never change the originals.
    """
    from . import time_precision
    if not db.q_raw("select 1 from case_reversals where case_id=? and paired limit 1", [case_id]):
        return False
    # Keep unrelated historical pairs out of Python. A case with no affected pair needs no graph of prints.
    timed = db.q_raw("""
        with pairs as materialized (
            select source_id,record_no from case_reversals where case_id=? and paired)
        select r.source_id,r.record_no,json_extract_string(r.details_json,'$.source_time_evidence') time_evidence,
            json_extract_string(r.details_json,'$.source_time_evidence_limited') time_evidence_limited
        from import_records r join pairs p using(source_id,record_no)
        where r.case_id=? and contains(r.details_json,?)""", [case_id, case_id, table_time_formats.DAY_BOUND_POLICY])
    limited = {(r["source_id"], r["record_no"]): r for r in timed
               if json.loads(r["time_evidence"] or "{}").get("policy") == table_time_formats.DAY_BOUND_POLICY}
    if not limited:
        return False

    def record(row):
        return row["source_id"], row["record_no"]

    def partner(row):
        return row["partner_source"], row["partner_record"]

    def hour(row, unknown):
        stamp = row["trade_time"]
        if record(row) not in limited:
            return stamp.hour if stamp.time() != datetime.min.time() else unknown
        known = time_precision.bounded_hour(stamp, limited[record(row)])
        return known if known is not None else unknown

    rows = db.q_raw("""select x.source_id,x.record_no,x.partner_source,x.partner_record,x.flow_id,x.role,
            f.trade_time,f.trade_time_utc from flows f join case_reversals x
            on f.id=x.flow_id and f.case_id=x.case_id where x.case_id=? and x.paired""", [case_id])
    by_record = {record(r): r for r in rows}
    held = set()
    for row in rows:
        if record(row) not in limited and partner(row) not in limited:
            continue
        other = by_record.get(partner(row))
        if not other or not other["trade_time"] or not row["trade_time"]:
            continue
        paid, back = (other, row) if row["role"] == "reversal" else (row, other)
        if (paid["trade_time_utc"] is not None or back["trade_time_utc"] is not None
                or (paid["trade_time"].date(), hour(paid, 23)) >= (back["trade_time"].date(), hour(back, 0))):
            held.update((record(row), record(other)))
    if not held:
        return False
    # A repeated print can name the same flow or the same partner record.
    related = defaultdict(set)
    for row in rows:
        for link in (partner(row), row["flow_id"]):
            related[record(row)].add(link)
            related[link].add(record(row))
    todo = list(held)
    while todo:
        for key in related[todo.pop()] - held:
            held.add(key)
            todo.append(key)
    positions = sorted(held & by_record.keys())
    db.x("""update case_reversals set paired=false,role='clock_order' where case_id=? and paired
            and (source_id,record_no) in (select unnest(?::varchar[]),unnest(?::bigint[]))""",
         [case_id, *map(list, zip(*positions))])
    return True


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


def _clock_window(case_id, where, params):
    """Both listings append transaction_time.window last. Adjust only that exact typed, unzoned clause."""
    if not params or not isinstance(params[-1], datetime):
        return where, params
    from . import time_precision

    one = params[-1]
    limits = [(one, None), (None, one)]
    if len(params) >= 2 and isinstance(params[-2], datetime):
        limits.insert(0, (params[-2], one))
    for start, end in limits:
        clause, bindings, basis = transaction_time.window(start, end)
        if basis == "source_wall_clock" and where.endswith(" and " + clause):
            break
    else:
        return where, params
    inside, outside, partial = time_precision.window_adjustments(case_id, start, end)
    prefix = where.removesuffix(" and " + clause)
    if partial:
        # A single total for a cut through a printed hour would assert a minute. Check the rest of the
        # user's selection first: an unrelated account or amount must not prevent an exact answer.
        selection, args, _ = visible_selection(case_id, prefix + " and id in (select unnest(?::bigint[]))",
                                                [*params[:-len(bindings)], sorted(partial)])
        if db.q_raw("select 1 from (" + selection + ") limited_rows limit 1", args):
            from fastapi import HTTPException
            raise HTTPException(422, "原表的时刻精度不足，无法确定部分流水是否在所选时段内。请按完整小时或整日查询。")
    if not inside and not outside:
        return where, params
    adjusted = f"(({clause} and id not in (select unnest(?::bigint[]))) or id in (select unnest(?::bigint[])))"
    return prefix + " and " + adjusted, [*params, sorted(outside), sorted(inside)]


def visible_selection(case_id, where, params):
    """The records of ``effective_visible_flows as flows`` that meet ``where``, for a reader of their own columns only:
    their SQL, its parameters, and how their totals are read (funds_projection.Financial): from the financial
    records that meet the filter without the counterparty only the source ledger states.

    Unless the filter reads a projected column, the projection is not joined: its lookups hold a row per
    record, which a large case cannot afford once per page. Where it does, the projection is asked beforehand,
    once and in parts, which records meet it; the listing is then read from the records by their ids."""
    from . import scoped_flows
    from .funds_projection import Financial
    where, params = _clock_window(case_id, where, params)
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
    return (f"""select * from {settled_flows_sql(case, every=True)} where case_id={case}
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
    """How many financial rows of the case the effective view leaves out.

    Counted before that view looks up accounts and cards, which adds and drops no row, but holds them for the whole case."""
    return db.q_raw(f"""select (select count(*) from flows where case_id=?)
        -(select count(*) from source_effective_flows where case_id=?)-({_NONPOSITIVE}) n""", [case_id] * 3)[0]["n"]


def label(info):
    effect = {"unknown": "资金影响未确定", "no_movement": "零额", "paired_cancellation": "已匹配抵销"}[info["economic_effect"]]
    direction = "方向未提供" if info["direction"] == "unknown" else "来源标注" + info["source_direction"]
    return f"{direction} · 原值 {info['signed_amount']} · {effect}"


def selected_rows(case_id, *, canvas_id=None, account=None):
    selection = "select l.flow_id from source_ledger_index l where l.case_id=?"
    selected_params = [case_id]
    if canvas_id is not None:
        # A pair of two files is not drawn, as one of a single file is not.
        selection += (" and exists(select 1 from tracked_flows t where t.case_id=l.case_id and t.canvas_id=? and t.flow_id=l.flow_id)"
                      " and not exists(select 1 from case_reversals x where x.case_id=l.case_id and x.flow_id=l.flow_id and x.paired)")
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
    across = _reversed_ids(case_id, first)
    for flow_id, (_, zero, _, _) in first.items():
        paired = str(flow_id) in across or named[flow_id] is not None and named[flow_id]["flow_id"] not in counted
        result["paired_count" if paired else "zero_count" if zero else "unknown_effect_count"] += 1
    result["count"] = len(first)
    return result, set(first)


def summary(case_id, *, account=None, include_rows=False):
    # Counts need source effects, not a balance neighborhood for every posting.
    # Keep selection, current cancellation authority and optional full details
    # in one lock or the caller's existing committed private snapshot.
    with db.read_lock():
        indexed = {row["flow_id"] for row in db.q_raw(
            "select flow_id from source_ledger_index where case_id=?", [case_id])}
        # The listing names the records a pair of two files takes out as it does these (information).
        # An unresolved original can take part in a reversal by source and
        # record number alone. It belongs in coverage, never in the set of
        # booked flow ids used to fetch the ledger rows.
        across = {row["flow_id"] for row in db.q_raw(
            "select distinct flow_id from case_reversals where case_id=? and paired and flow_id is not null",
            [case_id])} - indexed
        query = "select f.id from visible_flow_rows(?,?::bigint[]) f where true"
        params = [case_id, sorted(indexed | across)]
        if account is not None:
            query += " and (f.payer_account=? or f.payee_account=? or f.self_account=? or f.source_counter_id=?)"
            params += [account] * 4
        ids = [row["id"] for row in db.q_raw(query + " order by f.trade_time,f.id", params)] if params[1] else []
        # Retain the original independent effective-flow read boundary: joining
        # both expanded views here can fail DuckDB's column-binding rewrite.
        financial = {row["id"] for row in db.q_raw("""select id from source_effective_flows
            where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, ids])} if ids else set()
        ids = [value for value in ids if value not in financial]
        result, retained = _summary_counts(case_id, [value for value in ids if value in indexed])
        across.intersection_update(ids)
        retained |= across
        for name in ("count", "paired_count"):
            result[name] += len(across)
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
            and not exists(select 1 from case_reversals x where x.case_id=l.case_id and x.flow_id=l.flow_id and x.paired)
            and f.trade_time_utc is null and (""" + " or ".join(conditions) + ")",
        [case_id, canvas_id, *values])
    dated = time_precision.day_only(case_id, {row["id"]: row["trade_time"] for row in candidates})
    rows = [row for row in candidates if row["id"] in dated]
    entries = information(case_id, [row["id"] for row in rows]) if rows else {}
    rows = [{**row, "source_ledger": entries[str(row["id"])]} for row in rows if str(row["id"]) in entries]
    return sum(map(_shown(view), rows))


# No question is left on a record ``r`` that pairs with one of another file (case_reversals.py).
_UNPAIRED = """not exists(select 1 from case_reversals x
    where x.paired and x.case_id=r.case_id and x.source_id=r.source_id and x.record_no=r.record_no)"""

# Nor on the row beside a reversal, once that reversal pairs with one of another file.
_STILL_SUSPECT = f"""{_UNPAIRED} and not (coalesce(json_extract_string(r.details_json,'$.reversal_role'),'')='possibly_reversed'
    and exists(select 1 from import_records v join case_reversals x  -- the journal on the left: an import holds the right side
        on v.case_id=x.case_id and v.source_id=x.source_id and v.record_no=x.record_no
        where x.paired and x.role='reversal' and x.case_id=r.case_id and x.source_id=r.source_id and v.member_path=r.member_path
          and v.source_row=try_cast(json_extract_string(r.details_json,'$.possible_reversal_pair') as bigint)))"""


# A file of the case holds what may be the reversal or the payment of this row, and nothing proves it. Where one payment
# leaves the totals whichever it was (possibly_reversed, equal_beside), the sum stands.
_UNPROVED_ROLES = ("clock_order", "cited_rival", "unproved_return", "reopened_status", "reversal", "reversed", "print_beside", "other_purpose", "mentioned")


def _bears_mark_sql(named, reason):
    """Whether a record ``r`` bears a mark that leaves open whether its money moved: a reversal nobody could pair, a payment
    that one may take back, an adjustment beside an equal payment. Not one that only says which of two equal payments came
    back, nor the one note of a table whose code nobody explains. ``_STILL_SUSPECT`` has to hold beside it. ``named``:
    whether its notes hold SUSPECT_FIELD; ``reason``: what they say under SUSPECT_REASON_FIELD."""
    from .table_amount_sign import EQUAL_BESIDE, MINUS_REASON, NAMED_BESIDE, ONE_CODE, TAKEN_BACK
    reason = f"coalesce({reason},'')"
    ends = {text.rpartition("，")[2] for text in (NAMED_BESIDE, EQUAL_BESIDE, ONE_CODE)}
    return f"""({named} and r.disposition in ('imported','duplicate')
        and not starts_with({reason},'{TAKEN_BACK}') and {reason}<>'{MINUS_REASON}'
        and {" and ".join(f"not ends_with({reason},'{text}')" for text in sorted(ends))})"""


def may_leave_with(case_id, questions):
    """The records that leave the totals together with a marked one if its mark is right: the payment a reversal nobody could
    pair may take back, or the reversal beside such a payment. Each stands in the sums, and is as open as the marked row."""
    from .table_amount_sign import SUSPECT_FIELD, SUSPECT_REASON_FIELD
    marked = [item for item in questions if item.get("marked")]
    if not marked:
        return set()
    wanted = [case_id, [item["source_id"] for item in marked], [item["record_no"] for item in marked]]
    rows = db.q_raw(f"""select source_id,member_path,json_extract_string(details_json,'$.{SUSPECT_FIELD}') pair,
            json_extract_string(details_json,'$.{SUSPECT_REASON_FIELD}') reason from import_records
        where case_id=? and (source_id,record_no) in (select (unnest(?::varchar[]),unnest(?::bigint[])))""", wanted)
    places = {(row["source_id"], row["member_path"], int(number)) for row in rows
              for number in (row["pair"] or "", *(found for run in re.findall(r"第 ([\d、]+) 行", row["reason"] or "") for found in run.split("、")))
              if number.isdigit()}
    beside = db.q_raw("""select partner_source source_id,partner_record record_no from case_reversals where case_id=? and not paired
        and (source_id,record_no) in (select (unnest(?::varchar[]),unnest(?::bigint[])))""", wanted)
    if places:
        beside += db.q_raw("""select source_id,record_no from import_records where case_id=?
            and (source_id,member_path,source_row) in (select (unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::bigint[])))
            and disposition in ('imported','duplicate')""", [case_id, *map(list, zip(*sorted(places)))])
    if not beside:
        return set()
    return {row["id"] for row in db.q_raw("""select id from case_source_effective_flows(?) where id in (
            select coalesce(d.kept_id,s.flow_id) from flow_sources s
            left join same_side_folds d on d.case_id=s.case_id and d.flow_id=s.flow_id
            where s.case_id=? and (s.source_id,s.source_row) in (select (unnest(?::varchar[]),unnest(?::bigint[]))))""",
        [case_id, case_id, [row["source_id"] for row in beside], [row["record_no"] for row in beside]])}


def _currency_twins(case_id):
    """The rows of ``open_currency_twins_sql``: none, at the price of one look, where every currency can be read."""
    if settled_flows_sql(case_id) == "flows":
        return []
    return db.q_raw(f"select flow_id,kept_id,currency from ({open_currency_twins_sql(int(case_id))})")


def _asking_rows(case_id, flow_ids=None, *, dependencies=False):
    """The active rows holding a registered question, answered or not. ``flow_ids``: only these records."""
    from .table_amount_sign import CURRENCY_FIELD, DIRECTION_ASKED_BY, OPEN_ROW, QUESTION, SUSPECT_FIELD, SUSPECT_REASON_FIELD
    from .table_cancellation_links import active_support_sql
    from .table_question_scope import ALSO_OWNER, ALSO_SCALE, OWNER, SCALE
    # What one print of a posting asks is asked of the print that is kept, whichever was read first.
    if flow_ids is not None and not flow_ids:
        return []
    twins = _currency_twins(case_id)
    chosen, scope = [], ""
    if flow_ids is not None:
        prints = {*flow_ids, *(row["flow_id"] for row in twins if row["kept_id"] in flow_ids)}
        chosen, scope = [case_id, sorted(prints)], """and coalesce((source_id,record_no) in (select (source_id,source_row) from flow_sources
                where case_id=? and flow_id in (select unnest(?::bigint[]))),false)"""
    # An unresolved cross-file return can change whether each payment counts. Ask it in this
    # revision only, without putting a later file's question in the original import journal.
    # The journal is read once, here, and its notes end here: what the questions need of them is taken out before anything
    # is joined. A question of a whole table marks every row, and a million notes are 2 GB, all the database may hold.
    # One expression takes it all out, since each holds a parsed copy of a block of notes on every thread.
    # ``coalesce`` keeps the journal streaming past the chosen records: a bare ``in`` may hold the journal instead.
    extra = "table_question_" if dependencies else "table_question_also_"
    keys = (QUESTION, ALSO_OWNER, OWNER, ALSO_SCALE, SCALE, CURRENCY_FIELD, OPEN_ROW, DIRECTION_ASKED_BY, SUSPECT_REASON_FIELD,
            "reversal_role", "possible_reversal_pair")
    paths = ",".join(f"'$.{key}'" for key in keys)
    holds = lambda key: f"notes[{keys.index(key) + 1}] is not null"  # A JSON null is one that is there.
    said = lambda key: f"json_extract_string(notes[{keys.index(key) + 1}],'$')"
    return db.q_raw(f"""with picked as materialized (
            select case_id,source_id,record_no,member_path,source_row,disposition,contains(details_json,'"{QUESTION}"') asks,
                contains(details_json,'"{extra}') of_table,contains(details_json,'"{SUSPECT_FIELD}"') named,
                json_extract(details_json,[{paths}]) notes
            from import_records
            where case_id=? and disposition in ('unresolved','imported','duplicate','non_transaction')
                and (contains(details_json,'"{QUESTION}"') or contains(details_json,'"{extra}') or contains(details_json,'"{SUSPECT_FIELD}"')
                    or (source_id,record_no) in (select (source_id,record_no) from case_reversals
                        where case_id=? and not paired and role in {_UNPROVED_ROLES})) {scope}
        ), noted as (
            select case_id,source_id,record_no,member_path,source_row,disposition,asks,of_table,
                {_bears_mark_sql("named", said(SUSPECT_REASON_FIELD))} bears,
                json_extract_string({said(QUESTION)},'$.field') asked_field,
                {holds(ALSO_OWNER)} or ({dependencies} and {holds(OWNER)}) owner_open,
                {holds(ALSO_SCALE)} or ({dependencies} and {holds(SCALE)}) scale_open,
                {said(CURRENCY_FIELD)} currency,
                case when disposition='unresolved' then
                    try_cast(json_extract_string({said(OPEN_ROW)},'$.again') as bigint) end again,
                case when disposition='unresolved' then try_cast({said(DIRECTION_ASKED_BY)} as bigint) end asks_at,
                json_object('reversal_role',{said("reversal_role")},
                    'possible_reversal_pair',{said("possible_reversal_pair")})::varchar details_json
            from picked r
        ), marks as materialized (
            select r.*,bears and {_STILL_SUSPECT} suspect from noted r
        ), asked as materialized (
            select source_id,record_no,member_path,source_row,disposition,coalesce(reopened,false) reopened,
                coalesce(beside,false) or not coalesce(uncertain,false) and not asks and suspect marked,
                case when uncertain then 'status' else coalesce(asked_field,case when suspect then 'status' end) end field,
                owner_open,scale_open,currency,again,asks_at
            from marks r left join (
                select case_id,source_id,record_no,true uncertain,role in ('cited_rival','reopened_status') reopened,
                    role in ('reversal','reversed','print_beside','other_purpose','mentioned') beside from case_reversals
                where not paired and role in {_UNPROVED_ROLES}) using(case_id,source_id,record_no)
            where (uncertain or asks or of_table or suspect) and {_UNPAIRED}
        ), twins as (
            select unnest(?::bigint[]) flow_id,unnest(?::bigint[]) kept_id,unnest(?::varchar[]) currency
        ), standing as materialized (
            select a.*,m.sha256,coalesce(t.kept_id,l.flow_id) flow_id,t.currency named from asked a
            join import_sources p on p.case_id=? and p.source_id=a.source_id
            left join import_members m on m.case_id=p.case_id and m.source_id=a.source_id and m.member_path=a.member_path
            left join flow_sources l on l.case_id=p.case_id and l.source_id=a.source_id and l.source_row=a.record_no
            left join twins t on t.flow_id=l.flow_id
            where {active_support_sql('p')} and (a.field is not null or a.owner_open or a.scale_open)
        ), counted as materialized (
            select id from case_source_effective_flows(?)
            where id in (select flow_id from standing where disposition in ('imported','duplicate') or reopened)
        )
        select s.source_id,s.record_no,s.member_path,s.source_row,s.sha256,s.field,s.flow_id,s.again,s.asks_at,s.owner_open,s.scale_open,
            coalesce(s.named,nullif(f.currency,''),s.currency,'') currency,s.marked,
            case when s.reopened then 'counted' when s.disposition='unresolved' then 'pending'
                 when s.disposition='non_transaction' then 'left_out' else 'counted' end state
        from standing s left join flows f on f.case_id=? and f.id=s.flow_id
        where s.disposition not in ('imported','duplicate') and not s.reopened or s.flow_id in (select id from counted)
        order by s.source_id,s.record_no,s.flow_id""",
        [case_id, case_id, *chosen, *([row[key] for row in twins] for key in ("flow_id", "kept_id", "currency")), *[case_id] * 3])


def _payments_of(case_id, flow_ids):
    """The payment each of these counted records states, and the counterparty ledger's records of it."""
    if not flow_ids:
        return {}
    payments = {}
    for row in db.q_raw("""with posted as materialized (
            select w.flow_id,coalesce(d.kept_id,w.flow_id) kept_id from (select unnest(?::bigint[]) flow_id) w
            left join same_side_folds d on d.case_id=? and d.flow_id=w.flow_id
        ), copies as (
            select flow_id,kept_id copy_id from posted union all
            select p.flow_id,d.flow_id from posted p join same_side_folds d on d.case_id=? and d.kept_id=p.kept_id
        ), facing as materialized (
            select p.flow_id,m.kept_id::varchar fact,m.peer_id other_id
            from posted p join mirror_pairs m on m.case_id=? and m.flow_id=p.kept_id
            union all
            select p.flow_id,e.event_id,case when (mine.self_account=mine.payer_account)
                    is distinct from (theirs.self_account=theirs.payer_account) then o.flow_id end
            from copies p join event_members e on e.case_id=? and e.flow_id=p.copy_id and e.status='confirmed'
            join event_members o on o.case_id=e.case_id and o.event_id=e.event_id and o.status='confirmed'
            join flows mine on mine.case_id=e.case_id and mine.id=e.flow_id
            join flows theirs on theirs.case_id=o.case_id and theirs.id=o.flow_id
        )
        select p.flow_id,coalesce(f.fact,p.kept_id::varchar) fact,f.other_id
        from posted p left join facing f on f.flow_id=p.flow_id
        union all
        select f.flow_id,f.fact,d.flow_id from facing f
        join same_side_folds d on d.case_id=? and d.kept_id=f.other_id""", [sorted(flow_ids), *[case_id] * 5]):
        fact, others = payments.get(row["flow_id"], (row["fact"], frozenset()))
        # A pair may also be an event; both of its records then settle on one name.
        payments[row["flow_id"]] = min(fact, row["fact"]), others | {row["other_id"]} - {None}
    return payments


def independently_booked(case_id, flows):
    """Payments stated in full by a different active original without a table doubt.

    Only a registered link to this exact observation can support it. A copied
    member, a similar number, or another print of the same question cannot.
    """
    from .table_amount_sign import DIRECTION_ASKED_BY, QUESTION
    from .table_cancellation_links import active_support_sql
    from .table_question_scope import OWNER, SCALE
    if not flows:
        return set()
    return {row["flow_id"] for row in db.q_raw(f"""with shared as materialized (
            select l.case_id,l.source_id,l.source_row,l.flow_id from flow_sources l
            where l.case_id=? and l.flow_id in (select unnest(?::bigint[]))
            qualify count(*) over (partition by flow_id)>1
        ), records as materialized (
            select l.flow_id,m.sha256,json_extract_string(r.details_json,'$.flow_sha256') facts,
                json_extract_string(r.details_json,'$.{FIELD}') evidence,
                json_exists(r.details_json,'$.{OWNER}') or json_exists(r.details_json,'$.{SCALE}')
                    or json_exists(r.details_json,'$.{QUESTION}') or json_exists(r.details_json,'$.{DIRECTION_ASKED_BY}') uncertain,
                json_extract_string(r.details_json,'$.source_account_column') own_column
            from shared l join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
            join import_sources p on p.case_id=l.case_id and p.source_id=l.source_id
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            where r.disposition in ('imported','duplicate') and {active_support_sql('p')} and {_UNPAIRED}
        )
        select distinct a.flow_id from records a join records b on b.flow_id=a.flow_id and b.sha256<>a.sha256 and b.facts=a.facts
        join flows f on f.case_id=? and f.id=a.flow_id
        where a.uncertain and not b.uncertain and b.own_column not in ('','文件名','工作表名')
          and json_extract_string(b.evidence,'$.kind')='financial'
          and json_extract_string(b.evidence,'$.row.self_account')=f.self_account
          and json_extract_string(b.evidence,'$.row.currency')=f.currency""", [case_id, sorted(flows), case_id])}


def open_questions(case_id, flow_ids=None, *, dependencies=False):
    """The rows whose registered question nothing has answered yet, whatever was done with them meanwhile.

    One list for every reader: the yellow dots, the case's groups to decide and
    the exports' notes. A row waits ("pending"), counts with its question
    ("counted") or was left out with it ("left_out"). A counted row's question is
    closed once it no longer changes a total: the row counts nowhere, or a record
    of the counterparty's own ledger that asks nothing itself states the same
    payment (a two-ledger pair, a confirmed event). The counted records of one
    payment share their ``fact`` and are one question. A row that does not count
    is matched with nothing, so every original row of it is its own question; only
    where the table prints a waiting row twice (table_restorations.copies) is it
    the question of its first print while that waits: the answer given there
    settles both.
    ``flow_ids``: only these records. With ``dependencies``, include the
    payments whose amounts follow a single question for their original
    table. Only the totals need these, never the count of questions.
    """
    from . import assumed_currency
    wanted = None if flow_ids is None else {int(value) for value in flow_ids}
    rows = _asking_rows(case_id, wanted, dependencies=dependencies)
    # A row that asks for itself already is not asked about again with its file.
    rows += [row for row in assumed_currency.questions(case_id, wanted) if row["flow_id"] not in {item["flow_id"] for item in rows}]
    from . import posting_days
    rows += [row for row in posting_days.questions(case_id, wanted) if row["flow_id"] not in {item["flow_id"] for item in rows}]
    payments = _payments_of(case_id, {row["flow_id"] for row in rows if row["state"] == "counted"})
    # The counterpart is asked about whether or not it is among ``flow_ids``.
    others = frozenset().union(*(others for _, others in payments.values()))
    opposite = rows if dependencies and flow_ids is None else _asking_rows(case_id, others, dependencies=True)
    asking = {row["flow_id"] for row in opposite}
    waiting = {(row["source_id"], row["member_path"], row["source_row"]) for row in rows
               if row["state"] == "pending" and row["field"] == "direction"}
    found = []
    for row in rows:
        first = row["again"] if (row["source_id"], row["member_path"], row["again"]) in waiting else row["source_row"]
        fact = row["sha256"], row["member_path"], first
        # An orientation decision may cover multiple distinct pending payments.
        # Count the question once without hiding any payment from open_rows.
        shared = (row["field"] == "direction" and row["state"] == "pending"
                  and (row["source_id"], row["member_path"], row["asks_at"]) in waiting)
        if row["state"] == "counted":
            fact, others = payments[row["flow_id"]]
            if others - asking and not row.get("book"):  # a file's question leaves out what another book settles
                continue
            fact = ("currency", row["book"]) if row.get("book") else fact
        elif row["flow_id"] is not None:
            fact = str(row["flow_id"])
        fields = [row["field"]] if row["field"] else []
        if row["owner_open"] and "account" not in fields:
            fields.append("account")
        if row["scale_open"] and "unit" not in fields:
            fields.append("unit")
        for field in fields:
            found.append({**{key: row[key] for key in ("source_id", "record_no", "currency", "state")}, "field": field,
                          **({"marked": True} if row.get("marked") and field == "status" else {}),
                          **({"scoped": True} if dependencies and field == "account" and row["owner_open"] else {}),
                          **({"question_at": (row["sha256"], row["member_path"], row["asks_at"])}
                             if shared and field == "direction" else {}),
                          "flow_id": None if row["flow_id"] is None else str(row["flow_id"]), "fact": fact,
                          **({"book": row["book"]} if row.get("book") else {})})
    return found


def directions_asked_elsewhere(case_id, questions):
    """The counted records whose direction or ownership a question at another row of their table decides as well: a table asks
    once, at one row, and each row that follows its answer names it (``table_amount_sign.DIRECTION_ASKED_BY``). An answer that
    turns the asking row leaves the rows that still name it open: they were read the way it denies. A record is
    settled where the counterparty's own ledger states the payment. ``questions``: ``open_questions`` of the case."""
    return set(asked_elsewhere(case_id, questions))


def asked_elsewhere(case_id, questions):
    """Keep the original meaning of a pointer. A direction can turn a payment. Rejecting its owner can remove it."""
    from .table_amount_sign import DIRECTION_ASKED_BY, QUESTION, TURNED_ANSWER_CONVENTION
    from .table_cancellation_links import active_support_sql
    # A new ownership scope already names its exact members. Only older
    # ownership questions need the single pointer shared with direction.
    asked = [item for item in questions if not item.get("scoped") and item["state"] in ("counted", "pending")
             and item["field"] in ("direction", "orientation", "account")]
    if told := _row_directions(case_id)[1]:
        asked += [{**row, "flow_id": None} for row in db.q_raw("""select source_id,record_no from import_records where case_id=?
            and (source_id,record_no) in (select (unnest(?::varchar[]),unnest(?::bigint[])))
            and json_extract_string(details_json,'$.sign_convention')=?""",
            [case_id, [row["source_id"] for row in told], [row["record_no"] for row in told], TURNED_ANSWER_CONVENTION])]
    if not asked:
        return {}
    found = {row["flow_id"]: "account" if row["ownership"] else "direction" for row in db.q_raw(f"""with asked as materialized (
            select distinct r.source_id,r.member_path,r.source_row,
                json_extract_string(r.details_json,'$.{QUESTION}') question,
                json_extract_string(r.details_json,'$.source_account_column') owner_cell,
                json_extract_string(json_extract_string(r.details_json,'$.table_structure_basis'),'$.own_account') origin,
                json_extract_string(json_extract_string(r.details_json,'$.{FIELD}'),'$.header_scope') header
            from import_records r where r.case_id=?
                and (r.source_id,r.record_no) in (select (unnest(?::varchar[]),unnest(?::bigint[])))
        ), following as materialized (
            select r.source_id,r.record_no,coalesce(json_extract_string(a.question,'$.field')='account',false) ownership
            from import_records r join asked a on a.source_id=r.source_id and a.member_path=r.member_path
                and a.source_row=try_cast(json_extract_string(r.details_json,'$.{DIRECTION_ASKED_BY}') as bigint) and a.source_row<>r.source_row
            where r.case_id=? and r.source_id in (select source_id from asked) and contains(r.details_json,'"{DIRECTION_ASKED_BY}"')
                and r.disposition in ('imported','duplicate')
                and (json_extract_string(a.question,'$.field') is distinct from 'account' or (
                     try_cast(json_extract_string(a.question,'$.table') as bigint) between 1 and least(a.source_row,r.source_row)-1
                     and (a.header is null or a.header=json_extract_string(a.question,'$.table'))
                     and a.owner_cell=json_extract_string(r.details_json,'$.source_account_column')
                     and coalesce(json_extract_string(json_extract_string(r.details_json,'$.{FIELD}'),'$.header_scope')
                                      =json_extract_string(a.question,'$.table'),
                                  a.origin=json_extract_string(json_extract_string(r.details_json,'$.table_structure_basis'),'$.own_account'))))
        ) select l.flow_id,bool_or(f.ownership) ownership from following f join import_sources p on p.case_id=? and p.source_id=f.source_id
            join flow_sources l on l.case_id=p.case_id and l.source_id=f.source_id and l.source_row=f.record_no
            where {active_support_sql('p')} and l.flow_id in (select id from case_source_effective_flows(?)) group by l.flow_id""",
        [case_id, [item["source_id"] for item in asked], [item["record_no"] for item in asked], *[case_id] * 3])}
    asking = {int(item["flow_id"]) for item in questions if item["state"] == "counted"} | found.keys()
    return {flow: found[flow] for flow, (_, others) in _payments_of(case_id, found).items() if not others - asking}


_FOLLOWING = {}        # Last rows read for each case, by database, case and committed revision.
_ROW_DIRECTIONS = {}


def following(case_id):
    """The counted records whose direction another row's question decides (``asked_elsewhere``), by their number as text."""
    from . import analysis_snapshot
    with db.read_lock():
        key, revision = (str(db.DB_PATH), int(case_id)), analysis_snapshot.revision(case_id)
        held = _FOLLOWING.get(key)
        if held is None or held[0] != revision:
            held = _FOLLOWING[key] = revision, frozenset(
                str(flow) for flow, field in asked_elsewhere(case_id, open_questions(case_id)).items() if field == "direction")
        return held[1]


def counted_rows(case_id):
    """The rows that count while a question of their own on their direction, or on whether they count, is open: as
    ``open_rows`` lists those that wait, with ``counted_as`` ("in", "out" or None), the other party as booked and
    ``covers``, how many more rows of their table go by the answer. Each payment is asked about once."""
    return [dict(row) for row in _row_directions(case_id)[2]]


def _counted_rows(case_id):
    from .table_amount_sign import DIRECTION_ASKED_BY, QUESTION
    asked = {item["fact"]: item for item in reversed(open_questions(case_id))
             if item["field"] in ("direction", "status") and item["state"] == "counted" and "marked" not in item}
    asked = list({(item["source_id"], item["record_no"]): item for item in asked.values()}.values())
    if not asked:
        return []
    items = []
    for row in db.q_raw(f"""with asked as (select unnest(?::varchar[]) source_id,unnest(?::bigint[]) record_no,unnest(?::bigint[]) flow_id),
            rows as materialized (
                select r.source_id,r.record_no,r.member_path,r.source_row,a.flow_id,json_extract_string(r.details_json,'$.{QUESTION}') question
                from asked a join import_records r on r.case_id=? and r.source_id=a.source_id and r.record_no=a.record_no
            ), led as (
                select r.source_id,r.member_path,try_cast(json_extract_string(r.details_json,'$.{DIRECTION_ASKED_BY}') as bigint) leader,count(*) n
                from import_records r where r.case_id=? and r.source_id in (select source_id from asked)
                    and contains(r.details_json,'"{DIRECTION_ASKED_BY}"') and r.disposition in ('imported','duplicate') group by all)
            select r.*,s.filename,f.amount,f.currency,f.summary,f.trade_time,f.trade_time_original,coalesce(l.n,0) covers,
                case when f.self_account=f.payer_account then 'out' when f.self_account=f.payee_account then 'in' end counted_as,
                case when f.self_account=f.payer_account then f.payee_account else f.payer_account end party_account,
                case when f.self_account=f.payer_account then f.payee_name else f.payer_name end party_name
            from rows r join import_sources s on s.case_id=? and s.source_id=r.source_id
            join flows f on f.case_id=s.case_id and f.id=r.flow_id
            left join led l on l.source_id=r.source_id and l.member_path=r.member_path and l.leader=r.source_row
            order by s.filename,r.source_id,r.record_no""",
                        [*([item[key] for item in asked] for key in ("source_id", "record_no", "flow_id")), *[case_id] * 3]):
        question = json.loads(row["question"] or "{}")
        if question.get("field") not in ("direction", "status"):
            continue   # Asked by a reversal of another file, not by its original.
        items.append({**{key: row[key] for key in ("source_id", "record_no", "member_path", "source_row", "filename", "counted_as")},
                      "currency": row["currency"] or "", "amount": format(row["amount"], ".2f"),
                      "trade_time": None if row["trade_time"] is None else row["trade_time"].isoformat(sep=" "),
                      "note": question["reason"], "field": question["field"], "cells": question["cells"], "summary": row["summary"] or "",
                      "party": {"account": row["party_account"] or "", "name": row["party_name"] or ""},
                      "covers": row["covers"] if question["field"] == "direction" else 0})
    return items


def open_rows(case_id):
    """The original rows that count nowhere because their direction, or whether they count, is open, with what each would
    move: ``{source_id, record_no, member_path, source_row, filename, field ("direction" or "status"), currency, amount,
    account, trade_time, note, summary, cells, party}``.
    ``amount`` is None where the row writes none that can be read; ``account`` is the case's account of the row's own
    number, None where nothing else of the case names it. In the order of their files and rows."""
    return [dict(row) for row in _row_directions(case_id)[0]]


def answered_rows(case_id):
    """The original rows the user gave a direction, as ``open_rows`` lists the others, with their ``direction``, and those
    the user said count or not (``field`` "status"), with their ``value``."""
    return [dict(row) for row in _row_directions(case_id)[1]]


def _row_directions(case_id):
    from . import analysis_snapshot
    with db.read_lock():
        key, revision = (str(db.DB_PATH), int(case_id)), analysis_snapshot.revision(case_id)
        held = _ROW_DIRECTIONS.get(key)
        if held is None or held[0] != revision:
            held = _ROW_DIRECTIONS[key] = revision, (
                _open_rows(case_id), [*_answered_rows(case_id), *_settled_rows(case_id)], _counted_rows(case_id))
        return held[1]


def _answered_rows(case_id):
    from .table_amount_sign import ANSWER, ANSWER_CONVENTION, answered
    from .table_cancellation_links import active_support_sql
    return [{**{key: row[key] for key in ("source_id", "record_no", "member_path", "source_row", "filename")},
             "currency": row["currency"] or "", "amount": None if row["amount"] is None else format(row["amount"], ".2f"),
             "trade_time": None if row["trade_time"] is None else row["trade_time"].isoformat(sep=" "),
             "note": row["told"] or ANSWER_CONVENTION, "party": {"account": row["party_account"] or "", "name": row["party_name"] or ""}, "summary": row["summary"] or "",
             "direction": answered(row["answer"]), "cells": json.loads(row["answer"])["cells"] if answered(row["answer"]) else []}
            for row in db.q_raw(f"""select r.source_id,r.record_no,r.member_path,r.source_row,p.filename,f.amount,f.currency,f.summary,
                case when f.self_account=f.payer_account then f.payee_account else f.payer_account end party_account,
                case when f.self_account=f.payer_account then f.payee_name else f.payer_name end party_name,
                f.trade_time,json_extract_string(r.details_json,'$.{ANSWER}') answer,json_extract_string(r.details_json,'$.sign_convention') told
            from import_records r join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
            left join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
            left join flows f on f.case_id=l.case_id and f.id=l.flow_id
            where r.case_id=? and contains(r.details_json,'"{ANSWER}"') and r.disposition not in ('removed','duplicate') and {active_support_sql('p')}
            order by p.filename,r.source_id,r.record_no""", [case_id])]


def _settled_rows(case_id):
    """The rows the user said count or not. One that counts shows what was booked, one left out what its original writes."""
    from .services import import_answers
    told = {(row["source_id"], row["record_no"]): row["value"] for row in import_answers.told(case_id, import_answers.STATUS)}
    booked = {(row["source_id"], row["record_no"]): row for row in db.q_raw("""select l.source_id,l.source_row record_no,f.amount,
            f.currency,f.summary,f.trade_time,case when f.self_account=f.payer_account then f.payee_account else f.payer_account end account,
            case when f.self_account=f.payer_account then f.payee_name else f.payer_name end as name
        from flow_sources l join flows f on f.case_id=l.case_id and f.id=l.flow_id
        where l.case_id=? and (l.source_id,l.source_row) in (select (unnest(?::varchar[]),unnest(?::bigint[])))""",
        [case_id, [place[0] for place in told], [place[1] for place in told]])} if told else {}
    items = _stated_rows(case_id, [{"source_id": source, "record_no": record, "currency": ""} for source, record in told])
    for item in items:
        place = item["source_id"], item["record_no"]
        item.update({"field": "status", "value": told[place], "note": "由用户指定", "direction": None})
        if row := booked.get(place):
            item.update({"amount": format(row["amount"], ".2f"), "currency": row["currency"] or "", "summary": row["summary"] or "",
                         "trade_time": None if row["trade_time"] is None else row["trade_time"].isoformat(sep=" "),
                         "party": {"account": row["account"] or "", "name": row["name"] or ""}})
    return items


def _open_rows(case_id):
    # A payment the table prints twice waits once, at its first print.
    asked = list({(item["source_id"], item["fact"]): item for item in reversed(open_questions(case_id))
                  if item["field"] in ("direction", "status") and item["state"] == "pending"}.values())
    # What only a reversal in another file leaves open asks nothing in its own original, and takes no answer there.
    return [item for item in _stated_rows(case_id, asked) if item["field"]]


def _stated_rows(case_id, asked):
    """What the originals of these rows write, as ``open_rows`` lists them."""
    from . import table_import, table_structure_reading, time_precision
    from .table_amount_sign import OPEN_ROW, QUESTION, open_facts
    if not asked:
        return []
    found = db.q_raw(f"""with asked as (select unnest(?::varchar[]) source_id,unnest(?::bigint[]) record_no,unnest(?::varchar[]) currency),
        rows as materialized (
            select r.source_id,r.record_no,r.member_path,r.source_row,s.filename,a.currency,
                json_extract_string(r.details_json,'$.{QUESTION}') question,
                json_extract_string(r.details_json,'$.source_time_evidence') clocks,
                json_extract_string(r.details_json,'$.source_time_evidence_limited') clocks_limited,
                json_extract_string(r.details_json,'$.sheet') sheet,
                json_extract_string(r.details_json,'$.{OPEN_ROW}') facts
            from asked a join import_records r on r.case_id=? and r.source_id=a.source_id and r.record_no=a.record_no
            join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        )
        select * from rows order by filename,source_id,record_no""",
        [*([item[key] for item in asked] for key in ("source_id", "record_no", "currency")), case_id])
    # A row read before these facts were written, or whose facts do not read, is listed without an amount.
    facts = [open_facts(row["facts"]) or {"amount": None, "account": None, "party": ("", "")} for row in found]
    owners = _stream_owners(case_id, {row["account"] for row in facts} - {None})
    # Where the row's own cell writes midnight beside other clocks of its column, the file states it.
    columns = [{(row["source_id"], row["member_path"], row["sheet"], column) for column in time_precision.midnight_columns(
        {"time_evidence": row["clocks"], "time_evidence_limited": row["clocks_limited"]})} for row in found]
    clocked = time_precision.clocked_columns(case_id, set().union(*columns))
    items = []
    for row, stated, midnights in zip(found, facts, columns):
        question, clocks = json.loads(row["question"] or '{"reason":"","field":"","cells":[]}'), json.loads(row["clocks"] or "{}").get("values", ())
        clocks = [clock for clock in clocks if clock["role"] in ("transaction", "unspecified")]
        times = {clock["wall_clock"] or clock["raw"] for clock in clocks}
        time = times.pop() if len(times) == 1 else None
        with table_structure_reading.reading(True):  # As an import reads the cell now.
            stamp = table_import._time(time) if time else None
        items.append({**{key: row[key] for key in ("source_id", "record_no", "member_path", "source_row", "filename")},
                      "currency": row["currency"] or stated.get("currency") or "", "amount": None if stated["amount"] is None else format(Decimal(stated["amount"]), ".2f"),
                      "account": owners.get(stated["account"]), "trade_time": time,
                      # As a file for a reader states it: an unknown time of day by its day alone.
                      "written_time": time and (time if midnights & clocked else transaction_time.written_cell(
                          time, stamp, next((clock["utc"] for clock in clocks if clock.get("utc")), None))),
                      "note": question["reason"], "field": question["field"], "cells": question["cells"],
                      "party": dict(zip(("account", "name"), stated["party"])),
                      "summary": next((cell["raw"] for cell in question["cells"] if cell["role"] == "summary" and cell["raw"]), "")})
    return items


def _stream_owners(case_id, streams):
    """{the stored key of a number (balance_chain.account_key): the case's account it is read as}."""
    if not streams:
        return {}
    from . import counterparty_copies
    from .balance_chain import account_key
    return {key: row["account"] for row in db.q_raw(f"""with numbers as (
            select distinct unnest([payer_account,payee_account,self_account]) raw from flows where case_id=?
            union select account from {counterparty_copies.STATED} where case_id=?  -- named by a copy alone
        ) select n.raw,coalesce(s.account,l.ledger,n.raw) account from numbers n
        left join effective_account_subjects s on s.case_id=? and s.raw_account=n.raw
        left join standing_ledger_identities l on l.case_id=? and l.member=n.raw
        where coalesce(n.raw,'')<>'' order by n.raw""", [case_id] * 4) if (key := account_key(row["raw"])) in streams}


def open_row_totals(rows):
    """``[{currency, count, amount}]`` of ``open_rows``; ``amount`` is None where one of the rows states none."""
    groups = {}
    for row in rows:
        groups.setdefault(row["currency"], []).append(row["amount"])
    with localcontext() as context:
        context.prec = 50
        return [{"currency": currency, "count": len(amounts),
                 "amount": None if None in amounts else format(sum(map(Decimal, amounts)), ".2f")}
                for currency, amounts in sorted(groups.items())]


def question_counts(questions, key="currency"):
    """How many questions, each payment's once, by ``key`` (a currency is "" where none is stated)."""
    counts = {}
    for item in {(item.get("question_at", item["fact"]), item[key] if key == "field" else None): item
                 for item in reversed(questions)}.values():
        counts[item[key]] = counts.get(item[key], 0) + 1
    return counts


def attach_questions(result, asked):
    """Mark every relation holding a row whose question is open, one of ``asked`` (yellow dot)."""
    for edge in result["edges"]:
        ids = [str(flow_id) for flow_id in edge["ids"] if str(flow_id) in asked]
        if ids:
            edge["direction_question"] = {"count": len(ids), "ids": ids}
    return result


def _suspects_sql():
    """``suspects``: the active rows of some records that bear a mark still to be reviewed. Parameters: case, records, case.

    The marked rows are found first, with the two marks alone of their details (``_STILL_SUSPECT``), the journal streaming
    past what a running import holds in memory: a page read beside it takes from the same budget, and must not make it
    fail (tests/test_import_query_memory.py)."""
    from .table_amount_sign import PARTY_FIELD, SUSPECT_FIELD
    from .table_cancellation_links import active_support_sql
    suspect, party = (f"""contains(r.details_json,'"{field}"')""" for field in (SUSPECT_FIELD, PARTY_FIELD))
    marks = ",".join(f"'{mark}',json_extract_string(r.details_json,'$.{mark}')" for mark in ("reversal_role", "possible_reversal_pair"))
    return f"""with marked as materialized (
            select fs.flow_id,r.case_id,r.source_id,r.record_no,r.member_path,{party} party,json_object({marks})::varchar details_json
            from import_records r
            join (select * from flow_sources where case_id=? and flow_id in (select unnest(?::bigint[]))) fs
              on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            semi join (select p.source_id from import_sources p where p.case_id=? and {active_support_sql('p')}) p on p.source_id=r.source_id
            where {suspect} or {party}),
        suspects as (select * from marked r where r.party or {_STILL_SUSPECT})"""


def reversal_suspects(case_id, flow_ids):
    """Counted money observations marked for review: rows the strict reversal pairing refused to pair
    (review H1), rows whose columns write different numbers for the other party, and those between an account
    and a card registered to it where the holder of either is contradictory (doubtful_cards), and those whose
    other prints name different parties (counterparty_copies)."""
    from . import counterparty_copies
    ids = sorted({int(value) for value in flow_ids})
    if not ids:
        return set()
    return {str(row["flow_id"]) for row in db.q_raw(f"""{_suspects_sql()} select flow_id from suspects
        union select flow_id from case_reversals where case_id=? and not paired and flow_id in (select unnest(?::bigint[]))""",
        [case_id, ids, case_id, case_id, ids])} | {str(flow_id) for flow_id in doubtful_cards(case_id, ids)} | counterparty_copies.held_flows(case_id, ids)


def doubtful_cards(case_id, flow_ids):
    """{flow id: (account, card, holders)} of the records between an account and a card the register gives it, kept
    apart because the case names the holder of the account, or of the card, in ways that cannot be one
    (evidence_resolution._Disputes)."""
    held = {row["entity_id"]: json.loads(row["details_json"]) for row in db.q_raw("""select entity_id,details_json
        from resolution_entities where case_id=? and contains(details_json,'"doubtful_cards"')""", [case_id])}
    if not held:
        return {}
    pairs = [(account, card) for account, item in held.items() for card in item["doubtful_cards"]]
    return {row["id"]: (row["account"], row["card"], held[row["account"]]["doubtful_holders"][row["card"]]) for row in db.q_raw("""
        select f.id,p.account,p.card from effective_flows f
        join (select unnest(?::varchar[]) account,unnest(?::varchar[]) card) p
          on (f.payer_account=p.account and f.payee_account=p.card or f.payer_account=p.card and f.payee_account=p.account)
        where f.case_id=? and f.id in (select unnest(?::bigint[]))""", [*map(list, zip(*pairs)), case_id, sorted(map(int, flow_ids))])}


def _doubtful_card_note(case_id, flow_id):
    found = doubtful_cards(case_id, [flow_id]).get(int(flow_id))
    return found and (f"账户资料把卡号 {found[1]} 登记在账号 {found[0]} 名下，但本案给这个账号或这张卡写的本方户名不是同一人（{'、'.join(found[2])}），"
                      "定不出两者是不是同一户。本行已按对外收付照常计入资金统计，待判定。")


def attach_reversal_suspects(case_id, result):
    """Mark money edges holding a possible reversal pair (yellow dot)."""
    edges = [edge for edge in result.get("edges", ()) if edge.get("kind") != "source_ledger" and edge.get("ids")]
    marked = reversal_suspects(case_id, [flow_id for edge in edges for flow_id in edge["ids"]])
    for edge in edges:
        ids = [str(flow_id) for flow_id in edge["ids"] if str(flow_id) in marked]
        if ids:
            edge["possible_reversal"] = {"count": len(ids), "ids": ids}
    return result


def reversal_counts(case_id):
    """The case's rows of active sources that may be a reversal and are not proved one, and those among
    them read as money that came back."""
    from .table_amount_sign import SUSPECT_FIELD, SUSPECT_REASON_FIELD, TAKEN_BACK
    from .table_cancellation_links import active_support_sql
    found = db.q_raw(f"""
        select count(*) n, count(*) filter (where starts_with(
                json_extract_string(r.details_json,'$.{SUSPECT_REASON_FIELD}'),'{TAKEN_BACK}')) taken
        from import_records r join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        where r.case_id=? and contains(r.details_json,'"{SUSPECT_FIELD}"') and {active_support_sql('p')} and {_STILL_SUSPECT}
          and not exists(select 1 from case_reversals x where x.case_id=r.case_id and x.source_id=r.source_id
                         and x.record_no=r.record_no and x.role in ('clock_order','cited_rival','cited_receipt'))""",
        [case_id])[0]
    suspected = found["n"] - found["taken"] + db.q_raw(
        "select count(distinct flow_id) n from case_reversals where case_id=? and not paired", [case_id])[0]["n"]
    # Counted by 出 and a minus alone: no reversal, but maybe money back.
    from .table_amount_sign import MINUS_REASON
    returned = db.q_raw(f"""
        select count(*) n from import_records r join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
        where r.case_id=? and contains(r.details_json,'"{SUSPECT_FIELD}"')
          and json_extract_string(r.details_json,'$.{SUSPECT_REASON_FIELD}')=? and {active_support_sql('p')} and {_STILL_SUSPECT}""",
        [case_id, MINUS_REASON])[0]["n"] if suspected else 0
    return {"taken_back": found["taken"], "possible_reversal": suspected - returned, "possible_return": returned}


_QUESTION_SUBJECTS = {"direction": "收付方向", "orientation": "付收方向", "status": "是否动账", "currency": "币种", "account": "本方账号",
                      "party": "对方账号", "unit": "金额单位"}


def _subject(field):
    return _QUESTION_SUBJECTS.get(field, "原行内容")


def question_export_note(case_id, canvas_id=None, flow_ids=None):
    """What an export says of the open questions among the records it shows (all of the
    case's without a canvas or IDs), and of the case's rows that are no record at all."""
    if flow_ids is not None:
        shown = {str(value) for value in flow_ids}
    elif canvas_id is not None:
        shown = {str(row["flow_id"]) for row in db.q_raw(
            "select flow_id from tracked_flows where case_id=? and canvas_id=?", [case_id, canvas_id])}
    else:
        shown = None
    questions = open_questions(case_id)
    here = [item for item in questions if item["flow_id"] is not None and (shown is None or item["flow_id"] in shown)]

    def counted(rows):
        return sorted(question_counts(rows, "field").items())

    apart = [f"{count} 条记录{_subject(field)}未能认定"
             for field, count in counted([item for item in here if item["state"] != "counted"])]
    apart += [f"本案 {count} 条{'两端式记录' if field == 'orientation' else '原行'}{_subject(field)}未能认定"
              for field, count in counted([item for item in questions if item["flow_id"] is None])]
    waiting = open_rows(case_id)
    for field, what in (("direction", "收付方向"), ("status", "是否动账")):
        if amounts := open_row_totals([row for row in waiting if row["field"] == field]):
            apart.append(f"其中{what}未定的原行金额 " + "、".join(
                f"{item['amount'] or '待定'} {item['currency'] or '币种待定'}（{item['count']} 条）" for item in amounts))
    notes = ["另有 " + "，".join(apart) + "，均待判定，未计入资金统计"] if apart else []
    # A move inside one account whose direction nobody could tell counts on neither side, whatever else it asks.
    neither = {str(row["id"]) for row in db.q_raw(
        "select id from effective_flows where case_id=? and own_transfer='unknown'", [case_id])}
    notes += [f"{count} 条记录{_subject(field)}待判定，已照常计入"
              for field, count in counted([item for item in here if item["state"] == "counted"
                                           and item["flow_id"] not in neither and "book" not in item and "marked" not in item])]
    if books := [item for item in here if "book" in item]:
        notes.append(f"{len({item['book'].rpartition(' ')[0] for item in books})} 份原件没写币种，其他行已证明是外币，其中 {len(books)} 条记录仍按人民币计入，币种待判定")
    reversals = reversal_counts(case_id)
    if reversals["possible_reversal"]:
        notes.append(f"本案 {reversals['possible_reversal']} 条记录可能为冲正（含未配对的冲正行）、未能证明，已按证明的方向计入或待判定")
    if reversals["taken_back"]:
        notes.append(f"本案 {reversals['taken_back']} 条负数记录没有余额可核，已按退回计入")
    if reversals["possible_return"]:
        notes.append(f"本案 {reversals['possible_return']} 条“出”加负号的记录可能是退回的款项，没有余额可证，已照标志计为付出")
    if neither:
        notes.append(f"本案 {len(neither)} 条本人账户内划转收付方向未能认定，未计入收支，单列待判定")
    return "；".join(notes)


_QUESTION_ROLES = {"status": "状态格", "amount": "金额格", "income": "收入格", "expense": "支出格", "flag": "标志格",
                   "payer": "付款方格", "payee": "收款方格", "currency": "币种格",
                   "balance_before": "交易前余额格", "balance": "余额格", "summary": "摘要格", "channel": "交易类型格"}


def direction_question_note(case_id, flow_id):
    """The explanation the yellow dot opens: the original row, its cells and why, and a possible reversal besides."""
    from . import case_reversals, counterparty_copies
    if across := case_reversals.note(case_id, flow_id):
        if db.q_raw("""select 1 from case_reversals where case_id=? and flow_id=?
                       and not paired and role='clock_order' limit 1""", [case_id, int(flow_id)]):
            return "两份原表的时刻不能证明原交易在冲正之前，两条分别计入，待核对。"
        return across
    named = counterparty_copies.note(case_id, flow_id)
    from . import posting_days
    return " ".join(filter(None, (_question_note(case_id, flow_id), named, posting_days.note(case_id, flow_id)))) or None


def _question_note(case_id, flow_id):
    from .table_amount_sign import QUESTION, valid_question
    from .table_question_scope import ALSO_OWNER, ALSO_SCALE
    asked = open_questions(case_id, [flow_id])
    suspect = reversal_suspect_note(case_id, flow_id) or _doubtful_card_note(case_id, flow_id)
    own = own_transfer_note(case_id, flow_id)
    if not asked:
        return " ".join(filter(None, (_following_note(case_id, flow_id), suspect))) or own if str(flow_id) in following(case_id) else own or suspect
    if "book" in asked[0]:
        from . import assumed_currency
        return f"{assumed_currency.notes(case_id, [flow_id])[int(flow_id)][1]}。{suspect or ''}"
    [row] = db.q_raw("select source_row,details_json from import_records where case_id=? and source_id=? and record_no=?",
                     [case_id, asked[0]["source_id"], asked[0]["record_no"]])
    details = json.loads(row["details_json"])
    encoded = details.get(QUESTION)
    if not valid_question(encoded):
        return suspect
    question = json.loads(encoded)
    cells = "、".join(f"{_QUESTION_ROLES.get(cell['role'], '原格')}第 {cell['column']} 列「{cell['raw'] or '空'}」"
                     for cell in question["cells"] if cell["role"] != "summary" or cell["raw"])
    reason = question["reason"]
    if own:
        # The question was registered as counted before the move was known to be one inside the account.
        reason, own = reason.removesuffix("，已照常计入"), own.split("：", 1)[-1]
        reason = reason.replace("计入", "记录")
    counted = own.rstrip("。") if own else "本行已照常计入资金统计" if asked[0]["state"] == "counted" else "本行未计入资金统计"
    extra = "".join(f"{other['reason']}。规则未能认定{_subject(other['field'])}，待判定。"
                    for key in (ALSO_OWNER, ALSO_SCALE) if key in details and valid_question(details[key])
                    for other in [json.loads(details[key])])
    return (f"原第 {row['source_row']} 行：{cells}。{reason}。"
            f"规则未能认定{_subject(question.get('field'))}，待判定；{counted}。{extra}{suspect or ''}")


def _following_note(case_id, flow_id):
    """Why a row is open that asks nothing itself: the row of its table whose answer holds for it."""
    from .table_amount_sign import DIRECTION_ASKED_BY
    for row in db.q_raw(f"""select r.source_row,json_extract_string(r.details_json,'$.{DIRECTION_ASKED_BY}') lead
            from flow_sources l join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
            where l.case_id=? and l.flow_id=? and contains(r.details_json,'"{DIRECTION_ASKED_BY}"') order by r.source_id,r.record_no limit 1""",
                        [case_id, int(flow_id)]):
        return (f"原第 {row['source_row']} 行没有单独的依据，收付方向与同表原第 {row['lead']} 行按同一规则认定，随那一行的回答而定。"
                "待判定；本行已照常计入资金统计。")
    return None


def own_transfer_note(case_id, flow_id):
    """Why a move inside one account counts on neither side (own_transfers)."""
    # A lineage row names the record; the record names the row of the original table.
    rows = db.q_raw("""select coalesce(r.source_row,s.source_row) source_row from effective_flows f
        left join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
        left join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
        where f.case_id=? and f.id=? and f.own_transfer='unknown' order by s.source_id,s.source_row limit 1""",
                    [case_id, int(flow_id)])
    if not rows:
        return None
    row = f"原第 {rows[0]['source_row']} 行：" if rows[0]["source_row"] is not None else ""
    return f"{row}付款方与收款方是同一账户，原件的收付标志和余额定不出方向。本行是本人账户内划转，未计入收支，待判定。"


def reversal_suspect_note(case_id, flow_id):
    """The note the dot of a counted row opens: the row and why."""
    from .table_amount_sign import PARTY_FIELD, SUSPECT_FIELD, SUSPECT_REASON_FIELD, TAKEN_BACK, valid_question
    found = db.q_raw(f"{_suspects_sql()} select source_id,record_no from suspects order by source_id,record_no limit 1",
                     [case_id, [int(flow_id)], case_id])
    if not found:
        return None
    rows = db.q_raw("select source_row,details_json from import_records where case_id=? and source_id=? and record_no=?",
                    [case_id, found[0]["source_id"], found[0]["record_no"]])
    details = json.loads(rows[0]["details_json"])
    if SUSPECT_FIELD not in details:
        if not valid_question(details.get(PARTY_FIELD)):
            return None
        question = json.loads(details[PARTY_FIELD])
        cells = "、".join(f"第 {cell['column']} 列{cell['heading']}「{cell['raw']}」" for cell in question["cells"])
        roles = {cell.get("role") for cell in question["cells"]}
        open_part = ("这几列的内容待判定" if "beside" in roles else "本方待判定" if "own" in roles
                     else "完整号码待核对" if "damaged" in roles else "对方号码待判定")
        return f"原第 {rows[0]['source_row']} 行：{cells}。{question['reason']}。本行金额和方向照常计入，{open_part}。"
    reason = details.get(SUSPECT_REASON_FIELD, "")
    if reason.startswith(TAKEN_BACK):
        return f"原第 {rows[0]['source_row']} 行：{reason}。原表没有写冲正，请核对。"
    # An unmatched reversal has no partner row: only this row is stated.
    rows_counted = "两条都" if details.get(SUSPECT_FIELD) else "本行"
    return f"原第 {rows[0]['source_row']} 行：{reason}。{rows_counted}按原表写明或余额证明的方向计入（定不了的待判定）。"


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
    for edge in result["edges"]:
        if "source_ledger" in edge:
            records = edge["source_ledger"]["records"]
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
