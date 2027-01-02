"""Where a file lies is not what is asked for.

把 C:\\案件\\LINED-4D54CA\\收据.pdf 读一下，再查合成丁付了多少 names one person to look up, and no contract LINED-4D54CA. So the
paths and file names are taken out of the question before anything of the case is looked for, and everything else is left.
Chinese runs on from a path without a space: where a part of it reads like the sentence, the sentence keeps it.
What a file is called is kept beside the question: it still finds the document of the case that has this very name.
"""
import re

_KIND = r"\.(?:pdf|docx?|docm|xlsx?|xlsm|xlsb|pptx?|csv|tsv|txt|dat|md|json|xml|html?|rtf|wps|et|ofd|eml|msg|xps|png|jpe?g|bmp|gif|webp|heic|tiff?|mp[34]|m4a|wav|avi|mov|zip|rar|7z|py|ps1|bat|sh|exe|log|db|duckdb|sqlite|bak|fundcase)(?![A-Za-z0-9])"
_ENDS = re.compile(_KIND, re.I)
_DECIMAL_FILE = re.compile(rf"(?<![A-Za-z0-9_.-])\d+{_KIND}", re.I)
_KNOWN = "(?:home|Users|Volumes|mnt|media|tmp|var|opt|etc|usr|private|data|root|srv|app|Applications|Library)"
_ROOT = re.compile(
    rf"(?:file:[\\/]*)?(?<![A-Za-z0-9])[A-Za-z]:[\\/]+|file:/+|(?<!\\)\\\\+|%\w+%[\\/]+|(?<![A-Za-z0-9_/:.])~[\\/]+"
    rf"|(?<![\w./\\])\.{{1,2}}[\\/]+|(?<![A-Za-z0-9_/:.])/+(?={_KNOWN}/)|(?:^|(?<=\s))/+(?=[A-Za-z0-9_.-]+/)", re.I)
# Words of a sentence. The strong ones stand in no name of a file; 付款凭证 and 查封清单 are names, though.
_ASKING = re.compile("多少|谁|吗|呢|什么|哪|几笔|对照|对比|核对|比较|参考|详见|是否|是不是|等于|一致|付给|转给|汇给|打给|付了|转了|收了|收到|之间|一共|总共|约定")
_WORD = re.compile(_ASKING.pattern + "|打开|根据|附件|文件夹?|目录|转换|导入|上传|一下|请|先|再|[把将的和与跟及读看查在从用到按见里中内下上给了并]|[付转汇](?!款凭|账凭)|收(?!据|款|条|入证)|[有是]|[一-鿿](?=[A-Za-z0-9_-]*[A-Za-z])")
_JOINS = re.compile("[和与跟及并的]|对照|核对|对比|比较|约定|对应|是否|有没有")
_VERB = re.compile(_ASKING.pattern + "|打开|[查看读并再]")
_BREAK = re.compile(r"[\s，。？！；、“”‘’「」《》（）()]")
_NEVER = ':*?"<>|\n\r'
_SAVED = re.compile(r"(?:(?:保存|另存|命名|取名|导出|输出)[为成到至]|存[为成]|(?:做|整理|汇总|写|生|制)成|文件的?名(?:字|称)?(?:用|为|是|叫做?)?)[\s：:“\"《「『‘']*")
_CODE = r"[A-Za-z0-9_-]*[A-Za-z][A-Za-z0-9_-]*"
_A_FILE = rf"(?:(?<![A-Za-z0-9_-])(?=[A-Za-z_-]*\d){_CODE}[ ]+)?(?:(?!{_KIND})[^\s\\/:：,;()（），。？！；、“”‘’「」『』《》\"'<>|*?\0]){{1,80}}(?:[ ]?[(（][A-Za-z0-9_-]{{1,40}}[)）])?{_KIND}"
_FOLDER = re.compile(
    rf"(?<![合同协议])(?:文件夹(?:名?叫|名为|名|是)?|目录|(?<![A-Za-z0-9])[A-Za-z]盘(?:里的?|中的?|上的?|下的?|的)?)\s*[“\"'‘「]?({_CODE})[”\"'’」]?(?!\.?[A-Za-z0-9])"
    rf"|(?<![A-Za-z0-9_.-])({_CODE})[”\"'’」]?\s*(?=(?:这个|的)?子?(?:文件夹|目录))")
