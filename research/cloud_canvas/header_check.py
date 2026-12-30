"""Move the native controls outside the same rendering and test real input."""

from interaction_lab import idle
from lab import HERE
from ledger_perf_lab import emit, measures
from terminal_lab import check_original

# Compare complete serialized values, but log only field names.
DIFFERENCE = """(before,after)=>{
  const a=JSON.parse(before),b=JSON.parse(after),changes=[];
  for(const [i,kind] of ['view','scene'].entries()){
    for(const key of new Set([...Object.keys(a[i]),...Object.keys(b[i])])){
      if(JSON.stringify(a[i][key])!==JSON.stringify(b[i][key])) changes.push(kind+'.'+key);
    }
  }
  if (a[2]!==b[2]) changes.push('legend');
  if (!changes.length && before!==after) changes.push('serialization');
  return changes;
}"""

CHECK = """async inputOnly=>{
  const g=state.graph,canvas=g.get('canvas'),el=canvas.get('el'),view=state.graphView;
  const frame=()=>new Promise(resolve=>requestAnimationFrame(resolve));
  const toggle=document.getElementById('labHeaderToggle'),panel=document.getElementById('graphMinimapPanel');
  const legend=document.getElementById('legend'),slot=document.getElementById('labHeaderSlot');
  const wrap=document.getElementById('canvasWrap'),nodes=[...wrap.childNodes];
  const edge=document.getElementById('workspaceSidebarEdge'),siblings=[...edge.childNodes];
  const handle=document.getElementById('workspaceSidebarResize'),resize=document.getElementById('labHeaderResize');
  const signature=async()=>{
    const {overlays,blocked,...facts}=await auditVisibleFrame();
    return {facts:JSON.stringify([facts,await sceneDigest(),legend.textContent]),overlays,blocked};
  };
  const initial=await signature(),rect=el.getBoundingClientRect();
  const compare=__COMPARE_FIELDS__;
  const require=(ok,m)=>{if(!ok)throw Error(m);};
  const positions=initial.blocked.map(([kind,key])=>{
    const item=(kind==='edge'?view.edgeItems:view.nodeItems).get(key);
    const shape=kind==='body'?item.getKeyShape():labelShapes(item).find(s=>s.get('name')==='text-shape');
    const b=shape.getCanvasBBox(),x=(b.minX+b.maxX)/2,y=(b.minY+b.maxY)/2;
    require(canvas.getShape(x,y,{type:'mousemove',buttons:0})?.get('parent')?.get('item')===item,
      'blocked target has a different G6 owner');
    const cx=rect.x+x,cy=rect.y+y;
    require(document.elementFromPoint(cx,cy)!==el,'target was not blocked');
    return {edge:kind==='edge',key,x:cx,y:cy};
  });
  let pending=null,action=0;
  function arm(){
    pending=null;
    toggle.addEventListener('click',e=>{
      require(e.isTrusted,'trusted click required');
      action++;
      if(inputOnly){e.preventDefault();e.stopImmediatePropagation();}
      const start=e.timeStamp,begin=performance.now();
      pending=(async()=>{
        await frame();const first=performance.now();
        await frame();const end=performance.now();
        return {queue:begin-start,ms:end-start,gap:Math.max(first-begin,end-first)};
      })();
    },{once:true,capture:true});
  }
  function home() {
    const order=[...wrap.childNodes];
    return panel.parentNode===wrap && legend.parentNode===wrap && order.length===nodes.length &&
      handle.parentNode===edge && siblings.length===edge.childNodes.length &&
      siblings.every((n,i)=>n===edge.childNodes[i]) && !resize.childElementCount &&
      order.every((el,i)=>el===nodes[i]) && !slot.childElementCount &&
      toggle.getAttribute('aria-pressed')==='false';
  }
  async function verify(active) {
    require(pending,'missing input');
    const timing=await pending;
    const after=await signature();
    if (after.facts!==initial.facts){
      // The first failed observation stays failed even if a later frame matches.
      const fields=compare(initial.facts,after.facts);
      let geometry=true;
      try {captionAudit.stable();}catch {geometry=false;}
      await frame();await frame();
      const later=await signature();
      throw Error('rendering or geometry changed '+JSON.stringify({action,active,inputOnly,fields,geometry,
        later:compare(initial.facts,later.facts),since:compare(after.facts,later.facts)}));
    }
    require(captionAudit.stable(),'rendering or geometry changed');
    const focused=toggle===document.activeElement;
    const pressed=toggle.getAttribute('aria-pressed')==='true';
    require(focused && pressed===active,'header action '+JSON.stringify({focused,pressed,active,
      status:toggle.parentElement.querySelector('[role=status]').textContent}));
    let size=null,font=null;
    if (active) {
      require(panel.parentNode===slot && legend.parentNode===slot && slot.childElementCount===2,'lost controls');
      if (after.overlays.length || after.blocked.length) {
        const geometry=el=>{
          const b=el.getBoundingClientRect();
          return [b.x,b.y,b.width,b.height];
        };
        const targetInfo=positions.map(p=>[p.x,p.y,document.elementsFromPoint(p.x,p.y).slice(0,5)
          .map(e=>[e.tagName,e.id,e.getAttribute('class')])]);
        throw Error('control still covers a target '+JSON.stringify({
          before:[initial.overlays,initial.blocked],after:[after.overlays,after.blocked],
          rects:[legend,panel,el].map(geometry),targetInfo}));
      }
      require(positions.every(p=>document.elementFromPoint(p.x,p.y)===el),'no direct hit');
      const labels=[...legend.querySelectorAll('.lg')];
      require(labels.length && labels.every(n=>n.scrollWidth<=n.clientWidth+1 &&
        n.scrollHeight<=n.clientHeight+1 && n.checkVisibility()),'legend overflow');
      font=Math.min(...labels.map(n=>parseFloat(getComputedStyle(n).fontSize)));
      const buttons=[...panel.querySelectorAll('.minimap-capsule button')];
      require(buttons.length===5 && buttons.every(b=>{
        const r=b.getBoundingClientRect();
        return r.bottom<rect.top && b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
      }),'unavailable navigation');
      size=Math.min(...buttons.map(b=>{
        const r=b.getBoundingClientRect();return Math.min(r.width,r.height);
      }));
      const r=handle.getBoundingClientRect();
      require(handle.parentNode===resize && r.bottom<rect.top && handle.getAttribute('role')==='separator' &&
        handle===document.elementFromPoint(r.x+r.width/2,r.y+r.height/2),'unavailable separator');
      size=Math.min(size,r.width,r.height);
      require(size>=24 && font>=14,'header sizes');
    } else {
      require(home() && JSON.stringify(after)===JSON.stringify(initial),'failed to restore prior state');
    }
    return {...timing,size,font};
  }
  window.headerCheck={positions,arm,verify,home,signature,compare};
  return {targets:positions,overlays:initial.overlays.length};
}""".replace('__COMPARE_FIELDS__', DIFFERENCE)


