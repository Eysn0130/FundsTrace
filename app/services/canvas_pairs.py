"""Who paid whom, where the question says so outright.

林合成付给周测试多少 names both sides and the way between them. A small model often fills in only one of the two and
answers another question, so the program reads them itself, over what the model filled in. It therefore reads only
sentences it knows whole: two people and no third, each named once, and between and beside them nothing but the words
listed here. All else is left to the model.
"""
import re

_FIRM = r"(?:股份有限公司|有限责任公司|有限公司|股份公司|公司|集团)$"
_COMMON = re.compile(r"(?:有限|责任|股份|集团|公司|商行|贸易|物流|科技|实业|建材|咨询|代理|中心|经营部|工作室|服务|商贸)+")
_STOP = "，,。.？?！!；;：:"
_NUMBER = "[0-9零〇一二两三四五六七八九十]"
# When, how often and how surely: nothing that says who.
_DATE = rf"(?:{_NUMBER}{{1,4}}(?:年|月份?|[日号])|今年|去年|前年|本月|上个?月|上午|下午|晚上|凌晨|[以之]?[前后]|到|至|期间|这?一?天|每个?月|每年)"
# One word is one choice, taken for good: a long question that fits nothing is not tried in every way.
_WORDS = rf"一共|总共|合计|累计|共计|共|曾经?|陆续|直接|实际|到底|究竟|都|又|也|有没有|是否|是不是|有|在|{_DATE}|名下|(?:的|这个|那个)?(?:银行)?账户|的卡|里"
_FILL = rf"(?>{_WORDS})*+"
_MONEY = r"(?:钱|款项?|账)"
# To pay, but for 借: 借给 lends and 借 alone borrows, which is the other way round.
_PAY = r"(?:支付|付款|付|转账|转|汇款|汇|打款|打|划|拨|退款|退|还款|还|送)"
_DONE = r"(?:过|了|出|去|来|完)*"
_GAVE = re.compile(rf"{_FILL}(?:{_PAY}{_DONE}{_MONEY}?(?:给|到|往|入|进)?|借{_DONE}{_MONEY}?给)了?{_FILL}")
_GIVE = re.compile(rf"{_FILL}给了?")
_TOWARD = re.compile(rf"{_FILL}[向往给]")
_GOT = re.compile(rf"{_FILL}收(?:到|过|了|取|进)*{_FILL}")
_FROM = re.compile(rf"{_FILL}[从由]")
_THEN_PAID = re.compile(rf"{_FILL}{_PAY}")
_THEN_GOT = re.compile(rf"(?:那里?|那儿|处|手里)?{_FILL}(?:收|拿|得)")
_BEFORE = re.compile(rf"(?>请问?|帮我|麻烦|我想知道|想知道|查一?下?|看一?下?|问一?下?|核对一?下?|本案|案里|那么?|从|{_WORDS})*+")
# What may follow the second of the two, for the name to end there and to be all that is meant: not 的妻子, 和丁, 以外的人.
_AFTER = re.compile(
    rf"$|[{_STOP}]|{_PAY}|一共|总共|合计|共|有(?!限)|是|多少|几|{_MONEY}|过|了|吗|呢|没有|超过|不到|不足|大于|小于|大额|{_NUMBER}+(?:\.[0-9]+)?[万千百元块]|美元|人民币|港币|港元|欧元|最|每|{_DATE}|名下|账户|"
    r"的(?:$|[" + _STOP + rf"]|{_MONEY}|(?:货|运|租|借|退|还|尾|定|首付|预付|工程|服务|咨询|手续|材料|保证|押|往来)(?:款|费|金)|工资|流水|转账|汇款|金额|总额|合计|一共|总共|共|是|有|多少|几|那?笔|最|每|大额|超过|{_DATE})")
_RETURNED = re.compile("还(?:了|过|回|清|款|钱|多少|没|欠)|归还|退(?:了|过|回|还|款)|返还|收回|要回|借")
# What follows is asked of the next step the money took, or of what is left: the first step is not the answer.
_ONWARD = re.compile(rf"后来|然后|接着|随后|之后(?:又|再|他|她|它)|再|最后(?!一?[笔次行列])|最终|去了|去哪|哪里|哪儿|去向|流向|下落|用途|用[在来去到]|剩|他|她|它|又(?:{_PAY}|给)|{_PAY}{_DONE}(?:给|到|往)|给了?(?:谁|哪)")
# All that may stand beside the two and the verb where their whole sum is asked for, and nothing narrower.
_PLAIN = re.compile(rf"(?>请问?|帮我|麻烦|我想知道|想知道|查一?下|看一?下|{_PAY}|借给|给|过|了|到|入|向|往|从|由|钱|款项?|收|取|进|那里?|的|一共|总共|合计|累计|共|都|是|有|没|多少|几|笔|次|总额|金额|吗|呢|啊|元|[{_STOP}和项数])*+")
# Beside the one own person named, words that make the question another's, everyone's, or everyone else's.
_WIDER = re.compile("除|大家|不算|不含|不包括|不计|不要|以外|之外|其他|其它|其余|别的|别人|占|本方|本案|全案|案里|案件|整个|所有|全部人|各|分别|双方|两人|比")
_THEIRS = rf"(?:{_MONEY}|账户|卡|流水|支出|收入|付出|[付收]款(?!方|人|账|户|卡|单位|行|银)|转账|汇款|开支|往来|进账|出账|钱|总|合计|一共|总共|$|[{_STOP}])"


