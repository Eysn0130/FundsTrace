"""Headings written in pinyin, whole (duifangzhanghao) or by initials (DFZH), read as the Chinese heading they spell.

A whole spelling says what it means. Initials fit several words: DFZH is 对方账号, 贷方账号 or 对方支行, DFHM 对方户名 or
对方行名, BZ 币种 or 备注, SFBZ 收付标志 or 是否标志. So they are read only in a row that is written in them, or beside
another heading of the other party, never beside one of 借方 (JF) where DF is 贷方, and where the cells bear them out.
Headings that say one thing together are read together or not at all: money in and money out, the day and its clock.
Whatever stays unclear keeps its heading and is left open or asked about as before."""
import re

# Chinese heading: its pinyin. 账户 and 卡号 are spelled out as well, since each word reads as its own kind of number.
_SPELLED = {
    "交易时间": "jiao yi shi jian", "交易日期": "jiao yi ri qi", "记账日期": "ji zhang ri qi", "入账日期": "ru zhang ri qi",
    "本方账号": "ben fang zhang hao", "本方账户": "ben fang zhang hu", "本方卡号": "ben fang ka hao", "本方户名": "ben fang hu ming",
    "账号": "zhang hao", "卡号": "ka hao", "户名": "hu ming",
    "对方账号": "dui fang zhang hao", "对方账户": "dui fang zhang hu", "对方卡号": "dui fang ka hao", "对方户名": "dui fang hu ming",
    "对方名称": "dui fang ming cheng", "对方姓名": "dui fang xing ming", "对方开户行": "dui fang kai hu hang",
    "收付标志": "shou fu biao zhi", "借贷标志": "jie dai biao zhi", "收支标志": "shou zhi biao zhi", "借贷方向": "jie dai fang xiang",
    "交易金额": "jiao yi jin e", "发生额": "fa sheng e", "收入金额": "shou ru jin e", "支出金额": "zhi chu jin e",
    "借方金额": "jie fang jin e", "贷方金额": "dai fang jin e", "借方发生额": "jie fang fa sheng e", "贷方发生额": "dai fang fa sheng e",
    "余额": "yu e", "账户余额": "zhang hu yu e", "交易后余额": "jiao yi hou yu e",
    "币种": "bi zhong", "交易币种": "jiao yi bi zhong", "流水号": "liu shui hao", "交易流水号": "jiao yi liu shui hao",
    "摘要": "zhai yao", "交易摘要": "jiao yi zhai yao", "备注": "bei zhu", "附言": "fu yan"}
# yue is 月 as well, and fuyan, yue and the like are too short to be anything but a guess alone.
_WHOLE = {spelling.replace(" ", ""): name for name, spelling in _SPELLED.items() if name not in ("余额", "附言")}
_INITIALS = {}
for _name, _spelling in _SPELLED.items():
    _INITIALS.setdefault("".join(part[0] for part in _spelling.split()), _name)
# 附言 and 费用 (FY), 摘要 and 职业 (ZY), 备注 and 标志 (BZ): a note is never read from initials.
# JZRQ is 截止日期 as well as 记账日期, RZRQ 入职日期 as well as 入账日期: they are no day of a payment.
for _code in ("fy", "zy", "jyzy", "jzrq", "rzrq"):
    _INITIALS.pop(_code, None)
_PAIR = {"jfje": "借方金额", "dfje": "贷方金额", "jffse": "借方发生额", "dffse": "贷方发生额"}
_PARTY = {"dfzh", "dfkh", "dfhm", "dfmc", "dfxm", "dfkhh"}
_TIMES, _MONEY = {"jysj", "jyrq"}, {"jyje", "fse", "srje", "zcje", "ye", "zhye", "jyhye", *_PAIR}
TIME_NAMES = frozenset(_TIMES | {spelling for spelling, name in _WHOLE.items() if name.endswith(("时间", "日期"))})
_FLAGS = {"sfbz", "szbz"}
_CARDS = {"dfkh", "bfkh", "kh"}  # 卡号, and 开户, 客户 or 开户号 as well: only a whole card number tells.
_IN, _OUT = re.compile(r"(?:收入|转入|存入|进账|贷方)(?:金额|发生额)"), re.compile(r"(?:支出|转出|支取|出账|借方)(?:金额|发生额)")
_MORE_MONEY = re.compile(r"[a-z]+(?:je|fse|jine|fashenge)")
_CLOCK = re.compile(r"\d{1,2}[:：时]\d{1,2}\D?.*")
_BARE_CLOCK, _CLOCK_NAME = re.compile(r"\d{5,6}"), re.compile(r"[a-z]*(?:sj|shijian)")
_OTHER_PARTY = re.compile(r"对方|对手|交易对[手方]")
_LENDING = re.compile(r"借方|贷方")
_WAYS = frozenset(("收", "付", "支", "借", "贷", "进", "出", "收入", "支出", "转入", "转出", "入账", "出账", "借方", "贷方", "收款", "付款", "d", "c", "j"))
_OWN = re.compile(r"(?:本方|交易|客户)?(?:账号|卡号|账户)|bf[zk]h|[zk]h|(?:benfang)?(?:zhanghao|zhanghu|kahao)")
_BANK = re.compile(r"银行|信用社|信用联社|[支分]行|营业部|支付宝|财付通|清算中心")
_ACCOUNT = re.compile(r"(?=(?:\D*\d){4})[\d*]{8,34}")


