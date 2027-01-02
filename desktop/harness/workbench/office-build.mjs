// Word, Excel and PowerPoint files from data. One plain layout for each, so the model fills in content and no code.
import { zip } from './office-zip.mjs';
import { OfficeFileError } from './office-paths.mjs';
import { lettersOf, plain, shown } from './office-values.mjs';

export const xml = text => String(text).replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n';
const REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships', PKG = 'http://schemas.openxmlformats.org/package/2006';
const rels = list => HEAD + `<Relationships xmlns="${PKG}/relationships">` + list.map(([type, target], at) => `<Relationship Id="rId${at + 1}" Type="${REL}/${type}" Target="${target}"/>`).join('') + '</Relationships>';
const types = list => HEAD + `<Types xmlns="${PKG}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>`
  + list.map(([part, type]) => `<Override PartName="/${part}" ContentType="application/vnd.openxmlformats-officedocument.${type}+xml"/>`).join('') + '</Types>';
const FONT = '微软雅黑', NUMERIC = new Set(['amount', 'integer', 'number', 'percent']);
const wide = text => [...String(text)].reduce((n, char) => n + (char.codePointAt(0) > 0x2e7f ? 2 : 1), 0);

// ---- Excel ----------------------------------------------------------------
// cellXfs of `styles`, by name.
const STYLE = {plain: 0, head: 1, text: 2, integer: 3, amount: 4, long: 5, percent: 6, date: 7, time: 8, integerTotal: 9, amountTotal: 10, longTotal: 11, textTotal: 12, number: 13, numberTotal: 14, headItalic: 15};
const styles = () => HEAD + `<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><numFmts count="3"><numFmt numFmtId="164" formatCode="yyyy\\-mm\\-dd"/><numFmt numFmtId="165" formatCode="yyyy\\-mm\\-dd\\ hh:mm:ss"/><numFmt numFmtId="166" formatCode="#,##0.00########"/></numFmts>`
  + `<fonts count="3"><font><sz val="11"/><name val="${FONT}"/></font><font><b/><sz val="11"/><name val="${FONT}"/></font><font><b/><i/><sz val="11"/><name val="${FONT}"/></font></fonts>`
  + '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FFE8EDF3"/></patternFill></fill></fills>'
  + '<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border><border><left/><right/><top style="thin"><color rgb="FF8A94A0"/></top><bottom/><diagonal/></border></borders>'
  + '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="16">'
  + [[0, 0, 0, 0], [0, 1, 2, 0], [49, 0, 0, 0], [3, 0, 0, 0], [4, 0, 0, 0], [166, 0, 0, 0], [10, 0, 0, 0], [164, 0, 0, 0], [165, 0, 0, 0], [3, 1, 0, 1], [4, 1, 0, 1], [166, 1, 0, 1], [49, 1, 0, 1], [0, 0, 0, 0], [0, 1, 0, 1], [0, 2, 2, 0]]
    .map(([format, font, fill, border], at) => `<xf numFmtId="${format}" fontId="${font}" fillId="${fill}" borderId="${border}" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1"${[1, 2, 15].includes(at) ? ` applyAlignment="1"><alignment vertical="top"${at === 2 ? ' wrapText="1"' : ''}/></xf>` : '/>'}`).join('')
  + '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>';

function styleOf(cell, type, total) {
  if (cell.kind === 'date') return cell.timed ? STYLE.time : STYLE.date;
  if (cell.kind === 'text') return total ? STYLE.textTotal : STYLE.text;
  const long = type === 'amount' && cell.value?.scale > 2 && !/^0*$/.test(plain(cell.value).split('.')[1].slice(2));
  const name = type === 'percent' ? 'percent' : ['number', 'year'].includes(type) ? 'number' : type === 'integer' ? 'integer' : long ? 'long' : 'amount';
  return STYLE[total && name !== 'percent' ? name + 'Total' : name];
}
export const textCell = (ref, style, text) => `<c r="${ref}"${style ? ` s="${style}"` : ''} t="inlineStr"><is><t xml:space="preserve">${xml(text).replace(/_(?=x[\da-f]{4}_)/gi, '_x005F_')}</t></is></c>`;

