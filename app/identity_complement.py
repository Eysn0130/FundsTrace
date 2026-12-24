"""Same-class own identity columns read row by row (I1; identity-column-complement-v2).

Maintainer ruling of 2026-12-10 04:07Z: 本方账号, 本端账号, 交易账号, 查询账号 and a
bare 账号 are one kind of column, the own account; 本方卡号, 本端卡号, 交易卡号,
查询卡号 and a bare 卡号 likewise the own card. A row whose own column is blank
takes the same row's value from another column of the same class, so a blank
own cell no longer leaves the row without an own identity.

Before this reading a query column (查询账号, 查询卡号) was the own one only when
the header had no own column at all and only one query column, and a query
column holding several values was no own account (F48); both were decided for
the whole header. Now, for a header of an ordinary table read by the structure
reading (and for the registered uniform bank query-feedback families,
table_import.IDENTITY_FAMILY_PROFILES) that has two or more own columns, a
query column or a near-end column, every column of a class is registered
with a tier:

======  ===================================  ===========  ==================
class   tier 1                               tier 2       tier 3
======  ===================================  ===========  ==================
account 本方, 本端, 交易, 客户账号 and alike     查询账号      bare 账号, 帐号, 账户
card    本方卡号, 本端卡号, 交易卡号             查询卡号      bare 卡号
======  ===================================  ===========  ==================

Row reading (table_import._ranked_identity, advisor review of the I1 design):

- the highest tier present in the header is read as before; a lower tier only
  fills a row whose higher tiers are all blank (H1);
- two different values in one tier, or in tiers 2 and 3 of a row without a
  tier 1 value, are read under the closest heading and mark the row
  (``identity_conflict``) since table-structure-reading-v12 (F85, user ruling
  of 2026-12-24); before, they held it (``conflicting_field``). A lower tier
  differing from the value taken only marks the row; values compare by their letters-and-digits key, or
  by their text where either has none (B3);
- an all-zero, masked or scientific-notation number is no value: it is not
  taken, holds no lower tier back and marks the row (review of 95d5c5bb, B-1);
- a payment-institution layout keeps its own reading (B2): a 支付账号 column
  always, merchant fields (商户名称, 商户号 ...) only where the table has no
  counterparty account column; there a header naming a merchant or
  terminal (商户, 终端) lets tier 2 and 3 mark a row, never fill it. Since
  table-structure-reading-v12 this holds for a bare column only: 查询账号 and
  查询卡号 are the own ones by their heading, whatever merchant or terminal
  number a row writes, unless the table has a wallet account column. A header
  with a counterparty name but no counterparty account lets a bare column mark
  a row, never fill it (M2); a two-ended table (payer and payee columns)
  keeps its reading (M6);
- an own account stated above the header or in the file or sheet name fills
  a row whose class columns are all blank, and marks a row it differs from
  (M1);
- only a tier 1 card is recorded as the row's own card, and not on a marked
  row, so a card a lower tier names never becomes a case-wide card alias (B1).

Layout and mapping (reviews of 354e90df and 48caec55):

- first-tier account and card columns alone keep the reported-endpoint layout
  (table-v158), read by tier inside it; a query, bare or near-end column
  leaves it for the ordinary layout;
- a header whose own class names repeat (本方账号 written twice) is read by
  the former reading as a whole: a repeated heading proves no owner;
- a mapping naming the column the preview shows for a field keeps the tiers;
  an explicit remap of self_account or self_card to any other column (of
  either class) reads single columns as the former reading did: the mapped
  column, and the other field's shown column unless it is a query column;
- marks are counted per accepted row while parsing (QUESTION_COUNTS) and
  summed over an archive's members.

The reading is versioned on the prepared session (``RECEIPT_KEY`` through the
import gate, services.imports._READING_GATES) like the long-number reading. A
source records it (``RECEIPT_KEY``) when its header had a column this reading
reads otherwise (``AFFECTED``, computed from headers only). The import gate
never re-reads a committed source; after an upgrade the automatic re-read
(services.upgrade_reread, generation 6, projection corrected at generation 17) reads retained originals by this
reading, and the user may revert it.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import json

LEGACY_POLICY = "identity-column-complement-v1"
POLICY = "identity-column-complement-v2"
SESSION_KEY = "_identity_column_complement"
RECEIPT_KEY = "identity_complement"
VERSION = 2
REPREVIEW = "identity_complement_repreview"
REPREVIEW_MESSAGE = ("本方账号、卡号同类列（本方、本端、查询、不带角色的账号或卡号）的读法已更新，"
                     "旧预览中的行现在读法不同。请按同一原件重新预览后确认。")
LABEL = "本方账号、卡号同类列的读法"
BASIS = "same_class_identity"
# Record details (table_import.DETAILS_FIELDS).
COLUMNS_FIELD = "identity_columns"
CONFLICT_FIELD = "identity_conflict"
BALANCE_FIELD = "identity_balance_question"
# Counted marks of a parsed plan ({detail field: counted rows}), kept with the
# plan so a summary never reads a staged journal again to count them.
QUESTION_COUNTS = "_identity_question_counts"
# Set on a parsed plan: read with this reading on, and a header it reads otherwise.
PLAN_FLAG = "_identity_complement_read"
AFFECTED = "_identity_complement_affected"
# Balance alert thresholds (to be ruled; design section 3).
ALERT_MIN_ROWS = 20
ALERT_FLOOR = "0.5"  # the whole reading must close at least this share
ALERT_GAP = "0.2"
ALERT_MAX_ROWS = 1_000_000

_VERSION = ContextVar("identity_complement_version", default=VERSION)
_USED = ContextVar("identity_complement_used", default=None)


def saved(value):
    return value if type(value) is int and value in (1, VERSION) else 0


def version():
    return _VERSION.get()


@contextmanager
def reading(enabled):
    """Apply this reading (or, off, the former reading) to the parse inside the block.

    None keeps the reading of the enclosing block, so a nested parse never
    turns it back on by default.
    """
    if enabled is None:
        yield
        return
    token = _VERSION.set(VERSION if enabled is True else saved(enabled))
    try:
        yield
    finally:
        _VERSION.reset(token)


def active():
    return bool(version())


@contextmanager
def recording():
    """Collect whether a parse inside the block met a header this reading reads otherwise."""
    outer, holder = _USED.get(), [False]
    token = _USED.set(holder)
    try:
        yield holder
    finally:
        _USED.reset(token)
        if outer is not None and holder[0]:
            outer[0] = True


def mark_used():
    holder = _USED.get()
    if holder is not None:
        holder[0] = True


def applies(plan):
    """Whether the reading read a header it reads otherwise (from headers only)."""
    return bool((plan or {}).get(AFFECTED))


def readings_of(plan):
    """The receipt of a plan this reading read where it applies."""
    recorded = (plan or {}).get(PLAN_FLAG)
    if not recorded or not applies(plan):
        return {}
    return {RECEIPT_KEY: POLICY if recorded == VERSION else LEGACY_POLICY}


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
