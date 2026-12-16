'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const load = () => import(pathToFileURL(path.join(__dirname, '..', 'harness', 'workbench', 'host.mjs')).href);
const MARK = '"baseURL":"FT_LOCAL_MODEL_ADDRESS"';
const entry = port => `    - id: fundstrace-local-model\n      config: {"provider":"x","baseURL":"http://127.0.0.1:${port}/v1","apiKeyEnv":"FT_LOCAL_MODEL_KEY"}\n`;
const patch = port => '- id: policy\n  enabled: false\n- insert:\n' + entry(port);

test('the local Agent identity follows the selected provider and model at each step', async () => {
  const {apply} = await import('../harness/workbench/local-identity.mjs');
  let section, created;
  const ctx = {systemPrompt: {section: value => { section = value; }, getSectionOrder: () => 10200},
    on(event, fn) { assert.equal(event, 'agent/created'); created = fn; }};
  apply(ctx, {model: 'qwen35-9b'});
  const previous = Object.freeze({provider: 'fundstrace-local', model: 'qwen35-4b'});
  const choices = [];
  for (const saved of [previous, {...previous, provider: 'other-provider'}, {...previous, model: 'other-model'},
    {...previous, model: 'qwen35-9b'}, undefined]) {
    created({agent: {model: {current: () => saved, select: next => choices.push(next)}}});
  }
  assert.deepEqual(choices, [{provider: 'fundstrace-local', model: 'qwen35-9b'}]);
  const read = (provider, model) => section.text({modelSelection: {provider, model}});
  const local = read('fundstrace-local', 'qwen35-9b');
  assert.match(local, /我是循迹模型.*当前版本/);
  assert.match(local, /Qwen3\.5-9B/);
  assert.equal(read('other-provider', 'qwen35-9b'), '');
  assert.equal(read('fundstrace-local', 'other-model'), '');
  assert.equal(section.text({}), '');
  apply(ctx, {model: 'other-model'});
  assert.ok(read('fundstrace-local', 'other-model').includes('other-model'));
  assert.ok(!read('fundstrace-local', 'other-model').includes('Qwen'));
  apply(ctx, {model: ''});
  assert.equal(read('fundstrace-local', 'qwen35-9b'), '');
});

test('an unavailable local upgrade leaves the prior choice intact and surfaces a failed save', async () => {
  const {upgradeLocalDefault} = await import('../harness/workbench/local-identity.mjs');
  const selected = Object.freeze({provider: 'fundstrace-local', model: 'qwen35-4b'});
  const writes = [];
  const defaults = {currentSelection: () => selected, saveSelection: async next => { writes.push(next); }};
  const ctx = {get: name => name === 'agentDefaultModel' && defaults};
  await upgradeLocalDefault(ctx, undefined);
  await upgradeLocalDefault(ctx, 'd1-2b');
  assert.equal(writes.length, 0);
  await assert.rejects(upgradeLocalDefault(ctx, 'qwen35-9b'), /Could not update/);
  assert.deepEqual(writes, [{provider: 'fundstrace-local', model: 'qwen35-9b'}]);
  defaults.saveSelection = async () => { throw Error('synthetic write failure'); };
  await assert.rejects(upgradeLocalDefault(ctx, 'qwen35-9b'), /Could not update/);
  assert.equal(defaults.currentSelection(), selected);
});

test('a late local model preserves external choices, running work and the scope of the relay key', async () => {
  const {apply} = await import('../harness/workbench/local-identity.mjs');
  const provider = 'fundstrace-local', model = 'qwen35-9b', baseURL = 'http://127.0.0.1:45123/v1';
  const fallback = {provider:'deepseek-official', model:'deepseek-flash'};
  const saved = {provider, model:'qwen35-4b'};
  const route = {provider, api:'openai-completions', models:[{id:model}], baseURL,
    streamIdleTimeoutMs:630_000, timeoutMs:630_000, headers:{'X-FundsTrace-Cancel-On-Disconnect':'1'}};
  const offer = {type:'fundstrace-local-ready', route, key:'synthetic-only-key', implicit:true};
  const handlers = {}, routes = [];
  function agent(current, next=null, status='idle', origin) {
    return {model:{current:()=>current, select:selection => { current=selection; }}, session:{header:{origin}, next}, status};
  }
  const blank = agent(fallback), recorded = agent(fallback, fallback), busy = agent(saved, saved, 'running');
  const external = agent({...saved, provider:'other'}), subagent = agent(saved, saved, 'idle', 'subagent');
  const services = {
    llm:{listProviders:()=>[]}, piAiProviders:{register:(name, config)=>routes.push([name, config])},
    agents:{list:()=>[blank, recorded, busy, external, subagent]},
    sessionProjections:{snapshot:({next})=>({values:{modelSelection:{next}}})},
  };
  const listeners = process.listenerCount('message');
  let release;
  const ctx = {get:name=>services[name], on:(name, fn)=>{handlers[name]=fn;},
    effect: setup => { release = setup(); },
    systemPrompt:{section(){},getSectionOrder:()=>10200}};
  apply(ctx, {waiting:true});
  try {
    assert.equal(process.listenerCount('message'), listeners + 1);
    process.emit('message', {...offer, route:{...route, baseURL:'https://example.invalid/v1'}});
    assert.deepEqual(routes, []);
    process.emit('message', offer);
    process.emit('message', offer);
    assert.equal(routes.length, 1);
    assert.equal(routes[0][1].streamIdleTimeoutMs, route.streamIdleTimeoutMs);
    assert.equal(routes[0][1].timeoutMs, route.timeoutMs);
    assert.deepEqual(routes[0][1].headers, route.headers);
    assert.equal(JSON.stringify(routes).includes(offer.key), false);
    assert.deepEqual(blank.model.current(), {provider, model});
    assert.deepEqual(recorded.model.current(), fallback);
    assert.deepEqual(busy.model.current(), saved);
    assert.deepEqual(subagent.model.current(), saved);
    assert.equal(external.model.current().provider, 'other');
    busy.status = 'idle';
    handlers['agent/status']({agent:busy,status:'idle'});
    assert.deepEqual(busy.model.current(), {provider, model});
    handlers['app-boot/config-reload']();
    const newlySelected = agent(fallback);
    handlers['agent/created']({agent:newlySelected});
    assert.deepEqual(newlySelected.model.current(), fallback);
    const auth = patch => {
      const headers=new Headers();
      return handlers['llm-pi-ai/request-headers']({provider,model,baseURL,...patch},headers,()=>headers).get('authorization');
    };
    assert.equal(auth({}), 'Bearer ' + offer.key);
    for (const patch of [{provider:'other'}, {model:'other'}, {baseURL:'http://127.0.0.1:45124/v1'}]) assert.equal(auth(patch), null);
  } finally {
    release();
    assert.equal(process.listenerCount('message'), listeners);
  }
});

