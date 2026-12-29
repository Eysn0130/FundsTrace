"""Optional read-only v1 join of two public observation sets.

No inference, private source, capability upgrade, producer rewrites or financial
action. A match relates two measurements of the same archived attempt only.
"""
from dataclasses import dataclass
import re
from threading import Lock

from ..fresh import binary, digest
from . import data, peer_reference, semantic as v1, semantic_delivery as deliveries
from .semantic import check, fields

PROFILE="ft25-attempt/1"
BUSINESS="2ddc9b69273a8044fef76da60eebcf12917d9c4b"
RUNTIME=("b43dd0763fad026d248b213981d9e233587ad112","bf671882bfe05ed536364ad8b1a8793dc293a8b9")
LOCAL="3ec0e6bceaf4fe7ac62266b06dd4f3c560e12f7312ee8dccf411df477fd97468"
SIDE="6817d93418bbe2f6a939dfb0a1164300edb7047358edc1677c64d5597fc02c83"
OBSERVED="9e08472a3ef4fde3678d97d568b40ffef2abcd27"
ORDER={"ab":["window","issuer"],"ba":["issuer","window"]}
PARTIES=("business","runtime")
IDENTITY=("revision","name","archive","arm","order","kind","source","presentation",
          "request_sha256","request_bytes","tool_chain_sha256")
STATE=("proposed","delivered","verified","adopted","answer","score","stage","terminal_match",
       "gate_passed","reason")
SOURCE=digest(binary([PROFILE,BUSINESS,*RUNTIME,LOCAL,SIDE,OBSERVED,peer_reference.PINS]))


def project(item,names):
    check(type(item) is dict and set(names)<=item.keys(),"missing_constraint")
    return {k:item[k] for k in names}


def chain(arm):
    """Rebuild each delivery from the corresponding next model send."""
    chats=[p for p in arm["posts"] if p["path"]==deliveries.CHAT]
    tools=arm["review"]["tools"]
    check(len(tools)==len(chats)-2==arm["review"]["forwarded_tool_reads"],"missing_constraint")
    return [dict(**project(tool,deliveries.EVIDENCE),post=post["sha256"])
            for tool,post in zip(tools,chats[2:],strict=True)]


def inventory(runtime,ab,ba,registered_ab,registered_ba):
    """Re-run the exact old readers, scoped to the two reference orders."""
    original=(data.HERE/"reference_readback.json").read_bytes()
    check(digest(original)==LOCAL and digest(runtime)==SIDE and peer_reference.PUBLIC==OBSERVED,"stale")
    business=v1.parse(original)
    remote=v1.parse(runtime)
    check(remote["schema"]==v1.SCHEMA and remote["evidence_revision"]==v1.EVIDENCE and
          remote["operator"]==v1.ix.OPERATOR,"unsupported_version")
    check(all(o[k] is value for o in (business,remote) for k,value in v1.FLAGS.items()),"unsupported_scope")
    check(business["peer"]==OBSERVED and set(business["observations"])==set(ORDER) and
          remote["history"]==digest(deliveries.REPORT.read_bytes()),"stale")
    population={p:[] for p in PARTIES}
    for order,raw,registered in (("ab",ab,registered_ab),("ba",ba,registered_ba)):
        check(digest(raw)==peer_reference.PINS[order][1],"stale")
        verified=peer_reference.experiment(order,raw,registered)
        actual=business["observations"][order]
        check(binary(verified)==binary(actual) and remote["executable"]==actual["executable"],"unverified")
        record=deliveries.trace(raw)
        check(record["order"]==ORDER[order] and record["name"]=="reference_"+order,"stale")
        for kind in ORDER[order]:
            case=record["cases"][kind]
            outcome=case["outcome"]
            local,=[r for r in actual["cases"] if r["kind"]==kind]
            other,=[r for r in remote["observations"] if r["name"]==record["name"] and r["kind"]==kind]
            check(other["revision"]==business["peer"] and other["archive"]==actual["archive"]==digest(raw),
                  "stale")
            check(other["complete_investigation"] is outcome["complete_investigation"] is
                  local["terminal_match"] and other["eligible"] is case["two"]["review"]["eligible"] is True
                  and type(case["adoptions"]) is int and case["adoptions"]==0,"unverified")
            tools=chain(case["two"])
            for name,src in zip(PARTIES,(local,other),strict=True):
                check(case["request_sha256"]==src["request_sha256"] and
                      src["tool_chain_sha256"]==digest(binary(tools)) and
                      src["executed"]==src["forwarded"]==len(tools),"unverified")
                entry=project(src,(*STATE,"correlation_id","kind","request_sha256","tool_chain_sha256"))
                entry.update(arm="two",order=record["order"],name=record["name"],archive=digest(raw),
                             revision=OBSERVED,source=case["source"],presentation=case["presentation"],
                             request_bytes=case["request_bytes"],tools=tools)
                population[name].append(entry)
    check(len(remote["observations"])==4,"unsupported_scope")
    return population


def identity(row):
    return digest(binary(project(row,IDENTITY)))


