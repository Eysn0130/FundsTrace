"""Whether a person's name in the Wiki is a complete name of the originals. Chinese text does not mark where one ends.

"今收到林合成交来借款" can be read as 林合 + 成交来 or as 林合成 + 交来. Only a mention whose end is visible settles it:
one before punctuation, a cell border, the end of a paragraph, or a word that no name ends in. Other documents of the
case may settle it too. No name is taken from a list. The surnames only tell which titles can be a person."""
import re
import unicodedata

_SURNAMES = (
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄"
    "和穆萧肖尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱丘骆高夏蔡田樊胡凌霍虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石崔吉钮龚程嵇邢滑"
    "裴陆荣翁荀羊惠甄曲家封芮羿储靳汲邴糜松井段富巫乌焦巴弓牧隗山谷车侯宓蓬全郗班仰秋仲伊宫宁仇栾暴甘钭厉戎祖武符刘景詹束龙叶幸司韶郜黎蓟薄印宿白怀蒲邰从鄂索咸籍赖卓蔺屠蒙池乔阴胥能苍双闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍"
    "璩桑桂濮牛寿通边扈燕冀郏浦尚农温别庄晏柴瞿阎闫充慕连茹习宦艾鱼容向古易慎戈廖庾终暨居衡步都耿满弘匡国文寇广禄阙东殳沃利蔚越夔隆师巩厍聂晁勾敖融冷訾辛阚那简饶空曾毋沙乜养鞠须丰巢关蒯相查后荆红游竺权逯盖益桓公"
    "付代覃兰涂肖冼佟仝苟奉母迟楚辜麦祃原矫展台檀战帅宛闻海区欧岳佘牟商阳隋揭邸亓苑扬门谌尉仉鹿茆阿尧粟初衣邝门由官冶良但庹晋鲜丛岩撒言战种")
_DOUBLE = ("欧阳|上官|司马|诸葛|司徒|司空|东方|皇甫|尉迟|公孙|公冶|公羊|慕容|令狐|宇文|长孙|端木|夏侯|南宫|闻人|赫连|澹台|宗政|濮阳|淳于|单于|太叔|申屠|仲孙|轩辕|钟离"
           "|鲜于|闾丘|亓官|司寇|呼延|百里|东郭|南门|西门|左丘|第五|拓跋|完颜|独孤")
_HAN = "〇\u3400-\u9fff\uf900-\ufaff\U00020000-\U0003ffff"
_NAME = re.compile(rf"(?:{_DOUBLE})[{_HAN}]{{0,2}}|[{_SURNAMES}][{_HAN}]{{0,3}}")
# Ordinary words of case files that begin with a character that is also a surname.
_WORDS = re.compile(
    "(?:付款|付息|代理|代表|代办|金额|金融|金属|余额|余款|项目|项下|单据|单位|单价|管理|应收|应付|应急|温度|安全|安装|常务|常规|成本|成员|成果|成立|任务|任职"
    "|程序|章程|白银|黄金|包装|路费|车辆|车位|车款|房屋|房产|房款|左右|文件|文书|万元|方案|方式|方法|关系|关联|关于|解除|易货|高铁|高速|高管|高新|石油|农业|农民"
    "|农行|农村|毛利|龙头|时间|时限|全部|全额|公司|公安|公证|公告|商业|商品|商务|国家|国有|国际|国内|国债|经营|经济|经办|计划|计算|明细|通知|通信|利息|利率|利润"
    "|家庭|家属|家具|水费|水电|水果|水泥|海关|海鲜|台账|权利|权益|居民|居间|相关|原件|原告|原料|支出|支付|支票|都市|平台|平方|双方|经理|经纪|终止|连带|保险|广告|满意|师傅"
    "|简介|印章|印鉴|空调|能源|越野|强制|红利|丰田|荣威|东风|安徽|常州|成都|温州|黄山|江苏|江西|武汉|石家庄|沈阳|郑州|徐州|苏州|杭州|宁波|宁夏|广东|广西|广州|云南|山东|山西|海南|台湾|昌平|通州)"
    "|.*(?:公司|银行|支行|分行|法院|委员会|集团|中心|单位|合同|协议|凭证|单据|回单|账户|款项|金额|项目|资料|记录|证明|证书|清单|经理|主任|会计|法官|律师|广场|小区"
    "|[表据件款票函总区县市镇村省材酒费租库厂店街])$")
