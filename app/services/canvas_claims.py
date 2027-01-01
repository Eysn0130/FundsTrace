"""What the case's papers say was paid, set against what the books have.

戊测试说退了多少，流水里实际是多少 asks both. The record says 600.00 and the ledger 500.00: a person who is given only one of
the two is misled. So the program finds the passage itself, reads who is said to have paid whom, and puts both numbers in
one line, each with where it stands, and says whether the numbers are the same. Whether both speak of one and the same
payment is the person's to say: no list of words can tell that a sentence elsewhere in the paper takes it back. Where
the program cannot tell who paid whom it compares nothing and says so.
"""
from decimal import Decimal
import re

from . import canvas_library as library, canvas_pairs, canvas_paths

# Words for a paper, as 借款合同 or 还款期限, which ask of no payment.
_PAPER = re.compile(r"(?:借|还|付|退|收|汇|欠|贷|租|货)款(?:合同|协议|金额|期限|日期|方式|条件|时间|安排|计划|比例|编号|人|方|登记表|单|凭证|说明|条款|申请|到期)"
                    r"|支付(?:期限|日期|方式|条件|时间|安排|计划|比例)|收据|收条|借条|欠条|退款登记|交易(?:条件|条款)")
# Words that ask of money that moved, or of the books themselves.
_BOOKS = re.compile(r"流水|实际|账上|账面|账户|账号|卡号|银行|到账|到帐|入账|进账|转账|汇款|打款|往来|来往|交易|对得上|对不上|一致|相符|相等|核对|核实|查得到|能查|原件|第几行"
                    r"|(?:付|转|打|汇|还|退|收|给|支|花|借)(?:给|了|到|过|出|清|回|来|走|没|去|完|多少|几)|还没|支出|收入|付出|进来|出去|[付转打汇还退收]的?钱|笔(?!录|记|迹|误)|欠|余额|取现|提现|存入|存款|现金|消费|结清|付清|支付|兑现|履行|发生额|去向|对手|对家|拿|进了|资金")
_CLAIM = re.compile("说|称|讲|表示|承认|陈述|供述|交代|自述|主张|提到|写")
_OF_PAPERS = re.compile("资料|文档|纪要|催告函|函件|公函|见证人|登记表|发票|条款|利率|附件")
# What is made, or handed over with the question, or known of papers in general, is no matter of the case's own papers.
_ELSEWHERE = re.compile(r"起草|草拟|撰写|代写|仿写|[写拟做]一?[份个封篇]|生成|制作|翻译|上传|导入|怎么用|如何用|模板|文件|附件|这[份个张]|上面|刚才|@|\.\w{3,4}(?!\w)"
                        r"|一般|通常|往往|法律|法规|民法|规定|以下|如下|下面|总结|概括|什么是|什么叫|区别|意思|含义|作用|有效|合法|应该|应当|怎样才|如果|起诉|立案|诈骗|纠纷|注意|能不能|可以|能解除|劳动合同")
_DETAIL = re.compile("编号|见证|日期|期限|到期|利率|条款|约定|写的|写了|签|甲方|乙方|当事人|名称|内容")

_PAYS = r"(?:支付|垫付|给付|付|退还|退回|退|归还|返还|偿还|还|转账|转|汇|打|交付|交给|出借|借出|借给)"
# The same characters in words that pay no one.
_NOT_PAYS = re.compile(r"还(?=[说讲称是有没在问要会能想可])|转(?=[述告达而让交])|打(?=电话|算|听|官司|工)|汇(?=报|总)|退(?=出|休)|[付收退还汇转]款(?:方|人|凭证|单)|借款(?:人|合同)|交(?=代|往|易)")
_DENIED = re.compile(r"没有?(?!错|多久|几天|过多久|多长)|未(?!来)|不曾|并非|不是|从来不|拒绝|拒不|不肯|不愿|否认|不承认|不可能|不同意|尚欠|拖欠|仍欠|还欠|还差|下欠|欠"
                     r"|失败|退回来|被\S{0,8}?退|退票|撤销|撤回|不属实|不实|不符|不对|虚构|捏造|编造|假|作废|无效")
_OWED = re.compile("判令|判决|裁定|裁决|请求|诉请|责令|应(?!急|对|收账)|答应|承诺|保证|同意|约定|打算|准备|计划|愿意|需要?|须|要(?!好)|如果|假如|假使|倘若|若|只要|的话|想|催|请|将[于在会要]|会|可以|能|待|等到|以前|之前付|内付|内还")
_UNSURE = re.compile("记不|不清楚|不知道|不确定|不记得|说不|大概|大约|大致|可能|也许|好像|似乎|估计|左右|约(?!定)|差不多|听说|据说|多元|余元|来元|[多几余]万|[0-9][多余几]|是否|是不是|有没有|吗")
_YES = re.compile(r"\s*(?:是的?|对的?|嗯|没错|属实|有的?|确实|确有此事)(?:啊|呀)?\s*(?=[，。,.；;！!\s]|$)")
# Chinese numerals, or 1万5千, which no one amount can be read from.
_WORDED = re.compile(r"\d\s*[万千百]\s*\d|[一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟][一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟零〇]*(?:元|块|圆|美元|美金)")
_DAY = re.compile(r"(\d{4})\s*[-年/.]\s*(\d{1,2})\s*[-月/.]\s*(\d{1,2})")
_FINE = re.compile("违约金|逾期|滞纳金|利率|每日|日息|月息|总价|价款|单价|押金|余额")
_STOP = "，。；;！!？?\n"
SHOWN = 4
TITLE = "**资料与流水对照**"


