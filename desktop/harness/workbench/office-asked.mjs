// What a request asks of a file: its columns, sums or single payments, its name. Read by the program, so that a table of
// payments is built from the books alone and the model gives nothing but the conditions.
const flat = text => String(text ?? '').normalize('NFKC');
// The program's own headings, each by the words people have for it.
const WORDS = [
  ['时间', '(?:付款|收款|交易|转账|到账)?(?:时间|日期)'], ['付款账号', '付款(?:方|人)?(?:账[号户]|卡号)'], ['收款账号', '收款(?:方|人)?(?:账[号户]|卡号)'],
  ['付款方', '付款(?:方|人|户名|单位)(?:名称|姓名|户名)?'], ['收款方', '收款(?:方|人|户名|单位)(?:名称|姓名|户名)?'], ['币种', '币种|货币'],
  ['笔数', '(?:付款|收款|交易|转账)?(?:笔数|次数)'], ['金额', '(?:付款|收款|交易|转账|支付)?(?:金额|数额)|(?:付款|收款)?总(?:金)?额|合计金额'], ['摘要', '摘要|附言'],
  ['交易流水号', '(?:交易)?流水号'], ['原件位置', '原件位置'], ['合计', '合计|总计']];
const ANY = WORDS.map(([, words]) => words).join('|'), of = word => WORDS.find(([, words]) => new RegExp(`^(?:${words})$`).test(word))?.[0];
const LIST = new RegExp(`(?:${ANY})(?:(?:以及|[、,和及与/])(?:${ANY}))+`, 'g');

