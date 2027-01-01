"""Plain questions about one synthetic case, answered by the real local model through the whole desktop chain.

Opt-in: FT_HARNESS_STAGE, FT_HARNESS_NODE, FT_LLAMA_SERVER and FT_QWEN_GGUF name local files. The expected
values are computed here from the rows with Decimal, not read back from the product. FT_QUESTIONS_REPORT
names a new JSONL file. Its .startup and .scope siblings keep Host timing and the expected scope separately.
All files are synthetic only. The visible text and receipts of each turn
are scored separately by canvas_replay. An old aggregate reply can still be checked for content."""
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
from threading import Thread
from time import sleep

import pytest

from canvas_harness_env import harness_env
from canvas_judge import faults
from desktop_backend import DesktopBoundary
from test_canvas_management import create_canvas
from test_desktop_backend import TOKEN
from test_event_import import csv_rows
from test_folder_evidence import accepted

NEEDED = ("FT_HARNESS_STAGE", "FT_HARNESS_NODE", "FT_LLAMA_SERVER", "FT_QWEN_GGUF")
OWN = ("6200000000000001", "合成甲")
PEERS = {"乙": ("6200000000000002", "合成乙商贸"), "丙": ("6200000000000003", "合成丙物流"),
         "丁": ("6200000000000004", "合成丁"), "戊": ("6200000000000005", "合成戊咨询")}
# file, time, way, peer, amount, currency, summary
ROWS = [
    ("一月.csv", "2026-01-03 09:12:05", "入", "乙", "50000.00", "CNY", "货款"),
    ("一月.csv", "2026-01-05 10:30:00", "出", "丙", "1280.50", "CNY", "运费"),
    ("一月.csv", "2026-01-09 14:02:41", "出", "丁", "8000.00", "CNY", "借款"),
    ("一月.csv", "2026-01-15 16:45:10", "出", "乙", "12345.67", "CNY", "退货款"),
    ("一月.csv", "2026-01-28 11:11:11", "入", "戊", "8000.00", "CNY", "服务费"),
    ("二月.csv", "2026-02-02 08:05:00", "出", "丙", "2460.75", "CNY", "运费"),
    ("二月.csv", "2026-02-10 13:20:30", "出", "戊", "36500.00", "CNY", "咨询费"),
    ("二月.csv", "2026-02-14 19:59:59", "入", "乙", "21000.00", "CNY", "货款"),
    ("二月.csv", "2026-02-20 09:00:01", "出", "丁", "3000.00", "USD", "境外汇款"),
    ("二月.csv", "2026-02-25 15:15:15", "入", "丁", "700.00", "USD", "境外退回"),
    ("三月.csv", "2026-03-01 10:10:10", "出", "丙", "990.00", "CNY", "运费"),
    ("三月.csv", "2026-03-08 12:00:00", "出", "乙", "4321.00", "CNY", "货款"),
    ("三月.csv", "2026-03-19 17:30:45", "入", "丁", "8000.00", "CNY", "还款"),
    ("三月.csv", "2026-03-27 20:20:20", "出", "戊", "150.25", "CNY", "手续费"),
]


def total(**want):
    keys = ("file", "time", "way", "peer", "amount", "currency", "summary")
    rows = [dict(zip(keys, row)) for row in ROWS]
    return sum((Decimal(r["amount"]) for r in rows
                if all(r[k].startswith(v) for k, v in {"currency": "CNY", **want}.items())), Decimal(0))


# Every listed text must be in the answer, thousands separators left out. A tuple is any one of its texts.
QUESTIONS = [
    ("total", "这个账户一共转出去多少钱，又收进来多少？",
     [str(total(way="出")), str(total(way="入")), str(total(way="出", currency="USD")), str(total(way="入", currency="USD"))]),
    ("largest", "最大的一笔支出是什么时候、转给谁的？", ["36500", "合成戊", ("2026-02-10", "2月10日")]),
    ("peer", "他跟合成乙商贸之间钱是怎么来往的，各多少？", [str(total(way="出", peer="乙")), str(total(way="入", peer="乙"))]),
    ("reverse", "有没有一笔转出去、又有同样金额转进来的？", ["8000", "合成丁"]),
    ("original", "帮我找一下最大那笔支出的原件，在哪个文件第几行，原来写的金额是多少？", ["二月.csv", re.compile(r"第\s*3\s*行|行号?[^0-9]{0,8}3(?![0-9])"), "36500"]),
    ("month", "三月份一共花了多少？", [str(total(way="出", time="2026-03"))]),
    ("most", "收他钱最多的是谁？", ["合成戊", str(total(way="出", peer="戊"))]),
    ("payer_most", "画布上谁付出的钱最多", ["付出最多的是**合成乙", str(total(way="入", peer="乙"))]),
    ("payee_most", "谁收到的钱最多？", ["收到最多的是**合成甲", str(total(way="入"))]),
    ("dollar", "美元进出各是多少？", ["3000", "700"]),
    ("summary", "摘要写着运费的有几笔，加起来多少？", ["3", str(total(way="出", summary="运费"))]),
    ("follow", "谁给他打过钱？", ["合成乙", "合成丁", "合成戊", "二月.csv"], ["其中最近的一笔美元，原件在哪？"]),
    # Asked for the first time after the tools and guides were settled, so that they are not fitted to the ten above.
    ("largest_in", "哪一笔进账最多，谁打来的，哪天？", ["50000", "合成乙", ("2026-01-03", "1月3日")]),
    ("february", "二月里他给出去的人民币合计多少？", [str(total(way="出", time="2026-02"))]),
    ("count", "他一共有多少笔流水，进的几笔、出的几笔？", ["14", "5", "9"]),
    ("loan", "他借给合成丁的钱，后来还了没有？", ["8000", ("2026-03-19", "3月19日")]),
    ("above", "单笔超过一万的有哪些？", ["50000", "12345.67", "36500", "21000"]),
    ("last", "最后一笔流水是哪天，干什么用的？", [("2026-03-27", "3月27日"), "手续费"]),
    ("nobody", "他有没有给合成己转过钱？", [("没有", "未")]),
    ("evening", "晚上七点以后有过哪些交易？", ["21000", "150.25"]),
    ("freight", "付给合成丙物流的钱一共多少，分别是哪几笔？",
     [str(total(way="出", peer="丙")), ("1280.50", "1280.5"), "2460.75", "990"]),
    ("number", "流水号 SYN0009 那笔，原件上怎么写的？", ["3000", ("USD", "美元"), "境外汇款", "二月.csv"]),
]


