"""Read-only semantic adapter for the public FT25 synthetic profile.

The runtime owner supplies both the original binding and an authoritative live
reader. The consumer mints no permission, capability, business verdict or grant.
No network, model, clock reset, storage or application write surface.
"""
from dataclasses import dataclass
import json
import re
import subprocess
from typing import Callable, ContextManager

from ..engine import BINARY
from ..fresh import binary, digest
from . import interchange as ix, proposal, validation

SCHEMA = "ft25-semantic/1"
EVIDENCE = "synthetic-interchange-rule/1"
COMMON = {"physical_original","case_scope","approval_epoch","revision_moved","exact_minor_unit","withdraw"}
FLAGS = dict(synthetic_only=True,production=False,activation=False)
BINDING = {"purpose","scope","source","permission","runtime"}
SCOPE = {"session","case","epoch","grant","revision","edition","canvas"}
MAX = (1<<64)-1
RUNTIME = "8f397eac7127c276eace9273141d8e9f7a17d14523b9d3387db20cc2d503de51"


class Refusal(ValueError):
    """Explicit release failure. Never echo arbitrary errors from a host."""
    reasons={"malformed","missing_constraint","unsupported_version","unsupported_capability",
             "unsupported_scope","stale","expired","revoked","cancelled","timeout","unverified","error"}


def check(condition, reason):
    if not condition:
        raise Refusal(reason)


def distinct(pairs):
    body = {}
    for k,v in pairs:
        check(k not in body,"malformed")
        body[k]=v
    return body


def no_float(_):
    raise Refusal("malformed")


def parse(raw):
    check(type(raw) is bytes and 1 <= len(raw) <= 16*1024*1024,"malformed")
    try:
        item=json.loads(raw.decode("utf-8"),object_pairs_hook=distinct,parse_float=no_float,parse_constant=no_float)
        check(type(item) is dict and json.loads(binary(item))==item,"malformed")
        return item
    except (ValueError,UnicodeError,OverflowError,RecursionError):
        raise Refusal("malformed") from None


def fields(obj, names):
    check(type(obj) is dict,"malformed")
    check(names<=obj.keys(),"missing_constraint")
    check(names==obj.keys(),"unsupported_scope")


def hashed(v):
    return type(v) is str and re.fullmatch(r"[a-f0-9]{64}",v) and v!="0"*64


def positive(n):
    return type(n) is int and 0<n<=MAX


def capabilities(kind):
    check(type(kind) is str and kind in proposal.RULES,"unsupported_scope")
    return COMMON.union(proposal.RULES[kind]["guard"])


def supported(header, offered):
    fields(header,{"schema","evidence_revision","operator","kind","capabilities","correlation_id",*FLAGS})
    check(header["schema"]==SCHEMA and header["evidence_revision"]==EVIDENCE and
          header["operator"]==ix.OPERATOR,"unsupported_version")
    check(all(header[k] is v for k,v in FLAGS.items()),"unsupported_scope")
    key=header["correlation_id"]
    check(type(key) is str and re.fullmatch(r"syn-ft25-[a-z0-9-]{1,32}",key),"unsupported_scope")
    required=capabilities(header["kind"])
    names=header["capabilities"]
    check(type(names) is list and all(type(c) is str for c in names)
          and len(names)==len(set(names)),"malformed")
    check(required<=set(names),"missing_constraint")
    check(set(names)==required and isinstance(offered,(set,frozenset))
          and required<=offered,"unsupported_capability")


@dataclass(frozen=True)
class Ticket:
    """Frozen host snapshot. Deliberately never serialized as a new runtime protocol."""
    header: str
    source: str
    binding: bytes
    version: str
    policy: str
    role: str
    model: str
    executable: str
    issued: int
    until: int
    opened: int
    end: int
    limit: int


@dataclass(frozen=True)
class Live:
    """Read within a host-held publication lock. Times use separate clock domains."""
    ticket: Ticket
    packet: bytes
    status: str
    epoch_seconds: int
    monotonic_ns: int


def current(header, ticket, live):
    check(type(ticket) is Ticket and type(live) is Live and type(live.ticket) is Ticket,"missing_constraint")
    check(type(live.status) is str,"malformed")
    if live.status in Refusal.reasons:
        raise Refusal(live.status)
    check(live.status=="active","unsupported_scope")
    check(all(positive(z) for z in (ticket.issued,ticket.until,ticket.opened,ticket.end,ticket.limit,
                                   live.epoch_seconds,live.monotonic_ns)),"malformed")
    check(0<ticket.until-ticket.issued<=proposal.LIFETIME and
          ticket.opened<ticket.limit<=ticket.end<=ticket.opened+1_800_000_000_000,"unsupported_scope")
    check(ticket.issued<=live.epoch_seconds<ticket.until,"expired")
    check(ticket.opened<=live.monotonic_ns,"stale")
    check(live.monotonic_ns<min(ticket.end,ticket.limit),"timeout")
    check(type(ticket.version) is str and ticket.version in proposal.VERSIONS,"unsupported_version")
    check(header["kind"] in proposal.VERSIONS[ticket.version],"unsupported_scope")
    check(all(hashed(z) for z in (ticket.header,ticket.source,ticket.policy,ticket.model,
                                  ticket.executable)),"missing_constraint")
    check(ticket.header==digest(binary(header)), "stale")
    binding=parse(ticket.binding)
    fields(binding,BINDING)
    fields(binding["scope"],SCOPE)
    check(all(positive(v) or (k=="canvas" and type(v) is int and v==0)
              for k,v in binding["scope"].items()),"unsupported_scope")
    check(binding["purpose"]=="knowledge" and ticket.role=="knowledge" and
          binding["runtime"]==RUNTIME and hashed(binding["source"]) and
          hashed(binding["permission"]),"unsupported_scope")
    # Check field types explicitly. In Python boolean and integer equality may alias.
    check(all(type(getattr(ticket,x)) is type(getattr(live.ticket,x))
              for x in Ticket.__dataclass_fields__) and ticket==live.ticket,"stale")
    packet=parse(live.packet)
    fields(packet,{"kind","format","edition","institution","documents","ids","manifest"})
    check(ticket.source==digest(binary(packet)),"stale")
    check(packet["kind"]==header["kind"] and packet["format"]==ix.CONTRACT,"unsupported_scope")
    check(type(packet["edition"]) is int and packet["edition"]==1,"unsupported_version")
    return packet


