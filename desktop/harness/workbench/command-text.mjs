// Text that the Agent's commands print: written and read in one encoding, damage named as damage,
// and an answer about a file held to the text that was really read. No upstream file is changed.
const prefix = 'mcp__fundstrace__';

// Python writes the system code page (GBK on a Chinese Windows) unless it is told otherwise.
export const commandEnv = {PYTHONUTF8:'1', PYTHONIOENCODING:'utf-8'};
export const DAMAGED = '〔文字损坏，无法读取〕';
export const TITLE = '**未能核对的内容**';

const strict = new TextDecoder('utf-8', {fatal:true}), chinese = new TextDecoder('gb18030', {fatal:true});
const attempt = (decoder, bytes) => { try { return decoder.decode(bytes); } catch { return null; } };

// ---- Reading bytes -------------------------------------------------------
// The characters in everyday use, by their GBK codes.
let codes;
function bytesOf(char) {
  if (!codes) {
    codes = new Map();
    const gbk = new TextDecoder('gbk');
    for (let a = 0x81; a <= 0xfe; a++) for (let b = 0x40; b <= 0xfe; b++) {
      if (b === 0x7f) continue;
      const c = gbk.decode(Uint8Array.of(a, b));
      if (c.length === 1 && c !== '\ufffd' && !codes.has(c)) codes.set(c, [a, b]);
    }
  }
  return codes.get(char);
}
const everyday = c => { const b = bytesOf(c); return !!b && b[0] >= 0xb0 && b[0] <= 0xd7 && b[1] >= 0xa1; };
const wide = (bytes, i) => bytes[i] >= 0xe3 && bytes[i] <= 0xe9 && (bytes[i+1] & 0xc0) === 0x80 && (bytes[i+2] & 0xc0) === 0x80;
// How many bytes at the end are only the first part of a UTF-8 character.
function unfinished(bytes) {
  for (let back = 1; back <= Math.min(3, bytes.length); back++) {
    const b = bytes[bytes.length - back];
    if ((b & 0xc0) === 0x80) continue;
    return b >= 0xc2 && b <= 0xf4 && back < (b >= 0xf0 ? 4 : b >= 0xe0 ? 3 : 2) ? back : 0;
  }
  return 0;
}
const loose = new TextDecoder();
// "元" in GBK is a valid UTF-8 letter of no language in use here: "600Ԫ".
const odd = text => /[\u0250-\u07ff]/.test(text) && !/[\u0800-\uffff]/.test(text);
function line(bytes, gbk) {
  const text = attempt(strict, bytes);
  if (text !== null) {
    if (!/[\u0080-\u07ff]/.test(text) || /[\u0800-\uffff]/.test(text) || !gbk && !odd(text)) return text;
    const other = attempt(chinese, bytes);
    return other !== null && [...other].every(c => c < '\x80' || everyday(c) || gbk && c !== '\ufffd') ? other : text;
  }
  // UTF-8 that was cut off within its last character: that one is damaged, the rest is as written.
  const cut = unfinished(bytes);
  if (cut) {
    const whole = attempt(strict, bytes.subarray(0, bytes.length - cut));
    if (whole !== null && /[\u0800-\uffff]/.test(whole)) return whole + '\ufffd';
  }
  // Both encodings within the line. Four UTF-8 characters in everyday use, in a row, are not GBK by chance.
  let out = '', from = 0, mixed = false;
  const flush = to => { if (to > from) { const part = bytes.subarray(from, to); out += attempt(strict, part) ?? attempt(chinese, part) ?? loose.decode(part); } };
  for (let i = 0; i < bytes.length;) {
    let end = i;
    while (wide(bytes, end)) end += 3;
    if (end - i >= 12 && [...loose.decode(bytes.subarray(i, end))].filter(everyday).length * 3 >= (end - i) / 3 * 2) {
      flush(i); from = i; flush(end); from = i = end; mixed = true;
    } else i += bytes[i] > 0x80 && i + 1 < bytes.length ? 2 : 1;
  }
  if (mixed) { flush(bytes.length); return out; }
  return attempt(chinese, bytes) ?? loose.decode(bytes);
}
// One output can hold lines of both encodings: a program that writes UTF-8 and one that still writes GBK.
export function decode(bytes) {
  if (bytes[0] === 0xff && bytes[1] === 0xfe) return new TextDecoder('utf-16le').decode(bytes);
  const text = attempt(strict, bytes);
  if (text !== null && !/[\u0250-\u07ff]/.test(text)) return text;
  const lines = [];
  for (let from = 0; from <= bytes.length;) {
    const end = bytes.indexOf(10, from);
    lines.push(bytes.subarray(from, end < 0 ? bytes.length : end));
    if (end < 0) break;
    from = end + 1;
  }
  const gbk = lines.some(l => attempt(strict, l) === null && !unfinished(l) && attempt(chinese, l) !== null);
  return lines.map(l => line(l, gbk)).join('\n');
}
const HOLD = 65536;
// The collector keeps the bytes; only the way they become text is replaced, on the handle a command returns.
export function readable(handle) {
  let ended = false;
  const over = () => { ended = true; };
  handle.done.then(over, over);
  for (const reader of Object.values(handle.collected ?? {})) {
    if (typeof reader?.snapshot !== 'function') continue;
    const original = reader.readFrom.bind(reader);
    reader.readFrom = from => {
      const read = original(from);
      if (!/[^\x00-\x7f]/.test(read.text)) return read;
      const {bytes, totalBytes} = reader.snapshot(), start = totalBytes - bytes.length;
      let part = bytes.subarray(Math.max(0, from - start)), held = 0;
      if (!ended) {
        // Which encoding a line is in shows only when all of it is there.
        held = part.length - part.lastIndexOf(10) - 1;
        if (held > HOLD) held = 0;
        part = part.subarray(0, part.length - held);
      }
      // A window that lost its beginning starts within a line, perhaps within a character.
      let head = '';
      if (read.lossy) {
        const end = part.indexOf(10), first = part.subarray(0, end < 0 ? part.length : end);
        let skip = 0;
        while (skip < 3 && (first[skip] & 0xc0) === 0x80) skip++;
        const rest = skip && attempt(strict, first.subarray(skip));
        if (rest && /[\u0800-\uffff]/.test(rest)) { head = '\ufffd'; part = part.subarray(skip); }
      }
      return {...read, text:head + decode(part), nextOffset:totalBytes - held};
    };
  }
  return handle;
}
// Windows PowerShell 5.1 writes files in the system code page or UTF-16; the Agent's file tools read UTF-8.
const FILES = "$PSDefaultParameterValues['Out-File:Encoding']='utf8'; $PSDefaultParameterValues['Set-Content:Encoding']='utf8'; " +
  "$PSDefaultParameterValues['Add-Content:Encoding']='utf8'; $PSDefaultParameterValues['Export-Csv:Encoding']='utf8'; ";
