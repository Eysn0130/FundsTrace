import type { ImportItem } from './import-workflow.mjs';

export interface ImportTreeNode {
  id: string; itemId: string; name: string; path: string;
  /** The path as written, for display only; `path` stays the member identity. */
  displayPath?: string;
  kind: 'file' | 'folder' | 'archive' | 'sheet';
  children: ImportTreeNode[]; memberPaths: string[]; fileCount: number; dispositions: Record<string, number>;
  attachment?: boolean;
  /** The member could not be read; it was retained and not imported. */
  failure?: string;
  /** The already imported file whose bytes every table of this one repeats, as shown. */
  repeats?: string;
  containsAttachments?: boolean;
  /** The receipt is in and holds no row of this file or member at all: only a heading, or nothing. */
  empty?: boolean;
  sizeBytes?: number;
  dataRows?: number;
}
const extension = (name: string) => name.split('.').at(-1)?.toLowerCase();
export function importIcon(name: string, kind?: ImportTreeNode['kind']) {
  const type = extension(name);
  return kind === 'folder' ? 'folder' : kind === 'archive' || type === 'zip' || type === 'rar' || type === '7z' ? 'import-file-zip'
    : kind === 'sheet' || type === 'xlsx' || type === 'xls' || type === 'xlsm' || type === 'et' ? 'import-file-type-xls' : type === 'csv' ? 'import-file-type-csv' : type === 'tsv' ? 'import-file-type-tsv' : type === 'txt' ? 'import-file-type-txt'
      : type === 'pdf' ? 'import-file-type-pdf' : 'import-file-type-generic';
}
export function buildImportTree(items: ImportItem[]): ImportTreeNode[] {
  return items.map(item => {
    const root: ImportTreeNode = { id: item.id, itemId: item.id, name: item.filename, path: '',
      kind: item.directory ? 'folder' : /\.(zip|rar|7z)$/i.test(item.filename) ? 'archive' : 'file',
      children: [], memberPaths: [], fileCount: 0, dispositions: {} };
    const tableSummary = item.job?.result?.table_summary ?? item.preview?.table_summary;
    const summary = tableSummary ?? item.job?.result?.feedback ?? item.preview?.feedback;
    const sheetNames = new Map((tableSummary?.documents ?? []).filter(document => typeof document.sheet === 'string' && document.sheet)
      .map(document => [String(document.member_path), String(document.sheet)]));
    const lookup = new Map<string, ImportTreeNode>([['', root]]);
    const members = summary?.members ?? [];
    const membersByPath = new Map(members.map(member => [member.member_path, member]));
    const failures = new Map((tableSummary?.member_failures ?? []).map(failure => [failure.member_path, failure.reason]));
    const repeats = new Map((tableSummary?.member_repeats ?? []).map(repeat => [repeat.member_path, `${repeat.archive ? `「${repeat.archive}」里的` : ''}「${repeat.filename}」`]));
    // Display only: an archive member's name as written (a GBK name read as cp437). Paths stay raw.
    const memberNames = tableSummary?.member_names ?? {};
    for (const member of members) {
      const parts = root.kind === 'file' && ['table.csv', item.filename].includes(member.member_path) ? [] : member.member_path.split('/');
      const written = memberNames[member.member_path]?.split('/');
      const shown = written?.length === parts.length ? written : [...parts];
      if (root.kind === 'folder' && parts[0] === root.name) { parts.shift(); shown.shift(); }
      const sheetName = sheetNames.get(member.member_path);
      if (sheetName && parts.at(-2) === 'worksheets') { parts.splice(-2, 1); shown.splice(-2, 1); }
      let parent = root, path = '', displayPath = '';
      root.memberPaths.push(member.member_path);
      for (let index = 0; index < parts.length; index++) {
        path = path ? `${path}/${parts[index]}` : parts[index];
        displayPath = displayPath ? `${displayPath}/${shown[index]}` : shown[index];
        let node = lookup.get(path);
        if (!node) {
          const file = index === parts.length - 1 ? /\.[^./]+$/.test(parts[index]) : !!sheetName && index === parts.length - 2 && /\.(?:xls|xlsx|xlsm|et|html?|docx|pdf)$/i.test(parts[index]);
          const sheet = index === parts.length - 1 && sheetName;
          node = { id: `${item.id}:${path}`, itemId: item.id, name: sheet || shown[index], path, displayPath,
            kind: sheet ? 'sheet' : /\.(zip|rar|7z)$/i.test(parts[index]) ? 'archive' : file ? 'file' : index === parts.length - 1 ? 'sheet' : 'folder',
            children: [], memberPaths: [], fileCount: 0, dispositions: {} };
          parent.children.push(node); lookup.set(path, node);
        }
        node.memberPaths.push(member.member_path); parent = node;
      }
    }
    const outcomes = new Map((item.job?.member_results ?? []).map(row => [row.member_path, row.dispositions]));
    function finish(node: ImportTreeNode): number {
      if (node.kind === 'file' && node.children.length === 1 && node.children[0].kind === 'sheet') node.children = [];
      const soleMember = node.memberPaths.length === 1 ? membersByPath.get(node.memberPaths[0]) : undefined;
      if (!node.children.length && soleMember?.role === 'attachment') {
        node.kind = 'file';
        node.attachment = true;
        node.failure = failures.get(soleMember.member_path);
      }
      const descendants = node.children.reduce((total, child) => total + finish(child), 0);
      node.fileCount = node.kind === 'file' ? 1 : node.children.length ? descendants : node.kind === 'sheet' ? 1 : 0;
      if (node.kind === 'file' || node.kind === 'sheet') {
        const names = new Set(node.memberPaths.map(path => repeats.get(path)));
        node.repeats = names.size === 1 ? [...names][0] : undefined;
      }
      for (const path of node.memberPaths) {
        const member = membersByPath.get(path);
        if (member?.role === 'attachment') node.containsAttachments = true;
        else if (member) node.dataRows = (node.dataRows ?? 0) + member.row_count;
        for (const [disposition, count] of Object.entries(outcomes.get(path) ?? {})) {
          // A member that could not be read is not imported; it is not a row awaiting review.
          const key = failures.has(path) && disposition === 'unresolved' ? 'not_imported' : disposition;
          node.dispositions[key] = (node.dispositions[key] ?? 0) + count;
        }
      }
      if (node === root) {
        node.sizeBytes = item.sizeBytes;
        if (!summary && node.kind === 'file') node.dataRows = item.job?.result?.total ?? item.preview?.stats.total;
      }
      const result = item.job?.result;
      node.empty = !node.attachment && !node.failure && (summary
        ? item.job?.member_results !== undefined && node.memberPaths.length > 0 && !node.dataRows && !Object.values(node.dispositions).some(Boolean)
        : node === root && !!result && !result.ok && !result.rows_dup) || undefined;
      if (node.sizeBytes === undefined && node.kind === 'file' && soleMember && !['xls', 'xlsx'].includes(soleMember.encoding)) node.sizeBytes = soleMember.size_bytes;
      return node.fileCount;
    }
    finish(root);
    return root;
  });
}
export function firstImportFile(node: ImportTreeNode): ImportTreeNode {
  return node.children.length ? firstImportFile(node.children[0]) : node;
}
export function filterImportTree(nodes: ImportTreeNode[], query: string): ImportTreeNode[] {
  const term = query.trim().toLocaleLowerCase();
  if (!term) return nodes;
  return nodes.flatMap(node => {
    if (`${node.name}\n${node.path}`.toLocaleLowerCase().includes(term)) return [node];
    const children = filterImportTree(node.children, term);
    return children.length ? [{ ...node, children }] : [];
  });
}
export function flattenImportTree(nodes: ImportTreeNode[], collapsed: Set<string>, level = 1, parentId?: string, ancestorLines: boolean[] = []): { node: ImportTreeNode; level: number; parentId?: string; last: boolean; ancestorLines: boolean[] }[] {
  return nodes.flatMap((node, index) => {
    const last = index === nodes.length - 1;
    return [{ node, level, parentId, last, ancestorLines }, ...(!collapsed.has(node.id) ? flattenImportTree(node.children, collapsed, level + 1, node.id, [...ancestorLines, !last]) : [])];
  });
}
