"""Whether a person's name in the Wiki is a complete name of the originals. Chinese text does not mark where one ends.

"今收到林合成交来借款" can be read as 林合 + 成交来 or as 林合成 + 交来. Only a mention whose end is visible settles it:
one before punctuation, a cell border, the end of a line, or a word that no name ends in. Other documents of the case
may settle it too. No name is taken from a list. The surnames only tell which titles can be a person."""
from functools import cache
import re

_SURNAMES = ("王李张刘陈杨黄赵吴周徐孙马朱郑何郭高林罗梁宋谢唐许韩曹邓萧肖叶苏魏蒋田杜丁沈姜范江傅付钟卢汪戴崔任陆廖姚方金邱丘夏谭韦贾邹石熊孟秦"
             "阎闫白侯万程黎彭董薛袁潘于余冯蔡段雷龙史陶贺顾毛郝龚邵钱严覃武戚莫孔汤尹易常温乔赖文庞樊兰殷施洪翟安颜倪牛俞章鲁葛柳齐毕聂焦向欧关"
             "麦项祝岳耿梅骆符辛管舒柯裴路霍左阮祁米农丛单曲涂包卞蓝涉穆成游詹盛边车房裘解应宗娄屈鲍司裘纪童凌卓冉费")
_DOUBLE = "欧阳|上官|司马|诸葛|司徒|东方|皇甫|尉迟|公孙|慕容|令狐|宇文|长孙|端木|夏侯|南宫"
_HAN = "\u3400-\u9fff"
_NAME = re.compile(rf"(?:(?:{_DOUBLE})[{_HAN}]{{0,2}}|[{_SURNAMES}][{_HAN}]{{0,3}})")
# Ordinary words of case files that begin with a character that is also a surname.
_WORDS = re.compile(
    "(?:付款|付息|金额|金融|金属|余额|余款|项目|项下|单据|单位|单价|管理|应收|应付|应急|温度|温州|安全|安装|安徽|常务|常规|常州|成本|成员|成果|成都"
    "|任务|任职|程序|章程|白银|黄金|黄山|包装|路费|车辆|车位|车款|房屋|房产|房款|左右|文件|文书|万元|方案|方式|方法|关系|关联|关于|解除|易货|高铁|高速"
    "|高管|江苏|江西|武汉|石油|石家庄|农业|农民|农行|农村|毛利|沈阳|郑州|徐州|苏州|龙头)"
    "|.*(?:公司|银行|支行|分行|法院|委员会|集团|中心|单位|合同|协议|凭证|单据|回单|账户|款项|金额|项目|资料|记录|证明|证书|清单|经理|主任|会计|法官|律师"
    "|[表据件款票函总])$")
# A name does not end in these, and no verb that follows a name begins with them.
_AFTER = r"(?:的|之间|及|把|被|或|等人|本人|先生|女士|同志)"
# These may end a name as well, so one alone settles nothing for a short name.
_LINKS = "与和向从在于将对是为因自至须已未又也均共分即拟并应"
# The last character of a would-be name and the link behind it, when the two are one verb.
_VERB = re.compile("[交付借还转汇给归划拨存打支][与于至向自从]|[来出取]自|[属位系签]于|[作称视认改定列记写成]为")
_LABEL = re.compile(rf"(?:姓名|户名|[甲乙丙丁]方|[{_HAN}]{{1,4}}[人员方])(?:（[^（）\n]{{0,12}}）|\([^()\n]{{0,12}}\))?"
                    r"\s*(?:[：:]|(?:\s\|\s)(?:[A-Z]{1,3}\d+|第 \d+ 列)　)\s*")


def person(title):
    """The name in a title that can be a person's, or None."""
    name = re.sub(r"\s*[（(].*$|(?:先生|女士|同志)$", "", title.strip())
    name = re.sub(rf"(?<=[{_HAN}])\s+(?=[{_HAN}])", "", name)
    return name if _NAME.fullmatch(name) and not _WORDS.match(name) else None


def _longest(name):
    return 4 if re.match(_DOUBLE, name) else 3


