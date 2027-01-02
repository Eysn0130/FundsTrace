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
  without 交易, 订单 or 已 before it. A word denied (未拒付, 无失败) and a
  cancellation that failed (撤销失败) record none. Where another status cell
  of the row records a success (成功, 已到账, 是否成功 是), neither is taken: the
  balances settle it, and where they cannot the row counts with a question. A cell that writes both a
  failure and money that moved after it (付款失败，款项退回; 失败重发成功)
  settles neither: the row counts and is asked about.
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
- A column that asks whether the transaction succeeded (是否成功, 成功标志) and writes 1 or 01 for a success writes 2 or
  02 for none (user ruling of 2026-12-24: a failure on record is a failure): the row is not counted, unless the
  balances show that it moved money (success_code). Under 是否失败 a 2 denies the failure. Any other code there, and
  the same digits under any other heading (状态码, 返回码, 交易类型), say nothing without their codebook.
- 是/否 and Y/N read by their heading: 是否成功, 是否入账, 是否失败, 是否拒付.
- Accepted-only values (受理成功, 已受理, 已提交) in receipt material
  (回执, 不作为…到账依据) are instruction observations: not counted, no dot.
- Holds (冻结, 止付, 圈存, 解冻 and their pre-authorisation forms, 预授权
  alone) are settled by the balances, in whatever column the word stands: a
  balance that moved by the row's amount makes it a payment, one that stood
  still a limit change (not counted, not on the graph, not pending). Where the
  balances cannot tell, the row counts with a question for 2+1. A table
  without a balance column counts the row its flag or its sum's column gives a
  direction, whatever its words say; only where the bank's own type column
  holds nothing but such a type (limit_label) does it also ask 2+1. A row of
  that type without any direction, or in a table of payer and payee, is not
  counted, with the same question; 圈存 is, as it also loads a card from the
  account. 预授权完成, 解冻转支付, 扣款, 扣划 (冻结扣划), 划转 and 消费 are
  payments; 未冻结 and 无冻结 name no hold.
