"""Assess one proposed column use against its whole region (`IMPORT-COLUMN-ASSESSED`).

A model only names a column's use. The program then reads the entire region
back, asks whether every written cell can carry that use, lists every other
physical column as a competitor and removes each with a fact it recomputes.
Money, balance and direction columns must also close every balance step that
can be computed, at least one, without the rule's minimum of steps.

Unlike the balance-chain rule this proves nothing beyond doubt, so a supported
result is only a candidate: nothing is adopted without a calibration entry of
exactly its unit (`calibration`). No cell value, heading text or model reply
leaves this module, only codes, positions, counts and digests.
"""
from collections.abc import Mapping
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import NamedTuple

from ... import balance_chain, import_balance_proof, table_financial, table_import
from . import calibration, claims, import_columns, registry


CLAIM = "IMPORT-COLUMN-ASSESSED"
VERSION = "import-assessed-v3"
KIND = "assessed_column"
# How a supported use may enter: "assessed" under the unit two agreeing models were measured in, "rule" on a path
# the check may take by itself (`import_verified`, `calibration.RULE_PATHS`).
ASSESSED, RULED = "assessed", "rule"
RULE_VERSION = f"{VERSION}:import-verified-v1"
WHOLE, CHAIN = "whole_column", "chain_closed"
# Times nothing else in their rows bears out, under a heading that itself names the posting (发生日, 交易时间). Under any
# other heading they are refused: the day of a clearing, an approval or a file reads the same as that of the posting,
# and a table may state no time of its postings at all.
ONLY_DATE = "only_date"
UNREADABLE = "assessed_region_unreadable"
SHAPE = "assessed_shape_refused"
RIVAL = "assessed_rival_open"
CHAIN_MISSING = "assessed_chain_missing"
CHAIN_BROKEN = "assessed_chain_broken"
OTHER_DAY = "assessed_rows_state_another_day"
DAY_UNWITNESSED = "assessed_day_unwitnessed"
FACTS_CHANGED = "assessed_facts_changed"
registry.register_reasons({UNREADABLE}, kind="unfinished")
registry.register_reasons({SHAPE, RIVAL, CHAIN_MISSING, CHAIN_BROKEN, OTHER_DAY, DAY_UNWITNESSED, FACTS_CHANGED},
                          kind="improvable")
_FACTS = ("column_fits", "chain_closes", "rival_none", "rival_decided", "rival_identity", "rival_empty",
          "rival_other_use", "rival_misfit", "rival_chain_broken", "days_in_numbers", "clock_follows_chain")
claims.register_kinds(_FACTS)

_MONEY = frozenset({"amount", "income_amt", "expense_amt", "balance"})
# Uses the balance equation reads. The others change no amount and no direction.
CHAINED = _MONEY | {"direction"}
_TEXT = frozenset({"summary", "channel"})
# Uses that can make a row readable the preview still held; no other use may add a row.
OPENING = CHAINED | {"trade_time", "currency"}
# Identity uses stay with the rules (import_queue.RULE_ONLY_FIELDS).
# Nor is a serial number told by its column: account numbers, codes and times differ from row to row as well.
FIELDS = CHAINED | _TEXT | {"trade_time", "time_part", "currency"}
_POSTED = ("amount", "income_amt", "expense_amt")
_ORIGINAL = re.compile(r"原币|外币")
# Headings that state a subject other than this posting's text. Anything not
# listed here or recognised as another standard use stays a competitor.
_OTHER_SUBJECT = re.compile(
    r"(?:交易|开户|受理|经办|营业|所属|对方|对手|本方|业务|记账|发起|操作)*"
    r"(?:机构|网点|支行|分行|银行|开户行|行名|行号|联行号|柜员|柜员号|终端|终端号|地区|地区号|地址|国家|城市|省份|"
    r"IP|IP地址|MAC|MAC地址|设备号)(?:名称|代码|编号|号|编码)?", re.IGNORECASE)


