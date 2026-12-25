// Synthetic text only. The Host hooks run against a stand-in context; harness/tests/command-text.mjs runs the real ones.
const test = require('node:test');
const assert = require('node:assert/strict');
const load = () => import('../harness/workbench/command-text.mjs');

const codes = new Map();
for (let a = 0x81; a <= 0xfe; a++) for (let b = 0x40; b <= 0xfe; b++) {
  const c = new TextDecoder('gbk').decode(Uint8Array.of(a, b));
  if (c.length === 1 && !codes.has(c)) codes.set(c, [a, b]);
}
const gbk = text => Buffer.from([...text].flatMap(c => codes.get(c) ?? [c.charCodeAt(0)]));

test('GBK, UTF-8 and lines of both are read as they were written', async () => {
  const {decode} = await load();
  assert.equal(decode(gbk('收款人：周测试 600.00\r\n金额')), '收款人：周测试 600.00\r\n金额');
  assert.equal(decode(Buffer.concat([Buffer.from('收款人：周测试\n'), gbk('金额：张三')])), '收款人：周测试\n金额：张三');
  assert.equal(decode(Buffer.concat([Buffer.from('收款人周测试 '), gbk('金额')])), '收款人周测试 金额');
  assert.equal(decode(Buffer.from('\ufeff周测试', 'utf16le')), '周测试');
  assert.equal(decode(Buffer.from('plain text')), 'plain text');
});

test('a command read while it is running gives the same text as one read at its end, wherever it is cut', async () => {
  const {readable} = await load();
  for (const whole of [gbk('收款人：周测试 600元\n北京测试公司，李璐虹。\n600元'), Buffer.from('收款人：周测试 600元\n北京测试公司，李璐虹。\n600元')])
    for (let cut = 0; cut <= whole.length; cut++) {
      let seen = whole.subarray(0, cut), end;
      const reader = {snapshot:() => ({bytes:seen, totalBytes:seen.length}),
        readFrom:from => ({text:seen.subarray(from).toString('utf8'), nextOffset:seen.length, lossy:false})};
      const {stdout} = readable({done:new Promise(r => { end = r; }), collected:{stdout:reader}}).collected;
      const first = stdout.readFrom(0);
      seen = whole; end(); await null; await null;
      assert.equal(first.text + stdout.readFrom(first.nextOffset).text, '收款人：周测试 600元\n北京测试公司，李璐虹。\n600元', String(cut));
    }
});

test('names are never changed: rare characters, every ending, both encodings, cut anywhere', async () => {
  const {decode, mark} = await load();
  const given = [...'璐璇瑾淇婧琪昊宇轩涵虹鸿洪峰锋凤光歌磊鑫森淼垚赟翀翾懿伟芳娜敏静丽强军洋勇艳杰娟涛明超秀霞平刚桂英'];
  const wrong = [];
  for (const a of given) for (const b of given) for (const end of ['', '，', '。', '？', '?', '、', '：', '收款', ' 600元']) {
    const text = '李' + a + b + end;
    if (mark(text).text !== text || mark(text).notes.length) wrong.push('mark ' + text);
    if (decode(gbk(text)) !== text) wrong.push('gbk ' + text);
    if (decode(gbk('收款人：' + text + '\n')) !== '收款人：' + text + '\n') wrong.push('line ' + text);
  }
  for (const a of given) for (const b of given) {
    const text = '周' + a + b, bytes = Buffer.from(text);
    for (const cut of [1, 2]) if (decode(bytes.subarray(0, bytes.length - cut)) !== '周' + a + '\ufffd') wrong.push('cut ' + text);
  }
  assert.deepEqual(wrong.slice(0, 5), []);
});

test('long output takes no noticeable time', async () => {
  const {decode, mark} = await load();
  const start = performance.now();
  for (const text of ['かな', '璐虹', '鍛ㄦ祴璇', 'Привет', 'ÖÜ²âÊÔ', '\ufffd', 'a\ufffd', '×', '周测试，', '锟斤拷'].map(t => t.repeat(64000 / t.length))) {
    mark(text); decode(Buffer.from(text)); decode(gbk(text.replace(/[^\u4e00-\u9fff]/g, '')));
  }
  assert.ok(performance.now() - start < 8000, String(performance.now() - start));
});

