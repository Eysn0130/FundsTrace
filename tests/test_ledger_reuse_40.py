"""Verify exact key bytes, duplicate handling, fallback and disposal on failure."""
import hashlib
import json
import sqlite3
import unittest
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch

from app import evidence_resolution as evidence, native


SCOPE = hashlib.sha256("合成甲册".encode()).hexdigest()
DIGEST = hashlib.sha256("合成声明".encode()).digest()
ROWS = [(SCOPE, 17, None, DIGEST), (SCOPE, 17, 0, DIGEST),
        (SCOPE, 4097, 0, DIGEST), (SCOPE, 17, 0, bytes(32)),
        ("0" * 64, 17, 0, DIGEST), (SCOPE, -(1 << 63), -(1 << 63), DIGEST),
        (SCOPE, (1 << 63) - 1, (1 << 53) + 1, DIGEST)]


def expected(scope, position, flow, digest):
    return json.dumps([scope, position, flow, digest.hex()], ensure_ascii=False,
                      sort_keys=True, separators=(",", ":")).encode()


class Declined(Exception):
    pass


class TestLedgerReuse(unittest.TestCase):
    def test_each_candidate_reaches_sql_even_after_decline(self):
        calls = []

        def encode(scope, position, flow, digest):
            calls.append((scope, position, flow, digest))
            if len(calls) % 2 == 0:
                raise Declined
            return expected(scope, position, flow, bytes.fromhex(digest))

        module = SimpleNamespace(ledger_occurrence_key=encode, Declined=Declined)
        with patch.object(native, "module", module), evidence._ResolutionStaging() as stage:
            with patch.object(evidence, "_json", wraps=evidence._json) as fallback:
                for _ in range(2):
                    with stage.seen() as seen:
                        for row in ROWS:
                            self.assertTrue(seen.admit(row))
                            self.assertFalse(seen.admit(row))
                        stored = stage.connection.execute("select identity from resolution_seen")
                        self.assertCountEqual([key for key, in stored], [expected(*row) for row in ROWS])
                    self.assertEqual(stage.connection.execute("select count(*) from resolution_seen").fetchone(), (0,))
                self.assertEqual(stage.seen_inserts, 4 * len(ROWS))
                self.assertEqual(calls, [(SCOPE, 17, None, DIGEST.hex())] * 4)
                self.assertEqual(fallback.call_count, 4 * len(ROWS) - 2)

    def test_missing_and_declined_preserve_errors(self):
        def decline(*args):
            raise Declined

        for module in (None, object(), SimpleNamespace(ledger_occurrence_key=decline, Declined=Declined)):
            with patch.object(native, "module", module), evidence._ResolutionStaging() as stage:
                with stage.seen() as seen:
                    row = ('合成"\n册', 1 << 64, None, b"")
                    self.assertTrue(seen.admit(row))
                    self.assertEqual(stage.connection.execute("select identity from resolution_seen").fetchone(),
                                     (expected(*row),))
                    with self.assertRaises(UnicodeEncodeError):
                        seen.admit(("\ud800", 17, None, DIGEST))
                    self.assertEqual(stage.seen_inserts, 1)

    def test_unexpected_error_aborts_the_pass(self):
        def broken(*args):
            raise RuntimeError("合成异常")

        module = SimpleNamespace(ledger_occurrence_key=broken, Declined=Declined)
        with patch.object(native, "module", module), evidence._ResolutionStaging() as stage:
            with self.assertRaisesRegex(RuntimeError, "合成异常"):
                with stage.seen() as seen:
                    seen.admit(ROWS[0])
            self.assertEqual(stage.seen_inserts, 0)

    def test_sql_error_escapes_and_clears_namespace(self):
        with evidence._ResolutionStaging() as stage:
            stage.connection.execute("""create trigger refuse before insert on resolution_seen
                when exists(select 1 from resolution_seen) begin select raise(abort,'合成写入失败'); end""")
            with self.assertRaisesRegex(sqlite3.IntegrityError, "合成写入失败"):
                with stage.seen() as seen:
                    self.assertTrue(seen.admit(ROWS[0]))
                    seen.admit(ROWS[0])
            self.assertEqual(stage.connection.execute("select count(*) from resolution_seen").fetchone(), (0,))
        self.assertTrue(stage.owner._closed)

    @unittest.skipIf(native.module is None, "当前未启用原生模块")
    def test_native_bytes_and_refusals(self):
        encode = native.module.ledger_occurrence_key
        scopes = [hashlib.sha256(f"合成册{i}".encode()).hexdigest() for i in range(8)]
        digests = [hashlib.sha256(f"证据{i}".encode()).digest() for i in range(16)]
        positions = [-2**63, 2**63-1, -1, 0, 1, 2**53-1, 2**53, 2**53+1, 17,
                     127, 128, 129, 4095, 4096, 4097, 8193]
        for scope, position, flow, digest in product(scopes, positions, [None, *positions], digests):
            key = encode(scope, position, flow, digest.hex())
            self.assertIs(type(key), bytes)
            self.assertEqual(key, expected(scope, position, flow, digest))
            self.assertLessEqual(len(key), 177)
        for args in [(SCOPE, True, 0, SCOPE), (SCOPE, 1 << 63, None, SCOPE),
                     (SCOPE, 1, -(1 << 63) - 1, SCOPE), (SCOPE, 1, False, SCOPE),
                     ("合" * 64, 1, None, SCOPE), (SCOPE, 1, None, "a" * 65),
                     ("\ud800" * 64, 1, 0, SCOPE), (SCOPE, 1, 0, '"' * 64)]:
            with self.assertRaises(native.module.Declined):
                encode(*args)
