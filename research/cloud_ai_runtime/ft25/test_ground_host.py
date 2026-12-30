"""V11 clocks, page ownership and aliasing controls using public synthetic material."""
from copy import deepcopy
import unittest

import ground_plan as plan
import ground_live as live
import ground_observe as obs
import ground_verify as audit
from worker import decode,encode


def input_with_tool(key,page):
    return encode(dict(messages=[dict(role='assistant',tool_calls=[dict(id=key)]),
                                 dict(role='tool',tool_call_id=key,content=page)]))


def previous():
    original=plan.previous()
    row=dict(completed=True,meter=deepcopy(original['meter']),turns=[],pressure=dict(max=0))
    for r in original['records']:
        turn=deepcopy(r)
        turn['calls']=turn.pop('dispatches')
        turn['source_turn']=bool(turn['proof'])
        turn['tool']=dict(facts=turn['proof']['source']) if turn['proof'] else None
        for v in turn['calls']:
            v['role']=obs.QWEN if 'prompt' in v else obs.EMBED
            if v['role']==obs.QWEN:
                v['comparison']=v['request']
                v['cached_tokens']=0
        turn['returned_ms']=turn['ms']
        turn['answer_first_ms']=turn['first_upstream_ms']
        row['turns'].append(turn)
    return row


class Host(unittest.TestCase):
    def test_operator_sources(self):
        b=obs.box
        self.assertEqual(b.pin(b.selection()),b.REGISTRY)
        self.assertTrue(set(b.READERS).isdisjoint((*b.q.PROGRAM,*b.EXTRA)))
        self.assertTrue({'ft25/session_public.py','ft25/recovery_public.py',
                         'ft25/lookup_readback.py','ft25/qcpu_probe.py'}<=set(b.READERS))
        for k in b.READERS:
            self.assertEqual(b.original(b.AUDIT,b.P/k),(b.P/k).read_bytes())

    def test_reason_filter(self):
        for exc,reason in ((TimeoutError(),'timeout'),(live.review.Denied('deadline'),'deadline'),
                          (live.review.Denied('lookup_worker'),'lookup_worker'),
                          (ValueError('CLI exit'),'CLI exit'),(OSError('details'),'system'),
                          (ValueError('unknown text'),'unclassified')):
            self.assertEqual(live.failure(exc),reason)

    def test_scopes(self):
        for c in (1,2):
            a,b=plan.roles(c)
            g=live.granted(c,a,b)
            self.assertEqual(g['page'],plan.signature(c)['page'])
            for key in a:
                for x,y in ((dict(a,**{key:a[key]+1}),b),(a,dict(b,**{key:b[key]+1}))):
                    with self.assertRaises(ValueError):
                        live.granted(c,x,y)

    def test_exact_lookup(self):
        for case in (1,2):
            known=plan.previous()['records'][case-1]['knowledge']
            self.assertEqual(obs.seal(plan.lookup(case)),known['request'])
            self.assertEqual(obs.retrieval(case,'shipment reference',
                dict(ranks=known['rival_order'],vector_sha=known['vector']),live=True),known)

    def test_original_citation_and_scope(self):
        for case in (1,2):
            page=obs.address(case,'shipment reference')
            chat,kb=plan.roles(case)
            self.assertEqual(obs.binding(chat),page.chat)
            self.assertEqual(obs.binding(kb),page.lookup)
            original=plan.previous()['records'][case-1]['proof']
            for suffix in (' [R1]','[R1]'):
                proof=page.verify(chat,kb,plan.BOOKS[case],
                         dict(name=obs.TOOL,facts_sha256=page.source),page.value+suffix)
                checked=obs.citation(page,proof)
                self.assertTrue(checked['citation_matched'])
                self.assertEqual(checked['source'],original['source'])
                self.assertEqual(checked['byte_range'],original['byte_range'])
                with self.assertRaises(ValueError):
                    obs.citation(obs.address(3-case,'shipment reference'),proof)
                with self.assertRaises(ValueError):
                    obs.citation(page,dict(proof,source_range=[0,1]))

    def test_normalization_retains_page(self):
        a=input_with_tool('one','page')
        self.assertEqual(obs.normalized(a),obs.normalized(input_with_tool('other','page')))
        self.assertNotEqual(obs.normalized(a),obs.normalized(input_with_tool('one','page!')))
        x=decode(a)
        x['messages'][1]['tool_call_id']='other'
        with self.assertRaises(ValueError):
            obs.normalized(encode(x))
        x['messages']*=2
        with self.assertRaises(ValueError):
            obs.normalized(encode(x))

    def test_reference_proof(self):
        row=previous()
        old=plan.previous()
        self.assertTrue(audit.exact(audit.matched(row,old)))
        for f in (lambda v:v['turns'][0]['proof'].update(source='a'*64),
                  lambda v:v['turns'][1]['knowledge'].update(vector='b'*64),
                  lambda v:v['turns'][2]['calls'][0].update(prompt='c'*64),
                  lambda v:v['turns'][-1].update(answer='d'*64),
                  lambda v:v['turns'][0]['calls'][0].update(response='e'*64),
                  lambda v:v['turns'][0]['calls'][1].update(predicted_n=500),
                  lambda v:v['turns'][3].update(correct=False)):
            bad=deepcopy(row)
            f(bad)
            self.assertFalse(audit.exact(audit.matched(bad,old)))

    def test_changed_normalized_wire(self):
        row=previous()
        other=deepcopy(row)
        other['turns'][2]['calls'][0]['comparison']='f'*64
        self.assertFalse(audit.exact(audit.matched(row,other)))

    def test_failure_cost(self):
        good=previous()
        bad=deepcopy(good)
        bad['completed']=False
        a=audit.summary([good,good])
        b=audit.summary([good,bad])
        self.assertEqual(a['wall_ms'],b['wall_ms'])
        self.assertEqual((a['correct'],b['correct'],b['offered']),(20,10,20))
        self.assertAlmostEqual(a['correct_per_min'],2*b['correct_per_min'],places=5)
        self.assertIsNone(b['first_answer_ms']['p95'])
        self.assertIsNone(b['financial_writes'])
        self.assertIsNone(audit.matched(bad,good))

    def test_rank_threshold(self):
        for n in (0,1,19):
            self.assertIsNone(audit.distribution(range(1,n+1))['p95'])
        self.assertEqual(audit.distribution(range(1,21)),
                         dict(n=20,p50=10,p95=19,maximum=20))
        for v in (float('inf'),-1,False):
            with self.assertRaises(ValueError):
                audit.distribution([v])


if __name__=='__main__':
    unittest.main()
