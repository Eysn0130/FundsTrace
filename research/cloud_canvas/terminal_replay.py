"""Full terminal observation and event pages before, during and after history.
A real process restart retains only the disposable database and registered sources.
"""

import argparse
import os
from pathlib import Path
import tempfile

import httpx
from playwright.sync_api import sync_playwright

from interaction_lab import idle
from lab import HERE
from terminal_authority import authority, evidence
from terminal_session import service
from terminal_lab import audit, browse, emit, open_node


def reserve(client, key, page):
    source = evidence(client, 1, key)
    params = page.evaluate("""()=>{
      const g=state.lastGraph,ctx=caseContext();
      return {case_id:ctx.caseId,canvas_id:ctx.canvasId||0,case_generation:ctx.generation,
        canvas_generation:ctx.canvasGeneration,analysis_revision:g.analysis_revision,
        membership_digest:g.membership_digest,resolution_revision:g.resolution_revision??''};
    }""")
    params.update(source_id=source['source_id'], record_no=source['source_row'])
    path = f'/lab/unoriented/{key}'
    reply = client.post(path + '/bind', params=params)
    reply.raise_for_status()
    assert 'cells' not in reply.json()
    return path, params, {'X-Canvas-Original': reply.json()['read_id']}


def retired(client, request):
    path, params, headers = request
    response = client.get(path, params=params, headers=headers)
    assert response.status_code == 409 and 'cells' not in response.json(), response.status_code


def current_page(browser, url, errors):
    page = browser.new_page(viewport={'width': 1600, 'height': 1000})
    page.set_default_timeout(120000)
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url + '/lab/')
    page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
    page.evaluate("""async ()=>{
      if (state.caseId!==1 || state.canvasId) {
        selectCase(1);activateCanvas(0);
        await loadGraph(false,caseContext());
      }
    }""")
    idle(page)
    return page


def verify_step(page, accounts, expected, step, articles):
    audit(page, accounts, expected)
    selected = set()
    if articles:
        selected = {
            key for key, r in expected.items() if r['who'] == ['unknown'] or r['tag'] == 'SYN-SINGLE-0000'
        }
    for kind, account in accounts.items():
        browse(page, kind, account, expected, selected)
    assert not selected
    assert page.evaluate("!document.querySelector('#labOriginal') && !ledgerLab.current")
    emit(complete=step, tracked=len(expected), articles=articles)


def change(page, action, target, prior, want):
    with page.expect_response(
        lambda r: r.url.endswith('/api/track/state') and r.request.method == 'PUT'
    ) as pending:
        if action == 'remove':
            result = page.evaluate("id=>FundsCanvasEditor.membership.set([id],false)", target)
            assert (
                result['ok'] and result['status'] == 'confirmed' and list(map(str, result['ids'])) == [target]
            )
        else:
            assert action in ('undo', 'redo')
            assert page.evaluate('action=>FundsCanvasEditor.history[action]()', action) is True
    receipt = pending.value
    assert receipt.status == 200, receipt.status
    body = receipt.request.post_data_json
    for ids, expected in (
        (body['expected_ids'], prior),
        (body['desired_ids'], want),
        (receipt.json()['tracked_ids'], want),
    ):
        assert set(map(str, ids)) == set(expected) and len(ids) == len(expected)
    idle(page)
    assert page.evaluate("""async ()=>{
      const old=window.disposed;delete window.disposed;
      return !old.root.isConnected && !await old.read(1,'observations');
    }""")


