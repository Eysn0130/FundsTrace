"""What a question names outright, held to by the program whatever the model goes on to search.

A payment's own number is looked up by the program itself, before the model's first look. Where nothing else is asked, that
result is the whole answer, also where there is no such payment. A 周二 who is a party of the case is that person and no day
of the week. A result for the whole case never stands before one for what was named. A list is cut short only where the
question says how many. All of it goes by the question's words and the books, never by the model's plan.
"""
from dataclasses import dataclass
from datetime import date
import re
import unicodedata

from . import canvas_dates, canvas_guard, canvas_limits, canvas_paths, canvas_sums

_TOKEN = r"[A-Za-z0-9](?:[A-Za-z0-9_/-]*[A-Za-z0-9])?"
_CALLED = r"(?:(?:银行|交易|业务)?流水(?:编号|单号|号码?)|交易(?:编号|号码?))"
_SAID = re.compile(rf"""{_CALLED}(?:是|为)?[\s:“"《「『‘']*(?P<all>{_TOKEN}(?:[”"》」』’']?(?:\s*[、,和与及跟]\s*|\s+)[“"《「『‘']?{_TOKEN})*)""")
_IN_FILE = re.compile(rf"""[“"《「『‘']?文件[”"》」』’']?\s*(?:[里中内上]面?的?|的|[:,])?\s*(?={_CALLED})""")
_DESTINATION = re.compile(canvas_paths._SAVED.pattern + "$")
_QUOTED = re.compile(r"""[“"《「『‘']([^“”"《》「」『』‘’'\n]*)$""")
_JOINED = re.compile(r"""[”"》」』’']?\s*(?:和|与|及|、|或|以及|[,，])\s*[“"《「『‘']?""")
_FILE_VERB = re.compile(rf"^(?:请|帮我|查一下|查询|查看|查|看|从|在|把|将|按|{canvas_paths._SAVED.pattern})+")
_SAVED_AS = re.compile(rf"^(?:{_TOKEN}\s+)?{canvas_paths._SAVED.pattern}")
_THIS = re.compile(rf"(?<![A-Za-z0-9_/-])({_TOKEN})[”\"']?\s*(?:的)?[这那该](?:一)?[笔条]")
# 流水 SYN0999 and SYN0999 号交易 are said of a payment as well.
_OF = re.compile(rf"(?:流水|交易)[:“\"']*\s*({_TOKEN})(?![A-Za-z0-9_/-])|(?<![A-Za-z0-9_/-])({_TOKEN})\s*号?的?(?:流水|交易)(?!号|编号)")
_SPLIT = re.compile(rf"({_CALLED}(?:是|为)?[:“\"']*\s*[A-Za-z]{{1,8}})\s+(?=\d{{3}})")  # 流水号 SYN 0106.
_ANY = re.compile(rf"(?<![A-Za-z0-9_/.,-])({_TOKEN})(?![A-Za-z0-9_/-])")
_OTHER = re.compile(r"(?:账号|帐号|账户|帐户|卡号|卡|尾号|手机号?|电话|(?:订单|凭证|发票|支票|票据?)号?码?|合同(?:编?号)?|案号|文书号)(?:是|为)?[:“\"']*\s*$")
_ACCOUNT = re.compile(r"""[“"《「『‘'（(]?(?:(?P<role>[付收]款[方人]?|[收付]方)的?\s*)?(?:[账帐](?:号|户号?)|(?:银行)?卡号)码?\s*(?:是|为)?[\s:=：＝“"《「『‘'（(]*"""
                      r"""(?P<value>[A-Za-z0-9*＊](?:[A-Za-z0-9_./@*＊-]*[A-Za-z0-9*＊])?)(?![A-Za-z0-9_/@-])[\s”"》」』’'）)]*""")
_LITERAL = re.compile(r"""(?:摘要|附言|备注|用途|户名|名称|姓名)(?:是|为|含有?|包含|写着?|写的)?[\s:“"《「『‘']*$""")
_EXCLUDE = r"除了|除去|除开|除掉|除|去掉|剔除|排除|扣除|扣掉|刨去|刨掉|撇开|抛开|不算上?|不含|不包括|不包含|不要|不计|不看|别算"
_GIVEN_TO = r"(?:支付|付款|[付转打汇])给"
_LEAVE = re.compile(rf"(?:{_EXCLUDE})(?:本方)?(?:{_GIVEN_TO}|给|来自|[收付]款[方人]?|对方)?[：:]*$")
_TO = re.compile(r"(?:[付转汇打交退]款?给|给|转到|汇到|打到|收款[方人]?|收方)(?:的|为|是|了|过|[:：])*$")
_FROM = re.compile(r"(?:收到|来自|从|由|付款[方人]?|付方)(?:的|为|是|了|过|[:：])*$")
# A piece of a number, or a row of numbers, is no payment's own.
_PIECE = re.compile(r"开头|打头|结尾|末尾|尾号|包含|含有?|之间|[之以]后|[之以]前|前后|[到至~—]\s*[A-Za-z]*\d")
_MOVED = "(?:流水|交易|转账|付款|收款|汇款|支出|收入|记录|钱|款)"
# The numbers themselves (N), with what is said of them right there: 流水号 N 和 N 这笔付款. A word for payments anywhere else
# asks of others: N 对方的流水有多少.
_ITSELF = re.compile(rf"(?:{_CALLED}|流水|交易)?(?:是|为)?[:“”\"']*N号?[“”\"']*(?:[、,和与及跟][“”\"']*N号?[“”\"']*)*(?:的?[这那该](?:一)?[笔条]|都|各)?的?(?:{_MOVED}(?![人方多还]))?")
_WHO = "(?:对方|收款[人方]|付款[人方]|付方|收方|双方)"
_PAYMENT = re.compile("|".join((
    "请问|请|帮我|给我|查一?下|查询|查查|查|看一?下|看看|看|找一?下|找|告诉我|我想知道|想知道", _CALLED,
    rf"[这那该](?:一)?[笔条](?:{_MOVED}(?![人方多还]))?|什么(?:交易|流水)|(?:收入|支出|付款|收款)还是(?:收入|支出|付款|收款)|多少(?:钱|款)",
    "谁(?:付|转|打|汇|支付)(?:款|钱|账)?给(?:了)?谁|从谁到谁|谁(?:付|转|打|汇|收)(?:的|了|到)?(?:款|钱)?(?:的)?|(?:付|转|打|汇)给(?:了)?谁|是谁(?:的$|(?![的付转打汇收给]))|(?:付|转|打|汇|收)的?$",
    rf"{_WHO}(?:的?(?:户名|名字|姓名|账号))?(?=是|叫|$|[,、和])",
    "(?:付|转|打|汇|收)了?多少|多少|(?:金额|币种|时间|日期|摘要|备注|用途)(?!的.)|什么时候|什么时间|什么|何时|哪一?天|几点|几号|详情|详细|情况|信息|内容|明细|具体|"
    "原件|原文|原格|原始|文件|材料|位置|哪里|哪儿|第几[行页]|哪一?[个份行页]|怎么[写回]|写|事|存不存在|存在|有没有|是不是|是|有|在|的|了|吗|呢|啊|干|做|为|到账|还是|和|及|与|[,、:;“”\"']")))
