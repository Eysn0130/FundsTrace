"""Exercise real G6 input, retained history, snapshot restore and downloads."""
import argparse
import json
import math
import os
from pathlib import Path
import tempfile
import time
import zipfile

from PIL import Image
from playwright.sync_api import sync_playwright

from lab import HERE, Peak, serve


def report(**data):
    print(json.dumps(data,ensure_ascii=False),flush=True)


def idle(page):
    page.wait_for_function("""!state.graphLoading && !layoutJob && !FundsCanvasEditor.history.status().busy
      && !state.graphSelection?.status?.().dragging && state.graphView.viewportFrame==null""")
    page.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")


def open_page(browser,url,args,errors,initial=True):
    page=browser.new_page(viewport={'width':1600,'height':1000},accept_downloads=True)
    page.set_default_timeout(90000)
    page.on('pageerror',lambda error:errors.append(str(error)))
    start=time.monotonic()
    if not args.base:
        page.add_init_script(path=HERE/'camera.js')
    page.goto(url)
    page.wait_for_function(f"state.lastGraph?.nodes.length==={args.n} && !state.firstScreen && !layoutJob")
    if not initial:
        page.wait_for_timeout(450)
    idle(page)
    page.add_script_tag(path=HERE/'gesture.js')
    page.add_script_tag(path=HERE/'check.js')
    page.add_script_tag(path=HERE/'probe.js')
    if initial:
        page.evaluate('dense=>gestures.layout(dense)',args.n<1000)
        idle(page)
    page.evaluate('()=>{lab.reference=FundsGraphView.createIndex;}')
    if not args.base:
        for filename in ['adapter.js','geometry.js','drill.js']:
            page.add_script_tag(path=HERE/filename)
        page.evaluate("installCanvasDelta('/lab/delta.wasm')")
        page.evaluate("installClearance('/lab/delta.wasm')")
    report(startupMs=(time.monotonic()-start)*1000,initial=initial,
           viewport=page.evaluate('gestures.verifyViewport()'),clarity=page.evaluate('clarity()'))
    return page


def coords(page,account):
    point=page.evaluate('id=>gestures.point(id)',account)
    return point['x'],point['y']


def drag(page,start,dx,dy,steps=6):
    x,y=start
    page.mouse.move(x,y)
    page.mouse.down()
    page.mouse.move(x+dx,y+dy,steps=steps)
    page.mouse.up()


def interaction(page,account):
    assert page.evaluate('id=>gestures.pickNode(id)',account)
    page.evaluate('gestures.start()')
    page.mouse.click(*coords(page,account))
    idle(page)
    assert account in page.evaluate('[...state.graphSelection.ids]')
    position=lambda:page.evaluate('id=>gestures.position(id)',account)
    before=position()
    drag(page,coords(page,account),32,-23)
    idle(page)
    after=position()
    assert math.dist(before,after)>15,[before,after]
    report(selectDrag=page.evaluate('gestures.finish()'),move=[before,after])
    for action,expected in [('undo',before),('redo',after)]:
        assert page.evaluate('FundsCanvasEditor.history.'+action+'()'),action
        idle(page)
        assert math.dist(position(),expected)<.5,[action,position(),expected]
    assert page.evaluate('id=>gestures.pickNode(id)',account)
    start=page.evaluate('gestures.matrix()')
    page.evaluate('gestures.start()')
    page.keyboard.down('Space')
    drag(page,(900,530),-70,35)
    page.keyboard.up('Space')
    idle(page)
    pan=page.evaluate('gestures.matrix()')
    assert math.dist(start[6:8],pan[6:8])>40,(start,pan)
    page.mouse.wheel(0,-120)
    page.wait_for_function('z=>Math.abs(state.graph.getZoom()-z)>.001',arg=pan[0])
    page.wait_for_timeout(300)
    idle(page)
    report(panZoom=page.evaluate('gestures.finish()'),view=page.evaluate('gestures.matrix()'),
           viewport=page.evaluate('gestures.verifyViewport()'))


