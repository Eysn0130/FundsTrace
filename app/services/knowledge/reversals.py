"""Sentences of an original that take back or dispute what a page states only by its first half.

"货款已付清" is true of a contract whose money came back afterwards, yet misleads alone. The page stays as written and
the original's own sentence is put beside it. Conditions ("如…解除"), duties ("乙方应退还") and denials ("未退款") are not
that, and a sentence is always given whole: half of "至今未被⏎退回" would say the opposite.
"""
import csv
from functools import lru_cache
import re

from .evidence import _coded

_VOID = ("作废|作罢|废止|失效|无效|未生效|终止(?!日期)|中止|停止履行|暂停履行|不再履行|未(?:实际)?履行|解除(?!事由|权|条件|通知)|解约(?!金)|撤销|撤回|"
         "取消|驳回|否决|未获批准|未予批准|未通过|(?<!由有效条款)替代|取代|注销|已过期")
_MONEY = ("退回(?!地址|修改|的)|退还|返还|退汇|退票|退了|被退|(?<=已)退(?!休)|原路退|退给|转回|打回|冲正|冲回|冲销|冲抵|红冲|追回|划回|扣回|止付|冻结|拦截|"
          r"退款(?=\s*(?:[\d￥¥]|成功|完成|了|已|于))|(?:已|后|并|即|最终|当日|次日)(?:全额|部分|足额)?退款|失败|(?:未|没有?)能?成功|未划出|未结清|未兑付|收到[^，,。]{0,6}退款|尚欠|实际仅|未付(?=$)|"
          "(?:未|没有?)(?:实际|能)?(?:入账|到账|支付)")
_DISPUTE = ("不认可|不予认可|不予承认|否认|不属实|不实|与事实不符|伪造|虚构|虚假|是假的|代签|非本人|误付|错付|实为|无此笔|从未(?:签|收)|未加盖|"
            "(?:未|没有)(?:实际)?收到(?!.{0,2}异议)|(?:提出|提过|持|有)[^，,。]{0,6}异议|存在争议")
_KINDS = {"void": re.compile(_VOID), "money": re.compile(_MONEY), "dispute": re.compile(_DISPUTE)}

_IF = re.compile("(?:如|若)(?![实数期约干])|倘|一旦|除非|凡|的[，,]|任何一方|届满时|情形|(?:解除|终止|无效|失效|退还|撤销)(?:后|时)[，,]|不可抗力|"
                 "自动失效|涂改|不影响|另行|无效合同|之日起|注销登记|日内|超过|一方|此前|流程|(?:到达|付清|届满)时|起生效|时(?:[，,]|请)|所称|双方协商。?$|产生的|违约方|前(?:不|有权)|不再续签|取消(?:了)?(?:预付款|质保)")
# A condition that has come about.
_CAME = re.compile(r"已(?![收付支签])|后被|被[^，,]{0,8}(?:退|冻结|拦截|解除|撤销|终止)|(?:^|[，,])(?:因(?!不可抗力)|由于)|退了|时[，,][^，,]*(?:提示|冻结)|"
                   r"(?<!起生效，)(?<!\d年)\d\s*日(?!内|起)")
_WOULD = re.compile("^(?:如|若|倘|一旦)|可以|有权|应当|(?<!对)应(?!收|付|予)|均应|的[，,]|产生的")
_NONE = re.compile("(?:未发生|未发现|未出现|不存在|没有发生|均无|并无)[^，,]{0,4}[:：]")
_EMPTY = re.compile(r"[^:：|，,]{0,8}(?:标志|标识|状态|金额|是否[^:：|，,]{1,6}|日期)\s*[:：|]\s*(?:否|N|NO|false|无|正常|[-—/]*|0(?:\.0+)?\s*元?)\s*", re.I)
_PAST = re.compile(r"已|了|被|现|经(?!济)|\d\s*日|[次当]日|随后|后续|最终|嗣后|判决|裁定|裁决|确认")
_DUTY = re.compile("可(?![是疑])|(?<![约对反供])应(?![予甲乙对])|须|需(?!要核)|(?<!已)将(?![^，,]{0,8}款)|负责(?!人)|有权|不得|拟|计划|准备|条件|流程")
_NOT = re.compile("(?:未|没有?|无|不(?!能[入到]账)|拒绝|并非|是否)[^，,已被]{0,8}$|(?:未(?:能|曾)?被|没有?被|不会被)[^，,]{0,6}$|"
                  "不(?:得|会|能(?![入到]账)|可|予)[^，,]{0,8}$")