_CURRENCY = re.compile("元|块|人民币|美元|港币")

WEEK = "周[一二三四五六日天]"
# 每周二, 所有周二, 5月的周二, 周二那天 and 周一到周五 are days.
_DAY = re.compile(rf"(?<![每上下本这逢日号个按的)）])(?<!所有)(?<![到至])(?<!每周)(?<!个月)({WEEK})(?![(（]\d|那天|这天|当[天日]|[全整]天|\d{{1,2}}[:点时]|晚|夜|早|上午|下午|中午|凌晨|白天|[到至](?:周|[一二三四五六日天](?!月))|[、,，和与]?(?:{canvas_dates.MORE}))")
_DATED = re.compile(r"\d[日号]|\d{1,4}[-./]\d{1,2}(?![\d.]*[万千百亿元块%])")  # 3.5万 is no date.
_BY_WEEKDAY = re.compile(r"dayname|dayofweek|isodow|weekday|yearweek|extract\s*\(\s*dow|date_part\s*\(\s*'(?:iso)?dow|\bdow\b|%[aAwu]", re.I)

_NUMERAL = "[0-9一二两三四五六七八九十百]+"
_COUNT = re.compile(
    rf"最(?:大|小|高|低|多|少|早|晚|后|新)|最近(?:的)?(?:{_NUMERAL}|几|那)?(?:[笔次条]|个(?![半月星礼季]))|第{_NUMERAL}[笔次条个]|首[笔次]|头{_NUMERAL}?[笔次条个]|头几|[前后]{_NUMERAL}(?![个天日周月年号点])|前几[笔次条名]|"
    rf"倒数|末[笔次尾]|(?<![有每哪这那同何样到之])(?<![0-9一二两三四五六七八九十百千万]){_NUMERAL}[笔条次](?!以上|以下|性)")
LISTED = 10  # As many as a list has where nobody says how many.
WHOLE = {"by", "order", "limit", "original", "money"}


def _even(question):
    return _SPLIT.sub(r"\1", unicodedata.normalize("NFKC", question).replace("，", ","))


@dataclass(frozen=True)
class Account:
    words: str
    value: canvas_sums.AccountNumber
    side: str
    start: int


def accounts(question):
    """Read the role from the words, never from whether a ledger still has this spelling."""
    excluded_until = None
    for match in _ACCOUNT.finditer(question):
        before = re.sub(r"\s+", "", question[:match.start()])
        after = question[match.end():]
        if _LITERAL.search(before) or re.match("[年月日点时笔]", after):
            continue
        if (_LEAVE.search(before) or re.match("的?(?:以外|之外|除外|不算|不计|不要|不含)", after)
                or excluded_until is not None and re.fullmatch(r"\s*[和及与、]\s*", question[excluded_until:match.start()])):
            side = "without"
        elif match["role"]:
            side = "payer" if match["role"].startswith("付") else "payee"
        elif _TO.search(before):
            side = "payee"
        elif _FROM.search(before):
            side = "payer"
        elif re.match("的?(?:付款|付给|付出|转给|转出|汇出|打给|支出)", after):
            side = "payer"
        elif re.match("的?(?:收款|收到|收进|转入|汇入|收入)", after):
            side = "payee"
        else:
            side = "party"
        excluded_until = match.end() if side == "without" else None
        yield Account(match[0].rstrip(), canvas_sums.AccountNumber(match["value"]), side, match.start())


def account_scope(question):
    """One conjunction, with the original spellings. Never turn a choice into an intersection."""
    roles, excluded = {}, []
    for claim in accounts(question):
        if re.search(r"[*＊]", claim.value):
            return {}, "账号含有遮挡字符，无法确定所指，请提供完整号码。"
        if len(claim.value) > 60:
            return {}, "账号太长，无法核对完整号码。"
        if re.match(r"""\s*(?:或是?|或者|还是|[、和与及])\s*[“"「『‘']?[A-Za-z0-9]""", question[claim.start + len(claim.words):]):
            return {}, "指定了多个账号，无法确定所指，请分别指定收付双方。"
        if claim.side == "without":
            excluded.append(claim.value)
        elif roles.setdefault(claim.side, claim.value) != claim.value:
            return {}, "同一方指定了多个账号，请逐个指定账号再查。"
    if set(excluded) & set(roles.values()):
        return {}, "同一账号既要包含又要排除。请明确查询范围后再查。"
    if len(roles) > 1 and ("party" in roles or re.search("或|还是|分别", question)):
        return {}, "无法确定多个账号的收付关系，请分别指定付款方和收款方。"
    if excluded:
        roles["without"] = tuple(dict.fromkeys(excluded))
    return roles, ""


