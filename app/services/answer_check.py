"""Whether a first-answer model answers on this computer as it did where its answers were measured.

Processors round differently, and a calibrated threshold allows for that (`calibration.DRIFT`). The allowance
was measured on the processor libraries of the pinned llama.cpp release at hand, not on every one it brings.
The runtime therefore asks each first-answer model these synthetic questions once before its first use, and a
computer on which an answer lies further than half of it from the measured one adopts nothing: two computers that
pass then differ by no more than all of it.
"""
from http.client import HTTPConnection
import json
import math
from selectors import DefaultSelector, EVENT_READ
from time import monotonic

# For all questions to one model together: as much as both first answers of a real question have
# (`official_review_wire.FIRST_SECONDS`).
SECONDS = 180


def _question(state, instructions, criteria):
    return {"state": state, "questions": {"choice": {"type": "choice", "instructions": instructions,
                                                     "criteria": criteria}}}


# Two rows of one transfer, twice, and one column. Every value is made up.
QUESTIONS = (
    _question(
        "只依据两条原始记录判断是否为同一笔转账的付款侧与收款侧。引号内是原文。\n"
        "付方账本 R135: 交易时间=\"2025-08-14 09:15:00\" 本方账号=\"6221948000078460953\" 收付=\"出\" 金额=\"507832.18\" 对方账号=\"6213112109113587408\" 对方户名=\"合成甲\" 摘要=\"\" 余额=\"714735.09\"\n"
        "收方账本 R797: 交易时间=\"2025-08-14 23:59:58\" 本方账号=\"6213112109113587408\" 收付=\"进\" 金额=\"507832.18\" 对方账号=\"6221948000078460953\" 对方户名=\"合成乙\" 摘要=\"\" 余额=\"146440.84\"\n"
        "前后三日内其他同额记录：无",
        "两条记录是否为同一笔？只选一项。",
        {"YES": "同一笔，双方原格互相印证",
         "NO": "不是同一笔",
         "DEFER": "原件依据不足，待人工核对"}),
    _question(
        "只依据两条原始记录判断是否为同一笔转账的付款侧与收款侧。引号内是原文。\n"
        "付方账本 R693: 交易时间=\"2025-08-13 09:15:00\" 本方账号=\"6239259890821149691\" 收付=\"出\" 金额=\"624920.86\" 对方账号=\"6252170384646386058\" 对方户名=\"合成甲\" 摘要=\"往来款\" 余额=\"674989.46\"\n"
        "收方账本 R418: 交易时间=\"2025-08-13 09:15:31\" 本方账号=\"6252170384646386058\" 收付=\"进\" 金额=\"624920.86\" 对方账号=\"6239259890821149691\" 对方户名=\"合成戊科技有限公司\" 摘要=\"退款\" 余额=\"96894.67\"\n"
        "前后三日内其他同额记录：无",
        "两条记录是否为同一笔？只选一项。",
        {"YES": "同一笔，双方原格互相印证",
         "NO": "不是同一笔",
         "DEFER": "原件依据不足，待人工核对"}),
    _question(
        "只依据原表判断列用途。引号内是原文，null表示原行缺少该格。已定列仅供对照。规则已按原表头定位标为已定的列。并列候选仍待核，不能改派。待判原列尚无唯一用途，只核它与剩余选项的对应。样值不能证明整列。\n"
        "已定 R1C1表头=\"交易日期\" 样值 R2C1=\"2025-02-22\" R3C1=\"2025-04-12\" R4C1=\"2025-05-20\" 规则定位=本笔交易的日期或完整交易时间\n"
        "参照 R1C2表头=\"主体\" 样值 R2C2=\"合成丁\" R3C2=\"合成丁\" R4C2=\"合成甲\"\n"
        "已定 R1C3表头=\"账户\" 样值 R2C3=\"6298405820803134483\" R3C3=\"6202895796124373652\" R4C3=\"6212878031999741625\" 规则定位=流水所属的本方账号或卡号\n"
        "待判 R1C4表头=\"标志\" 样值 R2C4=\"借\" R3C4=\"借\" R4C4=\"借\"\n"
        "已定 R1C5表头=\"发生额\" 样值 R2C5=\"775315.17\" R3C5=\"830364.53\" R4C5=\"268824.61\" 规则定位=本笔交易记入本方账户的发生金额，另列交易金额时以入账金额为准，不含余额和费用\n"
        "已定 R1C6表头=\"余额\" 样值 R2C6=\"458510.41\" R3C6=\"644794.67\" R4C6=\"363565.93\" 规则定位=本笔交易后的本方账面余额，不含可用余额\n"
        "参照 R1C7表头=\"对手\" 样值 R2C7=\"合成乙\" R3C7=\"合成丙商贸有限公司\" R4C7=\"合成戊科技有限公司\"\n"
        "参照 R1C8表头=\"对手编号\" 样值 R2C8=\"6227989025803295613\" R3C8=\"6215775544520481853\" R4C8=\"6286846596317478888\"\n"
        "参照 R1C9表头=\"附注\" 样值 R2C9=\"转账\" R3C9=\"货款\" R4C9=\"往来款\"",
        "第4列对应哪个待选字段？只选一项。明确无对应字段选NEW，无法判断选NONE。",
        {"direction": "每笔流水的收支或借贷方向标志",
         "counter_account": "每笔流水的对方账号或卡号",
         "self_name": "流水所属的本方户名",
         "counter_name": "每笔流水的对方户名",
         "time_part": "与交易日期分列的本笔交易时分秒",
         "income_amt": "分列记账的本方收入金额",
         "expense_amt": "分列记账的本方支出金额",
         "currency": "本笔交易金额的币种",
         "trade_no": "本笔交易的流水号，不含账号、卡号和独立凭证号",
         "summary": "本笔交易的摘要、用途或附言",
         "channel": "本笔交易的渠道或办理方式",
         "NEW": "新增原列，明确不属于以上待选字段，仅保留原值",
         "NONE": "原件依据不足，待人工核对"}),
)
# By the weights' SHA-256: the option and the confidence of each question, halfway between the processors measured.
EXPECTED = {
    # d1-2b
    "adca5789ad30ae6027e8e936749bb9f19673097492ab26fa1c5b69643ca50b4b": (
        ("YES", 0.8036), ("YES", 0.8932), ("direction", 0.8648)),
    # d3-nano
    "a4d7563d9622a4c34cc7276a3381c3e27a25bbf8d4c0f5ee2f1404fc89ce2ab9": (
        ("YES", 0.934), ("YES", 0.9557), ("direction", 0.9771)),
}
# The llama.cpp release and the first answers' start parameters (`model_runtime._FIRST_PARAMETERS_SHA256`) they were
# measured with. Another of either, like other weights, needs them measured again.
MEASURED_WITH = ("b12548",
                 "74c589717eccdbbce59cc53063be8a56a3b4057c17de3f9ba4e39564977eea09")