# These come and go without the contract or its money: told only to a page that speaks of them.
_GOODS = re.compile("发票|设备|货物|商品|材料|资料|样品|文件|回执|订单|名称|分公司|版本|印章|报价单|会议|保证金|质保金|押金|定金|税款|"
                    "原(?:合同|协议)|旧(?:合同|协议|版)|意向书|复印件|保函|信用证|附件|草稿|初稿|退款申请|反诉|仲裁申请|请求|主张")
_MATTER = re.compile("(?<!税)款(?!申请)|资金|元|(?<![原旧])(?:合同|协议)")
_AMOUNT_BACK = re.compile(r"(?:退[款回还]|冲正)金额\s*[:：]?\s*[￥¥]?\s*0*(?:[1-9]|0?\.0*[1-9])")
_NO_AMOUNT = re.compile("(?:未|没有|无)(?:(?:记载|载明|写明|注明)[^，,。]{0,4})?金额")
_SUM = re.compile(r"[￥¥]\s*\d[\d,.]*|\d[\d,.]*\s*[万亿]?(?:元|美元|USD|CNY)|[壹贰叁肆伍陆柒捌玖拾佰仟万亿]{2,}[元圆]")
_SAID_BY = re.compile("据[^，,]{1,12}称|声称|自称|据称|主张|认为|(?:甲方|乙方|对方|本人)称")

# What a page has to state before anything can be taken back from it, and how it leaves that open itself.
_SUBJECT = re.compile("付款|付清|付讫|[支已]付|收[款讫]|已收到|收到[^，,。]{0,8}[款元]|汇款|转账|到账|入账|结清|欠款|划入|"
                      "付[给讫完]|签[署订约了字]|盖章|审[批核]|批准|获批|同意|通过|生效|有效|成立|履行")
# A payment that failed says nothing against a page about the signing alone.
_PAID = re.compile("付|汇|转|收|账|款|结清|划入|履行")
_OPEN = re.compile("(?:无法|不能|未能|尚未|没有)[^，,。]{0,6}(?:确认|证实|核实|证明|收到)[^，,。]*(?:到账|入账|[付收]款|支付|付清|回单)")
_FIRM = re.compile("(?:已|货款|款项)[^，,。]{0,4}(?:付清|到账|入账|支付|付款|收到|结清|付讫)")

_HEADING = re.compile(r"\s*(?:#+|第[一二三四五六七八九十百\d]+[条章节]|[一二三四五六七八九十]+、|\d+[.、])\s*[^，,。:：]{0,16}")
_STARTS = re.compile(r"\s*(?:#|第[一二三四五六七八九十百\d]+[条章节]|[一二三四五六七八九十]+、|[（(]?\d+[.、)）]|[-*+•>|]|"
                     r"[^，,。:：]{1,12}[:：]|[^，,。]{0,8}[A-Za-z]{1,6}-)")
_LABEL = re.compile(r"\s*[^，,。:：]{1,12}[:：][^，,。]*")
# A question mark inside an address ends nothing.
_WHOLE = re.compile(r"(?:[^。！？!?]|[!?](?!\s|$|[\u4e00-\u9fff]))+[。！？!?]?")
_LEAD = re.compile("(?:以下|下列|如下|均|是否)[^。；;]*[:：]")
# "下列事项均不存在：" and "有下列情形之一的…：" turn every numbered item below them.
_TURNS = re.compile("(?:均|不|未(?!尽)|无|没有|否|情形|条件|可以|有权|应|如(?!下)|若)[^，,。]*[:：]$|"
                    "(?:下列|以下)[^。:：]*(?:之一|均|都|未|不)[^。]*[:：]$|(?:如|若|发生|出现|有|未|没有|并无)[^，,。]{0,8}(?:下列|以下)[^。]*[:：]$")
