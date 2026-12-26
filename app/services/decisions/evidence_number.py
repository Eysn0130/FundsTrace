"""Where a number stands, in full, in the original files of one book of the case.

A book is often known under two numbers, an account and a card. The case's registered values show what the rules
read; they do not show a column the import left unread, or a line beside the table. A statement that writes the
book's second number in such a place is the one fact that can tie an unknown number to the book, and no review
tool reached it: `case_db_drill` returns a row's registered money and time cells, `number_places` the registered
fields and the stored number cells.

This module reads the book's own originals again, every physical row of the members that hold its payments, and
says in which columns the asked number stands in full. It returns places, the headings as written, how the import
read each column, and counts. It never returns another cell's text: the number is the question's own, and nothing
else of a row is shown. It reads one case, under the revision the caller bound, and nothing outside it.

What a place proves is the caller's to decide (the pairing line's proof function): a heading that names the book's
own account or card, or the book's full number in the same cell. A place alone is no proof.
"""
from contextlib import closing
import csv
import re
from typing import NamedTuple
import unicodedata
import zipfile

from ... import account_keys, db, import_originals
from .. import imports, trace_review
from ..cases import ServiceError
from . import shown_text
from .evidence import Finding, Tool, Unavailable

VERSION = "evidence-number-v1"
TOOL = "number_in_original"
# The most physical rows of a book's originals one search reads, and the most places it lists.
ROWS = 400_000
PLACES = 12
_FIRST = 3
_BELOW = 20
# A run of letters and digits long enough to be an account's or a card's: shorter runs are amounts, dates, codes.
_RUN = re.compile(r"[0-9A-Za-z][0-9A-Za-z \-]{4,}[0-9A-Za-z]")
_OWN = frozenset({"self_account", "self_card"})
_OTHER = frozenset({"counter_account", "counter_card"})
_ROLE = {"own": "登记为本方账号或卡号", "other": "登记为对方账号或卡号", "read": "登记为其他用途", "unread": "未登记用途"}


class Place(NamedTuple):
    """One column of one member in which the number stands."""
    source_id: str
    member_path: str
    header_row: int
    column: int
    heading: str
    role: str  # "own", "other", "read" or "unread": how the import read the column
    rows: int  # physical rows whose cell holds the number in full
    alone: int  # of them, cells that hold nothing else
    with_own: int  # of them, cells that also hold one of the book's own numbers in full
    first: tuple  # the first physical rows


class Found(NamedTuple):
    places: tuple
    members: int  # members of the book's originals that were read
    rows: int  # physical rows read
    complete: bool  # False when a member could not be read back or the row limit was reached


def _key(text):
    return account_keys.spelling_key(unicodedata.normalize("NFKC", str(text or "")).strip())


def _keys(text):
    """The full numbers a cell writes: the cell as a whole, and every long run of letters and digits in it."""
    text = unicodedata.normalize("NFKC", str(text or ""))
    whole = _key(text)
    found = {whole} if whole else set()
    for run in _RUN.findall(text):
        if (key := _key(run)) is not None:
            found.add(key)
    return found, whole


def book_members(case_id, accounts):
    """The members of the case's originals that hold payments of a book, given the spellings of its own numbers
    (as the case registers them). Newest source first."""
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