function sheetXml({columns, rows, totalRow, italic}) {
  const out = [];
  out.push(`<row r="1">${columns.map((one, c) => textCell(lettersOf(c) + '1', italic ? STYLE.headItalic : STYLE.head, one.name)).join('')}</row>`);
  rows.forEach((row, r) => {
    const total = totalRow && r === rows.length - 1;
    out.push(`<row r="${r + 2}">` + row.map((cell, c) => {
      const ref = lettersOf(c) + (r + 2);
      if (cell.kind === 'blank') return '';
      const style = styleOf(cell, columns[c].type, total);
      if (cell.kind === 'text') return textCell(ref, style, cell.text);
      if (cell.kind === 'date') return `<c r="${ref}" s="${style}"><v>${cell.serial}</v></c>`;
      if (cell.kind === 'formula') return `<c r="${ref}" s="${style}"${cell.as ? ` t="${cell.as}"` : ''}><f>${xml(cell.formula)}</f>${cell.raw !== undefined ? `<v>${xml(cell.raw)}</v>` : cell.value ? `<v>${plain(cell.value)}</v>` : ''}</c>`;
      return `<c r="${ref}" s="${style}"><v>${plain(cell.value)}</v></c>`;
    }).join('') + '</row>');
  });
  const widths = columns.map((one, c) => Math.min(48, Math.max(8, wide(one.name), ...rows.slice(0, 500).map(row => wide(row[c].kind === 'formula' && !row[c].value ? '' : shown(row[c], one.type).split('\n')[0]))) + 3));
  return HEAD + '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><sheetFormatPr defaultRowHeight="16.5"/>'
    + `<cols>${widths.map((one, c) => `<col min="${c + 1}" max="${c + 1}" width="${one}" customWidth="1"/>`).join('')}</cols><sheetData>${out.join('')}</sheetData>`
    + '<pageMargins left="0.5" right="0.5" top="0.6" bottom="0.6" header="0.3" footer="0.3"/><pageSetup paperSize="9" orientation="landscape" fitToHeight="0"/></worksheet>';
}

/** sheets: [{name, table}], each table as readTable gives it. */
export function buildXlsx(sheets) {
  const parts = [['[Content_Types].xml', types([['xl/workbook.xml', 'spreadsheetml.sheet.main'], ['xl/styles.xml', 'spreadsheetml.styles'],
    ...sheets.map((_, at) => [`xl/worksheets/sheet${at + 1}.xml`, 'spreadsheetml.worksheet'])])],
  ['_rels/.rels', rels([['officeDocument', 'xl/workbook.xml']])],
  ['xl/workbook.xml', HEAD + `<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="${REL}"><bookViews><workbookView/></bookViews><sheets>`
    + sheets.map((one, at) => `<sheet name="${xml(one.name)}" sheetId="${at + 1}" r:id="rId${at + 1}"/>`).join('') + '</sheets><calcPr calcId="191029" fullCalcOnLoad="1"/></workbook>'],
  ['xl/_rels/workbook.xml.rels', rels([...sheets.map((_, at) => ['worksheet', `worksheets/sheet${at + 1}.xml`]), ['styles', 'styles.xml']])],
  ['xl/styles.xml', styles()], ...sheets.map((one, at) => [`xl/worksheets/sheet${at + 1}.xml`, sheetXml(one.table)])];
  return zip(parts);
}
export function sheetNames(names) {
  const used = new Set();
  return names.map((name, at) => {
    const base = String(name || `表${at + 1}`).replace(/[[\]:*?/\\]/g, ' ').replace(/^'+|'+$/g, '').trim().slice(0, 31) || `表${at + 1}`;
    let next = base;
    for (let n = 2; used.has(next.toLowerCase()); n++) next = base.slice(0, 27) + ' ' + n;
    used.add(next.toLowerCase());
    return next;
  });
}

