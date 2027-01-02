"""One optional projection for the current statement token window.

Call prepare immediately after table_import._prime_window with the same
selection. A returned window can stand in for _interpret_table_row. It
can also supply the literal account pairs to transaction_evidence. Neither
the original rows nor the dictionaries of candidates are ever changed.
"""
import datetime as dt
import os
from decimal import Decimal, getcontext

from . import (identity_complement, long_number_reading, native, return_interval, row_readers,
               source_ledger, statement_evidence, table_amount_sign, table_contracts,
               table_import as table, table_movement_units, table_status, table_structure_reading as structure,
               unit_captions, unit_statement_reading)

_REQUIRED = {"trade_time", "amount", "direction", "self_account", "counter_account"}
_FIELDS = _REQUIRED | {"currency", "trade_no", "balance", "self_name", "counter_name", "counter_bank",
                       "summary", "channel", "status"}
_COMMON = {"index", "source_name", "basis", "factor", "unit", "unit_currency", "signed",
           "same_entry_before", "same_entry_after"}
_EXTRAS = {
    "trade_time": {"time_role", "time_corroborates", "zoned_time", "time_note_indices"},
    # These potential columns matter to _unread_money on a missing/zero amount.
    "amount": {"unread_money", "unread_codes", "unread_sides"},
    "status": {"numeric_status_policy"},
}
_ROW_OPTIONS = {"source_row", "check_direction", "combined_column", "transaction_status_policy",
                "payer_role_conflict", "endpoint_notes", "chain_direction", "amount_sign"}
_SIGN_OPTIONS = {"off", "card", "book", "pairing", "receipt", "status_unexplained", "balances",
                 "status_columns", "report_columns", "used", "plus_written", "report_codes", "letters",
                 "pinyin", "word_pair", "stated_flags", "status_override", "asked", "override", "role", "mark",
                 "told",  # What the user answered for this row: only the full reader follows an answer.
                 "legend", "opened", "numbered", "separate_books", "posted_balance",
                 # It only adds to a card's row (notes of BOOK_NAMED_FIELD), and _read leaves those to the full reader.
                 "card_side"}
_ACCOUNTS = {"self_account": {"本方账号", "交易账号"},
             "counter_account": {"对方账号", "对手账号", "交易对方账号", "交易对手账号"}}


def enabled():
    """Keep the ordinary parser independently accessible on native builds."""
    return native.module is not None and os.environ.get("FUNDS_TRACE_STATEMENT_FIELDS", "1") == "1"


def _current(profile):
    context = getcontext()
    # fixed_headings() also returns True for replay of an older numbered
    # reading. The uncoerced flag distinguishes those from this preview.
    return (type(profile) is str and profile in (
                table.VOUCHER_REFERENCE_PROFILE, table.VOUCHER_REFERENCE_EVIDENCE_PROFILE,
                table.BANK_SOURCE_ARCHIVE_PROFILE, table.BANK_SOURCE_EVIDENCE_ARCHIVE_PROFILE,
                # A lone .xls, and an archive that holds one: the CSV files beside it are read by the same profile.
                table.VOUCHER_REFERENCE_XLS_PROFILE, table.BANK_SOURCE_XLS_ARCHIVE_PROFILE)
            and structure.active() is (profile in table.READING_PROFILES) and structure._FIXED.get() is True
            and table.IDENTITY_CELLS_POLICY == "identity-cells-v1"
            and table.cell_reading_on() and table.balance_reading_on() and long_number_reading.active()
            and identity_complement.version() == identity_complement.VERSION
            and unit_statement_reading.version() == unit_statement_reading.VERSION
            and return_interval.active() is True and statement_evidence.active() is True
            and context.prec >= 18 and context.Emax >= 15 and context.Emin <= -2 and not context.clamp)


def _empty_legend(value):
    # An explained code can change a booking even when the flag is clear.
    return value is None or (type(value) is tuple and len(value) == 6 and value[5] is False
                             and all(type(part) is dict and not part for part in value[:5]))