def asks_books(question):
    """Whether the question asks of payments, and not only of what a paper says."""
    return bool(_BOOKS.search(_PAPER.sub(" ", question)))


def asks_papers(question):
    return bool(library.contracts(question) or library.ABOUT.search(question) or _OF_PAPERS.search(question)
                or any(kind in question for kind in library._KINDS))


# A question, and no order: 把借款合同里的日期改一下 is work on a file, whatever its words.
_ASKED = re.compile(r"[?？]|什么|多少|谁|哪|几[^乎]|何|怎么|怎样|是否|是不是|有没有|吗|呢")
_ORDER = re.compile(r"[把将给帮替]|改(?!了)|换成|[加补][一上个]|删|合并|整理|润色|排版|调整|更新|做[成一个]|写[成一个]|列成|发我|存")


def nothing_there(case, question):
    """The answer to a question on the papers alone, of a case that has none. No model is needed to say so, and it takes
    one minutes to find out. "" where there is anything to read. In any doubt of what is asked, too: this ends the turn."""
    parts = [one for one in re.split(f"[{_STOP},]", question) if one.strip()]
    if len(question) > 80 or not asks_papers(question) or asks_books(question) or _ELSEWHERE.search(question) or not _ASKED.search(question) or _ORDER.search(question) or _ON_DISK.search(question) or not all(
            asks_papers(one) or _DETAIL.search(one) for one in parts):
        return ""
    return library.EMPTY if library.empty(case) else ""


# Something on the computer, or done to the file itself.
_ON_DISK = re.compile(r"文件夹|目录|桌面|工作区|电脑|本机|这台|[A-Za-z]盘|盘里|盘上|刚放|放进来|上传|下载|打印|打开|复制|删除|改名|重命名|修改|改[成为]|编辑|填写|替换|导出|另存|生成|制作|起草|翻译"
                      r"|转[成换为]{1,2}\s*(?:一[份个])?\s*(?:PDF|Word|Excel|PPT|文本|图片|表格)", re.I)


def in_library(case, facts, said):
    """Whether the question `said` is about a document by its name, 《借款合同》 or 收据.pdf, and the case's library holds it.
    Then no file is to be looked for on the computer. A path, or work on the file itself, is meant for the computer."""
    names = library.called(facts)
    if not names or _ON_DISK.search(re.sub("《[^《》\n]*》", " ", facts.worded)) or file_work(facts) or facts.pieces - {
            piece.upper() for name in facts.files for piece in (name, *name.split())} - {one for one in facts.pieces if "." in one}:
        return False
    try:
        grant = library.lookup.bind(case)
        held = library._registered(grant) if grant and grant.head else []
    except (library.lookup.Unavailable, ValueError, OSError):
        return False
    held, said = [re.sub(r"\s", "", doc["name"]).casefold() for doc in held if not doc.get("unavailable")], re.sub(r"\s", "", said).casefold()
    # Asked for as 收据.xlsx, a 收据.pdf is another file.
    return any(library.stem(name) in names and (not canvas_paths.ending(name) or name in said
               or not re.search(re.escape(library.stem(name)) + canvas_paths._KIND, said, re.I)) for name in held)


_FILE = r"PDF|Word|Excel|PPT|docx?|xlsx?|pptx?|csv|txt|文件|附件|图片"


def file_work(facts):
    """Whether only something done to a file is asked for, as 把这份 Word 转成 PDF, and nothing of the books or the papers.
    The file must be named as the thing that is changed: 把收支明细导出成 Excel asks for the books."""
    question = re.sub(r"[^\s，。、把将]+\.(?:pdf|docx?|xlsx?|pptx?|csv|txt)(?![A-Za-z])", "文件", facts.worded or facts.question, flags=re.I)
    changed = re.search(rf"(?:转换?|换|改|另存|导出|保存|存)(?:成|为|到|出)?\s*(?:一[份个])?\s*(?:{_FILE}|文本)|合并|拆分|拆开|压缩|重命名|改名", question, re.I)
    if not changed:
        return False
    # The file stands before the word for the work, or right behind it: 合并这两个 PDF, and not 合并成一个 PDF.
    behind = not re.search("[把将]", question[:changed.start()]) and re.match(
        rf"(?:合并|拆分|拆开|压缩|重命名)(?:一下|[这那两二三四五几\d个份些张的\s])*(?:{_FILE})", question[changed.start():], re.I)
    if not behind and not re.search(_FILE, question[:changed.start()], re.I):
        return False
    return not (asks_books(re.sub("转(?:换|成|为|到)", "", question)) or re.search("多少|几笔|哪|谁|什么|查|列|统计|汇总|分析|明细|款|金额|总额|数额|收支|进出|账|结果|记录|数据", question)
                or any(len(name) > 1 and name in question for name in {*facts.parties, *facts.own}))


