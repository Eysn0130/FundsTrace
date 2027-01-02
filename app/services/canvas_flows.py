"""The person's own questions about the books, put as who paid and who was paid, and answered by the program.

The local model fills in the conditions. The amounts, currencies, sides and counts of the answer are written here
from the ledger, never by the model: `canvas_answer` puts the answer together from these results.
"""
from collections import defaultdict
from copy import copy
from dataclasses import dataclass, field, replace
from datetime import time
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from threading import Event
from uuid import uuid4
import json
import re

from .. import analysis_snapshot, counterparty, db as books, table_time_formats, time_precision
from . import canvas_asked, canvas_dates, canvas_free, canvas_hours, canvas_kept, canvas_limits, canvas_named, canvas_pairs, canvas_paths, canvas_scope, canvas_sums, case_database as database, case_database_drill as drill
from .canvas_membership import Drawing

OWN = "本方"
OWN_WORDS = ("本方账户", "全部本方账户", "这个账户", "该账户", "本账户", "账户本人", "本方", "本人", "他", "她", "我")
GROUPS = {"不分组": (), "对方": ("peer_key",), "月份": ("month",), "摘要": ("summary",),
          "本方账户": ("own_account", "own_name")}
RETURNED = "同额往返"
COUPLES = re.compile(r"按(?:照)?(?:每个?|各个?)?付款(?:方|人)(?:[、，,和与及]|以及)?(?:每个?|各个?)?(?:收款|对)(?:方|人)|按(?:照)?收款(?:方|人)(?:[、，,和与及]|以及)?付款(?:方|人)"
                      r"|(?:付款|收款)(?:方|人)[、和与及](?:付款|收款)(?:方|人)(?:分别)?(?:汇总|分组|统计|列表|列出|合计)")
ORDERS = {"不列明细": None, "金额从大到小": "amount desc nulls last", "金额从小到大": "amount nulls last",
          "时间从早到晚": '"time" nulls last', "时间从晚到早": '"time" desc nulls last'}
# The own side's part in words that read one way only, whoever the question is put from.
MONEY = {"本方付出，别人收了本方的钱": "payer", "本方收入，别人给了本方钱": "payee"}
_MOST = {"金额从大到小": "金额最大", "金额从小到大": "金额最小", "时间从早到晚": "最早", "时间从晚到早": "最晚"}
GROUP_ROWS, LIST_ROWS, ORIGINALS = 40, 20, 3
LINE = ["时间", "付款方", "收款方", "币种", "金额", "摘要", "交易流水号", "原件位置"]
EXPORT_ROWS = 20_000  # Of one file.
MIDNIGHT = time()

_TEXTS = {
    "payer": "付钱的人，姓名或账号。问某人给本方多少钱，填这个人",
    "payee": "收钱的人，姓名或账号。问本方给某人多少钱，填这个人",
    "party": "某人或某账户的全部往来，不分谁付谁收时，填姓名或账号",
    "currency": "币种代码，如 CNY、USD。没指明就不填，结果会分币种列",
    "summary": "用户点名的摘要或备注原字，如 运费。支出、收入不填这里", "trade_no": "用户说的交易流水号，如带字母的号码", "file": "材料名或文件名里含有的字",
}
_TO_FILE = re.compile(r"excel|word|ppt|powerpoint|pdf|xlsx|docx|文件|文档|报告|(?:做|列|汇总|整理|导出)成?.{0,6}表", re.I)
_BY = {"对方": r"(?:按照?|分|每一?个?|各个?)(?:收款|付款|对)(?:方|人|户|单位)(?!的?每)", "月份": r"按照?月|(?:每个?|各个?|分)月"}  # What a file is to be summed by.
_CLOCK = r"([01]\d|2[0-3]):[0-5]\d"
_AMOUNTS = {"over": (">", "超过，不含本数"), "at_least": (">=", "不低于"), "under": ("<", "不到，不含本数"),
            "at_most": ("<=", "不高于")}
SCHEMA = {"type": "object", "additionalProperties": False, "required": [], "properties": {
    "money": {"type": "string", "enum": list(MONEY), "description":
              "本方是付钱还是收钱。花了、支出、转出、谁收了他的钱选前一个，收入、进账、谁给了他钱选后一个，两边都问就不填"},
    **{name: {"type": "string", "maxLength": 60, "description": text} for name, text in _TEXTS.items()},
    "when": {"type": "string", "maxLength": 40, "description":
             "用户说的日期或时间段，照原话写，" + canvas_dates.SAMPLES + "。没说年份就不写年份。人名里的字不算"},
    "clock_from": {"type": "string", "description": "每天的起始时刻，如 19:00"},
    "clock_to": {"type": "string", "description": "每天的截止时刻，如 23:59"},
    **{name: {"type": "string", "description": "金额" + text} for name, (_, text) in _AMOUNTS.items()},
    "by": {"type": "string", "enum": [*GROUPS, RETURNED], "description":
           "合计怎么分。问谁最多填 对方，问有没有一出一入金额相同填 同额往返"},
    "order": {"type": "string", "enum": list(ORDERS), "description": "要看是哪几笔、最大一笔、最后一笔时选一种次序"},
    "limit": {"type": "integer", "minimum": 1, "maximum": LIST_ROWS, "description": "列几笔，问最大或最后一笔填 1"},
    "original": {"type": "boolean", "description": "问原件怎么写的时填 true"},
}}
# A column of remarks beside the summary stays with the original. Not found in the one is not absent from the other.
UNREAD = "这里只查了摘要，原件里单独的备注列未检索，不能说备注里也没有。"
# 3 万元 is 3万元: the model sets blanks of its own.
_WRITTEN = "contains(" + ",".join(f"regexp_replace({one},'[\\s\u3000\u00a0]','','g')" for one in ("coalesce({},'')", "?")) + ")"
DESCRIPTION = ("查钱的来往，合计和明细都由程序算好：一共多少、几笔、谁最多、跟谁来往、某段时间、某个摘要、某个流水号、最大或最后一笔、原件在哪。"
               "直接用，不必先查表结构。没说哪个账户就不填，默认本案全部本方账户，不要反问用户。")


@dataclass(frozen=True)
class Flow:
    number: int
    day: str
    payer: str
    payee: str
    currency: str
    amount: Decimal | None
    state: str = ""
    cells: tuple = ()  # As a line of any other table, with the place in the original.
    hourless: bool = False  # Hours are asked for, and the original of this one states the day alone.


@dataclass(frozen=True)
class Total:
    # None where several parties are on that side.
    payer: str | None
    payee: str | None
    way: str | None
    currency: str
    amount: Decimal | None
    count: int


@dataclass(frozen=True)
class Party:
    party: str
    label: str
    account: str | None = None
    own: bool = False


NOBODY = Party("", "未写对方")
REST = Party("rest", "收款方账上没有对应的部分")  # What of a payment no receipt covers: a fee, or a part.
SEVERAL = "等多个户名"  # What the label of an account with more than one name ends in.
SECONDS = 120  # For the statements written here. Those of the model keep their own limit.


@dataclass
class Sum:
    """One line of the sums. `kind`: 出 and 入 are between the own side and others, 内 between two of the case's own
    accounts, 外 between two others, None where neither side is written."""
    kind: str | None
    label: str | None
    currency: str
    payers: set = field(default_factory=set)
    payees: set = field(default_factory=set)
    count: int = 0
    amount: Decimal | None = Decimal(0)
    stated: int = 0  # The payments with an amount in this currency: one written in two is one in each, and one in all.
    ends: set = field(default_factory=set)  # The relations of the line, each by its two keys and its label.

    def add(self, payer, payee, one):
        amount = one.amount
        self.payers.add(payer)
        self.payees.add(payee)
        self.count += one.count
        self.stated += getattr(one, "stated", None) or one.count + getattr(one, "joined", 0)
        self.amount = None if None in (self.amount, amount) else self.amount + amount


def _split(one, part):
    """Beside the sum of one line, how much of it is certain and how much is open."""
    number, amount = part.get(one.currency or "", (0, Decimal(0)))
    if not number and amount == 0:
        return ""
    sure = _money(None if None in (one.amount, amount) else one.amount - amount)
    return f"，已确认 {one.stated - number} 笔 {sure}，待认定 " + (f"{number} 笔 " if number else "") + _money(amount)


def _alike(rows):
    """The parties each name stands for: of those the case's own accounts pay one another, of the payers, of the payees."""
    inside, payers, payees = defaultdict(set), defaultdict(set), defaultdict(set)
    for one in rows:
        if one.kind == "内":
            for party in one.payers | one.payees:
                inside[party.label].add(party.party)
        for parties, names in ((one.payers, payers), (one.payees, payees)):
            for party in parties:
                if not party.own:
                    names[party.label].add(party.party)
    return inside, payers, payees


KINDS = {"出": "付出", "入": "收入", "内": "本方账户之间互转", "外": "两边都不是本方",
         "名": "写着与本方相同或对得上的户名而没有账号，分不清是不是本方", None: "没有写明两方"}


def _remember_drawing(facts, case, canvas, ordered, selection=None):
    # Digest the very list supplied to the aggregate. Re-reading membership
    # here could attach the next drawing to a result computed on the first.
    # Match trace_review.canvas_membership without retaining an entire canvas.
    digest = sha256()
    for start in range(0, len(ordered), 4096):
        if start:
            digest.update(b",")
        digest.update(",".join(map(str, ordered[start:start + 4096])).encode("ascii"))
    current = (selection or Drawing(case, canvas)).selected(digest.hexdigest())
    if facts.drawing is None:
        facts.drawing = current
    elif current.retired.is_set() or not facts.drawing.matches(case, canvas, current.digest):
        # Never combine facts from two drawings, including across a follow-up.
        facts.drawing.retired.set()


@dataclass(frozen=True)
class Citation:
    """One place chosen by the program, never a source or position supplied by the model."""
    place: drill.Place
    label: str
    evidence: tuple | None
    drawing: Drawing
    reference: str = field(default_factory=lambda: uuid4().hex)
    retired: Event = field(default_factory=Event, compare=False, repr=False)


@dataclass
class Facts:
    """What the program has read for one question."""
    blocks: list = field(default_factory=list)
    # Records a free query or a drill showed.
    flows: dict = field(default_factory=dict)
    listed: set = field(default_factory=set)  # Those a result lists already.
    nothing: bool = False  # A free query found no record.
    lost: list = field(default_factory=list)  # Those queries, as DuckDB reads them.
    unshown: bool = False  # The last thing read were bare numbers of a free query, which are not shown.
    unread: str = ""  # Why the case could not be read for questions at all.
    uncompared: bool = False  # That is a comparison of its books that broke off: asking again does not help.
    unfinished: set = field(default_factory=set)  # What ran out of memory or time and was not asked again with success.
    empties: int = 0
    most: dict = field(default_factory=dict)  # Who of everyone paid or received the most, by the conditions. Told before all results.
    used: bool = False
    own: set = field(default_factory=set)
    # The other sides met most often, to tell a name from a word of the question.
    parties: list = field(default_factory=list)
    # The person's own words, and what the program has already objected to in reading them.
    question: str = ""
    files: list = field(default_factory=list)  # What the files it speaks of are called. The question itself is without them.
    pieces: set = field(default_factory=set)  # The parts of their paths.
    worded: str = ""  # The question with 文件 where it names one, for what looks at the work asked for.
    apart: str = ""  # Its clauses that speak of no file.
    objected: set = field(default_factory=set)
    # {(payer, payee): [whole sums]}, None among them where records had to be left out. With the documents' side
    # it is what canvas_library sets side by side.
    paid: dict = field(default_factory=dict)
    documents: list = field(default_factory=list)
    absent: set = field(default_factory=set)  # Numbers of contracts asked for that no document has.
    about: set = field(default_factory=set)  # What the one person of the question was searched by (canvas_named).
    alike: set = field(default_factory=set)  # What may be that person under another name, or a part of what is theirs.
    doubtful: bool = False  # Whether another one searched for may be that person.
    whole: tuple = ()  # (a name no record has, the two pieces it was searched by).
    trades: set = field(default_factory=set)  # Numbers that turned out to be a payment's.
    agreed: object = None
    nowhere: str = ""  # What to do about a number that neither the documents nor the books have.
    read: set = field(default_factory=set)  # The documents the question itself names.
    against: str = ""  # What the documents say was paid, set beside what the books have (canvas_claims).
    tied: set = field(default_factory=set)  # Results looked for by a word or number of the question itself.
    late: bool = False  # The program's own reading ahead was cut short.
    papers: set = field(default_factory=set)  # Numbers of papers the question names.
    orders: dict = field(default_factory=dict)  # {block: the order its records are listed in}
    books: tuple = ()  # The first and last day of the ledgers.
    spoken: bool = False  # Whether an amount was named earlier in the session (canvas_limits).
    numbers: list = field(default_factory=list)  # Of payments, as the question names them (canvas_asked).
    only: bool = False  # It asks for nothing but these payments.
    settled: set = field(default_factory=set)  # The program's own results that are the whole answer.
    beside: set = field(default_factory=set)  # Its results for the other side of the payment that was named.
    total: set = field(default_factory=set)  # Both ways together, where the model searched each by itself.
    queries: list = field(default_factory=list)  # What the free queries behind `flows` asked for, as the person is told.
    beyond: str = ""  # How many payments of the time asked about those queries did not find.
    refused: str = ""  # Why a search was not run, until another one is.
    undated: str = ""  # A time a search was to keep to and that is not read.
    everything: bool = False  # A free query without any condition read the whole books.
    complete: bool = False  # Whether they found every one.
    cut: str = ""  # What a free query left out of the time asked for, and is not shown for (canvas_free).
    surnamed: bool = False  # 周五福 is a party, and the question names it.
    known: dict = field(default_factory=dict)  # {the question's words for somebody of the books: their names} (canvas_kept).
    holders: set = field(default_factory=set)  # The names and numbers of the case's own side.
    remarks: list = field(default_factory=list)  # The summaries of the books.
    completed: set = field(default_factory=set)  # The results of searches the program made by itself for all that was asked.
    sources: list = field(default_factory=list)  # The files of the books, where the question names one.
    namesakes: list = field(default_factory=list)  # [周二], where a party of the case is called so, whatever the word was taken for.
    weekdays: dict = field(default_factory=dict)  # {周二: the parties of the case who are called so}.
    exact: set = field(default_factory=set)  # The limits searched by that some payment is exactly of.
    searches: list = field(default_factory=list)  # The days and hours of every search that was answered (canvas_hours).
    ahead: set = field(default_factory=set)  # What the program read before the model's first look.
    repeats: int = 0
    ways: dict = None  # {"payer": [names], "payee": [names]} as the question plainly puts them (`canvas_pairs.ways`).
    carried: set = field(default_factory=set)  # Results read for a file alone. The file tells them, and the answer does not.
    right: dict = None  # Of a file's conditions that contradict them: what to write instead.
    split: list = field(default_factory=list)  # The two directions of a file whose question names none.
    called: dict = field(default_factory=dict)  # Whom a file is called by that its conditions are not about.
    chain: list = field(default_factory=list)  # Several payments put whole one after the other (`canvas_pairs.chain`).
    none: bool = False  # Truly nothing in the books, and no question back.
    pair: tuple = ()  # (payer, payee) where the question says outright who paid whom.
    clear: bool = False  # It asks of nothing but what the one paid the other.
    shown: bool = False  # The pair's own sum was given: what is asked after it is the model's.
    plain: bool = False  # It asks for no more than their whole sum.
    held: frozenset = frozenset()  # What else `first` was held to.
    alone: str = ""  # The one of the case's several own people the question names.
    first: str = ""  # The result that answers the question's own pair. It is shown before all others.
    # What was read for the last question of the same session that read anything.
    earlier: object = None
    complete_rows: canvas_scope.Receipt | None = None  # Only an uncut, single selection may be repeated.
    delivered: canvas_scope.Receipt | None = None  # Confirmed by the program's final answer.
    repeat: canvas_scope.Receipt | None = None  # A fresh request to read that selection again.
    within: str = ""  # The previous answer's verified direction, only for a new ranking.
    unlisted: bool = False  # A partial list cannot define a population for the next turn.
    words: str = ""  # With the names of files, outside literal titles and memo values.
    literal_memo: str = ""
    literal_issue: str = ""
    exclusions: tuple = ()  # Typed negative roles. The original words still bind each retry and page.
    carry: object = None  # Reads a result for a file the Agent makes (case_database_review.for_canvas).
    carrier_stamps: dict = field(default_factory=dict, repr=False)
    # A quote, price, or statement about a missing document belongs to
    # the library edition and case that supplied it. Never send its grant.
    library_read: tuple | None = field(default=None, repr=False)
    drawing: Drawing | None = field(default=None, repr=False)
    generation: int | None = None
    places: dict[drill.Place, Citation] = field(default_factory=dict, repr=False)
    cited: dict[str, Citation] = field(default_factory=dict, repr=False)

    def drawing_current(self, case, canvas, *, citations=False):
        # A historical answer shows no links. A live answer must check every
        # displayed link against the same population, even without a ranking.
        views = {link.drawing for link in self.cited.values()} if citations else set()
        if self.drawing is not None:
            views.add(self.drawing)
        if not views:
            return True
        if any(view.retired.is_set() for view in views):
            return False
        from . import trace_review
        with database.committed(case):
            digest = trace_review.canvas_membership(case, canvas)
        return all(view.matches(case, canvas, digest) for view in views)

    def ask(self, question):
        """Takes the person's words. Where a file lies is no word to look up in the case."""
        self.words, self.literal_memo, self.literal_issue = canvas_scope.literals(question)
        if len(question.encode("utf-16-le", "surrogatepass")) >= 4000:
            self.literal_issue = "问题可能已被截断，无法核对全部条件。请缩短问题后再查。"
        self.question, self.files, self.pieces, self.apart, self.worded = canvas_paths.split(self.words)
        self.exclusions = ()
        if self.literal_issue or not re.search(rf"{canvas_asked._EXCLUDE}|以外|之外", self.question):
            return
        positive, self.exclusions, issue = canvas_asked.exclusions(canvas_asked.book_words(self))
        self.literal_issue = self.literal_issue or issue
        if self.exclusions:
            self.question = positive

    def kept(self):
        """What was read so far, to `back` out of a search that asked for nothing of the person's."""
        return {name: copy(value) if isinstance(value, (list, set, dict)) else value for name, value in vars(self).items()}

    def back(self, kept):
        vars(self).update(kept)

    def anew(self, cut):
        """Takes back the searches that stopped short, or what free queries showed where nothing else was read."""
        if not self.searches:
            self.flows, self.nothing, self.lost, self.queries, self.everything = {}, False, [], [], False
        self.searches = [one for one in self.searches if one not in cut]
        kept = {one.block for one in self.searches}
        gone = {one.block for one in cut} - kept
        self.blocks = [one for one in self.blocks if one not in gone]
        for one in cut:
            if one.most not in {other.most for other in self.searches}:
                self.most.pop(one.most, None)
        # A free query may show them again.
        places = lambda blocks: {int(flow) for block in blocks for flow in listed_flows(block)}  # noqa: E731
        self.listed -= places(gone) - places(self.blocks)
        if self.first in gone:
            self.first, self.held, self.shown = "", frozenset(), False
        self.repeats = 0

    def found(self):
        return [one for one in self.blocks if one not in self.documents and not one.startswith(NONE)]


NONE = "**没有查到"
PAIR = "pair"  # In `Facts.unfinished`: who pays whom in the question could not be looked up.
CURRENCIES = {"人民币": "CNY", "元": "CNY", "块": "CNY", "¥": "CNY", "￥": "CNY", "RMB": "CNY", "美元": "USD", "美金": "USD", "$": "USD",
              "US$": "USD", "港币": "HKD", "港元": "HKD", "HK$": "HKD", "欧元": "EUR", "€": "EUR", "英镑": "GBP", "£": "GBP",
              "日元": "JPY", "澳元": "AUD", "加元": "CAD", "新元": "SGD", "韩元": "KRW", "卢布": "RUB", "澳门元": "MOP"}
FEW = 5  # So few records are shown with their total: what each was for is part of the answer.


class Refused(Exception):
    pass


def repeated(facts, block):
    """A second look that finds the same is told so, in place of the same page to read once more."""
    if block in facts.blocks:
        facts.repeats += 1
        told = f"这项已经查过，结果与 [[R{facts.blocks.index(block) + 1}]] 相同。"
        return told + (f"前面有一次查询没有执行：{facts.refused}那次要查的还没有查，改好再查。" if facts.refused else "不要再换词查，直接结束答复。")
    return ""


def _text(value):
    # A cell is shown as text: it may not become a picture or a link of the page.
    return plain(database._cell(value, 60)) if value is not None else "未写"


def plain(text):
    return re.sub(r"(?<=\])(?=[(\[:])|(?<=!)(?=\[)", " ", text.replace("<", "＜").replace("`", "'"))


# A place in an original, which the panel opens (static/app.js `FundsRecordLocate`). The model reads its words only.
_TARGET = r"ftrow:([1-9][0-9]{0,18})(?::([0-9a-f]{32}))?"
_LINK = re.compile(r"\[((?:\\.|[^\\\]])*)\]\(" + _TARGET + r"\)")
_PLACE = re.compile(r"\]\(" + _TARGET + r"\)")


def listed_flows(block):
    return [match[1] for match in _PLACE.finditer(block)]


def presented(facts, result):
    # Only the links in the final program answer survive the publication checks.
    shown = {match[2] for match in _PLACE.finditer(result) if match[2]}
    facts.cited = {item.reference: item for item in facts.places.values() if item.reference in shown}
    return result


def unlinked(text, *, markdown=False):
    if markdown:
        return _LINK.sub(r"\1", text)  # Keep the escaped filename literal in the historical table.
    return _LINK.sub(lambda found: re.sub(r"\\(.)", r"\1", found[1]), text)


def _linked(words, flow, citation=None):
    words = re.sub(r"([\\\[\]*_~])", r"\\\1", words)
    suffix = f":{citation.reference}" if citation else ""
    return f"[{words}](ftrow:{flow}{suffix})"


