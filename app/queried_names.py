"""Whose records a bank was asked for, shown where an account has no name of its own.

A statement answered to a query repeats the name it was asked about (姓名(查询条件), 企业名称(查询条件)) on every row.
That is no statement of who holds the account of the row, so the reading notes it on the row alone
(table_structure_basis.queried_name) and it stays out of self_name, payer_name and payee_name, of every match and of
every proof. Lists, cards, the search and the canvas show it, named as what it is, for an account that no record names.
"""

import unicodedata

from . import analysis_snapshot, db

FIELD = "queried_name"
# The names of the last case read: {account: {"name", "heading"}}, by database, case and revision.
_LAST = None


def of_case(case_id):
    """{account: {"name", "heading"}} for each account no record names and whose own rows note exactly one such name."""
    global _LAST
    key = str(db.DB_PATH), int(case_id), analysis_snapshot.revision(case_id)
    if _LAST is None or _LAST[0] != key:
        _LAST = key, _read(int(case_id))
    return _LAST[1]


def _read(case_id):
    noted = db.q_raw(f"""
        select f.self_account account,n.note->>'name' as name,min(n.note->>'heading') heading
        from (select case_id,source_id,record_no,
                     json_extract(json_extract_string(details_json,'$.table_structure_basis'),'$.{FIELD}') note
              from import_records where case_id=? and contains(details_json,'{FIELD}')) n
        join flow_sources s on s.case_id=n.case_id and s.source_id=n.source_id and s.source_row=n.record_no
        join effective_visible_flows f on f.case_id=s.case_id and f.id=s.flow_id
        where n.note is not null and coalesce(f.self_account,'')<>'' group by all""", [case_id])
    names = {}
    for row in noted:
        names.setdefault(row["account"], {})[row["name"]] = row["heading"]
    if not names:
        return {}
    known = {row["account"] for row in db.q_raw("""
        select payer_account account from effective_visible_flows where case_id=? and trim(coalesce(payer_name,''))<>''
        union select payee_account from effective_visible_flows where case_id=? and trim(coalesce(payee_name,''))<>''
        union select self_account from effective_visible_flows where case_id=? and trim(coalesce(self_name,''))<>''
        union select account from effective_main_accounts where case_id=? and trim(coalesce(name,''))<>''""", [case_id] * 4)}
    return {account: {"name": name, "heading": heading} for account, found in names.items()
            if len(found) == 1 and account not in known for name, heading in found.items()}


def decorate_accounts(case_id, rows, *, key="account"):
    """Beside each account without a name, the name its records were asked for."""
    if any(not row.get("name") for row in rows) and (names := of_case(case_id)):
        for row in rows:
            if not row.get("name") and (found := names.get(row.get(key))):
                row[FIELD] = found["name"]
    return rows


def decorate_flows(case_id, rows):
    """The same beside each end of a payment that has no name."""
    if any(not row.get(f"{end}_name") for row in rows for end in ("payer", "payee")) and (names := of_case(case_id)):
        for row in rows:
            for end in ("payer", "payee"):
                if not row.get(f"{end}_name") and (found := names.get(row.get(f"{end}_account"))):
                    row[f"{end}_{FIELD}"] = found["name"]
    return rows


def accounts_like(case_id, text):
    """The accounts shown under such a name that contains the text."""
    wanted = unicodedata.normalize("NFKC", text).strip().lower()
    return sorted(account for account, found in of_case(case_id).items()
                  if wanted and wanted in unicodedata.normalize("NFKC", found["name"]).lower())
