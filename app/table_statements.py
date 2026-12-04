"""Electronic statements read as sheets: SWIFT MT940, bank XBRL (bkrs) and OFD, UnionPay merchant files.

Each reader turns a statement into one sheet whose header row uses the
ordinary column names, so the ordinary table rules read the rows; nothing in
a file is run. A reading is chosen only when the whole layout is certain;
anything else keeps the reading its name implies, which then reads or
refuses it as before.

- MT940: one row per :61: line. C and RD are money in, D and RC money out
  (a reversal is read by its actual direction and is never folded into the
  transaction it reverses here). The decimal comma becomes a point; the
  booking date is the transaction date when present, the value date is kept
  beside it; the :61: line and its :86: text are kept as source columns.
- XBRL (bkrs taxonomy) and OFD (an XBRL attachment inside the OFD package):
  one row per InformationOfReconcileDetailsTuple. The period-end balance is
  not a row.
- UnionPay merchant files, by versioned templates: the headerless online
  payment file (``_out``, 8 comma fields) and the fixed-width general
  transaction detail (``ZM``). Amounts are whole cents: the column is named
  交易金额（分）, so the ordinary unit rule divides by 100 exactly. One row
  stays one record; fee and settlement amounts are kept as source columns.
"""
import contextvars
import io
import re
import zipfile
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from pathlib import PurePosixPath

from . import table_markup

# Reading labels, versioned like the workbook readings.
MT940, XBRL, OFD, UNIONPAY_OUT, UNIONPAY_ZM = "mt940-v1", "xbrl-v1", "ofd-v1", "unionpay-out-v1", "unionpay-zm-v2.2"
KINDS = frozenset((MT940, XBRL, OFD, UNIONPAY_OUT, UNIONPAY_ZM))
_BKRS = "http://xbrl.mof.gov.cn/taxonomy/"
_XBRL = "http://www.xbrl.org/2003/instance"


# Balance checks of the statements read in the current operation (see collecting()).
_BALANCES = contextvars.ContextVar("funds_trace_statement_balances", default=None)


@contextmanager
def collecting():
    """Collect the balance check of every statement read inside this block."""
    checks = []
    token = _BALANCES.set(checks)
    try:
        yield checks
    finally:
        _BALANCES.reset(token)


def tag_member(path):
    """Name the archive member the latest untagged checks belong to."""
    for check in _BALANCES.get() or ():
        check.setdefault("member_path", path)


def _record_balance(account, currency, opening, net, closing):
    """Opening plus the period's net against closing, in exact decimals, for one account and currency.

    Never a reason to refuse: the rows are counted either way, and the check is shown.
    """
    checks = _BALANCES.get()
    if checks is None:
        return
    check = {"account": account or "", "currency": currency or "", "net": _money(net)}
    if opening is None or closing is None:
        check.update(status="unchecked", note="缺少期初或期末余额，未核余额闭合")
    else:
        difference = opening + net - closing
        check.update(opening=_money(opening), closing=_money(closing), difference=_money(difference),
                     status="closed" if difference == 0 else "open")
        check["note"] = (f"余额闭合：期初 {check['opening']} + 本期净额 {check['net']} = 期末 {check['closing']}"
                         if difference == 0 else
                         f"余额不闭合：期初 {check['opening']} + 本期净额 {check['net']} ≠ 期末 {check['closing']}"
                         f"（差额 {check['difference']}）")
    checks.append(check)


def _money(value):
    return format(value.quantize(Decimal("0.01")) if value == value.quantize(Decimal("0.01")) else value, "f")


def _text(head):
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return head.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None


def _complete_lines(head, whole):
    text = _text(head if whole else head[:head.rfind(b"\n") + 1] if b"\n" in head else head)
    return None if text is None else [line for line in text.replace("\r\n", "\n").split("\n") if line.strip()]


