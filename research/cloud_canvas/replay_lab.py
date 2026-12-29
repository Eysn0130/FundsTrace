"""Replay production row permutations in both arms without caching facts or edits."""

import argparse
import base64
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import tempfile
import zlib

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright

from lab import HERE, open_payment, prepare_grid, seed_fan, serve, stop_service, toggle_payment
from workbench import mount


class Permutations:
    """Test-only order control. The server recomputes every row in each arm."""

    def __init__(self, original, reverse):
        self.original = original
        self.reverse = reverse
        self.selected = None
        self.order = {}
        self.digests = {}

    def arm(self, phase, candidate):
        assert self.selected is None
        assert (phase in self.digests) == candidate, ('unexpected replay phase', phase)
        self.selected = phase, candidate

    def __call__(self, *args, **kwargs):
        value = self.original(*args, **kwargs)
        if not self.selected:
            return value
        phase, candidate = self.selected
        self.selected = None
        assert not kwargs.get('delta')
        for name, key in [('nodes', lambda x: x['account']), ('edges', lambda x: (x['source'], x['target']))]:
            items = value[name]
            identity = phase, name
            if not candidate:
                if phase == 'opening' or self.reverse:
                    items.sort(key=key, reverse=phase.split()[0] == 'add')
                self.order[identity] = {key(item): i for i, item in enumerate(items)}
            order = self.order[identity]
            assert len(order) == len(items)
            if candidate:
                items.sort(key=lambda item: order[key(item)])
            assert all(order[key(item)] == i for i, item in enumerate(items))
        facts = dict(value, tracked_ids=sorted(value['tracked_ids']))
        digest = sha256(json.dumps(facts, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        if not candidate:
            self.digests[phase] = digest
        assert digest == self.digests[phase], ('nonidentical projection', phase)
        return value


def snapshot(page, surface=False, hits=None):
    visual = page.evaluate((HERE / 'pixels.js').read_text(), hits)
    if hits:
        report = visual['crossings']
        # Compare complete ordered data, compressing only for storage.
        report['records'] = zlib.compress(report.pop('text').encode(), level=1)
        print('crossings', report['pairs'], 'distinct', report['checked'], flush=True)
    image = Image.open(io.BytesIO(base64.b64decode(visual.pop('png').split(',', 1)[1]))).convert('RGBA')
    model = page.evaluate('sceneDigest()')
    order = page.evaluate("""()=>({
      nodes:state.graph.getNodes().map(item=>item.getModel().id),
      incident:state.graph.getNodes().map(item=>item.getEdges().map(e=>edgeKey(e.getModel()))),
      paint:state.graph.get('edgeGroup').get('children').map(c=>edgeKey(c.get('item').getModel())),
      edges:state.graph.getEdges().map(item=>edgeKey(item.getModel()))
    })""")
    drawing = None
    if surface:
        raw = page.evaluate((HERE / 'surface.js').read_text())
        drawing = zlib.compress(raw.encode(), level=1)
    return visual, image, model, order, page.evaluate("sceneDigest(true)"), drawing


def run_arm(browser, args, url, controller, candidate):
    page = browser.new_page(viewport={'width': 1600, 'height': 1000}, device_scale_factor=args.dpr)
    page.set_default_timeout(120000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    for file in ['probe.js', 'check.js', 'gesture.js']:
        page.add_init_script(path=HERE / file)
    if args.hits:
        print('candidate' if candidate else 'reference', args.n, 'opening', flush=True)
    controller.arm('opening', candidate)
    page.goto(url + ('/lab/' if candidate else '/'))
    page.wait_for_function(
        'n=>state.lastGraph?.nodes.length===n && !state.firstScreen && !layoutJob', arg=args.n
    )
    if candidate:
        page.wait_for_function("document.documentElement.dataset.canvasLab==='ready'")
    else:
        page.evaluate('()=>{lab.reference=FundsGraphView.createIndex;}')
    assert controller.selected is None
    if args.checkbox:
        prepare_grid(page)
        page.evaluate('lab.camera()')
        page.wait_for_timeout(300)
        page.evaluate('lab.install()')
    else:
        page.evaluate('()=>{gestures.layout(false);lab.camera();}')
        page.wait_for_timeout(350)
    page.evaluate('([n,f])=>auditCanvas(n,false,f)', [args.n, args.fan])
    samples = {'opening': snapshot(page, args.surface, args.hits)}
    for edit in range(2 * args.rounds):
        added = edit % 2 == 0
        phase = 'add' if added else 'remove'
        if args.rounds > 1:
            phase += f' {edit // 2 + 1}'
        if args.checkbox:
            box = open_payment(page, args.n + 1, added)
        controller.arm(phase, candidate)
        if args.move:
            # Inject only a scheduled position change at the point of
            # publication, independent of payment data and row identity.
            target = page.evaluate(
                """([id,sign])=>{
              const render=window.renderGraph,old=state.graph.findById(id).getModel();
              const point={x:old.x+sign*51,y:old.y-sign*37};
              window.renderGraph=function(...args){
                window.renderGraph=render;
                state.positions[id]={...point};
                return render.apply(this,args);
              };
              return {id,...point};
            }""",
                ['A199' if args.n >= 201 else 'A3', 1 if added else -1],
            )
        if args.checkbox:
            page.evaluate('lab.begin()')
            toggle_payment(page, box)
        else:
            receipt = page.evaluate('([id,a])=>FundsCanvasEditor.membership.set([id],a)', [args.n + 1, added])
            assert receipt['ok']
        page.wait_for_function('([id,a])=>lab.settled(id,a)', arg=[args.n + 1, added])
        if args.checkbox:
            sample = page.evaluate('lab.end()')
            # Match the timed harness's unit-zoom tolerance. The scene digest
            # still compares the full camera matrix across the two contexts.
            gate = {k: sample[k] for k in ['enabled', 'zoom', 'protocol', 'net']}
            print('frame', phase, gate, flush=True)
            assert sample['enabled'] and abs(sample['zoom'] - 1) <= 1e-15 and len(sample['net']) == 1, gate
            assert sample['protocol'] == ('json' if args.n < 8000 else 'references')
        else:
            page.evaluate('()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))')
        assert controller.selected is None
        if args.move:
            assert page.evaluate(
                """({id,x,y,degree})=>{
              const item=state.graph.findById(id),m=item.getModel();
              return m.x===x && m.y===y && item.getEdges().length===degree;
            }""",
                dict(target, degree=2 + int(2 <= int(target['id'][1:]) <= args.fan + 1)),
            ), target
        if args.fan and candidate:
            changed = page.evaluate('canvasDelta')
            print(
                phase,
                'fan',
                args.fan + 1,
                'dirty edges',
                changed['dirtyEdges'],
                'rebuilt',
                changed['rebuilt'],
                flush=True,
            )
            assert (
                changed['dirtyNodes'] == 2
                and changed['dirtyEdges'] == args.fan + 3
                and not changed['rebuilt']
            ), changed
        if args.reuse and candidate:
            print(phase, 'refresh', page.evaluate('canvasDelta.reuse'), flush=True)
        samples[phase] = snapshot(page, args.surface, args.hits)
        page.evaluate('([n,a,f])=>auditCanvas(n,a,f)', [args.n, added, args.fan])
    if args.roam:
        for i in [4, args.n // 2, args.n - 1, 0]:
            account = 'A' + str(i)
            page.evaluate(
                '''id=>{
              const g=state.graph;
              g.focusItem(g.findById(id),false);
              applyGraphViewport(true);
              g.paint();
            }''',
                account,
            )
            page.evaluate(
                '()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok(true))))'
            )
            assert page.evaluate('id=>gestures.pickNode(id)', account), account
            samples['focus ' + account] = snapshot(page, hits=args.hits)
    if candidate:
        stats = page.evaluate('canvasDelta')
        assert stats['patches'] == 2 * args.rounds and not stats['fallbacks'], stats
        if args.reuse and args.n < 8000:
            assert stats.get('reuse', {}).get('partial'), stats
    assert not errors, errors
    page.close()
    return samples


def crossing_summary(data):
    if isinstance(data, list):
        return data
    return dict(
        pairs=data['pairs'],
        checked=data['checked'],
        sha256=sha256(zlib.decompress(data['records'])).hexdigest(),
    )


def compare(phase, base, candidate):
    a, p, m, order, before, raw_before = base
    b, q, n, current, after, raw_after = candidate
    drawn = []
    if raw_before != raw_after:
        left = json.loads(zlib.decompress(raw_before))
        right = json.loads(zlib.decompress(raw_after))
        for kind, prev, updated in zip(['node', 'edge'], left, right, strict=True):
            for x, y in zip(prev, updated, strict=True):
                if x == y:
                    continue
                changed = [k for k in sorted(x.keys() | y.keys()) if k not in x or k not in y or x[k] != y[k]]
                if len(drawn) < 3:
                    key = changed[0]
                    print(phase, kind, x['id'], changed, str([x.get(key), y.get(key)])[:650], flush=True)
                drawn.append(x['id'])
    if before != after:
        names = [
            'key',
            'x',
            'y',
            'size',
            'type',
            'label',
            'fundsLabel',
            'controls',
            'lane',
            'curve',
            'style',
            'labelStyle',
        ]
        for kind, left, right in zip(['node', 'edge'], json.loads(before), json.loads(after), strict=True):
            diffs = [
                (x[0], {name: [u, v] for name, u, v in zip(names, x, y, strict=True) if u != v})
                for x, y in zip(left, right, strict=True)
                if x != y
            ]
            if diffs:
                print(phase, kind, 'model differences', len(diffs), str(diffs[:3])[:1400], flush=True)
    diff = ImageChops.difference(p, q)
    changed = sum(count for count, pixel in diff.getcolors(1 << 24) if any(pixel))
    mismatched = [k for k in a if a[k] != b[k]]
    models = [k for k in m if m[k] != n[k]]
    permutations = {k: sum(i != j for i, j in zip(order[k], current[k], strict=True)) for k in order}
    print(
        json.dumps(
            dict(
                phase=phase,
                pixels=changed,
                bounds=diff.getbbox(alpha_only=False),
                fields=mismatched,
                modelFields=models,
                reordered=permutations,
                differentDrawables=len(drawn) if raw_before else None,
                crossings=crossing_summary(a['crossings']),
                candidateCrossings=crossing_summary(b['crossings']),
            )
        ),
        flush=True,
    )
    return not drawn and not changed and not mismatched and not models and not any(permutations.values())


def run(args):
    from app import main

    mount(main.app, reuse=args.reuse)
    server, thread, url, _ = serve(args.n, args.wasm)
    seed_fan(args.n, args.fan)
    original = main._graph
    controller = Permutations(original, args.reverse)
    main._graph = controller
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.browser)
            base = run_arm(browser, args, url, controller, False)
            candidate = run_arm(browser, args, url, controller, True)
            browser.close()
        assert list(base) == list(candidate) and len(controller.digests) == 2 * args.rounds + 1
        print(
            'replayed',
            len(controller.digests),
            'verified projections, distinct node and edge orders',
            *(
                len({tuple(order) for (_, key), order in controller.order.items() if key == name})
                for name in ('nodes', 'edges')
            ),
            flush=True,
        )
        results = [compare(phase, base[phase], candidate[phase]) for phase in base]
        assert all(results), 'preserve the differential above'
    finally:
        stop_service(server, thread)
        main._graph = original


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--n', type=int, default=7999)
    cli.add_argument('--dpr', type=int, default=1, choices=[1, 2])
    cli.add_argument('--fan', type=int, default=0, help='add this many extra outgoing relationships at A0')
    cli.add_argument(
        '--hits',
        choices=['distinct', 'audit'],
        help='reuse only exact same-frame crossing queries or check each repeat as well',
    )
    cli.add_argument(
        '--checkbox',
        action='store_true',
        help='use the timed matrix grid, trusted checkbox and usable-frame gate',
    )
    cli.add_argument(
        '--rounds', type=int, default=1, help='complete add and remove cycles in each browser context'
    )
    cli.add_argument('--reverse', action='store_true')
    cli.add_argument('--move', action='store_true', help='change an unrelated endpoint at publication')
    cli.add_argument(
        '--surface', action='store_true', help='compare every drawing including offscreen labels'
    )
    cli.add_argument(
        '--roam', action='store_true', help='also navigate to four regions after the inverse edit'
    )
    cli.add_argument('--reuse', action='store_true', help='research incremental label and node refresh')
    cli.add_argument('--wasm', type=Path, required=True)
    cli.add_argument('--browser', default='/usr/bin/chromium')
    args = cli.parse_args()
    if args.rounds < 1:
        cli.error('Provide at least one complete round.')
    if args.checkbox and args.fan:
        cli.error(
            'The matrix checkbox fixture requires the unchecked payment on the first table page. Use direct membership for the high-degree fixture.'
        )
    if not 0 <= args.fan <= args.n - 2:
        cli.error('Additional counterparties must be existing accounts other than A0 and A1.')
    if not 104 <= args.n <= 8001:
        cli.error('This full-projection control requires 104 to 8001 accounts.')
    with tempfile.TemporaryDirectory(prefix='canvas-replay-') as tmp:
        os.environ['FUND_DATA_DIR'] = tmp
        run(args)
