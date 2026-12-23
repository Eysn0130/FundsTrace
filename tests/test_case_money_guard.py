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
]


def tree(sql):
    return duckdb.execute("select json_serialize_sql(?)", [sql]).fetchone()[0]


@pytest.mark.parametrize("sql", MIXED)
def test_a_total_across_currencies_is_refused_only_where_there_are_several(sql):
    assert "币种" in guard.refusal(tree(sql), ["CNY", "USD"], False)
    assert guard.refusal(tree(sql), ["CNY"], False) is None


@pytest.mark.parametrize("sql", DIVIDED)
def test_a_total_of_one_currency_runs(sql):
    assert guard.refusal(tree(sql), ["CNY", "USD"], False) is None


def test_folded_payments_are_totalled_by_the_summary_tool():
    total = "select currency, sum(amount) from ledger_rows group by currency"
    assert "case_db_summary" in guard.refusal(tree(total), ["CNY"], True)
    once = ("select currency, sum(a) from (select fact_key, currency, any_value(fact_amount) a from ledger_rows "
            "group by fact_key, currency) group by currency")
    assert guard.refusal(tree(once), ["CNY", "USD"], True) is None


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
