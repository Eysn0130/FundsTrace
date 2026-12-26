"""Transfers one state of a case counts once and another state neither counts once nor asks about (diagnostic).

    .venv/bin/python -I scripts/lost_pairs.py BEFORE.duckdb CASE_ID AFTER.duckdb CASE_ID [--list FILE]

Both databases are opened read-only and no migration runs; neither may be open in a program that writes it.
Compare the case before and after an import, a rebuild or another version of the rules. A record is found again by
where its original states it (the member's SHA-256 and the row), so the case may have been imported anew.

A pair joined before may, after:

- ``joined``         still count once, whichever copy of a repeated row carries it;
- ``joined_apart``   count once each with another record;
- ``answered``       be told apart by the user;
- ``asked``          wait in one open question;
- ``asked_apart``    wait, but not in one question (one of them may be joined with another record by now): the two are not
                    offered to the user as one transfer;
- ``left``           have lost a record: its row states no payment there, or its file is not in that state;
- ``no_position``    have a record no original is kept of (a restored case), so that nothing can be compared;
- ``silent``         stand as two payments that nobody is asked about. This must not happen.

Prints counts only, by the rule that joined the pair. ``--list`` writes the positions of the pairs in ``silent``,
``asked_apart`` and ``left`` to a file: real positions stay on the computer that holds the case.
Exits with 1 where a pair is silent, with 2 where some could not be compared and none is silent.
"""
import argparse
from collections import Counter
from pathlib import Path

import duckdb

OUTCOMES = ("joined", "joined_apart", "answered", "asked", "asked_apart", "left", "no_position", "silent")
LISTED = ("silent", "asked_apart", "left")


def _open(path):
    if not Path(path).is_file():
        raise SystemExit(f"no database at {path}")
    return duckdb.connect(str(path), read_only=True, config={"memory_limit": "2GB", "threads": "2"})


def _positions(connection, case_id, flows):
    """{record: {(SHA-256 of the member, row)}} of these records."""
    found = {}
    for flow, sha, row in connection.execute("""select distinct s.flow_id,m.sha256,r.source_row
            from (select unnest(?::bigint[]) flow_id) w join flow_sources s on s.flow_id=w.flow_id and s.case_id=?
            join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            where m.sha256 is not null and r.source_row is not null""", [sorted(flows), case_id]).fetchall():
        found.setdefault(flow, set()).add((sha, row))
    return found


def _records(connection, case_id, positions):
    """{(SHA-256, row): {record}} of these places. A place may state a payment in several imports of one file."""
    places, found = sorted(positions), {}
    for flow, sha, row in connection.execute("""with wanted as materialized (
                select unnest(?::varchar[]) sha256,unnest(?::bigint[]) source_row)
            select distinct s.flow_id,w.sha256,w.source_row from wanted w
            join import_members m on m.case_id=? and m.sha256=w.sha256
            join import_records r on r.case_id=m.case_id and r.source_id=m.source_id and r.member_path=m.member_path
                and r.source_row=w.source_row
            join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            join flows f on f.case_id=s.case_id and f.id=s.flow_id""",
            [[sha for sha, _ in places], [row for _, row in places], case_id]).fetchall():
        found.setdefault((sha, row), set()).add(flow)
    return found