# The UnionPay templates are derived from a synthetic sample and stay off until
# they are checked against the official specifications or real files; while
# off, such files are read by the ordinary rules or kept as attachments.
UNIONPAY_TEMPLATES_ENABLED = False


def _xml_text(head):
    """The leading characters of an XML document in UTF-8 or UTF-16 (by its byte order mark), or None."""
    for mark, encoding in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"), (b"\xef\xbb\xbf", "utf-8")):
        if head.startswith(mark):
            return head[len(mark):].decode(encoding, errors="ignore").lstrip()
    if head[:2] in (b"<\x00", b"\x00<"):
        return head.decode("utf-16-le" if head[0:1] == b"<" else "utf-16-be", errors="ignore").lstrip()
    text = head.decode("utf-8", errors="ignore").lstrip()
    return text if text.startswith("<") else None


def kind(head, suffix="", *, whole=False):
    """The statement reading of the leading 4 KiB, or None. whole: those bytes are the complete file.

    Only the head decides, for a member of an archive as for a single file;
    the reader then checks the whole layout.
    """
    whole = whole or len(head) <= 4096
    head = head[:4096]
    if head.startswith(b"PK\x03\x04"):
        return OFD if suffix == ".ofd" else None
    if (text := _xml_text(head)) is not None:
        return XBRL if _XBRL in text and _BKRS in text else None
    lines = _complete_lines(head, whole)
    if not lines:
        return None
    if _mt940_head(lines):
        return MT940
    if UNIONPAY_TEMPLATES_ENABLED:
        records = _without_summary(lines, _OUT_SUMMARY)
        if records and all(_OUT_LINE.fullmatch(line.strip()) for line in records):
            return UNIONPAY_OUT
        records = _without_summary(lines, _ZM_SUMMARY)
        if records and all(_zm_fields(line) is not None for line in records):
            return UNIONPAY_ZM
    return None


def _without_summary(lines, summary):
    """The record lines, a trailing summary line of the template set aside."""
    return lines[:-1] if lines and summary.match(lines[-1].strip()) else lines


def is_ofd(raw):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as package:
            return "OFD.xml" in package.namelist()
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError):
        return False


def read(raw, reading):
    reader = {MT940: read_mt940, XBRL: read_xbrl, OFD: read_ofd, UNIONPAY_OUT: read_unionpay_out,
              UNIONPAY_ZM: read_unionpay_zm}[reading]
    if len(raw) > table_markup.MAX_MARKUP_BYTES:
        raise table_markup._too_many_bytes("电子对账单")
    return reader(raw)


def _sheet(raw, name, header, rows, reading):
    if not rows:
        raise table_markup._error(f"{name}中没有交易明细，文件未接纳")
    return [table_markup._sheet(raw, 1, name, [header, *rows], reading)]


# --- SWIFT MT940 -----------------------------------------------------------

_TAG = re.compile(r":(\d{2}[A-Z]?):(.*)")
_LINE61 = re.compile(r"(\d{2})(\d{2})(\d{2})(\d{4})?(RC|RD|C|D)([A-Z])?(\d{1,15},\d{0,2})([NFS][A-Z0-9]{3})"
                     # A reference may hold a single slash (INV/2024); only "//" starts the bank reference.
                     r"((?:(?!//)[^\n]){0,16}?)(?://(.{1,16}))?(?:\n(.*))?", re.S)
_BIC_ACCOUNT = re.compile(r"([A-Z]{4}[A-Z]{2}[A-Z0-9]{2}(?:[A-Z0-9]{3})?)/(.+)")
_BALANCE = re.compile(r"([CD])(\d{6})([A-Z]{3})(\d{1,15},\d{0,2})")
_DIRECTION = {"C": "收", "RD": "收", "D": "付", "RC": "付"}


def _mt940_head(lines):
    tags = [match[1] for line in lines if (match := _TAG.match(line.strip()))]
    return "20" in tags and "25" in tags and any(tag in tags for tag in ("60F", "60M", "61"))


