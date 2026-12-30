"""Strictly partial FT25 evidence. No terminal reconstruction from a clock event."""
from collections import Counter, defaultdict
from math import isfinite
import sys

from .. import compare, fresh, seal
from ..engine import require
from ..fresh import binary, digest, read
from . import guard, native_facts as facts, native_observation, native_stop as stopped, native_wire as wire

PUBLISHED = "10d4087c5ce9fd70f98fbddaf2e9a0c43d8ab7c1"
PIN = "b06bad713933f5215e7fb343cbb9f0f63b08f33e66e47fefd96249129e90b842"
LIMITS = dict(synthetic_only=True, production=False, activation=False, reference_opened=False,
              original_complete=False, original_disclosure=False, assessed_proof=None, model_write_credit=0)


def frozen():
    published = guard.committed(stopped.PUBLIC, PUBLISHED)
    require(digest(binary(published)) == PIN and binary(stopped.snapshot()) == binary(published),
            "changed failed run")
    root, cohort, _ = stopped.original()
    try:
        facts.stages(root, cohort)
    except ValueError as error:
        require(error.args == ("failed or altered stage",), "different failed stage")
    else:
        raise ValueError("missing original denial")
    return root,cohort


def interrupted(events, order):
    """A prefix cannot satisfy native_wire.roster. Verify its own bounds, never fill gaps."""
    require(events and wire.one(events, "verified") == events[0]
            and events[-1]["event"] == "readback_end"
            and not any(wire.selected(events, k) for k in ("measured","closing","closed")),
            "unexpected terminal state")
    first = events[0]
    require(first["split"] is True and first["threads"] == first["batch"] == 4, "wrong placement")
    expected = [(k,a) for k in order for a in facts.ARMS]
    require([e["case"] for e in wire.selected(events,"prepare")] == order
            and [(e["case"],e["arm"]) for e in wire.selected(events,"arm")] == expected,
            "changed episode order")
    phase = arm = parent = None
    previous = 0
    groups = defaultdict(list)
    sends,live,ever = {},{},set()
    for entry in events:
        kind, clock = entry["event"], entry["t"]
        require(kind in wire.VALID and type(clock) in (float,int) and isfinite(clock) and clock >= previous,
                "invalid order or timestamp")
        previous = clock
        if kind == "prepare":
            require(phase is None and arm is None and entry["case"] in order, "overlapping subjects")
            phase = entry["case"]
        if kind == "arm":
            require(phase is not None and arm is None and entry["arm"] in facts.ARMS, "overlapping arms")
            arm = entry["arm"]
        require((phase,arm) == (entry["case"],entry["arm"]), "event attributed to wrong scope")
        if arm is not None:
            groups[phase,arm].append(entry)
        if kind == "ready":
            pid = entry["pid"]
            identity = (pid,entry["born_ticks"])
            parent = parent if parent is not None else entry["parent"]
            require(all(type(entry[k]) is int and entry[k] > 0 for k in ("pid","parent","born_ticks","port"))
                    and entry["parent"] == parent and entry["role"] in wire.ROLES
                    and entry["build"] == "b12548-f8caa5ea3" and identity not in ever and pid not in live
                    and entry["settings"]["--gpu-layers"] == "0" and entry["settings"]["--parallel"] == "1"
                    and entry["settings"]["--threads"] == "4", "wrong worker")
            ever.add(identity)
            live[pid] = entry
        if kind == "stop":
            worker = live.pop(entry["pid"],None)
            require(worker and worker["role"] == entry["role"] and type(entry["exit"]) is int, "wrong exit")
        if kind in wire.HTTP:
            seq = entry["seq"]
            require(arm is not None and type(seq) is int, "unbound HTTP")
            if kind == "send":
                require(seq == len(sends)+1 and entry["pid"] in live, "send outside worker lifetime")
                wire.match(entry, live[entry["pid"]], wire.WORKER)
                sends[seq] = [entry]
            else:
                require(seq in sends and sends[seq][-1]["event"] != "response", "wrong response")
                wire.match(sends[seq][0],entry,("case","arm"))
                sends[seq].append(entry)
        if kind == "arm_end":
            require(arm is not None, "extra arm boundary")
            arm = None
        if kind == "readback_end":
            require(arm is None and phase is not None, "unclosed subject")
            phase = None
    require(arm is phase is None and list(groups) == expected, "partial scope")
    return groups,sends,dict(worker_starts=len(ever), recorded_stops=len(ever)-len(live),
                             missing_stop_receipts=len(live), complete_teardown_proven=False)


