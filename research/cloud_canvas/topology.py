"""Exercise endpoint churn, mixed currencies and corrupt frame recovery."""

import argparse
import os
from pathlib import Path
import tempfile

from playwright.sync_api import sync_playwright

from lab import HERE, serve


def check(page, n, selected):
    result = page.evaluate(
        """async ([n,wanted])=>{
      const require=(x,m)=>{if (!x) throw Error(m);};
      const actual=state.lastGraph, g=state.graph, idx=state.graphView.fullIndex;
      const full=await api('/api/graph?case_id=1&canvas_id=0');
      const sorted=x=>({...x,
        nodes:[...x.nodes].sort((a,b)=>a.account<b.account?-1:a.account>b.account?1:0),
        edges:[...x.edges].sort((a,b)=>edgeKey(a)<edgeKey(b)?-1:edgeKey(a)>edgeKey(b)?1:0),
        tracked_ids:[...x.tracked_ids].sort((a,b)=>a-b)});
      function compare(a,b,path) {
        if (a===b) return;
        if (!a || !b || typeof a!=='object' || typeof b!=='object' ||
            Array.isArray(a)!==Array.isArray(b) || Object.keys(a).length!==Object.keys(b).length)
          throw Error(path+' '+String(a).slice(0,60)+' / '+String(b).slice(0,60));
        for (const key of Object.keys(a)) compare(a[key],b[key],path+'.'+key);
      }
      compare(sorted(actual),sorted(full),'full');
      const ref=referenceIndex(actual);
      for (const key of ['nodeIds','mainNodeIds','edgeKeys']) compare([...idx[key]],[...ref[key]],key);
      for (const id of ref.nodeIds) {
        for (const k of ['incoming','outgoing','neighbors','incidentEdges'])
          compare([...idx[k].get(id)],[...ref[k].get(id)],k+id);
      }
      const ids=new Set([...Array.from({length:n},(_,i)=>i+1),...wanted]);
      require(idx.nodeIds.size===n+Number(ids.has(n+3)),'node count');
      require(idx.edgeKeys.size===n+Number(ids.has(n+2))+Number(ids.has(n+3)),'edge count');
      require(g.getNodes().length===idx.nodeIds.size && g.getEdges().length===idx.edgeKeys.size,'items');
      require(ids.size===actual.tracked_ids.length && actual.tracked_ids.every(id=>ids.has(id)),'membership');
      for (const item of g.getNodes()) {
        const m=item.getModel();
        compare(m.data,idx.nodeById.get(m.id),'node '+m.id);
        require(Number.isFinite(m.x)&&Number.isFinite(m.y),'position');
      }
      for (const item of g.getEdges()) {
        const m=item.getModel(), e=idx.edgeByKey.get(edgeKey(m));
        compare(m.data,e,'edge');
        require(m.fundsLabel===edgeLabel(e),'missing label');
        if (e.source==='A1' && e.target==='A0')
          compare(e.amount_totals,[{currency:'CNY',amount:'0.02'}],'reverse');
        if (e.source==='A1' && e.target==='A2')
          compare(e.amount_totals,[{currency:'EUR',amount:'9999999999999999.99'}],'precision');
        if (e.source!=='A0' && e.source!=='A1')
          compare(e.amount_totals,[{currency:'CNY',amount:'10.01'}],'ordinary');
        for (const id of e.ids) {
          require(ids.delete(id),'duplicate or foreign id');
          const endpoints=id===n+2?['A1','A0']:id===n+3?['A0','X=>%']:
            id===n+4?['A0','A1']:['A'+(id-1),'A'+(id%n)];
          compare([e.source,e.target],endpoints,'direction');
        }
      }
      require(!ids.size,'omitted flows');
      const main=idx.edgeByKey.get('A0=>A1');
      const expected=[{currency:'CNY',amount:'10.01'}];
      if (wanted.includes(n+4)) expected.push({currency:'USD',amount:'0.07'});
      compare(main.amount_totals,expected,'currency totals');
      if (wanted.includes(n+3)) {
        const unknown=idx.edgeByKey.get(edgeKey({source:'A0',target:'X=>%'}));
        require(unknown && unknown.total==null,'unknown made certain');
      }
      return {selection:wanted,nodes:idx.nodeIds.size,edges:idx.edgeKeys.size,stats:canvasDelta};
    }""",
        [n, sorted(selected)],
    )
    print(result, flush=True)