def _date(year, month, day):
    try:
        return date(year, month, day)
    except ValueError:
        raise table_markup._error("MT940日期无效，文件未接纳") from None


def read_mt940(raw):
    text = _text(raw)
    if text is None:
        raise table_markup._error("MT940编码无法识别，文件未接纳")
    fields, current = [], None
    for line in text.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith(("{", "-}")):
            continue
        if match := _TAG.match(stripped):
            current = [match[1], match[2]]
            fields.append(current)
        elif current is not None:
            current[1] += "\n" + stripped
    account, account_field, currency, rows = None, None, None, []
    opening, net, statement = None, Decimal(0), False
    block, notes, last = 0, [], None  # first row of the statement, its statement-level notes, previous tag
    header = ["交易时间", "起息日", "本方账号", "收付标志", "交易金额", "币种", "交易流水号", "摘要", "MT940原文",
              "MT940账户字段", "MT940账单级附注"]

    def end_block():
        nonlocal notes
        for row in rows[block:]:
            row[10] = " ".join(notes) or None
        notes = []

    def signed(balance):
        amount = Decimal(balance[4].replace(",", ".").rstrip(".") or "0")
        return -amount if balance[1] == "D" else amount

    def close(closing):
        nonlocal statement
        if statement:
            _record_balance(account, currency, opening, net, closing)
        statement = False

    for tag, value in fields:
        if tag == "20":
            close(None)
            end_block()
            block = len(rows)
        if tag == "25":
            # "BIC/account": the account is after the slash; the field is kept as it was.
            account_field = value.strip()
            bic = _BIC_ACCOUNT.fullmatch(account_field)
            account = bic[2].strip() if bic else account_field
        elif tag in ("60F", "60M"):
            balance = _BALANCE.fullmatch(value.strip())
            if not balance:
                raise table_markup._error("MT940期初余额格式无效，文件未接纳")
            currency = balance[3]
            opening, net, statement = signed(balance), Decimal(0), True
        elif tag in ("62F", "62M"):
            balance = _BALANCE.fullmatch(value.strip())
            if not balance or balance[3] != currency:
                raise table_markup._error("MT940期末余额格式无效，文件未接纳")
            close(signed(balance))
        elif tag == "61":
            line = _LINE61.fullmatch(value.strip())
            if not line or account is None or currency is None:
                raise table_markup._error("MT940交易行格式无效，文件未接纳")
            value_date = _date(2000 + int(line[1]), int(line[2]), int(line[3]))
            booked = value_date
            if line[4]:
                # The booking date has no year: the one nearest the value date.
                month, day = int(line[4][:2]), int(line[4][2:])
                booked = min((_date(value_date.year + shift, month, day) for shift in (-1, 0, 1)),
                             key=lambda candidate: abs((candidate - value_date).days))
            amount = line[7].replace(",", ".").rstrip(".")
            net += Decimal(amount) if _DIRECTION[line[5]] == "收" else -Decimal(amount)
            customer, bank = line[9].strip(), (line[10] or "").strip()
            reference = bank or ("" if customer == "NONREF" else customer)
            rows.append([booked.isoformat(), value_date.isoformat(), account, _DIRECTION[line[5]], amount, currency,
                         reference, None, ":61:" + value.strip(), account_field, None])
        elif tag == "86":
            text_86 = value.replace("\n", " ").strip()
            if last == "61" and rows:
                rows[-1][7] = text_86
            else:
                # After the closing balance, or with no transaction before it: the statement's own note.
                notes.append(text_86)
        last = tag
    close(None)
    end_block()
    return _sheet(raw, "MT940对账单", header, rows, MT940)


# --- XBRL (bkrs) and OFD ------------------------------------------------------