def attempts(root, cohort, order, samples, history):
    """Require an original case record or its pre-inference registration on the interrupted arm."""
    records, seen, uploads = {}, set(), set()
    directory = root/"result"
    for key in order:
        item = read(directory/(key+"-bound.json"))
        claim = facts.binding(samples[key], item)
        require(item["admission"] == "open" and claim["case"] not in seen
                and not uploads.intersection(claim["uploads"]), "different authority or reused source")
        seen.add(claim["case"])
        uploads.update(claim["uploads"])
        facts.same(history["positions"][key]["source"], item["sources"], "different business carrier")
        facts.same(history["positions"][key]["challenge"], claim["proof"], "changed independent challenge")
        arms = {"single":read(directory/(key+"-single.json"))}
        if key != order[-1]:
            facts.same(read(directory/(key+"-case.json")),item,"source binding changed")
            arms["two"] = read(directory/(key+"-two.json"))
        else:
            require(not (directory/(key+"-case.json")).exists() and not (directory/(key+"-two.json")).exists(),
                    "different failed arm")
        records[key] = dict(item=item, arms=arms, challenge=claim["proof"])
    return records


def interrupted_sends(packet, events, chains):
    """Count actual HTTP metadata. It cannot prove an answer, citation, successful tool delivery or write."""
    decision = wire.one(events, "decision")
    require(events[0]["event"] == "arm" and events[0]["request_sha256"] == packet["request_sha256"]
            and events[-1]["event"] == "arm_end" and wire.one(events,"lease_request")["roles"] == list(seal.ROLES)
            and sum(1 for e in wire.selected(events,"lease_wait") if e["acquired"]) == 1
            and wire.one(events,"lease")["t"] <= decision["offset"] <= decision["t"] <= events[-1]["t"],
            "wrong interrupted lease")
    sends = wire.selected(events, "send")
    first = [e for e in sends if e["path"] == wire.calls.FIRST]
    require(len(first) == 2 and {e["role"] for e in first} == set(seal.ROLES)
            and len({(e["pid"],e["born_ticks"]) for e in first}) == 2
            and all((p["sha256"],p["size"]) == (packet["request_sha256"],packet["request_bytes"])
                    for p in first), "different question bytes or worker")
    counts = Counter(first_posts=len(first), chat_posts=0, token_posts=0, responses=0,
                     host_starts=len(wire.selected(events,"cli_start")), host_ends=len(wire.selected(events,"cli_end")),
                     tool_ends=len(wire.selected(events,"tool_end")))
    for send in sends:
        path = send["path"]
        require(path in (wire.calls.CHAT,wire.calls.TOKEN,wire.calls.FIRST) and seal.hash_ok(send["sha256"])
                and type(send["size"]) is int and send["size"] > 0
                and 0 < send["stage_left_s"] <= send["overall_left_s"] <= 1800, "unbounded request")
        if path == wire.calls.FIRST:
            require(send["stage_left_s"] <= 180 and "cli" not in send, "first role or cap")
        else:
            require(send["role"] == wire.ROLES[-1], "wrong review role")
        if path == wire.calls.CHAT:
            require("cli" in send, "no review host")
            counts["chat_posts"] += 1
        counts["token_posts"] += int(path == wire.calls.TOKEN)
        replies = wire.selected(chains[send["seq"]],"response")
        require(len(replies) <= 1, "duplicate response")
        counts["responses"] += len(replies)
    return dict(**counts, decision_elapsed_ms=round((events[-1]["t"]-decision["offset"])*1000),
                terminal_verified=None, vote_verified=None, tools_delivered=None, business_verified=None)


def probe(root,cohort):
    samples = stopped.lock.samples()
    history = native_observation.application()
    order = cohort["order"][:3]
    records = attempts(root,cohort,order,samples,history)
    timeline = wire.load(root/"result/timeline")
    groups,sends,workers = interrupted(timeline, order)
    verified = {}
    counts = Counter()
    for key,record in records.items():
        packet = record["item"]["packet"]
        for name,entry in record["arms"].items():
            seal.native(packet, entry["native"], name)
            result = wire.observe(samples[key].kind, packet, entry, groups[key,name], sends, library=True)
            verified[key,name] = result
            counts[name+"_records"] += 1
    require(counts == {"single_records":3, "two_records":2}, "missing stored arms")
    last = order[-1]
    tail = interrupted_sends(records[last]["item"]["packet"], groups[last,"two"], sends)
    return records,verified,dict(**counts, workers=workers, interrupted_metadata=tail)


if __name__ == "__main__":
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    base,study = frozen()
    records,verified,summary = probe(base,study)
    print("RESULT", len(records),len(verified),digest(binary(summary)))
