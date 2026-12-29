"""Synthetic wallet CSV parser comparison. Run each mode in a fresh process."""
import argparse
import csv
from decimal import Decimal
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile

from .runner import measure, require


def fixture(wallet, rows, *, quoted=False):
    target = io.StringIO(newline="")
    writer = csv.writer(target, quoting=csv.QUOTE_ALL if quoted else csv.QUOTE_MINIMAL)
    wx = wallet == "wechat"
    if wx:
        writer.writerow("交易时间 交易类型 交易对方 商品 收/支 金额(元) 支付方式 当前状态 交易单号 商户单号 备注".split())
    else:
        writer.writerow("交易时间 交易分类 交易对方 对方账号 商品说明 收/支 金额 收/付款方式 交易状态 交易订单号 商家订单号 备注".split())
    for i in range(rows):
        stamp = f"2042-05-{1 + i % 28:02d} 10:{i // 60 % 60:02d}:{i % 60:02d}"
        amount = f"{i + 1}.{i % 100:02d}"
        prefix = [stamp, "餐饮", "合成商户"]
        if not wx:
            prefix.append("13****7001")
        writer.writerow([*prefix, "合成商品", "支出", ("¥" if wx else "") + amount, "合成银行(7001)",
                         "支付成功" if wx else "交易成功", f"{i+1:030d}", f"{i:010d}", "/"])
    return target.getvalue().encode("utf-8-sig")


def run(args):
    from app import code_identity, feedback_import, native, table_import
    result = {"rows_per_file": args.rows, "quoted": args.quoted, "sources": code_identity.build_manifest()["sources"],
              "native": getattr(native.core, "SOURCES", None), "stages": {}, "checks": {}}
    # Isolate lazy parser initialization from per-layout readings.
    measure(result["stages"], "first_row", lambda: table_import.parse(
        io.BytesIO(fixture("wechat", 1, quoted=args.quoted)), suffix=".csv", _structure_reading=True, _amount_sign=True))
    for wallet in ("wechat", "alipay"):
        data = fixture(wallet, args.rows, quoted=args.quoted)
        if args.quoted:
            # Independently time just the strict character pass. The
            # complete production parse below still validates every byte.
            text = data.decode("utf-8-sig")
            measure(result["stages"], wallet + "_quotes", lambda: feedback_import._validate_csv_quotes(text))
            del text
        plan = measure(result["stages"], wallet, lambda: table_import.parse(
            io.BytesIO(data), suffix=".csv", _structure_reading=True, _amount_sign=True))
        require(len(plan["rows"]) == args.rows, "Missing posting")
        for i, row in enumerate(plan["rows"]):
            require(row["amount"] == Decimal(f"{i+1}.{i%100:02d}") and row["trade_no"] == f"{i+1:030d}",
                    "Amount or order changed")
        digest = hashlib.sha256()
        for section in ("rows", "records"):
            for item in plan[section]:
                digest.update(json.dumps(item, sort_keys=True, default=str).encode() + b"\n")
        result["checks"][wallet] = [hashlib.sha256(data).hexdigest(), digest.hexdigest()]
        del plan
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=10000)
    parser.add_argument("--quoted", action="store_true", help="Quote every field of both wallet fixtures")
    parser.add_argument("--reference", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.rows <= 100000 or args.output.exists():
        parser.error("use 1 to 100000 rows and a new output")
    with tempfile.TemporaryDirectory(prefix="synthetic-cells-") as root:
        os.environ.update(FUND_DATA_DIR=root, FUNDS_TRACE_NATIVE="0" if args.reference else "1")
        report = run(args)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
