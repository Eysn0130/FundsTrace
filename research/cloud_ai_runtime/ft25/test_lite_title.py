"""Synthetic template, input and offline readback checks. No engine or model invocation."""
from copy import deepcopy
from pathlib import Path
import unittest

import lite_title_readback as reader
import title_guard as v2

old = v2.old


def import_events():
    rows = v2.material('index', 0)
    grant = old.binding(old.seal(0))
    req = old.proof(dict(model=old.EMBED, input=rows))
    receipt = dict(request=req, input_digest=req, scope_digest=grant, epoch=1, status='ok',
                   generation=1, worker=dict(pid=3, role=old.EMBED), rust_dispatch=True,
                   reuse=False, response='4'*64, ms=2, queue_ms=1, elapsed_ms=3.5)
    return [dict(kind='import_start', ns=1),
            *(dict(kind='progress', stage=s) for s in reader.v1.STAGES),
            dict(kind='model', generation=grant, texts=old.proof(rows), inputs=[1]*3,
                 ordinal=0, transport=req, receipt=receipt),
            dict(kind='relay_read', response='4'*64, count=3, ordinal=0),
            dict(kind='revoke', delivered=3, generation=grant, ordinal=0, ns=10**7),
            dict(kind='import_end', ns=10**7+1, calls=[dict(bytes=12, code=200, ms=5, wire='5'*64)])]


class Client:
    binary = old.PINNED

    def bind(self, claim, lane):
        self.bound = claim

    def command(self, op, scope):
        return dict(ok=op == 'revoke' and scope == self.bound)


class Followup(unittest.TestCase):
    def test_same_application_sequence(self):
        base = Path(__file__).resolve().parent
        original = (base/'lite_trial.py').read_bytes()
        self.assertEqual(old.sha(original), 'ae6b00710afa66dd7954d101be858159c0f84eb5027f409bc77c25c87bb29cc4')
        self.assertEqual(original.split(b'def run(root):')[1],
                         (base/'lite_title_trial.py').read_bytes().split(b'def run(root):')[1])
        self.assertNotEqual(v2.NATIVE, old.NATIVE)

    def test_whole_originals(self):
        rows = v2.material('index', 0)
        for i, (name, doc) in enumerate(old.INDEX):
            self.assertEqual(rows[i], name+'\n'+doc)
            self.assertEqual(v2.material('lookup', i+1), old.expected('lookup', i+1))
            q = dict(input=[rows[i]], model=old.EMBED)
            self.assertEqual(old.envelope(q, rows[i:])[0], (rows[i],))
            with self.assertRaises(ValueError):
                old.envelope(q, old.INPUTS[i:])
        for variant in (rows[::-1], rows[1:], old.INPUTS, [rows[0][1:]],
                        [rows[0][:-1]], [rows[0]+' '], [rows[0], rows[0]],
                        [old.FILES[1]+'\n'+old.INPUTS[0]]):
            with self.assertRaises(ValueError):
                old.envelope(dict(model=old.EMBED, input=list(variant)), rows)

    def test_stale_rest(self):
        events = []
        host = v2.Boundary(Client(), lambda kind, **data: events.append(kind))
        with self.assertRaises(ValueError):
            with host.authorized('index', 0, lambda: True):
                active = host.current
                self.assertTrue(host.granted(active))
                active['rest'] = old.INPUTS
                self.assertFalse(host.granted(active))
        self.assertTrue(host.denied)
        self.assertEqual(events, ['revoke'])

    def test_loss_after_lookup(self):
        host = v2.Boundary(Client(), lambda *a, **kw: None)
        live = [True]
        with self.assertRaises(ValueError):
            with host.authorized('index', 0, lambda: live[0]):
                active = host.current
                live[0] = False
                self.assertFalse(host.granted(active))
        self.assertFalse(host.granted(active))
        with self.assertRaises(ValueError):
            with host.authorized('index', 0, lambda: True):
                self.fail('reissued a revoked read')

    def test_observer(self):
        good = import_events()
        self.assertEqual(reader.operation(good, 0, {})['calls'][0]['tokens'], [1]*3)
        with self.assertRaises(ValueError):
            reader.v1.operation(good, 0, {})
        for k in ('texts', 'transport', 'generation'):
            bad = deepcopy(good)
            bad[-4][k] = old.proof(old.INPUTS)
            with self.assertRaises(ValueError):
                reader.operation(bad, 0, {})
        for changed in (good[:-3]+good[-2:], good[:3]+good[4:],
                        good[:-3]+[good[-3], *good[-3:]]):
            with self.assertRaises(ValueError):
                reader.operation(changed, 0, {})


if __name__ == '__main__':
    unittest.main()
