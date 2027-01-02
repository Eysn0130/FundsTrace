# -*- coding: utf-8 -*-
"""流水文件解析：自动识别表头与列名，规范化为「付款方 → 收款方」双边流水

支持两种常见流水格式：
- 模式 A（双边流水）：同时含付款方、收款方两列（如银联全量、对公双边表）
- 模式 B（单账户流水）：本方账号 + 交易对手 + 收支标志（如个人客户流水）
"""
import datetime
import csv
import decimal
import itertools
import io
import hashlib
import json
import math
import re
import zlib
from collections import deque
from pathlib import Path
from contextlib import contextmanager

import pandas as pd

from . import db, rar_archive, table_time_formats

# 解析缓存：同批次流水的时间/金额格式高度一致，命中后单行解析只尝试一种格式
_fmt_cache = {"time": None}
_re_amt_strip = re.compile(r"[^0-9.\-]")
_CENT = decimal.Decimal("0.01")
WRITE_CHUNK = 50_000
PARSER_VERSION = "funds-trace-table-v4"


class ImportError(Exception):
    pass


FIELD_SYNONYMS = {
    "trade_no": ["交易流水号", "流水号", "交易单号", "交易号码", "订单号", "凭证号", "凭证编号", "交易序号", "流水编号", "交易编号", "serialno"],
    "trade_time": ["交易日期时间", "交易时间", "交易日期", "业务时间", "业务日期", "记账时间", "记账日期", "转账时间", "转账日期", "发生时间", "发生日期", "交易发生日期", "日期时间", "transdate", "tradedate", "日期", "时间", "date", "time"],
    "payer_name": ["付款人名称", "付款人户名", "付款户名", "付款人", "付方户名", "付方名称", "转出方名称", "转出方户名", "出账方名称", "借方户名", "付款方名称", "付款方"],
    "payer_account": ["付款人账号", "付款人卡号", "付款账号", "付款卡号", "付方账号", "转出账号", "转出卡号", "出账账号", "借方账号", "付款方账号"],
    "payer_bank": ["付款人开户行", "付款开户行", "付款行", "转出开户行", "付方开户行"],
    "payee_name": ["收款人名称", "收款人户名", "收款户名", "收款人", "收方户名", "收方名称", "转入方名称", "转入方户名", "入账方名称", "贷方户名", "收款方名称", "收款方"],
    "payee_account": ["收款人账号", "收款人卡号", "收款账号", "收款卡号", "收方账号", "转入账号", "转入卡号", "入账账号", "贷方账号", "收款方账号"],
    "payee_bank": ["收款人开户行", "收款开户行", "收款行", "转入开户行", "收方开户行"],
    "amount": ["交易金额", "转账金额", "发生金额", "交易额", "本方交易金额", "金额", "amount"],
    "balance": ["交易后余额", "账户余额", "余额", "balance"],
    "currency": ["交易币种", "币种", "货币", "货币种类", "currency", "钞汇标志"],
    "summary": ["交易摘要", "用途及附言", "摘要/附言", "摘要", "附言", "用途", "备注", "交易附言", "说明", "remark"],
    "channel": ["交易渠道/方式", "交易渠道", "交易方式", "业务类型", "交易类型", "渠道"],
    # —— 单账户流水（模式 B）——
    "self_account": ["本方账号", "交易账号", "客户账号", "本方卡号", "账号", "卡号", "账户"],
    "self_name": ["本方户名", "本方名称", "账户名称", "客户名称", "户名"],
    "counter_name": ["交易对方户名", "对手户名", "对方户名", "交易对手方名称", "对方名称", "交易对方名称", "对方账户名称", "对方客户名称", "交易对方", "对手方名称", "对手名称", "交易对手"],
    "counter_account": ["交易对手账卡号", "对手账卡号", "对方账号", "对方账户", "交易对方账号", "对方卡号", "对手方账号", "交易对手账号", "对手账号", "对手卡号"],
    "counter_bank": ["对方开户行", "对方行名", "对方银行", "交易对方开户行"],
    "direction": ["收付标志", "收支标志", "借贷标志", "借方/贷方", "交易方向", "资金方向", "收/支", "收/付", "收支", "借贷", "direction"],
    "income_amt": ["贷方发生额", "收入金额", "收入发生额", "转入金额", "收方发生额", "贷方金额"],
    "expense_amt": ["借方发生额", "支出金额", "支出发生额", "转出金额", "付方发生额", "借方金额"],
}

# 常见表头的另一些写法（table-structure-reading-v1）。只由表格解析在该读法下读取；
# 旧会话按冻结版本解释，旧读表规则仍只用上表。查询账号、查询卡号是查询条件，不在此列。
READING_SYNONYMS = {
    "trade_no": ["交易订单号"],
    "trade_time": ["入账日期", "入账时间", "会计日期", "交易日", "受理时间", "处理时间",
                   "txn_date", "trx_date", "txn_time", "trx_time"],
    "payer_name": ["汇款人名称", "汇款人户名"],
    "payer_account": ["汇款人账号"],
    "amount": ["发生额", "人民币金额", "trx_amt", "txn_amt"],
    # 可用余额 stays out: the balance chain does not read an available balance.
    "balance": ["联机余额"],
    "currency": ["货币代号"],
    "summary": ["交易说明"],
    "self_account": ["主账号", "账户账号", "支付账号", "支付账户", "支付账户号"],
    "self_name": ["账户名", "帐户名"],
    "counter_name": ["收/付方名称", "收付方名称", "收/付方户名", "对方账户名", "对方帐户名", "对方帐户名称", "cpty_name"],
    "counter_account": ["收/付方账号", "收付方账号", "对方账户账号", "对方帐户账号", "cpty_acct", "cpty_account"],
    "counter_bank": ["对方开户机构"],
    "direction": ["资金流向", "进出标志", "dr_cr"],
}

# 只在本表区没有该项的其他列名时才读的写法（table-structure-reading-v10，F83）：同义于上面的词，
# 但常与真正的交易时间、金额并列出现；并列时让位，两列都是这类写法时也不选。来源为管理员模板的列名对照
# 与常见流水写法。起息日、创建时间、办理日期、付款时间、支付时间、完成时间含义不同，不在此列。
LATE_SYNONYMS = {
    "trade_time": ["记账日", "记帐日", "记帐日期", "记帐时间", "入账日", "入帐日", "入帐日期", "入帐时间", "过账日", "过账日期", "过账时间",
                   "过帐日期", "账务日期", "帐务日期", "会计日", "工作日期", "发生日", "交易时间戳"],
    "amount": ["本次发生额", "本笔发生额", "变动金额", "变动额", "出入账金额", "出入帐金额", "实付金额"],
    "counter_name": ["往来单位简称", "往来单位名称", "往来单位"],
    "balance": ["合约账户余额"],
}
# 同上，自 table-structure-reading-v15（F86）起读。
LATER_SYNONYMS = {
    "balance": ["存款账户余额"], "summary": ["摘要名称"],
    # 对方行名、对方银行等已在同义词表；其余“对方＋行名、银行、银行名称”的写法（table_mapping.reported_counter_bank_name_header）。
    "counter_bank": [party + name for party in ("交易对方", "交易对手", "对手方", "对手", "对方") for name in ("行名", "银行", "银行名称")],
}

# 自 table-structure-reading-v15（F91）起，另有币种列、又没有别的金额列时才读的写法。
ORIGINAL_AMOUNT_SYNONYMS = {"amount": ["原币金额"]}
# 同上起读：账户两字写在中间的付款、收款账号；币种列的另一写法，只在本表没有别的币种列时读。
ENDPOINT_ACCOUNT_SYNONYMS = {
    "payer_account": ["付款账户账号", "付款账户卡号", "付款方账户账号", "付款人账户账号"],
    "payee_account": ["收款账户账号", "收款账户卡号", "收款方账户账号", "收款人账户账号"],
    "currency": ["货币名称"],
}

# 与上表同样只在本表区没有该项的其他列名时才读（table-structure-reading-v15，F93）：写明是本笔的日期或发生额。
# 先按上面的词认完，仍缺的才看这里；收入、支出两列须成对，或另一侧已认出；同一行还有别的金额列时金额都不认。
# 原币金额、实际金额可能另有所指，不在此列；记账金额、入账金额是交易金额旁的入账数（F53），也不在此列。
NEAR_SYNONYMS = {
    "trade_time": ["业务日期时间", "交易时点", "本笔交易日期", "本笔交易时间", "本次交易日期", "本次交易时间",
                   "动账日期", "动账时间", "动账日"],
    "amount": ["账面数额", "交易数额", "发生数额", "本次数额", "本笔数额", "本次金额", "本笔金额", "本笔交易金额",
               "本笔交易数额", "本次交易数额", "动账金额", "收支金额"],
    "income_amt": ["存入数额", "转入数额", "收入数额", "入账数额", "贷方数额", "存入额", "收入额", "转入额"],
    "expense_amt": ["取出数额", "转出数额", "支出数额", "出账数额", "借方数额", "取出额", "支取数额", "支取额", "支出额", "转出额"],
}

# 同样只在本表区没有该项的其他列名时才读（table-structure-reading-v16）：表头已写明是本笔的余额，不必再问模型。
# “业务流水、系统流水”一类可能只是逐行编的号，读作流水号会把两份导出里的同一笔算成两笔；“当前余额、账面余额”可能是导出当日的余额。
# 这些仍须询问，不在此列。
PLAIN_SYNONYMS = {
    "balance": ["本次余额", "结存余额"],
}

# 这些同义词从 v28 才参与匹配。旧回执仍按原来的列名表重放。
EXPANDED_NEAR_SYNONYMS = {"amount": ["打印交易金额"], "direction": ["收款付款标志"]}
EXPANDED_PLAIN_SYNONYMS = {"balance": ["交易后金额"]}

# 同样只在本表区没有该项的其他列名时才读（table-structure-reading-v28）：没见过的银行也会用的直白写法。
# 收入、支出两列须成对；“本期”两列、账面余额、业务编号和往来户名另须整列单元格相符（unseen_headings）。
UNSEEN_SYNONYMS = {
    "expense_amt": ["付出金额", "付方金额", "付出", "支取", "支取金额", "提取", "提取金额", "本期支出", "支出金額", "支取金額", "提取金額", "付出金額", "paid out", "withdrawals"],
    "income_amt": ["收方金额", "收方金額", "存入", "存入金额", "存入金額", "收入金額", "本期收入", "paid in", "deposits"],
    "amount": ["业务金额", "業務金額", "交易金額", "發生金額", "金額"],
    "balance": ["结存", "結存", "账户结余", "帐户结余", "賬戶結餘", "账面余额", "帐面余额", "賬面餘額", "结余", "結餘", "餘額", "账户余額", "期后余额"],
    "balance_before": ["期前余额"],
    "counter_name": ["往来户名", "往来名称", "对方单位名称", "对方单位", "对方单位户名", "對方戶名", "對方名稱", "other party", "other party name"],
    "counter_account": ["往来账号", "往来帐号", "往来账户", "對方賬號", "對方帳號", "other account", "other account number", "other party account"],
    "self_account": ["所属账号", "所属帐号", "所屬賬號"],
    "self_card": ["所属卡号"],
    "self_name": ["所属户名", "所屬戶名"],
    "trade_time": ["工作时间"],
    "direction": ["增减标志", "增减标识", "增减标记", "增减方向", "增减", "增/减"],
    "summary": ["details", "transaction details", "交易详情", "交易詳情", "交易說明"],
    "trade_no": ["核心流水", "核心流水号", "业务编号", "業務編號"],
}

