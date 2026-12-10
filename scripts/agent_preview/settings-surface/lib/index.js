import {readFileSync} from 'node:fs';
// Runs in an explicitly paired Web profile. The parent never receives the Host transport.
export function apply(ctx, config) {
  const parent = config?.parentOrigin;
  const url = new URL(parent);
  if (url.origin !== parent || url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port) {
    throw Error('Expected the paired loopback FundsTrace origin');
  }
  const schedule = readFileSync(new URL('./schedule.js', import.meta.url), 'utf8');
  ctx.on('webserver/index-inject', table => {
    table.push({kind:'global', name:'__FUNDSTRACE_PARENT_ORIGIN__', value:parent},
               {kind:'script', placement:'head', text:schedule});
  });
}