_PAPER = re.compile(r"(?:合同|协议|知识库(?:里|中)?的?(?:资料)?|本案的?资料)[编号为是：:\s《“\"]*$")


def _segment(text, at):
    """(the text up to the next separator, where that ends) or None where no folder can stand here."""
    found = re.compile(rf"[^\\/{re.escape(_NEVER)}]{{1,80}}").match(text, at)
    if not found or found.end() >= len(text) or text[found.end()] not in "\\/":
        return None
    return found[0], re.compile(r"[\\/]+").match(text, found.end()).end()


def _folder(name, back):
    """Whether this stands between two separators of a path, and is no piece of the sentence."""
    inside = _ENDS.search(name)
    if inside and inside.end() != len(name):
        return False  # Another file ended in here.
    return not (_VERB.search(name) if _BREAK.search(name) else not back and _ASKING.search(name))


def _end(text, at):
    """Where the path ends whose root ends at `at`."""
    back = "\\" in text[max(0, at - 2):at]
    while (part := _segment(text, at)) and _folder(part[0], back or text[at + len(part[0])] == "\\"):
        if back and text[at + len(part[0])] == "/" and not (part[0][-1].isascii() and text[part[1]:part[1] + 1].isascii()):
            break  # 合成丁/丙 after a Windows path is of the sentence.
        at = part[1]
    # The last part, to its ending.
    rest = re.compile(rf"[^\\/{re.escape(_NEVER)}]{{1,80}}").match(text, at)
    ending = _ENDS.search(rest[0]) if rest else None
    if ending:
        name = rest[0][:ending.start()]
        if not re.search("[，；。？！]", name) and not (_VERB if _BREAK.search(name) else _ASKING).search(name):
            return at + ending.end()
    if not rest:
        return at
    if code := re.match(r"[A-Za-z0-9_.~$%#@+-]+", rest[0]):
        return at + code.end()
    word = re.match(r"[^\s，。？！；、“”‘’「」《》（）(),;!']+", rest[0])
    if not word:
        return at
    said = _WORD.search(word[0])
    if not said:
        return at + word.end()
    # 资料里合成丁付了多少 is the folder 资料. Of 资料合成丁付给谁 nobody can say where the folder ends: all of it stays.
    return at + said.start() if said[0] in "里中内下" and said.start() <= 8 else at


def _chain(text):
    """Folders without a root: 案件\\LINED-4D54CA\\收据.pdf. With / only where it ends in a file, since 甲/乙 is no path."""
    sites = [one.span() for one in re.finditer(r"https?:/[^\s\0，。；、？！]*", text, re.I)]
    for found in re.finditer(r"[\\/]+", text):
        if any(start <= found.start() < end for start, end in sites):
            continue
        head = re.search(r"[^\s\\/，。？！；、“”‘’「」《》（）():*?\"<>|]*$", text[max(0, found.start() - 80):found.start()])[0]
        starts = [0, *(one.end() for one in _WORD.finditer(head))]
        begin = found.start() - len(head) + starts[-1]
        if found[0][0] == "\\":
            end = _end(text, found.end())
            parts = re.split(r"[\\/]+", text[begin:end])
            # 合成甲\合成丁 are two people. A path ends in a file, goes further down or has a folder like DATA-V2.
            if _ENDS.search(parts[-1]) or len(list(filter(None, parts))) > 2 or any(re.fullmatch(r"[\w.-]{2,}", one, re.A) for one in parts):
                return begin, end
            continue
        at = found.end()
        if re.fullmatch(r"\d+", text[begin:found.start()]):
            continue  # 2026/03/01
        while (part := _segment(text, at)) and not _BREAK.search(part[0]) and not _WORD.search(re.sub("[A-Za-z0-9_-]+", "A ", part[0])):
            at = part[1]
        last = re.compile(rf"[^\s\\/，。？！；、“”‘’「」《》（）(){re.escape(_NEVER)}]{{1,80}}").match(text, at)
        ending = _ENDS.search(last[0]) if last else None
        if ending and not _ASKING.search(last[0][:ending.start()]) and not re.search("[的和与]", last[0][:ending.start()]):
            return begin, at + ending.end()
    return None


