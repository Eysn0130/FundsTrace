"""Totals the canvas Agent may not state: synthetic statements against the checked syntax tree."""
import duckdb
import pytest

from app.services import case_database, case_database_review, case_money_guard as guard
from test_case_database_drill import _canvas, books  # noqa: F401

MIXED = [
    "select sum(amount) from ledger_rows",
    "select way, sum(amount) total from ledger_rows where way is not null group by way",
    "select max(currency), sum(amount) from ledger_rows",
    "select sum(amount) from ledger_rows where currency in ('CNY','USD')",
    "select sum(amount) from ledger_rows where currency='CNY' or currency='USD'",
    "select sum(amount) from ledger_rows where currency<>'CNY'",
    "select sum(t) from (select currency, sum(amount) t from ledger_rows group by currency)",
    "with x as (select payee_name, amount a from ledger_rows) select payee_name, sum(a) from x group by 1",
    "select currency, sum(amount) over (partition by way) from ledger_rows",
    "select sum(case when way='出' then amount else 0 end) from ledger_rows",
    "select max(amount) from ledger_rows where way='出'",
    "select sum(l.amount) from ledger_rows l join source_records s using(flow_no) where s.file='a.csv'",
    "select sum(amount) filter (where way='出') from ledger_rows",
    "select way from ledger_rows group by way having sum(amount)>1",
    "select way from ledger_rows group by way order by sum(amount) desc",
    "select currency, sum(amount) from ledger_rows group by rollup(currency)",
    "select currency, way, sum(amount) from ledger_rows group by cube(currency, way)",
    "select currency, sum(amount) from ledger_rows group by grouping sets ((currency), ())",
    "select sum(case when currency='CNY' then amount when currency='USD' then amount*7 end) from ledger_rows",
    "select sum(case when currency='CNY' then amount end)+sum(case when currency='USD' then amount end) from ledger_rows",
    "select (select sum(amount) from ledger_rows where currency='CNY')+(select sum(amount) from ledger_rows where currency='USD')",
    "with a as (select sum(amount) x from ledger_rows where currency='CNY'), b as (select sum(amount) y from ledger_rows "
    "where currency='USD') select x+y from a, b",
    "select max(b.amount) from ledger_rows a join ledger_rows b on a.trade_no=b.trade_no where a.currency='CNY'",
    "select a.currency, max(b.amount) from ledger_rows a join ledger_rows b on a.trade_no=b.trade_no group by a.currency",
    "select a.currency, max(b.amount) from ledger_rows a left join ledger_rows b on a.currency=b.currency group by a.currency",
    "select currency, sum(amount) from (select 'CNY' currency, amount from ledger_rows) group by currency",
    "select sum(amount) from (select 'CNY' currency, amount from ledger_rows) where currency='CNY'",
    "select sum(records) from (select amount records from ledger_rows)",
    "select currency, sum(t) from (select max(currency) currency, sum(amount) t from ledger_rows group by way) group by currency",
    "select list_sum(list(amount)) from ledger_rows",
    "select payee_name, amount from ledger_rows order by amount desc limit 1",
    "select payee_name, amount from ledger_rows order by 2 desc limit 1",
    "select payee_name, row_number() over (order by amount desc) from ledger_rows",
    "select first(payee_name order by amount desc) from ledger_rows",
    "select sum(amount) from (select amount from ledger_rows where currency='CNY' union all "
    "select amount from ledger_rows where currency='USD')",
]
# Written so that the program cannot follow the money: refused wherever it could go wrong.
UNREAD = [
    "select sum(columns('amount')) from ledger_rows",
    "select max(columns(*)) from ledger_rows",
    "select sum(#8) from ledger_rows",
    "select sum(m) from ledger_rows as l(a,b,c,d,e,f,g,m)",
]
DIVIDED = [
    "select currency, way, sum(amount) from ledger_rows group by currency, way",
    "select sum(amount), currency from ledger_rows group by all",
    "select way, sum(amount) from ledger_rows where currency='CNY' and way='出' group by way",
    "select sum(amount) from (select * from ledger_rows where currency='USD')",
    "with x as (select * from ledger_rows where currency='CNY') select payee_name, sum(amount) from x group by 1",
    "select sum(amount) filter (where currency='CNY') a, sum(case when currency='USD' then amount end) b from ledger_rows",
    "select sum(amount) over (partition by currency) from ledger_rows",
    "select currency, count(*) from ledger_rows group by currency",
    "select count(*), sum(records) from accounts",
    "select payee_name, amount, currency from ledger_rows order by amount desc limit 3",
    "select max(time) from ledger_rows where amount>1",
    "select payee_account, max(payee_name), count(*) from ledger_rows where amount>50 group by payee_account",
    "select currency, strftime(time, '%Y-%m') m, sum(amount) from ledger_rows group by 1, 2 order by 1, 3 desc limit 5",
    "select currency c, sum(amount) from ledger_rows group by c",
    "select currency, sum(case when way='出' then amount else 0 end)-sum(case when way='入' then amount else 0 end) "
    "from ledger_rows group by currency",
    "select currency, sum(amount) from (select currency, amount from ledger_rows where way='出' union all "
    "select currency, amount from ledger_rows where way='入') group by currency",
    "select currency, amount, row_number() over (partition by currency order by amount desc) from ledger_rows",
    "select currency, peer_name, t from (select currency, peer_name, sum(amount) t from ledger_rows group by all) "
    "qualify row_number() over (partition by currency order by t desc)=1",
    "select a.flow_no x, b.flow_no y, a.amount from ledger_rows a join ledger_rows b on a.currency=b.currency "
    "and a.amount=b.amount and a.way='出' and b.way='入'",
    "select flow_no, amount, currency from ledger_rows l where amount=(select max(amount) from ledger_rows m "
    "where m.currency=l.currency)",
    "select * from ledger_rows order by amount",
]


