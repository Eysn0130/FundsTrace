"""Totals the canvas Agent may not state: synthetic statements against the checked syntax tree."""
import duckdb
import pytest

from app.services import case_database, case_database_review, case_money_guard as guard
from test_case_database_drill import _canvas, books  # noqa: F401

# One table, but money of several currencies would meet.
MIXED = [
    "select sum(amount) from ledger_rows",
    "select way, sum(amount) total from ledger_rows where way is not null group by way",
    "select max(currency), sum(amount) from ledger_rows",
    "select sum(amount) from ledger_rows where currency in ('CNY','USD')",
    "select sum(amount) from ledger_rows where currency='CNY' or currency='USD'",
    "select sum(amount) from ledger_rows where currency<>'CNY'",
    "select currency, sum(amount) over (partition by way) from ledger_rows",
    "select sum(case when way='出' then amount else 0 end) from ledger_rows",
    "select max(amount) from ledger_rows where way='出'",
    "select sum(amount) filter (where way='出') from ledger_rows",
    "select way from ledger_rows group by way having sum(amount)>1",
    "select way from ledger_rows group by way order by sum(amount) desc",
    "select currency, sum(amount) from ledger_rows group by rollup(currency)",
    "select currency, way, sum(amount) from ledger_rows group by cube(currency, way)",
    "select currency, sum(amount) from ledger_rows group by grouping sets ((currency), ())",
    "select sum(case when currency='CNY' then amount when currency='USD' then amount*7 end) from ledger_rows",
    "select sum(case when currency='CNY' then amount end)+sum(case when currency='USD' then amount end) from ledger_rows",
    "select list_sum(list(amount)) from ledger_rows",
    "select payee_name, amount from ledger_rows order by amount desc limit 1",
    "select payee_name, amount from ledger_rows order by 2 desc limit 1",
    "select payee_name, row_number() over (order by amount desc) from ledger_rows",
    "select first(payee_name order by amount desc) from ledger_rows",
    # A conflicting record has a currency and no fact_currency.
    "select fact_currency, sum(amount) from ledger_rows group by fact_currency",
    "select way w, sum(amount) t from ledger_rows group by w order by t desc limit 1",
    # The totals of two currencies side by side, neither named.
    "select way, sum(amount) m from ledger_rows group by way, currency",
    "select sum(amount) over (partition by currency) from ledger_rows",
    # A window runs across the groups.
    "select currency, sum(amount) t, sum(amount)/sum(sum(amount)) over () share from ledger_rows group by currency",
    "select currency, payee_name, sum(amount) t, rank() over (order by sum(amount) desc) r from ledger_rows group by 1, 2",
    "select currency, payee_name, sum(amount) t from ledger_rows group by currency, payee_name "
    "qualify row_number() over (order by t desc)=1",
    "select currency, max(sum(amount)) over (partition by way) from ledger_rows group by currency, way",
    "select currency, lag(sum(amount)) over (order by currency) from ledger_rows group by currency",
    "select payee_name, amount from ledger_rows qualify count(*) over (order by amount desc)=1",
    "select payee_name, sum(amount) t from ledger_rows group by currency, payee_name order by t desc limit 1",
]
# Money worked with in any other form, whatever the case holds.
FORM = [
    "select sum(t) from (select currency, sum(amount) t from ledger_rows group by currency)",
    "with x as (select payee_name, amount a from ledger_rows) select payee_name, sum(a) from x group by 1",
    "select sum(l.amount) from ledger_rows l join source_records s using(flow_no) where s.file='a.csv'",
    "select (select sum(amount) from ledger_rows where currency='CNY')+(select sum(amount) from ledger_rows where currency='USD')",
    "with a as (select sum(amount) x from ledger_rows where currency='CNY'), b as (select sum(amount) y from ledger_rows "
    "where currency='USD') select x+y from a, b",
    "with t as (select sum(amount) s from ledger_rows where currency='CNY' union all select sum(amount) from ledger_rows "
    "where currency='USD') select a.s+b.s v from t a, t b",
    "select max(b.amount) from ledger_rows a join ledger_rows b on a.trade_no=b.trade_no where a.currency='CNY'",
    "select a.currency, max(b.amount) from ledger_rows a left join ledger_rows b on a.currency=b.currency group by a.currency",
    "select currency, sum(amount) from (select 'CNY' currency, amount from ledger_rows) group by currency",
    "select 'CNY' currency, sum(amount) from ledger_rows group by currency",
    "select sum(records) from (select amount records from ledger_rows)",
    "select currency, sum(amount) from (select * from ledger_rows union all select * from ledger_rows) group by currency",
    "select currency, sum(amount) from (select distinct currency, amount from ledger_rows) group by currency",
    "select o.currency, sum((select sum(i.amount) from ledger_rows i where i.currency=o.currency)) s from ledger_rows o "
    "group by o.currency",
    "select currency, sum(a) from (select fact_key, upper(way) w, currency, any_value(fact_amount) a from ledger_rows "
    "where fact_key is not null group by all) group by currency",
    "select currency, sum(a) from (select b.fact_key, a.currency, any_value(a.fact_amount) a from ledger_rows a join "
    "ledger_rows b on a.currency=b.currency group by b.fact_key, a.currency) group by currency",
    "select payee_name from ledger_rows where amount>=all(select amount from ledger_rows)",
    "select payee_name from ledger_rows where amount > any(select amount from ledger_rows)",
    "select payee_name from ledger_rows where amount in (select amount from ledger_rows where currency='USD')",
    "select way, amount from (select way, amount from ledger_rows order by amount desc) limit 1",
    "select a.flow_no from ledger_rows a join ledger_rows b on a.amount>b.amount",
    "select a.flow_no from ledger_rows a join ledger_rows b on a.amount between b.amount-1 and b.amount+1",
    "select a.amount-b.amount from ledger_rows a, ledger_rows b",
    "select distinct on (way) way, amount from (select * from ledger_rows) order by way, amount desc",
    "select max(ledger_rows).amount from ledger_rows",
    "select l.payee_name, l.amount from ledger_rows l join source_records s using(flow_no) order by 2 desc limit 1",
    "select * from (select payee_name, amount from ledger_rows) order by 2 desc limit 1",
    "select distinct on (way) way, amount from (select way, amount from ledger_rows) order by 1, 2 desc",
    "select first(payee_name) f from (select payee_name, amount from ledger_rows order by amount desc)",
    "select list(payee_name)[1] f from (select payee_name, amount from ledger_rows order by 2 desc)",
    "select payee_name from (select payee_name, amount from ledger_rows order by amount desc) qualify row_number() over ()=1",
    "with x as (select payee_name, amount from ledger_rows order by amount desc) select payee_name, row_number() over () r from x",
    "select sum((records).amount) m from ledger_rows records",
    "select sum(records['amount']) m from ledger_rows records",
    "with records as (select amount from ledger_rows) select max(records) m from records",
    "select file from (select amount from ledger_rows) file order by file desc limit 1",
    "select " + ", ".join(f"a{n}+a{n}+a{n}+a{n} a{n + 1}" for n in range(1, 7)) + ", amount a1 from ledger_rows",
    "select sum(columns('amount')) from ledger_rows",
    "select max(columns(*)) from ledger_rows",
    "select sum(#8) from ledger_rows",
    "select sum(m) from ledger_rows as l(a,b,c,d,e,f,g,m)",
]
# A star says which currency it shows only as a whole.
STAR = [
    "select * exclude (currency, fact_currency) from ledger_rows order by amount desc limit 1",
    "select * exclude (currency, fact_currency) from ledger_rows order by 8 desc limit 1",
    "select * replace (sum(amount) over () as amount) from ledger_rows",
]
RUNS = [
    "select currency, way, sum(amount) from ledger_rows group by currency, way",
    "select sum(amount), currency from ledger_rows group by all",
    "select way, sum(amount) from ledger_rows where currency='CNY' and way='出' group by way",
    "select currency, sum(amount) over (partition by currency) from ledger_rows",
    "select l.flow_no, l.amount from ledger_rows l join source_records s using(flow_no) order by l.amount",
    "select currency, count(*) from ledger_rows group by currency",
    "select count(*), sum(records) from accounts",
    "select payee_name, amount, currency from ledger_rows order by amount desc limit 3",
    "select * from ledger_rows order by amount desc limit 3",
    "select max(time) from ledger_rows where amount>1",
    "select payee_account, max(payee_name), count(*) from ledger_rows where amount>50 group by payee_account",
    "select payee_name, count(*) n from ledger_rows group by payee_name order by n desc limit 1",
    "select currency, strftime(time, '%Y-%m') m, sum(amount) from ledger_rows group by 1, 2 order by 1, 3 desc limit 5",
    "select currency c, sum(amount) from ledger_rows group by c",
    "select currency, sum(case when way='出' then amount else 0 end)-sum(case when way='入' then amount else 0 end) "
    "from ledger_rows group by currency",
    "select currency, amount, row_number() over (partition by currency order by amount desc) from ledger_rows",
    "select currency, sum(amount) from ledger_rows where flow_no in (select flow_no from source_records where file='a.csv') "
    "group by currency",
    "select a.flow_no x, b.flow_no y, a.amount from ledger_rows a join ledger_rows b on a.currency=b.currency "
    "and a.amount=b.amount and a.way='出' and b.way='入'",
    "select l.flow_no, l.amount, s.src_row from ledger_rows l join source_records s using(flow_no) where l.amount>5",
    "select * from ledger_rows order by amount",
    "select currency, payee_name, sum(amount)/sum(sum(amount)) over (partition by currency) from ledger_rows group by 1, 2",
]


