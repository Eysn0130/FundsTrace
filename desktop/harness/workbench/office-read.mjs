// Reads Office files, and PDFs exported from them, for the program's own comparisons.
import { inflateSync } from 'node:zlib';
import { unzip } from './office-zip.mjs';

const TAG = /<(?:"[^"]*"|'[^']*'|[^'">])*>|[^<]+/g;
const NAMED = {amp: '&', lt: '<', gt: '>', quot: '"', apos: "'"};
export const decoded = text => text.replace(/&(?:#x([0-9a-f]+)|#(\d+)|(\w+));/gi, (all, hex, number, name) => hex ? String.fromCodePoint(parseInt(hex, 16)) : number ? String.fromCodePoint(+number) : NAMED[name] ?? all);
export const attribute = (tag, name) => { const found = new RegExp(`\\s${name}\\s*=\\s*("([^"]*)"|'([^']*)')`).exec(tag); return found ? decoded(found[2] ?? found[3]) : undefined; };

/** Walk tags in order: on(name, tag, closing, empty) and text(words). Names keep their prefix off. */
function walk(source, on, text) {
  for (const [part] of String(source).matchAll(TAG)) {
    if (part[0] !== '<') { text?.(decoded(part)); continue; }
    const found = /^<(\/?)(?:[\w.-]+:)?([\w.-]+)/.exec(part);
    if (found) on(found[2], part, !!found[1], part.endsWith('/>'));
  }
}
/** Whether every tag of a part is closed in its order. */
export function tagged(source) {
  const open = [];
  if (/<!\[CDATA|<!--/.test(source)) return true;
  for (const [tag, name] of source.matchAll(/<(?!\?)(\/?[^\s/>]+)(?:"[^"]*"|'[^']*'|[^'">])*>/g)) {
    if (name[0] === '/') { if (open.pop() !== name.slice(1)) return false; } else if (!tag.endsWith('/>')) open.push(name);
  }
  return !open.length && !/&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[\da-fA-F]+);)/.test(source);
}
const part = (files, name) => { const found = files.get(name); if (!found) throw Error('missing ' + name); return found.toString('utf8'); };
const links = (files, name) => {
  const out = new Map(), at = name.lastIndexOf('/'), folder = name.slice(0, at + 1), found = files.get(folder + '_rels/' + name.slice(at + 1) + '.rels');
  if (found) walk(found, (tag, raw) => {
    if (tag !== 'Relationship' || attribute(raw, 'TargetMode') === 'External') return;
    const target = attribute(raw, 'Target'), steps = target.startsWith('/') ? [] : folder.split('/').filter(Boolean);
    for (const step of target.split('/').filter(Boolean)) if (step === '..') steps.pop(); else if (step !== '.') steps.push(step);
    out.set(attribute(raw, 'Id'), steps.join('/'));
  });
  return out;
};

/**
 * [{name, part, cells: Map(ref -> {type, value, formula, format, style}), hidden}]; value is the text the file holds,
 * null if none. `others` names the sheets that hold no cells, `mac` a workbook that counts its days from 1904.
 */
