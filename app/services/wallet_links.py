"""Cross-check a displayed wallet posting with a bank's view of the payment.

This is a read-side lead. Never creates an edge, changes the amount, resolves
an account or removes either observation. Source retirement immediately removes
the lead. Calls run inside the caller's case read snapshot.
"""
from collections import defaultdict
import json
import re

from .. import db, table_structure_reading, wallet_statement
from ..table_cancellation_links import active_support_sql

_PREFIXES = ("微信支付·", "支付宝·", "支付机构·")
PAGE_SIZE = 8
_NUMBER = re.compile(r"[0-9]{12,24}")
_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,127}")
_PLATFORMS = {"微信支付": ("微信支付", "财付通"), "支付宝": ("支付宝",), "支付机构": ()}


def _bound(payment, row):
    # A restored package carries declarations, never the uploaded bytes.
    # Check their binding and store that provenance separately for display.
    if not row.get("digest") or row["origin"] not in ("package", "upload"):
        return False
    try:
        return payment.get("binding") == wallet_statement.binding(
            payment, row["digest"], row["source_row"], row["flow_sha"], row["original"], row["contract"])
    except (ValueError, TypeError, RecursionError):
        return False


_COLUMNS = """r.source_row,m.sha256 digest,
        json_extract_string(r.details_json,'$.flow_sha256') flow_sha,
        json_extract_string(r.details_json,'$.contract_sha256') contract,
        json_extract_string(r.details_json,'$.source_ledger_evidence') original"""


def _proofs(case_id, ids, *, clocks=None):
    links = db.q_raw(f"""
        with listed as materialized (
            select case_id, flow_id, source_id, source_row from flow_sources
              where case_id=? and flow_id in (select unnest(?::bigint[]))
        )
        select l.flow_id,s.origin,{_COLUMNS},json_extract_string(s.readings_json,'$.table_structure') reader,
               json_extract_string(r.details_json, '$.{table_structure_reading.DETAIL_FIELD}') explanation
          from import_records r join listed l
            on r.source_id=l.source_id and r.case_id=l.case_id and r.record_no=l.source_row
          join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
          join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
          where r.case_id=? and r.disposition in ('imported','duplicate')
            and {active_support_sql('s')}
            and json_extract_string(s.readings_json,'$.table_structure') in (select unnest(?::varchar[]))
          order by l.flow_id,r.source_id,r.record_no""", [case_id, ids, case_id, list(table_structure_reading.WALLET_POLICIES)])
    seen = defaultdict(list)
    for record in links:
        try:
            data = json.loads(record["explanation"] or "{}")
        except (TypeError, ValueError, RecursionError):
            continue
        if not isinstance(data, dict) or data.get("policy") != record["reader"]:
            continue
        payment = data.get("wallet")
        if not isinstance(payment, dict) or payment.get("reading") != wallet_statement.VERSION or not _bound(payment, record):
            continue
        if clocks is not None:
            # This read only identifies which of the two already folded
            # observations stated the payment time. Keep their original
            # physical roles, never a time from a different support.
            entry = clocks[record["flow_id"]]
            if (payment.get("kind") in (wallet_statement.ALI_ORDERS, wallet_statement.ALI_BOOK)
                    and payment.get("uid") == entry["self_account"] and payment.get("order") == entry["trade_no"]
                    and _posted(entry, record["original"])):
                seen[entry["id"]].append(payment)
            continue
        facts = {key: payment.get(key, "") for key in (
            "platform", "owner_basis", "instrument", "bank_reference", "merchant_reference", "status",
            "paid", "processing_time", "transaction_date", "created", "clearing_reference",
            "funds_state", "internal_transfer", "transfer_from", "transfer_to", "order_precision", "remark")}
        if payment.get("kind") == wallet_statement.INSTITUTION:
            facts["payment_order"] = payment.get("payment_order", "")
        if any(type(value) is not str or len(value) > 256 for value in facts.values()):
            continue
        if facts["platform"] not in _PLATFORMS:
            continue
        if record["origin"] == "package":
            facts["packaged"] = True
        seen[record["flow_id"]].append(facts)
    return seen