def membership(page,n):
    captured=page.evaluate('gestures.inspect()')
    for action,add in [('membership.set(['+str(n+1)+'],true)',True),
                       ('history.undo()',False),('history.redo()',True),
                       ('membership.set(['+str(n+1)+'],false)',False)]:
        result=page.evaluate('FundsCanvasEditor.'+action)
        assert result is True or (isinstance(result,dict) and result.get('ok')),result
        idle(page)
        now=page.evaluate('gestures.inspect()')
        assert now['tracked']==n+int(add)
        assert math.dist(captured['matrix'],now['matrix'])<.01,(captured,now)
        for key in ('labels','bends','nodes','edges'):
            assert captured[key]==now[key],(key,captured[key],now[key])
        page.evaluate('([n,a])=>auditCanvas(n,a)',[n,add])
    report(camera=True,membershipHistory=True,manual=True)


def export_files(page,n):
    for format_name in ['html','png','pdf','xlsx']:
        with page.expect_download(timeout=60000) as download:
            status=page.evaluate("""async fmt=>{
              await exportWorkspace.submit(fmt);
              return [exportWorkspace.status().phase,document.querySelector('#exportError').textContent];
            }""",format_name)
            assert status[0]=='done',status
        file=download.value.path()
        assert file and file.stat().st_size>1024
        if format_name=='html':
            payload=json.JSONDecoder().raw_decode(file.read_text().split('var DATA = ',1)[1])[0]
            assert len(payload['nodes'])==n and len(payload['edges'])==n
            ids={int(i) for e in payload['edges'] for i in e['data']['ids']}
            assert ids==set(range(1,n+1))
            amounts=[e['data']['amount_totals'] for e in payload['edges'] if e['source']=='A1']
            assert amounts==[[{'currency':'EUR','amount':'9999999999999999.99'}]]
            bend=next(e for e in payload['edges'] if e['source']=='A4')
            assert bend['controlPoints']==[{'x':-10,'y':115}] and bend['labelRatio']==.37,bend
        if format_name=='png':
            with Image.open(file) as image:
                assert image.width>1000 and image.height>700
                assert any(a!=b for a,b in image.getextrema())
            with Image.open(file) as image:
                image.verify()
        if format_name=='pdf':
            import pypdfium2
            with pypdfium2.PdfDocument(str(file)) as pdf:
                assert len(pdf)==1
        if format_name=='xlsx':
            with zipfile.ZipFile(file) as book:
                assert book.testzip() is None
                content=b''.join(book.read(path) for path in book.namelist() if path.endswith('.xml'))
                assert all(('synthetic-'+str(i)).encode() in content for i in range(1,n+1))
                assert b'9999999999999999.99' in content
        report(export=format_name,bytes=file.stat().st_size)


def restore(page,browser,url,args,errors):
    snapshot=page.evaluate("""async ()=>{
      const snap=await __collectSnapshot({scope:'all',embedPhotos:false});
      const result=await api('/api/canvases/clone',{method:'POST',...jsonOpts({
        case_id:state.caseId,from_canvas:state.canvasId||0,name:'Synthetic restore',snapshot:snap})});
      return {camera:snap.display.canvasLabCamera,expect:gestures.matrix(),clarity:clarity(),canvas:result.canvas_id,positions:snap.nodes.map(n=>[n.id,n.x,n.y]),copied:result.copied};
    }""")
    assert snapshot['copied']==args.n
    page.close()
    fresh=open_page(browser,url+'/?canvas_id='+str(snapshot['canvas']),args,errors,False)
    assert fresh.evaluate('state.canvasId')==snapshot['canvas']
    fresh.evaluate('gestures.verifyPlacement([])')
    fresh.evaluate('n=>auditCanvas(n,false)',args.n)
    positions=fresh.evaluate('Object.fromEntries(state.graph.getNodes().map(v=>{const m=v.getModel();return [m.id,[m.x,m.y]]}))')
    for account,x,y in snapshot['positions']:
        assert math.dist(positions[account],[x,y])<.01,account
    actual=fresh.evaluate('gestures.matrix()')
    clarity=fresh.evaluate('clarity()')
    retained=math.dist(actual,snapshot['expect'])<.01
    report(coldPositions=len(positions),coldFacts=True,coldCamera=retained,
           expected=snapshot['expect'],actual=actual,savedClarity=snapshot['clarity'],coldClarity=clarity)
    if not args.base:
        assert snapshot.get('camera') and retained,fresh.evaluate('canvasCamera')
        assert clarity['small']==0 and clarity==snapshot['clarity']
        assert fresh.evaluate("""async ()=>{
          const snap=await __collectSnapshot({scope:'all',embedPhotos:false});
          const context=caseContext(), valid=canvasCamera.valid;
          if (!valid(snap,context) || valid(snap,{...context,canvasGeneration:context.canvasGeneration-1}) ||
              valid(snap,{...context,generation:context.generation-1})) return false;
          return [s=>s.display.canvasLabCamera.width++,
            s=>s.display.canvasLabCamera.digest='wrong',s=>s.display.canvasLabCamera.resolution='old',
            s=>s.view.analysis_revision='old',s=>s.case_id++,s=>s.view.scope='visible',
            s=>s.display.canvasLabCamera.matrix[3]=1,s=>s.display.canvasLabCamera.matrix[0]=NaN,
            s=>s.display.canvasLabCamera.matrix[6]=1e10].every(change=>{
              const copy=structuredClone(snap);change(copy);return !valid(copy,context);
            });
        }""")

    return fresh


