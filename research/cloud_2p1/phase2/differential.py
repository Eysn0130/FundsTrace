"""Score only after the Rust subprocess returns. The engine never sees keys or labels."""
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json

from .engine import evaluate, require
from .fixtures import carriers, inputs
from .freeze import HERE, checked
from .. import challenges, holdout, joint, mapping, oracle, pairing, tracing
from ..holdout import money


def direction(case, label):
    result = mapping.verify(case)
    require(result["choice"] == label, "disputed label")
    if label is None:
        return
    require(result["rows"] == list(range(2, len(case.rows) + 2)), "partial partition")
    totals = defaultdict(Decimal)
    for row in case.rows:
        totals[row[5]] += Decimal(row[1])
    chains = [{"currency": c["currency"], "owner_at": c["rows"][0], "physical": c["rows"]}
              for c in sorted(result["books"], key=lambda c: (c["account"], c["currency"]))]
    return dict(field=label, column=3, rows=len(case.rows), chains=chains,
                totals={key: format(n, ".2f") for key, n in totals.items()})


def issuer(case, label):
    result = pairing.check(case)
    rows = pairing.flatten(case)
    if isinstance(label, tuple):
        n, pairs, totals = label
        require(n == len(rows), "missing observation")
        exclude = []
    else:
        pairs = [label["positions"]] if label else []
        exclude = [dict(member=label["excluded"][0], row=label["excluded"][1],
                        column=12, basis="distinct_issuer_event")] if label else []
        totals = label["totals"] if label else None
    require(result["pairs"] == pairs, "reference disagreement")
    if totals is not None:
        require(pairing.project(case, pairs) == totals, "currency projection differs")
    elif any(not row.currency for _, _, row in rows):
        try:
            pairing.project(case, pairs)
        except ValueError:
            pass
        else:
            raise ValueError("unknown currency admitted")
    if not pairs:
        return
    require(result["exclusions"] == exclude, "excluded rival differs")
    positions = {(m, n): [int(m[4]), n] for m, n, _ in rows}
    picked = {r.flag: positions[m, n] for i, (m, n, r) in enumerate(rows) if i in pairs[0]}
    require(len(positions) == len(rows) == len(picked) + len(exclude), "rival coverage")
    exclusions = [dict(position=positions[e["member"], e["row"]], column=12, basis=e["basis"]) for e in exclude]
    (cur,) = totals
    return dict(payer=picked["借"], receiver=picked["贷"], amount=rows[0][2].amount,
                currency=cur, total=totals[cur], positions=len(rows), excluded=exclusions)


def window(case, label):
    result = tracing.trace(case)
    shares = label.get("shares") if isinstance(label, dict) else label
    require(result["shares"] == shares, "target shares differ")
    if result["status"] not in ("destination", "range"):
        return
    limits = joint.bound(case, result)["cents"]
    if isinstance(label, dict):
        require(result["draw"] == label["draw"] and limits == label["joint"], "joint bound")
    targets = []
    for i, (r, (peer, lo, hi)) in enumerate(zip(case.rows[1:], shares, strict=True), 4):
        require(peer == r.peer, "peer order")
        targets.append(dict(id=r.id, amount=money(r.amount), row=i, bounds=[money(lo), money(hi)]))
    return dict(kind=result["status"], anchor=case.rows[0].id, currency=case.currency,
                opening=money(case.opening), joint=list(map(money, limits)), targets=targets)


def compare():
    groups = checked()["groups"]
    receipt = json.loads((HERE.parent / "evidence.json").read_bytes())["evidence"]
    originals = dict(receipt["open_readers"], **{"import": receipt["columns"],
                      "pair": receipt["pair"], "trace": receipt["routes"]})
    labels = {"import": oracle.IMPORT, "pair": oracle.PAIR, "trace": oracle.TRACE,
              "direction": holdout.decks()[1], "issuer": challenges.issuer_deck()[1],
              "window": challenges.window_deck()[1]}
    outputs = {}
    for domain, questions in inputs().items():
        plan = groups[domain]
        require(sorted(questions) == plan["all"] == sorted(labels[domain]), "missing question")
        for key, question in questions.items():
            f = carriers(domain, question)
            result = evaluate(f.kind, f.originals(), ids=f.ids, manifest=f.manifest)
            expected = {"direction": direction, "issuer": issuer, "window": window}[f.kind](
                question, labels[domain][key])
            require((expected is None) == (key in plan["withheld"]), f"{domain}/{key} scope")
            require(result.get("proof") == expected, f"{domain}/{key} differential mismatch")
            prior = originals[domain][key]
            digests = [sha256(blob).hexdigest() for blob in f.bodies]
            if "unrepresented" in prior:
                require(result.get("reason") == "manifest", "unrepresentable input")
            else:
                require(digests == (prior["sources"] if f.kind == "issuer" else [prior["sha256"]]),
                        f"{domain}/{key} carrier changed")
            outputs.setdefault(domain, {})[key] = dict(result, sources=digests)
    return outputs


if __name__ == "__main__":
    print(json.dumps(compare(), sort_keys=True, separators=(",", ":")))
