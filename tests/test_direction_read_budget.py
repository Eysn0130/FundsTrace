"""Repeated direction checks must inspect the current row exactly once per pass."""
from collections import Counter
from datetime import datetime
from decimal import Decimal

from app import table_amount_sign as sign
from app.services import import_posting_overlap as overlap


class Journal(list):
    def __init__(self, values):
        super().__init__(values)
        self.reads = Counter()

    def __getitem__(self, index):
        self.reads[index] += 1
        return super().__getitem__(index)


def test_direction_indexes_use_one_scan_and_reread_later_decisions(monkeypatch):
    rows = [dict(_source_row=i, self_account="SYN-A", payee_account="SYN-B", payer_account="SYN-A",
                 currency="CNY", trade_no=f"SYN-{i}", amount=Decimal("12.34"),
                 trade_time=datetime(2032, 1, 1, 10)) for i in range(1, 1027)]
    records = Journal(dict(details={}, source_row=i + 1, member_path="ledger.csv") for i in range(len(rows)))
    plan = {"records": records}
    calls = []

    def booked(*args, **kwargs):
        calls.append(kwargs)
        return []

    monkeypatch.setattr(overlap, "_booked", booked)
    held = {2, 3, 99}
    assert overlap.balanced_otherwise(1, plan, rows, held=held) == {}
    assert records.reads == Counter(i for i in range(len(rows)) if i + 1 not in held)
    assert len(calls) == 1 and calls[0]["detail"] == "direction_basis"
    records.reads.clear()
    calls.clear()
    assert overlap.counted_otherwise(1, plan, rows) is None
    assert records.reads == Counter(range(len(rows))) and not calls
    # The same plan now contains a user decision at the opposite end of
    # a page. A previous absence must not suppress the cross-file check.
    records[1000]["details"][sign.ANSWER] = sign.answer("out", [])
    records[1000]["details"]["direction_basis"] = sign.RUNNING_BASIS
    calls.clear()
    assert overlap.balanced_otherwise(1, plan, rows, held=held) == {}
    assert any(x.get("beside") == [rows[1000]] for x in calls)
    calls.clear()
    assert overlap.counted_otherwise(1, plan, rows) is None
    assert any(x.get("detail") == "sign_convention" for x in calls)


def test_opposite_rows_wait_one_at_a_time_and_never_borrow_a_held_answer(monkeypatch):
    monkeypatch.setattr(overlap, "_booked", lambda *args, **kwargs: [])
    fixed = dict(self_account="SYN-A", currency="USD", amount=Decimal("93.21"),
                 trade_time=datetime(2032, 2, 29, 12, 42), balance=Decimal("400.32"), trade_no="SYN-R1")
    rows = [{**fixed, "_source_row": 2, "payer_account": "SYN-B", "payee_account": "SYN-A"},
            {**fixed, "_source_row": 4, "payer_account": "SYN-A", "payee_account": "SYN-B"}]
    records = Journal(dict(details={}, member_path=f"part{i // 2}.csv", source_row=i % 2 + 1) for i in range(4))
    plan = {"records": records}
    records[1]["details"]["direction_basis"] = sign.RUNNING_BASIS
    assert overlap.balanced_otherwise(1, plan, rows) == {4: overlap.BALANCED_REASON}
    records[3]["details"][sign.ANSWER] = sign.answer("out", [])
    assert overlap.balanced_otherwise(1, plan, rows) == {}
    records[3]["details"].clear()
    assert overlap.balanced_otherwise(1, plan, rows, held={2}) == {}
    records[1]["details"].clear()
    records[1]["details"]["sign_convention"] = sign.TURNED_ANSWER_CONVENTION
    assert overlap.balanced_otherwise(1, plan, rows) == {4: overlap.ANSWERED_REASON}
    records[3]["details"][sign.ANSWER] = '{"policy":"old"}'
    assert overlap.balanced_otherwise(1, plan, rows) == {4: overlap.ANSWERED_REASON}
    rows[1]["currency"] = "CNY"
    assert overlap.balanced_otherwise(1, plan, rows) == {}
