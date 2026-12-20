"""Physical-column and row readings for the preview's post-book balance proof."""
import json
import re

from ... import (balance_chain, identity_complement, import_balance_proof, same_ledger_repeat, source_ledger,
                 table_amount_sign, table_contracts, table_financial, table_import, table_movement_units,
                 table_source_roles, table_structure_reading)
from ..cases import ServiceError


_OTHER_BOOK = re.compile(
    r"对方|对手|对端|對方|對手|對端|他方|另一方|付款方|付款人|付方|收款方|收方|收款人|对家|counterparty|peer|payer|payee"
    r"|可用|可支|可使|可提|可取|可动用|可转|可消费|可支付|冻结|止付|圈存|透支|授信|额度|贷款|欠款|应还|保证金|未达"
    r"|手续费|折算|折合|汇总|合计|利息|参考号|流水号|凭证号"
    r"|avl|available|usable|creditlimit|creditline|creditbalance|overdraft|frozen|loan"
    r"|交易前|入账前|记账前|发生前|动账前|上次|上笔|上一|前次|期初|原余额|(?<!当)前余额|before|opening|previous|prior"
    r"|对户|对侧|[收付]款账[户号]|日终|积分"
)


def _post_book(heading, profile):
    """Only a stated own posting balance may win. An unnamed amount can still refute uniqueness."""
    base, factor, _ = table_import._proof_money_parts(heading, profile)
    # eligible_heading alone strips arbitrary parenthesised text, even a party or credit qualifier.
    return factor is not None and base.isalpha() and (
        balance_chain.eligible_heading(base) or base in {"本笔交易余额", "账后结余", "交易后结余"}
        or table_import._MODEL_CONFIRM_HEADINGS["balance"].fullmatch(base) is not None)


def _flag(text):
    return table_amount_sign.flag_word(table_import._enum(text))


def combinations(region, opened, profile):
    """Try all eligible rivals, including equal columns. Never pick the last tied mapping."""
    columns = {}
    for column, field in region.decided.items():
        columns.setdefault(field, []).append(column)
    if any(len(columns.get(field, ())) > 1 for field in (*table_financial.MONEY_FIELDS, "direction")):
        return []

    money, flags = [], []
    for column, cells in region.cells.items():
        heading = region.headings[column]
        name = table_import._norm(table_import._money_label(heading))
        if column in region.decided or _OTHER_BOOK.search(name) or table_source_roles.query_condition(heading):
            continue
        written = [text for text in cells if text and text.strip()]
        if not written:
            continue
        if all(_flag(text) for text in written):
            flags.append(column)
        _, factor, _ = table_import._proof_money_parts(heading, profile)
        # A complete integer is not an identifier just because it has eight or more digits.
        # A separate unit column can make a sub-cent raw value exact (e.g. 万元).
        # _rows checks the precise amount after applying every declaration.
        if factor is not None and all(table_import._balance_money(text, {"factor": factor})[1]
                                      in (None, "amount_precision", "amount_overflow") for text in written):
            money.append(column)

    def choices(field):
        return columns.get(field, money if field in opened else [])

    flags = columns.get("direction", flags)
    readings = []
    for balance in choices("balance"):
        if _OTHER_BOOK.search(table_import._norm(table_import._money_label(region.headings[balance]))):
            continue
        for amount in choices("amount"):
            if amount != balance:
                for flag in flags or [None]:
                    readings.append(import_balance_proof.Combination(amount, None, None, balance, flag))
        for income in choices("income_amt"):
            for expense in choices("expense_amt"):
                if len({income, expense, balance}) == 3:
                    readings.append(import_balance_proof.Combination(None, income, expense, balance, None))
    return readings


def _grid(region):
    """Keep the original positions of unit declarations, including preamble and footer."""
    last = max(region.rows[-1], max((number for number, *_ in region.outside), default=0))
    grid = [()] * last
    for number, cells, *_ in region.outside:
        grid[number - 1] = tuple(cells.get(n) for n in range(1, max(cells, default=0) + 1))
    columns = range(1, max(region.headings) + 1)
    grid[region.header_row - 1] = tuple(region.headings.get(n, "") for n in columns)
    empty = (None,) * len(region.rows)
    for number, cells in zip(region.rows, zip(*(region.cells.get(n, empty) for n in columns))):
        grid[number - 1] = cells
    return grid


def _binding(reading, opened):
    return {field: (number, table_import.RULE_COLUMN_BASIS)
            for field, number in reading.columns().items() if field in opened}