# After the one name nothing else either: 周测试公司 and 周测试的妻子 are others.
_ALONE = re.compile(rf"{_FILL}(?:的{_THEIRS}|的银行|{_AFTER.pattern}|把|将|主要|总|全年|平均|什么时候|哪|谁|通过|银行|收|支|进|出|向|往|从|由|给|对外|那|这|本人|自己|借|买|花|拿|得|卡|流水|往来|大概|大约)")


# The rest of the sentence, whole: when, how much, of what. Any other word may ask of another payment.
_NARROW = re.compile(rf"(?:{_FILL}(?:{_PAY}|收|拿|得))?(?>{_DATE}|给|过|了|的|那?笔|工资|流水|转账|汇款|明细|(?:货|运|租|尾|定|首付|预付|工程|服务|咨询|手续|材料|保证|押|往来)(?:款|费|金)|{_MONEY}|一共|总共|合计|累计|共|都|是|有(?!限)|没有|多少|几|次|总额|金额|吗|呢|啊|元|美元|人民币|港币|港元|欧元|超过|不到|不足|大于|小于|以上|以下|大额|{_NUMBER}+(?:\.[0-9]+)?[万千百元块]*|最[大小早晚后多少高低]|第一|哪一?天|什么时候|每|[{_STOP}])*+")


# A longer name that begins with the one: 周测试有色金属公司, 周测试花店. The books have no such party, or it would have been found.
_LONGER = re.compile(rf"(?:(?!{_PAY}|收|给|哪|在|通过|买|借|到|多少|几|共|[的把从向在是{_STOP}]).){{0,10}}(?:公司|集团|商行|店|厂|中心|经营部|工作室)")


def _surfaces(names):
    """How each name may be put: whole, without 有限公司, or by an end of it that is no other's."""
    whole = {name: name for name in names}
    short = {}
    for name in names:
        forms = {re.sub(_FIRM, "", name)} | {name[at:] for at in range(1, len(name) - 2)}
        for form in forms - {name}:
            if len(form) > 2 and not _COMMON.fullmatch(form):
                short.setdefault(form, set()).add(name)
    return {**{form: one for form, owners in short.items() if len(owners) == 1 for one in owners
               if not any(form in other for other in names if other != one)}, **whole}


def _said(db, question):
    """(the question run together, [(name, where it starts and ends)], the case's own people among them)."""
    question = re.sub(r"[\s“”\"'「」]", "", question)
    rows = db.execute("""select n.name,bool_or(n.own) from party_names n where known and length(n.name)>1
            and contains(?,right(regexp_replace(name,?,''),2)) group by 1
        union select distinct n.number,p.own from party_numbers n join parties p on p.party=n.party
            where length(n.number)>if(regexp_matches(n.number,'[A-Za-z]'),4,5) and contains(?,n.number)""", [question, _FIRM, question]).fetchall() if question else []
    surfaces = _surfaces({name for name, _ in rows})
    found = re.finditer("|".join(map(re.escape, sorted(surfaces, key=len, reverse=True))), question) if surfaces else ()
    return question, [(surfaces[one[0]], one.start(), one.end()) for one in found], {name for name, mine in rows if mine}


def _pair(question, found):
    if len(found) != 2 or found[0][0] == found[1][0]:
        return ()
    (first, start, end), (second, again, last) = found
    before, between, after = re.split(f"[{_STOP}]", question[:start])[-1], question[end:again], question[last:]
    if _LONGER.match(after) or not _BEFORE.fullmatch(before) or not (_AFTER.match(after) or _THEN_GOT.match(after)):
        return ()
    if _GAVE.fullmatch(between):
        return () if _RETURNED.search(after) or _ONWARD.search(after) else (first, second)
    if _GIVE.fullmatch(between) or _TOWARD.fullmatch(between):
        # 给周测试转了多少: the verb comes after, and 借 there would turn it round.
        paid = _THEN_PAID.match(after)
        rest = after[paid.end():] if paid else after
        if _ONWARD.search(rest):
            return ()
        if paid:
            return () if _RETURNED.search(rest) else (first, second)
        plain = between.rstrip("了").endswith("给") and re.match(rf"了?{_FILL}(?:多少|几|{_MONEY})", after)
        return (first, second) if plain and not _RETURNED.search(after) else ()
    if _GOT.fullmatch(between) or _FROM.fullmatch(between) and _THEN_GOT.match(after):
        return () if _RETURNED.search(after) or _ONWARD.search(after) else (second, first)
    return ()


