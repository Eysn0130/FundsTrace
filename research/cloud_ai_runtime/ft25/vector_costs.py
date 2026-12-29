"""Separate start, wait and service from latency of complete citation batches."""
from pathlib import Path
import sys

from vector_public import decode, encode, verify, dist


def compute(data):
    summary = verify(data)
    costs = {}
    for mode, base in summary.items():
        arms = [a for a in data['arms'] if a['mode'] == mode]
        rows = [r for a in arms for r in a['rows']]
        calls = [leg for r in rows for leg in r['legs'] if not leg['hit']]
        workers = [w for a in arms for w in a['workers']]
        wall = base['wall_ms'] / 1000
        waits = {k: sum(v['dispatch']['queue_ms'] for v in calls if v['kind'] == k)/1000
                 for k in ('source', 'query')}
        service = sum(v['dispatch']['ms'] for v in calls)/1000
        verify_s = sum(v['verify_ms'] for v in workers)/1000
        load_s = sum(v['load_ms'] for v in workers)/1000
        rest = wall-service-verify_s-load_s-sum(waits.values())
        hits = [r for r in rows if all(v['hit'] for v in r['legs'])]
        missed = [r for r in rows if not any(v['hit'] for v in r['legs'])]
        if rest < 0 or len(missed)+len(hits) != len(rows):
            raise ValueError('unexpected overlap or mixed hit')
        costs[mode] = dict(
            wall_s=round(wall, 6), source_queue_s=round(waits['source'], 6),
            query_queue_s=round(waits['query'], 6), http_s=round(service, 6),
            verify_s=round(verify_s, 6), load_s=round(load_s, 6), other_s=round(rest, 6),
            hits=len(hits), hit_ms=dist(r['elapsed_ms'] for r in hits),
            misses=len(missed), miss_ms=dist(r['elapsed_ms'] for r in missed),
            warm_miss_ms=dist(r['elapsed_ms'] for r in missed if r['index']),
            correct_citations=base['correct_citations'], measured_writes=None)
    return costs


if __name__ == '__main__':
    print(encode(compute(decode(Path(sys.argv[1]).read_bytes()))))
