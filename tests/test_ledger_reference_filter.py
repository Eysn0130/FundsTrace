"""The native filter must return every possible number to the rule reader."""
from random import Random
import string

import pytest

from app import listed_books, native


def _random_spelling(random, key):
    result = ""
    for c in key:
        result += random.choice(["", ".", "\r", "/", "-", "_", " "])
        if c in string.digits and (not result or not result.rstrip(" .\r/-_")[-1:].isdigit()):
            result += "0" * random.randrange(3)
        result += c.upper() if random.randrange(2) else c
    return result


@pytest.mark.skipif(native.core is None, reason="Build the Rust reference filter")
def test_reference_filter_never_elides_a_possible_spelling():
    random = Random(1039)
    labels = ["SYN-r-71003", "98", "S71-S502", "10.1", "A0A123", "a0b0", "42", "no-code", "中文"]
    wanted = {listed_books._serial(word) for word in labels}
    wanted.discard(())
    index = native.core.ReferenceFilter(["".join(text for _, text in key) for key in wanted])
    skipped = 0
    for _ in range(10):
        spellings = ["NO. 00042", "编号０００４２", "ＳＹＮ－Ｒ－７１００３", "sYn_r_071_003",
                     "98", "\x0bno.98", "No98", "A-0-0-B-0", "VOID", "40-2", "12", "", *labels]
        for i in range(512):
            word = random.choice(labels)
            if i % 2:
                word += random.choice("0123456789z")
            spellings.append(_random_spelling(random, word))
        rows = list(enumerate(spellings))
        kept = index.possible(rows)
        exact = [i for i, word in rows if listed_books._serial(word) in wanted]
        assert len(exact) >= 80
        assert kept == sorted(set(kept))
        assert set(exact) <= set(kept) <= set(range(len(rows)))
        skipped += len(rows) - len(kept)
    assert skipped > 1200


def test_equivalent_competing_evidence_across_id_blocks(database, monkeypatch):
    from app import account_identity, db
    with db.transaction() as con:
        case = con.execute(
            "insert into cases(name) values ('SYN block positions') returning id").fetchone()[0]
        batch = con.execute("insert into batches(case_id,filename) values (?, 'SYN choices') returning id",
                            [case]).fetchone()[0]
        con.execute("""insert into flows(case_id,batch_id,trade_time,payer_account,payee_account,
                self_account,trade_no,amount,currency)
              select ?,?,timestamp '2041-03-14 12:34:56','A','B','A',
                     case i when 0 then 'SYN-A001' when 65536 then 'ｓｙｎａ１'
                        when 65537 then 'NO. Syn_A_0-01' else 'SYN-B-'||i end,1.00,'CNY'
                     from range(65538) t(i) order by i""", [case,batch])
        matches = con.execute("select id from flows where case_id=? and trade_no not like 'SYN-B-%' order by id",
                              [case]).fetchall()
    one, two, three = (row[0] for row in matches)
    candidate = (("A", "B"), ())
    wanted = {listed_books._serial("SYN-A1"): candidate}
    count = []
    original = native.core
    if original is not None:
        reference = original.ReferenceFilter

        class Index:
            def __init__(self, keys):
                self.check = reference(keys)

            def possible(self, rows):
                count.append(len(rows))
                return self.check.possible(rows)

        monkeypatch.setattr(original, "ReferenceFilter", Index)
    for core in (original, None):
        monkeypatch.setattr(native, "core", core)
        pages = list(listed_books._competing_ids(case, wanted, {one: "A", two: "third"},
                                               account_identity._query, lambda: None))
        assert [x for part in pages for x in part.values()] == [candidate, candidate]
        assert {i for part in pages for i in part} == {two, three}
    if original is not None:
        assert max(count) <= 8192 and sum(count) == 65538


def test_opposite_receipt_and_any_other_owner_are_checked_in_both_readers(database, make_case, monkeypatch):
    from datetime import datetime
    from decimal import Decimal

    from app import account_identity, db

    case, unrelated = make_case("SYN listed reference"), make_case("SYN other case")
    stamp = datetime(2038, 11, 5, 13, 45)
    pair = ("A", "B")
    proof = (stamp, -1, Decimal("4.09"), None, "CNY", "peer", "SY-N0007")
    books = {pair: {proof}}
    original = native.core

    def compare(expected):
        for core in (original, None):
            monkeypatch.setattr(native, "core", core)
            assert listed_books._disputed(case, books, {pair: {}}, account_identity._query, lambda: None) == expected

    with db.transaction():
        db.x("""insert into flows(case_id,trade_time,payer_account,payee_account,self_account,amount,currency,trade_no)
                values (?,?,'B','peer','peer',4.09,'CNY','Ｓｙｎ_７'),
                       (?,?,'A','peer','A',4.09,'CNY','No. Syn7'),
                       (?,?,'peer','other','other',4.09,'CNY','syn7')""",
             [case, stamp, case, stamp, unrelated, stamp])
    compare(set())
    for column, value in (("currency", "'USD'"), ("amount", "4.08"), ("trade_time_utc", "trade_time"),
                          ("self_account", "'third'"), ("payer_account", "'C'")):
        with db.transaction():
            db.x(f"update flows set {column}={value} where case_id=? and payee_account='peer' and self_account<>'A'",
                 [case])
        compare({pair})
        with db.transaction():
            db.x("""update flows set currency='CNY',amount=4.09,trade_time_utc=null,self_account='peer',payer_account='B'
                    where case_id=? and payee_account='peer' and self_account<>'A'""", [case])
        compare(set())


@pytest.mark.skipif(native.core is None, reason="Build the Rust reference filter")
def test_field_filter_keeps_roles_independent_of_the_raw_key():
    import json

    labels = ["SYN-r-71003", "98", "S71-S502", "10.1", "A0A123", "a0b0", "42", "no-code", "中文"]
    wanted = {listed_books._serial(word) for word in labels} - {()}
    index = native.core.ReferenceFilter(["".join(text for _, text in key) for key in wanted])
    random = Random(207)
    for _ in range(10):
        spellings = ["NO. 00042", "编号０００４２", "ＳＹＮ－Ｒ－７１００３", "sYn_r_071_003", *labels]
        spellings.extend(_random_spelling(random, random.choice(labels)) for _ in range(170))
        spellings.extend("synthetic-unrelated-" + str(i) for i in range(200))
        records, exact = [], set()
        for i, text in enumerate(spellings):
            fields = [
                {"field": "summary", "column": "备注", "role": "source_statement", "raw": "98"},
                {"field": "trade_no", "column": "交易流水号", "role": "trade_no", "raw": "SYN-DECORATION"},
                {"field": "trade_no", "column": "流水", "role": "source_transaction_id", "raw": text}]
            random.shuffle(fields)
            records.append(json.dumps(fields, ensure_ascii=False))
            if listed_books._serial(text) in wanted:
                exact.add(i)
        positions = index.possible_fields("trade_no", records)
        assert positions == sorted(set(positions))
        assert exact <= set(positions)
        assert 0 < len(positions) <= len(records) - 200
    errors = ["broken", "null", "[[]]", "[false]", '[{"field":"trade_no","raw":1}]']
    assert index.possible_fields("trade_no", [*errors, "[]", None]) == list(range(len(errors)))