export function utf8Files(argv) {
  if (!argv.some(a => /(^|[\\/])powershell\.exe$/i.test(a))) return argv;
  return argv.map(a => a.startsWith('[Console]::OutputEncoding') ? FILES + a : a);
}

// ---- Damaged text --------------------------------------------------------
// Text read in the wrong encoding is only pointed out. Putting it right here could turn a rare name into another one.
function misread(text) {
  for (const [run] of text.matchAll(/[\u4e00-\u9fff\u3000-\u33ff\ue000-\uf8ff\u20ac\uff00-\uffef]{6,400}/g)) {
    const bytes = [];
    for (const c of run) { const pair = bytesOf(c); if (!pair) break; bytes.push(...pair); }
    const whole = Uint8Array.from(bytes), one = attempt(strict, whole.subarray(0, whole.length - unfinished(whole)));
    if (one && one.length >= 4 && [...one].every(c => everyday(c) || /[\x20-\x7e，。、：；（）]/.test(c)) && [...run].filter(everyday).length * 2 < run.length) return true;
  }
  for (const [run] of text.matchAll(/[\u00a1-\u00ff]{6,400}/g)) {
    const one = (run.match(/[À-ÿ]/g) ?? []).length * 2 >= run.length && new Set(run).size >= 4 && attempt(chinese, Uint8Array.from(run, c => c.charCodeAt(0)));
    if (one && [...one].every(everyday)) return true;
  }
  return false;
}
export function mark(text, command = true) {
  let lost = 0;
  const gone = () => { lost++; return DAMAGED; };
  // What stands between two lost bytes may belong to them. A digit or a point never does.
  text = text.replace(/[\u0080-\u07ff]{0,4}\ufffd(?:[@-{}~\u0080-\u07ff]{0,2}\ufffd)*[\u0080-\u07ff]{0,4}/g, gone)
    .replace(/(?:锟斤拷){1,50}|烫烫烫|屯屯屯/g, gone);
  // A program that cannot write a character writes "?" for it: the whole of a value, and not in code.
  if (command) text = text.split('\n').map(l => /[;{}]|=>|https?:/.test(l) ? l
    : l.replace(/([:：|\t]\s*)\?{2,}(?=\s*(?:$|[\t|,，]))/g, (_, before) => before + gone())).join('\n');
  const failed = command && /^\s*(?:\w+\.)*Unicode(?:Encode|Decode)Error: /m.test(text), wrong = misread(text);
  const notes = [];
  if (lost) notes.push(`有 ${lost} 处文字在读取时损坏，已标为${DAMAGED}。损坏处原来写的是什么无从得知：不得猜测或补写，须如实告诉用户，并换一种方式重新读取原文件。`);
  if (failed) notes.push('命令因文字编码出错，写出的文件或输出不完整：不得当作已读完，须指明正确的编码（utf-8 或 gb18030）重新读取。');
  if (wrong) notes.push('有的文字用错了编码，显示的不是原文：不得据此推断，须指明正确的编码（utf-8 或 gb18030）重新读取。');
  return {text, lost, notes, bad:!!(lost || failed || wrong)};
}

