"""The program's check of one payment and one receipt as one transfer, from the originals.

``prove`` needs no model and reads no remark. It holds only where both ledgers are whole ten days either way
(``app.ledger_sequences``) and nothing of the amount within them, booked or unread, here or in a third ledger,
is left without its own counterpart.

``verify`` checks what a model chose where one ledger alone is whole. That proves less: a return the other
ledger would have booked past its end is not seen. So its paths are calibrated each by itself, and none is open.

Both ask that the two ends name each other in their own cells, that the clocks run from payment to receipt, and
that neither ledger's balances show the amount missing once more. A model's agreement supplies none of these.
``competition`` lists what stands against the pair and is the only list, for the question and the check alike.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime, time, timedelta
from itertools import groupby
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import NamedTuple
import unicodedata

from ... import (account_identity, account_keys, balance_chain, counterparty, db, ledger_joinings, ledger_sequences,
                 mirror_pairs, principal_ledger, source_ledger, table_import, transaction_time, time_precision)
from . import claims, pair_books, registry, unread_postings

CLAIM = "PAIR-SAME-ASSESSED"
# The model's calibrated paths. The payer's ledger closed over the whole reach: the receipt has a payment, and
# there is one. The payee's: the payment has one receipt, if it was received at all.
PAYER_PATH, PAYEE_PATH = "closed_reach_payer", "closed_reach_payee"
# Booked more than TOLERANCE apart, proved as PAYER_PATH is: a unit of its own, since no such pair is known yet.
LATE_PATH = "closed_reach_payer_late"
# Both ledgers whole: the one path the program takes by itself (`prove`), and never the model's.
BOTH_PATH = "closed_both"
VERSION = "pair-assessed-v9"
# The three-day rule's own reach, in calendar days: a counterpart is not looked for beyond it.
HORIZON_DAYS = 3
# The same to the second, for how far a ledger must be whole: no longer than this lies between the two bookings.
HORIZON = timedelta(days=HORIZON_DAYS)
# What `prove` adds to HORIZON_DAYS: as far as a pending group reaches.
WIDER = mirror_pairs.PENDING_DAYS.days - HORIZON_DAYS
# Read past the interval on either side, for prints of one row and rows of one moment: so many rows, and so long.
BESIDE, BESIDE_DAYS = 50, timedelta(days=2)
# So many records of the ledgers around the pairs of one share of `prove_all` are held at once.
SHARE_ROWS = 120_000
# Records of one instant whose possible orders are tried.
TIED = 7

claims.register_kinds({"pair_posting_cells", "pair_named_ends", "pair_closed_ledger", "pair_no_other_posting",
                       "pair_clock_order", "pair_silent_texts"})
registry.register_reasons({
    "pair_shape_unsupported", "pair_cells_conflict", "pair_ends_unnamed", "pair_names_apart", "pair_order_unproved",
    "pair_clocks_apart", "pair_text_objects", "pair_rival_open", "pair_return_open",
    "pair_ledger_open", "pair_payee_open", "pair_ledger_short", "pair_unread_open"},
    kind="improvable")
registry.register_reasons({"pair_unread_unchecked"})


class Refused(Exception):
    """The registered reason a condition does not hold."""


class Rival(NamedTuple):
    """One posting of the same amount beside the pair. ``why`` names what excludes it, or None."""
    flow_id: int
    account: str
    why: str | None


# A name that is no holder's: an account money waits in, or one masked or unread in part.
# Or a bank's or a clearing house's own: what goes back, or is sent through one, is often booked under it.
_NO_HOLDER = re.compile("清算|过渡|暂收|暂付|挂账|待处理|待划转|内部户|备付金|应付|应收|[某×●○□?？]"
                        "|内部[账帐]|在途|归集|往[账帐]|来[账帐]|跨行|银行|支行|分行|营业部|信用社|信用合作|信用联社|农信|储蓄所|汇划|汇款|汇兑|退汇|退款|往来|专户"
                        "|结算|网联|银联|支付|财付通")
_HAN = re.compile("[一-鿿]")
# Words that make a posting the return, the correction or somebody else's payment of another one.
_OTHER_EVENT = re.compile(
    "退回|退款|退汇|退票|退还|返还|冲正|冲账|冲红|红冲|冲回|冲销|冲抵|撤销|撤消|撤回|抹账|更正|调账|失败|未入账|挂账"
    "|代付|代收|代发|代扣|代缴|代转|代理|代办|委托|垫付|第三方|refund|revers|chargeback|cancel|returned", re.I)
# Cells that write a holder, a bank or a number: such a word there is part of a name.
_NAMING = re.compile("(?:_name|_account|_card|_bank|_branch)$")
_NAMING_HEADING = re.compile("户名|姓名|行名|网点|机构|开户|柜员|(?:客户|对手|对方|商户|单位|公司|账户|银行)名称")


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                             separators=(",", ":")).encode()).hexdigest()


def _compact(text):
    return "".join(unicodedata.normalize("NFKC", text or "").split()).replace("帐", "账").replace("賬", "账")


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
    # A row that writes no currency was entered as CNY by the import's own rule, which held any foreign sign.
    written = table_import._written_currency(values, columns)
    if (book["kind"] != "financial" or book.get("issues") or book["direction"] != way
            or book["reported_status"] not in {"unknown", "source_reported_success"}
            or error or amount is None or amount.copy_abs() != row["amount"] or Decimal(saved["amount"]) != row["amount"]
            or balance_error or balance is None or balance != row["balance"]
            or not row["currency"] or book["source_currency"] != written
            or (written or "CNY") != row["currency"]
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


def _days(row, margin=0):
    """The calendar days, as whole days, on which the other booking of `row`'s transfer can be dated."""
    day, reach = row["trade_time"].date(), timedelta(days=HORIZON_DAYS + margin)
    return (datetime.combine(mirror_pairs._shift(day, -reach), time.min),
            datetime.combine(mirror_pairs._shift(day, reach), time.max))