def apart(question, own):
    """Whether two or more of the case's own people are named, and not side by side: 甲和乙付出 has both on one side."""
    question = re.sub(r"[\s“”\"'「」]", "", question)
    said = [name for name in own if name and name in question]
    said = sorted((name for name in said if not any(name != one and name in one for one in said)), key=len, reverse=True)
    if len(said) < 2:
        return False
    one = f"(?:{'|'.join(map(re.escape, said))})"
    beside = re.search(rf"{one}(?:(?:以及|[和及与跟同、，,]){one}){{{len(said) - 1}}}(?!(?:两人|两个|二人|俩|他们)?(?:之间|互|相互|彼此|往来|来往))", question)
    return not (beside and all(name in beside[0] for name in said) and all(question.count(name) == 1 for name in said))


def leads(question, name):
    """Whether the question opens with this name as the one who does what it asks about."""
    before, found, after = re.sub(r"[\s“”\"'「」]", "", question).partition(name)
    return bool(found) and not before.endswith("从") and bool(_BEFORE.fullmatch(before)) and not re.search(
        rf"[{_STOP}].*?[给向往从由][他她它]", after)  # 周测试是谁？一共付给他多少


def read(db, question):
    """((payer, payee) or (), the one own person named where the case has several or "")."""
    question, found, own = _said(db, question)
    people = {name for name, _, _ in found}
    rest = question
    if found and not re.search("[给向往到]$", question[:found[0][1]]):  # Whom the one named paid are others than they, and no wider question.
        rest = question[:found[0][2]] + re.sub("给(?:别人|他人|其他人)", "", question[found[0][2]:])
    rest = re.sub("各(?=(?:做|列|写|出|生成|导出|整理)?成?(?:一?[张份个]|一))", "", rest)  # 付款和收款各做一张表 is still one person's.
    if len(people) != 1 or not people <= own or _WIDER.search(rest):
        return _pair(question, found), ""
    if any(_LONGER.match(question[end:]) or not _ALONE.match(question[end:]) or re.search("(?:[和及与或跟同、替帮代让叫]|通过|经由?|去掉|抛开|其中)$", question[:start]) for _, start, end in found):
        return (), ""
    several = db.execute("select count(distinct label) from parties where own").fetchone()[0] > 1
    return (), people.pop() if several else ""


def clear(db, question):
    """Whether nothing after the two asks of anything but this payment, so that sides filled in otherwise are a slip."""
    question, found, _ = _said(db, question)
    if not _pair(question, found):
        return False
    between, after = question[found[0][2]:found[1][1]], question[found[1][2]:]
    if _GAVE.fullmatch(between):
        return bool(_whole(question, found) or _NARROW.fullmatch(after)) and not re.search("[收拿得]", after)
    # The verb is still to come: 从甲那里收了, 向乙转入.
    after = re.sub(rf"^((?:那里?|那儿|处|手里)?{_FILL}{_PAY})[入进到]", r"\1", after)
    return bool(_whole(question, found) or _NARROW.fullmatch(re.sub("^(?:那里?|那儿|处|手里)", "", after)))


def _whole(question, found):
    rest = question
    for _, start, end in reversed(found):
        rest = rest[:start] + rest[end:]
    return _PLAIN.fullmatch(rest)


def plain(db, question):
    """(payer, payee) where the question asks for no more than what the one paid the other in all, or ()."""
    question, found, _ = _said(db, question)
    pair = _pair(question, found)
    return pair if pair and _whole(question, found) else ()


# Which side each one named is on: 林合成的付款, 付给林合成的钱. The reading is held to a file before it is written, so it
# knows a few plain forms and leaves all else open: what is open is shown both ways, never guessed at.
_ME = re.compile(r"本方(?:账户)?|我方|我们")
_HIM = re.compile(r"(?<!其)[他她](?!们|人)")
_OTHERS = re.compile(r"其他人|其它人|别人|他人|对方|大家")
# A side of the table or of a group, no way the money went: 按收款方汇总, 收款账号.
_SIDE = re.compile(r"(?:[付收]款(?:方|人|户名?|账[号户]|卡号|单位|银行|行)|(?:[流转汇][入出]|支付)方(?!式))(?:的)?(?:名称|姓名|户名|账[号户])?|支付(?:方式|平台)")
_UNIT = "[\ue000-\uf8ff]"
_NAMED_SIDE = re.compile(rf"([付收])款(?:方|人|单位)(?:是|为|[:：=])({_UNIT})|({_UNIT})(?:作为|是|为)([付收])款(?:方|人|单位)(?!是?谁)")  # 付款方：林合成
_LEFT_OUT = re.compile(rf"(?:不要|不用|不含|不算|不包括|不列|(?<!分)别[列算]|去掉|除去|排除|剔除)[^{_STOP}]{{0,8}}")
_GAP = (rf"(?>(?:的钱|的|在|于|对外|向外|{_DATE}|名下(?:的)?(?:银行)?(?:账户|账号|卡)?|把[钱款]|这边|所有|全部|每一?[笔次]|各笔|逐笔|历次|大额|(?:美元|港[币元]|人民币|欧元|日元|英镑)(?:的)?|(?:单笔)?\d[\d,.]*[万千]?元?(?:以[上下内]|及以[上下])(?:的)?|一共|总共|合计|共|都|曾经?|已经?|实际|分别|各自|"
        rf"(?:从|向|跟|给|往)(?:{_UNIT}|别人)(?:那里?|那儿|处|手里)?)*+)")
