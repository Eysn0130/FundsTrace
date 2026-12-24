"""Whether a reported row moved money: status values and business actions.

Rulings of 2026-12-04 (D1 with F4, F49): what a status or an action states
is read directly; a status or action that states nothing certain goes to the
balance chain, then the decision channel (2+1), then the yellow dot.

- Counted: a success status, an entered or completed one, 正常, and the
  personal-bill states that confirm money moved (退款成功, 提现已到账,
  已存入零钱, 朋友已收钱, 对方已收钱). A payment marked 已退款 or 已全额退款
  is still a payment; no refund is made from that mark.
- A blank cell is no record, whatever else the row lacks (user ruling of
  2026-12-24): it says neither success nor failure, and the row counts.
- Not happened (not counted, not pending, the row stays retrievable):
  失败, 未成功, 拒付, 关闭, 撤销, 取消, 作废, 驳回, 未支付, 未到账, with or
  without 交易, 订单 or 已 before it. A failure one status cell records
  stands, whatever another cell says. A word denied (未拒付, 无失败), a
  failure made good (失败重发成功) and a cancellation that failed (撤销失败)
  record none.
- The heading says what the column holds (outcome_heading): any column named
  for the state or outcome of a transaction (状态, 入账状态, 业务状态, 支付结果,
  是否成功, 成功标志) is read as 交易状态 is. In a reason for failure (失败原因) a
  reason that is no such word leaves the row to the balances and 2+1; what a
  system or a clerk replied (响应信息, 处理说明) counts only where the whole
  cell is a failure. 账户状态, 冲正状态 and 查询结果 name something else; a
  failure of the transaction written there is asked about.
- A value read as none of these (处理中, a code without its codebook) withholds
  nothing: the row counts with a question for 2+1, and waits only where the
  balances right before and after it show that it moved nothing. One code on
  every row of a table tells no row from another and is asked about once.
- 是/否 and Y/N read by their heading: 是否成功, 是否入账, 是否失败, 是否拒付.
- Accepted-only values (受理成功, 已受理, 已提交) in receipt material
  (回执, 不作为…到账依据) are instruction observations: not counted, no dot.
- Holds (冻结, 止付, 圈存, 解冻 and their pre-authorisation forms, 预授权
  alone) are settled by the balances, in whatever column the word stands: a
  balance that moved by the row's amount makes it a payment, one that stood
  still a limit change (not counted, not on the graph, not pending). Where the
  balances cannot tell, the row counts with a question for 2+1. Only in a
  table without a balance column does the bank's own type column settle it: a
  cell that is nothing but such a type (limit_label) is no payment. 预授权完成,
  解冻转支付, 扣款, 扣划 (冻结扣划), 划转 and 消费 are payments; 未冻结 and
  无冻结 name no hold.
"""
import functools
import re
import unicodedata

COUNTED = frozenset(("成功", "交易成功", "支付成功", "已入账", "入账成功", "记账成功", "已完成", "交易完成", "正常",
                     "退款成功", "提现已到账", "已存入零钱", "朋友已收钱", "对方已收钱", "已退款", "已全额退款",
                     "success", "succeeded"))
NOT_HAPPENED = frozenset(("fail", "failed", "failure", "unsuccessful", "declined", "rejected", "cancelled", "canceled", "closed",
                          "void", "voided"))
# What a transaction does, as its states and their headings name it.
_DEED = ("(?:交易|订单|业务|支付|付款|收款|扣款|代扣|代付|代发|代收|转账|汇款|划款|划转|提现|充值|还款|缴费|存款|取款|"
         "入账|记账|到账|过账|上账|清算|结算|执行)")
_POSTED = "(?:入账|记账|到账|过账|上账)"
_OWN = "(?:本笔|该笔|此笔|本次|本行|本交易)?"
_END = "[。.!！]?"
_DONE = re.compile(f"(?:0+[-:：])?{_OWN}{_DEED}*(?:(?:已经|已){_DEED}+(?:成功|完成|完毕)?|(?:已经|已|处理)?(?:成功|完成|完毕)|"
                   "已处理|有效|ok|succ(?:ess|eeded)?)[。.!！]?")
