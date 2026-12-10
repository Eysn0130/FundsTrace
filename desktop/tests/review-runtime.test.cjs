'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { NODE_NAME, reviewRuntime } = require('../review-runtime.cjs');

test('packaged background review paths sit under resources on Windows only', () => {
  assert.deepEqual(reviewRuntime('C:\\Users\\合成\\AppData\\Local\\Programs\\FundsTrace\\resources', 'win32'), {
    runtime: 'C:\\Users\\合成\\AppData\\Local\\Programs\\FundsTrace\\resources\\review-runtime\\files',
    node: `C:\\Users\\合成\\AppData\\Local\\Programs\\FundsTrace\\resources\\review-runtime\\${NODE_NAME}`,
  });
  assert.equal(reviewRuntime('/Applications/FundsTrace.app/Contents/Resources', 'darwin'), undefined);
});