def unasked(facts, block):
    """Whether these payments are none the question asks for: it asks what a paper says, and the paper is quoted."""
    question = facts.question
    if not question or block in facts.tied and block in facts.found() or asks_books(question):
        return False
    # 合成丁最早哪一天 asks of the books, 合同里最早的签订日期 does not.
    if any(re.search("最[早晚大多小少]", one) and not asks_papers(one) and any(name in one for name in {"对家", "对方", "谁是", "是谁", *facts.parties, *facts.own} if len(name) > 1)
           for one in re.split(f"[{_STOP}，]", question)):
        return False
    if any(len(name) > 1 and name in question and name in block.splitlines()[0] for name in {*facts.parties, *facts.own}):
        return False
    quoted = [one for one in facts.documents if "**资料《" in one]
    rest = re.sub("一共|总共|合计|共计|总额|金额|是多少|多少钱|多少", " ", question)
    return any(library._shared(rest, "\n".join(line for line in one.splitlines() if line.startswith(">"))) for one in quoted) and (
        asks_papers(question) or not any(name in question for name in {*facts.parties, *facts.own}))


# What may stand between who pays and the word for it, and between that word and the amount, and names nobody. Any other
# words there may be a person the books do not know, and then nothing is said of who paid whom.
_PLAIN = (r"(?:(?>[\d\s:：.,/%\-“”\"（）()]|于|在|年|月|日|号|时|分|当天|当日|后来|之后|然后|先后|随后|先|后|又|再|也|就|已经|已|曾经|曾|共计|总共|一共|合计|共|分别|分|[一两二三四五六七八九十几多]+[次笔天]|实际上?|确实|只|仅|一次性"
          r"|(?:通过|从|用|以)?(?:本人|自己|个人)?(?:的)?(?:银行卡?|手机银行|网银|微信|支付宝|现金|转账|电汇)(?:账户|方式|转账)?|过|了|应当|应该|应|尚未|从未|未|没有|没|拒绝|拒不|不肯|不愿意?|不可能|否认|不承认|答应|同意|承诺|保证|愿意|打算|准备|计划|需要|需|须|必须|要|会|想|将"
          r"|可能|好像|大概|大约|全额|全部|全|按期|按约|如期|陆续|主动|直接|所|仍|尚|欠|还|把|钱|款项|借款|货款|本金|的))*?")
_WHAT = (r"(?:[给了过到回还清完]|至)*\s*(?=$|[\d\s“”\"（）()，,。；;：:]|人民币|美元|美金|港币|欧元|元|CNY|USD|RMB|[一两二三四五六七八九十几百千万](?=[一两二三四五六七八九十几百千万亿元块笔次个])|全部|部分|其中|共|合计|总共|多少|的|[这那](?=[笔个些次])|该|上述|约|大概|大约|左右|吗"
         r"|(?:款项?|钱|货款|借款|欠款|本金|运费|定金|押金|现金|工程款|往来款|租金|利息|退款)(?=$|[\d\W]|人民币|美元|[共全的吗]|合计|多少)|收取|我(?!们?的)|本人|本方|我方|本公司|我公司)")
_BESIDE = r"[和与及同跟、替代帮让叫请由被对向给]"
_NOBODY = r"^(?:(?>[\s\W]|答|问|今|现|兹|已经|已|其|他|她|对方|后来|之后|然后|随后|又|再|也|就|于|[\d年月日]|当天|当日|没多久|没几天|不久|第[一二三四五六七八九十]+条))*"


# Between 向乙 and 借 or 收, where 还借款 is a payment the other way.
_BARE = _PLAIN.replace("|还|把|钱|款项|借款|货款|本金|的", "")