"""
import functools
import re
import unicodedata

from . import reversal_spelling, table_structure_reading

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
# A part of a cell that says its transaction itself went through: 已处理, 处理完成 and 有效 may stand beside a failure,
# and what another act did (退款:成功, 受理成功, 短信发送成功) is no word on it.
_WENT_THROUGH = re.compile(f"0*{_OWN}(?:(?:款项|资金)?{_DEED}*(?:已经|已)(?:成功)?{_DEED}+(?:成功|完成|完毕)?|"
                           f"{_DEED}*(?:已经|已)?(?:成功|完成|完毕)|{_DEED}*处理成功|成功{_DEED}+)0*|"
                           "提现已到账|已存入零钱|朋友已收钱|对方已收钱|ok|(?:trade_)?succ(?:ess|eeded)?")
# Money that went back answers for 已入账 behind it too (退款成功，已入账); a step on the way (审核通过，已入账) for a bare 成功 only.
_BACK = "(?:退款|退货|退汇|退回|退票|退费|返还|撤销|撤消|取消|关闭|冲正|冲销|抹账)"
_WENT_BACK = re.compile(_BACK)
_NOT_BACK = re.compile(f"(?:未|没有|无|不)(?:被|曾|予)?{_BACK}|是否(?:已|被)?{_BACK}[:=]?(?:否|无|n(?![a-z]))")
_STEP = re.compile("受理|发送|短信|通知|提醒|请求|提交|审核|审批|查询|签约|验证|登录")
_NAMED_SUCCESS = re.compile(f"0*{_OWN}{_DEED}+(?:处理|已经|已)?成功0*")
_BARE_SUCCESS = re.compile("0*(?:已经|已|处理)?(?:成功|完成|完毕)0*")
_NORMAL = re.compile(f"[\\W_0]*{_OWN}(?:{_DEED})*正常[\\W_0]*")
_ANSWERED_NO = re.compile("[:=](?:否|无|n)(?![0-9a-z_.一-鿿])")
_NOT_DONE = re.compile(f"{_OWN}(?:交易|订单|业务|款项|资金)*(?:尚未|并未|暂未|仍未|没有|未能|未予|未)(?:实际)?"
                       f"(?:支付|付款|收款|扣款|转账|汇款|划款|划转|入账|记账|到账|过账|上账|成交|执行|发生)(?:成功)?{_END}")
# A failure and what the cell adds to it (交易失败:余额不足, E001:交易失败); 代付失败退回 names a movement of its own.
_FAILURE = re.compile(f"(?:[0-9a-z]{{1,12}}[-:：])?{_OWN}(?:{_DEED}|处理|款项|资金)*(?:失败|未成功|不成功)(?P<rest>.*)", re.S)
# The answer that nothing failed, to its end (失败：无, 失败标志:否, 失败0笔). 失败(0) and 失败0015 are failures and their
# codes, 失败-无此账户 is one and its reason.
_NONE_FAILED = re.compile(
    "(?:失败|未成功|不成功)(?:(?:原因|信息|标志|标识|笔数|次数|金额)?(?:[-:：=/](?:无|否|没有|空|null|none|n/?a)|[(（\\[](?:无|否|没有|n/?a)[)）\\]])|"
    "(?:标志|标识)[:：=]n|(?:原因|信息|标志|标识|笔数|次数|金额)?[:：=]0+(?:[.]0+)?(?:笔|次|元)?|(?:笔数|次数|金额)0+(?:[.]0+)?|0+[笔次]|"
    "(?:原因|信息)[:：=]?[-—/]*(?=$))(?:(?=[,，;；。、)）\\]】])|[.!！]?$)", re.I)
# Behind a failure stands what else its cell says, part by part: a code (失败(0), 失败[E01]), a reason why nothing moved
# (余额不足, 对方账户已销户, 未入账) or a prompt (请重新提交). Any other words may tell of money that moved.
_PARTS = re.compile("[^0-9a-z_一-鿿]+")
_CODED = re.compile("(?:错误|返回|响应|应答|银行|失败|原因|代?码|编号|为|是)*(?:(?=[a-z_]*[0-9])[0-9a-z_]{1,16}|[a-z]{1,3})|(?:失败|错误)?(?:原因|信息|代?码)")
_PROMPT = re.compile("请?(?:重新|再次|稍后|稍候|核[对实]后)*(?:提交|发起|操作|再试|重试|办理|核[对实])|"
                     "请(?:与|您)?联系(?:人工)?(?:客服|银行|开户行|发卡行|柜台|管理员)(?:人员|处理)?|请改用网银|请更换(?:银行)?(?:卡|账户|账号)|"
                     f"请(?:重新|再次)(?:{_DEED})+|(?:待|需)?(?:人工)?核[对实]|(?:用户|客户)?退出")
_REASON = re.compile("不足|不符|不存在|不一致|不正[确常]|非正常|不匹配|不支持|不允许|不能|不可|不明|不详|不全|不成功|未成功|失败|无[此该]|查无|没有[该此足]|空号|"
                     "无效|有误|错误|异常|故障|超时|超过|超限|超出|限额|限制|受限|冻结|挂失|止付|只收不付|久悬|不动户|控制|销户|注销|过期|失效|锁定|拒|否决|风控|风险|"
                     "可疑|涉案|名单|未(?:开通|开户|授权|签约|绑定|注册|认证|实名|激活|启用|预留|登记|通过|找到|知|响应|应答)|无(?:响应|应答)|重复|通讯|网络|密码|"
                     "验证|维护|关闭|取消|[中终]止|中断|断开|非法|不合法|格式|为空|缺[失少]")
# These name no movement: one denied (未扣款, 不允许支付) or asked for twice; in a reason also whose account or limit
# it is (转入账号有误, 超过支付限额), but not 款项已到账户.
_STILL = re.compile(f"(?:尚未|并未|暂未|仍未|没有|未能|未予|不予|不能|不允许|不支持|无法|未|不)(?:实际|被)?(?:{_DEED})+(?:成功)?|重复(?:{_DEED}|提交)*|"
                    f"(?:{_DEED})+(?:失败|[不未]成功)|"
                    "只收不付|回[单执]|返回(?:代?码|信息)|[不未]成功")
_WHOSE = re.compile(f"(?<![已经际项金])(?:{_DEED}|[转汇划][入出]|[收付])(?=账?户|账号|卡|行(?!内)|方|人(?!民)|单位|金额|限额|额度|渠道|通道|功能|权限|密码|系统|平台|指令|业务|交易)")
_MOVED = re.compile("(?<!拒)付(?!宝)|汇(?![率总])|转|划|支(?![行局持])|(?<!拒)收|退(?![出休])|冲(?!突)|扣|返|补(?!充)|重(?:新|付|汇|发|转|划|做|提|出|办)|改(?:用|由|为|走|日|从|付|汇|转)|"
                    "[存计记]入|入[账户]|到[账款]|[记过上出]账|挂账|抹账|提现|充值|还款|缴费|清算|结算|代发|拨回|打回|回[款原到]|成功|放行|到达|进账|调账|归还|长款|更正|更换|在途|暂挂|滞留|待处理|过渡|垫|"
                    "次日|随后|又|另|第[二2]次|"
                    "已(?!经|被|冻|销|挂失|注|过期|失效|关|锁|停|止付|取消|撤|作废|拒|达[到上限最]|超|退出|终止|通知|告知|联系|知|列入|受限)")
_ANOTHER = re.compile("[上前下]一?[笔行条次]|首[笔次]|原交易|第[0-9一二三]+[笔行条次]|部分")
# A cell that stands for an empty one.
_NOTHING = re.compile("[-—–_/.*]+|无|無|空|null|none|n/a|nan")
_HAN = re.compile("[一-鿿]")
_NO_WORD = re.compile("[:=](?:[-—/]+|无|否|没有|空|null|none|n/?a)?" + _END)
_CODE = re.compile("(?=.*[0-9])[0-9a-z]{1,12}|[a-z]{1,2}", re.I)
# What a column of reasons says where nothing failed.
_NO_ERROR = re.compile("0+|否|暂无|(?:无|没有|未发生)(?:错误|失败|异常|原因)+[。.!！]?")
_WITHDRAWN = re.compile(f"{_OWN}(?:交易|订单|支付|付款|转账|汇款|业务|款项)?(?:已经|已|被|已被)?"
                        f"(?:撤销|撤消|取消|作废|关闭|驳回){_END}")
# What else a cell writes against its transaction, whatever stands around it, and the words that deny it.
_AGAINST = (f"(?:失败|不成功|(?:未|未能|没有|未获)(?:{_DEED})*成功|拒付|拒绝|被拒|作废|无效|驳回|退票|异常|超时|不予(?:受理|处理|办理)?|未完成|未处理|[未不]通过|[终中]止|"
            f"(?:余额|额度|资金)不足|(?:无法|不能|至今未|还未|不){_POSTED})")
_ADVERSE = re.compile(_AGAINST)
_ENGLISH = re.compile("(?<![a-z])(?:[a-z]*fail(?:ed|ure)|fail|not[ _]?paid|(?:unsuccess|not[ _]success)(?:ful)?|declined?|reject(?:ed)?|refused?|den(?:y|ied)|abort(?:ed)?|"
                      "cancel(?:l?ed|lation)?|(?:trade|order|pay)?closed|void(?:ed)?|error|time[ -]?out)(?![a-z])", re.I)
_CAMEL = re.compile("(?<=[a-z])(?=[A-Z])")
_DENIED = re.compile("(?:没有|并未|未|无|没|非|不)(?:被|曾|有)?(?:撤销|撤消|取消|作废|关闭|驳回|退票|拒付|拒绝|异常|超时)|"
                     "(?:失败|拒付|拒绝|退票)(?:退回|退款|退汇|返还)" + _END + "$")
# The type of a transaction names its business (支票退票, 信用卡拒付, 退票费): only what ends in a failure says how it went.
_TYPE_HEADING = re.compile("(?:交易|业务)?(?:类型|种类|类别|方式)|(?:交易)?渠道|摘要代码")
_TYPE_FAILED = re.compile(f"(?:失败|[不未]成功|[不未]通过|拒绝|被拒|作废|无效|驳回|超时|异常|不足|不予受理|[中终]止|(?:尚未|没有|无法|不能|未)(?:{_DEED})+|"
                          f"(?:已|被|交易)(?:拒付|退票)|^拒付)(?:[^一-鿿]*|[(\\[【:,;-].*)$|拒绝{_DEED}")
_FAILED = re.compile("失败|不成功|未成功|拒付|拒绝")
_NOT_FAILED = re.compile("(?:没有|并未|未|无|没|非|不)(?:被|曾|有|发生)?(?:失败|拒付|拒绝)")
_CANCEL_FAILED = re.compile("(?:撤销|撤消|冲正|冲销|抹账|取消)(?:交易|操作)?(?:失败|未成功|不成功)")
ACCEPTED_ONLY = frozenset(("受理成功", "银行受理成功", "已受理", "已提交"))
YES = frozenset(("是", "y", "yes"))
NO = frozenset(("否", "n", "no"))
# Status headings beyond the established ones (交易是否成功, 交易状态, status).
STATUS_HEADINGS = frozenset(("受理结果", "处理结果", "处理状态", "交易结果", "当前状态", "是否失败", "是否拒付", "交易是否失败"))
_STATUS_NAMES = frozenset(("交易是否成功", "交易状态", "transactionstatus", "status"))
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
_OTHER_SUBJECT = re.compile("账户|账号|卡|户|冲正|撤销|退款|退货|查询|核对|对账|审核|审批|短信|通知|提醒|推送|登录|验证|打印")
# What a bracket adds to a heading: its form (必填, 中文, 见附注), its answers (是/否, 1是0否, T/F), its values.
_BRACKET = re.compile(r"\([^()]*\)|\[[^\[\]]*\]|【[^【】]*】|<[^<>]*>|〔[^〔〕]*〕|\{[^{}]*\}")
_FORM = re.compile("[*]?(?:必[填输]|选填|可选)项?|(?:代?码|代号|名称|说明|描述|中文|英文|中英文|文字|status|state|result)+|(?:transaction|trans|trade)?status|"
                   "(?:交易|订单|处理)(?:结果|状态)|(?:参?见|详见|含)?(?:附注|说明|备注|注释?|附表|码表|代码表)[0-9]*|是否|[0-9]*|"
                   "[0-9a-z](?:[,;/、|][0-9a-z])+|(?:[0-9a-z]{1,2}(?:[-:=]|为|表示)?)?[是否](?:[,;/、|]?(?:[0-9a-z]{1,2}(?:[-:=]|为|表示)?)?[是否])+")
_VALUE = re.compile("成功|失败|正常|完成|处理中|有效|无效|关闭|取消")
_LISTED = re.compile("[0-9a-z,;/、|]")
_OTHER_VALUE = re.compile("(?:账户|账号|卡|凭证|票据|存单|工单|冲正|抹账|退款|退货|撤销|审核|审批|查询|核对|对账|短信|通知|发送|推送|打印|登录|验证)(?:是否)?(?:状态)?(?:成功|失败|通过|完成|正常|有效)|^(?!.*(?:成功|失败)).*(?:冻结|销户|挂失|账户状态|卡状态)")
_SIMPLIFIED = str.maketrans("狀態結賬帳帐處銀業訂單轉應響敗錯誤標誌識匯劃執過與說記關閉廢銷筆發無滿復覆貨驗審號戶", "状态结账账账处银业订单转应响败错误标志识汇划执过与说记关闭废销笔发无满复复货验审号户")
_REFUNDED = re.compile(r"^已(?:全额)?退款(?:[（(].*[)）])?$")
_RECEIPT = re.compile(r"回执|不作为.{0,12}到账依据")
# Business actions, payments first: 解冻转支付 contains 解冻, 预授权完成 预授权.
PAYMENT_ACTIONS = ("预授权完成", "解冻转支付", "扣款", "扣划", "划扣", "划转", "消费")
HOLD_ACTIONS = ("预授权冻结", "预授权解冻", "预授权撤销", "撤销冻结", "冻结", "止付", "圈存", "解冻")
UNCLEAR_ACTIONS = ("预授权",)
_NO_HOLD = re.compile("(?:没有|并未|未|无|没|非|不)(?:被|曾|有|做)?(?:预授权)?(?:冻结|止付|圈存|解冻|预授权)")
# A type that is a hold and nothing more: whose or how much of it, its end or its undoing; so is a new limit
# (额度调整). 冻结资金转入 and 圈存转账 name something else.
_HOLD_TYPE = re.compile("(?:司法|公安|法院|有权机关|行政|柜面|系统|自动|人工|紧急|临时|轮候|继续|续|部分|全部|全额|额度|资金|金额|账户|帐户|"
                        "存款|余额|消费|银联|解除|撤销|取消|预授权)*(?:冻结|解冻|止付|圈存|预授权)(?:解除|撤销|取消|登记|交易)?|"
                        "(?:临时|永久|固定|授信|信用|消费|透支|取现|综合)*额度(?:调整|调增|调减|调升|调降|调高|调低|变更|变动)|调额")
LIMIT_CHANGE = "limit_change"
INSTRUCTION = "instruction_receipt"
LEFT_OUT = "left_out_by_user"
LEFT_OUT_REASON = "由用户指定不计入资金统计"
STILL_OUT = "由用户指定计入，但按现在的读法本行仍未计入：{}"
AGAINST_COUNTED = "由用户指定计入；原件现在的读法是：{}"
AGAINST_LEFT_OUT = "由用户指定不计入；原件现在的读法是照常计入，没有疑问"
LIMIT_REASON = "额度变动（冻结、解冻、止付等），余额未变，不是收付"
INSTRUCTION_REASON = "受理回执，只是指令受理，不作为已过账资金；保留为指令观察"
NOTED_REASON = "原文写有冻结、圈存、预授权等字样，余额未能核对本行是否动账，已照常计入"
TYPED_REASON = "交易类型整格写明冻结、解冻、预授权或额度调整，表中没有余额和收付标志可核对本行是否动账，未计入"
CONFLICTING_REASON = "交易状态一列写成功、一列写失败，余额未能核对本行是否动账，已照常计入"
UNKNOWN_REASON = "交易状态的写法不能认定成功或失败，已照常计入"
UNREAD_WORD_REASON = "原第 {word} 行另有一列写有撤销字样，与原第 {other} 行同户同额、收付相反；原表没有写明哪一笔被撤销，两行已照常计入"
UNREAD_REVERSAL_REASON = "本行另有一列写有冲正或撤销字样，该列的表头没有写明是摘要或冲正标志；看不出是哪一笔被冲正，已照常计入"
SENTENCE_REASON = "本行的附言或用途里写有冲正或撤销字样，但不是银行写的冲正标记；看不出是这一笔被冲正，还是付款人说的别的事，已照常计入"
LOST_REMARK_REASON = "本行在表头名称不明的一列里写有冲正或撤销字样，该列在上一段表头下是摘要或冲正标志；看不出本行是否已被撤销，已照常计入"
ANOTHER_TABLE_REASON = "本行起可能是另一张表的内容；看不出这一段各行是否仍按第 {head} 行的表头排列，暂未计入；同表还有这种情形的行一并待核"
CONFLICTING_STANDING = "同一行的状态列一列写成功、一列写失败，前后余额显示本行没有动账，按失败不计入"
REFUSED_REASON = "本列问是否成功，本行写 2 或 02，即未成功，余额也没有显示动账，不计入"
STANDING_REASON = "交易状态的写法不能认定成功或失败，前后余额显示本行没有动账"


def _plain(text):
    return reversal_spelling.read(_folded(text))


@functools.lru_cache(4096)
def _folded(text):
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", text or "")).lower().translate(_SIMPLIFIED)


def _bare(name, plain=lambda bracket: True):
    return re.sub(r"[_\-?？:：]", "", _BRACKET.sub(lambda match: "" if plain(match[0][1:-1]) else match[0], _folded(name)))


def _listed(bracket):
    """Whether a heading's bracket only gives its form, its answers or its values (必填, 是/否, 0成功1失败)."""
    return bool(_FORM.fullmatch(bracket) or not _OTHER_VALUE.search(bracket) and (
        len(_VALUE.findall(bracket)) > 1 or _VALUE.search(bracket) and _LISTED.search(bracket)))