def without_accounts(question):
    """These mentions cannot independently identify a payment, a contract or a memo."""
    claims = list(accounts(question))
    if not claims:
        return question
    for claim in reversed(claims):
        question = question[:claim.start] + "\0" + question[claim.start + len(claim.words):]
    return re.sub(rf"(?:{_EXCLUDE})?\s*\0(?:以外|之外|除外)?", " ", question)


_OMIT = re.compile(rf"(?:{_EXCLUDE})\s*(?:本方\s*)?(?P<verb>{_GIVEN_TO}|来自)?\s*")
_OBJECT = re.compile(r"\s*的\s*(?:所有|全部)?(?:交易|付款|收款|款项|流水|转账)(?![方人号])")
_RECIPIENT = re.compile(r"""(?P<role>[收付]款[人方](?:是|为)?)?[“"《「『‘']?(?P<name>[^，,；;。！？?!、”"》」』’'\n]{1,60}?)[”"》」』’']?"""
                        rf"(?={_OBJECT.pattern})")
_SERIAL_OUT = re.compile(rf"""(?P<item>{_SAID.pattern}[”"》」』’']?(?:{_OBJECT.pattern})?)\s*(?:除外|以外|之外|不算|不计)""")
_INCOMPLETE = "无法核对要排除的完整账号、户名或流水号，请分别指定后再查。"


def exclusions(question):
    """Separate explicit negative roles before the positive account and number readers.

    A payee is excluded only on that side. A serial is a whole registered
    number. Keep the older undirected account, name and memo lists intact.
    """
    question = _SERIAL_OUT.sub(r"不含\g<item>", question)
    spans, omitted = [], []
    for match in _OMIT.finditer(question):
        if spans and match.start() < spans[-1][1] or _LITERAL.search(question[:match.start()]):
            continue
        start, verb = match.end(), match["verb"]
        if not verb and (serial := _SAID.match(question, start)):
            values = re.findall(_TOKEN, serial["all"])
            if any(len(value) > 60 or not re.search(r"\d", value) for value in values):
                return question, (), _INCOMPLETE
            omitted.extend(("trade_no", value.upper()) for value in values)
            end = serial.end()
            if end < len(question) and question[end] in '”"》」』’\'':
                end += 1
        elif (party := _ACCOUNT.match(question, start) or _RECIPIENT.match(question, start)) and (verb or party["role"]):
            role = party["role"]
            side = "payer" if verb == "来自" or not verb and role.startswith("付") else "payee"
            value = canvas_sums.AccountNumber(party["value"]) if party.re is _ACCOUNT else party["name"].strip()
            if (role and role.startswith("付") != (side == "payer")) or not value or len(value) > 60 or re.search("[*＊]", value):
                return question, (), _INCOMPLETE
            omitted.append((side, value))
            end = party.end()
        else:
            if re.match(rf"{_CALLED}\s*(?:是|为|[:：])", question[start:]):
                return question, (), _INCOMPLETE
            continue
        if re.match(r"\s*(?:或|还是|、|[和与及跟](?=[账帐卡]|\s*[a-zA-Z0-9])|[.~/—]|开头|结尾|到|至)", question[end:]):
            return question, (), _INCOMPLETE
        tail = _OBJECT.match(question, end)
        # In 不含流水号 X 的付款, 付款 may be the only direction.
        keep = tail[0][-2:] if tail and not re.search(r"[收付]款|收[进入]|支出|付出", question[:match.start()]) else ""
        spans.append((match.start(), tail.end() if tail else end, keep))
    for start, end, keep in reversed(spans):
        question = question[:start] + " " + keep + question[end:]
    if omitted:
        roles, issue = account_scope(question)
        included = {one for key, one in roles.items() if key != "without"}
        numbers_asked = {one.upper() for found in _SAID.finditer(question) for one in re.findall(_TOKEN, found["all"])}
        if issue or any(value in (numbers_asked if side == "trade_no" else included)
                        or side != "trade_no" and not isinstance(value, canvas_sums.AccountNumber) and value in question
                        for side, value in omitted):
            return question, (), issue or "同一对象既要包含又要排除。请明确查询范围后再查。"
    return question, tuple(dict.fromkeys(omitted)), ""


def excludes(facts):
    """The older short account form also applies to free lookups and drills."""
    return bool(facts.exclusions) or any(one.side == "without" for one in accounts(book_words(facts)))


def plain_account(question):
    """Only one stated account, with no other conditions or request for a comparison."""
    claims = list(accounts(question))
    if len(claims) != 1 or claims[0].side == "without":
        return None
    claim = claims[0]
    text = re.sub(r"\s+", "", question.replace(claim.words, "\0", 1))
    if re.fullmatch(r"(?:请问|请|查一下|查|查询|统计|列出|把|将|本方|一共|总共)*"
                    r"(?:[付转打汇]给|收到|来自|从|[收付]款[人方]?|涉及)?[是为:：]*\0"
                    r"(?:的|有|共|一共|总共|合计|收了?|付了?|转出|转入|付款|收款|交易|流水|往来|记录|明细|金额|几笔|多少笔|多少|钱|[？?。！!])*", text):
        return claim


