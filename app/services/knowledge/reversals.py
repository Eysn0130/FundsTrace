"""Sentences of an original that take back or dispute what a page may state only by its first half.

"货款已付清" is true of a contract whose money came back afterwards, yet misleads alone. The page stays as written and
the original's own sentence is put beside it, so a sentence shown needlessly costs a line and nothing else. Conditions
("如…解除"), duties ("乙方应退还") and denials ("未退款") are left out all the same, or they would bury the one that counts.
"""
import csv
from functools import lru_cache
import re

from .evidence import _MARKUP, _coded

_VOID = ("作废|作罢|废止|失效|无效|未生效|终止|中止|停止履行|不再履行|未(?:实际)?履行|解除|撤销|撤回|取消|驳回|否决|未获批准|未予批准|未通过|"
         "替代|注销")
_MONEY = ("退回|退还|返还|退汇|退票|退了|退款(?!申请|通知|条件|账户|方式|期限|流程|义务|责任|状态|日期|金额|原因)|原路退|退给|转回|打回|"
          "冲正|冲回|冲销|冲抵|红冲|追回|划回|扣回|止付|冻结|失败|未成功|未划出|(?:未|没有?)(?:实际)?(?:入账|到账|支付)")
_DISPUTE = ("不认可|不予认可|不予承认|否认|不属实|不实|与事实不符|伪造|虚构|虚假|是假的|代签|非本人|误付|错付|实为|"
            "(?:未|没有)(?:实际)?收到(?!.{0,2}异议)|(?:提出|提过|持|有)[^，,。]{0,6}异议|存在争议")
_KINDS = {"void": re.compile(_VOID), "money": re.compile(_MONEY), "dispute": re.compile(_DISPUTE)}

_IF = re.compile("(?:如|若)(?![实数期约干])|倘|一旦|除非|凡|的[，,]|任何一方|届满时|情形|(?:解除|终止|无效|失效|退还|撤销)(?:后|时)[，,]|不可抗力|自动失效|涂改|不影响|另行|"
                 "无效合同|之日起|注销登记|日内|超过|一方|此前|流程|(?:到达|付清|届满)时")
# Of a condition that has come about.
_CAME = re.compile(r"已(?![收付支签])|后被|被退|退了|\d\s*日(?!内)")
_EMPTY = re.compile(r"[^:：|，,]{0,8}(?:标志|标识|状态|金额|是否[^:：|，,]{1,6}|日期)\s*[:：|]\s*(?:否|N|NO|false|无|正常|[-—/]*|0(?:\.0+)?\s*元?)\s*", re.I)
_PAST = re.compile(r"已|了|被|现|经(?!济)|\d\s*日|[次当]日|随后|后续|最终|嗣后|判决|裁定|裁决|确认")
_DUTY = re.compile("可(?![是疑])|(?<![约对反供])应(?![予甲乙对])|须|需(?!要核)|(?<!已)将(?![^，,]{0,8}款)|负责(?!人)|有权|不得|拟|计划|准备|条件|流程")
_NOT = re.compile("(?:未|没有?|无|不(?!能[入到]账)|拒绝|并非|是否)[^，,已被]{0,8}$|(?:未(?:能|曾)?被|没有?被|不会被)[^，,]{0,6}$|不(?:得|会|能(?![入到]账)|可|予)[^，,]{0,8}$")
# These come and go without the contract or its money: told only to a page that speaks of them.
_GOODS = re.compile("发票|设备|货物|商品|材料|资料|样品|文件|回执|订单|名称|分公司|版本|印章|报价单|会议|保证金|质保金|押金|定金|税款|"
                    "原(?:合同|协议)|旧(?:合同|协议|版)|意向书|复印件|保函|信用证|附件|草稿|初稿|退款申请|反诉|仲裁申请|请求|主张")
