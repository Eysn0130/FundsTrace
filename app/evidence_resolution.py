"""Typed, source-backed account projections; original ``flows`` remain immutable.

A card/account declaration is a relation, never an equality union. In particular,
parent/subaccount edges and cards with multiple account targets cannot collapse
ledger entities. Names, balances and proximity are never identity evidence.
An account number written whole is: it is one account in every file, whatever
bank text stands beside it.
"""
from __future__ import annotations

from collections import defaultdict, OrderedDict
from contextlib import contextmanager, nullcontext
from functools import lru_cache
import errno
import glob
import gzip
import hashlib
from itertools import islice
import json
from pathlib import Path
import re
import shutil
import tempfile
import unicodedata
import zlib

from . import account_keys, analysis_snapshot, counterparty, db, table_direction_recheck, table_quotes, table_tiered_headers
from .table_import import PAYMENT_SOURCE_PROFILE, STANDALONE_ACCOUNT_LIST_PROFILE, CSV_TAIL_FINANCIAL_PROFILES, DEPOSIT_CSV_TRIAL_PROFILES, TRIAL_MEMBER_ARCHIVE_PROFILE, TRIAL_TABLE_PROFILES

POLICY = "typed-account-evidence-v1"
CARD_PROJECTION = "endpoint-cards-v13-repeated-card"
_SCOPED_EQUAL_REASON = "scoped_equal_account_card_declaration"
DETAIL_FIELD = "resolution_evidence"
TRIAL_LEAF_OCCURRENCE_PREFIX = "trial-leaf:"
TABLE_PROFILE = "funds-trace-table-v20"
ARCHIVE_PROFILE = "funds-trace-table-archive-v6"
FEEDBACK_PROFILE = "funds-trace-bank-feedback-v6"
PROFILES = frozenset((PAYMENT_SOURCE_PROFILE, STANDALONE_ACCOUNT_LIST_PROFILE, TRIAL_MEMBER_ARCHIVE_PROFILE, *CSV_TAIL_FINANCIAL_PROFILES, *TRIAL_TABLE_PROFILES, *DEPOSIT_CSV_TRIAL_PROFILES, table_direction_recheck.PROFILE, table_tiered_headers.PROFILE, "funds-trace-table-archive-v66", "funds-trace-table-archive-v67", "funds-trace-table-archive-v68",
                     "funds-trace-table-v78", "funds-trace-table-v79", "funds-trace-table-v80",
                     "funds-trace-table-v186", "funds-trace-table-v187", "funds-trace-table-v188",
                     "funds-trace-table-archive-v63", "funds-trace-table-archive-v64", "funds-trace-table-archive-v65",
                     "funds-trace-table-v75", "funds-trace-table-v76", "funds-trace-table-v77",
                     "funds-trace-table-archive-v60", "funds-trace-table-archive-v61", "funds-trace-table-archive-v62", "funds-trace-table-v69", "funds-trace-table-v110", "funds-trace-table-v72", "funds-trace-table-v70", "funds-trace-table-v73", "funds-trace-table-v71", "funds-trace-table-v74", "funds-trace-table-v66", "funds-trace-table-v67", "funds-trace-table-archive-v57", "funds-trace-table-v68", "funds-trace-table-archive-v58", "funds-trace-table-archive-v59", "funds-trace-table-v65","funds-trace-table-v62", "funds-trace-table-archive-v55","funds-trace-table-archive-v52", "funds-trace-table-archive-v56","funds-trace-table-archive-v53", "funds-trace-table-v59", "funds-trace-table-archive-v49", "funds-trace-table-archive-v50", TABLE_PROFILE, ARCHIVE_PROFILE, FEEDBACK_PROFILE, "funds-trace-table-v19", "funds-trace-table-archive-v5", "funds-trace-table-archive-v7", "funds-trace-table-archive-v8", "funds-trace-table-archive-v9", "funds-trace-table-archive-v10", "funds-trace-table-archive-v11", "funds-trace-table-v23", "funds-trace-table-archive-v13", "funds-trace-table-archive-v14", "funds-trace-table-v26", "funds-trace-table-v29", "funds-trace-table-v32", "funds-trace-table-v35", "funds-trace-table-v38", "funds-trace-table-v41", "funds-trace-table-v44", "funds-trace-table-v47", "funds-trace-table-v50", "funds-trace-table-v53", "funds-trace-table-v56", "funds-trace-table-archive-v46", "funds-trace-table-archive-v47", "funds-trace-table-archive-v43", "funds-trace-table-archive-v44", "funds-trace-table-archive-v40", "funds-trace-table-archive-v41", "funds-trace-table-archive-v37", "funds-trace-table-archive-v38", "funds-trace-table-archive-v34", "funds-trace-table-archive-v35", "funds-trace-table-archive-v31", "funds-trace-table-archive-v32", "funds-trace-table-archive-v28", "funds-trace-table-archive-v29", "funds-trace-table-archive-v25", "funds-trace-table-archive-v26", "funds-trace-table-archive-v16", "funds-trace-table-archive-v17", "funds-trace-table-archive-v19", "funds-trace-table-archive-v20", "funds-trace-table-archive-v22", "funds-trace-table-archive-v23", "funds-trace-bank-feedback-v8", "funds-trace-bank-feedback-v12"))
_PROFILE_SQL = ",".join("?" for _ in PROFILES)
# Neutral source endpoints participate in identity replay without changing the
# ordinary profiles' financial occurrence identity or historical CSV bridge.
OCCURRENCE_PROFILES = PROFILES - {PAYMENT_SOURCE_PROFILE, STANDALONE_ACCOUNT_LIST_PROFILE, *CSV_TAIL_FINANCIAL_PROFILES, *TRIAL_TABLE_PROFILES, *DEPOSIT_CSV_TRIAL_PROFILES, table_direction_recheck.PROFILE, table_tiered_headers.PROFILE, "funds-trace-table-archive-v66", "funds-trace-table-v78", "funds-trace-table-v79",
                                  "funds-trace-table-v186", "funds-trace-table-v187",
                                  "funds-trace-table-archive-v63", "funds-trace-table-v75", "funds-trace-table-v76",
                                  "funds-trace-table-v69", "funds-trace-table-v110", "funds-trace-table-v72", "funds-trace-table-v70", "funds-trace-table-v73", "funds-trace-table-v66", "funds-trace-table-v67", "funds-trace-table-archive-v57", "funds-trace-table-archive-v60"}
_MAX_TEXT = 512
# ``scope_eligible`` of a row of an account list that stands for itself (listed_card), bound to no request.
LISTED = "listed"
MENTION = "account_mention"
WRITE_CHUNK = 50_000
# A number stated as an account in one place and only as a card or mixed column in another is that account.
_KIND_RANK = {"account": 0, "card": 1, "identifier": 2, "subaccount": 3}
_STATE_RANK = {"conflict": 0, "resolved": 1, "unscoped": 2, "card_only": 3, "identifier_undetermined": 4}
_ENDPOINT_ROLES = {role: role for role in ("payer", "payee", "self")}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _text(value):
    # Never coerce damaged numeric identifiers back into plausible strings.
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if len(value) > _MAX_TEXT:
        return ""
    # ASCII has no Cf characters: its non-printable characters are exactly Cc.
    # Keep the Unicode-category rule for non-ASCII spaces and other categories.
    if value.isascii():
        return value if value.isprintable() else ""
    return value if not any(unicodedata.category(c) in {"Cc", "Cf"} for c in value) else ""


def number_text(value):
    """``_text`` of an account or card cell; characters no reader sees are no part of a number (account_keys.visible)."""
    return _text(account_keys.visible(value)) if isinstance(value, str) else ""


def _literal_missing(value):
    """A missing marker of any identifier: null, none, nan, n/a, \\N, or no letter or digit."""
    return counterparty.export_null(value) or value.casefold() in {"null", "none", "nan", "n/a"} or not any(character.isalnum() for character in value)


def _projection_evidence(data):
    """Missing markers remain literal source facts, never typed identifiers.

    A counterparty's account and card read the shared placeholder list
    (counterparty.py, F14: also all zeros, 无 and the like); an own account,
    an account-table row, a parent and a bank keep the literal markers only,
    so a declared own number such as 000000 stays an identifier."""
    own_side = data.get("own_side") if data["role"] == "transaction" else None
    items = data["endpoints"].items() if data["role"] == "transaction" else (("", data),)
    for side, item in items:
        # A direction-unknown observation names its counterparty under "counter" (own_side is empty).
        counter = data["role"] == "transaction" and side in ("payer", "payee", "counter") and side != own_side
        for key in ("account", "card", "parent", "bank"):
            value = item.get(key)
            if isinstance(value, str) and value and (
                    not counterparty.given(value) if counter and key in ("account", "card") else _literal_missing(value)):
                item[key] = ""
    return data


def _field(headers, cells, names, read=_text):
    values = {text for header, value in zip(headers, cells) if header.strip() in names and (text := read(value))}
    return next(iter(values)) if len(values) == 1 else ""


_ACCOUNT = {"账号", "帐号", "交易账号", "开户账号", "账户号码"}
_CARD = {"卡号", "交易卡号", "银行卡号"}
_BANK = {"账号开户银行", "开户银行", "开户行", "银行名称", "本方开户银行", "本方开户行"}
_NAME = {"账户开户名称", "开户名称", "户名", "账户名称"}
_CURRENCY = {"币种", "交易币种"}
_PARENT = {"开户账号", "账卡号", "主账户账号"}
_CHILD = {"子账户账号"}


def classify_auxiliary(headers, *, native_observations=False):
    """A small explicit relation grammar, not a value-based table classifier."""
    from . import feedback_import
    signature = frozenset(header.strip() for header in headers)
    if native_observations and len(signature) == len(headers):
        from . import table_archive
        role = table_archive._SOURCE_AUXILIARY.get(signature)
        if role in {"account", "subaccount"}:
            return role
    for role in ("account", "subaccount"):
        if signature == frozenset(feedback_import.SCHEMAS[role]):
            return role
    names = {header.strip() for header in headers if header.strip()}
    if len(names) != len([header for header in headers if header.strip()]):
        return None
    if names & _CHILD and names & _PARENT:
        allowed = _PARENT | _CHILD | _BANK | _CURRENCY | {"余额", "可用余额", "账户余额", "子账户类别", "账户状态", "账户序号", "子账户序号", "钞汇标识", "钞汇标志"}
        return "subaccount" if names <= allowed else None
    if names & _ACCOUNT and names & _CARD and names & _BANK:
        allowed = _ACCOUNT | _CARD | _BANK | _NAME | _CURRENCY | {"开户人证件类型", "开户人证件号码", "账户余额", "可用余额", "账号开户时间", "账户状态", "账户类型"}
        return "account" if names <= allowed else None
    return None


def auxiliary_evidence(headers, cells, role, *, native_observations=False):
    from . import feedback_import, table_import
    signature = frozenset(header.strip() for header in headers)
    eligible = "yes" if signature in {frozenset(columns) for columns in feedback_import.SCHEMAS.values()} else "no"
    if native_observations and len(signature) == len(headers):
        from . import table_archive
        if table_archive._SOURCE_AUXILIARY.get(signature) in {"account", "subaccount"}:
            eligible = "yes"
    if role in {"task", "manifest"}:
        request, bank = _field(headers, cells, {"请求单号"}), _field(headers, cells, {"银行名称"})
        return _json({"role": "manifest", "scope_eligible": eligible, "request": request, "bank": bank}) if request and bank else None
    if role not in {"account", "subaccount"}:
        return None
    bank = _field(headers, cells, _BANK)
    if role == "subaccount":
        parent, account = (_field(headers, cells, names, number_text) for names in (_PARENT, _CHILD))
        if not parent or not account:
            return None
        value = {"role": role, "scope_eligible": eligible, "parent": parent, "account": account, "bank": bank,
                 "currency": _field(headers, cells, _CURRENCY)}
    else:
        account, card = (_field(headers, cells, names, number_text) for names in (_ACCOUNT, _CARD))
        if not account and not card:
            return None
        value = {"role": role, "scope_eligible": eligible, "account": account, "card": card, "bank": bank,
                 "name": _field(headers, cells, _NAME), "currency": _field(headers, cells, _CURRENCY)}
    return _json(value)


def listed_card(headers, cells):
    """What one row of a bank's account list states by itself, whatever package it lies in: whose card a number is.

    It takes nothing from the package, so no complete family is needed and no request is ever bound to it. It proves the
    tie (role account) where the row prints the bank and both numbers whole. Any other row that writes a card and another
    account is a MENTION: it ties nothing, and only takes a card from being one account's alone. A row without its card
    or its account states nothing, nor does one that writes the card again as the account and proves nothing."""
    value = auxiliary_evidence(headers, cells, "account")
    data = _projection_evidence(json.loads(value)) if value else {}
    if not data.get("account") or not data["card"]:
        return None
    # A list may join an account and a running number with an underscore: that is no number any statement writes.
    proved = bool(data["bank"]) and all(_whole_number(data[key]) and "_" not in data[key] for key in ("account", "card"))
    if not proved and data["account"] == data["card"]:
        return None
    return _json({**data, "role": "account" if proved else MENTION, "scope_eligible": LISTED})


def transaction_evidence(headers, cells, candidates, result, pair_reader, *, own_side="", include_counter=False,
                         excluded_account_fallback=()):
    endpoints = {}
    for side in ("payer", "payee", "self", "counter"):
        account, card = pair_reader(cells, candidates, side + "_account", [])
        # Explicitly named card columns remain independently typed.
        if side in {"self", "counter"}:
            direct = _field(headers, cells, {item.get("source_name", "") for item in candidates.get(side + "_card", ())}, number_text)
            card = card or direct
        bank = result.get(side + "_bank", "")
        if side == "self":
            bank = _field(headers, cells, {"本方开户银行", "本方开户行", "账号开户银行", "交易账户开户银行"})
        mixed_headers = {"交易对手账卡号", "交易对方账卡号", "交易对方帐卡号", "对手账卡号", "本方账卡号", "账卡号"}
        mixed_identifier = any(item.get("mixed_identifier") or item.get("source_name", "").strip() in mixed_headers
                               for item in candidates.get(side + "_account", ()))
        identifier_type = "account_or_card" if mixed_identifier else "account" if account else "card"
        endpoints[side] = {"account": number_text(account), "card": number_text(card), "identifier_type": identifier_type, "bank": _text(bank),
                           "name": _text(result.get(side + "_name", ""))}
    own = result.get("self_account") or ""
    if own:
        if own_side in {"payer", "payee"}:
            side = own_side
            copy_type = not endpoints[side]["account"] and bool(endpoints["self"]["account"]) or not any(endpoints[side][key] for key in ("account", "card"))
            for key, value in endpoints["self"].items():
                if key != "identifier_type":
                    endpoints[side][key] = endpoints[side][key] or value
            if copy_type:
                endpoints[side]["identifier_type"] = endpoints["self"]["identifier_type"]
            other = "payee" if side == "payer" else "payer"
            copy_type = not endpoints[other]["account"] and bool(endpoints["counter"]["account"]) or not any(endpoints[other][key] for key in ("account", "card"))
            for key, value in endpoints["counter"].items():
                if key != "identifier_type":
                    endpoints[other][key] = endpoints[other][key] or value
            if copy_type:
                endpoints[other]["identifier_type"] = endpoints["counter"]["identifier_type"]
    # The parser can select a supported explicit party field after completing
    # its roles. Retain that account only if the typed pair has no card fallback.
    for side in ("payer", "payee", "self"):
        if side not in excluded_account_fallback and not endpoints[side]["account"] and not endpoints[side]["card"]:
            endpoints[side]["account"] = number_text(result.get(side + "_account", ""))
            endpoints[side]["identifier_type"] = "account"
    from . import table_import
    signature = frozenset(header.strip() for header in headers)
    eligible = "yes" if len(headers) == len(signature) and signature in {
        table_import.BANK_FEEDBACK_32_COLUMNS, table_import.BANK_FEEDBACK_31_COLUMNS} else "no"
    roles = ("payer", "payee", "self", "counter") if include_counter and not own_side else ("payer", "payee", "self")
    # The portable transaction declaration binds every role to the retained
    # observation. A manual mapping can leave that declaration incomplete.
    if excluded_account_fallback and any(
        (endpoints[side]["account"] or endpoints[side]["card"]) != number_text(result.get(side + "_account") or "")
        for side in roles
    ):
        return None
    return _json({"role": "transaction", "scope_eligible": eligible, "own_side": own_side, "endpoints": {side: endpoints[side] for side in roles}})


