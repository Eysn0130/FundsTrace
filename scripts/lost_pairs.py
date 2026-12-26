"""Transfers one state of a case counts once and another state neither counts once nor asks about (diagnostic).

    .venv/bin/python -I scripts/lost_pairs.py BEFORE.duckdb CASE_ID AFTER.duckdb CASE_ID [--list FILE]

Compares the case before and after an import, a rebuild or another version of the rules. Both databases are opened
read-only and no migration runs: a database that a new version has not opened yet still holds what the old one read
(the policies are printed). Neither may be open in a program that writes it. A record is found again by where its
original states it (the member's SHA-256 and the row) and must state the same amount and currency there, so the case
may have been imported anew.

A pair joined before may, after:

- ``joined``         still count once, whichever copy of a repeated row carries it, or as one confirmed event;
- ``joined_apart``   count once each with another record;
- ``answered``       be told apart by the user;
- ``asked``          wait on the two sides of one open question. A question may hold more records than these, and
                     whether the user can answer for exactly these two is not looked at;
- ``no_file``        have a record whose file is not in that state;
- ``no_payment``     have a record whose row is there and is entered as no payment (repeated, not a transaction, open);
- ``not_found``      have a record that cannot be compared: no original is kept of it, or its place states another row;
- ``split_asked``    have a record whose copies counted once before and now count apart, with a question about them;
- ``split``          the same, without a question about the copies;
- ``asked_apart``    not be offered to the user as one transfer, though each waits or is joined with another record;
- ``silent``         stand as two payments, of which at least one is neither joined nor asked about.

Prints counts only, by the rule that joined the pair. ``--list`` writes the places of the pairs that are lost or not
compared to a file: real places stay on the computer that holds the case.

Exit codes: 0 every pair was compared and none is lost; 3 a pair is lost (``split``, ``asked_apart``, ``silent``);
4 none is lost and some were not compared (``no_file``, ``no_payment``, ``not_found``); 2 nothing could be compared
or the call is wrong.
"""
import argparse
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import duckdb

LOST = ("split", "asked_apart", "silent")
NOT_COMPARED = ("no_file", "no_payment", "not_found")
OUTCOMES = ("joined", "joined_apart", "answered", "asked", *NOT_COMPARED, "split_asked", *LOST)
_PLACES = """join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
    join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path"""


def _open(path, spill):
    # DuckDB would otherwise spill beside the case.
    return duckdb.connect(str(path), read_only=True, config={"memory_limit": "2GB", "threads": "2", "temp_directory": spill})


def _places(connection, case_id, flows):
    """{record: {(SHA-256 of the member, row): (amount, currency)}} of these records."""
    found = defaultdict(dict)
    for flow, sha, row, *stated in connection.execute(f"""select distinct s.flow_id,m.sha256,r.source_row,f.amount,f.currency
            from (select unnest(?::bigint[]) flow_id) w join flow_sources s on s.flow_id=w.flow_id and s.case_id=? {_PLACES}
            join flows f on f.case_id=s.case_id and f.id=s.flow_id
            where m.sha256 is not null and r.source_row is not null""", [sorted(flows), case_id]).fetchall():
        found[flow][sha, row] = tuple(stated)
    return found


def _records(connection, case_id, places):
    """({place: {record: (amount, currency)}}, {place whose row is entered as no payment}, {SHA-256 the case holds})."""
    shas, rows = ([place[at] for place in sorted(places)] for at in (0, 1))
    found, idle = defaultdict(dict), set()
    for sha, row, flow, *stated in connection.execute("""with wanted as materialized (
                select unnest(?::varchar[]) sha256,unnest(?::bigint[]) source_row)
            select distinct w.sha256,w.source_row,f.id,f.amount,f.currency from wanted w
            join import_members m on m.case_id=? and m.sha256=w.sha256
            join import_records r on r.case_id=m.case_id and r.source_id=m.source_id and r.member_path=m.member_path
                and r.source_row=w.source_row
            left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            left join flows f on f.case_id=s.case_id and f.id=s.flow_id""", [shas, rows, case_id]).fetchall():
        if flow is None:
            idle.add((sha, row))
        else:
            found[sha, row][flow] = tuple(stated)
    # A file taken out of the case keeps its journal and none of its payments.
    files = {sha for sha, in connection.execute("""select distinct m.sha256 from import_members m where m.case_id=?
        and exists (select 1 from flow_sources s where s.case_id=m.case_id and s.source_id=m.source_id)""", [case_id]).fetchall()}
    return found, idle - found.keys(), files