def search(case_id, number, accounts, *, row_limit=ROWS):
    """Every column of the book's originals in which `number` stands in full. `accounts` are the book's own
    numbers as the case registers them: they find its files, and a cell that holds one of them beside `number`
    is counted (`Place.with_own`)."""
    asked = _key(number)
    if asked is None or account_keys.masked(str(number)):
        raise Unavailable("target_invalid")
    own = {key for account in accounts if (key := _key(account)) is not None} - {asked}
    places, read, members, complete = {}, 0, 0, True
    for member in book_members(case_id, accounts):
        if not member["suffix"]:
            complete = False
            continue
        locator = {**member, "source_id": member["source_id"]}
        document, evidence = trace_review._original_layout(case_id, locator)
        headers = sorted({n for n in (document.get("header_row"), *document.get("header_rows", ()))
                          if type(n) is int and n > 0})
        if not headers:
            complete = False
            continue
        roles = {}
        for item in evidence:
            if item.get("field") and item.get("header_row") is not None and item.get("column_index") is not None:
                roles.setdefault((str(item["header_row"]), str(item["column_index"])), set()).add(item["field"])
        try:
            stream, _ = imports.get_source_file(case_id, member["source_id"])
            with stream, closing(import_originals.iter_region_rows(
                    stream, member["suffix"], member, document, member["parser_version"], headers[0],
                    # To the last registered row and the few lines a statement prints below its table.
                    max(int(member["last_row"] or 0), headers[-1]) + _BELOW)) as physical:
                members += 1
                heading, header = {}, None
                for row, cells in physical:
                    if read >= row_limit:
                        complete = False
                        break
                    read += 1
                    if row in headers:
                        heading, header = cells, row
                        continue
                    for column, (_kind, text) in cells.items():
                        if not text or len(str(text)) < 6:
                            continue
                        keys, whole = _keys(text)
                        if asked not in keys:
                            continue
                        at = (member["source_id"], member["member_path"], header, column)
                        place = places.get(at)
                        if place is None:
                            fields = roles.get((str(header), str(column)), set())
                            label = heading.get(column, ("text", ""))[1] if isinstance(heading, dict) else ""
                            place = places[at] = [str(label or ""), "own" if fields & _OWN else "other" if fields & _OTHER
                                                  else "read" if fields else "unread", 0, 0, 0, []]
                        place[2] += 1
                        place[3] += whole == asked
                        place[4] += bool(keys & own)
                        if len(place[5]) < _FIRST:
                            place[5].append(row)
        except ServiceError as error:
            if error.status not in (404, 409):
                raise
            complete = False
        except (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error, zipfile.BadZipFile,
                import_originals.ET.ParseError):
            complete = False
    listed = tuple(Place(*at, heading, role, rows, alone, with_own, tuple(first))
                   for at, (heading, role, rows, alone, with_own, first) in places.items())
    return Found(tuple(sorted(listed, key=lambda place: (-place.rows, place.source_id, place.member_path, place.column))),
                 members, read, complete)


def finding(found, *, name="这个号码", book="候选账本", limit=1500):
    """`found` as a review reads it: one line per column, most rows first, each under a code (P1, P2, …) by which
    an answer names the place it rests on; `cited` holds the places in that order. Places, headings and counts only."""
    head = (f"{name}在{book}自己的原件里：读了 {found.members} 个表、{found.rows} 行，"
            + (f"写着它的列有 {len(found.places)} 处" if found.places else "没有哪一格写着它")
            + ("" if found.complete else "；有的原件读不回或行数超限，没有读全，不能据此说没有") + "。")
    lines, shown = [], 0
    for place in found.places[:PLACES]:
        heading = shown_text.kept(re.sub(r"\s+", " ", place.heading).strip()[:20])[0]
        line = (f"P{shown + 1}：来源{place.source_id[:8]} 表头行{place.header_row} 第{place.column}列「{heading}」（{_ROLE[place.role]}）："
                f"{place.rows} 行写着它，其中整格只有它的 {place.alone} 行、同格还写着本账本账号的 {place.with_own} 行，"
                f"首见物理行 {'、'.join(map(str, place.first))}。")
        if len(head) + sum(map(len, lines)) + len(line) + 16 > limit:
            break
        lines.append(line)
        shown += 1
    rest = len(found.places) - shown
    text = head + "".join("\n" + line for line in lines) + (f"\n另有 {rest} 处未列。" if rest else "")
    numbers = {"places": len(found.places), "listed": shown, "members": found.members, "rows": found.rows,
               "complete": int(found.complete),
               **{f"as_{role}": sum(1 for place in found.places if place.role == role) for role in _ROLE}}
    cited = tuple((place.source_id, place.member_path, place.header_row, place.column) for place in found.places[:shown])
    return Finding(text, numbers, cited, bool(rest) or not found.complete)


def tool(case_id, number, books, *, check=lambda: None, name="标出的号码"):
    """The review's tool for one question about `number`. `books` maps the question's own code of each candidate
    book to the spellings of that book's numbers as the case registers them: the model names a code, never a
    number. `check` is the question's own test that it is still the current one (the case, its revision, the
    grant); it is called before the originals are read and again before anything is returned."""
    codes = sorted(books)
    if not codes or any(type(code) is not str or not re.fullmatch(r"[A-Z][A-Z0-9]{0,7}", code) for code in codes):
        raise ValueError("candidate books are named by short codes")
    schema = {"type": "object", "additionalProperties": False, "required": ["book"],
              "properties": {"book": {"type": "string", "enum": codes}}}

    def run(binding, target):
        if type(target) is not dict or set(target) != {"book"} or target["book"] not in books:
            raise Unavailable("target_invalid")
        check()
        found = search(case_id, number, books[target["book"]])
        check()
        return finding(found, name=name, book=f"候选账本 {target['book']} ")

    return Tool(1500, run, f"查{name}在所选候选账本自己的原件里写在哪些列：原表头、导入怎样读这一列、写着它的行数。"
                           "只给位置和计数，不给别的格的内容。未登记用途的列也查。", schema)
