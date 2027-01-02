"""Every part of a question that limits the result is found again in a search behind the answer, or the answer says so first.

The question is taken apart into its conditions: the time, the people and who is left out, the amount, the way the money went,
the currency, the summary, the order and how it is grouped. What is left is set against a list of words that limit nothing.
Whatever is not on it, 出差时 or 平均, is named, so that a word nobody foresaw does not pass in silence either. Where no search
kept to all that is read, the program makes one by itself. A result that kept to less never stands as the answer.
"""
from dataclasses import dataclass, field
from decimal import Decimal
import re
import unicodedata

from . import canvas_asked, canvas_dates, canvas_guard, canvas_hours, canvas_limits, canvas_named, canvas_scope, canvas_sums

_PERSON, _REMARK = 0xE000, 0xE800  # The names and the summaries of the books, one letter each.
N, S = "[\ue000-\ue7ff]", "[\ue800-\uefff]"
GAP = "\uf000"  # Where a condition was read.
_STOP = "，,。.？?！!；;：:、"
_OWN = "(?:他们|她们|他|她|我们|咱们|咱|我方|我|本方|本人|本案|这个人|此人)"

# These say nothing of which payments are meant. 公司, 个人 and 单位 do, unless one is asked for (哪家公司) or pointed at (那个人).


def _spelled(shape):
    """Every word that a shape with 了? and [号户] stands for. The longest is tried first, so that 分别 is not read as 分."""
    if match := re.search(r"\[([^]]+)\]|(.)\?", shape):
        return [one for each in (match[1] or [match[2], ""]) for one in _spelled(shape[:match.start()] + each + shape[match.end():])]
    return [shape]


_PLAIN = re.compile("|".join(sorted((word for shape in (
    "请问|请|麻烦|帮忙|帮我|帮|给我|替我|我想知道|我想看看?|我想问|我想查|想知道|想看看?|想问一?下?|想查|我要看?|告诉我|能不能|能否|可以|可不可以|查一?下|查查|查到|查出来?|查询|查看|查|看一?下|看一?看|看|找一?下|找出来?|找到|找|列一?下|列出来?|列个?表?|"
    "数一?下|数数|算一?下|算算|算出来?|算|统计一?下|统计|汇总一?下|汇总|说一?下|说说|讲讲|了解一?下|核对一?下|核实一?下|确认一?下|显示|展示|导出|整理|理一?下|梳理|整个儿?|"
    "有没有过?|有没|有无|是不是|是否|会不会|对不对|对吗|对吧|没有吗|吗|么|呢|吧|啊|呀|嘛|哈|哦|喂|你好|您好|谢谢|多谢|"
    "一共|总共|共计|合计|总计|累计|加起来|加在一起|加一起|统共|拢共|总数|总额|总金额|总和|总的|总|共|全部|所有|全都|都|各自|各是|各有|各|分别|"
    "多少钱|多少笔|多少次|多少|几多|几笔|几次|几个|几条|几家|几回|哪几笔|哪几个|哪几家|哪几次|哪些笔|哪些|哪笔|哪一笔|哪次|哪一次|哪天|哪一天|哪日|哪个|哪位|哪家|哪里|哪儿|哪|什么时候|什么时间|啥时候|啥时|何时|什么人|什么|啥|"
    "先生|女士|小姐|师傅|谁谁|谁|哪个人|哪些人|具体|详细|明细|清单|列表|情况|详情|记录|信息|内容|数据|"
    "流水账?|账单|账目|账本|账上|账|帐|交易|转账|付款|收款|汇款|打款|支付|支出|收入|进账|出账|入账|付出|付了|付过|转出|转入|汇出|汇入|打出|打入|流出|流入|花费|花销|开销|开支|花|给出|拿出|拿到|得到|"
    "付|收|转|汇|打|给|交|支|掏|还|退|借|欠|出|进|来|去|到|往来|来往|往|资金|款项|款子|款|钱|金额|数额|数目|币种|货币|数|笔|次|条|项|元|块|"
    "收款方|付款方|收款人|付款人|收款账[号户]|付款账[号户]|对方|对手方?|户名|名字|姓名|账号|帐号|账户|帐户|银行卡|卡|方|"
    "哪家公司|哪些公司|哪[个家]公司|哪个单位|哪些单位|什么公司|什么单位|几个人|几家公司|几个公司|多少人|多少家公司|多少个?公司|多少个人|多少家|每个人|每家公司|各个?公司|各家公司|各人|各家|每家|人名|[两三]家|[两三]个人|往来单位|往来公司|到现在为止|到目前为止|目前为止|至今为止|从[那这]以来|有人|这个|那个|这些|这|该|本方|本人|本案|案子里?|案件|案里|全案|他|她|我们|我|名下|手里|手上|手头|那边|那里|那儿|那|"
    "一直以来|一直|从头到尾|所有时间|全部时间|从来|历史上|至今|到现在|目前为?止?|曾经|已经|已|过|了|着|的话|的|地|得|之间|期间|里面|里头|里|内|中|当中|上|在|于|是|为|有|也|又|就|还有|还|另外|此外|以及|和|及|与|跟|或者?|或是|还是|"
    "发生|存在|出现|涉及|相关|有关|关于|对于|对|把|将|从|按照?|一笔|一个|一下|一|些|个|位|名|份|号|日|天|时间|日期|时候|时|这天|那天|这段时间|那段时间|"
    "单笔|到底|究竟|实际上?|真的|其实|分开|列|写着?|写的|写明|摘要|备注|附言|用途|原件|原文|原始|文件|行|位置|在哪|"
    "excel|表格|表|画布上?|图上|哪种|哪类|种|类|样|结果|答案|问题|问|知道|需要|要|想|行不行|的时候|来着|多|几|"
    "只要|只看|只算|其中|的人|而且|向|朝|被|由|来自|他们|她们|它|同|先|如果|分一下|来来往往|并且?|且|另|等|等等|之类|属于|算是|叫做|所|收支|进出|"
    "多少|有多少|说|别人|人家|往外|动过|拉出来|拉一下|名目|算上|算在里面|进项|出项|收回来?|回来|哪回|那回|回款|返款|晚上几点|早上几点|几点钟?|几号|几月|不管|不论|无论|大伙|包括|包含|在内|给我们|给咱们?|咱们?|对外|这边|户头|讲下|两个|时段|那张|儿|你先|全|方面|排一下|过目|列示|列明|列举|开列|逐笔|逐一|调取|调出来|挑出来?|拎出来?|揪出来|查明|查实|指出来?|核一下|核一核|念一下|报一下|报一报|报个数|说个数|"
    "顺便|顺带|烦请|烦您|劳驾|有劳|请予说明|嗯+|瞅瞅|瞅一?下|瞧瞧|瞧一?下|扒一扒|扒一?下|翻一翻|翻一?下|盯一眼|动静|动账|若干|任何|凡是|看一眼|做成|制成|做个表|我记得|一览|直接答|直接说|简短点?|结论|一起看|带有?|含有?|字样?|").split("|") for word in _spelled(shape) if word), key=len, reverse=True)), re.I)

_COINS = canvas_scope.COINS
_HELD = {ord("一"): "\uf001", **{ord(one): "几" for one in "二两三四五六七八九十百千万亿零0123456789,."}}  # Looked at, and no amount.
_BESIDE = re.compile(r"的?(?:[前后][一二两三四五六七八九十几\d]*(?:个?[天日周月年])?|次日|翌日|第二天|隔天|隔日|往[前后]|前后|左右|上下|以?外|之外|除外|不算|[初底末半])")
_BEFORE = re.compile("(?:不是|不在|不含|不算|除了?|非|早于|晚于|先于|过了?|没到|不到|临近|接近|(?<!收)到|(?<!截)至)$")
_NAMED = [re.compile(shape) for shape in (
    r"(?:[去前]年|上个?月|上周)的?(?:这|那|同一?)个?(?:时候|时期|时段|会儿|期|[天日])", rf"(?:银行)?[卡账帐户]号码?是?多少", rf"[只仅][^{_STOP}\d]{{0,6}}[一两几二三四五六七八九\d]+[笔次](?!以上)", rf"(?:当[天日]|同一?[天日])[^{_STOP}]{{0,4}}(?:当[天日]|同一?[天日])[^{_STOP}]?|同一[天日]",
    rf"(?:进|收)[^{_STOP}{N[1:-1]}]{{0,2}}又[^{_STOP}{N[1:-1]}]{{0,3}}(?:出|付|转)[去走]?|(?:出|付)[^{_STOP}{N[1:-1]}]{{0,2}}又[^{_STOP}{N[1:-1]}]{{0,3}}(?:进|收|回)来?", "[剩余]下?(?!额)",
    rf"最[多少大小高低][^{_STOP}]{{0,4}}哪一?(?:[天日周]|个?月)|哪一?(?:[天日周]|个?月)[^{_STOP}]{{0,8}}最[多少大小高低]",
    rf"(?<=[^{_STOP}])同时(?=[动付转收发出进有])")]  # Each limits, and no search has it.
_COIN = canvas_scope.COIN
_NUMBER = r"(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?[百千万亿]{0,2}|[一二两三四五六七八九十百千万零]+)"
_UNIT = r"(?:元|块钱?|人民币|美元|美金|港币|港元|欧元)"
_VALUE = rf"(?<![\d.,一二两三四五六七八九十百千万亿几数半零]){_NUMBER}{_UNIT}?(?![一二三四五六七八九十百千万亿\d多来几]|[笔次条个天年月日号点分人家周名岁%倍成毛角])"
_LIMITS = [(kind, re.compile(shape)) for kind, shape in (
    ("between", rf"(?:在|从)?(?P<low>{_NUMBER}{_UNIT}?)(?:到|至|~|-|—+)(?P<high>{_NUMBER}{_UNIT}?)(?![\d笔次条个天年月日号点])(?:之间|以内|之内|的范围)?"),
    ("at_most", rf"(?:不超过|没超过|不高于|不多于|不大于|至多|最多不?超?过?|<=|≤)(?P<value>{_VALUE})|(?P<value2>{_VALUE})(?:及|或|或者|和|包括)?(?:以下|以内|之内|之下)"),
    ("at_least", rf"(?:不低于|不少于|不小于|不下于|不下|至少|起码|最少|>=|≥)(?P<value>{_VALUE})|(?P<value2>{_VALUE})(?:及|或|或者|和|包括)?(?:以上|之上|往上|起步)"),
    ("over", rf"(?:超过了?|大于|高于|多于|超出|(?<![付收转打汇给退还借交花进出])过|破了?|上了?|>)(?P<value>{_VALUE})"),
    ("under", rf"(?:不到|不足|低于|少于|小于|没到|不满|<)(?P<value>{_VALUE})"),
    ("exact", rf"(?P<near>(?:[上破超近达满够约到差比不没]|(?<![付收转打汇给退还借交花进出])过)[了过到]?)?(?:正好|刚好|整整|就是|等于|恰好|金额[是为])*(?P<value>{_VALUE})整?(?P<about>左右|上下|出头|多|来|不到)?(?:的|整)?"))]
_SUM = re.compile(r"(?:一共|总共|合计|总计|累计|加起来|共|总额)[^，,。]{0,3}$")

_K = "[0-9]{1,2}|[一二两三四五六七八九十]{1,2}"
_ORDER = [(order, re.compile(shape)) for order, shape in (
    (None, rf"第(?!一[笔次条])(?:{_K})(?:[大小高低多早晚]|[笔次条])的?|倒数(?!第?一[笔次条])第?(?:{_K})?(?:[笔次条])?|第[二三四五六七八九]|排名?第(?!前)(?:{_K})?|排名(?!第?前)|次[大高]"),
    ("金额从大到小", rf"(?:金额|数额|单笔)?(?:最[大高]|最多(?=的?[那这]?(?:{_K})?[笔次])|(?<=[笔次])最多|最贵)的?(?:一次性)?(?:头|前)?(?:的?[那这]?(?P<k>{_K})?[笔次条])?|(?:金额|数额)(?:排名?第?|从大到小|最大的?)?前(?P<k2>{_K})(?:[笔名位条]|大)?|前(?P<k3>{_K})大(?:的?[笔])?|从大到小"),
    ("金额从小到大", rf"(?:金额|数额|单笔)?(?:最[小低]|最少(?=的?[那这]?(?:{_K})?[笔次]))的?(?:的?[那这]?(?P<k>{_K})?[笔次条])?|从小到大"),
    ("时间从晚到早", rf"(?:时间)?(?:最近|最后|最晚|最新|末)(?:的?[那这]?(?P<k>{_K})?[笔次条回]|(?=[付收转打汇给](?!.*[^笔次]几[笔次])))|倒数第?一[笔次条]|(?:按?时间)?倒着排?|(?:时间)?从[晚近新]到[早远旧]|倒序|最晚|最新"),
    ("时间从早到晚", rf"(?:时间)?(?:最早|最初|最先|最开始|开头|头)的?(?P<k>{_K})?[笔次条回]|第一[笔次条回]|首[笔次]|(?:开头|头|前|首)(?P<k2>{_K})[笔次条回]|最早|最初|最先|(?:时间)?从[早远旧]到[晚近新]|按时间(?:先后)?(?:顺序|排序?|排列)?|先后顺序"))]