_OUT_WORD = r"(?:付款|付出|支付(?!宝)|支出|转出|汇出|打出|流出|出账|花(?:了|掉|出|的)|付(?:了|过|掉|的)|(?:付|转|汇|打|借|还|退|划|拨)(?:了|过|款|钱|账|出去|出)*(?:给|到|往)|(?:付|转|汇|打)(?:款|钱)?过?来|给了?(?=" + _UNIT + r"|别人|谁|哪))"
_IN_WORD = r"(?:收款|收到|收入|收进|收取|收(?:了|过|的)|进账|入账|得到|拿到)"
_PAYS, _GETS = re.compile(_GAP + _OUT_WORD), re.compile(_GAP + _IN_WORD)
_PAID_TO = re.compile(r"(?:付|转|汇|打|借|还|退|划|拨)(?:了|过|款|钱|账|出去|出)*(?:给|到|往|向)(?:了|过)?$")
_TO = re.compile(r"(?:[给向往]|给了)$")
_TO_WHOM = re.compile(rf"(?:{_UNIT}|别人|谁|人|方)[^{_STOP}]{{0,6}}给了?$")
_THEN_PAYS = re.compile("(?!的)" + _GAP + r"(?:付|支付(?!宝)|转(?!入)|汇(?!入)|打(?=款|钱|了|过)|还(?=款|钱|了)|退(?=款|钱|了))")
_OF_MONEY = re.compile(r"(?:的)?(?:所有|全部|每一?笔)*(?:钱|款|货款|转账|汇款|付款)")
_GOT_FROM = re.compile(r"(?<!查)(?<!签)收(?:到|过|了|取)*$")
_FROM_WHOM = re.compile(r"[从向找跟]$")  # Not 由: 由林合成收款 is 林合成 receiving.
_FOR = re.compile(r"[替帮代为]$")
_APART = re.compile(r"[和及与跟、]|以及|还有")
_EXCEPT = re.compile(r"除|以外|之外|剔|去掉|扣掉|(?:不|(?<!分)别|勿)(?:要|用|含|算|包括|包含|列|计)(?:入|进)?(?!漏|忘|少|错)")
_THEN_GETS = re.compile(rf"(?!的)(?:那里?|那儿|处|手里)?{_GAP}(?:收|拿|得)")
_EITHER = re.compile(r"收付|付收|往来|来往|收支|双向|进出|互转|互相|相互|彼此|之间|被退|退回|收回")
_ANY_OUT = re.compile(r"付款|付出|支付(?!宝)|支出|转出|汇出|流出|出账|花了|花掉|[付转汇打](?:了|的|给)|借给|还给|退给")
_ANY_IN = re.compile(r"收款|收到|收入|收进|收取|进账|入账|转入|汇入|流入|收(?:了|的)|得到|拿到")
_AGAIN = re.compile(r"这些|这个|这[份张]|上面|以上|上述|刚才|前面|同样")


# 给林合成、周测试各做一个 Excel，列出付款: a file for those named, and one direction said by itself, as a table heading
# would say it. The payments are theirs. Any other word beside it, 谁付款 or 付给丙的钱, says more than that.
_FILE_WORD = r"(?:excel|word|ppt|powerpoint|pdf|xlsx|docx|文件|文档|报告|表格?)"
_SAID_ALONE = {"payer": r"付款|付出|支付(?!宝)|支出|转出|汇出|流出|出账|花了", "payee": r"收款|收到|收入|收进|收取|进账|入账|转入|汇入|流入"}
_BESIDE = (rf"(?:{_DATE}|的|各自?|分别|逐笔|逐一|每一?笔|所有|全部|他们|她们|两人|二人|每个?人|自己|名下|对外|按照?|月|日|并且?|再|也|都|只|仅|请|把|将|要|需要|列出来?|列明|列|写明|写上|写|放|做成?|整理成?|导出|统计|汇总|显示|包括|包含|"
           rf"内容是?|里面?|其中|表格?里?|文件里?|明细|流水|记录|情况|清单|报告|合计|总额|总数|金额|数额|笔数|时间|日期|币种|摘要|备注|账号|钱|款项?|了|过|是|有|和|及|以及|与|多少|几|一共|总共|共|大额|单笔|超过|大于|小于|"
           rf"[\d.]+万?元?|以[上下]|人民币|美元|港[币元]|欧元|一?[张份个页行]|(?:excel|word|ppt|powerpoint|pdf|xlsx|docx)|[、（）()“”\"])*+")
