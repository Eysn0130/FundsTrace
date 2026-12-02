"""Source-only proof for a single account-report region in an ordinary CSV."""
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import json
import re

from app import table_source_roles as roles


PROFILE = "funds-trace-table-v176"
PREVIOUS_LISTING_PROFILE = "funds-trace-table-numbered-account-report-v1"
LISTING_PROFILE = "funds-trace-table-numbered-account-report-v2"
LISTING_RECEIPT_PROFILES = frozenset({PREVIOUS_LISTING_PROFILE, LISTING_PROFILE})
PROFILES = frozenset({PROFILE, LISTING_PROFILE})
ACCOUNT = "source_account_number"
OPENING_DATE = "source_opening_date"
STATUS = "source_account_status"
BALANCE = "source_account_balance"
CLOSING_DATE = "source_closing_date"
INSTITUTION = "source_opening_institution"

# These are declared physical fields in account reports. Names, contact details
# and branch labels are scalar material; they supply no account or identity key.
_FIELDS = {
    **roles._ACCOUNT_MATERIAL_FIELDS,
    ACCOUNT: (*roles._ACCOUNT_MATERIAL_FIELDS[ACCOUNT], "公司账号", "account number", "bank account number"),
    "source_card_number": (*roles._ACCOUNT_MATERIAL_FIELDS["source_card_number"], "账号对应卡号"),
    "source_account_or_card": ("账号或卡号", "账号/卡号", "账卡号", "账户或卡号"),
    "source_account_name": (*roles._ACCOUNT_MATERIAL_FIELDS["source_account_name"], "账户中文名称"),
    "source_customer_name": (*roles._ACCOUNT_MATERIAL_FIELDS["source_customer_name"], "姓名", "名称"),
    "source_query_account": (*roles._ACCOUNT_MATERIAL_FIELDS["source_query_account"], "查询账户"),
    BALANCE: (*roles._ACCOUNT_MATERIAL_FIELDS[BALANCE], "当前余额"),
    INSTITUTION: (*(h for h in roles._ACCOUNT_MATERIAL_FIELDS[INSTITUTION] if h != "开户网点名称"),
                  "开户行名称", "开户银行名称", "开户机构", "账号开户银行"),
    "source_opening_branch": ("开户网点", "开户网点名称"),
}
_EXTRA = {
    "identifier": ("序", "序号", "身份证明文件号码", "证件号码", "开户人证件号码", "身份证号", "证照号码",
                   "法人代表身份证号", "财务负责人身份证号", "开户行号", "开户网点代码", "开户机构代码",
                   "银行机构代码", "子账户序号", "册号", "笔号", "开户柜员号", "销户机构号", "可售产品编号"),
    "date": ("最后交易时间", "最后交易日期", "上次交易日", "反馈录入时间", "余额日期"),
    "decimal": ("可冻结金额", "销户前余额"),
    "scalar": ("身份证明文件种类", "证件类型", "证照类型", "预留地址", "预留电话", "法人代表", "财务负责人",
               "账户英文名称", "客户类型", "客户属性", "存款类型", "账户性质", "开户联系方式",
               "冻结标志", "止付标志", "时段存款证明标志", "存单质押标志", "销户机构", "销户机构名称",
               "账号类型", "卡片状态", "现住址_行政区划", "单位地址", "联系手机", "联系电话",
               "住宅电话", "工作单位", "炒汇标志名称", "钞汇", "钞汇标志", "存款种类", "反馈人",
               "反馈单位", "借记卡介质状态", "借记卡挂失状态", "移动电话", "固定电话", "居住地址", "户籍地址",
               "法人名称", "法人证件类型", "法人证件号码", "结算账户分类代码", "可售产品名称"),
    "blank": ("备注", "说明", "附注", "借记卡主账户账号"),
    "feedback_state": ("是否有财产",),
    "case_reference": ("审批表",),
    "institution_context": ("机构说明", "反馈机构"),
    "purpose": ("资金用途",),
}
_KIND = {label: key for key, labels in _EXTRA.items() for label in labels}
_ROLE = {label: key for key, labels in _FIELDS.items() for label in labels}
_SCOPE_WORDS = re.compile(
    r"(?:仅|只|不|未|非|无).{0,6}(?:开户|开立|提供|查询|账户|帐号|账号)"
    r"|(?:本表|本列|本行|该列|此列|第\s*[0-9]+\s*[行列])"
    r"|(?:查询条件|另有.{0,8}(?:账户|账号|帐号))"
    r"|\b(?:not|query only|inquiry only|no account|non.opening)\b",
    re.I,
)
_LABEL = re.compile(r"[\w\s+().（）·&/,，#-]{1,128}\Z")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./ -]{0,63}\Z")
_CLOCK = re.compile(r"(?:\d{8}(?:\d{6})?|\d{4}-\d\d-\d\d(?:[ T]\d\d:\d\d(?::\d\d)?)?)\Z", re.ASCII)
_STATES = frozenset(("正常", "正常户", "有效", "在用", "开户", "已开户", "开立", "已开立",
                     "销户", "已销户", "冻结", "部分冻结", "全部冻结", "休眠", "久悬", "不动户", "止付",
                     "只收不付冻结", "冻结只收不付"))
