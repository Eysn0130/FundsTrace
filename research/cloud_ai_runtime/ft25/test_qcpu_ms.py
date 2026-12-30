"""Source comparison, disjoint history and independent clock controls."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import qcpu_clock as clock
import qcpu_first_failure as failure
import qcpu_ms_box as box
import qcpu_ms_observe as observer
import qcpu_ms_verify as reader


def trace():
    start=10**9
    at=start+1_234_567
    s=dict(origin=start,launch_ns=at,launch_ms=359998,stage='blind',serialized=start+2*10**9)
    command=dict(request=dict(command=dict(op='stage')),reply=dict(until=start+360*10**9),
                 received_ns=at-1)
    return dict(origin=1000,end=start+3*10**9,stages=[s],dispatch=[command])


class Launch(unittest.TestCase):
    def test_sources_and_inputs(self):
        box.audit_sources()
        self.assertEqual(box.DESIGN,clock.pin(clock.registration()))
        self.assertEqual(box.base.BINARY,box.BINARY)
        self.assertEqual(box.PARENT,failure.REV)
        self.assertEqual(clock.PARENT,failure.RESULT)
        self.assertEqual(box.ORDER,clock.registration()['order'])
        self.assertEqual(set(box.HOST).intersection(box.base.ENTRY),set())

    def test_preserve_first(self):
        first=failure.public()
        self.assertEqual([p['completed'] for p in first['positions']],[False]*16)
        self.assertEqual(first['follow_up']['profiles'],[])
        self.assertNotEqual(first['spec']['schema'],clock.STUDY)
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            self.assertNotEqual(box.base.folder(root),box.folder(root))

    def test_round_down_once(self):
        t=trace()
        x=observer.clocks(t)
        self.assertEqual(x,[dict(stage='blind',remaining_ns=359998765433,ms=359998)])
        for edit in (lambda s:s.update(launch_ms=359999),
                     lambda s:s.update(launch_ms=359998.0),
                     lambda s:s.update(launch_ns=s['origin']),
                     lambda s:s.pop('launch_ns'),
                     lambda s:s.update(serialized=s['origin']+360*10**9)):
            bad=deepcopy(t)
            edit(bad['stages'][0])
            with self.assertRaises(ValueError):
                observer.clocks(bad)

    def test_expired_or_before_ready(self):
        t=trace()
        for prepare in (lambda d:d['dispatch'][0].update(received_ns=d['end']),
                        lambda d:d['dispatch'][0]['reply'].update(until=d['end']),
                        lambda d:d['stages'][0].update(launch_ns=d['end']+1)):
            bad=deepcopy(t)
            prepare(bad)
            with self.assertRaises(ValueError):
                observer.clocks(bad)

    def test_partial_without_launch(self):
        t=trace()
        t['stages']=[dict(origin=t['stages'][0]['origin'])]
        t['reason']='timeout'
        self.assertEqual(observer.clocks(t),[])
        del t['reason']
        with self.assertRaises(ValueError):
            observer.clocks(t)

    def test_require_both_clocks(self):
        times=observer.clocks(trace())
        cost=dict(ms=300, total_ms=310)
        row=dict(completed=True,launches=times,blind=cost,investigation=cost)
        with self.assertRaises(ValueError):
            reader.launches(row)
        times.append(dict(times[0],stage='investigation'))
        reader.launches(row)
        for bad in (dict(row,launches=list(reversed(times))),
                    dict(row,launches=times+times),
                    dict(row,blind=dict(cost,ms=360000))):
            with self.assertRaises(ValueError):
                reader.launches(bad)


if __name__=='__main__':
    unittest.main()