# A day of the row's own handling by somebody's system, beside those `table_import._OTHER_ITEM` lists.
_OTHER_EVENT = re.compile(r"提交|导入|导出|入库|采集|上传|下载|同步|抓取|转换|推送|接收|受理|复核|核准|稽核|交收|清算|对[账帐]|录入|制单|生成|"
                          r"回单|签收|submit|import|export|upload|clear|settle|review|audit|approv|accept|value.?d", re.I)
# A heading made of nothing but the posting itself and a word for its day or clock.
_NAMES_POSTING = re.compile(
    r"(?:本笔|该笔|每笔|业务|[账帐]务|款项|资金|银行)*(?:交易|发生|动[账帐]|走[账帐]|[划转汇]款|划付|转[账帐]|收付款?|收支|进出[账帐])+"
    r"(?:的)?(?:日期时间|日期|日|时间点|时间|时点|时刻|时)|(?:tran|trans|txn|trx|transaction|trade)(?:date|time|datetime|ts|dt|when|day|timestamp)",
    re.I)
# A date written inside a posting's number, and how many rows on how many days make it a witness.
_DAY_INSIDE = re.compile(r"(?=(20\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])))")
_WITNESS_ROWS, _WITNESS_DAYS = 5, 2
_CHAIN_STEPS, _CHAIN_DAYS = 10, 3


def names_other(field, heading, profile):
    """Whether a heading says outright that its column is not `field`: 起息日 or 提交时间 for the time of a posting,
    单日限额 for its amount. What a heading states no content changes."""
    from . import import_queue

    item = "trade_time" if field == "trade_time" else "amount" if field in _POSTED else None
    if item is None or field in import_queue._open_uses(heading, profile):
        return False
    if item == "trade_time" and _names_posting(heading, profile):
        return False  # 发生日 is no 生日
    name = table_import._norm(heading)
    return bool(table_import._OTHER_ITEM[item].search(name) or item == "trade_time" and _OTHER_EVENT.search(heading))


def _names_posting(heading, profile):
    """Whether a heading states by itself that its column is the time of the posting."""
    from . import import_queue

    return ("trade_time" in import_queue._open_uses(heading, profile)
            or bool(_NAMES_POSTING.fullmatch(re.sub(r"[\W_]+", "", heading or ""))))


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _written(cells):
    return [text for text in cells if text is not None and str(text).strip()]


def _fact(kind, region, column, numbers, read):
    return claims.Fact(kind, ((region.member_path, region.header_row, column),), numbers, _digest(read))


def _carries(field, column, region, profile):
    """Whether every written cell of the column could be read as `field`, whatever its heading says."""
    cells = _written(region.cells.get(column, ()))
    if not cells:
        return False
    if field in _MONEY:
        from . import import_queue
        return all(import_queue._chain_money(text) is not None
                   and not re.fullmatch(r"\d{8,}", table_import._enum(text)) for text in cells)
    if field == "direction":
        marks = [table_import._enum(text) for text in cells]
        return all(mark in table_import._IN or mark in table_import._OUT for mark in marks)
    if field == "trade_time":
        return all(table_import._time(text) is not None for text in cells)
    if field == "time_part":
        return all(table_financial.clock(text) for text in cells)
    if field == "currency":
        return all(table_import._source_currency(text.strip()) in table_import._ISO_CURRENCIES for text in cells)
    # Free text: a column of nothing but numbers, dates, markers or currencies describes no posting.
    return not any(_carries(other, column, region, profile) for other in ("amount", "trade_time", "time_part",
                                                                         "direction", "currency"))


def one_sum(region, posted):
    """Whether the `posted` columns are the only sums the region writes: beside another one (原币金额, 折人民币) a
    currency column may mean either."""
    return not any(n not in posted and table_import.other_sum(heading) and _written(region.cells.get(n, ()))
                   for n, heading in region.headings.items())


def _one_sum(region, column):
    """Whether the currency column can only name the sum the rows are posted in."""
    posted = [n for n, use in region.decided.items() if use in _POSTED]
    names = {n: table_import._norm(heading) for n, heading in region.headings.items()}
    if not one_sum(region, posted):
        return False
    return bool(posted) and (not _ORIGINAL.search(names.get(column, ""))
                             or all(_ORIGINAL.search(names.get(n, "")) for n in posted))