def _layout(headers, candidates):
    """Only existing, direct single-column roles. Never pick among candidates."""
    if (type(headers) not in (list, tuple) or not 6 <= len(headers) <= 256
            or any(type(h) is not str or len(h) > 512 for h in headers)
            or len(set(headers)) != len(headers) or type(candidates) is not dict
            or not _REQUIRED <= candidates.keys() <= _FIELDS):
        return None
    columns = {}
    for field, items in candidates.items():
        if type(field) is not str or type(items) is not list or len(items) != 1:
            return None
        item = items[0]
        if (type(item) is not dict or not _COMMON <= item.keys() <= _COMMON | _EXTRAS.get(field, set())
                or type(i := item["index"]) is not int or not 0 <= i < len(headers) or i in columns.values()
                or type(name := item["source_name"]) is not str or name != headers[i]
                or item["basis"] != "exact_header_alias" or table._norm(name) not in table._ALIASES[field]
                or item["unit"] != "元/默认基础单位" or item["unit_currency"] != ""
                or type(item["factor"]) is not Decimal or item["factor"].as_tuple() != (0, (1,), 0)
                or item["signed"] is not False or item["same_entry_after"] is not False
                or item["same_entry_before"] is not False):
            return None
        if field in _ACCOUNTS and name not in _ACCOUNTS[field]:
            return None
        if field == "trade_time" and (item.get("time_role") != "transaction" or item.get("time_note_indices") != ()
                                     or item.get("time_corroborates") is not False or item.get("zoned_time") is not True):
            return None
        if field == "status" and (name != "交易是否成功" or item.get("numeric_status_policy") != "unknown"):
            return None
        columns[field] = i
    return columns


def _columns_reason(candidates):
    """Which columns keep a table from the Rust reader."""
    if type(candidates) is not dict:
        return "columns"
    if missing := sorted(_REQUIRED - candidates.keys()):
        return "no_" + missing[0]
    if candidates.keys() - _FIELDS:
        return "more_columns"
    return "two_columns" if any(type(items) is list and len(items) > 1 for items in candidates.values()) else "columns"


def _absent(rows, start, profile, included, possible):
    """Prove absence only. One possible match needs the original positions."""
    module = native.module
    words = getattr(module, "statement_spellings", None)
    if (included is not None or words is None or type(rows) is not list or len(rows) < 64
            or not _current(profile)):
        return False
    try:
        for pos in range(start, len(rows), table._TOKEN_LIMIT):
            if possible(words(rows[pos:pos + table._TOKEN_LIMIT])):
                return False
    except (module.Declined, MemoryError):
        return False
    return True


def _sign_or_receipt(words):
    # Both predicates test one cell at a time. Neither accepts an ASCII
    # spelling (a perspective word, 回执 or 不作为…到账依据 is required).
    texts = [word.strip() for word in words if not word.isascii()]
    return table_amount_sign.perspective_note(texts) or table_status.receipt_material(texts)


def no_sign_notes(rows, profile, included):
    """Only skip the two of_the_sheet searches when neither can match."""
    return _absent(rows, 0, profile, included, _sign_or_receipt)


def _unit_cue(words):
    captions = structure.units_beside()
    for word in words:
        # A possible scale (even 000) needs the full scope check. The
        # caption scan also considers the header and names outside the rows.
        if captions and unit_captions._MAY.search(word):
            return True
        # A digit-only cell or ordinary numeric punctuation cannot name
        # a unit. '*' is deliberately not here: '*100' is a scale cue.
        if word.isascii() and not word.strip("0123456789.-+/, :"):
            continue
        # A split caption can include the next cell. Any possible first
        # half, and a cue even outside a note column, requires collect().
        if table_movement_units.declaration_cue(word):
            return True
    return False


def movement_units(rows, first, initial, profile, sections, included, *, single_sheet,
                   signed_contract, endpoint_notes, tiers=None, names=()):
    """The no-claim return of collect for a direct, first-row CSV header."""
    if (included is None and getattr(native.module, "statement_spellings", None) is not None
            and type(rows) is list and len(rows) >= 64 and type(first) is int and first == 0
            and not tiers and not endpoint_notes and not names
            and _current(profile) and _layout(rows[0], initial) is not None
            and not (structure.units_beside() and any(unit_captions._MAY.search(h) for h in rows[0]))
            and _absent(rows, 1, profile, included, _unit_cue)):
        return {}
    return table_movement_units.collect(rows, first, initial, profile, sections, included,
                                        single_sheet=single_sheet, signed_contract=signed_contract,
                                        endpoint_notes=endpoint_notes, tiers=tiers, names=names)


def _plain(cell):
    """The text of a workbook's cell whose type says no more than the text does, else None."""
    if cell is None:
        return ""
    if type(cell) is not table._WorkbookValue or cell.formula or cell.invalid_type or cell.stored is not None or cell.formula_text:
        return None  # Also an Excel error, which is a kind of string.
    value = cell.value
    if type(value) is dt.datetime:
        # A day without a clock is read by other rules, and so is a cell whose format shows the day alone.
        return None if cell.date_only or value.tzinfo is not None or value.time() == dt.time() else table._text(cell)
    return table._text(cell) if type(value) in (int, float) else None


