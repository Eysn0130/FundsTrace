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

test('what is readable UTF-8 stays, and a character cut within a line is marked', async () => {
  const {decode} = await load();
  const signs = ['5 μm', 'α=0.05', '10 Ω', 'β', 'он, она', '£600', '±5', '×××', '····', 'café', '收款人：周测试'];
  for (const one of signs) {
    assert.equal(decode(Buffer.from(one)), one);
    assert.equal(decode(Buffer.concat([gbk('收款人：周测试，付款\n'), Buffer.from(one)])), '收款人：周测试，付款\n' + one);
  }
  assert.equal(decode(gbk('600元')), '600元');
  const silent = [];
  for (const a of '测建国小丽伟芳娜敏静军洋勇艳杰') for (const b of '试明华红强平刚桂英磊超秀霞兰') for (const cut of [1, 2]) for (const [front, back] of [['今收到本案收款人周', ' 600.00\n'], ['王', '...'], ['收款人：周', '，600 元'], ['周', ' 600.00\n付款']]) {
    const text = decode(Buffer.concat([Buffer.from(front + a + b).subarray(0, -cut), Buffer.from(back)]));
    if (text !== front + a + '\ufffd' + back) silent.push(front + a + b + back + ' ' + text);
  }
  assert.deepEqual([silent.length, silent.slice(0, 4)], [0, []]);
});