def _one_code(field, cells):
    """Whether a time, clock or currency column says one thing throughout, which a code of another kind reads as too
    (a branch number as a clock, a status as a currency number). A currency written by name is no such code."""
    said = {text.strip() for text in _written(cells)}
    return field in {"trade_time", "time_part", "currency"} and len(said) == 1 and not (
        field == "currency" and not said.pop().isdigit())


def _roles(region):
    """{field: column} of the uses the rules gave to exactly one column."""
    given = list(region.decided.values())
    return {role: n for n, role in region.decided.items() if given.count(role) == 1}


def _chain(region, roles):
    """(steps, closes) of the balance equation under `roles` {field: column}.

    `closes` is True where every step closes one way in every segment and at
    least one can be computed, False where a written step contradicts the
    reading, None where the equation cannot be read: no balance, a row without
    a movement, no direction, or an order the steps or the clock leave open.
    None never excludes a competitor."""
    from . import import_queue

    balance = roles.get("balance")
    amount, income, expense = (roles.get(name) for name in ("amount", "income_amt", "expense_amt"))
    if balance is None or (amount is None) == (income is None or expense is None):
        return 0, None
    if amount is not None and "direction" not in roles and not any(
            str(text).strip().startswith("-") for text in _written(region.cells[amount])):
        # An unsigned amount without a direction column names no movement.
        return 0, None
    combination = import_balance_proof.Combination(
        amount, *((income, expense) if amount is None else (None, None)), balance,
        roles.get("direction") if amount is not None else None)
    keys = [roles[name] for name in ("self_account", "currency") if name in roles]
    groups = {}
    for index in range(len(region.rows)):
        row = {column: texts[index] for column, texts in region.cells.items()}
        groups.setdefault(tuple(row.get(key) for key in keys), []).append(row)
    clock = roles.get("trade_time")
    steps, orders, unread = 0, set(), False
    for rows in groups.values():
        entries, carried = [], Decimal(0)
        for row in rows:
            movement = import_balance_proof._movement(row, combination, import_queue._chain_money, import_queue._chain_flag)
            if movement is None:
                return 0, None
            carried += movement
            if (written := import_queue._chain_money(row.get(balance))) is not None:
                entries.append(balance_chain.Entry(written, (carried,)))
                carried = Decimal(0)
        if len(entries) < 2:
            continue
        read = balance_chain.analyse(entries)
        if read.breaks:
            return steps, False
        ways = set(read.order)
        if None in ways or len(ways) != 1 or len(set(read.segment)) != 1:
            unread = True
            continue
        if clock is not None and import_balance_proof._clock(
                rows, *ways, lambda row: table_import._time(row[clock]) if row.get(clock) else None) is False:
            unread = True
            continue
        steps += len(entries) - 1
        orders |= ways
    return steps, True if steps and len(orders) == 1 and not unread else None


def _days_in_numbers(region, column):
    """(agreeing rows, other rows, column) of the first other column whose numbers carry a date at one fixed place in
    every row that has one, against the day the asked column writes there; None where no column does."""
    days = [None if text is None or (read := table_import._time(text)) is None else read.strftime("%Y%m%d")
            for text in region.cells[column]]
    for n in sorted(region.cells.keys() - {column}):
        # A column of dates is a competitor, not a number that carries one.
        cells = [str(text or "").strip() or None for text in region.cells[n]]
        if any(text and table_import._time(text) is not None for text in cells):
            continue
        for place in {found.start() for text in cells if text for found in _DAY_INSIDE.finditer(text)}:
            told = [None if text is None else (found := _DAY_INSIDE.match(text, place)) and found[1] for text in cells]
            both = [(day, own) for day, own, text in zip(told, days, cells) if text and own]
            if (len(both) < _WITNESS_ROWS or any(day is None for day, _own in both)
                    or len({day for day, _own in both}) < _WITNESS_DAYS):
                continue
            agreeing = sum(day == own for day, own in both)
            return agreeing, len(both) - agreeing, n
    return None


def _other_days(region, column, other):
    """Whether two columns of times state different days in some row."""
    pairs = [[text and table_import._time(text) for text in pair] for pair in zip(region.cells[column], region.cells[other])]
    return any(one and two and one.date() != two.date() for one, two in pairs)