@functools.lru_cache(4096)
def _heading(name):
    """A heading without the brackets that list its values. Any other says what it is about: 状态(账户), 是否到账(实时)."""
    return _bare(name, _listed)


@functools.lru_cache(4096)
def _unsure(name):
    """The heading without its brackets where one of them leaves open whether it tells of the transaction: 是否到账(实时),
    处理结果(投诉), 状态(冲正成功/冲正失败). None where none does, or where one names something else (状态(账户))."""
    brackets = [bracket[1:-1] for bracket in _BRACKET.findall(_folded(name)) if not _listed(bracket[1:-1])]
    if not brackets or any(_OTHER_SUBJECT.search(bracket) and not _VALUE.search(bracket) for bracket in brackets):
        return None
    bare = _bare(name)
    return bare if outcome_heading(bare) == "state" else None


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
    cell that names the transaction does. Under one that may be of the transaction (是否到账(实时)) all that does not
    say it went through is asked about."""
    if _unsure(heading):
        return status([(_unsure(heading), text, "state")]) != "counted"
    return bool(len(text) <= 5 or _HAN.search(text) or _english(text)) and _told(_heading(heading), text)


_WORDS_ONLY = {"记录状态": "交易状态", "交易记录状态": "交易状态", "success_flag": "是否成功", "txn_status": "交易状态", "trans_status": "交易状态",
               "trade_status": "交易状态", "result": "交易结果"}


@functools.lru_cache(4096)
def _reported_name(heading):
    return _WORDS_ONLY.get(unicodedata.normalize("NFKC", heading or "").strip().lower().replace(" ", "_"))


def requires_reported_outcomes(heading):
    """Whether the ordinary grammar alone defines the outcome role of this heading."""
    return table_structure_reading.reported_outcomes() and _reported_name(heading) is not None


def reported_success_question(heading):
    """Only the named transaction flag, never a substring or an unrelated success."""
    return table_structure_reading.reported_outcomes() and _reported_name(heading) == "是否成功"


def reported_heading(heading, text):
    """Return the outcome meaning only for a word or a named yes/no answer.

    The journal and row questions keep the printed heading. A coded value
    requires its own codebook. Older readings passed the printed name into
    the second status check, even for an answer to 是否成功.
    """
    name = _reported_name(heading)
    if not name:
        return None
    current = table_structure_reading.reported_outcomes()
    word = _plain(text)
    # Full-width digits are still codes. A named Y/N answer needs no dictionary.
    if _CODE.fullmatch(word if current else text.strip()) and not (name == "是否成功" and word in YES | NO):
        return None
    failed = status([(name, text, "state")]) == "not_happened"
    if not current:
        return heading if failed else None
    return name if failed or _told_success(name, word, "state") else None


def plain_word(heading, text):
    """The field projection must defer every recognized reported outcome."""
    return "state" if reported_heading(heading, text) else None


def record_letter(heading, text):
    """Whether 记录状态 or 交易记录状态 writes the bare letter F or E, which a system may mean as failed or in error and which proves
    neither: the row counts and is asked about, as any status without its codebook."""
    return _heading(heading) in {"记录状态", "交易记录状态"} and _plain(text) in {"f", "e"}


def _english(text):
    return _ENGLISH.search(_CAMEL.sub(" ", unicodedata.normalize("NFKC", text)))


def _told(name, text):
    # Both the status value and the scoped claim depend on this reading.
    return _told_as(name, text, table_structure_reading.reversal_words())


@functools.lru_cache(8192)
def _told_as(name, text, spelling):
    from .source_posting_scope import _claims

    value = reversal_spelling.plain(_folded(text)) if spelling else _folded(text)
    if _ASKS_VOID.fullmatch(name) and value in YES | {"1", "01"} or _ASKS_VALID.fullmatch(name) and value in NO | {"无效", "0", "00"}:
        return True
    if any(kind != "positive" for *_, kind in _claims(text, 0, statement_field=False, mention=False, identifiers=False)):
        return True
    said = _DENIED.sub("", without_denials(value))
    if not said or _OTHER_SUBJECT.search(name) and not re.match(
            f"(?:[0-9a-z]{{1,12}}[-:：])?{_OWN}{_DEED}|本笔|该笔|此笔|本次", said):
        return False
    against, failed = _ADVERSE.search(said), _english(text)
    if _TYPE_HEADING.fullmatch(name) and not said.startswith(("本笔", "该笔", "此笔", "本次")):
        against = _TYPE_FAILED.search(said) or _stated_failure(said) not in {None, "returned"}
        failed = failed and not re.search("[a-z]", failed.string[failed.end():], re.I)
    return bool(value in NOT_HAPPENED or against or failed or _NOT_DONE.fullmatch(said)
                or _WITHDRAWN.fullmatch(said) and said not in {"撤销", "撤消"})


def code(heading, text):
    """Whether a status cell holds a code, which says nothing without its codebook. Under a heading that asks
    (是否失败) it is an answer. Under one that may be of something else every answer is one."""
    if _unsure(heading):
        return True
    heading = _heading(heading)
    return bool(_CODE.fullmatch((text or "").strip())) and not (
        _ASKS_FAILURE.fullmatch(heading) or _ASKS_SUCCESS.fullmatch(heading))


def receipt_material(texts):
    """Whether a sheet is a receipt (回执, 不作为…到账依据)."""
    return any(isinstance(text, str) and _RECEIPT.search(text) for text in texts)


# Codes a bank's system leaves in 交易状态 without saying what they mean.
_UNEXPLAINED = frozenset(("i", "a"))
_RESULT = (r"(?:交易)?(?:成功|失败|正常|异常|有效|无效|已|未|撤销|作废|冲正|处理|受理|取消|关闭|入账|记账|退回|退票|冻结|抹账|中止|待|完成|拒绝|接受|挂|初始|(?:inactive|active|fail|success|pending))")
_EXPLAINED = re.compile(
    rf"(?<![A-Za-z0-9])[IA]\s*(?:[/、,]\s*[A-Z]\s*)?(?:分别)?(?:[:=]|表示|代表|为|是)\s*\S"
    rf"|(?<![A-Za-z0-9\u4e00-\u9fff])[IA][\s\-(|]*{_RESULT}|(?:成功|失败|正常|无效|作废)[\s\-(:|]*[IA](?![A-Za-z0-9\u4e00-\u9fff])", re.I)
_QUOTES = re.compile(r"[\"'“”‘’「」]")


def unexplained(text):
    """Whether a status cell writes I or A and nothing else."""
    return _plain(text) in _UNEXPLAINED


def explains_codes(texts):
    """Whether a heading or a note says what the status codes I and A mean (I：失败, “I”表示失败, 失败(I))."""
    return any(isinstance(text, str) and len(text) > 1 and ("I" in text or "A" in text or not text.isascii() or "i" in text or "a" in text)
               and _EXPLAINED.search(_QUOTES.sub("", reversal_spelling.read(unicodedata.normalize("NFKC", text)))) for text in texts)


def status(values, *, receipt=False):
    """'counted', 'not_happened', 'conflicting', 'instruction', 'unknown' or None (no status cell).

    'conflicting': one column writes a failure and another a success; the balances tell (user ruling of 2026-12-24).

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
    readings, succeeded = set(), False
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
                         or kind == "reply" and told_failure(heading, text) else "counted")
        elif kind == "other":
            readings.add("unknown")
        elif value in COUNTED or _REFUNDED.match(value) or kind in {"code", "unknown_code", "literal"} and value in {"1", "01"}:
            readings.add("counted")
        elif _NOT_FAILED.fullmatch(value) or _NONE_FAILED.fullmatch(value):
            readings.add("counted")
        elif _failed(value) and (_ANOTHER.search(value) or moved_after_failure(value)):
            readings.add("unknown")
        elif value in NOT_HAPPENED or _NOT_DONE.fullmatch(value) or _WITHDRAWN.fullmatch(value) or _failed(value):
            readings.add("not_happened")
        elif _DONE.fullmatch(value):
            readings.add("counted")
        elif _ASKS_SUCCESS.fullmatch(heading) and value in YES | NO | {"1", "01"}:
            readings.add("not_happened" if value in NO else "counted")
        elif _ASKS_FAILURE.fullmatch(heading) and value in YES | NO | {"1", "01", "0", "00", "2", "02"}:
            readings.add("not_happened" if value in YES | {"1", "01"} else "counted")
        elif value in ACCEPTED_ONLY:
            readings.add("instruction" if receipt else "unknown")
        else:
            readings.add("unknown")
        succeeded = succeeded or _told_success(heading, value, kind)
    if "not_happened" in readings and succeeded:
        return "conflicting"
    return next(reading for reading in ("not_happened", "instruction", "unknown", "counted") if reading in readings)


