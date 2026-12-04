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
"""
import re
import unicodedata
from collections import defaultdict

from . import db

POLICY = "account-spelling-keys-v1"
_WRAPPED = re.compile(r'^="(.*)"$', re.S)
_DECORATION = re.compile(r"[\s\-']")
_KEY = re.compile(r"[0-9A-Za-z]*[0-9][0-9A-Za-z]*")


def spelling_key(value):
    """The letters-and-digits key of an account spelling, or None when it is not a plain number."""
    if not isinstance(value, str):
        return None
    text = unicodedata.normalize("NFKC", value).strip()
    wrapped = _WRAPPED.match(text)
    if wrapped:
        text = wrapped.group(1)
    key = _DECORATION.sub("", text)
    return key if key and _KEY.fullmatch(key) else None


def _spellings(case_id):
    rows = db.q_raw("""select distinct a raw from (
            select payer_account a from flows where case_id=?
            union all select payee_account from flows where case_id=?
            union all select self_account from flows where case_id=?
            union all select own_card from flow_source_cards where case_id=?
            union all select own_account from flow_source_cards where case_id=?)
        where coalesce(a,'')<>''""", [case_id] * 5)
    return {row["raw"] for row in rows}


def mapping(case_id):
    """``{spelling: key}`` for every spelling that shares its key with another spelling of the case."""
    raws = _spellings(case_id)
    groups = {}
    for raw in raws:
        key = spelling_key(raw)
        if key is not None and key != raw:
            groups.setdefault(key, set()).add(raw)
    found = {}
    for key, spelled in groups.items():
        if len(spelled) + (key in raws) > 1:
            found.update((raw, key) for raw in spelled)
    return found


def refresh(case_id):
    """Store the case's spelling map and partial-number readings; True when either changed."""
    return _refresh_spellings(case_id) | _refresh_partials(case_id)


def _refresh_spellings(case_id):
    found = mapping(case_id)
    before = {row["raw"]: row["account"] for row in db.q_raw(
        "select raw,account from account_spellings where case_id=?", [case_id])}
    if before == found:
        return False
    db.x("delete from account_spellings where case_id=?", [case_id])
    if found:
        raws = sorted(found)
        db.x("""insert into account_spellings(case_id,raw,account)
                select ?,unnest(?::varchar[]),unnest(?::varchar[])""", [case_id, raws, [found[raw] for raw in raws]])
    return True


# A partial number: digits hidden behind asterisks (6222****4444), or a long
# number Excel turned into scientific notation (6.22202E+15, F12). Neither is
# the full number and neither may join two people's records: the record is read
# on the one full number of the case its visible digits fit when that
# account's name is the name the record states (a rule, with its basis), else
# on its own node, one per name, partial number and source file. A unique fit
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
    """``{(flow_id, raw): (account, basis, matches)}`` for the partial numbers of the case's records."""
    import bisect

    rows = db.q_raw("""select f.id,f.payer_account,f.payee_account,f.self_account,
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
    if not wanted:
        return {}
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
    from . import mirror_pairs
    sources = _source_files(case_id, sorted({flow_id for flow_id, _ in wanted}))
    judged = mirror_pairs.judged_partials(case_id)
    found = {}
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


_SHEET = re.compile(r"(?:^|/)worksheets/[0-9]{4}$")


def _source_files(case_id, flow_ids):
    """Each record's source file, from the source the trace review opens first (mirror_pairs._pair_sources):
    a single upload by its name, a member of a folder or archive by its path, a worksheet by its workbook."""
    found = {}
    for row in db.q_raw("""select fs.flow_id,s.filename,r.member_path
            from flow_sources fs
            join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])) and r.disposition<>'removed'
            qualify row_number() over (partition by fs.flow_id order by
                (session.suffix is not null) desc,(r.disposition='imported') desc,s.source_id,r.record_no)=1""",
            [case_id, flow_ids]):
        path = _SHEET.sub("", row["member_path"] or "")
        found[row["flow_id"]] = row["filename"] if path in ("", "table.csv") else path
    return found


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
