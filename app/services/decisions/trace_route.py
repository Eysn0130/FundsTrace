"""One pending destination on the user's canvas, independent of the visible neighbour count.

The question covers the whole rule window. A vote can propose a set of
outflows or a conditional range. The product rereads the bound originals
and computes all feasible shares before publishing, never using FIFO or
a counterparty-column receipt as a destination.
"""
from decimal import Decimal
from functools import cache
from hashlib import sha256
import json
import re
import unicodedata
from types import SimpleNamespace
from typing import NamedTuple
from uuid import uuid4

from fastapi import HTTPException
from openpyxl.utils.datetime import from_excel

from ... import account_identity, account_keys, analysis_snapshot, balance_chain, counterparty, db, ledger_navigation, principal, principal_ledger
from ... import event_resolution, ledger_sequences, scoped_flows, source_ledger, table_amount_sign, table_financial, table_import, table_mapping, table_time_formats, transaction_time
from ...table_mapping import ACCOUNT_CARD_FIELDS
from .. import import_column_decision, import_report, trace_group_evidence, trace_review, tracing
from ..cases import ServiceError
from . import card_queue, claims, counterparty_numbers, evidence_trace, import_queue, investigate, pair_assessed, pair_books, party_mentions, party_text, registry


POLICY = "trace-balance-route-v1"
# v4: the material a model reads lists a cell as `evidence_trace._listed` shows it (`_review_material`).
_REVIEW_VERSION = "trace-window-evidence-v4"
# Whether a model's answer could ever be adopted here. Its check (_assess) is the rule's own proof, so a
# window still pending fails it whatever a model answers: no question is asked (ruling of 2026-12-17). The
# model's own path (pointing at the counterparty's cell) comes with a check of its own.
MODEL_PATH = False
_SESSION = uuid4().hex
_QUESTION = ("本笔入账后到下一笔同币种入账之前，按所列完整本方账面记录和非负余额，"
             "哪些出账必定全部来自本笔？按原行选择完整去向。本笔可以有余款。若资金混同，"
             "只能给出条件区间，选区间。不得按金额相似、先入先出或对手列猜测。")
_PENDING = {"no_exact_amount", "several_exact_amounts", "reverse_ambiguous",
            ledger_navigation.SHARED, ledger_navigation.SUM_ALONE}
# Why a proved share does not name its destination yet: what is open is who the other end is.
UNVERIFIED, UNREAD, RIVAL = "peer_unverified", "peer_in_unread_column", "peer_record_elsewhere"
registry.register_reasons({UNVERIFIED, UNREAD, RIVAL}, kind="improvable")
_OPEN_PEER = {UNVERIFIED: "仍须核对原单上的对方身份。", UNREAD: "原表另有一列可能写着对方，尚待识别。",
              RIVAL: "另一账本有同额反向记录，可能就是对方，尚待核对。"}
# An unread column writes the party only if its heading says so, each part of a joint one ("对方户名/备注") by itself:
# a heading means what it says, whatever its cells look like.
_HEADING_PARTS = re.compile(r"[\W_及和或与]+")
# English words stand apart without being parts.
_ENGLISH_GAP = re.compile(r"(?<=[a-z0-9])[\s.'-]+(?=[a-z0-9])")
_TRADITIONAL = str.maketrans("轉銀應來單證憑帐", "转银应来单证凭账")
_PARTY_HEADING = re.compile(
    "对方|对手|对端|对象|相对(?=[户账])|对应(?=[户账单名])|来款|收款|付款|受款|收方|付方|收票|出票人|交易方|往来|来往|商户|受益|汇款|汇入|汇出"
    "|转入|转出|转账(?=户名|人|方)|他行|[入出进]账方|[借贷]方(?=[户账卡姓名开行客银]|单位(?!元|万|人民币))|counter(?=part|account|name|card|bank)"
    "|otherparty|opponent|pay(?:ee|er|or(?!der))|receiver|recipient|benefici|remit|sender|originator|transfer(?:ee|or(?!der))|creditor|debtor|merchant")
_OWN_HEADING = re.compile("本[方人端]|主端|[我己]方|我行|调单|^(?:own|self|our|my)")
# The number the data were asked by is the holder's own, by its heading alone (F85). Any word more may name another account.
_QUERIED_HEADING = re.compile("查询(?:账[号户]|卡号)")
_ACCOUNT_HEADING = re.compile("账[号户]|卡号|[方款]卡|账卡|account|acct|card|iban")
# An account in other words. Such a heading only keeps a step open, for a number as long as an account's.
_OTHER_ACCOUNT_HEADING = re.compile("户口(?:号|$)|户头(?:号|$)|(?<![客用商])户号|(?<![mf])acc?(?:no)*(?:no|nums?|number|nbr)$")
_SLASHED_ACCOUNT = re.compile(r"(?<![a-z0-9])a\s?/\s?c(?![a-z0-9])")
_FEE_ACCOUNT_HEADING = re.compile("手续费(?:账[号户]|卡号|户[号口头])(?:号码?)?$|fees?(?:account|acct?|card)(?:no|nums?|number)?$")
_MEMO_HEADING = re.compile("摘要|备注|附言|用途|说明|留言|remark|memo|note|purpose|narrat|descri|summary")
_FIGURE_HEADING = re.compile("(?<![大小定全差])额(?!外)|手续费|利率|币种|时间|日期|日$|有效期|amount|balance|currency|date|time|fee")
_KIND_HEADING = re.compile("方式|方向|渠道|种类|标志|标识|类型|类别|状态|结果|原因|type|kind|status|channel|flag|category|city|result|reason|code")
_SERIAL_HEADING = re.compile("流水|凭证|传票|日志|批次|订单|单号|序号|编号|行号|代码|网点|机构")
# The number of a paper, whoever it is addressed to.
_PAPER_HEADING = re.compile("(?:流水|凭证|传票|日志|批次|订单|单)(?:号码?|编号)?$")
# Every heading by which the import knows the other end, also of a second such column it leaves unread.
_PARTY_LABELS = frozenset(
    label for field in counterparty_numbers.OTHER_END for label in table_import._ALIASES.get(field, ())) | frozenset(
    label for label, fields in table_mapping._IDENTITIES.items() if fields <= counterparty_numbers.OTHER_END)
# "收款/付款方式": the first word shares what follows the second. Both alone tell the direction.
_BARE_WAY = re.compile("收款?|付款?|[转汇][入出]|汇款")
_BOTH_WAYS = re.compile(f"(?:{_BARE_WAY.pattern}){{2,}}")
# Signs that stand for digits left out, and words that say only the last ones are written.
_MASK = re.compile(r"[*#?~•●○◎■□◆◇★☆⋯∗×]|([^\w\s]|[_xX])\s?\1|[0-9][xX][0-9]"
                   r"|尾(?!款)|末|后.{0,2}位|(?:卡号?|[账帐][号户])\W{0,2}[0-9]{3}|[0-9]\.[0-9]+[eE]\+?[0-9]{2}")
# How far apart two books may date one transfer, in days.
_PEER_DAYS = 3


class _Window(NamedTuple):
    rows: list
    material: dict | None
    digest: str
    verdicts: dict
    cited: tuple
    # Each row whose other end is not proved: None when its original names no one, else why that is open.
    peers: dict
    # Of those naming no one: what an unread column writes as the whole party ({row: "原第3行“对方信息”列：…"}).
    told: dict = {}
    # Of those open because of an unread column: whom its sentence names, where one party may be asked about (`_Named`).
    asked: dict = {}


def _tickets(case_id, canvas_id, anchor_ids, revision):
    """The anchor's tracking timestamp retires an in-flight ticket even after removal and undo."""
    rows = db.q_raw("""select p.anchor_id,p.reason,p.candidate_ids,p.recorded_at,r.requested_at,t.tracked_at,f.batch_id,r.review_nonce
        from trace_pending p join trace_requests r using(case_id,canvas_id,anchor_id,direction)
        join tracked_flows t on t.case_id=p.case_id and t.canvas_id=p.canvas_id and t.flow_id=p.anchor_id
        join effective_flows_among(?,?) f on f.id=p.anchor_id
        where p.case_id=? and p.canvas_id=? and p.anchor_id in (select unnest(?::bigint[])) and p.direction='target'
          and r.origin='user' and p.reason in (select unnest(?::varchar[]))
          and (p.canvas_id=0 or exists(select 1 from canvases where case_id=p.case_id and id=p.canvas_id))
          and exists(select 1 from effective_main_accounts where case_id=p.case_id and account=f.payee_account)""",
                    [case_id, list(anchor_ids), case_id, canvas_id, list(anchor_ids), sorted(_PENDING)])
    # The user may have answered at the other record of the same payment.
    answered = tracing._judgments(case_id, [row["anchor_id"] for row in rows])
    found = {}
    for row in rows:
        if (row["anchor_id"], "target") in answered:
            continue
        key = [_SESSION, POLICY, case_id, canvas_id, revision, *map(str, row.values())]
        found[row["anchor_id"]] = {**row, "ticket": sha256(card_queue._json(key).encode()).hexdigest()}
    return found


def issue(case_id, canvas_id, detail):
    """Freeze the trigger in the bulk transaction. No model job exists before the first graph read."""
    ids = [item["anchor_id"] for item in detail if item.get("reason") == "pending"]
    if not ids:
        return []
    db.x("""update trace_requests set review_nonce=? where case_id=? and canvas_id=? and direction='target'
            and anchor_id in (select unnest(?::bigint[]))""", [uuid4().hex, case_id, canvas_id, ids])
    current = _tickets(case_id, canvas_id, ids, analysis_snapshot.revision(case_id))
    return [{"anchor_id": str(key), "ticket": current[key]["ticket"]} for key in ids if key in current]


def revoke(case_id, canvas_id, tickets):
    """Revoke exactly these requests. A stale tab cannot cancel a later visit."""
    current = _tickets(case_id, canvas_id, [t.anchor_id for t in tickets], analysis_snapshot.revision(case_id))
    ids = [t.anchor_id for t in tickets if (current.get(t.anchor_id) or {}).get("ticket") == t.ticket]
    if ids:
        db.x("""update trace_requests set review_nonce=null where case_id=? and canvas_id=? and direction='target'
                and anchor_id in (select unnest(?::bigint[]))""", [case_id, canvas_id, ids])


