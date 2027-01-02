"""Whether the case's own side paid one named person, or was paid by one: 他有没有给王五转过钱.

Only a question that is read to its last word is held to: one name, one direction, and nothing beside it. Then a search for a
piece of the name is one for the name, what was asked comes first, and what the model looked up of others is no answer.
"""
import re

from . import canvas_sums

_ME = "(?:他|她|本方|本人)"
_PAY = "(?:转|付|打|汇|支付)"
_BESIDE = "(?:有没有|是否|是不是|曾经|到底|一共|总共)*"
_MUCH = "(?:多少钱|多少笔|多少|几笔|钱|款)?(?:[，,]?(?:有|是|共)?(?:多少钱|多少笔|多少|几笔))?(?:没有?|吗|呢)?"
_NAME = "(?P<name>[A-Za-z·\u4e00-\u9fff]{2,20}?)"
_ASKED = [(side, re.compile(f"(?:请问|请?帮我查一?下|查一?下)?[，,]?{shape}")) for side, shape in (
    ("payee", rf"{_ME}?{_BESIDE}[给向]{_NAME}{_BESIDE}{_PAY}(?:过|了)?{_MUCH}"), ("payee", rf"{_ME}?{_BESIDE}[付转打汇]给(?:过|了)?{_NAME}(?:的?[钱款])?{_BESIDE}{_MUCH}"),
    ("payer", rf"{_ME}{_BESIDE}收(?:到)?(?:过|了)?{_NAME}(?:的(?:[钱款])|多少钱|几笔钱?){_MUCH}"),
    ("payer", rf"{_NAME}{_BESIDE}[给向]{_ME}{_PAY}(?:过|了)?{_MUCH}"), ("payer", rf"{_NAME}{_BESIDE}[付转打汇]给(?:过|了)?{_ME}{_MUCH}"))]
# Words that make it more than one name, or none: whom, when, how, and what is anybody's.
_NO_NAME = re.compile(
    "[谁哪他她它我你们的和与跟及或给付收转打汇借还有没是否过了吗多少几每各都其最共在把被从向年月日号]|星期|礼拜|周末|^周[一二三四五六日]$|上周|下周|本周|这周|今天|昨天|前天|"
    "以前|以后|之前|之后|后来|最近|近期|平时|平常|晚上|夜里|白天|早上|上午|下午|中午|凌晨|当时|那时|期间|曾经|真的|确实|直接|私下|单独|另外|陆续|分别|先后|经常|偶尔|从来|到底|究竟|实际|"
    "本方|本人|账户|卡|"
    "^(?:朋友|家人|家里|亲戚|亲属|老婆|老公|妻子|丈夫|父亲|母亲|父母|爸爸|妈妈|儿子|女儿|孩子|哥哥|弟弟|姐姐|妹妹|同事|老板|员工|公司|单位|企业|银行|对方|别人|外人|客户|供应商|商家|平台|个人|自己|"
    "陌生人|外地|国外|境外|海外|外面|别处)$")
_LEGAL = re.compile("(?:股份|有限|责任|公司|集团)+")


def read(question, own=()):
    """(the side the named person is on, the name), or None where the question asks anything more or else."""
    plain = re.sub(r"\s+", "", question).rstrip("？?。！!")
    for side, shape in _ASKED:
        if (match := shape.fullmatch(plain)) and not _NO_NAME.search(name := match["name"]) and not any(name in one or one in name for one in own):
            return side, name
    return None


def _names(db, value):
    """The names of the case that a search for `value` finds."""
    return {row[0] for row in db.execute(f"select distinct name from party_names where name<>'' and {canvas_sums.LIKE.format('name')}", [value] * 3).fetchall()}


def _two(db, name):
    """Whether it may be two names, one behind the other."""
    return any(_names(db, name[:at]) and _names(db, name[at:]) for at in range(2, len(name) - 1))


def numbered_holder(words, known):
    """A merchant named in full can contain a live identifier of a different account.

    Keep the name, including all accounts bearing it. An explicit account has its
    own reader. An exclusion, a pair or a list is not a single named endpoint.
    """
    if len(known) != 1:
        return None
    (word, names), = known.items()
    if (len(names) != 1 or canvas_sums._plain(names[0]) != canvas_sums._plain(word)
            or not re.search(r"\d", word) or not re.search("[一-鿿A-Za-z]", word)):
        return None
    text = re.sub(r"""[\s“”"‘’'「」『』《》]""", "", words)
    if text.count(word) != 1:
        return None
    before, after = text.split(word)
    if (re.search(r"除|不要|不算|不含|别算|不包括|剔除|去掉", before)
            or re.match(r"的?(?:以外|之外|除外|不算|不要|和|与|及|或|、)", after)):
        return None
    before = re.sub(r"(?:户名|名称|姓名)?[是为:：]*$", "", before)
    if before.endswith("给") and re.match(r"的?(?:付款|转账|汇款|打款|支付)", after):
        return "payee", names[0]
    if re.search(r"(?:[转付汇打]款?给|收款[人方]|向|转到|汇到|打到)(?:了|过)?$", before):
        return "payee", names[0]
    if re.search(r"(?:来自|收到|从|由|付款[人方])(?:了|过)?$", before):
        return "payer", names[0]
    if re.match(r"(?:给|[转付汇打]给)(?:本方|我方|本人|我)", after):
        return "payer", names[0]
    if re.match(r"的?(?:付款|支出|转出)", after):
        return "payer", names[0]
    if re.match(r"的?(?:收款|收入|转入)", after):
        return "payee", names[0]


