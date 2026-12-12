// Verify the pinned upstream source inventory and the actual Electron disclosure
// controls separately. New categories must have a deliberate FundsTrace mapping.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import path from 'node:path';
import {toolIcons, workIcon} from '../../../docs/prototypes/agent-workbench/navigation/work-icons.js';

export async function verifyWorkIconInventory(stage) {
  const upstream = path.join(stage, 'node_modules', '@deepseek-ai');
  const load = name => readFile(path.join(upstream, name), 'utf8');
  const [group, program, trigger, disclosure] = await Promise.all([
    load('dsh-client-ui-chat/src/client/chat/ChatGroupSeat.tsx'),
    load('dsh-client-ui-tool/src/client/tool/components/ProgramCallRow.tsx'),
    load('dsh-client-ui-chat/src/client/chat/TurnTriggerNodeView.tsx'),
    load('dsh-client-ui-primitives/src/client/DisclosureRow.tsx'),
  ]);
  // Read only source files in the reviewed inventory. Registrations are spread
  // across the main tool package and independent client extensions.
  const manifest = JSON.parse(await readFile(path.join(stage, 'manifest.json'), 'utf8'));
  const clients = Object.keys(manifest.files).filter(file =>
    /^node_modules\/@deepseek-ai\/[^/]+\/src\/client\/.*\.tsx?$/.test(file));
  const registered = [];
  for (const file of clients) {
    const source = await readFile(path.join(stage, file), 'utf8');
    for (const match of source.matchAll(/name:\s*['"]tool\.call\.toolview['"],\s*key:\s*['"]([^'"]+)/g)) {
      registered.push(match[1]);
    }
  }
  assert.deepEqual(registered.sort(), Object.values(toolIcons).flat().sort(),
    'Review dedicated tool views added or removed in the candidate Harness');
  const keys = (source, constant) => {
    const body = source.split('const ' + constant + ':')[1]?.split('= {')[1]?.split('\n}')[0];
    assert.ok(body, 'Review upstream ' + constant + ' declaration');
    return [...body.matchAll(/^\s*(\w+):/gm)].map(match => match[1]).sort();
  };
  const activities = keys(group, 'PROCESS_ICONS');
  assert.deepEqual(activities, [
    'thinking', 'read', 'readImage', 'search', 'edit', 'write', 'commands', 'code',
    'webSearch', 'webFetch', 'subagents', 'plan', 'questions', 'tools', 'context',
  ].sort(), 'Review new/removed step activities and update D symbols');
  assert.equal(new Set(activities.map(activity => workIcon({activity}))).size, activities.length);
  assert.deepEqual(keys(program, 'ACTIVITY_ICONS'), [
    'read', 'search', 'edit', 'commands', 'web', 'agents', 'plan', 'questions', 'tasks',
    'sessions', 'computer', 'browser', 'messages', 'skills', 'deliverables', 'plugins', 'workflows',
  ].sort(), 'Review program-call activities');
  assert.deepEqual(keys(trigger, 'TRIGGER_ICONS'), [
    'continue', 'request', 'goal', 'agent', 'team', 'subagent', 'github', 'webhook', 'schedule', 'job', 'plugin',
  ].sort(), 'Review turn triggers');
  for (const marker of ['data-disclosure-header', 'data-disclosure-row', 'aria-expanded']) {
    assert.ok(disclosure.includes(marker), 'Review upstream disclosure markup: ' + marker);
  }
}

export async function verifyWorkRow(row, name) {
  const action = row.locator('svg[data-ft-work="action"]');
  const arrow = row.locator('svg[data-ft-work="arrow"]');
  const assertAction = async () => {
    await action.waitFor({state: 'visible', timeout: 5000});
    assert.equal(await action.locator('use').getAttribute('href'), '#ft-work-' + name);
    assert.ok(await action.evaluate(svg => {
      const seat = svg.parentElement;
      const otherVisible = [...seat.querySelectorAll('svg:not([data-ft-work])')].some(el => el.getClientRects().length);
      return !otherVisible && svg.getBBox().width > 12 && getComputedStyle(svg).opacity === '1'
        && svg.getBoundingClientRect().width === seat.getBoundingClientRect().width + 4;
    }), 'Only the framed action remains in the leading seat');
  };
  await assertAction();
  assert.equal(await row.getAttribute('aria-expanded'), 'false');
  await row.hover();
  await row.evaluate(async node => { await Promise.all(node.getAnimations({subtree:true})
    .filter(a => a.transitionProperty === 'opacity').map(a => a.finished)); });
  assert.equal(await arrow.locator('use').getAttribute('href'), '#ft-work-chev-down');
  assert.equal(await arrow.evaluate(svg => getComputedStyle(svg).opacity), '1');
  await assertAction();
  await row.press('Enter');
  assert.equal(await row.getAttribute('aria-expanded'), 'true');
  assert.equal(await arrow.locator('use').getAttribute('href'), '#ft-work-chev-up');
  await assertAction();
  assert.ok(await arrow.evaluate(svg => svg.previousElementSibling?.textContent.trim().length > 0));
  await row.press('Space');
  assert.equal(await row.getAttribute('aria-expanded'), 'false');
  await assertAction();
}

// Rare rows have no trigger in the offline synthetic provider. Exercise their
// public markup inside the live frame, including title position and React-like replacement.
export async function verifyWorkVariants(frame) {
  const fixture = await frame.evaluateHandle(() => {
    const root = document.createElement('div');
    root.dataset.conversationRegion = 'chat';
    root.style.cssText = 'position:fixed;inset:40px 0 auto;z-index:10000;background:Canvas;--dsh-content-font-delta:-2px';
    root.innerHTML = `
      <style>
        [data-ft-fixture] button {display:flex;align-items:center;width:100%}
        [data-ft-fixture] button:focus-visible [data-compaction-icon=context] {opacity:0}
        [data-ft-fixture] button:not(:focus-visible) [data-compaction-icon=open] {opacity:0}
        [data-ft-fixture] svg {width:14px;height:14px}
      </style>
      <section data-ft-fixture>
        <button data-compaction-seq="1"><span aria-hidden="true">
          <span data-compaction-icon="context"><svg data-icon="dsw-icon-api-outline-regular"></svg></span>
          <span data-compaction-icon="open"><svg data-icon="dsw-icon-chevron-right-outline-regular"></svg></span>
        </span><span>压缩上下文</span><span>摘要</span></button>
        <section data-turn-trigger><button aria-expanded="true">
          <span><svg data-icon="dsw-icon-clock-outline-regular"></svg></span>
          <span>定时触发</span><time>12:00</time><svg data-icon="dsw-icon-chevron-down-outline-regular"></svg>
        </button><div>说明</div></section>
        <div data-tool="ask_user_question"><div><div data-disclosure-header><div data-disclosure-row>
          <button aria-expanded="false"><svg data-icon="dsw-icon-question-outline-regular"></svg></button>
          <span><span><span>提问</span><button>查看问题</button></span></span>
        </div></div></div></div>
        <button data-process-activity="readImage" aria-expanded="false"><span></span><span><span><span>读取</span></span></span></button>
      </section>`;
    const seat = root.querySelector('[data-disclosure-row] button');
    seat.style.width = '16px';
    seat.onclick = () => seat.setAttribute('aria-expanded', 'true');
    document.body.append(root);
    return root;
  });
  try {
    const area = frame.locator('[data-ft-fixture]');
    const checkpoint = area.locator('[data-compaction-seq]');
    await checkpoint.focus();
    const facts = await fixture.evaluate(root => {
      const find = selector => root.querySelector(selector);
      const context = find('[data-compaction-icon=context]');
      const right = find('[data-compaction-icon=open]');
      const trigger = find('[data-turn-trigger] button');
      const icon = find('[data-process-activity] [data-ft-work=action]');
      return {
        checkpoint: context.querySelector('use')?.getAttribute('href'),
        visible: getComputedStyle(context).opacity,
        right: right.querySelector('use')?.getAttribute('href'),
        afterTitle: right.getBoundingClientRect().left >= find('[data-compaction-seq] > span:nth-child(2)').getBoundingClientRect().right,
        beforeTime: trigger.lastElementChild.getBoundingClientRect().right <= trigger.querySelector('time').getBoundingClientRect().left,
        trace: getComputedStyle(trigger.nextElementSibling).borderInlineStartWidth,
        glyph: icon.dataset.ftGlyph,
        width: icon.getBoundingClientRect().width,
        pen: getComputedStyle(icon).getPropertyValue('--ft-pen').trim(),
      };
    });
    assert.deepEqual(facts, {
      checkpoint:'#ft-work-compress', visible:'1', right:'#ft-work-chev-right', afterTitle:true,
      beforeTime:true, trace:'1px', glyph:'image', width:18, pen:'1.52',
    });
    const question = area.locator('[data-disclosure-row]');
    const seat = question.locator('button[aria-expanded]');
    await question.getByText('查看问题').click();
    assert.equal(await seat.getAttribute('aria-expanded'), 'false');
    await question.locator('[data-ft-work="arrow"]').click({timeout:3000});
    assert.equal(await seat.getAttribute('aria-expanded'), 'true');
    const group = area.locator('[data-process-activity]');
    await group.evaluate(row => {
      row.dataset.processActivity = 'future-category';
      row.firstElementChild.innerHTML = '<svg data-icon="dsw-icon-new-regular"></svg>';
    });
    await group.locator('[data-ft-glyph="tool"]').waitFor({state:'attached', timeout:3000});
    assert.equal(await group.locator('[data-icon]').isVisible(), false);
  } finally {
    await fixture.evaluate(root => root.remove());
    await fixture.dispose();
  }
}
