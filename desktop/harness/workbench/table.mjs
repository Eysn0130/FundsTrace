// Read-only table text for the 成果 page's own grid. Cells stay the file's
// text exactly as written (amounts, leading zeros, empty currency); nothing is
// converted to numbers. CSV/TSV are parsed here; XLSX is read from its zip
// parts with the platform inflater. Anything else returns null and the page
// falls back to the official Harness preview.
import { inflateRawSync } from 'node:zlib';

const MAX_ROWS = 20000, MAX_COLS = 256, MAX_BYTES = 32 * 1024 * 1024;

export function decodeText(bytes) {
  if (bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf) return new TextDecoder('utf-8').decode(bytes.subarray(3));
  if (bytes[0] === 0xff && bytes[1] === 0xfe) return new TextDecoder('utf-16le').decode(bytes.subarray(2));
  try { return new TextDecoder('utf-8', {fatal: true}).decode(bytes); }
  catch { return new TextDecoder('gb18030').decode(bytes); }
}

/** RFC 4180 records: quoted fields may hold separators, quotes ("") and line breaks. */
export function parseDelimited(text, separator) {
  const rows = [];
  let row = [], field = '', quoted = false, i = 0, truncated = false;
  const endField = () => { if (row.length < MAX_COLS) row.push(field); field = ''; };
  const endRow = () => { endField(); rows.push(row); row = []; };
  while (i < text.length) {
    const ch = text[i];
    if (quoted) {
      if (ch === '"') { if (text[i + 1] === '"') { field += '"'; i += 2; continue; } quoted = false; i++; continue; }
      field += ch; i++; continue;
    }
    if (ch === '"' && field === '') { quoted = true; i++; continue; }
    if (ch === separator) { endField(); i++; continue; }
    if (ch === '\r' || ch === '\n') {
      endRow(); i += ch === '\r' && text[i + 1] === '\n' ? 2 : 1;
      if (rows.length >= MAX_ROWS) { truncated = i < text.length; break; }
      continue;
    }
    field += ch; i++;
  }
  if (!truncated && (field !== '' || row.length)) endRow();
  return {rows, truncated};
}

/**
 * A header written with full-width commas (，) while every data row uses ASCII
 * commas reads as one cell. When splitting it on ， gives exactly the data rows'
 * column count, show it split; the file itself is untouched.
 */
export function repairHeader(rows, separator) {
  if (separator !== ',' || rows.length < 2 || rows[0].length !== 1 || !rows[0][0].includes('，')) return false;
  const width = rows[1].length, parts = rows[0][0].split('，');
  if (width < 2 || parts.length !== width || !rows.slice(1, 21).every(row => row.length === width || (row.length === 1 && row[0] === ''))) return false;
  rows[0] = parts.map(part => part.trim());
  return true;
}