export function readXlsx(bytes, limit) {
  const files = unzip(bytes, limit), book = part(files, 'xl/workbook.xml'), linked = links(files, 'xl/workbook.xml'), sheets = [], shared = [], formats = [], custom = new Map();
  if (files.has('xl/sharedStrings.xml')) {
    let inside = false, phonetic = false;
    walk(files.get('xl/sharedStrings.xml'), (tag, raw, closing, empty) => {
      if (tag === 'si' && !closing) shared.push('');
      if (tag === 'rPh') phonetic = !closing;
      if (tag === 't') inside = !closing && !empty && !phonetic;
    }, words => { if (inside) shared[shared.length - 1] += words; });
  }
  if (files.has('xl/styles.xml')) {
    let cells = false;
    walk(files.get('xl/styles.xml'), (tag, raw, closing) => {
      if (tag === 'numFmt') custom.set(attribute(raw, 'numFmtId'), attribute(raw, 'formatCode'));
      if (tag === 'cellXfs') cells = !closing;
      if (tag === 'xf' && cells && !closing) { const id = attribute(raw, 'numFmtId') ?? '0'; formats.push(custom.get(id) ?? id); }
    });
  }
  sheets.others = [];
  walk(book, (tag, raw) => {
    if (tag === 'workbookPr') sheets.mac = /^(?:1|true)$/.test(attribute(raw, 'date1904') ?? '');
    if (tag !== 'sheet') return;
    const name = linked.get(attribute(raw, 'r:id') ?? attribute(raw, '\\w+:id')), cells = new Map();
    if (!name?.includes('worksheets/')) { sheets.others.push(attribute(raw, 'name')); return; }
    let cell = null, into = null, row = 0, column = 0;
    walk(part(files, name), (tag, raw, closing, empty) => {
      if (tag === 'row' && !closing) { row = +(attribute(raw, 'r') ?? row + 1); column = 0; }
      if (tag === 'c' && !closing) {
        const ref = attribute(raw, 'r');
        column = ref ? columnOf(ref) : column + 1;
        cell = {ref: ref ?? letters(column) + row, type: attribute(raw, 't') ?? 'n', style: +(attribute(raw, 's') ?? 0), value: null, formula: null};
        cell.format = formats[cell.style] ?? '0';
        cells.set(cell.ref, cell);
      }
      if (['v', 'f', 't'].includes(tag)) {
        into = closing || empty ? null : tag === 'f' ? 'formula' : 'value';
        if (cell && tag === 'f' && !closing) cell.formula ??= '';
      }
      if (tag === 'c' && (closing || empty)) {
        if (cell.type === 's' && cell.value !== null) cell.value = shared[+cell.value] ?? null;
        cell.text = ['s', 'inlineStr', 'str'].includes(cell.type);
        // Excel spells characters XML cannot hold as _x000D_.
        if (cell.text && cell.value) cell.value = cell.value.replace(/_x([\da-f]{4})_/gi, (_, code) => String.fromCharCode(parseInt(code, 16)));
        // A formula may well give no words at all.
        if (cell.type === 'str' && cell.formula !== null) cell.value ??= '';
        cell = null;
      }
    }, words => { if (cell && into) cell[into] = (cell[into] ?? '') + words; });
    sheets.push({name: attribute(raw, 'name'), part: name, cells, hidden: /hidden/i.test(attribute(raw, 'state') ?? '')});
  });
  sheets.files = files;
  return sheets;
}
/** What stands beside the cells of a sheet: {notes: [[ref, words]], drawn: how many pictures, charts and shapes}. */
export function besides({files}, name) {
  const notes = [];
  let drawn = 0;
  for (const target of links(files, name).values()) {
    const source = files.get(target)?.toString('utf8');
    if (!source) continue;
    if (/\/drawings\/drawing[^/]*\.xml$/i.test(target)) walk(source, (tag, raw, closing) => { if (!closing && ['pic', 'sp', 'graphicFrame', 'cxnSp'].includes(tag)) drawn++; });
    // Threaded comments are kept a second time as plain ones.
    if (/\/(?:comments\/)?comments?\d*\.xml$/i.test(target)) {
      let ref = null, words = '', taking = false;
      walk(source, (tag, raw, closing, empty) => {
        if (tag === 'comment') { if (!closing) { ref = attribute(raw, 'ref'); words = ''; } else if (words.trim()) notes.push([ref, words.trim()]); }
        if (tag === 't') taking = !closing && !empty;
      }, text => { if (taking) words += text; });
    }
  }
  return {notes, drawn};
}
export const letters = n => { let out = ''; for (; n > 0; n = Math.floor((n - 1) / 26)) out = String.fromCharCode(65 + (n - 1) % 26) + out; return out; };
export const columnOf = ref => [.../^[A-Z]+/.exec(ref)[0]].reduce((n, char) => n * 26 + char.charCodeAt(0) - 64, 0);