def feedback_evidence(raw, row, context, *, include_counter=False):
    own = {"account": number_text(raw["交易账号"]), "card": number_text(raw["交易卡号"]), "identifier_type": "account" if raw["交易账号"] else "card", "bank": "", "name": ""}
    other = {"account": number_text(raw["交易对手账卡号"]), "card": "", "identifier_type": "account_or_card", "bank": _text(raw["对手开户银行"]), "name": _text(raw["对手户名"])}
    if context[2] == "unknown":
        empty = {"account": "", "card": "", "identifier_type": "account", "bank": "", "name": ""}
        endpoints = {"payer": empty, "payee": empty, "self": own}
        if include_counter:
            endpoints["counter"] = other
        return _json({"role": "transaction", "scope_eligible": "yes", "own_side": "", "endpoints": endpoints})
    payer, payee = (other, own) if context[2] == "in" else (own, other)
    return _json({"role": "transaction", "scope_eligible": "yes", "own_side": "payee" if context[2] == "in" else "payer", "endpoints": {"payer": payer, "payee": payee, "self": own}})


def validate_evidence(value):
    """Closed portable journal schema, used by package admission as well."""
    if not isinstance(value, str) or len(value.encode()) > 8192:
        raise ValueError("invalid identity evidence")
    data = json.loads(value)
    if not isinstance(data, dict):
        raise ValueError("invalid identity evidence")
    role = data.get("role")
    expected = ({"role", "endpoints", "own_side"} if role == "transaction" else
                {"role", "account", "card", "bank", "name", "currency"} if role in ("account", MENTION) else
                {"role", "parent", "account", "bank", "currency"} if role == "subaccount" else {"role", "request", "bank"} if role == "manifest" else set())
    expected |= {"scope_eligible"} if expected else set()
    if not expected or set(data) != expected or data.get("scope_eligible") not in (
            {LISTED} if role == MENTION else {"yes", "no", LISTED} if role == "account" else {"yes", "no"}):
        raise ValueError("invalid identity evidence role")
    values = [data]
    if role == "transaction":
        if data["own_side"] not in {"payer", "payee", ""}:
            raise ValueError("invalid own endpoint role")
        endpoints = data["endpoints"]
        if not isinstance(endpoints, dict) or set(endpoints) not in ({"payer", "payee", "self"}, {"payer", "payee", "self", "counter"}):
            raise ValueError("invalid identity endpoints")
        values = list(endpoints.values())
        if any(not isinstance(item, dict) or set(item) != {"account", "card", "bank", "name", "identifier_type"} for item in values):
            raise ValueError("invalid identity endpoint")
        if any(item["identifier_type"] not in {"account", "card", "account_or_card"} for item in values):
            raise ValueError("invalid identity type")
        if "counter" in endpoints and (data["own_side"] or any(endpoints[side][key] for side in ("payer", "payee") for key in ("account", "card"))):
            raise ValueError("neutral counterparty requires unknown direction")
    if any(not isinstance(value, str) or value != _text(value)
           for item in values for key, value in item.items() if key not in {"endpoints"}):
        raise ValueError("invalid identity text")
    return data


def occurrence_key(member_sha, position):
    return hashlib.sha256(_json([POLICY, member_sha, position]).encode()).hexdigest()


def trial_leaf_occurrence_key(profile, family):
    if profile in TRIAL_TABLE_PROFILES and family:
        return f"{TRIAL_LEAF_OCCURRENCE_PREFIX}{profile}:{family}"
    return None


def bind_occurrences(plan, *, operation_scopes=False):
    from .import_staging import auxiliary_records, row_records, bind_occurrence_fields
    previous_value = previous_projection = None

    def project_evidence(value):
        nonlocal previous_value, previous_projection
        # Only an exact built-in string can reuse the last private projection.
        # Subclasses retain their original validation/encoding behavior.
        if type(value) is str and value == previous_value:
            return previous_projection
        previous_value = previous_projection = None
        projected = _projection_evidence(validate_evidence(value))
        if type(value) is str:
            previous_value, previous_projection = value, projected
        return projected

    try:
        bind_families(plan)
        members = {member["member_path"]: member["sha256"] for member in plan["members"]}
        declarations = defaultdict(set)
        for record in auxiliary_records(plan):
            if record["disposition"] != "auxiliary" or DETAIL_FIELD not in record["details"]:
                continue
            data = project_evidence(record["details"][DETAIL_FIELD])
            if data["role"] == "manifest" and data["scope_eligible"] == "yes":
                declarations[record["details"]["evidence_family"]].add((data["request"], data["bank"]))
        bindings = {}
        repeated_postings = {}
        denied = set()
        for record in auxiliary_records(plan):
            if record["disposition"] != "auxiliary" or DETAIL_FIELD not in record["details"]:
                continue
            data = project_evidence(record["details"][DETAIL_FIELD])
            if data["role"] in {"account", "subaccount"} and data["scope_eligible"] == "yes":
                family = record["details"]["evidence_family"]
                binding = source_scope(record["member_path"], data["role"], declarations[family])
                if binding and data["bank"] and data["bank"] != binding["bank"]:
                    denied.add((family, binding["request"], binding["bank"]))
        unscoped = {}
        pairs = ((row, record, kind) for kind in ("rows", "cancelled_rows")
                 for row, record in row_records(plan, kinds=(kind,)))
        for row, record, kind in pairs:
            value = record["details"].get(DETAIL_FIELD)
            data = project_evidence(value) if value else None
            family = record["details"]["evidence_family"]
            key = family, record["member_path"]
            if key not in bindings:
                bindings[key] = source_scope(record["member_path"], "transaction", declarations[family])
            binding = bindings[key] if data and data.get("scope_eligible") == "yes" else None
            if binding and (family, binding["request"], binding["bank"]) in denied:
                binding = None
            own_bank = data["endpoints"]["self"]["bank"] if data and data["role"] == "transaction" else ""
            scope = own_bank or (binding["bank"] if binding else "")
            if operation_scopes and kind == "rows" and not scope:
                scope = _operation_scope(record, unscoped)
            position = record["source_row"]
            from . import table_import
            if row.get("_source_posting_repeat_key") and plan.get("profile") in table_import.SOURCE_CONTRACT_PROFILES:
                posting = family, record["member_path"], members[record["member_path"]], row["_source_posting_repeat_key"]
                position = repeated_postings.setdefault(posting, position)
            leaf = (trial_leaf_occurrence_key(record["details"].get(table_import.TRIAL_MEMBER_PROFILE_FIELD), family)
                    if plan.get("profile") == TRIAL_MEMBER_ARCHIVE_PROFILE else None)
            bind_occurrence_fields(row, record, leaf or occurrence_key(members[record["member_path"]], position), scope)
        return plan
    finally:
        previous_value = previous_projection = None


# A shorter number is a teller's, a desk's or a bank's own as often as an account's: whoever writes it, and with a
# ledger or without, it names no account outside its source (maintainer rule, 2026-12-25).
_SHORTEST_ACCOUNT = 8


def _complete_number(number):
    """Whether ``number`` is written whole: no placeholder, mask or number cut to scientific notation."""
    return (counterparty.given(number) and bool(account_keys.spelling_key(number))
            and account_keys.partial_number(number) is None
            and not account_keys.masked(number))


def _whole_number(number):
    """Whether ``number`` is an account number written whole and long enough to be no internal short number."""
    return _complete_number(number) and len(account_keys.spelling_key(number)) >= _SHORTEST_ACCOUNT


def _entity_id(bank, kind, number):
    return "fte_" + hashlib.sha256(_json([POLICY, bank, kind, number]).encode()).hexdigest()[:32]


# Bound both the blocking sort and DuckDB's result buffer. A fetchmany call
# alone does not bound a query that has already materialized every audit note.
REPLAY_CHUNK = 4096
# DuckDB also accepts Inf and trailing commas. Only a missing-key object in
# this strict, flat string subset can bypass Python; every other shape keeps
# the original decoder/validation failures. Keys are decoded by json_keys,
# never matched as text, and any duplicate typed key keeps the original row.
_REPLAY_STRING = r'"(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*"'
_REPLAY_SPACE = r'[ \t\r\n]*'
_REPLAY_PAIR = _REPLAY_STRING + _REPLAY_SPACE + ':' + _REPLAY_SPACE + _REPLAY_STRING
_REPLAY_STRING_OBJECT = (_REPLAY_SPACE + r'\{' + _REPLAY_SPACE + '(?:' + _REPLAY_PAIR
    + '(?:' + _REPLAY_SPACE + ',' + _REPLAY_SPACE + _REPLAY_PAIR + ')*)?'
    + _REPLAY_SPACE + r'\}' + _REPLAY_SPACE)
_REPLAY_METADATA_FILTER = f"""case
    when coalesce(list_contains(json_keys(try_cast(r.details_json as JSON)), '{DETAIL_FIELD}'), true) then true
    else not regexp_full_match(r.details_json, '{_REPLAY_STRING_OBJECT}') end"""
_EVIDENCE_RANGES = f"""select r.source_id,min(r.record_no),max(r.record_no)
        from import_records r join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        join evidence_sources b on b.case_id=r.case_id and b.source_id=r.source_id and b.active
        where r.case_id=? and s.parser_version in ({_PROFILE_SQL})
        and ({_REPLAY_METADATA_FILTER})
        and (r.disposition in ('auxiliary','imported','duplicate') or exists(
            select 1 from flow_sources fs join source_ledger_index l on l.case_id=fs.case_id and l.flow_id=fs.flow_id
            where fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no))"""
_EVIDENCE_QUERY = f"""select m.sha256,r.source_row,r.details_json,f.flow_id,r.member_path
        from import_records r join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        join evidence_sources b on b.case_id=r.case_id and b.source_id=r.source_id and b.active
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        left join (select * from flow_sources where case_id=$case_id and source_id=$source_id
                   and source_row between $first and $last) f
            on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
        where r.case_id=$case_id and s.parser_version in (select unnest($profiles))
        and ({_REPLAY_METADATA_FILTER})
        and (r.disposition in ('auxiliary','imported','duplicate') or exists(
            select 1 from source_ledger_index l where l.case_id=r.case_id and l.flow_id=f.flow_id))
        and r.source_id=$source_id and r.record_no between $first and $last"""


class _ResolutionStaging:
    """Operation-local indexes for flow-sized replay state, never case state."""
    def __init__(self):
        from .import_staging import PlanStore
        self.owner = PlanStore()
        try:
            self.connection = self.owner._con
            self.connection.executescript("""
                create table resolution_seen(namespace integer, identity blob,
                    primary key(namespace,identity)) without rowid;
                create table resolution_endpoints(flow_id integer,role text,entity_id text,state text,reason text,
                    endpoint_account text,endpoint_card text,card_state text,
                    primary key(flow_id,role)) without rowid;
                create table resolution_ranges(namespace integer,ordinal integer,source_id text,
                    first_record integer,last_record integer,primary key(namespace,ordinal)) without rowid;
            """)
        except BaseException:
            self.owner.close()
            raise
        self._namespace = 0
        self.pending = OrderedDict()
        self.peak_pending = 0
        self.seen_inserts = 0
        self.range_query_count = self.range_row_count = self.peak_range_batch = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.pending.clear()
        self.owner.close()

    def stage_ranges(self, case_id, auxiliary_only):
        """Drain the shared DuckDB cursor before any raw evidence query.

        Only source keys and bounds enter the existing operation-private,
        page-limited SQLite store. Python retains one PLAN_CHUNK at a time.
        """
        from .import_staging import PLAN_CHUNK
        self._namespace += 1
        namespace, ordinal = self._namespace, 0
        auxiliary_filter = " and r.disposition='auxiliary'" if auxiliary_only else ""
        self.range_query_count += 1
        # The shared cursor is drained under the writers' lock: no other thread runs on the connection meanwhile.
        with db._lock:
            cursor = db.con().execute(_EVIDENCE_RANGES + auxiliary_filter
                + f" group by r.source_id,r.record_no // {REPLAY_CHUNK} order by r.source_id,min(r.record_no)",
                [case_id, *sorted(PROFILES)])
            while chunk := cursor.fetchmany(PLAN_CHUNK):
                self.owner._prepare_write()
                self.peak_range_batch = max(self.peak_range_batch, len(chunk))
                self.connection.executemany("insert into resolution_ranges values (?,?,?,?,?)",
                    ((namespace, ordinal + index, source, first, last)
                     for index, (source, first, last) in enumerate(chunk, 1)))
                ordinal += len(chunk)
                self.range_row_count += len(chunk)
        return namespace

    def ranges(self, namespace):
        cursor = self.connection.execute("select source_id,first_record,last_record from resolution_ranges where namespace=? order by ordinal", [namespace])
        try:
            yield from cursor
        finally:
            if not self.owner._closed:
                cursor.close()

    def discard_ranges(self, namespace):
        if not self.owner._closed:
            self.connection.execute("delete from resolution_ranges where namespace=?", [namespace])

    @contextmanager
    def seen(self):
        self._namespace += 1
        namespace = self._namespace
        staging = self
        class Seen:
            def admit(self, identity):
                scope, position, flow_id, digest = identity
                key = _json([scope, position, flow_id, digest.hex()]).encode()
                staging.seen_inserts += 1
                return bool(staging.connection.execute(
                    "insert or ignore into resolution_seen values (?,?)", [namespace, key]).rowcount)
        try:
            yield Seen()
        finally:
            if not self.owner._closed:
                self.connection.execute("delete from resolution_seen where namespace=?", [namespace])

    def get(self, key):
        if key in self.pending:
            return self.pending[key]
        return self.connection.execute("select entity_id,state,reason,endpoint_account,endpoint_card,card_state from resolution_endpoints where flow_id=? and role=?", key).fetchone()

    def __setitem__(self, key, value):
        from .import_staging import PLAN_CHUNK
        self.pending[key] = (*value, "", "", "missing") if len(value) == 3 else value
        self.peak_pending = max(self.peak_pending, len(self.pending))
        if len(self.pending) >= PLAN_CHUNK:
            self.flush()

    def setdefault(self, key, value):
        previous = self.get(key)
        if previous is None:
            self[key] = value
            return value
        return previous

    def flush(self):
        if self.pending:
            self.connection.executemany("insert or replace into resolution_endpoints values (?,?,?,?,?,?,?,?)",
                ((*key, *value) for key, value in self.pending.items()))
            self.pending.clear()

    def rows(self):
        self.flush()
        return _EndpointRows(self)


class _EndpointRows(list):
    """Replayable ordered JSON array with no resident list of endpoint dicts.

    JSONEncoder.iterencode's list protocol uses __iter__; the empty backing
    list is intentional. Persistence consumes this stream only after hashing
    and the audit snapshot have both finished.
    """
    def __init__(self, staging):
        super().__init__()
        self.staging = staging
        self.count = staging.connection.execute("select count(*) from resolution_endpoints").fetchone()[0]

    def __len__(self):
        return self.count

    def __iter__(self):
        cursor = self.staging.connection.execute(
            "select flow_id,role,entity_id,state,reason,endpoint_account,endpoint_card,card_state from resolution_endpoints order by flow_id,role")
        try:
            for flow_id, role, entity_id, state, reason, account, card, card_state in cursor:
                yield {"flow_id": flow_id, "role": role, "entity_id": entity_id, "state": state, "reason": reason,
                       "endpoint_account": account, "endpoint_card": card, "card_state": card_state}
        finally:
            if not self.staging.owner._closed:
                cursor.close()

    def clear(self):
        self.staging.connection.execute("delete from resolution_endpoints")
        self.count = 0