_ITEM = re.compile(r"\s*(?:[（(]?(?:\d+|[一二三四五六七八九十]+)[.、)）]|[-*+•])")
_DANGLES = re.compile("(?:未|没有?|不|无|并非|拒绝|不同意|被|将|把|向|对|于|的|和|与|及|[、，,])$")
_PAGE_MARK = re.compile(r"\s*(?:[-—]+\s*\d+\s*[-—]+|第\s*\d+\s*页(?:[，,\s]*共\s*\d+\s*页)?|\d+\s*/\s*\d+)\s*")
_TITLE = re.compile("[^，,。；;:：]*(?:台账|登记表|清单|说明|办法|指引|制度)")
_FIELD = re.compile("[^，,。；;]{0,10}(?:编号|合同号?|单号|序号|名称|日期|时间|金额|状态|情况|结果|备注|说明|[方人]|是否.{1,6}|项目|栏目|内容)")
_YES = re.compile(r"答\s*[:：]\s*(?:是|对|有(?!没)|已|嗯)")
_ANSWER = re.compile("(?:经[查核]|上述|以上|该说法|此说)[^，,。]{0,6}(?:不|未|没|无)")
_CELL = re.compile(r"([A-Z]{1,3})\d+　|第 (\d+) 列　")
_RECORD_NOTE = re.compile(r"(?:流水号?|凭证号?|发票(?:号码?)?|收据(?:编号|号)?|申请单(?:编号|号)?|订单号?|付款单|附件|补充协议|单据号?|回单号?|票号|账号|卡号|电话|证明编号)\s*[:：]?\s*<([^>]+)>")
_SEE = re.compile("(?:参见|详见|见|参照|^(?:较|比|与))[^，,]{0,6}<[^>]+>")
_CONTRACT = re.compile(r"(?:合同|(?<!补充)协议)(?:编号|号)?\s*[:：]?\s*((?:[、和与及]?\s*<[^>]+>)+)")
_BOTH = re.compile("均|两[份笔]|各[份笔]|上述合同|以上合同|全部合同")
_BLANK = re.compile(r"\s*(?:否|N|NO|false|无|未|正常|[-—/]*|0(?:\.0+)?(?:元)?)\s*", re.I)


def _cells(line):
    """{column: value}. A cell of a workbook or a Word table carries its own column, and an empty one is missing."""
    marks = list(_CELL.finditer(line))
    if marks and marks[0].start() == 0:
        return {mark[1] or mark[2]: line[mark.end():after].strip(" |\n") for mark, after in
                zip(marks, [*(m.start() for m in marks[1:]), len(line)])}
    row = line.strip()
    cells = row.strip("|").split("|") if "|" in row else row.split("\t") if "\t" in row else next(csv.reader([row]), [])
    return dict(enumerate(cell.strip() for cell in cells))


def _row(cells, heading):
    """A table row as a sentence, every cell read with the name of its column."""
    told, shown = [], []
    for column, cell in cells.items():
        name = heading.get(column, "")
        word = _KINDS["void"].search(name) or _KINDS["money"].search(name) or re.search("退款|退回|冲正", name)
        if cell:
            shown.append(f"{name}：{cell}" if name else cell)
        if word and _BLANK.fullmatch(cell):
            continue
        if word and not re.search("人|原因|条件|账户|说明|期限|方式|编号|电话|状态|结果", name):
            told.append(("款项已" if "金额" in name else "已") + word[0])
        elif re.search("状态|结果", name):
            told.append(re.sub("状态|结果", "", name) + cell)
        else:
            told.append(cell)
    return "，".join(filter(None, told)), "，".join(shown)


def _heading(line):
    return _TITLE.fullmatch(line) or _HEADING.fullmatch(line) and not re.search("已|被|日|于", line)


def _form(values):
    """Whether a row is "栏目 | 值 | 栏目 | 值", as on an approval sheet."""
    named = [bool(_FIELD.fullmatch(value)) for value in values]
    return len(values) > 3 and all(name == (i % 2 == 0) for i, name in enumerate(named))


def _asked_of(question, answer):
    """The contracts of a question, for an answer that names none."""
    coded = _coded(question)
    named = [n for n in re.findall("<([^>]+)>", coded) if n not in _RECORD_NOTE.findall(coded)]
    return "" if not named or _CONTRACT.search(_coded(answer)) else "、".join(f"合同 {n}" for n in named) + " 均，"