def _rows(region, reading, grid, opened, profile):
    """Resolve the proposed columns by the ordinary reader, preserving all unit scopes."""
    first = region.header_row - 1
    headers = grid[first]
    binding, scaled = _binding(reading, opened), {}
    for field, (column, _) in binding.items():
        if field == "direction":
            continue
        heading = headers[column - 1]
        if not table_import._rule_money_binding(field, heading, profile):
            _, factor, unit = table_import._proof_money_parts(heading, profile)
            scaled[field] = [{"index": column - 1, "factor": factor, "unit": unit, "source_name": heading,
                              "unit_currency": "CNY" if unit in {"人民币元", "cny"} else ""}]
    candidates, _, _, _, problem, _ = table_import._region(
        headers, None, None, strict=True, profile=profile, region_rows=(grid, first + 1),
        model_columns={field: item for field, item in binding.items() if field not in scaled})
    if problem:
        return None
    # Keep even a non-writable scale in the competition. The winner must also
    # pass the regular binding and unit checks in the session's full parse.
    candidates.update(scaled)
    if scaled:
        table_import._bind_balance_units(headers, candidates)
    if first:
        owner, _ = table_import._own_account_above(grid[:first], candidates, profile, headers)
        if owner:
            candidates.update(owner["candidates"])
    columns = reading.columns()
    if any(len(candidates.get(field, ())) != 1 or candidates[field][0]["index"] != column - 1
           for field, column in columns.items()):
        return None
    columns.pop("direction", None)
    posting = table_import._posting_columns(headers, candidates) if reading.amount else None
    declared = table_import._declared_account_currency(grid[:first], strict=True) if posting else None
    claims = table_movement_units.collect(grid, first, candidates, profile, {}, None, single_sheet=True,
                                          signed_contract=None, endpoint_notes={}, posting=declared)
    balance_currencies = table_import._balance_currency_columns(headers)
    rows = []
    names = {}
    holders = tuple(table_import._holder_columns(headers))
    for number in region.rows:
        cells = grid[number - 1]
        scoped, problem, _ = table_movement_units.apply(claims, region.header_row, number, cells, candidates)
        if problem:
            return None
        current, issues = table_import._financial_candidates(cells, scoped)
        account, card = table_import._identity_pair(cells, current, "self_account", issues)
        holder = table_import._field(cells, current, "self_name", issues)
        currency = table_import._field(cells, current, "currency", issues, normalize=table_import._source_currency)
        original = currency = table_import._source_currency(currency) if currency else "CNY"
        if posting:
            amount, currency, problem = table_import._posting_money(cells, posting, declared, balances=current)
            if problem:
                return None
        if table_import._balance_currency_conflict(cells, balance_currencies, current, currency):
            return None
        times = table_import._financial_times(cells, current, issues)
        zoned, zone_error = table_import._zoned_fields(cells, current, True)
        if (issues or zone_error or not times or not (account or card) or original not in table_import._ISO_CURRENCIES
                or any(value and not table_import._literal_identity(value) for value in (account, card))):
            return None
        literal = (account or card, currency, card or "")
        names.setdefault(literal, set()).update(table_import._holder_names(cells, holders, holder))
        stamp = zoned.get("trade_time_utc") or times[0]
        row = {"key": (account, card, currency), "book": literal,
               "clock": import_balance_proof.PostingTime("utc" if zoned else "wall", stamp, stamp)}
        for field, column in columns.items():
            item = current[field][0]
            text = cells[column - 1]
            read = table_import._balance_money if field == "balance" else table_import._money
            value, error = read(text, item)
            expected = currency if field == "balance" else original
            if error or (value is not None and not table_import._cell_currency_matches(text, item, expected)):
                return None
            if posting and field == "amount":
                if not value:
                    return None
                value = amount.copy_sign(value)
            row[column] = value
        if reading.direction:
            flag = _flag(cells[reading.direction - 1])
            if not flag:
                return None
            row[reading.direction] = flag
        movement = import_balance_proof.movement(row, reading)
        if number in region.written and (not movement or region.written[number] != ("up" if movement > 0 else "down")):
            return None
        # An explicit opening book balance can refute even the first posting
        # or one following a gap. It never supplies a missing closing balance.
        for item in current.get("balance_before", ()):
            if item.get("same_entry_before") and row[reading.balance] is not None:
                text = table_import._value(cells, item)
                before, error = table_import._balance_money(text, item)
                if error or (before is not None and (not table_import._cell_currency_matches(text, item, currency)
                                                     or row[reading.balance] - before != movement)):
                    return None
        rows.append(row)
    # Apply the same spelling, holder and card-gap rules as the posting
    # reader. Keep the actual written keys for the final whole-plan check.
    books, gaps, uncertain = table_amount_sign._book_keys(names)
    if gaps or uncertain:
        return None
    for row in rows:
        row["book"] = books[row["book"]]
    return rows


