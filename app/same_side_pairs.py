"""Same-side pending relations: rows of one ledger side no rule proves one payment or two.

The import folds two rows only on what proves them one posting: the same
physical row, or equal canonical spellings of every issued number both state
(``import_posting_overlap.number_relation`` "same"). Some rows keep flows of
their own without proof that they are two payments:

* rows of one list told apart by their row ordinal alone, under one issued
  number or none (review item 8, ruling 2026-12-02 counts each);
* rows of another file under a number such a list repeats (ruling
  2026-12-03, R1: no cross-file one-to-one reuse);
* numbers that may be one: ``PAY123`` beside ``PAY-1-23`` or ``PAY-12-3``,
  ``PAY-01-23`` beside ``PAY-1-23`` (``number_relation`` "possible").

This module reads every active source row of the case, never the order the
rows came in, and links two flows of equal facts (``importer._posting_key``,
own account and name) when some row of each is so related and no issued
number both rows state tells them apart. Linked flows form a pending group.
Each flow counts as its rows state; a canvas edge holding an open pair of a
group carries the small yellow dot, as for two-ledger groups.

A user verdict is a fact about two flows, stored by the original rows each
held (source digest and size, member path and digest, physical row): it
applies again when the same bytes are uploaded after a withdrawal and after a
package round trip. "same" counts the two as one payment (``same_side_folds``,
read by ``funds_projection``); "separate" closes the pair; "open" withdraws
the earlier answer. The latest fact about a pair wins; every fact is kept.
"""
from collections import defaultdict
import hashlib
import json

from . import db, importer
from .services import import_posting_overlap
from .services.import_posting_overlap import vector_relation

POLICY = "same-side-pending-v1"
# Number cells read from the originals of rows imported before the cells
# were stored (``ensure``); bumped when the reading of the cells changes.
NUMBERS_VERSION = "1"
GROUP_LIMIT = 64
OPEN_PAIR_LIMIT = 4096
VERDICTS = ("same", "separate", "open")
RELATIONS = {"possible": "编号写法可能相同", "same_number": "同一编号只差逐行编号或分列于两份清单",
             "ordinal": "只差逐行编号"}

_FACT_FIELDS = ("trade_no", "trade_time", "payer_name", "payer_account", "payer_bank", "payee_name", "payee_account",
                "payee_bank", "amount", "balance", "currency", "summary", "channel", "trade_time_utc",
                "trade_time_original", "trade_time_offset", "self_account", "self_name")


def _candidates(case_id):
    """Effective flows sharing time, amount, currency, both ends and own ledger with another one."""
    fields = ",".join("f." + name for name in _FACT_FIELDS)
    rows = db.q_raw(f"""with dup as materialized (
            select id from flows where case_id=?
            qualify count(*) over (partition by trade_time_utc is not null,coalesce(trade_time_utc,trade_time),
                amount,currency,coalesce(payer_account,''),coalesce(payee_account,''),
                coalesce(self_account,''),coalesce(self_name,''))>1)
        select f.id,{fields} from flows f join dup d on d.id=f.id
        where f.case_id=? and f.id in (select id from source_effective_flows where case_id=? and id in (select id from dup))
        order by f.id""", [case_id, case_id, case_id])
    groups = defaultdict(list)
    for row in rows:
        groups[(importer._posting_key(row, default_currency="CNY"), row["self_account"] or "", row["self_name"] or "")].append(row["id"])
    return [ids for ids in groups.values() if len(ids) > 1]