# 本方身份列的整格表头（table-structure-reading-v6，用户 12-16 口径）：账号列与卡号列同一性质，
# 任一有值即可定主端。只在该读法下、且本表区没有其他本方、付款方、收款方列时读取；
# 前面带“对方、对端、对手”的写法不在此列；查询条件仍按原规则（F48）；
# 本端、查询、交易与不带角色的账号、卡号由同类身份列读法（I1）按档读取，不在此重复。
OWN_IDENTITY_SYNONYMS = {
    # 本人账号、本人卡号、客户帐号等已在普通角色词表（table_mapping.ORDINARY_ROLES）中，按整列取值核对后补认，不在此重复。
    "self_account": ["调单账号", "调单帐号", "主端账号", "主端帐号", "公司账号", "公司帐号"],
    "self_card": ["已调单卡号", "调单卡号", "主端卡号"],
    # 账号与卡号写在一格表头里的本方混写列：逐行按取值形态分别登记为本方卡号或本方账号
    # （table_import._own_mixed_kind），两种形态都说不通的行本方身份待核，不并成一个值。
    "self_mixed": ["交易账卡号", "交易帐卡号", "账/卡号", "帐/卡号", "账号/卡号", "帐号/卡号", "卡号/账号", "卡号/帐号",
                   "账（卡）号", "帐（卡）号", "交易账/卡号", "交易帐/卡号", "查询涉及账（卡）号", "查询涉及帐（卡）号",
                   "本人账号/卡号", "本人帐号/卡号", "客户账卡号", "客户帐卡号"],
}

# 收支分列表头后带“存、取”一类后缀的写法（table-structure-reading-v7，F79）：后缀须与前面的词同侧，
# 借方或支出配取、支、出、付，贷方或收入配存、收、入；前后矛盾的不认，留给用户。只认此封闭表。
SPLIT_SUFFIX_STEMS = {
    "expense_amt": ("借方发生额", "借方金额", "支出金额", "支出发生额", "付方发生额"),
    "income_amt": ("贷方发生额", "贷方金额", "收入金额", "收入发生额", "收方发生额"),
}
SPLIT_SUFFIXES = {"expense_amt": ("取", "支", "出", "付"), "income_amt": ("存", "收", "入")}
SPLIT_SUFFIX_SEPARATORS = ("_", "-", "")

# 模式 B 中，带收支标志的流水常把收/付款人列当作交易对手
B_EXTRA = {
    "counter_name": ["收款人名称", "付款人名称", "收款人", "付款人", "收款户名", "付款户名"],
    "counter_account": ["收款人账号", "付款人账号", "收款账号", "付款账号", "收款人卡号", "付款人卡号"],
}

MODE_FIELDS = {
    "A": ["trade_no", "trade_time", "payer_name", "payer_account", "payer_bank",
          "payee_name", "payee_account", "payee_bank", "self_account", "amount", "balance",
          "currency", "summary", "channel"],
    "B": ["trade_no", "trade_time", "counter_name", "counter_account", "counter_bank",
          "direction", "income_amt", "expense_amt", "self_name", "self_account",
          "amount", "balance", "currency", "summary", "channel"],
}

HEADER_KEYS = ["账号", "户名", "金额", "时间", "日期", "余额", "摘要", "对方", "收款", "付款", "流水", "收支", "标志", "借贷"]

TIME_FMTS = [
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d", "%Y-%m-%d%H:%M:%S", "%Y%m%d %H%M%S", "%Y%m%d%H%M%S", "%Y%m%d",
]

_OUT_EXACT = {"d", "借", "付", "支", "出", "out"}
_IN_EXACT = {"c", "贷", "收", "入", "进", "存", "in"}
_OUT_SUB = ["支出", "转出", "借方", "付方", "付款", "借记", "取现", "取款", "付出", "出账", "支取", "提现", "debit", "exp"]
_IN_SUB = ["收入", "转入", "贷方", "收方", "收款", "存入", "贷记", "入账", "进账", "存现", "credit", "income"]


def _norm(h):
    return str(h).replace("\u3000", "").replace(" ", "").replace("　", "").strip().lower()


def _tkey(t):
    if isinstance(t, datetime.datetime):
        # Preserve the full precision stored by DuckDB while retaining the
        # whole-second representation used by existing commit_rows callers.
        return t.strftime("%Y-%m-%d %H:%M:%S.%f" if t.microsecond else "%Y-%m-%d %H:%M:%S")
    return t


def match_columns(cols, mode):
    """按字段优先级 + 同义词匹配列名，返回 {字段: 列名}"""
    syns = {f: list(FIELD_SYNONYMS.get(f, [])) for f in MODE_FIELDS[mode]}
    if mode == "A":
        # 双边流水不自动猜测"本方账号"列（"账号"等同义词过于宽泛，易误标主账号）；
        # 映射界面保留该字段供用户手动指定
        syns["self_account"] = []
    for f, extra in B_EXTRA.items():
        if f in syns:
            syns[f] = extra + syns[f]
    mapping, used = {}, set()
    # 第一轮：整名精确匹配（字段顺序即优先级）
    for f in MODE_FIELDS[mode]:
        for s in syns[f]:
            hit = next((c for c in cols if c not in used and _norm(c) == s), None)
            if hit:
                mapping[f] = hit
                used.add(hit)
                break
    # 第二轮：包含匹配，同义词长的优先
    for f in MODE_FIELDS[mode]:
        if f in mapping:
            continue
        for s in sorted(syns[f], key=len, reverse=True):
            hit = next((c for c in cols if c not in used and s in _norm(c)), None)
            if hit:
                mapping[f] = hit
                used.add(hit)
                break
    return mapping


def _validate(mapping, mode):
    if not mapping.get("trade_time"):
        return False
    if not (mapping.get("amount") or (mapping.get("income_amt") and mapping.get("expense_amt"))):
        return False
    if mode == "A":
        return bool((mapping.get("payer_account") or mapping.get("payer_name"))
                    and (mapping.get("payee_account") or mapping.get("payee_name")))
    return bool(mapping.get("self_account")
                and (mapping.get("counter_account") or mapping.get("counter_name"))
                and (mapping.get("direction") or (mapping.get("income_amt") and mapping.get("expense_amt"))))


_TIME_ONLY_RE = re.compile(r"\d{1,2}:\d{2}(:\d{2})?$")
_DATE_ONLY_RE = re.compile(r"(\d{4}[-/.年]\d{1,2}([-/.月]\d{1,2}日?)?|\d{8})$")


def _col_kinds(df, c, mapping):
    """取某列前 30 个非空值"""
    if c in mapping.values():
        return None
    return [str(v).strip() for v in df[c].dropna().head(30).tolist()
            if str(v).strip() and str(v).lower() != "nan"]


def detect_time_extra(df, mapping):
    """日期与时分分成两列时找到互补列：
    trade_time 只有日期 → 找纯时分列；trade_time 只有时分 → 找纯日期列"""
    tc = mapping.get("trade_time")
    if not tc:
        return None
    vals = [str(v).strip() for v in df[tc].dropna().head(30).tolist()
            if str(v).strip() and str(v).lower() != "nan"]
    if not vals:
        return None
    has_colon = any(":" in v for v in vals)
    has_date = any(_DATE_ONLY_RE.search(v) and not _TIME_ONLY_RE.search(v) for v in vals)
    # 列值以日期开头（如 2026-09-18 17:39:00）→ 已含完整日期时间，不再拼接日期列
    date_at_start = any(re.match(r"^(\d{4}[-/.年]\d{1,2}|\d{8})", v) for v in vals)
    if has_colon and date_at_start:
        return None  # 本列已是完整日期时间
    for c in df.columns:
        if c == tc:
            continue
        cv = _col_kinds(df, c, mapping)
        if not cv:
            continue
        if has_date and not has_colon:
            if all(_TIME_ONLY_RE.fullmatch(v) for v in cv):
                return c
        if has_colon and not has_date:
            if all(_DATE_ONLY_RE.fullmatch(v) for v in cv):
                return c
    return None


def analyze(df, mode_hint=None):
    """识别流水模式与列映射"""
    cols = [c for c in df.columns]
    for mode in (["A", "B"] if not mode_hint else [mode_hint]):
        m = match_columns(cols, mode)
        if _validate(m, mode):
            extra = detect_time_extra(df, m)
            if extra:
                m["_time2"] = extra
            return mode, m
    raise ImportError(
        "无法识别列结构：需包含「交易时间 + 金额 + 付款/收款双方」（双边流水），"
        "或「本方账号 + 对手信息 + 收支标志」（单账户流水）。请在预览中手动指定列映射。")


def find_header_row(raw):
    """在含标题行的报表中定位真正的表头行"""
    best, best_score = None, 0
    for i in range(min(20, len(raw))):
        vals = [str(v).strip() for v in raw.iloc[i].tolist() if str(v).strip() and str(v) != "nan"]
        score = sum(1 for v in vals if any(k in _norm(v) for k in HEADER_KEYS))
        if score >= 3 and score > best_score:
            best, best_score = i, score
    return best


def _tidy(df):
    df = df.dropna(how="all").dropna(axis=1, how="all")
    df.columns = [str(c).strip() for c in df.columns]
    return df


def _rewind(source):
    if hasattr(source, "seek"):
        source.seek(0)
    return source


@contextmanager
def _csv_text(source, encoding):
    if hasattr(source, "read"):
        text = io.TextIOWrapper(_rewind(source), encoding=encoding, newline="")
        try:
            yield text
        finally:
            text.detach()
    else:
        with Path(source).open("r", encoding=encoding, newline="") as text:
            yield text


def _source_size(source):
    if not hasattr(source, "read"):
        return Path(source).stat().st_size
    position = source.tell()
    source.seek(0, 2)
    size = source.tell()
    source.seek(position)
    return size


def _read_detect(path, sep, enc):
    """表头探测读取。names 预置 100 列使短行补 NaN——避免以标题行宽度为准导致的 ParserError"""
    if sep is None:
        return pd.read_csv(_rewind(path), sep=None, engine="python", header=None,
                           names=range(100), dtype=str, nrows=30, encoding=enc,
                           skip_blank_lines=False)
    return pd.read_csv(_rewind(path), sep=sep, header=None, names=range(100),
                       dtype=str, nrows=30, encoding=enc, skip_blank_lines=False)


def _read_full(path, sep, hdr, enc):
    """正式读取：以表头行为列，标题行已被跳过"""
    if sep is None:
        frame = pd.read_csv(_rewind(path), sep=None, engine="python", header=hdr, dtype=str,
                            encoding=enc, skip_blank_lines=False)
    else:
        frame = pd.read_csv(_rewind(path), sep=sep, header=hdr, dtype=str, encoding=enc,
                            on_bad_lines="warn", skip_blank_lines=False)
    # csv.reader counts logical records, including an empty record. A quoted
    # multiline value is one record; these numbers deliberately are not physical
    # text-line numbers. Keep malformed wide records out exactly as pandas does.
    # The stdlib default (128 KiB per field) is below pandas' accepted field
    # size. Tracking must not reject a file pandas has already parsed.
    csv.field_size_limit(max(csv.field_size_limit(), _source_size(path)))
    with _csv_text(path, enc) as source:
        if sep is None:
            sample = source.read(65536)
            source.seek(0)
            delimiter = csv.Sniffer().sniff(sample).delimiter
        else:
            delimiter = sep
        records = csv.reader(source, delimiter=delimiter)
        header = next(itertools.islice(records, hdr, hdr + 1), None)
        if header is None:
            raise ImportError("无法定位 CSV 表头的来源记录")
        positions = [number for number, record in enumerate(records, start=hdr + 2)
                     if len(record) <= len(header)]
    if len(positions) != len(frame):
        raise ImportError("CSV 源记录位置与解析结果不一致，请规范文件列结构后重试")
    frame.index = positions
    frame.attrs.update(source_row_kind="csv_record", source_sheet="")
    return frame


ID_TABLE_MAX_BYTES = 16 * 1024 * 1024
ID_TABLE_MAX_EXPANDED_BYTES = 64 * 1024 * 1024
ID_TABLE_MAX_ROWS = 100_000
ID_TABLE_MAX_COLUMNS = 256
ID_TABLE_MAX_SHEETS = 256


