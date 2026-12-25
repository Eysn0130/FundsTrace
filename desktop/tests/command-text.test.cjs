// Synthetic text only. The Host hooks run against a stand-in context; harness/tests/command-text.mjs runs the real ones.
const test = require('node:test');
const assert = require('node:assert/strict');
const load = () => import('../harness/workbench/command-text.mjs');

const GBK = {收:'cad5',款:'bfee',人:'c8cb',周:'d6dc',测:'b2e2',试:'cad4',张:'d5c5',三:'c8fd',金:'bdf0',额:'b6ee','：':'a3ba'};
const gbk = text => Buffer.concat([...text].map(c => GBK[c] ? Buffer.from(GBK[c], 'hex') : Buffer.from(c)));

test('GBK, UTF-8 and lines of both are read as they were written', async () => {
  const {decode} = await load();
  assert.equal(decode(gbk('收款人：周测试 600.00\r\n金额')), '收款人：周测试 600.00\r\n金额');
  assert.equal(decode(Buffer.concat([Buffer.from('收款人：周测试\n'), gbk('金额：张三')])), '收款人：周测试\n金额：张三');
  assert.equal(decode(Buffer.concat([Buffer.from('收款人周测试 '), gbk('金额')])), '收款人周测试 金额');
  assert.equal(decode(Buffer.from('\ufeff周测试', 'utf16le')), '周测试');
  assert.equal(decode(Buffer.from('plain text')), 'plain text');
});

test('a command read while it is running never breaks a character', async () => {
  const {readable} = await load();
  const whole = Buffer.concat([gbk('周测试\n'), Buffer.from('收款人')]);
  let seen = whole.subarray(0, whole.length - 1), end;
  const reader = {snapshot:() => ({bytes:seen, totalBytes:seen.length}),
    readFrom:from => ({text:seen.subarray(from).toString('utf8'), nextOffset:seen.length, lossy:false})};
  const {collected} = readable({done:new Promise(r => { end = r; }), collected:{stdout:reader}});
  const first = collected.stdout.readFrom(0);
  assert.equal(first.text, '周测试\n收款');
  seen = whole; end(); await null; await null;
  assert.equal(collected.stdout.readFrom(first.nextOffset).text, '人');
});

test('Windows PowerShell 5.1 writes files that the file tools can read', async () => {
  const {utf8Files} = await load();
  const argv = ['C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe', '-Command', '[Console]::OutputEncoding = x; dir'];
  assert.match(utf8Files(argv)[2], /^\$PSDefaultParameterValues.*\[Console\]::OutputEncoding = x; dir$/);
  assert.deepEqual(utf8Files(['pwsh.exe', '-Command', argv[2]]), ['pwsh.exe', '-Command', argv[2]]);
});

test('damaged text is named as damaged, and only what the bytes prove is restored', async () => {
  const {mark, DAMAGED} = await load();
  const broken = mark(gbk('收款人：周测试 600.00').toString('utf8'));
  assert.ok(broken.lost && broken.text.includes(DAMAGED) && broken.text.includes('600.00') && !broken.text.includes('\ufffd'));
  assert.match(broken.notes.join(), /不得猜测/);
  const swapped = new TextDecoder('gbk').decode(Buffer.from('收款人周测试收'));
  assert.equal(mark(swapped.replace(/\ufffd$/, '')).text.slice(0, 6), '收款人周测试');
  const half = mark(new TextDecoder('gbk').decode(Buffer.from('收款人周测试')).slice(0, -1) + '\ufffd');
  assert.ok(half.text.startsWith('收款人周'), half.text);
  assert.equal(mark(gbk('收款人周测试').toString('latin1')).text, '收款人周测试');
  assert.ok(mark('收款人：???').text.includes(DAMAGED));
  assert.ok(mark("UnicodeEncodeError: 'gbk' codec can't encode character").failed);
  for (const same of ['李璐转账给王瑾 8,600.00 元', '周淇、陈璇、张璐', 'const a = b ?? c;', 'https://x.test/?a=??', 'café déjà vu', '收款人：周测试？？是吗', '①②③ ￥600'])
    assert.deepEqual([mark(same).text, mark(same).notes.length], [same, 0]);
});