def _direction(text, names):
    """(payer, payee) as one clause has it, with None for a side of which it says nothing. () where it speaks of a payment
    and cannot be read for certain, or names someone the books do not know. None where it speaks of no payment."""
    text = _NOT_PAYS.sub(lambda found: "·" * len(found[0]), text)
    said = sorted({name for name in names if len(name) > 1 and name in text}, key=len, reverse=True)
    one = "(" + "|".join(map(re.escape, said)) + ")" if said else "(?!)()"
    # 甲说乙付了: whoever only tells of it is no side of it. 乙说付了 is said of 乙 himself.
    text = re.sub(rf"^.*?(?:{_CLAIM.pattern})[，,：:]?(?=.*{one}.*{_PAYS})", "", text) if re.search(rf"(?:{_CLAIM.pattern})[，,：:]?.*?{one}{_PLAIN}(?:[向给]|{_PAYS}|收)", text) else re.sub(
        rf"{one}(?:{_CLAIM.pattern})[，,：:]?", r"\1", text)
    said = [name for name in said if name in text]
    if not re.search(rf"{_PAYS}|收(?:到|取|了)|借|拿", text):
        return None
    one = "(" + "|".join(map(re.escape, said)) + ")" if said else "(?!)()"
    found = set()
    for shape, turned in ((rf"{one}{_PLAIN}(?:向|从|跟|找){one}处?{_BARE}(?:收|借(?![给出])|拿)", True), (rf"{one}{_PLAIN}收(?:到|取|了)了?{one}", True),
                          (rf"{one}{_PLAIN}(?:向|给|对){one}{_PLAIN}{_PAYS}{_WHAT}", False), (rf"{one}{_PLAIN}{_PAYS}(?:[给了过到回还清]|至|钱|款)*{one}(?!{_PLAIN}(?:向|给|{_PAYS}))", False),
                          (rf"{one}{_PLAIN}{_PAYS}{_WHAT}[^{_STOP}一-鿿]*[\d.,]+\s*(?:万元|万|元|块)?钱?给{one}", False),
                          (rf"{one}{_PLAIN}(?:将|把){_COUNT}{_SUM}{_PLAIN}{_PAYS}(?:[给了过到回还清]|至)*{one}", False)):
        found |= {((match[2], match[1]) if turned else (match[1], match[2])) + match.span() for match in re.finditer(shape, text) if match[1] != match[2]}
    if not found and len(said) == 1:
        for shape, turned in ((rf"{_NOBODY}收(?:到|取|了)了?{one}", False), (rf"{one}{_PLAIN}收(?:到|取|了)了?{_WHAT}", True), (rf"{one}{_PLAIN}{_PAYS}{_WHAT}", False)):
            if match := re.search(shape, text):
                found = {((None, match[1]) if turned else (match[1], None)) + match.span()}
                break
    ways = {one[:2] for one in found}
    if len(ways) != 1 or not found:
        return ()
    (payer, payee, start, end), *_ = sorted(found, key=lambda one: one[2])
    if re.search(_BESIDE + r"\s*$", text[:start]) or any(re.search(rf"{re.escape(name)}\s*(?:[和与及同、替代帮]|委托|通过(?!银行|微信|支付宝|手机))", text) for name in (payer, payee) if name):
        return ()  # Together with, or in the place of, someone else.
    if set(said) - {payer, payee} or re.search(rf"{one}的(?!钱|款|货款|借款|欠款|本金|银行|账户|账号|卡|定金|押金|运费|人民币|[\d\W])", text):
        return ()  # 乙的朋友 is not 乙.
    if not (payer and payee) and re.search(rf"(?<!付)(?<!退)(?<!还)[给向](?!了|过|我|本人|本方|本公司|{_PAYS})\s*[一-鿿]", text[end:]):
        return ()
    return payer, payee


_MONEY_WORDS = "(?:借款|货款|欠款|款项?|钱|本金|运费|定金|押金|工程款|往来款|租金|利息|退款|现金)"
_COUNT = r"(?:(?>\s+|人民币|共计|合计|一共|总共|共|[一两二三四五六七八九十\d]+[次笔]))*"
_SUM = (r"(?:(?:人民币|美元|美金|港币|欧元|CNY|RMB|USD|HKD|EUR|￥|¥|\$)\s*)?\d[\d,]*(?:\.\d+)?\s*[万亿]?\s*(?:元人民币|元|块钱?|圆|美元|美金|港元|港币|欧元|CNY|RMB|USD|HKD|EUR)?整?"
        rf"\s*(?:的?{_MONEY_WORDS})?\s*(?:[（(]大写[^（）()]*[）)])?")
_NEUTRAL = re.compile(r"[\W\d]*+(?:(?>其中|金额|数额|一共|总共|共计|共|合计|总计|是|为|人民币|日期|时间|于|在|年|月|日|当天|元|万|块|整|美元|美金|港币|欧元|CNY|RMB|USD|HKD|EUR"
                      r"|通过|银行|微信|支付宝|现金|转账|次|笔|一|两|二|三|钱|的|就|只|这|那|已经?(?:还|结|付)清了?|没有别的了?|没有其他的?了?)[\W\d]*+)*+")