def _originals(case_id, revision, rows):
    """A repeated full book can corroborate a window. Files that each hold a part of it are read together (`_parts`)."""
    ids = [row["id"] for row in rows]
    books, facts = {}, {}
    by_id, layouts = {row["id"]: row for row in rows}, {}
    for loc in trace_review._locators(case_id, ids, include_ledger=True, every_source=True):
        if not loc["ledger_evidence"] and loc["direction_basis"] == table_amount_sign.BOOK_BASIS:
            member = loc["source_id"], loc["member_path"]
            if member not in layouts:
                layouts[member] = trace_review._original_layout(case_id, loc)[0]
            loc = trace_review._turned_locator(by_id[loc["flow_id"]], loc, layouts[member])
        if not loc["suffix"] or not loc["ledger_evidence"] or loc["disposition"] not in {"imported", "duplicate"}:
            return
        book = books.setdefault((loc["source_id"], loc["member_path"], loc["header_scope"]), {})
        key = loc["flow_id"]
        fact = (loc["parser_version"], loc["ledger_evidence"])
        if key in book or facts.setdefault(key, fact) != fact:
            return
        book[key] = loc
    if not books:
        return
    if any(len(book) != len(ids) for book in books.values()):
        return _parts(case_id, revision, rows, list(books.values()))
    if len(books) == 1:
        return _book(case_id, revision, rows, next(iter(books.values())))
    # Only registrations already linked to these exact observations.
    # Withdrawing the first registration can leave several original
    # copies whose historical disposition is still "duplicate". The
    # locator order is stable. Every copy must pass the same checks.
    copies = list(books.values())
    imported = [book for book in copies if any(loc["disposition"] == "imported" for loc in book.values())]
    if len(imported) > 1 or (imported and any(loc["disposition"] != "imported" for loc in imported[0].values())):
        return
    primary = imported[0] if imported else copies[0]
    base = _book(case_id, revision, rows, primary)
    if not base:
        return
    digests, peers, told, asked = [base.digest], base.peers, base.told, base.asked
    for book in copies:
        if book is primary:
            continue
        other = _book(case_id, revision, rows, book)
        if not other or any(
                (base.verdicts[key]["evidence_status"], base.verdicts[key]["reason"])
                != (other.verdicts[key]["evidence_status"], other.verdicts[key]["reason"]) for key in ids):
            return
        digests.append(other.digest)
        # A copy may write a party where the first one is blank.
        peers = {key: peers.get(key) or other.peers.get(key) for key in {**peers, **other.peers}}
        if {key: party for key, (party, _) in told.items()} != {key: party for key, (party, _) in other.told.items()}:
            peers.update(dict.fromkeys({**told, **other.told}, UNREAD))
        # Asked only where every copy says the same.
        asked = {key: named for key, named in asked.items() if key in other.asked
                 and (named.heading, named.value) == (other.asked[key].heading, other.asked[key].value)}
    return base._replace(digest=sha256(card_queue._json(sorted(digests)).encode()).hexdigest(), peers=peers,
                         told={key: value for key, value in told.items() if not peers.get(key)}, asked=asked)


def _parts(case_id, revision, rows, books):
    """The window of a ledger that several files print in parts: each row checked in every file that holds it.

    A file does not say that it goes on where another ended. Only the balances do, and `_assess` asks them: no source
    numbers the rows of two files, so the order is that of the whole ledger rebuilt from its balances (`_rebuilt`).
    No model is asked about such a window (``material``)."""
    ids = [row["id"] for row in rows]
    if set().union(*books) != set(ids):
        return
    verdicts, digests, cited, peers, told = {}, [], [], {}, {}
    for book in books:
        part = _book(case_id, revision, [row for row in rows if row["id"] in book], book, credit=ids[0])
        if not part:
            return
        for key, verdict in part.verdicts.items():
            kept = verdicts.setdefault(key, verdict)
            if (kept["evidence_status"], kept["reason"]) != (verdict["evidence_status"], verdict["reason"]):
                return
        # As between whole copies: a party one file writes counts, and two that write different ones leave it open.
        for key, reason in part.peers.items():
            peers[key] = peers.get(key) or reason
        for key, party in part.told.items():
            if told.setdefault(key, party)[0] != party[0]:
                peers[key] = UNREAD
        digests.append(part.digest)
        cited.extend(part.cited)
    return _Window(rows, None, sha256(card_queue._json([ids, sorted(digests)]).encode()).hexdigest(), verdicts,
                   tuple(cited), peers, {key: party for key, party in told.items() if not peers.get(key)}, {})


def _turned_posting(row, loc, booked, line, columns):
    """Whether the cells of a `trace_review._turned_locator` posting write what was booked, and its flag plainly the opposite way.

    The way itself is not proved here: `_assess` asks the balances for it, row by row. They prove it for money held;
    that the ledger is no debt, the import has shown by the interest it pays (`table_amount_sign`)."""
    if (booked["reported_status"] not in {"unknown", "source_reported_success"} or loc["time_evidence_limited"]
            or not loc["time_evidence"] or not table_time_formats.validate_source_time_evidence(loc["time_evidence"])):
        return False
    if any(len(columns.get(field, ())) != 1 for field in ("trade_time", "direction", "amount")):
        return False

    def text(field, place=0):
        index = columns[field][place]["index"]
        cell = line[index] if index < len(line) else {"present": False}
        return table_import._text(cell["value"]) if cell["present"] and cell["kind"] in {"text", "number"} else ""
    amount, error = table_import._money(text("amount"), columns["amount"][0])
    if error or amount is None or amount <= 0:  # A minus beside the flag says the way too: two marks, not one.
        return False
    stamps = json.loads(loc["time_evidence"])["values"]

    def same_time():
        """The cell the import read, or a date cell of the workbook, which stores a number of days."""
        if stamps[0]["raw"] == text("trade_time"):
            return True
        cell = line[columns["trade_time"][0]["index"]]
        try:
            return (cell["kind"] == "number"
                    and from_excel(float(cell["value"])).replace(microsecond=0) == row["trade_time"].replace(microsecond=0))
        except (OverflowError, TypeError, ValueError):  # No date is stored under this number.
            return False
    values = [table_import._text(cell["value"]) if cell["present"] else "" for cell in line]
    written = table_import._written_currency(values, columns)
    return (row["raw_self_account"] in {text(field, place) for field in ("self_account", "self_card")
                                        for place in range(len(columns.get(field, ())))}
            and source_ledger.states_direction(text("direction"), "out" if booked["direction"] == "in" else "in")
            and (written or "CNY") == row["currency"] and not any(table_import._unbound_currency_columns(
                [cell["header"] or "" for cell in line], columns))
            and len(stamps) == 1 and stamps[0]["role"] == "transaction"
            and stamps[0]["column_index"] == columns["trade_time"][0]["index"] + 1 and same_time()
            and stamps[0]["basis"] in {"source_wall_clock", "explicit_offset"}
            and table_import._time(stamps[0]["wall_clock"]) == row["trade_time"]
            and transaction_time.clock({"trade_time_utc": stamps[0]["utc"]}) == row["trade_time_utc"])


def _split_amount_matches(header, line, columns, ledger, amount):
    """Corroborate the frozen posting using both physical amount cells and its independent marker."""
    if (len(line) != len(header) or not source_ledger.currency_of(ledger)
            or ledger["reported_status"] not in {"unknown", "source_reported_success"}):
        return False
    movement = "income_amt" if ledger["direction"] == "in" else "expense_amt"
    for field in ("direction", "income_amt", "expense_amt"):
        if len(columns.get(field, ())) != 1:
            return False
        [column] = columns[field]
        index = column["index"]
        cell = line[index]
        if (not header[index]["present"] or header[index]["kind"] != "text"
                or not cell["present"] or cell["kind"] not in {"text", "number"}
                or cell.get("header_row") != ledger["header_scope"] or cell["fields"] != [field]):
            return False
        if field == "direction":
            if table_import._text(cell["value"]) != ledger["source_direction"]:
                return False
            continue
        if field != movement and cell["value"] == "":
            continue
        value, error = table_import._money(cell["value"], column)
        if error or value != (amount if field == movement else 0):
            return False
    return True


def _confirmed_money(case_id, first, last, header, region, columns):
    """Restore only confirmed financial positions. Re-derive their roles and scales from this physical header."""
    member, scope = first["member_path"], int(first["header_scope"])
    profile = first["parser_version"]
    sessions = db.q_raw("""select request_json, json_extract_string(result_json,'$.model_mapping') used_columns
        from import_sessions where case_id=? and import_id=? and sha256=? and stage='done'""",
        [case_id, first["source_id"], first["sha256"]])
    if not sessions or not sessions[0]["used_columns"]:
        return
    request = json.loads(sessions[0]["request_json"] or "{}")
    if (import_column_decision.receipt(request) != json.loads(sessions[0]["used_columns"])
            or any(e.get("basis") == "manual_override" and e["field"] in ACCOUNT_CARD_FIELDS
                   for e in region)):
        return
    names = [cell["value"] for cell in header]
    digest = import_queue._header_digest(dict(enumerate(names, 1)))
    labels = table_import._columns(names, profile)
    financial = {*table_financial.MONEY_FIELDS, "currency"}
    chosen = {}
    for item in import_column_decision.frozen(request):
        field, number = item["field"], item["column"]
        if (item["member_path"], item["header_row"]) != (member, scope) or field not in financial:
            continue
        decision = item.get("decision") or {}
        origin = decision.get("scope") or {}
        if (field in chosen or item["basis"] != import_column_decision.CONFIRMED
                or not item["model_suggested"] or item["decided_by"] != import_column_decision.DECIDED_BY
                or origin.get("source_sha256") != first["sha256"] or origin.get("member_path") != member
                or origin.get("header_row") != scope or type(origin.get("region_last_row")) is not int
                or origin["region_last_row"] < last or decision.get("header_sha256") != digest
                or decision.get("field") != field or decision.get("column") != number
                or type(number) is not int or not 1 <= number <= len(header)
                or item.get("heading_sha256") != import_queue._heading_digest(names[number - 1])):
            return
        chosen[field] = (number, item["basis"])
    try:
        table_import._inject_model_columns(columns, names, labels, chosen, profile, query_owner=False)
    except table_import.ModelColumnError:
        return
    # Another physical heading can compete even when the user selected
    # only one and both columns happen to contain the very same values.
    fields = {"balance"} | (columns.keys() & {"currency"}) | ({"amount"} if columns.get("amount") else {"income_amt", "expense_amt"})
    if financial.intersection(columns) != fields or any(table_import._unbound_currency_columns(names, columns)):
        return
    for index, name in enumerate(names):
        for field in financial.intersection(table_import._model_confirm_headings(name, profile)):
            if field not in fields or not columns[field] or columns[field][0]["index"] != index:
                return
    fields.update(field + "_unit" for field in table_financial.MONEY_FIELDS if columns.get(field + "_unit"))
    for field in fields:
        registered = [e for e in region if e["field"] == field]
        if len(registered) != 1 or len(columns.get(field, ())) != 1:
            return
        [proof], [column] = registered, columns[field]
        index = column["index"]
        if (not header[index]["present"] or header[index]["kind"] != "text"
                or proof.get("candidate_count") != "1" or proof.get("column_index") != str(index + 1)
                or proof.get("column") != labels[index] or proof.get("unit") != column["unit"]
                or proof.get("unit_factor") != str(column["factor"])
                or proof.get("basis") != table_import._mapping_basis(column)):
            return
    if balance_chain.eligible_heading(names[columns["balance"][0]["index"]]):
        return fields