# A sheet may literally be named with a quote, a backtick or a vertical bar. Retain the
# original text in Office. In Markdown escape reserved characters, including the escape
# marker itself, without collapsing two distinct source names into one display label.
_LOCATION_ESCAPES = str.maketrans({c: f"%{ord(c):02X}" for c in "%|<`\r\n"})


def _location_part(value, office):
    # Only names containing a boundary or the quoting marks need quoting.
    # One name containing the separator cannot read as two components.
    if any(t in value for t in (" · ", "；", "「", "」", "〔", "〕")):
        value = "「" + value.replace("「", "「「").replace("」", "」」") + "」"
    return value if office else value.translate(_LOCATION_ESCAPES)


def located(case_id, records, *, for_office=False, clocks=None):
    """{(source, record): where it stands}, as whoever imported it knows it: the file's own name, the member of an
    archive, the sheet, and the row. Folder imports are stored in a registered archive. Its name alone does
    not prove that the person imported a directory."""
    if not records:
        return {}
    from .. import rar_archive
    with database.committed(case_id):
        database.give_way(case_id)
        # Only the requested, cited locations. These cells supply spelling, never rank.
        printed = """,json_extract_string(r.details_json,'$.source_time_evidence') clock_cells,
                json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),
                                    '$.row.trade_time_original') original_clock""" if clocks is not None else ""
        rows = books.q_raw(f"""with scope as (
                select source_id,filename,case_id,
                       row_number() over (partition by filename order by imported_at,source_id) same_number,
                       count(*) over (partition by filename) namesakes
                from import_sources where case_id=?),
            wanted as (select distinct unnest(?::varchar[]) source_id, unnest(?::bigint[]) record_no)
            select r.source_id,r.record_no,s.filename,s.same_number,s.namesakes,r.member_path,r.source_row,
                json_extract_string(r.details_json,'$.sheet') sheet,json_extract_string(r.details_json,'$.document_page') page,
                json_extract_string(r.details_json,'$.document_line') line,
                json_extract_string(session.result_json,'$.table_summary.member_names') names{printed}
            from import_records r join scope s on s.case_id=r.case_id and s.source_id=r.source_id
            join wanted w on w.source_id=r.source_id and w.record_no=r.record_no
            left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id""",
            [case_id, [source for source, _ in records], [record for _, record in records]])
    found = {}
    for row in rows:
        if clocks is not None:
            clocks[row["source_id"], row["record_no"]] = row["original_clock"], row["clock_cells"]
        path = re.sub(r"(?:^|/)worksheets/\d{4}$", "", row["member_path"] or "")
        shown = json.loads(row["names"] or "{}")
        shown = re.sub(r"(?:^|/)worksheets/\d{4}$", "", shown.get(row["member_path"], shown.get(path, path)))
        filename = row["filename"]
        packed = filename.lower().endswith(tuple(rar_archive.ARCHIVE_SUFFIXES))
        # A flat directory member must differ from the same standalone
        # filename. table.csv is synthetic only for a standalone document.
        display_member = path and (packed or path not in ("table.csv", filename))
        parts = [filename, shown if display_member else None,
                 None if row["page"] else row["sheet"]]
        distinction = f"〔同名原件 {row['same_number']}〕" if row["namesakes"] > 1 else ""
        found[row["source_id"], row["record_no"]] = distinction + " · ".join(
            _location_part(part, for_office) for part in parts if part) + (
                f" 第 {row['page']} 页第 {row['line']} 笔" if row["page"] else f" 第 {row['source_row']} 行")
    return found


def _money(value):
    return "无法合计" if value is None else format(value, ",f")


def _table(head, rows):
    return "\n".join(["| " + " | ".join(head) + " |", "|" + " --- |" * len(head),
                      *("| " + " | ".join(row) + " |" for row in rows)])


def _arguments(target):
    given = {key: value.strip() if isinstance(value, str) else value for key, value in target.items()}
    given = {key: value for key, value in given.items() if value not in ("", None)}
    if unknown := set(given) - set(SCHEMA["properties"]):
        raise Refused("没有这个参数：" + "、".join(sorted(unknown)))
    for name in given:
        kind = {"limit": int, "original": bool}.get(name, str)
        if type(given[name]) is not kind:
            raise Refused(f"{name} 的写法不对。")
    if given.get("money", next(iter(MONEY))) not in MONEY:
        raise Refused("money 只能从所列两种里选。")
    for name in _TEXTS:
        if len(given.get(name, "")) > 60:
            raise Refused(f"{name} 太长。")
    for names, shape, sample in ((("clock_from", "clock_to"), _CLOCK, "19:00"),):
        for name in names:
            if name in given and not re.fullmatch(shape, given[name]):
                raise Refused(f"{name} 请写成 {sample}。")
    for name in _AMOUNTS:
        if name in given:
            try:
                given[name] = Decimal(given[name].replace(",", "").replace("，", ""))
            except InvalidOperation:
                raise Refused(f"{name} 请只写数字，如 10000。") from None
            if not given[name].is_finite():
                raise Refused(f"{name} 请只写数字，如 10000。")
    if given.get("at_least") == 0:
        del given["at_least"]
    # A word for sorting that is none, or one that belongs to grouping, leaves out no payment: the search runs all the same.
    ways = SCHEMA["properties"]["by"]["enum"]
    by, order = given.pop("by", None), given.pop("order", None)
    for name, value in (("by", by if by in ways else order if order in ways else None),
                        ("order", order if order in ORDERS else by if by in ORDERS else None)):
        if value:
            given[name] = value
    if nobody := next((given[name] for name in ("payer", "payee", "party") if re.fullmatch("(?:对方|收款|付款|双方)(?:账户|账号|户名|人|方)?", given.get(name, ""))), None):
        raise Refused(f"“{nobody}”不是名称。写出这个人的姓名或账号再查，没有就不填。")
    if re.fullmatch(r"(?:支出|付出|转出|付款|出账|收入|收款|转入|进账|入账|流入|流出|往来|来往)", given.get("summary", "")):
        raise Refused("summary 只填用户点名的摘要原字。支出、收入用 money 选。")
    given["limit"] = min(max(given.get("limit", 10), 1), LIST_ROWS)
    for name in ("payer", "payee", "party"):
        # 本案全部本方账户 is the case's own side put at length, and no name to look for.
        if re.fullmatch(r"(?:本案|全案|全部|所有|的)*本方(?:的|名下|全部|所有|银行)*(?:账户|账号|户主)?|(?:本案|全案|全部|所有|的)+(?:银行)?账户", given.get(name, "")):
            given[name] = OWN
    if given.get("payer") in OWN_WORDS and given.get("payee") in OWN_WORDS:
        raise Refused("付款方和收款方不能都填本方。只填问到的那一边。")
    return given


# Which way a question asks, 他 standing for the case's own side. An objection to the right choice does more harm
# than none to a wrong one: only what leaves no doubt counts.
_KIN = r"(?!的?(?:弟|哥|姐|妹|妻|夫|父|母|爸|妈|儿|女|老|公司|朋友|同|家))"
_GIVES = r"(?:借|付|转|打|汇|还|退)给[了过]?"
_PAID = re.compile(rf"(?:^|他)(?:一共|总共|共|都|又|还)*{_GIVES}(?!他)|他给(?!他)|给了?谁|收[到了过]?他{_KIN}")
_RECEIVED = re.compile(rf"[借付转打汇还退]?给[了过]?他{_KIN}(?:付)?|他收(?!的)[到了过]?")
# These say it only where no other party is named, who may be the one that pays or receives.
_PAID_WORD = re.compile(r"花了|花出|花得|花掉|支出|转出|付出|给出去|流出|出账|借出")
_RECEIVED_WORD = re.compile(r"收入|进账|收进|收到|转入|进来|流入|入账|收了?多少")


# 最近三个月 is a span, 最近一次 a place in time.
_SPAN = re.compile(r"最近[\d一二两三四五六七八九十半几]*个?(?:天|日|周|星期|礼拜|月|季度|年)")
_FIRST = {"金额从大到小": r"最大|最高|金额最多|最多的?[一那]?笔", "金额从小到大": r"最小|最低|金额最少|最少的?[一那]?笔",
          "时间从早到晚": r"最早|(?<!倒数)第一(?=[笔次])|首(?=[笔次])|头一(?=[笔次])", "时间从晚到早": r"最近|最后|最晚|最新|倒数第一(?=[笔次])"}


_NUMBER = r"[\d,.一二两三四五六七八九十百千万亿]++多?(?!个?[天日周月年次笔人家成倍半位号点]|个|分之)(?:块|元|美元|美金|港币|港元)?钱?"
_NOT = r"(?:不|没有?|未|别)"
_BELOW = re.compile(rf"{_NUMBER}(?:以下|以内)|(?:不到|不足|{_NOT}(?:超过|大于|高于|多于)|(?<![不没未有])(?:低于|少于|小于)){_NUMBER}")
_ABOVE = re.compile(rf"{_NUMBER}以上|(?:{_NOT}(?:低于|少于|小于)|(?<![不没未有])(?:超过|大于|高于|多于)){_NUMBER}")
# 去掉一千以下的 asks for the rest.
_REST = re.compile(r"去掉|除了|除去|除开|不算|不含|不要|不看|不包括|剔除|排除|扣除|其余|其他|其它|剩下|另外")


def _asked_side(question):
    """over or under, the side of the amount the question names, or None where it names both or neither."""
    if _REST.search(question):
        return None
    question = question.replace("有没有", " ")  # 有没有超过三万的 is not 没有超过.
    below, above = bool(_BELOW.search(question)), bool(_ABOVE.search(question))
    return None if below == above else "under" if below else "over"


def _asked_order(question):
    """The order whose first record the question asks for, or None where it names none or several."""
    question = _SPAN.sub(" ", question)
    if _REST.search(question) or re.search("大额|小额|金额[排前]|从大到小|从小到大|[之以]后|[之以]前|最近[^，,。]{0,6}(?:几|多少)[笔次]", question):
        return None
    found = [order for order, words in _FIRST.items() if re.search(words, question)]
    return found[0] if len(found) == 1 and re.search(
        rf"(?:{_FIRST[found[0]]})[^，,。]{{0,4}}[笔次]|[笔次][^，,。]{{0,4}}(?:{_FIRST[found[0]]})", question) else None


def _asked_way(question, own, parties):
    """payer or payee, the side the case's own accounts are on in the question, or None."""
    for name in sorted(filter(None, own), key=len, reverse=True):
        question = question.replace(name, "他")
    # 给我查一下 gives nobody anything, and 他人 is not him.
    question = re.sub(r"(?:发|还|拿|交|写|列|说|讲)?给我们?(?!的|钱|付|转|打|汇|还|退|借)", " ", question)
    question = re.sub(r"其他人?|[他她]人|别人|[他她]们", "对方", question)
    question = re.sub(r"本方|本人|[她我](?!们)", "他", question)
    named = bool(re.search("对方|谁|哪个人|哪些人|哪家|收款人|付款人", question)) or any(name[at:] in question or name[:at + 2] in question for name in parties for at in range(len(name) - 1))
    found = {}
    for side, sure, word in (("payer", _PAID, _PAID_WORD), ("payee", _RECEIVED, _RECEIVED_WORD)):
        rest = sure.sub(" ", question)
        rest = rest if named else word.sub(" ", rest)
        if rest != question:
            found[side] = rest
    if len(found) != 1:
        return None
    (side, rest), = found.items()
    return None if re.search("[收进入]" if side == "payer" else "[付支花出]", rest) else side


# 还 alone means given back. 还有, 还借 and the like only say "also".
_REPAID = re.compile(r"还(?!有|借|是|剩|想|会|能|在|没借)")


def _ours(value, own, parties):
    # A shop may have its keeper's name in its own: a party's whole name is that party's.
    return value in OWN_WORDS or value in own or value not in parties and any(value.lower() in name.lower() for name in own)


def _settled(given, own, parties):
    """The conditions with `money` put as payer or payee."""
    side = MONEY.get(given.pop("money", None))
    if side is None:
        return given
    if all(given.get(name, OWN) not in OWN_WORDS for name in ("payer", "payee")) and given["payer"] != given["payee"]:
        return given  # Who paid whom is said in full.
    other = "payee" if side == "payer" else "payer"
    if (side not in given or _ours(given[side], own, parties)) and not (other in given and _ours(given[other], own, parties)):
        given.setdefault(side, OWN)
        if given.get("by") != RETURNED and other not in given and given.get("party", OWN) not in OWN_WORDS and not _ours(given["party"], own, parties):
            given[other] = given.pop("party")  # The same records, and the other direction is told along with them.
        return given
    # The two say opposite things. Neither is guessed at: both directions are shown, each with its sides named.
    named = [given.pop(name) for name in ("payer", "payee") if name in given]
    if named := [name for name in named if name not in OWN_WORDS]:
        given.setdefault("party", next((name for name in named if not _ours(name, own, parties)), named[0]))
    return given


def _way_named(sides):
    payer, payee = sides.get("payer"), sides.get("payee")
    return f"{payer}付给{payee}" if payer and payee else f"{payer}付出" if payer else f"{payee}收进"


# The snapshot's records with both sides as the canvas draws them (canvas_sums.ROWS).
_BASE = "with base as (select * from sided_rows)\n"

# A fragment may name several originals. A filename must name just one original or
# one member, even when that workbook has several sheets. Use the displayed path
# to find it and the registered path to distinguish members with identical labels.
_FRAGMENTS = """select source_id,sheet,has_suffix from file_members, (select lower(?) wanted)
    where contains(lower(file),wanted) or contains(lower(filename),wanted) or contains(lower(member_name),wanted)"""
_FILES = """select source_id,sheet,has_suffix,
        case when wanted not in (lower(file),lower(filename))
             then regexp_replace(sheet,'(^|/)worksheets/[0-9]{4}$','') end member
    from file_members, (select lower(replace(?,chr(92),'/')) wanted)
    where wanted in (lower(file),lower(filename),lower(member_name),lower(regexp_extract(member_name,'[^/]+$')),
                     lower(filename||'/'||member_name),lower(filename||' · '||member_name))"""


def _explicit(file):
    ending = canvas_paths.ending(file)
    return bool(ending and len(file) > len(ending) or re.fullmatch(r"[0-9]{8}-[1-9][0-9]*-[1-9][0-9]*号检材", file))


def _supports(file):
    return f"""select r.*,m.has_suffix from ledger_supports r join ({_FILES if _explicit(file) else _FRAGMENTS}) m using(source_id,sheet)"""


def _details(file, params):
    """Choose one matching location per flow, in the same order as case_database._CHOSEN_SQL."""
    if not file:
        return _BASE, params
    return f"""with matched as ({_supports(file)}
            qualify row_number() over (partition by r.flow_no order by {database.SOURCE_ORDER})=1),
        base as (select b.* replace (s.source_id as source_id,s.record_no as record_no,s.file as file,
                s.sheet as sheet,s.src_row as src_row)
            from sided_rows b join matched s using(flow_no))\n""", [file, *params]


def _moment(when, day_alone):
    return "未写" if when is None else str(when.date() if day_alone else when)


def _printed_clock(when, utc, precision, cells, day_alone):
    """Echo the cited transaction clock, never an interval endpoint or an unrelated posting time."""
    original, raw = cells
    if when is None or (day_alone and precision != "hour"):
        return _moment(when, day_alone)
    parts = []
    if precision in ("hour", "minute", "second", "fraction") and table_time_formats.validate_source_time_evidence(raw):
        parts = time_precision.transaction_cells(json.loads(raw))
    if utc is not None:
        # Some two-ended rows carry the offset only in the transaction cell.
        # Preserve its spelling only when it denotes the registered instant.
        key = utc.isoformat(timespec="microseconds") + "Z"
        if original and table_time_formats.source_time_value(original, compact_offset=True)["utc"] == key:
            return _text(original)
        return next((_text(e["raw"]) for e in parts if e["utc"] == key), str(utc) + "Z")
    if parts:
        if len(parts) == 1:
            return _text(parts[0]["raw"])
        if len(parts) == 2:
            from .. import table_import
            for day, clock in (parts, parts[::-1]):
                if table_import._date_only(day["raw"]) and not table_import._date_only(clock["raw"]):
                    return _text(day["raw"] + " " + clock["raw"])
    if precision == "minute" or (not precision and not when.second and not when.microsecond):
        return when.isoformat(sep=" ", timespec="minutes")
    return _moment(when, day_alone)


_MOVED = {"payer": r"(?:付|支出|转出|转账|汇出|汇款|花|打(?:的|出的?)?钱|出(?:的)?钱)", "payee": r"(?:收|转入|汇入|进账|入账|拿到|得到)"}
_WHO = r"(?:谁|哪些人|哪一?个(?:人|公司|单位|户名|[收付]款(?:方|人))|哪[家位]|哪一?方)"
_ONE_SIDE = re.compile("[给向跟和与从被他她它我]|本方|对方")  # Whose dealings are asked about, not everyone's.
_NO_SUM = re.compile("笔|次|账户|哪个月|几月|每个?月|月份|哪一?天|每天|几号|摘要|时间最多|最多(?:不|只|能|可)")


@dataclass
class _Account:
    label: str
    amount: Decimal = Decimal(0)
    less: Decimal = Decimal(0)  # At most this much of it falls away with the open questions.
    several: bool = False  # Holds more than one name, so it may be another's too.


@dataclass
class _Leaders:
    """One currency: who is certainly ahead. A name on several accounts may be one person or several."""
    people: dict = field(default_factory=dict)  # name -> account -> _Account
    within: dict = field(default_factory=dict)  # (name, account) -> paid to another account of the same name
    open: Decimal = Decimal(0)  # May be anybody's.
    turned: dict = field(default_factory=dict)  # name -> what would be this one's if an open direction is the other one
    waits: Decimal = Decimal(0)  # Counted nowhere or in question, and may be anybody's.
    unread: bool = False

    def best(self, currency, own):
        """Those ahead with one account at its least of everyone else at their most: of all, or of the own side or the others."""
        people = {who: accounts for who, accounts in self.people.items() if own is None or (OWN in accounts) is own}
        least = {who: max((one for account, one in accounts.items() if own is None or (account == OWN) is own), key=lambda one: one.amount) for who, accounts in people.items()}
        top = max((one.amount for one in least.values()), default=0)
        lead = [who for who, one in least.items() if one.amount == top]
        if not top or self.unread:
            return [], ""
        chosen = [least[who] for who in lead]
        # Another account of the name, with what it paid within the name, may be a person of its own and ahead.
        if any(who in lead and people[who].get(account) is not least[who] and amount + (people[who][account].amount if account in people[who] else 0) > top
               for (who, account), amount in self.within.items()):
            return [], ""
        shared = sum(one.amount for accounts in self.people.values() for one in accounts.values() if one.several and not any(one is other for other in chosen))
        # The own side's name on another account may be the own side or one more of the others.
        loose = 0 if own is not False else sum(one.amount for accounts in self.people.values() if OWN in accounts for account, one in accounts.items() if account != OWN) + sum(
            amount for (who, account), amount in self.within.items() if account != OWN and OWN in self.people.get(who, ()))
        moved = lambda who: sum(amount for (name, _), amount in self.within.items() if name == who)  # noqa: E731
        most = lambda who: sum(one.amount for one in people.get(who, {}).values()) + moved(who) + self.turned.get(who, 0)  # noqa: E731
        others = {who for who in {*people, *self.turned} if who not in lead} | ({who for who, _ in self.within if who not in self.people} if own is not True else set())
        doubt = self.open + self.waits + shared + loose
        if min(one.amount - one.less for one in chosen) <= max(map(most, others), default=0) + doubt:
            return [], ""
        if len(lead) > 1 and (doubt or any(one.less for one in chosen) or not self.turned.keys().isdisjoint(lead) or any(len(people[who]) > 1 or moved(who) for who in lead)):
            return [], ""
        notes = ["同名另有账户，没有合并"] * any(len(people[who]) > 1 for who in lead)
        if beside := sum(map(moved, lead)):
            notes.append(f"另有 {currency} {_money(beside)} 是同名账户之间的往来，没有计入")
        return lead, f"{'、'.join(_text(one.label) for one in chosen)}，{currency} {_money(top)}" + (f"（{'；'.join(notes)}）" if notes else "")

    def figures(self, unit):
        """The two with the largest sums where an open question keeps the first from being certain, each with what is certain of it."""
        every = sorted((one for accounts in self.people.values() for one in accounts.values()), key=lambda one: -one.amount)[:2]
        return "，".join(f"{_text(one.label)} 合计 {unit} {_money(one.amount)}" + (f"（已确认 {_money(one.amount - one.less)}）" if one.less else "")
                        for one in every) if len(every) > 1 and (self.waits or self.turned or any(one.less for one in every)) else ""

    def why(self):
        every = [one for accounts in self.people.values() for one in accounts.values()]
        return [reason for reason, on in (
            ("同名的不同账户", bool(self.within) or any(len(accounts) > 1 for accounts in self.people.values())), ("有多个户名的账户", any(one.several for one in every)),
            ("户名不全、分不清是谁的或互相冲突的流水", self.open), ("待核的流水", any(one.less for one in every)),
            ("收付方向、币种或所问条件待定的流水", self.waits or self.turned), ("金额没有读出的流水", self.unread)) if on]


def _asks_most(question, names):
    """The sides asked about: payer for 谁付出的钱最多, payee for 谁收到的钱最多, of everyone in the books."""
    question = re.sub(r"\s|帮我|给我|告诉我|我想(?:知道|问|看|查)?|从(?:当前|这个)?画布上?", "", question)
    if _ONE_SIDE.search(question) or any(len(name) > 1 and name in question for name in names):
        return []
    top, asked = "(?:最多|总[额数]最[高大])", []
    for clause in re.split(r"[，,。；;？?！!]", question):
        if not _NO_SUM.search(clause):
            asked += [side for side, word in _MOVED.items() if re.search(rf"{_WHO}[^谁哪]{{0,8}}{word}[^谁哪]{{0,8}}{top}|{word}.{{0,8}}{top}的?.{{0,6}}?{_WHO}", clause)]
    return list(dict.fromkeys(asked))


