"""Original positions and reported directions in a retained, non-financial CSV."""
import json
import re
import unicodedata

from . import table_import as parser
from . import table_source_roles


DETAIL = "reported_direction_row"
SCOPE = "reported_direction_region"
ORDINARY_CODES_KEY = "_reported_direction_codes_v1"
BOOK_REVIEW = "current_reported_book_direction"
_PROFILE = parser.VOUCHER_REFERENCE_PROFILE
_DECLARATION = re.compile(r"([\u4e00-\u9fff]+)\s*(.*)")
_CODE_ENTRY = re.compile(r"""(["'‘“]?)([CD])(["'’”]?)\s*[:=‐‑–—-]\s*([借贷])""")
_LABELED_MARKER = re.compile(r"([cd])\s*:\s*([借贷])")
_CLOSING_QUOTE = {"": "", "'": "'", '"': '"', "‘": "’", "“": "”"}
_MARKER_ONLY = {"c", "d", "cr", "dr", "credit", "debit", "crdt", "dbit", "借", "贷", "借方", "贷方", "借记", "贷记"}
_QUANTITY = ("amount", "income_amt", "expense_amt")
_MONEY = (*_QUANTITY, "balance", "balance_before")
_DIRECTION_NAMES = parser._ALIASES["direction"] | parser._FINANCIAL_ALIASES["direction"] | parser._DIRECTION_HEADERS | {"方向"}
_SCOPE_HEADING = re.compile(
    r"(.+?)(?:(?:所属|所指|适用|对应|归属)(?:的)?(?:银行)?(?:账号|帐号|账户|帐户)|"
    r"(?:所属|所指|适用|对应|归属)?(?:的)?(?:账方|视角|口径))"
)
_NOTE_HEADINGS = parser._ALIASES["summary"] | {"摘要", "备注", "附言", "说明", "交易说明", "交易附言"}
_SCOPE_STATEMENTS = tuple(re.compile(pattern) for pattern in (
    r"(.+?)(?:按|依)(.+?)(?:填写|填列|记录|记载)",
    r"(.+?)以(.+?)为准",
    r"(.+?)(?:仅适用|只适用|适用|指向|属于)(.+)",
    r"(.+?)按(.+?)(?:视角|口径)",
))
_SCOPE_DENIAL = re.compile(r"(.+?)(?:不适用|不指向|不属于).+")
_OWN_TERMS = {"本方", "本账", "本方账号", "本方账户", "本方账方", "本方视角", "本方口径"}
_PEER_TERMS = {side + suffix for side in ("对方", "对手", "对手方", "对端", "交易对方", "交易对手")
               for suffix in ("", "账号", "账户", "账方", "视角", "口径")}
_OWN_BASES = {"source_scope", "explicit_legs", "registered_layout"}
_SCOPE_ISSUES = {"no_binding", "unresolved_scope", "scope_conflict", "leg_conflict"}


def _legend(heading):
    matched = _DECLARATION.fullmatch(unicodedata.normalize("NFKC", heading).strip())
    if matched is None:
        return None
    title, definition = matched.groups()
    title = parser._norm(title)
    if title not in parser._ALIASES["direction"] | parser._FINANCIAL_ALIASES["direction"]:
        return None
    if definition.startswith("(") and definition.endswith(")"):
        definition = definition[1:-1].strip()
    first = _CODE_ENTRY.match(definition)
    if first is None:
        return None
    second = _CODE_ENTRY.fullmatch(definition[first.end():].lstrip(" \t,;|、"))
    if second is None:
        return None
    codes = {}
    for entry in (first, second):
        opening, code, closing, meaning = entry.groups()
        if _CLOSING_QUOTE[opening] != closing:
            return None
        codes[code.lower()] = meaning
    return codes if set(codes) == {"c", "d"} and set(codes.values()) == {"借", "贷"} else None


def _labeled_meaning(marker, legend):
    match = _LABELED_MARKER.fullmatch(marker)
    if match and legend.get(match[1]) == match[2]:
        return match[2]


def _code_description(meaning):
    if meaning:
        return f"原表头说明此码为{meaning}方。"
    return "该原报值与表头码义未能核合。"


def _typed_roles(roles, name):
    return {item["index"] for item in roles.get(name, ())}


def _book_value(value):
    return value.isascii() and value.isdecimal() and bool(value.strip("0"))


def _movement(value):
    if value in _MARKER_ONLY:
        return None
    if value in parser._IN:
        return "in"
    if value in parser._OUT:
        return "out"
    return None


def _marker_name(label):
    return parser._norm(label).removeprefix("原报") in _DIRECTION_NAMES


def _scope_heading(label):
    match = _SCOPE_HEADING.fullmatch(parser._norm(label))
    return match is not None and _marker_name(match[1])