def _whole(clause, names):
    """Whether every word of a clause on one payment is understood. What is left over may turn it into another's payment,
    a limit, a thing or a promise: 付给甲的妻子, 不到 8,000 元, 8,000 元的设备. Then no verdict is given."""
    one = "(?:" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + ")"
    who = f"(?:{one}|我|本人|本方|我方)"
    lead = rf"{_NOBODY}(?:{one}?还?(?:{_CLAIM.pattern})[，,：:]?)?"
    paid, count, amount = rf"{_PAYS}(?:[给了过到回还清至])*", _COUNT, f"(?:{_SUM})?"
    word = rf"(?:的?{_MONEY_WORDS}了?)?"
    end = r"[\s。；;！!”\"]*"
    return any(re.fullmatch(lead + shape + end, clause.strip()) for shape in (
        rf"(?:{one}{_PLAIN})?(?:(?:向|给|对){who}{_PLAIN})?{paid}{who}?{count}{word}{count}{amount}", rf"(?:{one}{_PLAIN})?{paid}{count}{_SUM}给{who}",
        rf"{_PLAIN}{paid}{count}{word}{count}{amount}",
        rf"(?:{one}{_PLAIN})?(?:将|把){count}{_SUM}{_PLAIN}{paid}{who}?",
        rf"(?:{one}{_PLAIN})?收(?:到|取|了)了?(?:{one}{_PLAIN})?(?:{paid}|交来)?的?{count}{word}{count}{amount}",
        rf"{one}{_PLAIN}(?:向|从|跟|找){one}处?{_BARE}(?:借|收|拿)(?:到|取|了|过|款)*{count}{word}{count}{amount}"))


def _halves(passage):
    """(what was asked, what was answered) of an exchange, ("", all of it) of anything else."""
    parts = re.split(r"\n(?=(?:\S{0,8}?答|A)\s*[：:])", passage, maxsplit=1)
    return tuple(parts) if len(parts) == 2 else ("", passage)


def _state(sentence):
    return "denied" if _DENIED.search(sentence) else "owed" if _OWED.search(sentence) else "unsure" if _UNSURE.search(sentence) else ""


def _statements(passage, names, after=""):
    """What a passage says was paid: [((payer, payee) or None, amount, state, days)]. An amount belongs to the words of its
    own clause, or to those before it that name the payment and nobody else since. None: who paid whom cannot be told.
    `state` is "" where all of it is a plain statement; denied, owed or unsure; "part" where the clause has words that are
    not understood, "beside" where only others near it do. `after` is the sentence that follows."""
    from .canvas_answer import amounts_of
    asked, told = _halves(passage)
    told = re.sub(r"^(?:\S{0,8}?答|A)\s*[：:]", "", told) if asked else told
    asked = re.sub(r"^(?:\S{0,8}?问|Q)\s*[：:]", "", asked)
    put = re.sub("请(?:问|讲|说)|你说|有没有|是不是|是否|没有?(?=[？?])|[吗么]", "", asked)
    before = _asked_way(asked, names)
    found, last, given, odd, days = [], before, bool(before), False, set(_DAY.findall(told))
    for sentence in filter(str.strip, re.split(r"(?<=[。；;！!？?\n])", told)):
        state = _state(sentence) or ("unsure" if re.search("[？?]", sentence) else "")
        clauses = [one for one in re.split(r"[，,](?!\d{3})", sentence) if one.strip()]
        ways = [_direction(one, names) for one in clauses]
        if state and not any(ways) and not any(amounts_of(one) for one in clauses):
            # 都没有付。但转账失败了。 is said of what came before.
            found = [(way, one, was if was in _NOT_PAID else state, when) for way, one, was, when in found]
        for clause, way in zip(clauses, ways):
            neutral = bool(_NEUTRAL.fullmatch(clause.strip()))
            whole = neutral or bool(names) and _whole(clause, names)
            if way is None:
                here = last if neutral else ()
            elif way and last and all(a is None or b is None or a == b for a, b in zip(way, last)):
                here = last = tuple(a or b for a, b in zip(way, last))
            elif way == () and last and whole and not any(name in clause for name in names) and not re.search("我|本人|本方", clause):
                here = last  # 退过一次, of the one who was asked about.
            else:
                here = last = way
                given = False
            if way == () and here == ():
                # Someone else's payment, or one that cannot be read: 不过是钱某付的.
                found = [(was, one, before_ or "part", when) for was, one, before_, when in found]
            odd = odd or not whole
            amounts = [] if _FINE.search(clause) or re.search(r"\d\s*[万千百]\s*\d", clause) else [one for one in amounts_of(clause) if one[0] > 0]
            for one in amounts:
                sure = here if here and len(amounts) == 1 and here[0] != here[1] else None
                found.append((sure, one, state or given and _state(put) or ("" if whole else "part"), days if len(days) == 1 else set()))
    if not found and before and (yes := _YES.match(told)):
        rest = told[yes.end():]
        amounts = [one for one in amounts_of(put) if one[0] > 0]
        if len(amounts) == 1 and not _DENIED.search(put) and not _state(rest):
            plain = _whole(re.sub("[？?，,吧]", "", put), names) and not rest.strip(" 。，,\n")
            found.append((before, amounts[0], _state(put) or ("" if plain else "part"), set(_DAY.findall(put))))
    if not found:  # An amount only the one asking gave, and the answer does not bear out.
        found = [(None, one, "", set()) for one in amounts_of(asked) if one[0] > 0]
    if not asked and _state(after) == "denied" and not amounts_of(after):
        found = [(way, one, state or "denied", when) for way, one, state, when in found]
    return [(way, one, state or ("beside" if odd else ""), when) for way, one, state, when in found]


