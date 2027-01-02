"""Questions asked once and the physical records that depend on them.

One collector belongs to one parse of a single file, including a workbook in
an archive. Only a number supplied by the file name crosses sheet boundaries.
A choice at a heading never applies to another declaration below that heading.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
import hashlib
import json
import re

from . import table_amount_sign as sign, table_structure_reading as structure


OWNER = "table_question_owner"
SCALE = "table_question_scale"
# A second control is needed only where *every* payment asks something else.
ALSO_OWNER = "table_question_also_account"
ALSO_SCALE = "table_question_also_unit"
TOLD_UNIT = "table_unit_told"   # the unit the user gave the table, at each row it holds for
DETAILS = frozenset((OWNER, SCALE, ALSO_OWNER, ALSO_SCALE))
_OWNER_SCOPE = re.compile(
    r"[1-9][0-9]{0,8}/(?:(?:file|sheet)/[0-9]{12,25}|(?:above|label|runs_on|pair|unsaid)/[0-9]{1,9})")


def account_question(details):
    raw = details.get(ALSO_OWNER) or details.get(sign.QUESTION)
    if raw and sign.valid_question(raw):
        asked = json.loads(raw)
        if (asked["field"] == "account" and type(asked.get("table")) is int and asked["table"] > 0
                and set(asked["candidates"]) == {"statement", "dealings"}):
            return asked
    return None


# What a table may count in besides 元. Of the larger ones no reading of a source converts the last three.
UNITS = {"元": Decimal(1), "千元": Decimal(1000), "万元": Decimal(10000), "百万元": Decimal(10) ** 6, "千万元": Decimal(10) ** 7,
         "亿元": Decimal(10) ** 8}
_SPELLED = str.maketrans("圆圓萬億", "元元万亿")


def unit_question(details):
    """The question of a table for its unit at the row that asks it, with the units to choose from as ``choices``, or None.
    Where the line names a unit nobody here converts, every one of ``UNITS`` may be meant."""
    for key in (ALSO_SCALE, sign.QUESTION):
        raw = details.get(key)
        if raw and sign.valid_question(raw):
            asked = json.loads(raw)
            if asked["field"] == "unit" and type(asked.get("table")) is int and asked["table"] > 0:
                named = {word.translate(_SPELLED) for word in asked["candidates"]}
                return {**asked, "choices": [word for word in UNITS if word in named] if named <= UNITS.keys() and len(named) > 1 else list(UNITS)}
    return None


# The order of the roles in table_import._question_cells, not the order of
# columns on a sheet. A sheet can put its direction before its amount.
_ROLES = ("amount", "income", "expense", "flag", "balance_before", "balance", "summary", "channel")
_SECONDARY = {ALSO_OWNER: (OWNER, "account"), ALSO_SCALE: (SCALE, "unit")}


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("原格或问题的字段重复")
    return result


def _question(text, table):
    """Read only a bounded v1 question next to a v36 secondary anchor."""
    from . import table_import as source
    if not isinstance(text, str) or len(text) > 8192 or len(text.encode()) > 8192:
        raise ValueError
    item = json.loads(text, object_pairs_hook=_unique)
    if (not sign.valid_question(text)
            or set(item) - {"table"} != {"field", "policy", "candidates", "cells", "reason", "rules"}
            or "table" in item and (type(item["table"]) is not int or item["table"] != table)
            or item["rules"] != ["column", "flag_and_sign", "balance_chain"]
            or not isinstance(item["reason"], str) or not item["reason"].strip()
            or len(set(item["candidates"])) != len(item["candidates"])):
        raise ValueError
    for cell in item["cells"]:
        if (not isinstance(cell, dict) or set(cell) != {"role", "column", "heading", "raw"}
                or type(cell["column"]) is not int or not 1 <= cell["column"] <= source.MAX_COLUMNS
                or not all(isinstance(cell[key], str) for key in ("role", "heading", "raw"))):
            raise ValueError
    return item


def _owner_reason(kind):
    from . import table_import as source
    return {"file": source.NAMED_OWN_REASON, "sheet": source.NAMED_OWN_REASON,
            "label": source.UNSAID_LABEL_REASON, "runs_on": source.RUNS_ON_REASON,
            "pair": source.OWN_PAIR_REASON, "unsaid": source.UNSAID_OWN_REASON,
            "above": source.OTHER_ACCOUNT_REASON}[kind]


def _valid_choices(item, details):
    if item["field"] == "account":
        return (set(item["candidates"]) == {"statement", "dealings"}
                and item["reason"] == _owner_reason(details[OWNER].split("/")[1]))
    # A qualifier beside a plain yuan declaration can itself need review.
    # The other alternative can be the literal caption, not a known multiplier.
    other = set(item["candidates"]) - {"元"}
    if len(other) > 1:
        return False
    unit = next(iter(other), "元")
    return bool(unit.strip()) and (f"写明单位是{unit}，" in item["reason"]
                                    or f"金额可能都以{unit}为单位" in item["reason"])


def _secondary_valid(details, table):
    """Check what the row actually retains. A status-only primary has no amount excerpt to compare."""
    primary = _question(details[sign.QUESTION], table)
    samples = []
    if primary["field"] in ("account", "unit"):
        if ("table" not in primary or not _valid_choices(primary, details)
                or (OWNER if primary["field"] == "account" else SCALE) not in details):
            return False
        samples.append(primary)
    for key, (marker, field) in _SECONDARY.items():
        if key not in details:
            continue
        item = _question(details[key], table)
        if (marker not in details or "table" not in item or item["field"] != field
                or primary["field"] == field or not _valid_choices(item, details)):
            return False
        samples.append(item)

    # Both scoped controls sample the same candidates. The byte budget in
    # _Question.put can trim different numbers of whole cells from the end.
    shared = [cell for cell in primary["cells"] if cell["role"] in _ROLES]
    longest = max((item["cells"] for item in samples), key=len)
    for item in samples:
        cells = item["cells"]
        if cells != longest[:len(cells)]:
            return False
        # A cell that fits beside both questions cannot disappear from one.
        witness = longest or shared
        if len(cells) < len(witness):
            extended = sign.question(item["candidates"], witness[:len(cells) + 1], item["reason"],
                                     field=item["field"], table=table)
            if len(extended.encode()) <= 8192:
                return False
    # Repeated headings can be legitimate. Compare positions, never a map
    # keyed by the heading, and require the same order for shared excerpts.
    original = {c["column"]: (i, c) for i, c in enumerate(shared)}
    if any(original[c["column"]][1] != c for c in shared):
        return False
    # A stored clock cites its physical heading independently. Its formatted
    # time may legitimately differ from the text of the underlying value.
    times = json.loads(details["source_time_evidence"])["values"] if "source_time_evidence" in details else ()
    headings = {c["column_index"]: c["column"] for c in times}
    roles = {c["role"] for c in shared}
    seen, previous, last = set(), -1, -1
    for cell in longest:
        role, column = cell["role"], cell["column"]
        if role not in _ROLES or _ROLES.index(role) < previous or column in seen:
            return False
        previous = _ROLES.index(role)
        seen.add(column)
        if headings.get(column) and cell["heading"] and headings[column] != cell["heading"]:
            return False
        if column in original:
            position, witness = original[column]
            if witness != cell or position <= last:
                return False
            last = position
        elif role in roles:
            return False
    return True


def valid(details, row):
    """Package boundary. Scope markers can withhold certainty, never supply evidence or change a booking."""
    if (type(row) is not int or row <= 0 or not isinstance(details, dict)
            or any(not isinstance(details[key], str) for key in (DETAILS | {TOLD_UNIT}).intersection(details))):
        return False
    if OWNER in details and not _OWNER_SCOPE.fullmatch(details[OWNER]):
        return False
    if TOLD_UNIT in details and (details[TOLD_UNIT] not in UNITS or SCALE in details):
        return False
    if SCALE in details and not re.fullmatch(r"[1-9][0-9]{0,8}", details[SCALE]):
        return False
    try:
        header = json.loads(details.get("source_ledger_evidence") or "{}").get("header_scope")
        if header is not None and type(header) is not int:
            return False
        if OWNER in details:
            _, kind, origin = details[OWNER].split("/")
            if kind in ("file", "sheet"):
                cell = json.loads(details[structure.DETAIL_FIELD])["own_account"]
                if cell["source"] != ("文件名" if kind == "file" else "工作表名") or cell["value"] != origin:
                    return False
            elif kind in ("above", "label", "runs_on"):
                from . import table_import as source
                cell = json.loads(details[structure.DETAIL_FIELD])["own_account"]
                if (type(cell["row"]) is not int or str(cell["row"]) != origin or not 0 < cell["row"] < row
                        or type(cell["column"]) is not int or not 1 <= cell["column"] <= source.MAX_COLUMNS):
                    return False
        for key in (OWNER, SCALE):
            if key in details:
                table = int(details[key].split("/")[0])
                if table >= row or header is not None and header != table:
                    return False
                header = table
        if ALSO_OWNER in details or ALSO_SCALE in details:
            return details.get("source_row") == str(row) and _secondary_valid(details, header)
        return True
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return False


def valid_position(details, header, path, member_digest, source_digest):
    """Verify the member and header observed by the package reader, after valid()."""
    from . import table_import as source
    if type(header) is not int or any(details[marker].split("/")[0] != str(header)
                                      for marker in (OWNER, SCALE) if marker in details):
        return False
    # A standalone workbook binds each sheet title and ordinal to the
    # workbook digest. In an archive the outer digest is not that workbook.
    if match := re.fullmatch(r"worksheets/([0-9]{4})", path):
        title, number = details.get("sheet"), int(match[1])
        if (not isinstance(title, str) or not 1 <= number <= source.MAX_SHEETS
                or source.xlsx_member_digest(source_digest, number, title) != member_digest):
            return False
    # bind_families records the position relative to the innermost archive.
    # A directory can also have a .zip suffix, so retain the full-path option.
    fingerprint = details.get("family_member_sha256")
    if fingerprint is not None and hashlib.sha256(path.encode()).hexdigest() != fingerprint:
        within = re.split(r"(?i)\.(?:zip|rar|7z)/", path)[-1]
        if within == path or hashlib.sha256(within.encode()).hexdigest() != fingerprint:
            return False
    return True


_YUAN = re.compile("[元圆圓]")


def possible_total(rows):
    """A cheap caption check. Only the accepted transactions can prove a match."""
    from . import unit_captions
    return any(isinstance(cell, str) and _YUAN.search(cell)
               and unit_captions._TOTAL.search(unit_captions._flat(cell)) for row in rows for cell in row or ())


def _total(row, number):
    from . import table_import as source, unit_captions
    if any(source._time(cell) is not None for cell in row or ()):
        return None
    for cell in row or ():
        text = unit_captions._flat(cell)
        for match in unit_captions._TOTAL.finditer(text):
            if re.search(r"(?:手续费|税费|利息|额度)\s*$", text[:match.start()]):
                continue
            if amount := Decimal(match[1].replace(",", "") or 0):
                reason = (f"第 {number} 行写着「{match[0][:40]}」，数目与表内金额直接相加的结果相同，金额可能都以{match[2]}为单位；"
                          "各行已按元计入，请核对")
                return amount, match[0].startswith(("余额", "结余")), match[2], reason
    return None


def scale_issue(path, names, sheet_units, unread_units, totals_apart):
    """The reason the original reader asks about an amount scale, before looking for an available row."""
    if unread := unread_units.get(path):
        return (unread[0], unread[1],
                f"第 {unread[0]} 行写明单位是{unread[1]}，旁边还写着「{unread[2][:40]}」，程序不能确定这是否改变金额，已按{unread[1]}计入，请核对")
    if sheet_units.get(path, ("", ()))[1] is None and not names and (other := next(
            (said for said in sheet_units.values() if said[1]), None)):
        return ("sheet", other[1][1],
                f"同一工作簿的工作表「{other[0][:40]}」第 {other[1][0]} 行写明单位是{other[1][1]}，本表没有写金额单位，已按元计入，请核对")
    if path in totals_apart:
        return "total", None, ""
    return None


def supersedes(scales, header, declarations):
    """A plain whole-table declaration already applied at the new heading replaces a carried scale."""
    from .table_movement_units import ALL
    return scales.carried and any(isinstance(at, int) and scales.claim[3] < at < header
                                  and scope == "本表" and subject == ALL and not signed
                                  for at, _, scope, subject, _, signed in declarations.get((header, 0), ()))


@dataclass(slots=True)
class _Amounts:
    """The printed total must be a monetary figure of this account in this currency."""
    received: Decimal = Decimal(0)
    paid: Decimal = Decimal(0)
    first: Decimal | None = None
    last: Decimal | None = None

    def add(self, row):
        if not (self.received or self.paid):
            self.first = row["balance"]
        if row["self_account"] == row["payee_account"]:
            self.received += row["amount"]
        else:
            self.paid += row["amount"]
        self.last = row["balance"]

    def matches(self, amount, balance):
        if balance:
            return amount in (self.first, self.last)
        return amount in (self.received, self.paid, self.received + self.paid, abs(self.received - self.paid))


@dataclass(slots=True)
class _Question:
    kind: str
    choices: set
    reason: str
    # At most three candidate excerpts, plus a specifically requested row.
    # A later withdrawal or another question may move the anchor. In that
    # case the parser re-reads only to collect the selected row's own cells.
    samples: dict = field(default_factory=dict)
    first: dict | None = None
    free: dict | None = None
    rows: int = 0
    named_others: int = 0

    def consider(self, record, row, candidates, targets):
        from . import table_import as source
        number = record["record_no"]
        occupied = sign.QUESTION in record["details"]
        if (self.kind, number) in targets or not self.samples or not occupied and len(self.samples) < 3:
            cells = []
            remaining = 8192
            for cell in source._question_cells(row, candidates):
                size = len(json.dumps(cell, ensure_ascii=False).encode("utf-8"))
                if size <= remaining:
                    cells.append(cell)
                    remaining -= size
            self.samples[number] = cells

    def select(self, record, reserved=False):
        if self.first is None:
            self.first = record
        if self.free is None and not reserved and sign.QUESTION not in record["details"]:
            self.free = record

    def put(self, header):
        record = self.free or self.first
        details = record["details"]
        key = sign.QUESTION if self.free else ALSO_OWNER if self.kind == "account" else ALSO_SCALE
        cells = self.samples[record["record_no"]]
        # Match the package's question budget. Preserve each included cell whole.
        text = sign.question(self.choices, cells, self.reason, field=self.kind, table=header)
        while cells and len(text.encode("utf-8")) > 8192:
            cells.pop()
            text = sign.question(self.choices, cells, self.reason, field=self.kind, table=header)
        details[key] = text


def _amounts(row, candidates):
    from . import table_import as source
    return [source._text(source._value(row, item)) for field in ("amount", "income_amt", "expense_amt")
            for item in candidates.get(field, ()) if item.get("index") is not None]


def _in_yuan(row, candidates):
    """Whether an amount of the row writes its own unit, which no question of the table is about."""
    return any(re.search(r"[元圆圓]\s*$", value) for value in _amounts(row, candidates))


def _asked_of(issue, header, candidates, scales, declarations):
    """Whether what ``scale_issue`` asks of a sheet is asked of this row: its amounts name no unit, and nothing else states one."""
    from . import table_import as source
    if source._names_a_unit(candidates):
        return False
    # A caption with unread words belongs only to rows using that
    # declaration. Another section can have its own explicit scale.
    positions = {claim[0] for claim in declarations.get((header, 0), ())}
    if scales and scales.claim and not supersedes(scales, header, declarations):
        positions.add(scales.claim[3])
    return not positions or issue[0] in positions


def _of_group(row, candidates, groups):
    """Whether a row is of an account and currency (``[account, the currency written or ""]``) whose payments a total adds up."""
    from . import table_import as source
    written = source._written_currency(row, candidates)
    currency = written if not written or written in source._ISO_CURRENCIES else "CNY"   # a code of the bank's own, as the table reads it
    own = {structure.number_key(text) for field in ("self_account", "self_card") for item in candidates.get(field, ())
           if (text := source._text(source._value(row, item)))}
    return any(code == currency and (not own or not account or structure.number_key(account) in own) for account, code in groups)


class Questions:
    """Keep membership on the plan's own records. Never hold a second list of rows or their texts."""

    def __init__(self, sheets, readings, member_path, resolved, targets):
        self.owners, self.scales = {}, {}
        # Only numbers that could have come from a name need witnesses.
        self.names = {item["value"] for name in [structure.source_name(), *(s["name"] for s in sheets)]
                      for item in structure.named_accounts(name) if not item["masked"] and not item["doubtful"]}
        self.totals = {}
        self.targets = targets
        self.given, self.unbound = {}, {}
        self.given_units = {}   # {(member, header, unit): the statements on units with this one in place of the one asked about}
        self.readings, self.expected = readings, {}
        if readings and readings.table_accounts:
            from .table_import import ModelColumnError
            local = {member_path(sheet["path"]): sheet["path"] for sheet in sheets}
            for (path, header, *scope), answer in readings.table_accounts.items():
                if path not in local:
                    continue
                place = local[path], header
                if not scope and resolved is None:
                    # Old callers give only the header. Locate its actual
                    # question before replay, never infer a scope from a name.
                    self.unbound[place] = answer
                    continue
                if scope:
                    if (len(scope) != 2 or not isinstance(scope[0], str) or not _OWNER_SCOPE.fullmatch(scope[0])
                            or not scope[0].startswith(f"{header}/") or type(scope[1]) is not int or scope[1] <= header):
                        raise ModelColumnError("本方账号问题的原表区已变化，请刷新后核对")
                    value = scope[0].split("/", 1)[1]
                    self.expected[(*place, value, scope[1])] = (path, header, *scope)
                else:
                    value = resolved.get(place)
                if value:
                    key = self._key(*place, value)
                    if key in self.given or answer not in ("statement", "dealings"):
                        raise ModelColumnError("原表同一账号有多项答复，请重新核对")
                    self.given[key] = answer

    @staticmethod
    def _key(path, header, scope):
        if scope.startswith("file/"):
            return None, None, scope
        return path, None if scope.startswith("sheet/") else header, scope

    def owner(self, path, headers, above, columns, book, result, row):
        """Identify where this payment took its own number, independently of its direction."""
        from . import owed_tables, table_import as source
        if not headers or not book or not result or not result.get("self_account"):
            return None
        pair = next((item["own_pair"] for item in columns.get("trade_time", ()) if "own_pair" in item), None)
        cell = above["cell"] if above else {}
        if pair:
            kind = "pair" if pair is True else "unsaid"
        elif source._of_an_unsaid_label(above):
            kind = "runs_on" if any(item.get("unsaid_label") == source._BALANCE_RUNS_ON
                                    for item in above["candidates"]["self_account"]) else "label"
        elif named := source._of_a_name(above):
            if structure.number_key(result["self_account"]) != named:
                return None
            kind = "sheet" if above["source"] == "工作表名" else "file"
        elif owed_tables.another_account(book) and not any(
                item.get("index") is not None for name in ("self_account", "self_card") for item in columns.get(name, ())):
            kind = "above"
        else:
            return None
        origin = cell["value"] if kind in ("file", "sheet") else cell.get("row", 0)
        scope = f"{kind}/{origin}"
        if self.expected and (answer := self.expected.pop((path, headers[-1], scope, row), None)):
            # A file-wide answer can remove earlier rows, but its own
            # physical member, header and declaration must still be seen.
            self.readings.met.add(("owner", answer))
        return self._key(path, headers[-1], scope)

    def account(self, record, key, header, row, candidates, result):
        if key is None:
            if (self.names and result and result.get("self_account")
                    and (number := structure.number_key(result["self_account"])) in self.names):
                record["_stated_number"] = number
            return
        if key in self.given:
            return
        kind, _ = key[2].split("/")
        if key not in self.owners:
            self.owners[key] = _Question("account", {"statement", "dealings"}, _owner_reason(kind))
        ask = self.owners[key]
        record[OWNER] = key, header
        if kind == "above" and result.get("payer_account") and result.get("payee_account"):
            record["_other_named"] = True
        ask.consider(record, row, candidates, self.targets)

    def stated_unit(self, scales, declarations, path, header, number, row, candidates, issue):
        """(the statements on units for a row whose table the user gave a unit, that unit or None for a row with its own), or
        None where the answer is not about the row. Each reading decides that anew, also for a row that waits for something else."""
        from . import table_import as source
        from .table_movement_units import stated
        if not (self.readings and self.readings.table_units):
            return None
        key = source._member_path(path), header
        if (told := self.readings.table_units.get(key)) is None:
            return None
        self.readings.met.add(("scale", key))
        word, groups = told
        if not issue or not _asked_of(issue, header, candidates, scales, declarations):
            return None
        if issue[0] == "total" and not _of_group(row, candidates, groups):
            return None
        word, own = ("元", True) if _in_yuan(row, candidates) else (word, False)
        if (path, header, word) not in self.given_units:
            self.given_units[path, header, word] = stated(declarations, header, issue[0], word, UNITS[word])
        return self.given_units[path, header, word], None if own else word

    def unit(self, record, header, row, candidates, result, issue, scales, declarations):
        if not issue or self.readings and (record["member_path"], header) in self.readings.table_units:
            return
        kind, unit, reason = issue
        key = record["member_path"], header
        if record["disposition"] != "accepted":
            if kind == "total" and key not in self.totals and (note := _total(row, record["source_row"])):
                self.totals[key] = note
            return
        if not header or not result:
            return
        if kind == "total" and (prior := self.totals.pop((record["member_path"], None), None)):
            self.totals.setdefault(key, prior)
        if not _asked_of(issue, header, candidates, scales, declarations):
            return
        # An original cell can state its own unit. A balance, summary or
        # another money column is not an unlabelled transaction amount.
        if _in_yuan(row, candidates):
            return
        values = _amounts(row, candidates)
        if kind == "total" and not any(re.fullmatch(r"[-+]?\d+(?:\.\d+)?", raw := value.replace(",", "").lstrip("¥￥"))
                                       and Decimal(raw).copy_abs() == result["amount"] for value in values):
            return
        if kind == "total":
            record["_scale_amount"] = result
        if key not in self.scales:
            self.scales[key] = _Question("unit", {"元", unit}, reason)
        self.scales[key].consider(record, row, candidates, self.targets)
        record[SCALE] = key

    def _check_totals(self, records):
        """The caption scanner finds possible totals even in non-money columns. Require the actual booked side or balance."""
        amounts = defaultdict(_Amounts)
        with localcontext() as context:
            context.prec = 50
            for record in records:
                if row := record.pop("_scale_amount", None):
                    group = record[SCALE], row["self_account"], row["currency"]
                    if record["disposition"] == "accepted":
                        amounts[group].add(row)
                    record["_scale_group"] = group
            matched = set()
            for group, sums in amounts.items():
                if (note := self.totals.get(group[0])) and sums.matches(*note[:2]):
                    ask = self.scales[group[0]]
                    ask.choices, ask.reason = {"元", note[2]}, note[3]
                    matched.add(group)
        for record in records:
            if (group := record.pop("_scale_group", None)) and group not in matched:
                record.pop(SCALE)

    def finish(self, records):
        """Choose each question from surviving rows only. Return any missing sample positions for one bounded replay."""
        from . import statement_evidence
        from .table_import import ModelColumnError
        if self.expected:
            raise ModelColumnError("本方账号问题的原行已变化，请刷新后核对")
        if not (self.owners or self.scales or self.names or self.unbound):
            return None, set()
        if any(not ask.reason for ask in self.scales.values()):
            self._check_totals(records)
        stated = set()
        for record in records:
            number = record.pop("_stated_number", None)
            if record["disposition"] != "accepted":
                continue
            if number:
                stated.add(number)
            if SCALE in record:
                self.scales[record[SCALE]].select(record)
            if OWNER in record:
                ask = self.owners[record[OWNER][0]]
                ask.rows += 1
                ask.named_others += record.pop("_other_named", False)
        missing, resolved = set(), {}
        for key, ask in self.scales.items():
            if ask.first is not None:
                statement_evidence.observed()
                if (number := (ask.free or ask.first)["record_no"]) in ask.samples:
                    ask.put(key[1])
                else:
                    missing.add((ask.kind, number))
        for record in records:
            if record["disposition"] != "accepted":
                continue
            if SCALE in record:
                record["details"][SCALE] = str(record[SCALE][1])
            if OWNER not in record:
                continue
            key = record[OWNER][0]
            ask = self.owners[key]
            kind, origin = key[2].split("/")
            if ((kind in ("file", "sheet") and origin in stated)
                    or ask.named_others * 2 >= ask.rows):
                continue
            ask.select(record, reserved=("unit", record["record_no"]) in missing)
        for key, ask in self.owners.items():
            if (record := ask.free or ask.first) is None:
                continue
            header = record[OWNER][1]
            place = record["member_path"], header
            if place in self.unbound and resolved.setdefault(place, key[2]) != key[2]:
                raise ModelColumnError("本表有多项账号疑问，须指定原行")
            if (number := record["record_no"]) in ask.samples:
                ask.put(header)
            else:
                missing.add((ask.kind, number))
        if self.unbound.keys() != resolved.keys():
            raise ModelColumnError("本方账号问题的原表区已变化，请重新核对")
        for record in records:
            record.pop(SCALE, None)
            record.pop("_other_named", None)
            if (member := record.pop(OWNER, None)) and record["disposition"] == "accepted":
                key, header = member
                asked = self.owners[key]
                if (anchor := asked.free or asked.first) is None:
                    continue
                details = record["details"]
                details[OWNER] = f"{header}/{key[2]}"
                if (anchor is not record and anchor["member_path"] == record["member_path"]
                        and anchor["details"].get(OWNER, "").startswith(f"{header}/")
                        and sign.QUESTION not in details and asked.free):
                    details.setdefault(sign.DIRECTION_ASKED_BY, str(anchor["source_row"]))
        return resolved or None, missing