# A name does not end in these, and no verb that follows a name begins with them.
_AFTER = re.compile("的|之间|及|把|被|或|等人|本人|先生|女士|同志")
# These may end a name as well, so one alone settles nothing for a short name.
_LINKS = "与和向从在于将对是为因自至须已未又也均共分即拟并应"
# The last character of a would-be name and the link behind it, when the two are one verb.
_VERB = re.compile("[交付借还转汇给归划拨存打支][与于至向自从]|[来出取]自|[属位系签]于|[作称视认改定列记写成]为|[说称尚并早确经现后仍还先再就才则正曾另表当随愿都由必只亦便故不].")
_ROLE = (r"(?:(?:出借|借款|收款|付款|证明|见证|经办|担保|保证|委托|受托|代理|联系|负责|申请|当事|债权|债务|持有|开户|持卡|汇款|承租|出租|买受|出卖|签收|被告|原告)人?"
         r"|[甲乙丙丁买卖]方|姓名|户名|户主|法定代表人|经理|股东)")
_LABEL = re.compile(rf"(?:姓名|户名|[甲乙丙丁]方|[{_HAN}]{{1,4}}[人员方])(?:（[^（）\n]{{0,12}}）|\([^()\n]{{0,12}}\))?"
                    r"\s*(?:[：:]|(?:\s\|\s)(?:[A-Z]{1,3}\d+|第 \d+ 列)　)\s*")
# A gap behind a character that stands alone is spacing, as in 林　合. Behind a word it can divide two columns, and
# so can one behind the short entries of a statement.
_GAP = re.compile(rf"(?<![{_HAN}])([{_HAN}])[ \u3000](?=[{_HAN}])(?!(?<=[借贷收付支存取入出进转男女汉元].)[{_HAN}]{{2}})")
# A sign that was not read, a mask, or the dot inside a foreign name does not show where a name ends.
_UNREAD = "·•・*＊□\u2e80-\u2fdf\ue000-\uf8ff\ufffd\u200b-\u200d"
# Stands where a page or a wrapped line breaks off, so that nobody can tell what follows.
_OPEN = "\ue000"


def people(title):
    """The names in a title that can be a person's."""
    title = _GAP.sub(r"\1", re.sub(r"[（(][^（）()]*[）)]?", " ", title)).strip()
    found = []
    for part in re.split(rf"[：:、，,/／;；&|\s]+|(?<=[{_HAN}]{{2}})[与和](?=[{_HAN}]{{2}})", title):
        name = re.sub("(?:先生|女士|同志)$", "", re.sub(rf"^{_ROLE}(?=[{_HAN}])", "", part))
        if _NAME.fullmatch(name) and not _WORDS.match(name):
            found.append(name)
    return found


def _longest(name):
    return 4 if re.match(_DOUBLE, name) else 3


def _width(line):
    return sum(2 if unicodedata.east_asian_width(char) in "WFA" else 1 for char in line)


# A line that holds a name alone, behind a short label, or behind the time of a chat message.
_ALONE = re.compile(rf"\s*(?:\d{{4}}[-/.年]\d\d?[-/.月]\d\d?日?\s+(?:\d\d?:\d\d(?::\d\d)?\s+)?|.*[：:|]\s*|[{_HAN}]{{0,3}}[人方员名]\s*)?(?:{_NAME.pattern})")


