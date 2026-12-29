"""Check complete native exact-account reads at two legal request sizes.

The experiment changes only how a node first checks its membership. Drawer
observations, events, counterparties and every visible page still use 50.
The comparison itself makes only GET requests to the isolated fixture.
"""

import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import tempfile

import httpx

from lab import serve, stop_service
from ledger_input import prepare


def canonical(value):
    # JSON equality without conflating integer, float, boolean and string.
    # Preserve every array's order, including the transaction order.
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def check_rows(rows, declared):
    seen = set()
    for r in rows:
        key = str(r['id'])
        assert key in declared and key not in seen
        seen.add(key)
        assert list(map(str, r['observation_ids'])) == [key] and r['granularity'] == 'observation'
        expected = declared[key]
        raw = expected['fields']
        assert [
            r[k] for k in ('payer_account', 'payee_account', 'amount', 'currency', 'summary')
        ] == expected['row']
        assert r['amount'] == raw['交易金额'] and r['currency'] == raw['交易币种']
        if expected['who'] == ['unknown']:
            assert not r['payer_account'] and not r['payee_account']
            assert r['source_ledger']['direction'] == 'unknown'
            assert r['source_ledger']['economic_effect'] == (
                'unknown' if raw['交易金额'] == '12.34' else 'no_movement'
            )
    assert seen == declared.keys()


def account_read(client, account, declared, limit):
    """Use real snapshots. Only the outer page number and page size can vary."""
    params = dict(
        case_id=1, canvas_id=0, account=account, account_exact=1, tracked=1, granularity='observations'
    )
    count = len(declared)
    records = []
    byte_count = 0
    snapshot = None
    for page in range(1, math.ceil(count / limit) + 1):
        response = client.get('/api/flows', params={**params, 'size': limit, 'page': page})
        response.raise_for_status()
        byte_count += len(response.content)
        value = response.json()
        assert value.pop('size') == limit and value.pop('page') == page
        assert value['total'] == count and value['case_id'] == 1 and value['canvas_id'] == 0
        assert value['analysis_revision'] and value['membership_digest'] and 'resolution' in value
        rows = value.pop('rows')
        assert len(rows) == min(limit, count - len(records))
        if snapshot is None:
            snapshot = canonical(value)
        assert snapshot == canonical(value), 'Changed metadata within an account'
        records.extend(rows)
    check_rows(records, declared)
    return (snapshot, canonical(records)), byte_count


def compare_contract(url, accounts, records):
    counts = Counter()
    with httpx.Client(base_url=url, timeout=150) as client:
        denied = client.get(
            '/api/flows',
            params=dict(
                case_id=1,
                canvas_id=0,
                account=accounts['mixed'],
                account_exact=1,
                tracked=1,
                granularity='observations',
                size=501,
                page=1,
            ),
        )
        assert denied.status_code == 422 and 'rows' not in denied.json()
        for i, kind in enumerate(('mixed', 'only', 'unknown', 'fan', 'edge')):
            declared = {k: r for k, r in records.items() if kind in r['who']}
            assert declared
            reference = None
            for limit in (500, 50) if i % 2 else (50, 500):
                payload, nbytes = account_read(client, accounts[kind], declared, limit)
                if reference is None:
                    reference = payload
                assert payload == reference, ('Changed fields, scope, metadata or order', kind, limit)
                counts[f'bytes{limit}'] += nbytes
                counts[f'reads{limit}'] += math.ceil(len(declared) / limit)
            counts['checked'] += len(declared)
    print(json.dumps(dict(exactAccounts=5, overLimit=422, **counts)), flush=True)


def main(args):
    server, thread, url, _ = serve(0, args.wasm)
    try:
        accounts, records, _, _ = prepare(url, args.n, args.size)
        compare_contract(url, accounts, records)
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--n', type=int, default=600)
    parser.add_argument('--size', type=int, default=501)
    parser.add_argument('--wasm', required=True, type=Path)
    args = parser.parse_args()
    if not 5 <= args.size <= 1000 or args.n < args.size + 16:
        parser.error('Provide size 5 through 1000 and at least size + 16 accounts.')
    with tempfile.TemporaryDirectory(prefix='canvas-account-') as root:
        os.environ['FUND_DATA_DIR'] = root
        main(args)
