// The figures of a table on the case's payments come from the program. A small model that may not copy an amount leaves
// its cell empty, and the sum of empty cells is 0: such a table is filled in here from the program's own sums, row by
// row, or it is not saved.
import { OfficeFileError } from './office-paths.mjs';
import { headingOf, isOpen, onlyCount } from './office-asked.mjs';
import { decimal, equal, isMoney, isTotal, UNSUMMED } from './office-values.mjs';

const compact = text => String(text ?? '').normalize('NFKC').replace(/\s+/g, '');
// What the program itself puts behind a name: 林合成（2 个账户）, 周样本（6222…）. 华样公司（北京） is a name.
const bare = text => compact(text).replace(/\((?:\d+个账户|也是本方|未写账号|[\d*]{6,})\)$/, '');
const currency = text => /^(?:CNY|RMB|人民币元?|)$/i.test(compact(text)) ? 'CNY' : compact(text).toUpperCase();
const empty = value => value === null || value === undefined || compact(value) === '';
const nameOf = column => String(typeof column === 'string' ? column : column?.name ?? '').trim();
const isFormula = value => typeof value === 'string' && /^\s*=/.test(value);
const label = row => row.find(one => typeof one === 'string' && !empty(one) && !decimal(one)) ?? '';
// 收入来源 and 费用承担 begin with a word of money and hold words.
const QUANTITY = /(?:额|款|款项|合计|小计|总计|总数|收入|支出|费用?|价款|单价|本金|利息|付出|收到|支付|付|收|转账|汇出|人民币|借方|贷方|金额\d*)(?:\([^()]*\))?$/;
/** A column of payments, however it is headed: 付款数额, 累计付款, 款项. */
export const isSum = name => !UNSUMMED.test(name) && QUANTITY.test(compact(name)) && (isMoney(name) || /^(?:累计|已|实|共|总)?(?:付出|收到|支付|付|收|转账|汇出)$|^人民币$|总数$|款项|数额|(?:付|收|还|借|汇|转|打|欠|货|贷)款(?:总?额)?(?:[（(].*)?$|[付收转汇账水]额|[（(]万?元[）)]$/.test(name) && !/方|人(?!民币)|[账帐]号|卡|日|时间|式|状态|行|说明|备注|用途|单位|事由|原因|次|笔/.test(name));
const isTimes = name => /^(?:付款|收款|交易|转账|往来|流水|转入|转出|累计|合计|总)*(?:笔数|次数|交易数)(?:合计)?$|^(?:付|收|转)[款账]数$/.test(name);
/** The headings the program's sums can stand under. 万元 and any other unit are not among them. */
const PLAIN = /^(?:累计|合计|总)?(?:付款|收款|交易|转账|支付|往来|发生|转出|转入|支出|收入|付出|收到)?(?:总金额|金额|总额|合计|总计|额)(?:合计)?(?:\((?:元|人民币)\))?$/;
const TIMED = /[\d〇零一二两三四五六七八九十]\s*(?:年|月|日|号|季)|季度|半年|[今去前本上当][年月周]|[年月][初底末]|最近|过去|以来|[以之][前后]|前后|期间|Q[1-4]|(?:19|20)\d{2}(?!\d*(?:\.\d+)?\s*[元万笔])|(?<![\d.,])\d{1,2}[/-]\d{1,2}(?!\d)|近\s*[\d一二两三四五六七八九十半几]/;
const BLANK = /空白|空表|留空|空着|先不填|待填|以后再?填|手填|自己填|登记表|(?:做|要|建|制作|设计|来|给我)[^，。]{0,16}(?:模板|样表)/, NOT_BLANK = /(?:不要|不能|不得|别|没有|无)[^，。]{0,4}(?:空|留)|(?:按|照|套|(?<![费信])用)[^，。]{0,12}(?:模板|样表)/;
// 待补充 or a dash in place of an amount.
const HOLDER = /^(?:待.{0,4}|见.{0,6}|[-—–_\/.…]+|暂无|暂缺|未填|n\/?a|x{2,}|[?？]+)$/i;
// Said plainly to be nothing, of the one whose name stands beside it: 都不欠钱了, 结清了 at the end of a clause, 张三 0 元.
// With any doubt, wish or condition in the question it is not said: a nought too few is asked for again, one too many is
// a wrong amount in a file.
const NIL = /(?<![\d.,])0(?:\.0+)?\s*(?=元|[，。；,;\n]|$)|(?<![\d一二两三四五六七八九十百千万])零\s*元|(?:结清|还清|付清)了?\s*(?=[，。；,;\n]|$)|免费|(?:不欠|没有?欠)\s*(?:款|钱|债|账|了|(?=[，。；,;\n]|$))|不用[付还]/;
const NOT_NIL = /大于|高于|超过|不[为是]\s*[0零]|不要[写填有]|别[写填]|去掉|去除|排除|剔除|重新|重做|再做|再来|改|补上|不到|不足|其余|其他|怎么|为什么|[吗么]|是不是|[是能与]否|看看|查一?下|核实|核对|检查|显示|错|有误|不对|不能|不应|有问题|(?:未|没|不|否)[^，。；,;\n]{0,6}清|清了?没|(?:0|零)\s*元?的|(?:结清|还清|付清)的|(?:没|无|空|缺)[^，。]{0,8}(?:的|就|则|时)?[^，。]{0,6}(?:写|填|记|算|为|按|补)|小数/;
// An amount of money in the question, 5 万元 or >50000, is a limit on the payments; one on a sum of theirs is not.
const FIGURE = '(?![一二两三四]块(?!钱))(?:\\d[\\d,]*(?:\\.\\d+)?\\s*(?:多|余|来)?\\s*(?:[百千万亿wW]+\\s*(?:多|余)?\\s*(?:元|块)?|元|块)|[一二两三四五六七八九十壹贰叁肆伍陆柒捌玖拾][一二两三四五六七八九十百千万壹贰叁肆伍陆柒捌玖拾佰仟]*(?:多|余)?(?:元|块)|[一二两三四五六七八九十壹贰叁肆伍陆柒捌玖拾][一二两三四五六七八九十百千壹贰叁肆伍陆柒捌玖拾佰仟]*[千万])(?![笔人次字户])';
const LIMITED = new RegExp(`(?<![\\d.,])${FIGURE}|(?:[<>≥≤]=?|大于|高于|低于|小于|少于|超过|不到|不足|至少|最多|满)(?:等于)?\\s*[1-9][\\d,]{2,}(?![\\d,]*\\s*[字笔人次个天页])|上[百千万]+元|(?<![\\d.,-])(?!(?:19|20)\\d\\d(?!\\d))[1-9][\\d,]{2,}\\s*[到至~]\\s*[1-9][\\d,]{2,}(?![\\d,]*\\s*[字笔人次个天页])|[1-9][\\d,]{2,}\\s*(?:及|或)?\\s*(?:以上|以下)`, 'g'), SUMMED = /(?:合计|累计|总计|总额|总和|加起来)[^，。；\n笔次]{0,8}$/, STATED = /(?:一共|总共|共计)\s*(?:[付收转支还借欠汇][了到出给款]{0,2}|了|为|是)?\s*$/;
const limited = text => [...text.matchAll(LIMITED)].some(({index, 0: {length}}) => { const before = text.slice(0, index); return !SUMMED.test(before) && (!STATED.test(before) || /^[<>≥≤大高低小少超不至最满]/.test(text.slice(index)) || /以[上下内]/.test(text.slice(index, index + length + 6))); });

/** A time or a limit on the amounts that the question gives and these conditions do not hold, in words, or ''. */
export const omitted = (conditions, question = '') => [TIMED.test(question) && !conditions.when && '时间', limited(question) && !['over', 'at_least', 'under', 'at_most'].some(name => conditions[name] !== undefined) && '单笔金额'].filter(Boolean).join('和');
/** What a case_flows section says, without what is no condition. */
export const conditionsOf = ({show, order, limit, original, columns, ...rest} = {}) => rest;
/** Headings of payments with nothing below them, or a total alone. Not where the person wants a form to fill in. */
export const unfilled = (table, last) => !!table && Array.isArray(table.columns) && (!table.rows || Array.isArray(table.rows) && table.rows.every(row => Array.isArray(row) && (isTotal(label(row)) || row.every(empty))))
  && table.columns.some(one => isSum(nameOf(one))) && !(BLANK.test(last) && !NOT_BLANK.test(last));
const PAYMENT = /^(?:序号|用途|附言|状态|方向|收付(?:标志)?|交易(?:类型|方式|渠道))$/;
/**
 * Whether the rows of a model's table are payments that have no amount beside them. `flowing`: the program's own
 * table is in the file as well; `beside`: it is in the same section, so that a single heading of theirs tells. A column
 * with something else to say, 事项 or 地点, makes it a table of its own.
 */
export function amountless(table, beside, flowing, last = '') {
  if (!table || !Array.isArray(table.columns) || !Array.isArray(table.rows) || !table.rows.length || table.rows.some(row => !Array.isArray(row))) return false;
  const names = table.columns.map(nameOf), told = new Set(names.map(headingOf).filter(Boolean)), sides = ['付款方', '收款方', '付款账号', '收款账号'].filter(one => told.has(one)).length, single = told.has('时间') || told.has('交易流水号');
  const money = names.flatMap((name, at) => isSum(name) ? [at] : []), body = table.rows.filter(row => !isTotal(label(row)));
  if (money.length && body.every(row => money.some(at => !blank(row[at]) && (isFormula(row[at]) || decimal(row[at]))))) return false;
  if (names.some((name, at) => !headingOf(name) && !isSum(name) && !isTimes(name) && !PAYMENT.test(compact(name)) && !(isOpen(name) && (flowing || body.every(row => empty(row[at])))))) return false;
  if (sides && !single && !money.length && names.some(isTimes)) return !onlyCount(last);
  return beside ? sides > 0 || single : sides > 0 && single;
}
// Words where an amount should stand.
const worded = value => typeof value === 'string' && !isFormula(value) && !decimal(value) && !/\d/.test(value);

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
    const [line] = fits, agrees = (at, value) => blank(row[at]) || worded(row[at]) || isFormula(row[at]) || !!decimal(row[at]) && equal(decimal(row[at]), decimal(value));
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

/** Whether the rows are the single payments of a result, each of them once and in words of its own line. */
function listed(body, names, {rows, more, count}) {
  if (!Array.isArray(rows) || more || body.length !== count || body.length !== rows.length || !names.some(one => headingOf(one) === '金额')) return false;
  const left = [...rows], says = (value, one) => typeof one === 'string' && (compact(one) === compact(value) || bare(one) === bare(value) || /^\d{4}-\d\d-\d\d/.test(one) && String(value).trim().length >= 10 && compact(one).startsWith(compact(value)))
    || !empty(value) && decimal(value) && typeof one === 'string' && decimal(one) && equal(decimal(value), decimal(one));
  return body.every(row => {
    const at = left.findIndex(line => row.every((value, c) => empty(value) || headingOf(names[c]) === undefined && /^序号$/.test(names[c]) || line.some(one => says(value, one))));
    return at >= 0 && left.splice(at, 1).length > 0;
  });
}

/**
 * The table of a section, its figures taken from the books where they are the books' to give. `asked`: conditions the
 * model has read by for this question; `last`: the question, `recent`: with the one
 * before it, whose time still holds. Returns {table, from}: `from` is the program's result, or
 * null where the table is the model's.
 */
export async function withFigures(table, {asked, given, books, last = '', recent = last, told = '', carry}) {
  const whole = table && Array.isArray(table.columns) && Array.isArray(table.rows) && table.rows.length && table.rows.every(row => Array.isArray(row) && row.length === table.columns.length);
  if (!whole) return {table, from: null};
  const names = table.columns.map(nameOf);
  const total = [table.total ?? []].flat().map(one => String(one).trim()), ended = table.rows.length > 1 && isTotal(label(table.rows.at(-1)));
  const body = (ended ? table.rows.slice(0, -1) : table.rows).filter(row => row.some(one => !empty(one)));
  const of = test => names.flatMap((name, at) => test(name) ? [at] : []), money = of(isSum), counts = of(isTimes);
  if (!money.length && !counts.length || !body.length) return {table, from: null};
  // 免费 is what the person said, 由程序填写 is the model's own. What was read has words of its own as well.
  const none = (row, at) => blank(row[at]) || worded(row[at]) && !compact(told).includes(compact(row[at]));
  // Of amounts the person gave, one may be unknown to them: only the books have them all.
  // 收入 and 支出 side by side leave one of the two empty; a row with neither has no amount.
  const hollow = row => money.length > 0 && money.every(at => none(row, at)) || counts.some(at => none(row, at));
  const typed = body.some(row => money.some(at => { const value = !empty(row[at]) && decimal(row[at]); return value && value.units !== 0n && given && !given(value); }));
  const nothing = [...money, ...counts].find(at => body.every(row => none(row, at)) && (ended || total.includes(names[at]))), missing = nothing !== undefined || (books || asked.length ? body.some(hollow) : body.every(hollow));
  if (!typed && !missing) return {table, from: null};
  if (!typed && !asked.length && BLANK.test(last) && !NOT_BLANK.test(last)) return {table, from: null};
  const refused = new Set(), rights = new Map(), untimed = one => TIMED.test(recent) && !one.when;
  const unlimited = one => limited(recent) && !['over', 'at_least', 'under', 'at_most'].some(name => one[name] !== undefined), wider = one => untimed(one) || unlimited(one);
  if (carry) {
    const found = [];
    for (const one of asked) {
      // Asked about a time or a limit and read without one: these are other sums.
      if (wider(one)) continue;
      for (const conditions of one.by ? [one] : [one, {...one, by: '对方'}]) {
        let result = await carry({conditions});
        // The side the request names, whatever the model read by.
        if (result.right) { rights.set(one, conditionsOf(result.right)); result = await carry({conditions: result.right}); }
        // Of somebody else than the file or the section is called by.
        if (result.misnamed) { refused.add(one); break; }
        // A request that names no direction gets both, which this one table does not hold: the program builds them, as
        // long as every name of the table is met in them.
        if (result.split) {
          const met = new Set();
          for (const {conditions: way} of result.split) for (const line of (await carry({conditions: way, each: true})).sums ?? []) for (const value of line) { met.add(compact(value)); met.add(bare(value)); }
          if (body.every(row => row.every((value, c) => money.includes(c) || counts.includes(c) || empty(value) || met.has(compact(value))))) return {flows: {...one, columns: names}};
          refused.add(one);
          break;
        }
        if (result.refused) { refused.add(one); continue; }
        const fits = matched(table, result);
        // The single payments copied one by one, all of them: the program writes them itself.
        if (!fits && listed(body, names, result)) return {flows: {...one, columns: names, show: 'rows'}};
        if (!fits) continue;
        found.push({table: fits, from: result});
        break;
      }
    }
    // Two questions with two answers: the table does not say which it means.
    if (found.length && found.every(one => JSON.stringify(one.table) === JSON.stringify(found[0].table))) return found[0];
  }
  // A nought may be one the person gave to this name, as long as this question has not turned to the books.
  // One name in several rows, with a month beside it, speaks for none of them.
  const who = row => compact(row.find(one => !empty(one) && worded(one)) ?? label(row)), named = row => who(row) && compact(last).includes(who(row)) && body.filter(one => who(one) === who(row)).length === 1;
  // All noughts are a file gone wrong, unless of debts: there must be an amount beside them that the person gave as well.
  const figures = compact(last).replace(/[,，]/g, ''), dictated = /欠|清|债|免费/.test(last) || body.some(row => money.some(at => { const value = !empty(row[at]) && decimal(row[at]); return value && value.units !== 0n && new RegExp(`(?<![\\d.])${String(row[at]).replace(/[,，\s]/g, '').replace(/\.0+$/, '').replace(/[^\d.]/g, '').replaceAll('.', '\\.')}(?!\\d)`).test(figures); }));
  const nil = (row, at) => dictated && !empty(row[at]) && !!decimal(row[at]) && !asked.length && named(row) && NIL.test(last) && !NOT_NIL.test(last);
  if (!missing || body.every(row => [...(money.length && money.every(at => none(row, at) && !nil(row, at)) ? [1] : []), ...counts.filter(at => none(row, at) && !nil(row, at))].length === 0)) return {table, from: null};
  const at = nothing ?? [...money, ...counts].find(one => body.some(row => none(row, one)));
  // What was refused, or nothing asked at all, gives no example: without conditions it would be the whole case.
  const example = asked.find(one => !refused.has(one) && !wider(one)), wanted = example ? JSON.stringify({case_flows: {...rights.get(example) ?? example, show: 'sums'}}) : 'case_flows';
  throw new OfficeFileError(`表格的“${names[at]}”没有写数${nothing === undefined ? '' : '，合计会得 0'}。`
    + `本案流水的数不要留空，也不要自己填：把这一节的 table 删掉，换成 ${wanted}，条件照 case_db_summary 写${asked.some(untimed) ? '，用户说的时间写进 when' : ''}${asked.some(unlimited) ? '，用户限定了单笔金额就写进 at_least、over、at_most 或 under' : ''}，姓名、笔数、金额和合计都由程序写。要逐笔明细就把 show 写成 rows。不是本案流水的，写上用户给的数，没有就去掉这一列。`);
}

/** What the program can say of a table whose figures it took from the books. */
export const saidOf = ({title, notes}) => `数据范围：${title}` + (notes.length ? '\n说明：\n' + notes.join('\n') : '');