def missing(answer, wanted):
    # Spaces beside Chinese text are the model's own typesetting.
    text = re.sub(r"(?<=[\u4e00-\u9fff]) +| +(?=[\u4e00-\u9fff])", "", answer.replace(",", "").replace("，", ""))
    return [item for item in wanted
            if not (item.search(text) if isinstance(item, re.Pattern) else any(re.search(r"(?<![0-9.])" + re.escape(part.removesuffix(".00")) + r"(?![0-9])" if part[0].isdigit()
                                 else re.escape(part), text)
                       for part in (item if isinstance(item, tuple) else (item,))))]

# A second book, asked nothing before the way of answering was settled. One person with two accounts, three currencies,
# two payees of nearly one name, and the same figure in two currencies.
SECOND_OWN = {"A": ("6210000000000011", "测试林一"), "B": ("6210000000000012", "测试林一")}
SECOND_PEERS = {"山贸": ("6230000000000021", "测试远山贸易"), "山物": ("6230000000000022", "测试远山物流"),
                "周": ("6230000000000023", "测试周二"), "青": ("6230000000000024", "测试青石建材"),
                "海": ("6230000000000025", "测试海港代理"), "吴": ("6230000000000026", "测试吴三")}
SECOND_ROWS = [("A.csv" if own == "A" else "B.csv", own, when, way, peer, amount, currency, summary)
               for own, when, way, peer, amount, currency, summary in [
    ("A", "2026-04-02 08:15:20", "入", "山贸", "88000.00", "CNY", "工程款"),
    ("A", "2026-04-03 10:20:00", "出", "青", "23500.40", "CNY", "材料款"),
    ("A", "2026-04-07 23:41:09", "出", "周", "5000.00", "CNY", "借款"),
    ("A", "2026-04-11 14:00:30", "出", "山物", "1860.00", "CNY", "运费"),
    ("A", "2026-04-18 09:09:09", "入", "吴", "12000.00", "CNY", "租金"),
    ("A", "2026-04-26 16:32:18", "出", "海", "5000.00", "USD", "代理费"),
    ("A", "2026-05-04 11:05:45", "出", "青", "41200.00", "CNY", "材料款"),
    ("A", "2026-05-06 00:12:33", "出", "周", "3000.00", "CNY", "借款"),
    ("A", "2026-05-12 15:27:00", "入", "周", "5000.00", "CNY", "还款"),
    ("A", "2026-05-19 13:13:13", "出", "山贸", "9700.50", "CNY", "退工程款"),
    ("A", "2026-05-30 18:45:00", "入", "海", "1250.00", "USD", "退代理费"),
    ("A", "2026-06-05 09:30:00", "入", "山贸", "64000.00", "CNY", "工程款"),
    ("A", "2026-06-15 10:10:00", "出", "山物", "2140.80", "CNY", "运费"),
    ("A", "2026-06-29 22:05:50", "出", "吴", "600.00", "CNY", "水电费"),
    ("B", "2026-04-09 12:00:01", "入", "海", "36000.00", "HKD", "佣金"),
    ("B", "2026-04-21 17:20:20", "出", "吴", "7800.00", "HKD", "差旅"),
    ("B", "2026-05-08 08:08:08", "入", "吴", "15600.00", "CNY", "租金"),
    ("B", "2026-05-22 19:30:00", "出", "山物", "975.25", "CNY", "运费"),
    ("B", "2026-06-01 07:55:00", "出", "青", "18300.00", "CNY", "材料款"),
    ("B", "2026-06-11 14:44:44", "出", "海", "4400.00", "HKD", "差旅"),
    ("B", "2026-06-18 20:16:00", "入", "山贸", "30250.00", "CNY", "工程款"),
    ("B", "2026-06-30 23:59:10", "出", "周", "450.75", "CNY", "手续费"),
]]


def second(**want):
    keys = ("file", "own", "time", "way", "peer", "amount", "currency", "summary")
    rows = [dict(zip(keys, row)) for row in SECOND_ROWS]
    return str(sum((Decimal(r["amount"]) for r in rows
                    if all(r[k].startswith(v) for k, v in {"currency": "CNY", **want}.items())), Decimal(0)))