def _clock_follows_chain(region, column):
    """Steps of a balance chain that these times, each with its clock, put in the order it closes in, else 0."""
    times = [table_import._time(text) for text in region.cells[column]]
    if (any(time is None for time in times) or any(table_import._date_only(text) for text in region.cells[column])
            or len({time.date() for time in times}) < _CHAIN_DAYS):
        return 0
    steps, closes = _chain(region, {**_roles(region), "trade_time": column})
    return steps if closes and steps >= _CHAIN_STEPS else 0


def competition(region, field, column, profile):
    """Every other physical column of the region: (column, exclusion fact or None), in column order.

    The set is complete by construction: it is the region's own columns less
    the asked one. A column is removed only by what the rules already decided,
    by its content, by a heading naming another subject, or by a balance chain
    it breaks. An unfamiliar heading over fitting content stays open."""
    from . import import_proofs, import_queue

    roles = _roles(region)
    found = []
    for n in sorted({*region.headings, *region.cells} - {column}):
        heading, cells = region.headings.get(n, ""), region.cells.get(n, ())
        written, name = len(_written(cells)), table_import._norm(heading)
        numbers, read = {"written": written}, [n, heading, list(cells)]
        kind = None
        if n in region.decided:
            kind, read = "rival_decided", [n, region.decided[n]]
        elif import_queue._private_identity(heading):
            kind = "rival_identity"
        elif not written:
            kind = "rival_empty"
        elif field == "balance" and import_queue._NOT_BOOK_BALANCE.search(heading):
            kind = "rival_other_use"
        elif not _carries(field, n, region, profile):
            kind = "rival_misfit"
        elif names_other(field, heading, profile):
            kind = "rival_other_use"
        elif (uses := import_queue._column_roles(heading, profile)) and field not in uses:
            kind = "rival_other_use"
        elif field in _TEXT and (import_queue._OTHER_NOTE.fullmatch(name) or _OTHER_SUBJECT.fullmatch(name)
                                 or import_proofs._NUMBERED_ROLE.fullmatch(name)):
            kind = "rival_other_use"
        elif (field == "trade_time" and _names_posting(region.headings.get(column, ""), profile)
              and not _names_posting(heading, profile) and _other_days(region, column, n)):
            # One heading names the posting; the other does not, and its rows state other days.
            kind = "rival_other_use"
        elif field in CHAINED:
            steps, closes = _chain(region, {**roles, field: n})
            if closes is False:
                kind, numbers = "rival_chain_broken", {**numbers, "steps": steps}
        found.append((n, _fact(kind, region, n, numbers, read) if kind else None))
    return found


