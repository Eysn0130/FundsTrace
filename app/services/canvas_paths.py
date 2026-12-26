"""Where a file lies is not what is asked for.

把 C:\\案件\\LINED-4D54CA\\收据.pdf 读一下，再查合成丁付了多少 names one person to look up, and no contract LINED-4D54CA. So the
paths and file names are taken out of the question before anything of the case is looked for, and everything else is left.
What a file is called is kept beside it: it still finds the document of the case that has this very name.
"""
import re

_KIND = r"\.(?:pdf|docx?|docm|xlsx?|xlsm|xlsb|pptx?|csv|tsv|txt|md|json|xml|html?|rtf|wps|et|ofd|eml|png|jpe?g|bmp|gif|webp|tiff?|zip|rar|7z|py|ps1|bat|sh|log|db|duckdb|sqlite|fundcase)(?![A-Za-z0-9])"
_END = "，。？！；、“”‘’「」《》\"'<>|*?\n\r"  # No part of a path; it ends here.
# A folder on the way. On Windows its name may hold spaces: a \ stands in no ordinary sentence. A / does, as in 乙/丙.
_BACK = rf"(?:(?!{_KIND})[^\\/:{_END}]){{1,80}}\\+"
_SLASH = rf"(?:(?!{_KIND})(?:[^\s\\/:{_END}]|(?<=[A-Za-z0-9_.-])\ (?=[A-Za-z0-9_-]))){{1,80}}[\\/]+"
# The last part: up to a known ending, else as far as one word goes. 资料里合成甲付了多少 names the folder 资料.
_LAST = (rf"(?:(?:(?!{_KIND})[^\\/:{_END}]){{1,80}}{_KIND}|[A-Za-z0-9_.~$%#@+-]+"
         rf"|(?:(?![里中内下的]|目录|文件夹)[^\s\\/:,;?!()（）：{_END}]){{1,40}})?")
_ROOT = "(?:home|Users|Volumes|mnt|media|tmp|var|opt|etc|usr|private|data|root|srv|app|Applications|Library)"
_PATH = re.compile(
    rf"(?:file:/+)?(?:(?<![A-Za-z0-9])[A-Za-z]:[\\/]+|\\\\+)(?:{_BACK}|{_SLASH})*{_LAST}"
    rf"|(?:file:/+|(?<![A-Za-z0-9_/:.])~/+|(?<![\w/:.])/+(?=[^\s/]+/|[^\s/]*{_KIND})|(?<![A-Za-z0-9_/:.])/+(?={_ROOT}/))(?:{_SLASH})*{_LAST}"
    rf"|(?<![\w./\\])\.{{1,2}}[\\/]+(?:{_BACK}|{_SLASH})*{_LAST}"
    rf"|(?<![A-Za-z0-9_./\\-])[A-Za-z0-9_.-]+\\+(?:{_BACK})*{_LAST}"
    rf"|(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.-]+/+)+[^\s\\/:{_END}]{{0,80}}?{_KIND}", re.I)
_QUOTED = re.compile(r"([\"“'‘「])((?:file:/+)?(?:[A-Za-z]:[\\/]|\\\\|~?/[^/\s]|\.{1,2}[\\/])[^\"”'’」\n]{0,400})[\"”'’」]", re.I)
# A file by its name alone begins after the last word that belongs to the sentence: 看合成甲的收据.pdf still names 合成甲.
_NAME = re.compile(rf"(?:(?!{_KIND})[^\s\\/:：,;()（）{_END}]){{1,80}}{_KIND}", re.I)
_SAID = re.compile("[把将的和与跟读看在从用到按查里中给了并]|打开|对照|根据|附件|文件|转换|导入|上传|[一-鿿](?=[A-Za-z])")


def _base(path):
    return re.sub(rf"{_KIND}$", "", re.split(r"[\\/]+", path.rstrip("\\/ "))[-1], flags=re.I)


def split(text):
    """(the question without paths and file names, what those files are called, every piece of the paths)."""
    files, pieces = [], set()

    def gone(path):
        if re.search(rf"{_KIND}$", path, re.I):
            files.append(_base(path))
        for one in re.split(r"[\\/:]+", path):
            pieces.update(piece.upper() for piece in (one.strip(), re.sub(rf"{_KIND}$", "", one.strip(), flags=re.I)) if piece)
        return " "

    text = _QUOTED.sub(lambda found: gone(found[2]), text)
    text = _PATH.sub(lambda found: gone(found[0]) if re.search(r"[^\\/.~\s]", found[0]) else found[0], text)

    def named(found):
        name = found[0]
        if re.fullmatch(rf"\d+{_KIND}", name, re.I):
            return name  # The file of an account, by its number: that is the account asked about.
        starts = [found.end() for found in _SAID.finditer(_base(name)) if found.end() < len(_base(name))]
        files.extend(_base(name)[at:] for at in [0, *starts])  # Where the name begins is not always clear.
        at = max(starts, default=0)
        return name[:at] + gone(name[at:])

    return _NAME.sub(named, text), list(dict.fromkeys(filter(None, files))), pieces


def rest(text, facts):
    """The model's search words without what only the paths of the question say."""
    kept = [one for one in re.split(r"[\s，、,]+", split(text)[0]) if one]
    question, known = facts.question.upper(), {*facts.parties, *facts.own}
    return " ".join(one for one in kept if one.upper() in question or one in known or not any(
        one.upper() == piece or len(one) > 3 and one.upper() in piece for piece in facts.pieces))
