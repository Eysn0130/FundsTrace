"""Whether a reported row moved money: status values and business actions.

Rulings of 2026-12-04 (D1 with F4, F49): what a status or an action states
is read directly; a status or action that states nothing certain goes to the
balance chain, then the decision channel (2+1), then the yellow dot.

- Counted: a success status, an entered or completed one, 正常, and the
  personal-bill states that confirm money moved (退款成功, 提现已到账,
  已存入零钱, 朋友已收钱, 对方已收钱). A payment marked 已退款 or 已全额退款
  is still a payment; no refund is made from that mark.
- Blank cells, one rule for every status-type column (交易是否成功, 交易状态,
  a registered posting status): a column that is blank throughout is not
  provided and its rows count as usual; in a column with values a blank cell
  counts only on an otherwise complete row (time, amount, direction, own
  account, and balance and serial number where the table has those
  columns); otherwise the row waits in the decision channel.
- Not happened (not counted, not pending, the row stays retrievable):
  失败, 交易关闭, 已关闭, 已撤销, 撤销, 未支付.
- 是/否 and Y/N read by their heading: 是否成功 headings only.
- Accepted-only values (受理成功, 已受理, 已提交) in receipt material
  (回执, 不作为…到账依据) are instruction observations: not counted, no dot.
- Holds (冻结, 止付, 圈存, 解冻 and their pre-authorisation forms) change a
  limit, not the balance: not counted, not on the graph, not pending, unless
  the balance chain proves the balance moved by the amount. 预授权完成,
  解冻转支付, 扣款, 扣划 (冻结扣划), 划转 and 消费 are payments. 预授权 alone
  is unclear.
"""
import re

COUNTED = frozenset(("成功", "交易成功", "支付成功", "已入账", "入账成功", "记账成功", "已完成", "交易完成", "正常",
                     "退款成功", "提现已到账", "已存入零钱", "朋友已收钱", "对方已收钱", "已退款", "已全额退款",
                     "success", "succeeded"))
NOT_HAPPENED = frozenset(("失败", "交易失败", "交易关闭", "已关闭", "已撤销", "撤销", "未支付", "不成功",
                          "failed", "failure"))
ACCEPTED_ONLY = frozenset(("受理成功", "银行受理成功", "已受理", "已提交"))
YES = frozenset(("是", "y", "yes"))
NO = frozenset(("否", "n", "no"))
# Status headings beyond the established ones (交易是否成功, 交易状态, status).
STATUS_HEADINGS = frozenset(("受理结果", "处理结果", "处理状态", "交易结果", "当前状态"))
_REFUNDED = re.compile(r"^已(?:全额)?退款(?:[（(].*[)）])?$")
_RECEIPT = re.compile(r"回执|不作为.{0,12}到账依据")
# Business actions, payments first: 解冻转支付 contains 解冻, 预授权完成 预授权.
PAYMENT_ACTIONS = ("预授权完成", "解冻转支付", "扣款", "扣划", "划扣", "划转", "消费")
HOLD_ACTIONS = ("预授权冻结", "预授权解冻", "预授权撤销", "撤销冻结", "冻结", "止付", "圈存", "解冻")
UNCLEAR_ACTIONS = ("预授权",)
LIMIT_CHANGE = "limit_change"
INSTRUCTION = "instruction_receipt"
LIMIT_REASON = "额度变动（冻结、解冻、止付等），余额未变，不是收付"
INSTRUCTION_REASON = "受理回执，只是指令受理，不作为已过账资金；保留为指令观察"
UNKNOWN_REASON = "交易状态或业务动作说不清是否动账"
BLANK_REASON = "交易状态格为空，本行时间、金额、方向、本方账号（及表中有的余额、流水号）又不齐全，不能按空白计入"


def receipt_material(texts):
    """Whether a sheet is a receipt (回执, 不作为…到账依据)."""
    return any(isinstance(text, str) and _RECEIPT.search(text) for text in texts)


def status(values, *, receipt=False, complete=True):
    """'counted', 'not_happened', 'instruction', 'unknown' or None (no status cell).

    values: (heading, text) or (heading, text, kind) of the row's cells in
    status columns that hold a value somewhere (a column blank throughout is
    not provided and the caller leaves it out). complete: the row has its
    time, amount, direction, own account and, where the table has those
    columns, balance and serial number; a blank cell counts only then. kind
    "code" is the established 1/01 code basis of 交易是否成功, "unknown_code"
    the same digits under a policy without a codebook and "literal" the
    isolated trial's literal status column (1/01 count in all three);
    "posting" a registered posting-status column on a complete row, where
    any digit code counts.
    """
    if not values:
        return None
    readings = set()
    for heading, text, *kind in values:
        value = (text or "").strip().lower().replace(" ", "")
        kind = kind[0] if kind else ""
        coded = kind in {"code", "unknown_code", "literal"}
        if not value:
            readings.add("counted" if complete else "unknown")
        elif kind == "posting" and value.isdigit():
            readings.add("counted")
        elif value in COUNTED or _REFUNDED.match(value) or coded and value in {"1", "01"}:
            readings.add("counted")
        elif value in NOT_HAPPENED or "失败" in value:
            readings.add("not_happened")
        elif "是否成功" in heading and value in YES:
            readings.add("counted")
        elif "是否成功" in heading and value in NO:
            readings.add("not_happened")
        elif value in ACCEPTED_ONLY:
            readings.add("instruction" if receipt else "unknown")
        else:
            readings.add("unknown")
    if {"counted", "not_happened"} <= readings:
        return "unknown"  # Two status cells of the row disagree.
    for reading in ("not_happened", "instruction", "unknown"):
        if reading in readings:
            return reading
    return "counted"


def action(text):
    """'payment', 'hold', 'unclear' or None for the row's business action text."""
    text = text or ""
    if any(word in text for word in PAYMENT_ACTIONS):
        return "payment"
    if any(word in text for word in HOLD_ACTIONS):
        return "hold"
    if any(word in text for word in UNCLEAR_ACTIONS):
        return "unclear"
    return None
