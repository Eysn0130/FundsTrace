// The figures of a table on the case's payments come from the program. A small model that may not copy an amount leaves
// its cell empty, and the sum of empty cells is 0: such a table is filled in here from the program's own sums, row by
// row, or it is not saved.
import { OfficeFileError } from './office-paths.mjs';
import { decimal, equal, isMoney, isTotal, UNSUMMED } from './office-values.mjs';

const compact = text => String(text ?? '').normalize('NFKC').replace(/\s+/g, '');
// What the program itself puts behind a name: 林合成（2 个账户）, 周样本（6222…）. 华样公司（北京） is a name.
const bare = text => compact(text).replace(/\((?:\d+个账户|也是本方|未写账号|[\d*]{6,})\)$/, '');
const currency = text => /^(?:CNY|RMB|人民币元?|)$/i.test(compact(text)) ? 'CNY' : compact(text).toUpperCase();
const empty = value => value === null || value === undefined || compact(value) === '';
const nameOf = column => String(typeof column === 'string' ? column : column?.name ?? '').trim();
const isFormula = value => typeof value === 'string' && /^\s*=/.test(value);
const label = row => row.find(one => typeof one === 'string' && !empty(one) && !decimal(one)) ?? '';
/** A column of payments, however it is headed: 付款数额, 累计付款, 款项. */
const isSum = name => !UNSUMMED.test(name) && (isMoney(name) || /^(?:累计|已|实|共|总)?(?:付出|收到|支付|付|收|转账|汇出)$|^人民币$|总数$|款项|数额|(?:付|收|还|借|汇|转|打|欠|货|贷)款(?:总?额)?(?:[（(].*)?$|[付收转汇账水]额|[（(]万?元[）)]$/.test(name) && !/方|人(?!民币)|[账帐]号|卡|日|时间|式|状态|行|说明|备注|用途|单位|事由|原因|次|笔/.test(name));
const isTimes = name => /^(?:付款|收款|交易|转账|往来|流水|转入|转出|累计|合计|总)*(?:笔数|次数|交易数)$|^(?:付|收|转)[款账]数$/.test(name);
/** The headings the program's sums can stand under. 万元 and any other unit are not among them. */
const PLAIN = /^(?:累计|合计|总)?(?:付款|收款|交易|转账|支付|往来|发生|转出|转入|支出|收入|付出|收到)?(?:总金额|金额|总额|合计|总计|额)(?:合计)?(?:\((?:元|人民币)\))?$/;
const TIMED = /[\d〇零一二两三四五六七八九十]\s*(?:年|月|日|号|季)|季度|半年|[今去前本上当][年月周]|[年月][初底末]|最近|近\s*[\d一二两三四五六七八九十半几]/;
const BLANK = /空白|空表|留空|空着|先不填|待填|以后再?填|手填|自己填|登记表|(?:做|要|建|制作|设计|来|给我)[^，。]{0,16}(?:模板|样表)/, NOT_BLANK = /(?:不要|不能|不得|别|没有|无)[^，。]{0,4}(?:空|留)|(?:按|照|套|(?<![费信])用)[^，。]{0,12}(?:模板|样表)/;
// 待补充 or a dash in place of an amount.
const HOLDER = /^(?:待.{0,4}|见.{0,6}|[-—–_\/.…]+|暂无|暂缺|未填|n\/?a|x{2,}|[?？]+)$/i;
const NOUGHT = /(?<![\d.,:：])0(?:\.0+)?(?![\d.,:：])|零/;

/** What a case_flows section says, without what is no condition. */
export const conditionsOf = ({show, order, limit, original, ...rest} = {}) => rest;

/**
 * The rows of the model's table against the program's lines: the table with every figure from the program, or null.
 * Every word of a row must be told by its line, every line must have its row, and a column means the same side
 * throughout. A day, a purpose or an account beside a sum of the whole would make it say something else.
 */
function matched(table, {head, sums}) {
  const names = table.columns.map(nameOf), one = test => { const at = names.flatMap((name, c) => test(name) ? [c] : []); return at.length === 1 ? at[0] : at.length ? null : -1; };
  const money = one(isSum), counts = one(isTimes), kinds = one(name => /^(?:币种|货币)$/.test(name)), heading = compact(names[money]);
  if (money === null || money < 0 || counts === null || kinds === null || !PLAIN.test(heading)) return null;
  const [KIND, COUNT, SUM, PAYER, PAYEE] = ['币种', '笔数', '合计', '付款方', '收款方'].map(name => head.lastIndexOf(name));
  if (kinds < 0 && sums.some(line => currency(line[KIND]) !== 'CNY') || /元|人民币/.test(heading) && sums.some(line => currency(line[KIND]) !== 'CNY')) return null;
  const ended = table.rows.length > 1 && isTotal(label(table.rows.at(-1))), body = ended ? table.rows.slice(0, -1) : table.rows, used = new Set();
  // Which of the program's columns each column of names is. Without 收款方 or 付款方 in its heading the names decide.
  const role = names.map(name => /^收款(?:方|人|户名?|单位)(?:名称|姓名)?$/.test(name) ? PAYEE : /^付款(?:方|人|户名?|单位)(?:名称|姓名)?$/.test(name) ? PAYER : -1), told = role.some(at => at >= 0);
  const wanted = told ? -1 : /付|支出|转出/.test(heading) ? PAYEE : /收|转入/.test(heading) ? PAYER : -1;
  const place = [...role];
  const rows = body.map((row, r) => {
    const said = [];
    for (const [c, value] of row.entries()) {
      if ([money, counts, kinds].includes(c) || empty(value)) continue;
      if (/^序号$/.test(names[c]) && Number(value) === r + 1) continue;
      said.push([compact(value), c]);
    }
    const fits = sums.filter(line => said.length && (kinds < 0 || empty(row[kinds]) || currency(row[kinds]) === currency(line[KIND]))
      && said.every(([text, c]) => { const at = line.slice(0, KIND).flatMap((name, n) => text === compact(name) || text === bare(name) ? [n] : []); return place[c] >= 0 ? at.includes(place[c]) : at.length > 0; }));
    // Of two that fit, or one that stands there twice, nobody can say which is meant.
    if (fits.length !== 1 || used.has(fits[0]) || fits[0][SUM] === null) return null;
    const [line] = fits, agrees = (at, value) => blank(row[at]) || isFormula(row[at]) || !!decimal(row[at]) && equal(decimal(row[at]), decimal(value));
    if (!agrees(money, line[SUM]) || counts >= 0 && !agrees(counts, line[COUNT])) return null;
    for (const [text, c] of said) if (place[c] < 0) place[c] = line.slice(0, KIND).findIndex(name => text === compact(name) || text === bare(name));
    used.add(line);
    return row.map((value, c) => c === money ? line[SUM] : c === counts ? line[COUNT] : c === kinds && empty(value) ? line[KIND] : value);
  });
  if (rows.includes(null) || used.size !== sums.length) return null;
  // What was paid and what was received never add up to one sum: one side is the same person throughout.
  if (![PAYER, PAYEE].some(side => new Set(sums.map(line => bare(line[side]))).size === 1)) return null;
  // 付款金额 beside a name is what that person was paid.
  if (wanted >= 0 && place.some((at, c) => at >= 0 && at !== wanted && !/本方/.test(names[c]))) return null;
  const total = [...new Set([...[table.total ?? []].flat().map(value => String(value).trim()), ...(ended ? [names[money], ...(counts >= 0 ? [names[counts]] : [])] : [])])];
  return {...table, columns: table.columns.map((column, c) => c === money ? {name: names[c], type: 'amount'} : c === counts ? {name: names[c], type: 'integer'} : column), rows, ...(total.length ? {total} : {})};
}
// 0 and 待补充 in place of an amount are as empty as nothing.
const blank = value => empty(value) || decimal(value)?.units === 0n || HOLDER.test(compact(value));

/**
 * The table of a section, its figures taken from the books where they are the books' to give. `asked`: conditions the
 * model has read by for this question; `last`: the question. Returns {table, from}: `from` is the program's result, or
 * null where the table is the model's.
 */
export async function withFigures(table, {asked, given, books, last = '', said = '', carry}) {
  const whole = table && Array.isArray(table.columns) && Array.isArray(table.rows) && table.rows.length && table.rows.every(row => Array.isArray(row) && row.length === table.columns.length);
  if (!whole) return {table, from: null};
  const names = table.columns.map(nameOf);
  const total = [table.total ?? []].flat().map(one => String(one).trim()), ended = table.rows.length > 1 && isTotal(label(table.rows.at(-1)));
  const body = (ended ? table.rows.slice(0, -1) : table.rows).filter(row => row.some(one => !empty(one)));
  // Under 收入来源 or 费用承担 stand words, and under 金额 免费 is one: no column of figures.
  const worded = at => body.some(row => typeof row[at] === 'string' && !blank(row[at]) && !isFormula(row[at]) && !decimal(row[at]) && !/\d/.test(row[at]));
  const of = test => names.flatMap((name, at) => test(name) && !worded(at) ? [at] : []), money = of(isSum), counts = of(isTimes);
  if (!money.length && !counts.length || !body.length) return {table, from: null};
  // A nought is an amount when it was said to be one. Once the books are in play, only the person's own 0 counts.
  const nought = books || asked.length ? NOUGHT.test(said) : NOUGHT.test(said) || /没有|不欠|免|结清|还清|未/.test(last);
  const none = (row, at) => blank(row[at]) && !(nought && !empty(row[at]) && decimal(row[at]));
  // Of amounts the person gave, one may be unknown to them: only the books have them all.
  // 收入 and 支出 side by side leave one of the two empty; a row with neither has no amount.
  const hollow = row => money.length > 0 && money.every(at => none(row, at)) || counts.some(at => none(row, at));
  const typed = body.some(row => money.some(at => { const value = !empty(row[at]) && decimal(row[at]); return value && value.units !== 0n && given && !given(value); }));
  const nothing = [...money, ...counts].find(at => body.every(row => none(row, at)) && (ended || total.includes(names[at]))), missing = nothing !== undefined || (books || asked.length ? body.some(hollow) : body.every(hollow));
  if (!typed && !missing) return {table, from: null};
  if (!typed && !asked.length && BLANK.test(last) && !NOT_BLANK.test(last)) return {table, from: null};
  const refused = new Set(), untimed = one => TIMED.test(last) && !one.when;
  if (carry) {
    const found = [];
    for (const one of asked) {
      // Asked about a time and read without one: these are other sums.
      if (untimed(one)) continue;
      for (const conditions of one.by ? [one] : [one, {...one, by: '对方'}]) {
        const result = await carry({conditions});
        if (result.refused) { refused.add(one); continue; }
        const fits = matched(table, result);
        if (!fits) continue;
        found.push({table: fits, from: result});
        break;
      }
    }
    // Two questions with two answers: the table does not say which it means.
    if (found.length && found.every(one => JSON.stringify(one.table) === JSON.stringify(found[0].table))) return found[0];
  }
  if (!missing) return {table, from: null};
  const at = nothing ?? [...money, ...counts].find(one => body.some(row => none(row, one)));
  // What was refused, or nothing asked at all, gives no example: without conditions it would be the whole case.
  const example = asked.find(one => !refused.has(one) && !untimed(one)), wanted = example ? JSON.stringify({case_flows: {...example, show: 'sums'}}) : 'case_flows';
  throw new OfficeFileError(`表格的“${names[at]}”没有写数${nothing === undefined ? '' : '，合计会得 0'}。`
    + `本案流水的数不要留空，也不要自己填：把这一节的 table 删掉，换成 ${wanted}，条件照 case_db_summary 写${asked.some(untimed) ? '，用户说的时间写进 when' : ''}，姓名、笔数、金额和合计都由程序写。要逐笔明细就把 show 写成 rows。不是本案流水的，写上用户给的数，没有就去掉这一列。`);
}

/** What the program can say of a table whose figures it took from the books. */
export const saidOf = ({title, notes}) => `数据范围：${title}` + (notes.length ? '\n说明：\n' + notes.join('\n') : '');
