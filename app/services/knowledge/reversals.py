"""What an original says took a signing, an approval or a payment back, for a page that states only the first half.

A page is checked only where it states that something was signed, approved or paid. A clause of a contract about
what may happen, a heading, a denial and an empty column of a table take nothing back.
"""
from functools import lru_cache
import re

from .evidence import _MARKUP, _coded

_VOID = "作废|作罢|废止|失效|无效|终止|中止|停止履行|解除|注销|撤销|撤回|取消|驳回|否决|未获批准|未通过"
_MONEY = ("退回|退还|返还|退汇|退票|退款(?!申请|通知|条件|账户|方式|期限|流程|义务|责任)|原路退|退给|转回|打回|冲正|冲回|冲销|冲抵|红冲|"
          "追回|划回|扣回|止付|冻结")
_VOID, _MONEY = re.compile(_VOID), re.compile(_MONEY)
_FAILED = re.compile("(?:^|[，,])(?:该?笔?|但|后)(?:付款|支付|转账|汇款|交易)(?:未成功|失败)")

# Conditions hold for the sentence, the others for the clause before the word.
_IF = re.compile("(?:如|若)(?![实数期约干])|倘|一旦|除非|凡")
_CASE = re.compile("的[，,]|不可抗力|逾期|超过|待|届满时|情形|自动")
_TASK = re.compile("可(?!疑)|(?<![约对])应(?!予)|须|需|(?<!已)将(?![^，,]{0,6}款)|负责|有权|不得|拟|计划|准备|保证(?!金)")
_ASKED = re.compile("申请|要求|请求")
_NOT = re.compile("(?:未(?:能|曾)?被|没有?被|不会被)[^，,]{0,6}$|"
                  "(?:未(?!经|果|到账|入账)|没有?|无(?!误)|并非|不予|不得|不会|不能(?!入账|到账)|不可|不(?=$))[^已被]{0,8}$|是否[^，,]{0,6}$")
_DONE = re.compile("已|被|经(?!济)|予以|予$|通知|判决|裁定|确认|约定(?!条款)|双方(?!签)|日(?=[^，,]*$)|(?:^|[款项同议金票但且其])[后来]|因|如[实数期约]|将[^，,]{0,6}款")
_ALONE = re.compile(r"(?:[^，,]{0,6}[:：])?(?:该?(?:笔|合同|协议|货款|款项?|付款|资金|条款|全部|全额|原路)的?){0,3}(?:WORD)(?:成功|处理|履行)?")
_GOODS = re.compile("发票|设备|货物|商品|材料|资料|样品|文件|回执|订单")
_OTHER = re.compile("原(?:合同|协议)|旧(?:合同|协议|版)|意向书|复印件|保函|信用证|附件|草稿|初稿")
_HELD = re.compile("保证金|质保金|押金|定金")
_SHORT_HEADING = re.compile(r"\s*(?:#+|第[一二三四五六七八九十百\d]+[条章节]|[一二三四五六七八九十]+、|\d+[.、])\s*[^，,。:：]{0,16}")

_DISPUTE = re.compile("不认可|不予认可|否认(?=.{0,6}(?:收|付|签|账|款|批|该))|不属实|不实|与事实不符|(?:系|属|为)(?:伪造|虚构)|误付|错付|"
                      "实际(?:并)?未|(?:并未|未)实际(?:收|支|付|到)|未收到(?:货|该|款|任何款)|"
                      "(?:提出|提过|持)[^，,。]{0,6}异议|对方有异议|(?:付款|货款|款项|合同|签字|签署)有异议|存在(?:争议|异议)")
_NO_AMOUNT = re.compile("(?:未|没有|无)(?:(?:记载|载明|写明|注明)[^，,。]{0,4})?金额")
_SUM = re.compile(r"[￥¥]\s*\d[\d,.]*|\d[\d,.]*\s*[万亿]?(?:元|美元|USD|CNY)|[壹贰叁肆伍陆柒捌玖拾佰仟万亿]{2,}[元圆]")
_SAID_BY = re.compile("据[^，,]{1,12}称|声称|自称|据称|主张|认为|(?:甲方|乙方|对方|本人)称")

# What the page itself states as done.
_OPEN = re.compile("未|尚|待|拟|应|须|需|将|可|计划|约定|申请|是否|如|若|否认|没有")
_PAID = re.compile(r"已.{0,8}[付收汇转划]|付清|付讫|收讫|结清|到账|入账|(?:支付|付款|收款|汇出|转账|收到)(?:了|完毕|完成|成功|人民币|金额|\s*[￥¥\d])")
_AGREED = re.compile("(?:已|经|完成).{0,8}(?:签|批准|审批|审核|同意|生效|盖章)|签署|签订|签字|生效|(?:审批|审核|批准)(?:通过|同意)|获批")

_RECORD_NOTE = re.compile(r"(?:流水号?|凭证号?|发票(?:号码?)?|订单号?|单据号?|回单号?|票号|账号|卡号|电话|证明编号)\s*[:：]?\s*<([^>]+)>")
_BOTH = re.compile("均|两[份笔]|各[份笔]|上述合同|以上合同|全部合同")
_YES, _FLAG = re.compile(r"是|Y|YES|√|1|true", re.I), re.compile("是否|标志|标识")