def _rows(case_id, flow_ids):
    """``{flow id: [row]}``: each active table source row with its identity and number cells."""
    found = defaultdict(list)
    for row in db.q_raw("""
            select fs.flow_id,fs.source_id,r.member_path,r.source_row,m.sha256 member_sha256,s.sha256 source_sha256,
                   s.size_bytes source_size,s.filename,s.sheet
            from flow_sources fs
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])) and r.disposition in ('imported','duplicate')
            order by fs.flow_id,fs.source_id,r.member_path,r.source_row""", [case_id, sorted(flow_ids)]):
        row["identity"] = (row["source_sha256"], int(row["source_size"]), row["member_path"], row["member_sha256"],
                           int(row["source_row"]))
        found[row["flow_id"]].append(row)
    if not found:
        return found
    shas = sorted({row["member_sha256"] for rows in found.values() for row in rows})
    by_source, by_bytes = defaultdict(dict), defaultdict(dict)
    for cell in db.q_raw("""
            select c.source_id,c.member_path,c.source_row,c.header_row,c.column_index,c.heading,c.literal,m.sha256
            from source_number_cells c
            join import_members m on m.case_id=c.case_id and m.source_id=c.source_id and m.member_path=c.member_path
            where c.case_id=? and m.sha256 in (select unnest(?::varchar[]))""", [case_id, shas]):
        for target, key in ((by_source, (cell["source_id"], cell["member_path"], cell["source_row"])),
                            (by_bytes, (cell["sha256"], cell["source_row"]))):
            entry = target.setdefault(key, {"header": cell["header_row"], "cells": {}})
            # The kind is read from the heading, never from what was stored.
            entry["cells"][cell["heading"]] = (
                "issued" if import_posting_overlap._issued(cell["heading"]) else "ordinal", cell["literal"], cell["column_index"])
    complete = {(row["source_id"], row["member_path"]) for row in db.q_raw(
        "select source_id,member_path from source_number_members where case_id=?", [case_id])}
    complete_bytes = {row["sha256"] for row in db.q_raw("""select m.sha256 from source_number_members n
        join import_members m on m.case_id=n.case_id and m.source_id=n.source_id and m.member_path=n.member_path
        where n.case_id=?""", [case_id])}
    bases, bases_by_bytes = {}, {}
    for row in db.q_raw("""select b.source_id,b.member_path,b.source_row,b.basis,m.sha256 from source_row_bases b
            join import_members m on m.case_id=b.case_id and m.source_id=b.source_id and m.member_path=b.member_path
            where b.case_id=? and m.sha256 in (select unnest(?::varchar[]))""", [case_id, shas]):
        bases[row["source_id"], row["member_path"], row["source_row"]] = row["basis"]
        bases_by_bytes[row["sha256"], row["source_row"]] = row["basis"]
    for rows in found.values():
        for row in rows:
            entry = (by_source.get((row["source_id"], row["member_path"], row["source_row"]))
                     or by_bytes.get((row["member_sha256"], row["source_row"])))
            known = entry is not None or (row["source_id"], row["member_path"]) in complete or row["member_sha256"] in complete_bytes
            row["cells"] = (entry or {"cells": {}})["cells"] if known else None
            row["region"] = (row["member_sha256"], entry["header"]) if entry else None
            row["issued"] = None if row["cells"] is None else {
                name: import_posting_overlap._number_reading(literal)
                for name, (kind, literal, _) in row["cells"].items() if kind == "issued"}
            row["basis"] = (bases.get((row["source_id"], row["member_path"], row["source_row"]))
                            or bases_by_bytes.get((row["member_sha256"], row["source_row"])))
    return found


def _row_relation(left, right):
    """``"distinct"``, a pending relation, or ``None`` when nothing links the two rows.

    Only rows an import kept apart without proof link (M4): one of the two
    carries a basis (``ordinal``, ``r1``, ``possible``). Numbers that differ
    part by part are ``"distinct"`` whatever the basis.
    """
    if left["issued"] is None or right["issued"] is None:
        return None
    relation = vector_relation(left["issued"], right["issued"])
    if relation == "distinct":
        return "distinct"
    if not (left["basis"] or right["basis"]):
        return None
    if relation == "possible":
        return "possible"
    return "ordinal" if left["region"] is not None and left["region"] == right["region"] else "same_number"


_RANK = {"possible": 3, "same_number": 2, "ordinal": 1}


def _flow_relation(left_rows, right_rows):
    """The pending relation of two flows, ``"distinct"`` or ``None``."""
    found = None
    for left in left_rows:
        for right in right_rows:
            relation = _row_relation(left, right)
            if relation == "distinct":
                return "distinct"
            if relation is not None and (found is None or _RANK[relation] > _RANK[found]):
                found = relation
    return found


def _bucket(row):
    """Rows of one bucket relate alike to every other row (region, number readings, basis or none)."""
    if row["issued"] is None:
        return ("unread", row["identity"])
    return ("cells", row["region"], tuple(sorted(row["issued"].items())), bool(row["basis"]))


class _Classes:
    def __init__(self):
        self.parent = {}

    def find(self, item):
        self.parent.setdefault(item, item)
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left, right):
        left, right = self.find(left), self.find(right)
        if left != right:
            self.parent[max(left, right)] = min(left, right)

    def members(self, item):
        root = self.find(item)
        return [other for other in self.parent if self.find(other) == root]