def _numbered(side, value):
    """Use the ledger's resolved endpoint, or a card on this posting's own side only."""
    own_way = {"payer": "出", "payee": "入"}[side]
    return (f"({side}_key in (select endpoint from party_numbers where number=?) or (way='{own_way}' and own_card=?))",
            [value, value])


def _named(side, value):
    """A person or account on one side: the whole name where the case has it, else part of one, or the whole number.
    What one record leaves out or writes otherwise, another of the same account may say (canvas_sums.ask)."""
    numbered, params = _numbered(side, value)
    if canvas_sums.account_number(value):
        return numbered, params
    own_way, like = {"payer": "出", "payee": "入"}[side], canvas_sums.LIKE.format
    def written(name):
        # Looked for among the names there are, not in every record.
        return f"coalesce({name},'') in (select coalesce({name},'') from {side}_names where {like(name)})"
    return (f"({numbered} or (not exists ({canvas_sums.ENDPOINTS}) and ("
            f"{written(side + '_name')} or (way='{own_way}' and {written('own_name')})"
            f" or ({side}_key,{side}_written) in (select key,written from asked_names where asked=? and state in ('named','same')))))",
            [*params, *([value] * 9)])


def _unseen(db, value):
    """Whether no record has it, in any name or number."""
    return not db.execute("select count(*) from ledger_rows where contains(lower(concat_ws(' ',own_name,own_account,own_card,"
                          "payer_name,payer_account,payee_name,payee_account,peer_name,peer_account)),lower(?))", [value]).fetchone()[0]


# The numbers no record of the case names, under whichever end they were read.
_NAMELESS = """select key from parties where account is not null
    and party not in (select q.party from party_names n join parties q using(key) where n.name<>'')
    and key not in (select key from party_names where (whole,coalesce(number,key)) in (select whole,coalesce(number,key) from party_names where name<>''))"""


def _unstated_exclusion(field, value):
    if field == "trade_no":
        return "流水号", "nullif(trim(trade_no),'') is null"
    label = "收款方" if field == "payee" else "付款方"
    if isinstance(value, canvas_sums.AccountNumber):
        return label + "账号", f"nullif(trim({field}_account),'') is null"
    return label + "户名", f"{field}_key is null or {field}_key in ({_NAMELESS})"


def asked_window(facts):
    """One unambiguous stretch for checking both ends of a free query and its details."""
    stretches = canvas_dates.hours(facts.question)
    if len(stretches) != 1 or len(stretches[0]) != 1:
        return None
    start, stop = stretches[0][0]
    window = {"clock_from": start, "clock_to": stop}
    if facts.books and all(facts.books):
        period = canvas_limits.read(facts.question, *facts.books, {*facts.own, *facts.parties})
        days = period[0] if period else canvas_free.span(facts.question, facts.books)
        if days and (period or days != tuple(facts.books)):
            window["when"] = [days]
    return window


def _window(given, *, possible=False):
    """The whole printed interval must fit. For the separate uncertainty notice, any overlap suffices.

    The last minute is included in full. A night starts on the requested day,
    so the two parts test different calendar dates, even for the same print.
    """
    spans, weekly = given.get("when"), given.get("weekly")
    day, previous, days, label = "true", "true", [], ""
    if spans is not None:
        days = [[str(a) for a, _ in spans]] if weekly else [str(edge) for span in spans for edge in span]
        label = weekly or "、".join(str(a) if a == b else f"{a} 至 {b}" for a, b in spans)

        def within(value):
            if weekly:
                return f"list_contains(?::date[],{value})"
            return "(" + " or ".join([f"{value} between ?::date and ?::date"] * len(spans)) + ")"

        day, previous = within('"time"::date'), within('("time"::date - 1)')
    if not (given.get("clock_from") or given.get("clock_to")):
        return day, days, "时间：" + label

    start, stop = given.get("clock_from") or "00:00", given.get("clock_to") or "23:59"
    lo, hi = (f"""strftime(coalesce(_time_{side},"time"),'%H:%M')""" for side in ("lo", "hi"))
    first, last = (hi, lo) if possible else (lo, hi)
    if start <= stop:
        words = ("时间：" + label + "；" if label else "") + f"每天 {start} 至 {stop}"
        return f"({day} and {first}>=? and {last}<=?)", [*days, start, stop], words
    words = (label + (" 当晚" if weekly else " 每晚") if label else "每天") + f" {start} 至次日 {stop}"
    parts = [f"({day} and {first}>=?)", f"({previous} and {last}<=?)"]
    params = [*days, start, *days, stop]
    # With adjacent minutes there is no gap on a day covered by both nights.
    if not possible and (int(start[:2]) - int(stop[:2])) * 60 + int(start[3:]) - int(stop[3:]) == 1:
        parts.append(f'({day} and {previous} and "time" is not null)')
        params.extend([*days, *days])
    return "(" + " or ".join(parts) + ")", params, words


def _where(given, *, waiting=False):
    parts, params, said = [], [], []

    def add(sql, values, words):
        parts.append(sql)
        params.extend(values)
        said.append(words)

    for name, words in (("payer", "付款方"), ("payee", "收款方")):
        if name not in given:
            continue
        value = given[name]
        own = value in OWN_WORDS
        condition, values = (f"{name}_own", []) if own else _named(name, value)
        add(f"(match_payee and {condition})" if name == "payee" else condition, values, f"{words}：{OWN if own else value}")
    if given.get("party") and given["party"] not in OWN_WORDS:
        value = given["party"]
        (paid, values), (got, more) = _named("payer", value), _named("payee", value)
        add(f"({paid} or (match_payee and {got}))", [*values, *more], f"往来涉及：{value}")
    for value in given.get("without", ()):
        (paid, values), (got, more) = _named("payer", value), _named("payee", value)
        add(f"not coalesce(({paid} or {got}),false)", [*values, *more], f"不含：{value}")
    for value in given.get("without_summary", ()):
        add(f"not coalesce(({_WRITTEN.format('summary')}),false)", [value], f"摘要不含“{value}”")
    serials = []
    for field, value in given.get("excluded", ()):
        if field == "trade_no":
            serials.append(value)
            continue
        condition, values = _named(field, value)
        label = "收款方" if field == "payee" else "付款方"
        _, missing = _unstated_exclusion(field, value)
        add(f"(case when {condition} then false when {missing} then null else true end)", values, f"不含{label}：{value}")
    if serials:
        # Do not put a removed serial back in an Office detail or caption.
        add("nullif(upper(trim(trade_no)),'') not in (select unnest(?::varchar[]))", [serials],
            f"不含指定的 {len(serials)} 个交易流水号")
    if "currency" in given:
        unit = given["currency"]
        if isinstance(unit, canvas_scope.Currency):
            test = "not in" if unit.excluded else "in"
            add(f"nullif(upper(trim(currency)),'') {test} (select unnest(?::varchar[]))", [unit.spellings], f"币种：{unit}")
        else:
            code = CURRENCIES.get(unit.upper(), unit)
            add("upper(trim(currency)) in (upper(?),upper(?))", [code, unit], f"币种：{unit}")
    if "summary" in given:
        add(_WRITTEN.format("summary"), [given["summary"]], f"摘要含“{given['summary']}”")
    if "trade_no" in given:
        number = given["trade_no"]
        add("upper(trim(trade_no))=upper(?)", [number], f"流水号：{number}")
    if "file" in given:
        # A row still awaiting a direction has a physical location but no booked flow.
        file = given["file"]
        condition = (f"(source_id,sheet) in (select source_id,sheet from ({_FILES if _explicit(file) else _FRAGMENTS}))" if waiting else
                     f"flow_no in (select flow_no from ({_supports(file)}))")
        add(condition, [file], f"文件：“{file}”" if _explicit(file) else f"文件含“{file}”")
    if {"when", "clock_from", "clock_to"} & given.keys():
        add(*_window(given))
    same = given.get("at_least") is not None and given.get("at_least") == given.get("at_most")
    if same:
        add("amount=?", [given["at_least"]], f"金额等于 {given['at_least']:,f}")
    for name, (sign, words) in _AMOUNTS.items():
        if name in given and not (same and name in ("at_least", "at_most")):
            add(f"amount{sign}?", [given[name]], f"金额{words.split('，')[0]} {given[name]:,f}")
    return " and ".join(parts) or "true", params, "；".join(said)


def _nameless(one):
    """Neither end of a relation has an account."""
    return all((key or counterparty.LEAF_PREFIX).startswith(counterparty.LEAF_PREFIX) for key in (one.payer, one.payee)) and bool(one.payer or one.payee)


