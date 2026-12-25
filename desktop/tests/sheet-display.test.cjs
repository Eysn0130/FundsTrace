'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {deflateRawSync, inflateRawSync, crc32} = require('node:zlib');

const load = () => import('../../docs/prototypes/agent-workbench/sheet-display.js');
// Every character is 8 px wide at any font, a little wider than Excel's own 7 px digit.
const measure = text => text.length * 8;
const number = (v, m = String(v), more = {}) => ({v, m, ct: {fa: '#,##0.00', t: 'n'}, fs: 11, ...more});
const drawn = ({v}) => v.m.replace(/[\u{e0000}-\u{e007f}]/gu, '');
const at = (r, c, v) => ({r, c, v});
const sheet = (celldata, config = {}) => ({name: '合成', celldata, config, defaultColWidth: 73});

test('numbers, dates, booleans and formulas without a result all count as filled, and numbers never run over', async () => {
  const {settleSheets} = await load();
  const cells = [at(0, 0, {v: '合成测试有限责任公司', m: '合成测试有限责任公司', ct: {t: 'g'}, tb: '1'}),
    at(0, 1, number(0, '0.00', {tb: '1'})), at(1, 1, {v: true, m: 'true', ct: {t: 'b'}, tb: '1'}),
    at(2, 1, {f: '=A1', m: ''}), at(3, 1, {bg: '#ffffff'})];
  settleSheets([sheet(cells)], measure);
  assert.deepEqual(cells.map(({v}) => [v.v, v.tb]),
    [['合成测试有限责任公司', '1'], ['0', '0'], ['true', '1'], [' ', undefined], [undefined, undefined]]);
  assert.equal(cells[1].v.m, '0.00');
});

test('a number that does not fit shows only ###, and its full text stays available', async () => {
  const {settleSheets, fullText} = await load();
  const cells = [at(0, 0, number(-1234567.89, '-1,234,567.89')), at(1, 0, number(45292, '2024-01-01')), at(2, 0, number(5.5, '5.50'))];
  settleSheets([sheet(cells, {columnlen: {0: 43}})], measure);
  assert.deepEqual(cells.map(drawn), ['#####', '#####', '5.50']);
  assert.deepEqual(cells.map(({v}) => fullText(v.m)), ['-1,234,567.89', '2024-01-01', '5.50']);
  assert.equal(cells[0].v.v, '-1234567.89');
});

test('the carried text survives any characters, and other text stays as it is', async () => {
  const {settleSheets, fullText} = await load();
  const cells = ['¥1,234,567.89', '2041年1月2日 100%', '(1,234.56)'].map((m, r) => at(r, 0, number(1, m)));
  cells.push(at(3, 0, number(12345.6)));
  settleSheets([sheet(cells, {columnlen: {0: 3}})], measure);
  assert.deepEqual(cells.map(drawn), ['#', '#', '#', '#']);
  assert.deepEqual(cells.map(({v}) => fullText(v.m)), ['¥1,234,567.89', '2041年1月2日 100%', '(1,234.56)', '12345.6']);
  for (const text of ['', '####', '合成', undefined]) assert.equal(fullText(text), text);
});

test('amounts, dates, accounts and serial numbers kept as text widen their column and stay whole', async () => {
  const {settleSheets} = await load();
  const texts = ['12,345,678.90', '1234567890.12', '6222 0000 1111 2222 333', '2041-01-02 10:11:12', '2041年1月2日 上午', 'SN20410102000017', '¥1,234,567.89元', 'CNY 12,345.67', '6222****0000****17',
    '12,345,678.90\t', '6222000011112222333\u00a0', '2041-01-02\n10:11:12', '12,345,678.90贷', '借 12,345,678.90', '１２，３４５，６７８．９０',
    '（12,345,678.90）', '−12,345,678.90', '6222…0017 0000', '6222••••00170000', '英镑 12,345.67', '2041/1/2 星期三', 'USD 1,234.56 @ 7.1234', '壹拾贰万叁仟肆佰元整',
    '人民币（大写）壹拾贰万叁仟肆佰元整', '壹拾貳萬參仟肆佰圓整', '二〇四一年一月二日', '6222 XXXX XXXX XXXX 0017', 'USD 1,234.56@7.1234', 'September 15, 2041', 'RMB500000万元',
    '138****0000@example.com', '流水号ABCDEFGH01', '转账给合成测试有限责任公司 5 元'];
  for (const text of texts) {
    const config = {}, wide = at(0, 0, {v: text, m: text, ct: {fa: '@', t: 's'}, tb: '2'});
    settleSheets([sheet([wide], config)], measure);
    assert.equal(wide.v.m, text);
    assert.equal(wide.v.tb, '0');
    // One column, the view's padding and the spare width for zooming out.
    assert.ok(config.columnlen[0] >= text.length * 8 + 14, text);
  }
  const rich = {}, runs = [{v: '12,345,'}, {v: '678.90'}];
  settleSheets([sheet([at(0, 0, {v: '12,345,678.90', m: '12,345,678.90', ct: {t: 'inlineStr', s: runs}})], rich)], measure);
  assert.equal(rich.columnlen[0], 118);
});