// 合计（CNY）: the money beside a heading is no part of it.
const MONEY = /[（(](?:人民币)?(?:元|人民币|[A-Za-z]{3}|美元|港[币元]|欧元|日元|英镑)[)）]$/;
export const bareHeading = word => String(word).trim().replace(MONEY, '').trim();
const AMOUNT = /^(?:(?:累计|合计|共计|总计|总)?(?:付款|收款|交易|转账|支付|付出|收到|往来|发生)?总?(?:金额|数额|总?额)(?:合计|总计|总和|小计)?|(?:累计|总)(?:付款|收款|交易|转账|支付|付出|收到)|(?:付款|收款|交易|转账|支付|付出|收到)(?:合计|总计|总和|小计))$/, COUNT = /^(?:累计|合计|总)?(?:付款|收款|交易|转账|支付)?(?:笔数|次数)(?:合计|总计)?$/;
/** The program's heading for a word of the request or the model, or undefined. */
export const headingOf = word => { const name = bareHeading(flat(word)).replace(/\s+/g, ''); return of(name) ?? (AMOUNT.test(name) ? '金额' : COUNT.test(name) ? '笔数' : undefined); };
/** Whether the request wants the number of payments and says that it does not want their amount. */
export const onlyCount = text => flat(text).replace(/\s+/g, '').split(/[，。；！？,;!?\n]/).some(one => /(?:只|仅)(?:需要?|要|列出?|写|放|显示|统计|有)*(?:(?:每一?个|各个?)?(?:收款|付款)[方人]|对方|和|及|与|、|各自?|的|付款|收款|交易)*(?:笔数|次数)(?:[这两]?[一1]?[列项]|就行|即可|就可以|就好|做.*)?$|(?:不要|不用|不含|不列|不写|不需要?|无需|去掉)(?:写|列出?|放|显示)?(?:付款|收款|交易)?金额(?:[这一]?[一1]?列)?$/.test(one));
/** Whether the request asks how many payments there are. */
export const countAsked = text => /笔数|次数|[几]笔|多少[笔次]/.test(flat(text).replace(/\s+/g, ''));
/** [[heading of the program's, as the person calls it], …] where the request lists the columns it wants, or null. */
export function columnsAsked(text) {
  const words = flat(text).replace(/[^\S\n]+/g, ''), found = [...words.matchAll(LIST)].filter(({0: one, index}) => {
    const next = words.slice(index + one.length), before = words.slice(0, index);
    // 时间、收款方、金额、备注: a word the books have no column for leaves the choice open. 收款方、金额等 is no whole list.
    return !/^(?:[、/]|等)/.test(next) && !/[、/]$/.test(before) && !/(?:不要|不用|去掉|除了|按照?)$/.test(before);
  }).map(one => one[0].split(/以及|[、,和及与/]/).map(word => [of(word), word]));
  if (found.length !== 1) return null;
  // 时间、收款方、金额、合计: the last is the row below them.
  const list = found[0].some(([name]) => ['时间', '摘要', '交易流水号', '原件位置'].includes(name)) || found[0].some(([name]) => name === '金额') ? found[0].filter(([name]) => name !== '合计') : found[0];
  return list.length > 1 && new Set(list.map(([name]) => name)).size === list.length ? list : null;
}
/** rows or sums where the request says plainly which of the two it wants, or null. */
export function kindAsked(text) {
  const words = flat(text).replace(/\s+/g, ''), rows = /每一?笔|逐笔|各笔|明细|清单|逐条/.test(words) || !!columnsAsked(text)?.some(([name]) => ['时间', '摘要', '交易流水号', '原件位置'].includes(name));
  const sums = /汇总|按照?[^，。]{0,6}(?:统计|合计|分组)|(?:每一?个|各个?)[^，。]{0,6}(?:合计|总额)/.test(words);
  return rows === sums ? null : rows ? 'rows' : 'sums';
}
const FILE = /[^\s，。、；：:“”"'《》<>|\\/*?()（）]+\.(?:docx|xlsx|pptx|pdf)(?!\w)/gi;
/** The one name the request gives the file it orders, or null. */
export function nameAsked(text) {
  const words = flat(text), found = [...words.matchAll(/(?:保存[为成到]|另存[为成]|存[为成]|命名为|取名|名为|叫做?|新建|生成|导出[为成到]?)\s*(?:一[个份张])?\s*(?:(?:word|excel|ppt|powerpoint|pdf)\s*)?(?:文件|文档|表格?)?\s*[“"《]?/gi)]
    .flatMap(({0: verb, index}) => { const [name] = words.slice(index + verb.length).match(new RegExp('^' + FILE.source + '(?!\\s*(?:里|中|的))', 'i')) ?? []; return name ? [name] : []; });
  return new Set(found).size === 1 ? found[0] : null;
}
/** Whether more than one new file may come of the request. */
export const severalAsked = text => {
  const words = flat(text);
  return new Set((words.match(FILE) ?? []).map(one => one.toLowerCase())).size > 1 || /(?:[两二三四五六七八九十几多各]|\d)\s*(?:个|份)\s*(?:word|excel|ppt|pdf|文件|文档|表格?|报告)|分别|各自|各(?:人|个人)?\s*(?:单独)?(?:做|制作|生成|导出|出|写|存|建)[成为]?\s*(?:[一1]?\s*[个份张]|word|excel|ppt|pdf|文件|文档|报告|表格)|每[^，。]{0,8}(?:一|单独)[个份张]|分开|以及|(?:word|excel|ppt\w*|pdf|文档|表格?)\s*(?:和|、|与|及|跟)\s*(?:一[份个张])?\s*(?:word|excel|ppt|pdf|文档)|再(?:做|写|生成|导出|来|给)|另外|同时|还要|顺便|都要/i.test(words);
};
const KINDS = {'.docx':/word|docx|文档|报告/i, '.xlsx':/excel|xlsx|表/i, '.pptx':/ppt|powerpoint|幻灯|演示/i, '.pdf':/pdf/i};
/** Whether the request speaks of a file of this kind. */
export const kindNamed = (text, ending) => !!KINDS[ending]?.test(flat(text));
// The words a request has for the file itself: its rows, columns, name and place.
const OF_FILE = new RegExp(`^(?:${ANY}|[按以依]|列出|列名?|包括|包含|内容|最后|末尾?|[一1]行|各?行|各|每一?笔|每一?个|要有|要|有|加上?|写上?|写|是|为|放|在|到|和|及|与|、|:|的|并|请|都|保存|存|另存|本案|文件夹|文件名?|命名|叫做?|名|里|中|下|导出|排序|升序|降序|从大到小|从小到大|先后|付款|收款|明细|汇总|分组|月份?|${FILE.source})+$`, 'i');
const partsOf = text => flat(text).replace(/^\s*用\s*office\s*技能/i, '').split(/[，,；;。！!？?\n]|(?<!合)并(?!列|排)|同时|顺便|然后|另外|再(?!次)/).map(one => one.replace(/[\s“”"'《》]+/g, '')).filter(Boolean);
/** Whether every part of the request orders the file or describes it. `orders`: whether a part orders one. */
export function onlyFile(text, orders) {
  const parts = partsOf(text);
  return parts.length > 0 && parts.every(one => OF_FILE.test(one) || (orders(one) || columnsAsked(one) || /^(?:除|不含|不包括|不包含|不要|不算|去掉|剔除|排除)/.test(one) || /^内容[是为]/.test(one) || /^把.*按.*(?:汇总|分组|统计|合计)(?:一下)?$/.test(one)) && !/[总归]结|分析|解释|说明(?!书)|告诉|核对|检查|指出|看看|比较|对比|判断|回答|建议|多少|几[笔次个]|是谁|谁最|为什么|怎么/.test(one));
}
// 两张表, and a kind the program does not make, leave something to do. 表 beside them may be the one file.
/** Whether one file with these endings is all that the request can mean. In doubt it is not. */
export const allMade = (text, endings, orders) => !severalAsked(text) && !/图|也|分别|单独|(?:[两二三四五六七八九十几多]|\d)\s*[张种]|csv|txt|html|json|markdown|\.md|文本|网页|[各每](?!一?[笔行列])[^，。；\n的]{0,10}(?:做|生成|导出|写成|存|单独|[一1]\s*[个份张])/i.test(flat(text))
  && partsOf(text).filter(one => orders(one) && !OF_FILE.test(one)).length < 2 && Object.keys(KINDS).every(one => endings.includes(one) || !kindNamed(text, one));
/** 付款明细 2.xlsx and 付款明细（2）.xlsx are 付款明细.xlsx written once more. */
export const plainName = name => flat(name).split(/[\\/]/).at(-1).toLowerCase().replace(/(?:\s+|\s*[(_-]\s*)(?:\d{1,2}|新|修正版?|更正|正确|最终版?|v\d+)\s*\)?(?=\.\w+$)/, '').replace(/\s+/g, '');

// Columns people add to write in themselves. The books hold nothing for them.
const OPEN = '(?:备注|批注|核[实对查](?:情况|结果|意见|人)?|复核(?:情况|结果|意见|人)?|处理(?:情况|结果|意见)|签[字名]|标记)', PUT = '(?:加上?|增加|添加|新增|预留|留出?|多)[出一1]*个?(?:空白?的?)?';
const EXTRA = new RegExp(`${PUT}(?:[列栏](?:空白?的?)?(?:叫做?|名为|是)?["“]?(${OPEN})|["“]?(${OPEN})["”]?[列栏])`, 'g');
// 不要加备注列 and 表头不要斜体 order nothing. 别忘了加 does.
const wanted = text => flat(text).replace(/\s+/g, '').replace(/(?:不要|不用|不需要|不必|无需|(?<![分性级类个区特识])别)(?!忘|漏|少)[^，。；,;\n]{0,10}/g, '');
/** The empty columns the request adds to the program's own. */
export const extrasAsked = text => [...new Set([...wanted(text).matchAll(EXTRA)].map(one => one[1] ?? one[2]))];
/** Whether a column of this name is one that people add to write in themselves. */
export const isOpen = name => new RegExp(`^${OPEN}$`).test(flat(name).replace(/\s+/g, ''));
const HEAD = '(?:表头|标题行|首行|第一行|列名)', TOTAL = '(?:合计行?|总计行?|标题)', LOOKS = '斜体|下划线|删除线|加粗|粗体|字体|字号|颜色|底色|背景色|填充色|(?:标|涂|变|填)成?[红黄绿蓝橙]色?|[红黄绿蓝橙]色|高亮|居中|边框|条件格式|数据透视|下拉|(?:柱状|条形|折线|饼|曲线)图|图表';
const ONLY_LOOKS = new RegExp(`^(?:(?:并且?|再|也|还|用|要|只|且|成|设为?|加上?|改为?|和|及|、|${LOOKS}))+$`);
/**
 * {italic: the headings are to be in italics, others: the looks the request wants that the file does not get}. Titles,
 * headings and totals are bold and headings shaded in every file, and the tables of all but Excel have their borders. `titled`: it has a title, which
 * stands in the middle.
 */
export function looksAsked(text, format, titled = false) {
  const others = new Set();
  let italic = false, head = false;
  for (const clause of wanted(text).split(/[，。；！？,;!?\n]/)) {
    const looks = clause.match(new RegExp(LOOKS, 'g')) ?? [], rest = clause.replace(new RegExp(HEAD, 'g'), '');
    // 表头加粗，用斜体 goes on about the headings.
    head = new RegExp(HEAD).test(clause) || head && looks.length > 0 && ONLY_LOOKS.test(clause);
    const more = /[列栏行]|金额|数字|正文|内容|全部|大额|[一每]笔/.test(rest.replace(new RegExp(TOTAL, 'g'), '')), total = new RegExp(TOTAL).test(rest);
    for (const look of looks) {
      if (look === '斜体') { italic ||= head; if (!head) others.add(look); else if (more || total) others.add('表头以外的斜体'); }
      else if (look === '加粗' || look === '粗体') { if (more || !head && !total) others.add('表头、合计行以外的加粗'); }
      else if (/^(?:底色|背景色|填充色)$/.test(look)) { if (!head || more || total) others.add(`表头以外的${look}`); }
      else if (look === '居中' && titled && format !== 'xlsx' && /标题(?!行)/.test(clause) && !more && !/表|合计|总计/.test(clause)) continue;
      else if (look !== '边框' || format === 'xlsx') others.add(look);
    }
  }
  return {italic, others: [...others]};
}