def _table(rows):
    """The rows below a heading, read by it. A title above it names no column, and a table may start another heading."""
    split = [(where, {k: v for k, v in _cells(line).items() if v}) for where, line in rows]
    forms = [values for _, cells in split if _form(values := list(cells.values()))]
    pairs = (len(forms) > 1 or any(re.search(r"\d", "".join(values)) for values in forms)
             or all(len(cells) < 3 for _, cells in split)
             and any(len(cells) == 2 and _FIELD.fullmatch(next(iter(cells.values()))) for _, cells in split[1:]))
    heading = None
    for where, cells in split:
        values = list(cells.values())
        names = sum(bool(_FIELD.fullmatch(value)) for value in values)
        if pairs and len(values) > 1:
            while values:
                name = values.pop(0)
                if len(values) and (len(split[0][1]) < 3 and len(cells) == 2 or not _FIELD.fullmatch(values[0])):
                    yield where, _row({1: values.pop(0)}, {1: name})
        elif len(set(values)) < 2 and not heading:
            # A title, or a remark across the whole table. A title still says which contract it is about.
            if values:
                yield where, (values[0], "" if _TITLE.fullmatch(values[0]) else values[0])
        elif names > 1 and names * 4 >= len(values) * 3 or heading is None and not re.search(r"\d", "".join(values)):
            heading = cells
        else:
            yield where, _row(cells, heading or {})


def _sentences(blocks):
    """(where, as written, to be read) for every whole sentence and table row."""
    lines = [(where, line) for where, text in blocks for line in text.splitlines() if not _PAGE_MARK.fullmatch(line)]
    result, rows, table, held, listed, last, listing = [], [], None, None, False, "", False

    def flush():
        nonlocal held, listed, rows
        for where, (read, shown) in _table(rows):
            if read:
                result.append((where, shown, read))
        rows = []
        if held:
            where, text = held
            whole, held, listed = listed, None, False
            for part in [text] if whole else _WHOLE.findall(text):
                for item in [part] if whole or _LEAD.search(part) else re.split("[；;]", part):
                    item = item.strip()
                    if not item:
                        continue
                    read = "" if item[-1] in "？?" else item
                    if result and re.match(r"答\s*[:：]", item) and re.match(r"问\s*[:：]", result[-1][1]):
                        # The answer decides, and is never given without its question.
                        where, asked, _ = result.pop()
                        read = _asked_of(asked, item) + item[2:] if not _YES.match(item) else re.sub("是否|有没有|有无|吗", "", asked[2:].rstrip("？?")) + "，" + item[2:]
                        item = asked + item
                    elif result and _ANSWER.match(item) and result[-1][2] in ("", result[-1][1]):
                        item = read = result.pop()[1] + item
                    result.append((where, item, read))

    for (where, line), (_, following) in zip(lines, [*lines[1:], ("", "")]):
        own = where.rpartition("第")[0]
        marked = bool(_CELL.match(line))
        mark = "|" if "|" in line else "\t" if "\t" in line else ","
        width = line.count(mark) if mark != "," else len(_cells(line)) - 1
        plain = not marked and not (mark == "|" and (width > 1 or line.strip().startswith("|")))
        if plain and width and "，" not in line:
            # A sheet kept as text: a heading without figures over rows of the same width.
            plain = (width != len(_cells(rows[0][1])) - 1 if rows and table == mark else
                     width != len(_cells(following)) - 1 or bool(re.search(r"\d|。", line)))
        if not plain:
            if held or table != (own if marked else mark):
                flush()
            table = own if marked else mark
            if marked or mark != "|" or not re.fullmatch(r"[\s|:-]+", line):
                rows.append((where, line))
            continue
        if rows:
            flush()
        table = None
        if held and _TURNS.search(held[1]):
            listed = listed or bool(_ITEM.match(line))
        # An item goes on below only where the line was full or stops in the middle.
        cut = last[-1:] not in "。！!；;" and (len(last) > 19 or _DANGLES.search(last)) and held and held[0] == where
        last = line.strip()
        if listed and last and (_ITEM.match(line) or cut and not _STARTS.match(line)):
            held = held[0], held[1] + (" " if held[1][-1].isalnum() and _ITEM.match(line) else "") + line.strip()
            continue
        if listed or not line.strip() or _heading(line):
            flush()
            if _heading(line):
                listing = bool(re.search("附件|依据|参考", line)) or listing and bool(_ITEM.match(line))
                if not listing:
                    result.append((where, "", line))  # Never shown, but it says which contract follows. One in a list of papers does not.
            if not line.strip() or _heading(line):
                continue
        # The page broke the line, not the sentence; a paragraph of a Word file is whole.
        if held and (held[1].rstrip()[-1] in "：:" or not (_STARTS.match(line) or _LABEL.fullmatch(held[1])
                              or _ITEM.match(held[1]) and len(held[1]) < 20 and not _DANGLES.search(held[1]))
                     and (where == held[0] or not where.endswith("段") or _DANGLES.search(held[1]))):
            held = held[0], held[1].rstrip() + line.strip()
        else:
            flush()
            held = where, line.strip()
        if held[1][-1] in "。！!？?；;" and not (_LEAD.search(held[1]) and held[1][-1] in "；;"):
            flush()
    flush()
    return [row for row in result if row[2]]