def _own_only_layout(first, header, region, columns):
    """Admit only fully identified own-ledger columns, with no possible second endpoint."""
    required = {"trade_time", "self_account", "direction", "balance"}
    required.update({"amount"} if "amount" in columns else {"income_amt", "expense_amt"})
    if (not required <= columns.keys() <= required | {"currency", "self_name", "summary", "trade_no", "transaction_type"}
            or len(columns) != len(header) or any(len(items) != 1 for items in columns.values())
            or len({items[0]["index"] for items in columns.values()}) != len(header)
            or any(not cell["present"] or cell["kind"] != "text" for cell in header)):
        return False
    names = [cell["value"] for cell in header]
    expected = table_import._region_evidence(names, columns, table_import._columns(names, first["parser_version"]),
                                             first["member_path"], first["header_scope"])
    return (balance_chain.eligible_heading(names[columns["balance"][0]["index"]])
            and region == [{key: str(value) for key, value in item.items()} for item in expected])


def _own_only_posting(row, locator, ledger, line, columns):
    """Check the physical account, time, marker and currency before the usual exact money checks."""
    peer = "payer" if ledger["direction"] == "in" else "payee"
    if (any(row.get(peer + "_" + key) or ledger["row"][peer + "_" + key] or row.get("source_counter_" + key)
            for key in ("account", "name", "bank"))
            or row.get(peer + "_card") or not source_ledger.currency_of(ledger)
            or ledger["reported_status"] not in {"unknown", "source_reported_success"}
            or len(line) != len(columns) or locator["time_evidence_limited"]
            or not table_time_formats.validate_source_time_evidence(locator["time_evidence"])):
        return False
    values = {}
    for field, [column] in columns.items():
        cell = line[column["index"]]
        if field == "currency" and not cell["present"]:
            continue  # A blank cell says CNY, as no column does.
        if (not cell["present"] or cell["kind"] not in {"text", "number"} or cell["fields"] != [field]
                or cell.get("header_row") != ledger["header_scope"]
                or column.get("unit_currency") and column["unit_currency"] != source_ledger.currency_of(ledger)):
            return False
        values[field] = table_import._text(cell["value"])
    times = json.loads(locator["time_evidence"])["values"]
    if len(times) != 1:
        return False
    [stamp] = times
    clock_index = columns["trade_time"][0]["index"]
    return (stamp["role"] == "transaction" and stamp["column_index"] == clock_index + 1
            and stamp["column"] == line[clock_index]["header"] and stamp["raw"] == values["trade_time"]
            and stamp["basis"] in {"source_wall_clock", "explicit_offset"}
            and table_import._time(stamp["wall_clock"]) == row["trade_time"]
            and transaction_time.clock({"trade_time_utc": stamp["utc"]}) == row["trade_time_utc"]
            and values["self_account"] == row["raw_self_account"] and values["direction"] == ledger["source_direction"]
            and (table_import._source_currency(values["currency"]) if values.get("currency") else "") == ledger["source_currency"])


def _writes_a_number(value, digits, own):
    """Whether a cell writes a number other than our own, in ``digits`` digits however spelled, or in part."""
    text = unicodedata.normalize("NFKC", value).strip()
    found = counterparty_numbers.runs(text)
    if any(key not in own() for *_, key in found):
        return True
    for start, end, *_ in reversed(found):
        text = text[:start] + text[end:]
    count = sum(map(str.isdecimal, text))
    return count >= digits or count >= 2 and bool(_MASK.search(text))


def _writes_party(heading, value, own):
    """Whether a column the import left unread writes, by its heading, who the other end is."""
    digits = _party_digits(heading)
    return digits is not None and (_writes_a_number(value, digits, own) if digits else account_keys.spelling_key(value) not in own())


def _open_peer(row, header, line, own, *, incoming):
    """Whether this original names no one at its other end (None), else why its party is still open.

    Only columns count. A memo is often written by the parties themselves: it is a lead, never an identity."""
    peer = "payer" if incoming else "payee"
    if any(counterparty.given(row.get(key)) for key in (
            peer + "_account", "raw_" + peer + "_account", peer + "_card", "source_counter_account")):
        return UNVERIFIED

    for index, cell in enumerate(line):
        value = table_import._text(cell["value"]) if cell["present"] else ""
        if not counterparty.given(value):
            continue
        fields = set(cell["fields"])
        if fields & counterparty_numbers.OTHER_END:
            # A name or a bank alone leaves the account unwritten. A bank's own number has 12 digits.
            if (counterparty_numbers.names_other_end(fields) or _writes_a_number(value, 4, own)
                    and not (all("bank" in field for field in fields) and re.fullmatch("[0-9]{12}", value.strip()))):
                return UNVERIFIED
        elif fields <= counterparty_numbers.FREE_TEXT:
            if _writes_party(header[index]["value"] if index < len(header) else "", value, own):
                return UNREAD


@cache
def _party_digits(heading, *, others=True):
    """How many digits make a cell under this heading the other party's number: 0 when any value names the
    party, None when none does. What the data were asked for by ("查询条件") is no party.

    Without ``others`` an account in other words counts as none: such a heading keeps a step open, no rule reads it."""
    heading = table_import._simplified(unicodedata.normalize("NFKC", heading)).translate(_TRADITIONAL).casefold()
    if others and (spelled := _SLASHED_ACCOUNT.sub("ac no", heading)) != heading:
        # Read both ways: the spelling only ever adds, and never hides what the heading says as written.
        return min((d for d in (_party_digits(heading, others=False), _party_digits(spelled)) if d is not None), default=None)
    heading = _ENGLISH_GAP.sub("", heading)
    whole = "".join(_HEADING_PARTS.split(heading))
    if "查询条件" in whole or "查询对象" in whole:
        return None
    if whole in _PARTY_LABELS:
        return 0
    if _BOTH_WAYS.fullmatch(whole):
        return 4
    # Also with its spaces closed up, alone and as a whole: "对 方 户 名/备 注", "账(卡)号".
    parts = {whole}
    for split in (_HEADING_PARTS.split(heading), _HEADING_PARTS.split("".join(heading.split()))):
        split = [part for part in split if part]
        if split and _BARE_WAY.match(split[-1]):
            split = [part for part in split[:-1] if not _BARE_WAY.fullmatch(part)] + split[-1:]
        parts.update(split)
    found = []
    for part in parts:
        party, account = _PARTY_HEADING.search(part), _ACCOUNT_HEADING.search(part)
        if (_FIGURE_HEADING.search(part) or not party and (_OWN_HEADING.search(part) or _QUERIED_HEADING.fullmatch(part)) or _PAPER_HEADING.search(part) and not account
                or _MEMO_HEADING.search(part) and not (account or re.search("户名|名称|全称|姓名|信息|name", part))):
            if others and _FEE_ACCOUNT_HEADING.search(part) and not _OWN_HEADING.search(part):
                found.append(8)
            continue
        coded = _KIND_HEADING.search(part) or _MEMO_HEADING.search(part)
        if party:
            found.append(4 if coded else 0)
        elif account:
            numbered = _SERIAL_HEADING.search(part) or coded and not re.search("账号|卡号", part)
            found.append(8 if numbered else 4)
        elif others and _OTHER_ACCOUNT_HEADING.search(part):
            found.append(8)
    return min(found, default=None)


def _party_cells(row, header, line, own, *, incoming):
    """The unread columns of this row headed as its other end, as (index, heading, value); none where a column the
    import does know writes a number of that end."""
    unread = [set(cell["fields"]) <= counterparty_numbers.FREE_TEXT for cell in line]
    if _open_peer(row, header, [{**cell, "present": False} if skip else cell for cell, skip in zip(line, unread)], own,
                  incoming=incoming):
        return []
    found = []
    for index, cell in enumerate(line):
        value = table_import._text(cell["value"]) if cell["present"] else ""
        heading = header[index]["value"] if index < len(header) else ""
        if unread[index] and counterparty.given(value) and _writes_party(heading, value, own):
            found.append((index, heading, value))
    return found


def _may_be_party(case_id, row, own, name, number, *, incoming):
    """Whether nothing says that this name or number is the account itself, and the case does not know it otherwise:
    a name must be a stranger's to every holder a ledger of the case writes, however spelled; a number may not stand
    under another holder's name, be disputed or be one of the case's own ledgers. Such a ledger would have to hold the
    other side (`_recorded_elsewhere`)."""
    end, mine = ("payer", "payee") if incoming else ("payee", "payer")
    written = row.get(end + "_name")
    if name:
        held = ledger_navigation._once(("holder names", case_id), lambda: pair_books.holder_names(case_id))
        given = lambda names: {held for held in names if counterparty.given(held, name=True)}
        holders = given((row.get("self_name"), row.get(mine + "_name"), *held.get(row["self_account"], ())))
        others = given(other for names in held.values() for other in names)
        # A traditional spelling cannot be told from another name.
        if not holders or any(not _simplified_only(text) for text in (name, *holders, *others)) or any(
                not account_identity.strangers({name}, {other}) for other in holders | others):
            return False
        if counterparty.given(written, name=True) and account_identity.names_apart({name}, {written}):
            return False
    if number:
        key = account_keys.spelling_key(number)
        try:
            if (not counterparty_numbers.excludes_own(number, own()) or counterparty_numbers.disputed(case_id, {key})
                    or counterparty_numbers.reused(case_id, key, holder=name or (written or ""))
                    or counterparty_numbers.ledger_key(case_id, number)):
                return False
        except ValueError:
            return False
    return bool(name or number)


def _simplified_only(text):
    """Whether every character is one the simplified standard holds (GB 2312)."""
    try:
        return bool(unicodedata.normalize("NFKC", text).encode("gb2312"))
    except UnicodeEncodeError:
        return False


