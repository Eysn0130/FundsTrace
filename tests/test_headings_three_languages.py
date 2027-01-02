"""The same rows under headings in Chinese, pinyin and English give the same money. Every row is synthetic."""
import csv
import io

import pytest

from app import balance_chain, db, importer, table_import
from test_cross_source_support import register

OWN, PEER = "6217000000000000011", "6217000000000000033"
HEADINGS = {
    "chinese": ["交易时间", "本方账号", "对方账号", "对方户名", "收付标志", "交易金额", "交易后余额", "币种", "摘要"],
    "pinyin": ["jiaoyishijian", "benfangzhanghao", "duifangzhanghao", "duifanghuming", "shoufubiaozhi", "jiaoyijine", "jiaoyihouyue", "bizhong", "zhaiyao"],
    "initials": ["JYSJ", "BFZH", "DFZH", "DFHM", "SFBZ", "JYJE", "YE", "BZ", "zhaiyao"],
    "english": ["Transaction Time", "Own Account", "Counterparty Account", "Counterparty Name", "Debit/Credit", "Transaction Amount",
                "Running Balance", "Currency", "Description"],
    "export": ["trx_time", "self_account", "cpty_account", "cpty_name", "dr_cr", "trx_amt", "running_balance", "currency", "memo"]}
MOVES = [("01 09:00", "收", "500.00", "500.00"), ("02 09:00", "付", "20.00", "480.00"), ("03 09:00", "付", "30.00", "450.00"), ("04 09:00", "收", "7.00", "457.00"),
         ("05 09:00", "付", "11.00", "446.00"), ("06 09:00", "收", "3.00", "449.00"), ("07 09:00", "付", "9.00", "440.00")]


def _table(language, moves, *, flags=True):
    text = io.StringIO()
    rows = [HEADINGS[language], *([f"2030-05-{day}:00", OWN, PEER, "合成丙土", way, amount, balance, "CNY", "转账"] for day, way, amount, balance in moves)]
    csv.writer(text).writerows(row if flags else row[:4] + row[5:] for row in rows)
    return text.getvalue().encode("utf-8-sig")


def _read(body):
    plan = table_import.parse(body, suffix=".csv", _amount_sign=True, _structure_reading=True)
    return ([(row["_source_row"], row["payer_account"], row["payee_account"], row["amount"], row["balance"], row["currency"]) for row in plan["rows"]],
            [(row["source_row"], row["disposition"], row["reason_code"], row["details"].get("source_balance_aside"),
              bool(row["details"].get("amount_sign_question"))) for row in plan["records"]])


@pytest.mark.parametrize("language", list(HEADINGS)[1:])
def test_balances_tell_the_direction_whatever_language_heads_them(language):
    """Without a flag column only the balances say which way each amount went; the first row has nothing before it."""
    flows, records = _read(_table(language, MOVES, flags=False))
    assert (flows, records) == _read(_table("chinese", MOVES, flags=False))
    assert [row[1] == OWN for row in flows] == [way == "付" for _, way, *_ in MOVES[1:]] and not any(aside for *_, aside, _ in records)


@pytest.mark.parametrize("language", list(HEADINGS)[1:])
def test_one_wrong_flag_is_read_alike(language):
    wrong = [*MOVES[:3], ("04 09:00", "付", "7.00", "457.00"), *MOVES[4:]]
    flows, records = _read(_table(language, wrong))
    assert (flows, records) == _read(_table("chinese", wrong)) and flows[3][1:3] == (PEER, OWN)


@pytest.mark.parametrize("language", [*HEADINGS, "余额/元", "交易后余额元"])
def test_a_row_printed_twice_counts_once_and_two_equal_payments_twice(client, make_case, language):
    """On the 8th two payments of 5.00, each with a balance of its own; on the 9th one, printed twice with the same balance."""
    moves = [*MOVES, ("08 10:00", "付", "5.00", "435.00"), ("08 10:00", "付", "5.00", "430.00"), ("09 10:00", "付", "5.00", "425.00"), ("09 10:00", "付", "5.00", "425.00")]
    case = make_case(f"SYN headings {language}")
    body = _table(language, moves) if language in HEADINGS else _table("chinese", moves).replace("交易后余额".encode(), language.encode())
    register(client, case, ("book.csv", body))
    assert db.q_raw("select count(*) n,sum(amount)::varchar total from effective_flows where case_id=?", [case]) == [{"n": 10, "total": "595.00"}]


@pytest.mark.parametrize("heading,runs", [
    ("zhanghuyue", True), ("余额/元", True), ("余额/单位：元", True), ("账户余额万元", True), ("可用余额/元", False), ("余额/笔", False), ("Zhang Hu Yu E", True), ("JYHYE", True), ("ye", True), ("RUNNING-BALANCE(CNY)", True), ("closing_balance", True),
    ("keyongyue", False), ("KYYE", False), ("Available_Balance", False), ("yue", False), ("可用余额", False)])
def test_only_a_running_balance_feeds_the_chain(heading, runs):
    assert balance_chain.eligible_heading(heading) is runs


def test_every_spelling_read_as_a_running_balance_proves_something():
    """The reader and the chain clean a heading alike; a deposit account's balance and the amount after a payment prove nothing."""
    names = {name for words in vars(importer).values() if isinstance(words, dict) for name in words.get("balance", ())}
    wide = str.maketrans({chr(code): chr(code + 0xFEE0) for code in range(0x21, 0x7F)})
    silent = set()
    for name in sorted(names - {"存款账户余额", "交易后金额"}):
        for heading in (name, name + "（元）", name + "/元", name + "元", name + "万元", name[:1] + "_" + name[1:], " ".join(name), name.upper(), name.translate(wide)):
            body = _table("chinese", MOVES).decode("utf-8-sig").replace("交易后余额", heading).encode("utf-8-sig")
            if any(row["balance"] is not None for row in table_import.parse(body, suffix=".csv", _amount_sign=True, _structure_reading=True)["rows"]):
                if not balance_chain.eligible_heading(heading):
                    silent.add(heading)
    assert len(names) > 20 and not silent