def read_id_table(path: Path):
    """Read the first identity table, with bounded input and row expansion.

    This is current user metadata, not a versioned transaction parser. Keep long
    account strings and stop reading unrelated worksheets after the first match.
    """
    if path.stat().st_size > ID_TABLE_MAX_BYTES:
        raise ImportError("账号身份证表不能超过 16MiB")

    def cell(value):
        if value is None or isinstance(value, float) and math.isnan(value):
            return ""
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value).strip()

    def pairs(rows):
        rows = iter(rows)
        for row in itertools.islice(rows, 30):
            header = [cell(value) for value in row]
            joined = "".join(header)
            if not (("身份" in joined or "证件" in joined)
                    and any(word in joined for word in ("账号", "帐号", "卡号", "账户"))):
                continue
            identity = next((i for i, name in enumerate(header) if "身份" in name or "证件" in name), None)
            account = next((i for i, name in enumerate(header)
                            if "身份" not in name and "证件" not in name
                            and any(word in name for word in ("账号", "帐号", "卡号", "账户"))), None)
            if identity is None or account is None:
                return None
            if len(row) > ID_TABLE_MAX_COLUMNS:
                raise ImportError("账号身份证表列数超出处理范围")
            break
        else:
            return None

        result = []
        for row in rows:
            if len(row) > ID_TABLE_MAX_COLUMNS:
                raise ImportError("账号身份证表列数超出处理范围")
            if len(result) >= ID_TABLE_MAX_ROWS:
                raise ImportError("账号身份证表行数超出处理范围")
            result.append(tuple(cell(row[i]) if i < len(row) else "" for i in (account, identity)))
        return result

    def xlsx_rows(sheet):
        for cells in sheet.iter_rows(values_only=False):
            width = len(cells)
            # Styled cells can extend a row without adding table data.
            while width > ID_TABLE_MAX_COLUMNS and cells[width - 1].value in (None, ""):
                width -= 1
            yield tuple(None if item.data_type == "e" else item.value for item in cells[:width])

    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        import zipfile
        from openpyxl import load_workbook
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > 2048 or sum(item.file_size for item in members) > ID_TABLE_MAX_EXPANDED_BYTES:
                raise ImportError("账号身份证工作簿展开大小超出处理范围")
        workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            if len(workbook.worksheets) > ID_TABLE_MAX_SHEETS:
                raise ImportError("账号身份证表工作表数量超出处理范围")
            for sheet in workbook.worksheets:
                sheet.reset_dimensions()
                result = pairs(xlsx_rows(sheet))
                if result is not None:
                    return result
        finally:
            workbook.close()
    elif suffix == ".xls":
        # Retain the library's old XLS path; the current HTTP entry rejects XLS.
        with pd.ExcelFile(path) as workbook:
            if len(workbook.sheet_names) > ID_TABLE_MAX_SHEETS:
                raise ImportError("账号身份证表工作表数量超出处理范围")
            for sheet in workbook.sheet_names:
                raw = workbook.parse(sheet, header=None, dtype=str, nrows=ID_TABLE_MAX_ROWS + 31)
                result = pairs(raw.itertuples(index=False, name=None))
                if result is not None:
                    return result
    else:
        last_error = None
        for encoding in ("utf-8-sig", "gbk", "gb18030", "utf-8", "utf-16"):
            try:
                with path.open(encoding=encoding, newline="") as source:
                    sample = next((line for line in source if line.strip()), "")
                    dialect = csv.Sniffer().sniff(sample)
                    source.seek(0)
                    rows = (row for row in csv.reader(source, dialect, strict=True)
                            if row and not (len(row) == 1 and not row[0].strip()))
                    result = pairs(rows)
            except (UnicodeError, csv.Error) as exc:
                last_error = exc
                continue
            if result is not None:
                return result
            last_error = None
            break
        if last_error is not None:
            raise ImportError(f"CSV 解析失败（{last_error}）")
    raise ImportError("未找到包含「账号」与「身份证/证件号」的表头行")


def read_table(path, *, suffix=None):
    """读取 CSV / Excel，自动定位表头。返回 (DataFrame, sheet名)

    CSV 依次尝试多种编码 × 分隔符组合，以「表头行得分」为校验：
    带标题行的报表若用自动嗅探，常被标题行中的空格误导，故显式分隔符优先。
    """
    suffix = (suffix if suffix is not None else Path(path).suffix).lower()
    if suffix in (".xlsx", ".xls"):
        best = None
        with pd.ExcelFile(_rewind(path)) as xs:
            for sh in xs.sheet_names:
                try:
                    raw = xs.parse(sh, header=None, dtype=str, nrows=30)
                except Exception:
                    continue
                hdr = find_header_row(raw)
                if hdr is None:
                    continue
                df = xs.parse(sh, header=hdr, dtype=str)
                df.index = df.index + hdr + 2
                df.attrs.update(source_row_kind="worksheet_row", source_sheet=sh)
                df = _tidy(df)
                score = len(match_columns(list(df.columns), "A")) + len(match_columns(list(df.columns), "B"))
                if best is None or score > best[0]:
                    best = (score, df, sh)
                if score >= 10:
                    break
            if best is None:
                raise ImportError("Excel 中找不到有效表头行（需包含账号/金额/时间等列名）")
            return best[1], best[2]
    err = None
    for enc in ("utf-8-sig", "gbk", "gb18030", "utf-8", "utf-16"):
        for sep in (",", "\t", ";", "|", None):
            try:
                raw = _read_detect(path, sep, enc)
                hdr = find_header_row(raw)
                if hdr is None:
                    continue
                df = _tidy(_read_full(path, sep, hdr, enc))
                if len(df.columns) >= 3:
                    return df, ""
            except ValueError as e:  # 含 UnicodeDecodeError 与 pandas ParserError
                err = e
                if isinstance(e, UnicodeDecodeError):
                    break  # 该编码无法解码，跳过其余分隔符
    raise ImportError(f"CSV 解析失败（{err}）：请转换为 UTF-8 或 GBK 编码")


def parse_time(v):
    if v is None:
        return None
    if isinstance(v, (pd.Timestamp, datetime.datetime, datetime.date)):
        return pd.Timestamp(v).to_pydatetime()
    s = str(v).strip()
    if not s or s.lower() in ("nan", "none", "nat"):
        return None
    # 2024年1月1日12:05:03 is the 1st at noon, never the 11th at two; 2024-1-112:05 says neither.
    s = re.sub(r"日(?=\d)", " ", s)
    s = s.replace("年", "-").replace("月", "-").replace("日", "").replace("/", "-").strip()
    if ":" in s and table_time_formats.day_is_open(s):
        return None
    m = re.match(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})", s)
    if m:
        s = s[:m.end()].replace(".", "-") + s[m.end():]
    # 优先使用上次成功的格式（同批次格式一致，避免每行试遍全部格式）
    hit = _fmt_cache["time"]
    if hit:
        try:
            return datetime.datetime.strptime(s, hit)
        except ValueError:
            pass
    for f in TIME_FMTS:
        try:
            r = datetime.datetime.strptime(s, f)
            _fmt_cache["time"] = f
            return r
        except ValueError:
            pass
    # 2024-01-05.05.03:07 mixes dots and colons: the day is sure, its clock is nobody's to guess.
    if mixed := re.match(r"(\d{4}-\d{1,2}-\d{1,2}|\d{8})(?!\d)(.*)$", s):
        day, clock = mixed.groups()
        whole = re.fullmatch(r"[ T,，-]*\d{1,2}:\d{1,2}(?::\d{1,2}(?:\.\d*)?)?\s*(?:[ap]\.?m\.?|Z|UTC|GMT|[+-]\d{1,2}(?::?\d{2})?)?\s*", clock, re.I)
        if not whole and re.search(r"(?<!\d)\d{4}[-./]\d{1,2}[-./]\d", clock):
            return None  # Two days in one cell.
        if not whole and ":" in clock and re.search(r"\.\d|\d\.", clock):
            if not re.fullmatch(r"[\d:.\sT,-]*(?:[ap]\.?m\.?|Z|UTC|GMT)?(?:[+-]\d[\d:]*)?\s*", clock, re.I):
                return None
            s = day
    t = pd.to_datetime(s, errors="coerce")
    if not pd.isna(t):
        return t.to_pydatetime()
    # Excel 日期序列号
    try:
        fv = float(_re_amt_strip.sub("", s))
        if 20000 < fv < 80000:
            return datetime.datetime(1899, 12, 30) + datetime.timedelta(days=fv)
    except ValueError:
        pass
    return None


def parse_amount(v):
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.lower() in ("nan", "none", "null", "--", "-"):
        return None
    neg = s.startswith("(") and s.endswith(")")
    if neg:
        s = s[1:-1].strip()
    s = s.replace(",", "").replace("，", "").replace("￥", "").replace("¥", "").replace(" ", "")
    # Parse the whole value: deleting unknown characters changed 1e3 into 13.
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", s):
        return None
    try:
        d = decimal.Decimal(s)
    except decimal.InvalidOperation:
        return None
    if not d.is_finite():
        return None
    # 金额按「分」四舍五入（入库字段为 DECIMAL(18,2)），避免浮点尾差
    try:
        d = d.quantize(_CENT, rounding=decimal.ROUND_HALF_UP)
    except decimal.InvalidOperation:
        return None
    return -d if neg else d


def parse_direction(v):
    s = _norm(v)
    if not s or s in ("nan", "none"):
        return None
    if s in _OUT_EXACT:
        return "out"
    if s in _IN_EXACT:
        return "in"
    for w in _OUT_SUB:
        if w in s:
            return "out"
    for w in _IN_SUB:
        if w in s:
            return "in"
    return None


def _infer_time_format(samples):
    """从样本值推断时间格式（strptime 格式可直接用于 to_datetime 的 C 快路径）"""
    for s in samples:
        if not s:
            continue
        for f in TIME_FMTS:
            try:
                datetime.datetime.strptime(s, f)
                return f
            except ValueError:
                pass
    return None


def _clean_str(v):
    if v is None:
        return ""
    if isinstance(v, float) and math.isnan(v):
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "nat") else s


