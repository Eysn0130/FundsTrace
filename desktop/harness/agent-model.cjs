'use strict';
// The foreground Agent's default model: the local Qwen through the data service's loopback relay
// (GET /__desktop/agent-model). Plain Node http with the bootstrap header, as for /__desktop/health: the route refuses
// browser-style requests. Resolves {baseUrl, model, apiKey} when available, else null (models not downloaded, not enough
// memory, no runtime, or a data service without the route), so the panel offers 请选择模型.
const http = require('node:http');

// header: Main's bootstrap header name (host-policy.cjs HEADER); this file ships in harness-adapter, apart from Main.
function agentModel(port, token, header, timeout = 3000) {
  return new Promise(resolve => {
    const req = http.get({ hostname: '127.0.0.1', port, path: '/__desktop/agent-model', headers: { [header]: token }, timeout }, response => {
      let body = '';
      response.on('data', chunk => { body += chunk; if (body.length > 4096) req.destroy(); });
      response.on('end', () => {
        try {
          const value = JSON.parse(body);
          if (response.statusCode !== 200 || value.available !== true) return resolve(null);
          if (typeof value.baseUrl !== 'string' || typeof value.model !== 'string' || typeof value.apiKey !== 'string') return resolve(null);
          resolve({ baseUrl: value.baseUrl, model: value.model, apiKey: value.apiKey });
        } catch { resolve(null); }
      });
    });
    req.on('timeout', () => req.destroy());
    req.on('error', () => resolve(null));
  });
}

module.exports = { agentModel };