def _on_clock_of(row, stamp, other):
    """`stamp`, a time of `other`'s ledger, as `row`'s ledger writes it: the two may state different offsets."""
    return mirror_pairs._clamped(stamp, (row["trade_time"] - mirror_pairs._clock(row))
                                 - (other["trade_time"] - mirror_pairs._clock(other)))


def _reach(pair, spans):
    """Each ledger's interval widened to wherever the other posting's counterpart could be booked in it, and the
    payee's up to the receipt: that may be a payment of its own, sent back."""
    (payer, payee), (pay, receive) = pair, spans
    since = mirror_pairs._clamped(payee["trade_time"], -HORIZON)
    return [(*pay[:2], min(pay[2], _days(payer)[0], _on_clock_of(payer, since, payee)), pay[3]),
            (*receive[:2], receive[2], max(receive[3], _days(payee)[1])),
            (*receive[:2], since, payee["trade_time"] - timedelta(microseconds=1))]


def _to_neighbours(spans, ledgers):
    """Each interval widened up to, and without, the nearest records outside it: those whose balances prove it
    closed. A payment and its return missing between them leave the balances closed, so what another ledger
    books there must be found in this one, however long after the pair the next record stands."""
    found, instant = [], timedelta(microseconds=1)
    for account, currency, low, high in spans:
        stamps = [item["trade_time"] for item in ledgers[account]
                  if item["currency"] == currency and item["trade_time"] is not None]
        low = max((stamp for stamp in stamps if stamp < low), default=low - instant) + instant
        high = min((stamp for stamp in stamps if stamp > high), default=high + instant) - instant
        found.append((account, currency, low, high))
    return found


def _paying(row):
    return row["self_account"] == row["payer_account"]


def _own_names(rows):
    """The names a ledger writes for itself."""
    return {name for row in rows if (name := row["payer_name"] if _paying(row) else row["payee_name"])}


def _known_as(ledgers, account):
    """Every name `account`'s holder is written under: by its own ledger, and beside its number by any other. None
    can be told where another ledger writes its own holder's name there and `account`'s does not bear it out."""
    own, others, writers = _own_names(ledgers.get(account, ())), set(), defaultdict(set)
    rows = [row for ledger in ledgers.values() for row in ledger if row["self_account"] != account]
    for row in rows:
        writers[row["self_account"]].update(_own_names([row]))
    for row in rows:
        for end in ("payer", "payee"):
            if row[end + "_account"] == account and (name := row[end + "_name"]):
                if name in writers[row["self_account"]] and name not in own:
                    return set()
                others.add(name)
    return own | others


def _within(short, long):
    """Whether `short` is `long` with characters left out, wherever they stood."""
    rest = iter(long)
    return all(character in rest for character in short)


def _strangers(left, right):
    """Whether no name of one side can be the other's, however it was cut short, transcribed or left unsettled.
    One wrong character cannot be told from another holder."""
    if not account_identity.names_apart(left, right) or any(
            counterparty.is_placeholder(name, name=True) or _NO_HOLDER.search(name) for name in (*left, *right)):
        return False
    ours, theirs = ([account_identity.holder(name)[0] for name in side] for side in (left, right))
    return not any(_within(one, other) or _within(other, one) or sorted(one) == sorted(other)
                   or bool(_HAN.search(one)) != bool(_HAN.search(other)) for one in ours for other in theirs)