def _scope_statement(value):
    """Recognize a source sentence whose subject is the reported marker."""
    text = value.strip().rstrip("。").replace("：", ":")
    for prefix in ("本行", "本笔", "该笔"):
        if text.startswith(prefix):
            text = text[len(prefix):]
            break
    heading, separator, subject = text.partition(":")
    if separator and _scope_heading(heading):
        return subject.strip()
    predicate = re.fullmatch(r"(.+?)(?:是|为)(.+)", text)
    if predicate is not None and _scope_heading(predicate[1]):
        return predicate[2].strip()
    denied = _SCOPE_DENIAL.fullmatch(text)
    if denied is not None and _marker_name(denied[1]):
        return ""
    for pattern in _SCOPE_STATEMENTS:
        match = pattern.fullmatch(text)
        if match is not None and _marker_name(match[1]):
            return match[2].strip()
    return None


# A subject is attributed only after parsing a complete, direct assertion.
# Keep the unresolved part of a scope-bearing cell as a competing observation.
_SCOPE_WORDS = re.compile(r"借贷|收付|收支|方向|账方|视角|口径|所指账|按.{0,8}(?:本方|对方|对手|本账)")
_RECORD_NOTE = re.compile(r"(?:本行|本笔|本件)?(?:原件|资料|凭据)(?:已归档|已留存|已存档)")
_EXAMPLE = re.compile(r"(?:填写示例|示例|格式示例)[:：]“[^“”]*”")
_STOPS = frozenset("。！？；;\n")
_OPEN = {"“":"”", "‘":"’", "「":"」", "『":"』", '"':'"'}
_OTHER_QUOTATION = re.compile(
    r"(?:(?:柜员|经办人|原表|附注|备注))?(?:转述|引用|摘录)"
    r"(?:另(?:一)?笔|其他|另一条)(?:交易|记录)(?:的)?(?:原话|原文|说明)?[:：]"
    r"“[^“”]+”(?:这段|该段|上述)?(?:引文|引用|原话)(?:仅|只)(?:指|适用于|针对)"
    r"(?:那笔|该笔|上述另笔|该条)(?:记录|交易)"
)


def _clauses(raw, *, stops=_STOPS):
    """Split only at sentence boundaries outside delimited speech; keep offsets."""
    spans = []
    start = 0
    closing = []
    for i, char in enumerate(raw):
        if closing and char == closing[-1]:
            closing.pop()
        elif char in _OPEN:
            closing.append(_OPEN[char])
        elif char in stops and not closing:
            spans.append((start,i))
            start = i+1
    spans.append((start,len(raw)))
    parts = []
    for a,b in spans:
        piece = raw[a:b]
        if value := piece.strip():
            left = a + len(piece) - len(piece.lstrip())
            parts.append((left,left+len(value),value))
    return parts


def _scope_readings(raw, *, dedicated=False):
    if not raw.strip():
        return ()
    pieces = _clauses(raw)
    if not dedicated and not any(_SCOPE_WORDS.search(text) for _,_,text in pieces):
        return ()
    result = []
    for start,end,text in pieces:
        if not dedicated and (_RECORD_NOTE.fullmatch(text) or _EXAMPLE.fullmatch(text)
                              or _OTHER_QUOTATION.fullmatch(text)):
            continue
        quoted = any(c in _OPEN or c in _OPEN.values() for c in text)
        value = None if quoted else _scope_statement(text)
        if value is None and dedicated and not quoted:
            value = text
        result.append((value if value is not None else "",start,end))
    return result


# Row locators are physical addresses, independent of a CSV column mapping.
_ROW_ADDRESS = re.compile(r"(上一行|下一行)|(?:原)?第([1-9][0-9]{0,6})行|(?<![A-Za-z0-9])[Rr]([1-9][0-9]{0,6})(?![0-9])")
_SECTION = re.compile(r"本表|全表|本列|整表|所有行|上笔|上一笔|前笔")
_RANGE = re.compile(r"(?:第|[Rr])?[0-9]+\s*(?:至|到|[-~～])\s*(?:第|[Rr])?[0-9]+(?:行|\b)")


def _address(match, number):
    if match[1]:
        return number + (-1 if match[1] == "上一行" else 1)
    return int(match[2] or match[3])


def _exact_source_clock(value):
    # An original literal at a declared, fixed second precision. Mixed
    # formats or missing positions cannot exclude another target.
    return bool(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", value)
                and parser._time(value) is not None)


def _exclusive_row_statement(text):
    """Only a complete single subject and predicate can rule other rows out."""
    # A bounded reporting caption introduces the statement, not another
    # addressee. Unparsed prefixes, conjunctions and tails remain uncertain.
    _, separator, tail = text.partition("：")
    if separator and text[:text.index(separator)] in {"原件说明", "来源说明", "说明"}:
        text = tail.strip()
    text = text.removeprefix("本表区").removeprefix("本表").removeprefix("对")
    match = _ROW_ADDRESS.match(text)
    if not match:
        return None
    value = _scope_statement(text[match.end():].removeprefix("的"))
    if value in _OWN_TERMS:
        return "own"
    if value in _PEER_TERMS:
        return "peer"
    if value and _book_value(value):
        return "account"
    return None