class _EvidenceReplay:
    """One complete pass of admitted values, before contextualization mutates them."""
    def __init__(self):
        from .import_staging import PLAN_CHUNK_BYTES
        self.max_record = PLAN_CHUNK_BYTES
        self.stream = None
        self.encoder = zlib.compressobj(level=1, wbits=31)  # gzip, read incrementally below
        self.digest = hashlib.sha256()
        self.count = None

    def close(self):
        self.encoder = None
        if self.stream is not None:
            self.stream.close()

    def _write(self, block):
        if not block:
            return
        try:
            if self.stream is None:
                # The optional stream must not fill (and invalidate) the shared
                # SQLite indexes. Reserve most of the space for the actual rebuild.
                from .import_staging import MAX_SPOOL_BYTES
                self.limit = min(MAX_SPOOL_BYTES, shutil.disk_usage(db.DATA_DIR).free) // 8
                self.stream = tempfile.TemporaryFile(buffering=0, prefix="funds-trace-resolution-", dir=db.DATA_DIR)
            if self.stream.tell() + len(block) > self.limit:
                self.close()
            elif self.stream.write(block) != len(block):
                raise ValueError("incomplete resolution replay write")
        except OSError as error:
            if error.errno not in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)):
                raise
            self.close()

    def append(self, scope, position, flow_id, path, family, value):
        if self.encoder is None:
            return
        encoded = (_json([scope, position, flow_id, path, family, value]) + "\n").encode()
        if len(encoded) > self.max_record:
            self.close()
            return
        self.digest.update(encoded)
        self._write(self.encoder.compress(encoded))

    def finish(self, count):
        if count and self.encoder is not None:
            self._write(self.encoder.flush())
        if self.encoder is None:
            return False
        self.encoder, self.count = None, count
        return True

    def __iter__(self):
        if self.stream is None and self.count == 0:
            return
        digest, count = hashlib.sha256(), 0
        self.stream.seek(0)
        with gzip.GzipFile(fileobj=self.stream, mode="rb") as reader:
            while encoded := reader.readline(self.max_record + 1):
                count += 1
                if count > self.count or len(encoded) > self.max_record:
                    raise ValueError("invalid resolution replay")
                digest.update(encoded)
                scope, position, flow_id, path, family, value = json.loads(encoded)
                data = json.loads(value)
                data["_member_path"], data["_family"] = path, family
                yield scope, position, flow_id, data
        if count != self.count or digest.digest() != self.digest.digest():
            raise ValueError("incomplete resolution replay")


class _CaseEvidence:
    """Re-read the same transaction snapshot without retaining decoded rows."""
    def __init__(self, case_id):
        self.case_id = case_id
        self.record_count = self.auxiliary_count = 0
        self.staging = None
        self.card_accounts = {}
        self._validated_values = None
        self._range_state = None
        self._replay = None

    @contextmanager
    def _fixed_ranges(self, staging):
        # Only _rebuild's immutable computation opts into reuse. Restoring
        # these fields also makes a retained supplier fresh after that scope.
        previous, previous_staging = self._range_state, self.staging
        loaded = {}
        self._range_state, self.staging = (staging, loaded), staging
        try:
            yield
        finally:
            self._range_state, self.staging = previous, previous_staging
            for namespace in loaded.values():
                staging.discard_ranges(namespace)

    def _ranges(self, auxiliary_only):
        if self._range_state is not None:
            staging, loaded = self._range_state
            if auxiliary_only not in loaded:
                loaded[auxiliary_only] = staging.stage_ranges(self.case_id, auxiliary_only)
            yield from staging.ranges(loaded[auxiliary_only])
        else:
            # Ordinary suppliers do not have an immutable rebuild contract.
            # Bound their range buffer too, but never retain it for a later pass.
            with _ResolutionStaging() as staging:
                namespace = staging.stage_ranges(self.case_id, auxiliary_only)
                yield from staging.ranges(namespace)

    def __iter__(self):
        return self._iterate(False)

    def auxiliary(self):
        return self._iterate(True)

    def _iterate(self, auxiliary_only):
        replay = None if auxiliary_only else self._replay
        if replay is not None:
            if replay.count is not None:
                yield from replay
                return
            # Only exhaustion can publish the snapshot. An abandoned first
            # iterator leaves later passes on the normal SQL path.
            self._replay = None
        auxiliary_filter = " and r.disposition='auxiliary'" if auxiliary_only else ""
        query = _EVIDENCE_QUERY + auxiliary_filter + " order by r.source_id,r.record_no"
        namespaces, records, auxiliary = {}, 0, 0
        with self.staging.seen() if self.staging is not None else nullcontext(set()) as seen:
            for source, first, last in self._ranges(auxiliary_only):
                with db._lock:
                    rows = db.con().execute(query, {"case_id": self.case_id, "source_id": source,
                        "first": first, "last": last, "profiles": sorted(PROFILES)}).fetchall()
                for source_id, position, details, flow_id, member_path in rows:
                    metadata = json.loads(details)
                    value = metadata.get(DETAIL_FIELD)
                    if not value:
                        continue
                    validated = self._validated_values
                    if validated is not None and type(value) is str and value in validated:
                        # Only exact, individually admitted source strings are
                        # reusable. Decode anew: contextualization mutates data.
                        data = json.loads(value)
                    else:
                        data = validate_evidence(value)
                        if validated is not None and type(value) is str:
                            # Admission limits each string to 8192 UTF-8 bytes.
                            # FIFO bounds retained originals, including when
                            # every row contains different identity evidence.
                            if len(validated) == 128:
                                del validated[next(iter(validated))]
                            validated[value] = None
                    data["_member_path"] = member_path
                    data["_family"] = metadata.get("evidence_family", "")
                    namespace_key = (data["_family"], metadata.get("family_member_sha256", member_path), source_id)
                    if namespace_key not in namespaces:
                        namespaces[namespace_key] = hashlib.sha256(_json(namespace_key).encode()).hexdigest()
                    scope = namespaces[namespace_key]
                    identity = (scope, position, flow_id, hashlib.sha256(value.encode()).digest())
                    if self.staging is not None:
                        if not seen.admit(identity):
                            continue
                    else:
                        if identity in seen:
                            continue
                        seen.add(identity)
                    if replay is not None:
                        replay.append(scope, position, flow_id, member_path, data["_family"], value)
                    records += 1
                    auxiliary += data["role"] != "transaction"
                    yield scope, position, flow_id, data
                del rows
        if not auxiliary_only:
            self.record_count, self.auxiliary_count = records, auxiliary
            if replay is not None and replay.finish(records):
                self._replay = replay


def _load(case_id):
    return _CaseEvidence(case_id)


def _compute(evidence, *, collect_endpoints=True, staging=None):
    """Replay all current declarations, so late conflicts revoke earlier links."""
    if isinstance(evidence, _CaseEvidence):
        if evidence._range_state is not None and evidence.staging is staging:
            replay = evidence._replay = _EvidenceReplay()
            try:
                return _project(evidence, collect_endpoints, staging)
            finally:
                evidence._replay = None
                replay.close()
        evidence.staging = staging
    return _project(evidence, collect_endpoints, staging)


def _card_accounts(registered, beside, accounts, one_child, against=lambda card, account, account_of: None):
    """{number: its node}, {card: its account}, {number: every account stated for it} for cards and subaccounts.

    Judged once for the case, whichever table, side or column writes the number and in whichever order the
    files came: the account register says whose card it is, and where that is silent the own rows that write
    a card beside their account do. It is that account's node where they name one account, also through
    another card of it; it stays its own where they name several, where the register holds the number as an
    account or where two numbers name each other, and where something speaks ``against`` the register (the other
    accounts written for the card, none where the holders alone do). A number that is not written whole keeps the
    reading of its own source.
    """
    nodes = {child: _entity_id("", "subaccount", child) for child in one_child}
    claims = {child: {node} for child, node in nodes.items()}
    stated = {}
    for card in registered.keys() | beside.keys():
        ledgers = registered.get(card) or beside[card]
        if card not in nodes and all(map(_whole_number, (card, *ledgers))):
            stated[card] = ledgers
    named = {card: next(iter(ledgers)) for card, ledgers in stated.items() if len(ledgers) == 1 and card not in accounts}

    def account_of(number):
        """The end of the chain; None where it runs in a circle."""
        seen = set()
        while number in named:
            if number in seen:
                return None
            seen.add(number)
            number = named[number]
        return number

    for card in [card for card in named if account_of(card) is None]:
        seen, number = [], card
        while number in named and number not in seen:
            seen.append(number)
            number = named[number]
        if number == card:
            stated[card] = stated[card] | {card}
    disputed = {card: others for card in named if card in registered
                and (others := against(card, named[card], account_of)) is not None}
    for card, others in disputed.items():
        stated[card] = stated[card] | {card, *others}
    for card in [card for card in named if len(stated[card]) > 1]:
        del named[card]
    owners = {}
    for card, ledgers in stated.items():
        ends = {account_of(account) for account in ledgers}
        if len(ends) == 1 and card not in accounts and card not in ends:
            [owners[card]] = ends
            nodes[card] = nodes.get(owners[card], owners[card])
            claims[card] = {nodes[card]}
        else:
            nodes[card] = card
            claims[card] = {card, *ledgers}
    return nodes, owners, claims


class _Disputes:
    """What the case writes against the account register's word that a card is an account's (2026-12-25).

    A row that writes the card beside another holder's account speaks against it (one card has several accounts of its
    holder under it, and a row that names nobody tells no other holder), and so does another holder: of the account, in
    the register or on its own rows, or of the card, wherever it is named. Where the account's own rows write the card
    beside it as well, a name another party gives the card is only that party's word. A bank written another way, a
    name left out, a name cut short or masked, one of the bank's own books and a ledger of the card's own say nothing
    against it. ``disputed``: {account: the cards kept apart from it}, whose payments and receipts wait for an answer
    where they meet (mirror_pairs); ``doubtful``: those kept apart by contradictory holders of the account or in the
    card's own book, so that each payment between them waits. Another holder says nothing any more once the user
    answered that a payment to the card is one with the account's own record (mirror_pairs.answered_cards).
    """

    def __init__(self, case_id, registers, registered, beside, counter, child_parent, account_of):
        self.beside, self.child_parent = beside, child_parent
        self.accounts, self.owned, self.told, self.disputed, self.doubtful, self.booked = (defaultdict(set) for _ in range(6))
        self.answered = set()
        cards = {card for card, ledgers in registered.items() if len(ledgers) == 1}
        for card in cards:
            self.accounts[card].update(filter(_whole_number, beside.get(card, set()) | counter.get(card, set())))
        wanted = cards.union(*(registered[card] for card in cards), *self.accounts.values())

        def read(number):
            return account_of(number) or account_keys.full_number(number)

        for item in registers:
            if item["role"] == "account":
                for number in {read(item["account"]), read(item["card"])} & wanted:
                    self.owned[number].add(item["name"])
        if case_id is None or not wanted:
            return
        from . import mirror_pairs
        self.answered = {(read(card), read(account)) for card, account in mirror_pairs.answered_cards(case_id)}

        def keys(numbers):
            return sorted({account_keys.spelling_key(number) or number for number in numbers})

        for row in db.q_raw(f"""select distinct counter_card card,counter_account account from flow_counter_cards where case_id=?
                and {sql_key('counter_card')} in (select unnest(?::varchar[]))""", [case_id, keys(cards)]):
            card, account = read(row["card"]), read(row["account"])
            if card in cards and card != account and _whole_number(account):
                self.accounts[card].add(account)
                wanted.add(account)
        for row in db.q_raw(f"""select number,holder,bool_or(own) own from (
                    select distinct said.number number,said.holder holder,said.own own from (
                        select unnest([{{'number':payer_account,'holder':payer_name,'own':coalesce(payer_account=self_account,false)}},
                            {{'number':payee_account,'holder':payee_name,'own':coalesce(payee_account=self_account,false)}},
                            {{'number':self_account,'holder':self_name,'own':true}}]) said
                        from flows where case_id=?) where said.number<>'' and said.holder<>'')
                where {sql_key('number')} in (select unnest(?::varchar[])) group by all""", [case_id, keys(wanted)]):
            if (number := read(row["number"])) in wanted:
                for said in (self.owned, self.booked) if row["own"] else (self.told,):
                    said[number].add(row["holder"])

    def __call__(self, card, account, account_of):
        def end(number):
            number = account_of(number) or number
            parents = self.child_parent.get(number, ())
            return account_of(next(iter(parents))) if len(parents) == 1 else number

        owned = self.owned[account] | self.owned[card]
        # Its own ledger numbered with more or fewer digits behind is the account.
        written = set(filter(_whole_number, self.beside.get(card, ())))
        beside = {other for other in written
                  if end(other) != end(account) and not (other.startswith(account) or account.startswith(other))}
        shown = len(beside) < len(written)
        others = {other for other in self.accounts[card] if end(other) != end(account)
                  and any(_two_people((one, name)) for one in owned for name in self.owned[other] or self.told[other])}
        if not shown:
            others |= beside
        told = set() if shown else self.told[card]
        doubtful = _two_people(self.owned[account]) or _two_people(self.booked[card])
        if not others and ((card, account) in self.answered or not (doubtful or _two_people(owned) or (
                any(_two_people((one, other)) for one in owned for other in told) if any(map(_person, owned)) else _two_people(told)))):
            return None
        for number in (account, *others):
            self.disputed[number].add(card)
        if doubtful:
            self.doubtful[account].add(card)
        return others


_WIDE = "".join(map(chr, (*range(0xff10, 0xff1a), *range(0xff21, 0xff3b), *range(0xff41, 0xff5b))))


def sql_key(column):
    """The letters and digits of a number as SQL reads them: account_keys.spelling_key without its refusals."""
    return f"regexp_replace(translate({column},'{_WIDE}','{unicodedata.normalize('NFKC', _WIDE)}'),'[^0-9A-Za-z]','','g')"


# What a bank writes of the way or the kind of a transaction where the other party's name goes. No holder is called so.
_DEALING = re.compile(r"(?:跨行|同行|行内|行外|本行|他行|同城|异地|本地|境内|境外|网银|网上银行|手机银行|手机|电话|柜面|柜台|自助|超级网银|银联|"
                      r"实时|普通|快捷|快速|大额|小额|批量|电子|现金|资金|银行卡|个人|对公|对私|卡卡|互联)*"
                      r"(?:转账|转帐|汇款|汇兑|划转|划款|转存|转入|转出|汇入|汇出|付款|收款|支付|消费|取款|取现|存款|存现|代发|代付|代收|代扣|"
                      r"入账|出账|交易|业务|工资|奖金|货款|还款|退款|利息|结息|手续费|报销)+")


def _person(name):
    """Whether a name cell names a holder: no placeholder, no product of the bank's, no kind of transaction and not 本人."""
    from .mirror_relations import _one_holder
    return _one_holder({name}) and not _DEALING.fullmatch(re.sub(r"\s", "", unicodedata.normalize("NFKC", name)))


def _two_people(names):
    """Whether two of these names are plainly two holders: none a short, masked or annotated writing of the other,
    a product's name, or one of the bank's own books."""
    from .account_identity import names_apart
    from .mirror_relations import _apart
    from .table_amount_sign import _may_be_one
    names = sorted(filter(_person, names))
    return any(names_apart({one}, {other}) and _apart(one, other) and not _may_be_one({"counter_name": one}, {"counter_name": other})
               for at, one in enumerate(names) for other in names[:at])