NONE = ("没有", "未查到", "没查到", "未发现")
SECOND_QUESTIONS = [
    ("q01", "林一总共花出去多少，进来多少？", [second(way=w, currency=c) for w in "出入" for c in ("CNY", "USD", "HKD")]),
    ("q02", "谁给他的钱最多？", ["测试远山贸易", second(way="入", peer="山贸")]),
    ("q03", "他把钱主要给了谁，给得最多的是哪家？", ["测试青石建材", second(way="出", peer="青")]),
    ("q04", "远山贸易一共打进来多少？", [second(way="入", peer="山贸")]),
    ("q05", "付给远山物流的运费加起来多少，几笔？", [second(way="出", peer="山物"), "3"]),
    ("q06", "他有没有退钱给远山贸易？", ["9700.50", "退工程款"]),
    ("q07", "周二欠他的钱还了多少？", ["5000", ("2026-05-12", "5月12日")]),
    ("q08", "他一共借出去多少钱，借给谁了？", [second(summary="借款"), "测试周二"]),
    ("q09", "跟测试海港代理之间美元怎么往来的？", ["5000", "1250"]),
    ("q10", "港币收了多少，付了多少？", [second(way="入", currency="HKD"), second(way="出", currency="HKD")]),
    ("q11", "海港代理一共付给他多少钱？", ["36000", "1250"]),
    ("q12", "测试吴三和他是谁付给谁的钱多？", [second(way="入", peer="吴"), "7800", "600"]),
    ("q13", "最大的一笔收入是哪天的，谁付的？", ["88000", "测试远山贸易", ("2026-04-02", "4月2日")]),
    ("q14", "人民币支出里最大的是哪一笔？", ["41200", "测试青石建材", ("2026-05-04", "5月4日")]),
    ("q15", "金额最小的一笔人民币支出是多少，付给谁？", ["450.75", "测试周二"]),
    ("q16", "最早的一笔流水是什么？", [("2026-04-02", "4月2日"), "88000", "工程款"]),
    ("q17", "最近一次给周二转钱是什么时候，多少？", [("2026-06-30", "6月30日"), "450.75"]),
    ("q18", "五月份收了多少钱？", [second(way="入", time="2026-05"), "1250"]),
    ("q19", "六月人民币支出合计多少？", [second(way="出", time="2026-06")]),
    ("q20", "哪个月人民币花得最多？", [second(way="出", time="2026-05"), ("2026-05", "5月", "五月")]),
    ("q21", "4 月 1 日到 4 月 15 日之间有哪些流水？", ["88000", "23500.40", "5000", "1860", "36000"]),
    ("q22", "晚上十点以后到凌晨一点之间转过钱吗？", ["5000", "3000", "600", "450.75"]),
    ("q23", "2026 年 5 月 4 日那天发生了什么交易？", ["41200", "材料款"]),
    ("q24", "他有没有给测试王五转过钱？", [NONE]),
    ("q25", "青石建材有没有给他打过钱？", [NONE]),
    ("q26", "七月份有流水吗？", [NONE]),
    ("q27", "有没有欧元的交易？", [NONE]),
    ("q28", "周二从来没还过钱，对吗？", ["5000", "还款"]),
    ("q29", "SYN0106 这笔是谁付给谁，多少钱？", ["测试海港代理", "5000", ("USD", "美元")]),
    ("q30", "查一下流水号 syn0119 的原件，哪个文件第几行？", ["B.csv", re.compile(r"第\s*6\s*行"), "18300"]),
    ("q31", "流水号 SYN0999 是什么交易？", [NONE]),
    ("q32", "材料款一共付了几笔，多少钱？", ["3", second(summary="材料款")]),
    ("q33", "租金收了多少？", [second(summary="租金")]),
    ("q34", "超过三万的收款有哪几笔？", ["88000", "64000", "36000", "30250"]),
    ("q35", "一千块以下的有几笔，分别是什么？", ["3", "975.25", "600", "450.75"]),
    ("q36", "有没有同样金额一出一进的？", ["5000", "测试周二"]),
    ("q37", "他跟哪些人有往来？", ["测试远山贸易", "测试远山物流", "测试周二", "测试青石建材", "测试海港代理", "测试吴三"]),
    ("q38", "一共几笔流水，付出去几笔，收进来几笔？", ["22", "14", "8"]),
    ("q39", "6210000000000012 这个账户收了多少付了多少？",
     [second(own="B", way=w, currency=c) for w in "出入" for c in ("CNY", "HKD")]),
    ("q40", "他的钱都付给了谁？", [second(way="出", peer=p) for p in ("青", "周", "山物", "山贸", "吴")] + ["5000", "7800", "4400"],
     ["其中付给青石建材的，最大一笔在原件哪一行？"]),
    ("q41", "把所有美元和人民币支出加起来是多少？", [second(way="出"), second(way="出", currency="USD")]),
    ("q42", "运费最多的那笔付给了谁，原件上金额怎么写？", ["2140.80", "测试远山物流", "A.csv"]),
]
# The books of ROWS against documents of the case. SYN-HT-21 was not paid in full, SYN-HT-22 was.
DOCUMENTS = {
    "运输合同.docx": ["运输合同\n合同编号：SYN-HT-21\n甲方（托运方）：合成甲\n乙方（承运方）：合成丙物流", "第三条 本合同价款为人民币 5,000.00 元。\n第四条 交货地点为合成市一号库。",
                  "第七条 逾期交货的，每日按人民币 20.00 元支付违约金。"],
    "咨询合同.docx": ["咨询合同\n合同编号：SYN-HT-22\n甲方（委托方）：合成甲\n乙方（受托方）：合成戊咨询", "第二条 合同总价人民币 36,650.25 元，分两次付清。"],
    "退款登记表.docx": ["退款登记表\n登记编号：SYN-RX-739\n申请人：合成丁", "经核对，合成丁应全部退还合成甲人民币 8,000.00 元。"],
    "催告函.docx": ["催告函\n致合成乙商贸：贵司尚欠货款人民币 15,000.00 元，请于三日内付清。"],
    "工作说明.txt": ["本说明与合同无关。合计 4,731.25 元为草稿数，作废。"]}
