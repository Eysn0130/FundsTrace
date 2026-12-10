// This local observer is inserted only by the disposable offline acceptance command.
import { writeFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import assert from 'node:assert/strict';
import { readHarnessPolicy } from './readback.mjs';

export const inject = ['appReady'];
export function apply(ctx) {
  ctx.appReady.onReady(() => setImmediate(async () => {
    let report;
    try {
      report = await readHarnessPolicy(ctx);
      const {buildSessionHeader} = await import(pathToFileURL(process.env.FT_POLICY_SESSION_API).href);
      const store = ctx.get('sessions');
      const id = 'ft-synthetic-policy-child';
      const header = buildSessionHeader(id, {parentSession:'ft-synthetic-policy-parent', origin:'subagent', delegationDepth:1, cwd:process.cwd()});
      const data = await ctx.get('sessionData').create(header, {});
      let detach;
      try {
        const session = store.prepare(data, {mode:'create'});
        await data.flush();
        detach = store.enter(session);
        store.announce(session);
        session.append('turn/start',{turn:1});
        const registry = ctx.get('deepseekLlmApiExtensions');
        const req = {hostname:'api.deepseek.com', sessionId:id, signal:AbortSignal.timeout(5000),
          body:{messages:[{role:'user',content:'Synthetic readback sample. '.repeat(40)}]}};
        const prepared = await registry.prepare(req);
        report.requestExtensionFields = Object.keys(prepared.fields);
        report.requestExtensionHeaders = Object.keys(registry.headers(req));
        // Requests the user sends to DeepSeek's own models carry upstream's routing headers; the session log is not
        // attached until the user turns it on.
        assert.ok(!report.requestExtensionFields.includes('dsh_session_log'), 'session logs attached by default');
      } finally {
        try { await data.close(); } finally { detach?.(); }
      }
    } catch (error) {
      report = {error:error.message};
    } finally {
      writeFileSync(process.env.FT_POLICY_REPORT, JSON.stringify(report), {mode:0o600, flag:'wx'});
      process.emit('SIGTERM');
    }
  }));
}
