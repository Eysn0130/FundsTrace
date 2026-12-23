"""The program's check of one payment and one receipt a model reads as one transfer.

The rules fold such a pair only when both ledgers close around it. Here one
closed ledger is enough, because the closed one accounts for every posting of
its account in the window the other posting can belong to. Everything else is
required of the originals: both ends name each other in their own cells, the
clocks run from payment to receipt, neither text speaks of another posting,
and no third posting of the amount could be either one's counterpart.

A model's agreement supplies none of these. ``competition`` lists what stands
against the pair and is the only list, for the question and the check alike.
"""
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import NamedTuple
import unicodedata

from ... import (account_identity, account_keys, balance_chain, counterparty, db, mirror_pairs, source_ledger,
                 table_import, transaction_time)
from . import claims, counterparty_numbers, registry

CLAIM = "PAIR-SAME-ASSESSED"
# Three calibrated paths. One ledger closed over the whole reach of a counterpart leaves the other posting no
# second partner, read or unread. Closed around the pair only, a partner booked days apart stays conceivable.
# Where neither closes, both books must write one serial that no other posting of the case writes.
REACH_PATH, NEAR_PATH, SERIAL_PATH = "closed_reach", "closed_around", "shared_serial"
VERSION = "pair-assessed-v1"
# A receipt booked later than this after its payment is not looked for: the three-day rule's own reach.
HORIZON = timedelta(days=3)

claims.register_kinds({"pair_posting_cells", "pair_named_ends", "pair_closed_ledger", "pair_no_other_posting",
                       "pair_clock_order", "pair_silent_texts", "pair_shared_serial"})
registry.register_reasons({
    "pair_shape_unsupported", "pair_cells_conflict", "pair_ends_unnamed", "pair_names_apart", "pair_order_unproved",
    "pair_text_objects", "pair_rival_open", "pair_ledger_open"}, kind="improvable")


class Refused(Exception):
    """The registered reason a condition does not hold."""


class Rival(NamedTuple):
    """One posting of the same amount beside the pair. ``why`` names what excludes it, or None."""
    flow_id: int
    account: str
    why: str | None


# Words that make a posting the return, the correction or somebody else's payment of another one.
_OTHER_EVENT = re.compile("退回|退款|退汇|冲正|冲账|撤销|撤消|抹账|更正|调账|失败|未入账|挂账|代付|代收|代发|代扣|代缴|委托|垫付|代理|代办|代转|第三方")


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                             separators=(",", ":")).encode()).hexdigest()


def _compact(text):
    return "".join(unicodedata.normalize("NFKC", text or "").split())


def _cells(cells, *roles):
    return [cell for cell in cells if any(role in cell["fields"] for role in roles)
            and cell["present"] and str(cell["value"] or "").strip()]


def _posting(row, record, original):
    """The registered posting, recomputed from its own original cells."""
    entry, cells, raw = original
    paying = row["self_account"] == row["payer_account"]
    way = "out" if paying else "in"
    book = source_ledger.validate(entry["ledger_evidence"])
    saved = book["row"]
    columns = table_import._candidates([heading or "" for _, heading, _ in raw], entry["parser_version"])
    values = [value or "" for _, _, value in raw]
    money = columns.get("amount") or columns.get("income_amt" if way == "in" else "expense_amt")
    if not money or len(money) != 1:
        raise Refused("pair_cells_conflict")
    amount, error = table_import._money(values[money[0]["index"]], money[0])
    balances = _cells(cells, "balance")
    # A balance the chain uses must be this row's own cell, under a heading that states a book balance.
    if (len(balances) != 1 or balances[0]["fields"] != ["balance"]
            or not balance_chain.eligible_heading(balances[0]["header"])):
        raise Refused("pair_cells_conflict")
    balance, balance_error = table_import._money(balances[0]["value"], columns.get("balance", [{"factor": 1}])[0])
    if (book["kind"] != "financial" or book.get("issues") or book["direction"] != way
            or book["reported_status"] not in {"unknown", "source_reported_success"}
            or error or amount is None or amount.copy_abs() != row["amount"] or Decimal(saved["amount"]) != row["amount"]
            or balance_error or balance is None or balance != row["balance"]
            or not row["currency"] or book["source_currency"] != row["currency"]
            or table_import._written_currency(values, columns) != row["currency"]
            or table_import._written_direction(values, columns) != way
            or transaction_time.clock(saved) != record.time):
        raise Refused("pair_cells_conflict")
    return way