def _currency_ledgers(case, declarations, stated):
    """``account_of(number)``, the account whose ledger of one currency a number written with that currency's code
    and a digit is (account_keys.currency_ledger), else None; and {number of a record so written: its account}.

    The subaccount register says whose it is, or else the account register holds the number before the code. Where
    two numbers of one account, itself and its cards among them, keep ledgers of one currency, or two holders are
    named, each number stays an account of its own, so no two balances run into one; so does a number the records
    only name as a counterparty beside another ledger of that currency. ``stated``: ``_stated_cards`` of the case.
    """
    from .account_identity import _holder_conflict
    parents, registered, cards, names = defaultdict(set), set(), defaultdict(set), defaultdict(set)

    def key(number):
        found = account_keys.currency_ledger(number)
        return found[0] if found else account_keys.full_number(number)

    def stem(number):
        found = account_keys.currency_ledger(number)
        return found[1] if found else number

    for data in declarations:
        if data["role"] == "subaccount" and data["account"]:
            parents[key(data["account"])].add(data["parent"])
        elif data["role"] == "account":
            number, card = data["account"], data["card"]
            registered |= {key(number), key(card)} - {""}
            names[key(number or card)].add(data["name"])
            if number and card and key(number) != key(card):
                cards[key(card)].add(key(number))
    if not registered and not parents:
        return lambda number: None, {}
    for card, accounts in stated.items():
        cards.setdefault(key(card), set(map(key, accounts)))

    @lru_cache(maxsize=65536)
    def accounts_of(number):
        """The accounts a card is stated for, through other cards of theirs; another number is its own."""
        seen, reach, found = set(), [number], set()
        while reach:
            if (one := reach.pop()) not in seen:
                seen.add(one)
                reach.extend(cards[one]) if one in cards else found.add(one)
        return frozenset(found or (number,))

    @lru_cache(maxsize=65536)
    def group(number):
        """The account all of whose numbers are weighed together: the one before the code, or whose card it is."""
        number, seen = key(number), set()
        while number not in seen:
            seen.add(number)
            stems = {stem(account) for account in accounts_of(number)}
            if len(stems) == 1:
                [number] = stems
        return number

    def currency_accounts(card, currency=None):
        # Registered with the account itself, too, the card tells of no ledger but the account's.
        return {account for account in accounts_of(card) if account != card and (found := account_keys.currency_ledger(account))
                and found[1] not in accounts_of(card)
                and currency in (None, account_keys.currency_code(found[0][-4:-1]))}

    # The numbers whose ledger of a currency the case holds, and those its records name anywhere. A card stands for
    # the one number of that currency it is registered with, unless that number keeps a ledger beside it.
    ledgers, spoken, written, apart = defaultdict(set), defaultdict(set), set(), set()
    if case is not None:
        own = [(key(row["number"]), account_keys.currency_code(row["currency"]), row["names"]) for row in db.q_raw(
            """select self_account number,coalesce(currency,'') currency,list(distinct coalesce(self_name,'')) names
                from flows where case_id=? and coalesce(self_account,'')<>'' group by all""", [case.case_id])]
        printed = {number for number, _, _ in own}
        for number, currency, stated_names in own:
            names[number].update(stated_names)
            told = currency_accounts(number, currency)
            if len(told) == 1 and (len(accounts_of(number)) == 1 or printed.isdisjoint(told)):
                [number] = told
            ledgers[group(number), currency].add(number)
        carded = {card for card in cards if currency_accounts(card)}
        for row in db.q_raw("""select distinct number,currency from (
                    select unnest([payer_account,payee_account,self_account]) number,coalesce(currency,'') currency from flows where case_id=?
                    union all select unnest([own_card,own_account]),'' from flow_source_cards where case_id=?)
                where regexp_matches(number,'[A-Za-z]{3}[^A-Za-z]{1,8}$') or number in (select unnest(?::varchar[]))
                    or ? and not regexp_full_match(number,'[0-9A-Za-z]*')""",
                [case.case_id, case.case_id, sorted(carded), bool(carded)]):
            number = key(row["number"])
            if account_keys.currency_ledger(number) is not None:
                written.add(row["number"])
                named = {number}
            elif number not in carded:
                continue
            else:
                named = currency_accounts(number, account_keys.currency_code(row["currency"]))
            for number in named:
                spoken[group(number), account_keys.currency_code(number[-4:-1])].add(number)
    for place, numbers in spoken.items():
        own = ledgers.get(place, set())
        if len(own | numbers) > 1:
            apart |= (numbers | own) - (own if len(own) == 1 else set())
    for numbers in ledgers.values():
        if len(numbers) > 1:
            apart |= numbers.union(*map(currency_accounts, numbers))
    held = defaultdict(set)
    for number, stated_names in names.items():
        held[group(number)].update(stated_names)

    @lru_cache(maxsize=65536)
    def account_of(number):
        found = account_keys.currency_ledger(number)
        if found is None or found[0] in apart:
            return None
        whole, account = found
        if owners := parents.get(whole, set()) - {""}:
            if {group(parent) for parent in owners} != {group(account)}:
                return None
        elif account not in registered:
            return None
        return None if _holder_conflict(held[group(account)]) else account

    return account_of, {account_keys.spelling_key(number): account for number in written if (account := account_of(number))}


class _WholeNumbers:
    """Evidence whose account numbers written in groups are read whole (account_keys.full_number), and those of
    one currency's ledger as their account (_currency_ledgers); the records keep what they wrote."""

    def __init__(self, evidence, account_of):
        self.evidence, self.account_of = evidence, account_of

    def __iter__(self):
        for source_id, position, flow_id, data in self.evidence:
            data = self._read(data)
            if "endpoints" in data:
                read = {role: self._read(item) for role, item in data["endpoints"].items()}
                if any(read[role] is not item for role, item in data["endpoints"].items()):
                    data = {**data, "endpoints": read}
            yield source_id, position, flow_id, data

    def _read(self, item):
        whole = {key: number for key in ("account", "card", "parent")
                 if item.get(key) and (number := self.account_of(item[key]) or account_keys.full_number(item[key])) != item[key]}
        if not whole:
            return item
        if item.get("card") and self.account_of(item["card"]):
            whole["_written_card"] = item["card"]
        return {**item, "_written_account": item.get("account", ""), **whole}


def _stated_cards(case_id):
    """{card: accounts} the own rows of every table write beside each other, each whole number however it is split."""
    stated = defaultdict(set)
    for row in db.q_raw("""select distinct c.own_card card,c.own_account account from flow_source_cards c
            join flows f on f.case_id=c.case_id and f.id=c.flow_id and f.self_account=c.own_account where c.case_id=?""", [case_id]):
        card, account = (account_keys.full_number(row[key]) for key in ("card", "account"))
        if card != account:
            stated[card].add(account)
    return stated


def _project(evidence, collect_endpoints, staging):
    case = evidence if isinstance(evidence, _CaseEvidence) else None
    stated_cards = _stated_cards(case.case_id) if case is not None else {}
    evidence = contextualize(evidence)
    registers = evidence.registers
    account_of, currency_ledgers = _currency_ledgers(case, registers, stated_cards)
    evidence = _WholeNumbers(evidence, account_of)
    typed_cards, beside, counter_cards = defaultdict(set), defaultdict(set), defaultdict(set)
    for card, ledgers in stated_cards.items():
        card, ledgers = account_of(card) or card, {account_of(number) or number for number in ledgers}
        beside[card] |= ledgers - {card}
    beside = {card: ledgers for card, ledgers in beside.items() if ledgers}
    card_targets, scoped_card_targets, parent_claims = defaultdict(set), defaultdict(set), []
    declarations, doubted = [], defaultdict(set)
    explicit_accounts, stated_accounts, source_conflicts = set(), set(), 0
    has_scoped_card = False
    for source_id, position, flow_id, data in evidence:
        source_conflicts += bool(data.get("_source_scope_conflict"))
        if data["role"] == "account":
            declarations.append((source_id, data))
        elif data["role"] == MENTION:
            doubted[data["card"]].add(data["account"])
        elif data["role"] == "subaccount":
            parent_claims.append((source_id, data))
        elif data["role"] == "transaction":
            for side, item in data["endpoints"].items():
                if side in ("self", data["own_side"]):
                    if item["account"] and item["card"] and item["account"] != item["card"]:
                        typed_cards[item["card"]].add(item["account"])
                elif item["card"] and _whole_number(item["account"]) and item["account"] != item["card"]:
                    counter_cards[item["card"]].add(item["account"])
                if item["account"] and item["identifier_type"] == "account":
                    stated_accounts.add(item["account"])
                if item["bank"] and item["account"] and item["identifier_type"] == "account":
                    explicit_accounts.add((item["bank"], item["account"]))
                elif not item["account"] and item["card"] and flow_id is not None and data.get("_source_scope"):
                    has_scoped_card = True
    for scope, item in declarations:
        possible = {item["bank"]} if item["bank"] else {"unscoped:" + scope}
        if item["account"] and item["card"] and len(possible) == 1 and not item.get("_source_scope_conflict"):
            bank = next(iter(possible))
            card_targets[bank, item["card"]].add(item["account"])
            context = _scoped_relation_context(item, bank)
            if context is not None:
                scoped_card_targets[context, item["card"]].add(item["account"])
    card_ledgers = defaultdict(set)
    for (_, card), ledgers in card_targets.items():
        card_ledgers[card].update(ledgers)
    for card in card_ledgers.keys() & doubted.keys():
        # A list that names one more account of the card, however incompletely: the card is no single one's.
        card_ledgers[card].update(doubted[card] - {card})
    for card in card_ledgers.keys() - {item["card"] for _, item in declarations if item["scope_eligible"] != LISTED}:
        # Nor is a card the rows of several accounts print beside their own that of the one a list gives it to.
        if len(prints := beside.get(card, set()) | typed_cards.get(card, set())) > 1:
            card_ledgers[card].update(prints - {card})
    # A subaccount table may write the main account by its card. Where the register gives that card to one account
    # and holds no account of its number, the account is meant; the card names no main account of the account itself.
    # A list that writes the card again as the account says of neither what it is.
    declared = {item["account"] for _, item in declarations if item["scope_eligible"] != LISTED or item["account"] != item["card"]}
    main_cards = {card: next(iter(ledgers)) for card, ledgers in card_ledgers.items()
                  if len(ledgers) == 1 and card not in declared and all(map(_whole_number, (card, *ledgers)))}
    parents, subaccounts, parent_accounts, incomplete_parents = defaultdict(set), set(), set(), set()
    numbered_parents = set()
    for scope, item in parent_claims:
        if account_of(item.get("_written_account", "")):
            item = {**item, "account": ""}  # one currency's ledger of the account, no subaccount
        if item["parent"] in main_cards:
            main, child = main_cards[item["parent"]], item["account"]
            # The card written as its own subaccount names none.
            item = {**item, "parent": main if main != child else "", "account": child if child != item["parent"] else ""}
        elif item["parent"]:
            numbered_parents.add((item["bank"] or "unscoped:" + scope, item["parent"]))
        possible = {item["bank"]} if item["bank"] else {"unscoped:" + scope}
        if len(possible) == 1:
            bank = next(iter(possible))
            if item["account"]:
                subaccounts.add((bank, item["account"]))
            if item["parent"]:
                parent_accounts.add((bank, item["parent"]))
                if item["account"]:
                    parents[bank, item["account"]].add(item["parent"])
                else:
                    incomplete_parents.add((bank, item["parent"]))
    typed_accounts = {(item["bank"] or "unscoped:" + scope, item["account"]) for scope, item in declarations if item["account"] and item["account"] != item["card"]}
    typed_accounts.update(subaccounts)
    typed_accounts.update(parent_accounts)
    typed_accounts.update(explicit_accounts)
    child_parents = { (bank, parent) for (bank, child), values in parents.items() for parent in values }
    # The complete relation set is fixed for this replay. Keep every direct
    # edge, including conflicting parents; do not infer a transitive closure.
    children_by_parent = defaultdict(set)
    for (bank, child), values in parents.items():
        for parent in values:
            children_by_parent[bank, parent].add(child)
    # The bank texts of a node in the registers and its own ledger, and those other ledgers write beside it.
    # ``listed_banks``: what a list that stands for itself prints. It may write the branch, so it settles no bank text
    # that is stated otherwise, and parts two numbers only where it names two banks for certain (account_identity).
    entities, banks, other_banks, listed_banks = {}, defaultdict(set), defaultdict(set), defaultdict(set)
    # A declared subaccount is one, too, whatever bank text stands beside it, where its declarations
    # agree on its parent.
    child_parent = defaultdict(set)
    for bank, child in subaccounts:
        child_parent[child].update(parents.get((bank, child), ()))
    one_child = {child for child, owners in child_parent.items() if len(owners) <= 1 and _whole_number(child)}
    parent_numbers = {parent for _, parent in child_parents}
    account_numbers = (stated_accounts | {number for _, number in typed_accounts}) - child_parent.keys() - parent_numbers

    registered = {card: ledgers for card, ledgers in card_ledgers.items() if ledgers != {card}}
    # A number not written whole is read as a card only among the tables without typed evidence.
    typed_keys = {(account_keys.full_number(card), account_keys.full_number(account))
                  for card, ledgers in typed_cards.items() for account in ledgers}
    short = {card: accounts for card, ledgers in beside.items()
             if (accounts := {account for account in ledgers if (card, account) not in typed_keys})}
    beside = {card: beside.get(card, set()) | typed_cards.get(card, set()) for card in beside.keys() | typed_cards.keys()}
    disputes = _Disputes(case.case_id if case is not None else None, registers, registered, beside, counter_cards, child_parent, account_of)
    nodes, owners, claims = _card_accounts(
        registered, beside, declared | child_parent.keys()
        | parent_numbers | {parent for _, parent in parent_accounts}, one_child, disputes)
    if case is not None:
        case.card_accounts = short | claims | {
            number: {nodes.get(account, account)} for number, account in currency_ledgers.items()}

    @lru_cache(maxsize=128)
    def given(card):
        """The other accounts the registers of the case give a card, and those with their subaccounts."""
        ledgers = card_ledgers[card] - {card}
        return ledgers, ledgers | {child for (_, parent), children in children_by_parent.items() if parent in ledgers for child in children}

    # A ledger recurs as both self and one side of many observations. Cache
    # only within this replay: the mutable targets belong to these declarations.
    @lru_cache(maxsize=128)
    def entity(bank, kind, number, others=False, listed=False):
        if not number:
            raise ValueError("empty typed entity identifier")
        # One number is one account, whichever file, column or bank text states it
        # (maintainer rule, 2026-12-03): the number itself is the node, as it is for
        # a record without typed evidence. Only a declared subaccount, a number not
        # written whole and a contradicted record keep an identity of their own.
        if number in one_child and not bank.startswith("uncertain:"):
            kind = "subaccount"
        numbered = kind != "subaccount" and not bank.startswith("uncertain:") and _whole_number(number)
        child = kind == "subaccount" and number in one_child
        key = number if numbered else _entity_id("" if child else bank, kind, number)
        stated = "" if bank.startswith("unscoped:") else bank
        target = entities.setdefault(key, {"entity_id": key, "kind": kind, "account_number": number,
                   "display_account": number, "bank": stated, "cards": set(), "reliable_cards": set(), "parent_entity_id": None,
                   "names": set(), "status": None})
        if kind in ("account", "subaccount"):
            declared = "resolved" if stated else "unscoped"
            target["status"] = min(target["status"] or declared, declared, key=_STATE_RANK.__getitem__)
        if stated and (numbered or child):
            (listed_banks if listed else other_banks if others else banks)[key].add(stated)
        if numbered:
            if _KIND_RANK[kind] < _KIND_RANK[target["kind"]]:
                target["kind"] = kind
        return target

    for scope, item in declarations:
        possible = {item["bank"]} if item["bank"] else {"unscoped:" + scope}
        bank = next(iter(possible)) if len(possible) == 1 else "unscoped:" + scope
        if item["account"]:
            target = entity(bank, "subaccount" if (bank, item["account"]) in subaccounts else "account", item["account"],
                            listed=item["scope_eligible"] == LISTED)
            if item["card"]:
                target["cards"].add(item["card"])
                if (not bank.startswith("unscoped:") and not item.get("_source_scope_conflict")
                        and card_targets.get((bank, item["card"])) == {item["account"]}
                        and nodes.get(item["card"]) != item["card"]):
                    target["reliable_cards"].add(item["card"])
                if item.get("_source_scope_conflict"):
                    target["status"] = "conflict"
            if item["name"]:
                target["names"].add(item["name"])
    for bank, parent in incomplete_parents:
        entity(bank, "account", parent, (bank, parent) not in numbered_parents)
    for bank, child in subaccounts:
        entity(bank, "subaccount", child)
    for (bank, child), targets in parents.items():
        target = entity(bank, "subaccount", child)
        if len(targets) == 1:
            [number] = targets
            parent = entity(bank, "account", number, (bank, number) not in numbered_parents)
            target["parent_entity_id"] = parent["entity_id"]
        else:
            target["status"] = "conflict"
    projections, conflicts, unresolved = (staging if staging is not None else {}), source_conflicts, 0
    endpoint_count = 0
    # Read proven scoped role bindings before weaker duplicate observations.
    # Otherwise weak-card + explicit-account may create an irreversible source
    # conflict before their retained scoped declaration arrives. Only a missing
    # account and a unique, equal card target can ever take that priority.
    can_bind_equal = has_scoped_card and any(targets == {card} for (_, card), targets in scoped_card_targets.items())
    for scoped_first in ((True, False) if collect_endpoints and can_bind_equal else (False,)):
        for source_id, position, flow_id, data in evidence:
            if flow_id is None or data["role"] != "transaction":
                continue
            for role, item in data["endpoints"].items():
                role = _ENDPOINT_ROLES.get(role, role)
                number, card, bank = item["account"], item["card"], item["bank"]
                if data.get("own_side") and role not in (data["own_side"], "self") and _names_own(data, item):
                    # The own number written as the counterparty's names none (F80), never a loop.
                    number = card = ""
                if not number and not card:
                    if scoped_first:
                        continue
                    if role != "self":
                        if collect_endpoints:
                            projections.setdefault((flow_id, role), ("", "identifier_unresolved", "source_identifier_not_resolved", "", "", "missing"))
                        else:
                            endpoint_count += 1
                            unresolved += 1
                    continue
                if not bank:
                    bank = "unscoped:" + source_id
                mixed = item["identifier_type"] == "account_or_card"
                ambiguity = False
                # The bank a payer writes beside another's number is that record's word, not the account's own.
                others = role not in ("self", data["own_side"])
                reason = item.get("_projection_reason") or ("explicit_account" if number else "card_only")
                carrier = number if card in ("", number) else "" if number else card
                if carrier in owners or number in owners:
                    # Whatever column writes it, the card is its account's node.
                    number, card = owners[carrier or number], carrier or card
                    reason = "typed_identifier_relation" if mixed else "account_card_declaration"
                elif mixed and carrier in nodes and carrier not in one_child:
                    # Several accounts claim it, or it is one itself: it is its own node.
                    if (bank, carrier) in typed_accounts or carrier in account_numbers:
                        number, card, reason = carrier, "", "typed_identifier_relation"
                    else:
                        number, card, reason = "", carrier, "card_ledger_undetermined"
                elif mixed:
                    carrier = number or card
                    direct = {carrier} if (bank, carrier) in typed_accounts else set()
                    linked = card_targets.get((bank, carrier), set())
                    if not linked and carrier in account_numbers and card_ledgers.get(carrier, {carrier}) == {carrier}:
                        direct = {carrier}
                    candidates = direct | linked
                    if len(candidates) == 1 and (bank, next(iter(candidates))) not in child_parents and (not linked or next(iter(candidates)) != carrier):
                        number, card, reason = next(iter(candidates)), carrier if linked else "", "typed_identifier_relation"
                    elif not direct and linked:
                        number, card, reason = "", carrier, "card_ledger_undetermined"
                    else:
                        number, card, reason, ambiguity = carrier, "", "mixed_identifier_undetermined", True
                scoped_equal = False
                if not number:
                    targets = card_targets.get((bank, card), set())
                    context = _scoped_relation_context(data, bank) if can_bind_equal else None
                    scoped_targets = scoped_card_targets.get((context, card), set()) if context is not None else set()
                    # Text equality has no identity authority. Only a native,
                    # manifest-bound typed declaration in this exact source scope
                    # can supply the missing account when its two fields coincide.
                    # An explicitly declared account can also be a parent. This
                    # establishes that account only, never one of its child ledgers.
                    if not item["account"] and item["card"] and scoped_targets == {card}:
                        number, reason, scoped_equal = card, _SCOPED_EQUAL_REASON, True
                    elif card not in nodes and len(targets) == 1 and next(iter(targets)) != card and (bank, next(iter(targets))) not in child_parents:
                        number, reason = next(iter(targets)), "account_card_declaration"
                if collect_endpoints and (reason == _SCOPED_EQUAL_REASON) != scoped_first:
                    continue
                kind = "identifier" if ambiguity else "subaccount" if (bank, number) in subaccounts else "account" if number else "card"
                target = entity(bank, kind, number or card, others)
                if card:
                    target["cards"].add(card)
                if item["name"]:
                    target["names"].add(item["name"])
                # Contradictory explicit C/A must not rewrite A to a declared parent.
                # The allowed parent->child edge explains only an already supplied A.
                targets = scoped_targets if scoped_equal else card_targets.get((bank, card), set()) if card else set()
                allowed = set(targets)
                for parent in targets:
                    allowed.update(children_by_parent.get((bank, parent), ()))
                # A register that writes the card in its account column too states no account: it speaks for none and
                # against none. Then what other registers of the case give the card counts, whatever bank stands beside
                # it, and two accounts that rows write beside the card still contradict each other.
                stated = targets - {card}
                if targets and not stated:
                    stated, theirs = given(card)
                    allowed |= theirs
                    stated = stated or len(beside.get(card, set()) | counter_cards.get(card, set())) > 1
                conflict = bool(number and stated and number not in allowed) or mixed and ambiguity and bool(card_targets.get((bank, number), set()))
                state = "conflict" if conflict else "unscoped" if bank.startswith("unscoped:") else "identifier_undetermined" if kind == "identifier" else "card_only" if kind == "card" else "resolved"
                target["status"] = min(target["status"] or state, state, key=_STATE_RANK.__getitem__)
                if not collect_endpoints:
                    endpoint_count += 1
                    conflicts += state == "conflict"
                    unresolved += state != "resolved"
                    continue
                card_state = ("missing" if not card else "conflict" if conflict or len(targets) > 1 or data.get("_source_scope_conflict")
                              else "confirmed" if state == "resolved" else "unresolved")
                written = item.get("_written_account", item["account"])
                card = item.get("_written_card", card) if card == item["card"] else card
                observed = (written, card, card_state)
                key = (flow_id, role)
                existing = projections.get(key)
                if existing is None or not existing[0]:  # a source that writes none does not speak against this one
                    projections[key] = (target["entity_id"], state, reason, *observed)
                elif existing[0] != target["entity_id"]:
                    previous = entities.get(existing[0], {})
                    # A duplicate source without an account declaration is absence
                    # of support, not contrary evidence. Supersede only a typed
                    # card-only endpoint for this identical observation and role,
                    # with the same explicit institution and card. Unknown banks,
                    # conflicting cards and other account claims stay unresolved.
                    if (_same_scoped_card_observation(existing, previous, observed, target)
                            and state == "resolved" and reason == _SCOPED_EQUAL_REASON):
                        projections[key] = (target["entity_id"], state, reason, *observed)
                    elif (_same_scoped_card_observation((target["entity_id"], state, reason, *observed), target,
                                                        existing[3:], previous)
                            and existing[1] == "resolved" and existing[2] == _SCOPED_EQUAL_REASON):
                        pass
                    else:
                        uncertain = entity("uncertain:" + str(flow_id) + ":" + role, "identifier", item["account"] or item["card"])
                        uncertain["status"] = "conflict"
                        projections[key] = (uncertain["entity_id"], "conflict", "conflicting_source_context", "", "", "conflict")
                else:
                    old_account, old_card, old_card_state = existing[3:]
                    account = min(value for value in (old_account, written) if value) if old_account or written else ""
                    cards_disagree = bool(old_card and card and old_card != card)
                    unresolved_disagreement = old_card_state == "conflict" and not old_card or card_state == "conflict" and not card
                    merged_card = "" if cards_disagree or unresolved_disagreement else old_card or card
                    merged_card_state = ("conflict" if cards_disagree or "conflict" in (old_card_state, card_state)
                                         else "confirmed" if "confirmed" in (old_card_state, card_state)
                                         else "unresolved" if merged_card else "missing")
                    merged_state = min(state, existing[1], key=_STATE_RANK.__getitem__)
                    merged_reason = _SCOPED_EQUAL_REASON if _SCOPED_EQUAL_REASON in (reason, existing[2]) else min(reason, existing[2])
                    projections[key] = (existing[0], merged_state, merged_reason, account, merged_card, merged_card_state)
    endpoints = _materialize_endpoints(projections) if collect_endpoints else endpoint_count
    del projections
    if collect_endpoints:
        for projection in endpoints:
            conflicts += projection["state"] == "conflict"
            unresolved += projection["state"] != "resolved"
            if projection["card_state"] == "confirmed" and projection["entity_id"] in entities:
                entities[projection["entity_id"]]["reliable_cards"].add(projection["endpoint_card"])
        projection = None  # Do not retain the final streamed endpoint during later passes.
    for key in banks.keys() | other_banks.keys() | listed_banks.keys():
        # Bank texts that differ are kept with their records, never chosen between; what another ledger writes
        # beside the number does not take away the one the account's own register or ledger states.
        stated = banks[key] or other_banks[key] or listed_banks[key]
        entities[key]["bank"] = next(iter(stated)) if len(stated) == 1 else ""
        if len(every := banks[key] | other_banks[key] | listed_banks[key]) > 1:
            entities[key]["banks"] = sorted(every)
        if listed_banks[key] and not (banks[key] or other_banks[key]):
            entities[key]["bank_listed"] = sorted(listed_banks[key])
    for target in entities.values():
        target["cards"] = sorted(target["cards"])
        number = target["account_number"]
        held = [card for card in target["cards"] if card != number and (
            owners.get(card) == number if card in nodes else number in card_ledgers.get(card, ()))]
        if held:
            target["held_cards"] = held
        if target["entity_id"] == number and number in disputes.disputed:
            target["disputed_cards"] = sorted(disputes.disputed[number])
        if target["entity_id"] == number and number in disputes.doubtful:
            target["doubtful_cards"] = sorted(disputes.doubtful[number])
            target["doubtful_holders"] = {card: sorted(filter(_person, next(filter(_two_people, (
                disputes.owned[number], disputes.booked[card]))))) for card in target["doubtful_cards"]}
        target["reliable_cards"] = sorted(target["reliable_cards"])
        target["names"] = sorted(target["names"])
        # Use the typed ledger number. Source associations do not establish
        # which card is current; a sorted card list is not a temporal history.
        target["name_conflict"] = len(target["names"]) > 1
        if target["name_conflict"] and target["status"] == "resolved":
            target["status"] = "name_conflict"
    return sorted(entities.values(), key=lambda item: item["entity_id"]), endpoints, conflicts, unresolved