_VAGUE = re.compile(r"[大小巨高低]额|[大小]笔|[几数][十百千万]|[十百千万]多|[一二两三四五六七八九]{2}[百千万]|左右|上下|出头|比?较[高大低小]")  # An amount without a figure.
# A verb that moves money one way, though who moved it could not be read: 打到某某账上, 某某借走了.
_MOVES = re.compile(rf"[付转打汇交退借给收](?:[了过到走]|给)|还(?={_OWN})")
_PART = "上中下内位次数时日号份名项元条块类笔"
_MONEY = re.compile("付|收|汇|打|支|掏|还|退|借|欠|交|来|去|来自|被|由|向|朝|付[出了过]|打[出入]|汇[出入]|转[出入]|流[出入]|付款|收款|支付|支出|收入|[进出入]账|付款方|收款方|付款人|收款人|花|花费|花销|开销|开支|给出|拿[出到]|得到|往外|进项|出项|[退还收]回来?|[回返]款|给我们|给咱们?|给")
_RETURNED = re.compile("(?:同样|同等|相同|一样|同一|等额|同额)(?:的?(?:金额|数额|数|钱))?(?:一[出进]一[进出]|往返|[又再]?.{0,4}(?:转|打|收|退|还)[进回来]+)|一[出进]一[进出]|原路(?:退回|返回)|同额往返")
_PURPOSE = re.compile(rf"借(?![记方助])[给出款钱]?|归还|偿还|退还|(?<![退归偿])还(?=[款钱清债账贷]|{_OWN}(?:多少|几|的|了|过|[^{_STOP}]{{0,3}}[钱吗没])|过[^{_STOP}]{{0,3}}[钱款]|了?[回]|了(?!解)|给(?!过|[^{_STOP}]*[付转打汇]))[款钱]?|退(?!休)[款回]?|欠")
_BY = [("月份", re.compile("每个?月|哪个?月|哪一个月|几月份?|各个?月|按月份?|分月|逐月|月月")), ("摘要", re.compile("按(?:摘要|用途)|每种用途|各(?:项|种)用途|哪(?:种|类|项)用途")),
       ("对方", re.compile("按对方|按人|每个(?:人|对方|公司)|各(?:个)?(?:对方|公司|人)|每家|每人|各家|分人|(?:谁|哪[个家位]人?|哪些人)(?=.*最多)|最多的?(?:是|人|对方|公司)"))]
_WHOLE = re.compile("全案|本案全部|整个案|一直以来|从头到尾|所有时间|全部时间|历史上|占|比例|平时")

_OUT = re.compile(rf"付(?!款?[方人])|转(?![入进账])|汇(?![入])|花|支出|开销|开支|花费|出账|流出|打(?=给|出|过去|了|过|款|钱)|掏|交(?!易)|(?<![退归])还(?=[款钱]|过|了(?!解)|{_OWN}(?:多少|几|[^{_STOP}]{{0,3}}钱|[吗没$]))|出(?!来|现|入|处|错)|(?<!查)给(?!我[看查])|借出|还给|退给")
_IN = re.compile(r"收(?!款?[方人]|据)|入账|进账|(?<!收)进(?!行|出)|转[入进]|汇[入进]|打[进来]|到账|进来|[退还收]了?回|[回返]款|回笼|[付转打汇](?:了|过)?[钱款]?[回过]来|流入|拿到|得到|[付转打汇]过?来")
_SIDE_NAMES = re.compile("[收付]款?(?:方|人|账[号户]|单位)|对方|支付宝")
_TO_ME = rf"{_OWN}(?![看查列说找导算统数理排整讲弄拉调核做写发]|过[一目]|汇总)"

_NOT = canvas_asked._EXCLUDE
_IDENTIFIER = re.compile(r"(?<![A-Za-z0-9_-])\d{1,60}(?![A-Za-z0-9_-])")
_ITEM = rf"(?:{_OWN}?[付转打汇]?[给和跟]?)(?P<items>[^{_STOP}]+?)"
_EXCEPT = [re.compile(shape) for shape in (
    rf"(?:{_NOT}){_ITEM}(?:以外|之外|(?<![往对])外)(?:的|，|,)?", rf"(?:{_NOT}){_ITEM}(?:的话|(?:的|那[几些]?笔的?)?(?=[{_STOP}]|还|其他|其它|别的|剩|$))",
    rf"(?P<items>(?:{N}|{S})(?:[、和及与跟](?:{N}|{S}))*)(?:的)?(?:以外|之外|除外|不算在?内?|不计|不要|不含)(?:的)?", rf"(?:{_NOT})(?P<items>(?:{N}|{S})(?:[、和及与跟](?:{N}|{S}))*)的?")]
_PART_OF_DAY = re.compile("凌晨|清晨|大清早|一大早|早上|早晨|上午|中午|下午|傍晚|晚上|夜里|夜间|深夜|半夜|白天|大半夜")


@dataclass
class Condition:
    kind: str
    words: str
    fits: object  # Whether a search kept to it.
    fill: dict = field(default_factory=dict)  # What the program's own search has for it.
    names: tuple = ()
    remarks: tuple = ()


@dataclass
class Ask:
    held: dict = field(default_factory=dict)  # {kind: [conditions, any of which will do]}
    unread: list = field(default_factory=list)
    alone: bool = True  # Whether it can be searched as it stands.
    numbers: bool = False
    either: bool = False  # Which way is not sure.
    combined: bool = False  # An explicit total of both sides for the same named party.
    verb: str = ""

    def add(self, one):
        self.held.setdefault(one.kind, []).append(one)


def books(facts, names, remarks, db):
    """Keeps the names and summaries of the books that the question may mean. `names`: [(name, whether it is the case's own)]"""
    question = canvas_asked.book_words(facts)
    claims = list(canvas_asked.accounts(question))
    plain = _even(canvas_asked.without_accounts(question) if claims else question)[:300]
    parts = {plain[at:at + size] for size in range(2, 21) for at in range(len(plain) - size + 1)}
    own, found = {name for name, mine in names if mine}, {}
    for name, _ in names:
        if len(name) > 1 and _even(name) in plain:
            found.setdefault(_even(name), {name})
    for name, _ in names:
        text = _even(name)
        if text in found:
            continue
        near = {text[at:at + size] for size in range(2, len(text)) for at in range(len(text) - size + 1)} & parts
        for one in near:
            if len(re.sub(_COMMON, "", one)) and re.search("[\u4e00-\u9fffA-Za-z]", one) and _PLAIN.sub("", one) and not any(one in full for full in found if found[full] == {full}):
                found.setdefault(one, set()).add(name)
    longest = {word: called for word, called in found.items() if not re.fullmatch("(?:周|星期|礼拜)[一二三四五六日天]", word) and len(called) <= 3 and not any(word != other and word in other and len(more) <= 3 for other, more in found.items())}
    facts.known = {word: sorted(called) for word, called in longest.items()}
    # An exclusion may name the account itself. Keep the printed digits (including leading
    # zeros) instead of treating them as an amount or expanding them to a merchant name.
    if re.search(rf"{_NOT}|以外|之外", plain):
        for match in _IDENTIFIER.finditer(plain):
            if (not any(match[0] in word for word in facts.known) and canvas_sums.account_number(match[0])
                    and canvas_sums.identifiers(db, match[0])):
                facts.known[match[0]] = [match[0]]
    # With just the explicit accounts, the direction is settled before Office
    # looks for names. A withdrawn account will not be in that name index.
    roles, issue = canvas_asked.account_scope(question)
    if roles and not issue and roles.keys() <= {"payer", "payee"} and not facts.known:
        facts.ways = {side: [value] for side, value in roles.items()}
        facts.objected.add("pair")
    if not claims and (holder := numbered_holder(facts)):
        side, name = holder
        facts.ways = {side: [name]}
        facts.objected.add("pair")
    for claim in claims:
        facts.known[_even(claim.words)] = [claim.value]
    facts.holders = own
    facts.remarks = [one for one in remarks if len(one) > 1]


def numbered_holder(facts):
    """Remove shared predicates before deciding what a negation beside a merchant modifies."""
    if len(facts.known) != 1 or not re.search(r"\d", next(iter(facts.known))):
        return None
    _, rest = scoped_words(facts)
    return canvas_named.numbered_holder(rest, facts.known)


_COMMON = re.compile("分店|总店|门店|分行|支行|分公司|超市|酒店|饭店|药店|有限|责任|股份|集团|公司|商行|贸易|物流|科技|实业|建材|咨询|代理|中心|经营部|工作室|服务|商贸|银行|支付|测试")


def _even(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))


def _spread(text):
    """五六月 as 5月、6月, 4到5月 as 4月到5月, and 5.12 as a day where it can be no amount."""
    text = re.sub(r"(?<![周期拜\d一二三四五六七八九十])([一二三四五六七八九])([一二三四五六七八九])月", lambda one: f"{one[1]}月、{one[2]}月", text)
    text = re.sub(r"[零〇一二三四五六七八九十]+(?=[年月日号]|[到至、和]?[一二三四五六七八九十]{1,2}月)", lambda one: canvas_dates._digits(one[0]), text)
    text = re.sub(r"(?<![\d.])(\d{1,2})([到至~\-、和及])(?=\d{1,2}月)", lambda one: f"{one[1]}月{one[2]}", text)
    text = re.sub(r"(\d{1,2})月(\d{1,2})([、和及])(?=\d{1,2}[日号])", lambda one: f"{one[1]}月{one[2]}日{one[3]}{one[1]}月", text)
    text = re.sub(r"(\d{1,2})月份?的?(?:头|前|开头)的?([0-9]{1,2}|[一二两三四五六七八九十]{1,3})[天日]", lambda one: f"{one[1]}月1日到{one[1]}月{canvas_dates._digits(one[2].replace('两', '二'))}日", text)
    text = re.sub(r"(?<!\d)(20\d\d)(\d\d)(\d\d)(?!\d)", r"\1-\2-\3", text)
    text = re.sub(r"(?<!\d)(20\d\d)[./](\d{1,2})[./](\d{1,2})(?!\d)", r"\1-\2-\3", text)
    return re.sub(r"(?<![\d.])(1[0-2]|0?[1-9])[./](3[01]|[12]\d|0?[1-9])(?![\d.%]|[百千万亿元块])[日号]?", lambda one: f"{int(one[1])}月{int(one[2])}日", text)


def _amount(text):
    text = re.sub(rf"{_UNIT}$", "", text or "").replace(",", "")
    if match := re.fullmatch(r"(\d+(?:\.\d+)?)([百千万亿]+)", text):
        value = Decimal(match[1])
        for unit in match[2]:
            value *= {"百": 100, "千": 1000, "万": 10_000, "亿": 100_000_000}[unit]
        return value
    return canvas_limits._value(text)


def _people(facts, names, value, words):
    if isinstance(value, canvas_sums.AccountNumber):
        def exact(one, side=None):
            return any(one.given.get(key) == value for key in ((side,) if side else ("payer", "payee", "party")))
        return Condition("people", words, exact, {"party": value})
    others = {*facts.parties, *facts.own} - {value, *names}  # 王五金 is not 王五 where the books have both.

    def fits(one, side=None):
        said = [str(one.given[key]) for key in ((side,) if side else ("payer", "payee", "party")) if key in one.given]
        # A number printed on another live account does not prove this
        # person's scope. Have the caller resolve it to the requested name
        # or ask for that name again, even when the number looks complete.
        return any(person == value or not person.isdecimal() and (
            value in person or any(person in name or name in person for name in names))
            for person in said if person and person != "本方" and person not in others)
    return Condition("people", words, fits, {"party": value})


