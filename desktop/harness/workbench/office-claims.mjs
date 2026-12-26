// What the last words of a turn say was saved, so that the program can hold it against the files that are there.
const VERB = /保存|存入|存到|存放|存好|存为|存成|存在(?=本案|桌面|文件夹|[A-Za-z]\s*盘)|另存|生成|创建|写入|写好|导出|做好|放在|放到|新建/g;
// Said of what may be, will be or did not happen.
const NOT_DONE = /(?:没有?|未能?|无法|不能|不会|失败|是否|如果|若|要不要|需要|可以?|请|(?<!已)将|会|想|准备|建议|打算|正在|即将|能够?|要)[^，,]{0,8}$/, FAILED = /^[^，,]{0,3}(?:失败|不成功|不了|出错)/;
const NAME = /[^\s"“”'‘’`《》<>|*?:：,，。；;！!()（）[\]【】]+\.(?:docx?|xlsx?|pptx?|pdf)(?![a-z0-9])/gi;
const SOURCE = /(?:根据|按照?|依据|读取|读了|参照|对照|对比|基于|打开|从|由)\s*(?:[本这]\S{0,4}的?\s*)?["“《`「*]*$/, MOVED = /(?:把|将)\s*["“《`「*]*$/;
// A name the words before it ran into: 已根据流水.xlsx. With a saving word inside, it is what was made.
// 按月汇总 and 对比表 are names of their own.
const RUN_IN = /^(?:(?:我|现)?已经?|我|现)(?:根据|按照?|依据|读取|读了|参照|对照|对比|基于|打开|从)|^(?:根据|按照|依据|读取|读了|参照|基于|打开)/;
// Before a name that comes ahead of the saving word: 用流水.xlsx生成了报告. 费用清单.xlsx and 对账单.xlsx are names of their own.
const FROM = /(?:^|[^\p{L}\p{N}])(?:我|现)?(?:已经?)?(?:按照?|从|根据|依据|参照|参考|结合|读取|基于|打开|通过|使用|利用|用|由|以|针对|对)$/u;
const OWN = /^[^\p{L}\p{N}]?对(?:账[单表]|比|照(?!片))/u;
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
function known(upTo, files, source) {
  const text = upTo.normalize('NFKC').toLowerCase();
  return files.some(one => {
    const whole = flat(one.name);
    return [whole, whole.replace(/x$/, '')].some(name => {
      let at = text.length, left = name.length;
      while (left && at) { const char = text[--at]; if (/\s/.test(char)) continue; if (char !== name[--left]) return false; }
      // A name that goes on to the left is another file's, unless what stands there is only how the sentence runs.
      if (!left && source && FROM.test(text.slice(0, at)) && !OWN.test(text.slice(Math.max(0, at - 2)))) return true;
      // 已制作报告.docx, 流水.xlsx制作报告.docx, 用Word制作报告.docx, but 工作报告.docx and 视频制作报告.docx.
      if (!left && /(?:已经?制|\.(?:docx?|xls[xm]?|pptx?|pdf|csv|txt)制|(?:用|通过)[a-z][a-z0-9.+-]*制|存)作$/.test(text.slice(0, at))) return true;
      return !left && !/[\p{L}\p{N}_-]/u.test((text[at - 1] ?? '').replace(/[为到了成是在件名叫即把将存出建入好和与及或档格告表稿份]/, ''));
    });
  });
}
/** Whether the name is one the file was made from: named so, or in a list that begins so. */
function isSource(before, name) {
  if (RUN_IN.test(name) && name.search(VERB) < 0) return true;
  before = before.slice(-300);
  for (let more; (more = /^(.*?)[^\s"“”《》`]+\.[a-z]{3,4}["”》`」*]*\s*(?:和|与|及|、|以及)\s*["“《`「*]*$/i.exec(before));) before = more[1];
  return SOURCE.test(before);
}

/** {missing: [{name, elsewhere}], nameless}: files said to be saved that are not among `files`; a file saved without a name. */
export function claims(text, files) {
  const missing = [];
  let nameless = false, named = false;
  for (const {text: clause, listed} of clauses(text)) {
    const verb = listed ? 0 : done(clause);
    // Who made a document, and what the knowledge base holds, is no claim of this turn's.
    if (verb === null || /(?<!已[^，,]{0,2})由[^，,]{1,12}(?:创建|生成|导出|制作|新建)|(?:生成|创建|导出)于|知识库/.test(clause)) continue;
    const names = [...clause.matchAll(NAME)].map(one => ({name: one[0], at: one.index, before: clause.slice(0, one.index)}))
      // 报告.docx 的合计, 报告.docx 中: something of the file, not the file.
      .filter(one => !/^["”》`」*]*\s*(?:的(?!\s*(?:新|电子)?\s*(?:文件|文档|表格|报告|报表|工作簿|演示|幻灯|excel|word|ppt|pdf))|中|里)/i.test(clause.slice(one.at + one.name.length)) || /(?:名为|名叫|名是|叫做?|命名为)\s*["“《`「*]*$/.test(one.before));
    // 把 流水.xlsx 转成 报告.pdf: the second one is new.
    const turned = one => MOVED.test(one.before) && names.some(other => other.at > one.at && /转|换成|导出|另存|存为|存成|做成|整理/.test(clause.slice(one.at + one.name.length, other.at)));
    const after = names.filter(one => (one.at >= verb || one.at + one.name.length > verb) && !isSource(one.before, one.name) && !turned(one));
    const chosen = after.length ? after : names.filter(one => (!isSource(one.before, one.name) || MOVED.test(one.before)) && !turned(one));
    if (names.length || new RegExp(NAME.source, 'i').test(clause)) named = true; else if (FILE.test(clause) && /已|了|完成|成功/.test(clause)) nameless = true;
    for (const {name, at} of chosen) {
      if (known(clause.slice(0, at + name.length), files, !listed && at + name.length <= verb)) continue;
      const last = name.split(/[\\/]/).at(-1), word = [...last.matchAll(VERB)].at(-1), bare = word ? last.slice(word.index + word[0].length).replace(/^[为到了成在]+/, '') || last : last;
      if (!missing.some(one => one.name === bare)) missing.push({name: bare, elsewhere: /桌面|下载|我的文档|[A-Za-z]\s*盘|[A-Za-z]:[\\/]|\\\\/.test(clause)});
    }
  }
  return {missing, nameless: nameless && !named};
}
