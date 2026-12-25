// What the last words of a turn say was saved, so that the program can hold it against the files that are there.
const VERB = /保存|存入|存到|存放|存好|存为|存成|存在(?=本案|桌面|文件夹|[A-Za-z]\s*盘)|另存|生成|创建|写入|写好|导出|做好|放在|放到|新建/g;
// Said of what may be, will be or did not happen.
const NOT_DONE = /(?:没有?|未能?|无法|不能|不会|失败|是否|如果|若|要不要|需要|可以?|请|(?<!已)将|会|想|准备|建议|打算|正在|即将|能够?|要)[^，,]{0,8}$/, FAILED = /^[^，,]{0,3}(?:失败|不成功|不了|出错)/;
const NAME = /[^\s"“”'‘’`《》<>|*?:：,，。；;！!()（）[\]【】]+\.(?:docx?|xlsx?|pptx?|pdf)(?![a-z0-9])/gi;
const SOURCE = /(?:根据|按照?|依据|读取|读了|参照|对照|对比|基于|打开|从|由)\s*(?:[本这]\S{0,4}的?\s*)?["“《`「*]*$/, MOVED = /(?:把|将)\s*["“《`「*]*$/;
const FILE = /文件|文档|表格|报告|报表|PPT|演示稿|幻灯片|Excel|Word|PDF/i;
const flat = text => text.normalize('NFKC').replace(/\s+/g, '').toLowerCase();

function* clauses(text) {
  let listing = false;
  for (const line of text.split('\n')) {
    const item = /^\s*(?:[-*•·]|\d+[.、)）])?\s*/.exec(line)[0].length;
    if (listing && line.trim()) {
      const names = [...line.matchAll(NAME)];
      if (names.length && (item || !line.slice(0, names[0].index).replace(/[\s*`《“"]/g, ''))) { yield {text: line.slice(item), listed: true}; continue; }
    }
    if (line.trim()) listing = false;
    for (const sentence of line.match(/[^。！？!?；;]+[。！？!?；;]?/g) ?? []) {
      if (/[？?]$|吗\s*[？?。]?$/.test(sentence)) continue;
      for (const one of sentence.split(/[，,]/)) yield {text: one, listed: false};
    }
    if (/[:：]\s*\**\s*$/.test(line)) listing = done(line) !== null;
  }
}
/** The place behind the first saving word of a clause that says it is done, or null. */
function done(clause) {
  for (const found of clause.matchAll(VERB)) if (!NOT_DONE.test(clause.slice(0, found.index)) && !FAILED.test(clause.slice(found.index + found[0].length))) return found.index + found[0].length;
  return null;
}
/** Whether the name that ends here is one of these files, also where its own blanks or the words before it ran into it. */
function known(upTo, files) {
  const all = flat(upTo);
  return files.some(one => { const name = flat(one.name); return [name, name.replace(/x$/, '')].some(name => all.endsWith(name) && !/[\p{L}\p{N}_-]/u.test((all.at(-name.length - 1) ?? '').replace(/[为到了成是在件名叫即把将作]/, ''))); });
}

/** {missing: [{name, elsewhere}], nameless}: files said to be saved that are not among `files`; a file saved without a name. */
export function claims(text, files) {
  const missing = [];
  let nameless = false, named = false;
  for (const {text: clause, listed} of clauses(text)) {
    const verb = listed ? 0 : done(clause);
    if (verb === null) continue;
    const names = [...clause.matchAll(NAME)].map(one => ({name: one[0], at: one.index, before: clause.slice(0, one.index)}));
    const after = names.filter(one => (one.at >= verb || one.at + one.name.length > verb) && !SOURCE.test(one.before));
    const chosen = after.length ? after : names.filter(one => !SOURCE.test(one.before) || MOVED.test(one.before));
    if (names.length) named = true; else if (FILE.test(clause) && /已|了|完成|成功/.test(clause)) nameless = true;
    for (const {name, at} of chosen) {
      if (known(clause.slice(0, at + name.length), files)) continue;
      const last = name.split(/[\\/]/).at(-1), word = [...last.matchAll(VERB)].at(-1), bare = word ? last.slice(word.index + word[0].length).replace(/^[为到了成在]+/, '') || last : last;
      if (!missing.some(one => one.name === bare)) missing.push({name: bare, elsewhere: /桌面|下载|我的文档|[A-Za-z]\s*盘|[A-Za-z]:[\\/]|\\\\/.test(clause)});
    }
  }
  return {missing, nameless: nameless && !named};
}