_NOT_DONE = re.compile(f"{_OWN}(?:交易|订单|业务|款项|资金)*(?:尚未|并未|没有|未)(?:实际)?"
                       f"(?:支付|付款|收款|扣款|转账|汇款|划款|划转|入账|记账|到账|过账|上账|成交|执行|发生)(?:成功)?{_END}")
# A failure and what the cell adds to it (交易失败:余额不足, E001:交易失败); 代付失败退回 names a movement of its own.
_FAILURE = re.compile(f"(?:[0-9a-z]{{1,12}}[-:：])?{_OWN}(?:{_DEED}|处理|款项|资金)*(?:失败|未成功|不成功)(?P<rest>.*)", re.S)
# The answer that nothing failed (失败：无, 失败原因:0). 失败(0) is a failure and its code.
_NONE_FAILED = re.compile("(?:失败|未成功|不成功)(?:原因|信息|笔数|次数)?[:：](?:无|否|没有|空|0+(?:笔|次)?|null|none|n/?a)" + _END)
_NO_WORD = re.compile("[:：](?:[-—/]+|无|否|没有|空|0+|null|none|n/?a)?" + _END)
# Beside a failure, these say that money moved after it (付款失败，款项退回; 交易失败，次日已入账).
_AFTER_ALL = re.compile(f"退|{_POSTED}|补(?!充)|改(?:用|由|为|走)|重新|重发|再次|人工|成功|已(?:经)?(?:{_DEED}|处理)")
_ANOTHER = re.compile("[上前下]一?[笔行条]|原交易|第[0-9]+[笔行条]")
# A cell that stands for an empty one.
_NOTHING = re.compile("[-—–_/.*]+|无|無|空|null|none|n/a|nan")
_CODE = re.compile("(?=.*[0-9])[0-9a-z]{1,12}|[a-z]{1,2}", re.I)
# What a column of reasons says where nothing failed.
_NO_ERROR = re.compile("0+|否|暂无|(?:无|没有|未发生)(?:错误|失败|异常|原因)+[。.!！]?")
_WITHDRAWN = re.compile(f"{_OWN}(?:交易|订单|支付|付款|转账|汇款|业务|款项)?(?:已经|已|被|已被)?"
                        f"(?:撤销|撤消|取消|作废|关闭|驳回){_END}")
# What else a cell writes against its transaction, whatever stands around it, and the words that deny it.
_ADVERSE = re.compile("失败|不成功|未成功|拒付|拒绝|被拒|作废|无效|驳回|退票|异常|超时|不予|(?:余额|额度|资金)不足|"
                      "fail|unsuccess|declin|reject|cancel|clos|void|error|timeout")
_WORDS = re.compile("[一-鿿]|fail|unsuccess|declin|reject|cancel|clos|void|error|timeout", re.I)  # No serial number.
_DENIED = re.compile("(?:没有|并未|未|无|没|非|不)(?:被|曾|有)?(?:撤销|撤消|取消|作废|关闭|驳回|退票|拒付|拒绝|异常|超时)|"
                     "(?:失败|拒付|拒绝|退票)(?:退回|退款|退汇|返还)")
_FAILED = re.compile("失败|不成功|未成功|拒付|拒绝")
_NOT_FAILED = re.compile("(?:没有|并未|未|无|没|非|不)(?:被|曾|有)?(?:失败|拒付|拒绝)")
_MADE_GOOD = re.compile("(?<![未不])成功")
_CANCEL_FAILED = re.compile("(?:撤销|撤消|冲正|冲销|抹账|取消)(?:交易|操作)?(?:失败|未成功|不成功)")
ACCEPTED_ONLY = frozenset(("受理成功", "银行受理成功", "已受理", "已提交"))
YES = frozenset(("是", "y", "yes"))
NO = frozenset(("否", "n", "no"))
# Status headings beyond the established ones (交易是否成功, 交易状态, status).
STATUS_HEADINGS = frozenset(("受理结果", "处理结果", "处理状态", "交易结果", "当前状态", "是否失败", "是否拒付", "交易是否失败"))
_FLAG = "(?:与否|标志|标识|标记)"
# A heading that asks, whole: 是否到账 does, 是否到账短信通知 asks something else.
_ASKS = f"{_OWN}(?:{_DEED}|处理)*是否(?:已经|已)?"
_ASKS_FAILURE = re.compile(f"{_ASKS}(?:{_DEED}|处理)*(?:失败|拒付)(?:{_FLAG})?|{_DEED}*(?:失败|拒付){_FLAG}")
_ASKS_SUCCESS = re.compile(f"{_ASKS}(?:{_DEED}|处理)*(?:成功|完成|{_POSTED})(?:成功|完成|{_FLAG})?|"
                           f"{_DEED}*(?:成功|成败|{_POSTED}){_FLAG}")
