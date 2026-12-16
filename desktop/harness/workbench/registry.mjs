// The installed app keeps each case's Agent conversations and files in a home of its own under
// userData/agent-workbench/cases. This registry is the only authority for removing them: a home is named and owned
// here before its folder is made, and only registered case homes are ever sent to the Recycle Bin (never by scanning).
//
// Compatibility contract: a case home belongs to the case incarnation `<id>-<created_at>`, with created_at exactly as
// GET /api/cases returns it. Changing that value or its serialization would make every case look deleted; purgePlan
// refuses such a batch (see below) instead of acting on it.
import { createHash } from 'node:crypto';
import { readFile, rename, writeFile } from 'node:fs/promises';

export const REGISTRY_VERSION = 1;
const empty = () => ({ version: REGISTRY_VERSION, dataDir: null, homes: {} });

/** A short, path-friendly folder name for a case incarnation (Windows paths stay well under their limits). */
export function caseHomeName(caseKey) {
  return 'c-' + createHash('sha256').update(String(caseKey)).digest('hex').slice(0, 20);
}

function valid(value) {
  if (!value || typeof value !== 'object' || value.version !== REGISTRY_VERSION) return false;
  if (value.dataDir !== null && typeof value.dataDir !== 'string') return false;
  if (!value.homes || typeof value.homes !== 'object' || Array.isArray(value.homes)) return false;
  return Object.entries(value.homes).every(([name, home]) => /^[a-z]-[0-9a-f]{20}$|^t-[0-9]{1,3}$/.test(name) && home
    && ['case', 'tools'].includes(home.role) && typeof home.caseKey === 'string');
}

/**
 * Read the registry. A missing file is an empty registry; an unreadable or malformed one is kept aside under a new
 * name (never overwritten) and read as empty with `damaged: true`, so nothing is removed on its account.
 */
export async function loadRegistry(file) {
  let text;
  try { text = await readFile(file, 'utf8'); } catch (error) { if (error?.code === 'ENOENT') return { registry: empty(), damaged: false }; throw error; }
  try {
    const value = JSON.parse(text);
    if (valid(value)) return { registry: value, damaged: false };
  } catch { /* kept aside below */ }
  await rename(file, file + '.damaged-' + new Date().toISOString().replace(/[:.]/g, '-')).catch(() => {});
  return { registry: empty(), damaged: true };
}

export async function saveRegistry(file, registry) {
  const temporary = file + '.' + process.pid + '.tmp';
  await writeFile(temporary, JSON.stringify(registry, null, 2) + '\n', { mode: 0o600 });
  await rename(temporary, file);
}

/**
 * Which registered case homes may go to the Recycle Bin now. Nothing goes unless all of these hold:
 * the case list was read and is the full list (not one scoped to a single case), the registry belongs to this data
 * folder (compared by the caller on real paths), and the home's case incarnation is not among the live cases and no
 * Host is starting, running or stopping in it. A batch with more than one home whose case id is live under another
 * created_at is refused whole: that is what a changed created_at format would look like.
 */
export function purgePlan({ registry, cases, dataDir, busy = new Set() }) {
  if (!Array.isArray(cases)) return { remove: [], skipped: 'case list unavailable' };
  if (cases.some(c => c?.scoped_canvas_id != null)) return { remove: [], skipped: 'case list is scoped' };
  if (!registry?.dataDir || registry.dataDir !== dataDir) return { remove: [], skipped: 'registry belongs to another data folder' };
  const live = new Set(cases.map(c => String(c.id) + '-' + c.created_at));
  const liveIds = new Set(cases.map(c => String(c.id)));
  const remove = Object.entries(registry.homes)
    .filter(([name, home]) => home.role === 'case' && !live.has(home.caseKey) && !busy.has(name))
    .map(([name]) => name);
  const recreated = remove.filter(name => liveIds.has(String(registry.homes[name].caseId)));
  if (recreated.length > 1) return { remove: [], skipped: 'several live cases changed their created_at' };
  return { remove, skipped: null };
}
