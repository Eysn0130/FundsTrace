"""Preserve code examples when resolving links, projecting revisions and exporting Markdown."""
import re
import subprocess

from . import paths
from .engine import NO_WINDOW, clean_env

ANY_LINK = re.compile(r"\[\[([^\[\]\r\n]+)\]\]")


def links(text, *, allow_helper=True):
    matches = list(ANY_LINK.finditer(text))
    # Code after the final link (e.g. an exported digest) cannot enclose it.
    # Parse the full input if a fence could precede a candidate.
    if not matches:
        return matches
    prefix = text[:matches[-1].end()] if allow_helper else text
    if not any(x in prefix for x in ("\x60", "~~~", "\t", "    ", "\\[[")):
        return matches
    if not allow_helper:
        raise ValueError("Code-aware link parsing requires the reader")
    # Lezer is already pinned by CodeMirror. Ask for flags in match order,
    # avoiding UTF-16/code point offset disagreements for non-BMP text.
    scratch = paths.knowledge_root() / "scratch"
    result = subprocess.run(paths.node_command(),
                            input=text.encode("utf8"), cwd=scratch, env=clean_env(scratch),
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12,
                            creationflags=NO_WINDOW)
    mask = result.stdout
    if result.returncode or len(mask) != len(matches) or mask.strip(b"01"):
        raise ValueError("无法核对 Markdown 中的双链位置，请保留草稿。")
    return [m for m, flag in zip(matches, mask) if flag == ord("1")]


# Code, escapes and proper links stay as they are.
_INTACT = re.compile(r"(^(?:```|~~~).*?(?:^(?:```|~~~)[^\n]*$|\Z)|\[\[[^\[\]\r\n]+\]\]|(?P<ticks>`+)(?!`)(?:(?!\n[ \t]*\n).)*?(?<!`)(?P=ticks)(?!`)|\\[\[\]])", re.S | re.M)
_KINDS = "entity|concept|summary|synthesis|comparison|index|overview|review|source"


def _words(match):
    target, bar, label = match[1].replace("\\|", "|").partition("|")
    return label.strip() if bar else re.sub(rf"^(?:{_KINDS})/", "", target)


def without_broken(text):
    """The text with every link that is not closed or not opened properly turned into its words."""
    if "[" not in text and "]]" not in text:
        return text
    out, at = [], 0
    for match in [*_INTACT.finditer(text), None]:
        part = text[at:match.start() if match else len(text)]
        part = re.sub(r"\[\[(?!\s*\d)([^\[\]\r\n]+)\](?!\])", _words, part)
        part = re.sub(rf"\[((?:{_KINDS})/[^\[\]\r\n|]+(?:\|[^\[\]\r\n]+)?)\]\]?(?!\()", _words, part)
        part = re.sub(r"\[([^\[\]\r\n|]+\|[^\[\]\r\n]+)\]\]", _words, part)
        # The rest of a link whose other end is missing, stands on another line or holds brackets of its own.
        part = re.sub(rf"\[\[(?!\s*[\d\[])(?:[^\[\]\r\n|]*?\\?\||(?:{_KINDS})/)?", "", part)
        lines = part.split("\n")
        for n, line in enumerate(lines):
            while (end := line.find("]]")) >= 0 and (inside := line.count("[", 0, end) - line.count("]", 0, end)) < 2:
                line = line[:end] + "]" * inside + line[end + 2:]
            lines[n] = line
        out.append("\n".join(lines))
        if match:
            out.append(match[0])
            at = match.end()
    return "".join(out)


def rewrite(text, replace, *, allow_helper=True):
    parts, cursor = [], 0
    for match in links(text, allow_helper=allow_helper):
        parts.extend((text[cursor:match.start()], replace(match)))
        cursor = match.end()
    return "".join([*parts, text[cursor:]])