// ---- What an answer may say about a file ---------------------------------
const plain = text => text.normalize('NFKC').replace(/[*_`~#]/g, '');
const UNITS = {千:3, 万:4, 亿:8};
function number(digits, unit) {
  let [whole, part = ''] = digits.replace(/,/g, '').split('.');
  const move = UNITS[unit] ?? 0;
  part = part.padEnd(move, '0');
  whole = (whole + part.slice(0, move)).replace(/^0+(?=\d)/, '');
  part = part.slice(move).replace(/0+$/, '');
  return whole + (part ? '.' + part : '');
}
const CAPITAL = {零:0,'〇':0,壹:1,贰:2,叁:3,肆:4,伍:5,陆:6,柒:7,捌:8,玖:9,一:1,二:2,两:2,三:3,四:4,五:5,六:6,七:7,八:8,九:9};
function capital(text) {
  let total = 0, section = 0, digit = 0, cents = 0;
  for (const c of text) {
    if (c in CAPITAL) digit = CAPITAL[c];
    else if ('拾十佰百仟千'.includes(c)) { section += (digit || 1) * {拾:10,十:10,佰:100,百:100,仟:1000,千:1000}[c]; digit = 0; }
    else if (c === '万' || c === '亿') { total = (total + section + digit) * (c === '万' ? 1e4 : 1e8); section = digit = 0; }
    else if ('元圆'.includes(c)) { total += section + digit; section = digit = 0; }
    else if (c === '角') { cents += digit * 10; digit = 0; }
    else if (c === '分') { cents += digit; digit = 0; }
  }
  return number((total + section + digit) + '.' + String(cents).padStart(2, '0'));
}
const WORDED = /[零〇壹贰叁肆伍陆柒捌玖一二两三四五六七八九拾十佰百仟千万亿]{1,30}[元圆](?:[零壹贰叁肆伍陆柒捌玖一二三四五六七八九]角)?零?(?:[壹贰叁肆伍陆柒捌玖一二三四五六七八九]分)?/g;
const NUMBER = /(?<![A-Za-z\d.])(\d[\d,]*(?:\.\d+)?)(?:\s*([千万亿])(?!分))?(\s*元)?(?!\s*%)/g;
const GROUPS = /(?<=\d{3})[ -](?=\d{3})/g;
const FILE = /[^\s"'“”「」《》，。；|()]{0,200}\.(?:pdf|docx?|xlsx?|pptx?|csv|tsv|txt|md|json|html?|png|jpe?g|py|ps1|zip|log)\b/gi;
// `amounts` are in 元; `shown` is what the digits themselves say, for an answer that gives them without a unit.
function numbersIn(text) {
  const amounts = new Set(), shown = new Set(), scaled = /单位\s*[::]?\s*万元|\(万元\)/.test(text);
  for (const [, digits, unit] of text.matchAll(NUMBER)) {
    const raw = digits.replace(/,/g, '');
    shown.add(raw).add(number(digits));
    amounts.add(number(digits, unit));
    if (scaled && !unit) amounts.add(number(digits, '万'));
  }
  // Account and telephone numbers are often printed in groups.
  for (const [id] of text.replace(GROUPS, '').matchAll(/(?<![\d.])\d{8,}(?![\d.])/g)) shown.add(id);
  for (const [t] of text.matchAll(WORDED)) { amounts.add(capital(t)); shown.add(capital(t)); }
  return {amounts, shown};
}
const LABEL = '(?:收款|付款|交款|缴款|汇款|转账|借款|出借|经办|经手|开票|购买|销售|申请|联系|签字|签收|开户|持卡|账户|委托|受托|法定代表|负责)(?:人|方|单位|户|行)(?:名称|姓名|户名)?|姓名|户名|开户行|对方(?:名称|户名)|甲方|乙方|单位名称|公司名称|购方|销方|买方|卖方|复核|出纳|会计';
const KINDS = ['有限责任公司|股份有限公司|有限公司|公司|集团', '支行|分行|银行', '合作社', '事务所', '医院', '大学|学校', '商行|商店|超市|经营部', '酒店|饭店', '工厂', '委员会', '工作室'];
const ORG = '(?:' + KINDS.join('|') + ')';
const SURNAME = '[王李张刘陈杨黄赵吴周徐孙马朱胡郭林何罗高郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范石廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔汤康常施]';
// Not a name: that nothing is written there, or another word for a side.
const NOBODY = /^(?:未|无|没|不|看不|待(?!.{1,2}$)|空白|暂|是否|谁|哪|见[上下原附]|缺|以下|上述|如下|分别|该|此|其他|同上|同一|本人|对方|个人|签名|签字|模糊|文字损坏|信息|内容|字段|一栏|金额|日期|时间|摘要|编号|备注|账号|卡号|方式|用途|地址|电话|合计|总计|损坏)/;
const WORDS = /^(?:任何|张数|余额|付款|付清|付出|江苏.?|石油.?|程序.?|陆续.?|方式.?|方便.?|方法.?|高额.?|高于.?|万元.?|白天.?|常见.?|常用.?|施工.?|何时.?|何人.?|史上.?|许多.?|钱款.?|余下.?|严格.?|石家庄|万一.?|高达.?|周边.?|周[一二三四五六日]|江西.?)$/;
const JOIN = /[由向给与和及为是的在从到对于自上中叫即把将]$/, AFTER = /^(?:的|付|收|支|转|向|于|在|共|以|已|通过|先生|女士|即|等|汇|交|签|开|经|和|与|及)/;
const VERB = '(?:支付|付款|付给|付了|转账|转给|转了|收到|收取|收款|收了|签字|签名|交给|交来|汇款|汇给|领取|领走|取走)';
const EDGE = '(?=["”」\']?(?:$|[^\\u4e00-\\u9fff]|的|是|' + VERB + '|开具|经办))';
const all = (text, source) => text.matchAll(new RegExp(source, 'g'));

function namesIn(answer) {
  const found = new Set(), add = name => {
    name = name.replace(/^[的是为]+/, '');
    if (name.length >= 2 && !NOBODY.test(name)) found.add(name);
  };
  let columns = [];
  for (const row of answer.split('\n')) {
    const cells = row.includes('|') ? row.split('|').map(c => c.trim()) : [];
    if (!cells.length) columns = [];
    else if (!columns.length) columns = cells.map(c => new RegExp(`^(?:${LABEL})$`).test(c));
    else cells.forEach((c, i) => { if (columns[i] && /^[\u4e00-\u9fff·]{2,30}$/.test(c)) add(c); });
    for (const [, value] of all(row, `(?:${LABEL})(?:\\([^)]{0,20}\\))?\\s*(?:[:|]|为|是|叫)[\\s:|"“「是为]*([\\u4e00-\\u9fff·]{2,30})`)) {
      if (new RegExp(`^(?:${LABEL})$`).test(value)) continue;
      for (const part of new RegExp(ORG).test(value) ? [value] : value.split(/[和与及]/)) {
        const name = part.replace(/(?<=^.{2,4})(?:的|先生|女士|支付|付款|收到|收款|转账|转给|向|于|在|已|共|通过).*$/, '');
        if (name.length <= 4 || new RegExp(ORG + '$').test(name) || name.includes('·')) add(name);
      }
    }
    // 收款人张三, and 付给张三, and 张三收到.
    for (const [, name] of all(row, `(?:${LABEL})\\s*["“「]?(${SURNAME}[\\u4e00-\\u9fff]{1,2}?)${EDGE}`)) if (!WORDS.test(name)) add(name);
    for (const [, name] of all(row, `(?:付给|支付给|转给|交给|汇给|来自|收到|由|向)\\s*["“「]?(${SURNAME}[\\u4e00-\\u9fff]{1,2}?)${EDGE}`)) if (!WORDS.test(name)) add(name);
    for (const [, name] of all(row, `(?<![\\u4e00-\\u9fff])(${SURNAME}[\\u4e00-\\u9fff]{1,2}?)["”」]?(?=向|${VERB})`)) if (!WORDS.test(name)) add(name);
    for (const [name] of all(row, `[\\u4e00-\\u9fff()]{2,30}?${ORG}`)) add(name);
  }
  return found;
}
// The name as it stands in the text: 李建 is not read where only 李建国 is written.
function stands(name, text) {
  if (name.length > 2) return text.includes(name);
  for (let at = text.indexOf(name); at >= 0; at = text.indexOf(name, at + 1)) {
    const next = text.slice(at + name.length, at + name.length + 2);
    if (!/^[\u4e00-\u9fff]/.test(next) || AFTER.test(next) || /^[电身账卡地联日金元是为女男签]/.test(next)) return true;
  }
  return false;
}
function named(name, text) {
  if (stands(name, text)) return true;
  const org = name.match(new RegExp(ORG + '$')), forms = [name];
  // "由北京某公司": the name begins after the joining word.
  for (let i = 1; i <= name.length - 2; i++) if (JOIN.test(name.slice(0, i))) forms.push(name.slice(i));
  if (!org) {
    for (let i = name.length - 1; i >= 2; i--) if (AFTER.test(name.slice(i))) forms.push(name.slice(0, i));
    return forms.some(one => stands(one, text));
  }
  const kind = KINDS.find(k => new RegExp(`^(?:${k})$`).test(org[0]));
  return forms.some(one => {
    if (one.length > org[0].length && text.includes(one)) return true;
    const core = one.slice(0, -org[0].length).replace(/^中国/, '');
    // 这家公司, 对方公司: no name at all.
    if (core.length < 2 || /(?:对方|本|该|贵|我|某|家|个|开户|其他|相关|所有|收款|付款)$/.test(core)) return true;
    return core.length > 2 && new RegExp(core.replace(/[()]/g, '\\$&') + `[\\u4e00-\\u9fff()]{0,8}?(?:${kind})`).test(text);
  });
}