@lru_cache(maxsize=128)
def _by_record(blocks):
    """Every sentence with each record it is about: those it names, those named before it, or the only one there is."""
    found, numbers = [], []
    for where, shown, sentence in _sentences(blocks):
        parts, together, seen, contracts = [], [], [], []
        for clause in re.split(r"[，,；;](?!\d{3})", sentence.rstrip("。！!？?")):
            coded = _coded(clause)
            aside = [n for see in _SEE.findall(coded) for n in re.findall("<([^>]+)>", see)]
            seen += aside
            contracts += [n for run in _CONTRACT.findall(coded) for n in re.findall("<([^>]+)>", run)]
            notes = _RECORD_NOTE.findall(coded)
            named = [n for n in dict.fromkeys(re.findall("<([^>]+)>", coded)) if n not in notes + seen]
            together += [n for n in named if n not in together]
            plain = re.sub("<[^>]+>", "", coded).strip()
            if named and _BOTH.search(plain):
                named = list(together)
            which = re.match("前者|后者", plain)
            if aside or which and len(together) > 1:
                # Said in passing of another record: the sentences that follow are not about it.
                parts.append([aside or [together[0 if which[0] == "前者" else -1]], notes, plain, True])
            elif parts and (not named or not parts[-1][0] and not parts[-1][3]):
                # A clause that names no record goes on about the one before it.
                parts[-1] = [parts[-1][0] or named, parts[-1][1] + notes, parts[-1][2] + "，" + plain, parts[-1][3]]
            else:
                parts.append([named, notes, plain, False])
        # "该合同" next is the one this sentence begins with, or any of those it names.
        meant = contracts[:1] if re.match(r"\s*(?:[（(]?\d+[.、)）])?\s*合同", sentence) and not set(contracts[:1]) & set(seen) else contracts
        found += [(*part, where, shown, tuple(meant), tuple(together)) for part in parts]
        numbers += [n for n in together if n not in numbers]
    result, current, past, before, pair = [], numbers if len(numbers) == 1 else [], [], (), ()
    for named, notes, plain, aside, where, shown, meant, together in found:
        if named and not aside:
            current = named
            past += [n for n in named if n not in past]
        owners = named or current
        if not named and pair[1:] and (which := re.match("前者|后者", plain)):
            owners = [pair[0 if which[0] == "前者" else -1]]
        elif not named and before and not _BOTH.search(plain) and re.match("(?:该|此|上述)(?:份)?(?:合同|协议)", plain):
            # "参见合同 B。该合同已作废。" is about B. "该笔货款" goes on about the record at hand.
            owners = before
        elif not named and _BOTH.search(plain):
            # "以下合同均已作废：" stands before the records it is about.
            owners = numbers if not past or "以下" in plain else past
        elif not current and notes:
            current = owners = notes
        before, pair = meant or before, together or pair
        if not shown:
            continue
        result.append((tuple(dict.fromkeys([*owners, *notes])) or ("",), plain, where, shown))
    return tuple(result)


def _clauses(plain):
    return [part.strip() for part in re.split("[，,：:]", plain) if part.strip()]


