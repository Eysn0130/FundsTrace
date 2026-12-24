"""A unit statement about a direct payment table's amounts must be verified.

Without the gate, "字段说明:amount为万元" leaves 1.5 written as 1.50 CNY, ten
thousand times too small (demonstrated below by bypassing the gate). A bare
amount heading in another region or a stray title cell is only a label, and a
summary that only names this row or an organisation (本行转入, 单位往来款) says
nothing about a unit; neither blocks the table. The parties write a payment's
own remark, so whatever it says of units sets nothing either (ruling of
2026-12-24); a line of the source's own above or below the table does.
"""
import pytest

from app import table_import

HEAD = "date,payer_account,payee_account,amount"
ROW = "2026-01-02,SYN-PAYER-0001,SYN-PAYEE-0002,1.5"
NEXT = "2026-01-03,SYN-PAYER-0001,SYN-PAYEE-0002,2.5"


def raw(note, layout):
    if layout == "before":
        return f"{note}\n{HEAD}\n{ROW}\n".encode()
    if layout == "after":
        return f"{HEAD}\n{ROW}\n{NEXT}\n注：{note},,,\n".encode()
    return f"{HEAD},备注\n{ROW},{note}\n{NEXT},\n".encode()


def amounts(content, **options):
    return [str(row["amount"]) for row in table_import.parse(content, suffix=".csv", **options)["rows"]]


@pytest.mark.parametrize("profile", [None, "funds-trace-table-v16"])
@pytest.mark.parametrize("layout", ["before", "after"])
@pytest.mark.parametrize("note", ["字段说明:amount为万元", "单位万元", "本表以分计"])
def test_unit_statement_without_proof_never_writes_the_raw_amount(monkeypatch, profile, layout, note):
    options = {"profile": profile} if profile else {}
    if layout == "before" or note.startswith("字段说明"):
        with pytest.raises(table_import.TableImportError, match="计量说明"):
            table_import.parse(raw(note, layout), suffix=".csv", **options)
    else:
        assert not {"1.50", "2.50"} & set(amounts(raw(note, layout), **options))
    monkeypatch.setattr(table_import, "_payment_table_requirement", lambda rows: (False, False))
    if note.startswith("字段说明") or layout == "inline":
        # The reading without the gate books the raw figure as yuan; a remark never sets a row's unit.
        assert "1.50" in amounts(raw(note, layout), **options)
    else:
        # The unit reader withholds these on its own as well.
        assert "1.50" not in amounts(raw(note, layout), **options)


@pytest.mark.parametrize("profile", [None, "funds-trace-table-v16"])
@pytest.mark.parametrize("note", ["字段说明:amount为万元", "单位万元", "本表以分计", "本表金额单位为万元", "币种：美元"])
def test_a_payment_s_own_remark_states_no_unit(profile, note):
    options = {"profile": profile} if profile else {}
    assert amounts(raw(note, "inline"), **options) == ["1.50", "2.50"]


@pytest.mark.parametrize("note", ["本行转入", "单位往来款", "本笔货款", "本表共一页", "退回多付金额", "订单金额",
                                  "单位:元"])
def test_summary_naming_a_row_or_an_organisation_keeps_the_payment_table(note):
    layout = "before" if note in {"本表共一页", "单位:元"} else "inline"
    expected = ["1.50"] if layout == "before" else ["1.50", "2.50"]
    assert amounts(raw(note, layout)) == expected