def _spoken(clauses, names):
    """甲方 and 乙方 of a contract by the names it gives them."""
    known = {}
    text = "\n".join(clauses)
    for side in "甲乙丙":
        for written in (*re.findall(rf"{side}方[^：:\n]{{0,10}}[：:]\s*(\S[^\n　，,；;。]*)", text),
                        *re.findall(rf"(?:^|[\n　，,；;])\s*([^\s　：:，,；;。]{{2,30}})[（(](?:以?下?简?称)?[“\"]?{side}方", text)):
            written = written.strip()
            if name := next((one for one in sorted(names, key=len, reverse=True) if written.startswith(one) or written.endswith(one)), None):
                known.setdefault(side + "方", set()).add(name)
    return {side: owners.pop() for side, owners in known.items() if len(owners) == 1}


def _named_in(question, names):
    """The parties the question names, in full or by the end of a name that is no other's."""
    text = re.sub(r"[\s“”\"'「」]", "", question)
    near = {name for name in names if len(name) > 1 and re.sub(canvas_pairs._FIRM, "", name)[-2:] in text}
    forms = canvas_pairs._surfaces(near)
    said = re.findall("|".join(map(re.escape, sorted(forms, key=len, reverse=True))), text) if forms else []
    for form in sorted(set(said), key=len, reverse=True):
        text = text.replace(form, forms[form])
    return list(dict.fromkeys(forms[form] for form in said)), text


def _names_it(text, name, known):
    """Whether the text speaks of this party, not of one whose longer name begins alike."""
    return library.named(text, name, known) or any(
        not canvas_pairs._LONGER.match(text[found.end():]) and not any(other != name and name in other and other in text for other in known)
        for found in re.finditer(re.escape(name), text))


def _others(text, told, own):
    """Whether the paper has a line for who pays or is paid, with someone else on it."""
    return any(not any(name and written.startswith(name) for name in {*told, *(own if None in told else ())})
               for written in re.findall(r"(?:收款|付款|汇款)(?:人|方|单位)?(?:户名|名称|姓名)?\s*[：:]\s*([^\s，,。；;]+)", text))


def _asked_way(text, named):
    """Who is asked to have paid whom. 付给甲多少 names only one side, and so may the papers."""
    ways = {way for one in re.split(f"[{_STOP}]", text) if (way := _direction(re.sub("(?:多少|几)(?:钱|元|款)?|实际|有没有|是不是|是否", "", one), named))}  # Of a question, on record or the person's own.
    whole = {way for way in ways if None not in way} or ways
    return whole.pop() if len(whole) == 1 else None


def meant(facts, others):
    """The others, not of the own side, that the question names."""
    return [name for name in _named_in(facts.question, {*others, *facts.own})[0] if name not in facts.own]


# A single payee and one specifically titled agreement. Neither a partial
# title nor a generic reference to 合同款 identifies a contract.
_CONTRACT_PAYMENT = re.compile(
    r"(?:请问|请|查一下|帮我查|本方|他|她|一共|总共|实际)*(?:支付|付|转|汇|打)给了?"
    r"(?P<person>[^，,。；;？?《》]{2,60}?)的(?P<quote>《)?(?P<title>[一-鿿]{2,30}(?:合同|协议))(?(quote)》)款项?"
    r"(?:共计|总共|合计|一共|有|是|为)*多少(?:钱|元)?[？?。]*")


def _contract_payment(facts, request, known, others, run):
    """Keep a supplier's receipts separate from the amount attributable to a named agreement."""
    from .canvas_flows import plain
    title, person = request["title"], request["person"]
    payee = canvas_pairs._surfaces({name for name in (*others, *facts.own) if person in name}).get(person)
    proof, names = library.contract_parties(known, title)
    if not payee or payee in facts.own:
        note = f"无法唯一核实所问收款方，不能确认{title}款的金额。请提供完整的收款方户名。"
    else:
        different = "所问收款方与资料列明的双方名称均不相同。" if names and payee not in names else ""
        note = (f"{different}无法确认付给{plain(payee)}的款项中有多少属于{title}款。"
                "以下按收款方列出流水，仅供核对。")
    block = proof + "\n\n" + note
    facts.used = True
    facts.documents.append(block)
    facts.blocks.append(block)
    facts.settled.add(block)
    if not payee or payee in facts.own:
        return
    before = len(facts.searches)
    run("case_db_summary", {"payee": payee})
    for one in facts.searches[before:]:
        if dict(one.holds()) == {"payee": payee} and one.days is None and not one.timed:
            facts.settled.add(one.block)
            return
    facts.blocks.append("这次未能完整核对收款方的流水，请重新查账。")
    facts.settled.add(facts.blocks[-1])


