'use strict';
// CI test data only, never a product switch: before an installed current client
// starts for a long journey, the disposable synthetic Windows user turns off the
// same Main-owned "自动下载" preference a person can turn off in the rail panel,
// so no journey reaches the 60 s automatic start and fetches real models.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');

const KEY = 'fund_model_auto';

// A first fresh start must create all of its own state, prior clients have no
// model download (and drop unknown keys), and presentation baselines record only
// preferences written by the client itself, so those runs are never seeded.
function seedsModelPreference(config) {
  return !config.freshStartup && !config.productionUpdate && !config.presentationBaseline;
}

async function disableModelDownload(userRoot) {
  const file = path.join(userRoot, 'preferences.json');
  const text = await fs.readFile(file, 'utf8').catch(error => {
    if (error.code === 'ENOENT') return '{}';
    throw error;
  });
  assert.ok(Buffer.byteLength(text) <= 16384, 'PREFERENCES_TOO_LARGE');
  const current = JSON.parse(text.replace(/^﻿/, ''));
  assert.ok(current && typeof current === 'object' && !Array.isArray(current), 'PREFERENCES_NOT_OBJECT');
  if (current[KEY] === '0') return false;
  current[KEY] = '0';
  const temporary = `${file}.ci-model-${process.pid}.tmp`;
  try {
    await fs.writeFile(temporary, `${JSON.stringify(current)}\n`, { flag: 'wx' });
    await fs.rename(temporary, file);
  } finally { await fs.rm(temporary, { force: true }); }
  return true;
}

module.exports = { KEY, seedsModelPreference, disableModelDownload };