def move(page, active, i):
    toggle = page.locator('#labHeaderToggle')
    page.evaluate('headerCheck.arm()')
    if i % 2:
        toggle.click()
    else:
        toggle.press('Enter')
    return page.evaluate('active=>headerCheck.verify(active)', active)


def direct(page, targets, edges, records, articles):
    visits = 0
    for pos in targets:
        assert pos['edge'], 'Expected blocked fan relationships in this synthetic layout'
        pair = next(pair for pair in edges if '=>'.join(pair) == pos['key'])
        (key,) = edges[pair][0]
        page.mouse.click(pos['x'], pos['y'])
        page.wait_for_function("key=>state.graphView.selectedEdge===key", arg=pos['key'])
        page.locator('#graphContainer').focus()
        page.keyboard.press('Enter')
        page.wait_for_function(
            """k=>{
           const p=ledgerLab.current;
           return p?.isBound() && p.rows.length===1 && p.members.length===1 && p.members[0]===k &&
             p.rows[0].observation_ids.map(String).join()===k;
        }""",
            arg=key,
        )
        if articles:
            page.click('#labLedger [data-kind=observations]')
            page.locator(f'#labLedger tr[data-flow="{key}"] button').wait_for()
            check_original(page, key, records[key], filename='synthetic-load.csv')
        page.click('#btnCloseDrawer')
        idle(page)
        assert page.evaluate('!ledgerLab.current && captionAudit.stable()')
        visits += 1
    return visits