/** Paragraphs and tables in order: [{text} | {table: [[text]]}]. Works for the body of a Word file and one slide. */
export function readBlocks(source) {
  const out = [], stack = [];
  let words = null, taking = false;
  const put = text => { const top = stack.at(-1); if (top) { const row = top.at(-1); row[row.length - 1] = row.at(-1) === null ? text : row.at(-1) + '\n' + text; } else out.push({text}); };
  walk(source, (tag, raw, closing, empty) => {
    if (tag === 'tbl') { if (!closing) stack.push([]); else { const table = stack.pop(); if (stack.length) put(table.flat().join('\n')); else out.push({table: table.map(row => row.map(cell => cell ?? ''))}); } }
    else if (tag === 'tr' && !closing) stack.at(-1)?.push([]);
    else if (tag === 'tc' && !closing) stack.at(-1)?.at(-1)?.push(null);
    else if (tag === 'p' && (closing || empty)) { put(words ?? ''); words = null; }
    else if (tag === 'p') words = '';
    else if (tag === 't') taking = !closing && !empty;
    else if ((tag === 'br' || tag === 'cr') && words !== null) words += '\n';
    else if (tag === 'tab' && words !== null && !/:tabs/.test(raw) && !attribute(raw, 'w:val')) words += '\t';
  }, text => { if (taking && words !== null) words += text; });
  return out;
}
export const readDocx = bytes => readBlocks(part(unzip(bytes), 'word/document.xml'));
/** Slides in the order they are shown, each as blocks. */
export function readPptx(bytes) {
  const files = unzip(bytes), linked = links(files, 'ppt/presentation.xml'), slides = [];
  walk(part(files, 'ppt/presentation.xml'), (tag, raw) => { if (tag === 'sldId') slides.push(readBlocks(part(files, linked.get(attribute(raw, 'r:id'))))); });
  return slides;
}

