"""Comparison keys for account numbers written in different ways (F15).

A table may write one number as ``6222 0000 3333 4444``, ``6222-0000-3333-4444``,
``'6222000033334444`` or ``="6222000033334444"``. These are one account: the
comparison key keeps only its letters and digits. The key never replaces the
stored value: rows, display and source lookup keep the original spelling.

Only spellings that actually meet in a case are joined: when two or more
spellings of one key occur, each is read as the key (``account_spellings``),
so nodes, pairs and traces see one account. A spelling alone keeps its own
form, so an ordinary number is never rewritten. The table is derived from the
flows and card columns of the case and is rebuilt with the mirror pairs.

Whole numbers of eight digits or more that are the same without spaces and
hyphens are one account, wherever they are split and whatever names stand
beside them (maintainer rule, 2026-12-03). Shorter numbers and those with
letters join only when they split the number at the same places, or one of
them is not split at all, and the names written with them do not conflict
(review of b57bdd9): SYN-A1-23 and SYN-A12-3 stay two accounts. Spellings of one key that do not
join may still be one account: ``account_spelling_matches`` links each to the
others, so a payment and a receipt written that way wait with a yellow dot.
"""
import re
import unicodedata
from collections import defaultdict
from decimal import Decimal
from functools import lru_cache
from itertools import product

from . import db

_WRAPPED = re.compile(r'^="(.*)"$', re.S)
_DECORATION = re.compile(r"[\s\-']")
# A number in groups of four or more parted by dots; one dot alone may be a decimal's.
_DOTTED = re.compile(r"[0-9]{4,}(\.[0-9]+){2,}")
_KEY = re.compile(r"[0-9A-Za-z]*[0-9][0-9A-Za-z]*")


def visible(value):
    """``value`` without the characters no reader sees: zero-width ones, byte order and direction marks, controls.
    A line break parts what stands before and after it, and stays."""
    if value.isprintable():
        return value
    return "".join(character for character in value
                   if character in "\r\n\v\f\x85" or unicodedata.category(character) not in ("Cc", "Cf"))


def _unwrapped(value):
    text = visible(unicodedata.normalize("NFKC", value)).strip()
    wrapped = _WRAPPED.match(text)
    return (wrapped.group(1) if wrapped else text).strip().strip("'")


_DECIMAL_TAIL = re.compile(r"([0-9]{6,})\.0+")


def without_decimals(text):
    """``(digits, whole)`` of an account number a program wrote as a decimal (6200990000000000001.0), else None.

    ``whole`` says that no digit can have been lost on the way: up to 15 digits,
    below 2**53 and not ending in 0 (long_number_reading), or a number that is
    no way to write a floating point one: neither its exact figures nor its
    first 15, 16 or 17 with noughts behind them."""
    found = _DECIMAL_TAIL.fullmatch(text)
    if found is None:
        return None
    digits, value = found[1], int(found[1])
    return digits, len(digits) <= 15 or value < 2 ** 53 and value % 10 != 0 or not (
        int(float(value)) == value or any(int(Decimal(form)) == value for form in (
            repr(float(value)), *(format(float(value), f".{places}e") for places in (14, 15, 16)))))


def spelling_key(value):
    """The letters-and-digits key of an account spelling, or None when it is not a plain number."""
    if not isinstance(value, str):
        return None
    text = _unwrapped(value)
    if (decimal := without_decimals(text)) and decimal[1]:
        text = decimal[0]
    key = _DECORATION.sub("", text.replace(".", "") if _DOTTED.fullmatch(text) else text)
    return key if key and _KEY.fullmatch(key) else None


def masked(value):
    """Whether ``value`` hides digits: asterisks, dots or a run of X, or an X or Y among digits alone."""
    text = _DECORATION.sub("", unicodedata.normalize("NFKC", value))
    return bool(re.search(r"[*×●•]|[xX]{2,}|…|\.{2,}|^[0-9]+([xXyY]+[0-9]+|[yY]{2,})$", text))


