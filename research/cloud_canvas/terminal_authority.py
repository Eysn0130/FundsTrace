"""Independent synthetic original registration and rebind checks.

Two different canvases intentionally contain identical tracked IDs. The
membership digest alone cannot distinguish their original read authorities.
"""

import argparse
import os
from pathlib import Path
import tempfile

import httpx
from terminal_lab import emit
from terminal_session import service


def evidence(client, case, key):
    value = client.get(f'/api/v1/cases/{case}/flows/{key}/sources')
    value.raise_for_status()
    (source,) = value.json()['items']
    assert source['observation_flow_id'] == key
    return source


def authority(url, expected, alternative):
    with httpx.Client(base_url=url, timeout=120) as client:
        observations = [key for key, row in expected.items() if row['who'] == ['unknown']]
        assert len(observations) == 2

        def view(canvas):
            result = client.get(
                '/api/flows',
                params=dict(
                    case_id=1,
                    canvas_id=canvas,
                    ids=','.join(observations),
                    tracked=1,
                    granularity='observations',
                ),
            )
            result.raise_for_status()
            body = result.json()
            assert {str(r['id']) for r in body['rows']} == set(observations)
            return body

        first, second = view(0), view(alternative['canvas'])
        assert first['canvas_id'] != second['canvas_id']
        for name in ('membership_digest', 'analysis_revision'):
            assert first[name] == second[name], name
        other = evidence(client, alternative['case'], alternative['key'])
        wrong = evidence(
            client, 1, next(key for key, row in expected.items() if row['tag'] == 'SYN-SINGLE-0000')
        )
        registrations = {key: evidence(client, 1, key) for key in observations}
        assert len({wrong['source_id'], other['source_id'], registrations[observations[0]]['source_id']}) == 3
        misses = []
        for key in observations:
            selected = registrations[key]
            peer = next(s for k, s in registrations.items() if k != key)
            assert peer['source_id'] == selected['source_id'] and peer['source_row'] != selected['source_row']
            path = '/lab/unoriented/' + key
            params = dict(
                case_id=1,
                canvas_id=0,
                analysis_revision=first['analysis_revision'],
                membership_digest=first['membership_digest'],
                resolution_revision=first['resolution']['revision'],
                case_generation=1,
                canvas_generation=2,
                source_id=selected['source_id'],
                record_no=selected['source_row'],
            )
            faults = {
                'sameIDsOtherCanvas': dict(canvas_id=alternative['canvas']),
                'case': dict(case_id=alternative['case']),
                'differentRegisteredSource': dict(source_id=wrong['source_id']),
                'otherCaseSource': dict(source_id=other['source_id']),
                'sameFileWrongPosting': dict(record_no=peer['source_row']),
                'oldRevision': dict(analysis_revision='d' * 32),
                'oldResolution': dict(resolution_revision='old'),
                'oldMembers': dict(membership_digest='d' * 64),
                'newCaseGeneration': dict(case_generation=3),
                'newCanvasGeneration': dict(canvas_generation=4),
            }

            def claim():
                result = client.post(path + '/bind', params=params)
                result.raise_for_status()
                data = result.json()
                assert (
                    data['source_id'] == selected['source_id']
                    and data['source_row'] == selected['member_row']
                )
                assert 'cells' not in data and result.headers.get('cache-control') == 'no-store'
                return {'X-Canvas-Original': data['read_id']}

            def missing(reply):
                assert reply.status_code in (404, 409, 422) and 'cells' not in reply.json(), reply.status_code

            outcomes = {}
            missing(client.get(path, params=params))
            # Bind the genuine A first, then change only the use of that read.
            for label, change in faults.items():
                headers = claim()
                response = client.get(path, params={**params, **change}, headers=headers)
                missing(client.get(path, params=params, headers=headers))
                outcomes[label] = response.status_code
                if response.status_code not in (404, 409, 422) or 'cells' in response.json():
                    misses.append([key, label])
            for label in (
                'case',
                'differentRegisteredSource',
                'otherCaseSource',
                'sameFileWrongPosting',
                'oldRevision',
                'oldResolution',
                'oldMembers',
            ):
                missing(client.post(path + '/bind', params={**params, **faults[label]}))
            headers = claim()
            response = client.get(path, params=params, headers=headers)
            response.raise_for_status()
            missing(client.get(path, params=params, headers=headers))
            data = response.json()
            assert data['flow_id'] == key and data['source_id'] == selected['source_id']
            assert data['source_row'] == expected[key]['origin'] == selected['member_row']
            assert data['sha256'] == selected['sha256']
            assert [(c['header'], c['value']) for c in data['cells']] == list(expected[key]['fields'].items())
            emit(unknown=key, denials=outcomes, original=len(data['cells']))
        assert not misses, misses


def run(args):
    with tempfile.TemporaryDirectory(prefix='canvas-authority-') as root:
        with service(root, args.wasm, 5) as (url, records, _):
            _, expected, alternative = records
            authority(url, expected, alternative)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', required=True, type=Path)
    with tempfile.TemporaryDirectory(prefix='canvas-authority-client-') as client:
        os.environ['FUND_DATA_DIR'] = client
        run(cli.parse_args())
