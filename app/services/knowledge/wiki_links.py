"""Preserve code examples when resolving links, projecting revisions and exporting Markdown."""
import re
import subprocess

from . import paths
from .engine import NO_WINDOW, clean_env

_PATTERN = re.compile(r"\[\[([^\[\]\r\n]+)\]\]")


def links(text, *, allow_helper=True):
    matches = list(_PATTERN.finditer(text))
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


def _label(match):
    return re.split(r"\\?\|", match[1])[-1].strip().rpartition("/")[2] if "|" not in match[1] else re.split(r"\\?\|", match[1])[-1].strip()


def without_broken(text):
    """The text with every link that is not closed or not opened properly turned into its words. Code stays as it is."""
    if "[[" not in text and "]]" not in text:
        return text
    parts = re.split(r"(^(?:```|~~~).*?^(?:```|~~~)[^\n]*$|(`+)(?!`).*?(?<!`)\2(?!`))", text, flags=re.S | re.M)
    for n in range(0, len(parts), 3):
        part = re.sub(r"(?<!\\)\[\[([^\[\]\r\n]+)\](?!\])", _label, parts[n])
        part = re.sub(r"(?<![\[\\])\[([^\[\]\r\n|]+\|[^\[\]\r\n]+)\]\]", _label, part)
        part = re.sub(r"(?<!\\)\[\[([^\[\]\r\n]+)$", _label, part, flags=re.M)
        parts[n] = re.sub(r"(?<!\\)\[\[(?![^\[\]\r\n]+\]\])", "", part)
    return "".join(part for n, part in enumerate(parts) if n % 3 != 2)


def rewrite(text, replace, *, allow_helper=True):
    parts, cursor = [], 0
    for match in links(text, allow_helper=allow_helper):
        parts.extend((text[cursor:match.start()], replace(match)))
        cursor = match.end()
    return "".join([*parts, text[cursor:]])
