// What the case tools and the file tools of one Host share.
export const officeTools = ['make_office_file', 'edit_office_file', 'read_office_file'];
/** Agent -> (arguments, execution) reading records for a file, while a question holds the case's tools. */
export const caseRows = new WeakMap();
/** Agent -> {searched}, while a question names a document that the case's library holds. */
export const libraryFirst = new WeakMap();
export const asksForFile = question => /word|excel|ppt|powerpoint|pdf|docx|xlsx|文档|文件|表格|报表|报告|幻灯|演示稿|导出|存成|存为|保存|另存|生成一[份个]|做一[份个张]|写一份/i.test(question);
