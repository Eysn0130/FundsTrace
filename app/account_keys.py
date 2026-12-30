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

Two spellings join only when they split the number at the same places, or
one of them is not split at all, and the names written with them do not
conflict (review of b57bdd9): SYN-A1-23 and SYN-A12-3, or 6222-0000-1111-22
and 6222-0000-1111-2-2, stay two accounts. Spellings of one key that do not
join may still be one account: ``account_spelling_matches`` links each to the
others, so a payment and a receipt written that way wait with a yellow dot.
"""
import re
import unicodedata
from collections import defaultdict

from . import db

_WRAPPED = re.compile(r'^="(.*)"$', re.S)
_DECORATION = re.compile(r"[\s\-']")
_KEY = re.compile(r"[0-9A-Za-z]*[0-9][0-9A-Za-z]*")


def _unwrapped(value):
    text = unicodedata.normalize("NFKC", value).strip()
    wrapped = _WRAPPED.match(text)
    return (wrapped.group(1) if wrapped else text).strip().strip("'")


def spelling_key(value):
    """The letters-and-digits key of an account spelling, or None when it is not a plain number."""
    if not isinstance(value, str):
        return None
    key = _DECORATION.sub("", _unwrapped(value))
    return key if key and _KEY.fullmatch(key) else None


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
            union all select own_card,null from flow_source_cards where case_id=?
            union all select own_account,null from flow_source_cards where case_id=?)
        where coalesce(a,'')<>'' group by a""", [case_id] * 5)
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


def _forms(spellings, cache):
    """Scan the raw domain once. It includes every nonempty payment
    endpoint, plus own and card values. Extra values can only force the
    exact reader. This says nothing about the current alias or verdict.
    """
    from itertools import islice
    from . import counterparty, native

    if native.core is None:
        for raw in spellings:
            yield raw, spelling_key(raw)
        return
    source = iter(spellings)
    maybe = [] if cache is not None and not any(c in "123456789" for word in counterparty.WORDS for c in word) else None
    partial = False
    while page := list(islice(source, 4096)):
        try:
            forms, check, masked = native.core.account_forms(page)
        except native.core.Declined:
            forms, check, masked = [None]*len(page), [], True
            maybe = None
        if maybe is not None:
            if len(maybe) + len(check) > 4096:
                maybe = None
            else:
                maybe.extend(page[i] for i in check)
        partial |= masked
        for raw, key in zip(page, forms, strict=True):
            yield raw, spelling_key(raw) if key is None else key or None
    if cache is not None:
        cache["partial_possible"] = partial
        if maybe is not None and "placeholders" not in cache:
            test = counterparty.sql_is_placeholder("value_")
            if not maybe or not db.q_raw(f"""select 1 from (select unnest(?::varchar[]) value_)
                    where {test} limit 1""", [maybe]):
                cache["placeholders"] = False


def _spelling_readings(case_id):
    """``({spelling: account}, {(spelling, account it may be)})``: the spellings read as another, and the
    spellings of one key that do not join, each with the accounts of the others."""
    from .financial_membership import source_cache
    cache = source_cache(case_id)
    if cache is not None and "spelling_forms" in cache:
        known, open_pairs = cache["spelling_forms"]
        return dict(known), set(open_pairs)
    spellings = _spellings(case_id)
    groups = defaultdict(dict)
    for raw, key in _forms(spellings, cache):
        if key is not None:
            groups[key][raw] = spellings[raw]
    found, maybe = {}, set()
    for key, members in groups.items():
        if len(members) < 2:
            continue
        clusters = _clusters(members)
        accounts = []
        for cluster in clusters:
            account = key if len(clusters) == 1 or key in cluster else min(cluster)
            account = account if len(cluster) > 1 else cluster[0]
            found.update((raw, account) for raw in cluster if raw != account)
            accounts.append(account)
        for cluster, account in zip(clusters, accounts):
            maybe.update((raw, other) for raw in cluster for other in accounts if other != account)
    if cache is not None and len(found) + len(maybe) <= 16_384:
        cache["spelling_forms"] = dict(found), set(maybe)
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


def _partials(case_id, judged):
    """``{(flow_id, raw): (account, basis, matches)}`` for the partial numbers of the case's records, and for
    each record a "same" answer reads on an own account (mirror_pairs.judged_readings)."""
    import bisect
    from . import financial_membership
    cache = financial_membership.source_cache(case_id)
    # The original spelling set includes every payer and payee. A row
    # without a possible mask or exponent can still have a user reading.
    rows = [] if cache is not None and cache.get("partial_possible") is False else db.q_raw("""select f.id,f.payer_account,f.payee_account,f.self_account,
            trim(coalesce(f.payer_name,'')) payer_name,trim(coalesce(f.payee_name,'')) payee_name,
            trim(coalesce(f.self_name,'')) self_name
        from flows f where f.case_id=?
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
    rows = db.q_raw("""select basis from account_partials where case_id=? and flow_id in (select unnest(?::bigint[]))
        union select '写法“' || s.raw || '”按字母数字比较键读作账号 ' || s.account || '（规则）' from account_spellings s
        join flows f on f.case_id=s.case_id and s.raw in (f.payer_account,f.payee_account,f.self_account)
        where s.case_id=? and f.id in (select unnest(?::bigint[]))""", [case_id, flow_ids, case_id, flow_ids])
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
    from . import mirror_pairs
    judged = mirror_pairs.judged_readings(case_id)
    found = _partials(case_id, judged)
    before = {(row["flow_id"], row["raw"]): (row["account"], row["basis"]) for row in db.q_raw(
        "select flow_id,raw,account,basis from account_partials where case_id=?", [case_id])}
    matches = {(flow_id, raw, account) for (flow_id, raw), (_, _, fits) in found.items() for account in fits}
    held = {(row["flow_id"], row["raw"], row["account"]) for row in db.q_raw(
        "select flow_id,raw,account from account_partial_matches where case_id=?", [case_id])}
    current = {key: value[:2] for key, value in found.items()}
    # The same account can be read from a different answer after an
    # evidence change. Keep the decision on the exact record and spelling.
    evidence = {key: decision for key, (_, decision) in judged.items()}
    previous = {(r["flow_id"], r["raw"]): r["decision_id"] for r in db.q_raw(
        "select flow_id,raw,decision_id from account_reading_decisions where case_id=?", [case_id])}
    if previous != evidence:
        db.x("delete from account_reading_decisions where case_id=?", [case_id])
        if evidence:
            keys = sorted(evidence)
            db.x("""insert into account_reading_decisions(case_id,flow_id,raw,decision_id)
                    select ?,unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::varchar[])""",
                 [case_id, [i for i, _ in keys], [raw for _, raw in keys], [evidence[key] for key in keys]])
    if before == current and held == matches:
        return previous != evidence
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
