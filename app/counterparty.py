"""What a counterparty cell states when it names no account.

The one placeholder vocabulary (F14): a filled cell says "no counterparty was
given" when, once whitespace, separators, brackets and every other character
that is no letter or digit are removed, nothing is left, only zeros are left
(``--``, ``/``, ``0000000000``, ``000-000-000``, ``0.00``), or one of
``WORDS`` is left (``无``, ``暂无``, ``N/A`` ...), or when it is the ``\\N`` a
database export writes for an empty field (``export_null``). Such a cell is no account, no
identity, no graph node and no tracing hop; the original cell stays readable
(``raw_*_account``, ``*_display_account``). Identity (``evidence_resolution``),
the effective projection (``db``) and so the graph, tracing and the two-ledger
same-transfer rule all read this module.

A record whose counterparty is absent ends at its own account; one that names
only a counterparty's name ends at a name leaf under its own account (F37).
Neither is an account: a leaf key is a display key for one own account and one
name, never an identifier written to the facts.
"""
import hashlib

# Words for an absent counterparty, compared on the letters and digits left,
# ignoring ASCII case: the ruled list, and none/nan/無 identity already read so.
WORDS = ("无", "暂无", "空", "无无", "不详", "未知", "na", "null", "無", "none", "nan")
_SPACE = " \t\r\n\f\v\u00a0\u3000"
_ZEROS = "0０"
_SQL_SPACE = r" \t\r\n\f\v\x{a0}\x{3000}"


# What a database export (MySQL, Hive) writes for a field that holds nothing. The letters left of it are a plain N,
# which may be a name or a code, so the cell is compared whole.
EXPORT_NULL = "\\N"


def export_null(value):
    """Whether a cell is the literal ``\\N`` of a database export: an empty field, in any column."""
    return isinstance(value, str) and value.strip(_SPACE) == EXPORT_NULL


def _core(value):
    return "".join(character for character in value if character.isalnum())


# A name column may hold a real name NA, Na or N.A.: there only N/A itself is
# the placeholder (L2). Account columns read the whole list.
NAME_WORDS = tuple(word for word in WORDS if word != "na")


def is_placeholder(value, *, name=False):
    """True when a cell is filled but names no counterparty (``name``: a name column)."""
    if not isinstance(value, str) or not value.strip(_SPACE):
        return False
    if export_null(value):
        return True
    core = _core(value)
    if name and core.casefold() == "na":
        return "".join(character for character in value if character not in _SPACE).casefold() == "n/a"
    return all(character in _ZEROS for character in core) or core.casefold() in WORDS


def sql_is_placeholder(expression, *, name=False):
    """The SQL twin of ``is_placeholder`` for a VARCHAR expression."""
    words = "|".join(NAME_WORDS if name else WORDS)
    value = f"coalesce({expression},'')"
    null = rf" or regexp_full_match({value},'[{_SQL_SPACE}]*\\N[{_SQL_SPACE}]*')"
    slash = rf" or regexp_full_match({value},'[{_SQL_SPACE}]*(?i:n)[{_SQL_SPACE}]*/[{_SQL_SPACE}]*(?i:a)[{_SQL_SPACE}]*')" if name else ""
    return (rf"(regexp_matches({value},'[^{_SQL_SPACE}]')"
            rf" and (regexp_full_match(regexp_replace({value},'[^\pL\pN]','','g'),'(?i:[{_ZEROS}]*|{words})'){slash}{null}))")


def given(value, *, name=False):
    """A counterparty value that names something: not blank, not a placeholder."""
    return isinstance(value, str) and bool(value.strip(_SPACE)) and not is_placeholder(value, name=name)


def sql_given(expression, *, name=False):
    return f"(coalesce(trim({expression}),'')<>'' and not {sql_is_placeholder(expression, name=name)})"


# Whether record ``{0}`` repeats a payment another record of its own account's ledger states: a reader of one ledger
# leaves it out. One whose payment another account's record is counted by stands (``same_side_own_prints``).
SQL_REPEATED_IN_LEDGER = """exists(select 1 from same_side_folds ss where ss.case_id={0}.case_id and ss.flow_id={0}.id
    and ss.kept_id<>{0}.id and not exists(select 1 from same_side_own_prints op where op.case_id=ss.case_id and op.flow_id=ss.flow_id))"""


# A record of the effective projection (alias ``f``) the canvas can draw: an
# endpoint it names (a placeholder names none), or a source posting of a named
# own account. Placeholders at both ends leave nothing to draw (B1).
SQL_DRAWABLE = """(coalesce(f.payer_account,'')<>'' or coalesce(f.payee_account,'')<>''
    or coalesce(f.own_transfer,'')='unknown'
    or exists(select 1 from source_ledger_index l where l.case_id=f.case_id and l.flow_id=f.id
              and coalesce(f.self_account,'')<>''))"""


# ---------------- terminals of an own account (F37) ----------------

LEAF_PREFIX = "ftn_"


def leaf_name(name):
    """A leaf's name: the cell without the spaces SQL ``trim`` removes."""
    return name.strip(" ")


def leaf_source(source):
    """The graph's rows with a name-only counterparty keyed by its leaf (own account + name). A move inside one
    account (own_transfers) has no counterparty, whatever name its cell bears."""
    def side(blank, own, name):
        return (f"case when coalesce(f.{blank},'')='' and coalesce(f.{own},'')<>'' and f.own_transfer is null and {sql_given('f.' + name, name=True)}"
                f" then {sql_leaf_key('f.' + own, 'f.' + name)} else f.{blank} end as {blank}")
    return (f"select f.* replace({side('payer_account', 'payee_account', 'payer_name')},"
            f"{side('payee_account', 'payer_account', 'payee_name')}) from ({source}) f")