_ALONE_WAY = {side: re.compile(rf"{_BESIDE}(?:{words}){_BESIDE}", re.I) for side, words in _SAID_ALONE.items()}
_FILE_FOR = re.compile(rf"(?:请|麻烦|帮我|再|也|现在)*(?:给|为|替|把|将|按)?({_UNIT})(?:两人|二人|两个人|俩)?(?:各自?|分别|每人|都|单独|再)*(?:(?:做|制作|生成|导出|出|写|建|整理|列|弄)[成为出个]?)?"
                       rf"(?:(?:[一1]?[个份张]|[一1])(?=[^{_STOP}]))?(?:的|{_FILE_WORD})*", re.I)


# What else may stand beside it, said of the look, the order or the limits of the table. Any other clause may be a second
# wish, 回款也要 or 另附全部流水, and then nothing is settled.
_LAYOUT = re.compile(rf"(?:按照?别人|每组|写明|列明|注明|标明|表头|标题|首行|字体|字号|斜体|加粗|粗体|黑体|宋体|红色|蓝色|灰色|底色|颜色|居中|对齐|列宽|边框|横向|纵向|公式|格式|文字|数字|千分位|小数|保留|打印|谢谢|一下|设[为成]|不要|不用|只要|需要|分别|所有|全部|并且|"
                     rf"最后|末尾|最下面|按照|对方|时间|日期|月份|金额|数额|笔数|币种|摘要|备注|账号|卡号|序号|流水号|合计|总计|小计|总额|汇总|统计|分组|排序|排列|倒序|升序|降序|以及|大额|单笔|超过|大于|小于|不到|不足|以[上下]|人民币|美元|港[币元]|欧元|"
                     rf"{_FILE_WORD}|{_DATE}|[\d.]+(?:[张份个页行笔列位]|万?元?)|每一?[张份个页行笔列]?|第?[一二两三][张份个页行列位]?|各自?|要有?|加上?|写上?|[的请把将标用是为成有都也再并按分月日排从由到大小早晚高低多少新旧先后和及与、（）()“”\"])*+", re.I)
_SAVED_AS = re.compile("(?:并且?|再|都|分别|各自|文件)*(?:另?保?存(?:[一1]?份)?[为成到在入]?|放[到在]|[命取]名[为成叫]?|叫做?|文件名为?)")
# At the head of its clause or right behind what is wanted: 不要去掉收款 wants it.
_REFUSED = re.compile(rf"(?:^|(?<=[{_STOP}款出账进到入]))(?:不要|不用|不含|不算|不包括|不列|(?<!分)别列|去掉|剔除)(?:列出?|写|放|包括)?(?:(?P<payer>{_SAID_ALONE['payer']})|(?P<payee>{_SAID_ALONE['payee']}))(?:的?(?:钱|明细|流水|记录))?(?=$|[{_STOP}])")
# 付款和全部流水, 付款（包括全部流水）, 与他们的付款: more than the payments of those named, or perhaps another's.
_MORE = re.compile(rf"[和与跟及][他她]们|(?:流水|明细|记录)(?:和|及|与|以及|、).*(?:{'|'.join(_SAID_ALONE.values())})|(?:和|及|与|以及|、|再|也|并).{{0,4}}(?:流水|明细|记录)|"
                   r"(?:包括|包含|[（(]).*(?:流水|明细|记录)|(?:流水|明细|记录).*(?:包括|包含|[（(])|"
                   r"(?:以及|[和及与]|加上?|包括|包含)(?:全部|所有)|(?:全部|所有)的?[也都]?要?$")
# Where and as what the files are kept, 林合成付款 和 周测试付款 or 本案文件夹, and nothing else: 付款和进项两张表 is a second wish.
_WAY_NAME = rf"(?:{'|'.join(_SAID_ALONE.values())})(?:明细|汇总|记录|情况|报告|表)*+"
_FILE_NAME = rf"(?>{_UNIT}(?:的)?(?:{_WAY_NAME})?(?:{_FILE_WORD})?)"
_KEPT = re.compile(rf"(?:[和、及与]?{_FILE_NAME}(?:[和、及与]{_FILE_NAME})*+|{_WAY_NAME}(?:{_FILE_WORD})?|(?:本案|案件|这个|桌面|电脑|文件夹|目录|里面?|中|上|下|到|各自的?|[一1]?[张份个]|姓名|名字|{_FILE_WORD})*+)", re.I)
_ENDING = re.compile("(?:xlsx?|docx?|pptx?|pdf)", re.I)


