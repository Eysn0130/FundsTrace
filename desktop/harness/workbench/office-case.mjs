// What the case tools and the file tools of one Host share.
export const officeTools = ['make_office_file', 'edit_office_file', 'read_office_file'];
/** Agent -> (arguments, execution) reading records for a file, while a question holds the case's tools. */
export const caseRows = new WeakMap();
/** Agent -> {searched}, while a question names a document that the case's library holds. */
export const libraryFirst = new WeakMap();
export const asksForFile = question => /word|excel|ppt|powerpoint|pdf|docx|xlsx|文档|文件|表格|报表|报告|幻灯|演示稿|导出|存成|存为|保存|另存|生成一[份个]|做一[份个张]|写一份/i.test(question);
/** Session -> what the program knows of the files of the turn that is under way; set by the office plugin. */
export const turnFiles = new Map();
const KIND = '(?:word|excel|pptx?|powerpoint|pdf|docx?|xlsx?|文档|文件(?!夹)|表格|报表|工作簿|幻灯片?|演示文?稿|[^\\s，。；、“”]+\\.(?:docx?|xlsx?|pptx?|pdf))';
const A = '一?[份个张篇]', NEAR = `(?!过|了|的)[^的。？?！!\\n]{0,4}?(?:的)?[^。？?！!\\n]{0,12}?${KIND}`;
const MADE = new RegExp(`(?:(?:做|写|整理|汇总|合并)(?:一下)?(?:成|为|到|出|进|${A})|制作|生成|新建|创建|导出|输出|另存|保存|存(?:成|为|到|进|一)|转(?:换)?(?:成|为|到)|换成|改成|(?:给我|要|来|列|出|弄|搞)(?:一下)?${A})${NEAR}|(?:用|做|存|转|放(?:到|进))\\s*(?:一下|个)?\\s*(?:word|excel|pptx?|powerpoint|pdf)(?!\\s*(?:文件|文档|表格?)?\\s*(?:的|中|上|里(?!\\s*$)|[^\\s，。]{1,8}里))`, 'i');
const CHANGED = new RegExp(`${KIND}[^。？?！!\\n]{0,30}?(?:改[成为]|替换[成为]|换成|删[掉去除]|转[成为换]|另存|保存[成为])|(?:把|将|在|给)[^。？?！!\\n]{0,20}${KIND}[^。？?！!\\n]{0,30}?(?:改一?下|修改|更新|加上|加一|补上)(?!过|了)`, 'i');
const NOT = /(?:不用|不要|不必|不需要?|无需|别(?!忘)|先不|勿|不想)[^，。,]{0,8}(?:做|制作|生成|新建|创建|导出|输出|存|写|转|改|文件)/;
const ASKS = /怎么|如何|怎样|为什么|哪[些个份一]|是不是|是否|有没有|对得上|多少|什么|吗\s*$|了没有?$|(?:里|中|里面)(?:写|说|提|有|是)/, PLEASE = /能不能|能否|可以|可否|帮|请/;
/**
 * Whether the words order a file to be made, changed or turned into another, and do not merely speak of one. Part by
 * part: 不用做文件，直接告诉我 orders none.
 */
export const ordersFile = question => parts(question).some(one => MADE.test(one) || CHANGED.test(one));
/**
 * The same for a new file that is to be Word, Excel, PowerPoint or PDF. 文档 说明.md and 表格 付款.csv are none, nor is
 * 生成 Excel 的脚本 统计.py. In doubt one is ordered: what is then said, that none was made, is true all the same.
 */
export const ordersOffice = question => parts(question).some(one => {
  const found = MADE.exec(one), rest = found ? one.slice(found.index) : '';
  return NAMED.test(rest) || OFFICE.test(found?.[0] ?? '') && !/\.[a-z]\w{0,4}(?!\w)/i.test(rest);
});
const NAMED = /\.(?:docx?|xlsx?|pptx?|pdf)(?!\w)|(?:word|excel|powerpoint|pptx?|pdf|docx?|xlsx?|工作簿|幻灯片?|演示文?稿)(?!\w|\s*的[^，。\s]{0,6}(?:脚本|程序|代码|宏))/i;
export const OFFICE = /word|excel|ppt|powerpoint|pdf|docx|xlsx|(?<!文本)文档|表格|报表|工作簿|幻灯|演示/i;
const parts = question => String(question ?? '').normalize('NFKC').split(/(?<=[。？?！!；;\n，,])/).map(part => part.replace(/[。？?！!；;\n，,]+$/, '')).filter(one => !NOT.test(one) && !(ASKS.test(one) && !PLEASE.test(one)));