def verify(region, field, column, profile):
    """`claims.Verified` for one column use, recomputed from the original's cells alone."""
    from . import import_queue

    def refused(status, reason, **more):
        return claims.checked(claims.Verified(status, CLAIM, reason=reason, **more))

    if not region or not region.rows or column not in region.cells or field not in FIELDS:
        return refused("insufficient", UNREADABLE)
    cells = region.cells[column]
    if column in region.decided or table_import._MODEL_COVERS[field].intersection(region.decided.values()):
        return refused("refuted", SHAPE)
    if field == "direction":
        fits = import_queue._direction_refusal(region, column, require_pair=False) is None
    else:
        fits = import_queue._field_shape(field, column, region, profile) == "fits"
    if (not fits or not _carries(field, column, region, profile)
            or field == "balance" and import_queue._NOT_BOOK_BALANCE.search(region.headings.get(column, ""))
            # A posting has a time and an amount on every row; an empty one is not this column's use.
            or field in {"amount", "trade_time", "direction"} and len(_written(cells)) != len(cells)
            or _one_code(field, cells) or field == "currency" and not _one_sum(region, column)
            or field in _POSTED and "currency" in region.decided.values() and not one_sum(
                region, {column, *(n for n, use in region.decided.items() if use in _POSTED)})):
        return refused("refuted", SHAPE)
    facts = [_fact("column_fits", region, column, {"rows": len(cells), "written": len(_written(cells))},
                   [column, region.headings.get(column, ""), list(cells)])]
    path = WHOLE
    if field in CHAINED:
        roles = {**_roles(region), field: column}
        steps, closes = _chain(region, roles)
        if not closes:
            return refused("refuted" if closes is False else "insufficient",
                           CHAIN_BROKEN if closes is False else CHAIN_MISSING, facts=tuple(facts))
        facts.append(_fact("chain_closes", region, column, {"steps": steps}, sorted(roles.items())))
        path = CHAIN
    if field == "trade_time":
        if names_other(field, region.headings.get(column, ""), profile):
            return refused("refuted", SHAPE)
        path = ONLY_DATE
        if (told := _days_in_numbers(region, column)) is not None:
            agreeing, other, number = told
            if other:
                return refused("refuted", OTHER_DAY, facts=tuple(facts))
            facts.append(_fact("days_in_numbers", region, number, {"rows": agreeing},
                               [number, list(region.cells[number])]))
            path = WHOLE
        elif steps := _clock_follows_chain(region, column):
            facts.append(_fact("clock_follows_chain", region, column, {"steps": steps}, sorted(_roles(region).items())))
            path = WHOLE
        elif not _names_posting(region.headings.get(column, ""), profile):
            return refused("insufficient", DAY_UNWITNESSED, facts=tuple(facts))
    rivals = competition(region, field, column, profile)
    scope = _digest([VERSION, region.member_path, region.header_row, list(region.rows), field, column,
                     [[n, fact.kind if fact else None, fact.digest if fact else None] for n, fact in rivals],
                     [fact.digest for fact in facts]])
    if not rivals:
        facts.append(_fact("rival_none", region, column, {"columns": 0}, []))
    exclusions = tuple(claims.Exclusion(f"column:{n}", fact) for n, fact in rivals)
    if any(fact is None for _n, fact in rivals):
        return refused("insufficient", RIVAL, facts=tuple(facts), exclusions=exclusions, scope_digest=scope)
    if field in ("amount", "trade_time") and field not in import_queue._open_uses(region.headings.get(column, ""), profile):
        # Its heading says nothing of this use (F93): a path of its own, which only an answer can enter by.
        path = f"unfamiliar_{path}"
    return claims.checked(claims.Verified("supported", CLAIM, f"{field}__{path}", None, tuple(facts), exclusions, scope))


class Base(NamedTuple):
    """The rows a preview already accepts and what they state, to be kept by any column it gains."""
    # {member path: [[first row, last row], ...]}
    rows: Mapping
    accepted: int
    digest: str


_CORE = ("currency", "payer_account", "payee_account", "payer_name", "payee_name", "self_account", "self_name")


def _core(plan):
    """{(member, source row): the posting's day, money and parties} of the accepted records."""
    by_record = {row["_source_row"]: row for row in plan["rows"]}
    found = {}
    for record in plan["records"]:
        row = by_record.get(record["record_no"]) if record["disposition"] == "accepted" else None
        if row is not None:
            found[record["member_path"], record["source_row"]] = _digest([
                row["trade_time"].date().isoformat(), str(row["amount"]), *(str(row.get(name) or "") for name in _CORE)])
    return found


def base(plan):
    core = _core(plan)
    ranges = {}
    for member, row in sorted(core):
        spans = ranges.setdefault(member, [])
        if spans and spans[-1][1] == row - 1:
            spans[-1][1] = row
        else:
            spans.append([row, row])
    return Base(ranges, len(core), _digest([[member, row, core[member, row]] for member, row in sorted(core)]))


def opened(entries):
    """The regions (member, heading row) in which one of these column choices can make further rows readable."""
    return {(entry["member_path"], entry["header_row"]) for entry in entries if entry["field"] in OPENING}


def keeps(before, plan, regions):
    """Whether `plan` still states everything `before` accepted, and accepts further rows only in `regions`."""
    core = _core(plan)
    kept = [(member, row) for member, spans in sorted(before["rows"].items())
            for first, last in spans for row in range(first, last + 1)]
    if len(kept) != before["accepted"] or any(key not in core for key in kept):
        return False
    headings = {document["member_path"]: sorted(document.get("header_rows") or ()) for document in plan["documents"]}
    for member, row in core.keys() - set(kept):
        heading = max((n for n in headings.get(member, ()) if n < row), default=None)
        if (member, heading) not in regions:
            return False
    return _digest([[member, row, core[member, row]] for member, row in kept]) == before["digest"]