class Flows:
    """The canvas tool. One lives with each registration, like the facts it fills."""
    name = "case_db_summary"
    description, input_schema = DESCRIPTION, SCHEMA

    def __init__(self, facts, opened, canvas=None):
        self.facts, self.opened, self.canvas = facts, opened, canvas
        self.called = {}  # Each account asked for by name, and what it is called for that.
        self.carried = None  # What `rows` read last.
        self.named = {}  # What the file and the section are called that `rows` reads for.
        self.inside = False  # Only what went between the own accounts.
        self.each = False  # The program has chosen the sides itself: nothing of them is put right or asked back.
        self.selected = None
        self.selection = canvas_scope.Selection()
        self.export = None  # Set by `rows` while a file asks for the records of a result as well.
        self.others = set()  # What was told of others on a shared number, which leaves the asked person's sum as sure.

    def read(self, snap, target):
        """The text for the model. Less its last paragraph it is what the person is shown."""
        try:
            return self._read(snap, target)
        except Refused as error:
            if not str(error).startswith("核对条件") and "不是名称" not in str(error):
                self.facts.refused = str(error)
            raise

    def _read(self, snap, target):
        given = _arguments(target)
        self.facts.complete_rows = self.facts.delivered = None
        self.snap, self.sums = snap, {}
        asked = json.dumps(target, ensure_ascii=False, sort_keys=True)
        try:
            with database.checked_read(snap, "select flow_no from ledger_rows", timeout=SECONDS):
                block, places = self._block(snap.connection, given)
        except database.QueryError as error:
            if error.code in ("memory", "timeout"):
                self.facts.unfinished.add(asked)
            raise
        except canvas_sums.Moved:
            raise database.QueryError("snapshot_closed", "案件已有新的变化，请重试。") from None
        self.facts.unfinished.discard(asked)
        # Outside the snapshot's lock: the retained original is reread and verified.
        where = located(snap.case_id, [(place.source, place.record) for place in places])
        for place in places:
            position = plain(where.get((place.source, place.record)) or f"{place.member} 第 {place.row} 行")
            try:
                cells = json.loads(drill._original(snap, place, database.CHAR_LIMIT).text)
            except database.QueryError as error:
                block += f"\n\n{position}原件：{error}"
                continue
            self.opened(cells["source_id"])
            block += (f"\n\n原件 {position}原格："
                      + "；".join(f"{_text(head)} = {_text(value)}" for _, head, value in cells["列号、原表头、原值"]))
        database.check_support(snap)
        self.facts.none = empty = block.startswith(NONE)
        self.facts.shown = self.facts.shown or self.paired
        if self.answers:
            self.facts.first, self.facts.held = block, self.held
        if self.export is None:
            self.facts.searches.append(replace(self.searched, block=block))
            if self.facts.repeat or self.facts.within:
                self.facts.settled.add(block)
        if again := repeated(self.facts, block):
            return again
        self.facts.blocks.append(block)
        if self.export is not None:
            self.facts.carried.add(block)
        if any(str(target.get(name) or "\n") in self.facts.question for name in ("summary", "trade_no")):
            self.facts.tied.add(block)
        if self.order:
            self.facts.orders[block] = self.order
        self.facts.unshown, self.facts.cut, self.facts.refused = False, "", ""
        database.record(snap.case_id, digest_text=database.digest(asked),
                        tables=("ledger_rows", "source_records", "pending_members"), rows=block.count("\n| "), outcome="ok")
        note = ("\n\n以上结果由程序原样显示给用户，你写的话不会显示。还缺什么就接着查，查够了就只写用到的结果编号来结束，"
                f"这个结果是 [[R{len(self.facts.blocks)}]]。"
                + (f"另外已经写给用户：{''.join(self.facts.most.values())}" if self.facts.most else "")
                + "要看原件原格，用同样条件加 original 再查一次，不要去找文件。"
                + ("" if not empty else "用户说的流水号本案没有，这就是答案，不要改查别的，直接结束。" if str(target.get("trade_no", "")).strip().upper() in self.facts.numbers
                   else "先看条件是否填错，填错就改条件再查。" + self._parties()))
        return unlinked(block + note)

    def rows(self, snap, target, each=False, named=None, inside=False):
        """A result as a file of the Agent takes it: the same conditions, objections and sums as `read`, and every record
        behind them, each payment once. The program carries them into the file, so that the model copies no amount.
        `each`: one of the two directions of a question that names none. `named`: what the file and the section are
        called, for `_called`. `inside`: of the payments found, only those between two own accounts."""
        given = _arguments(target)
        if given.get("by") == RETURNED:
            raise Refused("同额往返不能直接写入文件。请换成按对方、月份或不分组。")
        target = {key: value for key, value in target.items() if key not in ("order", "limit", "original")}
        asked = re.sub(r"\s", "", self.facts.question)
        by = [name for name, words in _BY.items() if re.search(words, asked)]
        if len(by) == 1 and given.get("by", "不分组") == "不分组":
            target["by"] = by[0]
        self.export, self.target, self.each, self.named, self.inside = {}, target, each, named or {}, inside
        self.facts.right, self.facts.split, self.facts.none = None, [], False
        try:
            told = self.read(snap, target)
            if not self.export:
                raise Refused(told.split("\n\n以上结果由程序")[0].replace("**", ""))
            return self.export
        finally:
            self.export, self.each, self.named, self.inside = None, False, {}, False

    def _selection(self):
        facts = self.facts
        self.selection = canvas_kept.selection(facts)
        self.selected = None
        if self.selection.issue or facts.literal_issue:
            raise Refused(self.selection.issue or facts.literal_issue)
        for field, value in self.selection.exclusions:
            if field == "trade_no":
                continue
            db = self.snap.connection
            ends = canvas_sums.ask(db, value)
            if not isinstance(value, canvas_sums.AccountNumber) and (ends or not db.execute(
                    "select 1 from party_names where name=? limit 1", [value]).fetchone()):
                raise Refused("没有核对清楚要排除的户名，请指定完整户名或账号。")
            if ends and len(ends) > 1 and not canvas_kept.explicit_files(facts):
                raise Refused("要排除的号码对应多个账户，请指定原件或完整号码。")
        if not self.selection.drawing:
            return
        if self.canvas is None:
            raise Refused("未绑定当前画布，无法核对画布上的流水。")
        view = Drawing(self.snap.case_id, self.canvas)
        self.selected = sorted(canvas_sums.drawn(self.snap, self.canvas))
        _remember_drawing(facts, self.snap.case_id, self.canvas, self.selected, view)

    def _where(self, given, *, waiting=False):
        where, params, said = _where(given, waiting=waiting)
        parts = [said] if said else []
        if self.selected is not None:
            test = "not in" if self.selection.drawing == "画布外" else "in"
            where = f"({where}) and flow_no {test} (select unnest(?::bigint[]))"
            params = [*params, self.selected]
            parts.insert(0, self.selection.drawing)
        return where, params, "；".join(parts)

    def _read_ways(self, db):
        """What the question itself says of who pays whom. Read once."""
        facts = self.facts
        if "pair" not in facts.objected:
            facts.objected.add("pair")
            facts.pair, facts.alone = canvas_pairs.read(db, facts.question)
            facts.clear = bool(facts.pair) and canvas_pairs.clear(db, facts.question)
            facts.plain = facts.clear and canvas_pairs.plain(db, facts.question) == facts.pair
            facts.ways = canvas_pairs.ways(db, facts.question, getattr(facts.earlier, "ways", None),
                                           None if self.selection.exclusions else facts.words)
            facts.chain = canvas_pairs.chain(db, facts.question)

    def _fits(self, db, value, name):
        """Whether a condition's person is the one the question names, None being the case's own side."""
        if value in OWN_WORDS or name is None:
            mine = value if name is None else name
            return mine in OWN_WORDS or mine in self.facts.own and db.execute(
                "select count(distinct label) from parties where own").fetchone()[0] == 1
        if value == name:
            return True
        ends = canvas_sums.identifiers(db, value)
        if value.isdecimal() or ends:
            # Account membership on one side cannot stand for just one of
            # several accounts of a holder, or for a different holder on it.
            if len(ends) != 1:
                return False
            return db.execute("""select distinct key,name from party_names
                where (key=? or name=?) and name<>'' limit 2""", [ends[0][0], name]).fetchall() == [(ends[0][0], name)]
        return value in name or name in value

    def _holder(self, db, given):
        """Resolve a named endpoint before either the answer or the Office direction check."""
        if not (point := canvas_kept.numbered_holder(self.facts)):
            return given
        side, name = point
        if canvas_sums.identifiers(db, name):
            raise Refused(f"“{name}”同时是户名和账号，无法确认所指。请指定完整账号。")
        if given.get("trade_no") and given["trade_no"] in name:
            raise Refused(f"“{name}”是户名，不能用其中的数字作为流水号。")
        if "party" in given and given["party"] not in OWN_WORDS:
            given = {k: value for k, value in given.items() if k != "party"}
        return {**given, side: name}

    def _way(self, db, given, people):
        """In an answer, 林合成的付款 with 林合成 filled in as the receiver, or as either, is a slip: put right once, before
        anything is shown. What the model asks after that is its own next step. On the way to a file there is no such
        step: what is read of the wrong side would go into it, or beside it."""
        ways = self.facts.ways or {}
        if len(ways) != 1 or "way" in self.facts.objected and not (people and _TO_FILE.search(self.facts.question)):
            return None
        (side, names), = ways.items()
        if len(names) > 1:  # Of several, the one that is filled in.
            names = [name for name in names if people and all(self._fits(db, value, name) for value in people.values())]
        if len(names) != 1 or not all(self._fits(db, value, names[0]) for value in people.values()):
            return None
        settled = _settled(dict(given), self.facts.own, self.facts.parties)
        if (settled.get(side) == names[0] and re.search(r"\d", names[0] or "")
                and settled.get("payee" if side == "payer" else "payer") in OWN_WORDS):
            return None  # A named endpoint does not cancel the other side's condition.
        if settled.get(side) and self._fits(db, settled[side], names[0]) and not {"party", "payer", "payee"} - {side} & settled.keys():
            return None
        if names[0] in self.facts.own and any(settled.get(one) in OWN_WORDS and not self._fits(db, OWN, names[0]) for one in ("payer", "payee")):
            return None  # 本方 is all of several holders, and `_subject` says whether that one is meant.
        if names[0] and not people and canvas_pairs.first_of_two(self.facts.question, names[0], next((one for one in ("payer", "payee") if settled.get(one) in OWN_WORDS), None)):
            return None
        self.facts.objected.add("way")
        rest = {key: value for key, value in given.items() if key not in ("money", "party", "payer", "payee")}
        return {**rest, side: names[0] or OWN}

    def _directed(self, db, given):
        """The conditions of a file against the question: who pays and who receives is read here, not left to the model.
        A contradiction is refused with what to write instead. A question that names no direction gets both, apart."""
        facts, swapped = self.facts, {"payer": "payee", "payee": "payer"}
        if "trade_no" in given or not facts.question:
            return
        given = _settled(dict(given), facts.own, facts.parties)
        ways = facts.ways or {side: [name] for side, name in zip(("payer", "payee"), facts.pair)}
        rest = {key: value for key, value in self.target.items() if key not in ("money", "party", "payer", "payee")}
        if facts.chain:
            if self.each:
                return
            for payer, payee in facts.chain:
                facts.split.append({"name": _way_named({"payer": payer, "payee": payee}), "conditions": {**rest, "payer": payer, "payee": payee}})
            raise Refused("用户说了几笔往来，要分别列出。")
        if ways:
            if any(len(names) > 1 for names in ways.values()):
                # Several on one side: each gets a table, and none of them is left out.
                if not self.each:
                    for payer in ways.get("payer", [""]):
                        for payee in ways.get("payee", [""]):
                            sides = {side: name or OWN for side, name in (("payer", payer), ("payee", payee)) if name != ""}
                            facts.split.append({"name": _way_named(sides), "conditions": {**rest, **sides}})
                    self._own_file(db, given, [name for names in ways.values() if len(names) > 1 for name in names])
                    raise Refused("用户说了几个人，要分别列出。")
                return
            named = [name for names in ways.values() for name in names]
            fits = lambda value, names: any(self._fits(db, value, name) for name in names)  # noqa: E731
            if all(side in given and fits(given[side], names) for side, names in ways.items()) and (
                    "party" not in given or not fits(given["party"], named)):
                return
            right = {side: given[side] if side in given and fits(given[side], names) else names[0] or OWN for side, names in ways.items()}
            # Somebody whom only the model has filled in is no limit of the request, and would hide the payments to all others.
            facts.right = {**rest, **right}
            said = "，".join(f"{'、'.join(name or '本方账户' for name in names)}是{'付款方' if side == 'payer' else '收款方'}" for side, names in ways.items())
            raise Refused(f"条件和用户的要求相反或不全：用户要的流水里，{said}。“按收款方汇总”是分组，要列出的收款方、付款方是列名，都不是条件。")
        if self.each:
            return
        # Those the question names, whomever the model has filled in: each both ways, or what went between the two.
        people, between = canvas_pairs.named(db, facts.question)
        for one, other in [people, people[::-1]] if between else ():
            facts.split.append({"name": _way_named({"payer": one, "payee": other}), "conditions": {**rest, "payer": one, "payee": other}})
        for one in people if not between else ():
            for side in swapped:
                facts.split.append({"name": _way_named({side: one or OWN}), "conditions": {**rest, side: one or OWN}})
        if people:
            if not between:
                self._own_file(db, given, people)
            raise Refused("用户没有说清是付还是收。")
        sides = {name: given[name] for name in ("payer", "payee", "party") if given.get(name, OWN) not in OWN_WORDS}
        if len(sides) > 1:
            given = sides
        elif _ours(given.get("party", OWN), facts.own, facts.parties) and given.get("party", OWN) not in OWN_WORDS:
            # An own holder beside 本方 is that holder on either side.
            given = {name: value for name, value in given.items() if name == "party" or value not in OWN_WORDS}
        one = next(({name: given[name]} for name in ("party", "payer", "payee") if name in given), None)
        if not one:
            return
        first = {name: given[name] for name in ("payer", "payee") if name in given} or {"payer": given["party"]}
        if "party" in given and "party" not in one:
            rest["party"] = given["party"]
        elif len(first) == 1 and "party" in given and first != {"payer": given["party"]}:
            rest["party"] = given["party"]
        for sides in (first, {swapped[name]: value for name, value in first.items()}):
            facts.split.append({"name": _way_named(sides), "conditions": {**rest, **sides}})
        facts.split.sort(key=lambda one: "payer" not in one["conditions"])
        raise Refused("用户没有说明是付还是收。")

    def _called(self, db, given):
        """Holds the people a file and its section are called by to those of the conditions that are read in the end.
        `misnamed`: who is named there and has no part in them, so that nobody's payments stand under another's name;
        `turned`: words that say the direction nobody asked for, and the one that was; `absent`: whom the file alone names
        and this section is not about, which another section may be; `stated`: whether the conditions name one of them by
        themselves."""
        facts = self.facts
        if not self.named or "trade_no" in given:
            return
        if wrong := next(((one, way) for words in self.named.values() for one in words.split()
                          if (way := canvas_pairs.turned(db, one, facts.ways, facts.question))), None):
            facts.called = {"turned": list(wrong)}
            return
        if facts.right:
            return
        # 林合成付款（含周测试） is about 林合成. An account stands for its holder.
        heading, file = (canvas_pairs.people(db, re.sub(r"[（(](?:含|包括|包含)[^（）()]*[）)]", "", self.named.get(one, ""))) for one in ("heading", "file"))
        sides = lambda conditions: [conditions[one] for one in ("payer", "payee", "party") if conditions.get(one)]  # noqa: E731
        held = [value for conditions in [one["conditions"] for one in facts.split] or [given] for value in sides(conditions)]
        fits = lambda name, values: any(self._fits(db, value, name) or name not in OWN_WORDS and self._fits(db, name, value) for value in values)  # noqa: E731
        absent, wrong = [name for name in file if not fits(name, held)], [name for name in heading if not fits(name, held)]
        everyone = list(dict.fromkeys(heading + file))
        if everyone and not wrong and not any(fits(name, held) for name in everyone):
            wrong = everyone
        facts.called = {**({"misnamed": wrong} if wrong else {}), **({"absent": absent} if absent else {}),
                        **({"stated": True} if any(fits(name, sides(given)) for name in everyone) else {})}

    def _own_file(self, db, given, people):
        """给甲、乙各做一个 Excel: the file whose conditions name 甲 alone is 甲's. The others are told to be missing in it."""
        facts = self.facts
        each = canvas_pairs.own_files(db, facts.question)
        people = [one for one in people if one in each]
        # What the file is called says whose it is, whatever the model has filled in.
        called = [one for one in people if one and one in canvas_pairs.people(db, " ".join(self.named.values()))]
        meant = [one for one in people if one and any(self._fits(db, given[side], one) for side in ("payer", "payee", "party") if given.get(side, OWN) not in OWN_WORDS)]
        meant = called if len(called) == 1 else meant
        if len(meant) != 1 or len(people) < 2:
            return
        others = [_text(one) if one else OWN for one in people if one != meant[0]]
        facts.split = [{**one, "others": others} for one in facts.split if meant[0] in (one["conditions"].get("payer"), one["conditions"].get("payee"))]

    def against(self, snap, amounts):
        """Which of these amounts, written in the words of a file, are of the direction the question does not ask about."""
        found, self.snap, self.sums = [], snap, {}
        with database.checked_read(snap, "select flow_no from ledger_rows", timeout=SECONDS):
            db = snap.connection
            scope(self.snap, self.facts)
            self._selection()
            self._read_ways(db)
            ways = self.facts.ways or {side: [name] for side, name in zip(("payer", "payee"), self.facts.pair)}
            for sides in (ways, {{"payer": "payee", "payee": "payer"}[side]: names for side, names in ways.items()}) if ways else ():
                known = set()
                for name in ways[next(iter(ways))] if len(ways) == 1 else [None]:
                    held = {next(iter(sides)): name or OWN} if len(ways) == 1 else {side: names[0] or OWN for side, names in sides.items()}
                    self._people(db, held)
                    where, params, _ = self._where(self._predicates(held, materialized=True))
                    known |= {row[0] for row in db.execute(_BASE + f"select distinct amount from base where amount is not null and {where}", params).fetchall()}
                    for by in ("不分组", "对方", "月份"):
                        sums = {}
                        for one in self._grouped(db, by, where, params):
                            known.add(one.amount)
                            sums[one.currency] = None if None in (one.amount, sums.get(one.currency, 0)) else sums.get(one.currency, 0) + one.amount
                        known |= set(sums.values())
                found.append(known - {None})
        return [one for one in amounts if found and Decimal(one) in found[1] - found[0]]

    def _exported(self, db, given, where, params, title, notes):
        by, apart = given.get("by", "不分组"), False
        if by in ("不分组", "对方") and COUPLES.search(self.facts.question):
            # As in the answer: 本方 2 个账户 is not the payer or payee that was asked for.
            by, apart = "对方", True
        if self.inside:
            # As the canvas tells them: an undecided side is no own account.
            where, title = f"({where}) and kind='内'", "本方账户之间互转；" + title
        base, values = _details(given.get("file"), params)
        rows = db.execute(base + f""", chosen as (select *, row_number() over (partition by coalesce(fact_key,'flow:'||flow_no)
                order by flow_no) rn, bool_or(pending) over (partition by coalesce(fact_key,'flow:'||flow_no)) any_pending,
                list(struct_pack(source_id,record_no,sheet,src_row)) over (partition by coalesce(fact_key,'flow:'||flow_no)
                order by flow_no rows between unbounded preceding and unbounded following) places from base where {where})
            select flow_no,"time",payer_label,payer_account,payee_label,payee_account,currency,amount,summary,trade_no,places,
                fact_key is null conflicted,any_pending from chosen where rn=1
            order by "time" nulls last, flow_no limit ?""", [*values, EXPORT_ROWS + 1]).fetchall()
        if len(rows) > EXPORT_ROWS:
            raise Refused(f"符合条件的流水超过 {EXPORT_ROWS} 笔，一个文件放不下。请按时间、对方或金额缩小范围。")
        midnight = self._days_alone(db, [row[:2] for row in rows])
        grouped, sums = self._grouped(db, by, where, params, apart=apart), {}
        alike, lines = _alike(grouped), []
        for one in grouped:
            sides = self._shown(one, alike, by) if one.kind else ("方向未定", "方向未定")
            lines.append([*([one.label] if by in ("月份", "摘要") else []), *sides, one.currency or "未写", str(one.stated),
                          None if one.amount is None else format(one.amount, "f")])
            count, amount = sums.get(one.currency or "未写", (0, Decimal(0)))
            sums[one.currency or "未写"] = count + one.stated, None if None in (amount, one.amount) else amount + one.amount
        listed = {}
        for row in rows:
            count, amount = listed.get(row[6] or "未写", (0, Decimal(0)))
            listed[row[6] or "未写"] = count + 1, None if None in (amount, row[7]) else amount + row[7]
        if listed != sums:
            # A settled payment with unequal legs also has both original rows in the detail.
            warning = "其中有冲突或待核的流水。" if any(row[-2] or row[-1] for row in rows) else ""
            notes = [*notes, f"明细逐笔相加与分组合计不同。{warning}明细保留原流水金额，合计按画布口径计。"]
        if undecided := self._undecided(db, where, params, given)[0] + self._waits(db, given):
            notes = [*notes, undecided]
        gaps = []
        if not ({"without", "without_summary"} & given.keys()) and (left := canvas_pairs.left_out(db, canvas_kept.scoped_words(self.facts)[1])):
            if any(re.search("不包含|不包括|不含", part) for part in left):
                raise Refused("未能核实要排除的流水，请单独指定完整的账号、户名或流水号。")
            gaps.append(f"用户说的“{'；'.join(left)}”没有作为条件，表里没有去掉。")
        for limits in (canvas_hours, canvas_limits):
            if said := limits.told(self.facts, self.searched):
                gaps.append(said.replace("以上结果", "本表"))
        if missing := canvas_kept.file_limits(self.facts, self.searched):
            gaps.append(f"未核实的条件有{missing}，请按实际查询范围核对。")
        if gaps:
            # In several Office formats the notes follow the amounts. The
            # scope at the top must qualify the table before the first sum.
            title = "范围待核。" + "".join(plain(unlinked(one)) for one in gaps) + "实际查询：" + title
            notes = [*notes, *gaps]
        if self.facts.books and (said := canvas_dates.beyond(self.facts.question, *self.facts.books)):
            notes = [*notes, said]
        self.export.update(title=title, head=[*([by] if by in ("月份", "摘要") else []), "付款方", "收款方", "币种", "笔数", "合计"], sums=lines,
                           # An exchange can have two monetary columns or two details but one payment.
                           payment_count=sum(one.count for one in grouped),
                           notes=[plain(re.sub(r"\*\*", "", unlinked(one))) for one in notes], midnight=midnight, rows=rows)

    def _requested(self, given, *, materialized=False):
        if repeat := self.facts.repeat:
            # This is a request for all the previous rows, not a new model-selected
            # subset. Re-run its predicates and check the actual IDs below.
            given = {repeat.side: OWN, "order": "时间从早到晚", "limit": LIST_ROWS}
            self.facts.ways = {repeat.side: [None]}
            self.facts.objected.add("pair")
        elif self.facts.within:
            ranked = canvas_kept.refinement(self.facts)
            if not ranked or self.export is not None:
                raise Refused(canvas_scope.PREVIOUS)
            if given.get("original"):
                ranked["original"] = True
            given = ranked
        elif side := self.selection.side:
            # With the complete request accounted for, neither a guessed
            # filter nor an Office retry in the other direction is a part.
            self.facts.ways = {side: [None]}
            self.facts.objected.add("pair")
            given = {key: value for key, value in given.items() if key in ("order", "by", "limit", "original") and value != RETURNED}
            given[side] = OWN
        return self._predicates(given, materialized=materialized)

    def _predicates(self, given, *, materialized):
        # Keep the full currency predicate with the other settled conditions.
        # _untold can then relax just this one test for an unstated currency.
        if self.selection.currency:
            given = {**given, "currency": self.selection.currency}
        if self.selection.exclusions:
            given = {**given, "excluded": self.selection.exclusions}
        if self.facts.literal_memo:
            given = {**given, "summary": self.facts.literal_memo}
        if days := self.selection.days:
            if not self.facts.books or not all(self.facts.books):
                raise Refused("没有可核对的流水日期，无法按指定日期筛选。")
            try:
                if "when" in given:
                    _, start, stop = canvas_dates.clocks(given["when"])
                    if start:
                        given = {**given, "clock_from": start, "clock_to": stop}
                given = {**given, "when": canvas_dates.ranges(days, *self.facts.books) if materialized else days}
            except canvas_dates.Unread as error:
                raise Refused(str(error)) from None
        return given

    def _block(self, db, given):
        facts = self.facts
        scope(self.snap, facts)
        self._selection()
        if self.export is not None and self.selection.separate:
            raise Refused(self.selection.export_issue)
        given = self._holder(db, self._requested(given))
        self._read_ways(db)
        if self.export is not None:
            try:
                self._directed(db, given)
            finally:
                self._called(db, given)
        self.answers = self.paired = self.unsure = self.named_alone = False
        self.order = None
        number = given.get("trade_no", "").upper()
        if number in facts.numbers:
            given = {**given, "trade_no": number}  # syn0119 and SYN0119 are one search.
        # The file the person explicitly names for this number binds both the automatic
        # lookup and the model's conditions, including those it sends straight to Office.
        file = canvas_asked.numbered_file(facts, number)
        inputs = [file] if file else canvas_kept.explicit_files(facts)
        if len(inputs) == 1:
            given = {**given, "file": inputs[0]}
        given = canvas_limits.edges(facts, given)
        if "when" in given and re.search("月中(?=[付转收支花])", re.sub(r"\s", "", facts.question)):
            given = {**given, "when": re.sub("月中(?!旬)", "月中旬", re.sub(r"\s", "", given["when"]))}
        if self.export is None:
            if not {"when", "trade_no", "file", "original"} & given.keys() and (year := canvas_limits.year(facts)):
                given = {**given, "when": year}
            given = self._one_way(canvas_named.whole(db, facts, given, OWN_WORDS))
        given = self._subject(_settled(self._own_side(db, self._asked(db, self._unsplit(db, given))), facts.own, facts.parties))
        given = canvas_kept.complete_month(facts, given)
        ambiguous = self._people(db, given)
        self._checked(db, given)
        if len(inputs) > 1:
            return "**指定了多个文件，无法确定唯一来源**。请逐个指定文件再查。", []
        if (file := given.get("file")) and _explicit(file) and len(db.execute(
                f"select distinct source_id,member from ({_FILES}) limit 2", [file]).fetchall()) > 1:
            return f"**有同名原件或成员，无法确定文件**：“{_text(file)}”。请指定检材名或压缩包内的完整路径再查。", []
        given = canvas_asked.rows(facts.question, given)
        given = canvas_kept.without(facts, given)
        for one in (*given.get("without", ()), *(value for field, value in self.selection.exclusions if field != "trade_no")):
            if len(canvas_sums.ask(db, one) or ()) > 1:
                ambiguous.add(one)
        self.searched = replace(self.searched, given={**self.searched.given, **{key: given[key] for key in ("without", "without_summary") if key in given}})
        for one in sorted(ambiguous):
            if not given.get("file") or self._several(db, one, given["file"]):
                return f"**号码对应多个账户，无法确定所指**：“{_text(one)}”。请指定原件或能区分账户的完整号码再查。", []
        if self.named_alone:
            facts.objected.add("alone")  # Asked back, the same is read again of the next try.
        if given.get("by") == RETURNED:
            # A pair has one record each way: the own side on one side only would leave half of every pair.
            given = {k: v for k, v in given.items() if k not in ("payer", "payee") or v not in OWN_WORDS}
            sides = {"payer", "payee"} & given.keys()
            if len(sides) == 1 and "party" not in given:
                given["party"] = given.pop(*sides)
        who_asked = False
        if (given.get("by", "不分组") == "不分组" and not {"trade_no", "original", "file"} & given.keys()
                and all(_ours(given.get(name, OWN), facts.own, facts.parties) for name in ("payer", "payee", "party"))
                and re.search("谁|哪些人|哪几[个家]|哪些(?:公司|对方)", facts.question) and not _asked_order(facts.question)):
            given["by"], who_asked = "对方", True  # Asked who, 5 个对方 is no answer.
        # These are the final predicates, after all endpoint, direction, date
        # and grouping corrections. Do not certify a partially applied scope.
        chosen = self.selection
        if chosen.currency and given.get("currency") != chosen.currency:
            raise Refused("没有核对完整币种范围，请重新查账。")
        if chosen.days and given.get("when") != canvas_dates.ranges(chosen.days, *facts.books):
            raise Refused("没有按指定的所有日期查账，请重新查询。")
        if facts.within and given.get(facts.within) != OWN:
            raise Refused(canvas_scope.PREVIOUS)
        if chosen.side and given.get(chosen.side) != OWN:
            raise Refused("收付方向没有核对，请重新查询。")
        if chosen.exclusions != given.get("excluded", ()):
            raise Refused("没有核对完整排除条件，请重新查询。")
        if facts.literal_memo and given.get("summary") != facts.literal_memo:
            raise Refused("没有按指定的摘要原文筛选，请重新查询。")
        where, params, said = self._where(given)
        word = given.get("summary") if given.get("by") == RETURNED else None
        if word:
            # One of a pair has the word, the other has its own: 借款 comes back as 还款.
            given = {k: v for k, v in given.items() if k != "summary"}
            where, params, _ = self._where(given)
        if given.get("by") == RETURNED and {"payer", "payee"} <= given.keys():
            # Both named: what went out has them one way round, what came back the other.
            back, more, _ = self._where({**given, "payer": given["payee"], "payee": given["payer"]})
            where, params = f"(({where}) or ({back}))", [*params, *more]
        found = db.execute(_BASE + f"select count(*) from base where {where}", params).fetchone()[0]
        if repeat := facts.repeat:
            if found != len(repeat.flows) or {row[0] for row in db.execute(
                    _BASE + f"select flow_no from base where {where}", params).fetchall()} != repeat.flows:
                raise Refused(canvas_scope.PREVIOUS)
        accounts, first, last = db.execute(
            "select count(distinct nullif(trim(own_account),'')),min(\"time\")::date::varchar,max(\"time\")::date::varchar from ledger_rows").fetchone()
        span = f"（本案本方账户 {accounts} 个，流水 {first} 至 {last}）" if first else f"（本案本方账户 {accounts} 个）"
        span += canvas_asked.reading(facts, given)
        notes = self._left_out(db, given, where, params)
        if not found:
            facts.empties += 1
            if self.selected == [] and self.selection.drawing == "当前画布":
                return "**没有查到符合条件的流水**：当前画布上没有流水。", []
            for name in ("payer", "payee", "party"):
                value = given.get(name)
                if value and value not in OWN_WORDS and _unseen(db, value):
                    notes.insert(0, f"本案流水里没有出现“{_text(value)}”。")
            if "summary" in given and given.keys() - {"summary", "by", "order", "limit", "original"}:
                sql, values, _ = self._where({k: v for k, v in given.items() if k != "summary"})
                if more := db.execute(_BASE + f"select count(*) from base where {sql}", values).fetchone()[0]:
                    notes.insert(0, f"不限摘要的话，其他条件相同的流水有 {more} 条。")
            if "summary" in given:
                notes.insert(0, UNREAD)
            back = self._back(db, given, False)
            return "\n\n".join([f"**没有查到符合条件的流水**：{_text_long(said) or '本案没有生效流水'}{span}", *([waits] if (waits := self._waits(db, given)) else []), *([back] if back else []), *notes]), []
        if "trade_no" in given:
            facts.trades.add(given["trade_no"].upper())
        title = f"**{_text_long(said) or '本案全部往来'}**{span}"
        if given.get("by") == RETURNED:
            return "\n\n".join([title, self._returned(db, where, params, word, {"when", "clock_from", "clock_to"} & given.keys(),
                None if given.get("party", OWN) in OWN_WORDS else given["party"], given.get("file")), *([waits] if (waits := self._waits(db, given)) else []), *notes]), []
        if empty := self._most(db, given):
            return empty, []
        parts = [title, self._totals(db, given, where, params, notes)]
        if self.export is not None:
            self._exported(db, given, where, params, title.replace("**", ""), notes)
        # Only an unfiltered sum can be set against a contract's price, and only one nothing was left out of.
        named = [given[name] for name in ("payer", "payee", "party") if name in given]
        if self.selected is None and not given.keys() - {
                "payer", "payee", "party", "by", "order", "limit", "original"} and not db.execute(
                # One account of a person is not all the person paid.
                "select count(*) from ledger_rows where list_has_any([own_account,own_card,peer_account],?::varchar[])", [named]).fetchone()[0]:
            fresh, unsure = {}, bool({*notes} - self.others) or self.unsure or {"payer", "payee"} & given.keys() and db.execute(
                "select exists(select 1 from sided_rows where kind is null)").fetchone()[0] or self._undecided(db, where, params, given)[1]
            for one in self._between(db, where, params):
                fresh.setdefault((one.payer, one.payee), []).append(None if unsure or one.amount is None else one)
            facts.paid.update(fresh)
        side = next((name for name in ("payer", "payee") if given.get(name) in OWN_WORDS), None)
        other = {"payer": "payee", "payee": "payer"}.get(side)
        back = self._back(db, {k: v for k, v in given.items() if k != "by"} if who_asked else given)
        if given.get("by") == "对方" and side and other not in given and not (who_asked and back):
            # "谁收他的钱" and "谁给他钱" are easily taken for each other. Both are named, each in full words.
            turned = {**{k: v for k, v in given.items() if k not in ("payer", "payee")},
                      "payee" if side == "payer" else "payer": OWN}
            sql, values, _ = self._where(turned)
            if leaders := self._leaders(db, sql, values, self._grouped(db, "对方", sql, values), "对方", turned):
                parts.append("反过来看，" + "；".join(leaders) + "。")
        if not _ours(given.get("party", OWN), facts.own, facts.parties) and not {"payer", "payee"} & given.keys():
            ways = {row[0] for row in db.execute(_BASE + f"select distinct kind from base where {where}", params).fetchall()}
            if len(ways) == 1 and ways < {"出", "入"}:
                one_way = {k: v for k, v in given.items() if k not in ("party", "by")}
                back = self._back(db, {**one_way, "payee" if ways == {"出"} else "payer": given["party"]}, alone=False)
        places = []
        order = ORDERS[given.get("order", "不列明细")]
        if "order" not in given and given.get("by", "不分组") == "不分组":
            order = ORDERS.get(_asked_order(facts.question))
        if order is None and found <= FEW and (who_asked or given.get("by", "不分组") == "不分组"):
            order, given["limit"] = ORDERS["时间从早到晚"], FEW
        if order is None and ("trade_no" in given or given.get("original")):
            order = ORDERS["金额从大到小"]
        if order:
            first, listed, places = self._listed(db, order, given["limit"], where, params, given.get("original"), given.get("file"))
            parts[1:1] = first  # Asked which one it is, that one is named before all else.
            parts.append(listed)
            self.order = order
            if (self.export is None and not facts.searches and not facts.flows and not facts.documents
                    and len(facts.listed) == found <= LIST_ROWS
                    and (side := next((k for k in ("payer", "payee") if given.get(k) == OWN), None))
                    and not given.keys() - {side, "limit", "order", "currency", "when"}
                    and given.get("currency") == self.selection.currency and bool(given.get("when")) == bool(self.selection.days)):
                facts.complete_rows = canvas_scope.Receipt(side, self.selection, frozenset(facts.listed))
        if back:
            # Asked for this very way, that there is none of it is the answer, and what went the other way comes after.
            side = next((name for name in ("payer", "payee") if name in given and _ours(given[name], facts.own, facts.parties)), None)
            first = back.startswith("没有查到") and side and not self._both(given) and _asked_way(re.sub(r"\s", "", facts.question), facts.own, facts.parties) not in (None, side)
            parts.insert(1 if first else len(parts), back + ("下面是反方向的，不是所问的。" if first else ""))
        return "\n\n".join(parts + notes), places

    def _own_side(self, db, given):
        """A piece of a name may fit the case's own side and others too. Where `money` says that the own side paid or
        received, only the own side's payments are meant, and the result's title names them so."""
        side, own = MONEY.get(given.get("money")), self.facts.own
        for name in ("payer", "payee") if side else ():
            value = given.get(name, OWN)
            if value in OWN_WORDS or value in own or not _ours(value, own, self.facts.parties):
                continue
            canvas_sums.ask(db, value)
            sql, values = _named(name, value)
            if not db.execute(_BASE + f"select count(*) from base where {sql} and not coalesce({name}_own,false)", values).fetchone()[0]:
                continue
            if name == side:
                holders = [one for one in own if value.lower() in one.lower()]
                if len(holders) > 1:
                    raise Refused(f"“{value}”对得上本方的几个名字或账号，也对得上别人。问本方全部就把 {name} 填成本方，问其中一人就填全名，再查一次。")
                given = {**given, name: holders[0]}
            elif given.get(side, OWN) in OWN_WORDS:
                given = {**{key: one for key, one in given.items() if key != "money"}, side: OWN}
        return given

    def _unsplit(self, db, given):
        """给测试王五转 names one person. Searched by as payer 测试 and payee 王五, where no record has the one or the other,
        it is put together again, and so is 测试 alone after that: its payments are nobody's who was asked for."""
        facts = self.facts
        named = {name: given[name] for name in ("payer", "payee", "party") if given.get(name, OWN) not in OWN_WORDS}
        if self.export is not None or not named:
            return given
        if named.keys() == {"payer", "payee"} and not {*named.values()} & facts.own:
            asked, (one, other) = re.sub(r"\s", "", facts.question), named.values()
            for whole in (one + other, other + one):
                if re.search(rf"[给向跟从]{re.escape(whole)}(?:[转付打汇借还收]|支付)", asked) and _unseen(db, whole) and (_unseen(db, one) or _unseen(db, other)):
                    facts.whole = whole, one, other
        if not facts.whole or not {*named.values()} <= {*facts.whole}:
            return given
        side = {"payer": "payee", "payee": "payer"}.get(MONEY.get(given.get("money")), "party")
        return {**{key: value for key, value in given.items() if key not in named}, side: facts.whole[0]}

    def _both(self, given):
        """Who paid whom is settled, or no word of 付 or 收 tells it: the question's own two, or two of the case's own people."""
        return self.paired or canvas_pairs.apart(self.facts.question, self.facts.own) or all(
            given.get(name, OWN) not in OWN_WORDS and _ours(given[name], self.facts.own, self.facts.parties) for name in ("payer", "payee"))

    def _back(self, db, given, told=True, alone=True):
        """The other direction under the same conditions: one side of a dealing is easily taken for the whole of it."""
        named = [name for name in ("payer", "payee") if not _ours(given.get(name, OWN), self.facts.own, self.facts.parties)]
        if not named and all(given.get(name, OWN) not in OWN_WORDS for name in ("payer", "payee")):
            named = ["payee"]  # Two of the case's own people.
        # Asked for what went out and what came in, and given one of them: the other half is part of the answer.
        half = not named and "party" not in given and len({"payer", "payee"} & given.keys()) == 1 and (
            _PAID_WORD.search(self.facts.question) and _RECEIVED_WORD.search(self.facts.question))
        if given.get("by", "不分组") not in ("不分组", *(["对方"] if named else [])) or len(named) != 1 and not half or "trade_no" in given:
            return ""
        swapped = {"payer": "payee", "payee": "payer"}
        # 借款 comes back as 还款: held to the one word, the books would seem to say it never did.
        free = "summary" in given and (not half or "借" in given["summary"])
        turned = {swapped.get(k, k): v for k, v in given.items() if k != "summary" or not free}
        sql, values, _ = self._where(turned)
        apart = "".join(self._apart(db, turned) + self._spelled(db, turned, sql, values)) if alone or free else ""  # Without the summary it is wider than what was told of already.
        # The person may have meant the condition for the one way only, so it is named beside the other.
        held = self._where({k: v for k, v in given.items() if k not in ("payer", "payee", "party") and (k != "summary" or not free)})[2]
        kept = [*([f"同样只算 {_text_long(held)}"] if held else []), *(["不限摘要"] if free else [])]
        lead = "反过来看" + (f"（{'；'.join(kept)}）" if kept else "") + "，"
        totals = [one for one in self._grouped(db, "不分组", sql, values) if one.kind]
        few = 0 < sum(one.count for one in totals) <= FEW
        alike = _alike(totals)
        back = [f"{' 付给 '.join(self._shown(one, alike, '不分组'))} {_text(one.currency)} {_money(one.amount)}（{one.stated} 笔）"
                for one in totals]
        if not back:
            if not told:
                return ""
            sides = [given.get("payee", OWN), given.get("payer", OWN)] if named else [OWN if "payee" in given else "别人", "别人" if "payee" in given else OWN]
            sides = [OWN if one in OWN_WORDS else _text(one) for one in sides]
            return "没有查到 " + " 付给 ".join(sides) + " 的流水" + (f"（{'；'.join(kept)}）" if kept else "") + "。" + apart
        # A repayment is asked of the one side and stands on the other: so few are shown with their dates.
        return lead + "；".join(back) + "。" + self._undecided(db, sql, values, turned)[0] + apart + (
            "\n\n" + self._listed(db, ORDERS["时间从早到晚"], FEW, sql, values, None, given.get("file"))[1] if few else "")

    def _checked(self, db, given):
        """The conditions held to the person's own words, where these leave no doubt. Each objection is made once."""
        facts, asked = self.facts, re.sub(r"\s", "", self.facts.question)
        first, last = db.execute('select min("time")::date,max("time")::date from ledger_rows').fetchone()
        if canvas_dates.always(given.get("when", "")):
            del given["when"]
        if "when" in given:
            try:
                if not first:
                    raise canvas_dates.Unread("本案流水都没有登记时间，不能按时间查。")
                day, week = given["when"], None
                if not any(word in day for word in facts.weekdays) and (week := canvas_dates.weekly(day)):
                    day = week[0]
                    if not day and not week[1]:
                        week = None
                day, start, stop = canvas_dates.clocks(day) if day else ("", None, None)
                if start:
                    given["clock_from"], given["clock_to"] = start, stop
                if week:
                    spans = canvas_dates.ranges(day, first, last) if day else [(first, last)]
                    given["weekly"] = canvas_dates.week_words(week[1]) + (f"（{'、'.join(f'{a} 至 {b}' for a, b in spans)}）" if day else "")
                    given["when"] = [(one, one) for one in canvas_dates.on(week[1], spans, first, last)]
                elif start and not day:
                    del given["when"]
                else:
                    given["when"] = canvas_dates.ranges(day, first, last)
            except canvas_dates.Unread as error:
                facts.undated = given["when"] if re.sub(r"\s", "", given["when"]) in asked else facts.undated
                word = re.sub(r"\s", "", given["when"])
                if len(word) > 1 and len(named := [name for name in facts.parties if name.endswith(word) and re.search("[一-鿿]", name)]) == 1:
                    raise Refused(f"{error}本案有个对方叫“{named[0]}”，用户说的“{word}”如果是这个人，就去掉 when，填进 payer、payee 或 party 再查。") from None
                raise Refused(f"{error}{self._parties()}") from None
        self.searched = replace(canvas_hours.search(given, (first, last)), currencies=self.selection.codes)
        if limits := [given[name] for name in _AMOUNTS if name in given and abs(given[name]) < 10 ** 15]:
            facts.exact |= {row[0] for row in db.execute("select distinct amount from ledger_rows where amount in (select unnest(?::decimal(38,8)[]))", [limits]).fetchall()}
        part = given.get("trade_no", "").upper()
        if part not in facts.papers and "paper" not in facts.objected and (
                whole := next((one for one in facts.papers if part and part in re.split(r"[-_/]", one)), None)):
            facts.objected.add("paper")
            raise Refused(f"“{part}”是文书编号 {whole} 里的一段，不是流水号，不要填 trade_no。按资料里的对方和金额查。确是流水号就照原条件再查一次。")
        # Whether the words mean what they seem to is the model's to say. It is asked once, and never overruled.
        doubts = []
        order = _asked_order(asked) if given.get("by", "不分组") == "不分组" and not {"trade_no", "original"} & given.keys() else None
        if order and given.get("order", order) != order and "order" not in facts.objected:
            facts.objected.add("order")
            doubts.append(f"用户像是问“{order}”的头一笔，这次 order 填的是“{given['order']}”")
        side = _asked_side(asked)
        if side and given.keys() & ({"over", "at_least"} if side == "under" else {"under", "at_most"}) and not given.keys() & (
                {"under", "at_most"} if side == "under" else {"over", "at_least"}) and "amount" not in facts.objected:
            facts.objected.add("amount")
            doubts.append("用户像是问这个数" + ("以下的，这次填的是以上" if side == "under" else "以上的，这次填的是以下"))
        repaid = "借" in asked and _REPAID.search(asked)  # Of a loan and its return, either way may be the one looked at.
        way = None if repaid or self._both(given) or _asks_most(asked, {*facts.own, *facts.parties}) else _asked_way(asked, facts.own, facts.parties)
        if told := [name for name in facts.ways or {} if all(one is None or one in facts.own for one in facts.ways[name])]:
            way = told[0] if len(told) == 1 else None
        side = next((name for name in ("payer", "payee") if name in given and (
            given[name] in OWN_WORDS or given[name] in facts.own)), None)
        if way and side and side != way and not self.each and "side" not in facts.objected:
            facts.objected.add("side")
            doubts.append("用户像是问" + ("本方付出、别人收的钱" if way == "payer" else "本方收进、别人付的钱") + "，这次 money 填的相反")
        if not {"payer", "payee", "party", "trade_no"} & {
                name for name in given if given[name] not in OWN_WORDS} and given.get("by") not in ("对方", RETURNED):
            words = {row[0] for row in db.execute("select distinct summary from ledger_rows where summary is not null order by summary limit 500").fetchall()}
            rest = asked
            for word in sorted(filter(None, words), key=lambda word: (-len(word), word)):
                rest = rest.replace(word, " ")
            if not facts.weekdays and not any(name in rest for name in facts.parties):
                rest = re.sub(canvas_asked.WEEK, " ", rest)  # 5月12日（周二） is a day, and nobody called so.
            named = [name for name in facts.parties if any(name[at:] in rest for at in range(len(name) - 1))]
            # A tail shared by several names names none of them.
            if len(named) == 1 and not self.each and "party" not in facts.objected:
                facts.objected.add("party")
                doubts.append(f"用户提到的“{named[0]}”是本案的对方，不是日期或别的词，这次没有填进 payer、payee 或 party")
        if not {"summary", "trade_no", "file", "original"} & given.keys() and given.get("by") not in ("摘要", RETURNED) and "party" not in facts.objected and not repaid:
            words = [row[0] for row in db.execute("""select summary from ledger_rows where nullif(trim(summary),'') is not null
                group by 1 order by count(*) desc, 1 limit 500""").fetchall()]
            # 借出去 is asked of what the books call 借款.
            rest = re.sub(r"\s", "", canvas_asked.without_accounts(facts.question))
            meant = [word for word in words if len(word) > 1 and word in rest] or [
                word for word in words if "借" in word and "借" in asked and "还" not in word]
            if len(meant) == 1 and "summary" not in facts.objected:
                facts.objected.add("summary")
                word = database._cell(meant[0], 20)
                doubts.append(f"用户问的像是摘要写作“{word}”的流水，是就把 summary 填成“{word}”，不要拿全部流水来答")
        if doubts:
            # All at once: told one after another, the model takes the second for a reason to undo the first.
            raise Refused("核对条件：" + "；".join(doubts) + "。填错或漏填的，几处一起改好再查，没填错的保持不变。都没填错就照原条件再查一次。")

    def _one_way(self, given):
        """A search that names no side takes the one the question names, where it is read to its last word: receipts are
        no answer to 有没有超过三万的付款."""
        if {"money", "payer", "payee", "trade_no", "file", "original"} & given.keys() or given.get("by") == RETURNED or not (
                side := canvas_limits.side(self.facts)):
            return given
        if "party" in given and given["party"] not in OWN_WORDS and not _ours(given["party"], self.facts.own, self.facts.parties) and (
                given["party"] not in self.facts.question):
            return given  # 付款有几笔 after a question about 周二 may be what 周二 paid.
        given = dict(given)
        given[side] = given.pop("party") if "party" in given and _ours(given["party"], self.facts.own, self.facts.parties) else OWN
        if "party" in given:
            given["payee" if side == "payer" else "payer"] = given.pop("party")
        return given

    def _subject(self, given):
        """One of several own holders named in the question is whom every part of it is about: 收进多少 after 周测试付出多少
        is not asked of all of them. The name stands in the result's title, where the person sees whose it is."""
        facts, name = self.facts, self.facts.alone  # Empty where the question asks of more than one (`canvas_pairs`).
        ways, person = [side for side in ("payer", "payee") if given.get(side) in OWN_WORDS], given.get("party", OWN)
        if ("trade_no" not in given and given.get("by") != RETURNED and person not in OWN_WORDS and _ours(person, facts.own, facts.parties) and len(ways) == 1 and not {"payer", "payee"} - {*ways} & given.keys()
                and len([one for one in facts.own if not re.fullmatch(r"[\d*]+", one)]) > 1):
            # What 本方 paid with one own holder on either side adds what the others paid them: no answer to anything asked.
            if name and _ours(person, {name}, facts.parties) and canvas_pairs.leads(facts.question, name):
                return {**{key: value for key, value in given.items() if key != "party"}, ways[0]: name}
            raise Refused(f"“{person}”是本方的人，填在 party 又填 money，会把付出和收进混在一起。问“{person}”付出的就只填 payer，问“{person}”收进的就只填 payee，不填 money 和 party，再查一次。")
        if not name or self.each or "trade_no" in given or given.get("by") == "本方账户":
            return given
        if any(given.get(side, OWN) not in OWN_WORDS and _ours(given[side], facts.own, facts.parties) for side in ("payer", "payee", "party")):
            return given  # The model has said whom it means, and 本方 beside it is somebody else.
        sides = [side for side in ("payer", "payee", "party") if given.get(side) in OWN_WORDS]
        if not sides:
            # Not even 本方 was filled in: the other side of whoever was, or either side.
            sides = [{"payer": "payee", "payee": "payer"}[side] for side in ("payer", "payee") if side in given] or ["party"] * ("party" not in given)
        return {**given, sides[0]: name} if len(sides) == 1 else given

    def _people(self, db, given):
        """Those asked for by name. An account is called by the name they were found under on it."""
        self.called, ambiguous = {}, set()
        for person in {value for name in ("payer", "payee", "party") if (value := given.get(name, OWN)) not in OWN_WORDS}:
            if (ends := canvas_sums.ask(db, person)) is not None:
                if len(ends) > 1:
                    ambiguous.add(person)
                continue
            for party, label in db.execute(f"""select p.party,min(a.label) from asked_names a join parties p using(key) where a.asked=? and a.label<>'' group by 1
                    union all select p.party,min(n.name) from party_names n join parties p using(key)
                        where not n.known and n.name<>'' and {canvas_sums.LIKE.format('n.name')} group by 1""", [person] * 4).fetchall():
                self.called.setdefault(party, set()).add(label)
        return ambiguous

    @staticmethod
    def _several(db, number, file):
        """Whether the selected support still has more than one endpoint for this identifier."""
        where, params, _ = _where({"file": file})
        ends = set()
        for side in ("payer", "payee"):
            match, values = _numbered(side, number)
            ends.update(db.execute(_BASE + f"select distinct {side}_key from base where {where} and {match} limit 2",
                                   [*params, *values]).fetchall())
        return len(ends) > 1

    def _apart(self, db, given):
        """What the account of a person asked for by name holds under names that are not, or may not be, that person's."""
        notes = []
        where, params, _ = self._where(given)
        for person in dict.fromkeys(value for name in ("payer", "payee", "party") if (value := given.get(name, OWN)) not in OWN_WORDS):
            if canvas_sums.account_number(person):
                continue
            names = [name for name in ("payer", "payee", "party") if given.get(name) == person]
            rest, values, _ = self._where({key: value for key, value in given.items() if key not in names})
            numbers = dict(db.execute("""select key,min(number) from party_names where key in (select key from asked_names where asked=? and key<>'')
                group by 1""", [person]).fetchall())
            states = [row[0] for row in db.execute(
                "select distinct state from asked_names where asked=? and state in ('other','short','unsure') order by 1", [person]).fetchall()]
            for turn, state in enumerate(states):
                sums, count, called, held = [], 0, {}, set()
                for side, word in (("payer", "付出"), ("payee", "收进")):
                    if side not in names and "party" not in names:
                        continue
                    # A payment one ledger of the two writes with the asked name is counted already, and one it
                    # writes with another's name is that other's.
                    sql = f"""{rest} and ({side}_key,{side}_written) in (select key,written from asked_names where asked=? and state=?)
                        and not coalesce(({where}),false) and (fact_key is null or fact_key not in (
                            select fact_key from sided_rows base where fact_key is not null and ({where})))"""
                    given_ = [*values, person, state, *params, *params]
                    if turn:
                        sql += f""" and (fact_key is null or fact_key not in (select fact_key from sided_rows base where fact_key is not null and ({rest})
                            and ({side}_key,{side}_written) in (select key,written from asked_names where asked=? and state in (select unnest(?::varchar[])))))"""
                        given_ += [*values, person, states[:turn]]
                    whole = {}
                    for one, _, _ in self._edges(db, sql, given_):
                        whole.setdefault(one.currency, Sum(None, None, one.currency)).add(NOBODY, NOBODY, one)
                    if whole:
                        count += sum(one.count for one in whole.values())
                        sums.append(f"{word}合计 " + "、".join(f"{_text(currency or '未写')} {_money(one.amount)}" for currency, one in sorted(whole.items())))
                        for name, key, n in db.execute(_BASE + f"select {side}_written,{side}_key,count(*) from base where {sql} group by 1,2", given_).fetchall():
                            called[name] = called.get(name, 0) + n
                            held.add(numbers[key])
                if not count:
                    continue
                listed = sorted(called, key=lambda name: (-called[name], name))
                shown = "".join(f"“{_text(name)}”" for name in listed[:3] if name) + (f"等 {len(listed)} 种" if len(listed) > 3 else "")
                account = "、".join(sorted(held)[:3]) + (f" 等 {len(held)} 个" if len(held) > 3 else "")
                total = f"，{'，'.join(sums)}，没有计入。"
                if state == "short":
                    names = f"户名写作{shown}" + ("或空着" if "" in called else "") if shown else "户名空着"
                    notes.append(f"与{_text(person)}同号（{_text(account)}）的另有 {count} 笔{names}，这个号码认不准是同一账户{total}")
                    if not any(canvas_sums._same(name, person) for name in called):
                        self.others.add(notes[-1])
                    continue
                # Of several accounts of the person, which.
                notes.append(f"{_text(person)}用的账号{f'（{account}）' if len(set(numbers.values())) > 1 else ''}另有 {count} 笔" + (
                    f"户名写作别的名字（{shown}）" if state == "other" else "户名空着、打码，或对得上不止一个人，分不清是谁的") + total)
        return notes

    def _parties(self):
        return f"本案出现过的对方有：{'、'.join(self.facts.parties)}。" if self.facts.parties else ""

    def _left_out(self, db, given, where, params):
        """Records of a person that may not be the one asked for, so that leaving them out is said. What the original
        does not state at all stands beside the sum itself (`_waits`)."""
        notes = self._apart(db, given)
        if "payer" in given or "payee" in given:
            if mine := [name for name in ("payer", "payee") if given.get(name) in OWN_WORDS]:
                # The own side is asked for, and a name without an account does not say that it is one.
                sql, values, _ = self._where({key: value for key, value in given.items() if key not in mine})
                sql += " and kind='名' and " + " and ".join(f"{name}_key in (select key from own_alike)" for name in mine)
                # One a ledger of the own side's holds as well, and is settled to be the same, is counted.
                sql += f" and (fact_key is null or fact_key not in (select fact_key from sided_rows base where fact_key is not null and ({where})))"
                sums = {}
                for one, _, _ in self._edges(db, sql, [*values, *params]):
                    sums.setdefault(one.currency, Sum(None, None, one.currency)).add(NOBODY, NOBODY, one)
                if sums:
                    notes.append(f"另有 {sum(one.count for one in sums.values())} 笔写着与本方相同或对得上的户名，没有写账号，分不清是不是本方账户，合计 "
                                 + "、".join(f"{_text(currency or '未写')} {_money(one.amount)}" for currency, one in sorted(sums.items())) + "，没有计入。")
        return notes

    def _edges(self, db, where, params, labelled=None):
        """The canvas's own sums of the chosen records, relation by relation, with both sides by name."""
        key = where, tuple(map(str, params)), labelled
        if key not in self.sums:
            edges = canvas_sums.edges(self.snap, where, params, labelled)
            keys = sorted({key for one in edges for key in (one.payer, one.payee) if key})
            known = {row[0]: Party(*row[1:]) for row in db.execute(
                "select key,party,label||case when several then '等多个户名' else '' end,account,own from parties where key in (select unnest(?::varchar[]))", [keys]).fetchall()}
            known = {key: replace(party, label=min(self.called[party.party])) if len(self.called.get(party.party, ())) == 1 else party for key, party in known.items()}
            ending = self._ending(db, where, params, [one.rest for one in edges if one.rest])
            self.sums[key] = [(one, known.get(one.payer, NOBODY), REST if one.rest else known.get(one.payee, NOBODY)) for one in edges if one.rest not in ending]
            self.sums["short", *key] = [one for one in edges if one.rest in ending]
        return self.sums[key]

    def _ending(self, db, where, params, flows):
        """Selected only by destination. Disable the whole positive payee test, including the receiving
        ledger's own name and card. A party selected as payer still counts its gross outlay."""
        if not flows:
            return set()
        base = "with base as (select * replace (false as match_payee) from sided_rows) "
        return {*flows} - {flow for flow, in db.execute(base + f"select flow_no from base where ({where}) and flow_no in (select unnest(?::bigint[]))", [*params, flows]).fetchall()}

    def _short(self, db, where, params):
        """Payments two books write unlike each other, and what the payer's say beyond the payee's: beside the sum of what reached one, in that of what one paid."""
        notes, edges = [], self._edges(db, where, params)
        for some, said in ((self.sums["short", where, tuple(map(str, params)), None], "，没有计入"), ([one for one, *_ in edges if one.rest], "，计在付款方的付出里")):
            sums = {}
            for one in some:
                sums.setdefault(one.currency, Sum(None, None, one.currency)).add(NOBODY, NOBODY, one)
            if sums:
                notes.append("付款方账上多记的 " + "、".join(f"{_text(currency or '未写')} {_money(one.amount)}" + (f"（{one.count} 笔）" if one.count else "")
                             for currency, one in sorted(sums.items())) + f"，在收款方账上没有对应的收款（手续费等差额，或另一部分款）{said}。")
        if twice := sum(one.joined for one, *_ in edges):
            notes.append(f"其中 {twice} 笔两边的账各写一种币种，是同一笔：每种币种各列一次，总笔数只计一次。")
        return notes

    def _most(self, db, given):
        """Who of everyone in the books paid or received the most, own side or not, where that is the question. Someone
        is named only where nothing the books leave open could make it another."""
        facts, sides = self.facts, ("payer", "payee")
        asked = _asks_most(facts.question, {*facts.own, *facts.parties})
        if not asked or "trade_no" in given or not all(given.get(name, OWN) in OWN_WORDS for name in (*sides, "party")):
            return
        free = {k: v for k, v in given.items() if k not in (*sides, "party", "by", "order", "limit", "original")}
        where, params, told = self._where(free)
        place = "本案流水里" if free else "本案全部流水里"
        drawn = self.selected is not None
        if drawn:
            place = "当前画布上" if self.selection.drawing == "当前画布" else "画布外"
        alike, said, edges = {row[0] for row in db.execute("select key from own_alike").fetchall()}, [], self._edges(db, where, params)
        if any(len(name := party.label.removesuffix(SEVERAL)) > 1 and name in facts.question for _, *both in edges for party in both if party.party):
            return
        for side in asked:
            word = "付出" if side == "payer" else "收到"
            # Of a conflict nothing is sure.
            torn = dict(db.execute(_BASE + f"select currency,sum(amount) from base where ({where}) and event_status='conflict' group by currency", params).fetchall())
            books, whose, names = {}, {}, {}
            for one, payer, payee in edges:
                names |= {key: canvas_sums._plain(who.label.removesuffix(SEVERAL)) for key, who in ((one.payer, payer), (one.payee, payee)) if key and who.party}
                (party, key), other = ((payer, one.payer), payee) if side == "payer" else ((payee, one.payee), payer)
                book, amount = books.setdefault(one.currency, _Leaders()), one.amount
                name, theirs = (canvas_sums._plain(who.label.removesuffix(SEVERAL)) for who in (party, other))
                if party is REST:
                    pass  # It reached nobody.
                elif amount is None:
                    book.unread = True
                elif party.own and other.own and name == theirs:
                    pass  # From one pocket into the other.
                elif not party.party or key in alike or "*" in name:
                    book.open += amount  # No name or part of one: it may be anybody's.
                elif other.party and name == theirs:
                    mine = name, OWN if party.own else party.party
                    book.within[mine] = book.within.get(mine, 0) + amount
                else:
                    account = book.people.setdefault(name, {}).setdefault(OWN if party.own else party.party, _Account(party.label))
                    account.amount += amount
                    whose[key] = name, OWN if party.own else party.party
                    account.several = account.several or not party.own and party.label.endswith(SEVERAL)
            state, parts, moves = self._certain(db, where, params, side, whose.get, side == "payee")
            if state != "settled":
                said.append(f"各份流水的比对未完成，不能确定谁{word}最多。")
                continue
            for (name, account), part in parts.items():
                for currency, (_, less) in part.items():
                    if currency in books and account in books[currency].people.get(name, ()):
                        books[currency].unread = books[currency].unread or less is None
                        books[currency].people[name][account].less = less or Decimal(0)
            for kind, currency, amount, ends in [*moves, *(("direction", row["currency"], row["amount"], None) for row in self._waiting(db, free)[0]),
                                                *(("direction", one.currency, one.amount, None) for _, one in self._untold(db, free))]:
                for unit, book in books.items():
                    if unit != currency and kind != "currency" and currency:
                        continue
                    name = names.get(ends[side == "payer"]) if ends and kind == "direction" else None
                    if amount is None:
                        book.unread = True
                    elif name:
                        book.turned[name] = book.turned.get(name, 0) + amount
                    else:
                        book.waits += Decimal(amount)
            first, second, open_, why, close = [], [], [], [], []
            for currency, book in sorted(books.items(), key=lambda one: one[0] or ""):
                book.open += torn.get(currency) or 0
                unit = _text(currency or "未写")
                lead, text = book.best(unit, None)
                if not lead:
                    if book.people or book.open or book.waits or book.turned or book.unread:
                        open_.append(unit)
                        why += [reason for reason in book.why() if reason not in why]
                        close += [book.figures(unit)] if book.figures(unit) else []
                    continue
                first.append(text)
                if len({OWN in book.people[who] for who in lead}) == 1:
                    own = OWN not in book.people[lead[0]]
                    if text := book.best(unit, own)[1]:
                        second.append(f"{'本方' if own else '对方'}中{word}最多的是 {text}")
            if first:
                said.append(f"{place}{word}最多的是 **{'；'.join(first)}**。" + ("；".join(second) + "。" if second else ""))
            if open_:
                said.append(f"{'' if first else place}不能确定谁{word}最多" + (f"的币种：{'、'.join(open_)}" if first else "") + (f"，因为{'、'.join(why)}可能改变结果。" if why else "。") + (f"{'；'.join(close)}。" if close else ""))
        if said:
            # Keep the receipt compact even on a drawing with a million rows.
            request = [*params[:-1], facts.drawing.digest] if drawn else params
            self.searched = replace(self.searched, most=(where, tuple(map(str, request))))
            facts.most[self.searched.most] = "不分本方对方，" + (f"按“{_text_long(told)}”，" if free else "") + "".join(said)

    def _drawn(self, db, given, where, params):
        """What of it the canvas in front of the person shows, where that is not all of it."""
        if self.canvas is None or self.selected is not None:
            return ""
        selection = Drawing(self.snap.case_id, self.canvas)
        held = canvas_sums.drawn(self.snap, self.canvas)
        if not held:
            return ""
        inside, values = f"({where}) and flow_no in (select unnest(?::bigint[]))", [*params, sorted(held)]
        shown, chosen = (db.execute(_BASE + f"select count(*) from base where {sql}", given_).fetchone()[0]
                         for sql, given_ in ((inside, values), (where, params)))
        if not shown:
            _remember_drawing(self.facts, self.snap.case_id, self.canvas, values[-1], selection)
            return "当前画布上没有显示这些流水。"

        def whole(edges):
            sums = {}
            for one in edges:
                sums.setdefault(one.currency, Sum(None, None, one.currency)).add(NOBODY, NOBODY, one)
            return {currency: (one.count, one.amount) for currency, one in sorted(sums.items())}
        here, there = whole(one for one, _, _ in self._edges(db, inside, values)), whole(one for one, _, _ in self._edges(db, where, params))
        if shown == chosen or here == there:
            return ""
        _remember_drawing(self.facts, self.snap.case_id, self.canvas, values[-1], selection)
        return f"当前画布上显示 {sum(count for count, _ in here.values())} 笔" + ("，合计 " + "、".join(
            f"{_text(currency or '未写')} {_money(amount)}" for currency, (_, amount) in here.items()) + "。" + self._undecided(db, inside, values, given)[0] if {"payer", "payee"} & given.keys() else "。")

    def _grouped(self, db, by, where, params, apart=False):
        """`apart` keeps every payer with every payee, also the several accounts of the own side."""
        rows, mine = {}, {row[0] for row in db.execute("select key from own_alike").fetchall()}
        for one, payer, payee in self._edges(db, where, params, {"月份": "month", "摘要": "summary"}.get(by)):
            kind = "内" if payer.own and payee.own else "出" if payer.own else "入" if payee.own else "外" if one.payer or one.payee else None
            if kind == "外" and {one.payer, one.payee} & mine:
                kind = "名"
            own, peer = (payer, payee) if kind != "入" else (payee, payer)
            # Between two own accounts, or two others, there is no one side to sum on: each relation stands by itself.
            sides = (payer.party, payee.party) if kind in ("内", "外", "名") else (
                own.party if apart or by == "本方账户" else None, peer.party if apart or by == "对方" else None)
            key = kind, one.label, one.currency, *sides
            if key not in rows:
                rows[key] = Sum(kind, one.label, one.currency)
            rows[key].add(payer, payee, one)
            rows[key].ends.add((one.payer, one.payee, one.label))
        order = list(KINDS)
        return sorted(rows.values(), key=lambda one: (
            not one.currency, one.currency, order.index(one.kind), (one.label or "") if by == "月份" else "",
            one.amount is None, -(one.amount or 0), one.label or "", *(sorted(p.party for p in side)[0] for side in (one.payers, one.payees))))

    def _between(self, db, where, params):
        """The sums between two single names, where a line of the whole has only one on either side."""
        found = {}
        for one in self._grouped(db, "不分组", where, params):
            names = [{party.label for party in side} for side in (one.payers, one.payees)]
            if one.kind and all(len(side) == 1 for side in names) and not (one.kind in "出入" and len(one.payees if one.kind == "出" else one.payers) > 1):
                (payer,), (payee,) = names
                before = found.get((payer, payee, one.currency), Total(payer, payee, one.kind, one.currency or "未写", Decimal(0), 0))
                found[payer, payee, one.currency] = Total(payer, payee, one.kind, before.currency, None if None in (
                    before.amount, one.amount) else before.amount + one.amount, before.count + one.stated)
        return found.values()

    def _shown(self, one, alike, by):
        """Both sides of one line, in words. `alike` is _alike of all the lines."""
        def side(parties, others):
            parties = parties - {REST} or parties  # No party more.
            names = {party.label for party in parties}
            if all(party.own for party in parties):
                if len(names) > 1:
                    return f"本方 {len(parties)} 个账户"
                name = _text(*names)
                if one.kind == "内":
                    return name + (f"（{_text(next(iter(parties)).account)}）" if len(alike[0][next(iter(names))]) > 1 else "")
                return name + (f"（{len(parties)} 个账户）" if len(parties) > 1 else "")
            if len(parties) > 1:
                return f"{len(parties)} 个对方"
            # One name on several accounts is told apart by the account.
            (party,) = parties
            return _text(party.label) + (f"（{_text(party.account) if party.account else '未写账号'}）" if by == "对方" and len(others[party.label]) > 1 else "")
        return side(one.payers, alike[1]), side(one.payees, alike[2])

    def _certain(self, db, where, params, side, whose, reached, label="null::varchar", back=None):
        """Of the chosen records, by what `whose` calls the end `side` of each (or its two ends and `label`): what may fall
        away of the sum of each, also because one of `back` may be the same payment, and `(field, currency, amount, (payer, payee))` of the payments a question of their own
        may take to another."""
        def chosen(known):
            sums = {}
            for flow, payer, payee, word in db.execute(_BASE + f"""select flow_no,payer_key,payee_key,{label} from base
                    where ({where}) and flow_no in (select unnest(?::bigint[]))""", [*params, known]).fetchall():
                if name := whose({"payer": payer, "payee": payee}.get(side, (payer, payee, word))):
                    sums.setdefault(name, []).append(flow)
            return sums
        def beside(known):
            return [flow for flow, in db.execute(_BASE + f"select flow_no from base where ({back[0]}) and flow_no in (select unnest(?::bigint[]))", [*back[1], known]).fetchall()] if back else ()
        state, parts, asked = canvas_sums.open_parts(self.snap, chosen, beside, reached,
                                                     ending=lambda flows: self._ending(db, where, params, flows))
        moves = {}
        for flow, currency, amount, payer, payee in db.execute(_BASE + f"""select flow_no,coalesce(currency,''),amount,payer_key,payee_key from base
                where ({where}) and flow_no in (select unnest(?::bigint[]))""", [*params, sorted(asked)]).fetchall() if asked else ():
            payment, kind = asked[flow]
            kind = "direction" if kind == "orientation" else kind
            if kind != "status":  # Whether it was paid at all makes nobody else's sum larger.
                moves.setdefault((payment, kind), (kind, currency, amount, (payer, payee)))
        return state, parts, [*moves.values()]

    def _waiting(self, db, given):
        """The original rows whose direction is open, that count nowhere: those the conditions leave, as far as such a row
        tells, and the conditions it does not tell of, in words."""
        # A source observation without a posted flow has no drawing membership.
        if self.selected is not None:
            return [], ""
        rows = canvas_sums.waiting(self.snap)
        if not rows:
            return [], ""
        tells = {"when", "currency", "file", *_AMOUNTS} - ({"when"} if given.get("weekly") else set())
        where, params, _ = self._where({key: value for key, value in given.items() if key in tells}, waiting=True)
        left = {row[0] for row in db.execute(f"""with base as (select * replace (try_cast("time" as timestamp) as "time",try_cast(amount as decimal(18,2)) as amount) from (
                select unnest(?::bigint[]) place,unnest(?::varchar[]) "time",unnest(?::varchar[]) amount,unnest(?::varchar[]) currency,
                    unnest(?::varchar[]) sheet,unnest(?::varchar[]) source_id))
            select place from base where coalesce(({where}),true)""", [[*range(len(rows))], *([row[key] for row in rows] for key in (
                "trade_time", "amount", "currency", "member_path", "source_id")), *params]).fetchall()}
        rest = {key: value for key, value in given.items() if key not in tells and not (key in ("payer", "payee", "party") and value in OWN_WORDS)}
        return [row for place, row in enumerate(rows) if place in left], self._where(rest)[2]

    def _untold(self, db, given):
        """The payments that fit whatever their originals state of the conditions, and state nothing of the rest:
        ``(what is not stated, its sum in one currency)``. They are in no count, no sum and no list."""
        hours = {"clock_from", "clock_to"} & given.keys()
        tests = []

        def test(words, names, unknown, params=()):
            tests.append((words, names, _where({key: given[key] for key in given if key in names})[:2], unknown, params))
        if hours:
            possible, params, _ = _window(given, possible=True)
            test("时刻", {"when", "weekly", *hours}, possible, params)
        if "when" in given or hours:
            test("时间", {"when", "weekly", *hours}, '"time" is null')
        if names := {*_AMOUNTS} & given.keys():
            test("金额", names, "amount is null")
        if "currency" in given:
            test("币种", {"currency"}, "nullif(trim(currency),'') is null")
        if "summary" in given:
            test("摘要", {"summary"}, "nullif(trim(summary),'') is null")
        if omitted := given.get("excluded"):
            # Missing evidence for a negative cannot prove its complement.
            # A definite exclusion on another field still rules out the row.
            predicate, values, _ = _where({"excluded": omitted})
            for words, absent in dict.fromkeys(_unstated_exclusion(*one) for one in omitted):
                test(words, {"excluded"}, f"({absent}) and ({predicate}) is null", values)
        for name, words in (("payer", "付款方"), ("payee", "收款方"), ("party", "对方")):
            if name in given and (name != "party" or given[name] not in OWN_WORDS):
                test(words, {name}, "kind is null" if given[name] in OWN_WORDS else "payer_key is null or payee_key is null" if name == "party" else f"{name}_key is null")
                if given[name] not in OWN_WORDS and not re.fullmatch(r"[\dA-Za-z*＊\s-]*\d[\dA-Za-z*＊\s-]*", given[name]):
                    # Asked for by name: a number that has a name anywhere in the case goes by that (`canvas_sums.ask`).
                    test(words + "户名", {name}, " or ".join(f"{side}_key in ({_NAMELESS})" for side in (("payer", "payee") if name == "party" else (name,))))
        if not tests:
            return []
        fixed, values, _ = self._where({key: value for key, value in given.items() if not any(key in names for _, names, *_ in tests)})
        # Each group of conditions once: hours and days may be unstated in two ways.
        groups = {}
        for words, names, held, unknown, params in tests:
            groups.setdefault(frozenset(names), (held, []))[1].append((words, unknown, params))
        columns, given_, reasons = [], [], []
        for (held, more), ways in groups.values():
            columns.append(f"coalesce(({held}),false)")
            given_ += more
            for words, unknown, params in ways:
                columns.append(f"coalesce(({unknown}),false)")
                given_ += params
                reasons.append((len(columns) - 1, words))
        place, sure, fits, told = 0, [], [], []
        for (held, more), ways in groups.values():
            sure.append(f"c[{place + 1}]")
            fits.append("(" + " or ".join(f"c[{place + 1 + step}]" for step in range(len(ways) + 1)) + ")")
            told += [f"case when not c[{place + 1}] and c[{place + 2 + step}] then '{ways[step][0]}' end" for step in range(len(ways))]
            place += len(ways) + 1
        # What another record of the same payment states is stated.
        found = db.execute(_BASE + f""", seen as (select flow_no,coalesce(fact_key,'flow:'||flow_no) payment,[{','.join(columns)}] c from base where {fixed}),
            judged as (select flow_no,payment,{' and '.join(sure)} sure,{' and '.join(fits)} fits,concat_ws('、',{','.join(told)}) told from seen)
            select told,flow_no from judged where fits and not sure and payment not in (select payment from judged where sure or not fits)
            order by all""", [*given_, *values]).fetchall()
        sums, flows = {}, {}
        for told, flow in found:
            flows.setdefault(told, []).append(flow)
        for told, some in flows.items():
            for one, _, _ in self._edges(db, "flow_no in (select unnest(?::bigint[]))", [some]):
                sums.setdefault((told, one.currency), Sum(None, None, one.currency)).add(NOBODY, NOBODY, one)
        return [(told, one) for (told, _), one in sorted(sums.items(), key=lambda item: (item[0][0], item[0][1] or ""))]

    def _waits(self, db, given):
        """Beside a sum, what counts in none because its direction is open, or because the original does not state what
        was asked for."""
        untold = {}
        for words, one in self._untold(db, given):
            untold.setdefault(words, []).append(one)
        return self._directions(db, given) + "".join(
            "另有 " + "、".join(f"{one.stated} 笔 {_text(one.currency or '未写币种')} {_money(one.amount)}" for one in some)
            + f" 原件没有写明{words}，不能确定是否符合，没有计入。" for words, some in untold.items())

    def _directions(self, db, given):
        rows, untold = self._waiting(db, given)
        sums = {}
        for row in rows:
            sums.setdefault(row["currency"], []).append(row["amount"])
        return "另有 " + "、".join(f"{len(some)} 笔 {_text(currency or '未写')} {_money(None if None in some else sum(map(Decimal, some)))}"
                                 for currency, some in sorted(sums.items())) + " 收付方向待定，没有计入" + (
                                     f"，也没有核对是否符合“{_text_long(untold)}”" if untold else "") + "。" if rows else ""

    def _leaders(self, db, where, params, rows, by, given):
        """Who or what comes first in each currency and direction, in words that name the direction. Named only where no
        open question could make it another."""
        if by not in ("对方", "摘要", "月份"):
            return []
        turn = "出" if "payer" in given else "入" if "payee" in given else None
        leaders, alike, ends = {}, _alike(rows), {}
        for one in rows:
            # Asked whom the own side paid, another of its own accounts is one of those paid.
            way = turn if one.kind == "内" else one.kind
            if way not in ("出", "入") or one.payees == {REST} and by == "对方":
                continue
            shown = _text(one.label) if by != "对方" else self._shown(one, alike, by)[way == "出"] + ("（也是本方）" if one.kind == "内" else "")
            group = leaders.setdefault((one.currency, way), {})
            before = group.get(shown, Decimal(0))
            group[shown] = None if None in (before, one.amount) else before + one.amount
            ends |= dict.fromkeys(one.ends, (way, shown))
        if not any(len(group) > 1 for group in leaders.values()):
            return []
        other, back = {"payer": "payee", "payee": "payer"}, None
        if turn:  # What went the other way may turn out to be of this one, or one payment with one of it.
            back = self._where({other.get(key, key): value for key, value in given.items()})[:2]
        state, parts, moves = self._certain(db, where, params, None, ends.get, by == "对方" and turn == "出",
                                            {"月份": '"month"', "摘要": "summary"}.get(by, "null::varchar"), back)
        if state != "settled":
            return []  # The sum above says that the books are not compared yet.
        if back:
            moves += [one for one in self._certain(db, *back, None, lambda _: None, False)[2] if one[0] == "direction"]
        ways = {(payer, payee): way for (payer, payee, _), (way, _) in ends.items()}
        said, waiting = [], self._waiting(db, given)[0] + [{"currency": one.currency or "", "amount": one.amount} for _, one in self._untold(db, given)]
        for (currency, way), group in leaders.items():
            if len(group) < 2 or None in group.values():
                continue
            best = max(group.values())
            role = {"对方": {"出": "收本方钱最多的", "入": "付给本方钱最多的"}[way],
                    "摘要": {"出": "付出最多的摘要", "入": "收入最多的摘要"}[way],
                    "月份": {"出": "付出最多的月份", "入": "收入最多的月份"}[way]}[by]
            lead = [shown for shown, amount in group.items() if amount == best]
            less = [parts.get((way, shown), {}).get(currency or "", (0, Decimal(0)))[1] for shown in lead]
            # A direction in question of this way is in `less`: turned, it leaves this way.
            more = [amount for kind, unit, amount, both in moves if (kind == "currency" or unit in (currency or "", "")) and not (
                kind == "direction" and ways.get(both) == way)] + [row["amount"] for row in waiting if row["currency"] in (currency or "", "")]
            rest = max((amount for shown, amount in group.items() if shown not in lead), default=Decimal(0))
            if None in less or None in more or best - max(less) <= rest + sum(map(Decimal, more)) or len(lead) > 1 and (any(less) or any(map(Decimal, more))):
                # The first by what is counted, and whoever is next, or stands level.
                def figures(shown):
                    open_ = parts.get((way, shown), {}).get(currency or "", (0, Decimal(0)))[1]
                    return f"{shown} 合计 {_money(group[shown])}" + ("" if open_ == 0 else f"（已确认 {_money(None if open_ is None else group[shown] - open_)}）")
                said.append(f"{role}还不能确定（{_text(currency or '未写')}）：" + "，".join(map(figures, sorted(group, key=lambda shown: -group[shown])[:2]))
                            + ("，另有收付方向、币种或所问条件待定的流水" if None in more or any(map(Decimal, more)) else ""))
                continue
            said.append(f"{role}：{'、'.join(lead)}，{_text(currency or '未写')} {_money(best)}")
        return said

    def _undecided(self, db, where, params, given):
        """What the undecided groups among the chosen records leave open, and whether anything is."""
        key = "undecided", where, tuple(map(str, params))
        if key not in self.sums:
            message, pending = self._open(db, where, params, given)
            if self.snap.has_reread_holds and db.execute(
                    _BASE + f"select 1 from base where ({where}) and reread_pending limit 1", params).fetchone():
                message = "原件重读后仍有金额待核，所列合计保留原入账金额。" + message
                pending = True
            self.sums[key] = message, pending
        return self.sums[key]

    def _open(self, db, where, params, given):
        """What is certain of the sum whichever way the open questions are answered, and what is still open."""
        def chosen(sql, values):
            return lambda known: [flow for flow, in db.execute(
                _BASE + f"select flow_no from base where ({sql}) and flow_no in (select unnest(?::bigint[]))", [*values, known]).fetchall()]
        directed, other = bool({"payer", "payee"} & given.keys()), {"payer": "payee", "payee": "payer"}
        # Of one way, what may be one payment with one of the other way is open too.
        back = self._where({other.get(key, key): value for key, value in given.items()})[:2] if directed else (where, params)
        state, part = canvas_sums.open_part(self.snap, chosen(where, params), chosen(*back), lambda flows: self._ending(db, where, params, flows),
                                            directed or given.get("party", OWN) not in OWN_WORDS)
        if state != "settled":
            return "各份流水的比对未完成，这里的笔数和合计尚未确认。", True
        rows = db.execute(_BASE + f"""select b.flow_no,coalesce(b.fact_key,'flow:'||b.flow_no),p.kind||':'||p.group_key
            from (select * from base where {where}) b join pending_members p on p.flow_no=b.flow_no order by all""", params).fetchall()
        if not rows and not part:
            return "", False
        payments, groups = {}, {}
        for flow, payment, group in rows:
            payments.setdefault(payment, set()).add(flow)
            if not group.startswith("event:"):
                groups.setdefault(group, set()).add(payment)
        count = canvas_sums.undecided(self.snap, [tuple(sorted(flows)) for flows in payments.values()]) if any(len(group) > 1 for group in groups.values()) else 0
        if not count and not part:
            return f"另有 {len({row[0] for row in rows})} 条流水和别的流水是否同一笔还待核，这里各按原样计。", True
        said = f"其中 {count} 组待核，暂按原样分别计。" if count else ""
        fewer, _ = part.pop(None, (0, None))  # Two currencies of what may be one payment: both amounts stay.
        waiting = "、".join((f"{number} 笔 " if number else "") + f"{_text(currency or '未写')} {_money(amount)}"
                           for currency, (number, amount) in part.items())
        if waiting and directed:
            whole = {}
            for one, _, _ in self._edges(db, where, params):
                whole.setdefault(one.currency, Sum(None, None, one.currency)).add(NOBODY, NOBODY, one)
            said += "已确认 " + "、".join(
                f"{one.stated - less} 笔 {_text(currency or '未写')} {_money(None if None in (one.amount, open_) else one.amount - open_)}"
                for currency, one in sorted(whole.items()) for less, open_ in [part.get(currency, (0, Decimal(0)))] if one.stated > less or len(whole) == 1) + f"，待认定 {waiting}。"
        elif waiting:  # What went out and what came in are not one sum to take it from.
            said += f"待认定 {waiting}" + ("。" if fewer else "，其余已确认。")
        if fewer:
            said += f"有 {fewer} 笔可能与另一币种的一笔是同一笔：这不影响各币种的金额，总笔数中 {fewer} 笔待认定。"
        return said, True

    def _own_ways(self, db, given, rows):
        """Asked about one own person: the lines by what they are to that person, or nothing."""
        if given.get("party", OWN) in OWN_WORDS or {"payer", "payee"} & given.keys() or not any(one.kind == "内" for one in rows):
            return {}
        # A payment to another own account is money paid, not a thing between accounts.
        mine, sides = set(), {"付出": [], "收进": [], "自己账户之间互转": []}
        for side in ("payer", "payee"):
            sql, values = _named(side, given["party"])
            mine |= {row[0] for row in db.execute(_BASE + f"select distinct {side}_party from base where {side}_own and {sql}", values).fetchall()}
        for one in rows:
            paid, got = ({party.party for party in side} <= mine for side in (one.payers, one.payees))
            if paid or got:
                sides["自己账户之间互转" if paid and got else "付出" if paid else "收进"].append(one)
        return sides if mine and sum(map(len, sides.values())) == len(rows) else {}

    def _lead(self, db, given, where, params, rows):
        """The answer in one sentence: whose money went to whom, how many payments and how much."""
        def whole(some, counted=True):
            sums = {}
            for one in some:
                sums.setdefault(one.currency, Sum(None, None, one.currency)).add(NOBODY, NOBODY, one)
            return "、".join(f"{_text(currency or '未写')} {_money(one.amount)}" + (f"（{one.stated} 笔）" if counted and len(sums) > 1 else "")
                            for currency, one in sorted(sums.items(), key=lambda item: (not item[0], item[0])))

        def named(name, side):
            value = given.get(name, OWN)
            labels = {party.label for one in rows for party in getattr(one, side)}
            return OWN if value in OWN_WORDS else _text(*labels) if len(labels) == 1 else _text(value)

        count, own = sum(one.count for one in rows), [one for one in rows if one.kind == "内"]
        inside = f"，其中 {sum(one.count for one in own)} 笔 {whole(own, False)} 是本方账户之间互转" if own and len(own) < len(rows) else ""
        if {"payer", "payee"} <= given.keys():
            return f"{named('payer', 'payers')} 付给 {named('payee', 'payees')} 共 {count} 笔，合计 {whole(rows)}{inside}"
        for name, side, word in (("payer", "payers", "付出"), ("payee", "payees", "收进")):
            if name in given:
                return f"{named(name, side)} {word}共 {count} 笔，合计 {whole(rows)}{inside}"
        if sides := self._own_ways(db, given, rows):
            ways = {end: word for word, some in sides.items() for one in some for end in one.ends}
            parts = self._certain(db, where, params, None, ways.get, False)[1]

            def split(word):
                sums = {}
                for one in sides[word]:
                    sums.setdefault(one.currency, Sum(None, None, one.currency)).add(NOBODY, NOBODY, one)
                return "、".join(f"{_text(currency or '未写')} {less[1:]}" for currency, one in sorted(sums.items()) if (less := _split(one, parts.get(word, {}))))
            return f"{_text(given['party'])} 共 {count} 笔：" + "，".join(
                f"{word} {sum(one.count for one in some)} 笔 {whole(some, False)}" for word, some in sides.items() if some) + "".join(
                    f"。{word}中 {less}" for word in sides if (less := split(word)))
        kinds = {}
        for one in rows:
            kinds[one.kind] = kinds.get(one.kind, 0) + one.count
        return f"共 {count} 笔" + ("（" + "，".join(f"{KINDS[kind]} {kinds[kind]} 笔" for kind in KINDS if kind in kinds) + (
            "，互转每笔只计一次" if own else "") + "）" if len(kinds) > 1 else "")

    def _totals(self, db, given, where, params, notes):
        by = given.get("by", "不分组")
        rows, whole = self._grouped(db, by, where, params), self._grouped(db, "不分组", where, params)
        listed = rows
        if by in ("不分组", "对方") and COUPLES.search(self.facts.question):
            # Asked by payer and payee, 2 个对方 is no name to read in a table or a file.
            by = "对方"
            rows, listed = self._grouped(db, by, where, params), self._grouped(db, by, where, params, apart=True)
        lines, alike = [], _alike(listed)
        for one in listed[:GROUP_ROWS]:
            sides = self._shown(one, alike, by) if one.kind else ("方向未定", "方向未定")
            extra = [_text(one.label)] if by in ("月份", "摘要") else []
            lines.append([*extra, *sides, _text(one.currency or "未写"), str(one.stated), _money(one.amount)])
        said = self._leaders(db, where, params, rows, by, given)
        if not {"payer", "payee"} & given.keys():
            ways = {}
            for one in whole:
                if one.kind in ("出", "入", "内"):
                    ways.setdefault(one.kind, {}).setdefault(one.currency, Sum(one.kind, None, one.currency)).add(NOBODY, NOBODY, one)
            kinds = {end: one.kind for one in whole for end in one.ends}
            parts = self._certain(db, where, params, None, kinds.get, False)[1]
            # What is open is told of each way. Of one own person the answer's first sentence does.
            if by != "不分组" and len(rows) > 1 or any(parts.values()) and not self._own_ways(db, given, whole):
                said = [f"{KINDS[kind]}合计 " + "、".join(f"{_text(currency or '未写')} {_money(one.amount)}（{one.stated} 笔{_split(one, parts.get(kind, {}))}）"
                                                        for currency, one in ways[kind].items()) for kind in KINDS if kind in ways] + said
        conflicts = db.execute(_BASE + f"select count(*) from base where event_status='conflict' and {where}", params).fetchone()[0]
        clash = f"其中 {conflicts} 条流水的事件判定有冲突，按原流水各自计入，与画布相同，可能重复。" if conflicts else ""
        self.unsure = bool(conflicts)
        notes += self._short(db, where, params) + self._merged(db, given, by, where, params)
        others = {party for one in rows for side in (one.payers, one.payees) for party in side if not party.own and party.party and party is not REST}
        if by == "对方" and len({party.label for party in others}) < len(others):
            notes.append("同名的不同账户分开列，没有合并。")
        head = [*([by] if by in ("月份", "摘要") else []), "付款方", "收款方", "币种", "笔数", "合计"]
        table = _table(head, lines)
        if len(listed) > GROUP_ROWS:
            self.facts.unlisted = True
            table += f"\n\n另有 {len(listed) - GROUP_ROWS} 组未列。"
        return "\n\n".join([self._lead(db, given, where, params, whole) + "。" + clash + self._undecided(db, where, params, given)[0] + self._waits(db, given)
                            + self._drawn(db, given, where, params)
                            + ("\n\n" if said else "") + "；".join(said) + ("。" if said else ""), table])

    def _merged(self, db, given, by, where, params):
        """Where a person of the answer is put together from no more than how an account is written."""
        people = [value for name in ("payer", "payee", "party") if (value := given.get(name, OWN)) not in OWN_WORDS]
        if not people and by != "对方":
            return []
        notes, leaves, bare, ends = [], {}, {}, {}
        for one, payer, payee in self._edges(db, where, params):
            for key, party in ((one.payer, payer), (one.payee, payee)):
                if key:
                    ends.setdefault(party.label, set()).add(key)
                    if _nameless(one):
                        bare[party.label] = bare.get(party.label, 0) + one.count
                if key and key.startswith(counterparty.LEAF_PREFIX):
                    leaves.setdefault(party.label, set()).add(key)
        if alike := sorted(name for name, keys in leaves.items() if len(keys) > 1):
            notes.append(f"{'、'.join(map(_text, alike[:3]))}{f'等 {len(alike)} 个对方' if len(alike) > 3 else ''}没有账号，按户名合在一起，不一定是同一人。")
        # In a table of names alone everyone called the same goes by one key.
        if alike := sorted(name for name, count in bare.items() if name not in alike and (count > 1 or by != "对方" and len(ends[name]) > 1)):
            notes.append(f"{'、'.join(map(_text, alike[:3]))}{f'等 {len(alike)} 个名字' if len(alike) > 3 else ''}有只写户名、没有账号的流水，按户名合在一起，不一定是同一人。")
        bare = db.execute(_BASE + "select count(*) from base where (" + " or ".join(f"""(not {side}_own or way='{other}') and (nullif(trim({side}_name),'') is null
                    or ({side}_key,{side}_written) in (select key,written from party_names where whole and name=''))
                and {side}_key in (select key from party_names n join parties p using(key) where n.known and n.name not in ('',coalesce(p.account,'')))"""
            for side, other in (("payer", "入"), ("payee", "出"))) + f") and ({where})", params).fetchone()[0]
        if bare:
            notes.append(f"其中 {bare} 条流水没有写对方户名，按账号相同归入。")
        return notes + self._spelled(db, given, where, params)

    def _spelled(self, db, given, where, params):
        """Of a person asked for by name, how the records counted for them otherwise write it."""
        notes = []
        for person in dict.fromkeys(value for name in ("payer", "payee", "party") if (value := given.get(name, OWN)) not in OWN_WORDS):
            if canvas_sums.account_number(person):
                continue
            ends = [side for side in ("payer", "payee") if given.get(side) == person or given.get("party") == person]
            found = db.execute(_BASE + "select name,count(distinct flow_no) n from (" + " union all ".join(
                f"""select b.flow_no,a.name from base b join asked_names a on a.key=b.{side}_key and a.written=b.{side}_written
                    where a.asked=? and a.state='same' and a.name<>'' and b.flow_no in (select flow_no from base where {where})""" for side in ends)
                + ") group by 1 order by n desc,1", [person, *params] * len(ends)).fetchall()
            if found:
                notes.append(f"{_text(person)}的流水中，户名写作{'、'.join(f'“{_text(name)}”的有 {count} 条' for name, count in found[:3])}"
                             f"{f'，另有 {len(found) - 3} 种写法' if len(found) > 3 else ''}，账号相同，已一并计入。")
        return notes

    def _asked(self, db, given):
        """The two the question names outright, or the one of several own people, put where the model left them out."""
        facts = self.facts
        if self.each or {"trade_no", "original", "file"} & given.keys() or given.get("by") == RETURNED:
            return given
        people = {name: given[name] for name in ("payer", "payee", "party") if given.get(name, OWN) not in OWN_WORDS}
        held = frozenset(given) - {"payer", "payee", "party", "money", "by", "order", "limit"}
        # Asked of a day or an amount too, the sum without it is no answer to put first, nor one to stay there.
        wanted = not held and not facts.first if facts.plain else bool(held) and held > facts.held
        def one_of(value, names):
            return any(value in one or one in value for one in names)
        payer, payee = facts.pair or ("", "")
        # Of a question that asks for more, 转回来多少, the other way round may be the model's next step and no slip.
        # Once the two have had their sum there, every further question is the model's own.
        fits = {"payer": (payer,), "payee": (payee,), "party": () if held else facts.pair} if not facts.clear else dict.fromkeys(("payer", "payee", "party"), facts.pair)
        if facts.pair and (wanted and facts.clear or not facts.shown) and all(one_of(value, fits[name]) for name, value in people.items()):
            given = {key: value for key, value in given.items() if key not in ("party", "money")}
            given["payer"], given["payee"] = facts.pair
            if given.get("by") in ("对方", "本方账户"):
                del given["by"]
        elif (plain := self._way(db, given, people)) is not None:
            given = plain
        elif facts.alone and not people and "alone" not in facts.objected:
            self.named_alone = True
            side = MONEY.get(given.pop("money", None)) or next((name for name in ("payer", "payee") if name in given), "party")
            given = {**{key: value for key, value in given.items() if key not in ("payer", "payee", "party")}, side: facts.alone}
        self.paired = bool(facts.pair) and (given.get("payer"), given.get("payee")) == facts.pair
        self.answers = self.paired and wanted
        self.held = held
        return given

    def _days_alone(self, db, stamps):
        """Of these records and times, the records whose original leaves the clock open. Such a day is kept as its midnight
        and is told as the day alone, never as 00:00:00. A midnight the original writes among other clocks stays
        (`case_database.written_midnights`)."""
        midnight = [flow for flow, when in stamps if when and when.time() == MIDNIGHT]
        if midnight:
            # A proved instant tells its clock, whether or not the original's own cell can be read back.
            midnight = set(midnight) - {row[0] for row in db.execute("""select distinct flow_no from ledger_rows
                where flow_no in (select unnest(?::bigint[])) and utc_time is not null""", [midnight]).fetchall()}
        if midnight:
            midnight = sorted(midnight)
            if self.snap.unread:
                self.snap.clocks(midnight)
            bare = set(midnight) - {row[0] for row in db.execute("""select distinct flow_no from source_records
                where flow_no in (select unnest(?::bigint[])) and time_precision in ('minute','second','fraction')""", [midnight]).fetchall()}
            return bare - database.written_midnights(self.snap, {flow: when for flow, when in stamps if flow in bare})
        return set()

    def _positions(self, records, file, *, clocks=None):
        """Keep the same journal key for the label, cells and click. Never put it in the URL."""
        if not records:
            return {}
        qualified = file and self.export is None
        if qualified:
            selection = Drawing(self.snap.case_id, self.canvas or 0)
        with database.committed(self.snap.case_id):
            if clocks is not None and analysis_snapshot.revision(self.snap.case_id) != self.snap.revision:
                raise database.QueryError("snapshot_closed", "案件已有新的变化，请重试。")
            stands = located(self.snap.case_id, [(place.source, place.record) for place in records], clocks=clocks)
            if qualified:
                from . import original_table, trace_review
                selection.selected(trace_review.canvas_membership(self.snap.case_id, self.canvas or 0))
                evidence = original_table.citation_evidence(self.snap.case_id, records)
        links = {}
        for place in records:
            words = stands.get((place.source, place.record)) or f"{_text(place.member)} 第 {place.row} 行"
            if qualified and place not in self.facts.places:
                self.facts.places[place] = Citation(place, words, evidence.get(place), selection)
            links[place] = _linked(words, place.flow, self.facts.places.get(place) if qualified else None)
        return links

    def _chronology(self, db, base, values, where, file, latest):
        """One interval per payment, using every selected observation before taking a display representative."""
        selected = base + f""", selected as (select flow_no,pending,utc_time,"time",_time_lo,_time_hi,
            coalesce(fact_key,'flow:'||flow_no) payment from base where {where})"""
        # A non-zero second already proves a clock finer than a minute. On a lazy
        # snapshot read the ambiguous minutes in scope, including those beyond LIMIT.
        minute = """utc_time is null and _time_hi is null and "time"=date_trunc('minute',"time")"""
        if self.snap.unread:
            needed = db.execute(selected + f"""select flow_no from selected where {minute}
                and flow_no in (select flow_no from record_clocks)""", values).fetchall()
            if needed:
                self.snap.clocks([flow for flow, in needed])
        supports = f"({_supports(file)})" if file else "ledger_supports"
        # Earliest is possible when the lower edge reaches the smallest upper
        # edge. Latest is symmetric. Only coincident points prove a tie.
        edge, possible, ordering = (("max(lo)", "hi>=edge", "hi desc") if latest
                                    else ("min(hi)", "lo<=edge", "lo"))
        sql = selected + f""",
            minutes as (select flow_no from {supports} where flow_no in (select flow_no from selected where {minute})
                group by flow_no having not bool_and(coalesce(time_precision in ('second','fraction'),false))),
            spans as (select payment,min(flow_no) flow_no,bool_or(pending) any_pending,
                bool_or(utc_time is not null) zoned,bool_or(utc_time is null and "time" is not null) wall,
                coalesce(min(utc_time),min(coalesce(_time_lo,"time"))) lo,
                coalesce(max(utc_time),max(coalesce(_time_hi,if(m.flow_no is null,"time","time"+interval '59.999999 seconds')))) hi,
                bool_or(_time_hi is not null and hour(coalesce(_time_lo,"time"))<>hour(_time_hi)) bare
                from selected left join minutes m using(flow_no) group by payment),
            bounds as (select *,{edge} over (partition by zoned) edge,
                bool_or(zoned) over () and bool_or(wall) over () mixed from spans),
            ranked as (select *,row_number() over (order by zoned desc,{ordering} nulls last,flow_no) place,
                count(*) over () many,count(*) filter(where {possible}) over (partition by zoned) alike,
                bool_or(lo<>hi) filter(where {possible}) over (partition by zoned) overlap_found,
                bool_and(lo::date=hi::date and lo::date=edge::date) filter(where {possible}) over () same_day,
                count(*) over (partition by lo::date) on_day,count(*) filter(where bare) over (partition by lo::date) undetermined
                from bounds),
            placed as (select s.*,r.any_pending,r.place,r.many,r.alike,r.mixed,r.overlap_found,r.on_day,
                    if(r.same_day,r.undetermined,0) undetermined,r.bare
                from ranked r join base s using(flow_no))"""
        return sql, [*values, file] if file else values

    def _listed(self, db, order, limit, where, params, original, file=None):
        by_amount = order.startswith("amount")
        named = next(name for name, sql in ORDERS.items() if sql == order)
        asked = _asked_order(self.facts.question) == named
        base, values = _details(file, params)
        if by_amount:
            sql = base + f""", chosen as (select *, row_number() over (partition by coalesce(fact_key,'flow:'||flow_no)
                    order by flow_no) rn, bool_or(pending) over (partition by coalesce(fact_key,'flow:'||flow_no)) any_pending
                    from base where {where}),
                placed as (select *, row_number() over (partition by currency order by {order}, flow_no) place,
                    count(*) over (partition by currency) many,count(*) over (partition by currency,amount) alike
                    from chosen where rn=1)"""
        else:
            sql, values = self._chronology(db, base, values, where, file, named == "时间从晚到早")
        clock_info = "" if by_amount else ",utc_time,mixed,overlap_found,on_day,undetermined,bare"
        rows = db.execute(sql + f"""
            select flow_no,"time",payer_label,payee_label,currency,amount,summary,trade_no,source_id,record_no,sheet,src_row,
                fact_key is null conflicted,any_pending,place,many,alike{clock_info} from placed where place<=?
            order by {"currency nulls last," if by_amount else ""} place""", [*values, limit]).fetchall()
        unclear, dated = "", False
        clocks = None
        if not by_amount and rows:
            alike, _, mixed, overlap, on_day, bare, dated = rows[0][16:]
            if mixed:
                unclear = "有的流水写了时区，有的没写，分不出先后。"
            elif overlap and alike > 1:
                if bare and asked:
                    day = rows[0][1].date()
                    unclear = f"**{_MOST[named]}的在 {day}**，当天有 {on_day} 笔，其中 {bare} 笔时刻不明，分不出先后。"
                else:
                    unclear = "原件记载的时间范围重叠，分不出先后。"
            clocks = {}
            self.snap.clocks([row[0] for row in rows])
            precision = {(source, record): value for source, record, value in db.execute("""
                select source_id,record_no,time_precision from source_records
                where (source_id,record_no) in (select unnest(?::varchar[]),unnest(?::bigint[]))""",
                [[row[8] for row in rows], [row[9] for row in rows]]).fetchall()}
        positions = self._positions([drill.Place(row[0], *row[8:12]) for row in rows], file, clocks=clocks)
        lines, places, many, first = [], [], {}, [unclear] if unclear else []
        days = self._days_alone(db, [row[:2] for row in rows])
        if asked:
            column, words = ("amount", "金额") if by_amount else ('"time"', "时间")
            if blank := db.execute(_BASE + f"select count(*) from base where {column} is null and ({where})", params).fetchone()[0]:
                first.append(f"另有 {blank} 条流水没有登记{words}，没有参加比较。")
        questioned = canvas_sums.open_parts(self.snap, lambda known: {}, lambda known: ())[2]
        for flow, when, payer, payee, currency, amount, summary, trade, source, record, sheet, line, conflicted, pending, place, count, alike, *clock in rows:
            self.facts.listed.add(flow)
            many[currency if by_amount else ""] = count
            state = "、".join(word for word, on in (("冲突", conflicted), ("待核", pending), ("待认定", flow in questioned)) if on)
            location = drill.Place(flow, source, record, sheet, line)
            position = positions[location]
            shown = _printed_clock(when, clock[0], precision.get((source, record)),
                                   clocks.get((source, record), (None, None)), flow in days) if clock else None
            lines.append(_cells(when, flow in days, payer, payee, currency, amount, summary, state, trade, position, printed=shown))
            if asked and not unclear and place == 1 and (amount if by_amount else when) is not None:
                stamp = lines[-1][0] + ("（时刻不明）" if dated else "")
                one = f"{stamp}，{lines[-1][1]} 付给 {lines[-1][2]} {lines[-1][3]} {lines[-1][4]}{f'（{state}）' if state else ''}，{position}。"
                most = (f"{_text(currency)} " if by_amount else "") + _MOST[named]
                first.insert(sum(line.startswith("**") for line in first), f"**{most}的一笔**：{one}" if alike == 1 else f"**{most}的有 {alike} 笔，{'金额' if by_amount else '时间'}相同**，其中一笔：{one}")
            if original and len(places) < ORIGINALS:
                places.append(location)
        table = _table(LINE, lines)
        left = sum(many.values()) - len(rows)
        if left:
            self.facts.unlisted = True
        sequence = "仅列举" if unclear else f"按{'各币种' if by_amount else ''}{named}列出"
        return first, table + (f"\n\n以上{sequence} {len(rows)} 笔，另有 {left} 笔未列。" if left else ""), places

    def _returned(self, db, where, params, word=None, timed=False, person=None, file=None):
        other = "另一笔不限摘要" + ("，但也在同一时间内" if timed else "")
        # One account: one the canvas takes for one, or one number under one name, which each file may have a key of its own
        # for. Of an own account its ledger tells, and a record of no one's ledger, which shows both ends'. What an account
        # got or paid may stand in another's ledger alone: that is looked at for the `person` asked for, and otherwise
        # only named (`_passed`), since one that half the case deals with has pairs without end. Two that dealt with one
        # another are told of once, from the own side, or else from the one that paid first.
        (paid, theirs), (got, more) = (_named(side, person) if person else ("false", []) for side in ("payer", "payee"))
        joined = """select a.payer_party party,a.flow_no paid,b.flow_no got from outs a join ins b on {} and a.currency=b.currency and a.amount=b.amount"""
        name = f"starts_with(a.payer_key,'{counterparty.LEAF_PREFIX}') or starts_with(b.payee_key,'{counterparty.LEAF_PREFIX}')"
        # Keep duplicate uncertainty separate. A single selected alias of
        # either payment can carry a dispute about its retained original.
        held = ("bool_or(reread_pending) over (partition by coalesce(fact_key,'flow:'||flow_no))"
                if self.snap.has_reread_holds else "false")
        base, values = _details(file, params)
        found = base + f""", chosen as (select *,coalesce(fact_key,'flow:'||flow_no) payment,
                {held} held_payment,coalesce("time",timestamp 'infinity') moment from base where {where}),
            outs as (select * from chosen c where way='出' or payer_key is distinct from payee_key and (way is null or {paid} and not exists(
                select 1 from chosen o where c.payer_own and o.way='出' and o.payer_party=c.payer_party and o.currency=c.currency and o.amount=c.amount))),
            ins as (select * from chosen c where way='入' or payer_key is distinct from payee_key and (way is null or {got} and not exists(
                select 1 from chosen o where c.payee_own and o.way='入' and o.payee_party=c.payee_party and o.currency=c.currency and o.amount=c.amount))),
            pairs as (select party,paid,got,a.payer_own own from (
                    {joined.format("a.payer_party=b.payee_party")} union
                    {joined.format("a.way='出' and b.way='入' and nullif(trim(a.own_account),'')=trim(b.own_account) and coalesce(trim(a.own_name),'')=coalesce(trim(b.own_name),'')")})
                join chosen a on a.flow_no=paid join chosen b on b.flow_no=got
                where (a.fact_key is distinct from b.fact_key or a.fact_key is null) and a.flow_no<>b.flow_no
                    and ({_WRITTEN.format("a.summary")} or {_WRITTEN.format("b.summary")})
                    and (own or a.payee_party is distinct from b.payer_party
                        or not a.payee_own and (a.moment,a.flow_no)<(b.moment,b.flow_no))
                qualify row_number() over (partition by party,a.payment,b.payment order by paid,got)=1)
            """
        rows = db.execute(found + f"""select a.flow_no,a."time",a.payer_label,a.payee_label,a.currency,a.amount,
                b.flow_no,b."time",b.payer_label,b.payee_label,
                a.fact_key is null or b.fact_key is null or a.pending and b.pending doubtful,
                a.held_payment or b.held_payment rereading, {name},
                count(*) over (partition by party,a.payee_party,b.payer_party,a.currency,a.amount,a."time",b."time")>1, count(*) over (), bool_and(own) over (),
                a.trade_no,a.source_id,a.record_no,a.sheet,a.src_row,b.trade_no,b.source_id,b.record_no,b.sheet,b.src_row
            from pairs join chosen a on a.flow_no=paid join chosen b on b.flow_no=got
            order by (a.payee_label=b.payer_label) desc, a.amount desc, a."time", b."time", a.flow_no, b.flow_no limit ?""",
                          [*values, *theirs, *more, word or "", word or "", LIST_ROWS]).fetchall()
        beside = [] if person else self._passed(db, where, params, word or "")
        if not rows:
            self.facts.empties += 1
            whose = "本方" if beside else ""
            return "\n\n".join([f"没有同一{whose}账户一出一入、币种和金额都相同的两笔。" + (f"（其中一笔摘要含“{_text(word)}”，{other}）" if word else ""), *beside])
        lines, days = [], self._days_alone(db, [stamp for row in rows for stamp in (row[:2], row[6:8])])
        positions = self._positions([drill.Place(row[at], *row[start:start + 4]) for row in rows
                                     for at, start in ((0, 17), (6, 22))], file)

        def origin(flow, trade, source, record, sheet, line):
            self.facts.listed.add(flow)
            return (_text(trade) + "，" if trade else "") + positions[drill.Place(flow, source, record, sheet, line)]
        for out, out_time, payer, payee, currency, amount, back, back_time, back_payer, back_payee, doubtful, rereading, named, again, count, own, *places in rows:
            lines.append([_text(currency), format(amount, ",f"), f"{_text(payer)} 付给 {_text(payee)}", _moment(out_time, out in days),
                          f"{_text(back_payer)} 付给 {_text(back_payee)}", _moment(back_time, back in days),
                          origin(out, *places[:5]), origin(back, *places[5:]),
                          "、".join(word_ for word_, on in (
                              ("待核（原件重读）" if rereading else "待核", doubtful or rereading),
                              ("没有账号，按户名配", named), ("与另一对两端、金额、时间都相同，可能重复", again)) if on)])
        return "\n\n".join([(f"其中一笔有这个摘要，{other}。" if word else "") + f"同一{'本方' if own else ''}账户付出又收进相同金额的，有 {count} 对。金额相同不等于就是还款，是不是要另行核实，摘要只作线索。",
                            _table(["币种", "金额", "付出", "付出时间", "收进", "收进时间", "付出的流水号和原件位置", "收进的流水号和原件位置", "状态"], lines)]
                           + ([f"另有 {count - len(rows)} 对未列。"] if count > len(rows) else []) + beside)

    def _passed(self, db, where, params, word):
        """Who got and paid the same amount, to or from more than one, by what stands in another's ledger alone. Each
        amount is looked at once, however many pairs it makes."""
        sets = {"any": "true", "word": "worded", "told": "not seen", "both": "worded and not seen"}
        ends = " union all ".join(f"""select {side}_party party,coalesce({peer}_party,'') peer,currency,amount,'{turn}' turn,{side}_own own,
                way is null or way='{way}' seen,{_WRITTEN.format('summary')} worded from base
                where payer_key is distinct from payee_key and {side}_key is not null and amount is not null and ({where})"""
                               for side, peer, turn, way in (("payer", "payee", "paid", "出"), ("payee", "payer", "got", "入")))
        least = ",".join(f"{end}(peer) filter (turn='{turn}' and {sql}) {turn}_{name}_{end}"
                         for turn in ("paid", "got") for name, sql in sets.items() for end in ("min", "max"))
        # A pair of these two sets: one of each, and not all with one and the same. That one is the own side then and tells
        # of it, but where both are own accounts each may have in its ledger only what it paid.
        apart = " or ".join(f"(own or least(paid_{a}_min,got_{b}_min)<greatest(paid_{a}_max,got_{b}_max)) and paid_{a}_min is not null and got_{b}_min is not null"
                            for a, b in (("both", "any"), ("told", "word"), ("word", "told"), ("any", "both")))
        rows = db.execute(_BASE + f""", ends as ({ends}), told as (select * from ends
                -- What an own account's ledger has, another's says again.
                qualify not own or seen or not bool_or(seen) over (partition by party,currency,amount,turn)),
            amounts as (select party,bool_or(own) own,{least} from told group by party,currency,amount)
            select p.label,count(*) over () from (select party,count(*) n from amounts where {apart} group by party) a
                join (select party,min(label) label from parties group by party) p using(party) group by p.label order by sum(n) desc,p.label limit 3""",
                          [word, *params, word, *params]).fetchall()
        if not rows:
            return []
        more = f" 等 {rows[0][1]} 方" if rows[0][1] > len(rows) else ""
        return [f"收进又付出相同金额、要对照别人的账本才看得出的，这里没有列出：{'、'.join(_text(name) for name, _ in rows)}{more}。点名问其中一方会列出。"]

    def seen(self, snap, flows):
        """The records a free query or a drill showed, with both sides as the ledger has them."""
        with database.checked_read(snap, "select flow_no from ledger_rows", timeout=SECONDS):
            scope(snap, self.facts)
            self.snap = snap
            self._selection()
            given = self._requested({}, materialized=True)
            if canvas_asked.excludes(self.facts):
                given = canvas_kept.explicit_conditions(self.facts, given)
            if self.selected is not None or given:
                where, params, _ = self._where(given)
                if not flows or snap.connection.execute(_BASE + f"""select count(*) from base
                        where flow_no in (select unnest(?::bigint[])) and ({where})""",
                        [list(flows), *params]).fetchone()[0] != len(flows):
                    raise Refused("无法确认这笔流水在指定范围内，请用 case_db_summary 核对后再下钻。")
            # The query may give us IDs without applying a clock at all.
            # Check the print before choosing a representative. Displaying
            # a written midnight does not put it inside the requested night.
            sure, possible, values, more = "true", "true", [], []
            if window := asked_window(self.facts):
                sure, values, _ = _window(window)
                possible, more, _ = _window(window, possible=True)
                # An unfiltered SELECT can also have found the opposite
                # direction. Apply the same unambiguous reading as _one_way.
                if side := canvas_limits.side(self.facts):
                    possible = f"({possible}) and {side}_own"
            elif canvas_dates.hours(self.facts.question):
                sure = '_time_hi is null and "time" is not null'
            rows = snap.connection.execute(_BASE + f""", fits as (
                    select *,coalesce(({sure}),false) proved from base
                    where flow_no in (select unnest(?::bigint[])) and ({possible})),
                chosen as (select *,row_number() over (partition by coalesce(fact_key,'flow:'||flow_no)
                    order by proved desc,flow_no) rn from fits)
                select flow_no,"time",payer_label,payee_label,currency,amount,fact_key is null,pending,summary,trade_no,source_id,record_no,sheet,src_row,proved
                from chosen where rn=1""", [*values, list(flows)[:200], *more]).fetchall()
            stands = located(snap.case_id, [(row[10], row[11]) for row in rows])
            alone = self._days_alone(snap.connection, [row[:2] for row in rows])
        self.facts.unshown, self.facts.cut = False, ""
        for flow, when, payer, payee, currency, amount, conflicted, pending, summary, trade, source, record, sheet, line, proved in rows:
            state = "、".join(word for word, on in (("冲突", conflicted), ("待核", pending)) if on)
            self.facts.flows[flow] = Flow(flow, str(when)[:10] if when else "", payer or "", payee or "", currency or "未写", amount,
                                          state, _cells(when, flow in alone, payer, payee, currency, amount, summary, state, trade, _linked(
                                              stands.get((source, record)) or f"{_text(sheet)} 第 {line} 行", flow)), not proved)

    def queried(self, snap, result, sql):
        """A free query answers with the records it names. Its other numbers carry the model's own labels and are not shown.
        Returns what to tell the model where the query left out a part of the time that was asked for."""
        columns, rows, self.facts.used = result.columns, result.rows, True
        with database.checked_read(snap, "select flow_no from ledger_rows", timeout=SECONDS):
            who(snap, self.facts)
            tree = canvas_free.written(snap.connection, sql)
            window = asked_window(self.facts)
            self.facts.cut, said = canvas_free.look(snap.connection, self.facts, sql, result, _window(window)[:2] if window else None)
        if self.facts.cut:
            self.facts.unshown = True
            return self.facts.cut
        if canvas_asked.by_weekday(self.facts, sql):
            return  # 周二 is a person of the case. What was paid on Tuesdays is no answer.
        names = [name.lower() for name in columns]
        if not rows:
            self.facts.empties += 1
            self.facts.nothing = True
            self.facts.lost.append(tree)
        elif "flow_no" in names:
            self.facts.queries += [said] * (said not in self.facts.queries)
            self.facts.everything = self.facts.everything or not said
            self.seen(snap, {row[names.index("flow_no")] for row in rows if type(row[names.index("flow_no")]) is int})
            with database.checked_read(snap, "select flow_no from ledger_rows", timeout=SECONDS):
                self.facts.beyond, self.facts.complete = canvas_free.beyond(snap.connection, self.facts)
        else:
            self.facts.unshown = True


