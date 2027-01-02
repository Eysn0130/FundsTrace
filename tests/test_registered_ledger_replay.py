"""Production evidence replay from a directory, with independently serialized keys and payment facts."""
from collections import Counter
from contextlib import contextmanager
from decimal import Decimal
import json

import pytest

from app import account_identity, evidence_resolution as resolution, native
from test_cross_source_support import cold_reopen, withdraw
from test_folder_evidence import accepted, account, table, transaction


@contextmanager
def observed(monkeypatch, decline=False):
    counts = Counter()
    stage = resolution._ResolutionStaging
    saved = stage.seen
    if native.module is not None:
        original = native.module.ledger_occurrence_key

        def encode(*args):
            counts["attempts"] += 1
            if decline:
                counts["declined"] += 1
                raise native.module.Declined("synthetic refusal")
            answer = original(*args)
            expected = json.dumps(list(args), ensure_ascii=False, separators=(",", ":")).encode()
            assert answer == expected
            counts["native"] += 1
            return answer
        monkeypatch.setattr(native.module, "ledger_occurrence_key", encode)

    @contextmanager
    def watched(self):
        with saved(self) as executor:
            step = executor.admit
            keys = set()
            scope = self._namespace

            def admit(identity):
                source, line, flow, digest = identity
                expected = json.dumps([source, line, flow, digest.hex()], separators=(",", ":")).encode()
                actual = step(identity)
                assert actual == (expected not in keys)
                counts["admit"] += 1
                counts["new" if actual else "duplicate"] += 1
                keys.add(expected)
                return actual

            executor.admit = admit
            yield executor
            rows = self.connection.execute("select identity from resolution_seen where namespace=?", [scope])
            assert {row[0] for row in rows} == keys
            counts["namespaces"] += int(bool(keys))

    monkeypatch.setattr(stage, "seen", watched)
    yield counts


@pytest.mark.parametrize("decline", [False, True])
def test_repeated_source_is_read_once_without_counting_two_payments(client, database, make_case, monkeypatch, decline):
    cid = make_case("合成证据复用")
    payments = [transaction(**{"交易账号": "", "交易时间": f"2030-09-04 10:{n // 60:02d}:{n % 60:02d}",
                               "交易流水号": f"SYN-T-{n:05d}", "交易金额": f"{n + 1}.01",
                               "交易余额": "", "交易币种": "USD" if n % 3 == 0 else "CNY"}) for n in range(19)]
    expected = sorted((row["交易流水号"], row["交易币种"], Decimal(row["交易金额"])) for row in payments)
    source = [("folder/payments.csv", table("transaction", payments))]

    def verify():
        account_identity.ensure_all()
        assert account_identity.wait_idle(120) and account_identity.unread(int(cid)) is None
        records = database.q_raw("select trade_no,currency,amount from effective_flows where case_id=?", [cid])
        assert sorted((r["trade_no"], r["currency"], r["amount"]) for r in records) == expected

    with observed(monkeypatch, decline=decline) as counts:
        _, first = accepted(client, cid, source)
        assert first["ok"] == len(payments)
        verify()
        _, copy = accepted(client, cid, source)
        verify()
        _, extra = accepted(client, cid, [("folder/account.csv", table("account", [account()]))])
        assert extra["resolution"]["auxiliary_records"] >= 1
        verify()
        cold_reopen(database)
        verify()
        assert withdraw(client, cid, extra) == 200
        verify()
        assert withdraw(client, cid, first) == 200
        verify()
        assert withdraw(client, cid, copy) == 200
        assert not database.q_raw("select 1 from effective_flows where case_id=?", [cid])
    assert counts["duplicate"] > 0 and counts["new"] >= len(payments)
    assert counts["admit"] == counts["new"] + counts["duplicate"]
    if native.module is not None and not decline:
        assert counts["native"] == counts["admit"] == counts["attempts"]
    elif native.module is not None:
        assert counts["declined"] == counts["attempts"] == counts["namespaces"]
        assert not counts["native"]
    else:
        assert not counts["attempts"]