def _dates(question, books=()):
    """Without blanks, and with 五月十二日 as 5月12日. 周二 stays as it is. With the `books`, 上个月 is written as its dates."""
    plain = re.sub(r"\s", "", question)
    if books and all(books):
        plain = canvas_dates.years(plain, *books)
    return re.sub(r"[零〇一二三四五六七八九十]+(?=[年月日号])", lambda one: canvas_dates._digits(one[0]), plain)


def numbers(question):
    """(the numbers it calls a payment's own, others that are one if the books have them)."""
    plain = without_accounts(exclusions(_even(question))[0])
    if _PIECE.search(plain):
        return [], []
    said = [one for match in _SAID.finditer(plain) for one in re.findall(_TOKEN, match["all"]) if re.search(r"\d", one)]
    this = [one for shape in (_THIS, _OF) for match in shape.finditer(plain) if (one := next(filter(None, match.groups()))) and re.search("[A-Za-z]", one)
            and re.search(r"\d{3}", one) and not re.search("[-_/]", one) and not _OTHER.search(plain[:match.start()])]
    named = list(dict.fromkeys(one.upper() for one in (*said, *this)))
    rest = [match[1].upper() for match in _ANY.finditer(plain) if not _OTHER.search(plain[:match.start()]) and (
        re.search("[A-Za-z]", match[1]) and re.search(r"\d{3}", match[1]) or re.fullmatch(r"\d{10,}", match[1]))]
    return named, [one for one in dict.fromkeys(rest) if one not in named]


def only(question, named):
    """Whether it asks for nothing but what the payments of these numbers are, read to its last word."""
    plain = re.sub(r"\s+", " ", _even(question)).upper()
    plain = re.sub("[《》「」『』‘’]", '"', plain)
    for one in sorted(named, key=len, reverse=True):
        plain = re.sub(rf"(?<![A-Z0-9_/-]){re.escape(one)}(?![A-Z0-9_/-])", "\0", plain)
    plain = re.sub(r"\s+", "", plain).replace("N", "?").replace("\0", "N").strip("?。.!")
    return not _CURRENCY.sub("", _PAYMENT.sub("", _ITSELF.sub("", plain, count=1))).strip("?。.!")


def _mentions(facts):
    """The span of each filename in the original question, with its relative member path."""
    if "." not in facts.words:
        return
    names = canvas_paths.ledger_files(facts.words, facts.pieces)
    if not names:
        return
    tokens = re.compile("|".join(map(re.escape, names)), re.I)
    for match in tokens.finditer(facts.words):
        before, name, after = facts.words[:match.start()], match[0], facts.words[match.end():]
        if after.startswith(("/", "\\")) or re.match(r"\s*·\s*", after):  # The container of an archive member.
            continue
        # The path reader leaves possible verbs in the question. Inside quotes or a
        # separate filename, keep the entire input, including 付 in 合成付款.csv.
        if (re.match(r"""[”"》」』’']""", after) and (quote := _QUOTED.search(before))
                and not canvas_paths._ROOT.match(quote[1]) and not quote[1].startswith(("/", "\\"))):
            before, name = before[:quote.start(1)], quote[1] + name
        elif (saved := _SAVED_AS.match(name)) and canvas_paths.bare(name[saved.end():]):
            # The general path reader allows an initial code and a space in a
            # filename. In 流水号 X 导出到03.csv, X still belongs to the question.
            before, name = before + name[:saved.end()], name[saved.end():]
        elif (head := re.search(r"""(?:^|\s)([^\s/\\:，。、“"《「『‘']+)$""", before)):
            prefix = _FILE_VERB.sub("", head[1])
            if prefix and canvas_paths.bare(prefix + name) in facts.files:
                before, name = before[:-len(prefix)], prefix + name
        # Preserve a relative member path, never a local absolute path.
        while folder := re.search(r"""([^\s/\\:，。、“"《「『‘']+)[/\\]$""", before):
            part = _FILE_VERB.sub("", folder[1])
            if part.upper() not in facts.pieces and not part.isdecimal() and not canvas_paths.ending(part):
                break
            before, name = before[:-len(part) - 1], part + "/" + name
        if before.endswith(("/", "\\")):
            name = match[0]
            if (root := canvas_paths._ROOT.search(before)) and _DESTINATION.search(before[:root.start()]):
                before = before[:root.start()]
        if container := re.search(rf"({tokens.pattern})\s*·\s*$", before, re.I):
            before, name = before[:container.start()], container[1] + " · " + name
        name = re.sub(r"(\.(?:zip|rar|7z))\s*·\s*", r"\1 · ", name.replace("\\", "/"), flags=re.I)
        yield len(before), match.end(), name


def _files(facts):
    """An input list shares a qualifier. Output names never become sources, even after withdrawal."""
    found = list(_mentions(facts))
    at = 0
    while at < len(found):
        start, end, name = found[at]
        output = bool(_DESTINATION.search(facts.words[:start]))
        together = [name]
        at += 1
        while at < len(found) and _JOINED.fullmatch(facts.words[end:found[at][0]]):
            _, end, name = found[at]
            together.append(name)
            at += 1
        for one in together:
            yield one, facts.words[end:], output


def input_files(facts):
    """Only the inputs can qualify the records a person asks for."""
    return ((name, after) for name, after, output in _files(facts) if not output)


def only_outputs(facts):
    """At least one explicit destination, no other file."""
    return {output for _, _, output in _files(facts)} == {True}


def _numbered_files(facts):
    for name, after in input_files(facts):
        words = "文件" + _even(after)
        if (at := _IN_FILE.match(words)) and (said := _SAID.match(words, at.end())):
            yield name, re.findall(_TOKEN, said["all"].upper())


