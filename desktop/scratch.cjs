'use strict';
const fs = require('node:fs/promises');
const path = require('node:path');

// The data service's temporary folder, emptied of what an earlier run left. One app at a time uses it.
async function emptyScratch(folder) {
  await fs.mkdir(folder, { recursive: true, mode: 0o700 });
  const info = await fs.lstat(folder);
  if (info.isSymbolicLink() || !info.isDirectory()) throw Error('Not a folder');
  for (const name of await fs.readdir(folder)) await fs.rm(path.join(folder, name), { recursive: true, force: true, maxRetries: 2 }).catch(() => {});
}
module.exports = { emptyScratch };
