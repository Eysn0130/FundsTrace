"""Source-only column roles and their physical row references."""
import json
import re
from os.path import commonprefix
from . import table_import as parser

PLACE = "reported_transaction_place"
DIRECTION_COLUMN = "reported_direction_column"
CHOICES = "_source_column_edits_v1"
DETAIL = "source_column_use"
SCOPE = "source_use_region"
TEXT_POLICY = "_transaction_text_columns_v1"
TEXT_DETAIL = "source_text_bindings"
TEXT_FIELDS = ("summary", "channel")
# "joined": a further summary or channel column whose text follows the first
# one ("rule"/"manual") in column order, joined by JOIN_SEPARATOR (F54).
TEXT_STATES = {"rule", "manual", "joined", "retained", "excluded", "pending", "corroborating"}
JOIN_SEPARATOR = "；"
# The cell reading (table_import.CELL_READING_VERSION) that writes joined bindings.
JOINED_CELL_READING = 6


def joined(fields):
    """Whether read_text_detail's ``fields`` join a further column."""
    return any(state == "joined" for group in fields.values() for _, state in group)
TEXT_DETAIL_LIMIT = 8192


class TransactionTextColumns:
    """Bind optional text within the parser's established physical regions."""

    def __init__(self, edits):
        self.edits = {}
        for item in edits or ():
            key = (item["member_path"], item["header_row"])
            coordinates = self.edits.setdefault(key, {})
            if item["column"] in coordinates:
                raise parser.TableImportError("同一原列只接受一个用途选择")
            coordinates[item["column"]] = item
        self.regions = {}

    def observe(self, member, header_row, headers, labels, candidates, mapping, profile,
                number, row, result, details):
        key = (member, header_row)
        if key not in self.regions:
            self.regions[key] = self._region(key, headers, labels, candidates, mapping, profile)
        region = self.regions[key]
        if not region or len(row) != len(headers):
            return
        if len(region["source_rows"]) < 10:
            region["source_rows"].append(number)
        region["aligned_count"] += 1
        bindings = {}
        values = {}
        for field, group in region["groups"].items():
            columns, primary, edits = group
            eligible = [n for n in columns if not (n in edits and not edits[n]["fields"])]
            if primary is None and parser.cell_readings_on():
                # Every summary or channel column joins its field in column
                # order, as a commit without the layout revision reads them
                # (maintainer list F54): the first text "rule", each further
                # text "joined", a repeated text "corroborating", an unreadable
                # cell (an error, a formula without a stored result) "pending".
                texts = {n: parser._text_field_cell(row[n - 1]) for n in eligible}
                joined = list(dict.fromkeys(text for text in texts.values() if text))
                values[field] = JOIN_SEPARATOR.join(joined)
                if len(joined) > 1:
                    parser._read_spelling(6)  # these columns were held as a conflict before
                bindings[field], first = [], {}
                for n in columns:
                    text = texts.get(n)
                    if n not in eligible:
                        state = "excluded"
                    elif text is None:
                        state = "pending"
                        region["columns"][n - 1]["status"] = "conflict"
                    elif not text:
                        state = "retained"
                    elif text in first:
                        state = "corroborating"
                    else:
                        state = ("manual" if n in edits or len(eligible) != len(columns) else "rule") if not first else "joined"
                        first[text] = n
                    bindings[field].append([n, state])
                continue
            if parser.cell_readings_on():
                texts = {n: parser._text_field_cell(row[n - 1]) for n in eligible}
            else:
                # The historical reading: an Excel error or a formula cell is not read.
                texts = {n: None if parser._literal_tier_cell(row[n - 1]) is None
                         and isinstance(row[n - 1], (parser._XlsxError, parser._WorkbookValue))
                         else parser._text(row[n - 1]) for n in eligible}
            available = {n: text for n, text in texts.items() if text}
            unknown = None in texts.values()
            conflict = primary not in available and (unknown or len(set(available.values())) > 1)
            chosen = ()
            if not conflict:
                chosen = (primary,) if primary in available else tuple(available)[:1]
            values[field] = available.get(chosen[0], "") if chosen else ""
            bindings[field] = []
            for n in columns:
                if n not in eligible:
                    state = "excluded"
                elif conflict:
                    state = "pending"
                    region["columns"][n - 1]["status"] = "conflict"
                elif n in chosen:
                    state = "manual" if n in edits or len(eligible) != len(columns) else "rule"
                elif n in available and available[n] == values[field]:
                    state = "corroborating"
                else:
                    state = "retained"
                bindings[field].append([n, state])
        if result is not None:
            result.update(values)
            details["flow_sha256"] = parser.flow_digest(result)
        metadata = {"header_row": header_row, "fields": bindings}
        if any(state == "joined" for group in bindings.values() for _, state in group):
            metadata["separator"] = JOIN_SEPARATOR
        details[TEXT_DETAIL] = json.dumps(metadata, ensure_ascii=False, separators=(",", ":"))
        if ledger := details.get("source_ledger_evidence"):
            entry = json.loads(ledger)
            entry["row"].update(values)
            details["source_ledger_evidence"] = json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def _region(self, key, headers, labels, candidates, mapping, profile):
        edits = self.edits.get(key, {})
        # The single-column API can still pin a role. If this caller also
        # supplied physical edits, validate them against the unfiltered roles.
        original = parser._region(headers, None, None, strict=True, profile=profile)[0] if mapping and edits else candidates
        groups = {}
        used = set()
        columns = [{"index": n, "heading": parser._text(header), "label": labels[n - 1], "fields": [],
                    "options": [], "primary": False, "method": "", "status": "preserve"}
                   for n, header in enumerate(headers, 1)]
        for field, items in candidates.items():
            for item in items:
                column = columns[item["index"]]
                column["fields"].append(field)
                column.update(method="rule", status="mapped")
        for field in TEXT_FIELDS:
            positions = sorted({item["index"] + 1 for item in original.get(field, ())
                                if item.get("source_text_role") != "remark"})
            if len(positions) < 2 or mapping and field in mapping and not edits.keys() & set(positions):
                continue
            selections = {n: edits[n] for n in positions if n in edits}
            primary = None
            for n in positions:
                item = selections.get(n)
                if item is not None:
                    if item["fields"] not in ([], [field]) or (
                            item["primary"] is not None and (primary is not None or item["primary"] != field
                                                            or item["fields"] != [field])):
                        raise parser.TableImportError("原列用途或主用列超出当前表区的已核职责")
                    if item["primary"]:
                        primary = n
                column = columns[n - 1]
                column.update(fields=item["fields"] if item is not None else [field], options=[field],
                              primary=bool(item and item["primary"]), method="manual" if item is not None else "rule",
                              status="preserve" if item is not None and not item["fields"] else "mapped")
            groups[field] = positions, primary, selections
            used.update(selections)
        if used != edits.keys():
            raise parser.TableImportError("原列与当前来源表区的说明字段不符")
        return {"member_path": key[0], "header_row": key[1], "columns": columns, "groups": groups,
                "source_rows": [], "aligned_count": 0} if groups else None

    def finish(self, plan):
        regions = {key: value for key, value in self.regions.items() if value and value["aligned_count"]}
        if self.edits.keys() - regions.keys():
            raise parser.TableImportError("原列用途超出当前来源的已核物理表区")
        if regions:
            plan[TEXT_POLICY] = True
            plan["column_regions"] = [{k: v for k, v in region.items() if k != "groups"} for region in regions.values()]


