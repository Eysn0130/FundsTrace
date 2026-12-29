"""Original-to-API reconciliation for every statement, including withheld allocation questions."""
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256

from .. import chronology
from ..lifecycle import snapshot
from . import fresh
from .engine import require


def statement(raw):
    for number, line in enumerate(raw.decode("utf-8").splitlines()[1:], 2):
        stamp, owner, _, peer, _, direction, amount, currency, balance, _ = line.split(",")
        require(direction in ("进","出") and owner and currency, "unresolved ledger side")
        payer, payee = (owner,peer) if direction == "出" else (peer,owner)
        yield dict(physical=number, clock=chronology.original(stamp), amount=amount,
                   currency=currency, balance=balance or None, raw_self_account=owner,
                   raw_payer_account=payer, raw_payee_account=payee)


def describe(rows):
    totals = defaultdict(Decimal)
    for row in rows:
        amount = Decimal(row["amount"])
        require(amount.is_finite() and amount > 0 and format(amount,".2f") == row["amount"], "invalid amount")
        totals[row["currency"]] += amount
    return dict(physical_rows=len(rows), observed_sha256=fresh.digest(fresh.binary(rows)),
                totals={code:format(amount,".2f") for code,amount in totals.items()})


def reconcile(client, raw, source):
    """Anchor, prior balance posting, debits, missing values and source clock precision must all survive."""
    require(sha256(raw).hexdigest() == source.digest, "source changed")
    view = snapshot(client, source.case, clocks=True)
    expected = list(statement(raw))
    registered = source.records(client)
    require(len(expected) == len(registered) == view["count"] == len(view["rows"]), "changed row count")
    seen = set()
    observations = []
    for original, receipt in zip(expected, registered, strict=True):
        identity = receipt["flow_id"]
        position = receipt["source_row"]
        require(identity and identity not in seen and position == original["physical"]
                and receipt["disposition"] == "imported" and receipt["reason_code"] == "transaction_valid",
                "omitted or duplicate posting")
        seen.add(identity)
        movement = view["rows"][identity]
        require(not movement["mirror_peer_id"] and not movement["mirror_role"]
                and movement["sources"] == [dict(source_id=source.upload, source_row=position-1,
                                                  sha256=source.digest, source_available=True)],
                "unexpected fold or source")
        actual = {k:movement[k] for k in original if k != "physical"}
        actual["physical"] = position
        require(original == actual, "incorrect posting, source order, party or precision")
        observations.append(actual)
    require(seen == view["rows"].keys(), "foreign posting")
    measured = describe(observations)
    require(len(measured["totals"]) == len(view["amounts"]) and measured["totals"] == {
        amount["currency"]:amount["amount"] for amount in view["amounts"]}, "currency totals")
    return measured
