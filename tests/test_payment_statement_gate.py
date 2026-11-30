"""A unit statement about a direct payment table's amounts must be verified.

Without the gate, "字段说明:amount为万元" would leave 1.5 written as 1.50 CNY,
ten thousand times too small. A bare amount heading in another region or a
stray title cell is only a label and does not block the table.
"""
import pytest

from app import table_import

HEAD = "date,payer_account,payee_account,amount"
ROW = "2026-01-02,6222000011112222,6222000033334444,1.5"


@pytest.mark.parametrize("profile", [None, "funds-trace-table-v16"])
@pytest.mark.parametrize("layout", ["before", "inline"])
def test_unit_statement_without_proof_never_writes_the_raw_amount(profile, layout):
    note = "字段说明:amount为万元"
    raw = (f"{note}\n{HEAD}\n{ROW}\n" if layout == "before" else f"{HEAD},备注\n{ROW},{note}\n").encode()
    options = {"profile": profile} if profile else {}
    try:
        parsed = table_import.parse(raw, suffix=".csv", **options)
    except table_import.TableImportError:
        return
    rows = parsed[4]
    assert not any(str(row.get("amount")) in {"1.5", "1.50"} for row in rows)
