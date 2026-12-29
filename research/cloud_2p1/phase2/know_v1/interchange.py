"""Narrow, independently checked interchange contract for the isolated synthetic test registry.

The institution never selects a result. Read every physical row using exact header names.
A projection is derived material. Keep both it and all source cells in the case.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
import itertools
import re
import unicodedata

from ..engine import Original, evaluate, require
from ..fresh import Sample, binary, digest

OPERATOR = "settled-transfer.1"
CONTRACT = "清算对账联"
AMOUNT = "账面发生〔分〕"
BEFORE = "起值〔分〕"
AFTER = "终值〔分〕"
SECOND = "试算值〔分〕"
STAMP = "本地过账时刻"
SIGN = "记号"
OWNER = "账户键"
CURRENCY = "结算币"
SUPPLEMENT = ("清算导出机构", "入账状态", "发起端", "交易附言", SECOND)
MONEY = {AMOUNT, BEFORE, AFTER}
PHYSICAL = {
    "direction": (STAMP, AMOUNT, SIGN, AFTER, OWNER, CURRENCY, BEFORE),
    "issuer": (STAMP, OWNER, "对端键", SIGN, AMOUNT, AFTER, CURRENCY, "账簿编号", "事件签发方",
               "清算通道", "清算类型", "跨簿键", "本户抬头", "对端抬头", "业务简码"),
    "window": (STAMP, OWNER, "本户抬头", "对端键", "对端抬头", SIGN, AMOUNT, CURRENCY, AFTER, "业务简码"),
}
HEADINGS = {
    "direction": "交易时间,交易金额,本账借贷标记,余额,本方账号,币种,交易前账面余额",
    "issuer": "交易时间,本方账号,对方账号,借贷标志,交易金额,余额,币种,交易流水号,参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号,本方户名,对方户名,摘要",
    "window": "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,余额,摘要",
}


class Withhold(ValueError):
    """An actual missing or conflicting condition. Operational failures must propagate."""


def check(valid, reason):
    if not valid:
        raise Withhold(reason)


def money(n):
    return f"{n//100}.{n%100:02d}"


def minor(value):
    check(re.fullmatch(r"0|[1-9][0-9]{0,14}", value), "minor_unit")
    return int(value)


def stamp(value):
    try:
        t = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise Withhold("clock_precision") from None
    check(str(t) == value and t.time() != datetime.min.time(), "clock_precision")
    return t


def table(text):
    check(type(text) is str and text.endswith("\n") and len(text.encode()) <= 2**21
          and not set(text).intersection('"\r\x00'), "document")
    rows = tuple(tuple(s.split(",")) for s in text[:-1].split("\n"))
    check(2 <= len(rows) <= 101 and 1 <= len(rows[0]) <= 32
          and all(len(r) == len(rows[0]) for r in rows), "physical_extent")
    check(all(len(x) <= 128 and x.isprintable() and x.strip() == x
              for r in rows for x in r), "cell_grammar")
    check(len(set(rows[0])) == len(rows[0]), "duplicate_heading")
    return rows


def envelope(packet):
    check(type(packet) is dict and set(packet) == {"kind", "format", "edition", "institution",
          "documents", "ids", "manifest"}, "envelope")
    kind = packet["kind"]
    check(type(kind) is str and kind in PHYSICAL and packet["format"] == CONTRACT and
          type(packet["edition"]) is int and packet["edition"] == 1, "edition")
    check(type(packet["institution"]) is str and
          re.fullmatch(r"LAB-[A-F0-9]{12}", packet["institution"]), "issuer_namespace")
    docs = packet["documents"]
    check(type(docs) is list and len(docs) == (2 if kind == "issuer" else 1)
          and all(type(b) is str for b in docs) and len(set(docs)) == len(docs), "books")
    for field in ("ids", "manifest"):
        keys = packet[field]
        check(type(keys) is list and (not keys if kind != "window" else 2 <= len(keys) <= 24)
              and all(type(k) is str and re.fullmatch("[1-9][0-9]{0,15}", k) for k in keys)
              and len(set(keys)) == len(keys), "manifest")
    check(packet["ids"] == packet["manifest"], "manifest")
    return kind


def narrative(row, bank):
    check(row["清算导出机构"] == bank and row["入账状态"] == "已记账", "posting_state")
    check(row["发起端"] in ("企业网银", "手机银行", "柜面汇款"), "unsupported_channel")
    memo = row["交易附言"]
    # Only a veto. Neither free text nor sender channel establishes direction or identity.
    compact = "".join(c for c in unicodedata.normalize("NFKC", memo).casefold() if c.isalnum())
    check(compact and not any(cue in compact for cue in
          ("撤", "退", "冲", "红字", "作废", "失败", "拒付", "调账", "待", "取消", "冻结", "在途",
           "reverse", "reversal", "chargeback", "void", "cancel", "pending", "refund", "returned")),
          "adverse_remarks")
    check(re.fullmatch(r"[\u3400-\u9fff 0-9/()-]{1,64}", memo), "unrecognized_remarks")


def projected_value(field, value):
    if field in MONEY and value:
        return money(minor(value))
    return value


def translate(packet, raw):
    kind = packet["kind"]
    headers, *rows = table(raw)
    retained = PHYSICAL[kind]
    aux = SUPPLEMENT + (("行凭号",) if kind == "window" else ())
    check(set(headers) == set(retained + aux), "incompatible_layout")
    places = tuple(headers.index(name)+1 for name in retained)
    extra = tuple(headers.index(name)+1 for name in aux)
    require(sorted(places+extra) == list(range(1, len(headers)+1)), "unaccounted cell")
    postings, body = [], [HEADINGS[kind]]
    for row in rows:
        record = dict(zip(headers, row, strict=True))
        narrative(record, packet["institution"])
        check(record[CURRENCY] in ("USD", "CNY"), "currency")
        check(record[OWNER] and minor(record[AMOUNT]) and minor(record[SECOND]) >= 0, "account_or_amount")
        check(kind == "issuer" or record[AFTER] != "", "missing_balance")
        check(kind == "direction" or record["业务简码"] == "转账", "not_transfer")
        stamp(record[STAMP])
        values = tuple(projected_value(name, record[name]) for name in retained)
        for normalized, number in zip(values, places, strict=True):
            original = row[number-1]
            if headers[number-1] in MONEY and original:
                require(str(int(normalized.replace(".", ""))) == original, "nonreversible money")
            else:
                require(normalized == original, "changed cell")
        body.append(",".join(values))
        postings.append(record)
    output = ("\n".join(body) + "\n").encode()
    coverage = dict(raw=digest(raw.encode()), projection=digest(output), rows=len(rows), width=len(headers),
                    selected=list(places), supplemental=list(extra), flag=headers.index(SIGN)+1,
                    amount=headers.index(AMOUNT)+1, alternative=headers.index(SECOND)+1)
    return output, postings, coverage


def movement(records):
    chains = defaultdict(list)
    totals = defaultdict(int)
    for i, entry in enumerate(records, 2):
        owner, cur = entry[OWNER], entry[CURRENCY]
        check(re.fullmatch("[0-9]{1,30}", owner) and int(owner), "owner")
        before, after, amount = (minor(entry[k]) for k in (BEFORE, AFTER, AMOUNT))
        sign = entry[SIGN]
        check(sign in ("贷", "借") and after-before == (amount if sign == "贷" else -amount), "direction")
        chains[owner, cur].append((i, stamp(entry[STAMP]), before, after))
        totals[cur] += amount
    positions = set()
    for (_, cur), stream in chains.items():
        check(len(stream) >= 3, "short_book")
        positions.add((cur, tuple(x[0] for x in stream)))
        if stream[1][1] < stream[0][1]:
            stream.reverse()
        steps = set()
        for a, b in itertools.pairwise(stream):
            check(a[1] < b[1] and a[3] == b[2], "discontinuous")
            steps.add(b[3] > b[2])
        check(len(steps) == 2, "insufficient_directions")
    return dict(chains=sorted(positions), totals={k:money(n) for k,n in totals.items()})

def identity(books):
    evidence = {(m, i):r for m, items in enumerate(books) for i,r in enumerate(items, 2)}
    outgoing = [p for p,r in evidence.items() if r[SIGN] == "借"]
    check(len(outgoing) == 1 and len(evidence) >= 3, "sides")
    payer, = outgoing
    debit = evidence[payer]
    matches, credits, seen, balance = [], [], set(), []
    amount = minor(debit[AMOUNT])
    for point, item in evidence.items():
        check([item[k] for k in ("事件签发方", "清算通道", "清算类型")] ==
              ["SYN-BANK", "SYN-CLEAR", "SYN-PAY"], "event_scope")
        event = item["跨簿键"]
        check(re.fullmatch(r"SYN-REF-[0-9]{6}", event) and event[-6:] != "000000"
              and item["账簿编号"] == "SYN-TX-"+event[-6:], "unproved_reference")
        for field, title in ((OWNER, "本户抬头"), ("对端键", "对端抬头")):
            check(re.fullmatch("SYN-[A-Z]-[0-9]{4}", item[field]) and
                  item[title] == "Holder-"+item[field], "identity")
        check(item[OWNER] != item["对端键"], "self_transfer")
        if point == payer:
            continue
        check(point[0] != payer[0] and item[SIGN] == "贷" and item[OWNER] == debit["对端键"] and
              item["对端键"] == debit[OWNER] and item[AMOUNT] == debit[AMOUNT] and
              item[CURRENCY] == debit[CURRENCY] and event not in seen, "unresolved_competition")
        seen.add(event)
        credits.append(point)
        clock = stamp(item[STAMP])
        balance.append((clock, item[AFTER]))
        if event == debit["跨簿键"]:
            check(0 <= (clock-stamp(debit[STAMP])).total_seconds() <= 120, "payment_clock")
            matches.append(point)
    check(len(matches) == 1, "no_unique_match")
    check(len({v[0] for v in balance}) == len(balance), "duplicate_clock")
    if any(b for _,b in balance):
        balances = [minor(b) for _, b in sorted(balance)]
        check(balances[0] >= amount and all(y-x == amount for x,y in itertools.pairwise(balances)),
              "credit_balance")
    return dict(receiver=list(matches[0]), payer=list(payer), positions=len(evidence),
                excluded=sorted(list(v) for v in credits if v != matches[0]),
                currency=debit[CURRENCY], amount=money(amount), total=money(amount*len(credits)))


def allocation(records, ids):
    check(len(records) == len(ids)+1 and records[0]["行凭号"] == "" and
          [x["行凭号"] for x in records[1:]] == ids, "missing_or_reordered")
    first, anchor, *rest = records
    titles = {}
    old = last = minor(first[AFTER])
    day = stamp(anchor[STAMP]).date()
    for i, item in enumerate(records):
        check((item[OWNER], item[CURRENCY]) == (anchor[OWNER], anchor[CURRENCY])
              and item[OWNER] != item["对端键"] and item[SIGN] == ("进" if i == 1 else "出"), "ledger_scope")
        for field, title in ((OWNER, "本户抬头"), ("对端键", "对端抬头")):
            key = item[field]
            check(re.fullmatch("[0-9]{1,30}", key) and int(key) and item[title] and
                  titles.setdefault(key, item[title]) == item[title], "changed_identity")
        when = stamp(item[STAMP])
        if i:
            check(stamp(records[i-1][STAMP]) < when and when.date() == day, "window_order")
            last += minor(item[AMOUNT]) * (1 if i == 1 else -1)
            check(last >= 0 and last == minor(item[AFTER]), "balance")
        else:
            check(when.date() < day, "prior_date")
    credit = minor(anchor[AMOUNT])
    # Test each debit as one group and the aggregate independently, with the
    # remaining debits AND closing balance available to carry the rest.
    def limits(n):
        complement = old + credit - n
        return [money(credit-min(credit, complement)), money(credit-max(0, complement-old))]

    paid = sum(minor(r[AMOUNT]) for r in rest)
    check(paid + last == old + credit, "conservation")
    targets = [dict(id=ids[i+1], row=i+4, amount=money(minor(r[AMOUNT])),
                    bounds=limits(minor(r[AMOUNT]))) for i,r in enumerate(rest)]
    return dict(opening=money(old), anchor=ids[0], currency=anchor[CURRENCY], targets=targets, joint=limits(paid),
                kind="destination" if not old or len(rest) == 1 and last == 0 else "range")


@dataclass(frozen=True)
class Projection:
    packet: str
    sample: Sample
    ledger: bytes
    witness: bytes

    @property
    def binding(self):
        return digest(binary([OPERATOR, self.packet, self.sample.identity(), digest(self.ledger), digest(self.witness)]))


def baseline(packet):
    kind = envelope_kind(packet)
    originals = [Original.upload(text.encode()) for text in packet["documents"]]
    return evaluate(kind, originals, ids=packet["ids"], manifest=packet["manifest"])


def envelope_kind(packet):
    # Baseline gets the source AS IS, including a missing or conflicting manifest.
    kind = packet["kind"]
    require(kind in PHYSICAL and len(packet["documents"]) == (2 if kind == "issuer" else 1), "invalid trial")
    return kind


def investigate(packet):
    """Test a hypothesis against all physical originals. Never grants write authority."""
    kind = envelope(packet)
    sources, books, coverage = zip(*(translate(packet, s) for s in packet["documents"]), strict=True)
    ids = packet["ids"]
    sample = Sample(kind, sources, tuple(ids), tuple(packet["manifest"]))
    if kind == "direction":
        independent = movement(books[0])
    elif kind == "issuer":
        independent = identity(books)
    else:
        independent = allocation(books[0], ids)
    result = evaluate(kind, [Original.upload(s) for s in sources], ids=ids, manifest=packet["manifest"])
    check(result["status"] == "supported", "unsupported_projection")
    proof = result["proof"].copy()
    if kind == "direction":
        require(proof["rows"] == len(books[0]) and proof["field"] == "direction" and
                proof["column"] == 3, "direction proof mismatch")
        proof["chains"] = sorted((x["currency"], tuple(x["physical"])) for x in proof["chains"])
    if kind == "issuer":
        require(all(row["column"] == 12 and row["basis"] == "distinct_issuer_event"
                    for row in proof["excluded"]), "bad exclusion")
        proof["excluded"] = sorted(row["position"] for row in proof["excluded"])
    require(all(proof[k] == v for k,v in independent.items()), "proof disagreement")
    return Projection(digest(binary(packet)), sample, binary(coverage), binary(result["proof"]))


def column_evidence(text, number):
    """Physical-column comparison. Never select by value resemblance or a preview prefix."""
    headings, *rows = table(text)
    check(type(number) is int and 1 <= number <= len(headings), "outside_sheet")
    indexes = [headings.index(header) for header in (BEFORE, AFTER, SIGN)]
    evidence = []
    for i, row in enumerate(rows, 2):
        before, after, flag = (row[n] for n in indexes)
        try:
            amount = minor(row[number-1])
            matches = amount > 0 and flag in ("借", "贷") and (
                minor(after)-minor(before) == amount*(1 if flag == "贷" else -1))
        except Withhold:
            matches = False
        evidence.append((i, matches))
    failures = [i for i,valid in evidence if not valid]
    return dict(column=number, header=headings[number-1], original=digest(text.encode()),
                rows=len(evidence), contradictions=failures, values=digest(binary([r[number-1] for r in rows])),
                eligible=headings[number-1] == AMOUNT and not failures)