def _days(facts, words, spans=None, weekly=None):
    low, high = (day.toordinal() for day in facts.books)
    if weekly is not None:
        held = frozenset(day.toordinal() for day in canvas_dates.on(weekly, spans or [tuple(facts.books)], *facts.books))
    else:
        held = canvas_hours.search({"when": spans}, facts.books).days

    def fits(one):
        if one.days is None:
            return spans is not None and weekly is None and any(a.toordinal() <= low and b.toordinal() >= high for a, b in spans)
        inside = {day for day in held if low <= day <= high}
        return (one.days == held or bool(inside) and {day for day in one.days if low <= day <= high} == inside) and (bool(held) or spans is not None and sorted(one.when) == sorted(spans))
    when = "" if spans is None else f"{spans[0][0]}至{spans[0][1]}" if spans[0][0] != spans[0][1] else f"{spans[0][0]}"
    return Condition("time", words, fits, {"when": (when + canvas_dates.week_words(weekly)) if weekly is not None else when} if spans is None or len(spans) == 1 else {}), held


def _their_money(text):
    """周二的钱给了谁 asks what they paid."""
    return re.search(rf"(?<![给向往到]){N}的(?:钱|款)[^{_STOP}]{{0,3}}(?:给|付|转|打|汇)(?:了|过|给)*(?:谁|哪)", text) and not re.search(_OWN, text)


def _way(text):
    """payer or payee, the side of the case's own accounts, both, None where the question names none, or '' where it is not sure."""
    text = re.sub("(?:帮|给|替)(?:我们?|咱们?)(?=[看查列说找导算统数理排整讲弄拉调核做写]|过[一目]|汇总)|(?:有没有|是不是)|[查列找导写算数]出来?(?!过)", "", _SIDE_NAMES.sub("", text))
    text = re.sub(f"{GAP}(?:的?(?:之间|期间|中间))?", "", text)
    if not re.search(f"{N}|给|{_OWN}", text):
        text = re.sub("转过[钱账款]", "", text)  # 4月9日转过钱吗 asks for both ways.
    out, back = bool(_OUT.search(text)), bool(_IN.search(text))
    if not out and not back and not re.search("进出|收支", text):
        return None
    if re.search("进出|收支|收付|付收", text):
        return "both"
    if re.search("往来|来往|双向|互相|相互|之间|谁[^，,。]{0,3}给(?:了|过)?谁", text):
        return "both" if out and back else None
    if _their_money(text):
        return "payee"
    who = rf"(?:{N}|谁|哪些?人|哪[家位]|哪个人|哪些公司|别人|人家)"
    verb = r"(?:付|转账?|打|汇款?|支付|还|退|借|交)(?:了|过|出去?|款|钱|回|来)*"
    to_me = re.search(rf"(?:{verb}|^|[^\u4e00-\u9fff]|{who}[^{_STOP}]{{0,6}})(?:给|向)(?:了|过)?{_TO_ME}", text) or re.search(rf"(?<![从由跟向找问]){_TO_ME}[^{_STOP}]{{0,4}}收", text) or re.search(rf"[付转打汇]过?来|{verb}{_TO_ME}", text)
    to_them = re.search(rf"(?:{verb})(?:给|向)(?:了|过)?{who}|(?:给|向|往){who}[^{_STOP}]{{0,8}}{verb}|(?:(?<![\u4e00-\u9fff])|(?<=[出款钱笔]))给了?{who}|{_OWN}[^{_STOP}]{{0,6}}给(?:了|过)?{who}|(?<![从由跟向找问]){who}(?!的)(?:(?!{_OWN})[^{_STOP}]){{0,6}}收|{verb}{N}(?!的)", text)
    from_them = re.search(rf"(?:来自|从|由|跟|向|找|问){who}[^{_STOP}]{{0,8}}(?:收|拿|要|进|得)|收(?:到|了|过)*{who}|(?<![从由跟向找问和与同]){who}(?!的)[^{_STOP}给]{{0,6}}{verb}(?!给(?!{_TO_ME}))", text)
    to_them = to_them or re.search(rf"{_OWN}(?:又|也|再|还|有|没有?|过|了)*(?:{verb}|给)[^{_STOP}]{{0,4}}(?:他|她|它|对方|人家)", text)
    if to_me and re.search(rf"(?:他|她|它)[^{_STOP}]{{0,4}}给(?:了|过)?(?:他|她|它)", text):
        return ""  # Of 他付给他的 nobody knows who is who.
    if to_them and to_me:
        return "both"
    if to_them and not to_me:
        return "payer" if not re.search(rf"{N}[^{_STOP}]{{0,6}}(?:{verb})给(?:了|过)?{who}", text) and not (back and not re.search(rf"{who}[^{_STOP}]{{0,6}}收", text)) else "" if not back else "both"
    if (to_me or from_them) and not to_them:
        rest = text if to_me else text[:from_them.start()] + text[from_them.end():]
        return "payee" if to_me or not (back and _OUT.search(rest)) else "both"
    if out and back:
        return "both"
    if not re.search(N, text) and re.search(rf"(?:付款|支出|出账|付出|转出|花|收款|收入|进账)[^{_STOP}]*(?:谁|哪)", text) and not re.search(rf"(?:谁|哪)[^{_STOP}]*(?:付款|支出|出账|付出|转出|花|收款|收入|进账)", text):
        return "payer" if out else "payee"  # Of 付款超过三万的对方有谁 it is the case that pays.
    if re.search(who, text):
        return ""
    return "payer" if out else "payee"


_GIVES, _GETS = re.compile(rf"[付转打汇交花掏还退出支借](?!款?[方人]|[入进](?!来)|易)|给"), re.compile(r"收(?!款?[方人]|据)|拿到|得到|进账|入账|到账")
_ROLE = re.compile(rf"(?P<who>{N}|{_OWN})(?:是|为|作为|当|做|在)(?:的)?(?P<side>[付收])款(?:方|人|账[号户])|(?P<side2>[付收])款(?:方|人|账[号户])(?:是|为|叫|写的是|名)?(?P<who2>{N}|{_OWN})")


def _again(text):
    """The way once more, read by who stands where alone. Where it differs from `_way`, neither is trusted."""
    if "被" in text or len({*re.findall(N, text)}) != 1:
        return None
    if _their_money(text):
        return "payee"
    if to := re.search(rf"(?:给|向|往)(?:了|过)?(?:(?P<them>{N})|(?P<me>{_TO_ME}))", text):
        return "payer" if to["them"] else "payee"
    if re.search(rf"(?:来自|从|由)的?{N}|(?:跟|向|找|问)的?{N}[^{_STOP}]*(?:收|拿|要|借)", text):
        return "payee"
    verb = min(filter(None, (_GIVES.search(text), _GETS.search(text))), key=lambda one: one.start(), default=None)
    if not verb:
        return None
    gives, before = verb.re is _GIVES, text[:verb.start()]
    them, me = re.search(N, before), re.search(_OWN, before)
    if them and me or not them and not me and not re.search(rf"^[^{_STOP}]{{0,4}}{N}", text[verb.end():]):
        return None
    if them and re.search(f"{N}的", before):
        return None
    return "payee" if (gives if them else not gives) else "payer"


def _ways(text):
    """Of each part by itself: 付过我们什么钱，我们又付过它什么钱 asks for both."""
    text = re.sub(rf"{_OWN}(?={N})", "", text)  # 他周二 is one person.
    text = re.sub(rf"(?<=[给向])(?:(?!{_OWN})[^{_STOP}的钱款了过给向付收转打汇来去]){{1,4}}(?={N})", "", text)  # 给供应商青石, 给周二吴三.
    text = re.sub(rf"从{_OWN}的?(?:这里|这儿|这边|这|那里|那儿|那边|账上|手里|手上)?", "", text)
    text = re.sub(f"({N})(?:[、,，和及与跟]{N})+", r"\1", text)
    text = re.sub(r"(谁|哪[个家位]人?|哪些人|什么人)(?:[给打转汇])过?(?:的|来的?|过来的?)(?=[?？,，]|$)", r"\1付过来", text)
    text = re.sub(rf"({N})(?:那边|那里|那儿)?(?:进来|还回来)(?=的)", r"\1付过来", text)
    if role := _ROLE.search(text):
        paying, them = (role["side"] or role["side2"]) == "付", bool(re.fullmatch(N, role["who"] or role["who2"]))
        return "payee" if paying == them else "payer"
    if re.search(rf"谁[^{_STOP}]{{0,3}}(?:付|交|出|掏|支付)过?的(?!多|最)", text) and not re.search(f"{N}|{_OWN}", text):
        return ""  # Of 水电费是谁交的 the case may have paid as well as the other.
    whole, some = _way(text), {_way(one) for one in re.split("[,，]|还是|以及|另外|又|和(?=[^,，]{0,8}[付收转汇打退还])", text)} - {None}
    if "both" in some or {"payer", "payee"} <= some:
        return "both"
    if whole in ("payer", "payee") and re.search(N, text) and {_again(one) for one in re.split("[,，]", text) if re.search(N, one) and (_GIVES.search(one) or _GETS.search(one))} != {whole}:
        return ""
    return whole if whole in ("both", None, "") or some <= {whole, ""} and whole in some or len(some) != 1 else ""


# 逐笔列给我 asks for a list. 退过钱给我 is money.
_TELL_ME = re.compile(r"(?:(?:列|报|念|指|调|找|查|整理|拉|标|挑|说|讲|算|汇总|统计|导|打印|排)(?:示|出来?|一下|下)?|逐笔|(?<=记录|明细|流水|清单|往来)(?:全都?|都|全部)?)给(?:我们?|咱们?)$|给(?:我们?)?一?个(?:结论|说法|准话|答复|答案|数字?|总数|清单|明细|列表)")