def leaf_key(own_account, name):
    """The graph key of a counterparty known by name only, under one own account."""
    return LEAF_PREFIX + hashlib.sha256(f"{own_account}\x1f{leaf_name(name)}".encode()).hexdigest()[:32]


def sql_leaf_key(own_expression, name_expression):
    return f"('{LEAF_PREFIX}'||substr(sha256({own_expression}||chr(31)||trim({name_expression})),1,32))"


# A record with no counterparty is grouped by the kind the bank itself gave the
# posting: its transaction type or channel column. A summary or remark is often
# typed by the payer (a transfer noted 取现金 is no withdrawal), so it groups
# nothing on its own; it only settles what a cash machine, which also makes
# transfers, was used for. Everything else is a record without a counterparty.
# The group only labels an exact subtotal on the own node; money stays per record.
TERMINAL_KINDS = (
    # A charge for a withdrawal is a charge, so charges are read first.
    ("fee", ("手续费", "服务费", "年费", "工本费", "管理费", "短信费", "费用", "扣费")),
    ("interest", ("利息", "结息")),
    ("cash", ("取现", "取款", "存现", "现金")),
)
# Subtotal lines on an own node, in display order (F37).
TERMINAL_LABELS = {("cash", "out"): "取现", ("cash", "in"): "存现", ("fee", "out"): "费用", ("fee", "in"): "费用退回",
                   ("interest", "in"): "利息", ("interest", "out"): "利息支出",
                   ("own", "out"): "本人账户内划转·转出", ("own", "in"): "本人账户内划转·转入",
                   ("own", "unknown"): "本人账户内划转·收付未定",
                   ("other", "out"): "无对手方支出", ("other", "in"): "无对手方收入"}
_CASH_MACHINE = "(?i:ATM|CDM|CRS)|自助(?:设备|终端|柜员|银行|取|存)|自动柜员"
_CASH_WORDS = "取现|取款|存现|存款|现金"
# Money moved between accounts, products named after cash, and a posting that says it is not cash.
_NOT_CASH = "转账|转帐|轉賬|汇款|划转|还款|[非无]现金|现金(?:管理|分期|宝|红包|返|理财|增|添|贷)"
# What a machine charged or an account earned is not the cash it paid out.
_NOT_TAKEN = "费|費|息"
_NOT_FEE = "报销"


def sql_terminal_kind(summary_expression, channel_expression):
    summary, channel = f"coalesce({summary_expression},'')", f"coalesce({channel_expression},'')"
    cases = " ".join(
        "when (" + " or ".join(f"contains({channel},'{word}')" for word in words) + ")"
        + {"cash": f" and not regexp_matches({channel},'{_NOT_CASH}')",
           "fee": f" and not regexp_matches({channel},'{_NOT_FEE}')"}.get(kind, "") + f" then '{kind}'"
        for kind, words in TERMINAL_KINDS)
    said, never = f"{summary}||' '||{channel}", f"{_NOT_CASH}|{_NOT_TAKEN}"
    # Where the machine's own column says cash, no remark changes it; else the summary must say it.
    machine = f"when regexp_matches({channel},'{_CASH_MACHINE}') and " + " or ".join((
        f"(regexp_matches({channel},'{_CASH_WORDS}') and not regexp_matches({channel},'{never}')",
        f"regexp_matches({summary},'{_CASH_WORDS}') and not regexp_matches({said},'{never}'))")) + " then 'cash'"
    return f"case {cases} {machine} else 'other' end"


def terminal_records(source):
    """Records with no counterparty at all, with their own account and subtotal line.

    A move inside one account (own_transfers) is one, whatever name its
    counterparty cell bears; one that states no way stands on a line of its own."""
    absent = "case when coalesce(f.payer_account,'')='' then f.payer_name else f.payee_name end"
    kind = sql_terminal_kind('f.summary', 'f.channel')
    return f"""select f.*,coalesce(nullif(f.payer_account,''),nullif(f.payee_account,''),f.self_account) _terminal_own,
            case when f.own_transfer='unknown' then 'unknown' when coalesce(f.payer_account,'')<>'' then 'out' else 'in' end _terminal_direction,
            case when f.own_transfer='unknown' or f.own_transfer is not null and {kind}='other' then 'own' else {kind} end _terminal_kind
        from ({source}) f where f.own_transfer='unknown' or (coalesce(f.payer_account,'')='')<>(coalesce(f.payee_account,'')='')
          and (f.own_transfer is not null or not {sql_given(absent, name=True)})"""


# The mark between the parts of a name (阿里木·买买提), which every bank writes in its own way or not at all, and every space.
_NAME_MARKS = "·•・‧･.．" + "".join(map(chr, (*range(9, 14), *range(28, 33), 0x85, 0xa0, 0x1680, *range(0x2000, 0x200b), 0x2028, 0x2029,
                                            0x202f, 0x205f, 0x3000)))
_UNMARKED = str.maketrans("", "", _NAME_MARKS)


def unmarked(name):
    """A name without the marks and spaces within it, to compare it with another writing of it."""
    return (name or "").translate(_UNMARKED)


def sql_unmarked(expression):
    """``unmarked`` as SQL reads it, over the one list."""
    return f"translate(coalesce({expression},''),'{_NAME_MARKS}','')"