def _for_whom(text):
    """The words with 林合成付款 in place of the file that is made for 林合成, where all the rest says but one direction,
    else "". Read before anything is taken out of them: 收款不要 and 不要漏掉收款 are no plain wish."""
    refused = {side for one in _REFUSED.finditer(text) for side in ("payer", "payee") if one[side]}
    parts, sides, files, names = re.split(f"([{_STOP}])", _SIDE.sub("", _REFUSED.sub("", text))), set(), [], []
    for at in range(0, len(parts), 2):
        part = parts[at]
        one = _FILE_FOR.match(part)
        # A list, a file or a verb of making: 林合成付款 alone is read below.
        rest = part[one.end():] if one and re.search(rf"各|分别|每人|做|制作|生成|导出|整理|{_FILE_WORD}", one[0]) else None
        if rest is not None and not re.search(_UNIT, rest):
            files.append((at, one[1]))
            part = rest
        elif kept := _SAVED_AS.match(part) or at and at - 2 in names and parts[at - 1] == "." and _ENDING.match(part):
            if not _KEPT.fullmatch(part, kept.end()):
                return ""
            names.append(at)  # 分别保存为 甲付款.xlsx 和 乙付款.xlsx: what the files are called, with or without their endings.
            continue
        elif re.search(_UNIT, part):
            continue  # Whoever is named there is read with the words beside them.
        told = [side for side, way in _ALONE_WAY.items() if way.fullmatch(part)]
        # 给林合成做一张付款表 may be a table of what was paid to them.
        if _MORE.search(part) or told and (part is rest and not re.match("并|列|写|只|内容|里|包", part)) or not told and not _LAYOUT.fullmatch(part):
            return ""
        sides.update(told)
    if not files or len(sides) != 1 or sides & refused or any((_ANY_IN if sides == {"payer"} else _ANY_OUT).search(parts[at]) for at in names):
        return ""
    for at in names:
        parts[at] = ""
    for at, unit in files:
        parts[at] = unit + ("付款" if sides == {"payer"} else "收款")
    return "".join(parts)


def turned(db, text, asked_ways, question):
    """Whether words that call a file or a section say the direction that the question, read as `asked_ways`, does not ask about:
    周测试收款表 for the payments of 周测试. Said as 付款 or 收款, the one asked for, or ""."""
    text = re.sub(r"[_\s]|(?<![A-Za-z0-9])[-—–·]|[-—–·](?![A-Za-z0-9])", "", text)  # A dash may be within a name.
    says, other = (bool(pattern.search(_SIDE.sub("", re.sub("按[付收]款|[付收]款(?=对象|商|公司|来源|客)", "", text)))) for pattern in (_ANY_OUT, _ANY_IN))
    if says == other or not asked_ways or _EITHER.search(text):
        return ""
    side = "payer" if says else "payee"
    against = "payee" if says else "payer"
    asked = "付款" if other else "收款"
    joined, found, _ = _said(db, text)
    # Without the names, which may have such words in them, and with no word more than a heading has.
    bare = "".join(joined[left:right] for left, right in zip([0, *(end for _, _, end in found)], [*(start for _, start, _ in found), len(joined)]))
    says_so = bool(_ALONE_WAY[side].fullmatch(_SIDE.sub("", _ME.sub("", bare))))
    # 付款明细 is a fair name for what was paid to somebody, where the question says 付给.
    plainly = len(asked_ways) == 1 and against in asked_ways and not (_ANY_OUT if says else _ANY_IN).search(_SIDE.sub("", question))
    if found or _ME.search(text):
        read, wanted = ways(db, text), set(asked_ways.get(against, ()))
        if read:  # 林合成付给周测试 is what 周测试 received, too.
            return asked if wanted & set(read.get(side, ())) and not wanted & set(read.get(against, ())) else ""
        return asked if plainly and says_so and found and wanted >= {name for name, _, _ in found} else ""
    return asked if plainly and says_so else ""


def named(db, question):
    """(everyone the question names, in its order, whether it is about what went between two of them). Where nobody is
    named but those it wants left out, the case's own side stands for all the others: None. Whether 除了甲的，还要 leaves
    甲 out or adds to them is not read, so that nobody's payments are missing."""
    question, found, _ = _said(db, question)
    left = [part.span() for part in re.finditer(f"[^{_STOP}]+", question) if _EXCEPT.search(part[0])]
    out = [any(start <= at < end for start, end in left) for _, at, _ in found]
    people = [] if out and all(out) else list(dict.fromkeys(name for name, _, _ in found))
    between = not any(out) and len(found) == len(people) == 2 and re.fullmatch(r"[和及与跟同、]|以及", question[found[0][2]:found[1][1]]) \
        and re.match("之间|相互|互相|彼此|的?(?:往来|来往|互转)", question[found[1][2]:])
    return people or [None] * any(out), bool(between)


def people(db, text):
    """Everyone these words name, once each: a heading, or the name of a file."""
    return list(dict.fromkeys(name for name, _, _ in _said(db, text)[1])) if text else []


