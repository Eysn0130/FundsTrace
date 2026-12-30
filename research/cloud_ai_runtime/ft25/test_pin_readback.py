"""Synthetic placement proofs and exact replay of earlier public cost arithmetic."""
from copy import deepcopy
import unittest

import pin_verify as audit
import pin_plan as p
import pin_panel as box


def control(k):
    active=k in p.MASKS
    wanted=p.MASKS[k] if active else [p.CPU]*(2 if k=='serial' else 3)
    roles=[24,24] if len(wanted)==2 else [24,12,12]
    proofs=[]
    for n,mask in zip(roles,wanted,strict=True):
        count=n if active else 0
        checks=dict(birth=int(active),issue=count,callback=count,delivery=count,host=n)
        proofs.append(dict(mask=mask,least_threads=1,most_threads=3,checks=checks))
    return dict(position=k+'_a',policy=k,supervisor=dict(serial='M22',two='V9').get(k,'V12'),
                collection_ns=8000,binary=dict(serial=box.old.BINARY,two=p.CANDIDATE).get(k,box.BINARY),
                effective=dict(slots=proofs,worst_host_ns=22,total_host_ns=319))


def events(k):
    return [dict(d3_generation=2 if k=='serial' else 2+(i%2)) for i in range(24)]


class Readback(unittest.TestCase):
    def test_all_and_only(self):
        for k in p.MODES:
            audit.placement(control(k),events(k))
            for change in (dict(binary='7'*64),dict(policy='three'),dict(supervisor='unknown'),
                           dict(collection_ns=318)):
                with self.assertRaises(ValueError):
                    audit.placement({**control(k),**change},events(k))

    def test_one_missing_effective_observation(self):
        for k in p.MODES:
            for slot in (0,1):
                for field in ('birth','issue','callback','delivery','host'):
                    x=control(k)
                    x['effective']['slots'][slot]['checks'][field]-=1
                    with self.assertRaises(ValueError):
                        audit.placement(x,events(k))

    def test_unverified_group(self):
        for change in (dict(mask=[1]),dict(mask=[0,2]),dict(least_threads=0),
                       dict(least_threads=False),dict(most_threads=0)):
            x=control('near1')
            x['effective']['slots'][1].update(change)
            with self.assertRaises(ValueError):
                audit.placement(x,events('near1'))
        shifted=events('ambient')
        shifted[0]['d3_generation']=3
        with self.assertRaises(ValueError):
            audit.placement(control('ambient'),shifted)

    def test_unchanged_public_charges(self):
        prior=p.fixed('ft25_lanes_development',p.DEVELOPMENT)
        spec=p.fixed('ft25_lanes_development_frozen',p.FROZEN)
        for k in ('serial','two'):
            pos={x['position']:x for x in prior['positions'] if x['position'].startswith(k+'_')}
            times={name:audit.validate_time(a['times'],k,6) for name,a in pos.items()}
            self.assertEqual(audit.common_costs(pos,times,spec,k),prior['summary']['modes'][k])
            missing=deepcopy(times)
            missing[k+'_a'].pop()
            with self.assertRaises(ValueError):
                audit.common_costs(pos,missing,spec,k)


if __name__=='__main__':
    unittest.main()