def _known_names(case_id):
    """Every company's or person's name that stands on its own in a name column of the case, the other end's or the holder's."""
    return {key for row in db.q_raw(f"""select distinct unnest([self_name,payer_name,payee_name]) as name
                from {db.case_flows(case_id)} where case_id=?""", [case_id])
            if party_text.is_company(key := party_text.name_key(row["name"])) or party_text.is_person(key)}


def _written_party(case_id, row, header, line, own, *, source_row, incoming):
    """The other party an unread column of this row writes in full (`party_text.read`), as (party, where), or None.
    Every column headed as the other end must say the same (`_may_be_party`).

    A text does not show where a name begins: a remark may have grown together with it ("收款人：急办甲公司").
    Such a name counts only where a name column of the case writes the very same one, or where the heading itself asks
    for a name and the cell holds nothing else. Beside a complete number the step rests on the number, without the name."""
    from . import trace_named_party
    found, way = {}, "in" if incoming else "out"
    for _, heading, value in _party_cells(row, header, line, own, incoming=incoming):
        party = _party_digits(heading, others=False) is not None and (
            party_text.read(heading, value, way) or trace_named_party.plain_party(heading, value, way))
        if not party:
            return None
        found.setdefault((account_keys.spelling_key(party.number or ""), party.name), []).append((heading, value, party.number))
    if len(found) != 1:
        return None
    [((key, name), cells)] = found.items()
    # Of several cells that say the same, one whose heading asks for a name speaks for all.
    heading, value, number = next((cell for cell in cells if name and party_text.is_whole_cell(*cell[:2], name)), cells[0])
    if not _may_be_party(case_id, row, own, name, number, incoming=incoming):
        return None
    if any(tracing.text_refused(case_id, row["id"], _cell_hash(*cell[:2])) for cell in cells):
        return None  # The user did not follow what a judgment read here; a name learned later does not outrank that.
    where = f"原第 {source_row} 行“{heading.strip()}”列"
    if name and not party_text.is_whole_cell(heading, value, name) and party_text.name_key(name) not in ledger_navigation._once(
            ("company names", case_id), lambda: _known_names(case_id)):
        return ((key, None), f"{where}写着：{value.strip()}。按其中的账号认定对方，名称未经核实。") if number else None
    return (key, name), f"{where}写明对方：{value.strip()}。"


class _Named(NamedTuple):
    """The one name, or name and number, a sentence in the other party's column writes: what a question may ask about."""
    row_id: int
    source_row: int
    column: int  # From one, as the original's cells are cited.
    heading: str
    value: str
    start: int
    end: int
    kind: str
    number: str | None


def _named_party(case_id, row, header, line, own, *, source_row, incoming):
    """Whom the one unread column of this row headed as the other end names in a sentence, or None. A cell that names
    several, or speaks of somebody who stands between, is left to the user."""
    cells = _party_cells(row, header, line, own, incoming=incoming)
    if len(cells) != 1:
        return None
    [(index, heading, value)] = cells
    if _party_digits(heading, others=False) is None or not party_text.headed(heading, "in" if incoming else "out"):
        return None  # "对方代理人", "原收款单位": the column itself is somebody else's.
    found = party_mentions.mentions(value) or []
    names, numbers = [m for m in found if m.kind != "number"], [m for m in found if m.kind == "number"]
    if len(names) > 1 or len(numbers) > 1 or not found or any(party_mentions.between(value, mention, found) for mention in found):
        return None
    [asked] = names or numbers
    if not party_mentions.is_placed(value, asked):
        return None
    number = value[numbers[0].start:numbers[0].end] if numbers else None
    if party_text.may_be_another(value[asked.start:asked.end]) or number and party_text.is_other_number(heading, value[:numbers[0].start], number):
        return None
    if not _may_be_party(case_id, row, own, value[asked.start:asked.end] if names else None, number, incoming=incoming):
        return None
    return _Named(row["id"], source_row, index + 1, heading, value, asked.start, asked.end, asked.kind, number)


def with_judged(window, receipt):
    """The window with the party an adopted judgment names, where its cell still writes it at the same place; None
    where it does not. The judgment names a party only: every amount stays as the balances prove it."""
    named = window.asked.get(int(receipt["row_id"]))
    if named is None or judgment_of(named) != {key: receipt[key] for key in judgment_of(named)}:
        return None
    text = named.value[named.start:named.end]
    said = f"原第 {named.source_row} 行“{named.heading.strip()}”列写着：{named.value.strip()}。据此判断对方是{text}，金额仍只按余额核算。"
    return window._replace(peers={**window.peers, named.row_id: None},
                           told={**window.told, named.row_id: ((None, text), said)})


def judgment_of(named):
    """What a judgment is bound to: the row, the place in its cell and the whole cell as written."""
    return {"row_id": str(named.row_id), "source_row": named.source_row, "column": named.column,
            "start": named.start, "end": named.end,
            "cell_sha256": _cell_hash(named.heading, named.value)}


def _cell_hash(heading, value):
    return sha256(card_queue._json([heading, value]).encode()).hexdigest()


def _opposite(case_id, ids):
    """The records that may book one of these again by currency, amount and day: ``[{mine, id}]``."""
    clock = transaction_time.sql_clock
    # The narrow stored rows: the effective projection is read for the few of one amount only.
    book = source_ledger.settled_flows_sql(case_id)
    return db.q_raw(f"""select m.id mine,f.id from {book} m join {book} f on f.case_id=m.case_id and f.amount=m.amount
            and f.currency is not distinct from m.currency and f.id<>m.id
            and ({clock("f")} is null or abs(datediff('day',{clock("f")},{clock("m")}))<=?)
        where m.case_id=? and m.id in (select unnest(?::bigint[]))""", [_PEER_DAYS, case_id, sorted(ids)])


def _recorded_elsewhere(case_id, ids):
    """Those of these rows another ledger holds a record for that may be their other side.

    Same currency and amount, the opposite way, within ``_PEER_DAYS`` either way, not folded with another
    ledger's record, and not naming someone else at its own other end: another number alone may be this
    account's card, so the holder written with it must be another too (`pair_assessed._naming_others`)."""
    near = _opposite(case_id, ids)
    if not near:
        return set()
    ids = sorted({row["id"] for row in near})
    mates = {}
    for table, key, status in (("fact_fold_members", "kept_id", ""),
                               ("event_members", "event_id", "and k.status='confirmed' and o.status='confirmed'")):
        for row in db.q_raw(f"""select k.flow_id,o.flow_id mate from {table} k join {table} o
                on o.case_id=k.case_id and o.{key}=k.{key} and o.flow_id<>k.flow_id {status}
                where k.case_id=? and k.flow_id in (select unnest(?::bigint[]))""", [case_id, ids]):
            mates.setdefault(row["flow_id"], []).append(row["mate"])
    found = {row["id"]: row for row in db.q_raw("""select id,self_account,self_name,payer_account,raw_payer_account,payer_name,
            payee_account,raw_payee_account,payee_name from effective_flows_among(?,?)""",
        [case_id, sorted({*ids, *(row["mine"] for row in near), *(key for keys in mates.values() for key in keys)})])}
    rivals = []
    for pair in near:
        mine, row = found[pair["mine"]], found.get(pair["id"])
        if row is None or row["self_account"] == mine["self_account"]:
            continue
        if any(key in found and found[key]["self_account"] != row["self_account"] for key in mates.get(row["id"], ())):
            continue
        # The other side of what we paid is what it received, and the reverse.
        far, close = ("payee", "payer") if mine["payer_account"] == mine["self_account"] else ("payer", "payee")
        if not row["self_account"] or row["self_account"] == row[far + "_account"]:
            rivals.append((row, close, mine["self_account"], {mine["self_name"], mine[close + "_name"]}, mine["id"]))
    if not rivals:
        return set()
    own = {row_id: counterparty_numbers.own_numbers(case_id, SimpleNamespace(id=row_id)) for row_id in {item[-1] for item in rivals}}
    # Only the rivals' own numbers are looked up: the names of every ledger are not needed for one step.
    names = pair_books.holder_names(case_id, {row[close + "_account"] for row, close, *_ in rivals} - {None, ""})
    read = SimpleNamespace(case=SimpleNamespace(names=names))
    return {row_id for named, (row, close, *_, row_id) in zip(
                pair_assessed._naming_others(read, [item[:4] for item in rivals]), rivals)
            if not (named and all(counterparty_numbers.excludes_own(row[key], own[row_id])
                                  for key in (close + "_account", "raw_" + close + "_account")))}