def _groups(case_id):
    """``(groups, rows)``: linked flows of equal facts with their pair relations."""
    candidates = _candidates(case_id)
    rows = _rows(case_id, [flow_id for ids in candidates for flow_id in ids]) if candidates else {}
    groups = []
    for ids in candidates:
        # Flows whose rows read alike relate alike: compare one flow per
        # bucket signature, so a long list of one number stays cheap.
        signature = {flow_id: tuple(sorted({_bucket(row) for row in rows.get(flow_id, ())}, key=repr)) for flow_id in ids}
        by_signature = defaultdict(list)
        for flow_id in ids:
            if rows.get(flow_id):
                by_signature[signature[flow_id]].append(flow_id)
        keys = list(by_signature)
        relation = {}
        for index, key in enumerate(keys):
            first = by_signature[key][0]
            for other in keys[index:]:
                relation[key, other] = relation[other, key] = _flow_relation(rows[first], rows[by_signature[other][0]])
        linked = _Classes()
        for index, key in enumerate(keys):
            for other in keys[index:]:
                if relation[key, other] not in (None, "distinct"):
                    members = by_signature[key] + (by_signature[other] if other != key else [])
                    for flow_id in members[1:]:
                        linked.union(members[0], flow_id)
        components = defaultdict(list)
        for flow_id in linked.parent:
            components[linked.find(flow_id)].append(flow_id)
        for members in components.values():
            if len(members) < 2:
                continue
            members.sort()
            groups.append({"members": members, "signature": {flow_id: signature[flow_id] for flow_id in members},
                           "relation": {key: value for key, value in relation.items()
                                        if key[0] in {signature[flow_id] for flow_id in members}},
                           "key": hashlib.sha256(json.dumps(sorted(row["identity"] for flow_id in members
                                                                   for row in rows[flow_id])).encode()).hexdigest()[:32]})
    return groups, rows


def _pair_relation(group, left, right):
    return group["relation"].get((group["signature"][left], group["signature"][right]))


def _decisions(case_id):
    """Every decision, in order, with the original rows of each side."""
    decisions = {row["decision_id"]: {**row, "left": set(), "right": set()} for row in db.q_raw(
        "select decision_id,seq,verdict,actor,created_at_utc,supersedes from same_side_decisions where case_id=? order by seq",
        [case_id])}
    for row in db.q_raw("""select decision_id,side,source_sha256,source_size,member_path,member_sha256,source_row
            from same_side_decision_members where case_id=?""", [case_id]):
        if row["decision_id"] in decisions:
            decisions[row["decision_id"]][row["side"]].add(
                (row["source_sha256"], int(row["source_size"]), row["member_path"], row["member_sha256"], int(row["source_row"])))
    return sorted(decisions.values(), key=lambda item: item["seq"])


# Why a standing decision does not apply now (shown in the modal).
DORMANT = {
    "absent": "原行目前不在本案有效记录中，补回后自动生效",
    "ambiguous": "一侧的原行现分属多条记录，须重新认定",
    "same_flow": "两侧原行现已是同一条记录",
    "other_group": "两条记录现已不在同一待核组",
    "event": "参考号已确认为事件，按事件计",
    "conflict": "与编号逐段不同的记录或“不是同一笔”的认定相冲突，须先撤回那项认定",
}


def _standing(case_id, rows):
    """``(standing, notes)`` from the decisions no later one replaced (``supersedes``).

    ``standing``: ``{frozenset((flow, flow)): (verdict, decision id, seq)}``,
    the latest such fact about each pair of current flows, "open" left out.
    A side names a flow when its original rows lie on exactly one flow of
    the pending candidates now (M6); otherwise the fact is dormant and
    ``notes`` says why: ``{decision id: (reason, verdict, flows it touches)}``.
    """
    owner = defaultdict(set)
    for flow_id, found in rows.items():
        for row in found:
            owner[row["identity"]].add(flow_id)
    decisions = _decisions(case_id)
    replaced = {decision["supersedes"] for decision in decisions if decision["supersedes"]}
    standing, notes = {}, {}
    for decision in decisions:
        if decision["decision_id"] in replaced:
            continue
        sides = [set().union(*(owner.get(identity, set()) for identity in decision[side])) for side in ("left", "right")]
        touched = sorted(sides[0] | sides[1])
        if not sides[0] or not sides[1]:
            reason = "absent"
        elif len(sides[0]) > 1 or len(sides[1]) > 1:
            reason = "ambiguous"
        elif sides[0] == sides[1]:
            reason = "same_flow"
        else:
            standing[frozenset((*sides[0], *sides[1]))] = (decision["verdict"], decision["decision_id"], decision["seq"])
            continue
        if touched and decision["verdict"] != "open":
            notes[decision["decision_id"]] = (reason, decision["verdict"], touched)
    return {pair: fact for pair, fact in standing.items() if fact[0] != "open"}, notes


def _confirmed(case_id, flow_ids):
    return {row["flow_id"] for row in db.q_raw(
        "select flow_id from event_members where case_id=? and status='confirmed' and flow_id in (select unnest(?::bigint[]))",
        [case_id, sorted(flow_ids)])} if flow_ids else set()


def _conflicts(group, rows, classes, left, right, apart):
    """Why joining the classes of two flows would be wrong, or ``None``."""
    for x in classes.members(left):
        for y in classes.members(right):
            if frozenset((x, y)) in apart:
                return "separate"
            if _flow_relation(rows[x], rows[y]) == "distinct":
                return "distinct"
    return None


