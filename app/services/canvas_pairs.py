"""Who paid whom, where the question says so outright.

林合成付给周测试多少 names both sides and the way between them. A small model often fills in only one of the two and
answers another question, so the program reads them itself. It reads only what leaves no doubt: two names of the
case, one verb between them, and nothing that turns the direction round. All else is left to the model.
"""
import re

_FIRM = r"(?:股份有限公司|有限责任公司|有限公司|股份公司|公司|集团)$"
_COMMON = re.compile(r"(?:有限|责任|股份|集团|公司|商行|贸易|物流|科技|实业|建材|咨询|代理|中心|经营部|工作室|服务|商贸)+")
_GIVE = r"(?:付|转|汇|打|借|还|退|支付|划|拨|送|给|转账|汇款|打款|付款|还款|退款)"
# Words between the first name and the verb that change nothing of who pays.
_TURNS = re.compile("收|从|被|向|欠|让|叫|替|帮|代|跟|和|与|同|及|、|除|不是|或")
_FOR = ("替", "帮", "代", "让", "叫", "被", "由")
_PAYS = re.compile(rf"(?P<rest>[^，,。？?！!；;：:\n]{{0,16}}?){_GIVE}+(?:过|了|到|入|向|往|给|钱|款|账)*")
_TO = re.compile(r"(?P<rest>[^，,。？?！!；;：:\n]{0,16}?)[向往](?:了)?")
_GOT = re.compile(r"(?P<rest>[^，,。？?！!；;：:\n]{0,16}?)(?:收(?:到|过|了|取|进)*|(?:从|由))")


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


# All that may stand beside the two and the verb where their whole sum is asked for, and nothing narrower.
_PLAIN = re.compile(rf"(?:请问?|帮我|麻烦|我想知道|查一?下|看一?下|{_GIVE}|过|了|到|入|向|往|从|由|钱|款项?|收|取|进|那里?|的|一共|总共|合计|共|都|是|有|没|多少|几|笔|次|总额|金额|吗|呢|啊|元|[，,。？?！!、和])*")


def plain(db, question):
    """(payer, payee) where the question asks for no more than what the one paid the other in all, or ()."""
    pair, _ = read(db, question)
    rest = re.sub(r"[\s“”\"'「」]", "", question)
    names = {one: one for name in pair for one in ({name} | {name[at:] for at in range(1, len(name) - 2)} | {re.sub(_FIRM, "", name)})}
    for one in sorted(names, key=len, reverse=True):
        rest = rest.replace(one, "")
    return pair if pair and _PLAIN.fullmatch(rest) else ()


def read(db, question):
    """((payer, payee) or (), the one own person named where the case has several or "")."""
    question = re.sub(r"[\s“”\"'「」]", "", question)
    if not question:
        return (), ""
    rows = db.execute("""select distinct name,own from parties where name is not null and length(name)>1
            and contains(?,right(regexp_replace(name,?,''),2))
        union select distinct n.number,p.own from party_numbers n join parties p on p.party=n.party
            where length(n.number)>5 and contains(?,n.number)""", [question, _FIRM, question]).fetchall()
    own = {name for name, mine in rows if mine}
    surfaces = _surfaces({name for name, _ in rows})
    if not surfaces:
        return (), ""
    pattern = re.compile("|".join(map(re.escape, sorted(surfaces, key=len, reverse=True))))
    found = list(pattern.finditer(question))
    people = list(dict.fromkeys(surfaces[one[0]] for one in found))
    pairs = set()
    for one, two in zip(found, found[1:]):
        first, second, between = surfaces[one[0]], surfaces[two[0]], question[one.end():two.start()]
        after = question[two.end():two.end() + 12]
        if first == second or question[:one.start()].endswith(_FOR):
            continue  # 替周测试付给丁 is not paid by 周测试.
        if (match := _PAYS.fullmatch(between)) and not _TURNS.search(match["rest"]) and not re.search(_GIVE, match["rest"]):
            pairs.add((first, second))
        elif (match := _TO.fullmatch(between)) and not _TURNS.search(match["rest"]) and re.match(rf"(?:一共|总共|共|都)*{_GIVE}(?!钱?的)", after) and not re.match("借", after):
            pairs.add((first, second))
        elif (match := _GOT.fullmatch(between)) and not _TURNS.search(match["rest"]) and (
                between[-1] not in "从由" or re.match("(?:那里?|那儿|处|手里)?(?:一共|总共|共)*(?:收|拿|得)", after)):
            pairs.add((second, first))
    several = db.execute("select count(distinct label) from parties where own").fetchone()[0] > 1
    alone = people[0] if several and len(people) == 1 and people[0] in own else ""
    return (pairs.pop() if len(pairs) == 1 else ()), alone
