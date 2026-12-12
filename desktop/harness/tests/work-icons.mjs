import assert from 'node:assert/strict';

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
  const page = row.page();
  const original = await page.evaluate(() => window.FundsAppearance.get());
  try {
    for (const theme of ['dark', 'light']) {
      const colors = new Set();
      for (const accent of ['blue', 'teal', 'violet', 'amber', 'rose']) {
        const link = await page.evaluate(value => {
          window.FundsAppearance.save({...window.FundsAppearance.get(), ...value});
          const probe = document.createElement('span');
          probe.style.color = 'var(--accent-link)';
          document.body.append(probe);
          const result = getComputedStyle(probe).color;
          probe.remove();
          return result;
        }, {theme, accent});
        const tint = await action.evaluate(async (svg, link) => {
          const probe = document.createElement('span');
          probe.style.color = 'color-mix(in srgb, ' + link + ' 28%, var(--dsw-alias-label-secondary))';
          svg.parentElement.parentElement.parentElement.append(probe);
          try {
            const deadline = performance.now() + 2500;
            while (performance.now() < deadline) {
              if (getComputedStyle(svg).color === getComputedStyle(probe).color) return getComputedStyle(svg).color;
              await new Promise(requestAnimationFrame);
            }
            throw Error('The work icon did not follow the active accent');
          } finally { probe.remove(); }
        }, link);
        colors.add(tint);
      }
      assert.equal(colors.size, 5, 'each theme follows all five live accents');
    }
  } finally {
    await page.evaluate(value => window.FundsAppearance.save(value), original);
  }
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
        :where([data-ft-fixture]) div:has(> [data-subcalls]) {margin-left:22px;padding-left:8px;border-left:1px solid}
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
        <div data-tool="read">
          <div data-code-block-banner><button><svg data-icon="dsw-icon-wrap-fill-regular"><use href="#dsw-icon-wrap-fill-regular"/></svg></button>
            <button><svg data-icon="dsw-icon-copy-outline-regular"><use href="#dsw-icon-copy-outline-regular"/></svg></button></div>
          <div data-web="search"><a><svg viewBox="0 0 16 16"><path d="M1 1H15"/></svg></a></div>
        </div>
        <div data-changed-files><button aria-expanded="false"><svg data-icon="dsw-icon-chevron-down-outline-regular"></svg></button></div>
        <div data-presented-files-row></div><button aria-expanded="true"><svg data-icon="dsw-icon-chevron-up-outline-regular"></svg></button>
        <div data-chat-call-id="synthetic"><div><div data-subcalls></div></div></div>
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
      beforeTime:true, trace:'0px', glyph:'image', width:18, pen:'1.52',
    });
    const controls = () => area.locator('[data-ft-work="control"]').evaluateAll(nodes =>
      nodes.map(use => use.getAttribute('href')).sort());
    const expected = ['compress', 'chev-right', 'clock', 'chev-down', 'wrap', 'copy', 'globe', 'chev-down', 'chev-up'];
    assert.deepEqual(await controls(), expected.map(name => '#ft-work-' + name).sort());
    const banner = area.locator('[data-code-block-banner]');
    await banner.locator('button').first().hover();
    assert.equal(await banner.locator('svg > use:not([data-ft-work])').first().isVisible(), false);
    await banner.evaluate(node => {
      const [wrap, copy] = node.querySelectorAll('svg');
      wrap.dataset.icon = 'dsw-icon-nowrap-fill-regular';
      copy.dataset.icon = 'dsw-icon-check-outline-regular';
      wrap.firstElementChild.setAttribute('href', '#' + wrap.dataset.icon);
      copy.firstElementChild.setAttribute('href', '#' + copy.dataset.icon);
    });
    assert.deepEqual(await banner.locator('use[data-ft-work]').evaluateAll(nodes =>
      nodes.map(use => use.getAttribute('href'))), ['#ft-work-nowrap', '#ft-work-check']);
    const question = area.locator('[data-disclosure-row]');
    const seat = question.locator('button[aria-expanded]');
    await question.getByText('查看问题').click();
    assert.equal(await seat.getAttribute('aria-expanded'), 'false');
    await question.locator('[data-ft-work="arrow"]').click({timeout:3000});
    assert.equal(await seat.getAttribute('aria-expanded'), 'true');
    assert.equal(await area.locator('[data-subcalls]').evaluate(node =>
      node.getBoundingClientRect().left - node.closest('[data-chat-call-id]').getBoundingClientRect().left), 0);
    const group = area.locator('[data-process-activity]');
    await group.evaluate(row => row.removeAttribute('aria-expanded'));
    await group.hover();
    assert.equal(await group.locator('[data-ft-work="arrow"]').count(), 0);
    assert.equal(await group.evaluate(row => getComputedStyle(row).getPropertyValue('--ft-frame-opacity').trim()), '.74');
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
