// Text that the Agent's commands print: written and read in one encoding, damage named as damage,
// and an answer about a file held to the text that was really read. No upstream file is changed.
const prefix = 'mcp__fundstrace__';

// Python writes the system code page (GBK on a Chinese Windows) unless it is told otherwise.
export const commandEnv = {PYTHONUTF8:'1', PYTHONIOENCODING:'utf-8'};
export const DAMAGED = '〔文字损坏，无法读取〕';
export const TITLE = '**未能核对的内容**';

const strict = new TextDecoder('utf-8', {fatal:true}), chinese = new TextDecoder('gb18030', {fatal:true});
const attempt = (decoder, bytes) => { try { return decoder.decode(bytes); } catch { return null; } };
const han = c => c >= '\u4e00' && c <= '\u9fff';

// ---- Reading bytes -------------------------------------------------------
// One output can hold lines of both encodings: a program that writes UTF-8 and one that still writes GBK.
function line(bytes) {
  const text = attempt(strict, bytes);
  if (text !== null) return text;
  const whole = attempt(chinese, bytes);
  if (whole !== null && repair(whole).text === whole) return whole;
  // Both within the line. Three bytes that are one UTF-8 character, twice in a row, are not GBK by chance.
  let out = '', from = 0;
  const flush = to => {
    if (to > from) {
      const part = bytes.subarray(from, to);
      out += attempt(strict, part) ?? attempt(chinese, part) ?? new TextDecoder().decode(part);
    }
  };
  const three = i => bytes[i] >= 0xe3 && bytes[i] <= 0xe9 && (bytes[i+1] & 0xc0) === 0x80 && (bytes[i+2] & 0xc0) === 0x80;
  for (let i = 0; i < bytes.length;) {
    if (three(i) && three(i + 3)) {
      flush(i);
      from = i;
      while (three(i)) i += 3;
      flush(i);
      from = i;
    } else i += bytes[i] > 0x80 && i + 1 < bytes.length ? 2 : 1;
  }
  flush(bytes.length);
  return out;
}
export function decode(bytes) {
  if (bytes[0] === 0xff && bytes[1] === 0xfe) return new TextDecoder('utf-16le').decode(bytes);
  const text = attempt(strict, bytes);
  if (text !== null) return text;
  const lines = [];
  for (let from = 0; from <= bytes.length;) {
    const end = bytes.indexOf(10, from);
    lines.push(line(bytes.subarray(from, end < 0 ? bytes.length : end)));
    if (end < 0) break;
    from = end + 1;
  }
  return lines.join('\n');
}
// Bytes at the end that may be the first part of a character still being written.
function unfinished(bytes) {
  for (let back = 1; back <= Math.min(3, bytes.length); back++) {
    const b = bytes[bytes.length - back];
    if ((b & 0xc0) === 0x80) continue;
    return b >= 0xc0 && back < (b >= 0xf0 ? 4 : b >= 0xe0 ? 3 : 2) ? back : 0;
  }
  return 0;
}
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
      if (!read.text.includes('\ufffd')) return read;
      const {bytes, totalBytes} = reader.snapshot(), start = totalBytes - bytes.length;
      let part = bytes.subarray(Math.max(0, from - start));
      const held = ended ? 0 : unfinished(part);
      if (held) part = part.subarray(0, part.length - held);
      // A window that lost its beginning may start inside a character.
      if (read.lossy) for (let n = 0; n < 3 && (part[0] & 0xc0) === 0x80 && attempt(strict, part.subarray(0, 24)) === null; n++) part = part.subarray(1);
      return {...read, text:decode(part), nextOffset:totalBytes - held};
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
// The 3,755 characters in everyday use.
const everyday = c => { const b = bytesOf(c); return !!b && b[0] >= 0xb0 && b[0] <= 0xd7 && b[1] >= 0xa1; };
const mostly = (text, test) => [...text].filter(test).length * 2 >= [...text].length;

