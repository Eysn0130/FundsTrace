"""Where a number stands, in full, in the original files of one book of the case.

A book is often known under two numbers, an account and a card. The case's registered values show what the rules
read; they do not show a column the import left unread, or a line beside the table. A statement that writes the
book's second number in such a place is the one fact that can tie an unknown number to the book, and no review
tool reached it: `case_db_drill` returns a row's registered money and time cells, `number_places` the registered
fields and the stored number cells.

This module reads the book's own originals again, every physical row of the members that hold its payments, from
their first line to a few lines below the table, and says where the asked number stands in full. It returns places,
the headings as written, how the import read each column, and counts. A cell of a row that is no ledger row is
placed apart, without the table's heading. It never returns another cell's text: the number is the question's own, and nothing
else of a row is shown. It reads one case, under the revision the caller bound, and nothing outside it.

What a place proves is the caller's to decide (the pairing line's proof function): a heading that names the book's
own account or card, or the book's full number in the same cell. A place alone is no proof.
"""
from collections import Counter
from contextlib import closing
import csv
from hashlib import sha256
import re
from typing import NamedTuple
import unicodedata
import zipfile

from ... import account_keys, db, import_originals
from ...importer import OWN_IDENTITY_SYNONYMS
from .. import imports, trace_review
from ..cases import ServiceError
from . import evidence_import, shown_text
from .evidence import Finding, Tool, Unavailable

VERSION = "evidence-number-v5"
TOOL = "number_in_original"
# The most physical rows of a book's originals one search reads, and the most places it lists.
ROWS = 400_000
PLACES = 12
_FIRST = 3
_BELOW = 20
# Rows read between two tests that the question is still the current one.
_CHECK_EVERY = 5000
# A run of letters and digits long enough to be an account's or a card's: shorter runs are amounts, dates, codes.
_RUN = re.compile(r"[0-9A-Za-z][0-9A-Za-z\-]{4,}[0-9A-Za-z]")
# A number written in groups parted by single blanks, as a card is printed: read as one number as well.
# Groups that go on before or after it, of any length, make it another number: then nothing is read from it.
# A hyphen joins the parts of one number (a card and its sub-account), so it goes on like a blank.
_GROUPED = re.compile(r"(?<![0-9A-Za-z\-])(?<![\d\-] )\d{2,6}(?: \d{2,6}){2,}(?!(?: ?- ?| )?[0-9A-Za-z])")
_OWN = frozenset({"self_account", "self_card"})
_OTHER = frozenset({"counter_account", "counter_card"})
_ROLE = {"own": "登记为本方账号或卡号", "other": "登记为对方账号或卡号", "read": "登记为其他用途",
         "candidate": "用途有并列候选，未定", "unread": "未登记用途", "unknown": "这张表的列用途没有逐列登记，读法不明",
         "outside": "不在流水行里（表头之上、表内说明行或表后），没有所属表头"}


# What the import has settled of a place for the question whether it writes the book's own number (`heading_meaning.route`):
# yes, or nothing at all. Every other role is no question.
SETTLED_OWN = {"own": True, "unread": None}
# A heading that names an account's and a card's number at once (交易账卡号, 账号/卡号) does not say which it writes: the import's
# own list of such headings, and other spellings of them.
_BOTH = r"(?:[/|、,\-(]|或者?|以?及|[和与])"
_MIXED = re.compile(rf"[账帐][户]?号?{_BOTH}(?:银行)?卡|(?<!对)[账帐]号?卡号|卡号?{_BOTH}(?:银行)?[账帐]|卡号[账帐]"
                    r"|(?:account|acct)(?:no|number|num)?\.?[/|(&\-]\(?card|card(?:no|number|num)?\.?[/|(&\-]\(?(?:account|acct)", re.IGNORECASE)


def _plain(heading):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(heading or "")))


# How the import tells two columns under one and the same heading apart: neither is known to be the statement's own.
_TWIN = re.compile(r"\[列\d+\]$")
_MIXED_LISTED = frozenset(map(_plain, OWN_IDENTITY_SYNONYMS["self_mixed"]))