def validate(row,anchor):
    fields(row,set(anchor))
    key=row["correlation_id"]
    check(type(key) is str and re.fullmatch("syn-ft25-[a-z0-9-]{1,32}",key),"unsupported_scope")
    check(row["arm"]=="two" and row["kind"] in ORDER["ab"],"unsupported_scope")
    check(all(row[x]==anchor[x] for x in ("name","order","archive","revision")),"stale")
    tools=row["tools"]
    check(type(tools) is list,"malformed")
    check(len(tools)>=len(anchor["tools"]),"missing_constraint")
    check(all(type(r) is dict and type(r["turn"]) is int and r["turn"]==n
              for n,r in enumerate(tools,3)),"unverified")
    for attr in ("call_id_sha256","result_sha256","post"):
        check(all(v1.hashed(r[attr]) for r in tools) and len(set(r[attr] for r in tools))==len(tools),
              "unverified")
    check(digest(binary(tools))==row["tool_chain_sha256"] and identity(row)==identity(anchor),
          "unverified")
    check(key==anchor["correlation_id"],"unsupported_scope")
    check(binary(row)==binary(anchor),"unverified")


def index(rows,expected):
    check(type(rows) is list,"malformed")
    check(len(rows)>=len(expected),"missing_constraint")
    seen={}
    aliases=set()
    for row in rows:
        key=project(row,("name","kind","correlation_id"))
        slot=(key["name"],key["kind"])
        check(slot in expected and slot not in seen and key["correlation_id"] not in aliases,
              "unsupported_scope")
        validate(row,expected[slot])
        seen[slot]=row
        aliases.add(key["correlation_id"])
    check(len(seen)==len(aliases)==len(expected)==4,"missing_constraint")
    return seen


def pair(b,r):
    check(identity(b)==identity(r),"unverified")
    for field in STATE:
        if field!="verified":
            check(binary(b[field])==binary(r[field]),"unverified")
    check(b["verified"] is False and r["verified"] is None and b["gate_passed"] is False
          and b["adopted"] is False and b["score"] is None and b["answer"]=={"status":"withheld"},
          "unverified")
    return dict(**project(b,("archive","revision","name","arm","order","kind","request_sha256",
                             "request_bytes","tool_chain_sha256")),tools=len(b["tools"]),
                attempt_sha256=identity(b),business=project(b,("correlation_id",*STATE)),
                runtime=project(r,("correlation_id",*STATE)),
                proof=False if b["reason"]=="proof_failed" else None,recorded_adoptions=0,
                measured_financial_write=None)


@dataclass(frozen=True)
class Read:
    """Private permission to consult a static public comparison, never a case grant."""
    source: str
    edition: int
    epoch: int
    grant: int
    expires: int
    deadline: int


def current(bound,live):
    other,status,wall,monotonic=live
    check(type(bound) is Read and type(other) is Read,"missing_constraint")
    if status in v1.Refusal.reasons:
        raise v1.Refusal(status)
    check(status=="active","unsupported_scope")
    for read in (bound,other):
        check(all(v1.positive(x) for x in (read.edition,read.epoch,read.grant,read.expires,read.deadline,
                                          wall,monotonic)),"malformed")
    check(bound.source==SOURCE and other==bound,"stale")
    check(wall<bound.expires,"expired")
    check(monotonic<bound.deadline,"timeout")
    return wall,monotonic


class Comparison:
    """Single use. The caller supplies the current host-held read lock at each boundary."""
    def __init__(self,raw,authority):
        self._anchors=binary(inventory(*raw))
        self._authority=authority
        self._lock=Lock()
        self._used=False

    def observations(self):
        return v1.parse(self._anchors)

    def reconcile(self,rows,live,profile=PROFILE):
        with self._lock:
            check(not self._used,"unsupported_scope")
            self._used=True
        try:
            check(profile==PROFILE,"unsupported_version")
            check(callable(live),"missing_constraint")
            with live() as first:
                at=current(self._authority,first)
            provided=rows
            snapshot=binary(provided)
            rows=v1.parse(snapshot)
            anchors=self.observations()
            fields(rows,set(PARTIES))
            tables={}
            for party in PARTIES:
                expected={(a["name"],a["kind"]):a for a in anchors[party]}
                tables[party]=index(rows[party],expected)
            result=[pair(b,tables["runtime"][slot]) for slot,b in tables["business"].items()]
            check(len(set(m["attempt_sha256"] for m in result))==4,"unsupported_scope")
            with live() as last:
                now=current(self._authority,last)
                check(binary(provided)==snapshot,"stale")
                check(all(x<=y for x,y in zip(at,now,strict=True)),"stale")
                # Return only a detached snapshot. No live binding, token or use permission escapes.
                answer=v1.parse(binary(dict(schema=PROFILE,**v1.FLAGS,observations=result)))
            return answer
        except v1.Refusal:
            raise
        except TimeoutError:
            raise v1.Refusal("timeout") from None
        except (TypeError,KeyError,ValueError,IndexError,OverflowError,RecursionError,UnboundLocalError):
            raise v1.Refusal("malformed") from None