def success_code(values):
    """"yes" or "no" where a column that asks whether the transaction succeeded answers with a code (1 or 01, 2 or 02),
    else None. A "no" stands only where the same column writes a "yes" elsewhere (table_amount_sign.decide) and no
    other cell of the row records a success."""
    codes = [_success_code(*cell[:2]) for cell in values]
    if "no" in codes:
        return None if any(_told_success(_heading(heading), _plain(text), kind[0] if kind else "") for heading, text, *kind in values) else "no"
    return "yes" if "yes" in codes else None


@functools.lru_cache(8192)
def _success_code(heading, text):
    # A heading that lists its codes (1成功 2处理中) says itself what a 2 is.
    listed, heading, value = _folded(heading), _heading(heading), _folded(text)
    if "2" in listed and not re.search("2[^0-9]{0,3}(?:失败|未成功|不成功|否)", listed):
        return None
    if value not in {"1", "01", "2", "02"} or "成功" not in heading or not _ASKS_SUCCESS.fullmatch(heading):
        return None
    return "yes" if value in {"1", "01"} else "no"


def _told_success(heading, value, kind):
    """Whether a status cell writes that its transaction went through, a code or more words beside it or not
    (交易成功(00), 交易成功，已入账). A blank, a bare posting code, 已处理, a refund and 是否拒付 answered 否 do not."""
    if kind in {"code", "unknown_code", "literal"} and value in {"1", "01"} or _POSTED_FLAG.fullmatch(heading) and value in YES:
        return True
    if kind == "other" or _ANOTHER.search(value) or _failed(value):
        return False
    if _NORMAL.fullmatch(value):
        return True
    # Behind another act a bare 成功 is that act's (退款:成功); 交易成功 names its own wherever it stands.
    place = 0
    for part in _PARTS.split(value):
        place = value.index(part, place)
        after = value[place + len(part):]
        if _WENT_THROUGH.fullmatch(part) and not _ANSWERED_NO.match(after):
            before = _NOT_BACK.sub("", value[:place])
            if _NAMED_SUCCESS.fullmatch(part) or not _WENT_BACK.search(before) and not (
                    _BARE_SUCCESS.fullmatch(part) and _STEP.search(before)):
                return True
        place += len(part)
    if kind in {"reason", "reply"}:
        return False
    return bool(_ASKS_SUCCESS.fullmatch(heading) and value in YES | {"1", "01"}
                or _ASKS_FAILURE.fullmatch(heading) and "拒付" not in heading and value in NO | {"0", "00"})