_FREEZE = re.compile(r"(?:(?:司法|账户|查封|部分|金额|资金|全部|全额|临时|长期|借方|贷方|发生|单向|双向))*冻结(?:户|状态|账户)?\Z")
_NO_ACCOUNT_ROW = {"未开户", "未开立", "未查到", "仅查询", "仅为查询", "仅供查询", "本行未开户"}
_OPENING_TEXT = {INSTITUTION, "source_opening_branch"}
_ROW_DENIAL_FIELDS = {ACCOUNT, STATUS, *_OPENING_TEXT}
_REPEATABLE_EVIDENCE = {STATUS, CLOSING_DATE}
_FEEDBACK_STATES = {"有", "有财产", "有结果", "无", "无财产", "无结果"}
_PURPOSES = {"一般用途", "其他用途", "其它用途", "未注明"}
_DECLARED_BANK_CODES = {"开户机构号", "开户机构代码", "开户网点代码", "开户行号", "银行机构代码"}
_APPROVAL = re.compile(r"[\w ]{1,28}【\d{4}】第\d{1,12}号\Z")
_IDENTIFIER_ROLES = frozenset((ACCOUNT, "source_card_number", "source_customer_reference",
                               "source_query_account", "source_query_card", "source_account_or_card",
                               "source_opening_institution_code"))
_DATE_ROLES = frozenset((OPENING_DATE, CLOSING_DATE))
_DECIMAL_ROLES = frozenset((BALANCE, "source_available_balance", "source_opening_amount", "source_freeze_amount"))


def _account_number(value):
    return value.isascii() and value.isdecimal() and bool(value.strip("0"))


def _date(value):
    if not _CLOCK.fullmatch(value):
        return None
    try:
        if value.isdecimal():
            return datetime.strptime(value, "%Y%m%d" if len(value) == 8 else "%Y%m%d%H%M%S")
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _date_interval(value):
    text = value.replace("/", "-")
    start = _date(text)
    if start is None:
        return None
    precision = (timedelta(days=1) if len(text) in (8, 10) else
                 timedelta(minutes=1) if len(text) == 16 else timedelta(seconds=1))
    try:
        return start, start + precision
    except OverflowError:
        return None


def _row_denial(value, role):
    return role in _ROW_DENIAL_FIELDS and value in _NO_ACCOUNT_ROW


def _valid(value, role):
    if not value or _row_denial(value, role):
        return True
    if role in ("blank", None) or len(value) > 128 or _SCOPE_WORDS.search(value) or "\n" in value or "\r" in value:
        return False
    if role == ACCOUNT:
        return value.isascii() and value.isdecimal()
    if role in _IDENTIFIER_ROLES or role == "identifier":
        return bool(_ID.fullmatch(value))
    if role in _DATE_ROLES:
        return _date_interval(value) is not None
    if role == "date":
        return _date(value) is not None
    if role in _DECIMAL_ROLES or role == "decimal":
        try:
            return len(value) <= 32 and Decimal(value.replace(",", "")).is_finite()
        except InvalidOperation:
            return False
    if role == STATUS:
        return value in _STATES or bool(_FREEZE.fullmatch(value))
    if role == "feedback_state":
        return value in _FEEDBACK_STATES
    if role == "purpose":
        return value in _PURPOSES
    if role == "case_reference":
        return bool(_APPROVAL.fullmatch(value))
    if role in _OPENING_TEXT or role == "institution_context":
        # This bounded cell keeps its literal report. It confers no
        # institution or account role.
        return True
    return bool(_LABEL.fullmatch(value))


