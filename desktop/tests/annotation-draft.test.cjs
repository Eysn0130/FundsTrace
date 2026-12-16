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
  assert.ok(text.includes('\n> 原文\n> 用户注释：这是原文的一行'));
  assert.ok(text.includes('\n用户注释：核对这句话'));
  assert.doesNotMatch(text,/private|local-only/);
  assert.throws(()=>modelText('{"items":[]}'));
});

test('browser element text is distinct from the page title and computed properties', async () => {
  const {modelText} = await import('../../docs/prototypes/agent-workbench/annotation-draft.js');
  const source = {kind:'web',title:'十二月对账简报',resource:'https://example.test/summary?private',
    excerpt:'查看明细',location:'button · 96 × 45 · 背景 #175CD3 · 内边距 12px 18px',
    locator:JSON.stringify({type:'web',excerptKind:'text',path:[1,2],documentKey:'local-only'})};
  const group = {session:randomUUID(),items:[{id:randomUUID(),number:1,source,comment:'这个按钮显示什么？'}]};
  const message = modelText(JSON.stringify(group));
  assert.match(message,/> 元素可见文字：查看明细\n> 选择器与样式：button · 96 × 45 · 背景 #175CD3 · 内边距 12px 18px/);
  assert.ok(message.includes('\n> 来源网页：十二月对账简报'));
  assert.doesNotMatch(message,/local-only|private/);
  source.excerpt='<div>';
  assert.ok(modelText(JSON.stringify(group)).includes('元素可见文字：<div>'));
  source.locator=JSON.stringify({type:'web',excerptKind:'alt'});
  assert.ok(modelText(JSON.stringify(group)).includes('图片替代文本：<div>'));
});