def _through(ledgers, pair):
    """{(own account, the other end's number)} that move this amount both in and out within the wider reach: as an
    account the money passes through does, whatever name it bears. One payment on, or one from somebody, does not."""
    ways, amount = defaultdict(set), pair[0]["amount"]
    low, high = min(_days(row, WIDER)[0] for row in pair), max(_days(row, WIDER)[1] for row in pair)
    for item in (item for ledger in ledgers.values() for item in ledger):
        if item["amount"] == amount and (item["trade_time"] is None or low <= item["trade_time"] <= high):
            paying = _paying(item)
            ways[item["self_account"], item["payee_account" if paying else "payer_account"]].add(paying)
    return {ends for ends, seen in ways.items() if len(seen) == 2}


def _naming_others(read, found, through=frozenset()):
    """Which records name somebody else than the peer: by a complete number, as written, whose holder (written
    beside it, or by that number's own ledger in this case) cannot be the peer (`_strangers`). A number alone does
    not: it may be the peer's other card. Nor does a name where the number is one the money passes `through`, unless
    it has a ledger of its own here. found: [(record, its other side, the peer's number, the peer's names)]."""
    holders = read.case.names if found else {}
    return [all(number and not counterparty.is_placeholder(number) and not account_keys.unusable_identifier(number)
                and not account_keys.partial_number(number)
                for number in (item[other + "_account"], item[f"raw_{other}_account"]))
            and item[other + "_account"] != peer
            and (item[other + "_account"] in holders or (item.get("self_account"), item[other + "_account"]) not in through)
            and _strangers({name for name in {item[other + "_name"], *holders.get(item[other + "_account"], ())} if name},
                           {name for name in names if name})
            for item, other, peer, names in found]


def _booked_elsewhere(read, ledgers, pair, rows, numbers):
    """Whether every row the case could not enter, as (own numbers, all it writes), belongs to a ledger of somebody
    who is neither end here, and writes neither's number (`numbers`: all known of both) nor name anywhere: every
    number of its own has a ledger in this case, under names that cannot be either's."""
    def bare(text):
        return "".join(filter(str.isalnum, unicodedata.normalize("NFKC", text))).casefold()

    accounts, asked = {row["self_account"] for row in pair}, []
    known, ours = {account: _known_as(ledgers, account) for account in accounts}, {*map(bare, {*accounts, *numbers})}
    ours |= {bare(name) for names in known.values() for name in names} - {""}
    for own, line in set(rows):
        line = bare(line)
        if not own or any(text in line for text in ours):
            return False
        asked += [({"end_account": number, "raw_end_account": number, "end_name": ""}, "end", account, known[account])
                  for number in own for account in accounts]
    return all(_naming_others(read, asked))


def _perhaps_in(currency, item):
    """Whether this row's money may be in this currency: a currency nobody can read may be any."""
    return item["currency"] == currency or principal_ledger.unknown_currency(item["currency"])


def _paid_before(read, ledgers, payer, payee):
    """Whether the payee's ledger books this amount going out, perhaps to the payer, as far before the receipt as a
    pending group reaches: the receipt may be that payment sent back, whatever the payer's ledger answers."""
    out = [item for item in ledgers[payee["self_account"]] if item["amount"] == payee["amount"] and _paying(item)
           and _perhaps_in(payee["currency"], item)
           and (item["trade_time"] is None or _days(payee, WIDER)[0] <= item["trade_time"] <= payee["trade_time"])]
    names = _known_as(ledgers, payer["self_account"])
    return not all(_naming_others(read, [(item, "payee", payer["self_account"], names) for item in out],
                                  _through(ledgers, (payer, payee))))


def _as_written(stamp):
    """The time a row can stand for: a midnight may write a day only, and no seconds a minute only."""
    if stamp.time() == time.min:
        return stamp, datetime.combine(stamp.date(), time.max)
    return stamp, stamp + timedelta(seconds=59) if not (stamp.second or stamp.microsecond) else stamp


def _sent_again(ledgers, payer, payee):
    """Whether this amount may have gone twice and come back once, whoever the rows name: the payer paid it out once
    more beside the receipt and took it in again after its payment, or the payee took it in once more beside the
    payment and had paid it out before its receipt. The receipt may then be the other payment's, or a return."""
    def moved(row, paying, low, high):
        for item in ledgers[row["self_account"]]:
            if (item["id"] != row["id"] and item["amount"] == row["amount"] and _paying(item) == paying
                    and _perhaps_in(row["currency"], item)):
                first, last = _as_written(item["trade_time"]) if item["trade_time"] else (low, high)
                if first <= high and last >= low:
                    return True
        return False

    def beside(row, other):
        first, last = _as_written(other["trade_time"])
        return (_on_clock_of(row, mirror_pairs._clamped(first, -mirror_pairs.TOLERANCE), other),
                _on_clock_of(row, mirror_pairs._clamped(last, mirror_pairs.TOLERANCE), other))

    return (moved(payer, True, *beside(payer, payee))
            and moved(payer, False, payer["trade_time"], _days(payer, WIDER)[1])
            or moved(payee, False, *beside(payee, payer))
            and moved(payee, True, _days(payee, WIDER)[0], _as_written(payee["trade_time"])[1]))


