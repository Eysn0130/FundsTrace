import unittest
from harness import Gate,terminal
from truth import fixtures,independent
from worker import FIRST,choice,decode,encode,validate

class Contract(unittest.TestCase):
    def test_real_contracts(self):
        body=encode({'state':'x','questions':{'choice':{'type':'choice','instructions':'x','criteria':{'a':'a','b':'b'}}}})
        for role,valid,invalid in [(FIRST[0],.9,.8),(FIRST[1],.5310044064107188,.9)]:
            self.assertEqual(validate(role,body),'/v1/systemone')
            a=dict(type='choice',choice='a',probabilities={'a':.9,'b':.1},confidence=valid)
            result=dict(answers=dict(choice=a),model=role,usage=dict(input_tokens=10,output_tokens=0))
            self.assertEqual(choice(role,body,encode(result)),a)
            for field,bad in [('confidence',invalid),('confidence',True),('probabilities',{'a':1}),
                              ('choice','b'),('probabilities',{'a':.91,'b':.1})]:
                wrong=dict(result,answers=dict(choice={**a,field:bad}))
                with self.assertRaises(ValueError):
                    choice(role,body,encode(wrong))
            result['usage']['output_tokens']=False
            with self.assertRaises(ValueError):
                choice(role,body,encode(result))

    def test_oracle(self):
        for source,answer in fixtures(121):
            self.assertEqual(independent(source)[0],answer)
            source['rows'].append(source['rows'][0])
            with self.assertRaises(ValueError):
                independent(source)

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            decode('{"obj":{"a":1,"a":2}}')

    def test_withdrawal(self):
        gate=Gate('x','R1',active=lambda:False)
        with self.assertRaises(ValueError):
            gate.mcp(dict(jsonrpc='2.0',method='tools/list'),[])
        with self.assertRaises(ValueError):
            gate.chat('{}',self.fail)

    def test_stream(self):
        with self.assertRaises(ValueError):
            terminal('data: [DONE]\n')
        for calls in [[{'index':1}],[{'index':0},{'index':1}]]:
            msg=dict(model='qwen35-9b',choices=[dict(index=0,delta=dict(tool_calls=calls))])
            with self.assertRaisesRegex(ValueError,'parallel'):
                terminal('data: '+encode(msg))

if __name__=='__main__':
    unittest.main()