def qualify(rows, *, retain_pending=False):
    """Return the physical mappings and evidence-backed rows, or no adoption.

    An unexplained populated column or free-text restriction can change the
    role of another cell. Neither is treated as positive layout evidence.
    """
    if len(rows) < 2:
        return None
    names = tuple(roles._normalize(x) for x in rows[0])
    single_names = [name for name in names if _ROLE.get(name) not in _REPEATABLE_EVIDENCE]
    if not names or "" in names or len(set(single_names)) != len(single_names):
        return None
    snapshot = {"账户开户名称", "交易卡号", "账号开户时间", "账户余额"} <= set(names)
    kinds = [ACCOUNT if snapshot and name in roles.OPENING_SNAPSHOT_ACCOUNT_LABELS
             else _ROLE.get(name, _KIND.get(name)) for name in names]
    if kinds.count(ACCOUNT) != 1 or kinds.count(OPENING_DATE) != 1:
        return None
    cols = {key: kinds.index(key) for key in _FIELDS
            if key not in _OPENING_TEXT and kinds.count(key) == 1}
    if not cols.keys() & {"source_account_name", "source_customer_name"}:
        return None
    status_columns = tuple(i for i, kind in enumerate(kinds) if kind == STATUS)
    closing_columns = tuple(i for i, kind in enumerate(kinds) if kind == CLOSING_DATE)

    def valid(values):
        return all(_valid(value, kind) for value, kind in zip(values, kinds, strict=True))

    bank_codes = [i for i, name in enumerate(names) if name in _DECLARED_BANK_CODES]

    def supports(values):
        def cell(role):
            return values[cols[role]] if role in cols else ""
        account = cell(ACCOUNT)
        opened = _date_interval(cell(OPENING_DATE))
        if not _account_number(account) or opened is None:
            return False
        if not (cell("source_account_name") or cell("source_customer_name")):
            return False
        if any(_row_denial(value, kind) for value, kind in zip(values, kinds, strict=True)):
            return False

        reports = {values[i] for i in status_columns if values[i]}
        if len(reports) > 1:
            return False
        status = next(iter(reports), "")

        # Every physical report participates even if there is no single
        # display field. A more precise time may corroborate its day.
        closings = [_date_interval(values[i]) for i in closing_columns if values[i]]
        if closings:
            lower = max(span[0] for span in closings)
            upper = min(span[1] for span in closings)
            if upper <= lower or upper <= opened[0]:
                return False

        card, query = cell("source_card_number"), cell("source_query_account")
        separate_roles = _account_number(card) and _account_number(query) and len({account, card, query}) == 3
        if status and (cell(BALANCE) or separate_roles or any(_account_number(values[i]) for i in bank_codes)):
            return True
        if status in {"销户", "已销户"} and closings:
            return True
        return bool(not status and closings and separate_roles)

    width = len(names)
    backed = set()
    common_cols = set(cols)
    repeated = {i for group in (status_columns, closing_columns) if len(group) > 1 for i in group}
    for physical, raw in enumerate(rows[1:], 2):
        values = tuple(cell.strip() for cell in raw)
        if len(values) == width:
            if not valid(values):
                return None
            if supports(values):
                backed.add(physical)
            continue
        if physical != len(rows) or len(values) != width - 1 or names[-1] != "备注":
            return None
        # Test each physical omission. An empty cell or a missing field is
        # compatible with its declared type and rules out no alternative.
        choices = [(at, values[:at] + ("",) + values[at:]) for at in range(width)]
        choices = [(at, proposed) for at, proposed in choices if valid(proposed)]
        if not choices:
            return None
        same = {key for key, pos in cols.items() if all(pos < at for at, _ in choices)}
        common_cols &= same
        repeated = {pos for pos in repeated if all(pos < at for at, _ in choices)}
        if ACCOUNT in same and OPENING_DATE in same and all(supports(row) for _, row in choices):
            backed.add(physical)
    if (not backed and not retain_pending) or ACCOUNT not in common_cols or OPENING_DATE not in common_cols:
        return None
    return ({key: col for key, col in cols.items() if key in common_cols},
            backed, tuple((kinds[pos], pos) for pos in sorted(repeated)))



# A numbered report can prove the uses of its original labels without
# providing opening-status or holder evidence. Separate identifiers retain
# their literal roles and never substitute for the account column.
_LIST_ID_ROLES = {
    **{heading: field for heading, field in _ROLE.items() if field in _IDENTIFIER_ROLES},
    "序号": "reported_sequence", "账户序号": "reported_sequence", "子账号": "reported_child_account",
    "子账户账号": "reported_child_account", "子账户号": "reported_child_account",
    "关联账号": "原报关联账号", "核算账号": "原报核算账号", "客户id": "source_customer_reference",
}
_LIST_RESULT_IDS = {ACCOUNT, "source_card_number", "source_account_or_card", "reported_child_account",
                    "原报关联账号", "原报核算账号"}
_LIST_CONTEXT = {"产品名称", "归属机构", "到期日期", "期限", "身份证号"}