def _names_own(data, item):
    """Whether the counterparty's number, its account before its card, is the record's own account or card."""
    own = data["endpoints"].get("self") or {}

    def written(end, field="account"):
        return account_keys.spelling_key(end.get("_written_" + field, end.get(field)))

    # Another currency's ledger of the account is no name for this one: money moved to it stays inside the account.
    keys = {written(own), written(own, "card")} - {None}
    return (written(item) or written(item, "card")) in keys


def _same_scoped_card_observation(weak, weak_entity, strong_observed, strong_entity):
    return (weak[1] == "card_only" and weak[3] == "" and weak[5] == "unresolved"
            and weak_entity.get("kind") == "card" and strong_entity.get("kind") in {"account", "subaccount"}
            and bool(weak_entity.get("bank")) and weak_entity["bank"] == strong_entity.get("bank")
            and bool(weak[4]) and weak[4] == strong_observed[1] == weak_entity.get("account_number") == strong_entity.get("account_number")
            and strong_observed[2] == "confirmed")


def _materialize_endpoints(projections):
    if isinstance(projections, _ResolutionStaging):
        return projections.rows()
    # Replay keeps a compact tuple per (flow, role), not millions of repeated
    # dictionaries and JSON-decoded role strings. Expand after the replay's
    # deduplication set is released, consuming keys and values as we go.
    keys, endpoints = sorted(projections), []
    for index, key in enumerate(keys):
        entity_id, state, reason, account, card, card_state = projections.pop(key)
        flow_id, role = key
        keys[index] = None
        endpoints.append({"flow_id": flow_id, "role": role, "entity_id": entity_id,
                          "state": state, "reason": reason, "endpoint_account": account, "endpoint_card": card, "card_state": card_state})
    projections.clear()
    return endpoints


def rebuild(case_id):
    """Called inside the importing/deleting transaction; no partial revision."""
    from . import case_derivation
    case_derivation.require(case_id)
    evidence = _load(case_id)
    if (isinstance(evidence, _CaseEvidence) or not evidence) and not db.q_raw(f"select 1 from import_sources where case_id=? and parser_version in ({_PROFILE_SQL}) limit 1", [case_id, *sorted(PROFILES)]):
        return None
    with _ResolutionStaging() as staging:
        if isinstance(evidence, _CaseEvidence):
            evidence._validated_values = {}
        try:
            return _rebuild(case_id, evidence, staging)
        finally:
            if isinstance(evidence, _CaseEvidence):
                evidence._validated_values.clear()
                evidence._validated_values = None


def _rebuild(case_id, evidence, staging):
    with evidence._fixed_ranges(staging) if isinstance(evidence, _CaseEvidence) else nullcontext():
        entities, endpoints, conflicts, unresolved = _compute(evidence, staging=staging)
    summary = {"policy": POLICY, "entities": len(entities),
               "resolved_endpoints": len(endpoints) - unresolved, "unresolved_endpoints": unresolved,
               "conflicts": conflicts,
               "auxiliary_records": evidence.auxiliary_count if isinstance(evidence, _CaseEvidence) else sum(data["role"] != "transaction" for *_, data in evidence),
               "evidence_records": evidence.record_count if isinstance(evidence, _CaseEvidence) else len(evidence),
               "note": "仅使用明确类型的来源声明；未提供机构、仅卡及矛盾关系保留局部缺口，不按姓名或余额合并。"}
    claims = evidence.card_accounts if isinstance(evidence, _CaseEvidence) else {}
    # Raw evidence has served all decisions and summary counts. Retaining the
    # decoded journal during hashing and persistence duplicates the entire case.
    del evidence
    subject_aliases = _subject_aliases(entities)
    # A revision identifies the entire immutable response, including evidence
    # counts that can change without changing the resolved entity projection.
    revision = _hash_json([summary, entities, endpoints])
    summary["revision"] = revision
    # The caller holds the case-write transaction/lock. Reuse an immutable
    # revision already present; a new one needs no wide ON CONFLICT pipeline.
    retained = db.q_raw("select 1 from resolution_revisions where case_id=? and revision=?", [case_id, revision])
    audit = nullcontext(None) if retained else _decision_snapshot({"entities": entities, "endpoints": endpoints})
    with audit as snapshot:
        db.x("delete from resolved_endpoints where case_id=?", [case_id])
        db.x("delete from resolution_entities where case_id=?", [case_id])
        db.x("delete from resolution_subject_aliases where case_id=?", [case_id])
        db.x("delete from card_accounts where case_id=?", [case_id])
        if claims:
            _insert_projection("card_accounts", ["case_id", "card", "account"],
                               [[case_id, card, account] for card in sorted(claims) for account in sorted(claims[card])])
        if entities:
            _insert_projection("resolution_entities", ["case_id", "entity_id", "kind", "account_number", "display_account", "bank", "details_json"],
                               ([case_id, item["entity_id"], item["kind"], item["account_number"], item["display_account"], item["bank"], _json(item)] for item in _consume_projection(entities)))
        if endpoints:
            _insert_projection("resolved_endpoints", ["case_id", "flow_id", "role", "entity_id", "state", "reason", "endpoint_account", "endpoint_card", "card_state"],
                               ([case_id, item["flow_id"], item["role"], item["entity_id"], item["state"], item["reason"], item["endpoint_account"], item["endpoint_card"], item["card_state"]] for item in _consume_projection(endpoints)))
        if subject_aliases:
            _insert_projection("resolution_subject_aliases", ["case_id", "raw_account", "account"],
                               ([case_id, alias, account] for alias, account in _consume_projection(subject_aliases)))
        # Release the Python projection before the engine loads its immutable
        # audit snapshot. The VARCHAR itself still scales with the case size.
        del entities, endpoints, subject_aliases
        if snapshot is not None:
            inserted = db.q_raw("""insert into resolution_revisions(case_id,revision,summary_json,decisions_json)
                select $case_id,$revision,$summary,
                    case when filename=$filename and size=$size and sha256(content)=$sha256
                         then content else error('Resolution snapshot integrity check failed') end
                from read_text($source) returning revision""",
                {"case_id": case_id, "revision": revision, "summary": _json(summary), **snapshot})
            if inserted != [{"revision": revision}]:
                raise ValueError("Resolution snapshot was not persisted")
    db.x("insert into resolution_state(case_id,revision) values (?,?) on conflict(case_id) do update set revision=excluded.revision", [case_id, revision])
    db.x("insert into resolution_projection_versions values (?,?) on conflict(case_id) do update set card_version=excluded.card_version",
         [case_id, CARD_PROJECTION])
    return summary


def _json_chunks(value):
    """The existing canonical UTF-8 JSON protocol, without a whole-case str."""
    pieces, characters = [], 0
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    for piece in encoder.iterencode(value):
        pieces.append(piece)
        characters += len(piece)
        if characters >= 65536:
            yield "".join(pieces).encode("utf-8")
            pieces.clear()
            characters = 0
    if pieces:
        yield "".join(pieces).encode("utf-8")


