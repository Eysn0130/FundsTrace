"""Independent process-free controls for the V7 comparison. No model or latency credit."""
from copy import deepcopy
import subprocess
import unittest

import intake_compare as reader
import intake_live as host
import intake_observe as view
import intake_spec as spec
from worker import encode, sha

MS = 10**6
FIRST = 100*MS
ORIGIN = 300*MS


def transcript(name):
    """Generate the account from host offers, without using the observer's issuer or credit logic."""
    mode, order = name.split('_')
    info = dict(**view.prior.PROFILE, pid=9, birth='42', verify_ms=20., load_ms=20., peak_kib=3)
    worker = dict(supervisor=5, adapter=7, generation=1, info={k: info[k] for k in view.INFO})
    hello = dict(mode=mode, schema=host.SCHEMA, boot=sha(name.encode()), controller=reader.APPROVED,
                 worker='2'*64)
    schedule = spec.schedule(order)
    source = host.seal(list(spec.DOCS))
    offers = [host.offer(v, spec.owner(v['owner']), hello, ORIGIN, source) for v in schedule[1:]]
    receipts = 0
    denied = 0
    seq = 1
    live = {}

    def ledger():
        return dict(offered=132, in_flight=len(live), returned=receipts, busy=denied, withdrawn=0,
                    waiting=132-len(live)-receipts-denied)

    def issue(i, clock):
        nonlocal seq
        seq += 1
        row = schedule[i]
        auth = offers[i-1]['binding']
        key = sha(('knowledge|'+row['binding']+'|'+source+'|'+auth['permission']+'|'+host.RUNTIME).encode())
        end = ORIGIN+row['budget_ms']*MS
        challenge = host.seal([host.SCHEMA, key, hello['worker'], hello['boot'], spec.REQUEST,
                               i, seq, ORIGIN, end])
        live[i] = dict(ticket=i, physical=seq, issue_ns=clock, arrival_ns=ORIGIN,
                       until_ns=end, challenge=challenge)

    def result(i, sent, received, finished, busy=False):
        row = schedule[i]
        event = dict(submitted=sent, received=received, finished=finished,
                     limit=row['budget_ms']-(sent-(ORIGIN if i else FIRST))//MS)
        if busy:
            return dict(**event, outcome={'status': 'busy'}, verified=None)
        wire = dict(scope_digest=row['binding'], generation=1, epoch=1, status='ok', rust_dispatch=True,
                    reuse=False, request=spec.REQUEST, input_digest=spec.REQUEST, response=reader.REPLY)
        costs = dict(queue_ms=0., elapsed_ms=8. if i else 72., native_ms=3., preflight_ms=2.,
                     peak_kib=4, response_bytes=100, counts=list(reader.COUNTS))
        ranks = [[0, 2, 1], [1, 0, 2], [2, 0, 1]]
        check = dict(costs=costs, ranks=ranks, citations=[sha(t.encode()) for t in spec.DOCS],
                     vectors=reader.VECTORS, lexical='3'*64)
        return dict(**event, outcome=wire, verified=check)

    cold = dict(kind='cold', worker=worker, info=info, hello=hello, begin=FIRST,
                **result(0, FIRST+2*MS, FIRST+80*MS, FIRST+90*MS))
    initial = 128 if mode == 'eager' else 8
    for i in [*range(1, initial+1), 129, 130, 131, 132]:
        issue(i, ORIGIN+MS)
    burst = dict(kind='burst', origin=ORIGIN, initial=ledger(), schedule=host.seal(offers))
    items = [cold, burst]
    clock = ORIGIN+30*MS
    for i in [129, 130, 131, 132, *range(1, 129)]:
        if i == 1:
            clock += 20000*MS
        permit = live.pop(i)
        owner = schedule[i]['owner']
        refused = i > 128 and initial == 128
        if refused:
            denied += 1
        else:
            receipts += 1
        finished = clock+2*MS
        if mode == 'window' and 1 <= i <= 120:
            issue(i+8, clock+MS)
        details = result(i, permit['issue_ns']+2*MS, clock, finished, refused)
        items.append(dict(kind='result', permit=permit, owner=owner, counts=ledger(), **details))
        clock += 14*MS
    return items+[dict(kind='final', counts=ledger(), end=clock),
                  dict(kind='closed', revoked=13, workers=0, starts=1, end=clock+100*MS)]


def sample(name):
    events = transcript(name)
    data = view.project(events, name, reader.APPROVED)
    meter = dict(cpu_s=4.1, arm_wall_ms=22500., samples=400, exit=0, survivors=0, major_faults=0,
                 sampled_tree_kib=30, sampled_anon_kib=4, sampled_servers_kib=21)
    return dict(**data, archive=spec.digest(events),
                material=sha((encode(view.box.material(name, reader.APPROVED))+'\n').encode()),
                meter=meter, pressure=dict.fromkeys(view.AMOUNTS, 0))


class Verification(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.arms = [sample(name) for name in spec.ORDERS]
        cls.expected = reader.baseline()

    def test_recompute_both_conditions_and_denominators(self):
        series = reader.summary(self.arms, self.expected)
        a, b = (series['modes'][k] for k in ('eager', 'window'))
        self.assertEqual([a['offered'], a['correct'], a['busy']], [266, 258, 8])
        self.assertEqual([b['offered'], b['correct'], b['busy']], [266, 266, 0])
        self.assertEqual(a['lanes']['lookup']['busy_accounted_ms']['n'], 8)
        self.assertIsNone(a['lanes']['lookup']['verified_correct_ms']['p50'])
        self.assertIsNone(b['lanes']['lookup']['verified_correct_ms']['p95'])
        self.assertGreater(b['lanes']['index']['verified_correct_ms']['p95'], 20000)
        self.assertEqual([v['gained_correct'] for v in series['comparisons']], [4, 4, 0, 0])
        for row in series['positions']:
            self.assertEqual(row['fairness']['intervening_max'], [7]*8)
            self.assertEqual(row['fairness']['correct'], [16]*8)
        self.assertEqual(series['recorded_adoptions'], 0)
        self.assertIsNone(series['measured_financial_write'])

    def test_full_projection_and_recompute(self):
        revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
        report = reader.seal(self.arms, reader.provenance(revision, reader.APPROVED))
        data = (encode(report)+'\n').encode()
        self.assertEqual(reader.verify(data, revision, reader.APPROVED), report['summary'])
        for bad in (data.replace(b'"timeouts":0', b'"timeouts":false', 1),
                    data.replace(b'"schema":', b'"schema":"old","schema":', 1), data[:-1]):
            self.assertNotEqual(bad, data)
            with self.assertRaises(ValueError):
                reader.verify(bad, revision, reader.APPROVED)

    def test_grants_delivery_and_revocation(self):
        name = 'window_ba'
        rows = transcript(name)
        edits = [(0, ['hello', 'worker'], '4'*64), (0, ['info', 'threads'], 2),
                 (0, ['worker', 'adapter'], 9), (0, ['outcome', 'epoch'], True),
                 (1, ['initial', 'waiting'], 0), (2, ['owner'], 9), (4, ['outcome', 'reuse'], True),
                 (6, ['permit', 'challenge'], '8'*64), (6, ['permit', 'physical'], 100),
                 (6, ['outcome', 'input_digest'], '9'*64), (6, ['outcome', 'scope_digest'], '2'*64),
                 (6, ['counts', 'returned'], 100), (-1, ['revoked'], 12), (-1, ['workers'], 1)]
        for n, path, value in edits:
            with self.subTest(n=n, key=path):
                events = deepcopy(rows)
                obj = events[n]
                for k in path[:-1]:
                    obj = obj[k]
                obj[path[-1]] = value
                with self.assertRaises(ValueError):
                    view.project(events, name, reader.APPROVED)
        for invalid in [rows[:-1], rows[:2]+[rows[3]]+rows[3:]]:
            with self.assertRaises(ValueError):
                view.project(invalid, name, reader.APPROVED)

    def test_busy_has_no_native_work(self):
        for field, wrong in [('verified', {}), ('outcome', dict(status='busy', response='4'*64))]:
            rows = transcript('eager_ab')
            rows[2][field] = wrong
            with self.assertRaises(ValueError):
                view.project(rows, 'eager_ab', reader.APPROVED)

    def test_early_reuse_and_out_of_order(self):
        def same_order(a):
            return reader.validate_arm(a, 'window_ab', self.expected)
        for n, col, bad in [(1, 0, True), (5, 1, 7), (5, 3, 1), (13, 2, MS),
                            (13, 3, 1), (5, 4, 600000), (3, 6, 240000*MS),
                            (6, 5, 29*MS), (5, 7, None), (8, 7, [0, False, 6, 3, 2, 4, 10])]:
            with self.subTest(n=n, col=col):
                a = deepcopy(self.arms[1])
                a['rows'][n][col] = bad
                with self.assertRaises(ValueError):
                    same_order(a)
        a = deepcopy(self.arms[1])
        a['rows'][5], a['rows'][6] = a['rows'][6], a['rows'][5]
        with self.assertRaises(ValueError):
            same_order(a)

    def test_malformed_rivals_pressure_and_shape(self):
        changes = [(['responses', 0, 'ranks', 1], [1, 2, 2]), (['starts'], True),
                   (['meter', 'survivors'], 1), (['pressure', 'oom_kill'], 1),
                   (['worker', 'load_ms'], 1000), (['rows', 4, 7, 0], False),
                   (['rows', 8, 7, 1], 19.), (['meter', 'arm_wall_ms'], 1),
                   (['responses', 0, 'citations', 0], '7'*64), (['responses', 0, 'counts', 0], 0)]
        for keys, value in changes:
            with self.subTest(path=keys):
                sample_arm = deepcopy(self.arms[1])
                obj = sample_arm
                for key in keys[:-1]:
                    obj = obj[key]
                obj[keys[-1]] = value
                with self.assertRaises(ValueError):
                    reader.validate_arm(sample_arm, 'window_ab', self.expected)

    def test_drift_is_charged_and_not_removed(self):
        changed = deepcopy(self.arms)
        v = changed[1]['responses'][0]
        v.update(response='6'*64, lexical='4'*64, vectors='5'*64)
        v['ranks'][0] = [0, 1, 2]
        result = reader.summary(changed, self.expected)
        check = result['comparisons'][0]
        self.assertEqual(check['lost_correct'], 129)
        self.assertEqual(check['differences']['lexical'], 129)
        self.assertEqual(check['differences']['citations'], 0)
        self.assertEqual(result['modes']['window']['correct'], 133)
        self.assertEqual(result['modes']['window']['lanes']['lookup']['drift']['ranks'], 4)

    def test_latest_owner_tickets_not_reordered(self):
        a = deepcopy(self.arms[0])
        # Keep the clocks and all response costs identical, exchange physical and logical keys.
        a['rows'][5][:2], a['rows'][13][:2] = a['rows'][13][:2], a['rows'][5][:2]
        with self.assertRaises(ValueError):
            reader.validate_arm(a, 'eager_ab', self.expected)


if __name__ == '__main__':
    unittest.main()