test('Windows PowerShell 5.1 writes files that the file tools can read', async () => {
  const {utf8Files} = await load();
  const argv = ['C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe', '-Command', '[Console]::OutputEncoding = x; dir'];
  assert.match(utf8Files(argv)[2], /^\$PSDefaultParameterValues.*\[Console\]::OutputEncoding = x; dir$/);
  assert.deepEqual(utf8Files(['pwsh.exe', '-Command', argv[2]]), ['pwsh.exe', '-Command', argv[2]]);
});

test('damaged text is named as damaged, and no other text is touched', async () => {
  const {mark, DAMAGED} = await load();
  const broken = mark(gbk('收款人：周测试 600.00').toString('utf8'));
  assert.ok(broken.lost && broken.text.includes(DAMAGED) && broken.text.includes('600.00') && !broken.text.includes('\ufffd'));
  assert.match(broken.notes.join(), /不得猜测/);
  assert.match(mark(gbk('共12笔，5元').toString('utf8')).text, /12.*5/s);
  // Read in the wrong encoding: said so, and left as it is.
  for (const text of [new TextDecoder('gbk').decode(Buffer.from('收款人周测试收款')), gbk('收款人周测试').toString('latin1')]) {
    assert.equal(mark(text).text, text);
    assert.match(mark(text).notes.join(), /用错了编码/);
  }
  assert.ok(mark('收款人：???').text.includes(DAMAGED));
  assert.equal(mark('收款人：???', false).lost, 0);
  assert.equal(mark("UnicodeEncodeError: 'gbk' codec can't encode character").notes.length, 1);
  for (const same of ['李璐转账给王瑾 8,600.00 元', '李璐虹，收款', '王婧虹。', '张昊洪、', '××××年××月', '账号××××1234', '目录········3', '°°°° ±±±±', 'const a = b ?? c;',
    'https://x.test/?a=??', 'café déjà vu', 'Привет, мир', '真的吗 ??', '收款人：周测试？？是吗', '①②③ ￥600', 'except UnicodeDecodeError:'])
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
  assert.deepEqual(missing('张三收到 8,600.00 元，由上海测试贸易有限公司付给李四。').sort(), ['李四', '上海测试贸易有限公司', '张三'].sort());
  assert.deepEqual(missing('金额 9,600.00 元，编号 20260305002。'), ['9,600.00 元', '20260305002']);
  assert.match(note(receipt, '收款人是张三。'), /不能确认.*张三/s);
  assert.equal(note(receipt, '收款人是周测试。'), '');
  // Its own words printed by its own command confirm nothing.
  const echoed = [user('读一下 收据.pdf'), ...used('pwsh', {command:"echo '收款人 张三 9600.00'"}, '收款人 张三 9600.00')];
  assert.deepEqual(unconfirmed(echoed, '收款人：张三，9,600.00 元').missing.sort(), ['9,600.00 元', '张三'].sort());
  // A name the person asked about is not thereby in the file.
  const asked = [user('收款人是张三吗？'), ...receipt.slice(1)];
  assert.deepEqual(unconfirmed(asked, '收款人：张三。').missing, ['张三']);
  assert.deepEqual(unconfirmed([user('写一份收据，收款人赵六，700.00 元'), ...used('pwsh', {command:'python make.py'}, '已保存')], '已写好，收款人：赵六，700.00 元。').missing, []);
  assert.match(note([user('读'), ...used('pwsh', {}, '收款人：' + DAMAGED)], '已成功读取文件。'), /已损坏/);
  assert.equal(note([user('读'), ...used('pwsh', {}, '收款人：' + DAMAGED)], '收款人处文字损坏，无法读取。'), '');
  // No file was read, or only the books were: nothing to hold the answer to.
  assert.equal(unconfirmed([user('你好')], '张三收到 9,600.00 元。'), null);
  assert.equal(unconfirmed([user('查'), ...used('mcp__fundstrace__case_flow', {}, 'x')], '张三收到 9,600.00 元。'), null);
});