def _resolve(case_id, groups, rows):
    """Apply the standing facts: ``(classes, apart, standing, notes)``.

    ``classes`` joins the flows judged one payment, in decision order: a
    later "same" that conflicts with the classes formed so far, or touches a
    confirmed event member (the event counts first), stays unapplied and is
    noted.
    """
    standing, notes = _standing(case_id, rows)
    apart = {pair for pair, (verdict, _, _) in standing.items() if verdict == "separate"}
    in_group = {flow_id: group for group in groups for flow_id in group["members"]}
    confirmed = _confirmed(case_id, in_group)
    classes = _Classes()
    for pair, (verdict, decision_id, _) in sorted(standing.items(), key=lambda item: item[1][2]):
        left, right = sorted(pair)
        if verdict != "same":
            continue
        reason = ("other_group" if in_group.get(left) is None or in_group.get(left) is not in_group.get(right) else
                  "event" if left in confirmed or right in confirmed else
                  "conflict" if _conflicts(in_group[left], rows, classes, left, right, apart) else None)
        if reason:
            notes[decision_id] = (reason, verdict, [left, right])
        else:
            classes.union(left, right)
    return classes, apart, standing, notes


def _judged(group, rows, classes, left, right, apart):
    """``same``, ``separate``, ``excluded`` or ``None`` (open) for one pair.

    ``excluded``: the user judged one of them the same payment as a record
    whose number differs from the other's part by part, so the pair can no
    longer be one payment and asks nothing.
    """
    if classes.find(left) == classes.find(right):
        return "same"
    return {"separate": "separate", "distinct": "excluded"}.get(_conflicts(group, rows, classes, left, right, apart))


def rebuild(case_id):
    """Recompute groups, pair states and folds from the active rows; True when counts or groups changed."""
    groups, rows = _groups(case_id)
    classes, apart, _, _ = _resolve(case_id, groups, rows)
    folds, members, pairs, stored = [], [], [], []
    for group in groups:
        oversize = len(group["members"]) > GROUP_LIMIT
        stored.append((group["key"], oversize))
        members += [(group["key"], flow_id) for flow_id in group["members"]]
        roots = defaultdict(list)
        for flow_id in group["members"]:
            roots[classes.find(flow_id)].append(flow_id)
        for root, found in roots.items():
            if len(found) > 1:
                folds += [(flow_id, min(found)) for flow_id in found]
        if oversize:
            continue
        for index, left in enumerate(group["members"]):
            for right in group["members"][index + 1:]:
                relation = _pair_relation(group, left, right)
                if relation in (None, "distinct"):
                    continue
                pairs.append((group["key"], left, right, relation, _judged(group, rows, classes, left, right, apart)))
    before = (
        {(row["group_key"], row["flow_id"]) for row in db.q_raw(
            "select group_key,flow_id from same_side_group_members where case_id=?", [case_id])},
        {(row["group_key"], row["left_id"], row["right_id"], row["relation"], row["judged"]) for row in db.q_raw(
            "select group_key,left_id,right_id,relation,judged from same_side_group_pairs where case_id=?", [case_id])},
        {(row["flow_id"], row["kept_id"]) for row in db.q_raw(
            "select flow_id,kept_id from same_side_folds where case_id=?", [case_id])})
    for table in ("same_side_groups", "same_side_group_members", "same_side_group_pairs", "same_side_folds"):
        db.x(f"delete from {table} where case_id=?", [case_id])
    if stored:
        db.x("""insert into same_side_groups(case_id,group_key,oversize,policy)
                select ?,unnest(?::varchar[]),unnest(?::boolean[]),?""", [case_id, *map(list, zip(*stored)), POLICY])
        db.x("""insert into same_side_group_members(case_id,group_key,flow_id)
                select ?,unnest(?::varchar[]),unnest(?::bigint[])""", [case_id, *map(list, zip(*members))])
    if pairs:
        db.x("""insert into same_side_group_pairs(case_id,group_key,left_id,right_id,relation,judged)
                select ?,unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::varchar[])""",
             [case_id, *map(list, zip(*pairs))])
    if folds:
        db.x("insert into same_side_folds(case_id,flow_id,kept_id) select ?,unnest(?::bigint[]),unnest(?::bigint[])",
             [case_id, *map(list, zip(*folds))])
    # A case first rebuilt here stores the cells of every row it compares at
    # import, so it never needs the startup read of older rows.
    db.x("""insert into same_side_state(case_id,policy,numbers_version) values (?,?,?)
            on conflict(case_id) do update set policy=excluded.policy""", [case_id, POLICY, NUMBERS_VERSION])
    after = ({(key, flow_id) for key, flow_id in members}, set(pairs), set(folds))
    return before != after