def _rows(line, heading):
    """A table row as a sentence, every flag read with the name of its column."""
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    if len(cells) != len(heading):
        return "，".join(cells)
    told = []
    for name, cell in zip(heading, cells):
        word = _VOID.search(name) or _MONEY.search(name)
        if word and ("金额" in name or _FLAG.search(name) or _YES.fullmatch(cell)):
            amount = "金额" in name and re.search("[1-9]", cell)
            told.append("款项已" + word[0] if amount else "已" + word[0] if _YES.fullmatch(cell) and "金额" not in name else "")
        else:
            told.append(cell)
    return "，".join(filter(None, told))


@lru_cache(maxsize=128)
def _by_record(text):
    """Every sentence with each record it is about: those it names, those named before it, or the only one there is."""
    lines, heading = [], []
    for line in text.splitlines():
        if line.count("|") > 1 or line.strip().startswith("|"):
            if re.fullmatch(r"[\s|:-]+", line):
                continue
            if not heading:
                heading = [cell.strip() for cell in line.strip().strip("|").split("|")]
                continue
            line = _rows(line, heading)
        else:
            heading = []
        lines.append(line)
    sentences = [part for line in lines if not _SHORT_HEADING.fullmatch(line) or re.search("已|被", line)
                 for part in re.split("[。！!？?；;]", line) if part.strip()]
    found, numbers = [], []
    for sentence in sentences:
        parts, together = [], []
        for clause in re.split(r"[，,](?!\d{3})", sentence):
            coded = _coded(clause)
            notes = _RECORD_NOTE.findall(coded)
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
        found += [(*part, sentence.strip()) for part in parts]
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


def _happened(words, plain, *, money=False):
    if _IF.search(plain):
        return False
    case = _CASE.search(plain)
    for clause in _clauses(plain):
        for found in words.finditer(clause):
            before, after = clause[:found.start()], clause[found.end():]
            if _NOT.search(before) or _TASK.search(before) or _ASKED.search(before) and "被" not in before and "未" not in found[0]:
                continue
            if _OTHER.search(clause) or money and (_HELD.search(clause) or _GOODS.search(clause) and not re.search("款|元|资金", clause)):
                continue
            if case and not re.search("已|了", clause):
                continue
            if (_DONE.search(before) or plain.startswith("因") or after.startswith("了") or "未" in found[0]
                    or _ALONE.fullmatch(clause[:found.start()] + "WORD" + after)):
                return True
    return False


def _disputed(plain):
    return not _IF.search(plain) and not re.search("的[，,]", plain) and any(
        (found := _DISPUTE.search(clause)) and not re.search("(?:未|没有|无|不)(?:曾)?[^，,]{0,2}$", clause[:found.start()])
        for clause in _clauses(plain))


def _states(done, plain):
    return any(done.search(clause) and not _OPEN.search(clause) for clause in _clauses(plain))


def _sums(plain):
    return {re.sub(r"[\s￥¥,]|元|圆|CNY|\.0+(?=\D|$)", "", found) for found in _SUM.findall(plain)}


def left_out(text, originals):
    """The originals' sentences that take back what `text` states of a record and that `text` does not tell."""
    if not text.strip():
        return []
    told, left = {}, []
    for owners, plain, _ in _by_record(_MARKUP.sub("", text) if "|" not in text else text):
        for owner in owners:
            told.setdefault(owner, []).append(plain)
    for original in originals:
        for owners, plain, sentence in _by_record(original):
            for owner in owners:
                # A page without any number is about all that it cites.
                said = (told.get(owner) or told.get("") or []) if owner else [p for part in told.values() for p in part]
                if said and _untold(plain, said):
                    left.append(sentence)
                    break
    return list(dict.fromkeys(left))


def _untold(plain, said):
    paid = any(_states(_PAID, p) for p in said)
    agreed = any(_states(_AGREED, p) for p in said)
    if any(_NO_AMOUNT.search(p) for p in said) and (sums := _sums(plain)) and not sums & {s for p in said for s in _sums(p)}:
        return True
    if not paid and not agreed:
        return False
    whole = "\n".join(said)
    if _SAID_BY.search(plain) and not _SAID_BY.search(whole) and "称" not in whole:
        bare = [re.sub("合同|协议", "", re.sub(r"^.*?(?:称|主张|认为)", "", part)).strip() for part in _clauses(plain)]
        if any(len(part) > 2 and part in re.sub("合同|协议", "", whole) for part in bare):
            return True
    if paid and (_happened(_MONEY, plain, money=True) or _FAILED.search(plain) and not _IF.search(plain)):
        return not any(_happened(_MONEY, p, money=True) or _FAILED.search(p) for p in said)
    if _happened(_VOID, plain):
        # A voided invoice is told of the invoice only.
        goods = _GOODS.search(plain)
        return not any(_happened(_VOID, p) and (goods or not _GOODS.search(p)) and not _OTHER.search(p) or "不再履行" in p for p in said)
    return _disputed(plain) and not any(_disputed(p) or re.search("争议|否认", p) for p in said)