// ---- Word -----------------------------------------------------------------
const run = (text, {size = 21, bold = false, italic = false, color} = {}) => `<w:r><w:rPr><w:rFonts w:ascii="${FONT}" w:hAnsi="${FONT}" w:eastAsia="${FONT}" w:cs="${FONT}"/>${bold ? '<w:b/>' : ''}${italic ? '<w:i/>' : ''}${color ? `<w:color w:val="${color}"/>` : ''}<w:sz w:val="${size}"/><w:szCs w:val="${size}"/></w:rPr>`
  + String(text).split('\n').map(line => `<w:t xml:space="preserve">${xml(line)}</w:t>`).join('<w:br/>') + '</w:r>';
const para = (text, look = {}) => `<w:p><w:pPr>${look.style ? `<w:pStyle w:val="${look.style}"/>` : ''}${look.keep ? '<w:keepNext/>' : ''}<w:spacing w:before="${look.before ?? 0}" w:after="${look.after ?? 120}" w:line="${look.line ?? 340}" w:lineRule="auto"/>${look.align ? `<w:jc w:val="${look.align}"/>` : ''}</w:pPr>${text === '' ? '' : run(text, look)}</w:p>`;

function wordTable({columns, rows, totalRow, italic}, width) {
  const need = columns.map((one, c) => Math.min(40, Math.max(6, wide(one.name), ...rows.slice(0, 200).map(row => wide(shown(row[c], one.type).split('\n')[0])))) + 2);
  const all = need.reduce((a, b) => a + b, 0), widths = need.map(one => Math.floor(width * one / all)), size = columns.length > 8 ? 15 : columns.length > 6 ? 17 : 19;
  const cell = (text, c, look) => `<w:tc><w:tcPr><w:tcW w:w="${widths[c]}" w:type="dxa"/>${look.fill ? `<w:shd w:val="clear" w:color="auto" w:fill="${look.fill}"/>` : ''}<w:vAlign w:val="center"/></w:tcPr>${para(text, {size, after: 40, before: 40, line: 260, ...look})}</w:tc>`;
  const side = name => `<w:${name} w:val="single" w:sz="4" w:space="0" w:color="A6AEB8"/>`;
  return `<w:tbl><w:tblPr><w:tblW w:w="${width}" w:type="dxa"/><w:tblBorders>${['top', 'left', 'bottom', 'right', 'insideH', 'insideV'].map(side).join('')}</w:tblBorders><w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>${widths.map(one => `<w:gridCol w:w="${one}"/>`).join('')}</w:tblGrid>`
    + `<w:tr><w:trPr><w:cantSplit/><w:tblHeader/></w:trPr>${columns.map((one, c) => cell(one.name, c, {bold: true, italic, fill: 'E8EDF3', align: NUMERIC.has(one.type) ? 'right' : 'left'})).join('')}</w:tr>`
    + rows.map((row, r) => `<w:tr><w:trPr><w:cantSplit/></w:trPr>${row.map((one, c) => cell(shown(one, columns[c].type), c, {bold: totalRow && r === rows.length - 1, align: NUMERIC.has(columns[c].type) ? 'right' : 'left'})).join('')}</w:tr>`).join('') + '</w:tbl>' + para('', {after: 60});
}

/** The blocks of a section as Word writes them. blocks: [{kind: title|heading|text|table}]. */
export const wordBody = (blocks, width) => blocks.map(one => one.kind === 'title' ? para(one.text, {style: 'Title', size: 36, bold: true, align: 'center', after: 240})
  : one.kind === 'heading' ? para(one.text, {style: 'Heading1', size: 26, bold: true, before: 200, after: 120, keep: true})
    : one.kind === 'table' ? wordTable(one.table, width) : para(one.text)).join('');