def _direct_relation(raw):
    claims = [text for _, _, text in _clauses(raw) if not _RECORD_NOTE.fullmatch(text)]
    if len(claims) == 1:
        relation = _exclusive_row_statement(claims[0])
        return relation if relation in {"own","peer"} else None
    return None


def _reference_clauses(raw, number):
    """Yield possible targets, never a data-row or column-role assignment."""
    for start, end, text in _clauses(raw):
        if _EXAMPLE.fullmatch(text) or _OTHER_QUOTATION.fullmatch(text):
            continue
        addresses = list(_ROW_ADDRESS.finditer(text))
        relevant = _SCOPE_WORDS.search(text)
        if not addresses:
            if relevant and (_SECTION.search(text) or _RANGE.search(text)
                             or re.search(r"[0-9]行|第[0-9]", text)):
                yield None, start, end
            continue
        if len(addresses) == 1:
            first = addresses[0]
            subject = text[:first.start()].strip()
            predicate = text[first.end():].removeprefix("的").strip()
            if subject in {"", "本表", "本表区"} and _RECORD_NOTE.fullmatch(predicate):
                continue
            if (subject in {"另表", "另一张表的", "另一份表格的"}
                    and _scope_statement(predicate) in _OWN_TERMS | _PEER_TERMS):
                continue
        if relevant and not _exclusive_row_statement(text):
            # Seeing one address in an open subject does not exclude this row,
            # a second named row, or another row in the same source section.
            yield None, start, end
        for target in sorted({_address(m, number) for m in addresses}):
            yield target, start, end


def _source_values(row, positions, headers, extract):
    """Keep certain readings and actual positions of unresolved alternatives."""
    values, uncertain = [], set()
    for header in headers:
        cells = positions[header]
        found = [(value, cell) for cell in sorted(c for c in cells if c is not None)
                 if (value := extract(row[cell].strip())) is not None]
        if len(cells) == 1:
            values.extend(found)
        else:
            uncertain.update(cell for _, cell in found)
    return values, uncertain


def _account_value(value):
    return value or None


def _book_scope(account, basis, columns):
    return {"account": account, "basis": basis, "columns": sorted({cell + 1 for cell in columns})}


def _placements(width, physical, permits):
    """All physical positions reachable on a complete ordered alignment."""
    missing = width - physical
    if missing < 0:
        return None
    front = [{0}]
    for column in range(width):
        reachable = set()
        for used in front[-1]:
            if column - used < missing:
                reachable.add(used)
            if used < physical and permits(column, used):
                reachable.add(used + 1)
        front.append(reachable)
        if not reachable:
            return None
    if physical not in front[-1]:
        return None
    remaining = {physical}
    positions = []
    for column in range(width - 1, -1, -1):
        available, previous = set(), set()
        for used in front[column]:
            if used in remaining and column - used < missing:
                available.add(None)
                previous.add(used)
            if used + 1 in remaining and permits(column, used):
                available.add(used)
                previous.add(used)
        positions.append(available)
        remaining = previous
    return positions[::-1]