def backfill(case_id):
    """Read, once, the number cells of rows imported before they were stored, and their bases.

    Only members holding a row of a flow that shares its facts with another
    flow are read, whole, from retained originals; such a member is then
    complete. A row whose original cannot be read keeps no cells and links
    nothing (a package-restored source, a cleaned upload).

    Flows of ordinary single tables split by the former number rules were
    split without proof wherever their rows do not tell them apart number
    by number: such rows get the basis the import would record now
    (``ordinal`` within one table region, ``possible`` for numbers that may
    be one, ``r1`` across files), so their groups are pending as new ones are.
    """
    from itertools import combinations
    from .services import imports
    candidates = _candidates(case_id)
    if candidates:
        rows = _rows(case_id, [flow_id for ids in candidates for flow_id in ids])
        wanted = defaultdict(dict)
        for found in rows.values():
            for row in found:
                if row["cells"] is None:
                    wanted[row["source_id"]][row["member_path"]] = row["member_sha256"]
        for source_id, members in sorted(wanted.items()):
            saved = db.q_raw("""select s.*,p.parser_version from import_sessions s
                join import_sources p on p.case_id=s.case_id and p.source_id=s.import_id
                where s.case_id=? and s.import_id=? and s.stage='done' and s.source_state='retained'""", [case_id, source_id])
            if not saved:
                continue
            positions = defaultdict(set)
            for record in db.q_raw("""select member_path,source_row from import_records
                    where case_id=? and source_id=? and member_path in (select unnest(?::varchar[]))""",
                                   [case_id, source_id, sorted(members)]):
                positions[record["member_path"]].add(int(record["source_row"]))
            receipt = json.loads(saved[0]["result_json"] or "{}")
            documents = {d["member_path"]: d for d in (receipt.get("table_summary") or {}).get("documents", ())}
            found = import_posting_overlap._original_rows(saved[0], members, documents, positions,
                                                          saved[0]["parser_version"], imports._source)
            cells, counted = {}, defaultdict(int)
            for (path, number), original in found.items():
                if (read := import_posting_overlap._unmapped_cells(original, frozenset())) is None:
                    continue
                counted[path] += 1
                if numbers := import_posting_overlap.number_cells(read):
                    cells[import_posting_overlap.number_key(source_id, path, number)] = [
                        original[0], len(original[2][0]), [list(cell) for cell in numbers]]
            import_posting_overlap.record_number_cells(case_id, source_id, {
                import_posting_overlap.NUMBER_CELLS: cells,
                import_posting_overlap.NUMBER_MEMBERS: sorted(path for path, numbers in positions.items()
                                                              if counted[path] == len(numbers))})
        rows = _rows(case_id, [flow_id for ids in candidates for flow_id in ids])
        folding = {row["source_id"] for row in db.q_raw(
            "select source_id,parser_version from import_sources where case_id=?", [case_id])
            if import_posting_overlap.folding_profile(row["parser_version"])}
        bases = {}
        for ids in candidates:
            entries = [(flow_id, row) for flow_id in ids for row in rows.get(flow_id, ())
                       if row["issued"] is not None and row["source_id"] in folding and not row["basis"]][:512]
            for (left_flow, left), (right_flow, right) in combinations(entries, 2):
                if left_flow == right_flow or (relation := vector_relation(left["issued"], right["issued"])) == "distinct":
                    continue
                basis = ("possible" if relation == "possible" else
                         "ordinal" if left["region"] is not None and left["region"] == right["region"] else "r1")
                for row in (left, right):
                    bases.setdefault((row["source_id"], row["member_path"], int(row["source_row"])), basis)
        if bases:
            db.x("""insert or ignore into source_row_bases(case_id,source_id,member_path,source_row,basis)
                    select ?,unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::varchar[])""",
                 [case_id, *map(list, zip(*((*key, basis) for key, basis in sorted(bases.items()))))])
    db.x("""insert into same_side_state(case_id,policy,numbers_version) values (?,'',?)
            on conflict(case_id) do update set numbers_version=excluded.numbers_version""", [case_id, NUMBERS_VERSION])


def ensure():
    """Startup: read missing number cells once and compute groups for cases written before this policy."""
    from . import analysis_snapshot, mirror_pairs
    stale = db.q_raw("""select c.id case_id,coalesce(s.numbers_version,'')<>? backfill from cases c
        left join same_side_state s on s.case_id=c.id
        where (coalesce(s.policy,'')<>? or coalesce(s.numbers_version,'')<>?)
          and exists(select 1 from flows f where f.case_id=c.id)""", [NUMBERS_VERSION, POLICY, NUMBERS_VERSION])
    if stale:
        # One case per transaction: a startup stopped midway keeps the cases done.
        for row in stale:
            with db.transaction():
                if row["backfill"]:
                    backfill(row["case_id"])
                if rebuild(row["case_id"]):
                    mirror_pairs.rebuild(row["case_id"])
                    analysis_snapshot.invalidate(row["case_id"], refresh_source_index=False)
        db.con().execute("checkpoint")