# Statement-level opening and closing balances (bkrs element names).
_XBRL_BALANCES = ("AccountBalanceAtTheBeginningOfReconciliationCycleAmount", "AccountBalanceAtTheEndOfReconciliationCycleAmount")
_XBRL_COLUMNS = {"DateOfBookkeeping": "交易时间", "IdentificationOfCreditOrDebit": "借贷标志",
                 "TransactionAmount": "交易金额", "AccountBalance": "余额", "AccountOfCounterparty": "对方账号",
                 "NameOfCounterparty": "对方户名", "BankOfCounterparty": "对方开户行"}


def read_xbrl(raw, reading=XBRL):
    statement, rows, state = {}, [], {"tuple": None, "field": None, "text": []}

    def local(name):
        return name.rsplit(" ", 1)[-1]

    def start(name, _attributes):
        if not name.startswith(_BKRS) and not name.startswith("http://xbrl.mof.gov.cn/"):
            return
        field = local(name)
        if field == "InformationOfReconcileDetailsTuple":
            state["tuple"] = {}
        else:
            state["field"], state["text"] = field, []

    def end(name):
        field = local(name)
        if field == "InformationOfReconcileDetailsTuple" and state["tuple"] is not None:
            rows.append(state["tuple"])
            state["tuple"] = None
        elif state["field"] == field:
            value = "".join(state["text"]).strip()
            (state["tuple"] if state["tuple"] is not None else statement)[field] = value
            state["field"] = None

    def data(text):
        if state["field"] is not None:
            state["text"].append(text)

    table_markup._parse_xml(raw, start, end, data)
    try:
        net = sum(((Decimal(row["TransactionAmount"]) * (-1 if row.get("IdentificationOfCreditOrDebit") == "借" else 1))
                   for row in rows), Decimal(0))
        opening, closing = (Decimal(statement[name]) if statement.get(name) else None for name in _XBRL_BALANCES)
    except (KeyError, ArithmeticError, ValueError):
        raise table_markup._error("电子对账单金额或余额格式无效，文件未接纳") from None
    _record_balance(statement.get("CustomerSettlementBankAccount"), statement.get("Currency"), opening, net, closing)
    extra = sorted({field for row in rows for field in row} - set(_XBRL_COLUMNS))
    known = [field for field in _XBRL_COLUMNS if any(field in row for row in rows)]
    header = ["本方账号", "币种", *(_XBRL_COLUMNS[field] for field in known), *extra]
    body = [[statement.get("CustomerSettlementBankAccount"), statement.get("Currency"),
             *(row.get(field) for field in known), *(row.get(field) for field in extra)] for row in rows]
    return _sheet(raw, "电子对账单", header, body, reading)


_OFD_ENTRIES = 64  # DocRoot, Attachments and FileLoc entries each


class _OfdParts:
    """Parts of one OFD package: each path read once, all parts within one byte budget."""

    def __init__(self, package):
        self.package, self.names, self.read, self.total = package, set(package.namelist()), {}, 0

    def __call__(self, path):
        path = str(PurePosixPath(path))
        if path.startswith(("/", "..")) or "/../" in path or path not in self.names:
            raise table_markup._error("OFD文件结构无效，文件未接纳")
        if path not in self.read:
            info = self.package.getinfo(path)
            if info.flag_bits & 1:
                raise table_markup._error("OFD文件已加密，需要密码；请解除密码后重新上传")
            if not 0 <= info.file_size <= table_markup.MAX_MARKUP_BYTES - self.total:
                raise table_markup._too_many_bytes("OFD文件各部件合计")
            with self.package.open(info) as stream:
                data = stream.read(table_markup.MAX_MARKUP_BYTES - self.total + 1)
            self.total += len(data)
            if self.total > table_markup.MAX_MARKUP_BYTES:
                raise table_markup._too_many_bytes("OFD文件各部件合计")
            self.read[path] = data
        return self.read[path]