def _named(case_id, cells, own, other):
    """The columns that write this row's own number and the other ledger's. Both must be written as such."""
    def written(*roles):
        return [(cell["column"], account_keys.spelling_key(cell["value"])) for cell in _cells(cells, *roles)
                if not account_keys.unusable_identifier(cell["value"])]

    ours, theirs = written("self_account", "self_card"), written("counter_account", "counter_card")
    if (not ours or not theirs or any(key not in own for _, key in ours)
            or any(key is None or key not in other for _, key in theirs)):
        raise Refused("pair_ends_unnamed")
    return tuple(column for column, _ in (*ours, *theirs))


def _span(pair, dated):
    low, high = mirror_pairs.proof_window((mirror_pairs._reach(row, dated), False) for row in pair)
    found = []
    for row in pair:
        offset = row["trade_time"] - mirror_pairs._clock(row)
        found.append((row["self_account"], row["currency"],
                      mirror_pairs._clamped(low, offset), mirror_pairs._clamped(high, offset)))
    return found


def _reach(pair, spans):
    """Each ledger's interval widened to wherever the other posting's counterpart could be booked in it."""
    (payer, payee), (pay, receive) = pair, spans
    return [(*pay[:2], min(pay[2], mirror_pairs._clamped(payer["trade_time"], -HORIZON)), pay[3]),
            (*receive[:2], receive[2], max(receive[3], mirror_pairs._clamped(payee["trade_time"], HORIZON)))]


def competition(case_id, pair):
    """Every other posting of this amount and direction in either ledger that could be a counterpart here.

    Only a posting naming somebody else is excluded, by its own number. One already paired elsewhere is not:
    that pair may be answered anew or withdrawn, and this conclusion would stand on it unseen. A blank,
    masked or conflicting other end excludes nothing."""
    rivals = []
    for row in pair:
        paying = row["self_account"] == row["payer_account"]
        side, other = ("payer", "payee") if paying else ("payee", "payer")
        rows = db.q_raw(f"""select f.id,f.{other}_account named,f.raw_{other}_account raw
            from {db.case_flows(case_id)} f where f.case_id=? and f.self_account=? and f.{side}_account=?
              and (f.currency=? or coalesce(f.currency,'')='') and f.amount=? and f.id<>?
              and (f.trade_time is null or f.trade_time between ? and ?) order by f.id""",
            [case_id, row["self_account"], row["self_account"], row["currency"], row["amount"], row["id"],
             mirror_pairs._clamped(row["trade_time"], -HORIZON), mirror_pairs._clamped(row["trade_time"], HORIZON)])
        for item in rows:
            unnamed = (not item["named"] or counterparty.is_placeholder(item["named"])
                       or account_keys.unusable_identifier(item["named"]) or account_keys.partial_number(item["named"]))
            why = "names_another" if not unnamed and item["named"] != row[other + "_account"] else None
            rivals.append(Rival(int(item["id"]), "payer" if paying else "payee", why))
    return tuple(rivals)


def _shared_serial(case_id, payer, payee):
    """One transaction number, written alike by both books and by no other posting of the case."""
    serial = mirror_pairs._plain_serial(payer)
    return bool(serial and serial == mirror_pairs._plain_serial(payee) and len(serial) >= 6
                and any(char.isdigit() for char in serial)
                and db.q_raw(f"select count(*) n from {db.case_flows(case_id)} where case_id=? and trade_no=?",
                             [case_id, serial])[0]["n"] == 2)


def _texts(payer, payee, found):
    if (found["reference_conflict"] or found["order_conflict"] or not mirror_pairs._silent(payer, payee)
            or any(_OTHER_EVENT.search(_compact(row.get("summary"))) for row in (payer, payee))):
        raise Refused("pair_text_objects")