const words = message => message.content.map(b => b.type === 'text' ? b.text : '').join('\n');
const tight = text => text.replace(/[^\S\n]+/g, '');
// Tools that read no file, and those that only write one.
const ASIDE = /(?:^|_)(?:todo|skill|ask_user|goal|plan|open_other_tools|agent|subagent|schedule|present|write|edit|str_replace|job_kill)/i;
const CODE = /\.(?:py|m?js|cjs|ts|tsx|jsx|css|html?|java|c|cpp|cs|go|rs|sh|ps1|json|ya?ml|toml|ini|sql)["'\s]*[,}]/i;
const wantsMore = (mine, later) => { const lost = [...numbersIn(mine).shown].filter(n => n.length > 1), has = numbersIn(later).shown; return lost.filter(n => has.has(n)).length * 2 < lost.length; };
/** What the answer says that no text read in this conversation holds. `null` when no file was read for it. */
export function unconfirmed(messages, said) {
  const calls = new Map(), results = [];
  let own = '', asked = '', turn = false, damaged = [], question = '';
  for (const message of messages) {
    if (message.role === 'user') {
      const text = plain(words(message));
      if (message.source?.kind === 'user') { turn = false; damaged = []; question = text; asked += '\n' + text; }
      else results.push({text, own:''});  // A summary of what was read before.
    } else if (message.role === 'assistant') {
      for (const block of message.content) if (block.type === 'tool-call') {
        calls.set(block.id, block);
        let given = block.arguments ?? '';
        try { given = Object.values(JSON.parse(given)).filter(v => typeof v === 'string').join('\n').replace(/\\n/g, '\n'); } catch { /* As it was sent. */ }
        own += '\n' + plain(given);
      }
    } else if (message.role === 'tool') {
      const {name = '', arguments:given = ''} = calls.get(message.toolCallId) ?? {}, text = words(message);
      results.push({text:plain(text), own});
      if (ASIDE.test(name) || name.startsWith(prefix + 'case_') || /^read/i.test(name) && CODE.test(given)) continue;
      turn = true;
      if (text.startsWith('【程序检查】') || text.includes(DAMAGED)) damaged.push(plain(text.replace(/^【程序检查】.*\n/, '')));
      else if (/[\u4e00-\u9fff]/.test(text)) damaged = damaged.filter(before => wantsMore(before, plain(text)));
    }
  }
  if (!turn) return null;
  for (const r of results) {
    // The Agent's own words that come back from its own command, or from a file it wrote, confirm nothing.
    const mine = tight(r.own);
    r.text = r.text.split('\n').filter(l => { const one = tight(l); return one.length < 4 || !mine.includes(one); }).join('\n');
    r.numbers = numbersIn(r.text);
    r.tight = tight(r.text);
  }
  // What the person says is so is theirs to say; what they ask about is not thereby in the file.
  const asking = /[?吗]|是不是|是否|对不对/.test(question);
  if (!asking) results.push({numbers:numbersIn(asked), tight:tight(asked)});
  const answer = plain(said).replaceAll(plain(DAMAGED), ' ').replace(FILE, ' ').replace(/(?:不是|并非|不叫)\s*["“「]?[^\s,.，。;；]{2,12}/g, ' '), missing = new Set();
  const grouped = answer.replace(GROUPS, ''), ids = results.flatMap(r => [...r.numbers.shown].filter(n => n.length > 8));
  for (const match of grouped.matchAll(NUMBER)) {
    const [whole, digits, unit, yuan] = match, value = number(digits, unit), raw = digits.replace(/,/g, ''), before = match.input.slice(0, match.index);
    // Page numbers, counts, versions, ports and status codes are no matter of what the file says.
    if (!unit && !yuan && !/^\d{1,3}(?:,\d{3})+/.test(digits) && !/^\d+\.\d\d$/.test(digits) && !/^\d{6,}$/.test(digits) || !unit && !yuan && /[A-Za-z]\s*$/.test(before)) continue;
    if (results.some(r => r.numbers.amounts.has(value) || !unit && !yuan && (r.numbers.shown.has(raw) || r.numbers.shown.has(value)))) continue;
    if (/尾号\D{0,4}$/.test(before) && ids.some(n => n.endsWith(raw))) continue;
    if (unit && /约\D{0,6}$/.test(before)) {
      const step = 10 ** (UNITS[unit] - (digits.split('.')[1]?.length ?? 0));
      if (results.some(r => [...r.numbers.amounts].some(n => Math.abs(Number(n) - Number(value)) <= step / 2))) continue;
    }
    missing.add(whole.trim());
  }
  for (const [t] of answer.matchAll(WORDED)) if (t.length > 2 && !results.some(r => r.numbers.amounts.has(capital(t)))) missing.add(t);
  for (const name of namesIn(answer)) if (!results.some(r => named(name, r.tight))) missing.add(name.replace(/^[由向给从对把将](?=.{3})/, ''));
  return {missing:[...missing], damaged:damaged.length > 0};
}
// Whether the answer itself says that something could not be read, and not that all is well.
const admits = said => [...said.matchAll(/损坏|乱码|无法读|没能读|读不出|看不清|无法辨认/g)].some(one => !/[没未无不][^，。；\n]{0,6}$/.test(said.slice(0, one.index)));
export function note(messages, said) {
  // What the program itself has added is not the model's word.
  said = said.split(/\*\*程序核对\*\*|\*\*未能核对的内容\*\*/)[0];
  const found = unconfirmed(messages, said);
  if (!found) return '';
  const lines = [];
  if (found.damaged && !admits(said)) lines.push('读到的文字有一部分已损坏或不完整，无法辨认，以上内容可能有误。');
  if (found.missing.length) lines.push('以下内容在读到的文字里没有找到，可能是推算的，也可能有误，不能确认，请对照原文件：' + found.missing.slice(0, 20).join('、') +
    (found.missing.length > 20 ? ` 等 ${found.missing.length} 项` : '') + '。');
  return lines.length ? `${TITLE}\n\n${lines.join('\n\n')}` : '';
}

// ---- In the Host ---------------------------------------------------------
// The canvas plugin checks the model's words itself, before the program's own result is put above them.
const checked = new Set();
export function noted(sessionId, messages, said) { checked.add(sessionId); return said.trim() ? note(messages, said) : ''; }

export const inject = ['subprocess', 'tools', 'llm'];
export async function apply(ctx) {
  const {createRequire} = await import('node:module'), {pathToFileURL} = await import('node:url');
  const {isAgentLoopRequest} = await import(pathToFileURL(createRequire(process.argv[1]).resolve('@deepseek-ai/dsh-llm')).href);
  mountText(ctx, {isAgentLoopRequest});
}
export function mountText(ctx, {isAgentLoopRequest}) {
  const service = ctx.subprocess, spawn = service.spawn;
  ctx.effect(() => {
    service.spawn = function (spec) { return readable(spawn.call(this, {...spec, argv:utf8Files(spec.argv)})); };
    return () => { service.spawn = spawn; };
  }, 'command text');
  ctx.on('tools/post-execute', async (exec, result, next) => {
    const decision = await next();
    // The books come from the program, exactly as they were imported.
    if (decision.kind !== 'accept' || Object.hasOwn(decision, 'value') || exec.parent !== undefined || exec.name.startsWith(prefix + 'case_') ||
      exec.name === 'run_code' && JSON.stringify(exec.arguments ?? '').includes(prefix + 'case_')) return decision;
    const notes = new Set();
    let changed = false;
    const content = (decision.content ?? result.content).map(block => {
      if (block.type !== 'text') return block;
      const one = mark(block.text, !/^(?:read|grep|glob|ls)/i.test(exec.name));
      one.notes.forEach(n => notes.add(n));
      if (one.text === block.text) return block;
      changed = true;
      return {...block, text:one.text};
    });
    if (!changed && !notes.size) return decision;
    return {...decision, content:[{type:'text', text:'【程序检查】' + [...notes].join('')}, ...content]};
  });
  ctx.on('llm/stream', (request, next) => {
    if (request.purpose || !isAgentLoopRequest(request)) return next();
    return (async function* () {
      const parts = new Map();
      let last = -1, calls = false;
      checked.delete(request.sessionId);
      for await (const chunk of next()) {
        if (chunk.index > last) last = chunk.index;
        const kind = chunk.type === 'block-end' ? chunk.block.type : chunk.blockType;
        if (chunk.type === 'tool-call-delta' || kind === 'tool-call') calls = true;
        if (chunk.type === 'text-delta') parts.set(chunk.index, (parts.get(chunk.index) ?? '') + chunk.text);
        if (chunk.type === 'block-end' && kind === 'text') parts.set(chunk.index, chunk.block.text);
        if (chunk.type === 'finish' && !calls && ['stop','max-tokens'].includes(chunk.reason.kind) && !checked.delete(request.sessionId)) {
          const said = [...parts.values()].join('\n\n'), text = said.trim() && note(request.messages, said);
          if (text) {
            const index = last + 1, whole = '\n\n' + text;
            yield {type:'block-start', index, blockType:'text'};
            yield {type:'text-delta', index, text:whole};
            yield {type:'block-end', index, block:{type:'text', text:whole}};
          }
        }
        yield chunk;
      }
    })();
  }, {prepend:true});
}
