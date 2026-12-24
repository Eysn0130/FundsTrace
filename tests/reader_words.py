"""Every word and a few samples of every pattern the reading modules know.

Collected from the program itself, so a trigger added to a reading rule joins
the sweeps that use these words (tests/test_no_cell_changes_another_column.py)
without anybody remembering to list it.
"""
import ast
from functools import cache
import importlib
from pathlib import Path
import random
import re
from re import _parser

import app

PREFIXES = ("table_", "source_", "unit_", "retained", "importer", "money", "long_", "reported", "account_i", "identity",
            "posting", "import_v", "import_b", "transaction", "time_", "mirror_pairs", "same_side", "event_res", "feedback",
            "client", "balance", "bank_", "sheet_")
_CJK = re.compile(r"[\u4e00-\u9fff]")
_SYNTAX = re.compile(r"[\\\[\]|?*{}^$\n]")


def _sample(tokens, pick):
    """One text a parsed pattern matches; look-around and references are left out."""
    text = []
    for operator, value in tokens:
        name = str(operator)
        if name == "LITERAL":
            text.append(chr(value))
        elif name in ("ANY", "NOT_LITERAL"):
            text.append("某")
        elif name == "IN":
            kinds = [item for item in value if str(item[0]) != "NEGATE"]
            if len(kinds) != len(value):
                text.append("甲")
                continue
            kind, content = pick.choice(kinds)
            text.append({"LITERAL": lambda: chr(content), "RANGE": lambda: chr(pick.randint(content[0], min(content[1], content[0] + 20))),
                         }.get(str(kind), lambda: " " if "SPACE" in str(content) else "5")())
        elif name == "BRANCH":
            text.append(_sample(pick.choice(value[1]), pick))
        elif name == "SUBPATTERN":
            text.append(_sample(value[3], pick))
        elif name == "ATOMIC_GROUP":
            text.append(_sample(value, pick))
        elif name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            low, high, repeated = value
            text.extend(_sample(repeated, pick) for _ in range(pick.randint(low, min(high, low + 1))))
    return "".join(text)


@cache
def reader_words():
    """The words, sorted; the samples of a pattern are the same in every run."""
    pick, words = random.Random(7), set()
    for path in sorted(Path(app.__file__).parent.glob("*.py")):
        if not path.name.startswith(PREFIXES):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and 1 < len(node.value) <= 24
                    and _CJK.search(node.value) and not _SYNTAX.search(node.value)):
                words.add(node.value.strip())
        module = importlib.import_module("app." + path.stem)
        for _name, pattern in sorted((name, value) for name, value in vars(module).items()
                                     if isinstance(value, re.Pattern) and isinstance(value.pattern, str)):
            tokens = _parser.parse(pattern.pattern, pattern.flags & ~re.DEBUG & ~re.UNICODE)
            words.update(filter(None, (_sample(tokens, pick).strip() for _ in range(12))))
    return tuple(sorted(word for word in words if len(word) < 80 and not set(word) & set("\x00\r\n\",")))