def _joined(text):
    """The text with the lines joined that only the page width broke."""
    lines = text.split("\n")
    widest = max(map(len, lines))
    return "".join(line + ("" if len(line) >= 16 and len(line) * 5 >= widest * 4 else "\n") for line in lines)


class Names:
    """The complete names that the originals of one case prove."""

    def __init__(self, passages):
        """`passages`: {document id: [text, ...]}, everything the originals say now."""
        self.texts = {key: "\n\n".join(map(_joined, texts)) for key, texts in passages.items()}
        self.all = "\n\n".join(self.texts.values())
        self.listed = {match[0] for label in _LABEL.finditer(self.all)
                       if (match := re.compile(rf"{_NAME.pattern}(?![{_HAN}])").match(self.all, label.end())) and person(match[0])}

    @cache
    def _follows(self, name):
        """What stands behind each mention."""
        spaced = r"[ 　]?".join(map(re.escape, name))
        return [self.all[m.end():m.end() + 3] for m in re.finditer(spaced, self.all)]

    @staticmethod
    def _ends(rest):
        return not re.match(rf"[{_HAN}]", rest) or bool(re.match(_AFTER, rest))

    @staticmethod
    def _linked(name, rest):
        return rest[:1] in _LINKS and name[-1] not in _LINKS and not _VERB.fullmatch(name[-1] + rest[:1])

    @cache
    def whole(self, name):
        """Whether some mention shows that the name ends where it does."""
        rests = self._follows(name)
        if any(map(self._ends, rests)):
            return True
        links = {rest[0] for rest in rests if self._linked(name, rest)}
        # A name of full length cannot go on. Of a shorter one, the missing character would always be the same.
        return bool(links) if len(name) == _longest(name) else len(name) < _longest(name) and len(links) > 1

    @cache
    def longer(self, name):
        """The complete names that begin with this one."""
        return {name + rest[:n] for rest in self._follows(name) for n in range(1, _longest(name) - len(name) + 1)
                if re.fullmatch(rf"[{_HAN}]{{{n}}}", rest[:n]) and self.whole(name + rest[:n])}

    @cache
    def _here(self, name, key):
        """Whether this original itself can only mean this person, where the case knows one with a longer or shorter name."""
        shorter = any(self.whole(name[:n]) for n in range(1, len(name)))
        for match in re.finditer(r"[ 　]?".join(map(re.escape, name)), self.texts[key]):
            rest = self.texts[key][match.end():match.end() + 3]
            if not any(rest.startswith(other[len(name):]) for other in self.longer(name)) and (
                    not shorter or self._ends(rest) or self._linked(name, rest)):
                return True
        return False

    @cache
    def unproven(self, name, sources):
        """Whether the originals behind a page leave open who this is. `sources` is a tuple of their ids."""
        if not self.whole(name):
            # Four characters are rarely a person. They are one with a verb when their beginning is a complete name.
            return len(name) <= _longest(name) or any(self.whole(name[:n]) for n in range(2, len(name)))
        return bool(self.longer(name) or any(self.whole(name[:n]) for n in range(1, len(name)))) and not any(
            self._here(name, key) for key in sources)

    def risk(self, text, sources, titles=()):
        """The first name in `text` that its sources do not prove, or None. `titles` are the names the Wiki uses."""
        text = re.sub(rf"(?<=[{_HAN}])[ 　](?=[{_HAN}])", "", text)
        for name in sorted({*titles, *self._cut(text)}, key=len, reverse=True):
            covers = {other for other in self.longer(name)} | {other for other in titles if other != name and name in other}
            for match in re.finditer(re.escape(name), text):
                if any(text.startswith(other, match.start() - at) for other in covers
                       for at in [i for i in range(len(other)) if other.startswith(name, i)] if match.start() >= at):
                    continue
                if self.unproven(name, sources):
                    return name
                break
        return None

    def _cut(self, text):
        """Beginnings of names the originals list with a label, used in the text as if they were names."""
        for full in self.listed:
            for size in range(2, len(full)):
                if not self.whole(full[:size]) and full[:size] in text:
                    yield full[:size]