FULL_DIGITS = 8


@lru_cache(maxsize=65536)
def full_number(value):
    """The digits of a whole account number however it is split, else ``value`` as written."""
    key = spelling_key(value)
    return key if key is not None and _whole_digits(key) else value


def sql_full_number(expression):
    """``full_number`` in SQL, for the spellings tables use: blanks, hyphens, quotes, and a formula's sign around a number."""
    bare = f"""regexp_replace({expression},'[\\s\\pZ''"=-]','','g')"""
    # Nearly every number is digits alone and is left as it stands.
    return (f"case when not regexp_full_match({expression},'[0-9]*') and regexp_full_match({bare},'[0-9]{{{FULL_DIGITS},}}') "
            f"then {bare} else {expression} end")


# A bank may write the ledger of one currency as the account's number, the currency's code and a digit.
CURRENCY_CODES = frozenset(("CNY RMB CNH USD HKD EUR JPY GBP AUD CAD SGD NZD CHF KRW THB MYR MOP TWD RUB INR BRL ZAR AED SAR SEK "
                            "NOK DKK PLN CZK HUF TRY IDR PHP VND MXN ILS").split())
_CURRENCY_LEDGER = re.compile(r"([0-9]{%d,})([A-Z]{3})[0-9]" % FULL_DIGITS)


@lru_cache(maxsize=65536)
def currency_ledger(value):
    """``(number, account number)`` of a number written with a currency's code and a digit behind it, else None."""
    key = (spelling_key(value) or "").upper()
    found = _CURRENCY_LEDGER.fullmatch(key)
    return (key, found[1]) if found and found[2] in CURRENCY_CODES else None


_HIDDEN = re.compile(r"[*×●•#?]+|…+|\.{2,}|[xX]{2,}|(?<=[0-9])[xXyY]+(?=[0-9]|$)")
_FIGURE = re.compile(r"(?<![A-Za-z])([A-Za-z]{3})[0-9]$")
# What a cell shows of a number tells it from others by this many digits at least, and is no number beyond so many.
SHOWN_DIGITS, LONGEST_CELL = 4, 40


@lru_cache(maxsize=65536)
def written_number(value):
    """``(digits, currencies)`` an account cell shows, whatever else stands in it (a bank, a name, a mark, brackets, the
    code of a currency). Hidden digits are one ``*``. None where it shows fewer than ``SHOWN_DIGITS``, or zeros alone."""
    text = visible(unicodedata.normalize("NFKC", value)) if isinstance(value, str) else ""
    if (partial := partial_number(value)) and partial[0] == "damaged":
        return None
    # The zeros a number column puts behind the decimal sign, and the figure behind a currency's code, are none of the number.
    text = re.sub(r"(?<=[^\s.,])[.,]0+$", "", _unwrapped(text)) if text else ""
    bare = _FIGURE.sub(lambda found: found[1] if found[1].upper() in CURRENCY_CODES else found[0], _DECORATION.sub("", text))
    shown = re.sub(r"\*+", "*", re.sub(r"[^0-9*]", "", _HIDDEN.sub("*", bare)))
    if not SHOWN_DIGITS <= len(shown.replace("*", "")) <= LONGEST_CELL or not shown.strip("0*"):
        return None
    units = {currency_code(code) for code in re.findall(r"(?<![A-Z])[A-Z]{3}(?![A-Z])", f"{text} {bare}".upper()) if code in CURRENCY_CODES}
    return shown, frozenset(units)


