import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const page = readFileSync(new URL('../static/index.html', import.meta.url), 'utf8');
const source = readFileSync(new URL('../static/principal-analysis.js', import.meta.url), 'utf8');
const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const context = vm.createContext({});
vm.runInContext(readFileSync(new URL('../static/money.js', import.meta.url), 'utf8'), context);
vm.runInContext(source, context);
const facts = context.FundsFacts;

test('existing flow context requires no new principal action, dialog, or condition form', () => {
  assert.doesNotMatch(page, /id="(?:ctxPrincipal|principalDialog|principalForm|principalCoverage|principalOpening|principalNetworkTargets)"/);
  assert.match(page, /id="ctxModal"/);
  assert.match(page, /id="ctxTrack"/);
  assert.doesNotMatch(source, /fetch\(|addEventListener\(|showModal\(|createElement\(/);
});

test('confirmed event has one primary amount; unresolved amount is not exact or zero', () => {
  const exact = {status:'exact',count:{lower:1,upper:1},totals:[{currency:'CNY',amount:'100.00',lower:'100.00',upper:'100.00'}]};
  assert.equal(facts.count(exact), '1 个事件');
  assert.equal(facts.totals(exact), '¥100.00');
  assert.equal(facts.displayCount(exact), '1 笔');
  assert.equal(facts.displayTotals(exact), '¥100.00');
  const pending = {status:'bounded',count:{lower:0,upper:2},totals:[{currency:'CNY',amount:null,lower:'0.00',upper:'200.00'}]};
  assert.match(facts.count(pending), /0–2.*待核/);
  assert.equal(facts.totals(pending), 'CNY 0.00–200.00（待核）');
  assert.equal(facts.displayCount(pending), '0–2 个事件（待核）');
  assert.equal(facts.displayTotals(pending), 'CNY 0.00–200.00（待核）');
  assert.match(facts.totals({totals:[{currency:null,amount:null,lower:'0.00',upper:null}]}), /币种待定.*上界未知/);
});

test('backend reasons and exact large ranges are presented without fabricating FIFO', () => {
  const text = facts.principal({status:'unknown',currency:'CNY',assessment:[{status:'unknown',message:'账本覆盖未获证明'}],targets:[{amount:'9999999999999999.99',min:'0.00',max:'9999999999999999.99',fifo:null}]});
  assert.match(text, /9,999,999,999,999,999\.99/);
  assert.match(text, /账本覆盖未获证明/);
  assert.match(text, /FIFO 证据不足/);
  assert.match(text, /上界不可相加/);
  assert.equal(facts.principal(null), '');
  const conditional = facts.principal({status:'ok',model_scope:{kind:'recorded_book_ledger'},
    limitations:['ledger_coverage_unknown','credit_availability_unknown','funds_availability_unknown'],targets:[]});
  assert.match(conditional,/账面规则下的条件范围/);
  assert.match(conditional,/账簿覆盖完整性未确定/);
  assert.match(conditional,/资金实际可用性未确定/);
  assert.doesNotMatch(conditional,/来源份额已.*确定/);
  const unboundRecord = facts.principal({status:'unknown', reasons:['unresolved_source_records']});
  assert.match(unboundRecord, /案内有尚未界定账簿或时段的来源记录/);
});

test('path principal detail explains first exit, independent sources and bounded omissions', () => {
  const text = facts.principal({status:'ok', model_scope:{note:'路径内部账户首次退出边界'},
    source_candidates:[{source_flow_id:'1', status:'ok',currency:'CNY',
      limitations:['external_boundary_returns_unknown'],targets:[{amount:'100.00',min:'20.00',max:'70.00',fifo:'70.00'}]}]});
  assert.match(text,/路径内部账户首次退出边界/);
  assert.match(text,/各来源、路径和目标的上界不可相加/);
  assert.match(text,/20\.00–70\.00/);
  assert.match(text,/回流不恢复来源标记/);
  const limited = facts.principal({status:'limited',reasons:['path_principal_budget_limit'],source_candidates:[]});
  assert.match(limited,/这条路径的份额尚未计算/);
  assert.doesNotMatch(limited,/path_principal_budget_limit/);
});

test('the actual edge label preserves ordinary confirmed and unresolved amounts', () => {
  const scope = vm.createContext({ window: { FundsFacts: facts }, FundsMoney: context.FundsMoney, state: {edgeLabels:new Set(['money'])} });
  const section = (start, end) => app.slice(app.indexOf(start), app.indexOf(end, app.indexOf(start)));
  vm.runInContext(section('function esc(', 'function toast('), scope);
  vm.runInContext(section('function fmtEdgeSpan(', 'function renderGraph('), scope);
  scope.edge = {cnt:1,total:'100.00',amount_totals:[{currency:'CNY',amount:'100.00'}],funds:{status:'exact',count:{lower:1,upper:1},totals:[{currency:'CNY',amount:'100.00',lower:'100.00',upper:'100.00'}]}};
  assert.equal(vm.runInContext('edgeLabel(edge)', scope), '¥100.00\n1笔');
  scope.edge.cnt = 2; scope.edge.total = '200.00'; scope.edge.amount_totals = [{currency:'CNY',amount:'200.00'}]; scope.edge.funds = {status:'bounded',count:{lower:0,upper:2},totals:[{currency:'CNY',amount:null,lower:'0.00',upper:'200.00'}]};
  assert.equal(vm.runInContext('edgeLabel(edge)', scope), '¥200.00\n2笔');
  assert.match(app, /in_observation_count \?\? n.in_cnt/);
  assert.match(app, /'out_funds', 'in_funds'/);
  assert.match(app, /'currencies', 'funds', 'event_summary'/);
});

test('hidden header and query summaries preserve authoritative counts and source meaning', async () => {
  const elements = new Map();
  const element = selector => elements.get(selector) || elements.set(selector, {innerHTML:'',textContent:'',style:{},classList:{toggle(){}}}).get(selector);
  const exact = {status:'exact',count:{lower:1,upper:1},totals:[{currency:'CNY',amount:'100.00',lower:'100.00',upper:'100.00'}]};
  const state = {stats:{flows:1,accounts:2,funds:exact},lastGraph:{funds:exact,transaction_count:1},tracked:new Set([1,2]),search:{}};
  const scope = vm.createContext({window:{FundsFacts:facts},FundsMoney:context.FundsMoney,state,$:element,
    exportWorkspace:null,caseWorkspace:null,syncMinimapNavigation(){},caseContext:()=>({}),isCurrentCase:()=>true,
    searchParams:()=>'',api:async()=>({funds:exact,rows:[{id:1}],page:1,size:50,total:1}),renderFlows(rows){assert.equal(rows.length,1);}});
  const section = (start,end) => app.slice(app.indexOf(start),app.indexOf(end,app.indexOf(start)));
  vm.runInContext(section('function esc(', 'function toast('),scope);
  vm.runInContext(section('function updateHeader()', '/* ---------------- 流水查询'),scope);
  vm.runInContext(section('async function doSearch(', 'function partyCell('),scope);
  vm.runInContext('updateHeader()',scope); await vm.runInContext('doSearch()',scope);
  assert.match(element('#statLine').innerHTML,/流水 <b>1 笔<\/b>/);
  assert.doesNotMatch(element('#statLine').innerHTML,/<b>2 笔<\/b>/);
  assert.equal(element('#resultInfo').textContent,'');
  assert.equal(element('#resultInfo').hidden,true);
  assert.equal(state.search.total,1);
  assert.equal(element('#importCoverageNote').hidden,true);
  state.stats.import_coverage={scope:'source_reported_flows',unresolved_records:1,cancelled_records:0,excluded_flows:0,non_monetary_records:0};
  vm.runInContext('updateHeader()',scope);
  assert.equal(element('#importCoverageNote').hidden,true);
  assert.match(element('#importCoverageNote').textContent,/来源审计保留 1 条资金含义未确定/);
  assert.match(element('#importCoverageNote').textContent,/撤回后仍保留/);
  state.stats.import_coverage=null; state.stats.resolution={conflicts:1};
  vm.runInContext('updateHeader()',scope);
  assert.equal(element('#importCoverageNote').hidden,true);
  assert.match(element('#importCoverageNote').textContent,/1 处冲突/);
  state.stats.resolution=null; state.stats.event_summary={conflict_entries:3};
  vm.runInContext('updateHeader()',scope);
  assert.equal(element('#importCoverageNote').hidden,true);
  assert.match(element('#importCoverageNote').textContent,/3 条来源的同笔关联资料存在矛盾/);
  assert.match(element('#importCoverageNote').textContent,/导入记录中核对原行与原值/);
});

test('node labels use the scoped representative card and retain account fallback', () => {
  const scope=vm.createContext({shownName:(name,queried,none)=>name||queried||none,state:{showIds:false},fmtCount:String});
  vm.runInContext(app.slice(app.indexOf('function nodeLabel('),app.indexOf('/* ---------- 边标签')),scope);
  scope.node={account:'fte_INTERNAL',account_number:'000SYN-ACCOUNT',display_account:'000SYN-CARD-1',
    name:'合成户名',kind:'subaccount',status:'conflict',cards:['000SYN-CARD-1','000SYN-CARD-2']};
  assert.equal(vm.runInContext('nodeLabel(node)',scope),'合成户名\n000SYN-CARD-1');
  delete scope.node.display_account;
  assert.equal(vm.runInContext('nodeLabel(node)',scope),'合成户名\n000SYN-ACCOUNT');
  delete scope.node.account_number;
  assert.equal(vm.runInContext('nodeLabel(node)',scope),'合成户名\n—');
});


test('actual edge retains exact source amounts while dedicated analysis retains conditional bounds', () => {
  const funds={status:'bounded',observation_count:1,count:{lower:0,upper:1},totals:[{currency:'CNY',amount:null,lower:'0.00',upper:'12.34'}]};
  const scope=vm.createContext({window:{FundsFacts:facts},FundsMoney:context.FundsMoney,state:{edgeLabels:new Set(['money'])}});
  const section=(start,end)=>app.slice(app.indexOf(start),app.indexOf(end,app.indexOf(start)));
  vm.runInContext(section('function esc(','function toast('),scope);
  vm.runInContext(section('function fmtEdgeSpan(','function renderGraph('),scope);
  scope.edge={cnt:1,total:'12.34',amount_totals:[{currency:'CNY',amount:'12.34'}],funds};
  assert.equal(vm.runInContext('edgeLabel(edge)',scope),'¥12.34\n1笔');
  assert.equal(facts.displayCount(funds),'1 条来源记录 · 0–1 个事件（待核）');
  assert.equal(facts.displayTotals(funds),'CNY 0.00–12.34（待核）');
  funds.status='unknown';funds.totals=[{currency:'CNY',amount:null,lower:'0.00',upper:'90071992547409.91'}, {currency:'USD',amount:null,lower:'1.01',upper:null}];
  assert.equal(facts.displayTotals(funds),'CNY 0.00–90,071,992,547,409.91（待核） / USD ≥1.01（上界未知）');
  scope.edge.cnt=2; scope.edge.total=null; scope.edge.amount_totals=[{currency:'CNY',amount:'90071992547409.91'},{currency:'USD',amount:'1.01'}];
  const before = JSON.stringify(scope.edge);
  assert.equal(vm.runInContext('edgeLabel(edge)',scope),'¥90,071,992,547,409.91\nUSD 1.01\n2笔');
  assert.equal(JSON.stringify(scope.edge),before);
  assert.equal(facts.count(funds),'0–1 个事件（待核）');
  assert.equal(facts.displayTotals({status:'unknown',totals:[]}),'金额待定');
});


test('ordinary source labels show every amount above the exact count', () => {
  const scope = vm.createContext({window:{FundsFacts:facts},FundsMoney:context.FundsMoney,state:{edgeLabels:new Set(['money'])}});
  const section=(start,end)=>app.slice(app.indexOf(start),app.indexOf(end,app.indexOf(start)));
  vm.runInContext(section('function esc(','function toast('),scope);
  vm.runInContext(section('function fmtEdgeSpan(','function renderGraph('),scope);
  for (const [name,cnt,amounts,expected] of [
    ['H01',1,[['CNY','12.34']],'¥12.34\n1笔'],
    ['R01_repeat',1,[['CNY','12.34']],'¥12.34\n1笔'],
    ['R02',2,[['CNY','24.68']],'¥24.68\n2笔'],
    ['X01',1,[['CNY','90071992547409.91']],'¥90,071,992,547,409.91\n1笔'],
    ['X02',2,[['CNY','12.34'],['USD','56.78']],'¥12.34\nUSD 56.78\n2笔'],
    ['T01_each_edge',1,[['CNY','12.34']],'¥12.34\n1笔'],
  ]) {
    scope.edge={cnt,amount_totals:amounts.map(([currency,amount])=>({currency,amount})),funds:{status:'bounded',count:{lower:0,upper:cnt}}};
    assert.equal(vm.runInContext('edgeLabel(edge)',scope),expected,name);
  }
});
