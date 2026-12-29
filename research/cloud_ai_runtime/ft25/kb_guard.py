"""Input and readback checks for one private, unpublished Lite index.

The grant covers only full synthetic documents or one exact query. This
module has no way to publish a head, relax an owner check or grant tools.
"""
from collections import Counter
from contextlib import contextmanager
import time

from driver import CAP, binding, scope
from retrieve_v2 import MODEL, PINNED, normalize, proof
from worker import EMBED, check, decode, encode, sha
from workloads import DOCS, QUERIES

PATH = '/v1/embeddings'
INPUTS = tuple(DOCS)
ASK = tuple(QUERIES)
FILES = tuple(f'reference-{i}.txt' for i in range(1, 4))
INDEX = tuple(zip(FILES, INPUTS, strict=True))
SOURCE = proof(INDEX)
NATIVE = 'ft25-lite-read/1'


def expected(lane, number):
    if lane == 'index' and type(number) is int and number == 0:
        return INPUTS
    check(lane == 'lookup' and type(number) is int and 1 <= number <= len(ASK), 'unknown grant')
    return (ASK[number-1],)


def envelope(params, remaining):
    """Retain the submitted body and canonical model body identities separately."""
    check(type(params) is dict and set(params) in ({'input', 'model'}, {'input', 'model', 'encoding_format'})
          and params['model'] == EMBED and params.get('encoding_format', 'float') == 'float',
          'unregistered model or encoding')
    raw = params['input']
    texts = [raw] if type(raw) is str else raw
    check(type(texts) is list and 0 < len(texts) <= len(remaining)
          and all(type(t) is str and t for t in texts)
          and tuple(texts) == tuple(remaining[:len(texts)]), 'changed input or order')
    return tuple(texts), encode(dict(model=EMBED, input=texts))


def verify_wire(raw, tokens, n):
    result = decode(raw)
    check(result['model'] == EMBED and len(result['data']) == len(tokens) == n and
          all(type(result['usage'][k]) is int for k in ('prompt_tokens', 'total_tokens')) and
          all(type(x) is int and x > 0 for x in tokens) and
          0 < sum(tokens) == result['usage']['prompt_tokens'] == result['usage']['total_tokens'] <= 2048
          and all(type(v['index']) is int and v['index'] == i for i, v in enumerate(result['data'])),
          'model vectors or token counts')
    normalize([v['embedding'] for v in result['data']])


def seal(number):
    # One distinct session and grant per import or question in one edition.
    return scope(number+1, case=1, epoch=1, edition=1, grant=number+1, revision=1)