// UTF-8 read as GBK ("鍛ㄦ祴璇"): undone only where the bytes say it, and never on everyday words.
function misread(run) {
  let out = '', repaired = 0, lost = 0;
  for (let i = 0; i < run.length;) {
    const bytes = [], good = {chars:0, bytes:0};
    let need = 0, j = i;
    for (; j < run.length; j++) {
      const pair = bytesOf(run[j]);
      if (!pair) break;
      let ok = true;
      for (const b of pair) {
        if (need) { if ((b & 0xc0) !== 0x80) { ok = false; break; } need--; }
        else if (b >= 0xe2 && b <= 0xef) need = 2;
        else { ok = false; break; }
        bytes.push(b);
        if (!need) good.whole = bytes.length;
      }
      if (!ok) break;
      if (!need) { good.chars = j + 1 - i; good.bytes = bytes.length; }
    }
    // The last character was cut in half: what is before it can be read, it cannot.
    const cut = j < run.length && (run[j] === '\ufffd' || run[j] === '?') && need > 0 && good.whole;
    const chars = cut ? j - i : good.chars;
    const text = chars >= (cut ? 2 : 3) && attempt(strict, Uint8Array.from(bytes.slice(0, cut ? good.whole : good.bytes)));
    if (text && mostly(run.slice(i, i + chars), c => !everyday(c)) && [...text].some(han) &&
        mostly(text, c => everyday(c) || !han(c))) {
      out += text + (cut ? DAMAGED : '');
      repaired++;
      if (cut) lost++;
      i += chars + (cut ? 1 : 0);
    } else out += run[i++];
  }
  return {text:out, repaired, lost};
}
function repair(text) {
  let repaired = 0, lost = 0;
  text = text.replace(/[^\x00-\x7f]{2,}\??/g, run => {
    const one = misread(run);
    repaired += one.repaired; lost += one.lost;
    return one.text;
  });
  // GBK or UTF-8 read as Latin-1 ("ÖÜ²âÊÔ").
  text = text.replace(/[\u0080-\u00ff]{4,}/g, run => {
    const bytes = Uint8Array.from(run, c => c.charCodeAt(0));
    const one = attempt(strict, bytes) ?? attempt(chinese, bytes);
    if (!one || ![...one].some(han) || !mostly(one, everyday)) return run;
    repaired++;
    return one;
  });
  return {text, repaired, lost};
}
export function mark(input) {
  let {text, repaired, lost} = repair(input);
  const gone = () => { lost++; return DAMAGED; };
  text = text.replace(/[\u0080-\u07ff]*\ufffd(?:[\x21-\x7e\u0080-\u07ff]{0,2}\ufffd)*[\u0080-\u07ff]*/g, gone)
    .replace(/(?:锟斤拷|锟斤|烫烫烫|屯屯屯)+/g, gone);
  // A program that cannot write a character writes "?" for it. Code has "??" too, and is left alone.
  text = text.split('\n').map(l => /[;{}]|=>|https?:/.test(l) ? l
    : l.replace(/(^|[\s:：|,，"'“(（=])\?{2,}(?=$|[\s|,，"'”)）.。;；])/g, (_, before) => before + gone())).join('\n');
  const failed = /Unicode(?:Encode|Decode)Error|codec can't (?:en|de)code/.test(text);
  const notes = [];
  if (lost) notes.push(`有 ${lost} 处文字在读取时损坏，已标为${DAMAGED}。损坏处原来写的是什么无从得知：不得猜测或补写，须如实告诉用户，并换一种方式重新读取原文件。`);
  if (failed) notes.push('命令因文字编码出错，写出的文件或输出不完整：不得当作已读完，须用 UTF-8 重新读取。');
  if (repaired) notes.push(`有 ${repaired} 处文字用错了编码，已按原字节还原。`);
  return {text, lost, failed, notes};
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
const NUMBER = /(?<![A-Za-z\d.])(\d[\d,]*(?:\.\d+)?)(?:\s*([千万亿]))?(\s*元)?/g;
const FILE = /[^\s"'“”「」《》，。；|()]*\.(?:pdf|docx?|xlsx?|pptx?|csv|tsv|txt|md|json|html?|png|jpe?g|py|ps1|zip|log)\b/gi;
function numbersIn(text) {
  const found = new Set();
  const one = t => {
    for (const [, digits, unit] of t.matchAll(NUMBER)) {
      const raw = digits.replace(/,/g, '');
      found.add(raw).add(number(digits)).add(number(digits, unit));
      if (/^(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])/.test(raw)) found.add(raw.slice(0, 4)).add(raw.slice(0, 8));
    }
  };
  one(text);
  // Account numbers are often printed in groups.
  one(text.replace(/(?<=\d)[ -](?=\d)/g, ''));
  for (const [t] of text.matchAll(/[零〇壹贰叁肆伍陆柒捌玖一二两三四五六七八九拾十佰百仟千万亿]+[元圆](?:[零壹贰叁肆伍陆柒捌玖一二三四五六七八九]角)?零?(?:[壹贰叁肆伍陆柒捌玖一二三四五六七八九]分)?/g)) found.add(capital(t));
  return found;
}
const LABEL = '(?:收款|付款|交款|缴款|汇款|转账|借款|出借|经办|经手|开票|购买|销售|申请|联系|签字|签收|开户|持卡|账户|委托|受托|法定代表|负责|复核|出纳|会计)(?:人|方|单位|户)?(?:名称|姓名|户名)?|姓名|户名|对方(?:名称|户名)?|甲方|乙方|单位名称|公司名称|购方|销方|买方|卖方';
const ORG = '(?:有限责任公司|股份有限公司|有限公司|公司|支行|分行|银行|合作社|事务所|医院|大学|学校|商行|商店|超市|酒店|饭店|工厂|集团|委员会|经营部|工作室)';
const SURNAME = '[王李张刘陈杨黄赵吴周徐孙马朱胡郭林罗郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范石廖贾夏韦付邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵钱严覃武戴莫孔汤]';
const NOBODY = /^(?:未|无|没|不|看不|待|空|暂|是否|谁|哪|何|本人|对方|同上|同一|以下|上述|如下|分别|两|多|该|此|其|文字损坏)|信息|内容|字段|一栏|损坏|任何|张数|余额|金额|日期|时间|摘要|编号|备注|账号|卡号|方式|用途|地址|电话|合计|总计|付款|收款|程序|石油|江苏|陆续/;
const JOIN = /[由向给与和及为是的在从到对于自上中叫即把将]$/, AFTER = /^(?:的|付|收|支|转|向|于|在|共|以|已|通过|先生|女士|即|等|汇|交|签|开|经|和|与|及)/;
const VERB = '(?:支付|付款|付给|付了|转账|转给|转了|收到|收取|收款|收了|签字|签名|交给|交来|汇款|汇给)';

function namesIn(answer) {
  const found = new Map(), add = (name, label = false) => {
    name = name.replace(/^[的是为]+/, '');
    if (name.length >= 2 && !NOBODY.test(name)) found.set(name, found.get(name) || label);
  };
  let columns = [];
  for (const row of answer.split('\n')) {
    const cells = row.includes('|') ? row.split('|').map(c => c.trim()) : [];
    if (!cells.length) columns = [];
    else if (!columns.length) columns = cells.map(c => new RegExp(`^(?:${LABEL})$`).test(c));
    else cells.forEach((c, i) => { if (columns[i] && /^[\u4e00-\u9fff·]{2,30}$/.test(c)) add(c, true); });
    for (const [, value] of row.matchAll(new RegExp(`(?:${LABEL})(?:\\([^)]*\\))?\\s*(?:[:|]|为|是|叫)[\\s:|"“「是为]*([\\u4e00-\\u9fff·]{2,30})`, 'g'))) {
      if (new RegExp(`^(?:${LABEL})$`).test(value)) continue;
      const parts = new RegExp(ORG).test(value) ? [value] : value.split(/[和与及]/);
      for (const part of parts) {
        const name = part.replace(/(?<=^.{2,4})(?:的|先生|女士|支付|付款|收到|收款|转账|转给|向|于|在|已|共|通过).*$/, '');
        if (name.length <= 4 || new RegExp(ORG + '$').test(name) || name.includes('·')) add(name, true);
      }
    }
    for (const [, name] of row.matchAll(new RegExp(`(?:付给|支付给|转给|交给|汇给|来自|收到|由|向)\\s*["“「]?(${SURNAME}[\\u4e00-\\u9fff]{1,2}?)(?=["”」]?(?:$|[\\s,.;:!?，。；：、（(|)]|的|${VERB}|开具|经办))`, 'g'))) add(name);
    for (const [, name] of row.matchAll(new RegExp(`(?:^|[\\s,.;:，。；：、"“「|(（])(${SURNAME}[\\u4e00-\\u9fff]{1,2}?)["”」]?(?=向|${VERB})`, 'g'))) add(name);
    for (const [name] of row.matchAll(new RegExp(`[\\u4e00-\\u9fff()]{2,30}?${ORG}`, 'g'))) add(name);
  }
  return found;
}
function named(name, source) {
  if (source.includes(name)) return true;
  // "由北京某公司": the name begins after the joining word.
  for (let i = 1; i <= name.length - 2; i++) if (JOIN.test(name.slice(0, i)) && source.includes(name.slice(i))) return true;
  for (let i = name.length - 1; i >= 2; i--) if (AFTER.test(name.slice(i)) && source.includes(name.slice(0, i))) return true;
  const org = name.match(new RegExp(ORG + '$'));
  if (!org) return false;
  const core = name.slice(0, org.index);
  if (core.length < 2 || /(?:对方|本|该|贵|我|某|家|个|开户|其他|相关|所有)$/.test(core)) return true;
  if (source.includes(core)) return true;
  for (let i = 1; i <= core.length - 2; i++) if (JOIN.test(core.slice(0, i)) && source.includes(core.slice(i))) return true;
  return false;
}

const words = message => message.content.map(b => b.type === 'text' ? b.text : '').join('\n');
// Tools that read no file: what they return cannot confirm a name, and their use alone is no reason to check.
const ASIDE = /(?:^|_)(?:todo|skill|ask_user|goal|plan|open_other_tools|agent|subagent|schedule|present)/i;
const SEARCH = /^(?:read|grep|glob|ls|list|find|search)|_(?:search|read|find)/i;
/** What the answer says that no text read in this conversation holds. `null` when no file was read for it. */
export function unconfirmed(messages, said) {
  const calls = new Map(), results = [];
  let own = '', asked = '', turn = false, damaged = false, question = '';
  for (const message of messages) {
    if (message.role === 'user') {
      const text = plain(words(message));
      if (message.source?.kind === 'user') { turn = damaged = false; question = text; }
      asked += '\n' + text;
    } else if (message.role === 'assistant') {
      for (const block of message.content) if (block.type === 'tool-call') {
        const given = JSON.stringify(block.arguments ?? block.input ?? '');
        calls.set(block.id ?? block.callId ?? block.toolCallId, block.name);
        if (!SEARCH.test(block.name ?? '')) own += '\n' + plain(given);
      }
    } else if (message.role === 'tool') {
      const name = calls.get(message.toolCallId) ?? '', text = words(message);
      if (ASIDE.test(name)) continue;
      results.push({text:plain(text), own});
      if (name.startsWith(prefix + 'case_')) continue;
      turn = true;
      if (text.includes(DAMAGED) || text.includes('命令因文字编码出错')) damaged = true;
    }
  }
  if (!turn) return null;
  // The Agent's own words that come back from its own command confirm nothing.
  const tight = text => text.replace(/\s+/g, '');
  for (const r of results) { r.numbers = numbersIn(r.text); r.mine = numbersIn(r.own); r.tight = tight(r.text); r.ownTight = tight(r.own); }
  const userNumbers = numbersIn(asked), userText = tight(asked), asking = /[?吗]|是不是|是否/.test(question);
  const answer = plain(said).replaceAll(plain(DAMAGED), ' ').replace(FILE, ' ');
  const missing = new Set();
  const ids = new Set(results.flatMap(r => [...r.numbers].filter(n => n.length > 8)));
  for (const match of answer.replace(/(?<=\d{4})[ -](?=\d{4})/g, '').matchAll(NUMBER)) {
    const [whole, digits, unit, yuan] = match, value = number(digits, unit), raw = digits.replace(/,/g, '');
    if (!unit && !yuan && !digits.includes('.') && raw.length < 3) continue;
    const has = set => set.has(value) || set.has(raw) && !unit;
    if (has(userNumbers) || results.some(r => has(r.numbers) && !has(r.mine))) continue;
    if (/(?:尾号|末\S{0,3}位)\D{0,4}$/.test(match.input.slice(0, match.index)) && [...ids].some(n => n.endsWith(raw))) continue;
    missing.add(whole.trim());
  }
  for (const [name, label] of namesIn(answer)) {
    if (!(label && asking) && named(name, userText)) continue;
    if (!results.some(r => named(name, r.tight) && !r.ownTight.includes(name))) missing.add(name);
  }
  return {missing:[...missing], damaged};
}
export function note(messages, said) {
  if (said.includes(TITLE)) return '';
  const found = unconfirmed(messages, said);
  if (!found) return '';
  const lines = [];
  if (found.damaged && !/损坏|乱码|无法读|没能读|看不清|无法辨认/.test(said)) lines.push('读到的文字有一部分已损坏，无法辨认，以上内容可能不完整。');
  if (found.missing.length) lines.push('以下内容在读到的文字里没有找到，不能确认，请对照原文件：' + found.missing.slice(0, 20).join('、') +
    (found.missing.length > 20 ? ` 等 ${found.missing.length} 项` : '') + '。');
  return lines.length ? `${TITLE}\n\n${lines.join('\n\n')}` : '';
}

// ---- In the Host ---------------------------------------------------------
// The canvas plugin checks the model's words itself, before the program's own result is put above them.
const checked = new Set();
export function noted(sessionId, messages, said) { checked.add(sessionId); return note(messages, said); }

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
    if (decision.kind !== 'accept' || Object.hasOwn(decision, 'value') || exec.parent !== undefined || exec.name.startsWith(prefix + 'case_')) return decision;
    const notes = new Set();
    let changed = false;
    const content = (decision.content ?? result.content).map(block => {
      if (block.type !== 'text') return block;
      const one = mark(block.text);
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
