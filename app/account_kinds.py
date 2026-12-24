"""What a case's account material says an account holds: money held, or money owed.

An account material (开户信息, 账户信息) lists accounts with their kind: 账户类型,
卡种, 子账户类别. A deposit's balance falls with a payment out, a credit card's
rises, so only the kind says how a balance reads a written flag
(table_amount_sign.flagged_books). The material's rows keep their reading in
FIELD, with their original position; a ledger is looked up by its own account,
then by its card. Two materials that disagree about a number are a
contradiction, never a majority.

The material may stand in the same file as the ledgers, in another file of the
case, or arrive later. A parse reads the kinds it is given (``reading``) and
reports the ledgers that asked (``Reading.asked``); the receipt freezes both
(REQUEST_KEY), so a frozen session is read alike for ever, and a ledger whose
kind has changed since is found (``stale``) and its original read again.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import csv
import io
import json
import re
import unicodedata
import zipfile
import zlib

from .account_keys import spelling_key

HELD, OWED, CONFLICT = "held", "owed", "conflict"
KINDS = frozenset((HELD, OWED, CONFLICT))
# The detail an account material's row carries: {"kind", "accounts", "cards",
# "column", "heading", "raw"}; the one a ledger's row carries, which cites it.
FIELD = "reported_account_kind"
BASIS_FIELD = "account_kind_basis"
REQUEST_KEY = "_account_kinds"
POLICY = "account-kinds-v1"

_ACCOUNT = frozenset(("账号", "本方账号", "查询账号", "交易账号", "开户账号", "银行账号", "客户账号", "账户号", "账户号码", "账号或卡号",
                      "账号/卡号", "账卡号", "账户或卡号"))
_CHILD = frozenset(("子账户账号", "子账号", "子账户号"))
_CARD = frozenset(("卡号", "本方卡号", "查询卡号", "银行卡号", "交易卡号", "账号对应卡号"))
_KIND = frozenset(("账户类型", "账户类别", "账户性质", "账户种类", "账号类型", "账号类别", "卡种", "卡种类", "卡类型",
                   "卡类别", "卡片类型", "卡片种类", "银行卡类型", "银行卡种类", "存款种类", "存款类型",
                   "子账户类别", "子账户类型"))
# A value names one kind plainly, or none: 借贷合一卡 names neither.
_OWED = re.compile(r"信用卡|贷记卡|准贷记|透支户|贷款(?:账?户|账号)?$|credit\s*card", re.I)
_HELD = re.compile(r"借记卡|储蓄|活期|定期|存款|存折|存单|(?:[ⅠⅡⅢ]|I{1,3}|[一二三123])类(?:账?户|卡)|debit\s*card", re.I)
_NEITHER = re.compile(r"借贷|非|不含|不是|未|除外|担保|还款|储蓄银行|关联|绑定")


def _heading(value):
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or ""))
    return re.sub(r"\([^()]*\)$", "", text).replace("帐", "账")


def kind_of(value):
    """HELD, OWED or None for one cell of a kind column."""
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value or "")).strip()
    if not text or _NEITHER.search(text):
        return None
    owed, held = bool(_OWED.search(text)), bool(_HELD.search(text))
    return None if owed == held else OWED if owed else HELD


def columns(headers):
    """(account, card, kind column indexes) of an account material's header, or None.

    In a table of sub-accounts the kind is the sub-account's own.
    """
    names = [_heading(name) for name in headers]
    kinds = [index for index, name in enumerate(names) if name in _KIND]
    children = [index for index, name in enumerate(names) if name in _CHILD]
    accounts = children or [index for index, name in enumerate(names) if name in _ACCOUNT]
    cards = [] if children else [index for index, name in enumerate(names) if name in _CARD]
    return (accounts, cards, kinds) if kinds and (accounts or cards) else None


def row_detail(headers, cells, found):
    """The FIELD value of one material row, or None: it names no account or no plain kind."""
    if not found or len(cells) != len(headers):
        return None
    accounts, cards, kinds = found
    said = [(kind, index) for index in kinds if (kind := kind_of(cells[index]))]
    numbers = [sorted({key for index in group if (key := spelling_key(cells[index])) and key.strip("0")})
               for group in (accounts, cards)]
    if not said or not any(numbers):
        return None
    index = said[0][1]
    return json.dumps({"kind": said[0][0] if len({kind for kind, _ in said}) == 1 else CONFLICT,
                       "accounts": numbers[0], "cards": numbers[1], "column": index + 1,
                       "heading": headers[index].strip()[:64], "raw": cells[index].strip()[:64]},
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def valid_detail(value):
    """Whether a FIELD value is one this module writes (case packages)."""
    try:
        item = json.loads(value)
    except (TypeError, ValueError):
        return False
    return (isinstance(item, dict) and set(item) == {"kind", "accounts", "cards", "column", "heading", "raw"}
            and item["kind"] in KINDS and type(item["column"]) is int and item["column"] > 0
            and all(isinstance(item[name], str) for name in ("heading", "raw"))
            and all(isinstance(item[name], list) and all(isinstance(number, str) and spelling_key(number) == number
                                                         for number in item[name]) for name in ("accounts", "cards"))
            and bool(item["accounts"] or item["cards"]))


def _merge(kinds, detail, place):
    item = json.loads(detail)
    cite = f"{place}第 {item['column']} 列「{item['heading']}：{item['raw']}」"
    for role, numbers in (("account", item["accounts"]), ("card", item["cards"])):
        for number in numbers:
            known = kinds.setdefault(number, {})
            # A number that is an account in one row and a card in another keeps both; its own role is read first.
            old = known.get(role)
            if old is None:
                known[role] = [item["kind"], cite]
            elif old[0] != item["kind"] and old[0] != CONFLICT:
                known[role] = [CONFLICT, f"{old[1]}与{cite}"[:300]]


# A material's rows are auxiliary, or unresolved where no reader knows its other columns.
_MATERIAL = ("auxiliary", "unresolved")


def of_plan(plan):
    """{number: {role: [kind, citation]}} the plan's own account materials state."""
    from .import_staging import StagedSequence
    kinds, records = {}, plan.get("records") or ()
    staged = isinstance(records, StagedSequence)
    for disposition in _MATERIAL:
        for record in records.select(disposition=disposition) if staged else records:
            if record["disposition"] == disposition and (detail := record["details"].get(FIELD)):
                _merge(kinds, detail, f"{record['member_path']} 第 {record['source_row']} 行")
    return kinds