def _unanswered(read, ledgers, pair, row, low, high):
    """Whether another ledger books this amount going back, between these times, and `row`'s own does not: with
    its first way missing too, the balances would still close. The two clocks may stand TOLERANCE apart, and such
    a row often leaves its other end blank, or its time, which answers to nothing. A third ledger must name this
    account.

    One transfer back stands on the same side of the pair in both ledgers. Booked before the receipt in one and
    after the payment in the other, it is two: each ledger's own payment, sent back to it. In one second with the pair it can be either."""
    [far] = [entry for entry in pair if entry["id"] != row["id"]]

    def side(item, beside):
        return (item["trade_time"] > beside["trade_time"]) - (item["trade_time"] < beside["trade_time"])

    paying, reach = _paying(row), mirror_pairs.TOLERANCE
    other = "payee" if paying else "payer"

    def moved(ledger, way, low, high):
        return sorted((item for item in ledger if item["amount"] == row["amount"] and _paying(item) == way
                       and _perhaps_in(row["currency"], item)
                       and (item["trade_time"] is None or low <= item["trade_time"] <= high)),
                      key=lambda item: item["trade_time"] or datetime.max)

    own = ledgers[row["self_account"]]
    third = [item for item in ledgers.get(None, ()) if item[other + "_account"] == row["self_account"]]
    back = moved([*ledgers[row[other + "_account"]], *third], paying, low - reach, high + reach)
    here = [item for item in moved(own, not paying, low - 2 * reach, high + 2 * reach) if item["trade_time"]]
    names, through = _known_as(ledgers, row["self_account"]), _through(ledgers, pair)
    # A row of this ledger answers for the ledger that books the return unless it writes another complete number
    # without a name that ledger goes by.
    writers, known = {item["self_account"] for item in back}, {}
    for writer in writers:
        books = {**ledgers, writer: ledgers.get(writer) or [entry for entry in ledgers.get(None, ())
                                                            if entry["self_account"] == writer]}
        known[writer] = _known_as(books, writer)
    end = "payer" if paying else "payee"
    apart = {(mine["id"], writer) for writer in writers for mine in here
             if (number := mine[end + "_account"]) and number != writer and not counterparty.is_placeholder(number)
             and not account_keys.unusable_identifier(number) and not account_keys.partial_number(number)
             and mine[end + "_name"] not in known[writer] - {None, ""}}
    for item, elsewhere in zip(back, _naming_others(
            read, [(item, other, row["self_account"], names) for item in back], through)):
        if elsewhere:
            continue
        answer = item["trade_time"] and next((mine for mine in here if (mine["id"], item["self_account"]) not in apart
                       and abs(mine["trade_time"] - item["trade_time"]) <= reach
                       and (mine["trade_time_utc"] is None) == (item["trade_time_utc"] is None)
                       and (item["self_account"] != far["self_account"] or side(mine, row) == side(item, far) != 0)), None)
        if not answer:
            return True
        here.remove(answer)
    return False


def _claimed(ledgers, pair, margin=0):
    """Whether a third ledger books this amount as received from the payer or paid to the payee, and that ledger has
    no row of its own for it: this very payment, or this very receipt, may be the one it means."""
    for row in pair:
        end, other = ("payer", "payee") if _paying(row) else ("payee", "payer")
        low, high = _days(row, margin)
        own = [item for item in ledgers[row["self_account"]] if item["id"] != row["id"] and item["trade_time"]
               and item["amount"] == row["amount"] and _paying(item) == _paying(row)]
        for item in sorted(ledgers.get(None, ()), key=lambda item: (item["trade_time"] or datetime.max, item["id"])):
            if (item[end + "_account"] != row["self_account"] or item["amount"] != row["amount"]
                    or not _perhaps_in(row["currency"], item)
                    or item["trade_time"] and not low <= item["trade_time"] <= high):
                continue
            answer = item["trade_time"] and next((
                mine for mine in own if mine[other + "_account"] == item["self_account"]
                and (mine["trade_time_utc"] is None) == (item["trade_time_utc"] is None)
                and abs(mine["trade_time"] - item["trade_time"]) <= mirror_pairs.TOLERANCE), None)
            if not answer:
                return True
            own.remove(answer)
    return False


