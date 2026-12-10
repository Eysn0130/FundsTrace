"""Whether a unit cue the former reading found in a record row is a pure narrative (R1).

Advisor's ruling of 2026-12-10 on 7195f64: unit-statement-reading-v1 only
narrows. In a valid transaction row, a cell the former reading took for a unit
statement (a remark such as 账户余额不足以扣款) is released when, read as
written, it holds no number, numeral, unit or scale character, currency, scale
or ratio word, or scope word, once two kinds of strings are set aside:
addresses (IPv4, IPv6, MAC, UUID) and long codes of letters and digits with
no operator and no decimal point (ref=202612100000123456@bank: a plain key's value). Every other cell, row and place reads exactly as the former reading;
this module adds no check.

Pure functions over text; no state, no configuration.
"""
import re
import unicodedata
from functools import lru_cache

from . import table_import as source

_CJK = "一-鿿"
_ISO = "|".join(sorted((code.casefold() for code in source._ISO_CURRENCIES), key=len, reverse=True))
# Currency names: the reader's, and the common ones it does not read (a name, never a release).
_MORE_CURRENCIES = ("卢比", "里拉", "迪拉姆", "克朗", "林吉特", "雷亚尔", "第纳尔", "兹罗提", "谢克尔", "比索", "兰特", "卢布",
                    "法郎", "马克", "韩元", "台币", "澳门元", "新台币", "泰铢", "越南盾", "美刀", "日圆", "円", "比特币", "泰达币")
_CURRENCY_NAMES = "|".join(sorted({re.escape(n.casefold()) for n in source._CURRENCY if not n.isascii()}
                                  | set(_MORE_CURRENCIES), key=len, reverse=True))
_CRYPTO = r"usdt|usdc|btc|eth"


def normalize(text):
    """The cell read as written: NFKC, format characters (Cf) removed, casefolded, spaces single."""
    value = unicodedata.normalize("NFKC", text if isinstance(text, str) else "")
    value = "".join(ch for ch in value if unicodedata.category(ch) != "Cf").casefold()
    return re.sub(r"\s+", " ", value).strip()


# Set aside: addresses, and a run of eight characters or more made of letters, digits and - _ @ . #,
# holding a digit, with no operator and no decimal point.
_ADDRESSES = re.compile(
    r"(?<![0-9a-z])(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}"
    r"|(?:[0-9]{1,3}\.){3}[0-9]{1,3}"
    # IPv6: three colons or more, or a :: (10:00:00 is a clock time, not an address).
    r"|(?=[0-9a-f:]*(?:::|:[0-9a-f]*:[0-9a-f]*:))(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4})(?![0-9a-z])")
_OPERATORS = "×*÷/^x%:=≈~"
_CODE = re.compile(rf"[^\s{_CJK},，;；。、()（）\[\]【】]{{8,}}")


_CODE_WORDS = re.compile(rf"amount|amt|balance|figure|value|sum|unit|scale|multipl|factor|ratio|percent|"
                        rf"thousand|million|billion|trillion|hundred|lakh|crore|yuan|fen|jiao|wan|cent|"
                        rf"(?<![a-z])(?:k|m|mn|bn|mm|mio|mil|bil|thou|tsd|in|{_ISO})(?![a-z])")
_KEY = re.compile(r"(?P<key>[a-z_]{1,16})=(?P<value>.+)")
_MEASURE_KEYS = ("amount", "amt", "unit", "uom", "factor", "ratio", "scale", "multipl", "rate", "fee", "balance", "sum")


def _code(token):
    # A plain parameter (ref=…, id=…): its value is the code, its key names no measure.
    keyed = _KEY.fullmatch(token)
    if keyed and not any(part in keyed["key"] for part in _MEASURE_KEYS):
        token = keyed["value"]
    if len(token) < 8 or any(op in token for op in _OPERATORS) or re.search(r"[0-9]\.[0-9]", token):
        return False
    # A run naming an amount, a scale or a currency is no code (AmountsIn1000s, in-thousands-2026).
    if _CODE_WORDS.search(token):
        return False
    return bool(re.search(r"[0-9]", token) and re.fullmatch(r"[0-9a-z\-_@.#]+", token))


# A chain of plain parameters joined by @, & or ; (ref=…@sid=…): each key letters only and naming
# no measure, each value digits (six or more) or letters and digits, with no decimal point; the chain
# may follow a narrative after a slash (…为准/abcdefgh=123456789012@…).
_CHAIN = re.compile(r"(?:(?<=/)|(?<![0-9a-z]))(?P<chain>[a-z]+=[0-9a-z]+(?:[@&;][a-z]+=[0-9a-z]+)*)(?![0-9a-z.=])")
_CHAIN_MEASURE = ("amount", "amt", "unit", "uom", "scale", "factor", "rate", "ratio", "mult", "price", "fee",
                  "balance", "sum", "value", "cent", "yuan")


