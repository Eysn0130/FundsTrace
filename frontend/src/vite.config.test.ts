import { readFile } from 'node:fs/promises';
import { basename, resolve } from 'node:path';
import { createServer } from 'vite';
import { expect, test } from 'vitest';

test('the Vite host preview loads shared assets without a backend', async () => {
  const vite = await createServer({
    server: {
      host: '127.0.0.1', port: 0, hmr: false, watch: null, preTransformRequests: false,
      // A regression must fail locally, never contact an instance on the default API port.
      proxy: { '/static': { bypass: () => false } },
    },
    optimizeDeps: { noDiscovery: true, include: [] },
    logLevel: 'silent',
  });
  try {
    await vite.listen();
    const address = vite.httpServer!.address();
    if (!address || typeof address === 'string') throw new Error('Missing Vite port');
    const url = new URL(`http://127.0.0.1:${address.port}/workspace/host-preview/`);
    const page = await fetch(url);
    const html = new DOMParser().parseFromString(await page.text(), 'text/html');
    const assets = [...html.querySelectorAll('script[src],link[href]')]
      .map(node => node.getAttribute('src') ?? node.getAttribute('href')!)
      .filter(path => path.startsWith('/workspace/static/'));
    expect(new Set(assets).size).toBe(6);
    for (const path of assets) {
      const asset = new URL(path, url);
      asset.searchParams.set('v', '1');
      const response = await fetch(asset);
      const type = path.endsWith('.js') ? /javascript/ : path.endsWith('.css') ? /text\/css/ : /^image\//;
      expect.soft(response.status, path).toBe(200);
      expect.soft(response.headers.get('content-type'), path).toMatch(type);
      const original = await readFile(resolve('../static', basename(asset.pathname)));
      expect.soft(Buffer.from(await response.arrayBuffer()).equals(original), path).toBe(true);
    }
    // Dialogs and the synthetic CSV feedback use these root-relative icons.
    for (const name of ['x', 'upload', 'search', 'import-file-type-csv', 'import-clock', 'file-plus']) {
      const icon = await fetch(new URL(`/static/ui-icons/${name}.svg`, url));
      expect(icon.status, name).toBe(200);
      expect(icon.headers.get('content-type')).toMatch(/^image\/svg\+xml/);
      expect(await icon.text()).toBe(await readFile(`../static/ui-icons/${name}.svg`, 'utf8'));
    }
    for (const path of ['/static/ui-icons/LICENSE', '/static/app.js', '/workspace/static/AGENTS.md']) {
      const other = await fetch(new URL(path, url), { headers: { Accept: 'text/plain' } });
      expect(other.status, path).toBe(404);
    }
    expect((await fetch(new URL('/static/ui-icons/x.svg', url), { method: 'POST' })).status).toBe(404);
  } finally {
    await vite.close();
  }
});
