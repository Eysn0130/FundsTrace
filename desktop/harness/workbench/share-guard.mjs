// Case Host only, on the Harness's public tool hook: no tool comes back to this computer over its own network share,
// where Windows would not know the Agent (data-guard.mjs).
import {outsideObjection} from './data-guard.mjs';

export const inject = ['tools'];
export function apply(ctx) {
  ctx.on('tools/pre-execute', (exec, next) => {
    const reason = outsideObjection(exec);
    return reason ? {kind: 'deny', reason} : next();
  }, {prepend: true});
}