# What begins a new line of a title, loosely, and what surely begins one behind a name.
_FIELD = re.compile(rf"[{_HAN}（）()]{{1,12}}[：:]|身份|证件|联系|电话|手机|地址|住址|户籍|账号|卡号|开户|银行|日期|时间|性别|签字|签名|盖章|[{_HAN}]{{1,4}}人(?![{_HAN}]{{4}})")
_NEXT = re.compile(
    rf"{_ROLE}(?:（[^（）]{{0,12}}）|\([^()]{{0,12}}\))?\s*[：:]|(?:{_ROLE}|本人|对方|借款|付款|收款|还款|交易|转账|汇款|合同|签订|签署|出生|出具|银行|开户)?"
    r"(?:姓名|户名|身份证|证件|联系(?:电话|方式)|电话|手机|地址|住址|地点|户籍|账号|账户|卡号|开户|银行|行名|日期|时间|金额|方式|编号|利率|期限|用途|"
    r"事由|性别|民族|职务|单位|关系|备注|摘要|附言|大写|小写|合计|签字|签名|盖章)"
    r"(?:号码?)?(?:[：:（(\s\d未无]|$)|\d{4}\s?[-/.年]")
# A row of a statement, and what closes a table.
_ROW = re.compile(r"\d[\d年月日/.:-]*\s")
_CLOSING = re.compile(r"合\s?计|总\s?计|小\s?计|本页|第\s?\d+\s?页|共\s?\d+|打印|制表|备注|说明")


def _next_row(line, after):
    # The rest of a row that wraps in several cells has fewer cells than the row, or begins unlike it.
    if not _ROW.match(after):
        return _CLOSING.match(after) and not re.search(rf"\s(?!(?<=\d\s)[元页笔]$|(?<=[合总小]\s)计$)[{_HAN}]{{1,2}}$", after)
    first, second = line.split(), after.split()
    return (len(second) >= len(first) and len(second[0]) * 2 > len(first[0])
            and re.sub(r"\d+", "0", first[0]) == re.sub(r"\d+", "0", second[0]))


def _alone(line, after):
    # One character on the next line may be the rest of the name.
    return _ALONE.fullmatch(line) and len(after) != 1


def flowing(texts, *, headings=False):
    """The passages of a page layout as running text. A line end stays only where it is no accident of the width.

    With `headings` a short line stays a line of its own, whatever follows."""
    lines = []
    for text in texts:
        own = [_GAP.sub(r"\1", line.strip()) for line in re.split(r"\r\n|[\r\n\f\v]", text)]
        widest = max(map(_width, own))
        lines += [(line, _width(line) * 5 >= widest * 4, widest >= 32) for line in own]
    out = []
    for (line, full, wide), (after, *_) in zip(lines, [*lines[1:], ("",)]):
        out.append(line)
        if re.search(r"\d[,，]$", line) and re.match(r"\d{3}(?!\d)", after) or re.search(r"\d\.$", line) and re.match(r"\d\d(?!\d)", after):
            continue  # one figure on two lines
        if headings:
            ends = not (full and wide) or _FIELD.match(after)
        elif _ROW.match(line) and _next_row(line, after) and re.search(rf"\s(?:{_NAME.pattern})$", line):
            ends = True
        elif wide:
            ends = not full and (not after or _alone(line, after))
        else:
            ends = not after or _alone(line, after) and (
                not full or _NEXT.match(after) or _ALONE.fullmatch(after))
        if ends or not re.search(rf"[{_HAN}]$", line):
            out.append("\n")
        elif not re.match(rf"[{_HAN}]", after):
            out.append(_OPEN + "\n")
    return "".join(out)


def _kept(method):
    """Remember results in the object itself, so that they go when it goes."""
    def call(self, *args):
        key = method.__name__, args
        if key not in self._memo:
            self._memo[key] = method(self, *args)
        return self._memo[key]
    return call