export function buildDocx(blocks) {
  const broad = blocks.some(one => one.kind === 'table' && one.table.columns.length > 6), [w, h] = broad ? [16838, 11906] : [11906, 16838], margin = broad ? 1000 : 1440;
  const style = (id, name, rest) => `<w:style w:type="paragraph" w:styleId="${id}"${id === 'Normal' ? ' w:default="1"' : ''}><w:name w:val="${name}"/>${id === 'Normal' ? '' : '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/>'}<w:qFormat/>${rest}</w:style>`;
  return zip([['[Content_Types].xml', types([['word/document.xml', 'wordprocessingml.document.main'], ['word/styles.xml', 'wordprocessingml.styles']])],
    ['_rels/.rels', rels([['officeDocument', 'word/document.xml']])], ['word/_rels/document.xml.rels', rels([['styles', 'styles.xml']])],
    ['word/styles.xml', HEAD + `<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="${FONT}" w:hAnsi="${FONT}" w:eastAsia="${FONT}" w:cs="${FONT}"/><w:sz w:val="21"/><w:lang w:val="zh-CN" w:eastAsia="zh-CN"/></w:rPr></w:rPrDefault></w:docDefaults>`
      + style('Normal', 'Normal', '') + style('Title', 'Title', '') + style('Heading1', 'heading 1', '<w:pPr><w:outlineLvl w:val="0"/></w:pPr>') + '</w:styles>'],
    ['word/document.xml', HEAD + `<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>${wordBody(blocks, w - 2 * margin)}<w:sectPr><w:pgSz w:w="${w}" w:h="${h}"${broad ? ' w:orient="landscape"' : ''}/><w:pgMar w:top="${margin}" w:right="${margin}" w:bottom="${margin}" w:left="${margin}" w:header="720" w:footer="720" w:gutter="0"/></w:sectPr></w:body></w:document>`]]);
}

// ---- PowerPoint -----------------------------------------------------------
const A = 'http://schemas.openxmlformats.org/drawingml/2006/main', P = 'http://schemas.openxmlformats.org/presentationml/2006/main';
const W = 12192000, H = 6858000, LEFT = 610000, INNER = W - 2 * LEFT;
const words = (text, {size, bold, align, color = '1F2933'}) => String(text).split('\n').map(line => `<a:p><a:pPr${align ? ` algn="${align}"` : ''}/>${line ? `<a:r><a:rPr lang="zh-CN" sz="${size}"${bold ? ' b="1"' : ''}><a:solidFill><a:srgbClr val="${color}"/></a:solidFill><a:latin typeface="${FONT}"/><a:ea typeface="${FONT}"/></a:rPr><a:t>${xml(line)}</a:t></a:r>` : ''}<a:endParaRPr lang="zh-CN" sz="${size}"/></a:p>`).join('');
const box = (id, name, [x, y, w, h], body, anchor = 't') => `<p:sp><p:nvSpPr><p:cNvPr id="${id}" name="${name}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x="${x}" y="${y}"/><a:ext cx="${w}" cy="${h}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr><p:txBody><a:bodyPr wrap="square" anchor="${anchor}"><a:normAutofit/></a:bodyPr><a:lstStyle/>${body}</p:txBody></p:sp>`;

function slideTable({columns, rows, totalRow}, y) {
  const need = columns.map((one, c) => Math.min(36, Math.max(6, wide(one.name), ...rows.map(row => wide(shown(row[c], one.type).split('\n')[0])))) + 2), all = need.reduce((a, b) => a + b, 0);
  const widths = need.map(one => Math.floor(INNER * one / all)), size = columns.length > 7 ? 1000 : columns.length > 5 ? 1200 : 1400, height = 370000;
  const line = tag => `<a:${tag} w="6350"><a:solidFill><a:srgbClr val="A6AEB8"/></a:solidFill></a:${tag}>`;
  const cell = (text, one, bold, fill) => `<a:tc><a:txBody><a:bodyPr/><a:lstStyle/>${words(text, {size, bold, align: NUMERIC.has(one.type) ? 'r' : 'l'})}</a:txBody><a:tcPr anchor="ctr" marL="70000" marR="70000" marT="35000" marB="35000">${['lnL', 'lnR', 'lnT', 'lnB'].map(line).join('')}${fill ? '<a:solidFill><a:srgbClr val="E8EDF3"/></a:solidFill>' : '<a:noFill/>'}</a:tcPr></a:tc>`;
  return `<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="9" name="表格"/><p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="${LEFT}" y="${y}"/><a:ext cx="${INNER}" cy="${height * (rows.length + 1)}"/></p:xfrm><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table"><a:tbl><a:tblPr firstRow="1"/><a:tblGrid>${widths.map(one => `<a:gridCol w="${one}"/>`).join('')}</a:tblGrid>`
    + `<a:tr h="${height}">${columns.map(one => cell(one.name, one, true, true)).join('')}</a:tr>${rows.map((row, r) => `<a:tr h="${height}">${row.map((one, c) => cell(shown(one, columns[c].type), columns[c], totalRow && r === rows.length - 1)).join('')}</a:tr>`).join('')}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>`;
}