def _listing_identifier(role, value):
    value = value.strip()
    if len(value) > 64:
        return False
    if role == "reported_sequence":
        return value.isascii() and value.isdecimal()
    if role in {ACCOUNT, "source_card_number", "source_query_account", "source_query_card"}:
        return _account_number(value)
    return bool(_ID.fullmatch(value) and any(ch in "123456789" for ch in value))


def _listing_caption(value):
    return bool(_LABEL.fullmatch(value) and any(ch.isalpha() for ch in value)
                and not _SCOPE_WORDS.search(value))


def qualify_numbered_listing(rows):
    """Require independent record anchors before adopting a named source role."""
    if not 2 <= len(rows) <= 256:
        return None
    names = tuple(roles._normalize(cell) for cell in rows[0])
    if not 4 <= len(names) <= 32 or len(set(names)) != len(names) or any(
            name not in _LIST_ID_ROLES and name not in _ROLE and name not in _KIND and name not in _LIST_CONTEXT
            for name in names):
        return None
    candidates = {pos: _LIST_ID_ROLES[name] for pos, name in enumerate(names) if name in _LIST_ID_ROLES}
    if len(set(candidates.values())) != len(candidates):
        return None
    identifiers = {role: pos for pos, role in candidates.items()}
    if not {ACCOUNT, "reported_sequence"} <= identifiers.keys():
        return None
    headings = set(names)
    holder_listing = {"户名", "开户行"} <= headings and (
        "身份证号" in headings or "source_customer_reference" in identifiers)
    product_listing = {"产品名称", "币种", "账户余额", "开户日期"} <= headings
    if not (holder_listing or product_listing):
        return None
    anchor = names.index("户名" if holder_listing else "产品名称")
    ordinal = identifiers["reported_sequence"]
    balance = names.index("账户余额") if product_listing else None
    opened = names.index("开户日期") if product_listing else None
    currency = names.index("币种") if product_listing else None
    accepted = []
    for physical, cells in enumerate(rows[1:], 2):
        # The source has no rule fixing which field a short row omitted.
        # Conventional identifier shapes cannot choose a physical alignment.
        if len(cells) != len(names):
            break
        values = tuple(cell.strip() for cell in cells)
        if not (_listing_identifier("reported_sequence", values[ordinal]) and _listing_caption(values[anchor])):
            break
        if not holder_listing and (not values[balance] or not _valid(values[balance], BALANCE)
                or not _date_interval(values[opened]) or not _listing_caption(values[currency])):
            break
        accepted.append(physical)
    if not accepted:
        return None

    from . import table_archive

    # A declared secondary identifier may contain a reply instead of a value.
    # Keep a possible limitation on that data row unless the source gives a
    # different scope. An unplaced note outside the records can affect them.
    status = next((pos + 1 for pos, name in enumerate(names) if _ROLE.get(name) == STATUS), None)
    local = {pos + 1 for role, pos in identifiers.items() if role not in _LIST_RESULT_IDS}
    holds = table_archive.account_report_holds(rows, names, set(accepted), status, _LIST_ID_ROLES,
                                               _LIST_RESULT_IDS, local_columns=local)
    evidence = {}
    adopted_account = False
    for physical in accepted:
        cells = rows[physical - 1]
        fields = [
            {"role": role, "column": rows[0][index], "column_index": index + 1, "raw": cells[index]}
            for index, role in candidates.items() if index + 1 not in holds[physical]
            and len(cells[index]) <= 128 and _listing_identifier(role, cells[index])
        ]
        if len(json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 2048:
            return None
        adopted_account |= any(field["role"] == ACCOUNT for field in fields)
        evidence[physical] = fields
    return (identifiers, evidence) if adopted_account else None


def listing_evidence(encoded):
    """Read a frozen list of physical identifier claims."""
    try:
        fields = json.loads(encoded)
    except (ValueError, TypeError, RecursionError):
        return None
    if not isinstance(fields, list):
        return None
    by_column, used = {}, set()
    for field in fields:
        if not isinstance(field, dict) or set(field) != {"role", "column", "column_index", "raw"}:
            return None
        role, heading, column, value = (field[key] for key in ("role", "column", "column_index", "raw"))
        if (not isinstance(role, str) or not isinstance(heading, str) or role != _LIST_ID_ROLES.get(roles._normalize(heading))
                or role in used or type(column) is not int or not 1 <= column <= 32 or column in by_column
                or not isinstance(value, str) or len(value) > 128 or not _listing_identifier(role, value)):
            return None
        used.add(role)
        by_column[column] = field
    return by_column