class Place(NamedTuple):
    """One column of one member in which the number stands, in ledger rows under a heading or in rows outside them."""
    source_id: str
    member_path: str
    header_row: int  # the heading row the rows stand under; 0 for rows above the first one
    column: int
    heading: str  # as written; "" for rows that are no ledger rows: the table's heading does not speak for them
    role: str  # a key of `_ROLE`: how the import read the column, or "outside"
    rows: int  # physical rows whose cell holds the number in full
    of: int  # the ledger rows read under this heading row in the member; 0 for rows that are no ledger rows
    alone: int  # of them, cells that hold nothing else
    with_own: int  # of them, cells that also hold one of the book's own numbers in full
    first: tuple  # the first physical rows
    # Every heading of the place's heading row as written, in column order, so that `headings[column - 1]` is
    # `heading`. () for rows that are no ledger rows. The table the review sees with its question
    # (`heading_meaning.look` and `ask_review`: `table=(place.headings, place.column)`).
    headings: tuple = ()


class Found(NamedTuple):
    places: tuple
    members: int  # members of the book's originals that were read to their end
    rows: int  # physical rows read
    complete: bool  # False when a member could not be read back or the row limit was reached


def _key(text):
    return account_keys.spelling_key(unicodedata.normalize("NFKC", str(text or "")).strip())


def _keys(text):
    """The full numbers a cell writes: the cell as a whole, and every long run of letters and digits in it. A run
    ends at a blank, so that two numbers side by side are two."""
    text = unicodedata.normalize("NFKC", str(text or ""))
    whole = _key(text)
    found = {whole} if whole else set()
    for run in (*_RUN.findall(text), *_GROUPED.findall(text)):
        if (key := _key(run)) is not None:
            found.add(key)
    return found, whole


def book_members(case_id, accounts):
    """The members of the case's originals that hold payments of a book, given the spellings of its own numbers
    (as the case registers them). Newest source first. Every table is read for this case alone."""
    spellings = sorted({str(account) for account in accounts if account})
    if not spellings:
        return []
    return db.q_raw("""with own as materialized (
            select distinct s.source_id, r.member_path
              from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
              join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
             where f.case_id=? and f.self_account in (select unnest(?::varchar[])) and r.disposition<>'removed')
        select o.source_id, o.member_path, m.encoding, m.role, i.parser_version, t.suffix,
               (select max(r.source_row) from import_records r where r.case_id=m.case_id and r.source_id=o.source_id
                   and r.member_path=o.member_path) last_row
          from own o join import_members m on m.case_id=? and m.source_id=o.source_id and m.member_path=o.member_path
          join import_sources i on i.case_id=? and i.source_id=o.source_id
          left join import_sessions t on t.case_id=? and t.import_id=o.source_id and t.stage='done'
         order by i.imported_at desc, o.source_id, o.member_path""", [case_id, spellings, case_id, case_id, case_id])


def _roles(evidence):
    """{(heading row, column): role} of the columns the import's receipt places, and the heading rows it places
    any column under. What a person chose for a column is its use. Without that, a use with one candidate counts as
    read, and a column with competing candidates is "candidate"; but where two columns compete and every use given to
    one is the statement's own account or card, that column is the statement's own whichever of them the import took,
    unless its heading names an account and a card at once or another column has the very same one."""
    chosen, sure, named, headings, unknown, headers = {}, {}, {}, {}, set(), set()
    for item in evidence:
        if not item.get("field") or item.get("header_row") is None or item.get("column_index") is None:
            continue
        at = (str(item["header_row"]), str(item["column_index"]))
        headers.add(at[0])
        named.setdefault(at, set()).add(item["field"])
        if item.get("choice_unknown"):  # An old import kept the place, not who chose it (`trace_review`).
            unknown.add(at)
        headings[at] = _plain(item.get("column"))
        if item.get("basis") == "manual_override" and not item.get("choice_unknown"):
            chosen.setdefault(at, set()).add(item["field"])
        elif str(item.get("candidate_count", "1")) == "1" and not item.get("choice_unknown"):
            sure.setdefault(at, set()).add(item["field"])

    def role(at):
        fields = chosen.get(at) or sure.get(at) or set()
        if fields & _OTHER:
            return "other"
        if at in chosen and fields <= _OWN:
            return "own"
        if at not in unknown and named[at] <= _OWN:
            open_ = headings[at] in _MIXED_LISTED or _MIXED.search(headings[at]) or at not in sure and _TWIN.search(headings[at])
            return "candidate" if open_ else "own"
        return "read" if fields and not fields & _OWN else "candidate"
    return {at: role(at) for at in named}, headers


