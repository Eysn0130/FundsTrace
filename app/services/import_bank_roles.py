"""Bank column constraints on previews. These checks never nominate a new mapping."""
from app import table_import


def _heading(label, column, profile):
    # _columns decorates duplicates with their own one-based position. An
    # unrelated literal such as 备注 [列8] cannot invalidate that position.
    return table_import._header_parts(label.removesuffix(f" [列{column}]"), profile)[0]


def conflicts(mapping, columns, profile):
    if profile not in table_import.ORDINARY_COUNTER_BANK_ROLE_PROFILES:
        return set()
    selected = set(mapping.values())
    return {field for column, label in enumerate(columns, 1) if label in selected
            for field, chosen in mapping.items()
            if chosen == label and table_import.bank_role_conflict(field, _heading(label, column, profile))}


def layout_conflicts(mapping, cells, profile):
    # Layout coordinates refer directly to the retained header, even when two
    # display labels collide. No display suffix has been added to these cells.
    current = table_import.bank_endpoint_reading(profile, table_import.BANK_ENDPOINT_VERSION) == table_import.BANK_ENDPOINT_V3
    for field, column in mapping.items():
        heading = table_import._header_parts(cells[column - 1]["value"], profile)[0]
        if table_import.bank_role_conflict(field, heading) or current and table_import.endpoint_role_conflict(field, heading):
            return True
    return False


def has_reported_name(columns, profile):
    return any(table_import.bank_fields(_heading(label, column, profile)) == {"counter_bank_name"}
               for column, label in enumerate(columns, 1))


def plan_conflicts(plan):
    """Check actual assignments in every region, including non-primary columns."""
    profile = plan["profile"]
    fields = table_import.mapping_fields(profile)
    return any(item["field"] in fields and item.get("column_index")
               and table_import.bank_role_conflict(item["field"], _heading(item["column"], item["column_index"], profile))
               for item in plan["mapping_evidence"])