def file_issue(facts):
    """The ledger file predicate is positive only. An excluded source must not be selected."""
    if not re.search(rf"{_EXCLUDE}|以外|之外", facts.words):
        return ""
    for start, end, name in _mentions(facts):
        if _DESTINATION.search(facts.words[:start]):
            continue
        before = facts.words[:start].rstrip(""" ：:“"《「『‘'""")
        after = facts.words[end:].lstrip(""" ”"》」』’'""")
        unquoted = not re.search(r"""[“"《「『‘']$""", facts.words[:start])
        if (_LEAVE.search(before.removesuffix("文件")) or re.match("的?(?:以外|之外|除外|不算|不计)", after)
                or unquoted and re.match(rf"(?:{_EXCLUDE})(?=[A-Za-z0-9])", name)):
            return "暂不能按文件排除流水，请指定要查询的原件。"
    return ""


def numbered_file(facts, number):
    """A single file explicitly qualifying this printed number, even after withdrawal."""
    if not number:
        return None
    files = {name.upper(): name for name, numbers in _numbered_files(facts) if number.upper() in numbers}
    if len(files) == 1:
        return next(iter(files.values()))


def printed_number(facts, file):
    """Direct export can precede the program's lookup. Use the same file and number there."""
    if not file:
        return None
    named, _ = numbers(book_words(facts))
    if len(named) == 1 and numbered_file(facts, named[0]) == file:
        return named[0]


def book_words(facts, files=None, *, marked=False):
    """Mask the full ledger input when the path reader kept part of it as possible words
    of the question. Leave the original reading for documents and other searches."""
    whole = None if files is None else {name.upper() for name in files}
    words = facts.words
    for start, end, name in reversed(list(_mentions(facts))):
        if whole is None or name.upper() in whole:
            words = words[:start] + ("文件" if marked else " ") + words[end:]
    if words == facts.words:
        return facts.worded if marked else facts.question
    question, *_, worded = canvas_paths.split(words)
    return worded if marked else exclusions(question)[0] if facts.exclusions else question


_MEMO = re.compile(
    r"(?:请问)?(?:备注|摘要|附言)(?:里|上)?(?:写着|写的(?:是)?|注明|标明)[：:]?"
    r"(?P<word>(?:[0-9]{1,12}(?:\.[0-9]{1,2})?[千万亿]?|[零一二两三四五六七八九十百千万亿]{1,12})(?:元|美元|港元|块钱?))"
    r"的[这那]笔(?P<item>货款|借款|运费|工程款|材料款|服务费|租金|押金|定金|尾款|款项|转账|流水)?"
    r"[,，]?(?:实际|到底)(?:支付|付|转|汇)了?多少(?:钱|元)?[?？。]?")


def memo(facts):
    """One payment located by what its memo says. A number there is literal text."""
    if not facts.pieces and not facts.earlier:
        return _MEMO.fullmatch(re.sub(r"\s+", "", facts.question))


def look(facts, run, held):
    """The program's own search by each number. `held`: which of some numbers a payment has."""
    words = book_words(facts)
    roles, issue = account_scope(words)
    issue = issue or file_issue(facts)
    if issue:
        facts.used = True
        facts.blocks.append(issue)
        facts.settled.add(issue)
        return
    if claim := plain_account(words):
        before = len(facts.blocks)
        given = {claim.side: str(claim.value)}
        if (run("case_db_summary", given) or "").startswith("核对条件"):
            # A memo can repeat the number verbatim. The role was explicit.
            run("case_db_summary", given)
        facts.settled.update(facts.blocks[before:])
        return
    if clue := memo(facts):
        # Read every direction and currency. Even an incoming payment can
        # have an outgoing memo, and several rows can have the same memo.
        before = len(facts.searches)
        run("case_db_summary", {"summary": clue["word"], "original": True})
        for one in facts.searches[before:]:
            if (dict(one.holds()) == {"summary": clue["word"]} and one.days is None and not one.timed
                    and not canvas_guard.numbers(facts.question, (), [one])):
                facts.settled.add(one.block)
        return
    named, perhaps = numbers(words)
    if not named and not perhaps:
        return
    there = held([*named, *perhaps])
    facts.numbers = [*named, *(one for one in perhaps if one in there)][:5]
    if not facts.numbers:
        return
    files = {name for one in facts.numbers if (name := numbered_file(facts, one))}
    question = _IN_FILE.sub("", _even(book_words(facts, files, marked=True))) if files else facts.question
    facts.only = only(without_accounts(question) if roles else question, facts.numbers)
    original = bool(re.search("原件|原文|原格|原始|怎么写", facts.question))
    for one in facts.numbers:
        run("case_db_summary", {"trade_no": one, **{key: str(value) for key, value in roles.items() if key != "without"},
                                **({"original": True} if original and one in there else {})})
        if one not in there and not facts.only and not original and not numbered_file(facts, one):
            # A remark can help a broader inquiry, but cannot identify the payment or its original.
            kept = facts.kept()
            run("case_db_summary", {"summary": one})
            if not facts.searches or facts.searches[-1].given.get("summary") != one or facts.searches[-1].block not in facts.found():
                facts.back(kept)


_BEYOND = re.compile(rf"({_WHO})[^,?。;]*?(?:{_MOVED}|往来|来往|[付转打汇收]了?|多少|明细)")
_SIDES = {"收": "payee", "付": "payer"}


def beyond(facts):
    """(the number, the side, what the other party is searched as) where the question goes on to ask of the other party of the
    one payment it names."""
    if len(facts.numbers) != 1 or facts.only or not (match := _BEYOND.search(_even(facts.question))) or re.search("双方", match[1]):
        return None
    said = facts.numbers and {name for name, words in (("payer", "[付转打汇]了"), ("payee", "收[了到]")) if re.search(words, _even(facts.question)[match.start():])}
    return facts.numbers[0], _SIDES.get(match[1][0]), next(iter(said)) if len(said) == 1 else "party"