_AMOUNT_BACK = re.compile(r"(?:退[款回还]|冲正)金额\s*[:：]?\s*[￥¥]?\s*0*(?:[1-9]|0?\.0*[1-9])")
_SHORT_HEADING = re.compile(r"\s*(?:#+|第[一二三四五六七八九十百\d]+[条章节]|[一二三四五六七八九十]+、|\d+[.、])\s*[^，,。:：]{0,16}")
_NO_AMOUNT = re.compile("(?:未|没有|无)(?:(?:记载|载明|写明|注明)[^，,。]{0,4})?金额")
_SUM = re.compile(r"[￥¥]\s*\d[\d,.]*|\d[\d,.]*\s*[万亿]?(?:元|美元|USD|CNY)|[壹贰叁肆伍陆柒捌玖拾佰仟万亿]{2,}[元圆]")
_SAID_BY = re.compile("据[^，,]{1,12}称|声称|自称|据称|主张|认为|(?:甲方|乙方|对方|本人)称")

# A page about a definition or a place has nothing to take back.
_SUBJECT = re.compile("合同|协议|[付收汇欠款]|转账|到账|入账|结清|签|批|审核|生效|有效|成立|履行|盖章|同意|金额|价格")

_RECORD_NOTE = re.compile(r"(?:流水号?|凭证号?|发票(?:号码?)?|收据(?:编号|号)?|申请单(?:编号|号)?|订单号?|单据号?|回单号?|票号|账号|卡号|电话|证明编号)\s*[:：]?\s*<([^>]+)>")
_SEE = re.compile("(?:参见|详见|见|参照)[^，,]{0,6}<[^>]+>")
_BOTH = re.compile("均|两[份笔]|各[份笔]|上述合同|以上合同|全部合同")
_BLANK = re.compile(r"\s*(?:否|N|NO|false|无|未|正常|[-—/]*|0(?:\.0+)?(?:元)?)\s*", re.I)


def _cells(line):
    row = line.strip()
    return [cell.strip() for cell in (row.strip("|").split("|") if "|" in row else next(csv.reader([row]), []))]


def _rows(line, heading):
    """A table row as a sentence, every cell read with the name of its column."""
    cells = _cells(line)
    if len(cells) != len(heading):
        return "，".join(cells)
    told = []
    for name, cell in zip(heading, cells):
        word = _KINDS["void"].search(name) or _KINDS["money"].search(name) or re.search("退款|退回|冲正", name)
        if word and _BLANK.fullmatch(cell):
            continue
        if word and not re.search("人|原因|条件|账户|说明|期限|方式|编号|电话|状态|结果", name):
            told.append(("款项已" if "金额" in name else "已") + word[0])
        elif re.search("状态|结果", name):
            told.append(re.sub("状态|结果", "", name) + cell)
        else:
            told.append(cell)
    return "，".join(filter(None, told))


@lru_cache(maxsize=128)
def _by_record(text):
    """Every sentence with each record it is about: those it names, those named before it, or the only one there is."""
    lines, heading = [], []
    rows = text.splitlines()
    for line, following in zip(rows, [*rows[1:], ""]):
        # A sheet kept as CSV: a heading without figures over rows of the same width.
        sheet = line.count(",") if "|" not in line and "，" not in line else 0
        if sheet and not heading:
            sheet = sheet == following.count(",") and not re.search(r"\d|。", line)
        if line.count("|") > 1 or line.strip().startswith("|") or sheet and (not heading or len(_cells(line)) == len(heading)):
            if re.fullmatch(r"[\s|:-]+", line):
                continue
            if not heading:
                heading = _cells(line)
                continue
            lines.append((line.strip(), _rows(line, heading)))
        else:
            heading = []
            lines += [(part.strip(), part) for part in re.split("[。！!？?；;]", line)
                      if part.strip() and (not _SHORT_HEADING.fullmatch(line) or re.search("已|被", line))]
    found, numbers = [], []
    for shown, sentence in lines:
        parts, together = [], []
        for clause in re.split(r"[，,](?!\d{3})", sentence):
            coded = _coded(clause)
            notes = _RECORD_NOTE.findall(coded) + [n for see in _SEE.findall(coded) for n in re.findall("<([^>]+)>", see)]
            named = [n for n in dict.fromkeys(re.findall("<([^>]+)>", coded)) if n not in notes]
            together += [n for n in named if n not in together]
            plain = re.sub("<[^>]+>", "", coded).strip()
            if named and _BOTH.search(plain):
                named = list(together)
            if parts and (not named or not parts[-1][0]):
                # A clause that names no record goes on about the one before it.
                parts[-1] = [parts[-1][0] or named, parts[-1][1] + notes, parts[-1][2] + "，" + plain]
            else:
                parts.append([named, notes, plain])
        found += [(*part, shown) for part in parts]
        numbers += [n for n in together if n not in numbers]
    result, current, seen = [], numbers if len(numbers) == 1 else [], []
    for at, (named, notes, plain, sentence) in enumerate(found):
        if named:
            current = named
            seen += [n for n in named if n not in seen]
        owners = current
        if not named and _BOTH.search(plain):
            # "以下合同均已作废：" stands before the records it is about.
            owners = numbers if not seen or "以下" in plain else seen
        elif not current and notes:
            current = owners = notes
        result.append((tuple(dict.fromkeys([*owners, *notes])) or ("",), plain, sentence))
    return tuple(result)