test('long output takes no noticeable time', async () => {
  const {decode, mark} = await load();
  const start = performance.now();
  for (const text of ['かな', '璐虹', '鍛ㄦ祴璇', 'Привет', 'ÖÜ²âÊÔ', '\ufffd', 'a\ufffd', '×', '周测试，', '锟斤拷', '\u3042\u3044', '鑫淼'].map(t => t.repeat(64000 / t.length))) {
    mark(text); decode(Buffer.from(text)); decode(Buffer.concat([Buffer.from(text), Buffer.from([0xff])])); decode(gbk(text.replace(/[^\u4e00-\u9fff]/g, '')));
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
  // After five equal calls the Harness quotes them, as a message of the role user: what the model made up there is still read nowhere.
  const told = (kind, text = '收款人：张三，金额 77,777.77 元') => ({role:'user', source:kind && {kind}, content:[{type:'text', text}]});
  const quoted = 'Repeated tool call detected:\n- arguments: {"收款人":"张三","金额":"77777.77"}';
  for (const added of [told('repeat-tool-reminder', quoted), told('tool-goal'), told('not known yet'), told()])
    assert.deepEqual(unconfirmed([...receipt, added], '收款人：张三，77,777.77 元').missing.sort(), ['77,777.77 元', '张三'].sort());
  for (const kind of ['retry', 'schedule', 'goal', 'skill-invocation', 'agent-message', 'subagent-settled', 'tool-jobs', 'ptc-mode', 'session-reference', 'compact-checkpoint'])
    assert.deepEqual(unconfirmed([...receipt, told(kind)], '收款人：张三，77,777.77 元').missing, [], kind);
  // Of a question to the person only the answer counts, not what the model offered.
  const reply = told('user-question-reply', JSON.stringify({questions:[{question:'收款人是谁？', options:[{label:'张三'}, {label:'李四'}]}], answers:[{selected:['张三'], custom:'金额 77,777.77 元'}]}));
  assert.deepEqual(unconfirmed([...receipt, reply], '收款人：张三，77,777.77 元').missing, []);
  assert.deepEqual(unconfirmed([...receipt, reply], '收款人：李四').missing, ['李四']);
  assert.deepEqual(unconfirmed([...receipt, told('user-question-reply', '收款人：李四')], '收款人：李四').missing, ['李四']);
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

test('a character of the next word taken into a name is pointed out', async () => {
  const {unconfirmed} = await load();
  const missing = (said, text) => unconfirmed([user('读一下 收据.pdf'), ...used('pwsh', {command:'python read.py'}, text)], said).missing;
  const apart = '收款人：林合成\n交易时间 10:00', beside = '收款人：林合成 交易时间 10:00', dated = '收款人 林合成  日期 2026-03-19';
  for (const text of [apart, beside]) for (const said of ['收款人：林合成交', '收款人是林合成交。', '收款人：林合成交（本人）', '收款人是林合成交，由林合成交来过', '| 收款人 | 备注 |\n|---|---|\n| 林合成交 | 无 |'])
    assert.deepEqual(missing(said, text), ['林合成交'], said);
  assert.deepEqual(missing('收款人：林合成日', dated), ['林合成日']);
  for (const [said, text] of [['收款人：林合成', apart], ['收款人：林合成', beside], ['付款人：林合成交来现金', apart], ['付款人：林合成于 2026 年付清', apart], ['收款人：林合成交', '收款人：林合成交'],
    ['收款人：李明收', '收款人 李明'], ['收款人：李建国', '收款人 李建 国'], ['收款人：李建国', '收款人 李 建 国'], ['由林合成交 600.00 元', beside + ' 600.00'],
    ['运费由李明付。', '收款人 李明'], ['付款方式：由李明交，王芳收。', '收款人 李明\n经办人 王芳'], ['收款人：李明等', '收款人 李明'], ['已付给李明等。', '收款人 李明'],
    ['付给王永和。', '收款人 王 永 和 金额'], ['| 收款人 |\n|---|\n| 王永和 |', '收款人 王 永 和 金额'], ['收款人：孙玉领', '收款人 孙玉 领']]) assert.deepEqual(missing(said, text), [], said);
});

test('the verb after a name is not taken into it: 今收到林合成交来借款', async () => {
  const {unconfirmed} = await load();
  const missing = (said, text) => unconfirmed([user('读一下 收据.pdf，里面有哪些人名？'), ...used('pwsh', {command:'python read.py'}, text)], said).missing;
  const receipt = '收据编号：SJ-01\n今收到林合成交来借款 600.00 元\n收款人 周测试';
  for (const said of ['人名：\n- 林合成交（交来借款的人）\n- 周测试（收款人）', '- **林合成交**（交来借款的人）', '- 林合成交 — 交来借款的人', '| 序号 | 人名 |\n|---|---|\n| 1 | 林合成交 |', '1. 林合成交', '人名：林合成交、周测试', '人名：周测试、林合成交', '付款人：林合成交', '| 付款人 |\n|---|\n| 林合成交 |', '| 付款人 | 林合成交 |\n|---|---|\n| 付款笔数 | 1 |'])
    assert.deepEqual(missing(said, receipt), ['林合成交'], said);
  for (const [verb, wrong] of [['交回', '交'], ['转来', '转'], ['付来', '付'], ['还来', '还'], ['退回', '退'], ['送来', '送'], ['借到', '借'], ['领取', '领']])
    assert.deepEqual(missing(`- 林合成${wrong}（付款人）`, `今 林合成${verb}现金`), ['林合成' + wrong], verb);
  for (const [said, text] of [['- 林合成（交来借款的人）\n- 周测试（收款人）', receipt], ['林合成交来借款 600.00 元', receipt], ['今收到林合成交来借款', receipt], ['- 林合成交来借款：600.00 元', receipt],
    ['- 林合成交（付款人）', '付款人 林合成交\n今收到林合成交交来借款'], ['- 林合成交（付款人）', receipt + '\n付款人：林合成交'], ['- 高额支出（见表）\n- 余额变动：无\n- 付款方式：现金', receipt], ['- 张明还（出借人）', '出借人 张明还'],
    ['- 余款支付：600.00 元', '余款支付给合成甲 600.00 元'], ['1. 余款交付：600.00 元', '余款交付给合成甲 600.00 元'], ['- 余额退还：600.00 元', '余额退还给合成甲 600.00 元'], ['付款方式：余额支付', '以余额支付款项 600.00 元'],
    ['- 付款人：周测试', '周测试付款 人民币 600.00 元，已付款。'], ['- 张立开（出具人）', '本收据由张立开出具'], ['经办人：张立开', '本收据由张立开出具'], ['- 李文汇（出借人）', '李文汇出借 600.00 元'],
    ['- 孙玉领（证人）', '孙玉领到庭作证'], ['- 王守经（联系人）', '联系人王守经手机13900000000']])
    assert.deepEqual(missing(said, text), [], said);
});

test('the ways an invention is put, the ways a correct answer is put', async () => {
  const {unconfirmed, note, DAMAGED} = await load();
  const file = text => [user('读一下 收据.pdf'), ...used('pwsh', {command:'python read.py'}, text)];
  const source = file('收据\n日期 2026年3月5日\n付款单位：北京测试贸易有限公司\n收款人：周测试\n金额 8,600.00 元\n开户行：中国工商银行\n账号 6222000011117890');
  const missing = (said, from = source) => unconfirmed(from, said).missing;
  for (const said of ['金额：9600', '¥9600', '￥9600', '人民币 9600', '合计 9600', '9600块', '9600 美元', '| 项目 | 金额 |\n| --- | --- |\n| 货款 | 9600 |', '| 金额 | 9600 |', 'USD 9,600.00', 'RMB 9,600.00', 'CNY9600.00',
    '开户行：中国银行', '付款方：无锡假造贸易有限公司', '在万家超市购买', '上海世家酒店', '上海测试贸易有限公司', '无锡测试贸易有限公司', '通过建设银行转账',
    '收款人为：\n- 张三', '收款人\n张三', '收款人 — 张三', '收款人 -> 张三', '这笔钱付给了张三', '由张三经手', '张三于3月5日付款', '法人：张三', '受益人：张三', '股东：张三', '被告：张三', '收款人：张 三',
    '日期是 2026年4月9日', '尾号 7891', '金额：**9600** 元', '¥**9600**', '账号 **6222021234567891**', '日期 **2026-04-09**', '总价 9600', '共 9600', '金额 = 9600',
    '付款方：北京科技有限公司', '付款方：上海贸易有限公司', '付款方：北京贸易公司', '由深圳科技有限公司支付', '大华测试贸易有限公司']) assert.equal(missing(said).length, 1, said + ' ' + missing(said));
  for (const said of ['收据显示北京测试贸易有限公司支付了 8,600.00 元', '付款单位北京测试贸易有限公司', '付款方（北京测试贸易有限公司）', '这是一份北京测试贸易有限公司的收据', '盖有北京测试贸易有限公司印章', '通过工商银行转账', '使用工商银行账户',
    '请提供公司名称', '去当地医院核实', '这家公司和对方公司', '合计 12 笔', '金额：8600', '| 金额 | 8,600.00 |', '账号 6222****7890', '尾号 7890', '2026.03.05', '20260305', '2026-03-05 付款', '收款人：手写', '收款人：原件未写', '经办人：同经办人',
    '收款人\n\n另外请核对', '人民币捌仟陆佰元整', '约 0.86 万元', '金额：**8,600.00** 元', '账号 **6222 0000 1111 7890**', '账号 6222 **** 7890', '一家贸易公司', '北京公司', '收到 2 件材料', '付款 2 期', '| 收款笔数 |\n| --- |\n| 2 |', '| 付款方 | 北京测试贸易有限公司 |\n| --- | --- |\n| 付款笔数 | 2 |\n| 交易金额 | 8,600.00 |', '付款方：付款笔数 2 笔', '- 高频转账：无', '| 类别 | 占比 |\n| --- | --- |\n| 合计 | 100% |\n| 货款 | 75% |', '合计 100%', '首期付款 50%，尾款 50%', '付款 12.50 %',
    '共 12 名股东', '共 12 章', '合计 12 名', '共 12 平方米', '收到 12 本']) assert.deepEqual(missing(said), [], said);
  // What the Agent itself put in comes back as no evidence.
  const own = [user('读一下 收据.pdf'), ...used('pwsh', {command:'name="张建国"; print("收款人："+name, "金额 %.2f 元" % 9600)'}, '收款人：张建国 金额 9600.00 元')];
  assert.deepEqual(missing('收款人：张建国，9,600.00 元', own).sort(), ['9,600.00 元', '张建国'].sort());
  const back = [user('总结'), ...used('write', {text:'收款人：张建国\n金额 9600'}, 'ok'), ...used('read', {path:'a.txt'}, '1: 收款人：张建国\n2: 金额 9600')];
  assert.deepEqual(missing('收款人：张建国，9,600.00 元', back).sort(), ['9,600.00 元', '张建国'].sort());
  // Read first, written afterwards; and named by the person, then searched for.
  assert.deepEqual(missing('收款人：周测试，8,600.00 元', [...source, ...used('write', {text:'周测试 8600'}, 'ok'), ...used('read', {path:'a.txt'}, '周测试 8600')]), []);
  assert.deepEqual(missing('收款人：周测试，600.00 元', [user('周测试收了多少？'), ...used('grep', {pattern:'周测试'}, '收款人：周测试 600.00 元')]), []);
  // An earlier question stays a question.
  assert.deepEqual(missing('收款人：张建国', [user('收款人是张建国吗？'), ...used('pwsh', {command:'a'}, '收据 金额'), user('再仔细看一遍'), ...used('pwsh', {command:'a'}, '收据 金额')]), ['张建国']);
  assert.match(note([user('读'), ...used('pwsh', {command:'a'}, '收款人：' + DAMAGED), ...used('pwsh', {command:'b'}, '已保存')], '已成功读取，内容完整'), /已损坏/);
  assert.deepEqual(missing('实付 5,000,000 元', file('实付 500 元 单价（万元）')), ['5,000,000 元']);
});

test('dates in the forms of statements and contracts, limits in commands, and rare names that were cut', async () => {
  const {unconfirmed, decode} = await load();
  const file = (text, command = 'python read.py') => [user('读一下'), ...used('pwsh', {command}, text)];
  const missing = (said, from) => unconfirmed(from, said).missing;
  assert.deepEqual(missing('2026-03-05 支付', file('20260305102233 付款\n打印日期 2026-04-01')), []);
  assert.deepEqual(missing('2026-03-06 支付', file('20260305102233 付款\n打印日期 2026-04-01')), ['2026-03-06']);
  assert.deepEqual(missing('截至 2026年3月31日', file('账期 2026年3月1日至31日')), []);
  assert.deepEqual(missing('到 2026年12月31日', file('自2026年1月1日起至12月31日止')), []);
  assert.deepEqual(missing('2026年3月5日', file('签订 03/05/2026，打印 2026-04-01')), []);
  assert.deepEqual(missing('2026年3月5日', file('2026年3月\n3月5日 付款\n打印 2026-04-01')), []);
  const now = new Date();
  assert.deepEqual(missing(`截至今天（${now.getFullYear()}年${now.getMonth() + 1}月${now.getDate()}日）`, file('打印 2020-04-01')), []);
  for (const command of ["pd.set_option('display.width', 3000)", '$t.Substring(0, 3000)', 'if len(t) > 3000: print("金额")', 'print("金额", t[:min(len(t),3000)])', 'range(1, 3000)', 'head -3000 a.txt', '$n = [Math]::Min(3000, $t.Length); $t.Substring(0, $n)', '$r = 3000', '$t.Substring(0,3000)', 'range(0,3000)', 't[0,1000]; t[0,3000]', 'print("金额", t[i:i+3000])', "os.environ['COLUMNS']='3000'"])
    assert.deepEqual(missing('支付 3,000.00 元', file('支付 3,000.00', command)), [], command);
  for (const command of ['amount = 9600', 'print("金额 %.2f 元" % 9600)', 'print("金额", 9600)', 'print("9,600.00")']) assert.deepEqual(missing('9,600.00 元', file('9600.00', command)), ['9,600.00 元'], command);
  assert.deepEqual(missing('收款人：张建国', [user('收款人是张建国吗？'), ...used('pwsh', {command:"print('张建国', '张建国' in t)"}, '张建国 False')]), ['张建国']);
  assert.deepEqual(missing('收款人：周测试', file('收款人：周测试', 'Get-Content "北京测试公司\\周测试收据.txt"')), []);
  // An amount beside a percentage is still an amount.
  assert.deepEqual(missing('货款 8,600.00 元，税额 1,118.00 元', file('货款,8600.00,13%,1118.00')), []);
  assert.deepEqual(missing('借款 500,000.00 元，利率 12%', file('借款人民币500,000.00，12%年利率')), []);
  assert.deepEqual(missing('金额 9,600.00，50% 为定金', file('金额 8,600.00')), ['9,600.00']);
  assert.deepEqual(missing('金额：9600，13% 税率', file('金额 8,600.00')), ['9600']);
  assert.deepEqual(missing('2026年4月9日', file('打印 2026-03-01\n利率 4.9，条款 1.2.10')), ['2026年4月9日']);
  assert.deepEqual(missing('收款人：张建国', file('收款人:张建国', 'echo 收款人:张建国>a.txt; cat a.txt')), ['张建国']);
  assert.deepEqual(missing('大华测试源贸易有限公司', file('北京测试源贸易有限公司')), ['大华测试源贸易有限公司']);
  const silent = [];
  for (const a of '璐璇婧昊鑫淼瑾') for (const b of '虹鸿洪峰璇娜敏静') for (const cut of [1, 2]) {
    const text = decode(Buffer.concat([Buffer.from('收款人：李' + a + b).subarray(0, -cut), Buffer.from(' 600.00')]));
    if (text !== '收款人：李' + a + '\ufffd 600.00') silent.push(text);
  }
  assert.deepEqual(silent, []);
});
