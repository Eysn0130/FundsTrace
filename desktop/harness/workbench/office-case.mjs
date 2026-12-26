// What the case tools and the file tools of one Host share.
export const officeTools = ['make_office_file', 'edit_office_file', 'read_office_file'];
/** Agent -> (arguments, execution) reading records for a file, while a question holds the case's tools. */
export const caseRows = new WeakMap();
export const asksForFile = question => /word|excel|ppt|powerpoint|pdf|docx|xlsx|文档|文件|表格|报表|报告|幻灯|演示稿|导出|存成|存为|保存|另存|生成一[份个]|做一[份个张]|写一份/i.test(question);
/** Session -> what the program knows of the files of the turn that is under way; set by the office plugin. */
export const turnFiles = new Map();
const KIND = '(?:word|excel|pptx?|powerpoint|pdf|docx?|xlsx?|文档|文件|表格|报表|工作簿|幻灯片?|演示文?稿|[^\\s，。；、“”]+\\.(?:docx?|xlsx?|pptx?|pdf))';
const MADE = new RegExp(`(?:做|制作|生成|新建|创建|导出|输出|整理|汇总|写|另存|保存|存|转换?|换|改|合并|打印)(?:一下|好|成|为|到|出|进|在|个|一?[份个张篇])*[^。？?！!\\n]{0,14}?${KIND}`, 'i');
const CHANGED = new RegExp(`${KIND}[^。？?！!\\n]{0,30}?(?:改[成为]|改一?下|修改|替换|换成|删[掉去除]|加上|加一|补上|更新|转[成为换]|另存|保存[成为]|导出)`, 'i');
const ASKS = /(?:怎么|如何|怎样|为什么|哪些|哪个|哪份|是不是|有没有|多少|什么)|(?:里|中|里面)(?:写|说|提|有|是)|(?:读|看|总结|概括|介绍)(?:一下|一?遍)?[^。\n]{0,12}(?:文件|文档|\.\w{3,4})/;
/** Whether the words order a file to be made, changed or turned into another, and do not merely speak of one. */
export const ordersFile = question => {
  const each = String(question ?? '').normalize('NFKC').split(/[。？?！!；;\n]/);
  return each.some(one => (MADE.test(one) || CHANGED.test(one)) && !(ASKS.test(one) && !/(?:存成|存为|保存[成为]|另存|导出[成为到]|做成|写成|生成)/.test(one)));
};