def spellings(names):
    """Every spelling read as one of these Chinese headings, whole or by initials."""
    return frozenset(spelling for known in (_WHOLE, _INITIALS) for spelling, name in known.items() if name in names)


LEAST = 4  # Headings by initials that make a row one written in them.


def translate(names, cells, time, money, currency, empty, card):
    """{index: Chinese heading} for the headings of a row. ``names``: each in small letters without separators.

    ``cells(index)``: the filled cells below a heading, or None where only the headings are known; then a code that
    its cells must bear out is left. ``time``, ``money``, ``currency``: whether a cell is one; ``empty``: whether it says
    that nothing is recorded; ``card``: whether the digits are a whole card number."""
    meant = {index: _WHOLE[name] for index, name in enumerate(names) if name in _WHOLE}
    codes = {index: name for index, name in enumerate(names) if name in _INITIALS or name in _PAIR}
    written = set(codes.values())
    coded = len(written) >= LEAST and bool(written & _TIMES) and bool(written & _MONEY)
    lending = any(_LENDING.search(name) or re.match(r"jf|jiefang|daifang", name) for name in names)
    party = (any(_OTHER_PARTY.search(name) or name.startswith("duifang") for name in names) or len(written & _PARTY) > 1)
    for index, code in codes.items():
        if names.count(code) > 1:
            continue
        if code in _PAIR:
            if coded and _PAIR.keys() & written >= {code, ("d" if code[0] == "j" else "j") + code[1:]}:
                meant[index] = _PAIR[code]
            continue
        if code.startswith("df"):
            if lending or not (coded or party):
                continue
        elif not coded:
            continue
        below = cells(index)
        filled = None if below is None else [cell for cell in below if not empty(cell)]
        if code in {"bz", "jybz", *_FLAGS} | _PARTY | _CARDS and not filled:
            continue
        if filled and not _bears_out(code, filled, time, money, currency, card) and not (
                code == "jysj" and any(name in ("jyrq", "交易日期", "jiaoyiriqi") for name in names) and _clocks(code, filled)):
            continue
        if code in ("dfzh", "dfkh") and filled:  # 贷方账号 and 代付账号 write the holder's own on some rows.
            own = {_bare(cell) for place, name in enumerate(names) if _OWN.fullmatch(name) for cell in cells(place)}
            if not own.isdisjoint(map(_bare, filled)):
                continue
        meant[index] = _INITIALS[code]
    return _together(names, meant, cells, empty, time)


def _together(names, meant, cells, empty, time):
    """What was read, without the half of a pair whose other half is not read: its rows would fall out alone."""
    full = [meant.get(index, name) for index, name in enumerate(names)]
    sides = {index for index, name in meant.items() if _IN.fullmatch(name) or _OUT.fullmatch(name)}
    if sides and (not any(map(_IN.fullmatch, full)) or not any(map(_OUT.fullmatch, full)) or any(map(_MORE_MONEY.fullmatch, full))):
        for index in sides:
            del meant[index]
    days = [index for index, name in meant.items() if name.endswith("日期")]
    unread = {index: [cell for cell in cells(index) or () if not empty(cell)]
              for index, name in enumerate(full) if days and index not in meant and name.isascii()}
    if any(_clocks(full[index], filled) or full[index] in ("jysj", "jiaoyishijian") and not all(map(time, filled))
           for index, filled in unread.items()):
        for index in days:
            del meant[index]
    return meant


def _clocks(name, cells):
    texts = ["".join(str(cell).split()) for cell in cells]
    return bool(texts) and all(_CLOCK.fullmatch(text) or _CLOCK_NAME.fullmatch(name) and _BARE_CLOCK.fullmatch(text) for text in texts)


def _bare(cell):
    return "".join(str(cell).replace("-", "").split())


def _bears_out(code, cells, time, money, currency, card):
    texts = ["".join(str(cell).split()) for cell in cells]
    if code in _TIMES:
        return all(map(time, cells))
    if code in _MONEY:
        return all(map(money, cells))
    if code in _FLAGS:
        return all(text.casefold() in _WAYS for text in texts)
    if code in ("bz", "jybz"):
        return all(map(currency, cells))
    if code in _CARDS:
        return all(16 <= len(text) <= 19 and text.isdecimal() and card(text) for text in texts)
    if code in ("dfzh", "bfzh", "zh"):  # ZH is 支行 as well, and a bank's own number has twelve digits.
        numbers = [text.replace("-", "") for text in texts]
        return all(map(_ACCOUNT.fullmatch, numbers)) and any(len(number) != 12 for number in numbers)
    if code == "dfkhh":
        return not any(re.fullmatch(r"[\d*]+", text) for text in texts)
    if code in ("dfhm", "dfmc", "dfxm", "bfhm", "hm"):  # A bank's name is no holder's, and digits are no name.
        return not any(re.fullmatch(r"[\d*-]+", text) for text in texts) and sum(bool(_BANK.search(text)) for text in texts) * 2 < len(texts)
    return True
