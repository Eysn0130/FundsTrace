"""Preserve code examples when resolving links, projecting revisions and exporting Markdown."""
from pathlib import Path
import re
import subprocess

from runtime import NODE, ROOT, clean_env

_PATTERN = re.compile(r"\[\[([^\[\]\r\n]+)\]\]")


def links(text):
    matches = list(_PATTERN.finditer(text))
    if not matches or not any(x in text for x in ("\x60", "~~~", "\t", "    ", "\\[[")):
        return matches
    # Lezer is already pinned by CodeMirror. Ask for flags in match order,
    # avoiding UTF-16/code point offset disagreements for non-BMP text.
    result = subprocess.run([NODE, Path(__file__).parent / "web/link-mask.mjs"],
                            input=text.encode("utf8"), cwd=ROOT, env=clean_env(ROOT / "scratch"),
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    mask = result.stdout
    if result.returncode or len(mask) != len(matches) or mask.strip(b"01"):
        raise ValueError("无法核对 Markdown 中的双链位置，请保留草稿。")
    return [m for m, flag in zip(matches, mask) if flag == ord("1")]


def rewrite(text, replace):
    parts, cursor = [], 0
    for match in links(text):
        parts.extend((text[cursor:match.start()], replace(match)))
        cursor = match.end()
    return "".join([*parts, text[cursor:]])
