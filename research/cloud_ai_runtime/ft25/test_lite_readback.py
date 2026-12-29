"""Purely synthetic readback mutations. No engine or model execution."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import lite_readback as r


def query():
    topic = r.ASK[0]
    body = dict(model=r.EMBED, input=[topic])
    request = r.proof(body)
    identity = r.binding(r.seal(1))
    common = dict(ordinal=1)
    receipt = dict(scope_digest=identity, epoch=1, status='ok', rust_dispatch=True, reuse=False,
                   request=request, input_digest=request, response='b'*64, generation=1,
                   worker=dict(role=r.EMBED, pid=1), ms=2, queue_ms=1, elapsed_ms=4)
    return [dict(kind='lookup_start', ns=1, request=r.proof([r.SEARCH, dict(query=topic, limit=3)]), **common),
            dict(kind='model', ns=6000000, generation=identity, transport=request, texts=r.proof([topic]),
                 inputs=[17], receipt=receipt, **common),
            dict(kind='relay_read', ns=6200000, count=1, response='b'*64, **common),
            dict(kind='revoke', ns=6500000, generation=identity, delivered=1, **common),
            dict(kind='lookup_end', ns=7000000, matches=[1, 0, 1], source_present=True, unique_source=True,
                 calls=[dict(code=200, wire='a'*64, ms=5, bytes=40)], **common)]


class Observation(unittest.TestCase):
    def test_preserve_calls_and_rivals(self):
        events = query()
        result = r.operation(events, 1, {})
        self.assertEqual(result['matches'], [1, 0, 1])
        self.assertEqual(result['calls'][0]['response'], 'b'*64)
        self.assertEqual(result['calls'][0]['relay_wire'], 'a'*64)
        self.assertNotIn('pid', r.encode(result))

    def test_mutations(self):
        for offset, changes in [(0, {'request': 'd'*64}), (1, {'inputs': [2049]}),
                                (1, {'transport': '0'*64}), (1, {'texts': 'd'*64}),
                                (1, {'ordinal': 2}), (2, {'response': 'f'*64}),
                                (3, {'delivered': 0}), (3, {'ns': 181000000000}),
                                (4, {'matches': [0, 1, 1]}), (4, {'matches': [1, 1, 2]}),
                                (4, {'source_present': False}), (4, {'unique_source': False})]:
            events = query()
            events[offset].update(changes)
            with self.assertRaises(ValueError, msg=str(offset)):
                r.operation(events, 1, {})
        for key, value in [('epoch', 9), ('rust_dispatch', False), ('reuse', True),
                           ('input_digest', 'e'*64), ('status', 'late'), ('queue_ms', 99)]:
            events = query()
            events[1]['receipt'][key] = value
            with self.assertRaises(ValueError, msg=key):
                r.operation(events, 1, {})

    def test_missing_or_reordered(self):
        ref = query()
        for changed in (ref[:2]+ref[3:], ref[:2]+[ref[3], ref[2]]+ref[4:],
                        ref[:2]+[ref[2]]+ref[2:], ref[:1]+[dict(kind='denied')]+ref[1:]):
            with self.assertRaises(ValueError):
                r.operation(deepcopy(changed), 1, {})
        with self.assertRaises(ValueError):
            r.validate(ref)