def restore_checks(page):
    toggle = page.locator('#labHeaderToggle')
    active = "document.getElementById('labHeaderToggle').getAttribute('aria-pressed')==='true'"

    def enable():
        if not page.evaluate(active):
            toggle.press('Space')
        page.wait_for_function(active)

    enable()
    handle = page.locator('#workspaceSidebarResize')

    def width():
        return int(handle.get_attribute('aria-valuenow'))

    initial = width()
    handle.press('ArrowRight')
    assert width() == initial + 20
    assert page.evaluate("document.activeElement.id==='workspaceSidebarResize'")
    handle.press('ArrowLeft')
    assert width() == initial
    idle(page)
    enable()

    b = handle.bounding_box()
    x = b['x'] + b['width'] / 2
    y = b['y'] + b['height'] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 32, y, steps=4)
    assert width() == initial + 32 and page.evaluate(active)
    page.keyboard.press('Escape')
    page.mouse.up()
    assert width() == initial
    idle(page)
    enable()
    zoom = page.evaluate('state.graph.getZoom()')
    page.click('#btnMinimapZoomIn')
    page.wait_for_function('z=>state.graph.getZoom()>z', arg=zoom)
    idle(page)
    enable()
    page.locator('#minimapZoomValue').press('Enter')
    page.wait_for_function('Math.abs(state.graph.getZoom()-1)<1e-8')
    idle(page)
    enable()
    page.locator('#btnMinimapToggle').press('Enter')
    page.wait_for_function("""headerCheck.home() &&
      document.getElementById('btnMinimapToggle').getAttribute('aria-expanded')==='true'""")
    assert page.evaluate("document.getElementById('graphMinimapPanel').contains(document.activeElement)")
    page.locator('#btnMinimapToggle').press('Enter')
    page.wait_for_function("document.getElementById('graphMinimapPopover').hidden")
    idle(page)
    enable()
    start = page.viewport_size
    page.set_viewport_size(dict(width=780, height=740))
    page.wait_for_function("headerCheck.home() && document.getElementById('labCaptionBar').hidden")
    page.set_viewport_size(start)
    toggle.wait_for()
    idle(page)
    enable()
    page.evaluate("document.getElementById('browserCaption').hidden=true")
    page.wait_for_function("headerCheck.home()")
    page.evaluate("document.getElementById('browserCaption').hidden=false")
    toggle.wait_for()
    idle(page)
    enable()


def cycle(page, shots):
    """Observe no-op and real inputs together. Reject any changed signature."""
    assert not shots
    toggle = page.locator('#labHeaderToggle')
    page.add_script_tag(path=HERE / 'header_cycle.js')
    rows = []
    try:
        for step in range(9):
            active = step % 4 in (2, 3)
            if step:
                page.evaluate('s=>headerCycle.arm(s)', step % 2 == 1)
                if step <= 4:
                    toggle.press('Enter')
                else:
                    toggle.click()
            observed = page.evaluate('active=>headerCycle.observe(active)', active)
            emit(header=step, **observed)
            rows.append(observed)
        refs = page.evaluate('headerCycle.finish()')
        emit(reference=refs)
    finally:
        page.evaluate('headerCycle.dispose()')
    assert len(refs['raw']) == len(refs['viewport']) == len(rows) == 9
    for i, r in enumerate(rows):
        assert r['used'] == i
        assert bool(r['delta']) == ('scene.bitmap' in r['changed'])
        if i % 2 == 1:
            assert r['blocked'] == rows[i - 1]['blocked']
    assert not any(r['changed'] or r['prior'] for r in rows), 'Preserved header differences'
    return 0, 0


def run(page, args, records, edges, key):
    page.mouse.move(100, 18)
    page.evaluate("pagingProbe.focus('fan')")
    page.evaluate('captionAudit.inspect(true)')
    toggle = page.locator('#labHeaderToggle')
    toggle.wait_for()
    data = page.evaluate(CHECK, args.header_input_only)
    targets = data['targets']
    assert data['overlays'] and (targets or args.size == 51), data['overlays']
    if args.header_cycle:
        return cycle(page, args.shots)
    if args.header_input_only:
        for i in range(args.rounds):
            move(page, False, i)
        emit(inputOnly=args.rounds, unchanged=True)
        return 0, 0
    samples = []
    for i in range(args.rounds):
        sample = move(page, True, i)
        samples.append(sample)
        if i == 0 and args.shots:
            page.screenshot(path=args.shots / 'fan-header.png')
        move(page, False, i)
    emit(
        overlays=data['overlays'],
        blocked=len(targets),
        after=0,
        font=sample['font'],
        control=sample['size'],
        **{field: measures([s[field] for s in samples]) for field in ('queue', 'ms', 'gap')},
    )
    move(page, True, 0)
    visits = direct(page, targets, edges, records, args.articles)
    emit(direct=visits, originals=args.articles)
    restore_checks(page)
    for include in (False, True):
        receipt = page.evaluate("([k,b])=>FundsCanvasEditor.membership.set([k],b)", [key, include])
        assert receipt['ok'] and receipt['status'] == 'confirmed'
        idle(page)
        assert page.evaluate('headerCheck.home()')
    emit(navigation=True, resize=True, separatorKeys=True, dragCancel=True, hiddenCaption=True, edit=True)
    return visits, visits