def _whole(read, pair, spans):
    """Whether both ledgers are whole over their intervals: every row has one place after another by the balances,
    whichever way they are joined, both rows of the pair stand, and whatever another ledger books to or from them
    is there. The two rows answer for each other and for nothing else."""
    timelines, intervals, undated, withheld, reach = read.index({span[:2] for span in spans})
    ids = tuple(row["id"] for row in pair)
    for row, (account, currency, low, high) in zip(pair, spans):
        key = account, currency
        clocks, ordered = timelines.get(key, ([], []))
        first, last = bisect_left(clocks, low), bisect_right(clocks, high)
        if key in undated or first == 0 or last == len(clocks):
            return False
        rows = ordered[min(max(0, first - BESIDE), bisect_left(clocks, mirror_pairs._clamped(low, -BESIDE_DAYS))):
                       max(last + BESIDE, bisect_right(clocks, mirror_pairs._clamped(high, BESIDE_DAYS)))]
        if any(item["id"] in withheld for item in rows):
            return False
        ledger = ledger_sequences.rebuild([
            ledger_sequences.Row(item["id"], *reach(item), () if item["payer_account"] == item["payee_account"]
                                 else (-item["amount"],) if _paying(item) else (item["amount"],), item["balance"])
            for item in rows])
        # From after the row before to before the row after, as each may have been written: a second, a minute.
        after, before = reach(ordered[first - 1])[1], reach(ordered[last])[0]
        if (after >= before or not ledger_joinings.joinings(
                    ledger, after + timedelta(microseconds=1), before - timedelta(microseconds=1)).closed
                or not ledger_joinings.joinings_of(ledger, row["id"]).closed
                or balance_chain._missing_movements(key, low, high, rows, intervals, ids)):
            return False
    return True


def competition(read, pair, margin=0):
    """Every other posting of this amount and direction in either ledger that could be a counterpart here.

    Only a posting that names somebody else is excluded (`_naming_others`). One already paired elsewhere is not:
    that pair may be answered anew or withdrawn, and this conclusion would stand on it unseen."""
    ledgers, rivals = read.ledgers(pair), []
    for row in pair:
        paying = _paying(row)
        side, other = ("payer", "payee") if paying else ("payee", "payer")
        (low, high), (wide_low, wide_high) = _days(row, margin), _days(row, margin + 1)
        for item in ledgers[row["self_account"]]:
            stamp = item["trade_time"]
            if (item["id"] != row["id"] and item[side + "_account"] == row["self_account"]
                    and _perhaps_in(row["currency"], item) and item["amount"] == row["amount"]
                    and (stamp is None or low <= stamp <= high
                         # One written in UTC and one in local time can be a day further apart.
                         or (item["trade_time_utc"] is None) != (row["trade_time_utc"] is None)
                         and wide_low <= stamp <= wide_high)):
                rivals.append((item, row, side, other))
    rivals.sort(key=lambda found: (found[2] == "payee", found[0]["id"]))
    names = {row["id"]: _known_as(ledgers, row["payee_account" if _paying(row) else "payer_account"]) for row in pair}
    asked = [(item, other, row[other + "_account"], names[row["id"]]) for item, row, _, other in rivals]
    return tuple(Rival(int(item["id"]), side, "names_another" if elsewhere else None)
                 for (item, _, side, _), elsewhere in zip(rivals, _naming_others(read, asked, _through(ledgers, pair))))


def _orders(tied):
    """{(balance before, balance after)} of every order in which records of one instant chain. None: no telling."""
    if any(item["balance"] is None for item in tied) or len(tied) > TIED:
        return None
    found = set()

    def follow(left, start, now):
        if not left:
            found.add((start, now))
        for index, item in enumerate(left):
            if now is None or now + item["moved"] == item["balance"]:
                follow(left[:index] + left[index + 1:],
                       item["balance"] - item["moved"] if now is None else start, item["balance"])

    follow(tied, None, None)
    return found or None


def _short_of_amount(case_id, ledger, row, explained=0):
    """Whether this ledger's own balances may miss this very movement more than `explained` times within the reach
    of a counterpart."""
    low, high = _days(row)
    own = sorted(({**item, "bare": item["trade_time_utc"] is None,
                   "moved": -item["amount"] if _paying(item) else item["amount"]}
                  for item in ledger
                  if item["currency"] == row["currency"] and item["trade_time"] is not None),
                 key=lambda item: (item["trade_time"], item["id"]))
    stamps = [item["trade_time"] for item in own]
    low = max((stamp for stamp in stamps if stamp < low), default=low)
    high = min((stamp for stamp in stamps if stamp > high), default=high)
    rows = [item for item in own if low <= item["trade_time"] <= high]
    if len({item["bare"] for item in rows}) > 1:
        return True  # Two time bases in one ledger: its order is not known.
    if time_precision.whole_minutes(case_id, {item["id"]: item["trade_time"] for item in rows}):
        return True  # Nor where a record of a day or a minute stands among those to the second.
    step = -row["amount"] if row["self_account"] == row["payer_account"] else row["amount"]
    last, moved, missing = None, Decimal(0), 0
    for _, tied in groupby(rows, key=lambda item: item["trade_time"]):
        tied = list(tied)
        if all(item["balance"] is None for item in tied):
            moved += sum(item["moved"] for item in tied)
            continue
        orders = _orders(tied)
        if orders is None:
            return True
        found = [divmod(start - before - moved, step) for before in last or () for start, _ in orders]
        missing += max((int(times) for times, rest in found if rest == 0 and times >= 1), default=0)
        if missing > explained:
            return True
        last, moved = {end for _, end in orders}, Decimal(0)
    return False


