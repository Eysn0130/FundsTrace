"""The program's comparisons for and against one possible answer, as fixed lines an answer has to cite.

A review that reads raw figures gets the same ones for a right and a wrong answer, and repeats what the heading
suggests. A line is one comparison the program made over the whole of what a question is about: a column, two
columns, two statements. It says whether it speaks for the answer, against it, or could not be checked, carries a
code, and names the places it rests on. A domain writes its own lines (`column_evidence` for import); what a line is,
how it is shown and what it allows is the same everywhere:

- a line against an answer ends it, cited or not: no model argues a comparison away;
- an answer names the codes it rests on, each has to speak for it, and what the domain needs has to be among them;
- a comparison that could not be made is said, and counts for neither side.

No line holds a name, a number of an account or an amount: columns, rows and counts only.
"""
from typing import Mapping, NamedTuple

from . import registry

VERSION = "lines-v1"
FOR, AGAINST, UNKNOWN = "for", "against", "unknown"
WORDS = {FOR: "支持", AGAINST: "反对", UNKNOWN: "无从核对"}
# The heading or text itself, read by the model: the one thing an answer may rest on that no line says.
HEADING = "HEADING"
# Rows a line names at most; the count stands in `numbers`.
ROWS = 3
CONTRADICTED, UNCITED = "review_evidence_against", "review_citation_invalid"
registry.register_reasons({CONTRADICTED, UNCITED}, kind="improvable")


class Line(NamedTuple):
    code: str
    stands: str  # FOR, AGAINST or UNKNOWN
    said: str  # one Chinese sentence, without the opening word
    columns: tuple = ()  # the columns compared
    rows: tuple = ()  # physical rows that show it, at most `ROWS`
    numbers: Mapping = {}

    @property
    def text(self):
        # Where the rows show something against the answer, they are named: the review can read them.
        at = "（见第" + "、".join(map(str, self.rows)) + "行）" if self.rows and self.stands == AGAINST else ""
        return f"{self.code} {WORDS[self.stands]}：{self.said}{at}"


def card(lines):
    """The lines as a model is shown them, one per row."""
    return "\n".join("- " + line.text for line in lines)


CARD = (f"程序做的核对，每行开头是代码（{HEADING} 指表头本身的意思，由你判断）。反对的行推翻这个答案；"
        "支持的行只说明对得上，不说明表头是什么意思；无从核对的行两边都不算。\n")


def cards(found, labels):
    """The task's text about every answer a question offers ({answer: its lines}): what speaks for and against each."""
    return CARD + "".join(f"当作“{labels[answer]}”：\n{card(lines)}\n" for answer, lines in found.items())


def spec(found, needs, *, abstain=(HEADING,)):
    """What the final answer of such a question may name (`investigate.VerdictSpec`): the codes of its lines and the
    heading. ``needs(lines)``: the codes an answer has to rest on."""
    from .investigate import VerdictSpec

    codes = dict.fromkeys(line.code for lines in found.values() for line in lines)
    return VerdictSpec((*codes, HEADING), (), {answer: needs(lines) for answer, lines in found.items()}, abstain=abstain,
                       citable={answer: (HEADING, *(line.code for line in lines if line.stands == FOR)) for answer, lines in found.items()})


def cited_counts(cited):
    """The codes an answer rests on, as counts of its attempt: who looks later sees which evidence carried it."""
    return {f"review_cited_{code.lower()}": 1 for code in cited}


def adoptable(basis, handed_back=()):
    """Whether an answer of the review may be adopted without the user, as far as its basis goes.

    Never on the heading alone: on 90 practice looks at money headings (2026-12-29) all 14 wrong answers that passed
    rested on it. Nor where a first basis did not carry the answer and was given back: what the review names after
    being told so is no evidence of its own. Such an answer still stands as an offer, which the user confirms."""
    return bool(set(basis) - {HEADING}) and "basis_unsupported" not in handed_back


def refusal(lines, cited, needed):
    """Why an answer cannot stand on this evidence, or None. ``lines``: the program's lines about the answer;
    ``cited``: the codes it rests on; ``needed``: those it has to rest on."""
    if any(line.stands == AGAINST for line in lines):
        return CONTRADICTED
    stands = {line.code: line.stands for line in lines}
    if not cited or not set(needed) <= set(cited) or any(code != HEADING and stands.get(code) != FOR for code in cited):
        return UNCITED
    return None
