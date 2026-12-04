"""What a counterparty cell states when it names no account.

The one list of placeholder words (F14): ``--``, ``/``, ``无``, all zeros and
other filled cells without a letter or digit say "no counterparty was given".
They are no account, no identity, no graph node and no tracing hop; the
original cell stays readable (``raw_*_account``, ``*_display_account``).
Identity (``evidence_resolution``), the effective projection (``db``) and so
the graph, tracing and the two-ledger same-transfer rule all read this module.

A record whose counterparty is absent ends at its own account; one that names
only a counterparty's name ends at a name leaf under its own account (F37).
Neither is an account: a leaf key is a display key for one own account and one
name, never an identifier written to the facts.
"""
import hashlib

# Words some ledgers print for an absent counterparty, compared after trimming
# spaces, ignoring ASCII case.
WORDS = ("无", "無", "null", "none", "nan", "n/a")
_SPACE = " \t\r\n\f\v 　"
_ZEROS = "0０"
_SQL_SPACE = r" \t\r\n\f\v\x{a0}\x{3000}"


def is_placeholder(value):
    """True when a cell is filled but names no counterparty."""
    if not isinstance(value, str):
        return False
    text = "".join(character for character in value if character not in _SPACE)
    return bool(text) and (all(character in _ZEROS for character in text)
                           or value.strip(_SPACE).casefold() in WORDS
                           or not any(character.isalnum() for character in text))


def sql_is_placeholder(expression):
    """The SQL twin of ``is_placeholder`` for a VARCHAR expression (one RE2 match)."""
    space = f"[{_SQL_SPACE}]"
    words = "|".join(WORDS)
    pattern = (f"{space}*(?:[{_ZEROS}][{_ZEROS}{_SQL_SPACE}]*|(?i:{words})"
               rf"|[^\pL\pN]*[^\pL\pN{_SQL_SPACE}][^\pL\pN]*){space}*")
    return f"regexp_full_match(coalesce({expression},''),'{pattern}')"


def given(value):
    """A counterparty value that names something: not blank, not a placeholder."""
    return isinstance(value, str) and bool(value.strip(_SPACE)) and not is_placeholder(value)


def sql_given(expression):
    return f"(coalesce(trim({expression}),'')<>'' and not {sql_is_placeholder(expression)})"


# ---------------- terminals of an own account (F37) ----------------

LEAF_PREFIX = "ftn_"


def leaf_name(name):
    """A leaf's name: the cell without the spaces SQL ``trim`` removes."""
    return name.strip(" ")


def leaf_key(own_account, name):
    """The graph key of a counterparty known by name only, under one own account."""
    return LEAF_PREFIX + hashlib.sha256(f"{own_account}\x1f{leaf_name(name)}".encode()).hexdigest()[:32]


def sql_leaf_key(own_expression, name_expression):
    return f"('{LEAF_PREFIX}'||substr(sha256({own_expression}||chr(31)||trim({name_expression})),1,32))"


# A record with no counterparty is grouped by what its own summary says. The
# group only labels an exact subtotal on the own node; money stays per record.
TERMINAL_KINDS = (
    ("cash", ("取现", "取款", "存现", "现金", "ATM", "atm")),
    ("fee", ("手续费", "服务费", "年费", "工本费", "管理费", "短信费", "费用", "扣费")),
    ("interest", ("利息", "结息")),
)


def sql_terminal_kind(summary_expression, channel_expression):
    text = f"(coalesce({summary_expression},'')||' '||coalesce({channel_expression},''))"
    cases = " ".join(
        "when " + " or ".join(f"contains({text},'{word}')" for word in words) + f" then '{kind}'"
        for kind, words in TERMINAL_KINDS)
    return f"case {cases} else 'other' end"