def history(page, client, accounts, expected, kind, articles):
    # The highest-numbered terminal payment crosses the page boundary.
    # The second history controls a source without any known side.
    target = (
        max(
            (k for k, r in expected.items() if r['tag'].startswith('SYN-SINGLE-')),
            key=lambda k: expected[k]['tag'],
        )
        if kind == 'mixed'
        else next(k for k, r in expected.items() if r['who'] == ['unknown'] and r['row'][2] == '12.34')
    )
    prior = expected
    reduced = {k: r for k, r in expected.items() if k != target}
    full_digest = page.evaluate('state.lastGraph.membership_digest')
    short_digest = None
    for i, (action, included) in enumerate(
        [('remove', False), ('undo', True), ('redo', False), ('undo', True)]
    ):
        want = expected if included else reduced
        claim = reserve(client, next(key for key, r in prior.items() if r['who'] == ['unknown']), page)
        before = open_node(page, accounts[kind])
        assert (target in before['ids']) == (target in prior)
        page.evaluate("()=>{window.disposed=ledgerLab.current;}")
        change(page, action, target, prior, want)
        retired(client, claim)
        digest = page.evaluate('state.lastGraph.membership_digest')
        if not included:
            short_digest = short_digest or digest
        assert (digest == full_digest) == included and short_digest != full_digest
        assert digest == (full_digest if included else short_digest)
        evidence_after = page.evaluate(
            """async key=>{
          const p=new URLSearchParams({case_id:1,canvas_id:0,ids:key,size:50,granularity:'observations'});
          const original=await api('/api/flows?'+p);
          p.set('tracked','1');
          const current=await api('/api/flows?'+p);
          return [original.total,original.rows.map(row=>[String(row.id),row.amount,row.currency]),
            current.total,original.membership_digest,current.membership_digest];
        }""",
            target,
        )
        row = expected[target]['row']
        assert evidence_after == [1, [[target, row[2], row[3]]], int(included), digest, digest], action
        verify_step(page, accounts, want, f'{kind}-{i}-{action}', articles)
        prior = want


def run(args, root):
    errors = []
    with service(root, args.wasm, args.count) as (url, records, first):
        accounts, expected, alternate = records
        if args.authority:
            authority(url, expected, alternate)
        with sync_playwright() as pw, httpx.Client(base_url=url, timeout=120) as client:
            browser = pw.chromium.launch(executable_path=args.browser)
            page = current_page(browser, url, errors)
            audit(page, accounts, expected)
            if args.rebind:
                keys = [
                    dict(key=k, amount=r['row'][2]) for k, r in expected.items() if r['who'] == ['unknown']
                ]
                mixed = [k for k, r in expected.items() if 'mixed' in r['who']]
                outcomes = page.evaluate(
                    (HERE / 'terminal_rebind.js').read_text(),
                    dict(accounts=accounts, keys=keys, other=alternate, mixed=mixed),
                )
                emit(rebound=outcomes)
                assert {(r['mode'], r['stage']) for r in outcomes} == {
                    (mode, stage) for mode in ('case', 'canvas') for stage in ('page', 'original')
                }
            verify_step(page, accounts, expected, 'opening', args.articles)
            for kind in args.history:
                history(page, client, accounts, expected, kind, args.articles)
            pending = reserve(
                client, next(key for key, r in expected.items() if r['who'] == ['unknown']), page
            )
            browser.close()
    assert not errors, errors
    with service(root, args.wasm) as (url, records, second):
        assert first != second and records is None
        with sync_playwright() as pw, httpx.Client(base_url=url, timeout=120) as client:
            retired(client, pending)
            browser = pw.chromium.launch(executable_path=args.browser)
            page = current_page(browser, url, errors)
            assert page.evaluate('FundsCanvasEditor.history.status().count===0')
            verify_step(page, accounts, expected, 'fresh-service-and-browser', args.articles)
            assert not errors, errors
            browser.close()
    emit(restarted=True, history=args.history, caseChecks=args.rebind)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', required=True, type=Path)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    cli.add_argument('--count', type=int, default=5)
    cli.add_argument('--authority', action='store_true')
    cli.add_argument('--rebind', action='store_true')
    cli.add_argument('--articles', action='store_true')
    cli.add_argument('--history', nargs='*', choices=['mixed', 'unknown'], default=['mixed'])
    args = cli.parse_args()
    if not 2 <= args.count <= 1000:
        cli.error('Use 2 to 1000 one-sided records')
    with tempfile.TemporaryDirectory(prefix='canvas-terminal-history-') as tmp:
        os.environ['FUND_DATA_DIR'] = str(Path(tmp, 'runner'))
        run(args, str(Path(tmp, 'service')))