def tree(sql):
    return duckdb.execute("select json_serialize_sql(?)", [sql]).fetchone()[0]


@pytest.mark.parametrize("sql", MIXED)
def test_a_total_across_currencies_is_refused_only_where_there_are_several(sql):
    assert "币种" in guard.refusal(tree(sql), ["CNY", "USD"], False)
    assert "币种" not in (guard.refusal(tree(sql), ["CNY"], False) or "")


@pytest.mark.parametrize("sql", UNREAD)
def test_money_the_program_cannot_follow_is_refused(sql):
    assert guard.refusal(tree(sql), ["CNY", "USD"], False).startswith("未执行")
    assert guard.refusal(tree(sql), ["CNY"], True) or sql.startswith("select max")


@pytest.mark.parametrize("sql", DIVIDED)
def test_a_total_of_one_currency_runs(sql):
    assert guard.refusal(tree(sql), ["CNY", "USD"], False) is None


TWICE = [
    "select currency, sum(amount) from ledger_rows group by currency",
    "select sum(amount) from ledger_rows where fact_key is not null and currency='CNY'",
    "select currency, sum(fact_amount) from ledger_rows where fact_key is not null group by currency",
    "select currency, count(distinct fact_key), sum(amount) from ledger_rows group by currency",
    "select currency, sum(distinct fact_amount) from ledger_rows group by currency",
    "select currency, sum(a) from (select fact_key, way, currency, any_value(fact_amount) a from ledger_rows "
    "where fact_key is not null group by all) group by currency",
    "select currency, sum(a) from (select fact_key, currency, sum(fact_amount) a from ledger_rows "
    "where fact_key is not null group by fact_key, currency) group by currency",
]


@pytest.mark.parametrize("sql", TWICE)
def test_a_total_that_meets_a_folded_payment_twice_is_refused(sql):
    assert "重复计数" in guard.refusal(tree(sql), ["CNY"], True)


def test_a_payment_met_once_is_totalled():
    distinct = ("with x as (select distinct fact_key, currency, fact_amount from ledger_rows where fact_key is not null) "
                "select currency, sum(fact_amount) from x group by currency")
    for sql in (guard.ONCE, distinct, "select currency, max(amount) from ledger_rows group by currency"):
        assert guard.refusal(tree(sql), ["CNY", "USD"], True) is None
    # A join repeats records even where nothing is folded.
    joined = "select sum(l.amount) from ledger_rows l join source_records s using(flow_no)"
    assert "重复计数" in guard.refusal(tree(joined), ["CNY"], False)


def test_the_canvas_answers_the_refusal_and_the_review_is_unchanged(books):  # noqa: F811
    scope, _ = books
    tools = _canvas(scope)
    tools["case_db_schema"].run({})
    text, receipt = tools["case_db_query"].run({"sql": MIXED[1]})
    assert text.startswith("未执行") and "USD" in text and receipt["numbers"] == {"refused": 1}
    text, _ = tools["case_db_query"].run({"sql": DIVIDED[2]})
    assert "未执行" not in text
    assert case_database_review._query({"case_id": scope["case_id"]}, {"sql": MIXED[0]}).numbers["rows"] == 1
    assert case_database.query(case_database.snapshot(scope["case_id"]), MIXED[0]).total == 1