test('a column does not grow with each row', async () => {
  const {settleSheets} = await load();
  const config = {}, cells = Array.from({length: 60}, (_, r) => at(r, 0, number(1, '1'.repeat(4 + r))));
  cells.push(...Array.from({length: 30}, (_, r) => at(60 + r, 0, {v: 0.5, m: '0.' + '5'.repeat(3 + r), ct: {fa: 'General', t: 'n'}, fs: 11})));
  settleSheets([sheet(cells, config)], measure);
  assert.ok(config.columnlen[0] <= 73 + 35, String(config.columnlen[0]));
});

test('padding behind a text does not widen its column; a number merged over narrow columns stays shown', async () => {
  const {settleSheets} = await load();
  const config = {}, text = '6222000011112222333' + ' '.repeat(70);
  settleSheets([sheet([at(0, 0, {v: text, m: text, ct: {t: 's'}, ht: 1})], config)], measure);
  assert.equal(config.columnlen[0], 19 * 8 + 14);
  const merged = at(0, 0, number(1, '1'.repeat(14), {mc: {r: 0, c: 0, rs: 1, cs: 10}}));
  settleSheets([sheet([merged], {columnlen: Object.fromEntries(Array.from({length: 10}, (_, c) => [c, 12]))})], measure);
  assert.equal(merged.v.m, '1'.repeat(14));
});

test('a heading with a date runs over empty cells and widens its column only when it cannot', async () => {
  const {settleSheets} = await load();
  const heading = () => at(0, 0, {v: '合成测试有限责任公司2041年1月流水明细', m: '合成测试有限责任公司2041年1月流水明细', ct: {t: 's'}, ht: 1});
  const free = heading(), stopped = heading(), open = {}, narrow = {};
  settleSheets([sheet([free], open), sheet([stopped, at(0, 1, number(1, '1.00'))], narrow)], measure);
  assert.equal(free.v.tb, '1');
  assert.equal(open.columnlen, undefined);
  assert.ok(narrow.columnlen[0] >= 21 * 8);
});

test('ordinary text keeps its column', async () => {
  const {settleSheets} = await load();
  const config = {};
  settleSheets([sheet(['合成测试有限责任公司', '合成测试有限责任公司一般往来款项', '2041',
    'A longer sentence about 3 synthetic cases that nobody reads as a number'].map((m, r) => at(r, 0, {v: m, m, ct: {t: 's'}, tb: '2'})), config)], measure);
  assert.equal(config.columnlen, undefined);
});

test('tag characters that came with the file are never taken for a full text', async () => {
  const {settleSheets, fullText} = await load();
  const tags = text => [...text].map(ch => String.fromCodePoint(0xe0000 + ch.charCodeAt(0))).join('');
  const flag = '🏴' + tags('gbeng') + '\u{e007f}';
  const cells = ['备注' + tags('%'), '100.00' + tags('999.00'), flag].map((m, r) => at(r, 0, {v: m, m, ct: {t: 's'}}));
  settleSheets([sheet(cells)], measure);
  // The view copies the drawn text, or the value itself for the format "w".
  for (const key of ['m', 'v']) assert.deepEqual(cells.map(({v}) => fullText(v[key])), ['备注', '100.00', flag]);
});

test('a number that fits its column in Excel widens the column instead', async () => {
  const {settleSheets} = await load();
  const cells = [at(0, 0, number(12345.678, '12,345.678'))], config = {};
  settleSheets([sheet(cells, config)], measure);
  assert.equal(cells[0].v.m, '12,345.678');
  assert.equal(config.columnlen[0], 94);
});

test('General shortens decimals but keeps at least two, rounds the decimal text and never shows zero for a value', async () => {
  const {settleSheets} = await load();
  const general = v => ({v, m: String(v), ct: {fa: 'General', t: 'n'}, fs: 11});
  const cells = [at(0, 0, general(0.123456789)), at(1, 0, general(123456.789)), at(2, 0, general(12345.5))];
  settleSheets([sheet(cells, {columnlen: {0: 43}})], measure);
  assert.deepEqual(cells.map(drawn), ['0.123', '#####', '#####']);
  const shown = values => {
    const list = values.map((v, r) => at(r, 0, general(v)));
    settleSheets([sheet(list, {columnlen: {0: 43}})], text => text.length * 9);
    return list.map(drawn);
  };
  assert.deepEqual(shown([1.0051234, 8.5751234, 0.9961234, -0.0012345, 0.0000123456, 1.23456789e-7]), ['1.01', '8.58', '1.00', '####', '####', '####']);
});