def _check(case_id, group, target, records, originals):
    if (group.unpaired or group.apart or len(group.payers) != 1 or len(group.payees) != 1
            or group.dated or getattr(group.dated, "minute", None)):
        raise Refused("pair_shape_unsupported")
    [payer], [payee] = group.payers, group.payees
    pair, ids = (payer, payee), [payer["id"], payee["id"]]
    if (target != (payer["id"], payee["id"]) or mirror_pairs._rule_key(payer) != mirror_pairs._rule_key(payee)
            or payer["self_account"] == payee["self_account"] or payer["basis"] != payee["basis"]
            or any(set(ids).intersection(marked) for marked in mirror_pairs._reversals(case_id))
            or db.q_raw("""select 1 from event_members where case_id=? and flow_id in (select unnest(?::bigint[]))
                             and status in ('confirmed','conflict')
                           union all select 1 from same_side_group_members
                             where case_id=? and flow_id in (select unnest(?::bigint[])) limit 1""",
                        [case_id, ids, case_id, ids])):
        raise Refused("pair_shape_unsupported")
    found = group.find(*ids)
    if not found or found["judged"]:
        raise Refused("pair_shape_unsupported")

    by_id = {int(record.id): record for record in records}
    own = {key: counterparty_numbers.own_numbers(case_id, by_id[key], originals_only=True) for key in ids}
    places, ends = [], []
    for row, peer in ((payer, payee), (payee, payer)):
        entry, cells, _ = originals[row["id"]]
        _posting(row, by_id[row["id"]], originals[row["id"]])
        place = (entry["source_id"], int(entry["record_no"]))
        places.append(place)
        ends += [(*place, column) for column in _named(case_id, cells, own[row["id"]], own[peer["id"]])]
    # An account number shared by two holders can name either: the names must not contradict the numbers.
    for side in ("payer", "payee"):
        names = [{row[side + "_name"]} for row in db.q_raw(
            f"select {side}_name from effective_flows where case_id=? and id in (select unnest(?::bigint[]))",
            [case_id, ids]) if row[side + "_name"]]
        if len(names) == 2 and account_identity.names_apart(*names):
            raise Refused("pair_names_apart")
    if (mirror_pairs.posting_order(payer, payee, group.dated) != mirror_pairs.HOLDS
            or not mirror_pairs._may_meet(payer, payee, group.dated)):
        raise Refused("pair_order_unproved")
    _texts(payer, payee, found)

    rivals = competition(case_id, pair)
    if any(rival.why is None for rival in rivals):
        raise Refused("pair_rival_open")
    spans = _span(pair, group.dated)
    closed = [side for side, held in zip(("payer", "payee"), balance_chain.closed_by_time(case_id, spans)) if held]
    serial = _shared_serial(case_id, payer, payee)
    if not closed and not serial:
        raise Refused("pair_ledger_open")
    # Records the case could not read cannot break this: the closed ledger balances without them, and one of
    # the open ledger would leave this ledger's own posting as the only partner of the other all the same.
    reach = [side for side, held in zip(("payer", "payee"), balance_chain.closed_by_time(case_id, _reach(pair, spans)))
             if held and side in closed]
    path = REACH_PATH if reach else NEAR_PATH if closed else SERIAL_PATH

    scope = _digest([VERSION, case_id, ids, [list(rival) for rival in rivals], spans, closed, path, places, sorted(ends),
                     [entry[0]["sha256"] for entry in (originals[key] for key in ids)]])
    cited = tuple(places)
    facts = (claims.Fact("pair_posting_cells", cited, {"records": 2}, scope),
             claims.Fact("pair_named_ends", tuple(ends), {"cells": len(ends)}, scope),
             claims.Fact("pair_clock_order", cited, {"records": 2}, scope),
             claims.Fact("pair_silent_texts", cited, {"records": 2}, scope),
             claims.Fact("pair_closed_ledger", cited, {"ledgers": len(closed)}, scope) if closed else
             claims.Fact("pair_shared_serial", cited, {"records": 2}, scope))
    alone = claims.Fact("pair_no_other_posting", cited, {"rivals": len(rivals)}, scope)
    return facts, (claims.Exclusion("two:separate", facts[4]), claims.Exclusion("outside:rows", alone)), scope, path


def verify(case_id, group, target, records, originals):
    """Whether these two postings are one transfer, from the originals just reread. Never sees a vote."""
    try:
        facts, exclusions, scope, path = _check(case_id, group, target, records, originals)
    except Refused as refused:
        return claims.Verified("insufficient", CLAIM, reason=refused.args[0])
    return claims.Verified("supported", CLAIM, path=path, facts=facts, exclusions=exclusions, scope_digest=scope)