def _text_long(text):
    return text.replace("|", "¦").replace("\n", " ").replace("*", "＊")


def counted(db, given):
    where, params, _ = _where(given)
    return db.execute(_BASE + f"select count(distinct coalesce(fact_key,'flow:'||flow_no)) from base where {where}", params).fetchone()[0]


def times(snap, given):
    """When each payment was, one that two ledgers have told of once. An unknown time of day by its day alone, a midnight
    the original writes out as it stands (`case_database.written_midnights`)."""
    where, params, _ = _where(given)
    rows = snap.connection.execute(_BASE + f"""select min("time"), min("time")=date_trunc('day',min("time"))
        and count(*) filter (where utc_time is not null and "time"=date_trunc('day',"time"))=0, list(flow_no) from base where {where}
        group by coalesce(fact_key,'flow:'||flow_no) order by 1 nulls last""", params).fetchall()
    written = database.written_midnights(snap, {flow: when for when, bare, flows in rows if bare for flow in flows})
    return ["未写时间" if when is None else str(when.date() if bare and written.isdisjoint(flows) else when) for when, bare, flows in rows]


def other_side(db, number, side):
    """The name or account to search the other party of a payment by, or None where it is not one, or is the case's own."""
    rows = db.execute(_BASE + "select distinct payer_label,payee_label,payer_own,payee_own from base where upper(trim(trade_no))=?", [number]).fetchall()
    if len(rows) != 1:
        return None
    payer, payee, paid, got = rows[0]
    if side is None:
        side = "payee" if paid and not got else "payer" if got and not paid else None
    return {"payer": None if paid else payer, "payee": None if got else payee}.get(side)


