import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import { readFile, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import type { Plugin } from 'vite';

const apiPort = process.env.FUNDS_TRACE_DEV_API_PORT || '8300';
if (!/^[0-9]{1,5}$/.test(apiPort) || Number(apiPort) < 1 || Number(apiPort) > 65535) {
  throw new Error('FUNDS_TRACE_DEV_API_PORT must be a loopback port from 1 to 65535');
}
const backend = `http://127.0.0.1:${apiPort}`;

// Vite prefixes the shared URLs in index.html with base in development.
// The in-memory host preview must also work without a running API server.
const sharedAssets: Plugin = {
  name: 'funds-trace-dev-assets',
  apply: 'serve',
  configureServer(server) {
    const assets = new Map([
      ['appearance.css', 'text/css'], ['appearance.js', 'text/javascript'],
      ['desktop-updates.css', 'text/css'], ['desktop-updates.js', 'text/javascript'],
      ['favicon.ico', 'image/x-icon'], ['favicon-32.png', 'image/png'],
    ].map(([file, type]) => [`${server.config.base}static/${file}`, { file, type }]));
    // Dialogs use root-relative icons, including names chosen by file type and status.
    for (const icon of readdirSync(new URL('../static/ui-icons/', import.meta.url), { withFileTypes: true })) {
      if (!icon.isFile() || !/^[a-z0-9-]+\.svg$/.test(icon.name)) continue;
      const file = `ui-icons/${icon.name}`;
      assets.set(`/static/${file}`, { file, type: 'image/svg+xml' });
    }
    server.middlewares.use((req, res, next) => {
      const asset = assets.get(req.url?.split('?', 1)[0] ?? '');
      if (!asset || (req.method !== 'GET' && req.method !== 'HEAD')) return next();
      readFile(new URL(`../static/${asset.file}`, import.meta.url), (err, data) => {
        if (err) return next(err);
        res.setHeader('Content-Type', asset.type);
        res.end(data);
      });
    });
  },
};

export default defineConfig({
  plugins: [react(), sharedAssets],
  base: '/workspace/',
  server: {
    host: '127.0.0.1',
    proxy: {
      '/workspace/assets': backend,
      '/api': backend,
      '/static': backend,
      '/license': backend,
      '^/(?:\\?.*)?$': backend,
      '^/analysis(?:\\?.*)?$': backend,
    },
  },
  build: { target: 'es2022', rollupOptions: {
    preserveEntrySignatures: 'strict',
    input: { main: fileURLToPath(new URL('./index.html', import.meta.url)), 'import-entry': fileURLToPath(new URL('./src/standalone/import-entry.tsx', import.meta.url)) },
    output: { entryFileNames: chunk => chunk.name === 'import-entry' ? 'assets/import-entry.js' : 'assets/[name]-[hash].js' },
  } },
  test: { environment: 'jsdom', globals: true, setupFiles: ['./src/test-setup.ts'] },
});