def _texts(payer, payee, found, originals, remarks):
    """No declared reference of either row contradicts the other's and, where `remarks` count, no text of either,
    in a mapped column or not, speaks of a return, a correction or a third party."""
    if found["reference_conflict"]:
        raise Refused("pair_text_objects")
    if not remarks:
        return
    cells = [cell for row in (payer, payee) for cell in originals[row["id"]][1] if cell["present"]
             and not any(_NAMING.search(field) for field in cell["fields"])
             and (cell["fields"] or not _NAMING_HEADING.search(_compact(cell["header"])))]
    if (found["order_conflict"] or not mirror_pairs._silent(payer, payee)
            or any(_OTHER_EVENT.search(_compact(str(cell["value"] or ""))) for cell in cells)):
        raise Refused("pair_text_objects")


def _unread_days(pair, margin=0):
    days = [row["trade_time"].date() for row in pair]
    reach = timedelta(days=HORIZON_DAYS + margin + 1)
    return mirror_pairs._shift(min(days), -reach), mirror_pairs._shift(max(days), reach)


def prepare(case_id, group):
    """Read the case's unread rows ahead of the check, outside db._lock."""
    if len(group.payers) == len(group.payees) == 1:
        try:
            unread_postings.readings(case_id)
        except unread_postings.Unread:
            pass  # The check meets it again and names it.


def _both(read, ledgers, pair, spans, apart, standing):
    """What `prove` asks beyond `_check`: both ledgers whole as far as a pending group reaches, no other row of the
    amount between them left open, no return unanswered."""
    if apart:
        raise Refused("pair_clocks_apart")
    if standing:
        raise Refused("pair_rival_open")
    days = [_days(row, WIDER) for row in pair]
    wide = _to_neighbours([(*span[:2], min(span[2], low), max(span[3], high)) for span, (low, high) in zip(spans, days)],
                          ledgers)
    if any(_unanswered(read, ledgers, pair, row, *span[2:]) for row, span in zip(pair, wide)):
        raise Refused("pair_return_open")
    if not _whole(read, pair, wide):
        raise Refused("pair_ledger_open")


def _either(read, ledgers, pair, spans, apart, standing):
    """(the ledgers closed around the pair, those closed over a counterpart's whole reach, the path): the second is needed."""
    payer, payee = pair
    # Around the pair, then over the whole reach of a counterpart: one read of the two ledgers.
    # The two rows stand for each other here, however far apart, and for no other row.
    spanned = _to_neighbours([*spans, *_reach(pair, spans)], ledgers)
    chained = balance_chain.closed_by_time(read.case_id, spanned, named_pairs=[(payer["id"], payee["id"])] * 3,
                                           index=read.index({span[:2] for span in spanned}))
    held = [whole and not _unanswered(read, ledgers, pair, row, *span[2:])
            for whole, span, row in zip(chained, spanned, (*pair, *pair, payee))]
    closed = [side for side, near in zip(("payer", "payee"), held[:2]) if near]
    reach = [side for side, far in zip(("payer", "payee"), held[2:4]) if far and side in closed]
    if not closed:
        raise Refused("pair_ledger_open")
    # `backwards`: the payer's ledger is whole from three days before the receipt to past it, with this one payment
    # for it, and the payee's from as far back up to it, with no other receipt this payment could have. So the
    # receipt has a payment and this is the only one; were a later one its own, this one's receipt would be there.
    backwards = "payer" in reach and held[4]
    if apart and not backwards:
        raise Refused("pair_clocks_apart")
    if standing and not backwards:
        raise Refused("pair_rival_open")
    # Each later payment the payer books may have its receipt missing from the payee's.
    if (_short_of_amount(read.case_id, ledgers[payer["self_account"]], payer)
            or _short_of_amount(read.case_id, ledgers[payee["self_account"]], payee, len(standing))):
        raise Refused("pair_ledger_short")
    if not held[4]:
        raise Refused("pair_payee_open")
    # Closed around the two rows only, a ledger cut short can hide the payment this receipt is really of.
    if not reach:
        raise Refused("pair_ledger_open")
    return closed, reach, (LATE_PATH if apart else PAYER_PATH if "payer" in reach else PAYEE_PATH)