// ---- XLSX ----------------------------------------------------------------
function unzip(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let end = -1;
  for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 65557); i--) if (view.getUint32(i, true) === 0x06054b50) { end = i; break; }
  if (end < 0) return null;
  const count = view.getUint16(end + 10, true);
  let at = view.getUint32(end + 16, true);
  const entries = new Map();
  for (let n = 0; n < count && view.getUint32(at, true) === 0x02014b50; n++) {
    const method = view.getUint16(at + 10, true), size = view.getUint32(at + 20, true), nameLength = view.getUint16(at + 28, true);
    const extra = view.getUint16(at + 30, true), comment = view.getUint16(at + 32, true), local = view.getUint32(at + 42, true);
    const name = new TextDecoder().decode(bytes.subarray(at + 46, at + 46 + nameLength));
    entries.set(name, {method, size, local});
    at += 46 + nameLength + extra + comment;
  }
  return name => {
    const entry = entries.get(name);
    if (!entry) return null;
    const start = entry.local + 30 + view.getUint16(entry.local + 26, true) + view.getUint16(entry.local + 28, true);
    const data = bytes.subarray(start, start + entry.size);
    const out = entry.method === 0 ? data : entry.method === 8 ? inflateRawSync(data, {maxOutputLength: MAX_BYTES}) : null;
    return out && new TextDecoder().decode(out);
  };
}
const unescape = text => text.replace(/&(lt|gt|quot|apos|amp|#x[0-9a-f]+|#\d+);/gi, (_, e) =>
  ({lt: '<', gt: '>', quot: '"', apos: "'", amp: '&'})[e.toLowerCase()] ?? String.fromCodePoint(e[1].toLowerCase() === 'x' ? parseInt(e.slice(2), 16) : Number(e.slice(1))));
const attr = (tag, name) => { const m = new RegExp('\\s' + name + '="([^"]*)"').exec(tag); return m ? unescape(m[1]) : null; };
const texts = xml => [...xml.matchAll(/<t(?:\s[^>]*)?>([\s\S]*?)<\/t>/g)].map(m => unescape(m[1])).join('');
const column = ref => { let n = 0; for (const ch of /^[A-Z]+/.exec(ref)?.[0] || '') n = n * 26 + ch.charCodeAt(0) - 64; return n - 1; };

export function readXlsx(bytes) {
  const read = unzip(bytes);
  if (!read) return null;
  const book = read('xl/workbook.xml'), rels = read('xl/_rels/workbook.xml.rels') || '';
  if (!book) return null;
  const shared = [...(read('xl/sharedStrings.xml') || '').matchAll(/<si>([\s\S]*?)<\/si>/g)].map(m => texts(m[1]));
  const targets = new Map([...rels.matchAll(/<Relationship\b[^>]*>/g)].map(m => [attr(m[0], 'Id'), attr(m[0], 'Target')]));
  const sheets = [];
  for (const m of book.matchAll(/<sheet\b[^>]*>/g)) {
    const target = targets.get(attr(m[0], 'r:id'));
    if (!target) continue;
    const xml = read(target.startsWith('/') ? target.slice(1) : 'xl/' + target.replace(/^\.\//, ''));
    if (xml == null) continue;
    const rows = [];
    let truncated = false;
    for (const r of xml.matchAll(/<row\b([^>]*)>([\s\S]*?)<\/row>/g)) {
      const index = Number(attr(r[1], 'r') || rows.length + 1) - 1;
      if (index >= MAX_ROWS) { truncated = true; break; }
      const row = [];
      for (const c of r[2].matchAll(/<c\b([^>]*?)(?:\/>|>([\s\S]*?)<\/c>)/g)) {
        const ref = attr(c[1], 'r'), type = attr(c[1], 't'), inner = c[2] || '';
        const at = ref ? column(ref) : row.length;
        if (at >= MAX_COLS) continue;
        const v = /<v>([\s\S]*?)<\/v>/.exec(inner)?.[1];
        row[at] = type === 's' ? shared[Number(v)] ?? '' : type === 'inlineStr' ? texts(inner) : type === 'b' ? (v === '1' ? 'TRUE' : 'FALSE') : v != null ? unescape(v) : '';
      }
      rows[index] = Array.from(row, cell => cell ?? '');
    }
    sheets.push({name: attr(m[0], 'name') || 'Sheet' + (sheets.length + 1), rows: Array.from(rows, row => row ?? []), truncated});
  }
  return sheets.length ? sheets : null;
}

/** {sheets: [{name, rows, truncated}], repaired} or null when this file type is not read here. */
export function readTable(bytes, name) {
  if (bytes.length > MAX_BYTES) return null;
  const ext = name.split('.').pop().toLowerCase();
  if (ext === 'csv' || ext === 'tsv') {
    const separator = ext === 'tsv' ? '\t' : ',';
    const {rows, truncated} = parseDelimited(decodeText(bytes), separator);
    const repaired = repairHeader(rows, separator);
    return {sheets: [{name, rows, truncated}], repaired};
  }
  if (ext === 'xlsx') { const sheets = readXlsx(bytes); return sheets && {sheets, repaired: false}; }
  return null;
}
