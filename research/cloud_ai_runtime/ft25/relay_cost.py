"""Read the immutable V5 observation. No service imports, grant, dispatch or semantic use."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import math

OBSERVATION = 'aaa1a6771665c1a3db233e37ba32845a2a172313fe81e73e0049049b78d47d69'
PUBLIC = Path(__file__).resolve().parents[1]/'evidence'/'ft25_relay.json'


def check(value):
    if not value:
        raise ValueError('wrong relay history')


def describe_ms(rows, field):
    values = sorted(row[field] for row in rows)
    check(all(type(n) in (int, float) and 0 <= n < 240000 for n in values))
    return dict(n=len(values), minimum=values[0], p50=values[(len(values)-1)//2],
                maximum=values[-1], total=round(math.fsum(values), 6), p95=None)


def inspect(raw):
    check(sha256(raw).hexdigest() == OBSERVATION)
    trial = json.loads(raw)
    stages = trial['steps']
    legs = [leg for stage in stages for leg in stage['legs']]
    sources, queries = legs[::2], legs[1::2]
    check(len(trial['workers']) == 1 and trial['business_verification'] is None
          and len(stages) == 5 and len(legs) == 10 and len({leg['scope'] for leg in legs}) == 10)
    check(len({leg['request'] for leg in queries}) == len({leg['response'] for leg in queries}) == 1)
    check(len({leg['source'] for leg in sources}) == len({leg['request'] for leg in sources}) ==
          len({leg['response'] for leg in sources}) == 2)
    for stage, source, query in zip(stages, sources, queries, strict=True):
        check(source['kind'] == 'source' and query['kind'] == 'query'
              and source['source'] == query['source'] and source['wire_status'] == 200)
        for leg in (source, query):
            check(leg['worker'] == 1 and leg['negative'] == [401, 404, 403, 403, 502, 502])
        if stage is stages[-1]:
            check(query['withdrawn'] is True and query['wire_status'] == 502
                  and query['delivered'] is None and stage['ranks'] == stage['citations'] == [])
        else:
            check(query['withdrawn'] is False and query['wire_status'] == 200
                  and query['delivered'] == query['response'] and len(stage['citations']) == 3)
            check(stage['citations'] == stages[0]['citations'])
            # The measured fourth edition has documents [C,A,B]. Translate rival positions
            # to the first edition before comparing whole orderings, including non-winners.
            index = [2, 0, 1] if stage is stages[3] else [0, 1, 2]
            check([[index[i] for i in order] for order in stage['ranks']] == stages[0]['ranks'])
    check(trial['offered'] == trial['correct'] == 12)
    walls = trial['meter']['arm_wall_ms']
    return dict(receipt=OBSERVATION, wall_ms=walls, correct_citations=trial['correct'],
                per_wall_min=round(trial['correct']*60000/walls, 6),
                separate_denials=dict(sorted(Counter(n for leg in legs for n in leg['negative']).items())),
                queue_after_lookup_ms=describe_ms(sources[1:], 'queue_ms'),
                query_queue_ms=describe_ms(queries, 'queue_ms'), all_queue_ms=describe_ms(legs, 'queue_ms'),
                native_ms=describe_ms(legs, 'native_ms'), response_ms=describe_ms(legs, 'relay_ms'),
                withdrawn_native_ms=queries[-1]['native_ms'], business_verification=None)


if __name__ == '__main__':
    print(json.dumps(inspect(PUBLIC.read_bytes()), separators=(',', ':'), allow_nan=False))
