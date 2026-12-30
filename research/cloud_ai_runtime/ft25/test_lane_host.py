"""Synthetic host controls. Do not invoke model processes or an active trial store."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import lane_panel as panel
import lane_live as host
import lane_fault as fault
import lane_controls as controls
from driver import binding, scope
from lane_plan import check, digest, encode, plan
from worker import CLOCK


def packet(k):
    return encode(dict(state=str(k), questions=dict(choice=dict(type='choice',
          instructions='synthetic', criteria={'A': 'one', 'B': 'two'}))))


def packets():
    return [packet(i//2) for i in range(24)]


class Host(unittest.TestCase):
    def test_issuer(self):
        a, b, c = host.offers(packets(), [0, 2, 4], 2)
        self.assertEqual([a['id'], b['id'], c['id']], [4, 5, 6])
        self.assertEqual(a['binding']['scope'], scope(1, case=1, epoch=2, grant=1004))
        h = digest(b'0')
        self.assertEqual(a['binding']['source'], h)
        hand = binding(scope(1, case=1, epoch=2, grant=1004))
        expected = '|'.join(['pair', hand, h, a['binding']['permission'], host.RUNTIME])
        self.assertEqual(host.bound(a), digest(expected.encode()))
        self.assertEqual(a['request'], digest(packet(0).encode()))

    def test_no_alias(self):
        one = fault.batch(packet(9), 1)
        two = fault.batch(packet(9), 2)
        self.assertEqual(len({host.bound(k) for k in one+two}), 6)
        self.assertEqual(len({k['request'] for k in one+two}), 1)
        for k in 'session case revision edition canvas grant epoch'.split():
            v = fault.batch(packet(9), 1)[0]
            v['binding']['scope'][k] += 1
            self.assertNotEqual(host.bound(v), host.bound(one[0]))

    def test_inputs(self):
        for schedules in ([1], [1, 2, 1], [1, 2], [0,2,-1], [1,2,24], [0,2,True]):
            with self.assertRaises(ValueError):
                host.offers(packets(), schedules, 1)
        p = packets()
        p[0] = '{"questions":0,"questions":{}}'
        with self.assertRaises(ValueError):
            host.offers(p, [0, 2, 4], 1)

    def test_time(self):
        with self.assertRaises(host.Denied):
            with host.until(CLOCK()-1):
                self.fail('expired')
        with host.until(CLOCK()+host.NS):
            pass

    def test_refusal_contains_no_partial_reply(self):
        a = dict(complete=False, begin_ns=1, closed_ns=12, denial='pressure',
                 waves=[dict(deliveries=[dict(unverified=True)])])
        self.assertEqual(host.refusal(a),dict(scheduled=24, waves_started=1, reason='pressure',
                                             observed_deliveries=1, elapsed_ns=11))
        a['denial'] = 'unsupported'
        with self.assertRaises(ValueError):
            host.refusal(a)
        a.update(denial=None,complete=True)
        with self.assertRaises(ValueError):
            host.refusal(a)

    def test_full_material(self):
        for name in plan()['positions']:
            v = panel.material('fresh', name, packets())
            self.assertEqual(set(v), {'packets', 'mode', 'profile', 'binary', 'schedule'})
            self.assertEqual(v['packets'], packets())
            self.assertEqual(v['schedule'], plan()['schedules']['fresh'])
            self.assertEqual(v['profile'], plan()['profiles'][v['mode']])
        self.assertEqual(panel.pin(plan()), panel.CONTROL)

    def test_interventions(self):
        self.assertEqual(set(fault.ORDERS), set(controls.EXPECTED))
        self.assertEqual(controls.EXPECTED['cancel'], ('cancelled',))
        self.assertEqual(controls.EXPECTED['expiry'], ('timeout',))
        self.assertEqual(fault.mode('old_grant'), 'three')
        for name in fault.ORDERS:
            info = controls.plant(name, 'b'*64)
            self.assertEqual(info['previous'], 'b'*64 if name == 'reopen' else None)
            self.assertNotIn('answer', info)
            self.assertNotIn('prior', info)

    def test_unchanged_arm(self):
        with TemporaryDirectory() as temp:
            d = Path(temp).resolve()
            p = d/'serial_a'
            p.mkdir()
            meter = dict(samples=1, exit=0, survivors=0, sampled_tree_kib=12, arm_wall_ms=1)
            panel.write(p/'meter', meter)
            panel.write(d/'serial_a.material', [])
            panel.write(p/'measurement', {})
            stamp = dict(parent='a'*64, commitment='b'*64, revision='c'*40, position='serial_a',
                         finished=True, exit=0, collection_ns=2_000_000, pressure=dict(oom=0, oom_kill=0),
                         meter=panel.pin(meter), material=panel.pin([]), measurement=panel.pin({}))
            panel.write(p/'stamp', stamp)
            def verify():
                return panel.locked(d, 'serial_a', 'c'*40, 'b'*64, 'a'*64)
            self.assertEqual(verify(), stamp)
            with self.assertRaises(ValueError):
                panel.locked(d, 'serial_a', 'c'*40, 'b'*64, 'd'*64)
            (p/'measurement').write_bytes(b'')
            with self.assertRaises(ValueError):
                verify()

    def test_boundary_without_measurements(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            revision = 'c'*40
            spec = dict(positions=plan()['positions'], family='fresh')
            def status():
                return panel.opaque_status(folder,spec,revision)
            initial = panel.pin(spec)
            self.assertEqual(status()['closed'],0)
            d = folder/'serial_a'
            d.mkdir()
            self.assertIsNone(status()['partial']['stamp'])
            stamp = dict(position=d.name,revision=revision,commitment=initial,parent=initial,
                         exit=0,finished=True)
            panel.write(d/'stamp',stamp)
            self.assertEqual(status()['closed'],1)
            e = folder/'paired13_a'
            e.mkdir()
            refused = dict(reason='pressure', waves_started=1, scheduled=24,
                           observed_deliveries=0, elapsed_ns=100)
            panel.write(e/'refusal',refused)
            panel.write(e/'stamp',dict(position=e.name,revision=revision,commitment=initial,
                        parent=panel.pin(stamp),exit=1,refusal=panel.pin(refused)))
            self.assertEqual(status()['partial']['reason'],'pressure')
            self.assertIsNone(status()['scores'])
            (folder/'barrier_a').mkdir()
            with self.assertRaises(ValueError):
                status()

    def test_no_mount_of_truth(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            out = root/'ft25/arm'
            out.mkdir(parents=True)
            assets = [*panel.bins(root), root/'b12548', root/'llama.tar.gz',
                      root/'material', *(root/(r+'.gguf') for r in host.FIRST)]
            for path in assets:
                path.parent.mkdir(exist_ok=True, parents=True)
                path.touch()
            cmd = panel.isolated(root, 'lane_live.py', root/'material', out)
            self.assertIn('--unshare-all', cmd)
            self.assertIn('--clearenv', cmd)
            self.assertIn(panel.HERE/'lane_live.py', cmd)
            self.assertNotIn(panel.HERE/'lane_fault.py', cmd)
            self.assertNotIn(panel.HERE/'lane_panel.py', cmd)
            for name in panel.OPERATOR:
                self.assertNotIn(panel.BASE/name, cmd)
            self.assertNotIn(root, [cmd[k+1] for k,v in enumerate(cmd) if v in ('--bind', '--ro-bind')])


if __name__ == '__main__':
    unittest.main()