# These ask whether the row stands in other words: the answer against it is asked about.
_ASKS_VOID = re.compile(f"{_ASKS}(?:被)?(?:作废|拒绝|驳回|退票|关闭|无效|异常|不成功|未成功|未{_DEED}+)(?:{_FLAG})?|"
                        f"{_DEED}*(?:作废|拒绝|退票|无效|异常){_FLAG}")
_ASKS_VALID = re.compile(f"{_ASKS}(?:有效|正常)(?:{_FLAG})?|{_DEED}*有效{_FLAG}|"
                         f"{_OWN}(?:交易|订单|业务)*是否(?:已经|已)(?:支付|付款|收款|扣款|转账|汇款|划款|划转|执行|处理)")
_STATE_HEADING = re.compile(
    f"{_OWN}(?:{_DEED}|流水|明细|处理|受理|当前|最终)*(?:状态|结果|成败)(?:说明|描述|名称|代?码)?")
_REASON_HEADING = re.compile(
    f"{_OWN}(?:{_DEED}|处理)*(?:失败|拒付|拒绝|不成功|未成功|错误|异常)(?:(?:原因|理由|信息|说明|描述)+|代?码)")
_REPLY_HEADING = re.compile(
    f"(?:{_DEED}|银行|系统|平台)*(?:返回|响应|应答|回复)(?:代?码)?(?:结果|信息|消息|说明|描述|内容)?|"
    f"(?:处理|受理|执行|扣款|银行|系统|{_POSTED})+(?:说明|描述|情况|意见)|{_DEED}+(?:处理|受理)?(?:情况|意见)")
_POSTED_FLAG = re.compile(f"{_DEED}*{_POSTED}{_FLAG}")  # It may hold 借 or 贷.
_OTHER_SUBJECT = re.compile("账户|账号|卡|户|冲正|撤销|退款|退货|查询|核对|对账|审核|审批|短信|通知|登录|验证|打印")
_SIMPLIFIED = str.maketrans("狀態結賬帳處銀業訂單轉應響敗錯誤標誌識匯劃執過與說記關閉廢銷筆發無滿復覆貨驗審號戶", "状态结账账处银业订单转应响败错误标志识汇划执过与说记关闭废销笔发无满复复货验审号户")
_REFUNDED = re.compile(r"^已(?:全额)?退款(?:[（(].*[)）])?$")
_RECEIPT = re.compile(r"回执|不作为.{0,12}到账依据")
# Business actions, payments first: 解冻转支付 contains 解冻, 预授权完成 预授权.
PAYMENT_ACTIONS = ("预授权完成", "解冻转支付", "扣款", "扣划", "划扣", "划转", "消费")
HOLD_ACTIONS = ("预授权冻结", "预授权解冻", "预授权撤销", "撤销冻结", "冻结", "止付", "圈存", "解冻")
UNCLEAR_ACTIONS = ("预授权",)
_NO_HOLD = re.compile("(?:没有|并未|未|无|没|非|不)(?:被|曾|有|做)?(?:预授权)?(?:冻结|止付|圈存|解冻|预授权)")
# A type that is a hold and nothing more: whose or how much of it, its end or its undoing. 冻结资金转入 and
# 圈存转账 name something else.
_HOLD_TYPE = re.compile("(?:司法|公安|法院|有权机关|行政|柜面|系统|自动|人工|紧急|临时|轮候|继续|续|部分|全部|全额|额度|资金|金额|账户|帐户|"
                        "存款|余额|消费|银联|解除|撤销|取消|预授权)*(?:冻结|解冻|止付|圈存|预授权)(?:解除|撤销|取消|登记|交易)?")