def _check(read, group, target, records, originals, program):
    case_id = read.case_id
    if (group.unpaired or group.apart or len(group.payers) != 1 or len(group.payees) != 1
            or group.dated or getattr(group.dated, "minute", None)):
        raise Refused("pair_shape_unsupported")
    [payer], [payee] = group.payers, group.payees
    pair, ids = (payer, payee), [payer["id"], payee["id"]]
    if (target != (payer["id"], payee["id"]) or mirror_pairs._rule_key(payer) != mirror_pairs._rule_key(payee)
            or payer["self_account"] == payee["self_account"] or payer["basis"] != payee["basis"]
            or not _paying(payer) or _paying(payee)
            or any(set(ids).intersection(marked) for marked in read.case.reversals)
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
    own = {key: read.case.own_numbers(by_id[key]) for key in ids}
    places, ends = [], []
    for row, peer in ((payer, payee), (payee, payer)):
        entry, cells, _ = originals[row["id"]]
        _posting(row, by_id[row["id"]], originals[row["id"]])
        place = (entry["source_id"], int(entry["record_no"]))
        places.append(place)
        ends += [(*place, column) for column in _named(case_id, cells, own[row["id"]], own[peer["id"]])]
    # An account number shared by two holders can name either: the names must not contradict the numbers.
    ledgers = read.ledgers(pair)
    booked = [item for rows in ledgers.values() for item in rows if item["id"] in ids]
    for side in ("payer", "payee"):
        names = [{item[side + "_name"]} for item in booked if item[side + "_name"]]
        if len(names) == 2 and account_identity.names_apart(*names):
            raise Refused("pair_names_apart")
    if mirror_pairs.posting_order(payer, payee, group.dated) != mirror_pairs.HOLDS:
        raise Refused("pair_order_unproved")
    # Booked further apart than TOLERANCE it may be one late transfer. Only a payer's ledger whole that far tells.
    apart = not mirror_pairs._may_meet(payer, payee, group.dated)
    if apart and mirror_pairs._clock(payee) - mirror_pairs._clock(payer) > HORIZON:
        raise Refused("pair_clocks_apart")
    _texts(payer, payee, found, originals, not program)

    rivals = competition(read, pair, WIDER if program else 0)
    # A payment booked after the receipt is not its own, unless the ledgers' clocks stand apart. Then the receipt
    # of the earlier payment, the one asked about, would stand before this one: see `backwards` below.
    latest = _on_clock_of(payer, mirror_pairs._clamped(payee["trade_time"], mirror_pairs.TOLERANCE), payee)
    after = {item["id"] for item in ledgers[payer["self_account"]]
             if item["trade_time"] is not None and item["trade_time"] > latest
             and (item["trade_time_utc"] is None) == (payer["trade_time_utc"] is None)}
    standing = [rival for rival in rivals if rival.why is None]
    if any(rival.account != "payer" or rival.flow_id not in after for rival in standing):
        raise Refused("pair_rival_open")
    # A return this ledger does not book is another payment's, sent back: this receipt may be it, or this payment
    # may have come back. Looked for as far as a counterpart is; where both ledgers lack one, each of the two may
    # be its own transfer sent back, and that is looked for as far as a pending group reaches.
    if (any(_unanswered(read, ledgers, pair, row, *_days(row)) for row in pair)
            or all(_unanswered(read, ledgers, pair, row, *_days(row, WIDER))
                   for row in pair)):
        raise Refused("pair_return_open")
    if _paid_before(read, ledgers, payer, payee):
        raise Refused("pair_return_open")
    if _sent_again(ledgers, payer, payee):
        raise Refused("pair_rival_open")
    if _claimed(ledgers, pair, WIDER if program else 0):
        raise Refused("pair_rival_open")
    spans = _span(pair, group.dated)
    if program:
        closed = reach = ["payer", "payee"]
        _both(read, ledgers, pair, spans, apart, standing)
        path = BOTH_PATH
    else:
        closed, reach, path = _either(read, ledgers, pair, spans, apart, standing)
    try:
        unread = unread_postings.open_rows(read.case.unread, payer["amount"], *_unread_days(pair, WIDER if program else 0))
        if not _booked_elsewhere(read, ledgers, pair, unread, set().union(*own.values())):
            raise Refused("pair_unread_open")
    except unread_postings.Unread:
        raise Refused("pair_unread_unchecked") from None

    scope = _digest([VERSION, case_id, ids, program, [list(rival) for rival in rivals], spans, closed, reach, path,
                     places, sorted(ends),
                     [entry[0]["sha256"] for entry in (originals[key] for key in ids)]])
    cited = tuple(places)
    facts = (claims.Fact("pair_posting_cells", cited, {"records": 2}, scope),
             claims.Fact("pair_named_ends", tuple(ends), {"cells": len(ends)}, scope),
             claims.Fact("pair_clock_order", cited, {"records": 2}, scope),
             claims.Fact("pair_closed_ledger", cited, {"ledgers": len(closed)}, scope))
    alone = claims.Fact("pair_no_other_posting", cited, {"rivals": len(rivals)}, scope)
    if not program:
        facts += (claims.Fact("pair_silent_texts", cited, {"records": 2}, scope),)
    return facts, (claims.Exclusion("two:separate", facts[3]), claims.Exclusion("outside:rows", alone)), scope, path


def verify(case_id, group, target, records, originals, *, program=False, read=None):
    """Whether these two postings are one transfer, from the originals just reread. Never sees a vote. A pair whose
    texts speak of a return, a correction or a third party stays open, but for `program` (`prove`). ``read``: the
    `pair_books.Books` of several pairs, this one among them."""
    if read is None:
        read = pair_books.Books(pair_books.Case(case_id, [target]), [target])
    try:
        facts, exclusions, scope, path = _check(read, group, target, records, originals, program)
    except Refused as refused:
        return claims.Verified("insufficient", CLAIM, reason=refused.args[0])
    return claims.Verified("supported", CLAIM, path=path, facts=facts, exclusions=exclusions, scope_digest=scope)


def prove(case_id, payer_id, payee_id):
    """Whether any two postings of the case are one transfer, with no model and no question asked: from times,
    amounts, balances and the accounts each row writes, never a remark. Only `BOTH_PATH` is ever answered. Only
    reads. Call it outside db._lock; whoever writes on it proves it again under the lock and compares."""
    [(_, held)] = prove_all(case_id, [(payer_id, payee_id)])
    return held


def prove_all(case_id, pairs):
    """((payer id, payee id), what `prove` answers of them) of many pairs, in an order of its own: pairs around the
    same ledgers are read together, and none of them is answered when the case changes meanwhile. Answers already
    given are not taken back."""
    pairs, case = sorted(set(pairs)), None
    for some in _shares(case_id, pairs):
        revision = _standing(case_id)
        if case is None or case.revision != revision:
            case = pair_books.Case(case_id, pairs, revision)
        read = pair_books.Books(case, some)
        found = [(pair, _proved(read, pair)) for pair in some]
        # Several reads made these answers. Only an unchanged case makes them one.
        if _standing(case_id) != revision:
            found = [(pair, _insufficient("pair_unread_unchecked")) for pair, _ in found]
        yield from found


def _standing(case_id):
    """What these reads stand on: the scope of a model proof, and the answers a user gave, which that scope leaves
    out so that one answer does not undo every proof."""
    [answers] = db.q_raw("select max(seq) last,count(*) n from mirror_decisions where case_id=?", [case_id])
    return mirror_pairs._model_revision(case_id), answers["last"], answers["n"]


def _shares(case_id, pairs):
    """The pairs in shares whose ledgers hold about SHARE_ROWS records, those around one ledger side by side."""
    if len(pairs) < 2:
        return [pairs] if pairs else []
    of = {flow_id: row["self_account"] for flow_id, row in mirror_pairs._member_rows(
        case_id, {flow_id for pair in pairs for flow_id in pair}).items()}
    sizes = {row["self_account"]: row["n"] for row in db.q_raw(
        f"select self_account,count(*) n from {db.case_flows(case_id)} where case_id=? group by 1", [case_id])}
    ends = {pair: sorted({of.get(flow_id) for flow_id in pair} - {None}, key=lambda own: (-sizes.get(own, 0), own))
            for pair in pairs}
    shares, held = [], set()
    for pair in sorted(pairs, key=lambda pair: (ends[pair], pair)):
        if not shares or sum(sizes.get(own, 0) for own in held | {*ends[pair]}) > SHARE_ROWS and not held.issuperset(ends[pair]):
            shares.append([])
            held = set()
        shares[-1].append(pair)
        held |= {*ends[pair]}
    return shares


def _insufficient(reason):
    return claims.Verified("insufficient", CLAIM, reason=reason)


def _proved(read, pair):
    group = read.group(pair)
    if len(group.payers) != 1 or len(group.payees) != 1:
        return _insufficient("pair_shape_unsupported")
    records = read.records(pair)
    if not records:
        return _insufficient("pair_shape_unsupported")
    originals = read.originals(records)
    if not originals:
        return _insufficient("pair_original_unavailable")
    return verify(read.case_id, group, pair, records, originals, program=True, read=read)