def build_rows(df, mode, mapping=None):
    """按映射把原始行规范化为双边流水 dict 列表。
    时间列整列向量化解析（快 10 倍以上），奇怪格式逐行兜底。"""
    if mode not in MODE_FIELDS:
        raise ImportError(f"未知流水模式 {mode}")
    mapping = {k: v for k, v in (mapping or {}).items() if v}
    n = len(df)
    if not n:
        return [], {"total": 0, "ok": 0, "skipped": 0, "bad_examples": []}

    def col_list(f):
        c = mapping.get(f)
        if not c or c not in df.columns:
            return [""] * n
        return [_clean_str(v) for v in df[c].tolist()]

    # ---- 时间列：合并（含独立时分列）→ 推断格式整列解析 → 失败行逐行兜底 ----
    t_raw = col_list("trade_time")
    t2_raw = col_list("_time2")
    merged = []
    for i in range(n):
        tstr = t_raw[i]
        if t2_raw and t2_raw[i]:
            a, b = tstr, t2_raw[i]
            if _TIME_ONLY_RE.fullmatch(a) and _DATE_ONLY_RE.fullmatch(b):
                a, b = b, a
            tstr = f"{a} {b}".strip()
        merged.append(tstr)
    fmt = _infer_time_format([m for m in merged[:50] if m])
    if fmt:
        # 带 format 走 pandas C 快路径（整列一次解析）
        ts = pd.to_datetime(pd.Series(merged), format=fmt, errors="coerce")
    else:
        ts = pd.Series([pd.NaT] * n, dtype="datetime64[ns]")
    # NaT 行逐行兜底（重建 Series，避免逐行 setitem 的开销）
    ts_vals = ts.tolist()
    nat_fixed = False
    for i, v in enumerate(ts_vals):
        if v is None or pd.isna(v):
            t = parse_time(merged[i]) if merged[i] else None
            ts_vals[i] = pd.Timestamp(t) if t else pd.NaT
            nat_fixed = True
    if nat_fixed:
        ts = pd.Series(ts_vals)

    # ---- 金额与收支（轻量逐行，含货币符号/括号负数边角） ----
    amt_raw = [parse_amount(v) for v in col_list("amount")]
    if mode == "B":
        d_raw = col_list("direction")
        inc = [parse_amount(v) for v in col_list("income_amt")]
        exp = [parse_amount(v) for v in col_list("expense_amt")]

    # ---- 各字段列预提取，按行解包为字典（行内 O(1) 取值） ----
    cols = {f: col_list(f) for f in set(sum([MODE_FIELDS[mode], ["_time2", "self_account", "self_name", "trade_time_utc", "trade_time_original", "trade_time_offset"]], []))}
    fieldnames = list(dict.fromkeys(sum([MODE_FIELDS[mode], ["_time2", "self_account", "self_name", "trade_time_utc", "trade_time_original", "trade_time_offset"]], [])))
    col_lists = [cols.get(f, [""] * n) for f in fieldnames]
    row_dicts = (dict(zip(fieldnames, vals)) for vals in zip(*col_lists))

    source_rows = list(df.index) if df.attrs.get("source_row_kind") in ("csv_record", "worksheet_row") else None
    source_sheet = df.attrs.get("source_sheet", "")
    rows, skipped, examples = [], 0, []

    for i, rec in enumerate(row_dicts):
        tt = ts_vals[i]
        tt = None if tt is None or pd.isna(tt) else tt.to_pydatetime()
        amount = amt_raw[i]
        direction = None

        if mode == "B":
            d = parse_direction(d_raw[i])
            inc_v, exp_v = inc[i], exp[i]
            if d:
                direction = d
            elif inc_v:
                direction = "in"
            elif exp_v:
                direction = "out"
            if amount is None:
                amount = inc_v or exp_v

        reason = None
        if tt is None:
            reason = "交易时间无法解析"
        elif amount is None or amount <= 0:
            reason = "金额无效"
        elif mode == "B" and direction is None:
            reason = "收支方向无法确定"
        if reason:
            skipped += 1
            if len(examples) < 3:
                examples.append({"row": merged[i] or "(空)", "reason": reason,
                                 **({"source_row": int(source_rows[i])} if source_rows is not None else {})})
            continue

        if mode == "A":
            payer_name, payer_account = rec["payer_name"], rec["payer_account"]
            payer_bank = rec["payer_bank"]
            payee_name, payee_account = rec["payee_name"], rec["payee_account"]
            payee_bank = rec["payee_bank"]
        else:
            if direction == "in":  # 收入：对手付给本方
                payer_name, payer_account, payer_bank = rec["counter_name"], rec["counter_account"], rec["counter_bank"]
                payee_name, payee_account, payee_bank = rec["self_name"], rec["self_account"], ""
            else:  # 支出：本方付给对手
                payer_name, payer_account, payer_bank = rec["self_name"], rec["self_account"], ""
                payee_name, payee_account, payee_bank = rec["counter_name"], rec["counter_account"], rec["counter_bank"]

        if not payer_account:
            payer_account = payer_name
        if not payee_account:
            payee_account = payee_name
        if not payer_account or not payee_account:
            skipped += 1
            if len(examples) < 3:
                examples.append({"row": merged[i] or "(空)", "reason": "缺少付款/收款账户",
                                 **({"source_row": int(source_rows[i])} if source_rows is not None else {})})
            continue

        rows.append({
            "trade_no": rec["trade_no"],
            "trade_time": tt,
            "payer_name": payer_name, "payer_account": payer_account, "payer_bank": payer_bank,
            "payee_name": payee_name, "payee_account": payee_account, "payee_bank": payee_bank,
            "amount": abs(amount),
            "balance": parse_amount(rec["balance"]),
            "currency": (_norm(rec["currency"]).upper() or None) if rec.get("currency") else None,
            "summary": rec["summary"],
            "channel": rec["channel"],
            # 导入时声明的本方账号（映射了"本方账号"列即用户声明：该账号为主账号）
            "self_account": rec["self_account"],
            "self_name": rec["self_name"],
            **({"_source_row": int(source_rows[i]), "_source_sheet": source_sheet}
               if source_rows is not None else {}),
            **({"_source_row_kind": df.attrs["source_row_kind"]} if source_rows is not None else {}),
        })

    stats = {"total": int(len(df)), "ok": len(rows), "skipped": skipped, "bad_examples": examples}
    return rows, stats


def _currency_or(value, default):
    """A row's currency: ``default`` where none was read (None); "" is a currency left open, never the default."""
    return default if value is None else value


def _row_key(r, default_currency=""):
    """全列指纹：所有导入列完全一致才视为同一笔（重复）流水"""
    bal = r.get("balance")
    key = (r.get("trade_no") or "", _tkey(r.get("trade_time")),
            r.get("payer_name") or "", r.get("payer_account") or "", r.get("payer_bank") or "",
            r.get("payee_name") or "", r.get("payee_account") or "", r.get("payee_bank") or "",
            decimal.Decimal(str(r.get("amount") or 0)).quantize(_CENT),
            decimal.Decimal(str(bal)).quantize(_CENT) if bal is not None else None,
            _currency_or(r.get("currency"), default_currency), r.get("summary") or "", r.get("channel") or "")
    return key + ("explicit_offset", _tkey(r["trade_time_utc"]), r.get("trade_time_original"), r.get("trade_time_offset")) if r.get("trade_time_utc") is not None else key


# The same closed set of separators as import_validation.time_text_variants.
_ISO_SEPARATOR = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](?=\d{2}:)")


def comparable_time_original(text):
    """An explicit-offset time text with its date/clock separator made ``T``."""
    return _ISO_SEPARATOR.sub(r"\1T", text) if isinstance(text, str) else text


def _posting_key(r, default_currency=""):
    """The duplicate decision's view of ``_row_key``.

    An explicit-offset time is the same reading whether its date and clock are
    joined by ``T`` or by spaces; wall clock, instant and offset still have to
    agree. The stored original text and ``flow_digest`` keep ``_row_key``.
    """
    key = _row_key(r, default_currency)
    if key[0] and _trade_placeholder(key[0]):
        # A placeholder transaction number states no number, as a blank one
        # (F77; import_posting_overlap.is_placeholder): one kind of row.
        key = ("", *key[1:])
    if r.get("trade_time_utc") is None:
        return key
    return (*key[:-2], comparable_time_original(key[-2]), key[-1])


def _trade_placeholder(text):
    from .services.import_posting_overlap import is_placeholder
    return is_placeholder(text)


# Marks a standalone row that an issued number in an unmapped source cell
# separates from a fact-equal row (see services.import_posting_overlap).
DISTINCT_REFERENCE = "distinct_source_reference"


def _ledger_key(books, r, default_currency=""):
    """One standalone observation per posting and own ledger.

    The payer's book and the payee's book each record their own row, balance
    and identity for one transfer; whether the two are one transfer is decided
    by the statistics, not by sharing a flow. Only an own account that is an
    endpoint of the row names such a book. A row that declares none is one a
    book already holds where it writes both ends whole; a book's row that
    meets a stored one that declares none is kept with its own account, and
    the statistics read the two as one payment, whatever came first
    (``same_side_pairs._two_ended``). One that names an own side that is
    neither end stands in no book of an end and keeps the former reuse.
    ``books`` holds the own accounts of each posting key in arrival order: the
    one string of the usual single ledger, or a tuple once a second appears.
    """
    from . import account_keys
    facts, own = _posting_key(r, default_currency), r.get("self_account") or ""
    elsewhere = own not in ("", r.get("payer_account"), r.get("payee_account"))
    if own not in (r.get("payer_account"), r.get("payee_account")):
        own = ""
    known = books.get(facts)
    if known is None:
        books[facts] = own
        if elsewhere:
            books["elsewhere", facts] = True
    elif own != known and (type(known) is str or own not in known):
        first = known if type(known) is str else known[0]
        if (not own or ("elsewhere", facts) in books) and all(
                map(account_keys.whole_number, (r.get("payer_account"), r.get("payee_account")))):
            own = first
        else:
            books[facts] = (known, own) if type(known) is str else (*known, own)
    return "ledger", facts, own


# Session-level readings a committed source records with its provenance:
# {name: the versions it may state}. A reading not named here is never stored.
# "table_structure": table_structure_reading.POLICY (v1, v2 for F75, v3 for role headings,
# v4 for holder names, v5 for summary descriptions, v6 for further own identity headings, v7 for suffixed split headings, v8 for an own account written as the counterparty,
# v9 for an own number above the header read whole, v10 for totals and party headings of two rows,
# v12 for columns kept to what their headings say, v13 for totals naming their period and own columns left blank, v14 for
# a currency nobody can read, v15 for cut last records, bank export codes, a currency
# beside 原币金额 and a date or an amount headed in other words). "cell_reading": the cell
# reading (amount, currency, time spellings, formula results and joined
# summaries) of table_import.CELL_READING_KEY; versions 1-6 were interim
# builds and are never committed. "posting_identity": the duplicate reading
# of a table source (review of 8fd8bad, L3). "amount_sign": the amount-sign
# reading (table_amount_sign, S0). All are written through
# table_import.source_readings.
SOURCE_READINGS = {"table_structure": frozenset({"table-structure-reading-v1", "table-structure-reading-v2",
                                            "table-structure-reading-v3", "table-structure-reading-v4",
                                            "table-structure-reading-v5", "table-structure-reading-v6",
                                            "table-structure-reading-v7", "table-structure-reading-v8",
                                            "table-structure-reading-v9", "table-structure-reading-v10",
                                            "table-structure-reading-v11", "table-structure-reading-v12",
                                            "table-structure-reading-v13", "table-structure-reading-v14",
                                            "table-structure-reading-v15", "table-structure-reading-v16", "table-structure-reading-v17",
                                            "table-structure-reading-v18", "table-structure-reading-v19",
                                            "table-structure-reading-v20", "table-structure-reading-v21",
                                            "table-structure-reading-v22", "table-structure-reading-v23",
                                            "table-structure-reading-v24", "table-structure-reading-v25",
                                            "table-structure-reading-v26", "table-structure-reading-v27",
                                            "table-structure-reading-v28", "table-structure-reading-v29",
                                            "table-structure-reading-v30", "table-structure-reading-v31", "table-structure-reading-v32", "table-structure-reading-v33", "table-structure-reading-v34",
                                            "table-structure-reading-v35", "table-structure-reading-v36", "table-structure-reading-v37", "table-structure-reading-v38", "table-structure-reading-v39"}),
                   "cell_reading": frozenset({"cell-reading-v7"}),
                   # v7 (F77): a placeholder transaction number states no number.
                   "posting_identity": frozenset({"posting-identity-v6+unmapped-source-reference-v5",
                                                  "posting-identity-v7+unmapped-source-reference-v5",
                                                  "posting-identity-v8+unmapped-source-reference-v5",
                                                  "posting-identity-v9+unmapped-source-reference-v5",
                                                  "posting-identity-v10+unmapped-source-reference-v5",
                                                  "posting-identity-v11+unmapped-source-reference-v5",
                                                  "posting-identity-v12+unmapped-source-reference-v5",
                                                  "posting-identity-v13+unmapped-source-reference-v5",
                                                  "posting-identity-v14+unmapped-source-reference-v5",
                                                  "posting-identity-v15+unmapped-source-reference-v5",
                                                  "posting-identity-v16+unmapped-source-reference-v5",
                                                  "posting-identity-v17+unmapped-source-reference-v5",
                                                  "posting-identity-v18+unmapped-source-reference-v5",
                                                  "posting-identity-v19+unmapped-source-reference-v5",
                                                  "posting-identity-v20+unmapped-source-reference-v5",
                                                  "posting-identity-v21+unmapped-source-reference-v5",
                                                  "posting-identity-v22+unmapped-source-reference-v5",
                                                  "posting-identity-v23+unmapped-source-reference-v5",
                                                  "posting-identity-v24+unmapped-source-reference-v5",
                                                  "posting-identity-v25+unmapped-source-reference-v5",
                                                  "posting-identity-v26+unmapped-source-reference-v5",
                                                  "posting-identity-v27+unmapped-source-reference-v5",
                                                  "posting-identity-v28+unmapped-source-reference-v5",
                                                  "posting-identity-v29+unmapped-source-reference-v5"}),
                   # v2 (F69) adds the reversal marks; v3 (T3) reads the shared
                   # balance chain; earlier sources keep their record.
                   "amount_sign": frozenset({"amount-sign-reading-v1", "amount-sign-reading-v2",
                                             "amount-sign-reading-v3", "amount-sign-reading-v4",
                                             "amount-sign-reading-v5", "amount-sign-reading-v6",
                                             "amount-sign-reading-v7", "amount-sign-reading-v8", "amount-sign-reading-v9",
                                             "amount-sign-reading-v10", "amount-sign-reading-v11", "amount-sign-reading-v12",
                                             "amount-sign-reading-v13", "amount-sign-reading-v14", "amount-sign-reading-v15",
                                             "amount-sign-reading-v16", "amount-sign-reading-v17",
                                             "amount-sign-reading-v18", "amount-sign-reading-v19",
                                             "amount-sign-reading-v20",
                                             "amount-sign-reading-v21", "amount-sign-reading-v22", "amount-sign-reading-v23",
                                             "amount-sign-reading-v24", "amount-sign-reading-v25",
                                             "amount-sign-reading-v26", "amount-sign-reading-v27", "amount-sign-reading-v28",
                                             "amount-sign-reading-v29", "amount-sign-reading-v30", "amount-sign-reading-v31", "amount-sign-reading-v32", "amount-sign-reading-v33", "amount-sign-reading-v34", "amount-sign-reading-v35"}),
                   # table_import.BALANCE_READING (F11, F13, D4 step 3).
                   "balance_reading": frozenset({"balance-reading-v1"}),
                   # How a registered description's “余额” sentence was read
                   # (services.trial_trace_decision.MEANING_EXTRACTOR).
                   "balance_meaning": frozenset({"balance-meaning-v3"}),
                   # long_number_reading.POLICY (F12).
                   "xlsx_long_numbers": frozenset({"xlsx-long-number-reading-v1"}),
                   # unit_statement_reading.POLICY (R1): unit cues inside record rows.
                   "unit_statement": frozenset({"unit-statement-reading-v1", "unit-statement-reading-v2",
                                                "unit-statement-reading-v3", "unit-statement-reading-v4",
                                                "unit-statement-reading-v5", "unit-statement-reading-v6", "unit-statement-reading-v7",
                                                "unit-statement-reading-v8", "unit-statement-reading-v9", "unit-statement-reading-v10", "unit-statement-reading-v11"}),
                   "return_interval": frozenset({"return-interval-v1", "return-interval-v2", "return-interval-v3",
                                                 "return-interval-v4", "return-interval-v5", "return-interval-v6"}),
                   "statement_evidence": frozenset({"statement-evidence-v1", "statement-evidence-v2"}),
                   # same_ledger_repeat.POLICY (I7): recorded where a row of one own
                   # ledger at one moment was written as a repeat the balance proves.
                   "same_ledger_repeat": frozenset({"same-ledger-repeat-v1", "same-ledger-repeat-v2",
                                                    "same-ledger-repeat-v3"}),
                   # identity_complement.POLICY (I1): same-class own identity columns,
                   # recorded where a header had a column the reading reads otherwise.
                   "identity_complement": frozenset({"identity-column-complement-v1", "identity-column-complement-v2"}),
                   # The ordinary profile a table was decoded under before it was
                   # selected into a family that keeps its own reading (F74).
                   "table_decoding": frozenset({"funds-trace-table-v69", "funds-trace-table-v70",
                                                "funds-trace-table-v110", "funds-trace-table-v148",
                                                "funds-trace-table-v158", "funds-trace-table-v159"})}