def read_text_detail(value, source_row):
    if len(value.encode("utf-8")) > TEXT_DETAIL_LIMIT:
        raise ValueError("说明原列证据超出范围")
    metadata = json.loads(value)
    head, fields = metadata["header_row"], metadata["fields"]
    if (set(metadata) - {"separator"} != {"header_row", "fields"}
            or type(head) is not int or not 1 <= head < source_row
            or type(fields) is not dict or not fields or not fields.keys() <= set(TEXT_FIELDS)):
        raise ValueError("说明原列证据与记录不符")
    seen, joins = set(), False
    for group in fields.values():
        chosen = 0
        if type(group) is not list or not 2 <= len(group) <= parser.MAX_COLUMNS:
            raise ValueError("说明原列证据结构不符")
        for column, state in group:
            if (type(column) is not int or not 1 <= column <= parser.MAX_COLUMNS
                    or column in seen or type(state) is not str or state not in TEXT_STATES):
                raise ValueError("说明原列证据位置不符")
            seen.add(column)
            chosen += state in {"rule", "manual"}
            if state == "joined":
                # A joined column follows the one adopted first, in column order.
                if chosen != 1:
                    raise ValueError("拼接的说明原格须接在首个采用的原格之后")
                joins = True
        if chosen > 1:
            raise ValueError("说明字段只能采用一个原格")
    if joins != ("separator" in metadata) or metadata.get("separator", JOIN_SEPARATOR) != JOIN_SEPARATOR:
        raise ValueError("说明原列的拼接依据不符")
    return head, fields