def _checked_ref(value):
    value = (value or "").strip()
    return value if (_REFERENCE.fullmatch(value) and any(c.isdigit() for c in value)
                     and len(set(value)) > 2) else ""


def _candidates(case_id, payments, page):
    """First restrict by actual source account/card or an exact reference.

    A suffix, human name or merely close time is not a match. Preserve all
    competing observations, even if two have identical text and amounts.
    """
    questions = []
    for key, payment in payments.items():
        if (payment["internal_transfer"] and payment["transfer_from"]
                and "银行卡" not in (payment["transfer_from"], payment["transfer_to"])):
            continue
        instrument = payment["instrument"]
        card = instrument if _NUMBER.fullmatch(instrument) and len(set(instrument)) > 2 else ""
        reference = _checked_ref(payment["bank_reference"])
        order = _checked_ref(payment["order"])
        if card or reference or order:
            marker, alternative = (*_PLATFORMS[payment["platform"]], "", "")[:2]
            questions.append((key, card, reference, order, payment["internal_transfer"] in ("in", "out"),
                              marker, alternative))
    if not questions:
        return
    # A purchase/refund has the same direction on the payer's two views.
    # A top-up or withdrawal moves between them, in opposite directions.
    found = db.q_raw(f"""
        with wanted as materialized (
            select unnest(?::bigint[]) id, unnest(?::varchar[]) card,
                   unnest(?::varchar[]) channel_ref, unnest(?::varchar[]) order_no,
                   unnest(?::boolean[]) internal_move, unnest(?::varchar[]) platform, unnest(?::varchar[]) alternative
        ), wallets as materialized (
            select w.*,f.amount,f.currency,f.trade_time,f.trade_time_utc,
                   (f.self_account=f.payer_account)<>w.internal_move outgoing
            from flows f join wanted w using(id)
            where f.case_id=? and f.amount>0 and coalesce(f.currency,'')<>''
              and f.self_account in (f.payer_account,f.payee_account)
              and f.trade_time is not null
        ), possible as materialized (
            select w.id wallet, b.id other, b.self_account bank_account,
                   ((w.platform<>'' and contains(coalesce(b.channel,'')||' '||coalesce(b.summary,''),w.platform))
                    or (w.alternative<>'' and contains(coalesce(b.channel,'')||' '||coalesce(b.summary,''),w.alternative))) marker,
                   w.card<>'' and (w.card=b.self_account or exists(
                        select 1 from flow_source_cards x where x.case_id=b.case_id and x.flow_id=b.id
                          and x.own_card=w.card and x.own_account=b.self_account)) full_card,
                   w.channel_ref<>'' and w.channel_ref=b.trade_no channel_match,
                   w.order_no<>'' and w.order_no=b.trade_no order_match
              from flows b join wallets w on b.amount=w.amount and b.currency=w.currency
               and (b.trade_time_utc is null)=(w.trade_time_utc is null)
               and coalesce(b.trade_time_utc,b.trade_time)=coalesce(w.trade_time_utc,w.trade_time)
             where b.case_id=? and b.id<>w.id and coalesce(b.self_account,'')<>''
               and not starts_with(b.self_account,'微信支付·') and not starts_with(b.self_account,'支付宝·')
               and not starts_with(b.self_account,'支付机构·')
               and b.self_account=case when w.outgoing then b.payer_account else b.payee_account end
               and b.payer_account is distinct from b.payee_account
               and exists(select 1 from flow_sources l join import_sources s
                  on l.case_id=s.case_id and l.source_id=s.source_id
                  where l.case_id=b.case_id and l.flow_id=b.id and {active_support_sql('s')})
        )
        select p.*,count(*) over(partition by wallet) n
          from possible p semi join {db.case_source_flows(case_id)} f on f.id=p.other
         where (channel_match and (full_card or marker)) or (order_match and marker) or (full_card and marker)
         qualify row_number() over(partition by wallet order by other) between ? and ?
         order by p.wallet,p.other""",
         [*map(list, zip(*questions)), case_id, case_id, (page - 1) * PAGE_SIZE + 1, page * PAGE_SIZE])
    for match in found:
        payment = payments[match["wallet"]]
        payment["candidate_count"] = match["n"]
        payment["bank_candidates"].append({
            "id": str(match["other"]), "account": match["bank_account"],
            "basis": [word for word, held in (("完整卡号", match["full_card"]), ("渠道流水号", match["channel_match"]),
                      ("支付订单号", match["order_match"]), ("银行记录标注支付平台", match["marker"])) if held]})