def _clause(facts, clause, first):
    ask = Ask()
    text = clause = canvas_dates.clocked(clause)
    text = _TELL_ME.sub("", text)
    people, remarks = [], []

    def take(match, mark=GAP):
        nonlocal text
        text = text[:match.start()] + mark + text[match.end():]

    # Protect a labelled account even when a printed trade number or a memo has the same text.
    for word in sorted(facts.known, key=len, reverse=True):
        names = facts.known[word]
        if names and isinstance(names[0], canvas_sums.AccountNumber):
            while match := re.search(re.escape(word), text):
                take(match, chr(_PERSON + len(people)))
                people.append((word, names))
    printed = facts.numbers
    if not printed and (number := canvas_asked.printed_number(facts, _file(facts))):
        printed = [number]
    for number in printed:
        for match in [*re.finditer(rf"(?<![A-Za-z0-9]){re.escape(number)}(?![A-Za-z0-9])", text, re.I)][::-1]:
            take(match)
            ask.numbers = True
    text = re.sub("一直以来|有史以来|从开始到(?:最后|现在|结束)(?!一)|从头到(?:尾|最后(?!一)|现在)|从始至终|自始至终|整个期间", "", text)
    if match := re.search("第[一二三四五1-5]个?(?:周|星期|礼拜)[一二三四五六日天]", text):
        ask.unread.append(match[0])
        take(match)
    text = re.sub(rf"从来没有?(?=[还付收转打])|没有?(?=[^{_STOP}]*(?:对[吗吧]|是[吗吧])?$)(?=$|[还付收转打]过?[^{_STOP}]*[吗吧]$|[吗呢]$)|(?<!最[大小多少高低早晚近新后]的)(?<!最[大小多少高低早晚近新后])[这那](?:{_K}|几|些)[笔家个次位条](?!月)|(?<={_STOP[0]})没有?$", "", text)
    text = re.sub(f"过一[眼遍下]|加?在?一块儿|加一块(?!钱)", "", re.sub(f"(?<={S})费", "", text))
    text = re.sub(rf"(?<=以[上下内])[(（]?(?:包?含|包括)(?:本数|{_VALUE})[)）]?", "", text)  # 5000元以下（含5000元） has its own end in it anyway.
    text = re.sub(r"(\d+)块(\d)毛?(?![\d万千百])", r"\1.\2元", text)
    text = re.sub(r"(?<!\d)(2\d)年(?=\d{1,2}月)", r"20\1年", text)
    called = {**{word: list(names) for word, names in facts.weekdays.items()}, **facts.known}
    for word in sorted(called, key=len, reverse=True):
        while match := re.search(re.escape(word), text):
            take(match, chr(_PERSON + len(people)))
            people.append((word, called[word]))
    if (person := canvas_named.read(facts.question, facts.own)) and (match := re.search(re.escape(person[1]), text)):
        take(match, chr(_PERSON + len(people)))
        people.append((person[1], [person[1]]))
    for word in sorted(facts.remarks, key=len, reverse=True):
        if _even(word) and _PLAIN.sub("", _even(word)):
            while match := re.search(re.escape(_even(word)), text):
                take(match, chr(_REMARK + len(remarks)))
                remarks.append(word)

    def shown(piece):
        """The person's own words for it."""
        return re.sub(N, lambda one: people[ord(one[0]) - _PERSON][0], re.sub(S, lambda one: remarks[ord(one[0]) - _REMARK], piece)).replace(GAP, "")

    for match in [*re.finditer(rf"[“\"'‘「]([^”\"'’」{_STOP}]{{1,20}})[”\"'’」]", text)][::-1]:
        if re.search(r"(?:摘要|备注|附言|用途|写|标)[^，,。]{0,6}$", text[:match.start()]) and not re.search(f"{N}|{S}", match[1]):
            remarks.append(match[1])
            take(match, chr(_REMARK + len(remarks) - 1))

    text = re.sub(f"({N})(?:[这那]?(?:个|家)?(?:公司|单位|人)(?!账)|[这那]边)", r"\1", text)
    for shape in _NAMED:
        while match := shape.search(text):
            ask.unread.append(shown(match[0]))
            take(match)
    for shape in _EXCEPT:
        while match := shape.search(text):
            items = match["items"]
            left = re.sub(f"{N}|{S}|[、和及与跟]|给|的|钱|款|这|那|个|家|[笔]", "", items)
            who = [people[ord(one) - _PERSON] for one in re.findall(N, items)]
            what = [remarks[ord(one) - _REMARK] for one in re.findall(S, items)]
            words = shown(match[0]).strip("，,的")
            # 周二以外的本方账户付了多少 leaves out an account that pays, not every payment with 周二 in it.
            # So may 不算周二 where 周二 is the case's own side, unless somebody else is named: 吴三付给周二以外的人多少.
            mine = any(name in facts.own and not isinstance(name, canvas_sums.AccountNumber) for _, some in who for name in some) and not re.search(N, text[:match.start()] + text[match.end():])
            if left or mine or not (who or what) or re.match(f"的?(?:{_OWN})?的?(?:账户|账号|户头|卡)", text[match.end():]):
                ask.unread.append(words)
            else:
                names = tuple(name for word, some in who for name in some)
                ask.add(Condition("without", words, lambda one, names=names, what=tuple(what):
                                  {*names} <= {*one.given.get("without", ())} and {*what} <= {*one.given.get("without_summary", ())},
                                  names=names, remarks=tuple(what)))
            take(match, "，" if match[0][-1] in "，," else GAP)

    # Time: 每周二 and 5月的周二 first, then the periods, then the hours.
    text = _spread(canvas_dates.years(text, *facts.books)) if first else text
    weekly = canvas_dates.weekly(text) if first else None
    if weekly:
        text = text.replace(weekly[2], GAP, 1)
    periods = []
    while first and (match := canvas_limits._PERIOD.search(text)):
        for wider in re.finditer(rf"(?:截[至止]到?|到)?{re.escape(match[0])}(?:(?:[以之]?[后前]|以来|起)(?![来期\d一二两三四五六七八九十几]))?", text):
            # 5月以后 and 截至4月10日 are read as they stand.
            word = re.sub("^截[至止]到?", "截至", wider[0])
            if wider.start() <= match.start() < wider.end() and word != match[0] and not word.startswith("到"):
                try:
                    canvas_dates.ranges(word, *facts.books)
                except canvas_dates.Unread:
                    continue
                match = wider
                periods.append(word)
                break
        else:
            periods.append(match[0])
        beside = _BESIDE.match(text, match.end())
        before = _BEFORE.search(text[:match.start()])
        if beside or before:
            # 5月4日次日 is no 5月4日, and 五一后三天 not the holiday.
            periods.pop()
            start, stop = before.start() if before else match.start(), beside.end() if beside else match.end()
            words = shown(text[start:stop])
            for word, days in canvas_dates._calendar(clause, *facts.books)[1]:
                words = words.replace(days, word)
            ask.unread.append(words)
            text = text[:start] + GAP + text[stop:]
            continue
        take(match)
    spans = []
    for one in periods:
        try:
            spans.append((one, [span for span in canvas_dates.ranges(re.sub("月中(?!旬)", "月中旬", one), *facts.books)]))
        except canvas_dates.Unread:
            ask.unread.append(one)
    if len(spans) == 2 and not re.search("各|分别|还是", clause):
        # 4月18日以后、5月8日之前 is one period with two ends.
        begin, end = (next((some[0] for one, some in spans if len(some) == 1 and re.search(shape, one)), None) for shape in ("(?:后|起|以来)$", "前$|^截[至止]"))
        if begin and end and begin[0] <= end[1]:
            spans = [("、".join(one for one, _ in spans), [(begin[0], end[1])])]
    union = set()
    if weekly:
        if len(spans) > 1:
            ask.unread += [one for one, _ in spans]
        condition, _ = _days(facts, weekly[2], spans[0][1] if len(spans) == 1 else None, weekly[1])
        ask.add(condition)
    else:
        for one, some in spans:
            near = [span for span in some if span[0] <= facts.books[1] and span[1] >= facts.books[0]]
            condition, held = _days(facts, one, near if len(near) == 1 else some)
            union |= held
            ask.add(condition)
        if len(spans) > 1 and not re.search("各|分别|对比|比较", clause):
            for condition in ask.held["time"]:
                condition.fits = lambda one, fits=condition.fits: fits(one) or one.days == union
    ways = canvas_dates.hours(clause)
    clocks = [*canvas_dates._CLOCKS.finditer(text := re.sub(r"[零〇一二两三四五六七八九十]+(?=[点时])", lambda one: canvas_dates._digits(one[0].replace("两", "二")), text))]
    if clocks and len(ways) == len(clocks):
        for match, way in zip(clocks, ways):
            ask.add(Condition("hours", match[0], lambda one, way=way: one.timed and any((one.start or "00:00", one.stop or "23:59") == tuple(some) for some in way),
                              {"clock_from": way[0][0], "clock_to": way[0][1]} if len(way) == 1 else {}))
    for match in clocks[::-1]:
        if len(ways) != len(clocks):
            ask.unread.append(match[0])
        take(match)

    for match in [*_RETURNED.finditer(text)][::-1]:
        ask.add(Condition("by", match[0], lambda one: one.given.get("by") == "同额往返", {"by": "同额往返"}))
        take(match)
    for match in _PURPOSE.finditer(text):
        # What was lent, returned or paid back is only some of the payments, and which ones the summary alone can tell.
        stem = re.search("[借还退欠]", match[0])[0]
        if any(stem in str(one.given.get("summary", "")) for one in facts.searches):
            ask.add(Condition("summary", match[0], lambda one, stem=stem: stem in str(one.given.get("summary", ""))))
        elif match[0] not in ask.unread:
            ask.unread.append(match[0])
    text = re.sub("最([多少])的?(?:是|为)?(?=哪一?[笔次])", lambda one: ("最大" if one[1] == "多" else "最小") + "的一笔", text)
    text = re.sub("([笔次])(?!数)([^，,。]{1,4})最多", r"\1最多\2", text)
    for order, shape in _ORDER:
        while match := shape.search(text):
            if order is None:
                ask.unread.append(match[0])
            else:
                groups = [value for key, value in match.groupdict().items() if value]
                many = int(canvas_dates._digits(groups[0].replace("两", "二"))) if groups else 1
                ask.add(Condition("order", match[0], lambda one, order=order, many=many: one.given.get("order") == order and int(one.given.get("limit") or 10) >= many,
                                  {"order": order, "limit": min(many, 20)}))
            take(match)
    orders = ask.held.get("order", [])
    if len(orders) == 2 and len(single := [one for one in orders if not re.search("^[按依]", one.words)]) == 1 and re.match("(?:时间|金额)?最", single[0].words):
        orders = ask.held["order"] = single  # 按时间先后排，最后一笔 is one payment, however the others are sorted.
    if len(orders) == 2 and len(tops := [one for one in orders if re.match("[开头前首]", one.words)]) == 1 and re.search("[按倒排顺序]|^时间|到", (sort := next(one for one in orders if one not in tops)).words):
        # 按时间倒着排，头两笔: the two that this order has first.
        order, many = sort.fill["order"], tops[0].fill["limit"]
        ask.held["order"] = [Condition("order", f"{sort.words}，{tops[0].words}", lambda one: one.given.get("order") == order and int(one.given.get("limit") or 10) >= many, {"order": order, "limit": many})]
    for kind, shape in _LIMITS:
        while match := shape.search(text):
            found = match.groupdict()
            if kind == "between":
                low, high = found["low"], found["high"]
                if (unit := re.search("[百千万亿]+(?=元|块|$)", high)) and re.fullmatch(r"\d+(?:\.\d+)?|[一二两三四五六七八九十]", low):
                    # 3到5万 starts at thirty thousand, 5000到1万 at five thousand.
                    low = low + unit[0] if (_amount(low + unit[0]) or 0) <= (_amount(high) or 0) else low
                given = {"at_least": _amount(low), "at_most": _amount(high)}
                if None not in given.values() and given["at_least"] > given["at_most"]:
                    given = {"at_least": None}
            else:
                value = _amount(found.get("value") or found.get("value2"))
                if kind != "exact" and (out := re.match(rf"的?[^{_STOP}]{{0,6}}?(?:都?不算|除外|不要|不计|不看)(?:在内)?", text[match.end():])):
                    # 不到一千的不算 asks for the others.
                    kind_ = {"under": "at_least", "at_least": "under", "over": "at_most", "at_most": "over"}[kind]
                    text = text[:match.end()] + GAP + re.sub("都?不算|除外|不要|不计|不看|在内", "", out[0]) + text[match.end() + out.end():]
                else:
                    kind_ = kind
                given = {"at_least": value, "at_most": value} if kind == "exact" else {kind_: value}
            coin = re.search("美元|美金|港币|港元|欧元|人民币", match[0])
            if kind == "exact" and (found["near"] or found["about"] or not re.search(rf"[百千万亿]|{_UNIT}|\d[.,]\d", match[0]) and "金额" not in match[0]) or None in given.values() or _SUM.search(text[:match.start()]):
                if kind == "exact" and not re.search(rf"[百千万亿\d]|{_UNIT}", match[0]):
                    text = text[:match.start()] + match[0].translate(_HELD) + text[match.end():]
                    continue
                ask.unread.append(shown(match[0]))
            else:
                ask.add(_limited(facts, match[0], given))
            take(match, coin[0] if coin else GAP)
    limits = ask.held.get("amount", [])
    if len(limits) == 2 and "或" not in clause and len(given := {**limits[0].fill, **limits[1].fill}) == 2 and {*given} & {"over", "at_least"} and {*given} & {"under", "at_most"} and (
            max(Decimal(given[name]) for name in ("over", "at_least") if name in given) <= min(Decimal(given[name]) for name in ("under", "at_most") if name in given)):
        # 不低于5000不高于2万 is one range.
        ask.held["amount"] = [_limited(facts, f"{limits[0].words}{limits[1].words}", {name: Decimal(value) for name, value in given.items()})]
    text = text.replace(_HELD[ord("一")], "一")
    coins = []
    while match := re.search(rf"(?:不是|不算|不含|不要|除了?|非)(?:{_COIN.pattern})(?:以外|之外|外)?|(?:{_COIN.pattern})(?:以外|之外|除外|不算|不要)", text, re.I):
        ask.unread.append(match[0])
        take(match)
    text = re.sub(rf"(?:{_COIN.pattern}|外币|[、和及])+的?(?:也|都|一起|一并)?(?:算上|算在内?|算进|包括在内|包含在内|在内)(?:里面?)?", "", text, flags=re.I)  # Named to leave nothing out.
    while match := _COIN.search(text):
        coins.append((match[0], _COINS.get(match[0].upper(), match[0].upper())))
        take(match)
    requested = tuple(sorted({code for _, code in coins}))
    for word, code in coins:
        def fits(one, code=code):
            if len(requested) > 1:
                return one.currencies == requested
            actual = str(one.given.get("currency", "")).upper()
            return _COINS.get(actual, actual) == code
        ask.add(Condition("currency", word, fits, {"currency": code}))
    for by, shape in _BY:
        if match := shape.search(text):
            if by == "对方":
                ask.add(Condition("by", match[0], lambda one: one.given.get("by") == "对方" or bool(one.most), {"by": by}))
            else:
                ask.add(Condition("by", match[0], lambda one, by=by: one.given.get("by") == by, {"by": by}))
                take(match)
            break
    text = re.sub("最多", "", text) if "by" in ask.held else text

    # Who, and which way.
    named = [people[ord(one) - _PERSON] for one in re.findall(N, text)]
    ours = [(word, some) for word, some in named if all(name in facts.holders for name in some)]
    several = len({name for name in facts.holders if not re.fullmatch(r"[\d*]+", name)}) > 1
    others = [one for one in named if one not in ours]
    if len(ours) == len({word for word, _ in ours}) and not several:
        for one in re.findall(N, text):
            if people[ord(one) - _PERSON] in ours:
                text = text.replace(one, "他")
        named = others
    for word, some in dict((word, some) for word, some in named).items():
        ask.add(_people(facts, some, some[0] if len(some) == 1 else word, word))
    for word in dict.fromkeys(remarks[ord(one) - _REMARK] for one in re.findall(S, text)):
        ask.add(_summary(word))
    pair = facts.pair and all(any(one == name or one in name for word, some in named for name in some) or one in ("本方",) for one in facts.pair)
    from .canvas_flows import _asks_most
    most = _asks_most(facts.question, {*facts.own, *facts.parties})
    # 谁给我打钱最多 is of what came in. 谁付出最多 is of everybody.
    unasked = pair or ours and several or most and not re.search(_OWN, text)
    way = None if unasked else _ways(re.sub("谁|哪个人|哪家|哪位", chr(_PERSON), text) if most else text)
    if way and re.search(N, text) and (len(re.findall(r"[\u4e00-\u9fff]\s+(?=[\u4e00-\u9fff\d])", facts.question)) > 1 or re.search(f"{N}的?(?:[付收汇打]款|转账){GAP}*$", text)):
        way = ""  # Of 青石 付款 nobody knows who paid.
    if way and any(word in facts.weekdays for word, _ in people) and not re.search(rf"给{N}|{_TO_ME}", text):
        way = ""  # 周二转出去的 may be the person or the day.
    if way == "payee" and re.search("[给向][了过]?[他她它]", text) and not re.search(rf"{N}|谁|哪|别人|人家|对方|我|咱|本方|收|[他她它][^{_STOP}]*[他她它]", text):
        way = ""  # Of 付给他几笔 nobody knows whether he is the case's own or the one who was paid.
    if pair:
        ask.held.pop("people", None)
        ask.add(Condition("people", "、".join(word for word, _ in named) or "付款方和收款方", lambda one: _same(facts, one, facts.pair), {"payer": facts.pair[0], "payee": facts.pair[1]}))
    elif way == "both":
        for side, shape in (("payer", _OUT), ("payee", _IN)):
            ask.add(Condition("way", (shape.search(text) or ["进出"])[0], lambda one, side=side: not {"payer", "payee"} & one.given.keys() or one.given.get(side) in ("本方", *facts.holders)
                              or side not in one.given and bool(_strangers(facts, one)), {side: "本方"}))
    elif way:
        other = "payee" if way == "payer" else "payer"
        whom = ask.held.get("people", [])

        def turned(one):
            ours = one.given.get(way)
            if ours is not None and (ours == "本方" or ours in facts.holders):
                return True
            return ours is None and any(each.fits(one, other) for each in whom)
        verb = (_OUT if way == "payer" else _IN).search(text) or _OUT.search(text) or _IN.search(text)
        ask.add(Condition("way", verb[0] if verb else "收付方向", turned, {way: None if whom and _their_money(text) else "本方"}))  # They may have paid anybody.
    ask.either = way == "" or way is None and bool(named) and not unasked and bool(_MOVES.search(text))
    if not named and (inside := re.search("[户卡][^，,。]{0,3}(?:之间|互相|相互|互转|倒来倒去)|互相|相互|互转|内部", text)):
        ask.unread.append(inside[0].replace(GAP, ""))  # From one own account to another is no condition of a search.
    ask.verb = (_OUT.search(text) or _IN.search(text) or _MOVES.search(text) or [""])[0]
    if len(ask.held.get("people", ())) > 1 and re.search(rf"{N}[^{_STOP}]{{0,4}}(?:给|向|和|跟|与)[^{_STOP}]{{0,3}}{N}[^{_STOP}]{{0,4}}(?:付|转|打|汇|之间|往来|来往)", text):
        ask.alone = False  # Between the two of them, and not each with the case.

    # What is left may limit the result as well.
    left = re.sub(f"{N}|{S}|{GAP}|[{_STOP}]|[^\\w\u4e00-\u9fff]", "|", text)
    plain = []
    for run in left.split("|"):
        # 出差时 is named whole, not 差 alone.
        at, holes, end = 0, [], -1
        for match in _PLAIN.finditer(run):
            if match[0]:
                # 中位数 and 上次 are words of their own, though each letter alone would limit nothing.
                if len(match[0]) == 1 and match.start() == end and match[0] in _PART and plain[-1] in _PART and plain[-1] + match[0] != "笔数":
                    if ask.unread and ask.unread[-1] == run[max(0, end - len(ask.unread[-1])):end] and len(ask.unread[-1]) > 1:
                        ask.unread[-1] += match[0]
                    else:
                        ask.unread.append(run[match.start() - 1:match.end()])
                plain, end = [*plain, match[0]], match.end()
                holes += [(at, match.start())] * (match.start() > at)
                at = match.end()
        holes += [(at, len(run))] * (len(run) > at)
        for start, stop in holes:
            word = run[start:stop]
            if len(word) == 1:
                word = run[max(0, start - 1):stop + 1]
            known = next((one for one in facts.remarks if len(word) > 1 and word in _even(one)), None)
            if known:
                ask.add(_summary(word))
            else:
                ask.unread.append(word)
        for one, other in [(one, other) for one in ask.unread for other in ask.unread if one != other and one[-1:] == other[:1] and one + other[1:] in run]:
            if one in ask.unread and other in ask.unread:  # 四位 and 位数 are 四位数.
                ask.unread[ask.unread.index(one)] = one + other[1:]
                ask.unread.remove(other)
    if way is None and not unasked and not {"way", "by"} & ask.held.keys() and not ask.either:
        ask.unread += re.findall("(?<![看查找收拿得等])到[了过没](?!解)", text)[:1]  # 钱到了几笔 is of what came in.
        # A word for paying or receiving limits the answer to one way, whatever stands around it, unless both are asked for.
        ask.unread += [word for word in dict.fromkeys(plain) if _MONEY.fullmatch(word) and not any(word in one for one in ask.unread)]
    # The first of each, and who it happened with most often: neither is the first of all, nor the largest sum.
    if "by" in ask.held:
        ask.unread += [word for word in dict.fromkeys(plain) if word in ("次", "多少次", "几次") and not any(word in one for one in ask.unread)]
    elif any(re.search("一[笔次条个]", word) for word in map(str, ask.held.get("order", []))) and len(ask.held["order"]) < 2:
        ask.unread += [word for word in dict.fromkeys(plain) if re.fullmatch("各.*|每.*|分别", word)]
    elif "多" in plain and way in ("payer", "payee") and len(ask.held.get("people", [])) < 2 and (match := re.search("[一-鿿]{0,3}多(?!少)", facts.question)):
        ask.unread.append(match[0])  # Which of the accounts paid more is not told by what they paid together.
    vague = [word for word in ask.unread if _VAGUE.search(word)]
    if vague and "amount" not in ask.held and any({*canvas_limits._LIMITS} & one.given.keys() for one in facts.searches):
        # 大额 has no figure of its own. The one the model took is said.
        ask.unread = [word for word in ask.unread if word not in vague]
        ask.add(Condition("amount", Vague("、".join(vague)), lambda one: bool({*canvas_limits._LIMITS} & one.given.keys())))
    return ask


