"""Which original column carries a field the rules left open (import, 2+1 first answers).

Both first judges read the whole heading row of one table region with a few
original values under each heading and answer one single-choice question.
The wording, layout and cuts below are the measured input: the confidence
gate was set on this exact material, so a change here is a new input and
needs a new measurement before any result is written back.

Known gaps between this material and the evidence rules in AGENTS.md, kept
because the measurement was made without them: values carry no row number
(and wholly blank rows are skipped upstream, so their order is not a physical
position); a missing cell and an empty string look alike; leading and
trailing blanks are cut; columns the rules already decided are not marked;
nothing past three rows is read. Before a product entry writes anything back
from this module, either the material is brought in line and measured again
or the planner rules on the difference and records it.

This module asks and gates only. A gated column is a candidate: the import
writes it back after its own proof on the whole original column, or shows it
for the user to confirm. The field in an answer is the question's name:
`self_account` and `counter_account` ask for "account or card", and the
write-back step decides which of the two the column is.
"""
from hashlib import sha256
import json
from typing import NamedTuple

from . import gates
from .queue import OVER_BUDGET, Decision


# Fills both the packet and the question version of an evidence binding.
MATERIAL_VERSION = "import-columns-v1"
# Set on one half of the bank bill templates and scored once on the other half
# (this material, both first answers agreeing): for the five fields asked here
# 43 of 200 questions passed, none against the reference mapping (31 on cells
# the rules had left open, 12 on cells the rules had mapped), a 95% upper
# bound near 6.7%. The halves were split by template, not by bank family; do
# not lower it before a family holdout.
THRESHOLD = 0.75
ABSTAIN = "NONE"
MAX_COLUMNS = 128
# Text, question and options together. The largest material both first judges
# answered in the measurement was 6,742 characters (5,675 and 4,250 input
# tokens of an 8,192 context); nothing larger has been shown to fit.
MAX_MATERIAL_CHARS = 6700
REASONS = frozenset({"too_many_columns", "no_open_columns", "heading_not_single_line", "column_already_decided"})
_HEADING_CHARS = _VALUE_CHARS = 40
_SAMPLE_ROWS = 3
_TARGETS = {
    "direction": "每笔流水的收支或借贷方向标志",
    "self_account": "流水所属的本方账号或卡号",
    "counter_account": "每笔流水的对方账号或卡号",
    "self_name": "流水所属的本方户名",
    "counter_name": "每笔流水的对方户名",
}
FIELDS = tuple(_TARGETS)


class Column(NamedTuple):
    """One physical column of the region.

    `column` is its 1-based position. `heading` is the text of the original
    heading cell, not a display name made unique or filled in for a blank
    heading. `values` are the original cell texts of the same rows for every
    column: the first three physical rows under the heading row that are not
    wholly blank, in order, with None where a short row has no cell. Texts are
    str. `decided` is the field the rules already gave the column, if any.
    """
    column: int
    heading: str
    values: tuple
    decided: str | None


class Material(NamedTuple):
    field: str
    text: str
    question: str
    options: dict
    counts: dict
    sha256: str
    open_columns: frozenset


def material(field, columns):
    """The first-answer material for one field, or the reason it is not asked."""
    if field not in _TARGETS:
        raise ValueError("no column question for this field")
    shown = [column for column in columns if column.heading.strip()]
    if len(shown) > MAX_COLUMNS:
        return "too_many_columns"
    # One line per column is the layout that was measured; a heading that
    # breaks the line could also pass for another column's line.
    if any("\n" in column.heading.strip() or "\r" in column.heading.strip() or "\t" in column.heading.strip()
           for column in shown):
        return "heading_not_single_line"
    open_columns = frozenset(column.column for column in shown if column.decided is None)
    if not open_columns:
        return "no_open_columns"
    lines = ["只依据当前原表的表头和样值判断各列用途。依据不足时选NONE。"]
    options, cut_values, cut_headings, rows = {}, 0, 0, 0
    for column in shown:
        heading = column.heading.strip()
        cut_headings += len(heading) > _HEADING_CHARS
        values = [(value or "").strip() for value in column.values[:_SAMPLE_ROWS]]
        cut_values += sum(len(value) > _VALUE_CHARS for value in values)
        rows = max(rows, len(values))
        code = f"C{column.column}"
        lines.append(f"[{code}] 列{column.column} 表头 {heading[:_HEADING_CHARS]} 样值 "
                     + json.dumps([value[:_VALUE_CHARS] for value in values], ensure_ascii=False))
        options[code] = f"[{code}] {heading[:_HEADING_CHARS]}"
    options[ABSTAIN] = "没有足够依据确定是哪一列"
    text = "\n".join(lines)
    question = f"哪一列是{_TARGETS[field]}？"
    if len(text) + len(question) + sum(len(code) + len(label) for code, label in options.items()) > MAX_MATERIAL_CHARS:
        return OVER_BUDGET
    # Which columns are still open is not shown to the models but decides
    # whether their answer can stand, so it belongs to what was asked.
    digest = sha256(json.dumps([MATERIAL_VERSION, text, question, options, sorted(open_columns)], ensure_ascii=False,
                               separators=(",", ":")).encode()).hexdigest()
    counts = {"columns_total": len(columns), "columns_sent": len(shown), "sample_rows": rows,
              "values_truncated": cut_values, "headings_truncated": cut_headings}
    return Material(field, text, question, options, counts, digest, open_columns)


def answer(provider, asked):
    """Both first answers through the shared gate. The payload names the column when the gate passed."""
    first = {tag: provider.single_choice(tag, asked.text, asked.question, asked.options) for tag in gates.FIRST}
    gate = gates.first_agreement(first, threshold=THRESHOLD, abstain=(ABSTAIN,))
    payload = {"field": asked.field, "column": int(gate.choice[1:])} if gate.passed else None
    return Decision(gate, first, asked.counts, asked.sha256, payload)


def refusal(asked, decision):
    """Why a gated answer cannot stand before any proof is read, or None.

    The whole row is shown so the models can tell roles apart; a column the
    rules already use for another field is still never this field's answer.
    The adoption step refuses it, so the receipt keeps the gate and counts of
    two confident first answers that agreed on a wrong column.
    """
    if decision.payload is not None and decision.payload["column"] not in asked.open_columns:
        return "column_already_decided"
    return None