const LINE = 62; // Half-width letters of one line at 18 pt.
const TOP = 1250000, ROOM = 12;
const lines = text => text.split('\n').reduce((n, line) => n + Math.max(1, Math.ceil(wide(line) / LINE)), 0);
/** Where a table begins below so many lines of text. */
const below = text => text ? TOP + 200000 + lines(text) * 330000 : 1300000;
/**
 * What fits on one slide each: long text and long tables go on to the next with the same heading. Text and table under
 * one heading share a slide where there is room. `over`: a title that has no slide of its own.
 */
export function slidesOf(blocks) {
  const slides = [];
  let heading = '', fresh = true, waiting = false, over;
  const add = one => { slides.push({heading, ...one, ...(over ? {over} : {})}); fresh = waiting = false; over = undefined; };
  // The slide this heading has already begun, as long as no table closes it.
  const begun = () => { const last = slides.at(-1); return !fresh && last && last.title === undefined && !last.table ? last : null; };
  for (const one of blocks) {
    if (one.kind === 'over') over = one.text;
    else if (one.kind === 'title') { add({title: one.text}); fresh = true; }
    else if (one.kind === 'heading') { if (waiting) add({text: ''}); heading = one.text; fresh = waiting = true; }
    else if (one.kind === 'text') {
      let page = [], used = 0;
      const last = begun();
      if (last && lines(last.text) + lines(one.text) <= 11) { last.text += '\n' + one.text; continue; }
      for (const line of one.text.split('\n')) {
        const chunks = [''];
        for (const char of line) { if (wide(chunks.at(-1)) >= LINE * 9) chunks.push(''); chunks[chunks.length - 1] += char; }
        for (const chunk of chunks) {
          const tall = Math.max(1, Math.ceil(wide(chunk) / LINE));
          if (used + tall > 11 && page.length) { add({text: page.join('\n')}); page = []; used = 0; }
          page.push(chunk); used += tall;
        }
      }
      add({text: page.join('\n')});
    } else {
      const {table} = one, room = table.columns.map(column => Math.min(36, Math.max(6, wide(column.name))));
      if (table.columns.length > 12) throw new OfficeFileError('幻灯片里的表格最多 12 列，请减少列。');
      const high = row => Math.max(1, ...row.map((cell, c) => Math.ceil(wide(shown(cell, table.columns[c].type)) / Math.max(room[c], 24))));
      const last = begun();
      if (last && lines(last.text) + table.rows.reduce((n, row) => n + high(row), 0) <= ROOM - 1) { last.table = table; continue; }
      let page = [], used = 0;
      const pages = [page];
      for (const row of table.rows) {
        const tall = high(row);
        if (used + tall > ROOM && page.length) { pages.push(page = []); used = 0; }
        page.push(row); used += tall;
      }
      // 合计 never stands on a slide of its own.
      if (table.totalRow && pages.length > 1 && pages.at(-1).length === 1 && pages.at(-2).length > 1) pages.at(-1).unshift(pages.at(-2).pop());
      pages.forEach((rows, at) => add({table: {columns: table.columns, rows, totalRow: table.totalRow && at === pages.length - 1}}));
    }
  }
  if (waiting || over) add({text: ''});
  return slides;
}

