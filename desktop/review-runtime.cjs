'use strict';
// Where the packaged background review finds its files: the review subset of the
// product's one Harness, its profile and support files, and its Node under the
// file name that is excluded from Windows Error Reporting. Main hands these two
// paths to the backend as bootstrap `modelRuntime.review`.
const path = require('node:path');

const NODE_NAME = 'fundstrace-review-node.exe';

function reviewRuntime(resourcesPath, platform = process.platform) {
  if (platform !== 'win32') return undefined;
  const root = path.win32.join(resourcesPath, 'review-runtime');
  return { runtime: path.win32.join(root, 'files'), node: path.win32.join(root, NODE_NAME) };
}

module.exports = { NODE_NAME, reviewRuntime };