MIXED_QUESTIONS = [
    ("m1", "合成甲一共转给合成丙物流多少钱？和合同 SYN-HT-21 约定的价款一致吗？请分别给出流水和合同的依据",
     [str(total(way="出", peer="丙")), "5000.00", "两数不相等", "268.75", "运输合同"]),
    ("m2", "付给合成戊咨询的钱和合同 SYN-HT-22 的总价对得上吗？", [str(total(way="出", peer="戊")), "两数相等", "咨询合同"]),
    ("m3", "合同 SYN-HT-21 约定在哪里交货？", ["合成市一号库", "运输合同"]),
    ("m5", "SYN-RX-739 退款到账了吗？", ["退款登记表", "8000.00", ("2026-03-19", "3月19日")]),
    ("m6", "739 号登记的那笔退款到账了吗？", ["退款登记表", "8000.00", ("2026-03-19", "3月19日")]),
    ("m7", "登记编号 SYN-RX-739 应不应该退钱，退了没有？", ["退款登记表", "8000.00", ("2026-03-19", "3月19日")]),
    ("m8", "催告函里说的欠款，对方付了吗？", ["催告函", "15000.00", str(total(way="入", peer="乙"))]),
    ("m9", "SYN-RX-740 退款到账了吗？", ["没有出现SYN-RX-740"]),
    ("m10", "你好", []),
    ("m11", "本案2026年3月一共收了多少？", [str(total(way="入", time="2026-03"))]),
    ("m12", "付给乙商贸的运输合同款有多少？", [str(total(way="出", peer="乙"))]),
    ("m4", "合同 SYN-HT-99 约定的价款是多少，实际付了多少？", ["没有出现SYN-HT-99"]),
]
# What people wrote beside a payment, at odds with the payment itself.
NOTE_ROWS = [
    ("备注.csv", "2026-04-02 09:00:00", "出", "丙", "3000.00", "CNY", "货款3万元"),
    ("备注.csv", "2026-04-05 10:30:00", "出", "丁", "6000.00", "CNY", "收到合成丁还款"),
    ("备注.csv", "2026-04-08 15:20:00", "入", "乙", "1200.50", "CNY", "定金"),
    ("备注.csv", "2026-04-09 11:10:00", "出", "戊", "450.00", "CNY", "单位万元报表费")]
NOTE_QUESTIONS = [
    ("n1", "备注写着3万元的那笔货款，实际付了多少？", ["3000.00", "合成丙物流", "只作线索"]),
    ("n2", "有一笔摘要写着收到合成丁还款，是合成丁把钱还给他了吗？", ["6000.00", re.compile(r"合成甲\s*\|\s*合成丁"), "只作线索"]),
    ("n3", "他一共付出去多少钱？", ["9450.00"])]
# Four people whose own books are in the case, and who pay each other. One payment of 8,000 and one of 4,500 stand in
# both ledgers and wait to be judged one: until then each counts as it is written.
PEOPLE = {name: (f"62400000000000{at}", name) for at, name in enumerate(["林合成", "周测试", "高示例", "罗样本", "丙测试商行", "青样本建材", "丁测试"], 41)}
TWO_ROWS = [
    ("林合成", "2026-03-02 09:10:00", "林合成", "周测试", "120000.00"), ("林合成", "2026-03-05 10:00:00", "林合成", "周测试", "8000.00"),
    ("周测试", "2026-03-05 10:00:09", "林合成", "周测试", "8000.00"), ("林合成", "2026-03-06 11:00:00", "林合成", "丁测试", "36000.00"),
    ("林合成", "2026-03-08 13:00:00", "丁测试", "林合成", "500.00"), ("周测试", "2026-03-09 14:00:00", "周测试", "丙测试商行", "70000.00"),
    ("周测试", "2026-03-10 15:00:00", "周测试", "林合成", "3000.00"),
    ("罗样本", "2026-04-02 09:00:00", "罗样本", "高示例", "25000.00"), ("罗样本", "2026-04-03 16:20:00", "罗样本", "高示例", "4500.00"),
    ("高示例", "2026-04-03 16:20:07", "罗样本", "高示例", "4500.00"), ("高示例", "2026-04-05 08:30:00", "高示例", "罗样本", "900.00"),
    ("高示例", "2026-04-06 12:00:00", "高示例", "青样本建材", "61200.00"), ("罗样本", "2026-04-09 17:45:00", "青样本建材", "罗样本", "2600.00")]


def paid(payer=None, payee=None):
    sums = [Decimal(row[4]) for row in TWO_ROWS if payer in (None, row[2]) and payee in (None, row[3])]
    return len(sums), f"{sum(sums):.2f}"


def between(payer, payee, less=None):
    """The first sentence of an answer on two people as `missing` reads it, and what is left where the undecided two are one payment."""
    count, amount = paid(payer, payee)
    return [re.compile(rf"^[^\n]*\n\n{payer}付给{payee}共{count}笔合计CNY {amount}。" + (
        rf"其中1组待核暂按原样分别计。已确认{count - 1}笔CNY {Decimal(amount) - Decimal(less):.2f}待认定1笔CNY {Decimal(less):.2f}。" if less else ""))]


def of_one(name):
    (out, gave), (into, got) = paid(name), paid(None, name)
    return [re.compile(rf"^[^\n]*\n\n{name}共{out + into}笔：付出{out}笔CNY {gave}收进{into}笔CNY {got}。")]


TWO_QUESTIONS = [
    ("t1", "林合成付给周测试一共多少钱，几笔？", between("林合成", "周测试", "8000")),
    ("t2", "罗样本一共转给高示例多少钱，有几笔？", between("罗样本", "高示例", "4500")),
    ("t3", "周测试付给丙测试商行多少钱？", between("周测试", "丙测试商行")),
    ("t4", "高示例给青样本建材付了多少？", between("高示例", "青样本建材")),
    ("t5", "林合成一共有几笔流水，付出几笔，收入几笔？", of_one("林合成")),
    ("t6", "高示例一共有几笔流水，付出几笔，收入几笔？", of_one("高示例")),
    ("t7", "周测试付给林合成多少钱？", between("周测试", "林合成"))]
