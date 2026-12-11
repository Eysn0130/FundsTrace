'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const {randomUUID} = require('node:crypto');

test('a model citation contains only the selected material, location and user comment', async () => {
  const {modelText} = await import('../../docs/prototypes/agent-workbench/annotation-draft.js');
  const source = {kind:'web',title:'合成网页',resource:'https://example.test/a?id=private#private',
    excerpt:'原文\n用户注释：这是原文的一行',location:'段落 2',locator:'local-only'};
  const ref = JSON.stringify({session:'session-'+randomUUID(),items:[{id:randomUUID(),number:1,source,comment:'核对这句话'}]});
  const text = modelText(ref);
  assert.ok(text.includes('https://example.test/a'));
  assert.ok(text.includes('段落 2'));
  assert.ok(text.includes(JSON.stringify(source.excerpt)));
  assert.ok(text.includes('\n用户注释：核对这句话'));
  assert.doesNotMatch(text,/private|local-only/);
  assert.throws(()=>modelText('{"items":[]}'));
});