LIMIT_CHANGE = "limit_change"
INSTRUCTION = "instruction_receipt"
LIMIT_REASON = "额度变动（冻结、解冻、止付等），余额未变，不是收付"
INSTRUCTION_REASON = "受理回执，只是指令受理，不作为已过账资金；保留为指令观察"
NOTED_REASON = "原文写有冻结、圈存、预授权等字样，余额未能核对本行是否动账，已照常计入"
UNKNOWN_REASON = "交易状态的写法不能认定成功或失败，已照常计入"
STANDING_REASON = "交易状态的写法不能认定成功或失败，前后余额显示本行没有动账"


@functools.lru_cache(4096)
def _plain(text):
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", text or "")).lower().translate(_SIMPLIFIED)


@functools.lru_cache(4096)
def _heading(name):
    """A heading without its brackets (成功/失败, 必填), but those that say it is about something else: 状态(账户)."""
    return re.sub(r"[_\-?？:：]", "", re.sub(r"\([^()]*\)|\[[^\[\]]*\]|【[^【】]*】", lambda match: (
        match[0] if _OTHER_SUBJECT.search(match[0]) else ""), _plain(name)))


@functools.lru_cache(4096)
def outcome_heading(name):
    """How a column says whether its transaction went through, by its heading: "state" (as 交易状态 does),
    "reason" (失败原因), "reply" (响应信息) or None."""
    name = _heading(name)
    if _POSTED_FLAG.fullmatch(name):
        return "reply"
    if name in STATUS_HEADINGS or any(form.fullmatch(name) for form in (_STATE_HEADING, _ASKS_FAILURE, _ASKS_SUCCESS)):
        return "state"
    return "reason" if _REASON_HEADING.fullmatch(name) else "reply" if _REPLY_HEADING.fullmatch(name) else None


def told_failure(heading, text):
    """Whether a cell of any other column of the source's own says that its transaction failed, was withdrawn or
    was not posted: the row counts and is asked about. Under a heading of something else (冲正标志, 短信状态) only a
    cell that names the transaction does."""
    return bool(len(text) <= 5 or _WORDS.search(text)) and _told(_heading(heading), text)


@functools.lru_cache(8192)
def _told(name, text):
    from .source_posting_scope import _claims

    value = _plain(text)
    if _ASKS_VOID.fullmatch(name) and value in YES | {"1", "01"} or _ASKS_VALID.fullmatch(name) and value in NO | {"无效", "0", "00"}:
        return True
    if any(kind != "positive" for *_, kind in _claims(text, 0, statement_field=False, mention=False, identifiers=False)):
        return True
    said = _DENIED.sub("", without_denials(value))
    if not said or _OTHER_SUBJECT.search(name) and not re.match(
            f"(?:[0-9a-z]{{1,12}}[-:：])?{_OWN}{_DEED}|本笔|该笔|此笔|本次", said):
        return False
    return bool(value in NOT_HAPPENED or _ADVERSE.search(said) or _NOT_DONE.fullmatch(said)
                or _WITHDRAWN.fullmatch(said) and said not in {"撤销", "撤消"})


def code(heading, text):
    """Whether a status cell holds a code, which says nothing without its codebook. Under a heading that asks
    (是否失败) it is an answer."""
    heading = _heading(heading)
    return bool(_CODE.fullmatch((text or "").strip())) and not (
        _ASKS_FAILURE.fullmatch(heading) or _ASKS_SUCCESS.fullmatch(heading))


def receipt_material(texts):
    """Whether a sheet is a receipt (回执, 不作为…到账依据)."""
    return any(isinstance(text, str) and _RECEIPT.search(text) for text in texts)