test('merged cells use the visible width of the merge; hidden columns are left alone', async () => {
  const {settleSheets} = await load();
  const merged = () => number(1234567.89, '1,234,567.89', {mc: {r: 0, c: 0, rs: 1, cs: 2}});
  const wide = at(0, 0, merged()), half = at(0, 0, merged()), hidden = at(1, 1, number(1234567.89, '1,234,567.89'));
  settleSheets([sheet([wide]), sheet([half, hidden], {colhidden: {1: 0}, columnlen: {0: 60}})], measure);
  assert.equal(wide.v.m, '1,234,567.89');
  assert.match(drawn(half), /^#+$/);
  assert.equal(hidden.v.m, '1,234,567.89');
});

test('an angle the view draws level is checked like any other number; upright text is left alone', async () => {
  const {settleSheets} = await load();
  const cells = [-45, 45].map((rt, r) => at(r, 0, number(1234567.89, '1,234,567.89', {rt})));
  settleSheets([sheet(cells, {columnlen: {0: 43}})], measure);
  assert.deepEqual(cells.map(drawn), ['#####', '1,234,567.89']);
});

function zip(files) {
  const local = [], central = [];
  let offset = 0;
  for (const [name, text, method] of files) {
    const id = Buffer.from(name), raw = Buffer.from(text), data = method ? deflateRawSync(raw) : raw;
    const common = Buffer.alloc(26);
    common.writeUInt16LE(20, 0); common.writeUInt16LE(method, 4); common.writeUInt32LE(crc32(raw), 10);
    common.writeUInt32LE(data.length, 14); common.writeUInt32LE(raw.length, 18); common.writeUInt16LE(id.length, 22);
    const tail = Buffer.alloc(14);
    tail.writeUInt32LE(offset, 10);
    central.push(Buffer.from('504b01021400', 'hex'), common, tail, id);
    local.push(Buffer.from('504b0304', 'hex'), common, id, data);
    offset += 30 + id.length + data.length;
  }
  const directory = Buffer.concat(central), end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50); end.writeUInt16LE(files.length, 8); end.writeUInt16LE(files.length, 10);
  end.writeUInt32LE(directory.length, 12); end.writeUInt32LE(offset, 16);
  return new Uint8Array(Buffer.concat([...local, directory, end]));
}
function unzip(bytes) {
  const b = Buffer.from(bytes), end = b.length - 22, files = {};
  assert.equal(b.readUInt32LE(end + 16) + b.readUInt32LE(end + 12), end);
  for (let i = 0, p = b.readUInt32LE(end + 16); i < b.readUInt16LE(end + 10); i++) {
    const name = b.toString('utf8', p + 46, p + 46 + b.readUInt16LE(p + 28)), at = b.readUInt32LE(p + 42);
    assert.equal(b.readUInt32LE(at), 0x04034b50);
    const from = at + 30 + b.readUInt16LE(at + 26) + b.readUInt16LE(at + 28), data = b.subarray(from, from + b.readUInt32LE(p + 20));
    const raw = b.readUInt16LE(p + 10) ? inflateRawSync(data) : data;
    assert.equal(crc32(raw), b.readUInt32LE(p + 16));
    files[name] = raw.toString();
    p += 46 + b.readUInt16LE(p + 28);
  }
  return files;
}

test('"general" is left out of the styles given to the view; every other part and alignment stays', async () => {
  const {withoutGeneralAlignment} = await load();
  const styles = '<styleSheet><xf><alignment horizontal="general" vertical="bottom"/></xf><xf><alignment horizontal="left"/></xf></styleSheet>';
  for (const method of [0, 8]) {
    const source = zip([['[Content_Types].xml', '<Types/>', 8], ['xl/styles.xml', styles, method], ['xl/worksheets/sheet1.xml', '<c>12345.67</c>', 8]]);
    const before = source.slice();
    assert.deepEqual(unzip(await withoutGeneralAlignment(source)), {'[Content_Types].xml': '<Types/>',
      'xl/styles.xml': styles.replace(' horizontal="general"', ''), 'xl/worksheets/sheet1.xml': '<c>12345.67</c>'});
    assert.deepEqual(source, before);
  }
});

test('an alignment that said only "general" stays one', async () => {
  const {withoutGeneralAlignment} = await load();
  const files = unzip(await withoutGeneralAlignment(zip([['xl/styles.xml', '<x:alignment horizontal="general"/>', 8]])));
  assert.equal(files['xl/styles.xml'], '<x:alignment vertical="bottom"/>');
});

test('a workbook without "general", and anything that is not a plain zip, is passed on as it is', async () => {
  const {withoutGeneralAlignment} = await load();
  for (const bytes of [zip([['xl/styles.xml', '<alignment horizontal="left"/>', 8]]), zip([['a.xml', 'general', 0]]),
    new Uint8Array(0), new Uint8Array(100)]) {
    assert.equal(await withoutGeneralAlignment(bytes), bytes);
  }
});