def plain_lines(rows, start, candidates, headers, profile):
    """The next rows of a workbook as lists of plain texts; None for a row that only the full reader reads.

    A typed cell stands for its text in the columns of the time and of the money, as ``_time`` and ``_money`` read
    it there, and outside the mapped columns. A number in an account, a flag or a name has rules of its own.
    """
    if native.module is None or type(rows) is not list or not _current(profile) or _layout(headers, candidates) is None:
        return None  # ``prepare`` takes no row of such a table.
    roles, bound = {}, None
    for field, items in candidates.items():
        for item in items:
            if type(item) is dict and type(index := item.get("index")) is int:
                roles[index] = field
                if field in {"amount", "balance"}:
                    bound = item if bound is None else bound
    lines = []
    for row in rows[start:start + table._TOKEN_LIMIT]:
        line = None
        if type(row) is list:
            line = []
            for index, cell in enumerate(row):
                if type(cell) is not str:
                    text, field = _plain(cell), roles.get(index)
                    if text and field is not None:
                        money = type(cell.value) is not dt.datetime
                        if field not in ({"amount", "balance"} if money else {"trade_time"}) or money and (
                                table._shown_factor(cell, bound) is not bound["factor"]):
                            text = None  # Also a format that shows another number than the cell holds.
                    if text is None:
                        line = None
                        break
                    cell = text
                line.append(cell)
        lines.append(line)
    return lines


def prepare(rows, start, candidates, headers, profile, plain=None):
    """Return a bounded, single-use reader, or None for the original reader.

    A restricted selection passes () just as it does to _prime_window.
    Literal dates and amounts have already been validated there.
    ``plain`` holds the rows of a workbook as texts (``plain_lines``).
    Every refusal leaves its reason with row_readers, for the rows the original reader then takes.
    """
    module = native.module
    project = getattr(module, "statement_fields", None)
    slot = table._WINDOW.get()
    if project is None:
        return row_readers.refused("off")
    if type(rows) is not list or type(start) is not int or not 0 <= start < len(rows):
        return row_readers.refused("chosen_rows")
    if not _current(profile):
        return row_readers.refused("earlier_reading")
    if not slot or not slot[0] or not slot[1]:
        # Typed cells leave the window empty when the columns already refuse the table: name that reason first.
        try:
            other = "no_time_or_amount" if _layout(headers, candidates) is not None else _columns_reason(candidates)
        except module.Declined:
            other = "no_time_or_amount"
        return row_readers.refused("few_rows" if len(rows) < 64 else other)
    try:
        columns = _layout(headers, candidates)
        if columns is None:
            return row_readers.refused(_columns_reason(candidates))
        lines = rows[start:start + table._TOKEN_LIMIT]
        if plain is not None:
            # A workbook leaves out the empty cells at the end of a row.
            plain = [line and line + [""] * (len(headers) - len(line)) for line in plain]
        projected = project(lines if plain is None else plain, columns, len(headers), *slot)
        if type(projected) is not list or len(projected) != len(lines) or not any(projected):
            return row_readers.refused("cells")
        if plain is not None:
            projected = [projection and (tuple(row), *projection[1:], projection[0]) for row, projection in zip(lines, projected)]
        return _Window(module, slot, profile, columns, candidates, start + 1, lines, projected)
    except module.Declined:
        return row_readers.refused("cells")
    except MemoryError:
        return row_readers.refused("memory")


def _same_cells(cells, snapshot):
    # str subclasses and replacement values with permissive __eq__ cannot
    # borrow a projection. Cells retained in the snapshot are exact strings.
    return (type(cells) is list and len(cells) == len(snapshot)
            and all(a is b for a, b in zip(cells, snapshot)))