class DirectionRegion:
    def __init__(self, headers, roles, *, declared_codes=False):
        self.headers = headers
        known = _typed_roles(roles, "direction")
        declarations = {idx: legend for idx, head in enumerate(headers) if (legend := _legend(head))}
        alternatives, _ = parser.direction_alternative_columns(headers, _PROFILE, roles)
        choices = known | declarations.keys()
        self.column = (next(iter(choices)) if len(choices) == 1 and not alternatives
                       and not any(parser.table_direction_recheck.is_heading(head) for head in headers) else None)
        self.legend = declarations.get(self.column, {})
        self.declared_codes = declared_codes and bool(self.legend)
        self.currency = _typed_roles(roles, "currency")
        self.clock = _typed_roles(roles, "trade_time")
        self.quantities = set().union(*(_typed_roles(roles, role) for role in _QUANTITY))
        self.money = self.quantities | _typed_roles(roles, "balance") | _typed_roles(roles, "balance_before")
        # The source-only reader has not decorated these candidates the way
        # the financial region reader does. Supply the original field names
        # before distinguishing a bank-account column from a card column.
        parties = {name: [{**item, "source_name": headers[item["index"]]} for item in fields]
                   for name, fields in roles.items() if name in parser.ACCOUNT_CARD_FIELDS}
        accounts = {party: {item["index"] for item in parser._endpoint_groups(parties, party)["银行账号"]}
                    for party in ("self", "counter", "payer", "payee")}
        self.owners = {i for i in accounts["self"]
                       if not table_source_roles.query_condition(headers[i]) and "查询" not in parser._norm(headers[i])}
        self.peers, self.payers, self.payees = (accounts[name] for name in ("counter", "payer", "payee"))
        labels = [parser._norm(header) for header in headers]
        self.scope_columns = {index for index, label in enumerate(labels) if _scope_heading(label)}
        self.note_columns = {index for index, label in enumerate(labels) if label in _NOTE_HEADINGS}
        # Reuse the complete, existing explicit-own transaction layout. A
        # generic "交易账号" heading alone supplies no marker viewpoint.
        self.registered_book = (self.column is not None and labels[self.column] == "借贷标志"
                                and table_source_roles.classify(headers) == "transaction_explicit"
                                and len(self.owners) == 1 and labels[next(iter(self.owners))] == "本方账号")
        self.ledger_projection = table_source_roles.explicit_ledger_projection(headers)
        self.ledger_owners = set()
        self.ledger_rows = 0
        self.ledger_valid = True
        self.spans = {}
        self.cross_notes = {}
        self.clock_notes = {}
        self.clock_cells = {}
        self.clock_citations = {}
        self.direct_notes = {}
        self.supporting_refs = {}
        self.clock_selector = None
        if len(self.clock) == 1:
            h = headers[next(iter(self.clock))].strip()
            self.clock_selector = re.compile(
                r"(?:所指|所述|指向|对应)(?:的)?(?:原报|原始|原)?"+re.escape(h)+r"\s*(?:为|是|[:：=])\s*(.+)"
            )
        self.cross_refs = {}
        self.records = {}
        self.last = 1

    def anchor_section(self, body):
        # Bind repeated physical records before using the projected signature.
        # Short rows cannot establish a new alignment or its account scope.
        if not self.ledger_projection or len(self.owners) != 1:
            return
        own_col = next(iter(self.owners))
        for row in body:
            if len(row) != len(self.headers):
                break
            own = row[own_col].strip()
            if not _book_value(own) or not any(parser._time(row[c]) for c in self.clock):
                break
            self.ledger_owners.add(own)
            self.ledger_rows += 1
        self.ledger_valid = len(self.ledger_owners) == 1 and self.ledger_rows >= 2

    def projected_book_row(self, row, positions, own):
        if (not self.ledger_projection or not self.ledger_valid or own not in self.ledger_owners
                or len(row) != len(self.headers) or len(self.peers) != 1):
            return False
        index = next(iter(self.peers))
        peer = row[index].strip()
        return (_book_value(peer) and peer != own and
                all(label.strip() or not value.strip() for label, value in zip(self.headers, row)))

    @staticmethod
    def _location(positions, header):
        values = positions[header]
        return next(iter(values)) if len(values) == 1 else None

    def _read_scopes(self, number, row, positions):
        cells, uncertain, spans = [], set(), []
        # Read original slots regardless of which side or field was selected.
        scoped = {c for h in self.scope_columns for c in positions[h] if c is not None}
        ambiguous = {c for h in self.scope_columns if len(positions[h]) != 1 for c in positions[h]}
        note_slots = {c for h in self.note_columns for c in positions[h]}
        for column, raw in enumerate(row):
            dedicated = column in scoped
            # The physical direction literal itself isn't a statement about
            # which account it belongs to.
            if not dedicated and column not in note_slots and not _SCOPE_WORDS.search(raw):
                continue
            for value, start, end in _scope_readings(raw, dedicated=bool(dedicated)):
                piece = raw[start:end]
                refs = list(_reference_clauses(piece, number))
                if (_exclusive_row_statement(piece) and refs
                        and all(target is not None and target != number for target, _, _ in refs)):
                    continue
                spans.append((column + 1, start, end))
                if dedicated and column in ambiguous:
                    uncertain.add(column)
                else:
                    cells.append((value, column))
        return cells, uncertain, spans

    def physical_notes(self, number, row):
        """Use a physical row locator, or a separately stated original key.
        A note can only limit a registered direction. It cannot create one.
        """
        refs, timed = [], []
        for column, raw in enumerate(row, 1):
            if not (_SCOPE_WORDS.search(raw) or _ROW_ADDRESS.search(raw)):
                continue
            clauses = _clauses(raw)
            selectors = []
            single_claim = []
            remaining = []
            for start, end, text in clauses:
                selector = self.clock_selector.fullmatch(text) if self.clock_selector else None
                if selector and _exact_source_clock(selector[1].strip()):
                    selectors.append((selector[1].strip(), start, end))
                    continue
                referent = re.fullmatch(r"(?:本表|本表区)?(?:上一笔|前一笔|所指|所述)(?:交易|记录)的(.+)", text)
                if referent and _scope_statement(referent[1]) in _OWN_TERMS | _PEER_TERMS:
                    single_claim.append((start, end))
                elif not (_RECORD_NOTE.fullmatch(text) or _EXAMPLE.fullmatch(text) or _OTHER_QUOTATION.fullmatch(text)):
                    remaining.append(text)
            if len(single_claim) == len(selectors) == 1 and not remaining:
                value, a, b = selectors[0]
                timed.append((value, ((number, column, *single_claim[0]), (number, column, a, b))))
                continue
            relation = _direct_relation(raw)
            refs.extend((target, number, column, a, b, relation)
                        for target, a, b in _reference_clauses(raw, number) if target != number)
        return refs, timed

    def unplaced_notes(self, number, row, timed):
        """A direction declaration on an unplaced row has no default owner.
        Preserve its uncertainty when it lacks a verifiable record locator.
        """
        qualified = {spans[0][1] for _, spans in timed}
        for column, raw in enumerate(row, 1):
            if column in qualified or not _SCOPE_WORDS.search(raw):
                continue
            clauses = _clauses(raw)
            for a, b, text in clauses:
                if (_SCOPE_WORDS.search(text) and not _ROW_ADDRESS.search(text)
                        and not _EXAMPLE.fullmatch(text) and not _OTHER_QUOTATION.fullmatch(text)):
                    self.remember([(None, number, column, a, b, None)], (), False)

    def remember(self, refs, timed, established):
        for target, number, col, start, end, relation in refs:
            if relation and established and target is not None:
                evidence = self.direct_notes.setdefault((target,relation), [])
            else:
                evidence = self.cross_notes.setdefault(target, [])
            ref = (number, col, start, end)
            if len(evidence)<8 and ref not in evidence:
                evidence.append(ref)
        for value, spans in timed:
            evidence = self.clock_notes.setdefault(value, [])
            if len(evidence) <= 6:
                evidence.extend(spans)

    def continues_after_note(self, number, row, refs):
        # Only the earlier signed *aligned* note contract can keep the data
        # section open. Unmapped note positions can still limit prior records.
        if len(row) != len(self.headers):
            return False
        note_columns = self.note_columns | self.scope_columns
        if not any(target in self.records and target < number and col - 1 in note_columns
                   and _ROW_ADDRESS.match(row[col - 1][a:b].removeprefix("对"))
                   and _SCOPE_WORDS.search(row[col - 1][a:b])
                   for target, _, col, a, b, _ in refs):
            return False
        self.last = number
        permitted = note_columns | {self.column}
        return not any(raw.strip() and c not in permitted for c, raw in enumerate(row))

    def _declared_scope(self, row, positions, own, cells, uncertain):
        refs = {cell for _, cell in cells} | uncertain
        if not refs:
            return None
        counterparts, possible = _source_values(row, positions, self.peers, _account_value)
        peers = {value for value, _ in counterparts}
        peer = next(iter(peers)) if len(peers) == 1 and not possible else None
        relations = set()
        for value, _ in cells:
            token = unicodedata.normalize("NFKC", value).strip().casefold()
            if _book_value(value) and value == own == peer:
                relations.add((None, None))
            elif token in _OWN_TERMS or own is not None and value == own:
                relations.add(("own", None))
            elif token in _PEER_TERMS or _book_value(value) and value == peer:
                relations.add(("peer", None))
            elif _book_value(value):
                relations.add(("other", value))
            else:
                relations.add((None, None))
        if len(relations - {(None, None)}) > 1:
            return _book_scope(None, "scope_conflict", refs)
        if uncertain or (None, None) in relations:
            return _book_scope(None, "unresolved_scope", refs)
        [(relation, _)] = relations
        return _book_scope(relation, "source_scope", refs)

    def _own_side(self, row, positions, marker, scopes, uncertain):
        owners, owner_alternatives = _source_values(row, positions, self.owners, _account_value)
        own, own_cell = owners[0] if len(self.owners) == len(owners) == 1 and not owner_alternatives else (None, None)
        if own is not None and not _book_value(own):
            own, own_cell = None, None
        scope = self._declared_scope(row, positions, own, scopes, uncertain)
        if scope is not None and scope["account"] != "own":
            return None, None, scope
        if own is None:
            return None, None, scope or _book_scope(None, "no_binding", owner_alternatives | {cell for _, cell in owners})

        payer, payer_alternatives = _source_values(row, positions, self.payers, _account_value)
        payee, payee_alternatives = _source_values(row, positions, self.payees, _account_value)
        debit = {value for value, _ in payer}
        credit = {value for value, _ in payee}
        stated = _movement(marker)
        target, opposite = (credit, debit) if stated == "in" else (debit, credit)
        leg_refs = {cell for _, cell in (*payer, *payee)} | payer_alternatives | payee_alternatives
        competing = (len(debit) > 1 or len(credit) > 1 or own in debit and own in credit
                     or bool(payer_alternatives or payee_alternatives)
                     or any(not _book_value(value) for value in debit | credit)
                     or stated is not None and (own in opposite or bool(target and own not in target)))
        if competing:
            account = None
            if scope is not None:
                account = scope["account"]
                leg_refs.update(c - 1 for c in scope["columns"])
            return None, None, _book_scope(account, "leg_conflict", leg_refs)
        if scope is None:
            if stated is not None and own in target:
                scope = _book_scope("own", "explicit_legs", leg_refs)
            elif self.projected_book_row(row, positions, own):
                peer_cell = next(iter(self.peers))
                scope = _book_scope("own", "registered_layout", {own_cell, peer_cell, self.column})
            elif self.registered_book:
                scope = _book_scope("own", "registered_layout", {own_cell})
            else:
                scope = _book_scope(None, "no_binding", leg_refs | {own_cell})
        if scope["account"] == "own" and stated is not None:
            return stated, own_cell, scope
        return None, None, scope

    def _short(self, row):
        # Only positive, distinguishable raw types may refute another role.
        # In particular physical empties and unparsed numbers remain possible.
        values = [parser._enum(v) for v in row]
        dated = [parser._time(value) is not None for value in row]
        clock_text = [matched and not value.isdecimal() for matched, value in zip(dated, values, strict=True)]
        labeled = [_labeled_meaning(value, self.legend) for value in values] if self.declared_codes else ()
        marker = [v in self.legend or _movement(v) is not None or bool(labeled and labeled[i])
                  for i, v in enumerate(values)]
        currency = self.column + 1
        # In a one-gap row, this adjacent pair can disprove an alignment
        # that treats the explicit code-plus-meaning cell as the currency.
        # A missing or unparsed currency supplies no such contradiction.
        currency_bound = bool(labeled and len(self.headers) == len(row) + 1 and self.currency == {currency}
                              and any(labeled[cell - 1] and
                                      (values[cell].upper() in parser._ISO_CURRENCIES
                                       or values[cell] in parser._CURRENCY or values[cell].upper() in parser._CURRENCY)
                                      for cell in (currency - 1, currency) if 0 < cell < len(row)))

        def permits(column, cell):
            if column in self.money:
                return not (clock_text[cell] or marker[cell])
            if column in self.clock:
                return not marker[cell]
            if currency_bound and column == currency and labeled[cell]:
                return False
            if column == self.column:
                return not clock_text[cell]
            return True

        positions = _placements(len(self.headers), len(row), permits)
        if positions is None:
            return None
        # A plausible position is still not evidence that an isolated row
        # belongs to this section. Require explicit transaction anchors.
        clock = any(dated[cell] for head in self.clock for cell in positions[head] if cell is not None)
        amount = any(self.source_quantity(row[cell], {"factor": 1})
                     for head in self.quantities for cell in positions[head] if cell is not None)
        return positions if clock and amount else None

    def source_quantity(self, raw, candidate):
        amount, issue = parser._money(raw, candidate)
        # The independent clock plus a literal quantity can bind a source
        # row even when the amount has more places than the financial reader.
        return amount is not None or self.declared_codes and issue == "amount_precision"

    def record(self, number, row):
        """Return whether the retained row corroborates this table section."""
        if len(row) == len(self.headers):
            positions = [{column} for column in range(len(row))]
        else:
            positions = self._short(row)
            if positions is None:
                return False
        if self.clock_selector:
            clock_cell = self._location(positions, next(iter(self.clock)))
            if clock_cell is not None:
                clock_value = row[clock_cell].strip()
                if _exact_source_clock(clock_value):
                    self.clock_cells[number] = (clock_value, clock_cell+1)
        possible = positions[self.column]
        cell = self._location(positions, self.column)
        marker = parser._enum(row[cell]) if cell is not None else ""
        scopes, uncertain, spans = self._read_scopes(number, row, positions)
        if spans:
            self.spans[number] = spans
        side, owner, scope = self._own_side(row, positions, marker, scopes, uncertain) if marker else (None, None, None)
        self.records[number] = {
            "header_column": self.column + 1,
            "possible_columns": sorted(index + 1 for index in possible if index is not None),
            "possible_missing": None in possible,
            "code_meaning": self.legend.get(marker) or (self.declared_codes and _labeled_meaning(marker, self.legend)) or None,
            "own_direction": side,
            "owner_column": owner + 1 if owner is not None else None,
            "book_scope": scope,
        }
        self.last = number
        return True

    def finish(self):
        if not self.cross_notes and not self.clock_notes and not self.direct_notes:
            return
        established = {v for v, _ in self.clock_cells.values()}
        unmatched = []
        any_key = []
        for value, spans in self.clock_notes.items():
            if value not in established and len(unmatched)<8:
                unmatched.extend(spans[:8-len(unmatched)])
            if len(any_key)<8:
                any_key.extend(spans[:8-len(any_key)])
        section_refs = sorted((*self.cross_notes.get(None, ()), *unmatched))[:8]
        for number, fact in self.records.items():
            # Cross-row references are not evidence of the local value's
            # viewpoint. Preserve each named physical source for review.
            value, clock_column = self.clock_cells.get(number, (None, None))
            by_clock = self.clock_notes.get(value, ()) if value else any_key
            if value and by_clock:
                self.clock_citations[number] = clock_column
            existing = (fact["book_scope"] or {}).get("account")
            opposed = []
            for relation in ("own","peer"):
                direct = self.direct_notes.get((number,relation), ())
                if direct and relation == existing:
                    self.supporting_refs[number] = direct
                else:
                    opposed.extend(direct)
            refs = sorted(set((*section_refs, *self.cross_notes.get(number, ()), *by_clock, *opposed)))[:8]
            if refs and len(fact["possible_columns"]) == 1 and not fact["possible_missing"]:
                self.cross_refs[number] = refs
                book = fact["book_scope"] or {}
                fact.update(own_direction=None, owner_column=None,
                            book_scope=_book_scope(None, "unresolved_scope", {x-1 for x in book.get("columns", ())}))

    def annotate(self, number, row, details, *, finance_status=True):
        record = self.records.get(number)
        if record is None:
            return None
        details[DETAIL] = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        physical = record["possible_columns"]
        if len(physical) != 1 or record["possible_missing"]:
            locations = "、".join(f"C{index}" for index in physical[:8])
            if len(physical) > 8:
                locations += f" 等 {len(physical)} 格"
            if not locations:
                statement = f"R1C{record['header_column']} 的原格在本行物理缺位。"
            else:
                absent = "或缺位" if record["possible_missing"] else ""
                statement = f"R1C{record['header_column']} 可能对应本行 {locations}{absent}，方向原位待核。"
            details["reason"] += statement
            return None
        [cell] = physical
        details["reason"] += f"R{number}C{cell} 按原报收付标志保存。"
        if record["code_meaning"] or self.declared_codes and row[cell - 1].strip():
            details["reason"] += _code_description(record["code_meaning"])
        scope = record["book_scope"]
        if scope is not None and (scope["basis"] != "no_binding" or _movement(parser._enum(row[cell - 1]))):
            if scope["basis"] == "leg_conflict":
                scope_label = "所报付款或收款账号与本账方向存在冲突"
            elif scope["basis"] == "scope_conflict":
                scope_label = "原报方向对应的多个账方相互冲突"
            else:
                scope_label = {"own": "已核原报方向对应本账", "peer": "原报方向对应对方账",
                               "other": "原报方向对应另一账", None: "原报方向所指账方待核"}[scope["account"]]
            cited = "、".join(f"R{number}C{idx}" for idx in scope["columns"][:8])
            if len(scope["columns"]) > 8:
                cited += f" 等 {len(scope['columns'])} 格"
            details["reason"] += f"{scope_label}{f'（{cited}）' if cited else ''}。"
        if corroboration := self.supporting_refs.get(number):
            source = "、".join(f"R{r}C{c}第{a+1}至{b}字" for r,c,a,b in corroboration)
            details["reason"] += f"与同行账方依据相符的原说明：{source}。"
        if cross := self.cross_refs.get(number):
            source = "、".join(f"R{r}C{c}第{a+1}至{b}字" for r,c,a,b in cross[:8])
            details["reason"] += f"另见作用范围待核的账方说明：{source}。"
        if clock_column := self.clock_citations.get(number):
            details["reason"] += f"勘注所指原交易时间与R{number}C{clock_column}按原格核合。"
        if spans := self.spans.get(number):
            detail = "、".join(f"R{number}C{column}第{first+1}至{last}字" for column, first, last in spans[:8])
            details["reason"] += f"账方说明原文位置：{detail}。"
        if direction := record["own_direction"]:
            side = "入账" if direction == "in" else "出账"
            details["reason"] += f"本账原报{side}，本账来源 R{number}C{record['owner_column']}。"
        elif not row[cell - 1].strip():
            details["reason"] += "方向原格为空。"
        else:
            details["reason"] += "本账实际进出及资金条件待核。" if finance_status else "本账原报入出待核。"
        if finance_status and (direction or not row[cell - 1].strip()):
            details["reason"] += "资金条件待核。"
        return {"field": "direction", "role": "direction", "column": self.headers[self.column],
                "column_index": cell, "header_column": self.column + 1, "raw": row[cell - 1]}