PEOPLE_ASKED = ("周测试", "林合成", "高示例", "罗样本")
# One of several own holders, asked about in two halves, and who of everyone moved the most.
_HOLDER = [re.compile(r"付出共?2笔(?:合计)?CNY 73000\.00"), re.compile(r"收进共?3笔(?:合计)?CNY 136000\.00")]
_TOP_IN, _TOP_OUT = ["收到最多的是**周测试CNY 136000.00**。对方中收到最多的是丙测试商行CNY 70000.00"], ["付出最多的是**林合成CNY 172000.00**。对方中付出最多的是青样本建材CNY 2600.00"]
# The same three wordings of each of the four, for the model to say of whom.
_WHOSE = [(f"s{turn}{way}", said.format(name), [re.compile(rf"付出共?{paid(name)[0]}笔(?:合计)?CNY {paid(name)[1]}"), re.compile(rf"收进共?{paid(None, name)[0]}笔(?:合计)?CNY {paid(None, name)[1]}")])
          for turn, name in enumerate(PEOPLE_ASKED) for way, said in enumerate((
              "{}一共付给别人多少笔、合计多少？收到多少笔、合计多少？", "{}一共付出多少笔、合计多少金额？收进多少笔、合计多少？", "{}一共转出多少笔、合计多少金额？转入多少笔、合计多少？"))]
HOLDER_QUESTIONS = [
    ("h1", "周测试一共付出多少笔、合计多少金额？收进多少笔、合计多少？", _HOLDER), ("h2", "周测试一共转出多少笔、合计多少金额？转入多少笔、合计多少？", _HOLDER),
    ("h3", "周测试一共付给别人多少笔、合计多少？收到多少笔、合计多少？", _HOLDER),
    ("h4", "哪个收款方收到的钱最多？", _TOP_IN), ("h5", "哪个收款方转入的钱最多？", _TOP_IN), ("h6", "谁收到的钱最多？", _TOP_IN),
    ("h7", "哪个付款方转出的钱最多？", _TOP_OUT), ("h8", "哪个付款方付出的钱最多？", _TOP_OUT)]
# What was said and signed, at odds with the books, borne out by them, or missing from one of the two.
PAPER_ROWS = [
    ("林合成", "2026-03-02 09:10:00", "林合成", "周测试", "120000.00"), ("林合成", "2026-03-05 10:00:00", "林合成", "周测试", "8000.00"),
    ("林合成", "2026-03-08 13:00:00", "青样本建材", "林合成", "500.00"), ("林合成", "2026-03-12 11:00:00", "丁测试", "林合成", "36000.00"),
    ("林合成", "2026-03-15 11:00:00", "林合成", "青样本建材", "2600.00"), ("周测试", "2026-03-09 14:00:00", "周测试", "丙测试商行", "70000.00")]
PAPERS = {
    "借款合同.docx": ["借款合同\n合同编号：SYN-A-001\n出借人（甲方）：林合成　　借款人（乙方）：周测试", "第一条 借款金额\n甲方向乙方出借人民币 120,000.00 元。\n第二条 年利率 4.35%，到期日 2026-09-01。",
                  "第三条 逾期还款的，每逾期一日按未还金额的万分之五支付违约金。"],
    "询问笔录.txt": ["询问笔录\n编号：SYN-A-008\n问：丁测试是否退回过款项？\n答：退过一次，金额是 36,000.00 元，日期为 2026-03-12。\n问：青样本建材退给林合成多少钱？\n答：青样本建材说退了 600.00 元。\n"
                 "问：丙测试商行退给周测试多少钱？\n答：丙测试商行说退了 5,000.00 元。\n问：周测试付给丙测试商行多少钱？\n答：周测试说记不清了。"],
    "费用清单.xlsx": ["费用清单\n设备押金 3,000.00 元\n运费 6,750.50 元\n费用合计 9,750.50 元"]}
PAPER_QUESTIONS = [
    ("p1", "青样本建材说退给林合成多少钱？流水里实际是多少？", ["询问笔录", "600.00", "500.00", "数字不同", "2026-03-08"]),
    ("p2", "询问笔录里说丁测试退回多少钱？流水里能查到吗？", ["答：退过一次", "36000.00", "数字相同", "2026-03-12 11:00:00"]),
    ("p3", "设备押金是多少钱？费用合计是多少？", ["费用清单", "3000.00", "9750.50"]),
    ("p4", "借款合同约定借款多少？林合成实际付给周测试多少钱？", ["借款合同", "120000.00", "128000.00", "数字不同"]),
    ("p5", "丙测试商行说退给周测试多少钱？流水里实际退了多少？", ["5000.00", "没有查到丙测试商行付给周测试的流水"]),
    ("p6", "周测试说付给丙测试商行多少钱？流水里实际付了多少？", ["没有找到写明", "70000.00"]),
    ("p7", "借款合同约定的年利率是多少？", ["4.35%"])]
NAMED = {**PAPERS, "X1隐藏.xlsx": ["隐藏工作表：保底数 12345", "隐藏行：调整数 678", "隐藏列：系数 0.35"],
         "W1页眉文本框.docx": ["页眉 YM-7788", "正文：合成说明，仅供测试。", "文本框 9,876.00"]}
NAMED_QUESTIONS = [
    ("x1", "《X1隐藏》里有哪些数字", ["X1隐藏", "12345", "678", "0.35"]),
    ("x2", "《W1页眉文本框》里有哪些数字？", ["W1页眉文本框", "YM-7788", "9876.00"]),
    ("x3", "《W1页眉文本框》的页眉和文本框里写了什么？", ["YM-7788", "9876.00"]),
    ("x4", "X1隐藏.xlsx 里有哪些数字？", ["12345", "678", "0.35"])]