class _Window:
    def __init__(self, module, slot, profile, columns, candidates, first, lines, projected):
        self.module = module
        self.clocks, self.money = slot
        self.profile, self.columns = profile, columns
        self.first, self.lines, self.projected = first, lines, projected
        self.candidates = candidates
        # Also guard in-place edits. Ordinary dict equality would equate a
        # float or another Decimal exponent with the original factor.
        self.bound = [(key, items, items[0], tuple(items[0].items())) for key, items in candidates.items()]
        self.accepted = None

    def _live(self, candidates):
        slot = table._WINDOW.get()
        if (native.module is not self.module or not slot or slot[0] is not self.clocks
                or slot[1] is not self.money or not _current(self.profile)
                or candidates is not self.candidates or len(candidates) != len(self.bound)):
            return False
        for key, items, item, values in self.bound:
            if (candidates.get(key) is not items or len(items) != 1 or items[0] is not item
                    or len(item) != len(values)):
                return False
            for name, value in values:
                if item.get(name, self) is not value:
                    return False
        return True

    def __call__(self, row, candidates, mode, profile, reference_policy, source_contract, sign_contract, **options):
        self.accepted = None
        number = options.get("source_row")
        if (options.keys() <= _ROW_OPTIONS and mode == "B" and profile == self.profile
                and reference_policy is None and sign_contract is None
                and type(source_contract) is table_contracts.Contract and source_contract.amount_model == "legacy_magnitude"
                and not source_contract.paired and not source_contract.after_indices
                and type(number) is int and 0 <= (pos := number - self.first) < len(self.lines)
                and self.lines[pos] is row and (projection := self.projected[pos]) is not None
                and _same_cells(row, projection[0]) and self._live(candidates)
                and not options.get("check_direction") and options.get("combined_column") is None
                and options.get("transaction_status_policy") is None and not options.get("endpoint_notes")
                and not options.get("payer_role_conflict") and options.get("chain_direction") is None):
            self.lines[pos] = self.projected[pos] = None
            reading = options.get("amount_sign")
            outcome = self._read(row, projection, source_contract, reading)
            if type(reason := outcome) is not str:
                row_readers.row(row_readers.RUST)
                self.accepted = projection[0]
                # _interpret_candidates has no other layout to compare here.
                settings = dict(reference_policy=None, financial=True, source_contract=source_contract,
                                source_roles=True, retain_endpoint_role=profile in table.EVIDENCE_PROFILES,
                                sign_contract=None, source_ledger=True, corroborate_trade_clock=False,
                                compact_dated_clock=False, bind_named_ledger_parties=False,
                                transaction_status_policy=None, amount_sign=reading)
                return outcome, candidates, None, table._interpret_candidates, settings
        else:
            reason = self._passed_over(row, number, candidates, options)
        row_readers.row(reason)
        return table._interpret_table_row(row, candidates, mode, profile, reference_policy,
                                          source_contract, sign_contract, **options)

    def proved(self, index, row):
        """What Rust proved of this row, while nothing it rests on has changed; else None."""
        pos = index - self.first
        if (0 <= pos < len(self.lines) and self.lines[pos] is row and (projection := self.projected[pos]) is not None
                and _same_cells(row, projection[0]) and self._live(self.candidates)):
            return projection
        return None

    def take(self, index):
        """A row filled in from its kind (``plain_rows``) is used up, and counted as Rust's."""
        self.lines[index - self.first] = self.projected[index - self.first] = None
        self.accepted = None
        row_readers.row(row_readers.RUST)

    def _passed_over(self, row, number, candidates, options):
        """Why this row is not one of the window's: its own cells, a reading beside the first, or what its table asks."""
        if type(number) is not int or not 0 <= (pos := number - self.first) < len(self.lines) or self.lines[pos] is None:
            return "read_again"
        if self.lines[pos] is not row:
            return "changed_cells"
        if self.projected[pos] is None:
            return "cells"
        if not options.keys() <= _ROW_OPTIONS:
            return "unknown_option"
        return "contract" if candidates is self.candidates else "columns_changed"

    def _read(self, row, projection, contract, reading):
        """Finish only decided, positive magnitudes with a literal flag. Else the reason for the full reader.

        Status in *other* columns, including unmapped ones, still matters.
        Keep the business rules, pass-two facts and source capture in Python.
        """
        if type(reading) is not dict or not reading.keys() <= _SIGN_OPTIONS:
            return "unknown_setting"
        if (reading.get("off") is not False
                or reading.get("opened") is not None or reading.get("numbered", False) is not False
                or not _empty_legend(reading.get("legend"))
                or reading.get("card", False) is not False or reading.get("status_columns", ()) != ()
                or type(reading.get("report_columns", ())) is not tuple
                or any(reading.get(key) for key in ("pairing", "receipt", "plus_written", "report_codes",
                                                    "letters", "pinyin", "word_pair", "stated_flags"))
                or any(reading.get(key) is not None for key in ("status_override", "asked", "override", "role", "mark", "told"))
                or type(book := reading.get("book")) is not dict or book.get("type") or book.get("card")):
            return "settings"
        # v32 carries the book flags on both the row and its region.
        # Only a literal direction in a plain book can take this fast path.
        if "separate_books" in reading or "posted_balance" in reading:
            if (reading.get("separate_books") is not True or book.get("separate_books") is not True
                    or type(reading.get("posted_balance")) is not bool
                    or reading["posted_balance"] is not book.get("posted_balance")
                    or ("balance" in self.columns) != reading["posted_balance"]
                    or book.get("titled") or book.get("credit") or book.get("owed")):
                return "settings"
        cells, fields, direction, identity, *plain = projection
        cells = plain[0] if plain else cells  # The texts; what reads the row itself below knows its typed cells.
        stamp, amount = fields["trade_time"], fields["amount"]
        balance, currency = fields["balance"], fields["currency"]
        if (type(stamp) is not dt.datetime or type(amount) is not Decimal or amount <= 0
                or balance is not None and type(balance) is not Decimal
                or currency not in table._ISO_CURRENCIES or table._source_currency(currency) != currency
                or table._masked_number(fields["payer_account"]) or table._masked_number(fields["payee_account"])):
            return "values"
        flag = cells[self.columns["direction"]]
        if not source_ledger.states_direction(flag, direction):
            return "flag"
        for index, heading in reading.get("report_columns", ()):
            # Respect _interpret's status precedence. A cancellation under
            # 记录状态 can fail without matching told_failure.
            if index < len(cells) and (text := cells[index].strip()) and (
                    structure.remark_columns() and table_status.plain_word(heading, text)
                    or table_status.told_failure(heading, text)
                    or structure.clocks_and_parties() and table_status.record_letter(heading, text)):
                return "status"
        action = "；".join(filter(None, (fields["summary"], fields["channel"])))
        if table_status.action(action) in {"hold", "unclear"}:
            return "status"
        notes = {}
        if "status" in self.columns:
            status = cells[self.columns["status"]]
            states = [("交易是否成功", status, "unknown_code")]
            if (table_status.status(states) != "counted" or table_status.success_code(states) is not None
                    or status not in table._FORMER_STATUS_VALUES):
                return "status"
            notes["reported_status"] = "source_reported_success"
        text, uncertain = table._sign_reading(row, self.candidates)
        # Only the full reader records a fee or contradictory reversal statements.
        if uncertain or structure.reversal_words() and table._reversal_warning(row, self.candidates):
            return "remark"
        sign = table_amount_sign.classify(negative=False, flag=direction, signed=False,
                                          sign_direction="in", off=False, text=text, kind="", coded=False)
        resolved, issues, basis = table_contracts.resolve_direction(
            contract, mode="B", amount=amount, direction=direction, signed_direction=None,
            split_direction=None, party_direction=None, before=None, after=None)
        if (resolved != direction or issues or not sign or sign["status"] != table_amount_sign.DECIDED
                or sign["direction"] != direction or sign["basis"] != "explicit_direction"):
            return "direction"
        notes["source_account_column"] = "mapped_self_account"
        notes.update(basis)
        named = "currency" in self.columns
        if not named:
            # What the sheet says of its currency elsewhere is held against this basis by the caller, for either reader.
            notes["currency_basis"] = table.DEFAULT_CNY_BASIS
        snapshot = source_ledger.capture(
            fields, amount=amount, balance=balance, currency=currency, source_currency=currency if named else "", stamp=stamp,
            direction=direction, raw_direction=flag, card="", issues=issues, signed=False, mode="B",
            reported_status=notes.get("reported_status"), original_direction=flag)
        if not snapshot:
            return "snapshot"
        notes[source_ledger.FIELD] = snapshot
        counter = "payer" if direction == "in" else "payee"
        table._amount_sign_fact(row, self.candidates, notes, sign, issues, amount=amount,
                                fields={**fields, "counter_account": fields[counter + "_account"],
                                        "counter_name": fields[counter + "_name"]},
                                currency=currency, times=[stamp], zoned={}, balance=balance, before=None,
                                text=text, negative=False, coded=False, book=book)
        if self.profile in table.EVIDENCE_PROFILES:
            notes["_resolved_own_side"] = "payee" if direction == "in" else "payer"
        notes.update(financial_effect="source_reported", flow_sha256=table.flow_digest(fields))
        if structure.own_identity_headings():
            notes[table.IDENTITY_CELLS_FIELD] = identity
        return fields, "accepted", "transaction_valid", notes

    def transaction_evidence(self, headers, cells, candidates, result, pair_reader, **options):
        """Reuse only the original typed account cells. The evidence writer
        still sees all headers, all cells and the final, possibly revised row.
        """
        from . import evidence_resolution
        if (self.accepted is not None and pair_reader is table._identity_pair
                and _same_cells(cells, self.accepted) and self._live(candidates)):
            pair_reader = self._pair
        return evidence_resolution.transaction_evidence(headers, cells, candidates, result, pair_reader, **options)

    def _pair(self, cells, candidates, field, issues):
        # Payer and payee were projected, never present as explicit columns.
        return (cells[self.columns[field]] if field in _ACCOUNTS else "", "")
