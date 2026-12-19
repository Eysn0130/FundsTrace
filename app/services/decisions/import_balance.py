"""Physical-column and row readings for the preview's post-book balance proof."""
import json
import re

from ... import (balance_chain, identity_complement, import_balance_proof, table_amount_sign, table_financial,
                 table_import, table_movement_units, table_source_roles, table_structure_reading)


_OTHER_BOOK = re.compile(
    r"对方|对手|对端|對方|對手|對端|他方|另一方|付款方|付款人|付方|收款方|收方|收款人|对家|counterparty|peer|payer|payee"
    r"|可用|可支|可使|可提|可取|可动用|可转|可消费|可支付|冻结|止付|圈存|透支|授信|额度|贷款|欠款|应还|保证金|未达"
    r"|手续费|折算|折合|汇总|合计|利息|参考号|流水号|凭证号"
    r"|avl|available|usable|creditlimit|creditline|creditbalance|overdraft|frozen|loan"
    r"|交易前|入账前|记账前|发生前|动账前|上次|上笔|上一|前次|期初|原余额|前余额|before|opening|previous|prior"
)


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
        name = table_import._norm(heading)
        if column in region.decided or _OTHER_BOOK.search(name) or table_source_roles.query_condition(heading):
            continue
        written = [text for text in cells if text and text.strip()]
        if not written:
            continue
        if all(_flag(text) for text in written):
            flags.append(column)
        _, factor, _ = table_import._header_parts(heading, profile)
        # A named, scaled column can compete even though the current write
        # entry cannot automatically assign a new column with a stated unit.
        named_money = any(word in name for word in ("金额", "余额", "发生额", "balance", "amount"))
        if factor is not None and all(
                (named_money or not re.fullmatch(r"\d{8,}", table_import._enum(text)))
                and table_import._balance_money(text, {"factor": factor})[0] is not None for text in written):
            money.append(column)

    def choices(field):
        return columns.get(field, money if field in opened else [])

    flags = columns.get("direction", flags)
    readings = []
    for balance in choices("balance"):
        if _OTHER_BOOK.search(table_import._norm(region.headings[balance])):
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
    binding, rivals = _binding(reading, opened), {}
    for field, (column, _) in binding.items():
        if field == "direction":
            continue
        heading = headers[column - 1]
        _, factor, unit = table_import._header_parts(heading, profile)
        if unit != "元/默认基础单位":
            rivals[field] = [{"index": column - 1, "factor": factor, "unit": unit, "source_name": heading,
                              "unit_currency": "CNY" if unit in {"人民币元", "cny"} else ""}]
    candidates, _, _, _, problem, _ = table_import._region(
        headers, None, None, strict=True, profile=profile, region_rows=(grid, first + 1),
        model_columns={field: item for field, item in binding.items() if field not in rivals})
    if problem:
        return None
    candidates.update(rivals)
    claims = table_movement_units.collect(grid, first, candidates, profile, {}, None, single_sheet=True,
                                          signed_contract=None, endpoint_notes={})
    if first:
        owner, _ = table_import._own_account_above(grid[:first], candidates, profile, headers)
        if owner:
            candidates.update(owner["candidates"])
    columns = reading.columns()
    if any(len(candidates.get(field, ())) != 1 or candidates[field][0]["index"] != column - 1
           for field, column in columns.items()):
        return None
    columns.pop("direction", None)
    rows = []
    for number in region.rows:
        cells = grid[number - 1]
        scoped, problem, _ = table_movement_units.apply(claims, region.header_row, number, cells, candidates)
        if problem:
            return None
        current, issues = table_import._financial_candidates(cells, scoped)
        account, card = table_import._identity_pair(cells, current, "self_account", issues)
        currency = table_import._field(cells, current, "currency", issues, normalize=table_import._source_currency)
        currency = table_import._source_currency(currency) if currency else "CNY"
        times = table_import._financial_times(cells, current, issues)
        if issues or not times or not (account or card) or currency not in table_import._ISO_CURRENCIES:
            return None
        row = {"key": (account or card, currency), "time": times[0]}
        for field, column in columns.items():
            item = current[field][0]
            text = cells[column - 1]
            read = table_import._balance_money if field == "balance" else table_import._money
            value, error = read(text, item)
            unit_currency = item.get("unit_currency") or ("CNY" if table_import._written_cny(text) else "")
            if error or (value is not None and unit_currency and unit_currency != currency):
                return None
            row[column] = value
        if reading.direction:
            flag = _flag(cells[reading.direction - 1])
            if not flag or (number in region.written and region.written[number] != ("up" if flag == "in" else "down")):
                return None
            row[reading.direction] = flag
        rows.append(row)
    return rows, bool(rivals)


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
                    or details.get(balance_chain.BOOK_KIND_FIELD) == balance_chain.LIABILITY_BOOK):
                return False
            movement = import_balance_proof.movement(row, reading)
            if record["disposition"] == "non_monetary" and movement == 0:
                key, entry = balance_chain.pending_entry(details.get(balance_chain.PENDING_FIELD), "non_monetary")
                account, currency = row["key"]
                if (key != (balance_chain.account_key(account), currency) or entry.movements != (0,)
                        or entry.balance != row[reading.balance]):
                    return False
                continue
            actual = booked.get(record["record_no"])
            if (record["disposition"] != "accepted" or not actual
                    or (actual["self_account"], actual["currency"]) != row["key"]
                    or actual["trade_time"] != row["time"] or actual.get("balance") != row[reading.balance]
                    or table_import._ledger_sign(actual) * actual["amount"] != movement):
                return False
        return True
    finally:
        imports._close_staging(parsed)


def prove(region, readings, opened, profile, *, session):
    """A unique reading has to close for all accounts and currencies in the same order."""
    from . import evidence_import

    if (len(region.rows) <= import_balance_proof.MIN_STEPS
            or len(region.rows) * max(region.headings) > evidence_import.MAX_CELLS):
        return None
    found = None
    grid = _grid(region)
    with table_structure_reading.reading(True), identity_complement.reading(True):
        for reading in readings:
            try:
                result = _rows(region, reading, grid, opened, profile)
            except table_import.TableImportError:
                continue
            if not result:
                continue
            rows, rival_only = result
            proof = import_balance_proof.prove(
                rows, [reading], segment=lambda row: row["key"], when=lambda row: row["time"],
                timed=lambda c: c.income is not None and {"income_amt", "expense_amt"} <= opened)
            if proof:
                if rival_only or found:
                    return None
                found, proved_rows = proof, rows
    if found and session is not None and not _matches_plan(session, profile, region, opened,
                                                          found.combination, proved_rows):
        return None
    return found