class _State:
    """What a case says of its records: the payment each counts in, and the questions each waits in."""

    def __init__(self, connection, case_id):
        def rows(sql):
            return connection.execute(sql, [case_id]).fetchall()
        self.kept = dict(rows("select flow_id,kept_id from same_side_folds where case_id=?"))
        self.peer, self.event, self.groups, self.copies, self.answers = {}, {}, defaultdict(set), defaultdict(set), {}
        for flow, peer in rows("select flow_id,peer_id from mirror_pairs where case_id=? and rule<>'pending'"):
            self.peer[self.record(flow)] = self.record(peer)
        for flow, event in rows("select flow_id,event_id from event_members where case_id=? and status='confirmed'"):
            self.event[self.record(flow)] = event
        self.shared = Counter(self.event.values())
        for flow, side, group in rows("""select m.flow_id,m.side,m.group_key from mirror_group_members m
                join mirror_groups g on g.case_id=m.case_id and g.group_key=m.group_key
                where m.case_id=? and g.verdict is null"""):
            self.groups[self.record(flow)].add((group, side))
        for flow, group in rows("""select m.flow_id,m.group_key from same_side_group_members m
                join same_side_groups g on g.case_id=m.case_id and g.group_key=m.group_key
                where m.case_id=? and (g.oversize and not coalesce(g.settled,false) or exists (
                    select 1 from same_side_group_pairs p where p.case_id=g.case_id and p.group_key=g.group_key and p.judged is null))"""):
            self.copies[self.record(flow)].add(group)
        # An answer names the row of the original: a file taken out and imported again has other record numbers.
        # Of a pair judged more than once the last answer stands.
        sides = {}
        for seq, verdict, side, sha, row in rows("""select d.seq,d.verdict,s.side,m.sha256,r.source_row from mirror_decisions d
                join mirror_decision_members s on s.case_id=d.case_id and s.decision_id=d.decision_id
                """ + _PLACES + " where d.case_id=? and d.actor='user' order by d.seq"):
            sides.setdefault((seq, verdict), defaultdict(set))[side].add((sha, row))
        for (_, verdict), members in sides.items():
            for side, ones in members.items():
                for other, others in members.items():
                    if side != other:
                        self.answers.update({(one, two): verdict for one in ones for two in others})

    def record(self, flow):
        """The record that carries the payment where the same row stands several times."""
        while self.kept.get(flow, flow) != flow:
            flow = self.kept[flow]
        return flow

    def _settled(self, one):
        return one in self.peer or self.shared[self.event.get(one)] > 1

    def outcome(self, sides):
        """Of two sides, each ({record}, {place}). Every record a side has become speaks, the worst last."""
        ones, others = ({self.record(flow) for flow in records} for records, _ in sides)
        for side in (ones, others):
            if len(side) > 1:
                return "split_asked" if set.intersection(*(self.copies[flow] for flow in side)) else "split"
        [one], [other] = ones, others
        if self.peer.get(one) == other or one in self.event and self.event[one] == self.event.get(other):
            return "joined"
        if any(self.answers.get((mine, theirs)) == "separate" for mine in sides[0][1] for theirs in sides[1][1]):
            return "answered"
        if any(group == theirs and side != facing for group, side in self.groups[one] for theirs, facing in self.groups[other]):
            return "asked"
        if self._settled(one) and self._settled(other):
            return "joined_apart"
        # One that is settled leaves the other a payment of its own: somebody must be asked about that one.
        if all(self._settled(flow) or self.groups[flow] for flow in (one, other)):
            return "asked_apart"
        return "silent"