def run(args):
    from app import db, main
    from workbench import mount

    mount(main.app)
    server, thread, url, _ = serve(args.n, args.wasm, True)
    n = args.n
    try:
        for i, (source, target, value, currency) in enumerate(
            [('A1', 'A0', '0.02', 'CNY'), ('A0', 'X=>%', None, ''), ('A0', 'A1', '0.07', 'USD')], 2
        ):
            db.x(
                """insert into flows(id,case_id,trade_no,trade_time,payer_account,
                   payee_account,self_account,amount,currency,summary)
                   values (?,1,?,timestamp '2026-06-01',?,?,?,?,?,'topology')""",
                [n + i, 'SYN-' + str(i), source, target, source, value, currency],
            )
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            page = browser.new_page(viewport={'width': 1600, 'height': 1000})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.set_default_timeout(90000)
            page.add_init_script(path=HERE / 'probe.js')
            page.goto(url + '/lab/')
            page.wait_for_function(
                'n=>state.lastGraph?.nodes.length===n && !state.firstScreen && !layoutJob', arg=n
            )
            page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
            page.evaluate('()=>{window.referenceIndex=lab.reference;}')
            selected = set()
            check(page, n, selected)
            for offset in (4, 2, 3, 2, 3, 4):
                key = n + offset
                included = key not in selected
                result = page.evaluate(
                    '([id,add])=>FundsCanvasEditor.membership.set([id],add)', [key, included]
                )
                assert result['ok'], result
                selected.symmetric_difference_update({key})
                check(page, n, selected)
            if n >= 8000:
                faults = ['edge'] + (
                    ['node', 'base', 'case', 'canvas', 'analysis', 'resolution', 'size']
                    if args.extended
                    else []
                )
                for fault in faults:
                    recovery = page.evaluate(
                        """async fault=>{
                      const original=window.fetch;
                      const paths=[];
                      if (!graphFrames.has(state.lastGraph)) await loadGraph(false,caseContext());
                      const index=state.graphView.fullIndex;
                      try {
                        window.fetch=async (url,opts)=>{
                          const res=await original(url,opts);
                          if (!String(url).startsWith('/api/graph?')) return res;
                          paths.push(!!opts?.headers?.['X-FundsTrace-Graph']);
                          if (paths.length!==1) {
                            if (index!==state.graphView.fullIndex) throw Error('partial publication');
                            return res;
                          }
                          const body=await res.json();
                          if (!body._frame?.base) throw Error('no conditional response');
                          const edits={
                            edge:()=>body.edges[0]=body.edges.length+100,
                            node:()=>body.nodes[0]=-1,
                            base:()=>body._frame.base='unrelated',
                            case:()=>body._frame.case_id++,
                            canvas:()=>body._frame.canvas_id++,
                            analysis:()=>body.analysis_revision='retired',
                            resolution:()=>body.resolution_revision='retired',
                            size:()=>body._frame.edge_count++
                          };
                          edits[fault]();
                          return Response.json(body);
                        };
                        await loadGraph(false,caseContext());
                        return paths;
                      } finally {window.fetch=original;}
                    }""",
                        fault,
                    )
                    assert recovery == [True, False], (fault, recovery)
                    print('recovered', fault, recovery, flush=True)
                    check(page, n, selected)
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(15)


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--n', type=int, default=8002)
    cli.add_argument('--extended', action='store_true')
    cli.add_argument('--browser', default='/usr/bin/chromium')
    with tempfile.TemporaryDirectory(prefix='canvas-topology-') as folder:
        os.environ['FUND_DATA_DIR'] = folder
        run(cli.parse_args())