/** All words of a PDF in the order they are drawn, read through each font's own ToUnicode table. */
export function readPdf(bytes) {
  const raw = Buffer.from(bytes).toString('latin1'), objects = new Map();
  if (!raw.startsWith('%PDF-')) throw Error('not a pdf');
  const inflate = (head, body) => /\/FlateDecode/.test(head) ? inflateSync(Buffer.from(body, 'latin1')).toString('latin1') : body;
  const streamOf = text => {
    const at = text.search(/stream\r?\n/);
    if (at < 0) return null;
    const head = text.slice(0, at), start = at + /stream\r?\n/.exec(text.slice(at))[0].length, size = /\/Length\s+(\d+)(\s+\d+\s+R)?/.exec(head);
    const length = size?.[2] ? +(/^\s*(\d+)/.exec(objects.get(+size[1]) ?? '')?.[1] ?? NaN) : +(size?.[1] ?? NaN);
    return {head, body: () => inflate(head, Number.isFinite(length) ? text.slice(start, start + length) : text.slice(start, text.lastIndexOf('endstream')).replace(/\r?\n$/, ''))};
  };
  const start = /(?:^|[\r\n])(\d+) 0 obj/g;
  for (let found; (found = start.exec(raw));) {
    const from = start.lastIndex, body = raw.slice(from), plainEnd = body.indexOf('endobj'), stream = body.search(/stream\r?\n/);
    // A stream may hold the word endobj by chance: its end is looked for after endstream.
    const end = stream >= 0 && stream < plainEnd ? body.indexOf('endobj', body.indexOf('endstream', stream)) : plainEnd;
    objects.set(+found[1], body.slice(0, end < 0 ? undefined : end));
    start.lastIndex = from + Math.max(end, 0);
  }
  for (const text of [...objects.values()]) {
    if (!/\/Type\s*\/ObjStm/.test(text.slice(0, 400))) continue;
    const {head, body} = streamOf(text), inside = body(), count = +/\/N\s+(\d+)/.exec(head)[1], first = +/\/First\s+(\d+)/.exec(head)[1], places = inside.slice(0, first).trim().split(/\s+/).map(Number);
    for (let at = 0; at < count; at++) objects.set(places[2 * at], inside.slice(first + places[2 * at + 1], at + 1 < count ? first + places[2 * at + 3] : undefined));
  }
  const reference = (text, key) => { const found = new RegExp(`/${key}\\s+(\\d+)\\s+0\\s+R`).exec(text); return found ? objects.get(+found[1]) : undefined; };
  const wide16 = hex => hex.replace(/[^0-9a-f]/gi, '').match(/.{4}/g)?.map(one => String.fromCharCode(parseInt(one, 16))).join('') ?? '';
  const fonts = new Map();
  const fontOf = number => {
    if (fonts.has(number)) return fonts.get(number);
    const text = objects.get(number) ?? '', table = new Map(), unicode = reference(text, 'ToUnicode');
    if (unicode) {
      const map = streamOf(unicode).body();
      for (const [, body] of map.matchAll(/beginbfchar([\s\S]*?)endbfchar/g)) for (const [, from, to] of body.matchAll(/<([^>]+)>\s*<([^>]*)>/g)) table.set(parseInt(from, 16), wide16(to));
      for (const [, body] of map.matchAll(/beginbfrange([\s\S]*?)endbfrange/g)) for (const [, from, to, one, list] of body.matchAll(/<([^>]+)>\s*<([^>]+)>\s*(?:<([^>]+)>|\[([^\]]*)\])/g)) {
        const items = list?.match(/<[^>]*>/g);
        for (let code = parseInt(from, 16), at = 0; code <= parseInt(to, 16); code++, at++) table.set(code, items ? wide16(items[at] ?? '') : wide16(one).slice(0, -1) + String.fromCharCode(wide16(one).slice(-1).charCodeAt(0) + at));
      }
    }
    fonts.set(number, {table, double: /\/Type0/.test(text)});
    return fonts.get(number);
  };
  const pages = [];
  const tree = text => {
    if (/\/Kids/.test(text)) { for (const [, number] of /\/Kids\s*\[([^\]]*)\]/.exec(text)[1].matchAll(/(\d+)\s+0\s+R/g)) tree(objects.get(+number)); } else pages.push(text);
  };
  const root = [...objects.values()].find(text => /\/Type\s*\/Catalog/.test(text));
  tree(reference(root, 'Pages'));
  const strings = {n: '\n', r: '\r', t: '\t', b: '\b', f: '\f'};
  const words = pages.map(page => {
    const resources = reference(page, 'Resources') ?? page, fontList = reference(resources, 'Font') ?? /\/Font\s*<<([\s\S]*?)>>/.exec(resources)?.[1] ?? '';
    const named = new Map([...fontList.matchAll(/\/(\S+)\s+(\d+)\s+0\s+R/g)].map(([, name, number]) => [name, +number]));
    const contents = /\/Contents\s*(?:\[([^\]]*)\]|(\d+)\s+0\s+R)/.exec(page), numbers = contents?.[1]?.match(/\d+(?=\s+0\s+R)/g) ?? [contents?.[2]];
    const source = numbers.filter(Boolean).map(number => streamOf(objects.get(+number)).body()).join('\n');
    let font = null, out = '', instead = null, muted = 0;
    const marked = [], unescaped = text => text.replace(/\\(?:([0-7]{1,3})|([\s\S]))/g, (_, octal, one) => octal ? String.fromCharCode(parseInt(octal, 8)) : strings[one] ?? one);
    const take = codes => { if (!muted) for (const code of codes) out += font?.table.get(code) ?? (font?.table.size ? '' : String.fromCharCode(code)); };
    const show = bytes => take(font?.double ? (bytes.match(/[\s\S]{2}/g) ?? []).map(two => two.charCodeAt(0) * 256 + two.charCodeAt(1)) : [...bytes].map(one => one.charCodeAt(0)));
    for (const found of source.matchAll(/\/ActualText\s*(?:<([^>]*)>|\(((?:\\[\s\S]|[^\\()])*)\))|\b(BDC|BMC|EMC)\b|\/(\S+)\s+-?[\d.]+\s+Tf|<([0-9a-fA-F\s]+)>|\(((?:\\[\s\S]|[^\\()])*)\)|\b(ET|Td|TD|T\*)\b/g)) {
      const [, hex, words, mark, name, codes, plain] = found;
      if (hex !== undefined || words !== undefined) {
        // What the glyphs that follow stand for, as the maker of the file says it.
        const bytes = words === undefined ? Buffer.from(hex.replace(/\s/g, ''), 'hex') : Buffer.from(unescaped(words), 'latin1');
        instead = bytes[0] === 0xfe && bytes[1] === 0xff ? wide16(bytes.toString('hex', 2)) : bytes.toString('latin1');
      } else if (mark === 'EMC') { if (marked.pop()) muted--; }
      else if (mark) {
        const said = mark === 'BDC' && instead !== null;
        if (said) { if (!muted) out += instead; muted++; }
        marked.push(said);
        instead = null;
      } else if (name) font = named.has(name) ? fontOf(named.get(name)) : null;
      else if (codes) show(Buffer.from(codes.replace(/\s/g, ''), 'hex').toString('latin1'));
      else if (plain !== undefined) show(unescaped(plain));
      else out += ' ';
    }
    return out;
  });
  return {pages: pages.length, text: words.join('\n')};
}