class Weekday(str):
    """A word taken for the day of the week, where a party of the case is called so too."""


class Vague(str):
    """Words for an amount that name no figure."""


class Alone(str):
    """The conditions that only the program read in the question. A model that searched wider neither confirms nor denies them."""

    none = False  # Whether nothing kept to all of several conditions, which may have been meant one by one.
    free = False  # Whether the model wrote a query of its own, whose conditions nobody compared.


class Edge(str):
    """An amount the model searched by the same figure, and only the figure itself is in or out: 一万以下 by 不到 10,000."""


class Extra(str):
    """A kind of condition that every search was made with and nobody asked for."""


class Twice(str):
    """What the program and the model read in two ways."""


def _limited(facts, words, given):
    marks = {*given.values()}

    def fits(one):
        scale = marks | {Decimal(one.given[name]) for name in canvas_limits._LIMITS if name in one.given}
        return canvas_limits._points(scale, given, facts.exact | marks) == canvas_limits._points(scale, one.given, facts.exact | marks)
    return Condition("amount", words, fits, {name: f"{value:f}" for name, value in given.items()})


def _summary(word):
    return Condition("summary", word, lambda one: (said := _even(str(one.given.get("summary", "")))) != "" and (said in _even(word) or _even(word) in said), {"summary": word})


def _same(facts, one, pair):
    def is_one(value, name):
        return value is not None and (value == name or not value.isdecimal() and (value in name or name in value)
                                       or value == "本方" and name in facts.holders or name == "本方" and value in facts.holders)
    return is_one(one.given.get("payer"), pair[0]) and is_one(one.given.get("payee"), pair[1])


_TIMELY = re.compile("[年月日号周天节]|星期|礼拜|[前后]")
_CLOCKED = re.compile("点|时|凌晨|[早晚]上|[上中下]午|半夜")
_REFERS = re.compile("其中|这些|那些|上面|刚才|以上这|呢$|^那|同一")


# 收据.xlsx 里付了多少 asks of what is in the file. 对照收据.xlsx and 保存为 收据.xlsx do not.
_OF_FILE = re.compile(r"(?:^|[,，。？！；?!;\s]|在|从|查|看|[按据]|问)文件\s*(?:[里中内上]面?的?|的)?[^,，。？！；?!;]{0,8}?(?:[付收转花]|支出|收入|进出|几笔|多少|第[\d一二三四五六七八九十]+[行条笔])")
_CONTENTS = re.compile(r"""[”"》」』’']?\s*(?:[里中内上]面?的?|的|[，,:：](?=\s*(?:交易|流水|[收付款]*[账帐][户号])))\s*"""
                       r"""[^,，。？！；?!;]{0,8}?(?:流水|交易|明细|往来|付|收|转|花|支出|进出|几笔|多少|[账帐][号户]|卡号)""")


def explicit_files(facts):
    """Files expressly limiting a ledger search, including a direct export with no printed number."""
    files = {name.upper(): name for name, after in canvas_asked.input_files(facts) if _CONTENTS.match(after)}
    return list(files.values())


def _file(facts):
    """The one file of the books a question names, or None."""
    files = {name.upper() for name, _ in canvas_asked.input_files(facts)}
    if len(files) == 1:
        if not facts.pieces:
            # The general reader left a possible account spelling in the sentence.
            return next(iter(explicit_files(facts)), None)
        return next((name for name in facts.sources if name.upper() in files), None)


_ALL_DEALINGS = re.compile(r"(?:本案|全案|本方|全部账户|所有账户)的?(?:所有|全部|全部的)?(?:往来|来往|收支|流水|交易)(?:记录|明细)?")
_PARTIES = re.compile(r"(?:请|麻烦)?(?:帮我|给我)?(?:查一下|列出|看看|告诉我|查询|查查|查|统计|列一下)?"
                      r"(?:他|她|本方|户主)(?:都|一共)?(?:跟|和|与)(?:哪些|哪几[个家位]?|什么|谁)"
                      r"(?:人|公司|单位|对方|账户|对象|个人)?(?:有过?|发生过?|存在过?)?(?:往来|来往|交易)(?:的记录)?[吗呢？?。]*")


