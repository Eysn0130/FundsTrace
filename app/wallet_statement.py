"""Payment statements. A wallet, its funding instrument and a bank ledger are different things.

Keep the coordinates of the account, payment and merchant references. The personal
exports need not identify a user. A document-local key in that case names only
this statement, never a person, bank account, or another export with the same
nickname. The import journal retains the original cells.
"""
from dataclasses import dataclass, replace
import csv
from decimal import Decimal
from hashlib import sha256
import json
import re
import unicodedata

from . import native

WECHAT = "微信支付"
ALIPAY = "支付宝"
PAYMENT = "支付机构"
PERSONAL_WX = "wechat-statement"
PERSONAL_ALI = "alipay-statement"
ALI_WEB = "alipay-web-statement"
WX_LEDGER = "wechat-ledger"
WX_ID = "tenpay-id"
ALI_LEDGER = "alipay-ledger"
ALI_BOOK = "alipay-balance-ledger"
ALI_ORDERS = "alipay-orders"
ALI_UID = "支付宝·用户ID·"
ALI_LOGIN = "支付宝·账号·"
INSTITUTION = "payment-ledger"
VERSION = "wallet-statement-v1"


def binding(payment, member_sha, source_row, flow, ledger, contract):
    """Bind these roles to the same member, position and financial reading.

    Checks consistency, never the authenticity or availability of a file.
    The source ID and case-local flow ID must not enter a portable reading.
    """
    declaration = {key: value for key, value in payment.items() if key != "binding"}
    links = [VERSION, member_sha, source_row, flow, ledger, contract, declaration]
    return sha256(json.dumps(links, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def label(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).replace("帐号", "账号").replace("帐户", "账户")


@dataclass(frozen=True, slots=True)
class Layout:
    kind: str
    platform: str
    headers: tuple
    columns: tuple
    status: int | None = None
    instrument: int | None = None
    merchant: int | None = None
    bank_reference: int | None = None
    payer: int | None = None
    payee: int | None = None
    payment_order: int | None = None
    header_conflict: bool = False

    def candidates(self, found, headers):
        """Pin positions, preserving the common time, precision and unit readers."""
        columns = {}
        for field, pos in self.columns:
            item = next((v for v in found.get(field, ()) if v["index"] == pos), None)
            if not item:
                item = {"index": pos, "factor": Decimal(1), "unit": "元/默认基础单位",
                        "unit_currency": "", "basis": "exact_header_alias", "signed": False,
                        "source_name": headers[pos]}
            else:
                item = {**item, "source_name": headers[pos]}
            if self.kind == ALI_BOOK and field in ("income_amt", "expense_amt"):
                # 收入金额(+)（元） / 支出金额(-)（元）. The first parentheses
                # give the sign. They aren't a second, unknown unit.
                item.update(factor=Decimal(1), unit="元", signed=False, unit_currency="")
            if field.endswith("_account"):
                item.update(identity_kind="account")
            if field == "trade_time":
                item["wallet_layout"] = self
            columns.setdefault(field, []).append(item)
        return columns

    def original_account(self, side, candidates):
        """The column on the physical row. A display key with the
        institution prefix, or a book derived from a transfer's direction,
        is never text read from an account cell."""
        field = side + "_account"
        position = dict(self.columns).get(field)
        if position is None and self.kind == INSTITUTION and side == "counter":
            position = next((item["index"] for item in candidates.get(field, ())
                             if item.get("index") in {self.payer, self.payee}), None)
        if position is None:
            return []
        return [{"index": position, "source_name": self.headers[position], "identity_kind": "account"}]

    def supplemental_columns(self):
        """Recognized context columns retained separately from bank and
        payment amounts. They cannot be remapped to a financial role."""
        for key, pos in (("wallet_status", self.status), ("wallet_instrument", self.instrument),
                         ("wallet_bank_reference", self.bank_reference), ("wallet_merchant", self.merchant),
                         ("wallet_payment_order", self.payment_order),
                         ("wallet_payer", self.payer), ("wallet_payee", self.payee)):
            if pos is not None:
                yield key, pos
        for heading, role in (("交易创建时间", "wallet_created"), ("银行处理日期", "wallet_processing"),
                              ("清算流水号", "wallet_clearing"), ("涉案机构", "wallet_institution"),
                              ("资金状态", "wallet_funds_state"), ("成功退款(元)", "wallet_refunded"),
                              ("服务费(元)", "wallet_fee"), ("备注", "wallet_remark")):
            if self.headers.count(heading) == 1:
                yield role, self.headers.index(heading)

    @property
    def personal(self):
        return self.kind in (PERSONAL_WX, PERSONAL_ALI, ALI_WEB)


def _known(head):
    """Require the positions of a closed export, not a hit on the upload name."""
    names = set(head) - {""}
    def one(*options):
        places = [i for i, name in enumerate(head) if name in options]
        return places[0] if len(places) == 1 else None

    def schema(kind, platform, required, optional, *, status=(), instrument=(), merchant=(), bank=(),
               payment_order=(), both=False):
        positions = []
        for field, options in required.items():
            if (field == "amount" and kind == WX_ID and "交易金额" not in names
                    and {"交易金额(元)", "交易金额(分)"} <= names):
                positions.extend((field, one(title)) for title in ("交易金额(分)", "交易金额(元)"))
            else:
                positions.append((field, one(*options)))
        if any(i is None for _, i in positions):
            return None
        for field, options in optional.items():
            if not names.isdisjoint(options):
                index = one(*options)
                if index is None:
                    return None
                positions.append((field, index))
        if any(options and one(*options) is None for options in (status, instrument, merchant, bank, payment_order)):
            return None
        payer, payee = one("付款方的支付账号"), one("收款方的支付账号")
        if both and (payer is None or payee is None):
            return None
        return Layout(kind, platform, head, tuple(positions), one(*status), one(*instrument),
                      one(*merchant), one(*bank), payer, payee, one(*payment_order))

    if (names == {"交易号", "商家订单号", "交易创建时间", "付款时间", "最近修改时间", "交易来源地",
                  "类型", "交易对方", "商品名称", "金额(元)", "收/支", "交易状态", "服务费(元)",
                  "成功退款(元)", "备注", "资金状态"} and len([field for field in head if field]) == 16):
        return schema(ALI_WEB, ALIPAY, {"trade_time": ("付款时间",), "trade_no": ("交易号",),
            "counter_name": ("交易对方",), "amount": ("金额(元)",), "direction": ("收/支",),
            "channel": ("类型",), "summary": ("商品名称",)}, {},
            status=("交易状态",), merchant=("商家订单号",))
    if names == {"交易订单号/外部流水号", "账户", "对方账户", "交易发生日期", "银行处理日期", "收入金额(+)(元)",
                 "支出金额(-)(元)", "余额(元)", "业务类型", "交易发生地", "银行名称", "备注", "对应的协查数据"}:
        return schema(ALI_BOOK, ALIPAY, {"trade_no": ("交易订单号/外部流水号",), "self_account": ("账户",),
            "counter_account": ("对方账户",), "trade_time": ("交易发生日期",), "income_amt": ("收入金额(+)(元)",),
            "expense_amt": ("支出金额(-)(元)",), "balance": ("余额(元)",), "channel": ("业务类型",),
            "summary": ("备注",)}, {})
    if names - {"清算流水号"} == {"交易号", "商户订单号", "交易创建时间", "付款时间", "最近修改时间", "交易来源地",
                 "类型", "用户信息", "交易对方信息", "消费名称", "金额(元)", "收/支", "交易状态", "支付方式",
                 "备注", "对应的协查数据"} and head.count("清算流水号") <= 1:
        return schema(ALI_ORDERS, ALIPAY, {"trade_time": ("付款时间",), "trade_no": ("交易号",),
            "self_account": ("用户信息",), "counter_account": ("交易对方信息",), "amount": ("金额(元)",),
            "direction": ("收/支",), "channel": ("类型",), "summary": ("消费名称",)}, {},
            status=("交易状态",), instrument=("支付方式",), merchant=("商户订单号",))
    basic = {"trade_time": ("交易时间",), "direction": ("收/支",), "counter_name": ("交易对方",),
             "amount": ("金额", "金额(元)")}
    if {"支付方式", "当前状态", "交易单号", "商户单号", "商品"} <= names and names <= {
            "交易时间", "交易类型", "交易对方", "商品", "收/支", "金额(元)", "金额", "支付方式",
            "当前状态", "交易单号", "商户单号", "备注"}:
        return schema(PERSONAL_WX, WECHAT, {**basic, "trade_no": ("交易单号",),
                      "channel": ("交易类型",), "summary": ("商品",)}, {},
                      status=("当前状态",), instrument=("支付方式",), merchant=("商户单号",))
    if {"商品说明", "交易订单号", "商家订单号", "交易状态"} <= names and names <= {
            "交易时间", "交易分类", "交易对方", "对方账号", "商品说明", "收/支", "金额", "金额(元)",
            "收/付款方式", "收付款方式", "交易状态", "交易订单号", "商家订单号", "备注"}:
        return schema(PERSONAL_ALI, ALIPAY, {**basic, "trade_no": ("交易订单号",),
                      "channel": ("交易分类",), "summary": ("商品说明",)}, {"counter_account": ("对方账号",)},
                      status=("交易状态",), instrument=("收/付款方式", "收付款方式"), merchant=("商家订单号",))
    if {"交易微信号", "收/支/其他", "交易单号"} <= names and names <= {
            "交易户名", "交易微信号", "交易单号", "交易时间", "交易类型", "收/支/其他",
            "交易方式", "金额(元)", "交易对方", "商户单号", "备注"}:
        return schema(WX_LEDGER, WECHAT, {**basic, "direction": ("收/支/其他",), "amount": ("金额(元)",),
                      "self_account": ("交易微信号",), "trade_no": ("交易单号",), "channel": ("交易类型",)},
                      {"self_name": ("交易户名",), "summary": ("备注",)},
                      instrument=("交易方式",), merchant=("商户单号",))
    own = {"trade_time": ("交易时间",), "amount": ("交易金额", "交易金额(元)", "交易金额(分)")}
    if {"用户ID", "借贷类型", "交易单号", "对手方ID"} <= names and names <= {
            "用户ID", "姓名", "证件号码", "交易单号", "大单号", "用户侧账号名称", "借贷类型", "交易业务类型",
            "交易用途类型", "交易时间", *own["amount"], "账户余额", "账户余额(元)", "账户余额(分)",
            "用户银行卡号", "用户侧银行名称", "用户侧网银联单号", "网联/银联", "第三方账户名称", "对手方ID", "对手侧账户名称",
            "对手方银行卡号", "对手侧银行名称", "对手侧网银联单号", "网联/银联.1", "基金公司信息", "间联/非间联交易",
            "第三方账户名称.1", "对手方接收时间", "对手方接收金额(分)", "对手方接收金额", "备注", "备注1", "备注2", "币种"}:
        return schema(WX_ID, WECHAT, {**own, "direction": ("借贷类型",), "trade_no": ("交易单号",),
                      "self_account": ("用户ID",), "counter_account": ("对手方ID",)},
                      {"self_name": ("用户侧账号名称",), "counter_name": ("对手侧账户名称",),
                       "balance": ("账户余额", "账户余额(元)", "账户余额(分)"), "currency": ("币种",),
                       "channel": ("交易用途类型",), "summary": ("备注1",)},
                      instrument=("用户银行卡号",) if "用户银行卡号" in names else (),
                      bank=("用户侧网银联单号",) if "用户侧网银联单号" in names else ())
    if names == {"交易户名", "交易账户", "交易时间", "交易金额", "进出标志", "对手户名", "对手账户"}:
        # A generic heading alone is not proof of the issuer. Confirm its
        # platform with a literal label or a platform ID in the source below.
        return schema(ALI_LEDGER, ALIPAY, {**own, "self_name": ("交易户名",), "self_account": ("交易账户",),
                      "direction": ("进出标志",), "counter_name": ("对手户名",), "counter_account": ("对手账户",)}, {})
    if {"交易主体的出入账标识", "支付账号", "支付订单号", "交易流水号", "银行外部渠道交易流水号"} <= names and names <= {
            "序号", "涉案机构", "支付订单号", "交易类型", "支付类型", "交易主体的出入账标识", "交易时间", "币种",
            *own["amount"], "交易流水号", "交易余额", "收款方银行卡所属银行机构编码", "收款方银行卡所属银行名称",
            "收款方银行卡所属银行卡号", "收款方的支付账号", "消费pos机编号", "收款方的商户号", "收款方的商户名称",
            "付款方银行卡所属银行机构编码", "付款方银行卡所属银行名称", "付款方银行卡所属银行卡号",
            "付款方的支付账号", "交易设备类型", "交易支付设备ip", "mac地址", "交易地点经度", "交易地点纬度",
            "交易设备号", "银行外部渠道交易流水号", "支付账号", "查询账号", "备注", "商户号", "商户名称"}:
        return schema(INSTITUTION, PAYMENT, {**own, "self_account": ("支付账号",), "direction": ("交易主体的出入账标识",),
                      "trade_no": ("交易流水号",)}, {"summary": ("备注",), "channel": ("交易类型",),
                      "balance": ("交易余额",), "currency": ("币种",)},
                      bank=("银行外部渠道交易流水号",), payment_order=("支付订单号",), both=True)
    return None


def detect(headers):
    if not 7 <= len(headers) <= 48 or not any(item in {"交易时间", "交易创建时间", "交易发生日期"} for item in headers):
        return None
    if any(len(item) > 60 for item in headers):
        return None
    normalized = tuple(map(label, headers))
    layout = _known(normalized)
    repeated = {name for i, name in enumerate(normalized) if name and name in normalized[:i]}
    if not repeated:
        return layout
    # Two unconsumed Tenpay descriptions occur once per end in old sheets.
    # All positions used as evidence must be unique after normalization.
    if layout and layout.kind == WX_ID and repeated <= {"网联/银联", "第三方账户名称"}:
        return layout
    if layout is None:
        reduced = tuple("" if name in normalized[:i] else name for i, name in enumerate(normalized))
        layout = _known(reduced)
    # Recognize only to retain each line as unresolved. Never let the
    # ordinary reader silently choose the first column of such a template.
    return replace(layout, headers=normalized, header_conflict=True) if layout else None


def from_columns(columns):
    clocks = columns.get("trade_time")
    return clocks[0].get("wallet_layout") if clocks else None


def quoted_name_export(text, validate):
    """One exported CSV spelling embeds a *literal* quote pair in a bare merchant name.

    The physical third cell must be self-delimiting. Validate the rest of
    each line independently, then read the original text with the unchanged
    strict CSV reader. No correction to a time, number, direction or amount.
    """
    from .feedback_import import FeedbackImportError
    if "微信支付账单明细" not in text[:512]:
        return False
    header = None
    admitted = False
    for line in text.splitlines():
        try:
            validate(line, ",")
        except FeedbackImportError:
            if header is None:
                return False
            pieces = line.split(",", 3)
            if (len(pieces) != 4 or '"' in pieces[0] + pieces[1]
                    or not re.fullmatch(r'[^",\r\n]+"[^",\r\n]+"[^",\r\n]*', pieces[2])
                    or len(pieces[2]) > 512):
                return False
            validate(",".join([pieces[0], pieces[1], "", pieces[3]]), ",")
            if len(next(csv.reader([line], strict=True))) != len(header):
                return False
            admitted = True
        if header is None and "交易时间" in line:
            header = [value.strip() for value in next(csv.reader([line], strict=True))]
            layout = detect(header)
            if not layout or layout.kind != PERSONAL_WX or header[:3] != ["交易时间", "交易类型", "交易对方"]:
                return False
    return admitted


def _identifier(text):
    """Keep identifiers literal. A masked account, number shortened by Excel or nickname is never a key."""
    if type(text) is str and native.core is not None:
        # Non-ASCII text cannot match the closed literal identifier alphabet.
        return text if text.isascii() and native.core.wallet_identifier(text) else ""
    if (not text or len(text) > 150 or not text.strip("0-. ")
            or text.lower() in {"null", "none", "nan", "unknown", "不详", "未知", "无", "暂无", "匿名", "未提供"}):
        return ""
    if re.search(r"[*＊…·•●\s]|\.\.|[xX]{3,}|^[=+\-]|^\d+(?:\.\d+)?[Ee][+-]?\d+$", text):
        return ""
    return text if re.fullmatch(r"[a-zA-Z0-9_@.\-]+", text) and any(ch.isalnum() for ch in text) else ""


def owner(layout, preamble, digest, path, text):
    """Bind an explicitly labelled wallet, otherwise a single document. Never use the upload name."""
    marker = "微信号" if layout.kind == PERSONAL_WX else "支付宝账号"
    keys, cells = set(), []
    for index, row in enumerate(preamble, 1):
        for column, cell in enumerate(row, 1):
            value = text(cell)
            found = re.fullmatch(r"(?:微信支付)?(?:用户)?" + marker + r"\s*[:：]\s*\[?([^\[\]\s]+)\]?", value)
            if found:
                keys.add(_identifier(found[1]))
                cells.append((index, column))
    material = (digest + "\0" + path).encode()
    local = layout.platform + "·账单·" + sha256(material).hexdigest()[:32]
    if len(keys) == 1 and "" not in keys:
        number = next(iter(keys))
        prefix = (ALI_UID if re.fullmatch(r"2088[0-9]{12}", number) else ALI_LOGIN) if layout.platform == ALIPAY else "微信支付·微信号·"
        return prefix + number, cells
    return local, []


def _reference_state(way, status, required, layout=""):
    side = "in" if way in {"收入", "入", "收", "进", "贷", "入账", "转入", "收款"} else (
        "out" if way in {"支出", "出", "支", "付", "借", "出账", "转出", "付款"} else "")
    if required and status in {"交易关闭", "已关闭", "支付失败", "交易失败", "已取消", "付款失败", "已撤销"}:
        return "failed_transaction"
    if not side:
        return "invalid_direction"
    if not required:
        return side
    incoming = {"已收款", "已收钱", "收款成功", "已存入零钱", "已存入零钱通", "已存入余额"}
    outgoing = {"已转账", "对方已收钱", "对方已收款"}
    if layout == PERSONAL_WX:
        incoming.add("充值成功")
        outgoing.update(("支付成功", "提现成功"))
    if side == "out" and status in incoming or side == "in" and status in outgoing:
        return "conflicting_direction"
    if status in {"交易成功", "支付成功", "转账成功", "已转账", "已收款", "已存入零钱", "已收钱", "对方已收钱",
                  "已到账", "充值成功", "提现成功", "退款成功", "已退还", "已退回", "收款成功", "还款成功",
                  "已退款", "已全额退款", "已部分退款", "已存入零钱通", "已存入余额", "对方已收款"}:
        return side
    return "unknown_status"


def state(way, status, required, layout=""):
    if native.core:
        return native.core.wallet_state(way, status, required, layout)
    return _reference_state(way, status, required, layout)


# A name is a source-local description, never a bank-account key.
_BANK = re.compile(r"[\u3400-\u9fff]{1,24}银行(?:储蓄卡|借记卡)?(?:\([0-9]{4}\)|（[0-9]{4}）)?")


def _reference_move(layout, cells, bank):
    way, kind, product, method, peer, status = cells
    if (layout == PERSONAL_WX and way == "/" and status == "支付成功"
            and peer in {"", "/"} and product in {"", "/"}):
        if kind == "转入零钱通-来自零钱" and method == "零钱":
            return "out", "零钱", "零钱通"
        if kind == "零钱通转出-到零钱" and method == "零钱通":
            return "in", "零钱通", "零钱"
        if bank and kind == "转入零钱通-来自" + method:
            return "in", "银行卡", "零钱通"
        if bank and method == "零钱通" and kind.startswith("零钱通转出-到"):
            return "out", "零钱通", "银行卡"
    if layout == PERSONAL_ALI and way == "不计收支" and status == "交易成功":
        balance = {"余额", "账户余额", "支付宝余额"}
        if kind in {"投资理财", "其他"}:
            if peer == "余额宝" and product in {"转入", "余额宝-单次转入", "余额宝-自动转入"} and method in balance:
                return "out", "余额", "余额宝"
            if (peer in balance and method == "余额宝"
                    and product in {"余额宝-转出到余额", "余额宝-转出至余额", "余额宝-转出到支付宝余额"}):
                return "in", "余额宝", "余额"
        if kind == "账户存取" and product in {"提现-实时提现", "提现-普通提现"} and method in balance and bank:
            return "out", "余额", "银行卡"


def _movement(layout, cells):
    _, kind, _, _, peer, _ = cells
    name = peer
    if layout == PERSONAL_WX:
        name = (kind.removeprefix("转入零钱通-来自") if kind.startswith("转入零钱通-来自")
                else kind.removeprefix("零钱通转出-到"))
    bank = bool(_BANK.fullmatch(name))
    decision = native.core.wallet_move(layout, cells, bank) if native.core else _reference_move(layout, cells, bank)
    return decision, name if bank else ""


def _literal(row, index, text):
    if index is None or index >= len(row):
        return ""
    value = row[index]
    if getattr(value, "formula", False) or getattr(value, "invalid_type", False):
        return ""
    return text(value)


def _number_cell(value, text):
    """Do not promote an approximate Excel number to a wallet ID, order
    or bank reference. A literal text cell may of course hold many digits."""
    raw = getattr(value, "value", value)
    if getattr(value, "invalid_type", False) or getattr(value, "formula", False):
        return ""
    if isinstance(raw, str):
        return text(value)
    if type(raw) in (int, float) and 0 <= raw < 10**15 and int(raw) == raw:
        style = getattr(value, "number_format", "General")
        if style in ("General", "@", "0"):
            return str(int(raw))
        if re.fullmatch(r"0{1,128}", style):
            return str(int(raw)).zfill(len(style))
    return ""


def _alipay_party(value):
    if native.core is None:
        return _reference_party(value)
    try:
        identity = native.core.alipay_holder(value)
    except (native.core.Declined, UnicodeEncodeError):
        return _reference_party(value)
    if identity is not None:
        account, title = identity
        return ALI_UID + account, title.strip()
    return "", "" if value.casefold() in {"null", "none", "nan", "/", "-"} else value


def _reference_party(value):
    """The holder in a closed institutional export. No UID extraction from remarks or mixed numbers."""
    if match := re.match(r"^(2088[0-9]{12})(?=$|[(（])", value):
        # The issuing UID is outside the brackets. A legal name can
        # itself contain balanced parentheses. A second UID in the
        # description, unmatched brackets or trailing text is ambiguous.
        suffix = value[16:]
        groups, expected, start = [], [], None
        closes = {"(": ")", "（": "）"}
        if not re.search(r"2088[0-9]{12}", suffix):
            for pos, ch in enumerate(suffix):
                if ch in closes:
                    if not expected:
                        start = pos + 1
                    expected.append(closes[ch])
                elif ch in ")）":
                    if not expected or expected.pop() != ch:
                        break
                    if not expected:
                        groups.append(suffix[start:pos])
                elif not expected:
                    break
            else:
                if not expected and len(groups) <= 2:
                    return ALI_UID + match[1], groups[0].strip() if groups else ""
    if not value or value.casefold() in {"null", "none", "nan", "/", "-"}:
        return "", ""
    return "", value


def _alipay_prefix(number):
    return ALI_UID if re.fullmatch(r"2088[0-9]{12}", number) else ALI_LOGIN


def _issuer(value):
    """A whole institutional declaration, not a name mentioned in arbitrary text."""
    name = label(value)
    if name in {WECHAT, "财付通", "财付通支付科技有限公司"}:
        return WECHAT
    if name in {ALIPAY, "支付宝(中国)网络技术有限公司", "支付宝支付科技有限公司"}:
        return ALIPAY
    return PAYMENT


def _alipay_book(row, columns, notes):
    """The positive income and negative expense headings form a single movement.
    The processing timestamp stays separate from the stated transaction date."""
    from .table_import import _money
    income, expense = None, None
    for field in ("income_amt", "expense_amt"):
        item = columns[field][0]
        if item["index"] >= len(row):
            return "missing_amount"
        value = row[item["index"]]
        if getattr(value, "formula", False) or getattr(value, "invalid_type", False):
            return "invalid_cell_type"
        amount, error = _money(value, item)
        if error:
            return error
        if field == "income_amt":
            income = amount
        else:
            expense = amount
    if income not in (None, 0) and expense not in (None, 0):
        return "conflicting_income_expense"
    if (income is not None and income < 0) or (expense is not None and expense > 0):
        return "conflicting_direction"
    if not (income or expense):
        if income is None and expense is None:
            return "missing_amount"
        # A zero line states a balance, not a payment. Preserve its literal
        # time and balance for checking the next posting on the same book.
        from .table_import import _time
        day = row[columns["trade_time"][0]["index"]]
        item = columns["balance"][0]
        stated = row[item["index"]]
        if not any(getattr(v, "invalid_type", False) or getattr(v, "formula", False) for v in (day, stated)):
            amount, error = _money(stated, item)
            stamp = _time(day)
            if not error and amount is not None and stamp is not None:
                notes["zero_balance"] = format(amount, ".2f")
                notes["zero_date"] = stamp.date().isoformat()
        return "zero_amount"
    notes["signed_amount"] = format(income or expense, ".2f")
    return "in" if income else "out"


def prepare(layout, row, columns, bound, text):
    """Provide typed arguments to the ordinary financial parser without modifying source cells."""
    if layout.header_conflict:
        return columns, {"kind": layout.kind, "reading": VERSION, "platform": layout.platform,
                         "header_conflict": True}, "conflicting_field"
    at = dict(layout.columns)
    identifiers = {at.get(field) for field in ("self_account", "counter_account", "trade_no")}
    identifiers.update((layout.merchant, layout.instrument, layout.bank_reference, layout.payer, layout.payee,
                        layout.payment_order))

    def cell(i):
        if i is not None and i in identifiers and i < len(row):
            return _number_cell(row[i], text)
        return _literal(row, i, text)

    way, status = cell(at.get("direction")), cell(layout.status)
    kind = cell(at.get("channel"))
    result = state(way, status, layout.status is not None, layout.kind)
    internal = move = None
    bank = ""
    if layout.personal and way in {"/", "不计收支"}:
        # Never overwrite a named account. A formula or an invalid identifier
        # is not evidence of an empty cell either.
        blank = all(index is None or index >= len(row) or not getattr(row[index], "formula", False)
                    and not getattr(row[index], "invalid_type", False)
                    for index in (at.get("counter_account"), at.get("counter_name"), at.get("summary")))
        if blank and cell(at.get("counter_account")) in ("", "/") and (
                at.get("counter_account") is None or at["counter_account"] >= len(row)
                or text(row[at["counter_account"]]) in ("", "/")):
            move, bank = _movement(layout.kind, (way, kind, cell(at["summary"]), cell(layout.instrument),
                                                  cell(at["counter_name"]), status))
            if move:
                result = internal = move[0]
    if layout.kind == PERSONAL_WX:
        # A partial refund is an annotation on the original debit. On its
        # own credit line the amount is exactly the return. Never fabricate
        # the other leg from the text of either posting.
        refund = re.fullmatch(r"已退款(?:[(（][￥¥]([0-9]+(?:[.][0-9]{1,2})?)[)）]|[￥¥]([0-9]+(?:[.][0-9]{1,2})?))", status)
        if refund:
            from .table_import import _money
            amount, error = _money(row[at["amount"]], columns["amount"][0]) if at["amount"] < len(row) else (None, True)
            returned = Decimal(refund[1] or refund[2])
            if not error and amount is not None and returned > 0:
                if way == "支出" and "退款" not in kind and returned <= amount:
                    result = "out"
                elif way == "收入" and "退款" in kind and returned == amount:
                    result = "in"
        if way == "/" and not move:
            internal = {("零钱提现", "提现已到账"): "out", ("零钱充值", "充值完成"): "in"}.get((kind, status))
            if internal:
                result = internal
    notes = {"kind": layout.kind, "reading": VERSION, "platform": layout.platform,
             "status": status, "reported_direction": way}
    if layout.headers.count("备注") == 1:
        memo = layout.headers.index("备注")
        if cell(memo) not in ("", "/"):
            notes.update(remark=cell(memo)[:256], remark_column=memo + 1)
    if layout.kind in (ALI_BOOK, ALI_ORDERS):
        notes["order"] = cell(at["trade_no"])[:128]
        own, owner_name = _alipay_party(cell(at["self_account"]))
        notes["uid"] = own
    if layout.kind == ALI_WEB:
        # The historical personal web export distinguishes creation,
        # execution, state, fees and refund totals. An amount for a period
        # says nothing about the dates of its individual refund postings.
        from .table_import import _money
        funds = cell(layout.headers.index("资金状态"))
        notes.update(created=cell(layout.headers.index("交易创建时间"))[:64], paid=cell(at["trade_time"])[:64],
                     funds_state=funds[:64])
        if status in {"交易成功结束", "交易成功可以退款", "付款成功"}:
            result = state(way, "交易成功", True)
        if result in {"in", "out"}:
            expected = "已支出" if result == "out" else "已收入"
            if funds != expected or status == "退款成功" and result == "out":
                result = "conflicting_direction" if funds in {"已支出", "已收入"} else "unknown_status"
            elif not notes["paid"]:
                result = "missing_time"
            else:
                for label, field in (("服务费(元)", "fee"), ("成功退款(元)", "refunded")):
                    pos = layout.headers.index(label)
                    if (pos >= len(row) or getattr(row[pos], "invalid_type", False)
                            or getattr(row[pos], "formula", False)):
                        result = "invalid_cell_type"
                        break
                    value, error = _money(row[pos], columns["amount"][0])
                    if error or value is None and text(row[pos]):
                        result = "invalid_amount"
                        break
                    if value is not None:
                        notes[field] = format(value, ".2f")
                    if value:
                        result = "wallet_components_pending"
    elif layout.kind == ALI_BOOK:
        result = _alipay_book(row, columns, notes)
        notes["transaction_date"] = cell(at["trade_time"])[:64]
        notes["processing_time"] = cell(layout.headers.index("银行处理日期"))[:64]
        notes["reported_direction"] = "收入金额(+)" if result == "in" else "支出金额(-)" if result == "out" else ""
    elif layout.kind == ALI_ORDERS:
        notes["created"] = cell(layout.headers.index("交易创建时间"))[:64]
        notes["paid"] = cell(at["trade_time"])[:64]
        if "清算流水号" in layout.headers:
            notes["clearing_reference"] = cell(layout.headers.index("清算流水号"))[:128]
        if status in {"还款失败", "交易中途关闭(未完成)", "交易中途关闭（未完成）", "关闭", "付款关闭", "转账失败"}:
            result = "failed_transaction"
        elif status in {"已经成功", "交易成功结束", "交易成功可以退款", "处理成功", "代付成功", "完成",
                        "多阶段支付成功", "付款成功", "解冻转支付成功"}:
            result = state(way, "交易成功", True)
        if result in ("in", "out") and not cell(at["trade_time"]):
            result = "missing_time"
    if layout.kind == PERSONAL_WX and kind in ("零钱充值", "零钱提现") and result in ("in", "out"):
        if result != {"零钱充值": "in", "零钱提现": "out"}[kind]:
            result = "conflicting_direction"
        else:
            internal = result
    if internal:
        notes["internal_transfer"] = internal
        if move:
            notes.update(transfer_from=move[1], transfer_to=move[2])
        else:
            labelled = any(_BANK.fullmatch(value) or re.fullmatch(r"[0-9]{12,24}", value)
                           for value in (cell(layout.instrument), cell(at.get("counter_name"))))
            other = "银行卡" if labelled else "另一账户待核"
            left, right = (other, "零钱") if internal == "in" else ("零钱", other)
            notes.update(transfer_from=left, transfer_to=right)
    for field, index in (("instrument", layout.instrument), ("merchant_reference", layout.merchant),
                         ("payment_order", layout.payment_order),
                         ("bank_reference", layout.bank_reference)):
        if index is not None:
            notes[field + "_column"] = index + 1
            notes[field] = cell(index)[:256]
    if result not in ("in", "out"):
        return columns, notes, result
    translated = dict(columns)

    def stated(field, value, pos=None):
        candidate = (columns[field][0] if field in columns else
                     {"factor": Decimal(1), "unit": "元/默认基础单位", "signed": False,
                      "unit_currency": "", "basis": "explicit_identity_role", "identity_kind": "account",
                      "index": pos, "source_name": layout.headers[pos] if pos is not None else "本份支付账单"})
        translated[field] = [{**candidate, "source_component": value}]

    if "trade_no" in at:
        ref = at["trade_no"]
        if ref < len(row) and text(row[ref]) and not cell(ref):
            raw = getattr(row[ref], "value", row[ref])
            if (layout.kind != WX_ID or type(raw) not in (int, float) or not 10**15 <= raw < 10**128
                    or int(raw) != raw or getattr(row[ref], "formula", False)
                    or getattr(row[ref], "invalid_type", False)):
                return columns, notes, "unsafe_account_number"
            # Institutional Tenpay sheets often store the 28–45 digit
            # serial in an Excel *number*. The balance and direction
            # remain facts. Do not turn rounded digits into an identity.
            stated("trade_no", "")
            notes.update(order_precision="lost", order_column=ref + 1)
        if cell(ref):
            stated("trade_no", cell(ref))
    if layout.kind == ALI_BOOK:
        if result == "out":
            stated("expense_amt", notes["signed_amount"].removeprefix("-"))
    else:
        stated("direction", "收" if result == "in" else "支")
    if layout.kind in (ALI_ORDERS, ALI_BOOK):
        counter, name = _alipay_party(cell(at["counter_account"]))
        if not own:
            return columns, notes, "missing_identity"
        stated("self_account", own)
        stated("self_name", owner_name, at["self_account"])
        stated("counter_account", counter)
        stated("counter_name", name, at["counter_account"])
        if layout.status is not None:
            stated("status", "交易成功", layout.status)
        return translated, notes, None
    prefix = {WX_ID: "微信支付·用户ID·", WX_LEDGER: "微信支付·微信号·",
              PERSONAL_ALI: ALI_LOGIN, ALI_LEDGER: ALI_LOGIN}.get(layout.kind)
    if layout.personal:
        key, positions = bound
        notes["owner_basis"] = "header" if positions else "statement"
        if positions:
            notes["owner_cells"] = positions
        if move and bank and layout.kind == PERSONAL_WX:
            # Only the fund balance is named here. The masked card remains
            # a terminal label under this ledger, never a shared bank node.
            key += "·零钱通"
            stated("counter_name", bank, at["channel"])
        elif internal and not move and cell(at.get("counter_name")) in ("", "/"):
            if _BANK.fullmatch(cell(layout.instrument)):
                stated("counter_name", cell(layout.instrument), layout.instrument)
        stated("self_account", key)
    else:
        own = _identifier(cell(at["self_account"]))
        if not own:
            return columns, notes, "missing_identity"
        if layout.kind == INSTITUTION:
            company = cell(layout.headers.index("涉案机构")) if "涉案机构" in layout.headers else ""
            platform = notes["platform"] = _issuer(company)
            if platform == WECHAT:
                prefix = "微信支付·用户ID·"
            elif platform == ALIPAY:
                prefix = _alipay_prefix(own)
            else:
                prefix = bound[0] + "·"
            ours, theirs = (layout.payer, layout.payee) if result == "out" else (layout.payee, layout.payer)
            if (reported := _identifier(cell(ours))) and reported != own:
                return columns, notes, "conflicting_direction"
            other = _identifier(cell(theirs))
            if other:
                peer_prefix = _alipay_prefix(other) if platform == ALIPAY else prefix
                stated("counter_account", peer_prefix + other, theirs)
            if result == "out" and "收款方的商户名称" in layout.headers:
                index = layout.headers.index("收款方的商户名称")
                stated("counter_name", cell(index), index)
            card = ("付款方" if result == "out" else "收款方") + "银行卡所属银行卡号"
            if card in layout.headers and layout.headers.index(card) < len(row):
                index = layout.headers.index(card)
                notes.update(instrument=_number_cell(row[index], text)[:256], instrument_column=index + 1)
        elif layout.kind == ALI_LEDGER and re.fullmatch(r"2088[0-9]{12}", own):
            prefix = ALI_UID
        elif layout.kind == ALI_LEDGER:
            # The seven generic headings identify no payment institution.
            prefix = ""
            notes["platform"] = "交易账户"
        stated("self_account", prefix + own)
    if "counter_account" in at:
        raw_other = cell(at["counter_account"])
        other = _identifier(raw_other)
        if layout.kind == WX_ID and not other:
            # Some counterparty cells repeat the title and place a number
            # in parentheses. Require agreement with the separate name
            # column and do not promote it to a personal wallet UID.
            found = re.fullmatch(r"(.+)\(([0-9]{10})\)", raw_other)
            if (found and found[1] == cell(at.get("counter_name")) and _identifier(found[2])):
                prefix, other = "微信支付·对手方ID·", found[2]
                notes["counter_basis"] = "named_identifier"
        if layout.platform == ALIPAY and prefix:
            prefix = _alipay_prefix(other)
        stated("counter_account", prefix + other if other else "")
    if move and not bank:
        # Named sub-balances are distinct books of the verified owner, or
        # of this one statement if the owner is not established.
        sub = move[2] if result == "out" else move[1]
        position = at["channel"] if layout.platform == WECHAT else at["summary"]
        stated("counter_account", key + "·" + sub, position)
        stated("counter_name", sub, position)
    if layout.status is not None:
        stated("status", "交易成功", layout.status)
    return translated, notes, None
