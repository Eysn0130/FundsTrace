// Mutate one thing at a time in a real /review page, keeping the live graph locator.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const app = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const api = vm.createContext({URLSearchParams});
vm.runInContext(app.slice(app.indexOf('function directionReviewPath('), app.indexOf('function bindDirectionRecords(')), api);
const {workspace, locator, page} = JSON.parse(readFileSync(0, 'utf8'));
const read = p => api.directionOriginal(p, locator, workspace).cells;
assert.deepEqual(read(page), page.items[0].original);
const account = page.items[0].original.findIndex(c => c.account_reading?.field === 'self_account');
const card = account === 4 ? 6 : 4;

function rejects(why, change) {
  const copy = structuredClone(page);
  const row = copy.items[0];
  change(row.original[account], row.original[card], row);
  assert.throws(() => read(copy), why);
}

for (const changes of [
  {column: account + 1}, {header: '本端账号'}, {header_row: 2}, {fields: []}, {present: false},
  {value: '5555555555554444'}, {value: '0000123'}, {value: ''}, {kind: 'formula'},
]) rejects(JSON.stringify(changes), (_, cell) => Object.assign(cell, changes));
rejects('disguised role', (_, cell) => {
  cell.fields = [cell.fields[0] === 'self_card' ? 'self_account' : 'self_card'];
});
rejects('missing account', cell => { cell.value = ''; delete cell.account_reading; });
rejects('wrong integer', cell => { cell.value = '124'; });
rejects('wrong format', cell => { cell.account_reading.number_format = '000000'; });
rejects('borrowed format', (cell, other) => {
  Object.assign(other, {value: cell.value, kind: 'number', fields: ['self_account'], account_reading: cell.account_reading});
  delete cell.account_reading;
});
rejects('different record', (_, __, row) => { row.record_key = '0'.repeat(64); });
rejects('different balance', (_, __, row) => { row.original[3].value = '1100.26'; });
rejects('identity conflict', (_, __, row) => { row.details.identity_conflict = 'conflicting_field'; });
if (page.items[0].original[card].fields[0] === 'self_account') {
  rejects('joined shape does not prove ownership', (_, cell, row) => {
    const ledger = JSON.parse(row.details.source_ledger_evidence);
    row.details.source_ledger_evidence = JSON.stringify({...ledger, own_card: cell.value});
  });
  rejects('altered card contradicts the recorded excerpt', (_, cell, row) => {
    const claims = JSON.parse(row.details.direction_self_cells);
    claims.find(c => c.column === cell.column).raw = cell.value = '5555555555554444';
    row.details.direction_self_cells = JSON.stringify(claims);
  });
}
