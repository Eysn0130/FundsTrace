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
const share = text => { const han = [...text].filter(c => c > '\x7f'); return han.filter(everyday).length / (han.length || 1); };
// UTF-8 in which one or two characters were cut short, and which is not better read as GBK.
function shortened(bytes, gbk) {
  const text = loose.decode(bytes), bad = text.split('\ufffd').length - 1, good = [...text].filter(c => c >= '\u4e00' && c <= '\u9fff');
  if (!bad || bad > 2 || good.length < bad || good.length < 2 * bad + 2 && good.filter(everyday).length * 3 < good.length * 2) return null;
  const other = attempt(chinese, bytes);
  return other === null || share(other) < 0.5 || good.length >= 2 * bad + 2 && !(gbk && share(other) > 0.9) ? text : null;
}
function line(bytes, gbk) {
  const text = attempt(strict, bytes);
  if (text !== null) {
    // "元" in GBK is a valid UTF-8 letter that no language in use here has: "600Ԫ". Greek, Cyrillic and signs stay.
    if (/\dԪ/.test(text) || gbk && /[\u0180-\u036f\u0500-\u058f]/.test(text) && !/[\u0800-\uffff]/.test(text)) {
      const other = attempt(chinese, bytes);
      if (other !== null && [...other].every(c => c < '\x80' || everyday(c))) return other;
    }
    return text;
  }
  // UTF-8 that was cut off within a character: that one is damaged, the rest is as written.
  const cut = unfinished(bytes);
  if (cut) {
    const whole = attempt(strict, bytes.subarray(0, bytes.length - cut));
    if (whole !== null && /[\u0800-\uffff]/.test(whole)) return whole + '\ufffd';
  }
  const kept = shortened(bytes, gbk);
  if (kept !== null) return kept;
  // Both encodings within the line. Four UTF-8 characters in everyday use, in a row, are not GBK by chance.
  let out = '', from = 0, mixed = false;
  const flush = to => {
    let part = bytes.subarray(from, to);
    if (mixed && part[0] >= 0xe3 && part[0] <= 0xe9) {
      // What follows such a run and starts like a character of it is the rest of one that was cut.
      const n = (part[1] & 0xc0) === 0x80 ? 2 : 1;
      if (n === part.length || part[n] < 0x80 || attempt(strict, part.subarray(n)) !== null) { out += '\ufffd'; part = part.subarray(n); }
    }
    out += attempt(strict, part) ?? attempt(chinese, part) ?? loose.decode(part);
  };
  for (let i = 0; i < bytes.length;) {
    let end = i;
    while (wide(bytes, end)) end += 3;
    if (end - i >= 12) {
      if ([...loose.decode(bytes.subarray(i, end))].filter(everyday).length * 3 >= (end - i) / 3 * 2) {
        flush(i); out += loose.decode(bytes.subarray(i, end)); from = end; mixed = true;
      }
      i = end;
    } else i += bytes[i] > 0x80 && i + 1 < bytes.length ? 2 : 1;
  }
  if (mixed) { flush(bytes.length); return out; }
  return attempt(chinese, bytes) ?? loose.decode(bytes);
}
// One output can hold lines of both encodings: a program that writes UTF-8 and one that still writes GBK.
export function decode(bytes) {
  if (bytes[0] === 0xff && bytes[1] === 0xfe) return new TextDecoder('utf-16le').decode(bytes);
  const text = attempt(strict, bytes);
  if (text !== null && !/[\u0180-\u036f\u0500-\u058f]/.test(text)) return text;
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
    let size = -1;
    reader.readFrom = from => {
      const read = original(from);
      if (!/[^\x00-\x7f]/.test(read.text)) return read;
      const {bytes, totalBytes} = reader.snapshot(), start = totalBytes - bytes.length;
      let part = bytes.subarray(Math.max(0, from - start)), held = 0;
      if (!ended) {
        // Which encoding a line is in shows only when all of it is there.
        held = part.length - part.lastIndexOf(10) - 1;
        // A prompt that waits for an answer has no end of line.
        if (held > HOLD || size === totalBytes && attempt(strict, part.subarray(part.length - held))) held = 0;
        size = totalBytes;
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
const COIN = '(?:人民币|USD|US\\$|RMB|CNY|HKD|EUR|JPY|GBP|[¥$€£])';
const SUM = '(?:金额|合计|总计|共计|小计|总额|余额|实付|实收|应付|应收|单价|价款|货款|税额|押金|定金|总价|价格|费用|本金|利息|借款|付款|支付|收款|转账|付了|收到|共)';
const COUNT = /^\s*(?:笔|张|页|行|条|个|人|次|份|年|月|日|号|天|项|户|家|种|列|字|件|期|封|套|台|处|组|批|小时|分钟)/;
const apart = text => text.replace(/(USD|RMB|CNY|HKD|EUR|JPY|GBP)(?=\d)/gi, '$1 ');
const NUMBER = /(?<![A-Za-z\d.])((?:[1-9]\d{0,2}(?:,\d{3})+|\d+)(?!\d)(?:\.\d+)?)(?:\s*([千万亿])(?!分))?(\s*(?:元|圆|块|美元|港币|港元|欧元|日元|英镑))?(?!\d|\.\d|\s*%)/g;
const GROUPS = /(?<=\d{3})[ -](?=\d{3})/g;
const FILE = /[^\s"'“”「」《》，。；|()]{0,200}\.(?:pdf|docx?|xlsx?|pptx?|csv|tsv|txt|md|json|html?|png|jpe?g|py|ps1|zip|log)\b/gi;
const GIVEN = new RegExp(FILE.source.replace('[^', '[^>:='), 'gi');
// `amounts` are in 元; `shown` is what the digits themselves say, for an answer that gives them without a unit.
function numbersIn(text) {
  text = apart(text);
  const amounts = new Set(), shown = new Set();
  // "单位：万元" speaks for the table below it.
  let scaled = 0;
  for (const row of text.split('\n')) {
    if (/单位\s*:?\s*万元|\(万元\)/.test(row)) scaled = 30;
    for (const [, digits, unit, yuan] of row.matchAll(NUMBER)) {
      shown.add(digits.replace(/,/g, '')).add(number(digits));
      amounts.add(number(digits, unit));
      if (scaled > 0 && !unit && !yuan) amounts.add(number(digits, '万'));
    }
    scaled--;
  }
  // Account and telephone numbers are often printed in groups.
  for (const [id] of text.replace(GROUPS, '').matchAll(/(?<![\d.])\d{8,}(?![\d.])/g)) shown.add(id);
  for (const [t] of text.matchAll(WORDED)) { amounts.add(capital(t)); shown.add(capital(t)); }
  return {amounts, shown};
}
const LABEL = '(?:收款|付款|交款|缴款|汇款|转账|借款|出借|经办|经手|开票|购买|销售|申请|联系|签字|签收|开户|持卡|账户|委托|受托|负责|受益|债务|债权|担保|保证|投保|当事)(?:人|方|单位|户|行)(?:名称|姓名|户名)?|姓名|户名|开户行|对方(?:名称|户名)|甲方|乙方|单位名称|公司名称|购方|销方|买方|卖方|复核|出纳|会计|法定代表人|法人代表|法人|股东|原告|被告';
const KINDS = ['有限责任公司|股份有限公司|有限公司|公司|集团', '支行|分行|银行', '合作社', '事务所', '医院', '大学|学校', '商行|商店|超市|经营部', '酒店|饭店', '工厂', '委员会', '工作室'];
const ORG = '(?:' + KINDS.join('|') + ')';
const SURNAME = '[王李张刘陈杨黄赵吴周徐孙马朱胡郭林何罗高郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范石廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔汤康常施]';
// Not a name: that nothing is written there, or another word for a side.
const NOBODY = /^(?:未|无|没|不|看不|待(?!.{1,2}$)|空白|暂|是否|谁|哪|见[上下原附]|缺|以下|上述|如下|分别|该|此|其他|同|本人|对方|个人|签名|签字|手写|模糊|文字损坏|信息|内容|字段|一栏|金额|日期|时间|摘要|编号|备注|账号|卡号|方式|用途|地址|电话|合计|总计|小计|损坏|原件|原文|另外|其中|以上)/;
const WORDS = /^(?:任何|张数|余额|付款|付清|付出|江苏.?|石油.?|程序.?|陆续.?|方式.?|方便.?|方法.?|方案.?|高额.?|高于.?|万元.?|白天.?|白名单|高频.?|严禁.?|常见.?|常用.?|施工.?|何时.?|何人.?|史上.?|许多.?|钱款.?|余下.?|严格.?|石家庄|万一.?|高达.?|周边.?|周[一二三四五六日]|江西.?)$/;
const AFTER = /^(?:的|付|收|支|转|向|于|在|共|以|已|通过|先生|女士|即|等|汇|交|签|开|经|和|与|及|领)/;
// A verb of two characters whose first could be the last one of a name.
const HANDED = /^(?:交[来回付给纳到还款易]|转[来回给账入出到交]|付[来给款清出讫现]|汇[来款给入出到]|还[来款清给]|退[回还款给]|[送拿带寄][来到给去]|领[取走到用]|开[具出立]|支[付取出]|经[手办]|借[款到给出入走]|出[具借]|取[走款得]|存[入款])$/;
// 张立开出具, 孙玉领到庭: the next word begins right after the name.
const NEXT = /^(?:出[具借资庭席]|到[庭场]|手机)/;
// 余款支付 and 付款人 begin with a surname and name nobody.
const THING = new RegExp(`^(?:${LABEL})$|(?:支付|交付|退还|归还|偿还|转交|汇付)$|^(?:付款|余款|余额|金额|高额|万元)`);
// What a figure is called, below 付款方 in a table that has one item in each row.
const FIGURE = /^(?:累计|合计|总)?(?:付款|收款|交易|转账|支付|往来|付出|收进|收到)?总?(?:笔数|次数|金额|合计|总额|币种|时间|日期|账[号户]|摘要)$/;
const VERB = '(?:支付|付款|付给|付了|转账|转给|转了|收到|收取|收款|收了|签字|签名|交给|交来|汇款|汇给|领取|领走|领了|取走|经手|经办)';
const EDGE = '(?=["”」\']?(?:$|[^\\u4e00-\\u9fff]|的|是|于\\d|在\\d|' + VERB + '|开具))';
const REGION = '(?:北京|上海|天津|重庆|河北|山西|辽宁|吉林|黑龙江|江苏|浙江|安徽|福建|江西|山东|河南|湖北|湖南|广东|海南|四川|贵州|云南|陕西|甘肃|青海|台湾|内蒙古|广西|西藏|宁夏|新疆|香港|澳门|广州|深圳|杭州|南京|苏州|无锡|常州|南通|徐州|扬州|宁波|温州|绍兴|嘉兴|金华|台州|合肥|福州|厦门|泉州|南昌|济南|青岛|烟台|潍坊|临沂|郑州|洛阳|武汉|长沙|佛山|东莞|珠海|中山|惠州|汕头|南宁|桂林|海口|三亚|成都|绵阳|贵阳|昆明|拉萨|西安|兰州|西宁|银川|乌鲁木齐|石家庄|唐山|保定|太原|大同|呼和浩特|包头|沈阳|大连|长春|哈尔滨|中国|华东|华南|华北|华中)(?:省|市|自治区)?';
const TRADE = '(?:贸易|商贸|科技|信息|技术|建筑|工程|实业|投资|管理|咨询|服务|文化|传媒|电子|网络|发展|物流|运输|餐饮|医药|食品|装饰|材料|建材|设备|机械|有限|责任|股份|人民|第[一二三四五六七八九十])';
// Words before 公司 or 银行 that name none: 这家公司, 请提供公司名称, 当地医院.
const NONE = new Set(('的 由 向 给 与 和 及 为 是 在 从 到 对 于 自 叫 即 把 将 了 或 等 而 但 若 如 则 就 也 都 还 被 让 用 有 无 不 经 去 请 按 以 所 这 那 该 此 本 贵 我 某 他 她 它 其 每 各 哪 多 几 一 两 三 ' +
  '一家 这家 那家 该家 某家 哪家 两家 三家 多家 几家 各家 一个 一份 这个 那个 某个 哪个 这份 我们 他们 你们 对方 双方 本案 其他 其它 另外 相关 有关 所有 任何 全部 部分 不同 同一 当地 附近 通过 使用 提供 联系 显示 写 写明 载明 注明 盖有 来自 收到 付给 转给 支付 付款 收款 开户 开具 收据 发票 合同 文件 原件 单位 名称 人 方 户 行 查看 核实 涉及 包括 以及 位于 属于 作为 可能 应该 需要 已经 分别 向该 由该 发卡 开票 销售 购买').split(' '));
const segments = new Intl.Segmenter('zh', {granularity:'word'});
// The name within a phrase that ends in 公司, 银行 and the like, or '' where the phrase names none.
function company(phrase, labelled) {
  const tail = phrase.match(new RegExp(ORG + '$'))[0], front = phrase.slice(0, -tail.length).split(/[()]/).at(-1);
  const parts = [...segments.segment(front)].map(p => p.segment);
  let at = parts.length;
  while (at > 0 && !NONE.has(parts[at - 1])) at--;
  const core = parts.slice(at).join(''), bare = core.replace(new RegExp(TRADE, 'g'), '');
  if (/^[家个份张所间]$/.test(core)) return '';
  if (/^中国(?:人民)?$/.test(core) && /行$/.test(tail)) return core + tail;
  if (!bare) return '';
  // 北京公司 may be any company there; 北京科技有限公司, or what stands beside 付款方, is a name.
  if (new RegExp(`^${REGION}$`).test(bare) && /公司|集团/.test(tail) && !labelled && !(core !== bare && tail.includes('有限'))) return '';
  return core + tail;
}
const all = (text, source) => text.matchAll(new RegExp(source, 'g'));

function namesIn(answer) {
  // Each name, and whether it stands beside a label.
  const found = new Map(), add = name => {
    name = name.replace(/^[的是为]+/, '');
    if (name.length >= 2 && (new RegExp(ORG + '$').test(name) || !NOBODY.test(name) && !FIGURE.test(name))) found.set(name, true);
  };
  answer = answer.replace(new RegExp(`(${SURNAME}) (?=[\\u4e00-\\u9fff](?:[^\\u4e00-\\u9fff]|$))`, 'gm'), '$1')
    .replace(new RegExp(`(${LABEL})(?:为|是|有)?\\s*:\\s*\\n+\\s*(?:[-•]|\\d+\\.)?\\s*`, 'g'), '$1: ')
    .replace(new RegExp(`(${LABEL})\\s*\\n+\\s*(?:[-•]\\s*)?(?=${SURNAME}[\\u4e00-\\u9fff]{1,2}\\s*(?:\\n|$))`, 'g'), '$1: ');
  let columns = [];
  for (const row of answer.split('\n')) {
    const cells = row.includes('|') ? row.split('|').map(c => c.trim()) : [];
    if (!cells.length) columns = [];
    else if (!columns.length) columns = cells.map(c => new RegExp(`^(?:${LABEL})$`).test(c));
    else cells.forEach((c, i) => { if (columns[i] && /^[\u4e00-\u9fff·]{2,30}$/.test(c)) add(c); });
    for (const [, value] of all(row, `(?:${LABEL})(?:\\([^)]{0,20}\\))?\\s*(?:[:|=→]|-+>?|[—–]+|为|是|叫)[\\s:|"“「是为]*([\\u4e00-\\u9fff·]{2,30})`)) {
      if (new RegExp(`^(?:${LABEL})$`).test(value)) continue;
      for (const part of new RegExp(ORG).test(value) ? [value] : value.split(/[和与及]/)) {
        const name = part.replace(/(?<=^.{2,4})(?:的|先生|女士|支付|付款|收到|收款|转账|转给|向|于|在|已|共|通过).*$/, '');
        if (name.length <= 4 || new RegExp(ORG + '$').test(name) || name.includes('·')) add(name);
      }
    }
    // 收款人张三, and 付给张三, and 张三收到.
    for (const [, name] of all(row, `(?:${LABEL})\\s*["“「]?(${SURNAME}[\\u4e00-\\u9fff]{1,2}?)${EDGE}`)) if (!WORDS.test(name)) add(name);
    for (const [, name] of all(row, `(?:付给|转给|交给|汇给|来自|收到|由|向)了?\\s*["“「]?(${SURNAME}[\\u4e00-\\u9fff]{1,2}?)${EDGE}`)) if (!WORDS.test(name)) add(name);
    for (const [, name] of all(row, `(?<![\\u4e00-\\u9fff])(${SURNAME}[\\u4e00-\\u9fff]{1,2}?)["”」]?(?=向|于\\d|在\\d|${VERB})`)) if (!WORDS.test(name)) add(name);
    for (const [name] of all(row, `[\\u4e00-\\u9fff()]{1,30}?${ORG}`)) if (company(name) && !found.has(name)) found.set(name, false);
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
// `read` tells whether these words stand in what was read; `like` the same for a pattern.
function named(name, labelled, read, like) {
  const tail = name.match(new RegExp(ORG + '$'))?.[0];
  if (!tail) {
    if (read(name)) return true;
    for (let i = name.length - 1; i >= 2; i--) if (AFTER.test(name.slice(i)) && read(name.slice(0, i))) return true;
    return false;
  }
  const kind = KINDS.find(k => new RegExp(`^(?:${k})$`).test(tail)), only = company(name, labelled);
  if (!only || read(only)) return true;
  // The name may start anywhere in the phrase: 收据显示北京测试公司. Another region before it is another company.
  for (let i = 0; i < name.length - tail.length - 1; i++) {
    const one = name.slice(i), core = one.slice(0, -tail.length), before = name.slice(0, i);
    if (core.replace(new RegExp(REGION + '|' + TRADE, 'g'), '').length < 2) {
      if (new RegExp(`^${REGION}${TRADE}*$`).test(core) && read(one)) return true;
      continue;
    }
    if (new RegExp(`(?:${REGION}|[省市县区新老大小东西南北])$`).test(before) && !(before.endsWith('中国') && /行$/.test(tail))) continue;
    // 大华测试公司 is not 北京测试公司, though both end alike.
    if (before && !new RegExp('^' + REGION).test(one) && !NONE.has([...segments.segment(before)].at(-1).segment) && like(REGION + one.replace(/[()]/g, '\\$&'))) return false;
    if (read(one) || like(core.replace(/[()]/g, '\\$&') + `[\\u4e00-\\u9fff()]{0,8}?(?:${kind})`)) return true;
  }
  return false;
}

const words = message => message.content.map(b => b.type === 'text' ? b.text : '').join('\n');
const tight = text => text.replace(/[^\S\n]+/g, '');
// Tools that read no file, and those that only write one.
const ASIDE = /(?:^|_)(?:todo|skill|ask_user|goal|plan|open_other_tools|agent|subagent|schedule|present|write|edit|str_replace|job_kill)/i;
const CODE = /\.(?:py|m?js|cjs|ts|tsx|jsx|css|java|c|cpp|cs|go|rs|sh|ps1|ya?ml|toml|ini)["'\s]*[,}]/i;
const chars = text => (text.match(/[\u4e00-\u9fff]/g) ?? []).length;
// Whether a later reading still leaves the damaged one open.
const wantsMore = (mine, later) => {
  const lost = [...numbersIn(mine).shown].filter(n => n.length > 1), has = numbersIn(later).shown;
  if (!lost.length) return chars(later) < Math.max(6, chars(mine.replaceAll(plain(DAMAGED), '')));
  return lost.filter(n => has.has(n)).length * 2 < lost.length;
};
// The figures the Agent itself put into a command or a file. A bare whole number is one only where the
// line speaks of money, and not where it is a limit, a size or a comparison.
const LIMIT = /(?:\[[\w\s:+]*|-{1,2}(?:[A-Za-z][\w-]*[ =])?|[<>]=?\s*|[+*]\s*|\)\s*,\s*|\b(?:dpi|width|height|size|limit|timeout|max\w*|length|indent|count|rows?|cols?|n|read|range|head|tail|sleep|seek|substring|islice)\s*[=(,:]\s*(?:\d+\s*,\s*)?)$/i;
const MONEY = new RegExp(`${SUM}|${COIN.replace('¥$', '¥')}|[$](?=\\d)|元`), VALUE = /(?:amount|amt|money|total|sum|price|fee|pay\w*|jine)["']?\s*[=:]\s*["']?$/i;
function ownFigures(text, everything) {
  const found = new Set();
  for (const row of apart(text).split(/\n|;/)) {
    const money = MONEY.test(row);
    for (const {0:whole, 1:digits, 2:unit, 3:yuan, index} of row.matchAll(NUMBER)) {
      const before = row.slice(Math.max(0, index - 40), index);
      if (everything || unit || yuan || /[.,]\d/.test(whole) || VALUE.test(before) || money && !LIMIT.test(before)) found.add(number(digits, unit)).add(number(digits));
    }
  }
  for (const [t] of text.matchAll(WORDED)) found.add(capital(t));
  return found;
}
const HANS = {零:0,'〇':0,一:1,二:2,三:3,四:4,五:5,六:6,七:7,八:8,九:9};
function datesIn(text) {
  const found = new Map();
  text = text.replace(/[〇零一二三四五六七八九]{4}年[一二三四五六七八九十]{1,2}月[一二三四五六七八九十]{1,3}日/g, t => t.replace(/[^年月日]+/g, d =>
    d.length === 4 ? [...d].map(c => HANS[c]).join('') : d.replace(/^十/, '1十').replace(/[一二三四五六七八九]/g, c => HANS[c]).replace(/十$/, '0').replace('十', '')));
  for (const m of text.matchAll(/(?<!\d)((?:19|20)\d\d)(?:\s*年\s*|[-./])(\d{1,2})(?:\s*月\s*|[-./])(\d{1,2})(?!\d)日?|(?<!\d)((?:19|20)\d\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?:(?:[01]\d|2[0-3])[0-5]\d(?:[0-5]\d)?)?(?!\d)/g))
    found.set([m[1] ?? m[4], m[2] ?? m[5], m[3] ?? m[6]].map(Number).join('-'), m[0]);
  return found;
}
// Messages of the role user that carry the person's words or text that was read: also what a subagent or a background command left,
// and a summary or another conversation. The rest are the Harness's own notes. One of them quotes a call the model repeats.
const MATERIAL = new Set(['user', 'retry', 'schedule', 'goal', 'user-question-reply', 'skill-invocation', 'agent-message', 'subagent-settled', 'tool-jobs', 'ptc-mode',
  'session-reference', 'compact-checkpoint']);
/** The words of a message of the role user that were given or read, or ''. */
export function heard(message) {
  const kind = message.source?.kind;
  if (!MATERIAL.has(kind)) return '';
  if (kind !== 'user-question-reply') return words(message);
  // The model's own questions and options stand beside the answers.
  try { return JSON.parse(words(message)).answers.flatMap(one => [...one.selected ?? [], one.custom ?? '']).join('\n'); } catch { return ''; }
}
/** What the answer says that no text read in this conversation holds. `null` when no file was read for it. */
export function unconfirmed(messages, said) {
  const calls = new Map(), results = [], mine = [];
  let asked = '', turn = false, damaged = [];
  for (const message of messages) {
    if (message.role === 'user') {
      const text = plain(heard(message));
      if (message.source?.kind === 'user') {
        turn = false; damaged = []; asked += '\n' + text;
        // What the person says is so is theirs to say; what they ask about is not thereby in the file.
        if (!/[?吗]|是不是|是否|对不对|核对|核实|确认/.test(text)) results.push({text, person:true});
      } else results.push({text, at:mine.length});  // A summary of what was read before.
    } else if (message.role === 'assistant') {
      for (const block of message.content) if (block.type === 'tool-call') {
        calls.set(block.id, block);
        let given = block.arguments ?? '';
        try { given = Object.values(JSON.parse(given)).filter(v => typeof v === 'string').join('\n').replace(/\\n/g, '\n'); } catch { /* As it was sent. */ }
        // The name of a file that is read is not a statement about it.
        given = plain(given).replace(GIVEN, ' ');
        mine.push({tight:tight(given), figures:ownFigures(given, /write|edit|str_replace/i.test(block.name) && !CODE.test(block.arguments ?? '')), dates:datesIn(given)});
      }
    } else if (message.role === 'tool') {
      const {name = '', arguments:given = ''} = calls.get(message.toolCallId) ?? {}, text = words(message);
      results.push({text:plain(text), at:mine.length});
      if (ASIDE.test(name) || name.startsWith(prefix + 'case_') || /^read/i.test(name) && CODE.test(given)) continue;
      turn = true;
      if (text.startsWith('【程序检查】') || text.includes(DAMAGED)) damaged.push(plain(text.replace(/^【程序检查】.*\n/, '')));
      else if (/[\u4e00-\u9fff]/.test(text)) damaged = damaged.filter(before => wantsMore(before, plain(text)));
    }
  }
  if (!turn) return null;
  for (const r of results) { r.numbers = numbersIn(r.text); r.tight = tight(r.text); r.dates = datesIn(r.text); }
  // What the Agent itself put into a command or a file, and then reads there, confirms nothing,
  // unless it was read before, or the person had named it.
  const theirs = numbersIn(asked), theirText = tight(asked), theirDates = datesIn(asked);
  const fresh = (r, own, given) => r.person || given || !mine.slice(0, r.at).some(own);
  const absent = (r, one) => theirText.includes(one) && !r.person && !r.text.split('\n').some(l => tight(l).includes(one) && !/false|not found|未找到|没有找到|不存在/i.test(l));
  const read = one => results.some(r => stands(one, r.tight) && !absent(r, one) && fresh(r, m => m.tight.includes(one), theirText.includes(one)));
  const like = pattern => results.some(r => { const m = r.tight.match(new RegExp(pattern)); return m && fresh(r, own => own.tight.includes(m[0]), theirText.includes(m[0])); });
  const amount = (value, raw) => results.some(r => (r.numbers.amounts.has(value) || raw && (r.numbers.shown.has(raw) || r.numbers.shown.has(value))) &&
    fresh(r, m => m.figures.has(value), theirs.shown.has(value) || theirs.amounts.has(value)));
  const answer = apart(plain(said.replace(/\d\s?[*xX•]{3,}\s?\d+/g, ' ').replace(/(?<!\d)\*\*|\*\*(?!\d)/g, '').replace(/\d+[*xX•]{2,}\d+/g, ' ')).replaceAll(plain(DAMAGED), ' ').replace(FILE, ' ').replace(/(?:不是|并非|不叫)\s*["“「]?[^\s,.，。;；]{2,12}/g, ' '));
  const missing = new Set(), ids = results.flatMap(r => [...r.numbers.shown].filter(n => n.length > 8));
  // A date is held to the file only where the file has dates that can be read.
  const dates = datesIn(answer);
  const now = new Date(), today = [now.getFullYear(), now.getMonth() + 1, now.getDate()].join('-');
  const unsure = results.some(r => /(?<![\d.-])\d{1,2}([/-])\d{1,2}\1(?:\d{4}|\d\d)(?![\d.])/.test(r.text));
  if (!unsure && results.some(r => !r.person && r.dates.size)) for (const [day, shown] of dates)
    if (day !== today && !results.some(r => (r.dates.has(day) || partly(day, r.tight)) && fresh(r, m => m.dates.has(day), theirDates.has(day)))) missing.add(shown);
  let undated = answer.replace(GROUPS, '');
  for (const shown of dates.values()) undated = undated.replaceAll(shown, ' ');
  let columns = [];
  for (const row of undated.split('\n')) {
    // In a table the heading, or the first cell of the row, says that a figure is an amount.
    const cells = row.includes('|') ? row.split('|') : [], sum = new RegExp(SUM);
    if (!cells.length) columns = [];
    else if (!columns.length) columns = cells.map(c => sum.test(c) && !/\d|笔数|次数|数量|日期|时间/.test(c));
    const inRow = cells.some(c => sum.test(c) && !/\d/.test(c) && !/笔数|次数|数量|日期|时间/.test(c)) && !columns.some(Boolean);
    for (const match of row.matchAll(NUMBER)) {
      const [whole, digits, unit, yuan] = match, value = number(digits, unit), raw = digits.replace(/,/g, ''), before = row.slice(0, match.index);
      const after = row.slice(match.index + whole.length), last4 = /尾号\D{0,4}$/.test(before);
      // 共 12 名: of what was counted, not of money.
      const counted = COUNT.test(after) || /(?:共|共计|合计|总计|收到)\s*$/.test(before) && /^\s*[\u4e00-\u9fff]/.test(after), column = cells.length > 0 && (columns[before.split('|').length - 1] || inRow);
      const called = !counted && (new RegExp(COIN + '\\s*$', 'i').test(before) || new RegExp(SUM + '(?:\\([^)]{0,10}\\)|大写|小写)?[\\s:=|是为约共了]*$').test(before) || column);
      // Page numbers, counts, versions, ports and status codes are no matter of what the file says.
      if (last4) { if (!ids.some(n => n.endsWith(raw)) && !amount(value, raw)) missing.add(whole.trim()); continue; }
      if (!unit && !yuan && !called && (/[A-Za-z]\s*$/.test(before) || !/^\d{1,3}(?:,\d{3})+/.test(digits) && !/^\d+\.\d\d$/.test(digits) && !/^\d{6,}$/.test(digits))) continue;
      if (amount(value, !unit && !yuan && raw)) continue;
      if (unit && /约\D{0,6}$/.test(before)) {
        const step = 10 ** (UNITS[unit] - (digits.split('.')[1]?.length ?? 0));
        if (results.some(r => [...r.numbers.amounts].some(n => Math.abs(Number(n) - Number(value)) <= step / 2))) continue;
      }
      missing.add(whole.trim());
    }
  }
  for (const [t] of answer.matchAll(WORDED)) if (t.length > 2 && !amount(capital(t))) missing.add(t);
  // 林合成交 of a file that has 林合成, or 林合成 交易日期: the first character of what comes next was taken into the name.
  // Only where a bare name stands, beside its label or in a cell of a table: 由李明付。 is a sentence.
  const bare = name => new RegExp(`(?:(?:${LABEL})(?:\\([^)]{0,20}\\))?\\s*(?:[:=]|是|为|叫)[\\s"“「]*|\\|[^\\S\\n]*)${name}["”」]?[^\\S\\n]*(?:$|[\\n|,，。.;；、()\\]:/!?])`).test(answer);
  const overrun = (name, listed) => {
    const real = name.slice(0, -1), last = name.at(-1), gaps = [...name].join('[^\\S\\n]*');
    if (!new RegExp(`^${SURNAME}[\\u4e00-\\u9fff]{1,2}[^收签等]$`).test(name) || new RegExp(ORG + '$').test(name) || !read(real)) return false;
    // 今收到林合成交来借款: 交来 is one word, and the name ends before it. A file that has 林合成交 anywhere else has it as a name.
    const words = results.flatMap(r => [...r.text.matchAll(new RegExp(name + '([\\u4e00-\\u9fff]{0,2})', 'g'))].map(m => HANDED.test(last + m[1].slice(0, 1)) && !NEXT.test(m[1])));
    if (words.includes(false) || results.some(r => new RegExp(gaps + '(?![\\u4e00-\\u9fff])').test(r.text))) return false;
    if (!listed && !bare(name)) return false;
    return words.length > 0 || !listed && AFTER.test(last) || results.some(r => new RegExp(`${real}[^\\S\\n]+${last}[\\u4e00-\\u9fff]`).test(r.text));
  };
  // Names asked for are given one by one: - 林合成交(交来借款的人), or 人名: 林合成交、周测试. Nothing else is asked of such a word.
  for (const name of new Set([...all(answer, `(?:(?:^|\\n)[^\\S\\n]*(?:(?:[-•+]|\\d+[.、)])[^\\S\\n]*)?|[、:|][^\\S\\n]*)["“「]?(${SURNAME}[\\u4e00-\\u9fff]{2,3})(?=["”」]?[^\\S\\n]*(?:$|[\\n、,，():;；|—–-]))`)].map(m => m[1])))
    if (!THING.test(name) && overrun(name, true)) missing.add(name);
  for (const [name, labelled] of namesIn(answer)) if (overrun(name) || !named(name, labelled, read, like)) missing.add(new RegExp(ORG + '$').test(name) ? company(name, labelled) : name);
  return {missing:[...missing], damaged:damaged.length > 0};
}
// A day that is written without its year or month: 2026年3月1日至31日, or 3月5日 under a heading with the year.
const partly = (day, text) => {
  const [y, m, d] = day.split('-');
  return new RegExp(`(?<!\\d)(?:${y}|${y.slice(2)}年)`).test(text) && new RegExp(`(?<!\\d)(?:0?${m}[月/]0?${d}|${m.padStart(2, '0')}-${d.padStart(2, '0')})(?![\\d./-])`).test(text) ||
    new RegExp(`(?<!\\d)${y}[年./-]0?${m}[月./-]\\d{1,2}日?起?(?:至|到|~|-|—|、|和)+0?${d}(?!\\d|月|[./-]\\d)`).test(text);
};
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