def log_odds(confidence):
    confidence = min(max(confidence, 1e-6), 1 - 1e-6)
    return math.log(confidence / (1 - confidence))


def holds(port, weights, limit, stopped=lambda: False):
    """None if stopped. Raises on a failed or late request and on an ill-formed reply.
    Weights without expected answers never hold."""
    expected = EXPECTED.get(weights)
    if expected is None:
        return False
    deadline = monotonic() + SECONDS
    for question, (choice, confidence) in zip(QUESTIONS, expected, strict=True):
        answer = _ask(port, question, deadline, stopped)
        if answer is None:
            return None
        if answer["choice"] != choice or abs(log_odds(answer["confidence"]) - log_odds(confidence)) > limit:
            return False
    return True


def _ask(port, question, deadline, stopped):
    if stopped():
        return None
    if deadline <= monotonic():
        raise TimeoutError
    connection = HTTPConnection("127.0.0.1", port, timeout=deadline - monotonic())
    try:
        connection.request("POST", "/v1/systemone", body=json.dumps(question, ensure_ascii=False).encode(),
                           headers={"Content-Type": "application/json"})
        # An answer can take a minute. The model stops with the connection.
        with DefaultSelector() as answered:
            answered.register(connection.sock, EVENT_READ)
            while not answered.select(.2):
                if stopped():
                    return None
                if deadline <= monotonic():
                    raise TimeoutError
        response = connection.getresponse()
        answer = json.loads(response.read(65536))["answers"]["choice"]
        if response.status != 200 or type(answer["choice"]) is not str or type(answer["confidence"]) not in (int, float):
            raise ValueError
        return answer
    except (KeyError, TypeError):
        raise ValueError("ill-formed answer") from None
    finally:
        connection.close()