def left_out(db, question):
    """The parts that want somebody left out, 除了付给周测试的, in the question's words."""
    question, found, _ = _said(db, question)
    return [part[0] for part in re.finditer(f"[^{_STOP}]+", question)
            if _EXCEPT.search(part[0]) and any(part.start() <= start < part.end() for _, start, _ in found)]


_AND = re.compile("[、，,；;和及与]|以及|还有|并且?")


def chain(db, question, whole=False):
    """[(payer, payee), …] of 甲付给乙、乙付给丙的钱: every payment put whole, with both its people, and nothing else that
    says who. [] for any other question. `whole`: and nothing that says when, how much or in what money."""
    question, found, _ = _said(db, question)
    if len(found) < 4 or len(found) % 2 or _EXCEPT.search(question) or _EITHER.search(question) or _RETURNED.search(question):
        return []
    if whole and re.search(rf"{_DATE}|[0-9]|[年月日元]|大额|小额|以[上下内]|超过|不到|不足|[美港欧日]|只|仅|用途|摘要|备注", re.sub("(?:付|转|汇|打|借)[了过]?到", "", "".join(
            question[left:right] for left, right in zip([0, *(end for _, _, end in found)], [*(start for _, start, _ in found), len(question)])))):
        return []
    pairs = [(found[at], found[at + 1]) for at in range(0, len(found), 2)]
    before, after = re.split(f"[{_STOP}]", question[:found[0][1]])[-1], question[found[-1][2]:]
    if not re.fullmatch(rf"(?:{_BEFORE.pattern})(?:把|将|列出|导出)?", before) or not re.match(rf"$|[{_STOP}]|的?(?:{_MONEY}|付款|转账|汇款|流水|明细)|各?(?:一共|总共|共)?(?:多少|几)", after) \
            or _LONGER.match(after) or _ONWARD.search(after):
        return []
    # A second wish, 另加本方的付款汇总, is not theirs.
    further = re.sub(rf"^的?(?:所有|全部)?(?:{_MONEY}|付款|转账|汇款)?的?(?:流水|明细|记录)?", "", after)
    if _ANY_OUT.search(further) or _ANY_IN.search(further) or _ME.search(further) or re.search("全案|本案的|整个案|全部|所有|其他|流水|明细|汇总|往来", further):
        return []
    for (one, _, end), (other, start, _) in pairs:
        if one == other or not re.search("[给到往]了?$", question[end:start]) or not _GAVE.fullmatch(question[end:start]):
            return []
    if not all(_AND.fullmatch(question[left[1][2]:right[0][1]]) for left, right in zip(pairs, pairs[1:])):
        return []
    return list(dict.fromkeys((one[0], other[0]) for one, other in pairs))


# 给甲、乙各做一个 Excel. 各做一张表 may be two sheets of one file, and 分别导出到一个 Excel is one file.
_OWN_FILE = re.compile(r"(?:各自?|每个?人|一人)(?:都|再|单独|分别)*(?:(?:做|制作|生成|导出|出|写|存|建)[成为]?(?:[一1][个份])?|[一1][个份])[^，,。；;一二两三四五\d、表张页在到进里同]{0,6}"
                       r"(?:excel|word|ppt|pdf|xlsx|docx|文件|文档|报告)", re.I)


def own_files(db, question):
    """Those who are each to have a file of their own: the ones named in that clause, or all where it names none."""
    question, found, _ = _said(db, question)
    said = next((one for one in re.finditer(f"[^{_STOP}]+", question) if _OWN_FILE.search(re.sub(r"\s", "", one[0]))), None)
    names = [name for name, _, _ in found]
    return ([name for name, start, _ in found if said.start() <= start < said.end()] or names) if said else []


def first_of_two(question, name, side):
    """Whether what the own side paid or received is asked for first, and the named person's only after it:
    超过三万的收款和付给周测试的钱. A search for the first is no slip."""
    return bool(side) and any(name not in first and name in rest and (_ANY_OUT if side == "payer" else _ANY_IN).search(first)
                              for first, rest in [re.split(r"[和与及]|以及", question, maxsplit=1)] * bool(re.search(r"[和与及]", question)))


def ways(db, question, before=None, words=None):
    """`_ways`, with the person's whole `words`, from which `question` has lost the names of files: 保存为 往来明细.xlsx may
    ask for more than the 付款 beside it, and only the whole words say so."""
    if not words or words == question:
        return _ways(db, question, before)
    return _ways(db, words, before, True) or _ways(db, question, before, False)


