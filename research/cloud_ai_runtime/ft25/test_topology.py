"""V4 admission and parser receipt checks. M27 runs retain the original proof."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).parent))
from topology import (CONTROLLER,MASKS,POST,SEQUENCE,frames,inputs,layout,terminal_writer,validate_layout)


class Placement(unittest.TestCase):
    def setUp(self):
        self.before=dict(order=SEQUENCE,code=inputs(),controller=CONTROLLER,probes={
            k:dict(layout=layout(k),binary='a'*64,probe=True,child=MASKS[k]) for k in MASKS})
        self.name='topo_spread_ab'
        self.obs=dict(version='0.4.0',name=self.name,layout=layout('spread'),stable=True,exit=0,
            controller=CONTROLLER,binary='a'*64,issuer=self.before['code']['box_v4.py'],
            quota=400000,period=100000,start_mib=95,end_mib=100,wall_s=100,
            cpu_cgroup=dict(usage_usec=2,user_usec=1,system_usec=1,nr_periods=1,
                            nr_throttled=0,throttled_usec=0))

    def test_refuse_changed_or_unverified_placement(self):
        self.assertEqual(validate_layout(self.name,self.obs,self.before),[0,1,2,4])
        for patch in (dict(stable=False),dict(exit=False),dict(exit=None),dict(quota=300000),dict(quota=450000),dict(start_mib=4096),
                      dict(layout=layout('packed')),dict(controller='b'*64),dict(binary='b'*64),
                      dict(name='topo_spread_ba'),dict(cpu_cgroup={}),dict(period=True,quota=4),
                      dict(end_mib=True),dict(wall_s=True),
                      dict(layout=dict(layout('spread'),mask=[False,1,2,4]))):
            with self.assertRaises(ValueError):
                validate_layout(self.name,dict(self.obs,**patch),self.before)

    def test_bind_return_and_all_parse_attempts(self):
        def event(name,t,**kwargs):
            return dict(event=name,t=t,arm='two',case='window',**kwargs)
        log=[event('send',1,seq=1,path=POST),event('response',2,seq=1,sha256='a'*64),
             event('framing',3,body='a'*64,result='returned',line=None,elapsed_ns=1)]
        self.assertEqual(frames(log)[0]['seq'],1)
        for bad in (log[:2],log+log[2:],log[:2]+[dict(log[2],body='b'*64)],
                    log[:2]+[dict(log[2],result='other_data')]):
            with self.assertRaises(ValueError):
                frames(bad)

    def test_original_adapter_checks_retained(self):
        here=Path(__file__).parent
        a=(here/'proof_v2.py').read_text().splitlines()
        b=(here/'proof_v4.py').read_text().splitlines()
        delta=[i for i,(x,y) in enumerate(zip(a,b,strict=True)) if x!=y]
        self.assertEqual(len(delta),5)
        self.assertTrue(all(i==0 or a[i].startswith('def ') or 'mask=[' in a[i] or 'audit(events,' in a[i]
                            for i in delta))

    def test_commitment_requires_both_exact_probes(self):
        for patch in (dict(probe=False),dict(probe=1),dict(child=MASKS['spread']),dict(binary='f'*64)):
            probes=self.before['probes'].copy()
            probes['packed']=dict(probes['packed'],**patch)
            with self.assertRaises(ValueError):
                validate_layout(self.name,self.obs,dict(self.before,probes=probes))

    def test_closure_is_an_extra_read_only(self):
        def event(name,t,**kwargs):
            return dict(event=name,t=t,arm='two',case='window',**kwargs)
        def parse(t,b):
            return event('framing',t,body=b,result='returned',line=None,elapsed_ns=1)
        log=[]
        for i,d in enumerate(('a'*64,'b'*64)):
            log.extend([event('send',i*3,seq=i,path=POST),
                        event('response',i*3+1,seq=i,sha256=d),parse(i*3+2,d)])
        close=event('closing_generated',6,body='c'*64,elapsed_ns=3)
        last=parse(7,'c'*64)
        got=frames(log+[close,last])
        self.assertEqual([x['seq'] for x in got],[0,1,None])
        self.assertEqual([x['origin'] for x in got],['native','native','gateway'])
        self.assertEqual([x['closing_ns'] for x in got],[None,None,3])
        for bad in (log+[last],log+[close],log+[close,close,last],
                    log+[dict(close,t=2),last],log+[close,dict(last,body='d'*64)],
                    log+[dict(close,body='b'*64),dict(last,body='b'*64)],
                    log+[dict(close,arm='single'),last],log[:-1]+[close,last],
                    log+[close,dict(last,line=721)],log+[dict(close,elapsed_ns=-1),last]):
            with self.assertRaises(ValueError):
                frames(bad)

    def test_local_answer_cannot_replace_native_response(self):
        def turn(sha):
            return dict(path=POST,sha256=sha*64,response=dict(sha256=sha.upper()*64))
        posts=[turn('a'),turn('b')]
        terminal=dict(gateway_close=True,model_request_sha256=['b'*64],
                      final_model_response_sha256='B'*64)
        readings=[dict(origin='native',response_sha256=x['response']['sha256']) for x in posts]
        readings.append(dict(origin='gateway',response_sha256='Z'*64))
        def verify(changes):
            row=dict(posts=posts,review=dict(terminal_match=True,terminal=dict(terminal,**changes)))
            terminal_writer(row,readings)
        verify({})
        for change in (dict(gateway_close=False),dict(model_request_sha256=['a'*64,'b'*64]),
                       dict(final_model_response_sha256='Z'*64)):
            with self.assertRaises(ValueError):
                verify(change)