export function buildPptx(blocks) {
  const slides = slidesOf(blocks), group = '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>';
  const spaces = `xmlns:a="${A}" xmlns:r="${REL}" xmlns:p="${P}"`, fill = tag => `<a:${tag}><a:srgbClr val="${{dk1: '1F2933', lt1: 'FFFFFF', dk2: '33475B', lt2: 'E8EDF3', hlink: '1D5FA8', folHlink: '6B4E9B'}[tag] ?? '3E6B99'}"/></a:${tag}>`;
  const slide = one => HEAD + `<p:sld ${spaces}><p:cSld><p:spTree>${group}` + (one.title !== undefined ? box(2, '标题', [LEFT, 2300000, INNER, 1700000], words(one.title, {size: 3600, bold: true, align: 'ctr'}), 'ctr')
    : (one.over ? box(4, '总标题', [LEFT, 90000, INNER, 300000], words(one.over, {size: 1200, color: '5B6875'}), 'ctr') : '') + (one.heading ? box(2, '标题', [LEFT, 330000, INNER, 800000], words(one.heading, {size: 2600, bold: true}), 'ctr') : '')
      + (one.text ? box(3, '正文', [LEFT, TOP, INNER, one.table ? below(one.text) - TOP - 50000 : 5000000], words(one.text, {size: 1800})) : '') + (one.table ? slideTable(one.table, below(one.text)) : ''))
    + '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>';
  const lines = '<a:ln w="6350"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>', solid = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>', effect = '<a:effectStyle><a:effectLst/></a:effectStyle>', font = tag => `<a:${tag}><a:latin typeface="${FONT}"/><a:ea typeface="${FONT}"/><a:cs typeface=""/></a:${tag}>`;
  return zip([['[Content_Types].xml', types([['ppt/presentation.xml', 'presentationml.presentation.main'], ['ppt/slideMasters/slideMaster1.xml', 'presentationml.slideMaster'], ['ppt/slideLayouts/slideLayout1.xml', 'presentationml.slideLayout'], ['ppt/theme/theme1.xml', 'theme'], ...slides.map((_, at) => [`ppt/slides/slide${at + 1}.xml`, 'presentationml.slide'])])],
    ['_rels/.rels', rels([['officeDocument', 'ppt/presentation.xml']])],
    ['ppt/presentation.xml', HEAD + `<p:presentation ${spaces}><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst>${slides.map((_, at) => `<p:sldId id="${256 + at}" r:id="rId${at + 2}"/>`).join('')}</p:sldIdLst><p:sldSz cx="${W}" cy="${H}"/><p:notesSz cx="${H}" cy="${W}"/></p:presentation>`],
    ['ppt/_rels/presentation.xml.rels', rels([['slideMaster', 'slideMasters/slideMaster1.xml'], ...slides.map((_, at) => ['slide', `slides/slide${at + 1}.xml`]), ['theme', 'theme/theme1.xml']])],
    ['ppt/slideMasters/slideMaster1.xml', HEAD + `<p:sldMaster ${spaces}><p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill><a:effectLst/></p:bgPr></p:bg><p:spTree>${group}</p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst><p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>`],
    ['ppt/slideMasters/_rels/slideMaster1.xml.rels', rels([['slideLayout', '../slideLayouts/slideLayout1.xml'], ['theme', '../theme/theme1.xml']])],
    ['ppt/slideLayouts/slideLayout1.xml', HEAD + `<p:sldLayout ${spaces} type="blank" preserve="1"><p:cSld name="空白"><p:spTree>${group}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>`],
    ['ppt/slideLayouts/_rels/slideLayout1.xml.rels', rels([['slideMaster', '../slideMasters/slideMaster1.xml']])],
    ['ppt/theme/theme1.xml', HEAD + `<a:theme xmlns:a="${A}" name="FundsTrace"><a:themeElements><a:clrScheme name="FundsTrace">${['dk1', 'lt1', 'dk2', 'lt2', 'accent1', 'accent2', 'accent3', 'accent4', 'accent5', 'accent6', 'hlink', 'folHlink'].map(fill).join('')}</a:clrScheme><a:fontScheme name="FundsTrace">${font('majorFont')}${font('minorFont')}</a:fontScheme><a:fmtScheme name="FundsTrace"><a:fillStyleLst>${solid.repeat(3)}</a:fillStyleLst><a:lnStyleLst>${lines.repeat(3)}</a:lnStyleLst><a:effectStyleLst>${effect.repeat(3)}</a:effectStyleLst><a:bgFillStyleLst>${solid.repeat(3)}</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>`],
    ...slides.flatMap((one, at) => [[`ppt/slides/slide${at + 1}.xml`, slide(one)], [`ppt/slides/_rels/slide${at + 1}.xml.rels`, rels([['slideLayout', '../slideLayouts/slideLayout1.xml']])]])]);
}