def _ways(db, question, before=None, made=None):
    """{"payer": [names], "payee": [names]} of those the question names, None among them the case's own side, or None
    where it does not say it plainly of each. Sure are one clause, one verb, and at most a list on one of its sides. All
    else is left open, chains, exceptions and doubtful pronouns, and shown both ways. `before`: the same of the question before, which 他 and 上面的 speak of.
    `made`: whether to read only a file made for those named, or all but that."""
    question, found, _ = _said(db, question)
    units, text, at = [], "", 0
    for (name, start, end), (_, further, _) in zip(found, [*found[1:], ("", len(question), 0)]):
        if _LONGER.match(question[end:further]):
            return None
        between = question[at:start]
        if units and text.endswith(chr(0xE000 + len(units) - 1)) and re.fullmatch(r"[和及与跟、,，]|以及", between):
            units[-1].append(name)
        else:
            text += between + chr(0xE000 + len(units))
            units.append([name])
        at = end
    text += question[at:]
    known = [name for names in (before or {}).values() for name in names]

    def stand(pattern, names):
        nonlocal text
        while one := pattern.search(text):
            text = text[:one.start()] + chr(0xE000 + len(units)) + text[one.end():]
            units.append(list(names))
    stand(_ME, [None])
    spoken = None
    if him := _HIM.search(text):
        # The one person named before in the same question, else the one of the question before.
        people = {name for names in units for name in names if name}
        nearer = len(re.split(f"[{_STOP}]", text[:him.start()])) > 1 and people <= {
            name for one in re.findall(_UNIT, re.split(f"[{_STOP}](?=[^{_STOP}]*$)", text[:him.start()])[0]) for name in units[ord(one) - 0xE000]}
        known = [*people] if people else known
        if len(known) != 1 or people and not nearer:
            return None
        stand(_HIM, known)
        spoken = nearer and known
    if any(_EXCEPT.search(part) and re.search(_UNIT, part) for part in re.split(f"[{_STOP}]", text)) or any(len(set(names)) < len(names) for names in units):
        return None
    theirs = made is not False and not _EITHER.search(_SIDE.sub("", text)) and _for_whom(_OTHERS.sub("别人", text))
    if made and not theirs:
        return None
    text = theirs or _LEFT_OUT.sub("", _OTHERS.sub("别人", text))
    text = _NAMED_SIDE.sub(lambda one: (one[2] or one[3]) + (one[1] or one[4]) + "了", text)
    if any(re.match(rf"的?(?:{_SIDE.pattern})", text[one.end():]) for one in re.finditer(_UNIT, text)):
        return None  # 林合成的付款方 are those who paid 林合成, or 林合成 as one of them.
    text = _SIDE.sub("", text)
    if _EITHER.search(text):
        return None
    if not units:
        # 把上面的付款做成 Excel: whose they are was said before.
        if not before or not _AGAIN.search(text) or any(before.get(side) and other.search(text) for side, other in (("payer", _ANY_IN), ("payee", _ANY_OUT)) if len(before) == 1):
            return None
        return before
    sides, spans = {}, []
    for one in re.finditer(_UNIT, text):
        ahead, after = re.split(f"[{_STOP}]", text[:one.start()])[-1], text[one.end():]
        told = {}
        for side, pattern in (("payer", _PAYS), ("payee", _GETS)):
            if match := pattern.match(after):
                told[side] = (one.end(), one.end() + match.end())
        paid = _PAID_TO.search(ahead) or _TO.search(ahead) and (_THEN_PAYS.match(after) or _TO_WHOM.search(ahead) and _OF_MONEY.match(after))
        got = _GOT_FROM.search(ahead) or _FROM_WHOM.search(ahead) and _THEN_GETS.match(after)
        if paid and paid.re is _PAID_TO and "payer" in told:
            return None  # 付给周测试、丙测试商行付给戊样例: the end of one payment and the start of the next.
        if paid:
            # 给周测试付款: the verb behind the name is the other's.
            told.pop("payer", None)
            told["payee"] = (one.start() - len(ahead), one.end() + (len(paid[0]) if paid.re in (_THEN_PAYS, _OF_MONEY) else 0))
        if got:
            told.pop("payee", None)
            told["payer"] = (one.start() - len(ahead), one.end() + (len(got[0]) if got.re is _THEN_GETS else 0))
        if not told and units[ord(one[0]) - 0xE000] == spoken:
            continue  # 周测试是谁？一共付给他多少: the name is there for 他 to speak of.
        if len(told) != 1 or ahead.endswith("给") and not paid or _FOR.search(ahead):
            return None  # 给林合成的付款做一张表 may be either.
        (side, span), = told.items()
        if spans and side not in sides and (span[0] >= one.end() or re.search(rf"{_APART.pattern}|[{_STOP}]", text[last:one.start()])):
            return None  # 林合成的付款和周测试的收款 are two wishes, and no payment of the one to the other.
        last = one.end()
        spans.append(span)
        for name in units[ord(one[0]) - 0xE000]:
            if name not in sides.setdefault(side, []):
                sides[side].append(name)
    if set(sides.get("payer", ())) & set(sides.get("payee", ())):
        return None
    rest = "".join(" " if any(start <= at < end for start, end in spans) else char for at, char in enumerate(text))
    if "payer" in sides and _ANY_IN.search(rest) or "payee" in sides and _ANY_OUT.search(rest):
        return None  # Asked for both, 付了多少收了多少.
    return sides
