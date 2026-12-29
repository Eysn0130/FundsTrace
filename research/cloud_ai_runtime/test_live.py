"""Structural tests only. All actual DSH calls require the isolated CLI test."""
import unittest

from harness import WIRE_TOOL
from live import Conversation,ProbeComplete,normalize,plan,reference,own
from worker import QWEN,encode


class Ownership(unittest.TestCase):
    def setUp(self):
        self.log=[]
        self.h=Conversation(None,0,'probe',lambda **msg:self.log.append(msg))
        invite=self.h.next()
        msg=dict(role='user',content=invite['prompt'])
        self.req=dict(model=QWEN,stream=True,store=False,max_tokens=256,
                      stream_options={'include_usage':True},tools=[WIRE_TOOL],messages=[msg])

    def test_unmodified_and_lost_history(self):
        with self.assertRaises(ProbeComplete):
            self.h.chat(encode(self.req))
        self.h.history[1]=[dict(role='user',content='original'),dict(role='assistant',content='ok')]
        with self.assertRaisesRegex(ValueError,'transcript mismatch'):
            self.h.chat(encode(self.req))
        self.assertEqual(self.log[-1]['mismatch']['indexes'],[0])

    def test_unbound(self):
        for k,value in [('tools',[]),('seed',1),('max_tokens',257),('model','other')]:
            with self.assertRaisesRegex(ValueError,'CLI envelope'):
                self.h.chat(encode(dict(self.req,**{k:value})))
        with self.assertRaisesRegex(ValueError,'no pending'):
            self.h.handle(dict(path='/mcp',body=encode(dict(method='tools/call'))))
        self.h.revoke()
        with self.assertRaises(ValueError):
            self.h.chat(encode(self.req))
        self.assertFalse(self.h.active())

    def test_foreign_grant(self):
        self.h.cases[1][1]['edition']+=1
        with self.assertRaises(ValueError):
            self.h.chat(encode(self.req))
        self.assertFalse(self.h.active())

    def test_normalization(self):
        part=dict(type='text',text='complete original')
        user=dict(role='user',content=[part])
        self.assertEqual(normalize([user]),[dict(user,content=part['text'])])
        for changed in [dict(user,content=[part,part]),dict(user,name='extra'),dict(user,role='tool'),
                        dict(user,content=[dict(part,type='file')])]:
            with self.assertRaises(ValueError):
                normalize([changed])

    def test_grounded(self):
        tasks=plan(4,'grounded')
        self.assertEqual(len(tasks),10)
        self.assertEqual([t[0] for t in tasks],[1,2]*5)
        self.assertEqual([t[2] for t in tasks],['shipment reference']*2+[None]*8)
        for i in (1,2):
            for _,prompt,_ in tasks:
                self.assertNotIn(reference(i),prompt)
            self.assertTrue(own(i,reference(i)))
            self.assertFalse(own(i,reference(3-i)))

    def test_workloads(self):
        tasks=plan(7,'source')
        self.assertEqual(len(tasks),18)
        self.assertEqual([t[0] for t in tasks[-3:]],[2,2,1])
        for c in (1,2):
            self.assertEqual(sum(t[0]==c and t[2] is not None for t in tasks),1)
        self.assertEqual([t[0] for t in plan(0,'memory')],[1,2,1])


if __name__=='__main__':
    unittest.main()