def _shows(hidden, full):
    """Whether a number with hidden digits may be ``full``, or another with hidden digits: what each shows before the first
    hidden digit, but for zeros before it, and behind the last. A number too short to be the whole one may be its first or
    its last digits."""
    (head, tail), (start, end) = (((parts := text.split("*"))[0].lstrip("0"), parts[-1]) for text in (hidden, full))
    if "*" in full:
        return (start.startswith(head) or head.startswith(start)) and (end.endswith(tail) or tail.endswith(end))
    if len(start) >= len(head) + len(tail) + 2:
        return full.endswith(tail) and start.startswith(head)
    return bool(tail) and (full.endswith(tail) or tail.endswith(full)) or bool(head and start) and (start.startswith(head) or head.startswith(start))


def one_by_writing(values):
    """The pairs of different account cells that may write one number, by the digits they show (``written_number``): the same
    ones but for zeros before them, or those of one are the beginning or the end of the other's. So may digits hidden, or
    lost to scientific notation (``partial_number``). Two currencies named are two accounts. It proves nothing: -1, 01 or a
    last digit left out may as well be another account."""
    whole, hidden, damaged, units, forms = defaultdict(list), [], [], {}, defaultdict(set)
    for value in sorted(set(values)):
        if (number := written_number(value)) is not None:
            shown, units[value] = number
            if "*" in shown:
                hidden.append((value, shown))
            else:
                whole[shown].append(value)
        elif (partial := partial_number(value)) and partial[0] == "damaged":
            damaged.append((value, partial[2]))
    for shown in whole:
        for form in {shown, shown.lstrip("0")}:
            if len(form) >= SHOWN_DIGITS:
                forms[form].add(shown)
    found = set()
    for shown, cells in whole.items():
        near = {other for form in {shown, shown.lstrip("0")} for size in range(SHOWN_DIGITS, len(form) + 1)
                for part in (form[:size], form[-size:]) for other in forms.get(part, ())}
        found.update((min(pair), max(pair)) for other in near for pair in product(cells, whole[other]) if pair[0] != pair[1])
    for place, (one, shown) in enumerate(hidden):
        others = [value for full, cells in whole.items() if _shows(shown, full) for value in cells]
        others += [value for value, also in hidden[place + 1:] if _shows(shown, also)]
        found.update((min(one, other), max(one, other)) for other in others)
    for one, fits in damaged:
        found.update((min(one, other), max(one, other)) for full, cells in whole.items() if fits(full.lstrip("0")) for other in cells)
    return {(one, other) for one, other in found
            if not units.get(one) or not units.get(other) or units[one] & units[other]}


def currency_code(value):
    """A currency as a ledger is told apart by it: RMB is CNY."""
    return {"RMB": "CNY"}.get(value.upper(), value.upper())


def _whole_digits(key):
    return len(key) >= FULL_DIGITS and key.isascii() and key.isdigit()


def _splits(value):
    """Where a spelling splits its number: the count of letters and digits before each separator."""
    places, count = set(), 0
    for character in _unwrapped(value):
        if _DECORATION.fullmatch(character):
            places.add(count)
        else:
            count += 1
    return tuple(sorted(places))


def _spellings(case_id):
    """``{spelling: {name written with it}}`` for the account and card spellings of the case."""
    rows = db.q_raw("""select a raw,list(distinct n) filter (where coalesce(n,'')<>'') stated from (
            select payer_account a,trim(payer_name) n from flows where case_id=?
            union all select payee_account,trim(payee_name) from flows where case_id=?
            union all select self_account,trim(self_name) from flows where case_id=?
            -- And the numbers another print of a posting names for its other end.
            union all select account,"name" from counterparty_copies where case_id=? and held is null
            union all select own_card,null from flow_source_cards where case_id=?
            union all select own_account,null from flow_source_cards where case_id=?
            -- The numbers whose card or account the case has judged (evidence_resolution), by their key.
            union all select unnest([card,account]),null from card_accounts where case_id=? and account not like 'fte\\_%' escape '\\'
            -- A table with typed evidence reads a number in groups whole even where no row writes it plain.
            union all select account_number,null from resolution_entities where case_id=?)
        where coalesce(a,'')<>'' group by a""", [case_id] * 8)
    return {row["raw"]: set(row["stated"] or ()) for row in rows}