def scope(snap, facts):
    """Who the own side is, of books that are now read for an answer."""
    facts.used = True
    who(snap, facts)


def who(snap, facts):
    db = snap.connection
    if not facts.own:
        facts.own = {row[0] for row in db.execute(
            "select distinct unnest([own_name,own_account]) from ledger_rows").fetchall() if row[0]}
        facts.books = db.execute('select min("time")::date,max("time")::date from ledger_rows').fetchone()
        facts.parties = [database._cell(row[0], 20) for row in db.execute(
            _BASE + """, others as (select case when payer_several then nullif(trim(payer_name),'') else payer_label end label from base where payer_key is not null and not payer_own
                union all select case when payee_several then nullif(trim(payee_name),'') else payee_label end from base where payee_key is not null and not payee_own)
            select label from others where label is not null group by 1 order by count(*) desc,1 limit 20""").fetchall()]
        names = [row[0] for row in db.execute("select distinct trim(name) from party_names where contains(name,'周')").fetchall()]
        facts.weekdays = canvas_asked.people(facts, names)
        facts.namesakes = canvas_asked.namesakes(facts, names)
        facts.surnamed = canvas_asked.surnamed(facts.question, names)
        if facts.pieces:
            facts.sources = [row[0] for row in db.execute("""select distinct unnest(
                [file,filename,member_name,regexp_extract(member_name,'[^/]+$'),
                 filename||'/'||member_name,filename||' · '||member_name]) from file_members""").fetchall() if row[0]]
        canvas_kept.books(facts, db.execute("select name,bool_or(own) from party_names where name<>'' group by 1 order by 1 limit 20000").fetchall(),
                          [row[0] for row in db.execute("select distinct summary from ledger_rows where nullif(trim(summary),'') is not null order by 1 limit 5000").fetchall()], db)