def _book(case_id, revision, rows, locators, credit=None):
    """Read every posting from the same physical area and verify its registered cells. ``credit``: the inflow, where
    another file may hold it (`_parts`)."""
    ids = [row["id"] for row in rows]
    credit = ids[0] if credit is None else credit
    first = locators[ids[0]]
    source = first["source_id"]
    cells = {}
    entries = [(row, locators[row["id"]]) for row in rows]
    try:
        import_report._scope(case_id, source, first["member_path"], revision)
        # In a two-ended book the relevant counterparty is opposite
        # the same raw book account on each row, including the credit.
        document, evidence = trace_review._original_layout(case_id, first)
        region = [e for e in evidence if e.get("header_row") == first["header_scope"]]
        counter = trace_review._counterparty_region(first, region)
        two_ended = not counter and trace_review._two_ended_region(first, region)
        own_only = not counter and not two_ended
        if own_only and any(not loc["header_scope"] or trace_review._physical_header(loc, document) != loc["header_scope"]
                            or row["raw_self_account"] != rows[0]["raw_self_account"] for row, loc in entries):
            return
        own = rows[0]["raw_self_account"] if two_ended else None
        shared = {row["id"]: own for row in rows if own and row["raw_self_account"] == own
                  and row["raw_payer_account"] != row["raw_payee_account"]
                  and own == row["raw_payee_account" if row["id"] == credit else "raw_payer_account"]}
        verdicts = trace_review._member_verdicts(case_id, source, entries, revision,
                                                dict.fromkeys(ids, credit), shared, original_cells=cells)
    except ServiceError as exc:
        if exc.status in (404, 409):
            return
        raise
    header = cells.get(int(first["header_scope"]))
    if not header:
        return
    columns = table_import._candidates([cell["value"] for cell in header], first["parser_version"])
    if own_only and not _own_only_layout(first, header, region, columns):
        return
    confirmed = None
    if any(e["field"] in table_financial.MONEY_FIELDS and e.get("basis") == "manual_override"
           and not columns.get(e["field"]) for e in region):
        last = max(loc["source_row"] for _, loc in entries)
        confirmed = _confirmed_money(case_id, first, last, header, region, columns)
        if not confirmed:
            return
    split = not columns.get("amount")
    money_fields = [("balance", table_import._balance_money)]
    if not split:
        money_fields.append(("amount", table_import._money))
    material, peers, told, asked = [], {}, {}, {}

    @cache
    def own_numbers():
        return counterparty_numbers.own_numbers(case_id, SimpleNamespace(id=credit))

    for row, loc in entries:
        turned = loc.get("turned")
        try:
            raw = json.loads(loc["ledger_evidence"]) if turned else source_ledger.validate(loc["ledger_evidence"])
        except ValueError:
            return
        observed = raw["row"]
        if (raw["kind"] != "financial" or raw["direction"] != ("in" if row["id"] == credit else "out")
                or observed["currency"] != row["currency"] or transaction_time.basis(observed) != transaction_time.basis(row)
                or transaction_time.clock(observed) != transaction_time.clock(row)
                or any(observed[key] != row["raw_" + key] for key in ("self_account", "payer_account", "payee_account"))
                or any(observed[key] != str(row[key]) for key in ("amount", "balance"))
                or not cells.get(loc["source_row"])):
            return
        line = cells[loc["source_row"]]
        if turned and (own_only or split or confirmed or two_ended or not _turned_posting(row, loc, raw, line, columns)):
            return
        if own_only and not _own_only_posting(row, loc, raw, line, columns):
            return
        # Respect the units of the original heading, including cents. A
        # matching calculated balance may not stand in for the physical cells.
        current = columns
        if confirmed:
            if (len(line) != len(header) or not source_ledger.currency_of(raw)
                    or raw["reported_status"] not in {"unknown", "source_reported_success"}):
                return
            for field in confirmed:
                cell = line[columns[field][0]["index"]]
                if field == "currency" and not cell["present"]:
                    continue
                if (not cell["present"] or cell["kind"] not in {"text", "number"}
                        or cell.get("header_row") != raw["header_scope"] or cell["fields"] != [field]):
                    return
            values = [cell["value"] for cell in line]
            current, issues = table_import._financial_candidates(values, columns)
            if (issues or table_import._written_currency(values, current) != raw["source_currency"]
                    or any(c.get("unit_currency") and c["unit_currency"] != source_ledger.currency_of(raw)
                           for field in table_financial.MONEY_FIELDS for c in current.get(field, ()))):
                return
        if split and not _split_amount_matches(header, line, current, raw, row["amount"]):
            return
        if two_ended:
            # Neither a different section's heading nor a saved manual
            # assignment can stand in for the physical endpoints here.
            if row["id"] not in shared:
                return
            citation = verdicts[row["id"]].get("citation")
            peer = "payer_account" if row["id"] == credit else "payee_account"
            if not citation or (citation["header_row"], citation["column"]) != (two_ended[0], two_ended[1][peer]):
                return
            for field in ("payer_account", "payee_account", "self_account"):
                if len(columns.get(field, ())) != 1:
                    return
                index = columns[field][0]["index"]
                if (field in two_ended[1] and index + 1 != two_ended[1][field]
                        or index >= len(line) or not line[index]["present"]
                        or line[index]["kind"] not in {"text", "number"}
                        or table_import._text(line[index]["value"]) != row["raw_" + field]):
                    return
        for field, read_money in money_fields:
            if len(current.get(field, ())) != 1:
                return
            [column] = current[field]
            if column["index"] >= len(line):
                return
            cell = line[column["index"]]
            if not cell["present"] or cell["kind"] not in {"text", "number"}:
                return
            value, error = read_money(cell["value"], column)
            if error or value is None or (value.copy_abs() if field == "amount" else value) != row[field]:
                return
            if own_only and field == "amount" and format(value, ".2f") != raw["signed_amount"]:
                return
        incoming = row["id"] == credit
        if (verdicts[row["id"]]["evidence_status"] != "supported"
                or not row["payer_account" if incoming else "payee_account"]):
            peers[row["id"]] = _open_peer(row, header, line, own_numbers, incoming=incoming)
            if peers[row["id"]] == UNREAD and (party := _written_party(
                    case_id, row, header, line, own_numbers, source_row=loc["source_row"], incoming=incoming)):
                peers[row["id"]], told[row["id"]] = None, party
            elif peers[row["id"]] == UNREAD and (named := _named_party(
                    case_id, row, header, line, own_numbers, source_row=loc["source_row"], incoming=incoming)):
                asked[row["id"]] = named
        # Display labels de-duplicate headings and invent labels for blank cells.
        # Keep the physical header and distinguish absent cells from explicit blanks.
        material.append({"原行": loc["source_row"], "列号、表头、原值": [
            [i + 1, header[i]["value"] if i < len(header) and header[i]["present"] else None,
             line[i]["value"] if i < len(line) and line[i]["present"] else None]
            for i in range(max(len(line), len(header)))]})
    packet = {"成员": first["member_path"], "表头行": first["header_scope"],
              "本笔入账": material[0], "全部候选出账": material[1:]}
    digest = sha256(card_queue._json([source, first["sha256"], first["member_sha256"], first["parser_version"],
                                    ids, packet]).encode()).hexdigest()
    # Split columns, statements without a counterparty and turned flags extend
    # the rule proof only. None grants a new model question about these cells.
    return _Window(rows, None if split or own_only or any(loc.get("turned") for _, loc in entries) else packet, digest, verdicts,
                   tuple((source, loc["record_no"]) for _, loc in entries), peers, told, asked)


def _read(case_id, anchor_id, revision):
    anchor = db.q_raw("select * from effective_visible_flows_among(?,[?::bigint])", [case_id, anchor_id])
    if not anchor or not anchor[0]["payee_account"]:
        return
    own, _ = ledger_navigation.own_record(case_id, anchor[0]["payee_account"], anchor[0])
    if own["self_account"] != own["payee_account"]:
        return
    if own["id"] != anchor_id:
        anchor = db.q_raw("select * from effective_visible_flows_among(?,[?::bigint])", [case_id, own["id"]])
    [anchor] = anchor
    decision = ledger_navigation.proven(case_id, anchor["payee_account"], anchor, "target")
    if past := decision.get("_from"):
        return _read(case_id, int(past["id"]), revision)
    if (decision["status"] != "pending" or decision["rule"] not in _PENDING
            or not decision["candidates"] or decision.get("_currency_break")):
        return
    ids = [int(row["id"]) for row in decision["candidates"]]
    found = {row["id"]: row for row in db.q_raw("select * from effective_visible_flows_among(?,?)", [case_id, ids])}
    if len(found) != len(ids):
        return
    rows = _to_overdraft([anchor, *(found[key] for key in ids)])
    ids = [int(row["id"]) for row in rows[1:]]
    if any(row["balance"] is None or row["self_account"] != anchor["self_account"]
           or row["currency"] != anchor["currency"] for row in rows) or any(row["balance"] < 0 for row in rows[:-1]):
        return
    # The amount rule may already have deferred before checking the other
    # books. A competing posting even after the last listed debit could be
    # another destination in this window. Never silently omit such a book.
    account = anchor["self_account"]
    start, end = transaction_time.clock(anchor), _next_credit(case_id, account, rows)
    if ledger_navigation._other_ledgers_between(case_id, account, anchor, start, end, [anchor["id"], *ids]):
        return
    return _originals(case_id, revision, rows)


def _to_overdraft(rows):
    """The receipt and its payments up to the first one that takes the account below zero: all the account held went into
    it, so nothing of the receipt is left for the payments of a later time. One of the same time leaves them all."""
    place = next((place for place, row in enumerate(rows) if place and row["balance"] is not None and row["balance"] < 0), None)
    if place is None:
        return rows
    spent, clock = rows[place], transaction_time.clock
    if clock(spent) is None or any(clock(row) is None or clock(row).replace(second=0) <= clock(spent) for row in rows[place + 1:]):
        return rows
    return rows[:place + 1]


def _next_credit(case_id, account, rows):
    """The last moment of the credit that ends the window of ``rows`` (the inflow, then its debits), or None. It
    follows the last debit: one of the inflow's own time may have come first."""
    def ends(rows):
        dated, minutes = ledger_navigation._dated(case_id, rows), ledger_navigation._minutes(case_id, rows)
        return max((ledger_navigation._clock_span(row, dated, minutes)[1] for row in rows), default=None)
    return ends(ledger_navigation._ledger_records(case_id, account, rows[0], "in", ">=", ends(rows), limit=1))


def _outside_window(case_id, account, rows):
    """Exclude only unposted records with one explicit, distant transaction day.

    Bound the prior balance through the next credit, not just the named
    debits. Keep two adjacent days on either side for unknown time zones
    and day-only precision. No assertion about the unresolved party is needed.
    """
    if any(row.get("trade_time_utc") is not None or not row["trade_time"] for row in rows):
        return False
    anchor = rows[0]
    low = high = None
    # Keep the exact same prior effective ledger and next-credit semantics
    # as closed_rows and _read. Zero-value display records are not boundaries.
    [prior] = db.q_raw(f"""select max(trade_time) stamp from {scoped_flows.of(case_id, [account])}
        where self_account=? and currency=? and trade_time < ?""",
        [account, anchor["currency"], anchor["trade_time"]])
    boundary = _next_credit(case_id, account, rows)
    if prior["stamp"] and boundary:
        low, high = prior["stamp"].date(), boundary.date()
    from datetime import timedelta
    from ... import mirror_pairs
    from . import pending_clock
    if low is not None and high is not None:
        low = mirror_pairs._shift(low, timedelta(days=-2))
        high = mirror_pairs._shift(high, timedelta(days=2))
    return pending_clock.outside_window(case_id, low, high, trace=True)


def _proof(case_id, window, *, share_only=False):
    proof, _ = _assess(case_id, window.rows, window.verdicts, window.peers if share_only else None, window.told)
    return proof


def _declared_in_order(case_id, ids):
    """Whether no posting number the sources declare of these records, in this order, speaks against it."""
    # The ranks of independent balance segments start again at one.
    # Compare only declared posting numbers within their own source scope.
    declared = event_resolution._explicit_metadata(case_id, list(ids))
    previous = {}
    for row_id in ids:
        note = declared.get(str(row_id))
        if not note or note.get("undeclared"):
            continue
        if note.get("conflict"):
            return False
        if note["posting_order"]:
            number = int(note["posting_order"])
            for scope in note["order_scopes"]:
                if scope in previous and previous[scope] >= number:
                    return False
                previous[scope] = number
    return True