test('local HTTP deadlines only apply to chat on the active relay', async () => {
  const {localRequestTimeout} = await import('../harness/workbench/local-identity.mjs');
  const origin = 'http://127.0.0.1:45123';
  const relay = {origin, path:'/v1/chat/completions', method:'POST'};
  const handler = {};
  const dispatch = localRequestTimeout(origin, 630_000)((options, receiver) => {
    assert.equal(receiver, handler);
    return options;
  });
  assert.deepEqual(dispatch(Object.freeze(relay), handler), {...relay, headersTimeout:630_000, bodyTimeout:630_000});
  for (const patch of [{origin:'https://example.invalid'}, {origin:'http://127.0.0.1:45124'},
    {path:'/v1/models'}, {method:'GET'}]) {
    const other = {...relay, ...patch, headersTimeout:2000, bodyTimeout:3000};
    assert.equal(dispatch(other, handler), other);
  }
});

test('a checked patch is kept with the local model address marked, and filled with the address of the next start', async () => {
  const { patchTemplate, patchFromTemplate } = await load();
  const kept = patchTemplate(patch(40123), 'http://127.0.0.1:40123/v1');
  assert.equal(kept.split(MARK).length - 1, 1);
  assert.ok(!kept.includes('40123'), 'no port in what is kept');
  assert.equal(patchFromTemplate(kept, 'http://127.0.0.1:51234/v1'), patch(51234));
  assert.equal(patchFromTemplate(kept, 'http://127.0.0.1:40123/v1'), patch(40123));
});

test('without a local model the patch is kept as it is, and never holds the mark', async () => {
  const { patchTemplate, patchFromTemplate } = await load();
  const plain = '- id: policy\n  enabled: false\n';
  assert.equal(patchTemplate(plain, null), plain);
  assert.equal(patchFromTemplate(plain, null), plain);
  assert.equal(patchTemplate(plain + MARK, null), null);
  assert.equal(patchFromTemplate(plain + MARK, null), null, 'a kept form with the mark does not serve a start without the model');
});

test('the address must appear exactly once to be kept, the mark exactly once to be filled', async () => {
  const { patchTemplate, patchFromTemplate } = await load();
  const address = 'http://127.0.0.1:40123/v1';
  assert.equal(patchTemplate('- id: policy\n', address), null, 'zero times');
  assert.equal(patchTemplate(patch(40123) + entry(40123), address), null, 'twice');
  assert.equal(patchTemplate(patch(40123) + MARK, address), null, 'already holding the mark');
  assert.equal(patchFromTemplate('- id: policy\n', address), null, 'no mark: checked again');
  const kept = patchTemplate(patch(40123), address);
  assert.equal(patchFromTemplate(kept + MARK, address), null, 'two marks: checked again');
});

test('only a loopback model address on a real port is put in or taken out', async () => {
  const { patchTemplate, patchFromTemplate } = await load();
  const kept = patchTemplate(patch(40123), 'http://127.0.0.1:40123/v1');
  for (const bad of ['http://127.0.0.1:0/v1', 'http://localhost:40123/v1', 'https://127.0.0.1:40123/v1', 'http://127.0.0.1:40123/v2',
    'http://127.0.0.1:40123/v1/', 'http://127.0.0.1/v1', '"x":"y"', '', 7]) {
    assert.throws(() => patchTemplate(patch(40123), bad), /Invalid local model address/, String(bad));
    assert.throws(() => patchFromTemplate(kept, bad), /Invalid local model address/, String(bad));
  }
});
