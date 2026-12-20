"""End-to-end balance proofs requiring a physical column hint and an executable unit binding."""
import pytest

from test_import_balance_preview import check_card_book, statement
from test_import_balance_rule import OPEN_BALANCE, frozen, ledger, preview


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("heading,scale", [("本笔余额", 1), ("本次余额(元)", 1), ("本次余额(分)", 100)])
def test_single_card_book_with_an_explicit_posting_heading(client, make_case, database, reverse, heading, scale):
    check_card_book(client, make_case(), database, reverse, 1, heading, scale)


@pytest.mark.parametrize("heading,unit", [("本次余额(分]", ""), ("本次余额(-分)", ""), ("本次余额(分)", "元")])
def test_invalid_or_conflicting_scale_cannot_certify_an_open_column(client, make_case, heading, unit):
    from decimal import Decimal

    header, *raw = ledger(OPEN_BALANCE).decode().splitlines()
    lines = []
    for line in raw:
        rest, balance = line.rsplit(",", 1)
        lines.append(f"{rest},{int(Decimal(balance) * 100)}" + ("," + unit if unit else ""))
    header = header.replace("本次余额", heading) + (",余额单位" if unit else "")
    view = preview(client, make_case(), statement(header, lines, False))
    assert not frozen(view)
