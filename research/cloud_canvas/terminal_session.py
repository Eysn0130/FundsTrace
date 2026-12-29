"""Isolate a synthetic service from its runner and reopen the same on-disk case.

The child owns its database and shuts down its listener and DB before returning
the directory to the parent. No server state, browser profile, port or open file
is reused by the next process.
"""

from contextlib import contextmanager
from multiprocessing import get_context
import os
from pathlib import Path

import httpx

from lab import serve, stop_service
from terminal_lab import fixture
from workbench import mount


def alternate(url, expected):
    from test_event_graph import track
    from test_source_ledger import add_source
    from test_unknown_direction_source import unknown
    from test_native_bank_observations import upload_bytes

    with httpx.Client(base_url=url, timeout=120) as client:
        canvas = client.post(
            '/api/canvases/save', json=dict(case_id=1, name='Synthetic alternate', snapshot={})
        )
        canvas.raise_for_status()
        canvas_id = canvas.json()['canvas_id']
        put = client.put(
            '/api/track/state',
            json=dict(case_id=1, canvas_id=canvas_id, desired_ids=list(expected), expected_ids=[]),
        )
        put.raise_for_status()
        assert set(map(str, put.json()['tracked_ids'])) == set(expected)
        second = client.post('/api/cases', json={'name': 'Synthetic other case'})
        second.raise_for_status()
        other = second.json()['id']
        # Same printed account, filenames and headers. The case and
        # observation are distinct. This source never belongs to the first case.
        raw, name = upload_bytes([unknown('0.41')])
        add_source(client, other, raw, name, timeout=120)
        other_rows = client.get('/api/flows', params=dict(case_id=other, granularity='observations')).json()[
            'rows'
        ]
        (entry,) = other_rows
        assert not entry['payer_account'] and not entry['payee_account'] and entry['amount'] == '0.41'
        track(client, other, other_rows)
        return dict(canvas=canvas_id, case=other, key=str(entry['id']), account=entry['self_account'])


def process(pipe, root, wasm, count):
    # This module never accepts a source directory from the command line.
    os.environ['FUND_DATA_DIR'] = root
    from app import main

    mount(main.app, all_tools=True)
    server, thread, url, _ = serve(0, Path(wasm))
    try:
        records = None
        if count is not None:
            accounts, expected = fixture(url, count)
            records = (accounts, expected, alternate(url, expected))
        pipe.send((url, records))
        if pipe.recv() != 'close':
            raise RuntimeError('Unexpected service control')
    finally:
        stop_service(server, thread)
        pipe.close()


@contextmanager
def service(root, wasm, count=None):
    ctx = get_context('spawn')
    parent, child = ctx.Pipe()
    server = ctx.Process(target=process, args=(child, root, wasm, count))
    server.start()
    child.close()
    try:
        if not parent.poll(600):
            raise TimeoutError('Temporary backend did not finish setup')
        url, records = parent.recv()
        assert url.startswith('http://127.0.0.1:')
        yield url, records, server.pid
    finally:
        if server.is_alive():
            try:
                parent.send('close')
            except (BrokenPipeError, EOFError):
                pass
        parent.close()
        server.join(90)
        if server.is_alive():
            server.terminate()
            server.join(30)
            raise TimeoutError('Temporary backend failed to close')
        if server.exitcode:
            raise RuntimeError(f'Backend exited with status {server.exitcode}')
        server.close()