def _hash_json(value):
    digest = hashlib.sha256()
    for chunk in _json_chunks(value):
        digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def _decision_snapshot(value):
    # A closed named file can be reopened on Windows. The private directory is
    # owned only by this operation; failures clean it before the caller commits.
    with tempfile.TemporaryDirectory(prefix="fundstrace-resolution-", dir=db.DATA_DIR) as directory:
        with tempfile.NamedTemporaryFile(mode="wb", prefix="decisions-", suffix=".json",
                                         dir=directory, delete=False) as output:
            size, digest = 0, hashlib.sha256()
            for chunk in _json_chunks(value):
                if output.write(chunk) != len(chunk):
                    raise OSError("Incomplete resolution snapshot write")
                size += len(chunk)
                digest.update(chunk)
            filename = Path(output.name).as_posix()
        del value
        yield {"filename": filename, "source": glob.escape(filename),
               "size": size, "sha256": digest.hexdigest()}


def _consume_projection(values):
    # The immutable audit and revision are already complete. Release each
    # Python row as its database batch is formed, instead of retaining the
    # entire object graph while the native projection grows.
    if isinstance(values, _EndpointRows):
        yield from values
        values.clear()
        return
    for index, value in enumerate(values):
        values[index] = None
        yield value
    values.clear()


def _insert_projection(table, columns, values):
    """Bound parameter construction while keeping the caller's transaction."""
    from pandas import DataFrame
    values = iter(values)
    while True:
        batch = list(islice(values, WRITE_CHUNK))
        if not batch:
            return
        db.insert_dataframe(table, DataFrame(batch, columns=columns), columns)
        del batch


# The kinds of column a number stood in when its key still told them apart.
_FORMER_KINDS = ("account", "subaccount", "card", "identifier")


def _subject_aliases(entities):
    """Current typed references only; no historical merge path is authority.

    Card keys carry their original bank/type/number. A card with multiple ledger
    targets, a current card-only node or an identity conflict cannot transfer a
    user declaration to a ledger. Raw declarations remain stored on their key.
    A node that is its number answers for every former key of that number: they
    differed only by the bank text and the kind of column it stood in. So does
    the account that a card is judged to be of (``_card_accounts``), for the card.
    """
    candidates = defaultdict(set)
    for item in entities:
        candidates[item["entity_id"]].add(item["entity_id"])
    for item in entities:
        settled = item["kind"] in {"account", "subaccount"} and item["status"] in {"resolved", "name_conflict"}
        numbered = item["entity_id"] == item["account_number"]
        own_kinds = _FORMER_KINDS if numbered else _FORMER_KINDS[:2] if settled else ()
        for bank in item.get("banks") or [item["bank"]] * bool(item["bank"]):
            for kind in own_kinds:
                candidates[_entity_id(bank, kind, item["account_number"])].add(item["entity_id"])
            for card in item.get("held_cards", ()) if settled else ():
                for kind in _FORMER_KINDS if _whole_number(card) else ("card", "identifier"):
                    candidates[_entity_id(bank, kind, card)].add(item["entity_id"])
        for card in item.get("held_cards", ()):
            if _whole_number(card):
                candidates[card].add(item["entity_id"])
    return sorted((alias, next(iter(targets))) for alias, targets in candidates.items() if len(targets) == 1)


# Early development builds (never released) split one account number into an
# entity per bank written beside it, or marked a number whose banks they could
# not tell apart. Only they wrote these endpoint reasons and entity statuses,
# and they kept the card projection version main still writes, so these rows
# themselves name the cases to rebuild.
_FORMER_INSTITUTION_REASON = "conflicting_stated_institution"
_FORMER_INSTITUTION_STATUSES = ("institution_separated", "institution_pending")


# The user's marks on a node, each with the order in which one is kept where several meet.
_MARK_TABLES = {"main_accounts": "source='manual' desc,marked_at desc", "account_ids": "updated_at desc",
                "account_photos": "updated_at desc", "focus_nodes": "scale desc"}


def _marked_nodes(case_id):
    """{node: (its number, whether it is an account, its endpoints)} of the typed nodes the user marked."""
    marked = [row["account"] for row in db.q_raw(" union ".join(
        f"select account from {table} where case_id=$case_id and starts_with(account,'fte_')" for table in _MARK_TABLES),
        {"case_id": case_id})]
    if not marked:
        return {}
    return {row["entity_id"]: (row["account_number"], row["kind"] == "account", row["ends"] or []) for row in db.q_raw(
        """select n.entity_id,n.account_number,n.kind,list({'flow_id':e.flow_id,'role':e.role}) filter(where e.flow_id is not null) ends
           from resolution_entities n left join resolved_endpoints e on e.case_id=n.case_id and e.entity_id=n.entity_id
           where n.case_id=? and n.entity_id in (select unnest(?::varchar[])) group by all""", [case_id, marked])}


def _carry_marks(case_id, marks):
    """Move the user's marks to the node that now holds every endpoint of the marked one.

    A mark whose records no longer share one node stays under its former key.
    An endpoint that now names nobody (the own number as the counterparty's)
    says nothing about the node.
    """
    moves, same_number = {}, set()
    for node, (number, account, ends) in marks.items():
        found = db.q_raw("""select distinct e.entity_id,n.account_number from resolved_endpoints e
            join resolution_entities n on n.case_id=e.case_id and n.entity_id=e.entity_id
            join (select unnest(?::bigint[]) flow_id,unnest(?::varchar[]) role) o on o.flow_id=e.flow_id and o.role=e.role
            where e.case_id=? and e.entity_id<>''""", [[end["flow_id"] for end in ends], [end["role"] for end in ends], case_id])
        found = found or db.q_raw("select entity_id,account_number from resolution_entities where case_id=? and entity_id=?",
                                  [case_id, number if account else node])
        if len(found) == 1:
            moves[node] = found[0]["entity_id"]
            if found[0]["account_number"] == number:
                same_number.add(node)
    _move_marks(case_id, moves, same_number)


def follow_node_aliases(case_id):
    """Move the marks of a restored case from its former keys to the nodes they now name.

    A mark on a card that an account holds is read through the alias and stays
    where it was set; only its enlargement, which no view follows, moves.
    """
    marks = " union ".join(f"select account from {table} where case_id=$case_id" for table in _MARK_TABLES)
    moves, same_number = {}, set()
    for row in db.q_raw(f"""select a.raw_account,e.entity_id,e.account_number,e.bank,e.details_json from resolution_subject_aliases a
            join resolution_entities e on e.case_id=a.case_id and e.entity_id=a.account
            where a.case_id=$case_id and a.raw_account<>a.account and a.raw_account in ({marks})""", {"case_id": case_id}):
        moves[row["raw_account"]] = row["entity_id"]
        if any(row["raw_account"] == _entity_id(bank, kind, row["account_number"])
               for bank in json.loads(row["details_json"]).get("banks") or [row["bank"]] for kind in _FORMER_KINDS):
            same_number.add(row["raw_account"])
    _move_marks(case_id, moves, set(), ("focus_nodes",))
    _move_marks(case_id, {node: now for node, now in moves.items() if node in same_number}, same_number)


def _move_marks(case_id, moves, same_number, tables=tuple(_MARK_TABLES)):
    """Give each new node the marks of its former ones ({former: new}).

    Main-account and enlargement marks that meet say one thing: the user's own
    mark is kept before an automatic one, with whichever name was given. Two
    identity documents or photos set for one number are one account set twice:
    the later one stands, as it does when the user sets it again. One set for
    a card that the account now holds is another statement and stays on its
    key (effective_account_ids shows neither where they differ).
    """
    former = defaultdict(list)
    for node, now in sorted(moves.items()):
        if node != now:
            former[now].append(node)
    for now, nodes in former.items():
        for table in tables:
            rows = db.q_raw(f"select * from {table} where case_id=? and account in (select unnest(?::varchar[])) order by {_MARK_TABLES[table]},account",
                            [case_id, [now, *nodes]])
            if not rows or rows == [row for row in rows if row["account"] == now]:
                continue
            kept, held = rows[0], next((row for row in rows if row["account"] == now), None)
            if table in ("main_accounts", "focus_nodes"):
                fields = {key: value for key, value in kept.items() if key not in ("case_id", "account")}
                if table == "main_accounts":
                    fields["name"] = next((row["name"] for row in rows if row["name"]), kept["name"])
                db.x(f"update {table} set account=?,{','.join(key + '=?' for key in fields)} where case_id=? and account=?",
                     [now, *fields.values(), case_id, (held or kept)["account"]])
                gone = [row["account"] for row in rows if row["account"] != now]
            else:
                one = [row for row in rows if row["account"] == now or row["account"] in same_number]
                kept = one[0] if one else kept
                if kept["account"] != now:
                    # The later one of the same number replaces the one on the node.
                    db.x(f"delete from {table} where case_id=? and account=?", [case_id, now])
                    db.x(f"update {table} set account=? where case_id=? and account=?", [now, case_id, kept["account"]])
                same = [key for key in kept if key not in ("case_id", "account", "updated_at")]
                gone = [row["account"] for row in rows if row["account"] != now
                        and (row["account"] in same_number or all(row[key] == kept[key] for key in same))]
            db.x(f"delete from {table} where case_id=? and account in (select unnest(?::varchar[]))", [case_id, gone])


def _former_institutions(case_id=None):
    """The cases (or this one) that still hold rows of the former bank split."""
    return {row["case_id"] for row in db.q_raw("""select case_id from resolved_endpoints where reason=? and (?::integer is null or case_id=?)
        union select case_id from resolution_entities where json_extract_string(details_json,'$.status') in (?,?)
          and (?::integer is null or case_id=?)""",
        [_FORMER_INSTITUTION_REASON, case_id, case_id, *_FORMER_INSTITUTION_STATUSES, case_id, case_id])}


def stale_card_projections(case_id=None):
    """The cases (or this one) whose card projection version is stale or that hold rows of the former bank split.
    Both scans read the projection tables only."""
    stale = db.q_raw("""select s.case_id from resolution_state s
        left join resolution_projection_versions v on v.case_id=s.case_id
        where coalesce(v.card_version,'')<>? and (?::integer is null or s.case_id=?)""", [CARD_PROJECTION, case_id, case_id])
    return sorted({row["case_id"] for row in stale} | _former_institutions(case_id))


def ensure_card_projection(only=None):
    """Upgrade derived endpoint/display state once when an old DB opens (``case_derivation``), of the case ``only``
    inside its caller's transaction. A database without stale cases rebuilds nothing."""
    cases = stale_card_projections(only)
    if cases:
        former = _former_institutions(only)
        from . import account_keys, analysis_snapshot, counterparty_copies, event_resolution, mirror_pairs, same_side_pairs
        # One case per transaction: a startup stopped midway keeps the cases
        # already done (their version mark commits with them).
        for case_id in cases:
            with db.case_headroom("card_projection_policy", case_id), db.case_transaction(case_id):
                if case_id in former:
                    # The rebuild below replaces every projection row of a case
                    # with typed sources and leaves any other case untouched.
                    db.x("delete from resolved_endpoints where case_id=? and reason=?", [case_id, _FORMER_INSTITUTION_REASON])
                    db.x("delete from resolution_entities where case_id=? and json_extract_string(details_json,'$.status') in (?,?)",
                         [case_id, *_FORMER_INSTITUTION_STATUSES])
                marks = _marked_nodes(case_id)
                before = db.q_raw("select revision from resolution_state where case_id=?", [case_id])
                rebuilt = rebuild(case_id)
                renamed = bool(rebuilt) and before != [{"revision": rebuilt["revision"]}]
                _carry_marks(case_id, marks)
                if renamed:
                    event_resolution.rebuild(case_id, force_full=True)
                # Endpoints changed: two-ledger folds depend on them, and a
                # changed fold changes the counts, so the revision moves too.
                # So do other nodes for the same records (a repaired split, one number now one account).
                # The event rebuild has already replayed both folds.
                same_side = not renamed and same_side_pairs.rebuild(case_id)
                if not renamed and counterparty_copies.follow_folds(case_id):
                    account_keys.refresh(case_id)
                    same_side = True
                if renamed or mirror_pairs.rebuild(case_id) or same_side or case_id in former:
                    analysis_snapshot.invalidate(case_id, refresh_source_index=False)
        if only is None:
            with db._lock:
                db.con().execute("checkpoint")


def summary(case_id):
    rows = db.q_raw("select r.summary_json from resolution_state s join resolution_revisions r on r.case_id=s.case_id and r.revision=s.revision where s.case_id=?", [case_id])
    return json.loads(rows[0]["summary_json"]) if rows else None


@analysis_snapshot.beside_writes("resolution_registry")
def registry(case_id):
    from .services.cases import require_case
    with db.read_lock():
        cid = require_case(str(case_id))
        from . import representative_cards
        items = [_display_details(item["details_json"]) for item in db.q_raw(
            "select details_json from resolution_entities where case_id=? order by entity_id", [cid])]
        representative_cards.decorate(cid, items, key="entity_id",
            source_sql="select * from effective_flows where case_id=?", params=[cid])
        for item in items:
            item.pop("reliable_cards", None)
            item.pop("banks", None)
            item.pop("bank_listed", None)
            item.pop("held_cards", None)
        return {"case_id": str(cid), "resolution": summary(cid), "entities": items}


class _PreviewEvidence:
    # Each pass decodes one entry. State belongs to the short-lived instance;
    # a local heap class would retain its plan through a method closure cycle.
    def __init__(self, plan):
        self.plan = plan
        self.member_scopes = {m["member_path"]: m["sha256"] for m in plan["members"]}
        self.records = self.auxiliary_count = 0
        self.validated = False
        self._positions = None

    def __iter__(self):
        return self._iterate(False)

    def auxiliary(self):
        return self._iterate(True)

    def _iterate(self, auxiliary_only):
        from .import_staging import PLAN_CHUNK, StagedSequence, auxiliary_records
        journal = self.plan["records"]
        positions = [] if isinstance(journal, StagedSequence) and not auxiliary_only and not self.validated else None
        if auxiliary_only:
            entries = enumerate(auxiliary_records(self.plan))
        elif self._positions is not None:
            entries = ((index, journal[index]) for index in self._positions)
        else:
            entries = enumerate(journal)
        records = auxiliary = 0
        for index, record in entries:
            if (auxiliary_only and record["disposition"] != "auxiliary"
                    or DETAIL_FIELD not in record["details"]):
                continue
            if positions is not None:
                if len(positions) == PLAN_CHUNK:
                    positions = None
                else:
                    positions.append(index)
            data = (json.loads(record["details"][DETAIL_FIELD]) if self.validated and not auxiliary_only
                    else validate_evidence(record["details"][DETAIL_FIELD]))
            data["_member_path"] = record["member_path"]
            data["_family"] = record["details"].get("evidence_family", "")
            records += 1
            auxiliary += data["role"] != "transaction"
            yield (self.member_scopes[record["member_path"]], record["record_no"],
                   record["record_no"] if record["disposition"] == "accepted" else None, data)
        if not auxiliary_only:
            self.records, self.auxiliary_count, self.validated = records, auxiliary, True
            # Preview owns a read-only plan. Replay sparse identity evidence
            # by position when even a page read per entry costs less than a scan.
            if positions is not None and len(positions) * PLAN_CHUNK <= len(journal):
                self._positions = positions


def preview(plan):
    if plan["profile"] not in PROFILES:
        return None
    evidence = _PreviewEvidence(plan)
    entities, endpoints, conflicts, unresolved = _compute(evidence, collect_endpoints=False)
    return {"policy": POLICY, "revision": None, "entities": len(entities), "resolved_endpoints": endpoints - unresolved,
            "unresolved_endpoints": unresolved, "conflicts": conflicts,
            "auxiliary_records": evidence.auxiliary_count, "evidence_records": evidence.records,
            "note": "预览本次来源声明；提交时结合案件已保留资料原子重算。"}


def _display_details(value):
    item = json.loads(value)
    # Old derived records may retain the former first-card label. Their typed
    # identity and source history are unchanged; display never implies expiry.
    item["display_account"] = item["account_number"]
    return item


NAME_CONFLICT = "多个来源户名"


def reported_names(values):
    """(label, names) for the names the selected rows report for one party.

    One reported name is shown as is. Several are never reduced to one of
    them: the label states the conflict and the names stay listed."""
    names = sorted({value for value in values if value})
    return (NAME_CONFLICT if len(names) > 1 else names[0] if names else ""), names