def review_book_rows(rows, column, items):
    """Project source direction from an existing explicit ledger's original."""
    from . import source_column_use

    if not rows or not table_source_roles.explicit_ledger_projection(rows[0]):
        return {}
    use = source_column_use.SourceColumns({"path": "table.csv", "rows": rows}, None, direction_rows=True)
    region = use.direction_rows
    if region is None or use.direction != column:
        return {}
    results = {}
    for item in items:
        number = item["source_row"]
        if number not in region.records:
            continue
        row = rows[number - 1]
        fields = [cell for cell in item["original"] if "direction" in cell["fields"]]
        if (len(row) != len(rows[0]) or len(fields) != 1 or not fields[0]["present"]
                or fields[0]["column"] != column or fields[0].get("header_row") != 1
                or fields[0]["value"] != row[column - 1]):
            continue
        output = {"reason": ""}
        region.annotate(number, row, output, finance_status=False)
        scope = region.records[number].get("book_scope") or {}
        if scope.get("basis") == "no_binding" and len(region.owners) == len(region.peers) == 1:
            [own], [peer] = region.owners, region.peers
            value = row[own].strip()
            if _book_value(value) and value == row[peer].strip():
                output["reason"] += f"本方 R{number}C{own + 1} 与对方 R{number}C{peer + 1} 原报同一账号。"
        results[number] = output
    return results