def registered(case_id, excluded=()):
    """The same of the case's active sources, but those ``excluded`` (a re-read replaces them)."""
    if case_id is None:
        return {}
    from . import db
    from .table_cancellation_links import active_support_sql
    kinds = {}
    for row in db.q_raw(f"""
            select p.filename, r.member_path, r.source_row, json_extract_string(r.details_json,'$.{FIELD}') detail
            from import_records r join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
            where r.case_id=? and r.disposition in ('auxiliary','unresolved') and contains(r.details_json,'"{FIELD}"')
              and r.source_id not in (select unnest(?::varchar[])) and {active_support_sql('p')}
            order by p.imported_at, p.source_id, r.record_no""", [case_id, list(excluded)]):
        name = row["filename"] if row["member_path"] == "table.csv" else f"{row['filename']}/{row['member_path']}"
        _merge(kinds, row["detail"], f"{name} 第 {row['source_row']} 行")
    return kinds


def merged(*parts):
    """Several of these as one: two that disagree about a number make a contradiction."""
    result = {}
    for part in parts:
        for number, roles in (part or {}).items():
            known = result.setdefault(number, {})
            for role, (kind, cite) in roles.items():
                old = known.get(role)
                if old is None:
                    known[role] = [kind, cite]
                elif old[0] != kind and old[0] != CONFLICT:
                    known[role] = [CONFLICT, f"{old[1]}与{cite}"[:300]]
    return result


def lookup(kinds, own, card=""):
    """(kind, citation) of a ledger's own account, else of its card; (None, "") when nothing is stated.

    A card may carry several accounts of different kinds, so beside an account
    the material does not list it can only say money is owed. Where the own
    account is written as the card's number, the card is the account.
    """
    if not kinds:
        return None, ""
    if roles := kinds.get(spelling_key(own) or ""):
        return tuple(roles.get("account") or roles["card"])
    if (roles := kinds.get(spelling_key(card) or "")) and roles.get("card") and roles["card"][0] == OWED:
        return tuple(roles["card"])
    return None, ""


