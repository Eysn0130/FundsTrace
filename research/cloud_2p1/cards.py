"""Exercise dormant production dossier and adjudication interfaces in isolation."""
from datetime import datetime
from types import SimpleNamespace
import json

from app.services.decisions import (
    card_queue, evidence_dossier, evidence_pair, evidence_trace, investigate, pair_group, trace_route,
)
from . import books
from .pairing import flatten

USES = ("trade_time", "self_account", "counter_account", "direction", "amount", "balance", "currency",
        "trade_no", None, None, None, None, "self_name", "counter_name", "summary")


def row(code, member, number, p, part=None):
    side, way = ("payer", "out") if p.flag == "借" else ("payee", "in")
    stamp = datetime.fromisoformat(p.stamp)
    rec = evidence_pair.Record(code[1:], side, way, p.owner, p.peer, stamp, len(p.stamp) == 10, False,
                               p.amount, p.currency, p.balance or None, p.serial,
                               p.memo, ("source-"+member, number-1), wall=stamp)
    cells = tuple((i, title, value, (role,) if role else ())
                  for i, (title, value, role) in enumerate(zip(books.HEADER, p.cells(), USES, strict=True), 1))
    return evidence_dossier.Row(code, part or evidence_pair._SIDE[side], rec, member, None, 1, number, cells)


def pair(files):
    rows = tuple(row(f"R{i}", *item) for i, item in enumerate(flatten(files), 1))
    group = evidence_pair.Group(tuple(r.record for r in rows))
    codes = {r.code: f"收方账本 #{r.code[1:]}，原第 {r.line} 行"
             for r in rows[1:] if r.record.side != rows[0].record.side}
    choices, _ = card_queue._offer("", codes)
    packet = evidence_dossier.build(evidence_pair.DOSSIER, {"锚点": "R1", "编号": "工具返回中的#n即Rn"},
                                    rows, evidence_pair.competition(group, 0), choices)
    return card(packet, choices, pair_group._QUESTION), evidence_pair.inquiry(packet, "R1", choices, "DEFER")


def card(packet, choices, question):
    if packet.over:
        return None
    # This controlled template requires unregistered reference columns too.
    if any("未列出的列号" in table for table in json.loads(packet.text)["表"].values()):
        return None
    if len(packet.text)+len(question)+len(card_queue._json(choices)) > card_queue.MAX_CARD_CHARS:
        return None
    return SimpleNamespace(text=packet.text, question=question, options=choices)


def structure(inquiry, reply, reads):
    """Necessary, never sufficient. A syntactically valid answer can omit a rival."""
    spec = inquiry.spec
    answer = reply.get("answer")
    if type(answer) is not str or answer not in spec.against:
        return "foreign_option"
    vote = investigate.read_verdict(reply, spec)
    if vote is None:
        return "bad_shape"
    if answer == "DEFER":
        return "abstained"
    if {key for key, _, _ in vote.excluded} != set(spec.against[answer]):
        return "missing_rival"
    if not inquiry.cites_original(vote, reads):
        return "missing_read"
    return "requires_program_proof"