def search(case_id, number, accounts, *, check, row_limit=ROWS):
    """Every place of the book's originals in which `number` stands in full. `accounts` are the book's own
    numbers as the case registers them: they find its files, and a cell that holds one of them beside `number`
    is counted (`Place.with_own`). Every physical row is read, from the first line of the member to a few lines
    below its last registered row. A ledger row's cell is placed under its column's heading with the role the
    import gave the column; a cell of any other row (a line above the heading, a note, a block below the table)
    is placed apart, without a heading: the table's heading does not speak for it. `check` is the question's own
    test that it is still the current one; it is called before, between and after the reads."""
    asked = _key(number)
    if asked is None or account_keys.masked(str(number)) or len(asked) < account_keys.FULL_DIGITS:
        raise Unavailable("target_invalid")
    own = {key for account in accounts if (key := _key(account)) is not None} - {asked}
    places, under, read, members, complete = {}, Counter(), 0, 0, True
    check()
    for member in book_members(case_id, accounts):
        if read >= row_limit:
            complete = False
            break
        if not member["suffix"]:
            complete = False
            continue
        try:
            document, evidence = trace_review._original_layout(case_id, {**member})
            headers = sorted({n for n in (document.get("header_row"), *document.get("header_rows", ()))
                              if type(n) is int and n > 0})
            if not headers:
                complete = False
                continue
            roles, placed = _roles(evidence)
            # The rows the import took as rows of the statement: not a preamble, a repeated heading, a total or
            # another line it registered beside them.
            ledger = {int(row["source_row"]) for row in db.q_raw(
                """select source_row, reason_code from import_records where case_id=? and source_id=? and member_path=?
                   and disposition<>'removed'""", [case_id, member["source_id"], member["member_path"]])
                if row["reason_code"] not in evidence_import._NOT_LEDGER}
            stream, _ = imports.get_source_file(case_id, member["source_id"])
            with stream, closing(import_originals.iter_region_rows(
                    stream, member["suffix"], member, document, member["parser_version"], 1,
                    max(int(member["last_row"] or 0), headers[-1]) + _BELOW)) as physical:
                heading, header, ended = {}, 0, True
                member_at = (member["source_id"], member["member_path"])
                for row, cells in physical:
                    if read >= row_limit:
                        complete = ended = False
                        break
                    read += 1
                    if not read % _CHECK_EVERY:
                        check()
                    if row in headers:
                        heading, header = cells, row
                        continue
                    inside = row in ledger
                    under[(*member_at, header)] += inside
                    for column, (_kind, text) in cells.items():
                        # A cheap test before the cell is read as numbers, on the same normal form the reading
                        # uses and without the blanks of a number written in groups.
                        if not text or len(str(text)) < account_keys.FULL_DIGITS:
                            continue
                        plain = str(text) if str(text).isascii() else unicodedata.normalize("NFKC", str(text))
                        if asked[-4:] not in plain.replace(" ", ""):
                            continue
                        keys, whole = _keys(text)
                        if asked not in keys:
                            continue
                        at = (member["source_id"], member["member_path"], header, column, inside)
                        place = places.get(at)
                        if place is None:
                            label = heading.get(column, ("text", ""))[1] if inside and isinstance(heading, dict) else ""
                            role = ("outside" if not inside else roles.get((str(header), str(column)))
                                    or ("unread" if str(header) in placed else "unknown"))
                            row_headings = tuple(str(heading.get(n, ("text", ""))[1] or "")
                                                 for n in range(1, max(heading, default=0) + 1)
                                                 ) if inside and isinstance(heading, dict) else ()
                            place = places[at] = [str(label or ""), role, 0, 0, 0, [], row_headings]
                        place[2] += 1
                        place[3] += whole == asked
                        place[4] += bool(keys & own)
                        if len(place[5]) < _FIRST:
                            place[5].append(row)
                members += ended
        except ServiceError as error:
            if error.status not in (404, 409):
                raise
            complete = False
        except (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error, zipfile.BadZipFile,
                import_originals.ET.ParseError):
            complete = False
    check()
    listed = tuple(Place(*at[:4], heading, role, rows, under[at[:3]] if at[4] else 0, alone, with_own, tuple(first),
                         headings)
                   for at, (heading, role, rows, alone, with_own, first, headings) in places.items())
    return Found(tuple(sorted(listed, key=lambda place: (place.role == "outside", -place.rows, place.source_id,
                                                         place.member_path, place.header_row, place.column))),
                 members, read, complete)