def settle(case, facts, run, sides, stands):
    """Reads what the papers say of the payments asked for, and the books for the same, and sets `facts.against`.
    `stands(payer, payee, amount, currency)` counts the payments that way and gives the times of those of that amount."""
    from .canvas_flows import plain
    question = facts.question
    if not question or not asks_books(question) or re.search("摘要|备注|附言", question):
        return
    papers = asks_papers(facts.apart if facts.pieces else question) or bool(facts.read)
    if facts.pieces and not papers:
        return  # 流水和 C:\\收据.pdf 写的一致吗 is of that file, not of the case's papers.
    if not papers and not _CLAIM.search(question):
        return
    known = library.documents(case)
    if not facts.pieces and (request := _CONTRACT_PAYMENT.fullmatch(re.sub(r"\s+", "", question))):
        if known is not None:
            library.remember(facts, case, known.grant)
        _contract_payment(facts, request, known, sides(), run)
        return
    if known is None or not known and not papers and not _CLAIM.search(question):
        return
    others = sides()
    own = {name for name in facts.own if not re.fullmatch(r"[\d*]+", name)}
    named, text = _named_in(question, {*others, *own})
    asked = [name for name in named if name not in own]
    spoken = any(re.search(rf"{re.escape(name)}[^{_STOP}，]{{0,6}}?(?:{_CLAIM.pattern})", text) for name in named)
    if not (papers or spoken) or not named and not facts.read:
        return
    library.remember(facts, case, known.grant)
    if not known:
        facts.against = library.EMPTY
        return
    way = _asked_way(text, named)
    lines, quoted, unclear, unread = {}, {}, [], []
    for doc, clauses in known.all:
        if facts.read and doc["id"] not in facts.read:
            continue
        if facts.agreed and not facts.agreed.open and doc["name"] == facts.agreed.document:
            continue  # Its price is set against the books already.
        whole = "\n".join(clauses)
        if any(name not in whole for name in asked):
            continue
        near = {name for name in others if len(name) > 1 and name in whole} | own
        alias = _spoken(clauses, near)
        for passage, after in zip(clauses, [*clauses[1:], ""]):
            words = passage
            for side, name in alias.items():
                words = words.replace(side, name)
            said = _statements(words, near, after)
            worded = _WORDED.search(_halves(words)[1])
            if not said and not worded or not all(_names_it(words, name, near) for name in asked) or named and not any(name in words for name in named):
                continue
            other = False
            kept = []
            for told, amount, state, days in said:
                if told and way:
                    if any(a and b and a != b for a, b in zip(told, way)):
                        other = True  # Of the other way round, or of someone else.
                        continue
                    # A side the passage leaves out is taken from the question only where it can be no other's.
                    told = tuple(one or (wanted if wanted and (wanted in words or own == {wanted}) else None) for one, wanted in zip(told, way))
                elif told and named and not {*told} & {*named}:
                    other = True
                    continue
                kept.append((told, amount, state, days))
            if other and not kept:
                continue
            quoted.setdefault(doc["id"], (doc, []))[1].append(passage)
            if not said:
                unread.append(doc["name"])
            for told, amount, state, days in kept:
                if told and _others(whole, told, own):
                    state = state or "part"
                if told:
                    lines.setdefault((doc["id"], told, amount, state), (doc, told, amount, state, days))
                else:
                    unclear.append(doc["name"])
    for doc, passages in quoted.values():
        there = "\n".join(facts.documents)
        if missing := [one for one in dict.fromkeys(passages) if any(line not in there for line in library.shown(one))]:
            block = library._quoted(doc, missing)
            facts.used = True
            facts.blocks.append(block)
            facts.documents.append(block)
    notes = [f"资料《{'》《'.join(map(plain, dict.fromkeys(docs)))}》里{why}，没有和流水比对，请看原文。" for docs, why in (
        (unclear, "有金额看不出是谁付给谁，或答话没有认定"), (unread, "有金额的写法没有读出")) if docs]
    lost = library._gone(doc for doc, _ in known.all)
    if lost and (lines or notes) and (told := library._unread(lost)) not in "\n".join(facts.documents):
        notes.append(told)  # What is compared is then not all the papers say.
    if not lines:
        names = "、".join(asked[:3])
        if notes:
            facts.against = "".join(notes)
        elif asked and not facts.agreed:
            facts.against = f"{'读得到的' * bool(lost)}资料里没有找到写明 {names} 这笔钱金额的原文，没有和流水比对。" + (
                "有资料的原件已损坏或缺失，不能说明本案没有。" if lost else "")
        return
    said = [_line(one, own, facts, run, stands) for one in list(lines.values())[:SHOWN]]
    if len(lines) > SHOWN:
        said.append(f"- 资料里另有 {len(lines) - SHOWN} 处金额没有逐一比对，请看原文。")
    said += ["- " + one for one in notes]
    facts.against = "\n".join([TITLE, "", *said]) + "\n\n这里只比数字，是不是同一笔钱请看两边的原文。"