_NO_WEEK = re.compile(r"除了|除去|除开|以外|之外|不算|不含|不包括|不是|那天|这天|当天|当日")


_TOWARDS = re.compile(r"(?P<payer>(?:付|转|支付|汇|打)了?给了?(?:N|谁)|[给向]N(?:付|转)(?!.*谁))|(?P<payee>收到?了?N|(?:N|谁)(?:付|转)了?给(?:本方|我))")


def week(facts, whole=True):
    """The search for the days of the week the question names, or None. `whole`: only where it is read to its last word, so
    that the search is all that was asked."""
    from . import canvas_flows
    plain = re.sub(r"[零〇一二两三四五六七八九十]+(?=[点时])", lambda one: canvas_dates._digits(one[0]), _dates(_even(facts.question), facts.books)).rstrip("?。!")
    found = canvas_dates.weekly(plain)
    if not found or facts.weekdays or facts.surnamed or _DATED.search(plain) or _NO_WEEK.search(found[0]) or whole and re.search("[他她它]|[这该]个?账户", plain):
        return None
    rest, days, word = found
    clocks = [match[0] for match in canvas_dates._CLOCKS.finditer(rest)]
    periods = canvas_limits._PERIOD.findall(canvas_dates._CLOCKS.sub("", rest))
    if len(clocks) > 1 or len(periods) > 1:
        return None
    given = {"when": f"{periods[0] if periods else ''}{canvas_dates.week_words(days)}{clocks[0] if clocks else ''}", "order": "时间从早到晚", "limit": canvas_flows.LIST_ROWS}
    rest = canvas_limits._PERIOD.sub("", canvas_dates._CLOCKS.sub("", rest))
    people = []
    for name in sorted(facts.parties, key=len, reverse=True):
        if tail := next((name[at:] for at in range(len(name) - 1) if name[at:] in rest), None):
            if sum(one.endswith(tail) for one in facts.parties) == 1:
                people.append(name)
                rest = rest.replace(tail, "N")
    if len(people) == 1:
        given["party"] = people[0]
    way, unsure = canvas_flows._asked_way(plain, facts.own, facts.parties), False
    if not way and (said := {name for name, words in (("payer", canvas_limits._OUT), ("payee", canvas_limits._IN)) if re.search(words, rest)}):
        # 海港代理每周二付了多少 and 是谁付的 turn the way round, and are left to the model.
        side = _TOWARDS.search(rest)
        way = side.lastgroup if side else next(iter(said)) if whole and len(said) == 1 and not re.search("N|谁", rest) else None
        unsure = not way and (len(said) == 1 or "N" in rest or "谁" in rest)
    if way:
        given[way] = "本方"
        if "party" in given:
            given["payee" if way == "payer" else "payer"] = given.pop("party")
    left = re.sub("[都每,，、]", "", canvas_limits._WORDS.sub("", re.sub("每[次笔]", "", rest)))
    return None if whole and (left or unsure or len(people) > 1 or rest.count("N") > 1) else given


def of_week(facts):
    """The days of the week that were asked for, in the books, or None."""
    asked = week(facts, False)
    if not asked or not facts.books or not all(facts.books):
        return None
    rest, days, _ = canvas_dates.weekly(asked["when"])
    try:
        day = canvas_dates.clocks(rest)[0] if rest else ""
        spans = canvas_dates.ranges(day, *facts.books) if day else [tuple(facts.books)]
    except canvas_dates.Unread:
        return None
    first, last = facts.books
    return frozenset(one.toordinal() for one in canvas_dates.on(days, spans, first, last))


def unsearched(facts):
    """The search for the days of the week that were asked for, where none was made of them all."""
    held = of_week(facts)
    return None if held is None or any(one.days == held for one in facts.searches) else week(facts, False)


def of_numbers(facts):
    """[the results for the numbers the question names], or [] where not each of them has one."""
    found = []
    roles, _ = account_scope(book_words(facts))
    for one in facts.numbers:
        file = numbered_file(facts, one)
        conditions = [{**roles, "trade_no": one, **({"file": file.upper()} if file else {})}]
        if not facts.only and not file and not roles:
            conditions.append({"summary": one})
        mine = [search.block for search in facts.searches if not search.timed and search.days is None
                and {key: value.upper() if key in ("trade_no", "summary", "file") else value for key, value in search.holds()} in conditions]
        if not any(search.block in mine and "trade_no" in search.given for search in facts.searches):
            return []
        found += mine
    return list(dict.fromkeys(found))


def answered(facts):
    return bool(facts.settled) or facts.only and bool(of_numbers(facts))


def people(facts, names):
    """{周二: the parties called so}, for a word that may be a day of the week as well. Beside a date, or beside a day no party
    is called by, it is the day, and that is said (`canvas_kept`)."""
    plain = _dates(facts.question)
    asked = {word: _called(word, names) for word in dict.fromkeys(_DAY.findall(plain))}
    if not all(asked.get(word) for word in re.findall(WEEK, plain)):
        return {}
    # Whom money is given to or comes from is a person beside a date too: 5/6以前给周二的.
    if _DATED.search(plain) and not all(_GIVEN.search(plain.replace(word, "\0")) for word in asked):
        return {}
    return asked


_GIVEN = re.compile("(?:[给向跟和与同借欠还收]|[付转汇打收][了过到]|来自)\0(?![付转收支花打汇进出])|\0(?:[给向借欠还]|的[钱款])")


def _called(word, names):
    return sorted(one for one in names if re.search(rf"{word}(?:$|先生|女士|[(（])", one))


def namesakes(facts, names):
    """The bare days of the week a question names that a party of the case is called by too."""
    return [word for word in dict.fromkeys(_DAY.findall(_dates(facts.question))) if _called(word, names)]