def without_denials(text):
    """An outcome cell without its words that deny a failure (未失败, 失败：无) or name a failed cancellation (撤销失败)."""
    return _CANCEL_FAILED.sub("", _NOT_FAILED.sub("", _NONE_FAILED.sub("", text)))


def _failed(value):
    """Whether a status cell writes a failure of its own transaction."""
    return bool(_FAILED.search(without_denials(value)))


def moved_after_failure(text):
    """Whether an outcome cell writes a failure and money that moved after it (付款失败，款项退回): it withholds nothing by
    itself, status() has the row counted and asked about."""
    value = _plain(text)
    return _failed(value) and _moved_after(value[_FAILED.search(value).end():])


def _stated_failure(value):
    """What a cell that opens with a failure of its transaction records: "failed" where all it adds is why (交易失败:余额不足)
    or a code; "returned" for a movement named so (代付失败退回); "blank" where a reason was to follow (交易失败：-); "open"
    where any other words follow (付款失败，款项退回; 付款失败冲正); None for any other cell."""
    match = _FAILURE.fullmatch(value)
    if match is None or not _failed(value):
        return None
    rest = match["rest"]
    if re.fullmatch("退[回款汇票]{0,3}|返还", rest):
        return "returned"
    if _NO_WORD.fullmatch(rest):
        return "blank"
    return "failed" if all(map(_says_why, filter(None, _PARTS.split(rest)))) else "open"


