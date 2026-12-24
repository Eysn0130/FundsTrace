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
  失败, 未成功, 拒付, 交易关闭, 已关闭, 已撤销, 撤销, 已取消, 作废, 未支付. A
  failure one status cell records stands, whatever another cell says.
- A value read as none of these (处理中, a code without its codebook) withholds
  nothing: the row counts with a question for 2+1, and waits only where the
  balances right before and after it show that it moved nothing.
- 是/否 and Y/N read by their heading: 是否成功 headings only.
- Accepted-only values (受理成功, 已受理, 已提交) in receipt material
  (回执, 不作为…到账依据) are instruction observations: not counted, no dot.
- Holds (冻结, 止付, 圈存, 解冻 and their pre-authorisation forms) change a
  limit, not the balance. Where the bank's own type column names one
  (limit_label): not counted, not on the graph, not pending, unless the
  balance chain proves the balance moved by the amount. 预授权完成,
  解冻转支付, 扣款, 扣划 (冻结扣划), 划转 and 消费 are payments.
- The same words in any other column (摘要, 备注, 交易渠道), in a sentence
  (并未冻结) or as 预授权 alone (user ruling of 2026-12-24) decide nothing: the
  row counts, unless the balances of the rows right before and after it show
  that it moved nothing; where they cannot tell it counts with a question.
"""
import re

COUNTED = frozenset(("成功", "交易成功", "支付成功", "已入账", "入账成功", "记账成功", "已完成", "交易完成", "正常",
                     "退款成功", "提现已到账", "已存入零钱", "朋友已收钱", "对方已收钱", "已退款", "已全额退款",
                     "success", "succeeded"))
NOT_HAPPENED = frozenset(("失败", "交易失败", "交易关闭", "已关闭", "已撤销", "撤销", "未支付", "已取消", "取消", "已作废", "作废",
                          "failed", "failure"))
_FAILED = re.compile("失败|不成功|未成功|拒付|拒绝")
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
NOTED_REASON = "原文写有冻结、圈存、预授权等字样，余额未能核对本行是否动账，已照常计入"
UNKNOWN_REASON = "交易状态的写法不能认定成功或失败，已照常计入"
HOLD_REASON = "交易类型写明冻结、止付等，余额未能核对本行是否动账"
STANDING_REASON = "交易状态的写法不能认定成功或失败，前后余额显示本行没有动账"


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
    any digit code counts.
    """
    if not values:
        return None
    readings = set()
    for heading, text, *kind in values:
        value = (text or "").strip().lower().replace(" ", "")
        kind = kind[0] if kind else ""
        if not value or kind == "posting" and value.isdigit():
            readings.add("counted")
        elif value in COUNTED or _REFUNDED.match(value) or kind in {"code", "unknown_code", "literal"} and value in {"1", "01"}:
            readings.add("counted")
        elif value in NOT_HAPPENED or _FAILED.search(value):
            readings.add("not_happened")
        elif "是否成功" in heading and value in YES:
            readings.add("counted")
        elif "是否成功" in heading and value in NO:
            readings.add("not_happened")
        elif value in ACCEPTED_ONLY:
            readings.add("instruction" if receipt else "unknown")
        else:
            readings.add("unknown")
    return next(reading for reading in ("not_happened", "instruction", "unknown", "counted") if reading in readings)


def limit_label(text):
    """Whether a cell of the bank's own type column names a hold (司法冻结), not a sentence about one or a charge for it."""
    return action(text) == "hold" and bool(re.fullmatch("[一-鿿]{2,12}", text)) and not re.search("[未无不非没]|费$", text)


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