def review_accounts(case_id, rows):
    """Only verified source layouts can declare an otherwise one-ended
    posting. This supplies a display label, not a new relationship."""
    selected = {int(row["id"]) for row in rows
                if (row.get("raw_self_account") or "").startswith(_PREFIXES)}
    if not selected:
        return {}
    return {key: items[0]["platform"] for key, items in _proofs(case_id, sorted(selected)).items()
            if items and all(it == items[0] for it in items)}


def decorate(case_id, rows, *, page=1):
    """Attach only the selected records' evidence, with no state surviving this read."""
    selected = {int(row["id"]): row for row in rows
                if (row.get("raw_self_account") or row.get("self_account") or "").startswith(_PREFIXES)}
    if not selected:
        return
    payments = {}
    for key, versions in _proofs(case_id, list(selected)).items():
        row, first = selected[key], versions[0]
        if not (row.get("raw_self_account") or row.get("self_account") or "").startswith(first["platform"] + "·"):
            continue
        if not all(other == first for other in versions):
            row["payment"] = {"platform": first["platform"], "conflict": True}
            continue
        facts = first.copy()
        order = row.get("trade_no") or ""
        if "payment_order" in facts:
            facts["transaction_no"] = order
            order = facts.pop("payment_order")
        row["payment"] = payments[key] = {**facts, "order": order, "candidate_count": 0, "bank_candidates": []}
    _candidates(case_id, payments, page)


def _timestamp(text):
    from datetime import datetime
    if not isinstance(text, str):
        return None
    try:
        clock = datetime.fromisoformat(text)
    except ValueError:
        return None
    return clock if clock.tzinfo is None else None


def _processing_clock(text):
    """A date or minute by itself does not declare the same second."""
    if not isinstance(text, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}(?:[.][0-9]{1,6})?", text):
        return None
    return _timestamp(text)


def _cents(value):
    if value is None:
        return None
    numerator, denominator = value.as_integer_ratio()
    cents, fragment = divmod(numerator * 100, denominator)
    if fragment or not -(2**63) < cents < 2**63:
        raise ValueError("Invalid fixed-precision posting")
    return cents


