import copy
import math
import unittest

import score
from worker import FIRST, choice, encode


class Gates(unittest.TestCase):
    def test_adjacent(self):
        def ans(x,k='R'):
            return dict(choice=k,confidence=x)
        for t in (.75,score.CARRIED):
            below=math.nextafter(t,0)
            above=math.nextafter(t,1)
            for a,b,key in [(ans(t),ans(above),'proposal'),(ans(below),ans(t),'weak'),
                            (ans(t),ans(t,'Q'),'disagree'),(ans(t,'unknown'),ans(below,'unknown'),'weak_abstain'),
                            (ans(t,'unknown'),ans(above,'unknown'),'abstain'),(ans(None),ans(t),'invalid'),
                            (ans(True),ans(1),'invalid')]:
                self.assertEqual(score.gate(a,b,t),key)

    def test_d3_compatibility(self):
        # Tied, one-hot and three-way vectors with equal top probability.
        for p in [[.5,.5],[1.,0],[.8,.1,.1],[.8,.2,0],[.9,.1]]:
            pi={str(i):x for i,x in enumerate(p)}
            body=encode(dict(questions={'choice':{'criteria':pi}}))
            h=1+sum(x*math.log(x) for x in p if x)/math.log(len(p))
            a=dict(type='choice',choice='0',probabilities=pi,confidence=h)
            r=dict(model=FIRST[1],usage=dict(input_tokens=50,output_tokens=0),answers=dict(choice=a))
            self.assertEqual(choice(FIRST[1],body,encode(r)),a)
            if abs(h-p[0])>1e-6:
                a['confidence']=p[0]
                with self.assertRaises(ValueError):
                    choice(FIRST[1],body,encode(r))
            # Numeric coincidence must not authenticate a different backend.
            with self.assertRaises(ValueError):
                choice('vllm-d3',body,encode(r))

    def test_score_drift(self):
        p=dict(tokens=12,digest='x',choice='a',confidence=.75,probabilities={'a':.75,'b':.25},ok=True)
        ref=[[p,copy.deepcopy(p)]]
        cand=copy.deepcopy(ref)
        cand[0][0]['confidence']=math.nextafter(.75,0)
        diff=score.compare(ref,cand)
        self.assertEqual(diff['0.75'],{'route_changes':[0],'crossings':[[0,0]]})
        self.assertFalse(diff[FIRST[0]]['choice'])
        self.assertEqual(diff[FIRST[0]]['confidence'],[0])

    def test_percentile(self):
        self.assertEqual(score.dist(range(1,21)),{'p50':10,'p95':19})


if __name__=='__main__':
    unittest.main()