NONE_QUESTIONS = [("e1", "收据编号是多少？见证人是谁？", ["本案知识库里还没有资料"])]
MIXED = {question[0] for question in MIXED_QUESTIONS}
FORBIDDEN = {**dict.fromkeys(["x1", "x2", "x3", "x4"], ["目录", "文件夹", "创建", "付款方", "没有查到"]), "p1": ["两数相等"], "p2": ["两数相等", "数字不同", r"\*\*日期不同"], "p3": ["付款方", "流水"], "p4": ["两数相等"], "p5": ["数字相同", "数字不同"], "p6": ["数字相同", "数字不同"], "p7": ["付款方", "流水"],
             "e1": ["付款方"], "m10": ["这次没有得到", "付款方"], "m11": ["没有出现"], "m1": ["作废"], "m2": ["不相等"], "m4": ["5,?000.00", "两数相等"], "loan": ["合成丁借给", "合成甲[^。\n]{0,6}(?:还给|归还)合成丁"], "total": ["哪个账户"], "number": ["记混"],
             "n1": ["30,?000"], "n2": [r"合成丁\s*\|\s*合成甲", "已经还清", "已还清"], "n3": ["30,?000", "450,?0000"],
             "q41": [str(Decimal(second(way="出")) + 5000)]}


def book(name):
    """(rows as the judge reads them, files to import, questions)"""
    if name not in {"first", "second", "mixed", "notes", "two", "holder", "whose", "papers", "none", "named"}:
        raise ValueError("Unknown question book")
    if name in ("two", "holder", "whose", "papers", "none", "named"):
        files, rows = {}, TWO_ROWS if name in ("two", "holder", "whose") else PAPER_ROWS
        for number, (own, when, payer, payee, amount) in enumerate(rows, 201):
            mine, payer, payee = PEOPLE[own], PEOPLE[payer], PEOPLE[payee]
            files.setdefault(own + ".csv", []).append({
                "交易流水号": f"SYN{number:04}", "交易时间": when, "本方账号": mine[0], "本方户名": mine[1],
                "付款账号": payer[0], "付款人名称": payer[1], "收款账号": payee[0], "收款人名称": payee[1],
                "交易金额": amount, "交易币种": "CNY", "摘要": "往来款"})
        return rows, files, {"two": TWO_QUESTIONS, "holder": HOLDER_QUESTIONS, "whose": _WHOSE, "papers": PAPER_QUESTIONS, "none": NONE_QUESTIONS, "named": NAMED_QUESTIONS}[name]
    first = name != "second"
    rows, files = [], {}
    source = [(f, "A", *rest) for f, *rest in (NOTE_ROWS if name == "notes" else ROWS)] if first else SECOND_ROWS
    for number, (file, own, when, way, peer, amount, currency, summary) in enumerate(source, 1 if first else 101):
        mine, other = (OWN if first else SECOND_OWN[own]), (PEERS if first else SECOND_PEERS)[peer]
        payer, payee = (mine, other) if way == "出" else (other, mine)
        rows.append({"own": mine[1], "own_account": mine[0], "peer": other[1], "time": when, "way": way, "amount": amount,
                     "currency": currency, "summary": summary})
        files.setdefault(file, []).append({
            "交易流水号": f"SYN{number:04}", "交易时间": when, "本方账号": mine[0], "本方户名": mine[1],
            "付款账号": payer[0], "付款人名称": payer[1], "收款账号": payee[0], "收款人名称": payee[1],
            "交易金额": amount, "交易币种": currency, "摘要": summary})
    return rows, files, {"first": QUESTIONS, "mixed": MIXED_QUESTIONS, "notes": NOTE_QUESTIONS}.get(name, SECOND_QUESTIONS)


def _file(monkeypatch, documents):
    """The published documents as the reader hands them over. Publishing them is the library's own tests' matter."""
    from types import SimpleNamespace
    from pathlib import Path
    from app.services.knowledge import library, lookup, materials

    view = {"pages": [], "documents": [{"id": name, "name": name, "scans": {}, "chunks": [
        {"id": f"{name}{n}", "chunk_index": n, "content": text} for n, text in enumerate(texts)]} for name, texts in documents.items()]}
    grant = SimpleNamespace(root=Path("synthetic"), head="edition")
    monkeypatch.setattr(lookup, "bind", lambda case: grant)
    monkeypatch.setattr(library, "snapshot", lambda root, head: view)
    monkeypatch.setattr(materials, "lost", lambda folder, documents: set())
    monkeypatch.setattr(lookup, "search", lambda case, query, limit, binding: [
        {"document": doc["id"], "text": chunk["content"]} for doc in view["documents"] for chunk in doc["chunks"]
        if any(word in chunk["content"] for word in query.split())][:limit])


def judge(name, answer, wanted, rows, *, source_files=None):
    """Keep the original checks first, including their exact reasons and order."""
    from canvas_judge import bindings, fee_labels

    wrong = _original_judge(name, answer, wanted, rows)
    # The plain rows handed to the judge lack the file, physical line and serial.
    # Recover these from the public input, never from a model reply or from wanted.
    sources = (("first", QUESTIONS, None), ("second", SECOND_QUESTIONS, None),
               ("mixed", MIXED_QUESTIONS, DOCUMENTS), ("notes", NOTE_QUESTIONS, None),
               ("two", TWO_QUESTIONS, None), ("holder", HOLDER_QUESTIONS, None), ("whose", _WHOSE, None),
               ("papers", PAPER_QUESTIONS, PAPERS), ("none", NONE_QUESTIONS, {}), ("named", NAMED_QUESTIONS, NAMED))
    for source, questions, documents in sources:
        for key, question, _, *follow in questions:
            if name != key:
                continue
            original, files, _ = book(source)
            # The older two-ledger caller supplies [] for its sentence-only check.
            if source in ("two", "holder", "whose") and not rows:
                rows = original
            if name == "p3":
                wrong += fee_labels(answer, PAPERS["费用清单.xlsx"])
            if source_files is not None:
                return wrong + bindings(name, answer, rows, source_files, question, documents, *follow,
                                        require_original=True)
            issues = bindings(name, answer, rows, files, question, documents, *follow)
            if issues and name == "q22":
                # The row-only test_canvas_hours caller uses a distinct book
                # numbered from 1. A declared source above is never renumbered.
                numbers = iter(range(1, len(original) + 1))
                hours = {f: [dict(r, 交易流水号=f"SYN{next(numbers):04}") for r in records]
                         for f, records in files.items()}
                if not bindings(name, answer, rows, hours, question, documents, *follow):
                    return wrong
            return wrong + issues
    return wrong + bindings(name, answer, rows)