def _closed_blocks(case_id, rows):
    """Two printed blocks of the same ledger can meet in time, not on the page.

    Require independent physical neighbours on both sides of the join. The
    credit starts at zero, and the only debit precedes the next credit. No
    posting is dropped or reordered to make a balance fit.
    """
    if len(rows) != 2 or rows[0]["balance"] != rows[0]["amount"]:
        return False
    credit, debit = rows
    account, currency = credit["self_account"], credit["currency"]
    start, end = credit["trade_time"], debit["trade_time"]
    if start >= end or any(row.get("trade_time_utc") is not None for row in rows):
        return False
    span = balance_chain._span_rows(case_id, account, currency, start, end)
    if not span or len(span) != 4:
        return False
    ordered = db.q_raw("select * from effective_visible_flows_among(?,?) order by trade_time", [case_id, list(span)])
    if (len(ordered) != 4 or [r["id"] for r in ordered[1:3]] != [credit["id"], debit["id"]]
            or ledger_navigation.told_by_balances(case_id, account, ordered)):
        return False
    # A credit ending at zero came from a negative balance. Neither an
    # overdraft nor a default currency is evidence for a bookend.
    if (ordered[0]["balance"] != 0 or ordered[0]["payer_account"] != account
            or ordered[-1]["payee_account"] != account
            or any(row["trade_time_utc"] is not None or row["raw_self_account"] != credit["raw_self_account"]
                   or not row["payer_account"] or not row["payee_account"]
                   or row["payer_account"] == row["payee_account"] for row in ordered)):
        return False
    dated, minutes = ledger_navigation._dated(case_id, ordered), ledger_navigation._minutes(case_id, ordered)
    clocks = [ledger_navigation._clock_span(row, dated, minutes) for row in ordered]
    if any(left[1] >= right[0] for left, right in zip(clocks, clocks[1:])):
        return False
    if principal_ledger.source_currency_gaps(case_id, account, span, start=clocks[0][0], end=clocks[-1][1]):
        return False
    evidence = balance_chain.ledger_evidence(case_id, span)
    if any(evidence.get(str(key), {}).get("chain_break", True) for key in span):
        return False
    for pair in (ordered[:2], ordered[2:]):
        if balance_chain._closed({r["id"]: r for r in pair}, evidence) != pair:
            return False
    if not _declared_in_order(case_id, [row["id"] for row in ordered]):
        return False
    # All four must be present in each supporting table area. Never splice
    # partially overlapping extracts or two sub-accounts sharing an alias.
    books = {}
    for loc in trace_review._locators(case_id, span, include_ledger=True, every_source=True):
        if not loc["header_scope"] or not loc["ledger_evidence"] or loc["disposition"] not in {"imported", "duplicate"}:
            return False
        positions = books.setdefault((loc["source_id"], loc["member_path"], loc["header_scope"]), set())
        if loc["flow_id"] in positions:
            return False
        positions.add(loc["flow_id"])
    if not books or any(positions != span.keys() for positions in books.values()):
        return False
    # W5 checks both neighbours, the actual movements, and competing books,
    # including missing times and statements about balance semantics.
    return balance_chain.closed_by_time(case_id, [(account, currency, start, end)])[0]


# What the balances of the whole ledger answer themselves: the order of its records though no one file prints them
# all, and, asked of the waiting rows one by one, whether any could have moved money these do not show.
_BALANCES_ANSWER = {"source_clock_scope_unproved", "unresolved_source_records"}


def _rebuilt(case_id, rows, interval):
    """The interval as the account's whole ledger, rebuilt from its balances, proves it: these rows in the one
    order that chains, right after one another and after a record before them, or None.

    A source need not number its postings nor hold them all. Several files are read as writing one clock, so none may
    state a time zone nobody read. What a closed chain cannot show is money that left and came back: the waiting rows
    and the reversals that post nothing are asked for it here, the other ledgers in `_read` and
    `balance_chain.closed_by_time`, up to the record after the last of these."""
    from . import pending_clock
    account, currency = key = rows[0]["self_account"], rows[0]["currency"]
    if (set(interval["reasons"]) - _BALANCES_ANSWER or not interval["rows"] or not interval.get("clocks_read", True)
            or any(row["trade_time"] is None for row in rows)):
        return
    index = ledger_navigation._movements(case_id, key)
    kept = ledger_navigation._once("rebuilt", dict)
    timelines, reach = index[0], index[4]
    records, ids, written = timelines[key][1] if key in timelines else [], [row["id"] for row in rows], [row["trade_time"] for row in rows]
    clocks = {row["id"]: reach(row) for row in records}
    # Written times and instants agree only within one offset.
    if (not clocks.keys() >= set(ids)
            or len({row["trade_time_utc"] and row["trade_time"] - row["trade_time_utc"] for row in records}) != 1):
        return
    # The money may have left until the next record: what stands there counts too, one or several of one time.
    low, spent = clocks[ids[0]][0], max(clocks[row_id][1] for row_id in ids)
    following = min((clock for clock in clocks.values() if clock[0] > spent), default=None)
    if following is None:
        return
    high = following[1]
    # What the waiting rows write stands only while the originals they were read from do.
    if (ledger_navigation.undone_between(case_id, account, currency, low, high)
            or ledger_navigation.unposted_may_cancel(case_id, account, currency, low, high)
            or not ledger_navigation._once(("waiting originals", case_id), lambda: pending_clock.originals_stand(case_id))):
        return
    if not (near := ledger_navigation.closed_from(case_id, key, ids[0], min(written), max(written), index, kept)):
        return
    ledger = balance_chain.rebuilt_ledger(case_id, key, index, kept)
    # Nothing stands before a ledger's first record, whose own balance says what it found (`closed_from`).
    if ledger is None or any(row_id not in ledger.proofs or ledger.proofs[row_id].verdict != ledger_sequences.ONLY
                             for row_id in (ids if near == "before" else ids[1:])):
        return
    after, order = {ledger.proofs[row_id].prior: row_id for row_id in ids[1:]}, ids[:1]
    while order[-1] in after:
        order.append(after.pop(order[-1]))
    span = ledger.span(min(clocks[row_id][0] for row_id in ids), spent) if near == "before" else ledger.since(ids[0], spent)
    if len(order) != len(ids) or span.state != ledger_sequences.CLOSED:
        return
    prior = [ledger.proofs[ids[0]].prior] if near == "before" else []
    keys = {*prior, *ids, *span.keys, *(row_id for row_id, clock in clocks.items() if spent < clock[0] <= high)}
    beside = [row for row in records if row["id"] in keys]
    if len(beside) != len(keys) or ledger_navigation.told_by_balances(case_id, account, beside) or any(row["balance"] is None for row in beside):
        return
    # The account may owe before the row that comes before the receipt, and after the last payment. Never between them.
    held = {row["id"]: row["balance"] for row in beside}
    if min(held[ids[0]] - rows[0]["amount"], *(held[row_id] for row_id in (*prior, *order[:-1]))) < 0:
        return
    followers = [row_id for row_id in keys - {*prior, *ids} if ledger.proofs[row_id].prior == order[-1]]
    if (principal_ledger.source_currency_gaps(case_id, account, keys) or balance_chain.off_chain(case_id, keys)
            or not _declared_in_order(case_id, [*prior, *order, *followers])):
        return
    found = {row["id"]: row for row in interval["rows"]}
    order = [str(row_id) for row_id in order]
    if not found.keys() >= set(order):
        return
    return {**interval, "status": "ready", "reasons": [], "rows": [found[row_id] for row_id in order],
            "metadata": {row_id: {"balance_kind": "post_book", "posting_order": place, "order_scopes": ["balances"]}
                         for place, row_id in enumerate(order, 1)},
            "competition": interval.get("competition") or ledger_navigation.group_competition(case_id, account, rows)}