def text_evidence(value, source_row, cells, *, physical_scope=None):
    head, fields = read_text_detail(value, source_row)
    for field, group in fields.items():
        for column, state in group:
            if (physical_scope and head == physical_scope[0] and len(cells) < column <= physical_scope[1]
                    and state in {"retained", "excluded", "pending"}):
                # An omitted optional tail slot has no original value.
                continue
            cell = cells[column - 1]
            if cell.get("header_row") != head or cell["column"] != column:
                raise ValueError("说明原格超出当前表区")
            if physical_scope and head == physical_scope[0] and not cell.get("present", True):
                if state in {"retained", "excluded", "pending"}:
                    continue
                raise ValueError("已采用的说明原格未在原件中留存")
            if state == "excluded":
                cell["fields"] = [role for role in cell["fields"] if role != field]
            elif field not in cell["fields"]:
                cell["fields"] = [*cell["fields"], field]
            yield {"role": field, "column": cell["header"], "column_index": column,
                   "raw": cell["value"], "selection": state}


def head_is_proved(head):
    roles = parser._candidates(head, parser.VOUCHER_REFERENCE_PROFILE)
    if any(cell and (parser._time(cell) or cell.strip().isdecimal()) for cell in head):
        return False
    return bool(roles.get("trade_time") and (
        any(roles.get(key) for key in ("amount", "income_amt", "expense_amt"))
        or all(roles.get(key) for key in ("payer_account", "payee_account", "direction"))
    ))


def aligned_direction_column(records):
    """Recognize a source direction column without admitting a money schema."""
    if len(records) < 3:
        return None
    from .retained_directions import DirectionRegion, _MARKER_ONLY, _movement, _typed_roles

    head, *body = records
    if any(cell and (parser._time(cell) or cell.strip().isdecimal()) for cell in head):
        return None
    roles = parser._candidates(head, parser.VOUCHER_REFERENCE_PROFILE)
    direction = DirectionRegion(head, roles).column
    clocks = _typed_roles(roles, "trade_time")
    balances = _typed_roles(roles, "balance") | {i for i, label in enumerate(head) if parser._norm(label) == "本次余额"}
    if direction is None or not clocks or not balances or {direction} & (clocks | balances):
        return None
    for row in body:
        if len(row) != len(head) or not (
                (marker := parser._enum(row[direction])) in _MARKER_ONLY or _movement(marker)):
            return None
        if (not any(parser._time(row[i]) is not None and not parser._date_only(row[i]) for i in clocks)
                or not any(parser._money(row[i], {"factor": 1})[0] is not None for i in balances)):
            return None
    return direction + 1