def bare(name):
    """The name without its ending. 1.借款合同 has none."""
    return re.sub(rf"{_KIND}$", "", name, flags=re.I)


def ending(name):
    found = re.search(rf"{_KIND}$", name, re.I)
    return found[0].casefold() if found else ""


def ledger_files(words, pieces):
    """Filename candidates for the ledger reader. The general reader leaves decimal stems
    in the sentence because they may name an account. A source qualifier can disambiguate them."""
    names = {part for part in pieces if ending(part)}
    names.update(one[0].upper() for one in _DECIMAL_FILE.finditer(words))
    return sorted(names, key=len, reverse=True)


def _base(path):
    return bare(re.split(r"[\\/]+", path.rstrip("\\/ "))[-1])


def split(text):
    """(the question without paths and file names, what the files are called, every piece of the paths, its clauses without any,
    the question with 文件 for each of them)."""
    files, pieces, mark = [], set(), "\0"
    text = text.replace(mark, " ")

    def gone(path):
        if re.search(rf"{_KIND}$", path, re.I):
            files.append(_base(path))
        for one in re.split(r"[\\/:]+", path):
            pieces.update(piece.upper() for piece in (one.strip(), re.sub(rf"{_KIND}$", "", one.strip(), flags=re.I), *one.split()) if piece)
        return mark

    def quoted(found):
        return gone(found[1]) if _ROOT.match(found[1]) and not _ASKING.search(found[1]) else found[0]

    text = re.sub(r"[\"“'‘「]([^\"“”'‘’「」\n]{3,400})[\"”'’」]", quoted, text)
    done, at = [], 0
    while root := _ROOT.search(text, at):
        end = _end(text, root.end())
        done += [text[at:root.start()], gone(text[root.start():end])]
        at = end
    text = "".join([*done, text[at:]])
    done = []
    while found := _chain(text):
        done += [text[:found[0]], gone(text[found[0]:found[1]])]
        text = text[found[1]:]
    text = "".join([*done, text])

    def named(found):
        name, stem = found[0], _base(found[0])
        own = re.search(rf"[(（]?({_CODE})[)）]?(?:\s*[(（]\d+[)）])?$", stem)
        if own and re.search(r"\d", own[1]) and _PAPER.search(
                text[:found.start()] + stem[:own.start()]) and not re.search("[一-鿿]", _WORD.split(stem[:own.start()])[-1].removeprefix("合同").removeprefix("协议").removeprefix("编号")):
            files.append(own[1])
            return stem[:own.end(1)]  # 合同QH-HT-21.pdf is that contract, and is missed where the case has none.
        ahead = re.match(rf"({_CODE})\s+(?=\S)", stem)
        if ahead and (_PAPER.search(text[:found.start()]) or (word := _JOINS.match(stem, ahead.end())) and word.end() < len(stem)):
            files.append(stem[ahead.end():])
            return name[:ahead.end()] + gone(name[ahead.end():])  # 合同 QH-HT-21 和收据.pdf speaks of both.
        if ahead and re.search(r"\d", ahead[1]) and not _ASKING.search(stem) and not _JOINS.search(stem.replace("的", " "), ahead.end()):
            return gone(name)  # HT-2026-001 中国银行回单.pdf
        if stem.isdecimal():
            return name  # The file of an account, by its number: that is the account asked about.
        if _PAPER.search(text[:found.start()]) and re.search(r"[A-Za-z0-9]-?\d", stem):
            files.append(stem)
            return stem
        starts = [one.end() for one in _WORD.finditer(stem) if one.end() < len(stem)]
        files.extend(stem[one:] for one in [0, *starts])  # Where the name begins is not always clear.
        begin = max(starts, default=0)
        code = re.search(rf"(?<![A-Za-z0-9_-]){_CODE}的$", stem[:begin])
        if code and not _PAPER.search(stem[:code.start()] or text[:found.start()]):
            begin = code.start()
            pieces.add(code[0][:-1].upper())
        said = [one.end() - found.start() for one in _SAVED.finditer(text, max(0, found.start() - 20), found.start() + begin)]
        if said and 0 <= said[-1] < begin:
            # 把周测试的付款做成 Excel，保存为 周测试付款.xlsx names 周测试 once, and once more in the name of the file. The second goes
            # only where the very same words stand in the question besides, so that nobody and nothing asked about is lost.
            again = re.sub("(?:付|收|转|汇|的)+$", "", name[said[-1]:begin])
            besides = re.sub(_A_FILE, mark, text[:found.start() + said[-1]] + mark + text[found.end():], flags=re.I)
            if len(again) > 1 and again in _FOLDER.sub(mark, besides):  # Not in another name that is taken out as well.
                begin = said[-1]
        return name[:begin] + gone(name[begin:])

    text = re.sub(_A_FILE, named, text, flags=re.I)
    text = _FOLDER.sub(lambda found: found[0].replace(found[1] or found[2], gone(found[1] or found[2])), text)
    apart = _apart(text, mark) if pieces else text
    return text.replace(mark, " "), list(dict.fromkeys(filter(None, files))), pieces, apart.replace(mark, " "), text.replace(mark, "文件")