def surnamed(question, names):
    """Whether it names a party whose name goes on after what looks like a day of the week: 周五福."""
    plain = re.sub(r"\s", "", question)
    return any(name[at.start():at.end() + 1] in plain for name in names for at in re.finditer(f"{WEEK}(?=[一-鿿])", name))


_SIDE_TOTAL = r"(?:一共|总共)?(?:多少|几)笔[、，,]?(?:合计|共计|总计|一共)多少(?:钱|金额)?"
_HOLDER_TOTALS = re.compile(
    rf"(?:请问)?(?P<name>[A-Za-z·一-鿿]{{2,20}}?)(?:一共|总共)?(?:付给别人|付出|转出|支出){_SIDE_TOTAL}"
    rf"[?？。；;，,](?:收到|收进|转入|收入){_SIDE_TOTAL}[?？。]?")


def _holder(facts):
    if not (facts.pieces or facts.earlier or facts.unread or facts.weekdays):
        if match := _HOLDER_TOTALS.fullmatch(re.sub(r"\s+", "", facts.question)):
            return match["name"]
    return ""


def _directions(facts, name):
    """Only unfiltered totals for this exact holder cover a direction."""
    if name != facts.alone or name not in facts.holders:
        return set()
    return {side for one in facts.searches for side in ("payer", "payee")
            if one.days is None and not one.timed and one.given.get("by", "不分组") == "不分组"
            and dict(one.holds()) == {side: name}}


def person(facts):
    """Yield missing searches for the named person, observing each completed search."""
    for word, called in facts.weekdays.items():
        name = called[0] if len(called) == 1 else word
        if not any(_about(one, word, called) for one in facts.searches):
            spans = canvas_limits._PERIOD.findall(_dates(facts.question, facts.books))
            yield {"party": name, **({"when": spans[0]} if len(spans) == 1 else {})}

    # Two separate counts and sums, with one explicit subject. A search
    # for receipts alone cannot answer how much that holder paid.
    if not (name := _holder(facts)):
        return
    if not facts.searches and not facts.alone:
        # No call has read the case's names. Keep this first search only
        # when the ledger resolves the entire subject as one own holder.
        before = facts.kept()
        yield {"payer": name}
        if facts.unread or facts.unfinished:
            return
        if name != facts.alone or name not in facts.holders:
            facts.back(before)
            return
    if name == facts.alone and name in facts.holders:
        done = _directions(facts, name)
        for side in ("payer", "payee"):
            if side not in done:
                yield {side: name}


def _about(one, word, called):
    return any(word in (value := str(one.given.get(key, ""))) or value and value in called for key in ("payer", "payee", "party"))


def reading(facts, given):
    """What a result's title says of such a word, where the question has not the whole name."""
    plain = re.sub(r"\s", "", facts.question)
    said = [f"问话里的“{word}”按本案的“{'、'.join(called[:3])}”查，不是按星期{word[-1]}查" for word, called in facts.weekdays.items()
            if not any(one in plain for one in called) and any(word in (value := str(given.get(key, ""))) or value and value in called for key in ("payer", "payee", "party"))]
    return f"（{'；'.join(said)}）" if said else ""


def by_weekday(facts, sql):
    """Whether a free query took such a person for the day."""
    return bool(facts.weekdays and _BY_WEEKDAY.search(sql))


def rows(question, given):
    """The conditions, with a list as long as any other where the question does not say how many. More is never left out unsaid."""
    # 6月15日到最后一天 ends with the books, and asks for no last one.
    if not question or "limit" not in given or given.get("original") or _COUNT.search(re.sub(r"[到至]最[后末]一?天", "", re.sub(r"\s", "", _even(question)))):
        return given
    return {**given, "limit": max(given["limit"], LISTED)}


def _conditions(one):
    held = {key: value for key, value in one.given.items() if key not in WHOLE and not (key in ("payer", "payee", "party") and value == "本方")}
    return held, one.days is not None, one.timed


# These may ask of the case as a whole beside what they name.
_WHOLE = re.compile("全案|本案|全部|所有|总|共|合计|整个|那个?[年月周]|如果没有|没有的话|[前后]几天|占|比例|最|第|平均|还有|前后|[之以][前后]|比|其中|其他|其它|其余|别的|分别|各|谁|哪些人|哪些对方|哪[几个]")


def _said(facts, one):
    """Whether the side of the case is on is the one the question says."""
    words = {"payer": canvas_limits._OUT, "payee": canvas_limits._IN}
    return all(name not in one.given or one.given[name] != "本方" or re.search(words[name], facts.question) for name in words)


def both_ways(facts):
    """What searches for all dealings of one person found, where one way is asked about and the same was searched that way."""
    if len([1 for words in (canvas_limits._OUT, canvas_limits._IN) if re.search(words, facts.question)]) != 1:
        return set()

    def rest(one):
        return {key: value for key, value in one.given.items() if key not in {*WHOLE, "payer", "payee", "party"}}, one.when, one.start, one.stop

    found = set()
    for wide in facts.searches:
        person = wide.given.get("party")
        if person in (None, "本方") or {"payer", "payee"} & wide.given.keys():
            continue
        if any("party" not in one.given and person in (one.given.get("payer"), one.given.get("payee")) and one.block != wide.block and rest(one) == rest(wide)
               for one in facts.searches):
            found.add(wide.block)
    return found


def none_that_day(facts):
    """The searches for the very days the question names, and for nothing else, that found none."""
    return [one for one in facts.searches if one.days is not None and one.block not in facts.found() and named(facts, one) and _said(facts, one)]