def _whole_book(facts, given):
    """A description of the whole book in a tool argument is not a named party."""
    word = given.get("party")
    if not word or not _ALL_DEALINGS.fullmatch(word) or word in facts.question or facts.earlier:
        return False
    # No widening of an actual name, a restricted search or a follow-up.
    owners = {name for name in facts.holders if name and not re.fullmatch(r"[0-9*]+", name)}
    return (len(owners) == 1 and not facts.known and not given.keys() - {"party", "limit", "order"}
            and bool(_PARTIES.fullmatch(re.sub(r"\s+", "", facts.question))))


def _received(ask, clause):
    """Whether 周测试收到多少, before 是谁付的, is of what one side received. A person who stands first and receives is then the
    payee, also where the case has several accounts of its own and the sentence alone would leave the side open."""
    if ask.either or ask.unread or ask.combined or "without" in ask.held or not _IN.search(clause) or _OUT.search(clause):
        return False
    if "way" in ask.held:
        return len(ask.held["way"]) == 1
    who, = ask.held["people"] if len(ask.held["people"]) == 1 else (None,)
    if who is None or not who.fill.get("party") or not clause.startswith(who.words):
        return False
    # 周测试那里收到 and 周测试的钱收到 may be of what came from that person.
    if re.search("[的给向从被由和跟与、]|[那这](?:里|边|儿|家)|处", clause[len(who.words):_IN.search(clause).start()]):
        return False
    ask.held["people"] = [Condition("people", who.words, lambda one, fits=who.fits: fits(one, "payee"), {"payee": who.fill["party"]})]
    return True


def read(facts):
    """[Ask] for each sentence of the question that asks for something, or [] where there is nothing to hold to."""
    from .canvas_answer import of_documents
    file = _file(facts)
    if not facts.question or facts.only or not facts.books or not all(facts.books):
        return []
    if facts.pieces and not file and (facts.documents or not canvas_asked.only_outputs(facts)):
        return []
    papers = any(not one.startswith("**本案知识库里还没有资料**") for one in facts.documents)
    found = []
    words = _ledger_words(facts, file)
    requested, rest = canvas_scope.read(words, memo=bool(facts.literal_memo), known=facts.known, exclusions=facts.exclusions)
    if requested.side:
        rest = "本方付款" if requested.side == "payer" else "本方收款"
    clause_before = ""
    for clause in _clauses(facts, rest if requested.side or requested.drawing or requested.currency or requested.days else words):
        ask = _clause(facts, clause, True)
        before, clause_before = clause_before, clause
        if (found and {"people", "way"} & found[-1].held.keys() and "way" not in ask.held and not ask.unread
                and (whom := _BY_WHOM.match(one := re.sub(r"[\s，,。？！；?!;]", "", clause))) and not _PLAIN.sub("", one[whom.end():])):
            if _received(found[-1], before):
                continue  # The same payments: every result names who paid each of them.
            if facts.searches and all("payee" in one.given for one in facts.searches):
                ask.either = False
        if facts.within and "way" not in ask.held:
            side = facts.within
            ask.add(Condition("way", "上一次的收付方向", lambda one, side=side: one.given.get(side) == "本方", {side: "本方"}))
        if days := requested.days:
            try:
                spans = tuple(canvas_dates.ranges(days, *facts.books))
                # Include days outside the ledger and days with no rows. A clipped
                # calendar or an equal count cannot prove the requested union.
                ask.add(Condition("time", days, lambda one: one.when == spans, {"when": days}))
            except canvas_dates.Unread:
                ask.unread.append(days)
        if unit := requested.currency:
            ask.add(Condition("currency", str(unit), lambda one: one.given.get("currency") == unit,
                              {"currency": unit.codes[0]}))
            if unit.excluded and (negated := re.search(r"不是" + _COIN.pattern, facts.question, re.I)):
                ask.unread.append(negated[0])
        if memo := facts.literal_memo:
            ask.add(Condition("summary", memo, lambda one: one.given.get("summary") == memo, {"summary": memo}))
        if excluded := requested.exclusions:
            ask.add(Condition("without", "指定排除条件", lambda one: one.given.get("excluded") == excluded))
        if file:
            ask.add(Condition("file", file, lambda one: str(one.given.get("file", "")).casefold() == file.casefold(), {"file": file}))
        if papers:
            # Of the other words nobody knows whether they speak of the paper.
            when = re.search(f"[^{_STOP}]{{0,10}}?(?:以后|之后|以前|之前|期间|的时候|那天|当天|前后)", clause)
            ask.held, ask.unread, ask.alone = {kind: some for kind, some in ask.held.items() if kind in ("time", "without")}, [when[0]] if when and "time" not in ask.held else [], False
        if of_documents(facts):
            ask.alone = False
        if ask.numbers or facts.earlier and (_REFERS.search(clause) or not canvas_limits.stands(clause)):
            ask.alone = False
        for word in [*ask.unread]:
            # What nobody here can read, the model may have: 丁 is 合成丁.
            if any(_has(one, word) for one in facts.searches):
                ask.unread.remove(word)
                ask.add(Condition("people" if not any("summary" in one.given and _has(one, word) for one in facts.searches) else "summary", word, lambda one, word=word: _has(one, word)))
        if found and "people" in found[-1].held and "people" not in ask.held and "way" in ask.held and re.search("他|她|它|对方|人家", clause):
            # 吴三付了多少？给他付过什么？ He may be 吴三, or the one whose books these are.
            del ask.held["way"]
            ask.either = True
            ask.add(found[-1].held["people"][0])
        searched = _searches(facts)
        people = ask.held.get("people", ())
        if (len(people) == 1 and people[0].fill.get("party") and "way" not in ask.held
                and _ALL.search(clause)):
            # A direction word inside a person's name must not supply a side.
            rest = clause.replace(people[0].words, "")
            ask.combined = bool(_OUT.search(rest) and _IN.search(rest))
        if not found and "people" not in ask.held and re.search("[他她](?!人)", clause) and searched and all(_strangers(facts, one) for one in searched):
            # The model takes 他 for somebody else, of whom the talk may have been before. The program does not know better.
            ask.held.pop("way", None)
            ask.either = True
            ask.add(Condition("people", re.search("[他她]们?", clause)[0], lambda one: bool(_strangers(facts, one))))
        for one in found[-1:]:
            # 5月付了多少？收了多少？ goes on about May. 一共付了多少 does not.
            if not _ALL.search(clause):
                for kind in ({"time"} if isinstance(clause, Apart) else {"time", "people"} if "people" in ask.held or re.search("^(?:另外|此外|还有|再有|同时)|什么[钱款]", clause) else {"time", "hours", "people", "currency", "amount", "summary", "without"}) & one.held.keys() - ask.held.keys():
                    if ask.held or ask.unread or ask.either:
                        ask.held[kind] = one.held[kind]
                if "way" not in ask.held and not ask.either and (ask.held or ask.unread) and not re.search("流水|往来|来往|交易|记录|进出", clause):
                    # 一共收了多少？超过三万的有几笔？ is still about what was received.
                    ask.either, ask.verb = one.either, one.verb
                    if "way" in one.held:
                        # Of the person of this sentence, not of the one before.
                        ask.held["way"] = [Condition("way", each.words, lambda search, each=each, ask=ask: each.fits(search) or any(
                            side not in search.given and any(who.fits(search, "payee" if side == "payer" else "payer") for who in ask.held.get("people", ()))
                            for side in each.fill if side in ("payer", "payee")), each.fill) for each in one.held["way"]]
        found.append(ask)
    if all(not ask.held and not ask.unread and not ask.numbers for ask in found) and (day := re.search("哪一?[天日]|哪几[天日]|什么时[候间]|啥时候?|何时|几[号点]", facts.question)):
        found[0].unread.append(day[0])  # The whole case says of no day why it would be the one.
    return [ask for ask in found if ask.held or ask.unread] or found[:1]


_ALL = re.compile("一共|总共|合计|总计|全案|本案|全部|所有")


_ASKS = re.compile("多少|哪|几|谁|什么|啥|吗|何|是否|有没有|有无|没有$|没$|呢$|查|列|统计|汇总|找|看|告诉|对比|比较")


class Apart(str):
    """The second of two things asked for together: only the time of the first may be meant for it too."""


_BOTH = re.compile("以及|还有|(?<![总平])和|跟|与|及|加上")
_ENDS = re.compile("(?:[收付汇打转还借退]款|收入|支出|进账|出账|入账|转账|流水|的[钱款])$")
_MOVED = re.compile("[付收转打汇给还借退]|支出|进账|出账|入账")
_FIGURE = re.compile(rf"超过|不到|以[上下]|[大小高低多少]于|不超|不足|至少|周[一二三四五六日末]|星期|礼拜|\d点|{_PART_OF_DAY.pattern}|{_COIN.pattern}", re.I)


def _things(facts, clause):
    """超过三万的收款和付给周二的钱 are two things: each says of what it is and which way the money went. 付给周二和吴三的钱 and
    超过三万的收款和付款 are one."""
    marks = [*facts.known, *facts.weekdays, *map(_even, facts.remarks)]

    def own(one):
        return _MOVED.search(one) and (any(word in one for word in marks) or _FIGURE.search(one) or canvas_limits._PERIOD.search(_spread(canvas_dates.years(one, *facts.books))))
    if not re.search(rf"{_NOT}|以外|之外", clause):
        for match in _BOTH.finditer(clause):
            one, other = clause[:match.start()], clause[match.end():]
            if (_ENDS.search(one) or any(one.endswith(_even(word)) for word in facts.remarks)) and own(one) and own(other):
                return [one, *map(Apart, _things(facts, other))]
    return [clause]


def _clauses(facts, question):
    """Its sentences, and the parts of one that each ask of their own time or person: 5月付了多少，6月收了多少."""
    clauses = []
    for clause in re.split("[?;!。]", unicodedata.normalize("NFKC", question)):
        clause = _even(clause).strip(_STOP)
        if clause and clauses and not _ASKS.search(clause):
            clauses[-1] += "," + clause  # 哪一笔？人民币的 only adds to the question before it.
        else:
            clauses.append(clause)
    for clause in clauses:
        parts = [one for one in clause.split(",") if one]
        dated = canvas_dates.years(clause, *facts.books).split(",")
        if len(parts) > 1 and all(re.search("多少|几[笔次]|哪|谁|什么|啥|吗|是否|有无|[有是]没?不?[有是]|没有$", one) for one in parts) and (
                len(dated) == len(parts) and all(canvas_limits._PERIOD.search(_spread(one)) for one in dated) or any(all(marked(one) for one in parts) for marked in (
                    lambda one: any(word in one for word in facts.known), lambda one: any(_even(word) in one for word in facts.remarks),
                    _COIN.search, lambda one: any(shape.search(one) for _, shape in _ORDER)))
                or all(re.match("另外|此外|还有|再有|同时", one) for one in parts[1:])):
            yield from parts
        elif len(parts) == 1:
            yield from _things(facts, clause)
        elif clause:
            yield clause


# What is to be made of the result, and how it is to be laid out, chooses no payment.
_DOCUMENT = r"(?:(?:word|excel|powerpoint|pptx?|docx?|xlsx?|幻灯片|演示文稿)\s*(?:文件|文档|表格|表|说明|简报|报告|汇报)?|(?:书面)?(?:说明|简报|报告)(?![了书]))"
# 写明每一笔的日期、方向、金额和状态。 The columns of the result, when nothing else is said of them.
_COLUMN = "(?:原始位置|原件位置|出处|来源|日期|时间|付款方|收款方|对方|收付方向|方向|金额|币种|摘要|状态|是否待核|流水号|余额|笔数|合计)"
_MAKE = re.compile("|".join((
    rf"(?:写明|列出|列明|给出|写出|标出|注明|附上|包括|带上?)(?:每一?[笔条](?:流水|交易|往来)?的?)?{_COLUMN}(?:(?:、|和|与|及|以及|还有){_COLUMN})*(?=\s*(?:[，,。；;]|$))",
    rf"(?:请)?(?:用|把|将|根据)(?=(?:本案|全案)(?:的?(?:全部|所有))?(?:的)?(?:流水|往来|账目)(?:做|写|制作|生成|整理)成?一[份个张]\s*{_DOCUMENT})",
    rf"(?:做|写|制作|生成|整理|导出|汇总)成?(?:一[份个张])?\s*{_DOCUMENT}", rf"一[份个张]\s*{_DOCUMENT}",
    r"第[一二三四五六七八九十\d]{1,2}页(?:上|里)?(?:写|放|列出?|是|为)?", r"(?:给出|列出|写出|写明|标出|附上|带上?)每一?[笔条](?:流水|交易|往来)?的?(?=原始位置|原件位置|出处|来源|时间|金额|日期)")), re.I)