def _assess(case_id, rows, verdicts, peers=None, told=()):
    """Check all competing books, original positions, posting order and individual extrema.

    With ``peers`` (`_Window.peers`) a row whose other end is not proved is placed by its original row alone.
    It is a destination only where that original names no one; an open party leaves the shares read-only."""
    share_only = peers is not None
    # Never accept an inconsistent original.
    for row in rows:
        verdict = verdicts[row["id"]]
        if verdict["evidence_status"] != "supported" and not (
                share_only and verdict["evidence_status"] == "insufficient"
                and verdict["reason"] == "counterparty_role_unproven" and verdict.get("record")):
            return None, "并非每笔收支的交易对端都已通过原件核对"
    anchor, *outgoing = rows
    account = anchor["self_account"]
    interval = trace_group_evidence.prepare(case_id, account, rows, strict_source_clock=True)
    # Whole-case principal still reports incomplete coverage. Only this
    # bounded, original-backed route can exclude a distant journal gap.
    if interval["reasons"] == ["unresolved_source_records"] and _outside_window(case_id, account, rows):
        interval.update(status="ready", reasons=[],
                        competition=ledger_navigation.group_competition(case_id, account, rows))
    # A receipt into an account that owed money covers the debt first. Only what then stood above zero can go on, and
    # only where the row before the receipt prints that debt itself (checked with the closed rows below).
    owed = (Decimal(anchor["amount"]) - Decimal(anchor["balance"])
            if anchor["balance"] is not None and 0 < anchor["balance"] < anchor["amount"] else 0)
    if owed:
        covered = principal_ledger.units(owed)
        anchor = {**anchor, "amount": anchor["amount"] - owed}
        rows = [anchor, *outgoing]
        interval = {**interval, "rows": [{**row, "amount": row["amount"] - covered} if row["id"] == str(anchor["id"]) else row
                                         for row in interval["rows"]]}
    # The last payment may take the account below zero (`_to_overdraft`): what the account held went into it, the rest is credit.
    over = -Decimal(outgoing[-1]["balance"]) if outgoing[-1]["balance"] is not None and outgoing[-1]["balance"] < 0 else 0
    if over:
        last, credit = {**outgoing[-1], "amount": outgoing[-1]["amount"] - over, "balance": Decimal(0)}, principal_ledger.units(over)
        if last["amount"] <= 0:
            return None, "支出前账上已无余额"
        outgoing = [*outgoing[:-1], last]
        rows = [anchor, *outgoing]
        interval = {**interval, "rows": [{**row, "amount": row["amount"] - credit, "balance": last["balance"]}
                                         if row["id"] == str(last["id"]) else row for row in interval["rows"]]}
    # _originals verified each source-ledger sign independently of the
    # counterparty column. Without a named party use only those directions.
    directions = ({row["id"]: "out" if index else "in" for index, row in enumerate(rows)}
                  if share_only else None)
    ids = [str(row["id"]) for row in rows]

    def shares(interval):
        """The evidence of the group, and its rows in posting order when they alone fill a reconciled interval."""
        group = trace_group_evidence.evidence(account, [anchor], outgoing, interval, retain_scope=True,
                                              proved_directions=directions)
        order = group.get("_range_record_ids") or [None]
        return group, order if (group["conditional_group_share"] and group["checks"]["order"]
                                and order[0] == ids[0] and sorted(order) == sorted(ids)) else None

    group, order = shares(interval)
    reason = None
    if not order:
        missing = [label for key, label in (("ledger_roles", "收付方向"), ("currency_amount", "币种和金额"),
                                           ("order", "记账先后"), ("own_balance", "本方余额衔接"),
                                           ("interval_records", "区间内其他收支"))
                   if not group["checks"][key]]
        reason = "未核实" + ("、".join(missing) or "核算区间与全部候选原行的一一对应")
    # As for the ordinary proof, include the preceding balance. A chain
    # which starts anew at the credit may conceal a gap just before it.
    times = [row["trade_time"] for row in rows]
    if None in times:
        return None, "部分原行缺少记账时刻"
    if not reason:
        closed = balance_chain.closed_rows(case_id, account, anchor["currency"], min(times), max(times), after=False,
                                           opening=anchor["id"])
        if (not closed or [str(row["id"]) for row in closed[-len(ids):]] != order
                or ledger_navigation.told_by_balances(case_id, account, closed)) and (
                share_only or owed or over or not _closed_blocks(case_id, rows)):
            reason = "从入账前一笔到末笔候选出账的余额衔接或原行顺序未通过核对"
        elif owed and (len(closed) == len(ids) or closed[-len(ids) - 1]["balance"] != -owed):
            reason = "入账前的欠款没有印在原件上"
    if reason and owed:
        return None, reason
    if reason:
        # The source's own numbering does not carry it: ask the balances of the whole ledger.
        if not (rebuilt := _rebuilt(case_id, rows, interval)):
            return None, reason
        group, order = shares(rebuilt)
        if not order:
            return None, reason
    joint = group["conditional_group_share"]
    by_id = {str(row["id"]): row for row in rows}
    entries = [{"id": key, "direction": "out" if key != ids[0] else "in",
                "amount": principal_ledger.units(by_id[key]["amount"]), "post_balance": principal_ledger.units(by_id[key]["balance"])}
               for key in order]
    result = principal.allocate_ledger(principal_ledger.units(group["opening_balance"]), entries, {ids[0]}, ids[1:])
    if result["status"] != "ok":
        return None, "按账面余额未能核出每笔出账的可行份额"
    forced = not over and all(t["min"] == t["max"] == t["amount"] > 0 for t in result["targets"])
    # The whole credit in one larger debit: only a balance spent to zero, or below it, leaves a single share.
    cleared = not forced and len(outgoing) == 1 and all(
        t["min"] == t["max"] == entries[0]["amount"] for t in result["targets"])
    settled = forced or cleared
    unnamed = [row["id"] for index, row in enumerate(rows)
               if not row.get("payee_account" if index else "payer_account")
               or verdicts[row["id"]]["evidence_status"] != "supported"] if settled or share_only else []
    if settled and share_only != bool(unnamed):
        return None, "逐笔归属所需的交易对端身份与核对范围不符"
    open_peer = next((reason for key in unnamed if (reason := peers.get(key, UNVERIFIED))), None)
    if unnamed and not open_peer and _recorded_elsewhere(case_id, unnamed):
        open_peer = RIVAL
    ranges = [{"flow_id": t["id"], "lower": principal_ledger.money(t["min"]), "upper": principal_ledger.money(t["max"]),
               "source_row": verdicts[int(t["id"])]["record"][3]} for t in result["targets"]]
    certain = joint["min"] if principal_ledger.units(joint["min"]) else None
    grade = ledger_navigation.BALANCE_PROVEN if settled else ledger_navigation.BALANCE_PARTIAL if certain else "balance_range"
    sentence = (group["judgment"] if forced
                else f"原有 {group['opening_balance']} 加本笔 {principal_ledger.money(entries[0]['amount'])}，由这笔支出全部付出，余额归零{f'，其余 {principal_ledger.money(credit)} 为透支' if over else ''}。"
                if cleared
                else "入账前已有余额，按账面只能核算本笔对各项支出的份额。" if certain
                else "原有余额足够支付，本笔可能参与了支出，但没有可确定的最低份额。")
    if owed:
        debt, left = (principal_ledger.money(principal_ledger.units(value)) for value in (owed, anchor["amount"]))
        sentence = f"入账前账上欠 {debt}，本笔先抵欠款，余下 {left} 继续追踪。" + sentence
    if over and not cleared:
        sentence += f"最后一笔支出使账户透支 {principal_ledger.money(credit)}，透支部分不来自本笔。"
    if open_peer and not settled:
        sentence += _OPEN_PEER[open_peer]
    elif open_peer:
        grade = "balance_range"
        sentence = (sentence[:sentence.index("。") + 1] if owed else "") + "账面可算出本笔在各项支出中的金额，" + _OPEN_PEER[open_peer]
    elif unnamed:
        sentence += "".join(told[key][1] for key in unnamed if key in told)
        sentence += "" if all(key in told for key in unnamed) else "其余原件未写对方账号。" if any(
            key in told for key in unnamed) else "原件未写对方账号。"
    return {"result": "destination" if settled and not open_peer else "range", "row_ids": ids[1:],
            **({"unnamed": [str(key) for key in unnamed]} if unnamed else {}),
            **({"open_peer": open_peer} if open_peer else {}),
            **({"overdrawn": True} if over else {}),
            # The rows whose party an unread column wrote, with its number: what the case knows of it bears on the step.
            **({"told": written} if not open_peer and (written := {
                str(key): told[key][0][0] or "" for key in unnamed if key in told}) else {}),
            "proof": {"grade": grade, "score": ledger_navigation.GRADE_SCORES.get(grade, 0), "certain": certain,
                      "score_basis": "已核实程度", "sentence": sentence,
                      "basis": "balance_certain" if forced else "balance_cleared" if cleared else "balance_range",
                      "lower": joint["min"], "upper": joint["max"],
                      "total": principal_ledger.money(principal_ledger.units(sum(row["amount"] for row in outgoing) + over)) if over else group["observed_out"],
                      "currency": group["currency"], "allocations": ranges}}, None


def rule_result(case_id, window):
    """A unique destination needs its ends proved, or originals which name no one there. A bound alone draws no row."""
    with ledger_navigation.one_reading():
        result = _proof(case_id, window) or _proof(case_id, window, share_only=True)
        anchor, *paid = window.rows
        if result and result["result"] == "destination" and ledger_navigation.may_be_returned(case_id, anchor["self_account"], paid):
            return None
        if result and (note := ledger_navigation.return_note(case_id, anchor["self_account"], paid)):
            result["proof"]["sentence"] += note
        return result


def settled_range(receipt):
    """Whether a range is all there is to know: mixed money whose shares the ledger bounds, every end read from
    its original or left unwritten there. With an open party the bounds are shown, but who was paid stays a question."""
    return (receipt is not None and receipt["result"] == "range" and receipt["proof"]["basis"] == "balance_range"
            and not receipt.get("open_peer"))


def direct_result(case_id, canvas_id, anchor, decision):
    """Run the same original-backed proof before committing a user trace, even without models."""
    if decision["rule"] not in _PENDING or not decision["candidates"]:
        return
    # A bank row without a balance is spared the reading of the originals.
    if ledger_navigation.own_record(case_id, anchor["payee_account"], anchor)[0].get("balance") is None:
        return
    revision = analysis_snapshot.revision(case_id)
    window = _read(case_id, int(anchor["id"]), revision)
    if not window:
        return
    result = rule_result(case_id, window)
    if not result or result["result"] != "destination" and not settled_range(result):
        return
    # A range draws nothing, so what the user took off the canvas does not bear on it.
    if (result["result"] == "destination"
            and tracing._fold_mates(case_id, [row["id"] for row in window.rows]) & tracing._removed(case_id, canvas_id)):
        return
    return {**result, "policy": POLICY, "analysis_revision": revision, "actor": "rule",
            "pending_reason": decision["rule"], "source_sha256": window.digest}


def rivalled(case_id):
    """The rows which name no one, of the steps the user traced, that another ledger may name (`_recorded_elsewhere`).

    It reads every ledger: a change to one that no step stands on can decide a step otherwise, and is seen only
    by asking before and after it (``tracing.watch``)."""
    blank = _nameless(case_id)[0]
    return _recorded_elsewhere(case_id, blank) if blank else set()


def known_parties(case_id):
    """For the rows an unread column may name the party of (`_may_be_party`): what the case knows of holders and
    numbers, as one digest a row. Asked before and after a change, as `rivalled` is: a ledger of the party named, or
    another holder beside its number, decides the step again, wherever its records lie."""
    blank, told = _nameless(case_id)
    # Of an open step nothing says whom its originals name: any of them may, where the case keeps the file. A step a
    # package brought without its files has no cell to read, and could not be decided again.
    waiting = sorted(set(blank) - _settled_rows(case_id))
    rows = set(told) | {row["flow_id"] for row in db.q_raw("""select distinct f.flow_id from flow_sources f join import_sessions s
        on s.case_id=f.case_id and s.import_id=f.source_id and s.suffix is not null
        where f.case_id=? and f.flow_id in (select unnest(?::bigint[]))""", [case_id, waiting])}
    if not rows:
        return {}
    known = [sorted(str(sorted(link.items())) for link in counterparty_numbers._aliases(case_id)), sorted((account or "", sorted(name or "" for name in names)) for account, names in pair_books.holder_names(case_id).items()),
             *(sorted(map(str, (tuple(row.values()) for row in db.q_raw(sql, [case_id])))) for sql in (
                 "select card,accounts from card_account_conflicts where case_id=?",
                 "select raw from account_spelling_matches where case_id=?",
                 "select endpoint_card from resolved_endpoints where case_id=? and card_state='conflict'",
                 "select member,ledger from ledger_identities where case_id=?",
                 "select member from standing_ledger_identities where case_id=?"))]
    # A name a text writes counts by what the name columns hold (`_written_party`).
    known.append(sorted(_known_names(case_id)))
    known = sha256(card_queue._json(known).encode()).hexdigest()
    holders = {number: sorted(counterparty_numbers._holders(case_id, number)) for number in set(told.values()) - {""}}
    return {key: sha256(card_queue._json([known, holders.get(told.get(key, ""), [])]).encode()).hexdigest() for key in rows}