def decorate_accounts(case_id, rows, *, key="account", source_sql=None, params=None):
    """Keep query keys opaque while exposing original display identifiers."""
    ids = sorted({row.get(key) for row in rows if row.get(key)})
    if not ids:
        return rows
    details = {row["entity_id"]: _display_details(row["details_json"]) for row in db.q_raw(
        "select entity_id,details_json from resolution_entities where case_id=? "
        "and entity_id in (select unnest(?::varchar[]))", [case_id, ids])}
    for row in rows:
        account = row.get(key) or ""
        item = details.get(account)
        if item is None:
            continue
        row.update({field: item[field] if item else (account if field in {"display_account", "account_number"} else "" if field in {"bank", "kind", "status"} else [])
                    for field in ("display_account", "account_number", "bank", "kind", "cards", "names", "status")})
        if item and len(item["names"]) > 1:
            row["name"] = NAME_CONFLICT
        if item and len(item["names"]) == 1 and not row.get("name"):
            row["name"] = item["names"][0]
    from . import representative_cards
    rows = representative_cards.decorate(case_id, rows, key=key,
        source_sql=source_sql or "select * from effective_flows where case_id=?",
        params=[case_id] if source_sql is None else params)
    for row in rows:
        # Only a card display alias needs the underlying account beside it.
        if row.get("display_account") and row.get("account") and row["display_account"] != row["account"]:
            row.setdefault("account_number", row["account"])
    return rows


def declared_auxiliary_family(source):
    """Admit a closed auxiliary-only ZIP using its own bank and task claims.

    This selects the existing typed interpretation for a new upload. It does
    not assign request scope to an unbound filename or create transaction facts.
    The full parser retains, validates and binds every original source row.
    """
    import csv
    import io
    import zipfile
    from . import table_archive, feedback_import, rar_archive
    evidence, declarations = [], set()
    total = 0
    try:
        source.seek(0)
        with rar_archive.open_archive(source) as archive:
            infos = archive.infolist()
            if not infos or len(infos) > table_archive.EVIDENCE_MAX_MEMBERS:
                return False
            for info in infos:
                if info.is_dir():
                    continue
                if info.flag_bits & 1 or not info.filename.lower().endswith(".csv"):
                    return False
                table_archive._path(info.orig_filename)
                total += info.file_size
                if info.file_size > feedback_import.EVIDENCE_MAX_MEMBER_BYTES or total > table_archive.EVIDENCE_MAX_EXPANDED_BYTES:
                    return False
                payload = archive.read(info)
                headers, encoding = table_archive._header(payload)
                role = next((role for role in ("account", "subaccount", "task")
                             if len(headers) == len(set(headers)) and
                             frozenset(headers) == frozenset(feedback_import.SCHEMAS[role])), None)
                if role is None or encoding is None:
                    return False
                rows = csv.reader(io.StringIO(table_quotes.readable(payload.decode(encoding)), newline=""), strict=True)
                next(rows)
                for row in rows:
                    if not any(row):
                        continue
                    if len(row) != len(headers):
                        return False
                    note = auxiliary_evidence(headers, row, role)
                    if note is None:
                        return False
                    claim = json.loads(note)
                    if claim["role"] == "manifest":
                        declarations.add((claim["request"], claim["bank"]))
                    elif not claim["bank"] or not claim["account"] or (role == "account" and not claim["card"]):
                        return False
                    else:
                        evidence.append(claim)
        return bool(evidence) and all(
            len({request for request, bank in declarations if bank == claim["bank"]}) == 1
            for claim in evidence)
    except (ValueError, OSError, UnicodeError, csv.Error, zipfile.BadZipFile, RuntimeError):
        return False
    finally:
        source.seek(0)


def complete_family(source):
    """Opt a complete known bank export into its versioned evidence contract.

    Ordinary standalone tables retain their existing public identifiers. A
    directory selection explicitly chooses this contract, including partial
    evidence uploaded later; a ZIP with complete known relations opts in too.
    This inspection never treats member names as institution declarations.
    """
    import csv
    import io
    import zipfile
    from . import table_archive, feedback_import, table_import, event_resolution, rar_archive
    roles, members, declarations = set(), [], set()
    try:
        source.seek(0)
        with rar_archive.open_archive(source) as archive:
            for info in archive.infolist()[:table_archive.EVIDENCE_MAX_MEMBERS + 1]:
                if not info.is_dir() and info.filename.lower().endswith(".csv") and not info.flag_bits & 1:
                    with archive.open(info) as stream:
                        payload = stream.read(65536)
                        headers, encoding = table_archive._header(payload)
                    signature = frozenset(headers)
                    if all(headers.count(header) == 1 for header in event_resolution.HEADERS.values()):
                        return True
                    for role in ("account", "subaccount", "transaction"):
                        known = {frozenset(feedback_import.SCHEMAS[role])}
                        if role == "transaction":
                            known |= {table_import.BANK_FEEDBACK_31_COLUMNS, table_import.BANK_FEEDBACK_32_COLUMNS}
                        else:
                            known |= {signature for signature, declared in table_archive._SOURCE_AUXILIARY.items()
                                      if declared == role}
                        if len(headers) == len(signature) and signature in known:
                            roles.add(role)
                            members.append((info.filename, role))
                    if signature == frozenset(feedback_import.SCHEMAS["task"]) and encoding:
                        # A prefix is sufficient for a header, never for CSV
                        # records: a valid large manifest can end mid-record at
                        # 64 KiB. Read the whole manifest under the new profile's
                        # explicit per-member bound before interpreting it.
                        with archive.open(info) as stream:
                            payload = stream.read(feedback_import.EVIDENCE_MAX_MEMBER_BYTES + 1)
                        if len(payload) > feedback_import.EVIDENCE_MAX_MEMBER_BYTES:
                            return False
                        rows = csv.reader(io.StringIO(table_quotes.readable(payload.decode(encoding)), newline=""), strict=True)
                        next(rows)
                        for cells in rows:
                            if len(cells) == len(headers):
                                request = _field(headers, cells, {"请求单号"})
                                bank = _field(headers, cells, {"银行名称"})
                                if request and bank:
                                    declarations.add((request, bank))
        # Preserve ordinary historical ZIP replay unless the source itself
        # carries the closed request/institution contract. Selecting a directory
        # explicitly opts into partial/unscoped evidence without this shortcut.
        return ("transaction" in roles and bool(roles & {"account", "subaccount"})
                and any(role == "transaction" and source_scope(path, role, declarations)
                        for path, role in members))
    except (ValueError, OSError, UnicodeError, csv.Error, zipfile.BadZipFile, RuntimeError):
        return False
    finally:
        source.seek(0)


_SCOPE_POLICY = "feedback-export-request-institution-v1"
_ROLE_SUFFIXES = {"transaction": "交易明细信息.csv", "account": "账户信息.csv", "subaccount": "关联子账户信息.csv"}


def source_scope(member_path, role, declarations):
    """Closed export-family declaration, never an arbitrary folder-name guess.

    The exact 14-column manifest supplies request/institution text. The internal
    parent component must equal its request; a complete member basename must be
    exactly that institution plus the allowlisted, header-verified role suffix.
    A GB18030 alternative is admitted only after strict byte roundtrip and all
    the same manifest/role checks. This is a source declaration, not bank auth.
    """
    if role not in _ROLE_SUFFIXES or not isinstance(member_path, str):
        return None
    alternatives = {member_path}
    try:
        encoded = member_path.encode("cp437", errors="strict")
        decoded = encoded.decode("gb18030", errors="strict")
        if decoded.encode("gb18030") == encoded:
            alternatives.add(decoded)
    except (UnicodeError, LookupError):
        pass
    candidates = set()
    for path in alternatives:
        *parents, basename = path.split("/")
        for request, bank in declarations:
            if request in parents and basename == bank + _ROLE_SUFFIXES[role]:
                candidates.add((request, bank))
    if len(candidates) != 1:
        return None
    request, bank = next(iter(candidates))
    return {"policy": _SCOPE_POLICY, "request": request, "bank": bank, "role": role}


def _scoped_relation_context(data, bank):
    """A native member's family, full request-prefix path and exact bank.

    The binding has already passed the complete manifest/role grammar. Retain
    its full request path as well, so repeated request text under another root
    never supplies a typed relation to this member.
    """
    binding, family = data.get("_source_scope"), data.get("_family")
    if (not binding or binding.get("policy") != _SCOPE_POLICY or not family
            or binding.get("bank") != bank or not bank or data.get("_source_scope_conflict")):
        return None
    path, role = data.get("_member_path"), data.get("role")
    if not isinstance(path, str) or role not in _ROLE_SUFFIXES:
        return None
    alternatives = {path}
    try:
        encoded = path.encode("cp437", errors="strict")
        decoded = encoded.decode("gb18030", errors="strict")
        if decoded.encode("gb18030") == encoded:
            alternatives.add(decoded)
    except (UnicodeError, LookupError):
        pass
    prefixes = set()
    for value in alternatives:
        *parents, basename = value.split("/")
        if basename == bank + _ROLE_SUFFIXES[role]:
            prefixes.update(tuple(parents[:index + 1]) for index, component in enumerate(parents)
                            if component == binding["request"])
    return (family, next(iter(prefixes)), bank) if len(prefixes) == 1 else None


class _ContextualEvidence:
    """Finite source bindings owned by one replay, without a closure cycle."""
    def __init__(self, evidence):
        self.evidence = evidence
        self.declarations, self.bindings, self.denied = defaultdict(set), {}, set()
        # What the registers state of accounts, for _currency_ledgers: read here, in the one pass.
        self.registers = []
        auxiliary = getattr(evidence, "auxiliary", None)
        for *_, data in auxiliary() if callable(auxiliary) else evidence:
            data = _projection_evidence(data)
            if data["role"] == "manifest" and data["scope_eligible"] == "yes":
                self.declarations[data.get("_family", "")].add((data["request"], data["bank"]))
            elif data["role"] in ("account", "subaccount"):
                self.registers.append({key: data.get(key, "") for key in ("role", "account", "card", "parent", "name")})
        for *_, item in auxiliary() if callable(auxiliary) else evidence:
            item = _projection_evidence(item)
            binding = self._binding_for(item)
            if binding and item["role"] in {"account", "subaccount"} and item["bank"] and item["bank"] != binding["bank"]:
                self.denied.add((item.get("_family", ""), binding["request"], binding["bank"]))
        self.paired_roles = self._paired_roles() if isinstance(evidence, _CaseEvidence) else {}

    def _paired_roles(self):
        # Typed endpoints need an explicit source declaration on both sides.
        if not any(self.declarations.values()):
            return {}
        from . import bank_posting_pairs
        pairs = bank_posting_pairs.source_role_pairs(self.evidence.case_id)
        if not pairs:
            return {}
        wanted = {str(flow_id) for pair in pairs for flow_id in pair["flow_ids"]}
        own = defaultdict(set)
        for _, _, flow_id, data in self.evidence:
            key = str(flow_id)
            if key not in wanted or data["role"] != "transaction":
                continue
            binding = self._binding_for(data)
            item = _projection_evidence(data)["endpoints"]["self"]
            if (not binding or (data.get("_family", ""), binding["request"], binding["bank"]) in self.denied
                    or item["identifier_type"] != "account" or not item["account"]
                    or item["bank"] and item["bank"] != binding["bank"]):
                continue
            own[key].add((data.get("_family", ""), data["_member_path"], binding["request"], binding["bank"], item["account"]))
        result = {}
        for pair in pairs:
            keys = [str(flow_id) for flow_id in pair["flow_ids"]]
            if not all(len(own[key]) == 1 for key in keys):
                continue
            a, b = [next(iter(own[key])) for key in keys]
            if (a[:4] != b[:4] or a[1] != pair["member_path"] or not a[3]
                    or {a[4], b[4]} != pair["own_accounts"]):
                continue
            for key, other in zip(keys, (b, a)):
                result[(key, other[0], other[1])] = (other[4], other[3], pair["bank_code"])
        return result

    def _binding_for(self, item):
        if item.get("scope_eligible") != "yes":
            return None
        key = (item.get("_family", ""), item.get("_member_path"), item["role"])
        if key not in self.bindings:
            self.bindings[key] = source_scope(key[1], key[2], self.declarations[key[0]])
        return self.bindings[key]

    def __iter__(self):
        for scope, position, flow_id, data in self.evidence:
            data = _projection_evidence(data)
            binding = self._binding_for(data)
            if binding and (data.get("_family", ""), binding["request"], binding["bank"]) in self.denied:
                data["_source_scope_conflict"] = True
                binding = None
            if binding:
                data["_source_scope"] = binding
                bank = binding["bank"]
                if data["role"] == "transaction":
                    own_roles = ["self"] + ([data["own_side"]] if data["own_side"] else [])
                    for own_role in own_roles:
                        item = data["endpoints"][own_role]
                        if not item["bank"]:
                            item["bank"] = bank
                elif not data["bank"]:
                    data["bank"] = bank
                elif data["bank"] != bank:
                    data["_source_scope_conflict"] = True
            paired = self.paired_roles.get((str(flow_id), data.get("_family", ""), data.get("_member_path")))
            if paired and binding and binding["bank"] == paired[1] and data["role"] == "transaction":
                account, bank, code = paired
                other_side = "payee" if data["own_side"] == "payer" else "payer"
                item = data["endpoints"][other_side]
                if (item["account"] == account and item["bank"] == code
                        and item["identifier_type"] == "account_or_card"):
                    item["bank"] = bank
                    item["identifier_type"] = "account"
                    item["_projection_reason"] = "bank_pair_source_role_binding"
            yield scope, position, flow_id, data


def contextualize(evidence):
    """Attach only an explicit institution or the closed export declaration.

    Observing a single candidate bank for an identifier is deliberately absent:
    it says nothing about the source's institution or unseen alternatives.
    """
    return _ContextualEvidence(evidence)


def reject_historical_overlap(case_id, plan, excluded=()):
    """Do not silently count the same member under incompatible old semantics.

    Historical journals can lack the institution/type contract needed to migrate
    a flow safely. Their original rows/receipts remain usable. A new evidence
    import must use a separate case when such a financial occurrence overlaps.
    ``excluded``: registered sources an upgrade re-read replaces; their rows are not met.

    An archive or a directory may hold a file this case already imported,
    alone or in another archive. Its rows are returned for the caller to link
    (``registered_copies``) instead of refusing the other files with it.
    """
    copied = set()
    if not plan or plan["profile"] not in OCCURRENCE_PROFILES or not plan["rows"]:
        return copied
    from .table_archive import EVIDENCE_PROFILES as archives
    digests = sorted({member["sha256"] for member in plan["members"]})
    from .import_staging import record_map
    store = plan.get("_plan_store")
    previous = store.mapping() if store is not None else {}
    trial_links = plan.get("_trial_occurrence_links", {})
    # The import transaction fixes join order. Build only the member and
    # support keys for these digests, never a hash table of the entire
    # case's journal JSON. Membership uses record_no, comparison uses the
    # physical source_row. A withdrawn member without a live link is not
    # evidence of a conflicting financial occurrence.
    history = """with wanted as materialized (
            select m.case_id,m.source_id,m.member_path,m.sha256,s.parser_version
            from import_members m join import_sources s using(case_id,source_id)
            where m.case_id=$cid and m.sha256 in (select unnest($digests::varchar[]))
              and m.source_id not in (select unnest($excluded::varchar[]))
        ), links as materialized (
            select source_id,source_row from flow_sources
            where case_id=$cid and source_id in (select source_id from wanted)
        ) """
    linked = """ from import_records r join wanted w using(case_id,source_id,member_path)
        semi join links f on f.source_id=r.source_id and f.source_row=r.record_no
        where r.case_id=$cid and w.parser_version """
    cursor = db.con().execute(history + "select distinct w.sha256,r.source_row,w.parser_version"
        + linked + "not in (select unnest($profiles::varchar[]))",
        {"cid": case_id, "digests": digests, "excluded": sorted(excluded), "profiles": sorted(OCCURRENCE_PROFILES)})
    while batch := cursor.fetchmany(1024):
        for digest, position, source_profile in batch:
            key = digest, position
            previous[key] = previous.get(key, False) or source_profile not in TRIAL_TABLE_PROFILES
    members = {member["member_path"]: member["sha256"] for member in plan["members"]}
    records = record_map(plan)
    cursor = db.con().execute(history + """select distinct w.sha256,r.source_row,w.parser_version,
            json_extract_string(r.details_json,'$.occurrence_scope') occurrence_scope"""
        + linked + "in (select unnest($profiles::varchar[]))",
        {"cid": case_id, "digests": digests, "excluded": sorted(excluded), "profiles": sorted(PROFILES)})
    prior_scopes = store.mapping() if store is not None else {}
    while batch := cursor.fetchmany(1024):
        for digest, position, source_profile, scope in batch:
            key = digest, position
            values = prior_scopes.get(key, set())
            values.add((source_profile, scope or ""))
            prior_scopes[key] = values
    if prior_scopes:
        for row in plan["rows"]:
            record = records[row["_source_row"]]
            current_scope = row.get("_occurrence_scope") or ""
            for old_profile, old_scope in prior_scopes.get((members[record["member_path"]], record["source_row"]), set()):
                if record["record_no"] in trial_links and old_profile in TRIAL_TABLE_PROFILES:
                    continue
                if current_scope != old_scope and (not current_scope or not old_scope or current_scope.startswith("unscoped:") or old_scope.startswith("unscoped:")):
                    if plan["profile"] in archives:
                        copied.add(record["record_no"])
                        break
                    from .services.cases import ServiceError
                    raise ServiceError(409, "evidence_context_overlap", f"相同原件（{record['member_path']}）已有未确定的来源范围，本次补充上下文无法安全衔接，未重复入账；请仅补辅助资料，或在新案件导入完整目录")
    if previous:
        for row in plan["rows"]:
            record = records[row["_source_row"]]
            key = members[record["member_path"]], record["source_row"]
            if key in previous and (previous[key] or record["record_no"] not in trial_links):
                if plan["profile"] in archives:
                    copied.add(record["record_no"])
                    continue
                from .services.cases import ServiceError
                raise ServiceError(409, "historical_evidence_overlap", "本案已有相同原件的历史资金解释，无法安全自动迁移；请在新案件导入完整目录，原案件和回执已保留")
    return copied