const user = text => ({role:'user', source:{kind:'user'}, content:[{type:'text', text}]});
let call = 0;
const used = (name, args, text) => [{role:'assistant', content:[{type:'tool-call', id:'c' + ++call, name, arguments:JSON.stringify(args)}]},
  {role:'tool', toolCallId:'c' + call, content:[{type:'text', text}]}];

test('names, numbers and amounts must stand in the text that was read', async () => {
  const {unconfirmed, note, DAMAGED} = await load();
  const receipt = [user('读一下 收据.pdf'), ...used('pwsh', {command:'python read.py'},
    '收据 编号 20260305001\n收款人：周测试\n今收到北京测试贸易有限公司 人民币捌仟陆佰元整（￥8,600.00）\n账号 6222 0212 3456 7890\n2026年3月5日')];
  const missing = said => unconfirmed(receipt, said).missing;
  for (const said of ['收款人是周测试，金额 8600 元。', '**收款人**：周测试（见第 1 页），共 0.86 万元，2026-03-05。',
    '| 项目 | 内容 |\n|---|---|\n| 收款人 | 周测试 |\n| 付款方 | 北京测试贸易有限公司 |', '由北京测试贸易有限公司支付给周测试 8,600.00 元，账号 6222021234567890，尾号 7890。',
    '收款人信息完整，付款方没有写联系人。', '收款人：未写明', '收据.pdf 共 2 页，已转成 receipt_2031.docx。']) assert.deepEqual(missing(said), [], said);
  assert.deepEqual(missing('收款人是张三，金额 8,600.00 元。'), ['张三']);
  assert.deepEqual(missing('| 收款人 | 金额 |\n|---|---|\n| 张三 | 8,600.00 |'), ['张三']);
  assert.deepEqual(missing('张三收到 8,600.00 元，由上海测试贸易有限公司付给李四。').sort(), ['李四', '由上海测试贸易有限公司', '张三'].sort());
  assert.deepEqual(missing('金额 9,600.00 元，编号 20260305002。'), ['9,600.00 元', '20260305002']);
  assert.match(note(receipt, '收款人是张三。'), /不能确认.*张三/s);
  assert.equal(note(receipt, '收款人是周测试。'), '');
  // Its own words printed by its own command confirm nothing.
  const echoed = [user('读一下 收据.pdf'), ...used('pwsh', {command:"echo '收款人 张三 9600.00'"}, '收款人 张三 9600.00')];
  assert.deepEqual(unconfirmed(echoed, '收款人：张三，9,600.00 元').missing.sort(), ['9,600.00 元', '张三'].sort());
  // A name the person asked about is not thereby in the file.
  const asked = [user('收款人是张三吗？'), ...receipt.slice(1)];
  assert.deepEqual(unconfirmed(asked, '收款人：张三。').missing, ['张三']);
  assert.deepEqual(unconfirmed([user('写一份收据，收款人赵六，700.00 元'), ...used('write', {text:'赵六 700.00'}, 'ok')], '已写好，收款人：赵六，700.00 元。').missing, []);
  assert.match(note([user('读'), ...used('pwsh', {}, '收款人：' + DAMAGED)], '已成功读取文件。'), /已损坏/);
  assert.equal(note([user('读'), ...used('pwsh', {}, '收款人：' + DAMAGED)], '收款人处文字损坏，无法读取。'), '');
  // No file was read, or only the books were: nothing to hold the answer to.
  assert.equal(unconfirmed([user('你好')], '张三收到 9,600.00 元。'), null);
  assert.equal(unconfirmed([user('查'), ...used('mcp__fundstrace__case_flow', {}, 'x')], '张三收到 9,600.00 元。'), null);
});
