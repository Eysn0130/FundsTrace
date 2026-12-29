"""Host protocol controls with public shapes only. Never execute either Rust program."""
from copy import deepcopy
import unittest

import intake_box as box
import intake_live as host
from intake_spec import ORDERS, owner, schedule, REQUEST
from worker import CLOCK, encode, sha


def arm():
    origin = CLOCK()
    info = dict(controller='1'*64, mode='window', boot='2'*64, worker='3'*64)
    row = schedule('ba')[1]
    offer = host.offer(row, owner(8), info, origin, '4'*64)
    b = offer['binding']
    until = origin+600_000_000_000
    name = sha(('knowledge|'+row['binding']+'|'+'4'*64+'|'+b['permission']+'|'+host.RUNTIME).encode())
    d = dict(ticket=1, physical=2, arrival_ns=origin, issue_ns=origin, until_ns=until,
             challenge=host.seal([host.SCHEMA, name, '3'*64, '2'*64, REQUEST, 1, 2, origin, until]))
    return d, offer, info, origin


class Controls(unittest.TestCase):
    def test_material_order_and_mounts(self):
        for name in ORDERS:
            mode, direction = name.split('_')
            a = box.material(name, '6'*64)
            self.assertEqual(a['mode'], mode)
            self.assertEqual(a['rows'], schedule(direction))
            self.assertEqual(sha(a['request'].encode()), REQUEST)
            self.assertEqual(a['owners'], [owner(n) for n in range(1, 14)])
            self.assertEqual(set(a), {'mode', 'request', 'rows', 'owners', 'binary'})
            self.assertEqual({k.name for k in box.MOUNT}, {
                'stage.py', 'driver.py', 'meter.py', 'worker.py', 'lookup_v6.py', 'intake_live.py'})
        for name, binary in [('window', '2'*64), ('eager_ab', 'N'*64), ('window_ab', 'a'*63)]:
            with self.assertRaises(ValueError):
                box.material(name, binary)

    def test_full_frame_and_no_issuer_collision(self):
        origin = CLOCK()
        info = dict(controller='1'*64, mode='eager', boot='2'*64, worker='3'*64)
        inputs = box.material('eager_ab', '1'*64)
        offers = [host.offer(r, owner(r['owner']), info, origin, '4'*64) for r in inputs['rows'][1:]]
        frame = dict(op='present', origin_ns=origin, offers=offers)
        self.assertLess(len(encode(frame).encode())+1, host.LIMIT)
        self.assertEqual(len({o['binding']['permission'] for o in offers}), 12)
        self.assertTrue(all(v['binding'] == offers[i%8]['binding']
                            for i, v in enumerate(offers[:128])))

    def test_physical_id_and_binding(self):
        d, v, info, start = arm()
        host.validate_permit(d, v, info, start, 2)
        for key, bad in [('physical', 3), ('ticket', 2), ('until_ns', d['until_ns']+1),
                         ('arrival_ns', start+1), ('issue_ns', start-1), ('challenge', '0'*64)]:
            with self.assertRaises(ValueError):
                host.validate_permit({**d, key: bad}, v, info, start, 2)
        for mutate in (lambda t: t.update(request='1'*64),
                       lambda t: t['binding'].update(source='8'*64),
                       lambda t: t['binding']['scope'].update(epoch=5)):
            edited = deepcopy(v)
            mutate(edited)
            with self.assertRaises(ValueError):
                host.validate_permit(d, edited, info, start, 2)
        with self.assertRaises(ValueError):
            host.offer(schedule('ba')[1], owner(1), info, start, '4'*64)

    def test_lost_or_reassigned_credit(self):
        c = dict(offered=132, waiting=130, in_flight=2, returned=0, busy=0, withdrawn=0)
        one = dict(lane='index', owner=1)
        two = dict(lane='index', owner=2)
        host.accounts(c, True, {1: one, 2: two}, 0, 0)
        for state in (dict(c, waiting=129), dict(c, busy=True), dict(c, offered=131)):
            with self.assertRaises(ValueError):
                host.accounts(state, True, {1: one, 2: two}, 0, 0)
        with self.assertRaises(ValueError):
            host.accounts(c, True, {1: one, 2: one}, 0, 0)
        with self.assertRaises(ValueError):
            host.accounts(c, False, {1: one, 2: two}, 0, 0)

    def test_deadline_does_not_reopen(self):
        with self.assertRaises(ValueError):
            with host.bounded(CLOCK()-1):
                self.fail('past deadline')
        with host.bounded(CLOCK()+10**9):
            self.assertGreater(host.timer(CLOCK()+10**8), 0)

    def test_busy_cannot_return_any_partial(self):
        busy = dict(id=2, status='busy')
        self.assertEqual(host.checked_busy(busy), (dict(status='busy'), None))
        for extra in [dict(status='timeout'), dict(legs={}), dict(response='1'*64)]:
            with self.assertRaises(ValueError):
                host.checked_busy({**busy, **extra})


if __name__ == '__main__':
    unittest.main()
