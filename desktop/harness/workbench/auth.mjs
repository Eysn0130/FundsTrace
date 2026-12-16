import { readHarnessPolicy } from '../policy/readback.mjs';
import { upgradeLocalDefault } from './local-identity.mjs';
import { readFileSync } from 'node:fs';

// A separate credential for this one disposable Harness process. The FundsTrace
// sidecar bootstrap credential belongs to Main and never reaches this plugin.
const peerKey = readFileSync(0, 'utf8');
if (!/^[a-f0-9]{64}$/.test(peerKey)) throw new Error('Missing parent handshake');
export const inject = ['connection', 'connection.authentication', 'appReady', 'clientModules', 'agentPresets', 'workspaceController'];
export function apply(ctx) {
  ctx.connection.authentication.register({
    authenticate({ headers }) {
      const key = headers.get?.('x-ft-harness') ?? headers['x-ft-harness'];
      return key === peerKey ? ctx.connection.browserPeer : undefined;
    },
  });
  ctx.appReady.onReady(() => setImmediate(async () => {
    try {
      const readback = await readHarnessPolicy(ctx, {syntheticModel:process.env.FT_HARNESS_TEST_MODEL, localModel:process.env.FT_HARNESS_LOCAL_MODEL});
      await upgradeLocalDefault(ctx, process.env.FT_HARNESS_LOCAL_MODEL);
      await ctx.workspaceController.create({path:process.cwd()});
      process.send?.({type:'fundstrace-policy-ready',readback});
    } catch (error) {
      // Main logs why the Host was refused (no data, only the check that failed).
      process.send?.({type:'fundstrace-policy-failed',message:String(error?.message || error).slice(0, 300)}, () => process.exit(1));
      setTimeout(() => process.exit(1), 500);
    }
  }));
  if (process.connected) process.once('disconnect', () => process.exit(0));
}
