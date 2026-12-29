"""Measure abort and replacement of in-flight source pages on the real service."""

import argparse
import asyncio
import json
import math
import os
from pathlib import Path
from statistics import median
import tempfile
import threading
import time

from playwright.sync_api import sync_playwright

from detail_lab import fixture, open_edge
from lab import Peak, serve, stop_service
from workbench import mount


class PendingBody:
    def __init__(self, path, control=False):
        self.path = path
        self.requested = threading.Event()
        self.closed = threading.Event()
        self.finished = threading.Event()
        self.control = control
        self.parts = 0
        self.holds = 0
        self.started = self.ended = self.disconnected = None


class HoldOneBody:
    """Interpose only in this fixture. Let the DB read and headers finish."""

    def __init__(self, app, queue):
        self.app = app
        self.queue = queue

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not self.queue or self.queue[0].path != scope['path']:
            return await self.app(scope, receive, send)
        pending = self.queue.pop(0)

        async def until_disconnect():
            while True:
                if (await receive())['type'] == 'http.disconnect':
                    return

        async def deliver(message):
            if message['type'] == 'http.response.start':
                assert message['status'] == 200
            elif message['type'] == 'http.response.body':
                # BaseHTTPMiddleware relays payload chunks and then a final
                # empty body. A second receive after disconnection can return
                # immediately. Never let it replace the original observation.
                pending.parts += 1
                if pending.parts == 1:
                    assert message.get('body'), 'expected a nonempty first payload'
                    pending.holds += 1
                    pending.started = time.monotonic()
                    pending.requested.set()
                    try:
                        await asyncio.wait_for(until_disconnect(), timeout=0.15 if pending.control else 12)
                        pending.disconnected = time.monotonic()
                    except asyncio.TimeoutError:
                        pass
                    finally:
                        pending.ended = time.monotonic()
                        pending.closed.set()
            await send(message)

        try:
            await self.app(scope, receive, deliver)
        finally:
            pending.finished.set()


ARM = """mode=>{
  const source=ledgerLab.current,fetch=window.fetch;
  window.readRetirement?.capture(source,mode);
  const sample=window.interrupted={source,mode,start:performance.now(),first:true};
  window.fetch=function(url,options) {
    if (sample.first && String(url).includes('/api/flows')) {
      sample.first=false;
      if (!options.signal) throw Error('missing fetch cancellation');
      options.signal.addEventListener('abort',()=>{sample.aborted=performance.now();},{once:true});
    }
    return fetch.apply(this,arguments);
  };
  sample.fetch=fetch;
  sample.pending=source.read(1,mode).then(accepted=>{
    sample.settled=performance.now();
    return accepted;
  });
}"""


REPLACE = """async next=>{
  const s=window.interrupted;
  window.fetch=s.fetch;
  const t=performance.now();
  const replacement=s.source.read(next,s.mode);
  const [prior,accepted]=await Promise.all([s.pending,replacement]);
  await new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)));
  const finish=performance.now();
  const live=ledgerLab.current;
  if (s.first || prior || !accepted || !s.aborted || s.source!==live || live.page!==next ||
      s.settled<t || s.aborted<t || s.settled<s.aborted) throw Error('cancellation protocol failed');
  const active=live.root.querySelector('[aria-pressed=true]').dataset.kind;
  if (active!==s.mode || live.root.querySelector('[aria-busy]').getAttribute('aria-busy')!=='false')
    throw Error('replacement not active');
  const table=document.querySelector('#edgeTbody tr[data-flow-id]') ||
    live.root.querySelector('tbody tr[data-flow],tbody tr[data-relation]');
  if (!table?.getBoundingClientRect().width) throw Error('replacement table hidden');
  const rendered=Array.from(table.parentElement.children,tr=>tr.dataset.flowId || tr.dataset.flow || tr.dataset.relation);
  const ids=live.rows.map(row=>s.mode==='relations'?edgeKey(row):String(row.id));
  if (JSON.stringify(rendered)!==JSON.stringify(ids)) throw Error('table differs from accepted page');
  delete window.interrupted;
  return {ids,readUntilCancel:t-s.start,signal:s.aborted-t,
    settled:s.settled-t,replacement:finish-t};
}"""


def summary(values):
    return dict(
        median=median(values), p95=sorted(values)[math.ceil(len(values) * 0.95) - 1], worst=max(values)
    )


