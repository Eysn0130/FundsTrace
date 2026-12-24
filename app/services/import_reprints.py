"""Bind ``app.posting_prints`` to one upload: which rows of a file print a posting that another row states already."""
from __future__ import annotations

from collections import defaultdict

from app import balance_chain, importer, posting_prints, same_ledger_repeat, time_precision, table_import as table
from . import import_posting_overlap as overlap

PLAN_KEY = "_relisted_rows"

def writes_second(row, details):
    """Whether the original row writes the second of its clock."""
    when = same_ledger_repeat.moment(row)
    if when is None or when[1]:
        return False
    clock = when[0][1]
    return bool(clock.second or clock.microsecond or time_precision.writes_seconds(
        {"time_evidence": details.get("source_time_evidence"),
         "time_evidence_limited": details.get("source_time_evidence_limited")}, stamp=clock))


def original_cells(original):
    """Every cell of an original row under its header, its place in the list aside; None where it cannot be read."""
    if (read := overlap._repeat_cells(original)) is None:
        return None
    region, cells = read
    headings = original[2][0]
    return region, tuple(None if index < len(headings) and table._norm(headings[index]) in overlap._ROW_ORDINAL else cell
                         for index, cell in enumerate(cells))


def relisted(plan, incoming, by_position, actual, records, barred):
    """``{position: position}``: rows an original lists again (``posting_prints.relisted``), and the row each repeats.

    ``barred``: rows whose posting an earlier decision or the rows of another member settle.
    """
    alike = {}
    for group in incoming.values():
        found = defaultdict(list)
        for row in group if len(group) > 1 else ():
            pos = row["_source_row"]
            if pos in barred or records[pos].verified or not row.get("self_account"):
                continue
            if cells := original_cells(actual.get((records[pos].member, records[pos].number))):
                facts = importer._posting_key(row, default_currency="CNY"), row["self_account"], row.get("self_name") or ""
                found[records[pos].member, cells, facts].append(pos)
        for positions in found.values():
            if len(positions) > 1:
                alike.update(dict.fromkeys(positions, positions[0]))
    if not alike:
        return {}
    headings = defaultdict(list)
    for column in plan.get("mapping_evidence") or ():
        if column.get("field") == "balance":
            headings[column.get("member_path")].append(column.get("column"))

    def ledger(pos):
        row = by_position[pos]
        return plan["records"][pos - 1]["member_path"], row.get("self_account") or "", row.get("currency") or ""

    wanted = {key for key in map(ledger, alike) if headings[key[0]] and all(map(balance_chain.eligible_heading, headings[key[0]]))}
    sheets = defaultdict(lambda: defaultdict(list))
    for pos in sorted(by_position) if wanted else ():
        if (key := ledger(pos)) not in wanted:
            continue
        row, details = by_position[pos], plan["records"][pos - 1]["details"]
        if (when := same_ledger_repeat.moment(row)) is None:
            continue
        change = same_ledger_repeat.movement(row)
        if change is not None and details.get(balance_chain.BOOK_KIND_FIELD) == balance_chain.LIABILITY_BOOK:
            change = -change    # The balance states what is owed.
        sheets[key[0]][key[1:]].append(posting_prints.Line(
            pos, alike.get(pos, -pos), when[0], pos in alike and writes_second(row, details),
            same_ledger_repeat.decimal(row.get("balance")), change))
    found = {}
    for ledgers in sheets.values():
        found.update(posting_prints.relisted(ledgers.values()))
    return found


def settle(plan, repeats, by_position, records, held, hold_reasons):
    """Write each row of ``repeats`` as the posting of the row it repeats: of rows that are one posting one counts.

    That posting is the registered flow any of them met, else that of the first of them nothing holds. Where every
    one is held they stay so.
    """
    aliases, existing = plan.get("_card_posting_keys", {}), plan.get("_card_existing_postings", {})
    postings = defaultdict(list)
    for pos, kept in sorted(repeats.items()):
        postings[kept].append(pos)
    for kept, again in postings.items():
        rows = [pos for pos in (kept, *again) if pos not in held]
        leader = next((pos for pos in rows if pos in existing), rows[0] if rows else None)
        if leader is None:
            continue
        first = by_position[leader]
        overlap._drop_apart_notes(plan["records"][leader - 1]["details"])
        for pos in (kept, *again):
            if pos == leader:
                continue
            held.discard(pos)
            hold_reasons.pop(pos, None)
            for name in ("_card_conflict_notes", overlap._REFERENCE_HOLDS):
                plan.get(name, {}).pop(pos, None)
            plan.setdefault("_card_posting_keys", aliases)[pos] = aliases.get(leader) or (
                first.get("_source_posting_record_key", first.get("_record_key")), first.get("_occurrence_key"),
                first.get("_occurrence_scope"), leader)
            if leader in existing:
                existing[pos] = existing[leader]
            details = plan["records"][pos - 1]["details"]
            if (apart := plan.get("_source_reference_notes", {}).pop(pos, None)):
                details["reason"] = (details.get("reason") or "").replace(apart, "").strip()
            overlap._drop_apart_notes(details)
            if same_ledger_repeat.DETAIL_FIELD in details:
                continue    # The rows beside it proved as much (I7).
            note = (f"本行与同表第{records[leader].number}行逐格相同，时刻到秒，交易后余额也相同，账户只变动过一次，"
                    "是同一笔在原件内重复列出，不新增资金。")
            details["reason"] = ((details.get("reason") or "") + " " + note).strip()
            plan.setdefault(PLAN_KEY, {})[pos] = note
    if former := plan.get("_former_fold_rows"):
        plan["_former_fold_rows"] = [pos for pos in former if pos not in repeats]


def forget(plan):
    """Undo the notes of an earlier binding of this plan."""
    for pos, note in (plan.pop(PLAN_KEY, None) or {}).items():
        details = plan["records"][int(pos) - 1]["details"]
        details["reason"] = (details.get("reason") or "").replace(note, "").strip()
