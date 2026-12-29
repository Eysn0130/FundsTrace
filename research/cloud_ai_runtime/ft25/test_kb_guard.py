"""Offline transport mutations. No inference, engine or semantic acceptance credit."""
from copy import deepcopy
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).parent))
import kb_guard as guard


class Inputs(unittest.TestCase):
    def test_no_content_change(self):
        q = guard.ASK[1]
        rows, body = guard.envelope({'model': guard.EMBED, 'input': q}, (q,))
        self.assertEqual(rows, (q,))
        self.assertEqual(body, guard.encode({'model': guard.EMBED, 'input': [q]}))
        for values in ([], [q, q], q+' ', [q+'x'], [guard.ASK[0]], [1], [[q]]):
            with self.assertRaises(ValueError):
                guard.envelope({'model': guard.EMBED, 'input': values}, (q,))
        for key, value in [('encoding_format', 'base64'), ('model', 'other'), ('truncate', True)]:
            obj = dict(model=guard.EMBED, input=[q])
            obj[key] = value
            with self.assertRaises(ValueError):
                guard.envelope(obj, (q,))

    def test_lane_and_order(self):
        for lane, number in [('lookup', 0), ('lookup', 4), ('index', 1), ('index', False),
                             ('lookup', True), ('chat', 1)]:
            with self.assertRaises(ValueError):
                guard.expected(lane, number)
        docs = list(guard.expected('index', 0))
        for changed in (docs[::-1], docs[1:], docs+[docs[2]], docs[:1]*2):
            with self.assertRaises(ValueError):
                guard.envelope(dict(model=guard.EMBED, input=changed), guard.INPUTS)
        self.assertEqual(guard.envelope(dict(model=guard.EMBED, input=docs),
                                        guard.INPUTS)[0], guard.INPUTS)

    def test_identity_and_stale_lease(self):
        # Exercise only a predicate. No dispatch methods are available on this fixture.
        class Pin:
            binary = guard.PINNED

        current = [True]
        host = guard.Boundary(Pin(), None)
        claim = guard.seal(1)
        job = dict(lane='lookup', number=1, claim=claim, identity=guard.binding(claim),
                   expires=time.monotonic_ns()+10**9, material=guard.expected('lookup', 1),
                   snap=lambda: current[0])
        host.current = job
        self.assertTrue(host.granted(job))
        self.assertFalse(host.granted(dict(job)))
        current[0] = False
        self.assertFalse(host.granted(job))
        current[0] = True
        for k in claim:
            modified = dict(job, claim=dict(claim, **{k: claim[k]+1}))
            host.current = modified
            self.assertFalse(host.granted(modified), k)
        for entry in (dict(job, identity='a'*64), dict(job, expires=0),
                      dict(job, material=guard.expected('lookup', 2))):
            host.current = entry
            self.assertFalse(host.granted(entry))
        host.current = job
        host.client.binary = 'f'*64
        self.assertFalse(host.granted(job))
        host.client.binary = guard.PINNED
        host.current = None
        self.assertFalse(host.granted(job))

    def test_vector_cardinality_norm_and_usage(self):
        row = dict(index=0, embedding=[1]+[0]*1023)
        obj = dict(model=guard.EMBED, data=[row], usage=dict(prompt_tokens=1, total_tokens=1))
        guard.verify_wire(guard.encode(obj), [1], 1)
        for change in (dict(obj, data=[row, row]), dict(obj, data=[dict(row, index=True)]),
                       dict(obj, data=[dict(row, embedding=[0]*1024)]),
                       dict(obj, data=[dict(row, embedding=[1]*1023)]),
                       dict(obj, usage=dict(prompt_tokens=True, total_tokens=True))):
            with self.assertRaises(ValueError):
                guard.verify_wire(guard.encode(change), [1], 1)

    def test_tool_catalog_and_echo(self):
        catalog = [dict(name=v) for v in ('search_knowledge', 'read_document', 'wiki_read_page', 'wiki_search')]
        guard.check_tools(dict(tools=catalog))
        for bad in (catalog[1:], catalog+catalog[:1], catalog+[dict(name='write')]):
            with self.assertRaises(ValueError):
                guard.check_tools(dict(tools=bad))

        def text(s):
            return dict(content=[dict(type='text', text=s)])

        self.assertFalse(guard.evidence(text(guard.ASK[0]), 1)['source_present'])
        self.assertFalse(guard.evidence(text(guard.INPUTS[1]), 1)['source_present'])
        self.assertFalse(guard.evidence(text(guard.INPUTS[0]*2), 1)['unique_source'])
        self.assertTrue(guard.evidence(text(guard.INPUTS[0]), 1)['unique_source'])
        with self.assertRaises(ValueError):
            guard.evidence(dict(text(guard.INPUTS[0]), isError=True), 1)

    def test_source_and_chunk_identity(self):
        docs = []
        for i, (name, text) in enumerate(guard.INDEX):
            sha = guard.sha(text.encode())
            docs.append(dict(name=name, index_only=True, id=i+1, sha256=sha,
                parts=[dict(id=i+1, engine_sha256=sha)], chunks=[dict(knowledge_id=i+1, content=text)]))
        raw = dict(generation=dict(mode='index', embedding=guard.EMBED, model=None), documents=docs, pages=[])

        def read(part):
            return guard.INPUTS[part['id']-1].encode()

        self.assertEqual(len(guard.verified_sources(raw, read)), 3)
        with self.assertRaises(ValueError):
            guard.verified_sources(raw, lambda _: b'wrong')
        for key in ('id', 'content', 'chunk', 'source', 'order', 'duplicate'):
            view = deepcopy(raw)
            d = view['documents'][1]
            if key == 'id':
                d['parts'][0]['id'] = 1
            elif key == 'content':
                d['chunks'][0]['content'] += ' '
            elif key == 'chunk':
                d['chunks'][0]['knowledge_id'] = 1
            elif key == 'source':
                d['parts'][0]['engine_sha256'] = '0'*64
            elif key == 'order':
                view['documents'].reverse()
            else:
                d['chunks'] *= 2
            with self.assertRaises(ValueError, msg=key):
                guard.verified_sources(view, read)


if __name__ == '__main__':
    unittest.main()