def _clusters(spellings):
    """The spellings of one key that join: ``[[spelling]]``, each list one account."""
    from .account_identity import _holder_conflict

    def fits(raw, cluster):
        # A common name cannot cancel a contradictory holder on either
        # spelling. Keep the existing overlap requirement for named pairs.
        return all((not names[raw] or not names[other] or names[raw] & names[other])
                   and not _holder_conflict(names[raw] | names[other]) for other in cluster)

    names = spellings
    split = defaultdict(list)
    for raw in sorted(names):
        split[_splits(raw)].append(raw)
    clusters = []
    for places in sorted(split):
        if places:
            mine = []
            for raw in split[places]:
                target = next((cluster for cluster in mine if fits(raw, cluster)), None)
                target.append(raw) if target is not None else mine.append([raw])
            clusters.extend(mine)
    plain = []
    for raw in split.get((), ()):
        targets = clusters if len(clusters) == 1 else []
        target = next((cluster for cluster in [*targets, *plain] if fits(raw, cluster)), None)
        target.append(raw) if target is not None else plain.append([raw])
    return clusters + [cluster for cluster in plain if cluster not in clusters]


def _spelling_readings(case_id):
    """``({spelling: account}, {(spelling, account it may be)})``: the spellings read as another, and the
    spellings of one key that do not join, each with the accounts of the others."""
    spellings = _spellings(case_id)
    groups = defaultdict(dict)
    for raw, names in spellings.items():
        key = spelling_key(raw)
        if key is not None:
            groups[key][raw] = names
    found, maybe = {}, set()
    for key, members in groups.items():
        if len(members) < 2:
            continue
        clusters = [sorted(members)] if _whole_digits(key) else _clusters(members)
        accounts = []
        for cluster in clusters:
            account = key if len(clusters) == 1 or key in cluster else min(cluster)
            account = account if len(cluster) > 1 else cluster[0]
            found.update((raw, account) for raw in cluster if raw != account)
            accounts.append(account)
        for cluster, account in zip(clusters, accounts):
            maybe.update((raw, other) for raw in cluster for other in accounts if other != account)
    return found, maybe


def mapping(case_id):
    """``{spelling: account}`` for every spelling read as another spelling of the case."""
    return _spelling_readings(case_id)[0]


def refresh(case_id):
    """Store the case's spelling map and partial-number readings; True when either changed."""
    changed = _refresh_spellings(case_id) | _refresh_partials(case_id)
    # Which records move money inside one account follows from the keys just stored.
    from . import own_transfers
    own_transfers.refresh(db.con(), case_id)
    return changed


def _refresh_spellings(case_id):
    found, maybe = _spelling_readings(case_id)
    before = {row["raw"]: row["account"] for row in db.q_raw(
        "select raw,account from account_spellings where case_id=?", [case_id])}
    held = {(row["raw"], row["account"]) for row in db.q_raw(
        "select raw,account from account_spelling_matches where case_id=?", [case_id])}
    if before == found and held == maybe:
        return False
    db.x("delete from account_spellings where case_id=?", [case_id])
    db.x("delete from account_spelling_matches where case_id=?", [case_id])
    if found:
        raws = sorted(found)
        db.x("""insert into account_spellings(case_id,raw,account)
                select ?,unnest(?::varchar[]),unnest(?::varchar[])""", [case_id, raws, [found[raw] for raw in raws]])
    if maybe:
        pairs = sorted(maybe)
        db.x("""insert into account_spelling_matches(case_id,raw,account)
                select ?,unnest(?::varchar[]),unnest(?::varchar[])""", [case_id, *map(list, zip(*pairs))])
    return True


