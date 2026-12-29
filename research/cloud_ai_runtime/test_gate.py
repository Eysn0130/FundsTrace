"""Protocol refusal tests only. No synthetic responses count as model evidence."""
import unittest

from flow import investigation,parse,stamp
from harness import Gate,NAME,TOOL,VERSIONS,WIRE_TOOL
from worker import FIRST,QWEN,decode,encode


class ScopeChecks(unittest.TestCase):
    def setUp(self):
        self.live=True
        self.gate=Gate('synthetic question',source='original',active=lambda:self.live)
        self.version=VERSIONS[0]
        self.gate.mcp(dict(jsonrpc='2.0',id=1,method='initialize',
                           params={'protocolVersion':self.version}),[])
        self.gate.pending=dict(id='one',type='function',
            function=dict(name=NAME,arguments=encode(dict(page='R1'))))
        self.call=dict(jsonrpc='2.0',method='tools/call',id=3,params=dict(name=TOOL,arguments=dict(page='R1')))

    def test_withdraw_prior_to_delivery(self):
        self.live=False
        with self.assertRaises(ValueError):
            self.gate.mcp(self.call,[self.version])
        self.assertFalse(self.gate.delivered)

    def test_one_call(self):
        for headers in [[],[VERSIONS[1]],[self.version,self.version]]:
            with self.assertRaises(ValueError):
                self.gate.mcp(self.call,headers)
        for params in [dict(name=TOOL,arguments=dict(page='R2')),
                       dict(name=TOOL,arguments=dict(page='R1',extra=True)),
                       dict(name='unlisted',arguments={})]:
            with self.assertRaises(ValueError):
                self.gate.mcp({**self.call,'params':params},[self.version])
        self.assertFalse(self.gate.delivered)
        self.assertEqual(self.gate.mcp(self.call,[self.version])[0],200)
        with self.assertRaises(ValueError):
            self.gate.mcp(self.call,[self.version])
        self.assertEqual(len(self.gate.tools),1)

    def test_withdraw_catalog_preserve_data(self):
        self.gate.final_schema=dict(type='object')
        self.gate.mcp(self.call,[self.version])
        turns=[dict(role='user',content=self.gate.prompt),*self.gate.history]
        wire=dict(model=QWEN,messages=turns,stream=True,store=False,tools=[WIRE_TOOL],
                  stream_options=dict(include_usage=True),max_tokens=256)
        def at_send(body):
            actual=decode(body)
            self.assertNotIn('tools',actual)
            self.assertEqual(actual['messages'],turns)
            self.assertEqual(actual['messages'][-1]['content'],'original')
            self.assertEqual(actual['json_schema'],self.gate.final_schema)
            self.live=False
            return {}
        with self.assertRaisesRegex(ValueError,'revoked on return'):
            self.gate.chat(encode(wire),at_send)
        self.assertIsNone(self.gate.answer)
        self.live=True
        for altered in [dict(messages=turns[:1]),dict(tools=[]),dict(model='different'),
                        dict(max_tokens=255),dict(messages=turns[:-1]+[dict(turns[-1],content='replacement')])]:
            with self.assertRaises(ValueError):
                self.gate.chat(encode({**wire,**altered}),self.fail)

    def test_receipt_only_on_page(self):
        state=encode(dict(target=['001','EUR','1.00'],rows=[]))
        options={'A':'match','unknown':'none'}
        packet=encode(dict(state=state,questions=dict(choice=dict(instructions='Synthetic',criteria=options))))
        first={k:dict(choice='unknown') for k in FIRST}
        g=investigation(packet,first,'unknown','budget')
        receipt=stamp(state)
        self.assertNotIn(receipt,g.prompt)
        self.assertNotIn(receipt,encode(g.final_schema))
        self.assertEqual(decode(g.source)['receipt'],receipt)
        x=dict(choice='unknown',confidence=.91,citation='R1',receipt=receipt)
        self.assertEqual(parse(encode(x),options,receipt)['choice'],'unknown')
        for k,v in [('confidence',True),('receipt','absent'),('citation','R2'),('choice','B')]:
            with self.assertRaises(ValueError):
                parse(encode({**x,k:v}),options,receipt)


if __name__=='__main__':
    unittest.main()