PRINTED_AGAIN = "本行与已登记来源的同一原行相同，是另一行所写那一笔的重印，不新增资金。"


def registered_copies(case_id, plan, copied, excluded=(), *, sources=None, known=False):
    """The flows the ``copied`` rows are already registered on, as ``(links, conflicting)``.

    ``links``: {record number: flow id} of each row whose very bytes and
    physical row an active source registered on that flow, read as they are
    read now: with the facts of the flow, or with those the source recorded
    when it joined a flow stated otherwise (a placeholder number, ``T`` in a
    time). ``conflicting``: the other ones, registered under other facts:
    neither a second payment nor that one. A row that sources registered as
    different money is one of them, whichever it reads as. A row registered as a print of a posting that another row
    states, and read now as it was then, is linked under the facts of that posting again.
    ``sources``: only the sources of these profiles. ``known``: a row none of
    them registered is in neither.
    """
    from . import importer, table_import
    from .import_staging import record_map
    from .services import import_reprints
    fields = (*table_import.STORED_FLOW_FIELDS, "self_account", "self_name")
    store = plan.get("_plan_store")
    members = {member["member_path"]: member["sha256"] for member in plan["members"]}
    records = record_map(plan)
    wanted = store.mapping() if store is not None else {}

    def facts(row, **options):
        return (importer._row_key(row, **options), importer._posting_key(row, **options),
                row.get("self_account") or "", row.get("self_name") or "")

    for row in plan["rows"]:
        if (number := row["_source_row"]) in copied:
            record = records[number]
            key = members[record["member_path"]], record["source_row"]
            wanted[key] = [*wanted.get(key, ()), (number, facts(row, default_currency="CNY"), table_import.flow_digest(row))]
    links, met, other, printed = {}, set(), set(), {}
    cursor = db.con().execute(f"""
        with wanted as materialized (
            select m.source_id,m.member_path,m.sha256 from import_members m
            join import_sources s using(case_id,source_id)
            join import_source_operations op using(case_id,source_id)
            where m.case_id=$cid and op.active and m.sha256 in (select unnest($digests::varchar[]))
              and m.source_id not in (select unnest($excluded::varchar[]))
              and ($sources::varchar[] is null or s.parser_version in (select unnest($sources::varchar[])))
        ), linked as materialized (
            select w.sha256,r.source_row,json_extract_string(r.details_json,'$.flow_sha256') observed,f.flow_id,
                   case when contains(r.details_json,'observed_sha256') then json_extract_string(json_extract_string(
                     r.details_json,'$.{table_import.table_structure_reading.DETAIL_FIELD}'),'$.duplicate_support.observed_sha256') end own_reading
            from import_records r join wanted w using(source_id,member_path)
            join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
            where r.case_id=$cid and r.disposition in ('imported','duplicate')
        )
        select l.sha256,l.source_row,l.observed,l.own_reading,l.flow_id,{",".join("v." + field for field in fields)}
        from flows v join linked l on v.id=l.flow_id where v.case_id=$cid""",
        {"cid": case_id, "digests": sorted(set(members.values())), "excluded": sorted(excluded),
         "sources": None if sources is None else sorted(sources)})
    while batch := cursor.fetchmany(1024):
        for digest, position, observed, own_reading, flow_id, *values in batch:
            stored = None
            for number, own, reading in wanted.get((digest, position), ()):
                met.add(number)
                stored = stored or facts(dict(zip(fields, values)))
                if own == stored or own[1:] == stored[1:] and reading == observed:
                    links[number] = min(flow_id, links.get(number, flow_id))
                elif reading == own_reading:
                    if number not in printed or flow_id < printed[number][0]:
                        printed[number] = flow_id, dict(zip(fields, values))
                elif own[1:] != stored[1:]:
                    other.add(number)
    links = {number: flow_id for number, flow_id in links.items() if number not in other}
    rows = {row["_source_row"]: row for row in plan["rows"] if row["_source_row"] in printed} if printed else {}
    for number, (flow_id, booked) in printed.items():
        if number not in links and number not in other and import_reprints.adopt(plan, rows, number, booked, PRINTED_AGAIN):
            links[number] = flow_id
    return links, (met if known else set(copied)) - links.keys()


# Plan key: what ``repeated_members`` found when the plan was bound to its case.
MEMBER_REPEATS = "_member_repeats"


def repeated_members(case_id, plan, excluded=()):
    """{table member path: (file name, its archive or None, member path)} of the earliest import of the same bytes."""
    from . import table_archive, table_import
    members = {member["member_path"]: member["sha256"] for member in plan["members"]
               if member.get("role", "table") in ("table", "transaction")}
    if not members:
        return {}
    first = {}
    for digest, filename, path, shown in db.con().execute("""
            select m.sha256,s.filename,m.member_path,json_extract_string(u.result_json,['$.table_summary.member_names'])[1]
            from import_members m
            join import_sources s using(case_id,source_id) join import_source_operations op using(case_id,source_id)
            left join import_sessions u on u.case_id=m.case_id and u.import_id=m.source_id
            where m.case_id=? and op.active and m.role in ('table','transaction')
              and m.sha256 in (select unnest(?::varchar[])) and m.source_id not in (select unnest(?::varchar[]))
            order by s.imported_at,m.source_id,m.member_path""",
            [case_id, sorted(set(members.values())), sorted(excluded)]).fetchall():
        if digest in first:
            continue
        if path == "table.csv" or path.startswith("worksheets/"):
            first[digest] = filename, None, path
            continue
        # A name an old packer wrote in GBK is shown as the import showed it.
        written = json.loads(shown or "{}").get(path, path)
        inner = table_import.archive_workbook_path(written) or written
        first[digest] = inner.rsplit("/", 1)[-1], None if filename == table_archive.DIRECTORY_ORIGINAL else filename, path
    return {path: first[digest] for path, digest in members.items() if digest in first}


def trial_occurrence_links(case_id, plan):
    """Reuse a single proved flow for the same trial original through either entry."""
    from . import table_import
    from .import_staging import row_records
    from .services.cases import ServiceError

    profile = plan.get("profile") if plan else None
    archived = profile == TRIAL_MEMBER_ARCHIVE_PROFILE
    if not (archived or profile in TRIAL_TABLE_PROFILES) or not plan["rows"]:
        return {}
    leaf_field = table_import.TRIAL_MEMBER_PROFILE_FIELD
    members = {member["member_path"]: member["sha256"] for member in plan["members"]}
    digests = sorted(set(members.values()))
    fields = (*table_import.STORED_FLOW_FIELDS, "self_account", "self_name")
    profiles = sorted(TRIAL_TABLE_PROFILES | {TRIAL_MEMBER_ARCHIVE_PROFILE})
    cursor = db.con().execute(f"""select m.sha256,r.source_row,s.parser_version,f.flow_id,
            json_extract_string(r.details_json,'$.{leaf_field}'),
            json_extract_string(r.details_json,'$.evidence_family'),
            json_extract_string(r.details_json,'$.family_member_sha256'),
            {','.join('v.' + field for field in fields)}
        from import_records r join import_members m using(case_id,source_id,member_path)
        join import_sources s using(case_id,source_id)
        join import_source_operations op using(case_id,source_id)
        join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
        join flows v on v.case_id=f.case_id and v.id=f.flow_id
        where m.case_id=? and op.active and r.disposition in ('imported','duplicate')
          and m.sha256 in (select unnest(?::varchar[]))
          and s.parser_version in (select unnest(?::varchar[]))""", [case_id, digests, profiles])
    store = plan.get("_plan_store")
    history = store.mapping() if store is not None else {}
    while batch := cursor.fetchmany(1024):
        for digest, position, parent, flow_id, leaf, family, member, *values in batch:
            original = dict(zip(fields, values))
            key = digest, position
            witnesses = history.get(key, set())
            witnesses.add((parent, leaf if parent == TRIAL_MEMBER_ARCHIVE_PROFILE else parent,
                family, member, table_import.flow_digest(original), original["self_account"], original["self_name"], flow_id))
            history[key] = witnesses
    if not history:
        return {}
    links = {}
    families = None
    if archived:
        families = store.mapping() if store is not None else {}
    family_conflict = "不同已核原件关联同一笔历史流水，目录导入无法继承此来源关系"
    for row, record in row_records(plan, kinds=("rows",)):
        details = record["details"]
        leaf = details.get(leaf_field) if archived else profile
        if leaf not in TRIAL_TABLE_PROFILES:
            continue
        previous = history.get((members[record["member_path"]], record["source_row"]), ())
        if not previous or not archived and not any(entry[0] == TRIAL_MEMBER_ARCHIVE_PROFILE for entry in previous):
            continue
        expected = (leaf, details["evidence_family"], details["family_member_sha256"], table_import.flow_digest(row),
                    row["self_account"], row["self_name"])
        if any(entry[1:-1] != expected for entry in previous):
            raise ServiceError(409, "trial_occurrence_conflict", "同一原件物理行的历史解释不一致，未链接或重复入账")
        ids = {entry[-1] for entry in previous}
        if len(ids) != 1:
            raise ServiceError(409, "trial_occurrence_ambiguous", "同一原件物理行已有多条流水，无法确定唯一来源链接")
        flow_id, = ids
        links[record["record_no"]] = flow_id
        if families is not None:
            family = details["evidence_family"]
            earlier = families.get(flow_id)
            if earlier is None:
                families[flow_id] = family
            elif earlier != family:
                raise ServiceError(409, "trial_occurrence_conflict", family_conflict)
    if families is not None:
        # Another active single-file import can already share a proved flow
        # even when its original is outside this directory's member list.
        flow_ids = iter(families)
        while focus := list(islice(flow_ids, REPLAY_CHUNK)):
            shared = db.q_raw(f"""select 1 from import_records r
                join (select f.case_id,f.source_id,f.source_row,w.expected_family from flow_sources f
                    join (select unnest(?::bigint[]) flow_id,unnest(?::varchar[]) expected_family) w using(flow_id)) f
                  on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
                join import_source_operations op on op.case_id=f.case_id and op.source_id=f.source_id and op.active
                join import_sources s on s.case_id=f.case_id and s.source_id=f.source_id
                where f.case_id=? and r.disposition in ('imported','duplicate')
                  and (case when s.parser_version=? then json_extract_string(r.details_json,'$.{leaf_field}')
                            else s.parser_version end) in (select unnest(?::varchar[]))
                  and json_extract_string(r.details_json,'$.evidence_family')<>f.expected_family limit 1""",
                [focus, [families[key] for key in focus], case_id, TRIAL_MEMBER_ARCHIVE_PROFILE, sorted(TRIAL_TABLE_PROFILES)])
            if shared:
                raise ServiceError(409, "trial_occurrence_conflict", family_conflict)
    return links


def decorate_analysis(case_id, result):
    """Display identifiers travel alongside stable account/query keys."""
    registry_items = registry(case_id)["entities"]
    by_id = {item["entity_id"]: item for item in registry_items}
    def label(key):
        return by_id.get(key, {}).get("display_account", key)
    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            for item in list(value.values()):
                visit(item)
            for key in ("account", "from", "to", "src", "dst", "from_acct", "to_acct"):
                if isinstance(value.get(key), str):
                    value["display_account" if key == "account" else key + "_display_account"] = label(value[key])
            for key in ("accounts", "src_accounts", "dst_accounts", "subjects"):
                if isinstance(value.get(key), list):
                    value["display_subjects" if key == "subjects" else "display_accounts" if key == "accounts" else key.replace("accounts", "display_accounts")] = [label(item) for item in value[key]]
            for name_key in ("src_name", "dst_name", "from_name", "to_name"):
                if isinstance(value.get(name_key), str) and value[name_key] in by_id:
                    value[name_key] = label(value[name_key])
            if isinstance(value.get("accounts_names"), list):
                value["accounts_names"] = [label(item) for item in value["accounts_names"]]
            if isinstance(value.get("loop_names"), list):
                value["loop_names"] = [label(item) for item in value["loop_names"]]
    visit(result)
    current = summary(case_id)
    if current:
        result["statistics_policy"] = POLICY
        result["resolution_revision"] = current["revision"]
        if "source_snapshot" in result:
            result["source_snapshot"].update(statistics_policy=POLICY, resolution_revision=current["revision"])
    return result


def _operation_scope(record, unscoped):
    # The logical family includes complete member positions and original hashes;
    # it is independent of the current case and its import/withdrawal history.
    key = record["details"]["evidence_family"], record["details"]["family_member_sha256"]
    if key not in unscoped:
        unscoped[key] = "unscoped:" + hashlib.sha256(_json(key).encode()).hexdigest()
    return unscoped[key]


def operation_context(parsed, original_sha):
    from .import_staging import row_records, bind_occurrence_fields
    plan = parsed[0].attrs.get("feedback_plan") or parsed[0].attrs.get("table_plan")
    if not plan or plan["profile"] not in OCCURRENCE_PROFILES:
        return
    unscoped = {}
    for row, record in row_records(plan, kinds=("rows",), missing_scope_only=True):
        if not row.get("_occurrence_scope"):
            # Without an institution declaration, only the original registered
            # envelope and its complete member position attest a repeated copy.
            bind_occurrence_fields(row, record, None, _operation_scope(record, unscoped))


def bind_families(plan):
    """Stable logical original families, independent of ZIP order/timestamps.

    Each innermost physical container supplies one family. A directory's direct
    leaves share its controlled family; nested original containers remain
    separate. Fingerprints retain relative member positions, bytes and roles.
    """
    contexts = plan.get("_member_families", {})
    grouped = defaultdict(list)
    relative = {}
    for member in plan["members"]:
        path = member["member_path"]
        container = contexts.get(path, "")
        within = path[len(container) + 1:] if container and path.startswith(container + "/") else path
        if plan.get("profile") == TRIAL_MEMBER_ARCHIVE_PROFILE and path == container:
            within = "table.csv"
        relative[path] = within
        canonical_role = "table" if member["role"] in {"table", "transaction"} else "attachment" if member["role"] == "attachment" else "auxiliary"
        grouped[container].append((within, member["sha256"], canonical_role))
    tokens = {container: hashlib.sha256(_json(["logical-source-family-v1", sorted(members)]).encode()).hexdigest()
              for container, members in grouped.items()}
    member_hashes = {path: hashlib.sha256(within.encode()).hexdigest() for path, within in relative.items()}
    from .import_staging import StagedSequence
    if isinstance(plan["records"], StagedSequence):
        plan["records"].store.set_member_details({path: {
            "evidence_family": tokens[contexts.get(path, "")], "family_member_sha256": member_hashes[path]}
            for path in relative})
        return
    for record in plan["records"]:
        path = record["member_path"]
        record["details"].update(evidence_family=tokens[contexts.get(path, "")],
                                 family_member_sha256=member_hashes[path])
