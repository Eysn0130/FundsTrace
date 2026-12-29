"""Functional tests for a registration under load and during a real membership edit.

Only the adapter clock is advanced. The barrier after the native original
read does not replace its inputs, bytes or result. No test hooks are served.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
from threading import Event
from unittest.mock import patch

import httpx

from lab import serve, stop_service
from terminal_authority import evidence
from terminal_lab import emit, fixture
import unoriented


def publication(client, key):
    result = client.get(
        '/api/flows',
        params=dict(case_id=1, canvas_id=0, tracked=1, ids=key, granularity='observations'),
    )
    result.raise_for_status()
    data = result.json()
    assert data['total'] == len(data['rows']) == 1 and str(data['rows'][0]['id']) == key
    row = data['rows'][0]
    assert not row['payer_account'] and not row['payee_account']
    assert row['source_ledger']['direction'] == 'unknown'
    source = evidence(client, 1, key)
    return dict(
        case_id=1,
        canvas_id=0,
        case_generation=1,
        canvas_generation=1,
        analysis_revision=data['analysis_revision'],
        membership_digest=data['membership_digest'],
        resolution_revision=data['resolution']['revision'] or '',
        source_id=source['source_id'],
        record_no=source['source_row'],
    )


def bind(client, key, params):
    result = client.post('/lab/unoriented/' + key + '/bind', params=params)
    result.raise_for_status()
    data = result.json()
    assert 'cells' not in data and result.headers['cache-control'] == 'no-store'
    return {'X-Canvas-Original': data['read_id']}


def read(client, key, params, headers):
    return client.get('/lab/unoriented/' + key, params=params, headers=headers)


def denied(reply):
    assert reply.status_code == 409 and set(reply.json()) == {'detail'}, reply.status_code


def exact(reply, key, entry):
    reply.raise_for_status()
    article = reply.json()
    assert reply.headers['cache-control'] == 'no-store'
    assert article['flow_id'] == key and article['source_row'] == entry['origin']
    assert article['column_count'] == len(entry['fields']) == 28
    assert [(r['column'], r['header'], r['value']) for r in article['cells']] == [
        (i, k, v) for i, (k, v) in enumerate(entry['fields'].items(), 1)
    ]


def commit_membership(client, before, after):
    response = client.put(
        '/api/track/state',
        json=dict(
            case_id=1, canvas_id=0, expected_ids=sorted(before, key=int), desired_ids=sorted(after, key=int)
        ),
    )
    response.raise_for_status()
    final = response.json()['tracked_ids']
    assert len(final) == len(after) and set(map(str, final)) == after


def during_read(client, key, entry, full, removed):
    from app.services import trace_review

    admitted = publication(client, key)
    headers = bind(client, key, admitted)
    verified = Event()
    resume = Event()
    native = trace_review._readable_original

    def wait_for_edit(case, locators):
        value = native(case, locators)
        assert value and len(value[2]) == 28
        assert len(locators) == 1 and str(value[0]['flow_id']) == key
        verified.set()
        if not resume.wait(120):
            raise TimeoutError('Membership change did not complete')
        return value

    with (
        patch.object(trace_review, '_readable_original', wait_for_edit),
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        pending = pool.submit(read, client, key, admitted, headers)
        try:
            if not verified.wait(60):
                if pending.done():
                    raise AssertionError(('Missing native call', pending.result().status_code))
                raise TimeoutError('No verified article')
            commit_membership(client, full, full - {removed})
            assert not pending.done()
        finally:
            resume.set()
        denied(pending.result(timeout=120))

    # In one variant the target is still present. Its own cells have not
    # changed, yet the full publication no longer matches the old one.
    if removed != key:
        changed = publication(client, key)
        assert changed['membership_digest'] != admitted['membership_digest']
        exact(read(client, key, changed, bind(client, key, changed)), key, entry)
    else:
        denied(client.post('/lab/unoriented/' + key + '/bind', params=admitted))
    commit_membership(client, full - {removed}, full)
    denied(read(client, key, admitted, headers))
    restored = publication(client, key)
    assert restored['membership_digest'] == admitted['membership_digest']
    exact(read(client, key, restored, bind(client, key, restored)), key, entry)


def capacity(client, key, entry):
    params = publication(client, key)
    with patch.object(unoriented, 'monotonic', return_value=0.0) as clock:
        early = bind(client, key, params)
        last = bind(client, key, params)
        clock.return_value = 89.999
        exact(read(client, key, params, early), key, entry)
        clock.return_value = 90.0
        denied(read(client, key, params, last))
        pending = [bind(client, key, params) for _ in range(65)]
        denied(read(client, key, params, pending[0]))
        exact(read(client, key, params, pending[1]), key, entry)
        exact(read(client, key, params, pending[-1]), key, entry)
        clock.return_value = 180.0
        current = bind(client, key, params)
        denied(read(client, key, params, pending[2]))
        exact(read(client, key, params, current), key, entry)
    emit(capacity=64, expired=2, recovered=True)


def run(wasm):
    from app import main

    unoriented.mount_original(main.app)
    server, thread, url, _ = serve(0, wasm)
    try:
        _, rows = fixture(url, 5)
        unknown = [key for key, entry in rows.items() if entry['who'] == ['unknown']]
        assert len(unknown) == 2
        mixed = next(key for key, entry in rows.items() if entry['tag'] == 'SYN-SINGLE-0000')
        with httpx.Client(base_url=url, timeout=180) as client:
            for index, key in enumerate(unknown, 1):
                for removed in (key, mixed):
                    during_read(client, key, rows[key], set(rows), removed)
                    emit(observation=index, removedSelf=removed == key, delivered=0, restored=28)
            capacity(client, unknown[0], rows[unknown[0]])
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--wasm', type=Path, required=True)
    with tempfile.TemporaryDirectory(prefix='canvas-inflight-') as root:
        os.environ['FUND_DATA_DIR'] = root
        run(parser.parse_args().wasm)