def retain_ordinary_codes(plan, sheet):
    """Attach the declared source role to a nonfinancial, admitted CSV plan."""
    from . import source_column_use

    [document] = plan["documents"]
    head, *body = sheet["rows"]
    region = DirectionRegion(head, parser._candidates(head, _PROFILE), declared_codes=True)
    if not region.declared_codes or any(e["field"] == "direction" for e in plan["mapping_evidence"]):
        return
    _, aligned = source_column_use._transaction_region(head, body, region)
    if not aligned or aligned != {record["source_row"] for record in plan["records"]
                                   if record["disposition"] == "unresolved"}:
        return
    column = region.column
    for record in plan["records"]:
        number = record["source_row"]
        if number not in aligned:
            continue
        raw = body[number - 2][column]
        details = record["details"]
        fields = json.loads(details.get("source_field_evidence", "[]"))
        entry = {"field": "direction", "role": "direction", "column": head[column],
                 "column_index": column + 1, "header_column": column + 1, "raw": raw}
        expanded = json.dumps([*fields, entry], ensure_ascii=False, separators=(",", ":"))
        if len(expanded.encode("utf-8")) <= 2048:
            details["source_field_evidence"] = expanded
        else:
            details["source_field_evidence_limited"] = "true"
        details["reason"] += f" R{number}C{column + 1} 按原报收付标志保存。"
        details["reason"] += (_code_description(region.records[number]["code_meaning"])
                              if raw.strip() else "方向原格为空。")
        details["reason"] += "本账实际进出及资金条件待核。"
    plan["mapping_evidence"].append({"field": "direction", "column": document["columns"][column],
                                     "column_index": column + 1, "member_path": sheet["path"], "header_row": 1,
                                     "basis": "declared_direction_source", "candidate_count": 1})
    plan[ORDINARY_CODES_KEY] = head