def pending_on_canvas(case_id, canvas_id, *, flow_ids=None):
    """Groups with an open pair between members shown on this canvas (or among ``flow_ids``).

    ``open_pairs`` lists those pairs; None for an oversized group, whose
    shown members the canvas marks when two of them are not one payment yet.
    """
    shown_ids = None if flow_ids is None else sorted({int(value) for value in flow_ids})
    rows = db.q_raw("""select g.group_key,g.oversize,m.flow_id,
            t.flow_id is not null and (?::bigint[] is null or list_contains(?::bigint[],m.flow_id)) shown
        from same_side_groups g join same_side_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
        left join tracked_flows t on t.case_id=m.case_id and t.canvas_id=? and t.flow_id=m.flow_id
        where g.case_id=? and g.group_key in (select m2.group_key from same_side_group_members m2 join tracked_flows t2
            on t2.case_id=m2.case_id and t2.flow_id=m2.flow_id and t2.canvas_id=? where m2.case_id=?)
        order by g.group_key,m.flow_id""", [shown_ids, shown_ids, canvas_id, case_id, canvas_id, case_id])
    return _pending(case_id, rows)


def _pending(case_id, rows):
    groups = {}
    for row in rows:
        item = groups.setdefault(row["group_key"], {"oversize": row["oversize"], "members": [], "shown": set()})
        item["members"].append(row["flow_id"])
        if row["shown"]:
            item["shown"].add(row["flow_id"])
    groups = {key: item for key, item in groups.items() if len(item["shown"]) > 1}
    if not groups:
        return []
    pairs = defaultdict(list)
    for row in db.q_raw("""select group_key,left_id,right_id from same_side_group_pairs
            where case_id=? and judged is null and group_key in (select unnest(?::varchar[])) order by left_id,right_id""",
                        [case_id, sorted(groups)]):
        pairs[row["group_key"]].append((row["left_id"], row["right_id"]))
    folds = {row["flow_id"]: row["kept_id"] for row in db.q_raw(
        "select flow_id,kept_id from same_side_folds where case_id=?", [case_id])}
    result = []
    for key, item in sorted(groups.items()):
        # A pair is shown when each of its two payments (a record, or the
        # records judged one) has a record on the canvas (L6).
        shown = {}
        for flow_id in sorted(item["shown"]):
            shown.setdefault(folds.get(flow_id, flow_id), flow_id)
        if item["oversize"]:
            found = None if len(shown) > 1 else []
        else:
            found = sorted({tuple(sorted((shown[folds.get(left, left)], shown[folds.get(right, right)])))
                            for left, right in pairs[key]
                            if folds.get(left, left) in shown and folds.get(right, right) in shown})
            found = None if len(found) > OPEN_PAIR_LIMIT else [[str(left), str(right)] for left, right in found]
        if found is None or found:
            result.append({"group_key": key, "oversize": bool(item["oversize"]),
                           "member_ids": [str(flow_id) for flow_id in sorted(item["members"])], "open_pairs": found})
    return result


def undecided_count(case_id, canvas_id=None, flow_ids=None):
    """Groups with an open pair among the records a canvas or an export shows (case-wide without either)."""
    if canvas_id is not None:
        return len(pending_on_canvas(case_id, canvas_id, flow_ids=flow_ids))
    shown = None if flow_ids is None else sorted({int(value) for value in flow_ids})
    rows = db.q_raw("""select g.group_key,g.oversize,m.flow_id,
            (?::bigint[] is null or list_contains(?::bigint[],m.flow_id)) shown
        from same_side_groups g join same_side_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
        where g.case_id=? order by g.group_key,m.flow_id""", [shown, shown, case_id])
    return len(_pending(case_id, rows))


def note(count):
    """The export sentence for same-side groups still open, or ""."""
    return (f"另有同侧可能重复的记录 {count} 组（同一编号重列或编号写法可能相同），暂按原始记录分别计，待认定"
            if count else "")