test('what the review found passes no more, and correct answers are left alone', async () => {
  const {unconfirmed, note, DAMAGED} = await load();
  const file = text => [user('读一下 收据.pdf'), ...used('pwsh', {command:'python read.py'}, text)];
  const source = file('收据\n收款人：周测试\n经办人 李\n明细 李建国\n地址：北京市朝阳区建设路 1 号\n今收到北京测试贸易有限公司 86 万元\n数量 单价\n12 345.00');
  const missing = (said, from = source) => unconfirmed(from, said).missing;
  for (const [said, wrong] of [['收款人：何伟', '何伟'], ['付款方：江苏假造贸易有限公司', '江苏假造贸易有限公司'], ['由假造信息科技有限公司支付', '假造信息科技有限公司'], ['收款人 张三', '张三'],
    ['- **收款人** 张三', '张三'], ['收款人张三', '张三'], ['开户行：北京银行', '北京银行'], ['北京测试医院', '北京测试医院'], ['建设银行', '建设银行'], ['86.00 元', '86.00 元'],
    ['人民币玖仟陆佰元整', '玖仟陆佰元'], ['收款人：李建', '李建'], ['收款人：李明', '李明'], ['12,345.00 元', '12,345.00 元']]) assert.deepEqual(missing(said), [wrong], said);
  for (const said of ['收款人: 见上表', '联系人：缺失', '付款方：个人', '共 86 万元，即 860,000.00 元', '约 86.0 万元', '收款人：李建国', '不是张三，是周测试。', '第 2 页有 12 行', '付款方是北京测试公司']) assert.deepEqual(missing(said), [], said);
  assert.deepEqual(missing('合计 86.5 万元', file('单位：万元\n合计 86.5')), []);
  assert.deepEqual(missing('电话 138-0013-8000', file('电话：138 0013 8000')), []);
  // Asked about is not confirmed.
  const asked = [user('付款方是假造贸易有限公司，金额是 9600 元，对吗？'), ...source.slice(1)];
  assert.deepEqual(missing('对，金额 9,600 元，由假造贸易有限公司支付', asked), ['9,600 元', '假造贸易有限公司']);
  // Damage cannot be denied away, and a clean second reading ends it.
  const bad = [user('读'), ...used('pwsh', {command:'a'}, '【程序检查】x\n收款人：' + DAMAGED + ' 600.00')];
  for (const said of ['文件没有损坏，已成功读取', '没有乱码，内容完整']) assert.match(note(bad, said), /已损坏/, said);
  assert.equal(note([...bad, ...used('pwsh', {command:'b'}, '收款人：周测试 600.00 元')], '收款人是周测试，600.00 元。'), '');
  assert.match(note([...bad, ...used('pwsh', {command:'dir'}, '收据.pdf 说明.txt')], '已读完。'), /已损坏/);
  // Its own parameters are no echo, its own words are.
  assert.deepEqual(missing('600.00 元', [user('读'), ...used('pwsh', {command:'print(text[:600])'}, '金额 600.00 元')]), []);
  assert.deepEqual(missing('收款人：张三', [user('读'), ...used('write', {text:'收款人：张三\n金额'}, 'ok'), ...used('read', {path:'a.txt'}, '收款人：张三\n金额')]), ['张三']);
  // The file guard's words, and work on code, are no answer about a file.
  assert.equal(note(source, '已改好。\n\n**程序核对**：收据（保存前-48213099a7c1）.xlsx'), '');
  assert.equal(note([user('写个脚本'), ...used('write', {text:'x'}, 'ok')], '超过 1024 KB 时，默认端口 808080'), '');
  assert.equal(note([user('看代码'), ...used('read', {file_path:'a/server.py'}, 'PORT=5000')], 'HTTP 404，端口 500000'), '');
  assert.deepEqual(missing('返回 HTTP 404，端口 8080，Python 3.10 以上，占 12.5%'), []);
});