class Reading:
    """The kinds one parse reads, and the ledgers that asked for theirs."""

    def __init__(self, kinds=None):
        self.kinds = kinds or {}
        # {(own account, card): [kind read, whether money held would read it otherwise]}
        self.asked = {}
        self._found = {}

    def lookup(self, own, card=""):
        if (found := self._found.get((own, card))) is None:
            found = self._found[own, card] = lookup(self.kinds, own, card)
        return found

    def ask(self, own, card, kind, turns):
        entry = self.asked.setdefault((own, card), [kind, False])
        entry[1] = entry[1] or turns

    def changed(self, kinds):
        """Whether any ledger that asked reads another kind among ``kinds``."""
        return any(_matters(kind, lookup(kinds, own, card)[0], turns) for (own, card), (kind, turns) in self.asked.items())

    def receipt(self):
        """What the session freezes: the kinds its ledgers read, and every ledger that asked."""
        if not self.asked:
            return None
        used = {}
        for (own, card), (kind, _) in self.asked.items():
            for number in (own, card) if kind else ():
                if (key := spelling_key(number)) in self.kinds:
                    used[key] = self.kinds[key]
        return {"policy": POLICY, "kinds": used,
                "asked": [[own, card, kind, turns] for (own, card), (kind, turns) in sorted(self.asked.items())]}


def _matters(before, after, turns):
    """Money owed and a contradiction always read a ledger their own way; money held only where it turns its flags."""
    return before != after and (turns or bool({before, after} - {None, HELD}))


_ACTIVE = ContextVar("account_kinds", default=None)


@contextmanager
def reading(kinds):
    """Read by these kinds; yields the Reading."""
    token = _ACTIVE.set(found := Reading(kinds))
    try:
        yield found
    finally:
        _ACTIVE.reset(token)


def active():
    return _ACTIVE.get() or Reading()


def frozen(request):
    """The kinds a saved session was read by."""
    receipt = request.get(REQUEST_KEY) if isinstance(request, dict) else None
    return receipt["kinds"] if isinstance(receipt, dict) else {}


def stale(request, kinds):
    """Whether a saved session has a ledger the case's present kinds read otherwise."""
    receipt = request.get(REQUEST_KEY) if isinstance(request, dict) else None
    return isinstance(receipt, dict) and any(
        _matters(kind, lookup(kinds, own, card)[0], turns) for own, card, kind, turns in receipt["asked"])


# A look ahead reads no member larger than this: no list of accounts is.
_AHEAD_BYTES = 16 * 1024 * 1024


def stated_in_archive(source):
    """The kinds the CSV account materials of a ZIP state, read before its ledgers.

    A look ahead that saves a large archive its second parse, nested ZIPs
    included. What it does not read (a workbook, a large or damaged member) is
    left to the parse, which finds every material and reads the ledgers again
    where one of them matters.
    """
    kinds = {}

    def visit(stream, prefix, depth):
        with zipfile.ZipFile(stream) as archive:
            for info in archive.infolist():
                name = info.orig_filename
                suffix = name.rsplit(".", 1)[-1].lower()
                if (info.is_dir() or info.flag_bits & 1 or info.file_size > _AHEAD_BYTES
                        or suffix not in ("csv", "txt", "tsv", "zip")):
                    continue
                path = f"{prefix}/{name}" if prefix else name
                with archive.open(info) as member:
                    head = member.read(8192)
                    if suffix != "zip" and not _rows(head, whole=False) or suffix == "zip" and depth >= 4:
                        continue
                    payload = head + member.read(_AHEAD_BYTES)
                if suffix == "zip":
                    visit(io.BytesIO(payload), path, depth + 1)
                    continue
                headers, *rows = _rows(payload) or [[]]
                found = columns(headers)
                for number, cells in enumerate(rows, 2):
                    if detail := row_detail(headers, cells, found):
                        _merge(kinds, detail, f"{path} 第 {number} 行")
    try:
        visit(source, "", 0)
    except (OSError, ValueError, RuntimeError, NotImplementedError, EOFError, csv.Error, zipfile.BadZipFile, zlib.error):
        pass  # Only a look ahead: the parse reads the archive itself and reports what is wrong with it.
    finally:
        source.seek(0)
    return kinds


def _rows(payload, whole=True):
    """The rows of an account material CSV (its first line alone unless ``whole``), or none."""
    for encoding in (("utf-16",) if payload.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "gb18030")):
        try:
            text = payload.decode(encoding, errors="strict" if whole else "ignore")
        except UnicodeDecodeError:
            continue
        if not whole:
            text = text.split("\n", 1)[0]
            if encoding == "utf-8-sig" and not re.search(r"[账帐卡]", text):
                continue
        for delimiter in ",\t":
            rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
            if rows and columns(rows[0]):
                return rows
    return []