def _cells(when, day_alone, payer, payee, currency, amount, summary, state, trade, position, *, printed=None):
    return (printed or _moment(when, day_alone), _text(payer) if payer else "方向未定", _text(payee) if payee else "方向未定", _text(currency),
            "未写" if amount is None else format(amount, ",f"), _text(summary) + (f"（{state}）" if state else ""), _text(trade), position)


def listing(facts):
    """Records found by a free query only, as the program lists them."""
    found = sorted((f for f in facts.flows.values() if f.number not in facts.listed), key=lambda f: (f.day, f.number))
    found, hourless = [one for one in found if not one.hourless], [one for one in found if one.hourless]
    rows, beside = found[:LIST_ROWS], ""
    if hourless:
        sums = {}
        for one in hourless:
            sums.setdefault(one.currency, []).append(one.amount)
        beside = "另有 " + "、".join(f"{len(some)} 笔 {_text(currency)} {_money(None if None in some else sum(some))}" for currency, some in sorted(sums.items())) \
            + " 原件没有写明时刻，不能确定是否符合，没有列入。"
    if not rows:  # Beside a result of the program's own they are named already.
        return "" if facts.blocks or not beside else "**查到的流水**\n\n" + beside
    told, complete = "".join(facts.queries), facts.complete and canvas_free.UNSURE not in "".join(facts.queries)
    if facts.queries:
        told = "以下流水由模型自己写的查询得到" + (f"。{told}程序数过，{facts.beyond}" if complete else
                                          f"，程序没有核对这些条件是不是所问的，不能当作已经查全。{told}{'' if facts.complete else facts.beyond}")
    days = [one.day for one in found if one.day]
    many = f"共 {len(found)} 笔" + (f"，时间 {min(days)} 至 {max(days)}" if days else "") + "。" + beside
    return "\n\n".join(filter(None, ["**查到的流水**", told, many, _table(LINE, [one.cells for one in rows])])) + (
        f"\n\n另有 {len(found) - len(rows)} 笔未列。" if len(found) > len(rows) else "")