def whole(db, facts, given, ours):
    """The conditions, with the name of the question for a piece of it. Notes in `facts` which searches are about the name."""
    asked = read(facts.question, facts.own)
    people = {key: given[key] for key in ("payer", "payee", "party") if key in given and given[key] not in ours and given[key] not in facts.own}
    if not asked or not people or "trade_no" in given:
        return given
    side, name = asked
    known = _names(db, name)
    if not known and _two(db, name):
        facts.doubtful = True
        return given
    pieces = {value for value in people.values() if value != name and value in name}
    for value in pieces if len(people) == 1 else ():
        found = _names(db, value)
        if found and (found == known or not known and name.startswith(value) and _LEGAL.fullmatch(name[len(value):])):
            facts.about.add(value)
            return given
        if not known and (len(found) == 1 or any(one.strip().lower() == value.lower() for one in found)):
            # 王五先生 may be 王五, and 王五金属 is not 王五金. The books decide: that one is shown by its own name, after the
            # sentence that the name as it was written is not there.
            facts.alike.add(value)
            return given
    if pieces and pieces == {*people.values()}:
        facts.about.add(name)
        other = "payee" if side == "payer" else "payer"
        return {**{key: value for key, value in given.items() if key not in (*people, "payer", "payee", "money")},
                side: name, other: given[other] if given.get(other) in facts.own else "本方"}
    for value in {*people.values()}:
        # 测试远山物流 is what the books call 远山物流. 王五金 is not 王五 where they have both.
        if value == name or name in value and name not in known:
            facts.about.add(value)
        elif re.fullmatch(r"[\d*]+", value):
            held = {row[0] for row in db.execute("""select distinct n.name from party_numbers a join parties p using(party) join party_names n using(key)
                where a.number=? and n.name<>''""", [value]).fetchall()}
            if held & known:
                facts.alike.add(value)  # One account of the person need not be all.
            elif not held:
                facts.doubtful = True  # The end of a card, say: whose it is is not known here.
        elif not known and value not in pieces and any(len(_names(db, value[at:at + 2])) == 1 for at in range(len(value) - 1) if value[at:at + 2] in name):
            facts.doubtful = True  # 青石公司 may be 青石建材, which nobody else is like.
    return given


_PEOPLE = ("payer", "payee", "party")


def _others(facts, one, names):
    """Whether it is about somebody beside `names` and the case's own side, or about nobody."""
    people = {one.given[key] for key in _PEOPLE if key in one.given}
    return not people & names or bool(people - names - {"本方"} - facts.own)


def _plain(facts, one):
    """Whether it asked for the name and for nothing more: no day, no amount, not one of several own holders."""
    holders = [name for name in facts.own if not re.fullmatch(r"[\d*]+", name)]
    mine = {one.given[key] for key in _PEOPLE if key in one.given} & facts.own
    return not _others(facts, one, facts.about) and one.days is None and not one.timed and {key for key, _ in one.holds()} <= {*_PEOPLE} and (not mine or mine == {*holders})


def lacking(facts):
    """The conditions of the search that was asked for, where the model made none for the name alone."""
    asked = None if facts.doubtful else read(facts.question, facts.own)
    if not asked or not facts.searches or any(_plain(facts, one) for one in facts.searches):
        return None
    side, name = asked
    return {side: name, "payee" if side == "payer" else "payer": "本方"}


def aside(facts):
    """The searches that are about somebody else or everybody, where there is one for the name that was asked for."""
    if facts.doubtful or not read(facts.question, facts.own) or not any(_plain(facts, one) for one in facts.searches):
        return []
    return [one for one in facts.searches if "trade_no" not in one.given and _others(facts, one, facts.about | facts.alike)]


def first(facts):
    """The results that say what was asked: this person, in this direction."""
    asked = None if facts.doubtful else read(facts.question, facts.own)
    return {one.block for one in facts.searches if one.given.get(asked[0]) in facts.about and _plain(facts, one)} if asked else set()
