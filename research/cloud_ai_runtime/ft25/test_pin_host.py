"""No hardware assumptions or inference in the host protocol unit tests."""
from collections import Counter
from pathlib import Path
import unittest

import pin_panel as panel
import pin_live as live
import pin_plan as plan
from pin_results import Placements, check_process


class Checks(unittest.TestCase):
    def test_immutable_controller_mapping(self):
        for name in plan.positions():
            k=name.split('_')[0]
            data=panel.material('development',name,['synthetic']*24)
            self.assertEqual(data['mode'],'serial' if k=='serial' else 'two')
            self.assertEqual(data['policy'],k)
            self.assertEqual(data['binary'],dict(serial=panel.old.BINARY,two=plan.CANDIDATE).get(k,panel.BINARY))
            self.assertEqual(data['profile']['supervisor'],dict(serial='M22',two='V9').get(k,'V12'))
            self.assertEqual(data['schedule'],plan.waves(6))
        self.assertEqual(panel.material('fresh','far1_a',[])['schedule'],plan.waves(3))
        self.assertEqual(panel.material('fresh','two_a',[])['profile']['supervisor'],'V9')
        for name in ('../test','two','serial_c','three_b','near2_a',''):
            with self.assertRaises(ValueError):
                panel.material('development',name,[])

    def test_handshake(self):
        self.assertEqual(plan.pin(plan.contract()),live.CONTRACT)
        self.assertEqual(live.header('near1')['masks'],[[4],[3],[2]])
        self.assertEqual(live.header('far0')['masks'],[[4],[0],[2]])
        for invalid in ('serial','two','three',None):
            with self.assertRaises(ValueError):
                live.header(invalid)

    def test_no_answer_folder_or_alias(self):
        self.assertEqual(panel.file('fresh').name,'ft25_pin_fresh_frozen.json')
        self.assertEqual(panel.approval('development',None),None)
        with self.assertRaises(ValueError):
            panel.approval('prior',None)
        with self.assertRaises(ValueError):
            panel.storage(Path(),'../development')

    def test_owner(self):
        item=dict(pid=4,adapter=3,slot=1,birth='22')
        info=dict(pid=4,birth='22')
        leg=dict(worker=info,generation=2)
        roster=dict(worker=info,adapter=3)
        check_process(item,leg,roster)
        for key,bad in dict(pid=5,adapter=7,slot=0,birth='23').items():
            with self.assertRaises(ValueError):
                check_process({**item,key:bad},leg,roster)

    def test_observer(self):
        p=Placements(dict(roster={},arrivals=[]),dict(policy='far0'))
        sample=dict(mask=[0],adapter_threads=1,native_threads=3)
        p.sample(1,'issue',sample)
        for change in (dict(mask=[False]),dict(mask=[0,1]),dict(mask=[4]),dict(mask=[]),
                       dict(adapter_threads=True),dict(native_threads=False),dict(extra=1)):
            with self.assertRaises(ValueError):
                p.sample(1,'issue',{**sample,**change})
        for bad in (None,False,-1,0,2,3):
            with self.assertRaises(ValueError):
                p.sample(bad,'issue',sample)
        self.assertEqual(p.stats[1]['checks']['issue'],1)
        with self.assertRaises(ValueError):
            p.finish()

    def test_historical_events_stay_distinct(self):
        p=Placements(dict(roster={'0':{},'1':{},'2':{}},arrivals=[]),dict(policy='two'))
        p.events(dict(events=[dict(event='sent',calls=[dict(slot=1,id=1)])]))
        with self.assertRaises(ValueError):
            p.events(dict(events=[dict(event='sent',calls=[dict(slot=1,id=1,before=None)])]))
        now=Placements(dict(roster={},arrivals=[]),dict(policy='ambient'))
        with self.assertRaises(ValueError):
            now.events(dict(events=[dict(event='sent',calls=[dict(slot=1,id=1)])]))

    def test_experiment_counts(self):
        args=Counter()
        for k in plan.positions():
            x=panel.material('development',k,[])
            args[x['profile']['supervisor']]+=24
        self.assertEqual(args,Counter(M22=48,V9=48,V12=240))


if __name__=='__main__':
    unittest.main()