def _plain_chain(chain):
    for segment in re.split(r"[@&;]", chain):
        key, value = segment.split("=", 1)
        if key == "x" or any(part in key for part in _CHAIN_MEASURE) or _CODE_WORDS.fullmatch(key):
            return False
        if not re.search(r"[0-9]", value) or re.fullmatch(r"[0-9]+", value) and len(value) < 6:
            return False
    return True


def _strip_chains(value):
    def chain(match):
        return " " if _plain_chain(match["chain"]) else match.group()
    value = _CHAIN.sub(chain, value)
    # The slash that joined a stripped chain to the narrative goes with it.
    return re.sub(r"/(?=\s|$)", " ", value)


def set_aside(text):
    """The cell without addresses, plain parameter chains and operator-free letter-and-digit codes."""
    value = _strip_chains(_ADDRESSES.sub(" ", normalize(text)))
    return _CODE.sub(lambda m: " " if _code(m.group()) else m.group(), value)


# Words of this closed list hold a unit or scale character and name none.
NON_UNIT_WORDS = ("元旦", "元宵", "元月", "元素", "元件", "单元", "公元", "分期", "分行", "分公司", "分店", "分部",
                  "分钟", "分别", "分配", "分析", "分类", "部分", "充分", "百货", "分摊", "分支机构")
_NON_UNIT = re.compile("|".join(sorted(NON_UNIT_WORDS, key=len, reverse=True)))
# The default currency, unless something is counted in it (以人民币, 按 RMB, 单位: CNY).
_DEFAULT = re.compile(r"人民币|人民幣|(?<![a-z])(?:rmb|cny)(?![a-z])")
_COUNTED_IN = re.compile(rf"(?:(?:以|按|用|依|照|为|為|是)[^0-9a-z{_CJK}]*|[:=(\[（][^0-9a-z{_CJK}]*)$")
# Letters counted in (以USDT, 按 U S D, 单位：W, 以atm计): a currency or unit, whatever the letters are.
_LETTERS_COUNTED = re.compile(rf"(?:以|按|用|依|照|单位|计价|计量|币种|折合)[^0-9a-z{_CJK}]*[a-z]")

_NUMBER = re.compile(r"[0-9零〇一二两三四五六七八九十壹贰貳叁參肆伍陆陸柒捌玖拾]")
_UNIT = re.compile(r"[元圆圓块角分厘十拾百佰千仟万萬亿億兆]")
_CURRENCY = re.compile(rf"{_CURRENCY_NAMES}|折算币|本位币|原币|外币|本币|美分|欧分|[币幣圓圆円镑磅铢布盾郎索$€£¥₩₹]|"
                       rf"(?<![a-z])(?:{_ISO}|{_CRYPTO}|yuan)(?![a-z])")
_SCALE_WORDS = re.compile(
    r"thousand|million|billion|trillion|lakh|crore|tenfold|percent|"
    r"(?<![a-z])(?:k|mn|bn|mm|mio|mil|bil|thou|tsd|half|double|twice|times|per|cents?)(?![a-z])|"
    r"(?<![a-z])(?:w|m)(?![a-z])|面额|"
    r"减半|折半|翻倍|翻番|倍|成|分之|百分|千分|乘|除|扩大|缩小|放大|小数点|移位|省略|保留至")
# Scope words: 其他 and 其余 only before 行, 笔, 各, 均, 同, 亦, 也, 相同, 类推, 适用; 同 only as 下同, 同上,
# 同下, 后同; 起 only as 自…起 or 本笔起 (转账给其他账户, 同城, 合同 name nothing).
_SCOPE = re.compile(r"本表|全表|整表|表内|本页|以下|以上|各行|各笔|每笔|每行|全部|所有|整个|全体|一切|"
                    r"(?:其他|其余)(?:行|笔|各|均|同|亦|也|相同|类推|适用)|均|统一|一律|"
                    r"(?:下|余|后|上表|全表|以下)同|同(?:上|下|前)|适用|类推|自.{0,12}起|[本此该这]笔起|开始|之后|以后|后续|"
                    r"整份|本账单|本对账单|本流水|本明细|每|各|(?<![a-z])(?:all|each|every|entire)(?![a-z])")


@lru_cache(maxsize=65536)
def release(text):
    """Whether a record row's cell the former cue found is a pure narrative (see the module)."""
    if not isinstance(text, str):
        return False
    value = set_aside(text)
    for match in _DEFAULT.finditer(value):
        if _COUNTED_IN.search(value[:match.start()]):
            return False
    if _LETTERS_COUNTED.search(re.sub(r"(?<=[a-z]) (?=[a-z])", "", value)):
        return False
    value = _NON_UNIT.sub(" ", _DEFAULT.sub(" ", value))
    return not (_NUMBER.search(value) or _UNIT.search(value) or _CURRENCY.search(value)
                or _SCALE_WORDS.search(value) or _SCOPE.search(value))