class _State:
    """What a case says of its records: the payment each counts in, and the questions each waits in."""

    def __init__(self, connection, case_id):
        rows = lambda sql: connection.execute(sql, [case_id]).fetchall()  # noqa: E731
        self.kept = dict(rows("select flow_id,kept_id from same_side_folds where case_id=?"))
        self.peer = {}
        for flow, peer in rows("select flow_id,peer_id from mirror_pairs where case_id=?"):
            self.peer[self.record(flow)] = self.record(peer)
        self.groups = {}
        for flow, group in rows("""select m.flow_id,m.group_key from mirror_group_members m
                join mirror_groups g on g.case_id=m.case_id and g.group_key=m.group_key
                where m.case_id=? and g.verdict is null"""):
            self.groups.setdefault(self.record(flow), set()).add(group)
        # Of a pair judged more than once the last answer stands.
        self.answers, sides = {}, {}
        for seq, decision, verdict, flow in rows("""select d.seq,d.decision_id,d.verdict,m.flow_id from mirror_decisions d
                join mirror_decision_members m on m.case_id=d.case_id and m.decision_id=d.decision_id
                where d.case_id=? and d.actor='user' order by d.seq"""):
            sides.setdefault((seq, decision, verdict), set()).add(self.record(flow))
        for (_, _, verdict), members in sides.items():
            for one in members:
                for other in members - {one}:
                    self.answers[one, other] = verdict

    def record(self, flow):
        """The record that carries the payment where the same row stands several times."""
        while self.kept.get(flow, flow) != flow:
            flow = self.kept[flow]
        return flow

    def outcome(self, ones, others):
        ones, others = {self.record(flow) for flow in ones}, {self.record(flow) for flow in others}
        if not ones or not others:
            return "left"
        if any(self.peer.get(one) in others for one in ones):
            return "joined"
        if any(self.answers.get((one, other)) == "separate" for one in ones for other in others):
            return "answered"
        asked = [set().union(*(self.groups.get(flow, ()) for flow in side)) for side in (ones, others)]
        if asked[0] & asked[1]:
            return "asked"
        settled = [bool(self.peer.keys() & side) for side in (ones, others)]
        if all(settled):
            return "joined_apart"
        # One that is settled leaves the other a payment of its own: somebody must be asked about that one.
        if all(done or waits for done, waits in zip(settled, asked)):
            return "asked_apart"
        return "silent"


def compare(before, before_case, after, after_case):
    """[(rule, positions of the payment, positions of the receipt, outcome)] of every pair joined before."""
    pairs = before.execute("""select p.rule,p.flow_id,p.peer_id from mirror_pairs p join flows f on f.case_id=p.case_id
        and f.id=p.flow_id where p.case_id=? and p.flow_id<p.peer_id order by p.flow_id""", [before_case]).fetchall()
    # A repeated row may be the copy that is imported in the other state too.
    copies = {}
    for flow, kept in before.execute("select flow_id,kept_id from same_side_folds where case_id=?", [before_case]).fetchall():
        copies.setdefault(kept, {kept}).add(flow)
    sides = {flow: copies.get(flow, {flow}) for _, *pair in pairs for flow in pair}
    stated = _positions(before, before_case, {flow for side in sides.values() for flow in side})
    places = {flow: set().union(*(stated.get(copy, ()) for copy in side)) for flow, side in sides.items()}
    found = _records(after, after_case, {place for side in places.values() for place in side})
    state, result = _State(after, after_case), []
    for rule, one, other in pairs:
        if not places[one] or not places[other]:
            outcome = "no_position"
        else:
            outcome = state.outcome(*(set().union(*(found.get(place, ()) for place in places[flow])) for flow in (one, other)))
        result.append((rule, places[one], places[other], outcome))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("before")
    parser.add_argument("before_case", type=int)
    parser.add_argument("after")
    parser.add_argument("after_case", type=int)
    parser.add_argument("--list", type=Path)
    options = parser.parse_args(argv)
    if options.list and options.list.exists():
        raise SystemExit(f"{options.list} exists")
    with _open(options.before) as before, _open(options.after) as after:
        result = compare(before, options.before_case, after, options.after_case)
    if not result:
        raise SystemExit("no pair is joined in the first state: nothing to compare")
    counts = Counter((rule, outcome) for rule, _, _, outcome in result)
    print("\t".join(("rule", "pairs", *OUTCOMES)))
    for rule in (*sorted({rule for rule, _ in counts}), None):
        numbers = [sum(count for (one, outcome), count in counts.items() if outcome == wanted and rule in (one, None))
                   for wanted in OUTCOMES]
        print("\t".join((rule or "all", str(sum(numbers)), *map(str, numbers))))
    if options.list:
        with options.list.open("x", encoding="utf-8") as out:
            out.write("outcome\trule\tpayment_sha256\tpayment_row\treceipt_sha256\treceipt_row\n")
            for rule, one, other, outcome in result:
                if outcome in LISTED:
                    out.write("\t".join(map(str, (outcome, rule, *min(one), *min(other)))) + "\n")
    outcomes = {outcome for *_, outcome in result}
    return 1 if "silent" in outcomes else 2 if "no_position" in outcomes else 0


if __name__ == "__main__":
    raise SystemExit(main())