def endurance(page,cycles,account):
    session=page.context.new_cdp_session(page)
    session.send('Performance.enable')
    samples=[]
    def sample(i):
        idle(page)
        session.send('HeapProfiler.collectGarbage')
        metrics={v['name']:v['value'] for v in session.send('Performance.getMetrics')['metrics']}
        history=page.evaluate('FundsCanvasEditor.history.status()')
        assert history['count']<=40 and history['bytes']<=8*1024**2
        samples.append(dict(i=i,heap=metrics['JSHeapUsedSize'],dom=metrics['Nodes'],
                            listeners=metrics['JSEventListeners'],history=history['bytes'],
                            wasm=page.evaluate('window.canvasDelta?.wasmBytes||0')))
    sample(0)
    page.evaluate('gestures.start()')
    with Peak() as peak:
        for i in range(cycles):
            sign=1 if i%2==0 else -1
            page.keyboard.down('Space')
            drag(page,(870,536),sign*18,-sign*12,3)
            page.keyboard.up('Space')
            page.mouse.click(*coords(page,account))
            drag(page,coords(page,account),sign*12,sign*8,3)
            idle(page)
            if (i+1)%20==0 or i+1==cycles:
                sample(i+1)
        report(endurance=page.evaluate('gestures.finish()'),samples=samples,peakRss=peak.peak)
    assert page.evaluate('id=>gestures.pickNode(id)',account)


def run(args):
    server,thread,url,_=serve(args.n,args.wasm,True)
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=args.browser,args=['--enable-precise-memory-info'])
            errors=[]
            page=open_page(browser,url,args,errors)
            small=args.n<1000
            if small and not args.base:
                before=page.evaluate('clarity()')
                ink=page.evaluate('gestures.clearance()')
                original=page.evaluate('gestures.inspect().labels')
                result=page.evaluate('arrangeCanvasLabels()')
                idle(page)
                after=page.evaluate('clarity(true)')
                final=page.evaluate('gestures.clearance()')
                report(before=before,placement=result,after=after,beforeStrokes=ink['hits'],afterStrokes=final['hits'],overlaps=final['overlaps'])
                assert ink['texts']==final['texts']
                assert set(final['hits']).issubset(ink['hits'])
                assert result['moved'] and after['collisions']<before['collisions']
                assert all(after[k]>=before[k] for k in ('nodes','edges'))
                page.evaluate('keys=>gestures.verifyPlacement(keys)',result['moved'])
                applied=page.evaluate('gestures.inspect().labels')
                for action,want in [('undo',original),('redo',applied)]:
                    assert page.evaluate('FundsCanvasEditor.history.'+action+'()')
                    idle(page)
                    assert page.evaluate('gestures.inspect().labels')==want
                page.evaluate('keys=>gestures.verifyPlacement(keys)',result['moved'])
            account='A0' if small else 'A102'
            interaction(page,account)
            membership(page,args.n)
            if args.cycles:
                endurance(page,args.cycles,account)
            if small:
                export_files(page,args.n)
                page=restore(page,browser,url,args,errors)
            assert not errors,errors
            browser.close()
    finally:
        server.should_exit=True
        thread.join(15)


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('--wasm',type=Path,required=True)
    cli.add_argument('--n',type=int,default=72)
    cli.add_argument('--cycles',type=int,default=0)
    cli.add_argument('--base',action='store_true')
    cli.add_argument('--browser',default='/usr/bin/chromium')
    with tempfile.TemporaryDirectory(prefix='canvas-input-') as folder:
        os.environ['FUND_DATA_DIR']=folder
        run(cli.parse_args())