def _xml_values(raw, wanted):
    """The text of each element of the wanted local names, at most _OFD_ENTRIES of each."""
    found, state = {}, {"field": None, "text": []}

    def start(name, _attributes):
        field = name.rsplit(" ", 1)[-1]
        if field in wanted:
            state["field"], state["text"] = field, []

    def end(name):
        if state["field"] == name.rsplit(" ", 1)[-1]:
            values = found.setdefault(state["field"], [])
            if len(values) >= _OFD_ENTRIES:
                raise table_markup._error("OFD文件条目数超出安全处理范围，文件未接纳")
            values.append("".join(state["text"]).strip())
            state["field"] = None

    def data(text):
        if state["field"] is not None:
            state["text"].append(text)

    table_markup._parse_xml(raw, start, end, data)
    return found


def read_ofd(raw):
    """The XBRL statement attached to an OFD document; the page drawing itself is not read."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as package:
            part = _OfdParts(package)
            for document in _xml_values(part("OFD.xml"), {"DocRoot"}).get("DocRoot", []):
                base = PurePosixPath(document).parent
                for listing in _xml_values(part(document), {"Attachments"}).get("Attachments", []):
                    listing_path = base / listing
                    for location in _xml_values(part(str(listing_path)), {"FileLoc"}).get("FileLoc", []):
                        attachment = part(str(listing_path.parent / location))
                        if kind(attachment[:4096], whole=len(attachment) <= 4096) == XBRL:
                            return read_xbrl(attachment, OFD)
    except zipfile.BadZipFile:
        raise table_markup._error("OFD文件结构无效，文件未接纳") from None
    raise table_markup._error("OFD文件中没有可读取的电子对账单数据，文件未接纳")


# --- UnionPay merchant files ------------------------------------------------
# Both templates are derived from the synthetic sample of the format review
# and are to be verified against the official specifications; they are off
# by default (UNIONPAY_TEMPLATES_ENABLED).

# Online payment file without a header: query number, transaction type code,
# institution, merchant, order, transmission time, time, signed amount in cents.
_OUT_LINE = re.compile(r"(\d{12,32}),(\d{2}),(\d{8,11}),(\w{15}),([^,]{1,40}),(\d{10}),(\d{8} \d{2}:\d{2}:\d{2}),([+-]\d{12})")
_OUT_TYPES = {"01": "消费", "04": "退货"}
# A trailing total line, set aside by both the detection and the reader.
_OUT_SUMMARY = re.compile(r"(?:合计|总计|TOTAL)\b", re.IGNORECASE)
_OUT_TIME_BASIS = "交易时间取第7字段（年月日 时分秒），时区口径待对照官方规范核实"

# General transaction detail, fixed width, one space between fields (the
# layout of the review's V2.2 sample): (name, start, width).
_ZM_WIDTH = 606
_ZM_FIELDS = (("记录类型", 0, 3), ("受理机构", 4, 11), ("发送机构", 16, 11), ("系统跟踪号", 28, 6),
              ("传输时间", 35, 10), ("主账号", 46, 19), ("交易金额", 66, 12), ("商户类别", 79, 4),
              ("查询流水号", 87, 21), ("订单号", 112, 32), ("原系统跟踪号", 148, 6), ("原传输时间", 155, 10),
              ("手续费", 166, 13), ("清算金额", 180, 13), ("交易类型代码", 215, 2), ("原查询流水号", 269, 21),
              ("商户号", 291, 15), ("终端号", 386, 8), ("原订单号", 474, 32))
_ZM_PATTERNS = {"记录类型": r"S\d{2}", "系统跟踪号": r"\d{6}", "传输时间": r"\d{10}", "交易金额": r"\d{12}",
                "查询流水号": r"\d{21}", "手续费": r"[CD]\d{12}", "清算金额": r"[CD]\d{12}", "交易类型代码": r"\d{2}",
                "商户号": r"\w{15}", "原查询流水号": r"(\d{21})?", "原系统跟踪号": r"\d{6}"}
# Only these record types carry an amount and a direction; any other stays pending.
_ZM_TYPES = {"S22": "消费", "S30": "退货"}
_ZM_SUMMARY = re.compile(r"(?:S99|Z\d{2}|合计|总计|TOTAL)\b", re.IGNORECASE)
_ZM_TIME_BASIS = "交易时间取查询流水号前8位日期与传输时间的时分秒；传输时间是否为格林尼治时间待核实"


def _zm_fields(line):
    line = line.rstrip("\r\n")
    # Trailing spaces may be trimmed; the fields read end with the merchant number.
    if len(line.rstrip()) < 306 or len(line) > _ZM_WIDTH or line[3] != " ":
        return None
    line = line.ljust(_ZM_WIDTH)
    fields = {name: line[start:start + width].strip() for name, start, width in _ZM_FIELDS}
    if any(not re.fullmatch(pattern, fields[name]) for name, pattern in _ZM_PATTERNS.items()):
        return None
    if fields["查询流水号"][4:8] != fields["传输时间"][:4]:
        return None  # The query number starts with the transaction date.
    return fields


def read_unionpay_out(raw):
    header = ["交易时间", "本方账号", "收付标志", "交易金额（分）", "交易流水号", "交易类型", "交易类型代码", "机构号",
              "商户订单号", "传输时间", "原始金额字段", "时间口径"]
    rows = []
    for line in _without_summary(_complete_lines(raw, True) or [], _OUT_SUMMARY):
        match = _OUT_LINE.fullmatch(line.strip())
        if not match:
            raise table_markup._error("银联商户交易文件行格式与已登记模板不符，文件未接纳")
        query, code, institution, merchant, order, transmitted, moment, amount = match.groups()
        when = f"{moment[:4]}-{moment[4:6]}-{moment[6:8]}{moment[8:]}"
        rows.append([when, merchant, "收" if amount[0] == "+" else "付", amount[1:], query, _OUT_TYPES.get(code),
                     code, institution, order.strip(), transmitted, amount, _OUT_TIME_BASIS])
    return _sheet(raw, "银联商户交易", header, rows, UNIONPAY_OUT)


def read_unionpay_zm(raw):
    header = ["交易时间", "本方账号", "交易对手账卡号", "收付标志", "交易金额（分）", "交易流水号", "交易类型", "记录类型",
              "交易类型代码", "系统跟踪号", "商户订单号", "原查询流水号", "原系统跟踪号", "原传输时间", "原订单号",
              "手续费字段", "清算金额字段", "终端号", "受理机构", "发送机构", "原始金额字段", "时间口径"]
    rows = []
    for line in _without_summary(_complete_lines(raw, True) or [], _ZM_SUMMARY):
        fields = _zm_fields(line)
        if fields is None:
            raise table_markup._error("银联交易明细行格式与已登记模板不符，文件未接纳")
        query, moment = fields["查询流水号"], fields["传输时间"]
        when = f"{query[:4]}-{query[4:6]}-{query[6:8]} {moment[4:6]}:{moment[6:8]}:{moment[8:10]}"
        registered = fields["记录类型"] in _ZM_TYPES
        # An unregistered record type keeps no amount or direction: its row stays pending.
        rows.append([when, fields["商户号"], fields["主账号"],
                     ("收" if fields["清算金额"][0] == "C" else "付") if registered else None,
                     fields["交易金额"] if registered else None, query, _ZM_TYPES.get(fields["记录类型"]),
                     fields["记录类型"], fields["交易类型代码"], fields["系统跟踪号"], fields["订单号"],
                     fields["原查询流水号"] or None, fields["原系统跟踪号"], fields["原传输时间"],
                     fields["原订单号"] or None, fields["手续费"], fields["清算金额"], fields["终端号"],
                     fields["受理机构"], fields["发送机构"], fields["交易金额"], _ZM_TIME_BASIS])
    return _sheet(raw, "银联交易明细", header, rows, UNIONPAY_ZM)