def place_id(place):
    """A place as an answer and a receipt name it: the member by a digest of its source and path (a member's path
    can hold a holder's name and never leaves the program), the heading row and the column."""
    member = sha256(f"{place.source_id}\0{place.member_path}".encode()).hexdigest()[:16]
    return member, int(place.header_row), int(place.column), "outside" if place.role == "outside" else "ledger"


def finding(found, *, name="这个号码", book="候选账本", limit=1500, options=()):
    """`found` as a review reads it: one line per place, ledger columns first and most rows first, each under a
    code (P1, P2, …) by which an answer names the place it rests on; `cited` holds `place_id` of the places in
    that order. Places, headings and counts only. A heading is the statement's own text: it is quoted as data,
    and one that talks about the review is not shown, so its place can be no proof (`removed`)."""
    head = (f"{name}在{book}自己的原件里：读了 {found.members} 个表、{found.rows} 行，"
            + (f"写着它的地方有 {len(found.places)} 处" if found.places else "没有哪一格写着它")
            + ("" if found.complete else "；有的原件读不回或行数超限，没有读全，不能据此说没有") + "。")
    lines, shown, removed = [], 0, 0
    if any(place.role != "outside" for place in found.places[:PLACES]):
        limit -= len(shown_text.PREFACE)  # Said once ahead of the first quoted heading, and counted.
    for place in found.places[:PLACES]:
        counts = (f"{place.rows} 行写着它，其中整格只有它的 {place.alone} 行、同格还写着本账本账号的 {place.with_own} 行，"
                  f"首见物理行 {'、'.join(map(str, place.first))}。")
        if place.role == "outside":
            line = f"P{shown + 1}：来源{place.source_id[:8]} 第{place.column}列，{_ROLE['outside']}：{counts}"
        else:
            quoted = shown_text.as_data(re.sub(r"\s+", " ", place.heading).strip(), options=options, limit=40)
            removed += bool(quoted.removed)
            line = (f"P{shown + 1}：来源{place.source_id[:8]} 表头行{place.header_row} 第{place.column}列，表头 {quoted.text}"
                    f"（{_ROLE[place.role]}）：{counts}")
        if len(head) + sum(map(len, lines)) + len(line) + 16 > limit:
            break
        lines.append(line)
        shown += 1
    rest = len(found.places) - shown
    if any(place.role != "outside" for place in found.places[:shown]):
        # A quoted heading is the statement's own text: said once, ahead of the first one.
        head += shown_text.PREFACE
    text = head + "".join("\n" + line for line in lines) + (f"\n另有 {rest} 处未列。" if rest else "")
    numbers = {"places": len(found.places), "listed": shown, "members": found.members, "rows": found.rows,
               "complete": int(found.complete), "removed": removed,
               **{f"as_{role}": sum(1 for place in found.places if place.role == role) for role in _ROLE}}
    return Finding(text, numbers, tuple(place_id(place) for place in found.places[:shown]), bool(rest) or not found.complete)


def tool(case_id, number, books, *, check, name="标出的号码"):
    """The review's tool for one question about `number`. `books` maps the question's own code of each candidate
    book to the spellings of that book's numbers as the case registers them: the model names a code, never a
    number. `check` is the question's own test that it is still the current one (the case, its revision, the
    grant): there is no default, a caller without one has no guard against a withdrawn question."""
    codes = sorted(books)
    if not codes or any(type(code) is not str or not re.fullmatch(r"[A-Z][A-Z0-9]{0,7}", code) for code in codes):
        raise ValueError("candidate books are named by short codes")
    if not callable(check):
        raise ValueError("the search needs the question's own check")
    schema = {"type": "object", "additionalProperties": False, "required": ["book"],
              "properties": {"book": {"type": "string", "enum": codes}}}

    def run(binding, target):
        if type(target) is not dict or set(target) != {"book"} or target["book"] not in books:
            raise Unavailable("target_invalid")
        found = search(case_id, number, books[target["book"]], check=check)
        return finding(found, name=name, book=f"候选账本 {target['book']} ", options=codes)

    return Tool(1500, run, f"查{name}在所选候选账本自己的原件里写在哪些地方：原表头、导入怎样读这一列、写着它的行数。"
                           "只给位置和计数，不给别的格的内容。未登记用途的列、表头之上和表后的行也查。", schema)