def tree(sql):
    return duckdb.execute("select json_serialize_sql(?)", [sql]).fetchone()[0]


@pytest.mark.parametrize("sql", MIXED)
def test_a_total_across_currencies_is_refused_only_where_there_are_several(sql):
    assert "未执行" in guard.refusal(tree(sql), ["CNY", "USD"], False)
    assert "币种的金额" not in (guard.refusal(tree(sql), ["CNY"], False) or "")


@pytest.mark.parametrize("sql", FORM)
def test_money_worked_with_in_another_form_is_refused_in_every_case(sql):
    for currencies in (["CNY"], ["CNY", "USD"]):
        for folded in (False, True):
            assert guard.refusal(tree(sql), currencies, folded).startswith("未执行")


@pytest.mark.parametrize("sql", STAR)
def test_an_altered_star_does_not_show_the_currency(sql):
    assert guard.refusal(tree(sql), ["CNY", "USD"], False).startswith("未执行")


@pytest.mark.parametrize("sql", RUNS)
def test_a_plain_question_runs(sql):
    assert guard.refusal(tree(sql), ["CNY", "USD"], False) is None


def test_the_statement_the_canvas_is_given_runs():
    assert guard.refusal(tree(case_database_review.REVERSE), ["CNY", "USD"], True) is None


