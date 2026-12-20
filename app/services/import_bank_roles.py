"""Bank column constraints on previews. These checks never nominate a new mapping."""
import re

from app import table_import
from app.table_mapping import identity_field, reported_counter_bank_name_header, reported_instrument_field


_BANKS = {"counter_bank", "payer_bank", "payee_bank"}
_BANK_ALIASES = {alias: field for field in _BANKS for alias in table_import._ALIASES[field]}
_PARTY_ALIASES = {alias for field, aliases in table_import._ALIASES.items()
                  if field.endswith(("_account", "_card", "_name")) for alias in aliases}
# Match a complete bank attribute. 对方银行账号 and 对方银行卡号 name
# instruments, whereas 对方账号开户行 names the opening bank.
_BANK_HEADER = re.compile(
    r"(?:(?P<counter>(?:交易)?对(?:方|手方?|端)|counterparty|counter)|(?P<own>本方|本人|本端|我方|本|我|own|self))?"
    r"(?:(?:银行)?(?:[账帐][号户]|卡号))?"
    r"(?:(?P<opening>开户(?:银?行|机构)(?:名称?)?)|银行|银?行名称?|bank(?:name)?)"
)


def _bank_fields(heading):
    """None means no bank declaration. An empty set means retain as source only."""
    if reported_counter_bank_name_header(heading):
        return {"counter_bank_name"}
    if match := _BANK_HEADER.fullmatch(heading):
        if match["counter"]:
            return {"counter_bank" if match["opening"] else "counter_bank_name"}
        # No self-bank field exists. An opening bank without a stated side
        # may still be chosen manually.
        return _BANKS if match["opening"] and not match["own"] else set()
    role = identity_field(heading) or _BANK_ALIASES.get(heading)
    return {role} if role in _BANKS else None


def _conflict(field, heading):
    allowed = _bank_fields(heading)
    if allowed is not None:
        return field not in allowed
    # Leave unknown manual headings available, but never exchange an account,
    # card or holder with an opening bank.
    return field == "counter_bank_name" or field in _BANKS and bool(
        identity_field(heading) or reported_instrument_field(heading) or heading in _PARTY_ALIASES)


def _heading(label, column, profile):
    # _columns decorates duplicates with their own one-based position. An
    # unrelated literal such as 备注 [列8] cannot invalidate that position.
    return table_import._header_parts(label.removesuffix(f" [列{column}]"), profile)[0]


def conflicts(mapping, columns, profile):
    if profile not in table_import.ORDINARY_COUNTER_BANK_ROLE_PROFILES:
        return set()
    selected = set(mapping.values())
    return {field for column, label in enumerate(columns, 1) if label in selected
            for field, chosen in mapping.items() if chosen == label and _conflict(field, _heading(label, column, profile))}


def layout_conflicts(mapping, cells, profile):
    # Layout coordinates refer directly to the retained header, even when two
    # display labels collide. No display suffix has been added to these cells.
    return any(_conflict(field, table_import._header_parts(cells[column - 1]["value"], profile)[0])
               for field, column in mapping.items())


def has_reported_name(columns, profile):
    return any(_bank_fields(_heading(label, column, profile)) == {"counter_bank_name"}
               for column, label in enumerate(columns, 1))


def plan_conflicts(plan):
    """Check actual assignments in every region, including non-primary columns."""
    profile = plan["profile"]
    fields = table_import.mapping_fields(profile)
    return any(item["field"] in fields and item.get("column_index")
               and _conflict(item["field"], _heading(item["column"], item["column_index"], profile))
               for item in plan["mapping_evidence"])