def _settled_rows(case_id):
    """The rows which name no one, of the steps that are settled."""
    return {int(key) for row in db.q_raw("""select json_extract_string(route_receipt_json,'$.unnamed') unnamed from trace_requests
        where case_id=? and route_receipt_json is not null""", [case_id]) for key in json.loads(row["unnamed"] or "[]")}


def _nameless(case_id):
    """The rows which name no one, of the steps the user traced, and of them those an unread column names, by number."""
    rows, told = set(), {}
    for row in db.q_raw("""select t.anchor_id,json_extract_string(t.route_receipt_json,'$.unnamed') unnamed,
                json_extract_string(t.route_receipt_json,'$.told') told,p.candidate_ids
            from trace_requests t left join trace_pending p on p.case_id=t.case_id and p.canvas_id=t.canvas_id
                 and p.anchor_id=t.anchor_id and p.direction=t.direction
            where t.case_id=? and t.direction='target' and t.origin='user'
              and (t.route_receipt_json is not null or p.reason in (select unnest(?::varchar[])))""", [case_id, sorted(_PENDING)]):
        rows.update(map(int, json.loads(row["unnamed"] or "[]")))
        told.update({int(key): number for key, number in json.loads(row["told"] or "{}").items()})
        if row["candidate_ids"]:
            rows.update((int(row["anchor_id"]), *map(int, json.loads(row["candidate_ids"]))))
    blank = [row["id"] for row in db.q_raw("""select id from effective_flows_among(?,?)
        where coalesce(payer_account,'')='' or coalesce(payee_account,'')=''""", [case_id, sorted(rows)])] if rows else []
    return blank, told


def conditional_range(case_id, anchor_id, reason):
    """The ledger can bound each share without determining a destination.

    This is a read-only calculation. It confers no authority to attach any
    outflow to the graph, and it does not need a model vote.
    """
    if reason not in _PENDING:
        return
    window = _read(case_id, anchor_id, analysis_snapshot.revision(case_id))
    if window:
        checked = _proof(case_id, window, share_only=True)
        if checked and checked["result"] == "range":
            return checked


def revalidate(case_id, anchor_id, revision, receipt):
    """An unrelated import can change the case revision without revisiting this ledger."""
    window = _read(case_id, anchor_id, revision)
    if window and receipt.get("judged"):
        window = with_judged(window, receipt["judged"])
    if window and window.digest == receipt["source_sha256"]:
        # The same reading which first decided it: a model's answer passed the check of the named ends only.
        checked = rule_result(case_id, window) if receipt.get("actor") == "rule" or receipt.get("judged") else _proof(case_id, window)
        if (checked and checked["result"] == receipt["result"] and checked["row_ids"] == receipt["row_ids"]
                and checked.get("open_peer") == receipt.get("open_peer")):
            return {**receipt, **checked, "analysis_revision": revision}


def _review_material(material, options):
    """The window as a model reads it. A cell is listed as `evidence_trace._listed` shows it: a number, a time
    or what else cannot carry words as written, any other text (a remark, a name) as one marker, and never
    one of the question's own options; the file's name the same way. The program's own proof reads the
    window's material, not this. Only share a physical header inside this one verified book and header scope."""
    from . import shown_text

    spelled = (*options, *options.values())

    def listed(row):
        return {**row, "列号、表头、原值": evidence_trace._listed(row["列号、表头、原值"], spelled)}

    material = {**material, "成员": shown_text.loose(material["成员"], spelled),
                "本笔入账": listed(material["本笔入账"]),
                "全部候选出账": [listed(row) for row in material["全部候选出账"]]}
    _, over_budget = card_queue._offer(card_queue._json(material), options)
    if not over_budget:
        return material
    rows = [material["本笔入账"], *material["全部候选出账"]]
    widest = max((row["列号、表头、原值"] for row in rows), key=len)
    headings = [[n, name] for n, name, _ in widest]
    packed = []
    for row in rows:
        cells = row["列号、表头、原值"]
        if any(n != i + 1 or headings[i] != [n, name] for i, (n, name, _) in enumerate(cells)):
            return material
        packed.append({"原行": row["原行"], "按列号顺序的原值": [value for _, _, value in cells]})
    return {**material, "列号、表头": headings, "本笔入账": packed[0], "全部候选出账": packed[1:]}


def schedule(app, case_id, canvas_id, anchor_id, card=None, *, check_only=False, expected=None):
    """Only tracing or opening a pending step starts a job. Polls are passive."""
    def active():
        with db._lock:
            try:
                if token:
                    trace_review._require(token, case_id, canvas_id, anchor_id=anchor_id)
                return (analysis_snapshot.revision(case_id) == revision
                        and _tickets(case_id, canvas_id, [anchor_id], revision).get(anchor_id) == ticket)
            except HTTPException:
                return False

    with db._lock:
        if card:
            step = next((item for item in card["review"]["trace_steps"] if item["direction"] == "target"), None)
            if not step:
                return
            if step.get("route_result"):
                if step.get("route_actor") == "rule":
                    return
                return {"domain": "trace", "position": registry.trace_position(canvas_id, anchor_id, "target"),
                        "state": "verified", "result": step["route_result"]}
            if step["status"] != "pending":
                return
        revision = analysis_snapshot.revision(case_id)
        ticket = _tickets(case_id, canvas_id, [anchor_id], revision).get(anchor_id)
        if not ticket or expected is not None and (not ticket["review_nonce"] or ticket["ticket"] != expected):
            return
        if receipt := tracing.route_receipt(case_id, canvas_id, anchor_id):
            return {"domain": "trace", "position": registry.trace_position(canvas_id, anchor_id, "target"),
                    "state": "verified", "result": receipt["result"]}
        token = card["review"]["token"] if card else None
        owner = trace_review._require(token, case_id, canvas_id, anchor_id=anchor_id) if token else object()
        window = _read(case_id, anchor_id, revision)
        if not window:
            return
        result = rule_result(case_id, window)
        if result and not result.get("open_peer"):
            return
        if result and not MODEL_PATH:
            # Its shares are proved, and no reading of a memo could prove who the party is: nothing is asked.
            position, reason = registry.trace_position(canvas_id, anchor_id, "target"), result["open_peer"]
            binding = sha256(f"{_REVIEW_VERSION}:{window.digest}:{ticket['tracked_at']}:{reason}".encode()).hexdigest()
            if not check_only and registry.terminal(case_id, "trace", position, binding) is None:
                registry.record(case_id, "trace", position, binding_sha256=binding, outcome="undecided", reason=reason,
                                counts={card_queue.NO_MODEL_PATH: 1})
            return {"domain": "trace", "position": position, "state": "unresolved"}
        if not result and window.material is None:
            return
        from . import pending_clock
        if pending_clock.over_budget(case_id):
            position = registry.trace_position(canvas_id, anchor_id, "target")
            if not check_only:
                binding = sha256(f"{_REVIEW_VERSION}:{window.digest}:{ticket['tracked_at']}:limit".encode()).hexdigest()
                registry.record(case_id, "trace", position, binding_sha256=binding,
                                reason="input_over_budget", outcome="over_budget")
            return {"domain": "trace", "position": position, "state": "unresolved"}
        if result:
            from . import trace_counterparty
            return trace_counterparty.schedule(app, case_id, canvas_id, anchor_id, revision, ticket, owner, active,
                                               check_only=check_only)
        material, digest = window.material, window.digest
        positions = [entry["原行"] for entry in material["全部候选出账"]]
        options = {f"R{index}": f"仅原第{number}行的出账全部来自本笔" for index, number in enumerate(positions, 1)}
        cited = "、".join(map(str, positions))
        if len(positions) > 1:
            options["ALL"] = f"原第{cited}行的全部出账均来自本笔"
        options["RANGE"] = f"原第{cited}行只能给出条件区间，不认定唯一去向"
    # The candidates' flow ids in the options' order (R1..Rk); a tool's record k is the option's Rk, 0 the receipt.
    candidates = [str(row["id"]) for row in window.rows[1:]]
    scope = {"case_id": case_id, "analysis_revision": revision, "anchor_id": str(anchor_id)}
    if len(candidates) == len(positions):
        scope["record_ids"] = candidates

    def reread():
        with db._lock:
            if not active():
                return
            current = _read(case_id, anchor_id, revision)
            if (current and current.material is not None and current.digest == digest
                    and not any(v["reason"] in {"original_unavailable", "original_unreadable"}
                                for v in current.verdicts.values())):
                result, failure = _assess(case_id, current.rows, current.verdicts)
                return result, current, failure

    def check(code, *, publish=False):
        # The queue holds the write transaction across this last reread,
        # publication and the attempt receipt. Tool and first reads never write.
        checked = reread()
        if not checked or checked[0] is None:
            return "insufficient"
        result, current, _ = checked
        expected = "RANGE" if result["result"] == "range" else "ALL" if len(current.rows) > 2 else "R1"
        if expected != code:
            return "refuted"
        if publish:
            receipt = {**result, "policy": POLICY, "analysis_revision": revision,
                       "pending_reason": ticket["reason"], "source_sha256": digest}
            if not tracing.publish_route(case_id, canvas_id, anchor_id, receipt, current.verdicts):
                return "insufficient"
        return "supported"

    def verify(code):
        # The domain's check as a claim: a destination (R1, ALL) or a conditional interval (RANGE).
        status = check(code)
        claim = "TRACE-INTERVAL" if code == "RANGE" else "TRACE-DESTINATION"
        return claims.Verified(status, claim=claim,
                               reason=None if status == "supported" else "proof_failed")

    tools = {**evidence_trace.TOOLS, "route_bounds": evidence_trace.route_bounds(reread)}
    # A fresh tracking operation cannot inherit an earlier operation's
    # terminal outcome after the user has removed and re-added the anchor.
    # Renew pending questions without invalidating already published route receipts.
    binding = sha256(f"{_REVIEW_VERSION}:{digest}:{ticket['tracked_at']}".encode()).hexdigest()
    return card_queue._schedule(
        app, "trace", registry.trace_position(canvas_id, anchor_id, "target"), None, revision, binding, POLICY,
        _review_material(material, options), _QUESTION, options, tools,
        {name: tool.target_schema for name, tool in tools.items()}, scope,
        verify, lambda code, _grant: check(code, publish=True) == "supported",
        check_only=check_only, review_owner=owner, validate=active,
        versions=(evidence_trace.VERSION, investigate.VERSION),
        model_path=MODEL_PATH, pending_reason=ticket["reason"])