def status(values, *, receipt=False):
    """'counted', 'not_happened', 'instruction', 'unknown' or None (no status cell).

    values: (heading, text) or (heading, text, kind) of the row's cells in
    status columns. kind "code" is the established 1/01 code basis of
    交易是否成功, "unknown_code" the same digits under a policy without a
    codebook and "literal" the isolated trial's literal status column (1/01
    count in all three); "posting" a registered posting-status column, where
    any digit code counts; "state", "reason" and "reply" are what
    outcome_heading reads, "other" any other column in which told_failure
    found one.
    """
    if not values:
        return None
    readings = set()
    for heading, text, *kind in values:
        value, heading = _plain(text), _heading(heading)
        kind = kind[0] if kind else ""
        if not value or _NOTHING.fullmatch(value) or kind == "posting" and value.isdigit():
            readings.add("counted")
        elif kind in {"reason", "reply"}:
            stated = _stated_failure(value)
            readings.add("not_happened" if value in NOT_HAPPENED or _NOT_DONE.fullmatch(value) or stated == "failed"
                         or kind == "reply" and value in NO and _POSTED_FLAG.fullmatch(heading)
                         else "unknown" if stated in {"open", "blank"} or kind == "reason" and stated is None and not (
                             _DONE.fullmatch(value) or value in COUNTED or _NOT_FAILED.fullmatch(value) or _NONE_FAILED.fullmatch(value)
                             or _NO_ERROR.fullmatch(value))
                         or kind == "reply" and told_failure(heading, value) else "counted")
        elif kind == "other":
            readings.add("unknown")
        elif value in COUNTED or _REFUNDED.match(value) or kind in {"code", "unknown_code", "literal"} and value in {"1", "01"}:
            readings.add("counted")
        elif _NOT_FAILED.fullmatch(value) or _NONE_FAILED.fullmatch(value):
            readings.add("counted")
        elif _failed(value) and (_ANOTHER.search(value) or _stated_failure(value) in {"open", "returned"}):
            readings.add("unknown")
        elif value in NOT_HAPPENED or _NOT_DONE.fullmatch(value) or _WITHDRAWN.fullmatch(value) or _failed(value):
            readings.add("not_happened")
        elif _DONE.fullmatch(value):
            readings.add("counted")
        elif _ASKS_SUCCESS.fullmatch(heading) and value in YES | NO | {"1", "01"}:
            readings.add("not_happened" if value in NO else "counted")
        elif _ASKS_FAILURE.fullmatch(heading) and value in YES | NO | {"1", "01", "0", "00"}:
            readings.add("not_happened" if value in YES | {"1", "01"} else "counted")
        elif value in ACCEPTED_ONLY:
            readings.add("instruction" if receipt else "unknown")
        else:
            readings.add("unknown")
    return next(reading for reading in ("not_happened", "instruction", "unknown", "counted") if reading in readings)


def without_denials(text):
    """An outcome cell without its words that deny a failure (未失败, 失败：无), name a failed cancellation or are made good."""
    text = _CANCEL_FAILED.sub("", _NOT_FAILED.sub("", _NONE_FAILED.sub("", text)))
    good = [match.end() for match in _FAILED.finditer(text) if _MADE_GOOD.search(text, match.end())]
    return text[max(good, default=0):]


def _failed(value):
    """Whether a status cell records a failure of its own transaction that nothing after it made good."""
    return bool(_FAILED.search(without_denials(value)))


def _stated_failure(value):
    """What a cell that opens with a failure of its transaction records: "failed" (交易失败:余额不足), "open" where it
    adds that money moved after it, "returned" for a movement named so (代付失败退回), "blank" where a reason was to
    follow (交易失败：-), or None for any other cell."""
    match = _FAILURE.fullmatch(value)
    if match is None or not _failed(value):
        return None
    rest = match["rest"]
    return ("returned" if rest.startswith("退") else "blank" if _NO_WORD.fullmatch(rest)
            else "open" if _AFTER_ALL.search(rest) else "failed")


def limit_label(text):
    """Whether a cell of the bank's own type column is a hold and nothing else (司法冻结, 预授权撤销)."""
    return bool(_HOLD_TYPE.fullmatch(text or ""))


def action(text):
    """'payment', 'hold', 'unclear' or None for the row's business action text."""
    text = _NO_HOLD.sub(" ", text or "")
    if any(word in text for word in PAYMENT_ACTIONS):
        return "payment"
    if any(word in text for word in HOLD_ACTIONS):
        return "hold"
    if any(word in text for word in UNCLEAR_ACTIONS):
        return "unclear"
    return None