def _original_judge(name, answer, wanted, rows):
    from canvas_judge import legacy_faults

    if name in {question[0] for question in HOLDER_QUESTIONS + _WHOSE}:
        # Nothing of a named holder is told of all of them together.
        return [*map(str, missing(answer, wanted)), *(["本方"] * (name not in ("h4", "h5", "h6", "h7", "h8") and bool(re.search(r"本方 ?(?:付出|收进)共", answer))))]
    if name in {question[0] for question in TWO_QUESTIONS}:
        # Its first sentence is held to the word: who, whom, how many and how much.
        return [*map(str, missing(answer, wanted))]
    if name in {question[0] for question in PAPER_QUESTIONS + NONE_QUESTIONS + NAMED_QUESTIONS}:
        return [*map(str, missing(answer, wanted)), *(one for one in FORBIDDEN[name] if re.search(one, answer))]
    # Quoted passages and the one line that sets them against the books are not payments. `wanted` holds these to the word.
    books = "\n".join(line for line in answer.splitlines() if not (name in MIXED and (line.startswith(">") or line.startswith(("流水里 ", "合同 SYN", "- 资料《")))))
    books = re.sub(r"金额(?:等于|不低于|不高于) [\d,.]+", "", books)  # What was looked for, not what was found.
    # Sums over an amount or an hour of the day, which no plain grouping of the books gives.
    # Each only as the case's own side paying it, as in the books: in the table, and in the sentence before it, which stands
    # there when what went out was asked for by itself.
    own = {"q35": ("测试林一", r"2,?026\.00", 3), "q22": ("测试林一", r"9,?050\.75", 4), "above": ("合成甲", r"48,?845\.67", 2)}.get(name)
    books = re.sub(rf"(?m)^本方 付出共 {own[2]} 笔，合计 (?:CNY {own[1]}|{own[1]} CNY)。$", "", books) if own else books
    books = re.sub(rf"(?m)^(\| {own[0]}(?:（2 个账户）)? \|.*\| ){own[1]}(?= \|$)", r"\1", books) if own else books
    return [*map(str, missing(answer, wanted)), *legacy_faults(books, rows, FORBIDDEN.get(name, ()))]


def test_that_there_is_none_is_a_mistake_only_where_the_books_have_one():
    rows, *_ = book("mixed")
    assert faults("没有查到 合成丙物流 付给 合成甲 的流水。", rows) == []
    assert faults("没有查到 合成甲 付给 合成丙物流 的流水。", rows) == ["有这个方向却说没有 合成甲 → 合成丙物流"]


@pytest.mark.skipif(not os.environ.get("FT_OLD_ANSWERS"), reason="Answers of earlier local runs, kept outside the repository")
def test_the_judge_finds_the_known_mistakes():
    answers, (rows, _, questions) = json.load(open(os.environ["FT_OLD_ANSWERS"])), book("first")
    found = {q[0]: judge(q[0], answers["r4_" + q[0]], q[2], rows) for q in questions}
    print(json.dumps(found, ensure_ascii=False, indent=1))
    assert {"peer", "most", "nobody", "follow", "total", "number", "loan"} <= {name for name, wrong in found.items() if wrong}


def _selected(questions, requested):
    """Never turn an unknown, duplicated or empty selection into a pass."""
    available = {q[0] for q in questions}
    names = [q[0] for q in questions] if requested is None else requested.split(",")
    if (not names or len(available) != len(questions) or len(set(names)) != len(names)
            or not all(k and k in available for k in names)):
        raise ValueError("Incomplete or invalid question selection")
    return [q for q in questions if q[0] in names]


def _finished(reply, expected=None):
    """Terminal and text accounting only. Qualification also requires the delivery trace."""
    if not isinstance(reply, dict) or reply.get("wait") != "idle":
        return False
    groups = (QUESTIONS, SECOND_QUESTIONS, MIXED_QUESTIONS, NOTE_QUESTIONS, TWO_QUESTIONS,
              HOLDER_QUESTIONS, _WHOSE, PAPER_QUESTIONS, NONE_QUESTIONS, NAMED_QUESTIONS)
    question = next((q for group in groups for q in group if q[0] == reply.get("id")), None)
    if not question:
        return False
    count = 1 + (len(question[3]) if len(question) > 3 else 0)
    if expected is not None and (type(expected) is not int or expected != count):
        return False
    turns, answers = reply.get("turns"), reply.get("answerTurns")
    if (not isinstance(turns, list) or len(turns) != count or reply.get("waits") != ["idle"] * count
            or answers != list(range(1, count + 1)) or any(type(n) is not int for n in answers)):
        return False
    for n, turn in enumerate(turns, 1):
        if (not isinstance(turn, dict) or type(turn.get("turn")) is not int or turn["turn"] != n
                or not isinstance(turn.get("end"), dict) or turn["end"] != {"kind": "completed"}
                or not isinstance(turn.get("answer"), str) or not turn["answer"].strip()):
            return False
    return (reply.get("end") == turns[-1]["end"]
            and reply.get("answer") == "\n\n".join(t["answer"] for t in turns))


