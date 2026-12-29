"""Complete columns, aliases, unlocated and rival records on the native proof paths."""
from random import Random

import pytest

from app import balance_chain, native
from app.services.decisions import counterparty_numbers as numbers, evidence_import as tools, pair_books

pytestmark = pytest.mark.skipif(native.core is None, reason="build the Rust module for differential tests")


def test_complete_physical_column_reports_and_format_only_matches(monkeypatch):
    values = [None, "", " ", "0", "'1", "01-23", "0-123", "0123", " 01 2-3 ", "-0123", "0.123", "0000123+",
              "１２３", "㈠", "K", "壹 角", "壹角", "①", "１－２", "1-2", "A1", "a1", "甲\x1c乙", "甲乙",
              '="000123"', '=" 0-01 "', "1\x1f23", " 1\u200312 ", "\nA\t1", "＇００１＇", " ' 001 ' ", "999" * 40,
              "SYN-'001", "SYN‐001", "0000000000000000", "５５５５５５５５５５５５４４４４", "0000000000000001"]
    rng = Random(903)
    mixed = [(a, b) for a in values for b in values] + [(rng.choice(values), rng.choice(values)) for _ in range(9200)]
    rows = [(9007199254740993 + i * 3, {1: a, 2: b, 3: str(i)}) for i, (a, b) in enumerate(mixed)]
    data = tools.region("SYN.csv", 1, {1: "账号", 2: "账号原列", 3: "测试序号"}, rows, numeric={2: 3})

    def reports():
        return [tools.column_profile(data, i) for i in range(1, 4)] + [
            tools.compare_columns(data, 1, 2), tools.compare_columns(data, 3, 1)]

    with monkeypatch.context() as original:
        original.setattr(native, "core", None)
        reference = reports()
    assert reports() == reference
    for a, b in mixed[:len(values) ** 2]:
        sample = tools.region("SYN", 1, {1: "", 2: ""}, [(5, {1: a, 2: b})])
        with monkeypatch.context() as original:
            original.setattr(native, "core", None)
            expected = tools._comparison(sample, 1, 2)
        assert tools._comparison(sample, 1, 2) == expected, (a, b)


def test_links_through_entities_cannot_use_a_user_answer_as_an_original():
    links = [("A1", "opaque-X", True), ("opaque-X", "B2", True), ("B2", "other:Y", False),
             ("other:Y", "D4", True), ("D4", "D4", False), ("SYN5", "ANY6", True)]
    for order in (links, list(reversed(links))):
        index = native.core.Relations()
        for edge in order:
            index.link([edge])
            index.link([edge])
        assert numbers._related({"A-1"}, index, True) == {"A1", "opaque-X", "B2"}
        assert numbers._related({"A1"}, index) == {"A1", "opaque-X", "B2", "other:Y", "D4"}
        assert numbers._related({"A1", "D4", "Unknown"}, index, True) == {
            "A1", "opaque-X", "B2", "other:Y", "D4", "Unknown"}
        assert numbers._related({"none-found"}, index, True) == {"none-found"}


def test_shared_books_cover_unlocated_rows_raw_aliases_and_both_directions():
    rng = Random(837)
    pool = (None, "", "SYN-0", "SYN-8", "SYN-同名", "0011", "0012", "A")
    columns = ("self_account", "payer_account", "payee_account", "raw_self_account",
               "raw_payer_account", "raw_payee_account")
    rows = [dict(id=None) if i % 91 == 0 else dict(id=i, **{c: rng.choice(pool) for c in columns})
            for i in range(8530)]
    books = pair_books.Books(pair_books.Case(1), [(1, 2), (3, 4)])
    books._rows = rows
    for accounts in [{"A", "0011"}, {"unaddressed"}, {"SYN-同名"}, {"", "0012"}, {"SYN-0"}, {None}, set()]:
        keep = list(books._selected(accounts, written=False))
        assert keep == [r for r in rows if r["id"] is not None and not accounts.isdisjoint(
            (r["self_account"], r["payer_account"], r["payee_account"]))]
        picked = books._selected(accounts, written=True)
        assert picked == balance_chain.rows_about(rows, accounts)
        assert all(id(row) not in {id(rows[0])} for row in picked)