# 周测试收到多少？分别是谁付的？ The second asks who stands on the other side of the same payments.
_BY_WHOM = re.compile(r"(?:这些|这几笔|它们|钱)?(?:分别|都|各)?(?:是|由)?(?:谁|哪些人|哪几个人)(?:付|转|打|汇|给)(?:款|钱|来)?的?")


def _ledger_words(facts, file):
    """Apply the same mask when reading the conditions and when checking the remaining numbers."""
    from .canvas_flows import COUPLES
    # Income, spending and 互转 named together are the whole, which every total tells apart.
    return re.sub("((?:收入|支出|付出)[、和与及](?:收入|支出|付出))[、和与及](?:内部|(?:本方|自己|自有)?(?:的)?账户之间(?:的)?)?互转", r"\1", COUPLES.sub("汇总", _MAKE.sub(" ", _shared_words(facts, file))))


def _shared_words(facts, file):
    names = [name for name, _, output in canvas_asked._files(facts) if output]
    if file:
        names.append(file)
    return canvas_asked.book_words(facts, names)


def scoped_words(facts):
    """Shared predicates and what remains for the independent reader of parties and their exclusions."""
    return canvas_scope.read(canvas_asked.book_words(facts), memo=bool(facts.literal_memo), known=facts.known,
                             exclusions=facts.exclusions)


def selection(facts):
    """Only the ledger request can restrict a search. Filenames are read separately."""
    if facts.repeat:
        return facts.repeat.selection
    return scoped_words(facts)[0]


def answered_side(facts):
    """Only a whole, single direction can be narrowed without repeating earlier filters."""
    if (len(facts.searches) != 1 or facts.documents or facts.flows or facts.drawing or facts.repeat
            or facts.within or facts.literal_memo or facts.exclusions or facts.pieces or facts.cut
            or facts.unlisted or facts.most or facts.nothing or facts.lost or facts.undated or facts.late):
        return ""
    search, = facts.searches
    side = next((key for key in ("payer", "payee") if search.given.get(key) == "本方"), None)
    if (not side or search.days is not None or search.timed or search.block not in facts.found()
            or dict(search.holds()) != {side: "本方"} or search.given.get("by") not in (None, "对方", "不分组")):
        return ""
    asks = read(facts)
    if len(asks) != 1 or asks[0].held.keys() - {"way", "by"} or len(asks[0].held.get("way", ())) != 1:
        return ""
    return side if asks[0].held["way"][0].fill == {side: "本方"} else ""


def ranked_followup(words):
    from .canvas_flows import _asked_order
    text = re.sub(r"\s+", "", words)
    return bool(re.match(r"(?:请|帮我|查一下|找出|只看)*(?:其中|这些(?:流水|交易|款项)中|从中)", text)
                and _asked_order(text))


def refinement(facts):
    """Read a ranking within the previous direction. Never drop a qualification to get a result."""
    asks = read(facts)
    if len(asks) != 1:
        return None
    ask, side = asks[0], facts.within
    if (ask.unread or ask.numbers or ask.either or ask.combined or "order" not in ask.held
            or ask.held.keys() - {"order", "way", "people", "currency"}
            or any(len(group) != 1 for group in ask.held.values())):
        return None
    if ("way" not in ask.held or ask.held["way"][0].fill != {side: "本方"}
            or "currency" in ask.held and not selection(facts).currency):
        return None
    given = {side: "本方", **ask.held["order"][0].fill}
    if "people" in ask.held:
        person = ask.held["people"][0]
        name = person.fill.get("party")
        if not name or facts.known.get(person.words) != [name] or name in facts.holders:
            return None
        given["payee" if side == "payer" else "payer"] = name
    if re.search("原件|原格|原始记录", facts.question):
        given["original"] = True
    return given


def requested_range(facts):
    """A drawing and a closed list of currencies apply to the entire sum.

    Read only the user's words. A destination name, a quoted memo and a
    second clause giving its own directions must not become query filters.
    """
    scope = selection(facts)
    return bool(scope.drawing), scope.codes, scope.issue


def explicit_conditions(facts, given):
    """Bind the selection before recording the conditions used for the answer and Office."""
    from .canvas_flows import Refused
    roles, issue = canvas_asked.account_scope(canvas_asked.book_words(facts))
    issue = issue or canvas_asked.file_issue(facts)
    if issue:
        raise Refused(issue)
    if file := given.get("file"):
        if canvas_asked.only_outputs(facts) and any(name.casefold() == file.casefold() for name, _, _ in canvas_asked._files(facts)):
            given = {key: value for key, value in given.items() if key != "file"}
        elif number := canvas_asked.printed_number(facts, file):
            given = {**given, "trade_no": number}
    if not roles:
        return given
    given = dict(given)
    excluded = roles.pop("without", ())
    for side, value in roles.items():
        if side == "party":
            side = next((key for key in ("payer", "payee") if given.get(key) == value), side)
        if side != "party" and given.get("party") == value:
            del given["party"]
        if side in given and given[side] != value:
            raise Refused(f"查询条件与指定账号“{value}”不符，请按原问题核对收付双方。")
        given[side] = value
    if excluded:
        given["without"] = excluded
    return given


def complete_month(facts, given):
    """Complete explicit conditions before recording the search for either a summary or a file."""
    given = explicit_conditions(facts, given)
    if (not re.search(r"上个?月", facts.question) or facts.pieces
            or {"when", "trade_no", "original", "file"} & given.keys()):
        return given
    asks = [ask for ask in read(facts) if ask.held]
    if len(asks) != 1 or len(dates := asks[0].held.get("time", ())) != 1:
        return given
    # Do not turn one part of a multi-period question into a whole month.
    if not (days := dates[0].fill.get("when")):
        return given
    try:
        if canvas_dates.ranges(days, *facts.books) != canvas_dates.ranges("上个月", *facts.books):
            return given
    except canvas_dates.Unread:
        return given
    return {**given, "when": days}


def without(facts, given):
    """The conditions, without those whom the question leaves out."""
    if not facts.question or {"trade_no", "original"} & given.keys():
        return given
    # Apply exclusions inside the ledger file actually requested. A reference to
    # another document or a separate search of a different file is not that request.
    if (facts.pieces or "file" in given) and (_file(facts) or "").casefold() != given.get("file", "").casefold():
        return given
    if not facts.pieces and _whole_book(facts, given):
        return {key: value for key, value in given.items() if key != "party"}
    asks = [ask for ask in read(facts) if ask.held]
    if len(asks) != 1 or not (leaves := [one for one in asks[0].held.get("without", ()) if one.names or one.remarks]):
        return given
    if len(leaves) > 1 and (asks[0].unread or not re.search(r"(?:还要|再|同时|并且?)(?:去掉|扣除|排除|不(?:含|算|包括))", facts.question)
                            or re.search("或者?|还是|分别|另(?:一|做|列)", facts.question)):
        return given  # Two different lists may be intended. They must not be combined.
    names = tuple(dict.fromkeys([*given.get("without", ()), *(name for one in leaves for name in one.names)]))
    remarks = tuple(dict.fromkeys(word for one in leaves for word in one.remarks))
    if any(str(given.get(key, "\n")) in name or name in str(given.get(key, "\n")) for key in ("payer", "payee", "party") for name in names):
        return given  # What the one left out was paid may be looked at by itself.
    return {**given, **({"without": names} if names else {}), **({"without_summary": remarks} if remarks else {})}


def _strangers(facts, one):
    several = len({name for name in facts.holders if not re.fullmatch(r"[\d*]+", name)}) > 1
    return [value for key in ("payer", "payee", "party") if (value := one.given.get(key)) and value != "本方" and (several or value not in facts.holders)]


def _missing(facts, ask, one):
    """The kinds of conditions a search did not keep to."""
    return [kind for kind, some in ask.held.items() if not any(condition.fits(one) for condition in some)]


def _figures(given):
    return {Decimal(given[name]) for name in canvas_limits._LIMITS if name in given}


def _exact(facts, ask, one):
    """Whether a search kept to all that was asked, and to nothing that was not: that would leave payments out."""
    return not _differs(facts, ask, one)


def _differs(facts, ask, one):
    """The kinds of conditions in which a search is not what was read in the question."""
    more = {"time": one.days is not None, "hours": one.timed, "amount": bool({*canvas_limits._LIMITS} & one.given.keys()) and not facts.spoken, "people": bool(_strangers(facts, one)),
            **{kind: kind in one.given for kind in ("summary", "currency", "file", "without", "without_summary")},
            "way": bool({"payer", "payee"} & one.given.keys()) and (
                ask.combined or not _strangers(facts, one) and not ask.either)}
    if "without" in ask.held:
        more["without_summary"] = False
    return {*_missing(facts, ask, one), *(kind for kind, on in more.items() if on and kind not in ask.held)}


_KINDS = {"time": "时间", "hours": "时段", "amount": "金额", "currency": "币种", "people": "对方", "way": "收付方向", "summary": "摘要", "without": "不算在内的", "file": "文件"}


def file_limits(facts, one):
    """Describe a known missing scope before a file's first figure, even for several conditions at once."""
    asks = [ask for ask in read(facts) if ask.held]
    if len(asks) != 1:
        return ""
    missing = _missing(facts, asks[0], one)
    return "、".join(_KINDS[kind] for kind in missing if kind in _KINDS)


def _made_with(facts, one):
    """The kinds of conditions a search was made with, whatever the question says."""
    every = {*range(facts.books[0].toordinal(), facts.books[1].toordinal() + 1)}  # As good as no time at all.
    sides = {"payer", "payee"} & one.given.keys()
    return {kind for kind, on in (
        ("time", one.days is not None and not one.timed and not every <= one.days), ("hours", one.timed), ("amount", bool({*canvas_limits._LIMITS} & one.given.keys())),
        ("people", bool(_strangers(facts, one))), ("way", bool(sides)), *((kind, kind in one.given) for kind in ("currency", "summary", "without", "file"))) if on}


def _read_otherwise(facts, asks, ask, kept):
    """{the model's search: whether it keeps to all else that was read}, and the kinds of conditions in which it differs, where the
    program alone made the search that keeps to its own reading. Two readers who differ are no proof for either."""
    if not kept or any(one.block not in facts.completed for one in kept):
        return {}, []
    others, kinds = {}, set()
    mine = [one for one in _searches(facts) if one.block not in facts.completed]
    together = _together(facts, ask, kept, mine)
    both = {"payer", "payee"} <= {side for one in mine for side in ("payer", "payee") if one.given.get(side) == "本方"}
    for one in mine:
        if one in together or any(_exact(facts, other, one) for other in asks):
            continue
        apart = _differs(facts, ask, one)
        told = apart & _made_with(facts, one)
        if "way" not in ask.held and (both or "by" in ask.held or ask.either):
            told.discard("way")
        if "people" not in ask.held and all(any(value in name for name in facts.own) for value in _strangers(facts, one)):
            told -= {"people", "way"}  # Named or not, it is the case's own side.
        if "people" in told and any("people" not in _missing(facts, ask, other) for other in mine):
            continue  # It looked for the person asked for, and at another one besides.
        if told:
            others[one.block], kinds = apart <= told <= {"time", "hours", "amount"}, kinds | told
    return others, [word for kind, word in _KINDS.items() if kind in kinds]