@pytest.mark.parametrize("sql", [
    "select currency, sum(amount) from ledger_rows group by currency",
    "select currency, avg(amount) from ledger_rows group by currency",
    "select sum(amount) from ledger_rows where fact_key is not null and currency='CNY'",
    "select currency, sum(fact_amount) from ledger_rows where fact_key is not null group by currency",
    "select currency, sum(distinct fact_amount) from ledger_rows group by currency",
])
def test_a_total_that_could_count_a_folded_payment_twice_goes_to_the_summary(sql):
    assert "case_db_summary" in guard.refusal(tree(sql), ["CNY", "USD"], True)
    assert guard.refusal(tree("select currency, max(amount) from ledger_rows group by currency"), ["CNY", "USD"], True) is None


def test_a_taken_alias_is_named():
    assert "别名 name " in guard.refusal(tree("select payee_name as name, amount from ledger_rows"), ["CNY"], False)


def test_the_canvas_answers_the_refusal_and_the_review_is_unchanged(books):  # noqa: F811
    scope, _ = books
    tools = _canvas(scope)
    tools["case_db_schema"].run({})
    text, receipt = tools["case_db_query"].run({"sql": MIXED[1]})
    assert text.startswith("未执行") and "USD" in text and receipt["numbers"] == {"refused": 1}
    text, _ = tools["case_db_query"].run({"sql": RUNS[6]})
    assert "未执行" not in text
    assert case_database_review._query({"case_id": scope["case_id"]}, {"sql": MIXED[0]}).numbers["rows"] == 1
    assert case_database.query(case_database.snapshot(scope["case_id"]), MIXED[0]).total == 1
