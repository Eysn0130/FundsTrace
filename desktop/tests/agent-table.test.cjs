'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const zlib = require('node:zlib');
const { pathToFileURL } = require('node:url');

const load = () => import(pathToFileURL(path.join(__dirname, '..', 'harness', 'workbench', 'table.mjs')).href);

// A minimal zip writer for synthetic XLSX parts (deflated, as Excel writes them).
function zip(files) {
  const locals = [], centrals = [];
  let offset = 0;
  for (const [name, text] of Object.entries(files)) {
    const raw = Buffer.from(text), data = zlib.deflateRawSync(raw), nameBytes = Buffer.from(name);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0); local.writeUInt16LE(20, 4); local.writeUInt16LE(8, 8);
    local.writeUInt32LE(data.length, 18); local.writeUInt32LE(raw.length, 22); local.writeUInt16LE(nameBytes.length, 26);
    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0); central.writeUInt16LE(20, 4); central.writeUInt16LE(20, 6); central.writeUInt16LE(8, 10);
    central.writeUInt32LE(data.length, 20); central.writeUInt32LE(raw.length, 24); central.writeUInt16LE(nameBytes.length, 28);
    central.writeUInt32LE(offset, 42);
    locals.push(local, nameBytes, data); centrals.push(central, nameBytes);
    offset += 30 + nameBytes.length + data.length;
  }
  const directory = Buffer.concat(centrals), end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0); end.writeUInt16LE(Object.keys(files).length, 8); end.writeUInt16LE(Object.keys(files).length, 10);
  end.writeUInt32LE(directory.length, 12); end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, directory, end]);
}

test('CSV cells keep their exact text: long amounts, trailing zeros, leading zeros and an empty currency', async () => {
  const { readTable } = await load();
  const csv = '序号,付款账号,金额,币种\r\n1,000123,9999999999999.99,\r\n2,000124,0.10,CNY\r\n';
  const table = readTable(Buffer.from('﻿' + csv), '往来清单.csv');
  assert.deepEqual(table.sheets[0].rows, [['序号', '付款账号', '金额', '币种'], ['1', '000123', '9999999999999.99', ''], ['2', '000124', '0.10', 'CNY']]);
  assert.equal(table.repaired, false);
});

test('a CSV header written with full-width commas splits into the data rows\' columns', async () => {
  const { readTable } = await load();
  const table = readTable(Buffer.from('序号，付款账号，金额，币种\n1,000123,9999999999999.99,\n2,000124,0.10,CNY\n'), '往来清单.csv');
  assert.equal(table.repaired, true);
  assert.deepEqual(table.sheets[0].rows[0], ['序号', '付款账号', '金额', '币种']);
  assert.equal(table.sheets[0].rows[1][2], '9999999999999.99');
  // A single text column that merely contains ， is left alone.
  const prose = readTable(Buffer.from('说明\n甲，乙\n'), '说明.csv');
  assert.equal(prose.repaired, false);
  assert.deepEqual(prose.sheets[0].rows, [['说明'], ['甲，乙']]);
});

test('quoted CSV fields keep separators, doubled quotes and line breaks; GB18030 text decodes', async () => {
  const { parseDelimited, decodeText } = await load();
  assert.deepEqual(parseDelimited('a,"b,""c""\n d",e\r\nx,y,z', ',').rows, [['a', 'b,"c"\n d', 'e'], ['x', 'y', 'z']]);
  assert.equal(decodeText(Buffer.from([0xbd, 0xf0, 0xb6, 0xee])), '金额');
});

test('XLSX cells come back as their stored text with shared strings and sheet names', async () => {
  const { readTable } = await load();
  const bytes = zip({
    'xl/workbook.xml': '<workbook><sheets><sheet name="流水" sheetId="1" r:id="rId1"/></sheets></workbook>',
    'xl/_rels/workbook.xml.rels': '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
    'xl/sharedStrings.xml': '<sst><si><t>金额</t></si><si><t>000123</t></si><si><r><t>A&amp;</t></r><r><t>B</t></r></si></sst>',
    'xl/worksheets/sheet1.xml': '<worksheet><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>2</v></c></row>'
      + '<row r="2"><c r="A2"><v>9999999999999.99</v></c><c r="B2" t="s"><v>1</v></c><c r="C2" t="inlineStr"><is><t>0.10</t></is></c></row></sheetData></worksheet>',
  });
  const table = readTable(bytes, '流水.xlsx');
  assert.equal(table.sheets[0].name, '流水');
  assert.deepEqual(table.sheets[0].rows, [['金额', '', 'A&B'], ['9999999999999.99', '000123', '0.10']]);
  assert.equal(readTable(Buffer.from('x'), '旧表.xls'), null);
});