def question(narrowed):
    """The question version a unit is calibrated under: packet, options and this check."""
    asked = import_columns.SCOPED_QUESTION_VERSION if narrowed else import_columns.COLUMN_VERSION
    return f"{import_columns.COLUMN_VERSION}|{asked}|{VERSION}"


def _reader(session, request, profile):
    """Read the original through the ordinary parser with these frozen choices and hand its plan to `use`."""
    from .. import import_column_decision as decisions, import_column_values, imports

    def read(chosen, use):
        # The plan's rows are staged on disk and readable only until it is closed.
        parsed = import_column_values._plan(session, {
            **request, decisions.KEY: {**(request.get(decisions.KEY) or {}), "decisions": chosen}}, profile)
        try:
            return use(parsed[0].attrs["table_plan"])
        finally:
            imports._close_staging(parsed)
    return read


def standing(session):
    """The rows this preview accepts as it stands (`Base`)."""
    from .. import import_column_decision as decisions, imports

    request = json.loads(session["request_json"] or "{}")
    return _reader(session, request, imports._table_profile(session))(decisions.frozen(request), base)


def trial(case_id, import_id, revision, scope, field, column):
    """Read the whole original twice through the ordinary parser, without and with this column.

    Returns the rows the preview accepts (`Base`, to be kept again when the
    choice is frozen and when it is written), FACTS_CHANGED where the column
    would alter one of them, or None when the preview moved on. Never called
    under the database lock: each read can take as long as the preview's."""
    from ..cases import ServiceError
    from .. import import_column_decision as decisions, imports
    from . import import_queue

    current = import_queue._current(case_id, import_id, revision)
    if current is None or current[0]["sha256"] != scope["source_sha256"]:
        return None
    session = current[0]
    request = json.loads(session["request_json"] or "{}")
    earlier, read = decisions.frozen(request), _reader(session, request, imports._table_profile(session))

    try:
        before = read(earlier, base)
        choice = {"member_path": scope["member_path"], "header_row": scope["header_row"],
                  "field": field, "column": column, "basis": decisions.CONFIRMED}
        kept = read([*earlier, choice], lambda plan: keeps(before._asdict(), plan, opened([choice])))
    except (ServiceError, table_import.TableImportError):
        return FACTS_CHANGED if import_queue._current(case_id, import_id, revision) else None
    if import_queue._current(case_id, import_id, revision) is None:
        return None
    return before if kept else FACTS_CHANGED


def proof(check, before, entry):
    """What a staged choice carries of its check: codes, column numbers, row spans, counts and digests."""
    return {"kind": KIND, "version": VERSION, "level": ASSESSED, "claim": check.claim, "path": check.path,
            "scope_digest": check.scope_digest, "base": before._asdict(),
            "facts": [{"kind": fact.kind, "places": [list(place) for place in fact.places],
                       "numbers": dict(fact.numbers), "sha256": fact.digest} for fact in check.facts],
            "excluded": {item.rival: item.fact.kind for item in check.exclusions},
            "calibration_sha256": _digest(list(entry))}


def unit_entry(staged):
    """The calibration entry, or the open rule path, a staged choice was admitted under, if it still stands."""
    held, gate = staged.get("proof") or {}, staged.get("gate") or {}
    if held.get("kind") != KIND or held.get("version") != VERSION or held.get("claim") != CLAIM:
        return None
    if held.get("level") == RULED:
        entry = calibration.rule_path("import", CLAIM, held.get("path"), RULE_VERSION)
        return entry if entry and held.get("calibration_sha256") == _digest(list(entry)) else None
    entry = calibration.lookup("import", CLAIM, held.get("path"), gate.get("unit_question"), gate.get("unit_model"))
    if entry is None or entry.action != "write" or held.get("calibration_sha256") != _digest(list(entry)):
        return None
    return entry
