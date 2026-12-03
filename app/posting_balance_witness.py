"""One read-only original-clock neighbourhood for a registered, single-region CSV."""
from datetime import timedelta
from decimal import localcontext
import json
import re

from . import table_import as table

FIELDS = ("self_account", "currency", "trade_time", "direction", "amount", "balance")
PAGE = "P1"
MAX_WITNESS_ROWS = 8
MAX_PAGE_BYTES = 8192
POINTER = ("复审可查P1：同一原件、同一本账同币的较早、同刻及较晚相邻原钟原格。"
           "初始报文没有该页；余额的时点及说明的作用范围须按原证判断。")


def _clock(raw):
    text = raw.strip()
    start = table._time(text, compact_dated_clock=True)
    if start is None:
        return None
    if table._date_only(text) or not any((start.hour, start.minute, start.second, start.microsecond)):
        # A date, or a 00:00:00 that may be a dropped time of day (time_precision.of): the whole day.
        tick = timedelta(days=1)
    elif fraction := re.search(r":\d{2}\.(\d{1,6})$", text):
        tick = timedelta(microseconds=10 ** (6-len(fraction[1])))
    elif text.count(":") == 1:
        tick = timedelta(minutes=1)
    else:
        tick = timedelta(seconds=1)
    try:
        return start, start + tick
    except OverflowError:
        return None


def _currency(raw):
    code = table._CURRENCY.get(raw.strip(), raw.strip().upper())
    return code if code in table._ISO_CURRENCIES else None


def inspect(rows, target):
    """Choose all nearest observations before inspecting any of their amounts."""
    def unavailable(reason):
        return {"available":False, "reason":reason}

    headers = rows[0]
    candidates = table._candidates(headers, table.VOUCHER_REFERENCE_PROFILE)
    if any(len(candidates.get(k, ())) != 1 for k in FIELDS):
        return unavailable("原表未能唯一绑定本账、币额、余额及交易原钟职责")
    fields = {k:candidates[k][0] for k in FIELDS}
    indices = {k:c["index"] for k,c in fields.items()}
    # Only these unqualified original-transaction roles are covered by this
    # read contract. In particular an account, converted or available balance
    # is not a substitute for the account's own reported transaction balance.
    exact = {"self_account":{"交易账号","本方账号","本方银行账号"},"currency":{"交易币种"},
             "trade_time":{"交易时间"},"direction":{"收付标志"},"amount":{"交易金额"},
             "balance":{"交易余额",*table.table_contracts.AFTER_HEADERS}}
    if any(headers[indices[k]].strip() not in titles for k,titles in exact.items()):
        return unavailable("未能绑定本方原交易币额、原报余额与同一交易钟域")
    if target < 2 or target > len(rows) or len(rows[target-1]) != len(headers):
        return unavailable("目标物理原行或对齐不全")
    current = rows[target-1]
    account = current[indices["self_account"]].strip()
    coin = _currency(current[indices["currency"]])
    clock = _clock(current[indices["trade_time"]])
    if (not re.fullmatch(r"[0-9]+",account) or not account.strip("0") or not coin or not clock
            or len(set(indices.values()))!=len(FIELDS)):
        return unavailable("所选原行的本方、交易币种或原钟未独立核实")
    before, overlap, after = [], [], []
    missing_clock = incomplete_key = 0
    book_rows = 0
    for n,row in enumerate(rows[1:],2):
        if not any(row):
            continue
        if len(row)!=len(headers):
            incomplete_key+=1
            continue
        key = row[indices["self_account"]].strip()
        raw_coin = _currency(row[indices["currency"]])
        if re.fullmatch(r"[0-9]+",key) and key.strip("0") and key!=account or raw_coin and raw_coin!=coin:
            continue
        if key!=account or raw_coin!=coin:
            incomplete_key+=1
            continue
        book_rows+=1
        interval = _clock(row[indices["trade_time"]])
        if interval is None:
            missing_clock+=1
            continue
        group = before if interval[1]<=clock[0] else after if interval[0]>=clock[1] else overlap
        group.append((*interval,n))
    # In overlapping precision intervals all observations that could be the
    # nearest remain. Their display order carries no ledger-order assertion.
    before_cut = max((a for a,b,n in before), default=None)
    after_cut = min((b for a,b,n in after), default=None)
    earlier = sorted(n for a,b,n in before if b>before_cut)
    same = sorted(n for a,b,n in overlap)
    later = sorted(n for a,b,n in after if a<after_cut)
    groups = [earlier,same,later]
    if not earlier or not later or sum(map(len,groups))>MAX_WITNESS_ROWS:
        return unavailable("前后原钟缺一侧或全部并列原行超出只读页预算")
    physical = sorted(i+1 for i in indices.values())
    originals = {f"R{n}":{f"C{i}":rows[n-1][i-1] for i in physical} for g in groups for n in g}
    names = {f"C{i}":headers[i-1] for i in physical}
    page = {"表头":names, "原行":originals}
    if len(json.dumps(page,ensure_ascii=False).encode())>MAX_PAGE_BYTES:
        return unavailable("完整只读页超过本作用域的字节预算")

    def movement(n):
        row = rows[n-1]
        side = table._enum(row[indices["direction"]])
        amount,error = table._money(row[indices["amount"]], fields["amount"])
        if error or amount is None or amount<=0 or side not in table._IN | table._OUT:
            return None
        return amount if side in table._IN else -amount

    def balance(n):
        return table._money(rows[n-1][indices["balance"]],fields["balance"])[0]

    missing_values = []
    for record in sorted(set(earlier+same+later)):
        if balance(record) is None:
            missing_values.append((record, indices["balance"]+1))
        if record not in earlier and movement(record) is None:
            missing_values.extend([(record,indices[k]+1) for k in ("direction","amount")])
    checks = None
    covered = not (missing_clock or incomplete_key or missing_values)
    if covered and all(len(g)==1 for g in groups):
        a,b,c = earlier[0],target,later[0]
        with localcontext() as ctx:
            ctx.prec = 64
            checks = [balance(a)+movement(b)==balance(b), balance(b)+movement(c)==balance(c)]
    positions = "；".join("、".join(f"R{n}C{indices['balance']+1}" for n in g) for g in groups)
    condition = ("按同一原报尺度、各余额均为笔后余额且相邻原钟之间没有未列变动解释，"
                 "以前一余额加本笔方向原额、以本笔余额加后一笔方向原额核对：")
    reason = (f"同一本账同币的前组、本时段、后组余额原位依次为{positions}。"
              f"原钟C{indices['trade_time']+1}，收付C{indices['direction']+1}，原额C{indices['amount']+1}。")
    if checks is not None:
        reason += condition+"、".join("相合" if v else "不合" for v in checks)+"。"
    else:
        reason += (f"同刻或交叠各组{list(map(len,groups))}行，原钟未核{missing_clock}行，"
                   f"归属或对齐未明{incomplete_key}行；不能给出排他的连续余额算核。")
    if missing_values:
        reason += "原方向或币额/余额的精确读数未核，需回查"+"、".join(f"R{r}C{c}" for r,c in missing_values)+"。"
    timing = bool(fields["balance"].get("same_entry_after"))
    if not timing:
        reason += "余额原栏未明示笔后时点。"
    reason += "此组原格提供账面衔接见证；本笔原附言的用途及有争议的状态仍须独立核实。"
    return {"available":True,"reviewable":covered,"reason":reason,"groups":groups,"columns":physical,"page":page,
            "same_book_rows":book_rows,"missing_clock":missing_clock,"unknown_key":incomplete_key,
            "matches":checks,"post_balance_heading":timing}
