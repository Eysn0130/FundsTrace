"""V8 host boundary checks. Synthetic records have no inference or invocation credit."""
from pathlib import Path
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import deadline_box as box
import deadline_live as host
from deadline_spec import plan

HASHES = ['a'*64, 'b'*64]


def notice(**changes):
    return dict(dict(outcome='observed', checked_ns=998, until_ns=1000, responses=HASHES), **changes)


class Host(unittest.TestCase):
    def test_schedule_is_answer_free(self):
        self.assertEqual(box.CONTROL, host.digest(host.encode(plan())+'\n'))
        self.assertEqual(set(p.name for p in box.MOUNT),
                         {'stage.py', 'worker.py', 'driver.py', 'meter.py', 'deadline_live.py'})
        self.assertFalse(set(box.PUBLIC).intersection(box.MOUNT))
        with self.assertRaisesRegex(ValueError, 'unregistered'):
            box.material('signal_a', 'a'*64, 'X'*743)

    def test_complete_timely_only(self):
        self.assertTrue(host.may_compare(notice(), 'returned', 999, 1000, HASHES))
        for stamp in (1000, 1001):
            self.assertFalse(host.may_compare(notice(), 'returned', stamp, 1000, HASHES))
            self.assertFalse(host.may_compare(notice(checked_ns=stamp), 'returned', 999, 1000, HASHES))
        for key in ('expired', 'native_timeout', 'withdrawn', 'worker_failed', 'cancelled'):
            self.assertFalse(host.may_compare(notice(outcome=key), 'returned', 999, 1000, HASHES))
            self.assertFalse(host.may_compare(notice(), key, 999, 1000, HASHES))

    def test_mismatched_delivery(self):
        for vector in (None, HASHES[:1], HASHES[::-1], ['a'*64]*2, HASHES+HASHES):
            self.assertFalse(host.may_compare(notice(responses=vector), 'returned', 999, 1000, HASHES))
        for malformed in (None, ['bad'], ['a'*64, '0'*64], ['A'*64, 'b'*64]):
            self.assertFalse(host.may_compare(notice(responses=malformed), 'returned', 999, 1000, malformed))

    def test_distinct_denials(self):
        for source, target in [('timeout', 'timeout'), ('stale', 'withdrawn'),
                               ('cancelled', 'cancelled'), ('worker_failed', 'worker_failed')]:
            self.assertEqual(host.classify(dict(status=source)), target)
            with self.assertRaises(ValueError):
                host.classify(dict(status=source, legs={}))
        with self.assertRaises(ValueError):
            host.classify(dict(status='unavailable'))

    def test_framing(self):
        def capture(data):
            read, write = os.pipe()
            with os.fdopen(read, 'rb') as pipe:
                with os.fdopen(write, 'wb') as out:
                    out.write(data)
                return host.receive(SimpleNamespace(stdout=pipe))
        self.assertEqual(capture(b'{"one":1}\n'), {'one': 1})
        for wire in (b'', b'{}', b'{"one":1,"one":2}\n', b'{}\n{}\n', b'{"refused":"x"}\n'):
            with self.assertRaises(ValueError):
                capture(wire)
        with patch.object(host.os, 'read', side_effect=[b' '*4096, b'\n']):
            with self.assertRaisesRegex(ValueError, 'lost observer'):
                capture(b'')

    def test_clock_and_authority(self):
        self.assertEqual(host.RUNTIME, '8f397eac7127c276eace9273141d8e9f7a17d14523b9d3387db20cc2d503de51')
        self.assertEqual(host.SUPERVISOR, '4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3')
        check = host.verified
        message = dict(scope_digest='bad', epoch=3)
        with self.assertRaises(ValueError):
            check({}, message, box.owner(), '{}')

    def test_drain(self):
        pair = dict(workers=[dict(info=dict(pid=20), adapter=21)])
        client = SimpleNamespace(command=lambda _: dict(active=None, starts=2, workers=[]))
        with patch.object(Path, 'exists', return_value=True):
            with self.assertRaisesRegex(ValueError, 'survivor'):
                host.reap(client, pair)
        with patch.object(Path, 'exists', return_value=False):
            self.assertGreater(host.reap(client, pair), 0)
            client.command = lambda _: dict(active=3, starts=2, workers=[])
            with self.assertRaisesRegex(ValueError, 'drained'):
                host.reap(client, pair)


if __name__ == '__main__':
    unittest.main()