def _matches_card(details, observation, card):
    """A source's typed card can segment a book even when it is not a case-wide alias."""
    reported = observation.get("own_card")
    if reported:
        return reported == card
    own = json.loads(details.get(table_import.IDENTITY_CELLS_FIELD) or "{}").get("self", {})
    stated = {item["value"] for item in (own.get("card"), *own.get("others", ()))
              if item and item.get("kind", "card") == "card" and item["value"]}
    return card in stated if card else not stated


def _matches_plan(session, profile, region, opened, reading, rows):
    """Before staging, compare every proposed posting with the actual session reader.

    The cell grid alone cannot represent workbook formats, cross-sheet notices,
    status, reversals or the identity selected by the source's own reading.
    Use a temporary column binding for this parse only. No session is changed.
    """
    from .. import import_column_decision, import_column_values, imports
    from . import evidence_import

    request = json.loads(session["request_json"] or "{}")
    if import_column_decision.frozen(request):
        return False
    binding = {(region.member_path, region.header_row): _binding(reading, opened)}
    try:
        with table_import.model_columns(binding):
            parsed = import_column_values._plan(session, request, profile)
    except evidence_import._READ_ERRORS:
        return False
    except ServiceError as error:
        if error.code == "column_decision_invalid":
            return False
        raise
    try:
        plan = parsed[0].attrs.get("table_plan")
        if not plan:
            return False
        records = {r["source_row"]: r for r in plan["records"] if r["member_path"] == region.member_path
                   and region.header_row < r["source_row"] <= region.rows[-1]}
        numbers = {r["record_no"] for r in records.values()}
        booked = {r["_source_row"]: r for r in plan["rows"] if r["_source_row"] in numbers}
        for number, row in zip(region.rows, rows, strict=True):
            record = records.get(number)
            if not record:
                return False
            details = record.get("details") or {}
            if (balance_chain.reversal_break(details)
                    or details.get("balance_basis") == table_contracts.BREAKPOINT_BASIS
                    or details.get(balance_chain.BOOK_KIND_FIELD) == balance_chain.LIABILITY_BOOK):
                return False
            account, card, currency = row["key"]
            observation = json.loads(details.get(source_ledger.FIELD) or "{}")
            if account and not _matches_card(details, observation, card):
                return False
            movement = import_balance_proof.movement(row, reading)
            if record["disposition"] == "non_monetary" and movement == 0:
                key, entry = balance_chain.pending_entry(details.get(balance_chain.PENDING_FIELD), "non_monetary")
                if (key != (balance_chain.account_key(account or card), currency) or entry.movements != (0,)
                        or entry.balance != row[reading.balance]):
                    return False
                actual = observation.get("row", {})
            else:
                actual = booked.get(record["record_no"])
                if (record["disposition"] != "accepted" or not actual
                        or actual["self_account"] != (account or card) or actual["currency"] != currency
                        or actual.get("balance") != row[reading.balance]
                        or table_import._ledger_sign(actual) * actual["amount"] != movement):
                    return False
            moment = same_ledger_repeat.moment(actual)
            if moment is None:
                return False
            (basis, stamp), day = moment
            if (basis, stamp) != (row["clock"].basis, row["clock"].start):
                return False
            end = (stamp.replace(hour=23, minute=59, second=59, microsecond=999999)
                   if day else same_ledger_repeat.latest(stamp, details))
            row["clock"] = import_balance_proof.PostingTime(basis, stamp, end)
        return True
    finally:
        imports._close_staging(parsed)


def prove(region, readings, opened, profile, *, session):
    """A unique reading has to close for all account, card and currency books in the same order."""
    from . import evidence_import

    if (session is None or len(region.rows) <= import_balance_proof.MIN_STEPS
            or len(region.rows) * max(region.headings) > evidence_import.MAX_CELLS):
        return None
    found = None
    grid = _grid(region)
    with table_structure_reading.reading(True), identity_complement.reading(True), table_import.posting_units():
        for reading in readings:
            try:
                rows = _rows(region, reading, grid, opened, profile)
            except table_import.TableImportError:
                continue
            if not rows:
                continue
            proof = import_balance_proof.prove(rows, [reading], segment=lambda row: row["book"],
                                               when=lambda row: row["clock"])
            if proof:
                if found or not _post_book(region.headings[reading.balance], profile):
                    return None
                found, proved_rows = proof, rows
    if not found or not _matches_plan(session, profile, region, opened, found.combination, proved_rows):
        return None
    # Only the final parse has the original time precision and the actual posting instants.
    return import_balance_proof.prove(proved_rows, [found.combination], segment=lambda row: row["book"],
                                      when=lambda row: row["clock"])
