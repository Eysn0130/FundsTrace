"""Fixed public, synthetic development search workload. No semantic or business authority."""
from hashlib import sha256
from itertools import permutations, product
import json
from pathlib import Path
import sys

P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P))
from worker import EMBED, check, encode
from workloads import DOCS, QUERY_PREFIX

SOURCES = '38c476a509927259d8fd7105a0e307cb27a2fa8463bb2bb04f311950103fae91'
ORDERS = ('single_ab', 'packed_ab', 'packed_ba', 'single_ba')
TEMPLATES = (
    'Which record mentions {}?',
    'Find the reference for {}.',
    'Search the documents for {}.',
    'Where does the collection describe {}?',
    'Locate the original entry about {}.',
)
PHRASES = (
    ('the basalt shipment', 'the shipment of basalt', 'the basalt in transit',
     'the archived basalt consignment', 'the violet record of basalt'),
    ('the optical lens', 'the lens for optics', 'the lens in the library',
     'the silver record of a lens', 'the archived optical lens'),
    ('the cedar samples', 'the samples of cedar', 'the cedar in storage',
     'the cabinet with cedar specimens', 'the archived cedar sample'),
)
# This ordinal alone is a post-inference withdrawal. It is always last.
WITHDRAW = 25


def digest(raw):
    return sha256(raw).hexdigest()


def seal(value):
    return digest(encode(value).encode())


def material():
    check(digest((P/'workloads.py').read_bytes()) == SOURCES and len(DOCS) == 3,
          'different synthetic sources')
    groups = []
    orders = tuple(permutations(range(3)))
    distinct = set()
    for j, (variant, template) in enumerate(product(range(5), TEMPLATES)):
        texts = [QUERY_PREFIX+template.format(PHRASES[i][variant]) for i in orders[j % 6]]
        check(not distinct.intersection(texts) and len(set(texts)) == 3 and
              sum(len(s.encode())+1 for s in texts) <= 2048, 'duplicate or oversized request')
        distinct.update(texts)
        groups.append(texts)
    check(len(distinct) == 75 and len(groups) == WITHDRAW, 'material count')
    return groups


def truth(groups):
    # Re-identify each source by one unique public noun, independently
    # of the permutation. No labels travel with the embedding requests.
    anchors = ('basalt', 'lens', 'cedar')
    source = {}
    for word in anchors:
        owner, = [v for v in DOCS if word in v.lower().replace('.', '').split()]
        source[word] = digest(owner.encode())
    check(len(set(source.values())) == 3, 'ambiguous corpus')
    result = []
    for group in groups:
        row = []
        for text in group:
            words = text.lower().rstrip('?.').split()
            key, = [v for v in anchors if v in words]
            row.append(source[key])
        check(len(row) == 3 and set(row) == set(source.values()), 'rival coverage')
        result.append(row)
    return result


def schedule(name):
    check(name in ORDERS, 'unknown arm')
    order = list(range(1, WITHDRAW))
    if name.endswith('_ba'):
        order.reverse()
    return order+[WITHDRAW]


def body(items):
    return encode(dict(model=EMBED, input=items))


def commitment():
    groups = material()
    answers = truth(groups)
    check(all(row == [digest(DOCS[i].encode()) for i in tuple(permutations(range(3)))[j % 6]]
              for j, row in enumerate(answers)), 'independent disagreement')
    return dict(version='ft25-lookup-cohort/1', producer=SOURCES, source=seal(DOCS),
                source_request=digest(body(DOCS).encode()), questions=seal(groups),
                oracle=seal(answers), offers=len(groups)*3, positives=72, withheld=3,
                per_group_seconds=240, orders={k: seal(schedule(k)) for k in ORDERS})


if __name__ == '__main__':
    print(json.dumps(commitment(), indent=2, allow_nan=False))
