'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { createHash, webcrypto, randomBytes } = require('node:crypto');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const { createFileTransfer } = require('../file-transfer.cjs');

const MiB = 1024 * 1024, slice = 8 * MiB;
const digest = bytes => createHash('sha256').update(bytes).digest();
const read = name => readFileSync(join(__dirname, '../../static', name), 'utf8');
const markup = read('index.html').split('id="transferPage"')[1].split('</section>')[0];
const script = read('file-transfer.js');

// Exercise the actual controller through its file picker and worker boundary.
// A structured clone detaches the sender's buffers just like the browser.
async function renderer({ online = false, archives, result, confirm = async () => true } = {}) {
  const nodes = new Map(), workers = [], calls = [], timers = new Map(), raf = new Map();
  let shown, seq = 0, clock = 1;
  function node(id) {
    const n = { style:{setProperty(k,v){this[k]=v;}}, dataset: {}, children: [], parentElement: {}, attrs: {}, textContent: '',
      append(...args) { this.children.push(...args); }, replaceChildren() { this.children = []; },
      setAttribute(k, v) { this.attrs[k] = v; }, getAttribute(k) { return this.attrs[k]; },
      removeAttribute(k) { delete this.attrs[k]; }, toggleAttribute() {}, addEventListener() {},
      getAnimations() { return []; }, focus() {}, cloneNode() { return node(id); },
      replaceWith(replacement) { nodes.set(id, replacement); },
      querySelector: selector => get(selector.replace(/^#send/, '')),
      getContext: () => ({ createImageData: (w,h) => ({ data: new Uint8ClampedArray(w*h*4) }), putImageData() {} }),
    };
    return n;
  }
  function get(id) {
    if (!nodes.has(id)) nodes.set(id, node(id));
    return nodes.get(id);
  }
  for (const name of ['PrevPart','NextPart','End','Batch','History','Notice','Picker','Code']) {
    assert.ok(markup.includes('id="send' + name + '"'));
  }
  function refresh(ms) {
    clock += ms;
    const pending = Array.from(raf.values());
    raf.clear();
    for (const fn of pending) fn(clock);
  }
  class Worker {
    constructor(url) {
      assert.equal(url, '/static/transfer-worker.js');
      workers.push(this);
    }
    terminate() { this.closed = true; }
    postMessage(message, transfers) {
      if (message.op === 'start') this.start = structuredClone(message, { transfer: transfers });
      else {
        assert.equal(message.op, 'frame');
        if (this.stream) {
          const order = this.stream.length;
          assert.equal(message.order,order);
          this.stream.push(message);
          this.onmessage({data:{op:'grid',order,side:73,cells:new Uint8Array(73*73)}});
        }
      }
    }
    paint() {
      this.onmessage({ data: { op: 'plan', screens: 1 } });
      const side=this.start.tricolor || this.start.stable ? 73 : 161;
      this.onmessage({ data: { op: 'grid', side, cells: new Uint8Array(side*side), order: 0 } });
      refresh(0);
    }
  }
  const bridge = {
    async profile() { return { ok: true, id: '12'.repeat(12), cpu: 'Test' }; },
    async ready() { calls.push('ready'); return { ok: true, archives }; },
    async send() { calls.push('send'); return result; },
    async close() { calls.push('close'); return { ok: true }; },
  };
  const window = { addEventListener() {}, fundsTransfer: bridge, FundsFeedbackDialogs: { confirm },
    FundsAppNavigation: { registerPage(_name, callbacks) { shown = callbacks.shown; } } };
  const schedule = (set, fn) => { set.set(++seq, fn); return seq; };
  vm.runInNewContext(script, {
    window, document: { addEventListener() {}, getElementById: get, createElement: () => node() },
    crypto: webcrypto, TextEncoder, Uint8Array, navigator: { onLine: online }, Worker,
    queueMicrotask, performance: { now: () => clock }, btoa,
    requestAnimationFrame: fn => schedule(raf,fn), cancelAnimationFrame: id => raf.delete(id),
    setTimeout: fn => schedule(timers,fn), clearTimeout: id => timers.delete(id), clearInterval() {},
  });
  shown(true);
  await new Promise(resolve => setImmediate(resolve));
  function choose(bytes, name = '示例.csv') {
    const picker = get('Picker');
    picker.files = [{
      name, size: bytes.length,
      arrayBuffer: async () => Uint8Array.from(bytes).buffer,
      // Real File.slice() returns a Blob with a fresh, private arrayBuffer.
      slice: (start, end) => new Blob([bytes.subarray(start, end)]),
    }];
    picker.onchange();
  }
  return { get, calls, workers, choose, shown, refresh,
    click: (name, detail = 1) => get(name).onclick({ detail }),
    unlock() { clock += 500; for (const fn of timers.values()) fn(); timers.clear(); },
    history: () => get('ul').children.map(li => li.children[2].children[0].textContent),
  };
}

function verify(start, bytes, index, title) {
  assert.equal(start.op, 'start');
  assert.equal(start.layout, 1, 'all parts use the compact square sender');
  assert.equal(start.profile.length, 34);
  assert.equal(start.profile[0], 1);
  const match = /^FTB4-([0-9a-f]{16})-([0-9a-f]{64})-([0-9a-f]{8})\.part([1-9]|10)$/.exec(start.name);
  assert.ok(match);
  assert.equal(match[2], digest(bytes).toString('hex'));
  assert.equal(parseInt(match[3],16), bytes.length);
  assert.equal(Number(match[4]), index);
  const envelope = Buffer.from(start.bytes), n = envelope[0];
  const expected = bytes.subarray((index-1)*slice,index*slice);
  assert.equal(n, Buffer.byteLength(title));
  assert.equal(envelope.subarray(1,n+1).toString(),title);
  assert.ok(envelope.subarray(n+1,n+33).equals(digest(expected)));
  assert.ok(envelope.subarray(n+33).equals(expected));
  return match[1];
}

test('manual optical parts bind the source, support backtracking and never infer receipt from playback', async () => {
  let accepted = false;
  const r = await renderer({ confirm: async () => accepted });
  const bytes = Buffer.alloc(2*slice+1,65);
  bytes.fill(66,slice,2*slice);
  bytes[2*slice] = 67;
  const title = '测'.repeat(38) + 'AB.csv';
  r.choose(bytes,title);
  assert.match(r.get('Notice').textContent,/共 3 片/);
  await r.click('Now');
  const first = r.workers[0];
  const session = verify(first.start,bytes,1,title);
  first.paint();
  assert.equal(r.get('PrevPart').disabled,true);
  await r.click('NextPart');
  assert.ok(first.closed);
  first.onerror();
  first.paint();
  assert.equal(r.workers.length,2);
  r.workers[1].paint();
  await r.click('NextPart',2);
  await r.click('NextPart');
  assert.equal(r.workers.length,2);
  r.unlock();
  for (const [button, index] of [['PrevPart',1],['NextPart',2],['NextPart',3]]) {
    await r.click(button);
    const worker = r.workers.at(-1);
    assert.equal(verify(worker.start,bytes,index,title),session);
    if(index===1)assert.deepEqual(worker.start.frameId,first.start.frameId)
    if(index===2)assert.deepEqual(worker.start.frameId,r.workers[1].start.frameId)
    assert.equal(worker.start.prewarm,index>1)
    worker.paint();
    r.unlock();
    assert.equal(r.get('Screen').attrs['data-part'],String(index));
    assert.equal(r.history().length,1);
  }
  assert.equal(r.get('NextPart').textContent,'传输完成');
  await r.click('NextPart');
  assert.deepEqual(r.history(),['展示中']);
  accepted = true;
  await r.click('NextPart');
  assert.deepEqual(r.history(),['手动完成']);
  assert.ok(r.workers.every(w=>w.closed));
  assert.equal(r.get('Code').width,1);
  r.choose(bytes,title);
  await r.click('Now');
  assert.notEqual(verify(r.workers.at(-1).start,bytes,1,title),session);
  r.workers.at(-1).paint();
  await r.click('End');
  assert.deepEqual(r.history(),['已结束','手动完成']);
  assert.deepEqual(r.calls,[]);
});

test('80 MiB has ten manual parts, 15 MiB keeps the existing QR packet, and over-limit input reads nothing', async () => {
  const r = await renderer();
  r.choose({ length: 80*MiB+1 });
  assert.match(r.get('Error').textContent,/80 MiB/);
  const bytes = Buffer.alloc(80*MiB,51);
  r.choose(bytes);
  assert.match(r.get('Notice').textContent,/共 10 片/);
  await r.click('Now');
  for (let i=1;i<=10;i++) {
    const worker = r.workers.at(-1);
    assert.ok(worker.start.name.endsWith('.part'+i));
    if (i===10) verify(worker.start,bytes,i,'示例.csv');
    worker.paint();
    worker.start = null;
    r.unlock();
    if (i<10) await r.click('NextPart');
  }
  assert.equal(r.workers.length,10);
  await r.click('End');
  r.choose(bytes.subarray(0,15*MiB));
  await r.click('Now');
  const small = r.workers.at(-1);
  assert.equal(small.start.name,'示例.csv');
  assert.equal(small.start.bytes.byteLength,15*MiB);
  small.paint();
  assert.equal(r.get('Screen').attrs['data-part'],undefined);
  assert.equal(r.get('NextPart').hidden,true);
  assert.deepEqual(r.calls,[]);
});

test('large send falls back only on a safe preflight, never after rejection or uncertain submission', async () => {
  const bytes = Buffer.alloc(15*MiB+1);
  for (const result of [{ code:'OFFLINE',safeOffline:true },{ code:'UNCONFIGURED',safeOffline:true },
    { code:'OFFLINE' },{ code:'OFFLINE',safeOffline:'false' },{ code:'DENIED' },{ code:'UNKNOWN' },{ code:'UNAVAILABLE',safeOffline:true }]) {
    const r = await renderer({ online:true, result:{ ...result,ok:false } });
    r.choose(bytes);
    await r.click('Now');
    const safe = result.safeOffline === true && ['OFFLINE','UNCONFIGURED'].includes(result.code);
    assert.equal(r.workers.length,safe ? 1 : 0);
    assert.equal(r.calls.filter(c=>c==='send').length,1);
    if (safe) {
      const worker=r.workers[0];
      assert.ok(worker.start.name.endsWith('.part1'));
      r.shown(false);
      worker.paint();
      assert.ok(worker.closed);
      assert.equal(r.get('Code').width,1);
    }
  }
  const calls=[];
  const sender=createFileTransfer({uploadKey:randomBytes(32).toString('base64url'),request:async (url, init)=>{
    calls.push([new URL(url).pathname,init.method]);
    return Response.json({offline:true},{status:503});
  }});
  assert.equal((await sender.send({name:'测试.csv',bytes:bytes.buffer})).safeOffline,true);
  assert.deepEqual(calls,[['/api/transfer/ready','GET']]);
});

for (const size of [100, 16 * MiB + 33]) {
  test('the sender chooses adaptive tricolor automatically without a rate or mode control ('+size+')',async()=>{
    const r=await renderer()
    assert.doesNotMatch(markup,/sendOptics|<select|屏.秒|档位/)
    assert.doesNotMatch(script,/['"]Optics['"]|tricolor-|job\.mode|job\.rate/)
    r.choose(Buffer.alloc(size,64))
    await r.click('Now')
    const first=r.workers[0]
    assert.ok(first.start.tricolor && first.start.dataFirst && first.start.adaptive)
    first.paint()
    assert.equal(r.get('Screen').style['--send-step'],'81px')
    if(size>15*MiB){
      await r.click('NextPart')
      const next=r.workers.at(-1)
      assert.notEqual(next,first)
      assert.notDeepEqual(next.start.frameId,first.start.frameId)
      next.paint()
      first.paint()
      assert.equal(r.get('Screen').attrs['data-part'],'2')
    }
    assert.equal(r.calls.length,0)
    await r.click('End')
  })
}

test('six complete screens per second, no catch-up bursts or automatic advance',async()=>{
  const r=await renderer()
  r.choose(Buffer.alloc(16 * MiB + 33, 64));
  await r.click('Now');
  const worker = r.workers[0], id = worker.start.frameId;
  assert.equal(worker.start.dataFirst,true);
  worker.stream = [];
  worker.onmessage({data:{op:'plan',screens:47}});
  r.refresh(0);
  assert.equal(r.get('Screen').attrs['data-part'],'1');
  for (let run=0;run<6;run++){
    const start=worker.stream.length
    for (let i=0;i<120;i++) r.refresh(1000/60)
    assert.equal(worker.stream.length-start,12)
    assert.equal(worker.start.frameId,id)
    assert.equal(r.get('Screen').attrs['data-part'],'1')
    assert.equal(r.workers.length,1)
  }
  worker.stream.forEach((frame,order)=>{
    assert.equal(frame.index,order%47);
    assert.equal(frame.pass,Math.floor(order/47));
  });
  const before=worker.stream.length;
  r.refresh(700); // A late paint does not burst through the queue.
  r.refresh(1000/60);
  assert.equal(worker.stream.length,before+1);
  assert.equal(r.calls.length,0);
  assert.equal(r.history().length,1);
});

test('the shipped low-density worker puts three ordinary FTS1 slices on one grid and rotates their colours', async () => {
  const binary = readFileSync(join(__dirname, '../../static/transfer-engine.wasm'));
  const code = read('transfer-worker.js');
  const raw = Uint8Array.from({ length: 1728 }, (_, i) => i * 29);
  const frameId = Uint8Array.of(1, 2, 3, 4, 5, 6, 7, 8);
  const profile = new Uint8Array(34).fill(7);
  profile[0] = 1;
  async function encode(options) {
    let response;
    const self = { close() { assert.fail('unexpected worker failure'); } };
    vm.runInNewContext(code, {
      self, TextEncoder, Uint8Array, WebAssembly,
      fetch: async (url, init) => {
        assert.equal(url, '/static/transfer-engine.wasm');
        assert.equal(init.mode, 'same-origin');
        return { ok: true, async arrayBuffer() { return Uint8Array.from(binary).buffer; } };
      },
      postMessage: (message, transfer = []) => { response = structuredClone(message, { transfer }); },
    });
    await self.onmessage({ data: { op: 'start', bytes: raw.slice().buffer,
      name: 'example.csv', profile, frameId, ...options } });
    assert.equal(response.op, 'plan');
    const plan = response;
    return { plan, async paint(index, pass) {
      response = null;
      await self.onmessage({ data: { op: 'frame', index, pass, order: 12 } });
      assert.equal(response.op, 'grid');
      assert.equal(response.order, 12);
      assert.equal(response.side, 73);
      assert.equal(response.cells.length, 73 * 73);
      return response.cells;
    }};
  }
  const mono = await encode({ stable: true });
  const rgb = await encode({ tricolor: true });
  assert.equal(mono.plan.screens, 9);
  assert.equal(rgb.plan.screens, 7);
  assert.equal(mono.plan.wire, rgb.plan.wire);
  assert.equal(mono.plan.count, rgb.plan.count);
  const expected = [];
  for (let n=0; n<9; n++) expected.push(await mono.paint(n, 0));
  assert.ok(expected.every(grid => grid.every(v => v===0 || v===7)));
  for (let pass=0; pass<3; pass++) {
    for (let index=0; index<7; index++) {
      const cells = await rgb.paint(index, pass);
      assert.ok(cells.some(v => v!==0 && v!==7));
      for (let lane=0; lane<3; lane++) {
        const mask = 4 >> lane;
        const slot = (index*3 + (lane+pass)%3)%9;
        assert.ok(cells.every((v,i) => (v & mask)===(expected[slot][i] & mask)));
      }
    }
  }
});

test('data-first RGB uses three source packets, then repairs, then the original loss-tolerant stream', async () => {
  const code = read('transfer-worker.js');
  const binary = readFileSync(join(__dirname, '../../static/transfer-engine.wasm'));
  const raw = randomBytes(20494);
  async function encoder(options) {
    let response;
    const self = { close() { assert.fail('worker failed'); } };
    vm.runInNewContext(code, { self, TextEncoder, Uint8Array, WebAssembly,
      fetch: async () => ({ok:true,arrayBuffer:async()=>Uint8Array.from(binary).buffer}),
      postMessage: (message,transfer=[])=>{response=structuredClone(message,{transfer});}
    });
    await self.onmessage({data:{op:'start',name:'sample.csv',bytes:Uint8Array.from(raw).buffer,
      frameId:new Uint8Array(8).fill(12), ...options}});
    const plan=response;
    assert.equal(plan.op,'plan');
    assert.equal(plan.wire,raw.length);
    return async order=>{
      response=null;
      await self.onmessage({data:{op:'frame',index:order%plan.screens,pass:Math.floor(order/plan.screens),order}});
      assert.equal(response.op,'grid');
      assert.equal(response.side,73);
      return response.cells;
    };
  }
  const first=await encoder({tricolor:true,dataFirst:true});
  const old=await encoder({tricolor:true});
  const mono=await encoder({stable:true});
  for (const [screen,slots] of [[0,[0,29,58]],[35,[89,98,99]],[36,[107,118,129]],[44,[128,115,117]],
                                  [83,[18,67,96]],[129,[7,28,57]]]) {
    const rgb=await first(screen);
    for(let k=0;k<3;k++) {
      const single=await mono(slots[k]), mask=4>>k;
      assert.ok(rgb.every((v,i)=>(v&mask)===(single[i]&mask)));
    }
  }
  // 36 initial screens and two 47-screen recovery passes.
  for(const k of [0,1,46,47,317])assert.deepEqual(await first(130+k),await old(k));
});

test('an adaptive next part is staged privately and double clicks cannot skip it or commit the last part',async()=>{
  const r=await renderer()
  r.choose(Buffer.alloc(16*MiB+30,52))
  await r.click('Now')
  const first=r.workers[0]
  assert.equal(first.start.adaptive,true)
  assert.ok(first.start.tricolor && first.start.dataFirst)
  first.stream=[]
  first.onmessage({data:{op:'plan',screens:2,adaptive:true,codec:'zstd',wire:810}})
  r.refresh(0)
  for(let i=0;i<200&&!r.workers[1];i++)await new Promise(resolve=>setTimeout(resolve,1))
  const next=r.workers[1]
  assert.ok(next && next.start.name.endsWith('.part2'))
  next.stream=[]
  next.onmessage({data:{op:'plan',screens:2,adaptive:true,codec:'zstd',wire:811}})
  assert.equal(r.get('Screen').attrs['data-part'],'1')
  assert.equal(next.stream.length,2)
  await r.click('NextPart')
  assert.equal(r.get('Screen').attrs['data-part'],'2')
  assert.equal(r.get('NextPart').disabled,true)
  assert.equal(r.get('PrevPart').disabled,true)
  assert.equal(first.closed,true)
  await r.click('NextPart')
  assert.equal(r.get('Screen').attrs['data-part'],'2')
  first.onerror()
  assert.equal(r.get('Screen').attrs['data-part'],'2')
  r.unlock()
  assert.equal(r.get('NextPart').disabled,false)
  await r.click('End')
  assert.ok(r.workers.every(w=>w.closed))
  assert.equal(r.calls.length,0)
})

test('a legacy relay cannot be offered an archive, including a replacement selection',async()=>{
  const allowed = ['zip','7z','rar','tar','tar.gz','tgz','gz','bz2','tbz','tbz2','tar.xz','txz','xz'];
  for (const ext of allowed) {
    const r=await renderer({online:true});
    const name='对账资料.'+ext;
    const buffer=Buffer.from([0x50,0x4b,0x03,0x04]);
    r.choose(buffer,'样例.csv');
    assert.equal(r.get('Route').dataset.route,'online');
    r.choose(buffer,name);
    assert.equal(r.get('Route').dataset.route,'offline');
    r.choose(buffer,'另一个文件.pdf');
    assert.equal(r.get('Route').dataset.route,'online');
    r.choose(buffer,name);
    await r.click('Now');
    assert(!r.calls.includes('send'));
    assert.equal(r.workers.length,1);
    assert.equal(r.workers[0].start.name,name);
    assert.deepEqual(Buffer.from(r.workers[0].start.bytes),buffer);
    r.shown(false);
  }
  const r=await renderer({online:true,archives:true,result:{ok:false,code:'UNKNOWN'}});
  r.choose(Buffer.alloc(81),'归档.ZIP');
  assert.equal(r.get('Route').dataset.route,'online');
  await r.click('Now');
  assert.equal(r.calls.filter(x=>x==='send').length,1);
  assert.equal(r.workers.length,0);
});