class Names:
    """The complete names that the originals of one case prove."""

    def __init__(self, passages, office=()):
        """`passages`: {document id: [text, ...]}, all that the originals say now. The line ends in `office` files are real."""
        self._memo, self._part, self._used, parts, at = {}, {}, set(), [], 0
        for key, texts in passages.items():
            text = (_GAP.sub(r"\1", "\n\n".join(texts)) if key in office else flowing(texts)) + "\n\n"
            self._part[key] = at, at + len(text)
            at += len(text)
            parts.append(text)
        self._all = "".join(parts)
        self.listed = {match[0] for label in _LABEL.finditer(self._all) if (match := _LISTED.match(self._all, label.end()))
                       and not _WORDS.match(match[0])}

    @_kept
    def _mentions(self, name):
        """(position, what stands behind it) of each mention."""
        found, at = [], self._all.find(name)
        while at >= 0:
            end = at + len(name)
            rest = self._all[end:end + 3]
            if rest[:1] in " \u3000\xa0" and rest and at and re.match(rf"[ \u3000\xa0]+[{_HAN}]", self._all[end:end + 8]) and re.match(
                    rf"[{_HAN}]", self._all[at - 1]):
                rest = _OPEN  # a gap within a sentence, not between two columns
            found.append((at, rest))
            at = self._all.find(name, end)
        return found

    @staticmethod
    def _ends(rest):
        return not re.match(rf"[{_HAN}{_UNREAD}]", rest) or bool(_AFTER.match(rest))

    @staticmethod
    def _linked(name, rest):
        return rest[0] in _LINKS and name[-1] not in _LINKS and not _VERB.fullmatch(name[-1] + rest[0])

    @_kept
    def whole(self, name):
        """Whether some mention shows that the name ends where it does."""
        rests = {rest for _, rest in self._mentions(name)}
        if any(map(self._ends, rests)):
            return True
        links = {rest[0] for rest in rests if self._linked(name, rest)}
        # A name of full length cannot go on. Of a shorter one, the missing character would always be the same.
        return bool(links) if len(name) == _longest(name) else len(name) < _longest(name) and len(links) > 1

    @_kept
    def longer(self, name):
        """The complete names that begin with this one."""
        return {full for full in {name + rest[:n] for _, rest in self._mentions(name) for n in range(1, _longest(name) - len(name) + 1)
                                  if re.fullmatch(rf"[{_HAN}]{{{n}}}", rest[:n])} if self.whole(full)}

    def _shorter(self, name):
        return any(name[:n] in self.listed | self._used and self.whole(name[:n]) for n in range(2, len(name)))

    @_kept
    def _here(self, name, key):
        """Whether this original itself can only mean this person, where the case knows one with a longer or shorter name."""
        start, end = self._part[key]
        return any(start <= at < end and not any(rest.startswith(other[len(name):]) for other in self.longer(name))
                   and (not self._shorter(name) or self._ends(rest) or self._linked(name, rest)) for at, rest in self._mentions(name))

    @_kept
    def unproven(self, name, sources):
        """Whether the originals behind a page leave open who this is. `sources` is a tuple of their ids."""
        return not self.whole(name) or bool(self.longer(name) or self._shorter(name)) and not any(
            self._here(name, key) for key in sources)

    def risk(self, text, sources, titles=()):
        """The first name in `text` that its sources do not prove, or None. `titles` are the names the Wiki uses."""
        titles = set(titles)
        if titles - self._used:
            self._used |= titles
            self._memo.clear()
        text = _GAP.sub(r"\1", text)
        for name in sorted(titles, key=len, reverse=True):
            if name in text and next(self._apart(name, text, titles), None) is not None and self.unproven(name, sources):
                return name
        for full in self.listed | titles:
            for size in range(2, len(full)):
                # The beginning of a proven name, used in the text as if it were one. Words of the original itself may stay.
                name = full[:size]
                if name in text and not self.whole(name) and not _WORDS.match(name) and any(
                        not any(self._part[key][0] <= at < self._part[key][1] and rest[:2] == behind
                                for at, rest in self._mentions(name) for key in sources) for behind in self._apart(name, text, titles)):
                    return name
        return None

    def _apart(self, name, text, titles):
        """What stands behind each mention in `text` that is not part of a longer name."""
        covers = self.longer(name) | {other for other in titles if len(other) > len(name) and name in other and self.whole(other)}
        for match in re.finditer(re.escape(name), text):
            if not any(match.start() >= at and text.startswith(other, match.start() - at)
                       for other in covers for at in range(len(other)) if other.startswith(name, at)):
                yield text[match.end():match.end() + 2]


_LISTED = re.compile(rf"(?:{_NAME.pattern})(?![{_HAN}])")