def _halves(facts, ask, mine):
    """The model's searches that only together have the hours asked for: 22:00 to 23:59, and 00:00 to 01:00."""
    halves = [one for one in mine if one.timed and _differs(facts, ask, one) in ({"hours"}, {"hours", "way"})]
    whole = [{condition.fill.get("clock_from"), condition.fill.get("clock_to")} for condition in ask.held.get("hours", ())]
    ends = {one.start or "00:00" for one in halves} | {one.stop or "23:59" for one in halves}
    return halves if len(halves) > 1 and {"00:00", "23:59"} <= ends and any(None not in some and some <= ends for some in whole) else []


def _together(facts, ask, kept, mine):
    """Those of the model's searches that only together are what was asked, however they are cut."""
    # 4月, 5月 and 6月 searched one by one are 4月到6月.
    asked = [one.days for one in kept if one.days is not None]
    parts = [one for one in mine if asked and one.days is not None and one.days <= asked[0] and _differs(facts, ask, one) <= {"time"}]
    parts = parts if asked and frozenset().union(*(one.days for one in parts)) == asked[0] else []
    sides = []
    if ask.combined:
        # These two calls supplied complementary parts of a total. Never
        # add their figures: one transfer can have the person at both ends.
        # The independent combined search supplies the count and the split.
        party = ask.held["people"][0].fill["party"]
        by_side = {side: [one for one in mine if one.given.get(side) == party
                          and {"party", "payer", "payee"} & one.given.keys() == {side}
                          and _differs(facts, ask, one) == {"way"}]
                   for side in ("payer", "payee")}
        if all(by_side.values()):
            sides = by_side["payer"] + by_side["payee"]
    return [*parts, *sides, *_halves(facts, ask, mine), *_bands(facts, ask, mine)]


def _bands(facts, ask, mine):
    """The model's searches that only together have the amounts asked for: 2,000 to 10,000, and over 10,000."""
    bands = [one for one in mine if _differs(facts, ask, one) == {"amount"}]
    asked = next((condition.fill for condition in ask.held.get("amount", ())), {})
    marks = {Decimal(given[name]) for given in (asked, *(one.given for one in bands)) for name in canvas_limits._LIMITS if name in given}
    points = [canvas_limits._points(marks, one.given, facts.exact | marks) for one in bands]
    return bands if len(bands) > 1 and len(ask.held.get("amount", ())) < 2 and set().union(*points) == set(canvas_limits._points(marks, asked, facts.exact | marks)) else []


def _alone(facts, ask, kept):
    """Whether the program alone read this in the question: no search of the model's kept to all of it."""
    if not ask.held or not kept or any(one.block not in facts.completed for one in kept):
        return False
    # Grouped another way, the same payments are added up.
    spare = {"by", "way"} if "by" in ask.held and "way" not in ask.held else {"by"}
    mine = [one for one in _searches(facts) if one.block not in facts.completed]
    if any(_differs(facts, ask, one) <= spare for one in mine):
        return False
    if _together(facts, ask, kept, mine):
        return False
    sides = [one.given for one in mine if _differs(facts, ask, one) == {"way"} and "way" not in ask.held]
    return not {"payer", "payee"} <= {side for given in sides for side in given}


def _searches(facts):
    return [one for one in facts.searches if "trade_no" not in one.given]


_EACH = re.compile("(?:哪些|哪几笔|什么)(?:流水|转账|交易|钱|款|付款|收款|支出|收入|往来|记录|费)?(?:$|[?？。,，])|明细|逐笔|列出|列一下|哪几笔")
LISTED = 20  # So many payments a search of the program's own lists where the question asks which they were.


def listing(facts, given):
    return {**given, "order": "时间从早到晚", "limit": LISTED} if given and _EACH.search(facts.question) and not {"by", "order"} & given.keys() else given


def lacking(facts):
    """[the searches the program has still to make for what was asked]"""
    made = []
    for ask in read(facts):
        if not ask.alone or not ask.held and ask.unread:
            continue
        exact = [one for one in _searches(facts) if _exact(facts, ask, one) and not (ask.either and {"payer", "payee"} & one.given.keys())]
        kinds = {kind: some for kind, some in ask.held.items() if kind != "without"}
        each = next((kind for kind, some in kinds.items() if len(some) > 1), None)
        if exact and (not each or all(any(condition.fits(one) for one in exact) for condition in kinds[each])):
            continue
        if any(not condition.fill for some in kinds.values() for condition in some) or sum(len(some) > 1 for some in kinds.values()) > 1:
            continue
        for condition in kinds[each] if each else (None,):
            if condition and any(condition.fits(one) for one in exact):
                continue
            given = {}
            for kind, some in kinds.items():
                given.update((condition if kind == each else some[0]).fill)
            if "party" in given and (side := {"payer", "payee"} & given.keys()):
                given["payee" if side == {"payer"} else "payer"] = given.pop("party")
            given = {key: value for key, value in given.items() if value is not None}
            if "by" in given and "order" in given:
                del given["order"], given["limit"]
            given = listing(facts, given)
            if given not in made:
                made.append(given)
    return made[:4]


def told(facts):
    """(what the answer says before any figure, the results that kept to all that was read, those that did not,
    whether each part of the question has one that did)"""
    asks, words, exact, off, whole, second = read(facts), [], set(), set(), True, set()
    searches = facts.searches
    if facts.pieces and searches and not facts.documents and not _file(facts) and _OF_FILE.search(facts.worded):
        words += [one for one in facts.files if not any(one != other and other in one for other in facts.files)]
    for ask in asks:
        plain = _searches(facts)
        # SYN0006 对方的流水 asks of one payment, which the case as a whole does not answer.
        kept = [one for one in plain if _exact(facts, ask, one)] if ask.held or not ask.numbers else []
        exact |= {one.block for one in kept}
        words += ask.unread
        if ask.either:
            words.append(ask.verb)
        if ask.numbers and not kept:
            whole = False
            continue
        if not kept:
            whole = False
            if plain:
                best = min((_missing(facts, ask, one) for one in plain), key=len)
                near = [_figures(one.given) for one in plain if _missing(facts, ask, one) == best]
                words += [(Edge if kind == "amount" and _figures(condition.fill) and _figures(condition.fill) in near else str)(condition.words)
                          for kind in best for condition in ask.held[kind]]
                # 把甲和乙之间的往来写成说明: both persons, and not only those of May.
                words += [condition.words for some in ask.held.values() if len(some) > 1 for condition in some if not any(condition.fits(one) for one in plain)]
                beyond = set.intersection(*(_differs(facts, ask, one) & _made_with(facts, one) - ask.held.keys() for one in plain)) - {"people", "way"}
                if not ask.unread and ask.held:
                    words += [Extra(word) for kind, word in _KINDS.items() if kind in beyond]
            elif not facts.flows:
                continue
        else:
            words += [condition.words for condition in ask.held.get("amount", ()) if isinstance(condition.words, Vague)]
            words += [condition.words for some in ask.held.values() if len(some) > 1 for condition in some if not any(condition.fits(one) for one in kept)]
        others, kinds = _read_otherwise(facts, asks, ask, kept) if not ask.unread else ({}, [])
        if ask.unread:
            # 付给个人的 is not read, and the model's 付给吴三 may be just that.
            second |= {one.block for one in plain if not _missing(facts, ask, one) and "amount" not in _differs(facts, ask, one)}
            # 一万多 beside 超过三万, or 五一后 beside 6月: the model's other amount or time may be what that word says.
            guessed = {kind for kind, shape in (("amount", _VAGUE), ("time", _TIMELY), ("hours", _CLOCKED)) if any(shape.search(word) for word in ask.unread)}
            second |= {one.block for one in plain if guessed and _differs(facts, ask, one) <= guessed}
        if kinds:
            words.append(Twice("、".join(kinds)))
            words[-1].blocks = tuple(others)
            second |= {block for block, near in others.items() if near}
        elif not ask.unread and _alone(facts, ask, kept):
            words.append(Alone("、".join(dict.fromkeys(_heading(one.block) for one in kept))))
            words[-1].free = bool(facts.flows or facts.nothing or facts.lost)
            words[-1].none = len({"people", "amount", "currency", "summary", "file"} & ask.held.keys()) > 1 and all(one.block.startswith("**没有查到") for one in kept)
    if exact and whole:
        off = {one.block for one in searches if "trade_no" not in one.given} - exact - second
    if any("time" in ask.held for ask in asks) and not facts.weekdays:
        words += [Weekday(word) for word in facts.namesakes if not re.search(rf"[日号]\({word}\)", unicodedata.normalize("NFKC", facts.question)) and any(word in str(condition.words) for ask in asks for condition in ask.held.get("time", ()))]
    if exact and whole:
        # Read once more by something that does not know how it was read.
        said = "".join(map(str, words))
        words += [word for word in canvas_guard.numbers(_ledger_words(facts, _file(facts)), [*facts.known, *facts.weekdays, *facts.remarks, *facts.own], [one for one in searches if one.block in exact])
                  if word not in said and canvas_dates._digits(word) not in canvas_dates._digits(said)]
        # 四位 and 位数 are 四位数.
        words = [next((other + word[1:] for other in words if type(word) is str and type(other) is str and other != word and other[-1:] == word[:1]
                       and other + word[1:] in facts.question), word) for word in words]
        words = [word for word in words if type(word) is not str or not any(type(other) is str and word != other and other.startswith(word) and other in facts.question for other in words)]
    words = [word for word in dict.fromkeys(words) if word]
    return words, exact, off, bool(exact) and whole


def _has(one, word):
    values = [_even(str(one.given[key])) for key in ("payer", "payee", "party", "summary", "file") if key in one.given and one.given[key] != "本方"]
    # 剔除测试周二后的全部支出 has the name in it, and asks for all the others: what stands beside the name must limit nothing.
    return any(word in value or len(value) > 1 and value in word and not _PLAIN.sub("", word.replace(value, "")) for value in values) or one.timed and bool(_PART_OF_DAY.fullmatch(word))


def _heading(block):
    line = block.splitlines()[0]
    return re.sub("（本案本方账户.*", "", line[line.find("**：") + 3:] if line.startswith("**没有查到") else line).strip("*")


def said(words, shown):
    """The sentence that stands before all figures. `shown`: the results below it."""
    vague, days = ([word for word in words if isinstance(word, kind)] for kind in (Vague, Weekday))
    twice = "、".join(dict.fromkeys(kind for word in words if isinstance(word, Twice) for kind in word.split("、")))
    others = [block for word in words if isinstance(word, Twice) for block in word.blocks]
    away = [] if {*others} & {*shown} else [_heading(block) for block in others]
    free = any(isinstance(word, Alone) and word.free for word in words)
    joint = "”“".join(word for word in words if isinstance(word, Alone) and word.none)
    alone = "”“".join(word for word in words if isinstance(word, Alone))
    edges = "、".join(f"“{word}”" for word in words if isinstance(word, Edge))
    extra = "、".join(word for word in words if isinstance(word, Extra))
    words = [f"“{word}”" for word in words if not isinstance(word, (Vague, Twice, Weekday, Alone, Edge, Extra))]
    return "\n\n".join(filter(None, [
        *(f"注意：问话里的“{word}”按星期{word[-1]}查，没有按本案里叫“{word}”的人查。" for word in days),
        f"注意：问话里的{'、'.join(words)}这次没有用作查询条件，以下结果没有按它筛选或计算，不能直接当作答案。" if words else "",
        f"注意：以下结果还限定了{extra}，问话里没有提到，所以不是问话要的全部。限定的内容见结果的标题。" if extra else "",
        f"注意：问话里的{edges}是按标题写的金额查的，和程序的读法不同：正好等于这个数的算不算在内，两边不一样。" if edges else "",
        f"注意：问话里的{'、'.join(f'“{word}”' for word in vague)}没有说明是多少，以下按标题写的金额查，其他金额的没有列出。" if vague else "",
        f"注意：对问话里的{twice}，程序和模型的读法不同。" + (
            f"以下是程序按问话原话查到的。模型另按“{'”“'.join(away[:2])}”查过，没有列出。" if away else "排在最前的是程序按问话原话查到的，各项标题写明了各自的条件。") if twice else "",
        f"注意：程序把“{joint}”当作要同时符合的条件查，没有一笔同时符合。只符合其中一部分的流水，这里没有算进去。" if joint else "",
        f"以下是程序按“{alone}”查的，{'模型自己写的查询没有和它核对过' if free else '模型没有按同样的条件查过'}。问话里如果还有别的条件，这里没有用上。" if alone and not words and not twice else ""]))