def _other_table_heading(labels):
    """Coherent headers naming the *other* table, with an explicit scope.
    A mention of another table in one remark does not close the region.
    """
    fields = [parser._norm(label) for label in labels if label]
    qualified = [s.removesuffix("(仅适用本表)") for s in fields]
    if len(fields)<2 or qualified==fields or len(set(qualified))!=len(fields):
        return False
    prefix = commonprefix(qualified)
    return (prefix.startswith("另表") and len(prefix)>2
            and all(re.fullmatch(r"[\w]{1,64}", s) and len(s)>len(prefix) for s in qualified)
            and any(s.endswith(("序号","编号")) for s in qualified))


def _confirmed_next_layout(head, first):
    """Alternative positive boundary: a complete typed header *and* a
    source record independently anchored under that different set of fields.
    A few header-like words in otherwise unplaced material are insufficient.
    """
    if len(first) != len(head) or not all(head) or len(set(head)) != len(head):
        return False
    profile = parser.VOUCHER_REFERENCE_PROFILE
    roles = parser._candidates(head, profile)
    if not parser._shape(roles, profile):
        return False
    known = {item["index"] for items in roles.values() for item in items}
    if known != set(range(len(head))):
        return False
    clocks = roles.get("trade_time", ())
    amounts = [item for field in ("amount","income_amt","expense_amt") for item in roles.get(field, ())]
    accounts = [item for field in ("self_account","payer_account","payee_account") for item in roles.get(field, ())]
    return (any(parser._time(first[item["index"]]) for item in clocks)
            and any(parser._money(first[item["index"]], item)[0] is not None for item in amounts)
            and any(parser._endpoint_state(first[item["index"]]) == "原报实值" for item in accounts))


def _transaction_region(head, body, directions=None):
    """Bind a contiguous run of corroborated rows under this physical header."""
    from . import table_archive

    profile = parser.VOUCHER_REFERENCE_PROFILE
    roles = parser._candidates(head, profile)
    quantities = [item for field in ("amount", "income_amt", "expense_amt") for item in roles.get(field, ())]
    layouts = {}
    parser._remember_layout(layouts, roles)
    aligned = set()
    last = 1
    place_scope = True
    data_open = True
    for position, row in enumerate(body, 2):
        labels = [cell.strip() for cell in row]
        if not any(labels):
            continue
        native_role, _ = table_archive._auxiliary_role(labels, table_archive.SOURCE_CONTRACT_EVIDENCE_PROFILE)
        heading = head_is_proved(row) or parser._unmistakable_header(row, profile, layouts)
        overlap = parser._overlapping_header(row, roles, profile)
        if directions is None:
            if native_role or heading or overlap or len(row) != len(head):
                break
        else:
            refs, timed = directions.physical_notes(position, row)
            # A registered header stops the evidence range. A mixed or
            # ambiguous row only closes data admission; keep testing actual
            # physical references while the source boundary is unresolved.
            if labels == head:
                break
            if not (refs or timed):
                if native_role or _other_table_heading(labels):
                    break
                if heading and not overlap and position - 1 < len(body):
                    if _confirmed_next_layout(labels, body[position-1]):
                        break
            directions.remember(refs, timed, data_open and not heading and not overlap)
            if heading or overlap:
                data_open = False
            if not data_open:
                directions.unplaced_notes(position, row, timed)
                continue
            if len(row) != len(head):
                if not directions.record(position, row):
                    directions.unplaced_notes(position, row, timed)
                    data_open = False
                place_scope = False
                continue
        clock = any(parser._time(parser._value(row, item)) is not None for item in roles.get("trade_time", ()))
        if directions is not None:
            quantity = any(directions.source_quantity(parser._value(row, item), item) for item in quantities)
        else:
            quantity = any(parser._money(parser._value(row, item), item)[0] is not None for item in quantities)
        endpoints = all(any(parser._endpoint_state(parser._value(row, item)) == "原报实值"
                            for item in roles.get(field, ())) for field in ("payer_account", "payee_account"))
        if not (clock and quantity or endpoints and (clock or quantity)):
            if directions is not None:
                directions.unplaced_notes(position, row, timed)
            if directions is not None and directions.continues_after_note(position, row, refs):
                place_scope = False
                continue
            if directions is None:
                break
            data_open = False
            continue
        if place_scope:
            aligned.add(position)
            last = position
        if directions is not None:
            directions.record(position, row)
    return last, aligned