def _taken_back(plain):
    """{kind: the thing it is about, or ""} for what a sentence takes back or disputes."""
    if re.search("(?:情形|条件|情况)之一|任一情形|(?:下列|以下)[^，,：:]{0,8}情形[^：:]*(?:可以|有权|应)", plain) or _EMPTY.fullmatch(plain) or _NONE.search(plain) or _IF.search(plain) and (not _CAME.search(plain) or _WOULD.search(plain) and not re.search("已被|已经?[退解作撤终]", plain)):
        return {}
    kinds = {"money": ""} if _AMOUNT_BACK.search(plain) else {}
    for clause in _clauses(plain):
        goods = None if _MATTER.search(clause) else _GOODS.search(clause)
        past = _PAST.search(clause)
        for kind, words in _KINDS.items():
            if kinds.get(kind) == "":
                continue
            for found in words.finditer(clause):
                before = clause[max(0, found.start() - 40):found.start()]
                if not re.search("未|没|无", found[0]) and _NOT.search(before) and not re.search("因|为由", before):
                    continue
                if not past and (_DUTY.search(before) or re.match("应|须|需|可|事宜", clause[found.end():])):
                    continue
                kinds[kind] = goods[0] if goods else ""
                break
    return kinds


@lru_cache(maxsize=128)
def _told_by(blocks):
    """The sentences that may matter: what each takes back, those that say it happened first."""
    kept = [(*row, kinds) for row in _by_record(blocks)
            if (kinds := _taken_back(row[1])) or _SAID_BY.search(row[1]) or _SUM.search(row[1])]
    return sorted(kept, key=lambda row: not _PAST.search(row[1]))


def _sums(plain):
    return {re.sub(r"[\s￥¥,]|元|圆|CNY|\.0+(?=\D|$)", "", found) for found in _SUM.findall(plain)}


def left_out(text, blocks):
    """(record, where, sentence) for what `blocks` take back or dispute of a record in `text` and `text` does not tell.

    `blocks` are the (where, text) of one original. The record is named only if the sentence does not name it.
    """
    if not text.strip():
        return []
    told, left = {}, []
    for owners, plain, _, _ in _by_record((("", "\n".join(line if "|" in line else re.sub(r"[*_`#<>\"']+|^\s*[-+]\s+", "", line) for line in text.splitlines())),)):
        for owner in owners:
            told.setdefault(owner, []).append(plain)
    whole = "".join(part for _, part in blocks) if told else ""
    for owners, plain, where, shown, kinds in _told_by(tuple(blocks)):
        for owner in owners:
            # A page without any number is about all that it cites.
            said = (told.get(owner) or told.get("") or []) if owner else [p for part in told.values() for p in part]
            if said and shown.rstrip("。；;") not in text and _untold(plain, kinds, said):
                name = "" if not owner or owner in shown.casefold() else re.search(re.escape(owner), whole, re.I)
                left.append((name[0] if name else "", where, shown))
                break
    return list(dict.fromkeys(left))


def _part_unpaid(plain, stated):
    """"尚未支付520元，已支付200元" takes nothing back from a page that states the 200元. "200元并未到账" does."""
    parts = [(_sums(part), _KINDS["money"].search(part)) for part in re.split("[，,：:]", re.sub(r"(?<=\d),(?=\d{3})", "", plain))]
    back = [(sums, found) for sums, found in parts if found]
    return bool(back and not _AMOUNT_BACK.search(plain) and not re.search("到账|入账|收到|其中", plain)
                and all(sums and not sums & stated and found[0] in ("尚欠", "未付", "未支付", "未实际支付", "没有支付", "没支付") for sums, found in back)
                and any(sums & stated for sums, found in parts if not found))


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
    if _part_unpaid(plain, _sums(whole)):
        kinds = {kind: goods for kind, goods in kinds.items() if kind != "money"}
    if not _PAID.search(whole):
        kinds = {kind: goods for kind, goods in kinds.items() if kind != "money"}
    page = [_taken_back(p) for p in said]
    clauses = [clause for part in said for clause in _clauses(part)]
    left_open = any(map(_OPEN.search, clauses)) and not any(_FIRM.search(c) and not _OPEN.search(c) and "是否" not in c for c in clauses)
    return any((not goods or goods in whole) and not (left_open and kind != "void")
               and not any(kind in p and (goods or not p[kind]) for p in page) for kind, goods in kinds.items())