def trials(page, queue, fan, mode, rounds):
    path = '/api/flows/by-ids' if mode == 'events' else '/api/flows'
    samples = []
    expected = {}
    # Hold the reference request without replacing it. It must still
    # deliver the whole page after the timeout without a disconnect.
    control = PendingBody(path, control=True)
    queue.append(control)
    parts = []
    for next_page in (2, 11):
        keys = page.evaluate(
            """async ([p,mode])=>{
          const pager=ledgerLab.current;
          if (!await pager.read(p,mode)) throw Error('missing control');
          return pager.rows.map(row=>mode==='relations'?edgeKey(row):String(row.id));
        }""",
            [next_page, mode],
        )
        assert len(keys) == (50 if next_page == 2 else 1)
        assert len(set(keys)) == len(keys)
        left = 13000 if fan else 12000
        if mode == 'relations':
            assert fan and set(keys) <= {f'Root3=>Peer{i}' for i in range(1, 502)}
        else:
            assert all(left < int(k) <= left + 501 for k in keys)
        expected[next_page] = keys
    assert set(expected[2]).isdisjoint(expected[11])
    assert control.finished.wait(15) and control.holds == 1 and control.disconnected is None
    control_ms = 1000 * (control.ended - control.started)
    assert control_ms >= 145, control_ms
    for i in range(rounds):
        next_page = 2 if i % 2 == 0 else 11
        pending = PendingBody(path)
        queue.append(pending)
        page.evaluate(ARM, mode)
        assert pending.requested.wait(30), 'body did not start'
        assert not pending.closed.is_set(), 'old read ended before the replacement'
        issued = time.monotonic()
        row = page.evaluate(REPLACE, next_page)
        assert pending.finished.wait(15) and pending.holds == 1, 'incomplete ASGI exchange'
        assert pending.disconnected is not None, 'disconnect did not reach ASGI'
        assert pending.started <= issued <= pending.disconnected <= pending.ended
        assert row.pop('ids') == expected[next_page]
        row['holdToDisconnect'] = 1000 * (pending.disconnected - pending.started)
        row['dispatchToDisconnect'] = 1000 * (pending.disconnected - issued)
        parts.append(pending.parts)
        samples.append(row)
    print(
        json.dumps(
            dict(
                fan=fan,
                mode=mode,
                rounds=rounds,
                controlMs=control_ms,
                controlParts=control.parts,
                observedParts={k: parts.count(k) for k in sorted(set(parts))},
                ms={k: summary([s[k] for s in samples]) for k in samples[0]},
            )
        ),
        flush=True,
    )


def watch_replaced(page):
    session = page.context.new_cdp_session(page)
    session.send('Performance.enable')
    page.evaluate("""()=>{
      const samples=[];
      window.readRetirement={
        capture(owner,mode) {
          const row=document.querySelector('#edgeTbody tr[data-flow-id]') || owner.root.querySelector('tbody tr');
          if(!row || !owner.rows.length) throw Error('missing prior page');
          samples.push({mode,owner:new WeakRef(owner),root:new WeakRef(owner.root),
            list:new WeakRef(owner.rows),row:new WeakRef(row),action:new WeakRef(row.querySelector('button')),
            // Relationship data belongs to the live graph and is expected
            // to survive. Observation and event responses belong to pages.
            dto:mode==='relations'?null:new WeakRef(owner.rows[0])});
        },
        check() {
          const retained={};
          for(const field of ['owner','root','list','row','action','dto']){
            retained[field]=samples.flatMap((s,i)=>s[field]?.deref()?[i]:[]);
          }
          return {pages:samples.length,retained};
        }
      };
    }""")

    def collect():
        # Never force collection during cancellation latency measurement.
        page.evaluate("()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok(true))))")
        for _ in range(2):
            session.send('HeapProfiler.collectGarbage')
        report = page.evaluate('readRetirement.check()')
        report.update(
            {
                v['name']: v['value']
                for v in session.send('Performance.getMetrics')['metrics']
                if v['name'] in ('JSHeapUsedSize', 'Nodes', 'JSEventListeners')
            }
        )
        print(json.dumps(report), flush=True)
        return report

    return collect


def run(args):
    from app import main

    queue = []
    mount(main.app)
    main.app.add_middleware(HoldOneBody, queue=queue)
    server, thread, url, _ = serve(0, args.wasm)
    try:
        fixture(url)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            page = browser.new_page(viewport={'width': 1600, 'height': 1000})
            page.set_default_timeout(90000)
            errors = []
            page.on('pageerror', lambda exc: errors.append(str(exc)))
            page.goto(url + '/lab/')
            page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
            collect = watch_replaced(page) if args.retirement else None
            if collect:
                collect()
            with Peak() as peak:
                for fan in (False, True):
                    if fan:
                        page.evaluate("showNodeDrawer('Root3')")
                    else:
                        open_edge(page, 'Root2')
                    page.wait_for_function('ledgerLab.current?.members.length===501')
                    for mode in ('events', 'observations'):
                        trials(page, queue, fan, mode, args.rounds)
                    if fan and args.relations:
                        trials(page, queue, fan, 'relations', args.rounds)
                    page.evaluate('closeDrawer()')
                    assert page.evaluate('!ledgerLab.current')
            print(json.dumps(peak.results()), flush=True)
            stats = page.evaluate('ledgerLab.stats')
            count = (4 + int(args.relations)) * args.rounds
            assert stats['aborted'] == stats['stale'] == count and stats['denied'] == 0, stats
            if collect:
                final = collect()
                assert final['pages'] == count and not any(final['retained'].values()), final
            assert not queue and not errors, (queue, errors)
            print(stats, flush=True)
            browser.close()
    finally:
        stop_service(server, thread)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--rounds', type=int, default=10)
    cli.add_argument('--relations', action='store_true', help='include node to relationship paging')
    cli.add_argument(
        '--retirement', action='store_true', help='test replaced page ownership after closing drawers'
    )
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    args = cli.parse_args()
    if args.rounds < 2:
        cli.error('At least two rounds exercise a middle page and the partial final page.')
    with tempfile.TemporaryDirectory(prefix='canvas-cancel-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        run(args)
