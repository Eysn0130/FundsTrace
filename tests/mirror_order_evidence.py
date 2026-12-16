"""Independent evidence for the two-ledger controls, supplied by the synthetic issuer."""
import csv
import io

from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted


def clearing_file(member, transfers):
    """Add the issuer's transfer IDs in the order the fixture wrote the rows, None for missing evidence."""
    name, data = member
    source = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    rows = []
    for row, transfer in zip(source, transfers, strict=True):
        if "对方账号" in row and "本方户名" not in row:
            row.update(本方户名=f"合成{row['本方账号']}", 对方户名=f"合成{row['对方账号']}")
        row.update(参考号机构="合成清算机构", 参考号渠道="合成清算渠道", 参考号业务域="合成支付订单",
                   跨账簿事件参考号=f"SETTLEMENT-{transfer}" if transfer is not None else "")
        rows.append(row)
    return name, csv_rows(rows)


def clearing_register(*books):
    """One issuer's register keeps both postings on a single canvas relation.

    Two independent files without bank names would create separate source-local
    account identities. Keep those files for the unproved controls.
    """
    rows = []
    for member, transfers in books:
        _, data = clearing_file(member, transfers)
        rows.extend(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    return "clearing-register.csv", csv_rows(rows)


def bank_bookends(client, cid, payer, payee, day, before, after):
    """A separate statement from the same bank enclosing the target payments on both books."""
    rows = []
    for own, start, end in zip((payer, payee), before, after, strict=True):
        for clock, amount in (("09:00:00", start), ("11:00:00", end)):
            entry = transaction(own, **{
                "交易流水号": f"BOOKEND-{own}-{clock}", "交易时间": f"{day} {clock}", "交易金额": "1.00",
                "付款账号": own if own == payer else "SYN-Z", "收款账号": own if own == payee else "SYN-Z",
                "本笔交易后账面余额": f"{amount}.00"})
            rows.append({key: value for key, value in entry.items()
                         if key not in ("参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号", "记账顺序号")})
    accepted(client, cid, [("coverage.csv", csv_rows(rows))], scope_bank=None)