def lead(facts):
    """What stands first though nothing was found: the days asked for, and the one way that was asked about."""
    one_way = len([1 for words in (canvas_limits._OUT, canvas_limits._IN) if re.search(words, facts.question)]) == 1
    none = none_that_day(facts)
    found = any(one.block in facts.found() and named(facts, one) for one in facts.searches)
    return {one.block for one in none if not found or one_way and "本方" in (one.given.get("payer"), one.given.get("payee"))}


def unapplied(facts):
    """The person's words for a time that nothing which was read kept to, and that the program cannot read, or ''."""
    if not facts.question or any(one.days is not None or one.timed for one in facts.searches) or facts.weekdays or facts.surnamed or _FULL.search(facts.question):
        return ""
    plain = re.sub(r"\s", "", facts.question)
    attempted = re.sub(r"\s", "", facts.undated)
    if attempted and attempted in plain and not any(one.endswith(attempted) for one in facts.parties):
        # A refused "when" can be the holder's name. The case's own
        # holders are absent from parties. Require an actual name filter.
        if attempted != facts.alone or attempted not in facts.holders or not any(
                one.given.get(side) == attempted for one in facts.searches for side in ("payer", "payee", "party")):
            return attempted
    word = re.search(rf"[上下本这]*个?(?:第[一二三四五]个)?{canvas_dates._WEEK}(?:[一二三四五六日](?:{canvas_dates.MORE})?|[天末])"
                     r"|[上下本这]个?(?:月|周|星期|礼拜|季度)(?!初|底|末)|昨天|前天|今天|最近(?:[一二两三四五六七八九十几半\d]+个?)(?:天|日|周|星期|礼拜|月|季度|年)", plain)
    return word[0] if word else ""


_FULL = re.compile("全案|本案|占|比例|整个案")


def beside(facts, one):
    """Whether a search was for days the question does not speak of: that nothing is there tells the person nothing."""
    from . import canvas_free
    if one.days is None or not facts.books or not all(facts.books):
        return False
    if (days := of_week(facts)) is None:
        if not (asked := canvas_free.span(facts.question, facts.books)):
            return False
        days = range(asked[0].toordinal(), asked[1].toordinal() + 1)
        if asked == tuple(facts.books) and not canvas_limits._PERIOD.search(facts.question):
            return True
    return not one.days & frozenset(days)


def _wider(facts):
    """What was found once the days that were asked for had been let go."""
    def rest(one):
        return {(key, str(value)) for key, value in _conditions(one)[0].items()}
    return {other.block for one in none_that_day(facts) for other in facts.searches
            if other.block in facts.found() and (other.days is None or one.days < other.days) and rest(other) <= rest(one)}


def both(facts):
    """The search for both ways together, where the question asks for that as well and each way was searched by itself."""
    if not re.search("一共|总共|合计|总计|共|加起来", facts.question):
        return None

    def rest(one, name=None):
        return {key: value for key, value in one.given.items() if key not in (name, "money", "by", "order", "limit")}, one.days
    for out in facts.searches:
        if out.given.get("payer") != "本方" or out.timed or {"payee", "original", "sources"} & out.given.keys():
            continue
        same = rest(out, "payer")
        if any(one.given.get("payee") == "本方" and not one.timed and rest(one, "payee") == same for one in facts.searches) and not any(
                rest(one) == same and not one.timed for one in facts.searches):
            given = {key: value if isinstance(value, str) else str(value) for key, value in same[0].items()}
            if out.days is not None:
                if not out.days or max(out.days) - min(out.days) + 1 != len(out.days):
                    continue
                given["when"] = "至".join(dict.fromkeys(str(date.fromordinal(day)) for day in (min(out.days), max(out.days))))
            return given
    return None


def aside(facts):
    """The results nobody asked for: of the whole case, where another one was searched by what was named, and of more days
    than were asked for, where there is nothing on those."""
    if (name := _holder(facts)) and len(_directions(facts, name)) == 2:
        # Both requested totals have been read. A total of another
        # holder's dealings can contain unrelated payments of their own.
        others = facts.holders - {name}
        return {one.block for one in facts.searches if one.days is None and not one.timed and len(one.holds()) == 1
                and any(one.given.get(side) in others for side in ("payer", "payee", "party"))}
    if _WHOLE.search(facts.question):
        return set()
    return _whole_case(facts) | _wider(facts)


def _whole_case(facts):
    if not any(one.block in facts.found() and named(facts, one) or one.block in facts.beside for one in facts.searches):
        return set()
    return {one.block for one in facts.searches if not {key for key in one.holds()} and one.days is None and not one.timed}


def everything(one):
    """Whether it looked at the case as a whole."""
    held, days, timed = _conditions(one)
    return not held and not days and not timed


def named(facts, one):
    """Whether every condition it had is of the question's own words, and it had one."""
    held, days, timed = _conditions(one)
    if not held and not days or timed:
        return False
    plain = re.sub(r"\s", "", facts.question)
    if days and (week_days := of_week(facts)) is not None:
        if one.days != week_days:
            return False
    elif days:
        spans = [match[0] for match in canvas_limits._PERIOD.finditer(_dates(plain, facts.books))]
        try:
            found = canvas_dates.ranges(spans[0], *facts.books) if len(spans) == 1 else ()
        except canvas_dates.Unread:
            return False
        low, high = (day.toordinal() for day in facts.books) if all(facts.books) else (0, 0)
        if not found or one.days != frozenset(day for a, b in found for day in range(max(a.toordinal(), low - 1), min(b.toordinal(), high) + 1)):
            return False
    # 周二 names 测试周二, by the end of the name.
    return all(str(value).upper() in plain.upper() or key in ("payer", "payee", "party") and any(value[at:] in plain for at in range(1, len(value) - 1))
               for key, value in held.items() if key in ("payer", "payee", "party", "summary", "trade_no")) and held.keys() <= {
                   "payer", "payee", "party", "summary", "trade_no"}