_NOT_PAID = {"denied": "那一句说的是没有付、没有退或尚欠", "owed": "那一句说的是应付、约定或打算，没有说已经付了", "unsure": "那一句说得不确定",
             "part": "那一句或同一份资料里还有没读懂的话，可能改变意思"}


def _line(claim, own, facts, run, stands):
    from .canvas_flows import OWN, plain
    doc, (payer, payee), (value, currency), state, days = claim
    lead = f"- 资料《{plain(doc['name'])}》写的是 {currency or '（未写币种）'} {value:,.2f}。"
    # Both numbers are given, but no verdict where the paper does not say that this was paid.
    why = _NOT_PAID.get(state) or ("这是图像识别稿，数字以原图为准" if doc["scans"] else "这个数写在批注或隐藏的内容里" if _aside(doc, value) else "")
    lead += why + "。" if why else ""
    alone = (payer or payee) in own and not (payer and payee)  # Only the own side is told: whom it dealt with is not.
    given = {"payer": payer, "payee": payee} if alone else {"payer": payer or OWN, "payee": payee or OWN}
    given = {key: one for key, one in given.items() if one}
    who = (f"{payer} 付出" if payer else f"{payee} 收到") if alone else f"{payer or OWN} 付给 {payee or OWN}"
    before, unfinished = dict(facts.paid), set(facts.unfinished)
    facts.paid.clear()
    run("case_db_summary", {**given, "at_least": str(value), "at_most": str(value)} if alone else given)
    fresh = dict(facts.paid)
    facts.paid.update({**before, **fresh})
    if facts.unread or facts.unfinished - unfinished:
        return lead + "流水这次没有查完，没有比对。"
    count, times = stands(given.get("payer"), given.get("payee"), value, currency)
    same = "、".join(times[:3]) + (f" 等 {len(times)} 笔" if len(times) > 3 else "")
    if alone and why:
        return lead + f"流水里 {who}的钱里{'有' if times else '没有'}这个数的流水，没有判断是否一致。"
    if alone:
        return lead + (f"流水里 {who}的钱里有 {len(times)} 笔正好是这个数（{same}）。" + _dated(days, times) if times else
                       f"流水里 {who}的钱里没有一笔是这个数。")
    if not count:
        return lead + f"流水里没有查到 {who} 的流水。"
    sums = [one for (a, b), many in fresh.items() for one in many if (not payer or a == payer) and (not payee or b == payee)]
    found = f"其中有 {len(times)} 笔正好是这个数（{same}）。" + _dated(days, times) if times else "其中没有一笔正好是这个数。"
    if not sums or None in sums:
        return lead + f"流水里 {who} 的合计还不确定，有待核或没有计入的，没有比对合计。" + found
    totals = {}
    for one in sums:
        so_far = totals.get(one.currency.upper(), (0, Decimal(0)))
        totals[one.currency.upper()] = so_far[0] + one.count, so_far[1] + one.amount
    lead += f"流水里 {who} 全部时间合计 " + "、".join(f"{code or '未写币种'} {total:,.2f}（{n} 笔）" for code, (n, total) in sorted(totals.items())) + "，"
    if why:
        return lead + "没有判断是否相等。"
    beside = "原文里还有别的话没有读懂，请一并看原文。" if state == "beside" else ""
    code = (currency or (next(iter(totals)) if len(totals) == 1 else "")).upper()
    if code not in totals:
        return lead + ("**币种不同**，没有比对。" if currency else "资料没有写币种，没有比对。")
    n, total = totals[code]
    if total == value and beside:
        return lead + "数字相同，但" + beside + _dated(days, times)
    if total == value:
        return lead + "数字相同，是不是同一笔请看原文。" + _dated(days, times)
    return lead + "**数字不同**，是不是同一笔请看原文。" + (found if n > 1 else "") + beside


def _aside(doc, value):
    """Whether the amount stands only in a comment or in what the document hides."""
    from .canvas_answer import amounts_of
    seen, hidden = set(), set()
    for row in doc.get("locations") or ():
        text, veiled = row["text"], row.get("veiled") or ()
        if row.get("aside") in ("hidden", "remark"):
            text, veiled = "", ((0, len(row["text"])),)
        hidden |= {one[0] for start, end in veiled for one in amounts_of(row["text"][start:end])}
        for start, end in veiled:
            text = text[:start] + " " * (end - start) + text[end:]
        seen |= {one[0] for one in amounts_of(text)}
    return value in hidden - seen


def _dated(days, times):
    """A day the paper gives beside the amount, where none of the payments of that amount is of that day."""
    if len(days) != 1 or not times:
        return ""
    (year, month, day), = days
    day = f"{int(year):04}-{int(month):02}-{int(day):02}"
    return "" if any(when.startswith(day) or when == "未写时间" for when in times) else (
        f"**日期不同**：资料写的是 {day}，流水是 {'、'.join(when[:10] for when in times[:3])}。")