def _says_why(part):
    return bool(_CODED.fullmatch(part) or _PROMPT.fullmatch(part)
                or (_REASON.search(part) or _STILL.search(part)) and not _MOVED.search(_unmoved(part)))


def _moved_after(rest):
    """Whether the words behind a failure tell of a movement after it."""
    return any(_MOVED.search(_unmoved(part)) for part in _PARTS.split(rest) if part and not _PROMPT.fullmatch(part))


def _unmoved(part):
    left = _STILL.sub("", part)
    return _WHOSE.sub("", left) if _REASON.search(part) else left


def limit_label(text):
    """Whether a cell of the bank's own type column is a hold and nothing else (司法冻结, 预授权撤销).

    "limit" where the type says that no money moves, "load" for 圈存, which may
    also be a payment out of the account into a card, else None."""
    text = reversal_spelling.read(text)
    if not _HOLD_TYPE.fullmatch(text):
        return None
    return "load" if "圈存" in text else "limit"


def action(text):
    """'payment', 'hold', 'unclear' or None for the row's business action text."""
    text = _NO_HOLD.sub(" ", reversal_spelling.read(text))
    if any(word in text for word in PAYMENT_ACTIONS):
        return "payment"
    if any(word in text for word in HOLD_ACTIONS):
        return "hold"
    if any(word in text for word in UNCLEAR_ACTIONS):
        return "unclear"
    return None
