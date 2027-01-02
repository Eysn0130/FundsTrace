// The tools Host only. Its workspace belongs to no case, so that 浏览器 and 终端 stay when the case changes.
// While a case is open, whatever asks for a folder without naming one gets that case's own: the terminals above all, and
// upstream's @ files and skills of this Host. Main names it, over this process's own pipe, at every change of case.
import {stat} from 'node:fs/promises';

export const inject = ['workingDirectory'];
export function apply(ctx, _config, channel = process) {
  let folder = null;
  const receive = message => {
    if (message?.type !== 'fundstrace-tools-folder') return;
    folder = typeof message.path === 'string' ? message.path : null;
    channel.send?.({type:'fundstrace-tools-folder-set', n:message.n}, () => {});
  };
  ctx.effect(() => { channel.on('message', receive); return () => channel.off('message', receive); }, 'fundstrace: tools folder');
  ctx.on('working-directory/access', async (access, next) => {
    const here = folder;
    return access.path === null && here && (await stat(here).catch(() => null))?.isDirectory() ? here : next();
  });
}