class SourceColumns:
    def __init__(self, sheet, edits, *, report_direction=False, direction_rows=False, declared_codes=False,
                 aligned_direction=False):
        self.head, *body = sheet["rows"]
        aligned_column = aligned_direction_column(sheet["rows"]) if aligned_direction else None
        self.header_row = 1 if aligned_column or head_is_proved(self.head) else None
        self.path = sheet["path"]
        self.columns = [index for index, text in enumerate(self.head, 1)
                        if self.header_row and not aligned_direction and parser._norm(text) == "交易发生地"]
        self.direction = aligned_column
        self.direction_rows = None
        if self.header_row and report_direction:
            profile = parser.VOUCHER_REFERENCE_PROFILE
            roles = parser._candidates(self.head, profile)
            directions = roles.get("direction", ())
            competing, _ = parser.direction_alternative_columns(self.head, profile, roles)
            if (len(directions) == 1 and not competing
                    and not any(parser.table_direction_recheck.is_heading(text) for text in self.head)):
                self.direction = directions[0]["index"] + 1
        if self.header_row and direction_rows:
            from .retained_directions import DirectionRegion

            directions = DirectionRegion(self.head, parser._candidates(self.head, parser.VOUCHER_REFERENCE_PROFILE),
                                         declared_codes=declared_codes)
            directions.anchor_section(body)
            self.direction = None if directions.column is None else directions.column + 1
            self.direction_rows = directions if self.direction is not None else None
        if aligned_column:
            self.last, self.aligned = len(sheet["rows"]), set(range(2, len(sheet["rows"]) + 1))
        else:
            self.last, self.aligned = (_transaction_region(self.head, body, self.direction_rows)
                                       if self.columns or self.direction else (1, set()))
        if self.direction_rows:
            self.direction_rows.finish()
        if not self.aligned and not (self.direction_rows and self.direction_rows.records):
            self.direction = None
            self.direction_rows = None
        self.edits = {}
        self.primary = None
        self.disputed = set()
        self.adopted = set()
        for item in edits or ():
            column = item["column"]
            if (item["member_path"] != self.path or item["header_row"] != self.header_row
                    or column not in self.columns or not self.aligned or column in self.edits
                    or item["fields"] not in ([], [PLACE])
                    or item["primary"] is not None and (self.primary is not None
                        or len(self.columns) < 2 or item["fields"] != [PLACE] or item["primary"] != PLACE)):
                raise parser.TableImportError("请从本次原表区选择有原位置证据的字段")
            self.edits[column] = item
            if item["primary"] is not None:
                self.primary = column

    def annotate(self, number, row, details):
        aligned = number in self.aligned
        evidence = self._place_evidence(number, row, details) if aligned and self.columns else []
        if self.direction_rows is not None:
            direction = self.direction_rows.annotate(number, row, details)
            if direction is not None:
                evidence.append(direction)
        elif self.direction is not None and aligned:
            column = self.direction
            evidence.append({"field": "direction", "role": "direction", "column": self.head[column - 1],
                             "column_index": column, "raw": row[column - 1]})
            statement = f"R{number}C{column} 按原报收付标志保存。本账实际进出及资金条件待核。"
            details["reason"] = details["reason"] + statement if self.columns else statement
        if not evidence:
            return
        encoded = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode('utf-8')) <= 2048:
            details["source_field_evidence"] = encoded
        else:
            details["source_field_evidence_limited"] = "true"

    def _place_evidence(self, number, row, details):
        available = {column: row[column - 1] for column in self.columns if row[column - 1].strip()}
        eligible = [column for column in available
                    if column not in self.edits or self.edits[column]["fields"]]
        conflict = len(set(available.values())) > 1
        if self.primary is not None:
            selected = self.primary if self.primary in available else None
        elif conflict and eligible:
            selected = None
            self.disputed.update(available)
        else:
            selected = next(iter(eligible), None)
        method = ('manual' if selected in self.edits else 'rule') if selected is not None else None
        state = {'region': [self.header_row, self.last], 'columns': self.columns, 'selected': selected, 'method': method,
                 'pending': bool(conflict and eligible and self.primary is None)}
        details[DETAIL] = json.dumps(state, separators=(",", ":"))
        if selected is not None:
            self.adopted.add(selected)
            label = "手动指定" if method == "manual" else "按原报字段"
            details["reason"] = f"原第 {number} 行第 {selected} 列{label}为原报交易发生地。"
        elif state['pending']:
            details["reason"] = "同一原行的原报交易发生地有不同原值，等待指定主用列。"
        else:
            details["reason"] = "原报交易发生地原格保留，本行用途未采用。"
        evidence = []
        for column in self.columns:
            value = row[column - 1]
            if column == selected:
                selection = method
            elif state['pending'] and column in available:
                selection = "pending"
            elif selected and value == row[selected - 1] and column not in self.edits:
                selection = "corroborating"
            else:
                selection = "retained"
            evidence.append({"field": PLACE, "role": PLACE, "column": self.head[column - 1].strip(),
                             "column_index": column, "raw": value, "selection": selection})
        return evidence

    def region(self, labels):
        columns = []
        for index, heading in enumerate(self.head, 1):
            certified = index in self.columns and bool(self.aligned)
            edit = self.edits.get(index)
            if index == self.direction:
                fields = ["direction"]
            else:
                fields = edit["fields"] if edit is not None else [PLACE] if certified else []
            columns.append({"index": index, "heading": heading, "label": labels[index - 1], "fields": fields,
                            "options": [PLACE] if certified else [], "primary": self.primary == index,
                            "method": "manual" if edit is not None else "rule" if fields else "",
                            "status": "conflict" if index in self.disputed else "mapped" if fields else "preserve"})
        supported = self.aligned
        if self.direction_rows is not None:
            supported = supported | {n for n, detail in self.direction_rows.records.items()
                                     if len(detail["possible_columns"]) == 1 and not detail["possible_missing"]}
        return {"member_path": self.path, "header_row": self.header_row, "columns": columns,
                "source_rows": sorted(supported)[:10], "aligned_count": len(supported)}


def read_detail(value, maximum):
    """Read source-only scope metadata without trusting a financial projection."""
    if not value:
        return None
    out = json.loads(value)
    if not isinstance(out, dict) or set(out) != {"region", "columns", "selected", "method", "pending"}:
        raise ValueError("source column evidence shape")
    region = out["region"]
    columns, selected, method, pending = (out[key] for key in ("columns", "selected", "method", "pending"))
    if (not isinstance(region, list) or len(region) != 2 or any(type(n) is not int for n in region)
            or region[0] != 1 or not 2 <= region[1] <= parser.MAX_RECORDS
            or not isinstance(columns, list) or not columns or any(type(c) is not int or not 1 <= c <= maximum for c in columns)
            or columns != sorted(set(columns)) or type(pending) is not bool
            or selected is not None and (type(selected) is not int or selected not in columns
                                         or method not in ('rule', 'manual') or pending)
            or selected is None and method is not None):
        raise ValueError("source column evidence scope")
    return out