def reading_profiles(name):
    """The parser profiles a registered reading applies to (``SOURCE_READINGS``), derived here, never at a call site.

    ``posting_identity``: every table and archive profile the duplicate
    reading reads at commit (``import_posting_overlap.held_rows``), PDF
    profiles aside. Other readings name their profiles where they are kept.
    """
    if name == "posting_identity":
        from . import pdf_import, pdf_text_import, pdf_text_observations, table_archive, table_import
        pdf = {pdf_import.PROFILE, pdf_text_import.PROFILE, *pdf_text_observations.PROFILES}
        return frozenset(table_import.SUPPORTED_PROFILES) | frozenset(table_archive.SUPPORTED_PROFILES) - pdf
    raise KeyError(name)


def valid_readings(readings):
    """Whether a source's recorded readings are known names and versions."""
    return (isinstance(readings, dict) and bool(readings)
            and all(isinstance(value, str) and value in SOURCE_READINGS.get(name, ()) for name, value in readings.items()))


def readings_json(source):
    """The stored form of a source's readings, or None when it records none."""
    readings = source.get("readings")
    return json.dumps(readings, ensure_ascii=False, sort_keys=True, separators=(",", ":")) if readings else None


def _provenance_metadata(provenance, filename, mode, rows, *, _row_refs=None):
    """Validate trusted parser metadata before any persistent write."""
    source = dict(provenance)
    if source.get("readings") is not None and not valid_readings(source["readings"]):
        raise ImportError("来源读法版本无效")
    from . import pdf_import, pdf_text_import, pdf_text_observations, table_import, table_archive
    table_source = (source.get("row_kind") == table_import.ROW_KIND
                    and source.get("parser_version") in (*table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES))
    source.setdefault("row_kind", rows[0].get("_source_row_kind") if rows else "unknown")
    mapping = source.get("mapping")
    # Extensionless uploads use CSV in the service; preserve that same format
    # contract without inventing an extension in the recorded source name.
    suffix = (Path(filename).suffix.lower() or ".csv") if isinstance(filename, str) else ""
    if table_source and suffix == ".dat":
        suffix = ".txt"  # DAT is read as text when its encoding and delimiter are certain.
    if table_source and suffix in {".xls", ".xlsx", ".xlsm", ".et", ".html", ".htm", ".docx", ".pdf"}:
        # A workbook is read by its leading bytes and keeps its real name; the
        # parser version records the reading (BIFF or XLSX) that name stands for.
        suffix = ".xls" if source["parser_version"] in table_import.XLS_READER_PROFILES else ".xlsx"
    archive_suffix = suffix in rar_archive.ARCHIVE_SUFFIXES
    if (not isinstance(source.get("source_id"), str)
            or not re.fullmatch(r"[0-9a-f]{12,32}", source["source_id"])
            or not isinstance(source.get("sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", source["sha256"])
            or type(source.get("size_bytes")) is not int or source["size_bytes"] < 0
            or source.get("mode") != mode or mode not in MODE_FIELDS
            or source.get("filename") != filename or not isinstance(filename, str) or not filename
            or not isinstance(source.get("sheet"), str)):
        raise ImportError("来源元数据无效")
    if source.get("parser_version") in (pdf_import.PROFILE, *pdf_text_observations.PROFILES):
        reader = pdf_import if source["parser_version"] == pdf_import.PROFILE else pdf_text_observations
        if rows or not reader.valid_source(filename, source["size_bytes"], mode, mapping,
                                           source["sheet"], source["row_kind"]):
            raise ImportError("PDF 来源只能保存待核对候选")
        return source
    if source.get("parser_version") == pdf_text_import.PROFILE:
        if (not pdf_text_import.valid_source(filename, source["size_bytes"], mode, mapping, source["sheet"], source["row_kind"])
                or not 1 <= len(rows) <= pdf_text_import.MAX_ROWS
                or any(row.get("_source_row") != number or row.get("_source_sheet") != ""
                       or row.get("_source_row_kind") != pdf_text_import.ROW_KIND
                       or row.get("_record_key") != table_import.record_key(pdf_text_import.MEMBER_PATH, source["sha256"], number)
                       for number, row in enumerate(rows, 1))):
            raise ImportError("PDF 交易来源位置或元数据无效")
        return source
    if (source.get("row_kind") not in ("csv_record", "worksheet_row", "archive_record", "table_record", "unknown")
            or (source.get("row_kind") == table_import.ROW_KIND) != table_source
            or (source.get("parser_version") in (*table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES)) != table_source
            or not isinstance(source.get("parser_version"), str) or not source["parser_version"]
            or not isinstance(mapping, dict)
            or any(k not in (table_import.mapping_fields(source["parser_version"]) if table_source
                             else (*MODE_FIELDS.get(mode, []), "_time2", "self_account", "self_name"))
                   or not isinstance(v, str) or not v.strip() for k, v in mapping.items())
            or (not table_source and not _validate(mapping, mode))
            or suffix not in {".csv", ".tsv", ".txt", ".xlsx", ".xls"} | rar_archive.ARCHIVE_SUFFIXES
            or (source.get("parser_version") in table_import.STANDALONE_XLS_PROFILES and suffix != ".xls")
            or (source.get("parser_version") in table_import.TRIAL_XLSX_PROFILES and suffix != ".xlsx")
            or (source.get("parser_version") == table_import.CODED_BANK_CSV_TRIAL_PROFILE and suffix != ".csv")
            or (suffix in (".xlsx", ".xls")) != bool(source.get("sheet"))
            or (source["row_kind"] == "worksheet_row" and suffix not in (".xlsx", ".xls"))
            or (source["row_kind"] == "csv_record" and suffix in {".xlsx", ".xls"} | rar_archive.ARCHIVE_SUFFIXES)
            or archive_suffix != (source["row_kind"] == "archive_record" or table_source and source["parser_version"] in table_archive.SUPPORTED_PROFILES)
            or (table_source and (source["parser_version"] in table_archive.SUPPORTED_PROFILES) != archive_suffix)
            or (suffix in (".rar", ".7z") and not (table_source and source["parser_version"] in table_import.NATIVE_OBSERVATION_PROFILES))):
        raise ImportError("来源元数据无效")
    if suffix == ".zip" and not table_source:
        from .feedback_import import SUPPORTED_PROFILES, MAPPING
        if source["parser_version"] not in SUPPORTED_PROFILES or mode != "B" or mapping != MAPPING:
            raise ImportError("反馈包来源规则无效")
    if source["parser_version"] in table_import.PHYSICAL_CSV_SOURCE_PROFILES and (
            rows or mode != "B" or mapping or suffix not in (".csv", ".tsv", ".txt")):
        raise ImportError("列数不同的原表仅可保存物理来源")
    # Rows come in the order of their source: only from the first that does not are the numbers met kept one by one.
    last, positions = 0, None
    for number, row in enumerate(rows):
        position = row.get("_source_row")
        if positions is None and type(position) is int and 0 < position <= last:
            positions = {earlier.get("_source_row") for earlier in itertools.islice(rows, number)}
        if (type(position) is not int or position <= 0 or positions is not None and position in positions
                or row.get("_source_sheet") != source["sheet"]
                or row.get("_source_row_kind") != source["row_kind"]):
            raise ImportError("来源行号或工作表无效")
        if source["row_kind"] in ("archive_record", "table_record") and not re.fullmatch(r"[0-9a-f]{64}", row.get("_record_key", "")):
            raise ImportError("反馈包记录身份无效")
        if positions is None:
            last = position
        else:
            positions.add(position)
        if _row_refs is not None:
            _row_refs.append(row)
    return source


def _csv_filename(filename):
    return isinstance(filename, str) and bool(filename) and Path(filename).suffix.lower() in (".csv", ".tsv", ".txt", "")


def _flow_insert_values(row):
    return (row["trade_no"], row["trade_time"], row["payer_name"], row["payer_account"], row.get("payer_bank") or "",
            row["payee_name"], row["payee_account"], row.get("payee_bank") or "",
            row["amount"], row.get("balance"), _currency_or(row.get("currency"), "CNY"), row.get("summary") or "",
            row.get("channel") or "", row.get("self_account") or "", row.get("self_name") or "",
            row.get("trade_time_utc"), row.get("trade_time_original"), row.get("trade_time_offset"))


def _verify_posting_links(con, case_id, rows, posting_links):
    """Recheck, inside the write transaction, every link to an existing flow.

    A preview may name an observation that another carrier already supports.
    Between preview and confirmation that flow can be withdrawn or changed;
    the whole import then fails instead of linking to a different fact or
    silently creating new money. The user re-previews the current state.
    The link was chosen by the duplicate reading, so a time written with
    ``T`` on one side and a space on the other is the same fact here too.
    """
    if not posting_links:
        return
    wanted = sorted({int(fid) for fid in posting_links.values()})
    stored = {}
    cursor = con.execute("""select v.*, exists(select 1 from flow_sources f join import_source_operations op
              on op.case_id=f.case_id and op.source_id=f.source_id and op.active
              where f.case_id=v.case_id and f.flow_id=v.id) supported
        from flows v where v.case_id=? and v.id in (select unnest(?::bigint[]))""", [case_id, wanted])
    names = [column[0] for column in cursor.description]
    for values in cursor.fetchall():
        record = dict(zip(names, values))
        stored[record["id"]] = record
    for row in rows:
        fid = posting_links.get(row.get("_source_row"))
        if fid is None:
            continue
        prior = stored.get(int(fid))
        if (prior is None or not prior["supported"]
                or _posting_key(row, default_currency="CNY") != _posting_key(prior)
                or any((row.get(field) or "") != (prior.get(field) or "") for field in ("self_account", "self_name"))):
            from .services.cases import ServiceError
            raise ServiceError(409, "posting_link_stale", "另一来源支撑的原观察已变化或已撤回，请重新预览后确认")


def _occurrence_history(con, case_id, fields, digests, *, trial_archive=False):
    """Fetch physical candidates, leaving scope and complete facts to the writer."""
    from . import evidence_resolution, table_import
    profiles = evidence_resolution.OCCURRENCE_PROFILES
    parameters = {"cid": case_id}
    member_filter = trial_fields = ""
    if trial_archive:
        # A trial leaf is keyed by profile and family across carriers. Its
        # competition is not bounded by the digest of the uploaded member.
        profiles = profiles | table_import.TRIAL_TABLE_PROFILES
        trial_fields = f""",s.parser_version,json_extract_string(r.details_json,'$.{table_import.TRIAL_MEMBER_PROFILE_FIELD}'),
            json_extract_string(r.details_json,'$.evidence_family'),exists(select 1 from import_source_operations op
                where op.case_id=s.case_id and op.source_id=s.source_id and op.active)"""
    elif digests is not None:
        # A direct commit_rows caller may lack a member manifest (None).
        if not digests:
            return
        member_filter = "and m.sha256 in (select unnest($digests::varchar[]))"
        parameters["digests"] = digests
    parameters["profiles"] = sorted(profiles)
    # Build on the selected member keys, then on the narrow links, never on the
    # details of the journal or the full case's financial rows. record_no owns the link; source_row
    # is its physical position in the member.
    cursor = con.execute(f"""
        with wanted as materialized (
            select m.case_id,m.source_id,m.member_path,m.sha256,i.parser_version
            from import_members m join import_sources i using(case_id,source_id)
            where m.case_id=$cid and i.parser_version in (select unnest($profiles::varchar[])) {member_filter}
        ), linked as materialized (
            select f.case_id,s.sha256,r.source_row,f.flow_id,json_extract_string(r.details_json,'$.occurrence_scope') as scope
                   {trial_fields}
            from import_records r join wanted s using(case_id,source_id,member_path)
            join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
            where r.case_id=$cid and r.disposition in ('imported','duplicate')
        )
        select l.* exclude(case_id),{','.join('v.' + name for name in fields)}
        from flows v join linked l on v.case_id=l.case_id and v.id=l.flow_id
        where v.case_id=$cid order by l.flow_id""", parameters)
    while batch := cursor.fetchmany(4096):
        yield from batch


def commit_rows(filename, mode, rows, stats=None, progress_cb=None, case_id=1, provenance=None,
                standalone_csv_keys=None, *, refresh_source_index=True, trial_occurrence_links=None,
                verified_reference_rows=(), posting_keys=None, posting_links=None,
                occurrence_digests=None):
    """去重后分批入库（去重范围为当前案件内），progress_cb(done, total) 汇报进度。
    去重规则：所有导入列完全一致才判为重复——任一列（如余额、摘要、对手）不同均视为不同流水。"""
    from . import pdf_text_import, table_archive, table_import
    from . import evidence_resolution
    from .import_staging import StagedSequence
    trial_occurrence_links = trial_occurrence_links or {}
    # Keep canonical objects alive until the unchanged requested rebuild.
    posting_keys = posting_keys or {}
    posting_links = posting_links or {}
    validated_rows = None
    if (type(rows) is StagedSequence and type(provenance) is dict
            and type(provenance.get("row_kind")) is str and provenance["row_kind"] == table_import.ROW_KIND
            and type(provenance.get("parser_version")) is str
            and (type(standalone_csv_keys) is dict and provenance["parser_version"] in table_archive.SUPPORTED_PROFILES
                 # A single table's new rows are all held for the insertion anyway (``final``): held from here on, and
                 # its repeated ones too until they are told apart, each row is unpacked once.
                 or standalone_csv_keys is None and provenance["parser_version"] in table_import.SUPPORTED_PROFILES)
            and provenance["parser_version"] not in evidence_resolution.OCCURRENCE_PROFILES):
        validated_rows = []
    if provenance is None:
        source = None
    elif validated_rows is None:
        source = _provenance_metadata(provenance, filename, mode, rows)
    else:
        source = _provenance_metadata(provenance, filename, mode, rows, _row_refs=validated_rows)
    if source and rows and not trial_occurrence_links and not verified_reference_rows:
        from . import two_ended_reversals
        if two_ended_reversals.registered(source.get("readings") or {}, source["parser_version"]):
            repeats = two_ended_reversals.repeated_links(case_id, rows)
            if repeats:
                posting_links = {**repeats, **posting_links}
    reference_rows = {}
    if verified_reference_rows:
        if (type(verified_reference_rows) is not dict or not source
                or source["parser_version"] != table_import.VOUCHER_REFERENCE_PROFILE
                or Path(filename).suffix.lower() != ".xlsx"):
            raise ImportError("独立凭证只可核对已登记的原工作簿")
        reference_rows = {row["_source_row"]: row for row in rows if row["_source_row"] in verified_reference_rows}
        if (reference_rows.keys() != verified_reference_rows.keys()
                or any(row["trade_no"] for row in reference_rows.values())
                or any(not table_import.VERIFIED_REFERENCE_OCCURRENCE_FORMAT.fullmatch(value)
                       for value in verified_reference_rows.values())):
            raise ImportError("独立凭证记录的原主号或行范围已变化")
    if isinstance(rows, StagedSequence) and source is not None and source["parser_version"] in evidence_resolution.OCCURRENCE_PROFILES:
        if standalone_csv_keys is not None:
            raise ImportError("证据来源不接受历史CSV替代身份")
        return _commit_staged_evidence(filename, mode, rows, stats, progress_cb, case_id, source,
                                       refresh_source_index=refresh_source_index, trial_occurrence_links=trial_occurrence_links,
                                       posting_keys=posting_keys, posting_links=posting_links,
                                       occurrence_digests=occurrence_digests)
    if standalone_csv_keys is not None:
        if (source is None or source["row_kind"] != table_import.ROW_KIND
                or source["parser_version"] not in table_archive.SUPPORTED_PROFILES
                or not isinstance(standalone_csv_keys, dict)
                or set(standalone_csv_keys) != {row["_source_row"] for row in rows}
                or any(type(position) is not int or position <= 0 or not isinstance(key, str)
                       or not re.fullmatch(r"[0-9a-f]{64}", key)
                       for position, key in standalone_csv_keys.items())):
            raise ImportError("反馈包CSV记录身份无效")
    with db.transaction() as con:
        if not db.q("select id from cases where id = ?", [case_id]):
            raise ImportError("案件不存在，无法导入流水")
        _verify_posting_links(con, case_id, rows, posting_links)
        key_cols = ("trade_no, trade_time, payer_name, payer_account, payer_bank, "
                    "payee_name, payee_account, payee_bank, amount, balance, currency, summary, channel, trade_time_utc, trade_time_original, trade_time_offset")
        pdf_text = source is not None and source["parser_version"] == pdf_text_import.PROFILE
        archive = source is not None and (pdf_text or source["row_kind"] == "archive_record"
                  or source["row_kind"] == "table_record" and source["parser_version"] in table_archive.SUPPORTED_PROFILES)
        from . import evidence_resolution
        evidence_source = source is not None and source["parser_version"] in evidence_resolution.OCCURRENCE_PROFILES
        existing, books = {}, {}
        compact_insert = False
        if evidence_source:
            fields = [name.strip() for name in key_cols.split(",")] + ["self_account", "self_name"]
            if source["parser_version"] == table_import.TRIAL_MEMBER_ARCHIVE_PROFILE:
                occurrence_digests = None
            for digest, position, fid, scope, *values in _occurrence_history(con, case_id, fields, occurrence_digests):
                stored = dict(zip(fields, values))
                # A time written with T or a space is one reading here, as in
                # the duplicate decision (Codex recheck of 99d0198, item 4).
                key = (evidence_resolution.occurrence_key(digest, position), scope or "", _posting_key(stored),
                       stored.get("self_account") or "", stored.get("self_name") or "")
                existing.setdefault(key, fid)
        elif archive:
            # A missing counterparty and equal visible fields cannot prove that
            # two source events are the same. Reuse only this exact member's
            # content/path/record identity; retain distinct source occurrences.
            envelope = source["row_kind"] == "table_record"
            has_history = con.execute("select 1 from flows where case_id=? limit 1", [case_id]).fetchone() is not None
            compact_insert = envelope and not has_history and type(rows) is StagedSequence
            query = """select r.record_key,f.flow_id from import_records r
                    join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id
                      and f.source_row=r.record_no
                    where r.case_id=? and r.disposition in ('imported','duplicate')"""
            parameters = [case_id]
            if envelope:
                # A prior ordinary CSV may have folded equal facts from two
                # physical rows into one flow. Reuse that flow at most once;
                # prefer an existing envelope assessment on later imports.
                # A shared physical key alone cannot establish equal facts
                # after an ordinary table's advanced mapping was changed.
                facts = [name.strip() for name in key_cols.split(",")] + ["self_account", "self_name"]
                archive_profiles = table_archive.PROFILE_PRECEDENCE
                table_profiles = sorted(table_import.SUPPORTED_PROFILES, reverse=True)
                supported = ",".join("?" for _ in (*archive_profiles, *table_profiles))
                precedence = " ".join(f"when ? then {rank}" for rank in range(len(archive_profiles)))
                query = ("select r.record_key,f.flow_id," + ",".join("v." + name for name in facts) + f"""
                    from import_records r
                    join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id
                      and f.source_row=r.record_no
                    join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
                    join flows v on v.case_id=r.case_id and v.id=f.flow_id
                    where r.case_id=? and r.disposition in ('imported','duplicate')
                    and s.parser_version in ({supported})
                    and r.record_key in (select unnest(?::varchar[]))
                    order by case s.parser_version {precedence} else {len(archive_profiles)} end,
                      f.flow_id, r.record_no""")
                parameters += [*archive_profiles, *table_profiles]
            else:
                if pdf_text:
                    query += """ and exists(select 1 from import_sources p where p.case_id=r.case_id
                        and p.source_id=r.source_id and p.parser_version=?)"""
                    parameters.append(pdf_text_import.PROFILE)
                query += " order by f.flow_id"
            requested = {row["_record_key"]: row for row in rows} if envelope and has_history else {}
            validated_rows = None
            if envelope:
                parameters += [list(requested), *archive_profiles]
            reused_ids = set()
            cursor = con.execute(query, parameters)
            while candidates := cursor.fetchmany(1024):
                for key, fid, *values in candidates:
                    if key in existing:
                        continue
                    if envelope:
                        requested_row = requested.get(key)
                        if requested_row is None or fid in reused_ids:
                            continue
                        stored = dict(zip(facts, values))
                        if (_row_key(stored) != _row_key(requested_row, default_currency="CNY")
                                or any((stored.get(field) or "") != (requested_row.get(field) or "")
                                       for field in ("self_account", "self_name"))):
                            continue
                    existing[key] = fid
                    reused_ids.add(fid)
            if envelope and has_history and standalone_csv_keys:
                # Reserve every exact archive match first. A fallback must
                # never consume a flow needed by a later exact physical key.
                pending = {}
                for key, row in requested.items():
                    if key not in existing:
                        pending[key] = (standalone_csv_keys[row["_source_row"]],
                                        _row_key(row, default_currency="CNY"),
                                        row.get("self_account") or "", row.get("self_name") or "")
                if pending:
                    # Only ordinary CSV journals qualify, never another
                    # archive path, Excel sheet, or a merely similar source.
                    csv_profiles = [profile for profile in table_profiles if profile not in table_import.STANDALONE_XLS_PROFILES]
                    supported = ",".join("?" for _ in csv_profiles)
                    signatures, available = set(pending.values()), {}
                    cursor = con.execute("select r.record_key,f.flow_id,m.sha256,r.source_row,s.filename," + ",".join("v." + name for name in facts) + f"""
                        from import_records r
                        join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id
                          and f.source_row=r.record_no
                        join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
                        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id
                          and m.member_path=r.member_path
                        join flows v on v.case_id=r.case_id and v.id=f.flow_id
                        where r.case_id=? and r.disposition in ('imported','duplicate')
                          and s.row_kind=? and s.sheet='' and s.parser_version in ({supported})
                          and r.member_path='table.csv' and m.role='table'
                          and m.encoding in ('utf-8-sig','gb18030','utf-16') and m.sha256=s.sha256
                        order by f.flow_id,r.record_no""", [case_id, table_import.ROW_KIND, *csv_profiles])
                    while candidates := cursor.fetchmany(1024):
                        for key, fid, digest, position, prior_filename, *values in candidates:
                            if (fid in reused_ids or not _csv_filename(prior_filename)
                                    or key != table_import.record_key("table.csv", digest, position)):
                                continue
                            stored = dict(zip(facts, values))
                            signature = (key, _row_key(stored), stored.get("self_account") or "",
                                         stored.get("self_name") or "")
                            if signature in signatures:
                                available.setdefault(signature, deque()).append(fid)
                    # One flow can have multiple ordinary source links. Assign
                    # it by current source order, not by the old link order.
                    for key, signature in pending.items():
                        matches = available.get(signature)
                        while matches and matches[0] in reused_ids:
                            matches.popleft()
                        if matches:
                            fid = matches.popleft()
                            existing[key] = fid
                            reused_ids.add(fid)
        else:
            # Bound standalone history by the requested triples. The full
            # Python fingerprint still decides every duplicate.
            requested = set()
            for row in rows:
                key = tuple(row.get(field) or "" for field in ("trade_no", "payer_account", "payee_account"))
                # Stored columns are VARCHAR. Coercing a truthy scalar
                # would invent matches absent from _row_key equality.
                if all(isinstance(value, str) for value in key):
                    # A placeholder number states none (F77): it meets stored
                    # blank and placeholder numbers, which _posting_key decides.
                    requested.add(("", *key[1:]) if key[0] and _trade_placeholder(key[0]) else key)
            parameters = [[key[index] for key in requested] for index in range(3)] + [case_id]
            del requested
            trial_guard = ""
            if source is not None and source["parser_version"] in table_import.TRIAL_TABLE_PROFILES:
                trial_guard = f"""and not exists (select 1 from flow_sources f
                    join import_sources s using(case_id,source_id)
                    join import_source_operations op using(case_id,source_id)
                    join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
                    where f.case_id=flows.case_id and f.flow_id=flows.id and op.active
                      and s.parser_version=? and case when r.case_id=? then
                        json_extract_string(r.details_json,'$.{table_import.TRIAL_MEMBER_PROFILE_FIELD}') end is not null)"""
                parameters += [table_import.TRIAL_MEMBER_ARCHIVE_PROFILE, case_id]
            # The scan of import_records reads every case. Parse a record's
            # details only inside this case; another case's damaged details
            # must not fail this import.
            parameters.append(case_id)
            reference_field = table_import.VERIFIED_REFERENCE_OCCURRENCE
            cursor = con.execute(f"""select id,{key_cols},self_account from flows semi join (
                select unnest(?::varchar[]) wanted_trade_no,
                       unnest(?::varchar[]) wanted_payer_account,
                       unnest(?::varchar[]) wanted_payee_account
                ) wanted on (coalesce(flows.trade_no,'')=wanted.wanted_trade_no
                  -- A blank or placeholder number meets stored blank and
                  -- placeholder numbers (F77). A placeholder holds no
                  -- digit but zeros (is_placeholder), so a stored number with
                  -- another ASCII digit is never one: the history stays bounded (review of 80d22fda).
                  or wanted.wanted_trade_no='' and not regexp_matches(coalesce(flows.trade_no,''), '[1-9]'))
                  and coalesce(flows.payer_account,'')=wanted.wanted_payer_account
                  and coalesce(flows.payee_account,'')=wanted.wanted_payee_account
                where case_id = ? {trial_guard}
                  and (coalesce(trade_no,'')<>'' or not exists (
                    select 1 from flow_sources f join import_records r
                      on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
                    join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id and op.active
                    where f.case_id=flows.case_id and f.flow_id=flows.id
                      and r.disposition in ('imported','duplicate')
                      and case when r.case_id=? then
                        json_extract_string(r.details_json,'$.{reference_field}') end is not null))
                order by id""", parameters)
            del parameters
            names = [column[0] for column in cursor.description]
            while candidates := cursor.fetchmany(1024):
                for values in candidates:
                    record = dict(zip(names, values))
                    existing.setdefault(_ledger_key(books, record), record["id"])
            if reference_rows:
                by_key = {verified_reference_rows[number]: row for number, row in reference_rows.items()}
                fields = (*map(str.strip, key_cols.split(",")), "self_account", "self_name")
                reference_fields = ",".join("v." + field for field in fields)
                cursor = con.execute(f"""select json_extract_string(r.details_json,'$.{reference_field}'),v.id,
                    {reference_fields} from import_records r
                    join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
                    join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id and op.active
                    join flows v on v.case_id=f.case_id and v.id=f.flow_id
                    where r.case_id=? and json_extract_string(r.details_json,'$.{reference_field}')
                      in (select unnest(?::varchar[]))
                      and r.disposition in ('imported','duplicate')
                      and json_extract_string(r.details_json,'$.{table_import.VERIFIED_REFERENCE_DETAIL}')=?
                    order by v.id""", [case_id, list(by_key), table_import.VERIFIED_REFERENCE_POLICY])
                for occurrence, flow_id, *values in cursor.fetchall():
                    requested, stored = by_key[occurrence], dict(zip(fields, values, strict=True))
                    if (_row_key(requested, default_currency="CNY") == _row_key(stored)
                            and all((requested[field] or "") == (stored[field] or "") for field in fields[-2:])):
                        existing.setdefault(("verified_reference_row", occurrence), flow_id)

        seen, final, references, dup = {}, [], [], 0
        batch_accts, self_map = set(), {}
        for r in rows:
            if account := (r.get("self_account") or "").strip():
                self_map.setdefault(account, (r.get("self_name") or "").strip())
            # Match the value insertion will persist, without reinterpreting
            # genuinely unknown currency values in an existing database.
            k = ((r["_occurrence_key"], r.get("_occurrence_scope") or "", _posting_key(r, default_currency="CNY"), r.get("self_account") or "", r.get("self_name") or "")
                 if evidence_source else r.get("_source_posting_record_key", r["_record_key"]) if archive else None)
            position = r.get("_source_row")
            if alias := posting_keys.get(position):
                if evidence_source:
                    k = (alias[1],alias[2] or "",_posting_key(r,default_currency="CNY"),r.get("self_account") or "",r.get("self_name") or "")
                elif archive:
                    k = alias[0]
                elif alias[0] == DISTINCT_REFERENCE:
                    k = (DISTINCT_REFERENCE, _posting_key(r, default_currency="CNY"), r.get("self_account") or "", alias[1])
            if k is None:
                # Match the value insertion will persist, without reinterpreting
                # genuinely unknown currency values in an existing database.
                k = _ledger_key(books, r, default_currency="CNY")
            if position in posting_links:
                k = ("verified_registered_posting", posting_links[position])
                existing[k] = posting_links[position]
            if r.get("_source_row") in reference_rows:
                k = ("verified_reference_row", verified_reference_rows[r["_source_row"]])
            elif previous := trial_occurrence_links.get(r.get("_source_row")):
                k = ("trial_occurrence", previous)
                existing[k] = previous
            if k in existing or k in seen:
                dup += 1
                if source:
                    references.append((r["_source_row"], k, "duplicate"))
                continue
            seen[k] = len(final)
            if compact_insert:
                # Keep insert values only. The staged row and its journal
                # are independently replayed for write verification.
                final.append(_flow_insert_values(r))
                for account in (r["payer_account"], r["payee_account"]):
                    if account:
                        batch_accts.add(account)
            else:
                final.append(r)
            if source:
                references.append((r["_source_row"], k, "imported"))
        validated_rows = None
        if rows:
            del r, k

        # Allocate IDs in one query so provenance can refer to the exact rows
        # inserted, including duplicates later in the same source file.
        flow_ids = [record[0] for record in con.execute(
            "select nextval('flow_seq') from range(?)", [len(final)]).fetchall()]
        # The index lookup is no longer needed after allocation. Reuse its
        # dictionary rather than retaining a second full key-to-ID map.
        final_ids = seen
        for key, index in final_ids.items():
            final_ids[key] = flow_ids[index]
        if final_ids:
            del key, index
        # Exact field comparisons and ID allocation are finished. Preserve the
        # same ordered source links, without carrying all fingerprints (and
        # their copied time/Decimal values) through the database write phase.
        for index, (position, key, disposition) in enumerate(references):
            references[index] = (position, existing.get(key, final_ids.get(key)), disposition)
        if references:
            del position, key, disposition
        del existing, final_ids, seen, books
        if source:
            con.execute("insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,mapping_json,sheet,parser_version,row_kind,origin,imported_at,readings_json) values (?,?,?,?,?,?,?,?,?,?,'upload',current_timestamp at time zone 'UTC',?)",
                        [source["source_id"], case_id, filename, source["sha256"], source["size_bytes"], mode,
                         json.dumps(source["mapping"], ensure_ascii=False, sort_keys=True), source["sheet"], source["parser_version"], source["row_kind"],
                         readings_json(source)])

        batch_id = (source or {}).get("batch_id") or db.q("select nextval('batch_seq') id")[0]["id"]
        db.x("insert into batches(id, case_id, filename, mode, rows_total, rows_imported, rows_skipped, rows_dup) values (?,?,?,?,?,?,?,?)",
             [batch_id, case_id, filename, mode,
              (stats or {}).get("total", len(rows)), len(final), (stats or {}).get("skipped", 0), dup])
        if final:
            # 批量插入，保持整批事务边界。
            cols = ["id", "case_id", "batch_id", "trade_no", "trade_time", "payer_name", "payer_account", "payer_bank",
                    "payee_name", "payee_account", "payee_bank", "amount", "balance", "currency", "summary", "channel",
                    "self_account", "self_name", "trade_time_utc", "trade_time_original", "trade_time_offset"]
            for i in range(0, len(final), WRITE_CHUNK):
                insert_values = final[i:i + WRITE_CHUNK]
                if not compact_insert:
                    insert_values = map(_flow_insert_values, insert_values)
                data = [[fid, case_id, batch_id, *values]
                        for fid, values in zip(flow_ids[i:i + WRITE_CHUNK], insert_values)]
                del insert_values
                df_ins = pd.DataFrame(data, columns=cols)
                del data
                df_ins["trade_time"] = pd.to_datetime(df_ins["trade_time"])
                df_ins["trade_time_utc"] = pd.to_datetime(df_ins["trade_time_utc"])
                # Preserve the exact Decimal-to-text bridge in every chunk.
                for field in ("amount", "balance"):
                    df_ins[field] = df_ins[field].astype("string")
                db.set_busy(True)
                try:
                    db.insert_dataframe("flows", df_ins, cols)
                finally:
                    db.set_busy(False)
                del df_ins
                if progress_cb:
                    progress_cb(min(i + WRITE_CHUNK, len(final)), len(final))
        if references:
            columns = ["case_id", "source_id", "source_row", "flow_id", "disposition"]
            for offset in range(0, len(references), WRITE_CHUNK):
                reference_frame = pd.DataFrame(
                    [[case_id, source["source_id"], position, fid, disposition]
                     for position, fid, disposition in references[offset:offset + WRITE_CHUNK]], columns=columns)
                db.insert_dataframe("flow_sources", reference_frame, columns)
                del reference_frame
        st = dict(stats or {})
        st.update({"ok": len(final), "rows_dup": dup, "batch_id": batch_id})
        # 导入时声明的本方账号（"本方账号"列中出现过的账号）→ 主账号候选。
        # 本方账号列（交易账号）出现的全部账号均视为本次导出的本方账号，默认全部标记；
        # 导入预览界面会列出清单供勾选确认，可取消非主账号。
        # 注意：本方账号声明是"文件级"属性——即使全部行因去重被跳过，
        # 文件声明的本方账号仍应标记（重复导入时标记保持/确认，不丢失）
        st["self_accounts"] = [{"account": a, "name": n} for a, n in self_map.items()]
        st["self_accounts_count"] = len(self_map)
        # 主账号匹配：本批次中出现、且已被标记为主账号的账号数（标记跟随账号，自动保持）
        if not compact_insert:
            for r in final:
                if r.get("payer_account"):
                    batch_accts.add(r["payer_account"])
                if r.get("payee_account"):
                    batch_accts.add(r["payee_account"])
        if batch_accts:
            mains = {r["account"] for r in db.q("select account from main_accounts where case_id = ?", [case_id])}
            st["main_matched"] = sorted(batch_accts & mains)
            st["accounts_in_batch"] = len(batch_accts)
        from . import analysis_snapshot
        analysis_snapshot.invalidate(case_id, refresh_source_index=refresh_source_index)
        return st


def _staged_identity_digest(encoded):
    return hashlib.sha256(encoded).digest()


class _StagedIdentityIndex:
    """Candidate lookup only; every hit verifies the complete encoded identity.

    A rowid table keeps the compressed identity out of the B-tree search key.
    This index belongs to one writer and uses its existing bounded scratch.
    """
    def __init__(self, store):
        self.store = store
        store._check()
        store._namespace += 1
        self.namespace = str(store._namespace)
        store._con.execute("""create table if not exists evidence_identities(
            namespace text, digest blob, identity blob, flow_id integer)""")
        store._con.execute("""create index if not exists evidence_identity_candidates
            on evidence_identities(namespace,digest)""")
        self.pending = {}
        self.pending_bytes = 0

    def get(self, key):
        from .import_staging import _encode_value, _unpack_value
        self.store._check()
        encoded = _encode_value(key)
        if encoded in self.pending:
            return self.pending[encoded][2]
        self.store.read_queries += 1
        cursor = self.store._con.execute("""select identity,flow_id from evidence_identities
            where namespace=? and digest=? order by rowid""",
            (self.namespace, _staged_identity_digest(encoded)))
        try:
            for payload, flow_id in cursor:
                if _unpack_value(payload) == encoded:
                    return flow_id
        finally:
            cursor.close()
        return None

    def add(self, key, flow_id):
        from .import_staging import _encode_value, PLAN_CHUNK, PLAN_CHUNK_BYTES
        self.store._check()
        encoded = _encode_value(key)
        if self.pending and self.pending_bytes + len(encoded) > PLAN_CHUNK_BYTES:
            self.flush()
        digest = _staged_identity_digest(encoded)
        payload = len(encoded).to_bytes(8, "big") + zlib.compress(encoded, 1)
        self.pending[encoded] = (digest, payload, flow_id)
        self.pending_bytes += len(encoded)
        self.store.index_encoded_bytes += len(digest) + len(payload) + len(_encode_value(flow_id))
        if len(self.pending) >= PLAN_CHUNK or self.pending_bytes >= PLAN_CHUNK_BYTES:
            self.flush()

    def flush(self):
        self.store._check()
        if self.pending:
            self.store._con.executemany("insert into evidence_identities values (?,?,?,?)",
                ((self.namespace, digest, payload, flow_id)
                 for digest, payload, flow_id in self.pending.values()))
            self.store.write_batches += 1
            self.pending.clear()
            self.pending_bytes = 0


def _commit_staged_evidence(filename, mode, rows, stats, progress_cb, case_id, source, *, refresh_source_index=True,
                            trial_occurrence_links=None, posting_keys=None, posting_links=None,
                            occurrence_digests=None):
    """Bounded writer, retaining one source/batch and the caller's transaction."""
    from . import evidence_resolution, analysis_snapshot, table_import
    from .import_staging import PLAN_CHUNK_BYTES, _encode_value
    trial_occurrence_links = trial_occurrence_links or {}
    fields = ["trade_no", "trade_time", "payer_name", "payer_account", "payer_bank",
              "payee_name", "payee_account", "payee_bank", "amount", "balance", "currency", "summary", "channel",
              "self_account", "self_name", "trade_time_utc", "trade_time_original", "trade_time_offset"]
    def identity(row, occurrence, scope, *, incoming=False):
        # T or a space in an explicit-offset time is one reading (Codex recheck of 99d0198, item 4).
        facts = _posting_key(row, default_currency="CNY" if incoming else "")
        if occurrence.startswith(evidence_resolution.TRIAL_LEAF_OCCURRENCE_PREFIX):
            return occurrence, facts
        return occurrence, scope or "", facts, row.get("self_account") or "", row.get("self_name") or ""
    with db.transaction() as con:
        if not db.q("select id from cases where id=?", [case_id]):
            raise ImportError("案件不存在，无法导入流水")
        _verify_posting_links(con, case_id, rows, posting_links)
        known = _StagedIdentityIndex(rows.store)
        trial_archive = source["parser_version"] == table_import.TRIAL_MEMBER_ARCHIVE_PROFILE
        ambiguous = None
        for digest, position, fid, scope, *facts in _occurrence_history(
                con, case_id, fields, occurrence_digests, trial_archive=trial_archive):
            leaf = None
            if trial_archive:
                parent, leaf_profile, family, active, *facts = facts
                if active:
                    leaf = evidence_resolution.trial_leaf_occurrence_key(
                        leaf_profile if parent == table_import.TRIAL_MEMBER_ARCHIVE_PROFILE else parent, family)
                if leaf is None and parent in table_import.TRIAL_TABLE_PROFILES:
                    continue
            key = identity(dict(zip(fields, facts)), leaf or evidence_resolution.occurrence_key(digest, position), scope)
            earlier = known.get(key)
            if earlier is None:
                known.add(key, fid)
            elif leaf and earlier != fid:
                if ambiguous is None:
                    ambiguous = rows.store.mapping()
                ambiguous.add(key)
        con.execute("insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,mapping_json,sheet,parser_version,row_kind,origin,imported_at,readings_json) values (?,?,?,?,?,?,?,?,?,?,'upload',current_timestamp at time zone 'UTC',?)",
                    [source["source_id"], case_id, filename, source["sha256"], source["size_bytes"], mode,
                     json.dumps(source["mapping"], ensure_ascii=False, sort_keys=True), source["sheet"], source["parser_version"], source["row_kind"],
                     readings_json(source)])
        batch_id = source.get("batch_id") or con.execute("select nextval('batch_seq')").fetchone()[0]
        con.execute("insert into batches(id,case_id,filename,mode,rows_total,rows_imported,rows_skipped,rows_dup) values (?,?,?,?,?,0,?,0)",
                    [batch_id, case_id, filename, mode, (stats or {}).get("total", len(rows)), (stats or {}).get("skipped", 0)])
        columns = ["id", "case_id", "batch_id", *fields]
        ref_columns = ["case_id", "source_id", "source_row", "flow_id", "disposition"]
        self_map, batch_accounts = {}, set()
        imported = duplicate = 0
        pending, final, references = {}, [], []
        encoded_bytes = 0
        def write_chunk():
            nonlocal imported
            ids = [item[0] for item in con.execute("select nextval('flow_seq') from range(?)", [len(final)]).fetchall()]
            for key, index in pending.items():
                known.add(key, ids[index])
            if final:
                data = []
                for fid, row in zip(ids, final):
                    values = [row.get(name) for name in fields]
                    for index, name in enumerate(fields):
                        if name not in {"trade_time", "amount", "balance", "trade_time_utc", "trade_time_original", "trade_time_offset"}:
                            values[index] = _currency_or(values[index], "CNY") if name == "currency" else values[index] or ""
                    data.append([fid, case_id, batch_id, *values])
                frame = pd.DataFrame(data, columns=columns)
                frame["trade_time"] = pd.to_datetime(frame["trade_time"])
                frame["trade_time_utc"] = pd.to_datetime(frame["trade_time_utc"])
                for field in ("amount", "balance"):
                    frame[field] = frame[field].astype("string")
                db.set_busy(True)
                try:
                    db.insert_dataframe("flows", frame, columns)
                finally:
                    db.set_busy(False)
                imported += len(final)
            if references:
                frame = pd.DataFrame([[case_id, source["source_id"], position,
                    ids[value] if local else value, disposition]
                    for position, value, local, disposition in references], columns=ref_columns)
                db.insert_dataframe("flow_sources", frame, ref_columns)
            pending.clear()
            final.clear()
            references.clear()
        for row in rows:
            size = len(_encode_value(row))
            if references and (len(references) >= WRITE_CHUNK or encoded_bytes + size > PLAN_CHUNK_BYTES):
                write_chunk()
                encoded_bytes = 0
            position = row["_source_row"]
            alias = (posting_keys or {}).get(position)
            occurrence, scope = (alias[1],alias[2]) if alias else (row["_occurrence_key"],row.get("_occurrence_scope"))
            key = identity(row, occurrence, scope, incoming=True)
            if ambiguous is not None and key in ambiguous:
                from .services.cases import ServiceError
                raise ServiceError(409, "trial_occurrence_ambiguous", "同一原件的等值记录已有多条流水，无法确定唯一来源链接")
            old = trial_occurrence_links.get(position) or (posting_links or {}).get(position) or known.get(key)
            if old is not None:
                duplicate += 1
                references.append((row["_source_row"], old, False, "duplicate"))
            elif key in pending:
                duplicate += 1
                references.append((row["_source_row"], pending[key], True, "duplicate"))
            else:
                pending[key] = len(final)
                references.append((row["_source_row"], len(final), True, "imported"))
                final.append(row)
                batch_accounts.update(value for value in (row.get("payer_account"), row.get("payee_account")) if value)
            account = (row.get("self_account") or "").strip()
            if account:
                self_map.setdefault(account, (row.get("self_name") or "").strip())
            encoded_bytes += size
        if references:
            write_chunk()
        con.execute("update batches set rows_imported=?,rows_dup=? where case_id=? and id=?", [imported, duplicate, case_id, batch_id])
        result = dict(stats or {})
        result.update(ok=imported, rows_dup=duplicate, batch_id=batch_id,
                      self_accounts=[{"account": account, "name": name} for account, name in self_map.items()],
                      self_accounts_count=len(self_map))
        if batch_accounts:
            mains = {item["account"] for item in db.q("select account from main_accounts where case_id=?", [case_id])}
            result.update(main_matched=sorted(batch_accounts & mains), accounts_in_batch=len(batch_accounts))
        if progress_cb:
            progress_cb(imported, imported)
        analysis_snapshot.invalidate(case_id, refresh_source_index=refresh_source_index)
        return result