# A partial number: digits hidden behind asterisks (6222****4444), or a long
# number Excel turned into scientific notation (6.22202E+15, F12). Neither is
# the full number and neither may join two people's records: the record is read
# on the one full number of the case its visible digits fit when that
# account's name is the name the record states (a rule, with its basis), else
# on its own node, one per name, partial number and source member (by its digest). A unique fit
# under another name still links the record to that account's ledger for
# judgment (a yellow dot), never folded by a rule; a fit with several own
# accounts is ambiguous and waits with all their opposite records, unpaired.
# Every reading states its basis as one sentence (``readings``).
_MASK = re.compile(r"([0-9]*)\*{2,}([0-9]*)")
_SCIENTIFIC = re.compile(r"([0-9])(?:\.([0-9]+))?E\+?([0-9]+)", re.I)
_FULL = re.compile(r"[0-9]{10,}")


def partial_number(value):
    """``(kind, prefixes, fits, shown)`` for a masked or scientific-notation number, else None.

    ``fits(full)`` says whether a full number of digits could be the one written;
    ``shown`` names the digits it keeps."""
    if not isinstance(value, str):
        return None
    text = _DECORATION.sub("", unicodedata.normalize("NFKC", value))
    masked = _MASK.fullmatch(text)
    if masked:
        head, tail = masked.groups()
        if len(head) + len(tail) < 4:
            return None
        return "masked", head, lambda full: (len(full) >= len(head) + len(tail) + 2
                                            and full.startswith(head) and full.endswith(tail)), f"{head}…{tail}"
    damaged = _SCIENTIFIC.fullmatch(text)
    if damaged:
        lead, fraction, exponent = damaged.groups()
        digits, length = lead + (fraction or ""), int(exponent) + 1
        if length < 10 or len(digits) > length:
            return None
        def fits(full):
            if len(full) != length:
                return False
            # Excel keeps 15 significant digits; a display keeps fewer. Either
            # the leading digits were kept as written or they were rounded.
            kept = full[:len(digits)]
            rounded = int(kept) + (int(full[len(digits)]) >= 5 if len(full) > len(digits) else 0)
            return kept == digits or str(rounded) == digits
        prefixes = {digits, str(int(digits) - 1).zfill(len(digits))}
        return "damaged", prefixes, fits, f"{digits}（共 {length} 位）"
    return None