def cents(x):
    check(type(x) is str and re.fullmatch(r"(0|[1-9][0-9]*)\.[0-9]{2}",x),"unverified")
    return int(x.replace(".",""))


def recover(packet, projection, answer):
    proof=parse(projection.witness)
    kind=packet["kind"]
    books=[ix.table(raw) for raw in packet["documents"]]
    if kind=="direction":
        head=books[0][0]
        flag,amount,alternative=[head.index(name)+1 for name in (ix.SIGN,ix.AMOUNT,ix.SECOND)]
        selected=ix.column_evidence(packet["documents"][0],amount)
        other=ix.column_evidence(packet["documents"][0],alternative)
        check(selected["eligible"] and not other["eligible"] and len(answer["rows"])==selected["rows"],
              "unverified")
        return dict(flag=flag,amount=amount,alternative=alternative,contradictions=other["contradictions"])
    if kind=="issuer":
        positions=[answer["payer"],answer["receiver"],*answer["rivals"]]
        references=[books[d][n-1][books[d][0].index("跨簿键")] for d,n in positions]
        exclusions={tuple(e["position"]):e["basis"] for e in proof["excluded"]}
        check(len(set(map(tuple,positions)))==sum(len(book)-1 for book in books) and
              len(exclusions)==len(answer["rivals"]) and references[0]==references[1] and
              len(set(references[1:]))==len(references)-1,"unverified")
        return dict(references=references,basis=[exclusions[tuple(r)] for r in answer["rivals"]])
    opening=proof["opening"]
    principal=ix.minor(books[0][2][books[0][0].index(ix.AMOUNT)])
    lo,hi=map(cents,answer["joint"])
    check(0<=lo<=hi<=principal and proof["anchor"]==packet["ids"][0] and
          [t["id"] for t in answer["targets"]]==packet["ids"][1:],"unverified")
    return dict(anchor=proof["anchor"],opening=opening,principal=ix.money(principal),
                confirmed=ix.money(lo),unresolved=ix.money(hi-lo),
                remaining=[ix.money(principal-hi),ix.money(principal-lo)])


def reconstruct(packet):
    # The original operator, independent CSV decoder and frozen Rust verifier all run.
    check(digest(BINARY.read_bytes())==proposal.ENGINE,"unverified")
    projection=ix.investigate(packet)
    coverage=json.loads(projection.ledger)
    cells=validation.physical(packet,projection.sample,coverage)
    answer=validation.proposal(projection)
    result=dict(answer=answer,original=recover(packet,projection,answer),coverage=coverage,
                cells=cells,source=projection.packet,binding=projection.binding,
                witness=digest(projection.witness))
    check(parse(binary(result))==result and projection.packet==digest(binary(packet)),"unverified")
    return result


def inspect(side: bytes, offered: frozenset, ticket: Ticket, live: Callable[[],ContextManager[Live]]):
    """Pure business check. A live guard is required again at release. Never accepts an answer."""
    correlation=None
    try:
        header=parse(side)
        key=header.get("correlation_id")
        if type(key) is str and re.fullmatch(r"syn-ft25-[a-z0-9-]{1,32}",key):
            correlation=key
        supported(header,offered)
        check(callable(live),"missing_constraint")
        with live() as now:
            packet=current(header,ticket,now)
        proposal_only=reconstruct(packet)
        # A grant can be withdrawn while a long proof or tool runs. Re-open under
        # the publication lock, re-read the originals, and challenge them again.
        with live() as recheck:
            latest=current(header,ticket,recheck)
            check(recheck.epoch_seconds>=now.epoch_seconds and recheck.monotonic_ns>=now.monotonic_ns,
                  "stale")
            checked=reconstruct(latest)
            check(binary(proposal_only)==binary(checked),"unverified")
        with live() as release:
            supported(header,offered)
            check(current(header,ticket,release)==latest and release.epoch_seconds>=recheck.epoch_seconds and
                  release.monotonic_ns>=recheck.monotonic_ns,"stale")
            return dict(**checked,correlation_id=header["correlation_id"],proposed=False,delivered=False,
                        verified=True,adopted=False,**FLAGS)
        # A host context manager must never suppress a denied release.
        raise Refusal("error")
    except Refusal as error:
        reason=str(error) if str(error) in Refusal.reasons else "error"
    except ix.Withhold as error:
        # Interchange emits only literal refusal names, never input cell values.
        reason=str(error) if re.fullmatch("[a-z_]{1,48}",str(error)) else "error"
    except (TimeoutError,subprocess.TimeoutExpired):
        reason="timeout"
    except (ValueError,TypeError,KeyError,IndexError,OverflowError,RecursionError,AttributeError,UnboundLocalError):
        reason="unverified"
    except (OSError,subprocess.SubprocessError,RuntimeError):
        reason="error"
    return dict(answer=dict(status="withheld"),correlation_id=correlation,reason=reason,proposed=False,delivered=False,
                verified=False,adopted=False,**FLAGS)