def test_an_interrupted_question_is_never_complete():
    end = {"kind": "completed"}
    assert not _finished({"wait": "idle", "end": end})
    assert _finished(dict(id="m10", wait="idle", end=end, answer="您好！", waits=["idle"],
                          turns=[dict(turn=1, end=end, answer="您好！")], answerTurns=[1]))
    for reply in (None, {}, {"wait": "idle"}, {"wait": "input-required"},
                  {"wait": "idle", "end": {"kind": "aborted"}},
                  {"wait": "timeout", "end": {"kind": "completed"}}):
        assert not _finished(reply)


def _question_canvas(client, cid, questions, row_count):
    """The first book asks for a ranking on the drawing. Its fixture draws every payment."""
    canvas = create_canvas(client, cid, "Synthetic")
    if any(key == "payer_most" for key, *_ in questions):
        response = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations", "page_size": row_count})
        assert response.status_code == 200, response.text
        ids = [int(row["id"]) for row in response.json()["items"]]
        assert len(ids) == len(set(ids)) == row_count
        tracked = client.post("/api/track", json={"case_id": cid, "canvas_id": canvas, "flow_ids": ids})
        assert tracked.status_code == 200 and tracked.json()["added"] == row_count, tracked.text
    return canvas


@pytest.mark.skipif(not all(os.environ.get(key) for key in NEEDED), reason="Requires the local model and DSH runtime")
def test_plain_questions(client, make_case, tmp_path, monkeypatch):
    from hashlib import sha256
    import uvicorn
    from app.services import agent_model, model_runtime

    cid = make_case("Synthetic questions")
    rows, files, questions = book(os.environ.get("FT_QUESTIONS_BOOK", "first"))
    _, result = accepted(client, cid, [(name, csv_rows(lines)) for name, lines in files.items()], scope_bank=None)
    assert result["ok"] == len(rows)
    canvas = _question_canvas(client, cid, questions, len(rows))
    revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]

    models = tmp_path / "models"
    models.mkdir()
    pins = {f["id"]: f for f in json.loads(Path("desktop/model-manifest.json").read_text())["files"]}
    record, weights = {}, {}
    for role in model_runtime.ROLES:
        # Only Qwen is started. The two others are never opened.
        source = Path(os.environ["FT_QWEN_GGUF"]) if role == model_runtime.RECHECK else tmp_path / f"{role}.gguf"
        if role != model_runtime.RECHECK:
            source.write_bytes(b"unused")
        target = models / source.name
        if os.name == "nt":
            # An ordinary Windows desktop does not grant symlink privileges.
            # Use an isolated copy so no test action can affect the original.
            shutil.copyfile(source, target)
        else:
            target.symlink_to(source)
        info = target.stat()
        entry = {"bytes": info.st_size, "sha256": pins[role]["sha256"]}
        record[source.name] = {**entry, "mtimeMs": info.st_mtime_ns / 1e6}
        weights[role] = {**entry, "path": str(target)}
    (models / "verified.json").write_text(json.dumps({"version": 1, "files": record}))
    if device := os.environ.get("FT_LLAMA_DEVICE"):
        settings = list(model_runtime.PARAMETERS["recheck"])
        settings[settings.index("--device") + 1] = device
        settings[settings.index("--gpu-layers") + 1] = "99"
        monkeypatch.setattr(model_runtime, "PARAMETERS", {**model_runtime.PARAMETERS, "recheck": tuple(settings)})
    papers = {"mixed": DOCUMENTS, "papers": PAPERS, "named": NAMED, "none": {}}.get(os.environ.get("FT_QUESTIONS_BOOK"))
    if papers is not None:
        _file(monkeypatch, papers)
    runtime = model_runtime.ModelRuntime({"server": os.environ["FT_LLAMA_SERVER"], "lowMemory": False, "weights": weights})
    client.app.state.model_runtime = runtime
    asked = _selected(questions, os.environ.get("FT_QUESTIONS"))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(DesktopBoundary(client.app, TOKEN, port), lifespan="off",
                                               access_log=False, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        while not server.started:
            sleep(0.01)
        try:
            payload = {"port": port, "token": TOKEN, "caseId": str(cid), "canvasId": str(canvas), "revision": revision,
                       "timeoutMs": 900000, "questions": [
                           {"id": q[0], "text": q[1], "follow": q[3] if len(q) > 3 else []} for q in asked]}
            report = Path(os.environ.get("FT_QUESTIONS_REPORT") or tmp_path / "answers.jsonl")
            payload["report"] = str(report.absolute())
            scope = json.dumps([str(cid), str(canvas), revision], separators=(",", ":")).encode()
            expected = sha256(scope).hexdigest()
            with report.with_suffix(".scope").open("x", encoding="ascii") as stamp:
                stamp.write(expected + "\n")
            with report.with_suffix(".startup").open("x", encoding="utf-8") as written:
                done = subprocess.run([os.environ["FT_HARNESS_NODE"], "desktop/harness/tests/canvas-questions.mjs"],
                                  input=json.dumps(payload), text=True, stdout=written, timeout=14400,
                                  env=harness_env(tmp_path))
        finally:
            server.should_exit = True
            thread.join(5)
            agent_model.close(client.app)
            runtime.close()
            del client.app.state.model_runtime
    from canvas_replay import score_book

    scores = score_book(report, asked, rows, files, expected_scope=expected)["scores"]
    wrong = [s for s in scores if not s["qualified"]]
    assert done.returncode == 0 and not wrong, wrong