def _records(case_id, flow_ids):
    """One record per flow for the pair list: its facts, first original row and number cells."""
    if not flow_ids:
        return {}
    flows = {row["id"]: row for row in db.q_raw(
        """select id,trade_time,amount,currency,summary,trade_no,balance from flows
           where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, sorted(flow_ids)])}
    rows = _rows(case_id, flow_ids)
    records = {}
    for flow_id, flow in flows.items():
        first = (rows.get(flow_id) or [None])[0]
        cells = sorted((first["cells"] or {}).items(), key=lambda item: item[1][2]) if first else []
        records[flow_id] = {
            "id": str(flow_id), "trade_time": flow["trade_time"].isoformat(sep=" ") if flow["trade_time"] else None,
            "amount": format(flow["amount"], ".2f"), "currency": flow["currency"] or "", "summary": flow["summary"] or "",
            "trade_no": flow["trade_no"] or None,
            "balance": format(flow["balance"], ".2f") if flow["balance"] is not None else None,
            "source_file": first["filename"] if first else None, "source_sheet": (first["sheet"] or None) if first else None,
            "source_row": int(first["source_row"]) if first else None,
            "number_cells": [{"heading": name, "column": column, "value": literal, "kind": kind}
                             for name, (kind, literal, column) in cells]}
    return records


def pair_page(case_id, group_key, offset=0, limit=20, anchor=None):
    """One page of a group's pairs: both records, their relation and any standing answer."""
    stored = db.q_raw("select oversize from same_side_groups where case_id=? and group_key=?", [case_id, group_key])
    if not stored:
        return None
    anchor = None if anchor is None else int(anchor)
    if stored[0]["oversize"]:
        # Too many pairs to store: count them all, describe only this page,
        # those holding the anchor first.
        groups, rows = _groups(case_id)
        group = next((item for item in groups if item["key"] == group_key), None)
        members = group["members"] if group is not None else []
        order = sorted(members, key=lambda flow_id: flow_id != anchor)
        candidates = [(left, right) for index, left in enumerate(order) for right in order[index + 1:]
                      if _pair_relation(group, left, right) not in (None, "distinct")]
        window = candidates[offset:offset + limit]
        classes, apart, _, _ = _resolve(case_id, groups, rows) if window else (None, None, None, None)
        candidates = [{"left_id": min(pair), "right_id": max(pair), "relation": _pair_relation(group, *pair),
                       "judged": _judged(group, rows, classes, *pair, apart) if pair in window else None}
                      for pair in candidates]
    else:
        candidates = db.q_raw("""select left_id,right_id,relation,judged from same_side_group_pairs
            where case_id=? and group_key=? order by left_id,right_id""", [case_id, group_key])
        if anchor is not None:
            candidates.sort(key=lambda item: anchor not in (item["left_id"], item["right_id"]))
    page = candidates[offset:offset + limit]
    records = _records(case_id, sorted({flow_id for item in page for flow_id in (item["left_id"], item["right_id"])}))
    return {"group_key": group_key, "anchor": None if anchor is None else str(anchor), "total": len(candidates),
            "offset": offset, "limit": limit,
            "items": [{"left": records[item["left_id"]], "right": records[item["right_id"]],
                       "relation": item["relation"], "judged": item["judged"]} for item in page]}


def groups_for_rows(case_id, flow_ids):
    """Groups touching these records, each with its first page of pairs (context modal)."""
    if not flow_ids:
        return []
    keys = [row["group_key"] for row in db.q_raw("""select distinct group_key from same_side_group_members
        where case_id=? and flow_id in (select unnest(?::bigint[])) order by group_key""",
        [case_id, sorted({int(value) for value in flow_ids})])]
    if not keys:
        return []
    groups, rows = _groups(case_id)
    _, _, _, notes = _resolve(case_id, groups, rows)
    result = []
    for key in keys:
        members = [str(row["flow_id"]) for row in db.q_raw(
            "select flow_id from same_side_group_members where case_id=? and group_key=? order by flow_id", [case_id, key])]
        anchor = next((int(value) for value in sorted(flow_ids, key=int) if str(value) in members), None)
        page = pair_page(case_id, key, anchor=anchor)
        # Standing answers that do not apply now, with the reason (M6, L5).
        dormant = [{"decision_id": decision_id, "verdict": verdict, "reason": reason, "message": DORMANT[reason],
                    "member_ids": [str(flow_id) for flow_id in touched]}
                   for decision_id, (reason, verdict, touched) in sorted(notes.items())
                   if {str(flow_id) for flow_id in touched} & set(members)]
        result.append({"group_key": key, "member_ids": members,
                       "open": any(item["judged"] is None for item in page["items"]) if page else False,
                       "pair_page": page, "dormant": dormant})
    return result


def decide(case_id, group_key, member_ids, verdict, expected_revision, *, actor="user"):
    """Record one answer about two flows of a pending group and refresh the counts.

    ``same`` counts them as one payment, ``separate`` closes the pair and
    ``open`` withdraws the earlier answer. Refusals: ``analysis_revision_stale``
    and ``same_side_group_changed`` (409), ``same_side_pair_invalid`` (422),
    ``same_side_pair_already_judged`` and ``same_side_conflict`` (409, a "same"
    that would join two flows whose numbers differ part by part or that the
    user told apart: withdraw that answer first).
    """
    from datetime import datetime, timezone
    from uuid import uuid4
    from . import analysis_snapshot, mirror_pairs
    from .services.cases import ServiceError
    if verdict not in VERDICTS:
        raise ServiceError(422, "same_side_pair_invalid", "认定只能是同一笔、不是同一笔或撤回认定")
    named = sorted({int(value) for value in member_ids})
    if len(named) != 2 or len(member_ids) != 2:
        raise ServiceError(422, "same_side_pair_invalid", "须恰好指定同一组的两条记录")
    left, right = named
    with db._lock, db.transaction():
        if analysis_snapshot.revision(case_id) != expected_revision:
            raise ServiceError(409, "analysis_revision_stale", "分析已更新，请重新打开追踪核对后再认定")
        members = {row["flow_id"] for row in db.q_raw(
            "select flow_id from same_side_group_members where case_id=? and group_key=?", [case_id, group_key])}
        if not members or not {left, right} <= members:
            raise ServiceError(409, "same_side_group_changed", "同侧待核分组已变化，请重新打开追踪核对")
        groups, rows = _groups(case_id)
        group = next((item for item in groups if item["key"] == group_key), None)
        if group is None or _pair_relation(group, left, right) in (None, "distinct"):
            raise ServiceError(422, "same_side_pair_invalid", "这两条记录的编号已能区分，不是待核的一对")
        classes, apart, standing, _ = _resolve(case_id, groups, rows)
        current = standing.get(frozenset((left, right)), ("open", None, None))
        joined = classes.find(left) == classes.find(right)
        if verdict == "separate" and joined and current[0] != "same":
            raise ServiceError(409, "same_side_conflict", "这两条已由其他认定并为同一笔；请先撤回那项认定")
        if verdict == "same" and joined or verdict == "separate" and current[0] == "separate":
            raise ServiceError(409, "same_side_pair_already_judged",
                               "这一对已认定为同一笔" if verdict == "same" else "这一对已认定不是同一笔")
        if verdict == "open" and current[0] == "open":
            raise ServiceError(409, "same_side_pair_already_judged", "这一对尚无认定可撤回")
        if verdict == "same":
            reason = _conflicts(group, rows, classes, left, right, apart)
            if reason:
                raise ServiceError(409, "same_side_conflict",
                                   "其中一条已与编号逐段不同的记录认定为同一笔，或两条之间已认定不是同一笔；请先撤回那项认定"
                                   if reason == "distinct" else "两组记录之间已有“不是同一笔”的认定；请先撤回那项认定")
        seq = db.q_raw("select coalesce(max(seq),0) n from same_side_decisions where case_id=?", [case_id])[0]["n"] + 1
        decision_id = uuid4().hex
        db.x("""insert into same_side_decisions(case_id,decision_id,seq,verdict,actor,policy,created_at_utc,supersedes)
                values (?,?,?,?,?,?,?,?)""",
             [case_id, decision_id, seq, verdict, actor, POLICY, datetime.now(timezone.utc).replace(tzinfo=None), current[1]])
        values = sorted({(side, *row["identity"], flow_id) for side, flow_id in (("left", left), ("right", right))
                         for row in rows[flow_id]})
        db.x("""insert into same_side_decision_members(case_id,decision_id,side,source_sha256,source_size,member_path,
                    member_sha256,source_row,flow_id)
                select ?,?,unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::varchar[]),
                    unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::bigint[])""",
             [case_id, decision_id, *map(list, zip(*values))])
        rebuild(case_id)
        mirror_pairs.rebuild(case_id)
        analysis_snapshot.invalidate(case_id, refresh_source_index=False)
        revision = analysis_snapshot.revision(case_id)
    return {"decision_id": decision_id, "group_key": group_key, "verdict": verdict, "analysis_revision": revision}


def valid_decision_ids(case_id):
    """Decisions a package carries (M7): every one no later decision replaced, dormant or not.

    Their rows always belong to the case's sources, withdrawn ones included,
    which the package carries too.
    """
    return [row["decision_id"] for row in db.q_raw("""
        select d.decision_id from same_side_decisions d where d.case_id=?
          and not exists (select 1 from same_side_decisions e where e.case_id=d.case_id and e.supersedes=d.decision_id)
          and not exists (
            select 1 from same_side_decision_members m where m.case_id=d.case_id and m.decision_id=d.decision_id
              and not exists (select 1 from import_sources s join import_members im
                on im.case_id=s.case_id and im.source_id=s.source_id
                where s.case_id=m.case_id and s.sha256=m.source_sha256 and s.size_bytes=m.source_size
                  and im.member_path=m.member_path and im.sha256=m.member_sha256))
        order by d.seq""", [case_id])]