_LINKS = "[和与跟及按]|对照|核对|对比|比较|符合|依照|根据|[再另并](?:去)?(?:查|找|看|核实)"


def _apart(text, mark):
    """What of the text speaks of the case and not of a file."""
    said = []
    for one in re.split("[，。？！；,;?!\n]", text):
        if mark in one and not re.search("本案|案里|案件里|这个案", one):
            # Joined to the file by a word of the sentence, it is something else than the file.
            # 合同 C:\\a.docx and C:\\a.docx 里的合同 are that file. 合同的违约金和 C:\\a.pdf 一致吗 has a contract of its own.
            one = re.sub(rf"(?:合同|协议|笔录)(?:文件)?[\s：:（(]*{mark}|{mark}[\s）)]*(?:(?!{_LINKS})[^{mark}]){{0,8}}?(?:合同|协议|笔录)", mark, one)
            one = re.sub(rf"({mark}.*?)[这该此][份个]?(?:合同|协议|笔录)", r"\1", one)
            one = "、".join(re.findall("合同(?!款)|协议|笔录", one)) if re.search(_LINKS, one) else ""
        said.append(one)
    return "，".join(said)


def only(text, facts):
    """Whether these words say no more than the paths of the question do."""
    words = [one.upper() for one in re.split(r"[\s，、,]+", text) if one]
    said = facts.question.upper()
    return bool(facts.pieces and words) and all(one not in said and any(
        one == piece or len(one) > 3 and (one in piece or len(piece) > 3 and piece in one) for piece in facts.pieces) for one in words)


def payment(number, facts):
    """Whether a file is called by this number and the question is whether the books have it: 回单\\SYN0009.pdf 这笔入账了吗."""
    called = {re.sub(r"\s*[(（]\d+[)）]$", "", one).upper() for one in facts.files}
    return number.strip().upper() in called and bool(re.search("流水|这笔|那笔|入账|到账", facts.question))