def read_detail(value, *, scoped=False):
    """Validate frozen positions and source-only direction metadata."""
    fact = json.loads(value)
    fields = {"header_column", "possible_columns", "possible_missing", "code_meaning", "own_direction", "owner_column"}
    if scoped:
        fields.add("book_scope")
    if not isinstance(fact, dict) or set(fact) != fields:
        raise ValueError("direction proof shape")
    head, cells, missing, meaning, side, owner = (fact[key] for key in (
        "header_column", "possible_columns", "possible_missing", "code_meaning", "own_direction", "owner_column"))
    def column(number):
        return type(number) is int and 1 <= number <= parser.MAX_COLUMNS

    if (not column(head) or not isinstance(cells, list) or any(not column(n) for n in cells)
            or cells != sorted(set(cells)) or type(missing) is not bool or not (cells or missing)
            or any(n > head for n in cells) or meaning not in (None, "借", "贷")
            or side not in (None, "in", "out") or (side is None and owner is not None)
            or (side is not None and (not column(owner) or owner in cells))
            or (side is not None or meaning is not None) and (len(cells) != 1 or missing)):
        raise ValueError("direction proof scope")
    if scoped:
        scope = fact["book_scope"]
        if scope is None:
            if side is not None:
                raise ValueError("reported direction has no book")
        else:
            if not isinstance(scope, dict) or set(scope) != {"account", "basis", "columns"}:
                raise ValueError("reported book scope shape")
            account, basis, refs = (scope[key] for key in ("account", "basis", "columns"))
            if (account not in (None, "own", "peer", "other") or not isinstance(basis, str)
                    or basis not in _OWN_BASES | _SCOPE_ISSUES
                    or not isinstance(refs, list) or any(not column(n) for n in refs) or refs != sorted(set(refs))
                    or len(cells) != 1 or missing or not refs and basis in _OWN_BASES
                    or basis == "source_scope" and account is None
                    or basis in {"explicit_legs", "registered_layout"} and account != "own"
                    or basis in {"no_binding", "unresolved_scope", "scope_conflict"} and account is not None
                    or side is not None and (account != "own" or basis not in _OWN_BASES)):
                raise ValueError("reported book scope bounds")
    return fact