class Boundary:
    """The application's relay serializes calls. Check the active edition on both sides."""
    def __init__(self, client, emit):
        check(client.binary == PINNED, 'unexpected supervisor')
        self.client = client
        self.emit = emit
        self.current = None
        self.seen = set()
        self.generation = 0
        self.denied = False

    @contextmanager
    def authorized(self, lane, number, fresh):
        material = expected(lane, number)
        check(not self.denied and self.current is None and fresh() and
              number == self.generation and number not in self.seen, 'stale or concurrent lease')
        claim = seal(number)
        self.client.bind(claim, lane)
        self.seen.add(number)
        self.generation += 1
        grant = dict(lane=lane, number=number, claim=claim, identity=binding(claim),
                     snap=fresh, material=material, rest=material, expires=time.monotonic_ns()+
                     (180 if lane == 'lookup' else CAP[lane]//1000)*10**9,
                     in_flight=False, delivered=0)
        self.current = grant
        try:
            yield
            check(self.granted(grant) and not grant['rest'] and not grant['in_flight'] and
                  grant['delivered'] == len(grant['material']), 'incomplete lease')
        except BaseException:
            self.denied = True
            raise
        finally:
            self.current = None
            check(self.client.command('revoke', scope=claim)['ok'], 'native revoke')
            self.emit('revoke', ordinal=number, generation=grant['identity'],
                      delivered=grant['delivered'])

    def granted(self, grant):
        return (grant is not None and grant is self.current and not self.denied and
                time.monotonic_ns() < grant['expires'] and grant['snap']() and
                self.client.binary == PINNED and grant['claim'] == seal(grant['number'])
                and grant['identity'] == binding(grant['claim']) and
                grant['material'] == expected(grant['lane'], grant['number']) and
                proof(tuple(zip(FILES, DOCS, strict=True))) == SOURCE)

    def __call__(self, role, path, params):
        # The worker entry point is never a general upstream service.
        from relay_v5 import Upstream
        grant = self.current
        try:
            check(self.granted(grant) and not grant['in_flight'] and role == 'embedding' and path == PATH,
                  'unregistered dispatch')
            rows, body = envelope(params, grant['rest'])
            grant['in_flight'] = True
            remaining = (grant['expires']-time.monotonic_ns())//10**6
            check(0 < remaining <= CAP[grant['lane']], 'expired dispatch')
            leg = []
            result = self.client.ask(grant['claim'], grant['lane'], EMBED, leg)(body, remaining)
            event, = leg
            raw = result['raw'].encode()
            counts = result['input_counts']
            verify_wire(raw, counts, len(rows))
            check(event['rust_dispatch'] and event['worker']['weight'] == MODEL and
                  event['scope_digest'] == grant['identity'] and event['request'] == sha(body.encode()) and
                  event['response'] == sha(raw) and not event['reuse'], 'unverified inference')
            self.emit('model', ordinal=grant['number'], generation=grant['identity'],
                      transport=sha(encode(params).encode()), texts=proof(rows), inputs=counts, receipt=event)

            def guard():
                if self.granted(grant) and grant['in_flight']:
                    grant['in_flight'] = False
                    grant['rest'] = grant['rest'][len(rows):]
                    grant['delivered'] += len(rows)
                    self.emit('relay_read', ordinal=grant['number'], response=sha(raw), count=len(rows))
                    return True
                self.denied = True
                return False

            return Upstream(raw, guard)
        except Exception:
            self.denied = True
            self.emit('denied', ordinal=grant['number'] if grant else None, event_count=len(self.seen))
            raise OSError('scope or model failure') from None


def verified_sources(view, reread):
    """Require original, indexed and reopened material. Never derive evidence from a query echo."""
    docs = view['documents']
    check(len(docs) == len(INDEX) and view['generation']['mode'] == 'index'
          and view['generation']['embedding'] == EMBED and view['generation']['model'] is None
          and not view['pages'], 'edition scope')
    ids = set()
    result = []
    for d, (name, source) in zip(docs, INDEX, strict=True):
        part, = d['parts']
        raw = source.encode()
        check(d['id'] == part['id'] and d['name'] == name and d['index_only'] is True and d['sha256'] == sha(raw)
              and part['engine_sha256'] == sha(raw) and reread(part) == raw and
              part['id'] and part['id'] not in ids and len(d['chunks']) == 1, 'original identity')
        ids.add(part['id'])
        chunk, = d['chunks']
        check(chunk['knowledge_id'] == part['id'] and chunk['content'] == source, 'indexed source')
        result.append(dict(original=sha(raw), chunk=sha(chunk['content'].encode())))
    return result


def check_tools(catalog):
    names = Counter(t['name'] for t in catalog['tools'])
    check(names == Counter(('read_document', 'search_knowledge', 'wiki_read_page', 'wiki_search')),
          'MCP tool list')


def evidence(reply, number):
    """Require the target source itself. Record every rival present, independently of ranking."""
    expected('lookup', number)
    check(reply.get('isError', False) is False and type(reply.get('content')) is list and
          all(x.get('type') == 'text' and type(x.get('text')) is str for x in reply['content']),
          'MCP denied or unsupported')
    bodies = [entry['text'] for entry in reply['content']]
    counts = [sum(text.count(source) for text in bodies) for source in INPUTS]
    return dict(ordinal=number, matches=counts, source_present=counts[number-1] > 0,
                unique_source=counts[number-1] == 1 and all(v <= 1 for v in counts))