def _partials(case_id):
    """``{(flow_id, raw): (account, basis, matches)}`` for the partial numbers of the case's records, and for
    each record a "same" answer reads on an own account (mirror_pairs.judged_readings)."""
    import bisect
    from . import counterparty_copies, mirror_pairs
    judged = mirror_pairs.judged_readings(case_id)

    rows = db.q_raw(f"""select f.id,f.payer_account,f.payee_account,f.self_account,
            trim(coalesce(f.payer_name,'')) payer_name,trim(coalesce(f.payee_name,'')) payee_name,
            trim(coalesce(f.self_name,'')) self_name
        from {counterparty_copies.filled("flows")} f where f.case_id=?
            and regexp_matches(concat_ws('|',f.payer_account,f.payee_account),'[*＊]|[0-9][eE][+]?[0-9]')""",
        [case_id])
    wanted = {}
    for row in rows:
        for role in ("payer", "payee"):
            raw = row[role + "_account"]
            found = partial_number(raw)
            if found is None:
                continue
            own = row["self_account"] == raw
            name = row["self_name"] if own and row["self_name"] else row[role + "_name"]
            wanted[(row["id"], raw)] = (found, name)
    answered = {key: (account, f"按用户认定同一笔，{key[1]} 认定为账号 {account}（认定）", [])
                for key, (account, _) in judged.items() if key not in wanted}
    if not wanted:
        return answered
    spelled = mapping(case_id)
    names = defaultdict(set)
    for row in db.q_raw("""select a,trim(n) n from (
                select self_account a,self_name n from flows where case_id=?
                union all select payer_account,payer_name from flows where case_id=?
                union all select payee_account,payee_name from flows where case_id=?)
            where coalesce(a,'')<>'' group by all""", [case_id] * 3):
        account = spelled.get(row["a"], row["a"])
        if _FULL.fullmatch(account):
            names[account].update({row["n"]} if row["n"] else set())
    full = sorted(names)
    own = {spelled.get(row["a"], row["a"]) for row in db.q_raw(
        "select distinct self_account a from flows where case_id=? and coalesce(self_account,'')<>''", [case_id])}
    sources = _source_files(case_id, sorted({flow_id for flow_id, _ in wanted}))
    found = dict(answered)
    for (flow_id, raw), ((kind, prefixes, fits, shown), name) in wanted.items():
        matches = set()
        for prefix in ([prefixes] if kind == "masked" else sorted(prefixes)):
            start = bisect.bisect_left(full, prefix)
            for account in full[start:]:
                if not account.startswith(prefix):
                    break
                if fits(account):
                    matches.add(account)
        label = f"可见位 {shown} " if kind == "masked" else f"损坏号 {raw} 的有效数字 {shown}"
        mine = sorted(matches & own)
        if (flow_id, raw) in judged:
            account, _ = judged[(flow_id, raw)]
            basis = f"按用户认定同一笔，{raw} 认定为账号 {account}（认定）"
        elif len(matches) == 1 and name and name in names[next(iter(matches))]:
            account = next(iter(matches))
            basis = f"按{label}与户名{name}，认定为账号 {account}（规则）"
        else:
            account = "·".join((raw, name or "未具名", sources.get(flow_id, "")))
            if len(mine) > 1:
                why = "可能对应多个本方账户（" + "、".join(mine[:5]) + ("等" if len(mine) > 5 else "") + "），不折叠也不配对"
            elif len(matches) > 1:
                why = f"{label}与案件中 {len(matches)} 个完整号相符"
            elif matches:
                why = f"{label}与账号 {next(iter(matches))} 相符，但户名{name or '未提供'}不是该账号的户名"
            else:
                why = f"{label}与案件中任何完整号都不相符"
            basis = f"{raw} 不是完整号：{why}，单独成点"
        found[(flow_id, raw)] = (account, basis, sorted(matches))
    return found


def _source_files(case_id, flow_ids):
    """Each record's source member, by the digest of its bytes (first 12 hex digits), so the same file
    names the same node whatever container carried it (review of b57bdd9): the least digest among the
    members that hold the record."""
    return {row["flow_id"]: row["sha"][:12] for row in db.q_raw("""select fs.flow_id,min(m.sha256) sha
            from flow_sources fs
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])) and r.disposition<>'removed'
            group by fs.flow_id""", [case_id, flow_ids]) if row["sha"]}