def _witnesses(groups):
    """Payments supported by the adjacent balance on this UID and member."""
    from .. import native
    from datetime import datetime, timedelta
    from bisect import bisect_left
    from decimal import localcontext
    witnessed = set()
    for book in groups.values():
        if len(book) < 2 or any(not r["at"] or not r["eligible"] for r in book):
            continue
        times = [(r["at"] - datetime.min) // timedelta(microseconds=1) for r in book]
        if native.core:
            posted = [(_cents(r["balance"]), None if r["id"] is None else
                       _cents(r["amount"]) * (1 if r["payee_account"] == r["self_account"] else -1))
                      for r in book]
            witnessed.update(book[index]["id"] for index in native.core.PostingOrder(times).witnessed(posted))
            continue
        order = sorted(range(len(times)), key=times.__getitem__)
        clocks = [times[i] for i in order]
        with localcontext() as context:
            context.prec = 50
            for row, at in zip(book, times):
                i = bisect_left(clocks, at)
                if not i or (i + 1 < len(clocks) and clocks[i + 1] == at) or (i > 1 and clocks[i - 2] == clocks[i - 1]):
                    continue
                previous = book[order[i - 1]]
                if row["id"] is None or row["balance"] is None or previous["balance"] is None:
                    continue
                signed = row["amount"] if row["payee_account"] == row["self_account"] else -row["amount"]
                if signed and row["balance"] - previous["balance"] == signed:
                    witnessed.add(row["id"])
    return witnessed


def _posted(row, recorded):
    """The original observation still denotes this exact payment."""
    from .. import source_ledger
    from ..money import money_decimal
    if not recorded or row["currency"] != "CNY" or row["trade_time"] is None or row["trade_time_utc"]:
        return False
    e = source_ledger.validate(recorded)
    original = e["row"]
    return (e["kind"] == "financial" and not e["issues"]
            and all(row[field] == original.get(field) for field in (
                "trade_no", "self_account", "payer_account", "payee_account", "currency"))
            and money_decimal(original["amount"]) == row["amount"]
            and (money_decimal(original["balance"]) if original.get("balance") is not None else None) == row["balance"]
            and _timestamp(original.get("trade_time")) == row["trade_time"]
            and row["self_account"] == row["payer_account" if e["direction"] == "out" else "payee_account"])


def _agreed(book, order, processed, paid, to_second):
    return (processed and paid and order["trade_time"] == paid and book["amount"] == order["amount"]
            and book["trade_time"].date() == paid.date() == processed.date()
            and (processed == paid or to_second and processed.replace(microsecond=0) == paid))


def _matching_observations(targets):
    """Pairs of slots, never conclusions. Each scope includes all its entries.

    The issuer and order have already been checked against each row's own
    account and trade number. Amount, date and balance are proof conditions,
    never filters on competition.
    """
    from .. import native
    from ..wallet_statement import ALI_BOOK, ALI_ORDERS, ALI_UID
    if native.core is None:
        for key, items in targets.items():
            balances = [item for item in items if item["kind"] == ALI_BOOK]
            orders = [item for item in items if item["kind"] == ALI_ORDERS]
            for book in balances:
                for order in orders:
                    if (any(book[field] != order[field] for field in (
                            "self_account", "payer_account", "payee_account", "currency"))
                            or book["payer_account"] == book["payee_account"]
                            or any(not re.fullmatch(ALI_UID + r"2088[0-9]{12}", book[field] or "")
                                   for field in ("payer_account", "payee_account"))):
                        continue
                    yield key, book, order
        return

    # One common order number may cover many unrelated counterparties.
    # Flush between orders only, never inside one of the competing sets.
    entries, slots = [], []

    def page():
        for books, orders in native.core.alipay_competition(entries):
            for left in books:
                key, book = slots[left]
                for right in orders:
                    yield key, book, slots[right][1]
        entries.clear()
        slots.clear()

    for number, (key, items) in enumerate(targets.items()):
        if len(items) < 2:
            continue
        if len(items) == 2:
            book, order = items
            if book["kind"] == order["kind"] or book["currency"] != order["currency"]:
                continue
            if book["kind"] == ALI_ORDERS:
                book, order = order, book
            if native.core.same_alipay_ends(book["payer_account"], book["payee_account"],
                                           order["payer_account"], order["payee_account"]):
                yield key, book, order
            continue
        for item in items:
            entries.append((number, item["kind"] == ALI_BOOK, item["payer_account"],
                            item["payee_account"], item["currency"]))
            slots.append((key, item))
        if len(entries) >= 4096:
            yield from page()
    if entries:
        yield from page()


def ledger_pairs(case_id):
    """Reconcile *two views of the same Alipay account*, never a bank account.

    Verify full issuer UIDs at both ends, complete order ID, account-side
    amount and currency, day, and the independent booking clock and balance.
    Keep the two originals, and let the ordinary same-side reader apply
    previous user decisions and undo folds whose source has disappeared.
    """
    from .. import same_side_pairs
    from ..money import money_decimal
    from ..wallet_statement import ALI_BOOK, ALI_ORDERS, ALI_UID
    if not db.q_raw("select 1 from flows where case_id=? and starts_with(self_account,?) limit 1",
                    [case_id, ALI_UID]):
        return set(), set(), {}
    # Include held rows as competitors and ledger gaps. "Corresponding
    # request" identifies an enquiry, never a wallet. It is not a join key.
    scope = defaultdict(list)
    targets = defaultdict(list)
    uncertain = set()
    unassigned = set()
    incomplete = set()
    damaged = set()
    keys = set()
    statement = f"""with sources as materialized (
            select s.source_id,s.case_id,s.origin,json_extract_string(s.readings_json,'$.table_structure') reader
            from import_sources s
            where s.case_id=? and json_extract_string(s.readings_json,'$.table_structure') in (select unnest(?::varchar[]))
              and {active_support_sql('s')}
        ), readings as (
            select r.case_id,r.source_id,r.member_path,r.record_no,r.disposition,r.reason_code,s.origin,s.reader,
                   json_extract_string(r.details_json,'$.{table_structure_reading.DETAIL_FIELD}') notes,
                   {_COLUMNS}
            from import_records r join sources s using(case_id,source_id)
            left join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            where r.case_id=? and r.disposition<>'removed' and (contains(r.details_json,?)
                or r.disposition in ('imported','duplicate','non_monetary','unresolved','review','cancelled'))
        )
        select r.*,f.id,f.self_account,f.payer_account,f.payee_account,f.amount,f.currency,
               f.trade_no,f.trade_time,f.trade_time_utc,f.balance
        from readings r left join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id
            and l.source_row=r.record_no
        left join flows f on f.case_id=l.case_id and f.id=l.flow_id"""
    with db.raw_rows(statement, [case_id, list(table_structure_reading.WALLET_POLICIES), case_id, wallet_statement.VERSION]) as stream:
        for row in stream:
            try:
                detail = json.loads(row.pop("notes") or "{}")
            except (ValueError, TypeError, RecursionError):
                detail = None
            payment = detail.get("wallet") if isinstance(detail, dict) else None
            if (not isinstance(payment, dict) or payment.get("reading") != wallet_statement.VERSION
                    or detail.get("policy") != row["reader"] or not _bound(payment, row)):
                # In particular, dropping the notes of a zero, held or
                # intervening entry cannot close the ledger around it.
                damaged.add((row["source_id"], row["member_path"]))
                uncertain.add((row["self_account"], row["trade_no"]))
                if isinstance(payment, dict) and isinstance(payment.get("order"), str):
                    unassigned.add(payment["order"])
                continue
            if payment.get("kind") not in (ALI_BOOK, ALI_ORDERS):
                continue
            key = payment.get("uid"), payment.get("order")
            if not all(isinstance(field, str) for field in key):
                damaged.add((row["source_id"], row["member_path"]))
                if isinstance(key[1], str):
                    unassigned.add(key[1])
                continue
            kind = row["kind"] = payment["kind"]
            uid, order = key
            if not re.fullmatch(ALI_UID + r"2088[0-9]{12}", uid):
                # This unresolved entry might belong to any of the accounts
                # on this statement. Do not skip over it to close a balance.
                # An order can compete even from a different member.
                if kind == ALI_BOOK:
                    damaged.add((row["source_id"], row["member_path"]))
                if order:
                    unassigned.add(order)
                continue
            document = row["source_id"], row["member_path"], uid
            if (row["id"] is None or row["disposition"] not in ("imported", "duplicate")
                    or uid != row["self_account"] or order != row["trade_no"] or not row["amount"]):
                uncertain.add(key)
                if kind == ALI_BOOK:
                    when = _processing_clock(payment.get("processing_time"))
                    if (row["disposition"] == "non_monetary" and row["reason_code"] == "zero_amount"
                            and row["id"] is None and when
                            and payment.get("zero_date") == when.date().isoformat()
                            and isinstance(payment.get("zero_balance"), str)
                            and re.fullmatch(r"-?[0-9]{1,16}[.][0-9]{2}", payment["zero_balance"])):
                        scope[document].append({"id": None, "eligible": True, "at": when,
                                                "balance": money_decimal(payment["zero_balance"])})
                    else:
                        # Never jump a gap to reach an earlier, convenient balance.
                        incomplete.add(document)
                continue
            # The binding is fully checked above. Do not keep its digests,
            # policy or journal metadata in the account's balance timeline.
            eligible = _posted(row, row["original"])
            row = {name: row[name] for name in ("id", "kind", "source_id", "member_path", "trade_time", "currency",
                                                "self_account", "payer_account", "payee_account", "balance", "amount")}
            row["eligible"] = eligible
            clock = payment.get("processing_time" if kind == ALI_BOOK else "paid")
            row["at"] = _processing_clock(clock)
            row["to_second"] = row["at"] is not None and "." not in clock
            if kind == ALI_ORDERS and row["at"] != row["trade_time"]:
                row["eligible"] = False
            if kind == ALI_BOOK:
                scope[document].append(row)
            if re.fullmatch(r"[0-9]{16,64}", order) and len(set(order)) > 2:
                targets[key].append(row)
                keys.add(row["id"])
    if not scope or not keys:
        return set(), set(), {}
    witnessed = _witnesses({key: values for key, values in scope.items() if key not in incomplete and key[:2] not in damaged})
    blocked = {r["flow_id"] for r in db.q_raw("""select flow_id from event_members
        where case_id=? and status in ('confirmed','conflict') and flow_id in (select unnest(?::bigint[]))""",
        [case_id, list(keys)])}
    registered = same_side_pairs._rows(case_id, list(keys))
    full, partial, used = set(), set(), set()
    for key, book, order in _matching_observations(targets):
        pair = tuple(sorted((book["id"], order["id"])))
        if pair[0] == pair[1] or not blocked.isdisjoint(pair) or any(not registered.get(i) for i in pair):
            continue
        used.update(pair)
        proved = (len(targets[key]) == 2 and key not in uncertain and key[1] not in unassigned
                  and book["id"] in witnessed
                  and (order["source_id"], order["member_path"]) not in damaged
                  and book["eligible"] and order["eligible"]
                  and all(len(registered[i]) == 1 and not registered[i][0]["verified"] for i in pair)
                  and _agreed(book, order, book["at"], order["at"], order["to_second"]))
        (full if proved else partial).add(pair)
    return full, partial, {key: registered[key] for key in used}


def payment_clocks(case_id, members):
    """Fact ID -> order posting ID. Only a complete, currently supported
    pair qualifies. A user merge alone cannot establish a clock role."""
    from itertools import islice
    from ..wallet_statement import ALI_BOOK, ALI_ORDERS, ALI_UID
    if not members or not db.q_raw("select 1 from flows where case_id=? and starts_with(self_account,?) limit 1",
                                   [case_id, ALI_UID]):
        return {}
    # Only the write-side derivation can establish the fold. Read just
    # those two observed postings, never replay the case's competitors in
    # an analysis query. Pending or user-judged groups are kept separate.
    found = {}
    remaining = iter(members.items())
    while page := list(islice(remaining, 4096)):
        selected = {int(key): list(map(int, group)) for key, group in page
                    if len(group) == 2}
        ids = [k for group in selected.values() for k in group]
        if not ids:
            continue
        rows = {row["id"]: row for row in db.q_raw("""select f.id,f.trade_no,f.self_account,f.payer_account,
                 f.payee_account,f.currency,f.trade_time,f.trade_time_utc,f.amount,f.balance,s.kept_id
            from flows f join same_side_folds s on s.case_id=f.case_id and s.flow_id=f.id
            where f.case_id=? and f.id in (select unnest(?::bigint[])) and starts_with(f.self_account,?)
              and not exists (select 1 from same_side_group_members g where g.case_id=f.case_id and g.flow_id=f.id)""",
            [case_id, ids, ALI_UID])}
        if not rows:
            continue
        original = _proofs(case_id, list(rows), clocks=rows)
        for key, pair in selected.items():
            if any(len(original.get(i, ())) != 1 for i in pair):
                continue
            by_role = {original[i][0]["kind"]: i for i in pair}
            if set(by_role) != {ALI_BOOK, ALI_ORDERS}:
                continue
            book_id, order_id = by_role[ALI_BOOK], by_role[ALI_ORDERS]
            book, order = rows[book_id], rows[order_id]
            if any(book[k] != order[k] for k in ("kept_id", "self_account", "trade_no", "payer_account", "payee_account")):
                continue
            if (book["kept_id"] not in pair or not re.fullmatch(ALI_UID + r"2088[0-9]{12}", book["self_account"])
                    or not re.fullmatch(r"[0-9]{16,64}", book["trade_no"] or "") or len(set(book["trade_no"])) <= 2):
                continue
            paid = original[order_id][0].get("paid")
            processed = _processing_clock(original[book_id][0].get("processing_time"))
            if _agreed(book, order, processed, _processing_clock(paid), isinstance(paid, str) and "." not in paid):
                found[key] = order_id
    return found