def _clauses(plain):
    return [part.strip() for part in re.split("[，,：:]", plain) if part.strip()]


def _taken_back(plain):
    """{kind: the thing it is about, or ""} for what a sentence takes back or disputes."""
    if _EMPTY.fullmatch(plain) or _IF.search(plain) and not _CAME.search(plain):
        return {}
    kinds = {"money": ""} if _AMOUNT_BACK.search(plain) else {}
    for clause in _clauses(plain):
        goods = None if re.search("(?<!税)款(?!申请)|资金|元|(?<![原旧])(?:合同|协议)", clause) else _GOODS.search(clause)
        past = _PAST.search(clause)
        for kind, words in _KINDS.items():
            if kinds.get(kind) == "":
                continue
            for found in words.finditer(clause):
                before = clause[max(0, found.start() - 40):found.start()]
                if "未" not in found[0] and "没" not in found[0] and _NOT.search(before) and "因" not in before:
                    continue
                if _DUTY.search(before) and not past:
                    continue
                kinds[kind] = goods[0] if goods else ""
                break
    return kinds


@lru_cache(maxsize=128)
def _told_by(original):
    """The sentences that may matter: what each takes back, those that say it happened first."""
    kept = [(owners, plain, shown, kinds) for owners, plain, shown in _by_record(original)
            if (kinds := _taken_back(plain)) or _SAID_BY.search(plain) or _SUM.search(plain)]
    return sorted(kept, key=lambda row: not _PAST.search(row[1]))


def _sums(plain):
    return {re.sub(r"[\s￥¥,]|元|圆|CNY|\.0+(?=\D|$)", "", found) for found in _SUM.findall(plain)}


def left_out(text, original):
    """The original's sentences that take back or dispute something of a record in `text` and that `text` does not tell."""
    if not text.strip():
        return []
    told, left = {}, []
    for owners, plain, _ in _by_record(_MARKUP.sub("", text) if "|" not in text else text):
        for owner in owners:
            told.setdefault(owner, []).append(plain)
    for owners, plain, shown, kinds in _told_by(original):
        for owner in owners:
            # A page without any number is about all that it cites.
            said = (told.get(owner) or told.get("") or []) if owner else [p for part in told.values() for p in part]
            if said and shown not in text and _untold(plain, kinds, said):
                left.append(shown)
                break
    return list(dict.fromkeys(left))


def _untold(plain, kinds, said):
    whole = "\n".join(said)
    if _NO_AMOUNT.search(whole) and (sums := _sums(plain)) and not sums & _sums(whole):
        return True
    if not _SUBJECT.search(whole):
        return False
    if _SAID_BY.search(plain) and not _SAID_BY.search(whole) and "称" not in whole:
        bare = [re.sub("合同|协议", "", re.sub(r"^.*?(?:称|主张|认为)", "", part)).strip() for part in _clauses(plain)]
        if any(len(part) > 2 and part in re.sub("合同|协议", "", whole) for part in bare):
            return True
    page = [_taken_back(p) for p in said]
    return any((not goods or goods in whole) and not any(kind in p and (goods or not p[kind]) for p in page)
               for kind, goods in kinds.items())