def readings(case_id, flow_ids):
    """The sentences that say on what account these records' numbers are read, and why."""
    if not flow_ids:
        return []
    # Asked for before, not joined: beside an import a join runs as written and would read every record of the case.
    written = list({number for row in db.q_raw("""select payer_account,payee_account,self_account from flows
        where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, flow_ids]) for number in row.values() if number})
    rows = db.q_raw("""select basis from account_partials where case_id=? and flow_id in (select unnest(?::bigint[]))
        union select '写法“' || raw || '”按字母数字比较键读作账号 ' || account || '（规则）' from account_spellings
        where case_id=? and raw in (select unnest(?::varchar[]))""", [case_id, flow_ids, case_id, written])
    return sorted(row["basis"] for row in rows if row["basis"])


def node_readings(case_id, accounts):
    """``{account: [sentence]}``: why records written to partial numbers or other spellings are read on
    these nodes (at most 20 sentences each)."""
    found = defaultdict(set)
    if accounts:
        for row in db.q_raw("""select account,basis from account_partials where case_id=? and account in (select unnest(?::varchar[]))
                union select account,'写法“' || raw || '”按字母数字比较键读作此账号（规则）' from account_spellings
                where case_id=? and account in (select unnest(?::varchar[]))""", [case_id, accounts, case_id, accounts]):
            if row["basis"]:
                found[row["account"]].add(row["basis"])
    return {account: sorted(sentences)[:20] for account, sentences in found.items()}


def _refresh_partials(case_id):
    found = _partials(case_id)
    before = {(row["flow_id"], row["raw"]): (row["account"], row["basis"]) for row in db.q_raw(
        "select flow_id,raw,account,basis from account_partials where case_id=?", [case_id])}
    matches = {(flow_id, raw, account) for (flow_id, raw), (_, _, fits) in found.items() for account in fits}
    held = {(row["flow_id"], row["raw"], row["account"]) for row in db.q_raw(
        "select flow_id,raw,account from account_partial_matches where case_id=?", [case_id])}
    current = {key: value[:2] for key, value in found.items()}
    if before == current and held == matches:
        return False
    db.x("delete from account_partials where case_id=?", [case_id])
    db.x("delete from account_partial_matches where case_id=?", [case_id])
    if current:
        keys = sorted(current)
        db.x("""insert into account_partials(case_id,flow_id,raw,account,basis)
                select ?,unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::varchar[])""",
             [case_id, [k[0] for k in keys], [k[1] for k in keys], [current[k][0] for k in keys],
              [current[k][1] for k in keys]])
    if matches:
        rows = sorted(matches)
        db.x("""insert into account_partial_matches(case_id,flow_id,raw,account)
                select ?,unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::varchar[])""",
             [case_id, [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows]])
    return True


_CARD_DIGITS = re.compile(r"[0-9]{16,19}")
ACCOUNT_DIGITS = 8
_EXPONENT = re.compile(r"[+-]?[0-9](?:\.[0-9]+)?[eE][+-]?[0-9]+")


def luhn(digits):
    """The Luhn check digit test of a digit string."""
    total = 0
    for index, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def unusable_identifier(value):
    """Whether a cell identifies no one: blank, masked, all zeros or scientific notation."""
    if not isinstance(value, str):
        return True
    text = unicodedata.normalize("NFKC", value).strip()
    key = spelling_key(text)
    return (not text or "*" in text or bool(_EXPONENT.fullmatch(text))
            or (key is not None and bool(re.fullmatch(r"0+", key))))


def whole_number(value):
    """Whether a cell writes one account in full: no blank, placeholder, mask or damaged number."""
    from . import counterparty
    return not unusable_identifier(value) and counterparty.given(value) and partial_number(value) is None


def identifier_shape(value):
    """The shape of a written number: "card", "account" or None (no recognisable shape).

    Spaces, hyphens, an apostrophe and a ="..." wrapper aside (spelling_key):
    16 to 19 digits passing the Luhn check are a card; any other run of at
    least ``ACCOUNT_DIGITS`` digits is an account; anything else is None.

    Use (ruling of 2026-12-16, shared by the import, tracing and the subject
    lines): the column decides first. A value in an account column is an
    account and one in a card column a card, whatever its shape. The shape
    is read only for a joint account-or-card column (账卡号) and for an
    identifier another ledger mentions with no column to tell. A shape is
    never evidence that two identifiers are one subject, nor that a card
    belongs to an account: some 16 to 19 digit accounts pass the Luhn check
    by chance. It only chooses a label or which value keys a node. None is
    not invalid: a wallet ID with letters or an account under 8 digits is a
    valid identifier that callers read as no card. Only what
    ``unusable_identifier`` reports identifies no one."""
    if unusable_identifier(value):
        return None
    key = spelling_key(unicodedata.normalize("NFKC", value).strip())
    if key is None or not key.isdigit() or len(key) < ACCOUNT_DIGITS:
        return None
    return "card" if _CARD_DIGITS.fullmatch(key) and luhn(key) else "account"