def compare(before, before_case, after, after_case):
    """[(rule, places of the payment, places of the receipt, outcome)] of every pair joined before by a rule or an
    answer (mirror_pairs); a pair that was one confirmed event before is not looked at."""
    pairs = before.execute("""select p.rule,p.flow_id,p.peer_id from mirror_pairs p
        left join flows f on f.case_id=p.case_id and f.id=p.flow_id where p.case_id=? and p.flow_id<p.peer_id and p.rule<>'pending'
        order by p.flow_id""", [before_case]).fetchall()
    paying = {flow for flow, in before.execute(
        "select id from flows where case_id=? and self_account=payer_account", [before_case]).fetchall()}
    pairs = [(rule, *((other, one) if other in paying and one not in paying else (one, other))) for rule, one, other in pairs]
    copies = {}
    for flow, kept in before.execute("select flow_id,kept_id from same_side_folds where case_id=?", [before_case]).fetchall():
        copies.setdefault(kept, {kept}).add(flow)
    sides = {flow: copies.get(flow, {flow}) for _, *pair in pairs for flow in pair}
    stated = _places(before, before_case, {flow for side in sides.values() for flow in side})
    places = {flow: {place: said for copy in side for place, said in stated.get(copy, {}).items()} for flow, side in sides.items()}
    found, idle, files = _records(after, after_case, {place for side in places.values() for place in side})
    state, result = _State(after, after_case), []

    def missing(flow):
        """Why no record stands for this one any more, or None. A copy whose file is gone is no loss while another stands."""
        mine = places[flow]
        if any(said != mine[place] for place in mine for said in found.get(place, {}).values()):
            return "not_found"
        if any(found.get(place) for place in mine):
            return None
        if mine and all(sha not in files for sha, _ in mine):
            return "no_file"
        return "no_payment" if mine.keys() & idle else "not_found"

    for rule, *pair in pairs:
        reasons = {missing(flow) for flow in pair} - {None}
        outcome = next((reason for reason in reversed(NOT_COMPARED) if reason in reasons), None) or state.outcome(
            [({record for place in places[flow] for record in found.get(place, ())}, places[flow].keys()) for flow in pair])
        result.append((rule, *(sorted(places[flow]) for flow in pair), outcome))
    return result


def _policies(connection, case_id):
    return " ".join(str(value) for table in ("mirror_state", "same_side_state") for value, in connection.execute(
        f"select policy from {table} where case_id=?", [case_id]).fetchall()) or "none"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("before", type=Path)
    parser.add_argument("before_case", type=int)
    parser.add_argument("after", type=Path)
    parser.add_argument("after_case", type=int)
    parser.add_argument("--list", type=Path)
    options = parser.parse_args(argv)
    for path in (options.before, options.after):
        if not path.is_file():
            parser.error(f"no database at {path}")
    if options.list and options.list.exists():
        parser.error(f"{options.list} exists")
    with tempfile.TemporaryDirectory() as spill, _open(options.before, spill) as before, _open(options.after, spill) as after:
        for name, connection, case_id in (("before", before, options.before_case), ("after", after, options.after_case)):
            if not connection.execute("select 1 from flows where case_id=? limit 1", [case_id]).fetchall():
                parser.error(f"the case {case_id} of the state {name} holds no record")
            print(f"{name}: {_policies(connection, case_id)}")
        result = compare(before, options.before_case, after, options.after_case)
    if not result:
        parser.error("no pair is joined in the first state: nothing to compare")
    counts = Counter((rule, outcome) for rule, _, _, outcome in result)
    print("\t".join(("rule", "pairs", *OUTCOMES)))
    for rule in (*sorted({rule for rule, _ in counts}), None):
        numbers = [sum(count for (one, outcome), count in counts.items() if outcome == wanted and rule in (one, None))
                   for wanted in OUTCOMES]
        print("\t".join((rule or "all", str(sum(numbers)), *map(str, numbers))))
    if options.list:
        with options.list.open("x", encoding="utf-8") as out:
            out.write("outcome\trule\tpayment\treceipt\n")
            for rule, *pair, outcome in result:
                if outcome in (*LOST, *NOT_COMPARED, "split_asked"):
                    out.write("\t".join((outcome, rule, *(" ".join(f"{sha}:{row}" for sha, row in side) or "-" for side in pair))) + "\n")
    outcomes = {outcome for *_, outcome in result}
    return 3 if outcomes & set(LOST) else 4 if outcomes & set(NOT_COMPARED) else 0


if __name__ == "__main__":
    sys.exit(main())
