// Verify the pinned upstream source inventory and the actual Electron disclosure
// controls separately. New categories must have a deliberate FundsTrace mapping.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import {toolIcons, workIcon} from '../../../docs/prototypes/agent-workbench/navigation/work-icons.js';

// Use the same comparison at packaging time as in the upgrade rehearsal.
// The shipped adapter must carry the reviewed symbols and both of their entry points.
export async function verifyWorkIconFiles(adapter) {
  const harness = fileURLToPath(new URL('../', import.meta.url));
  const ui = fileURLToPath(new URL('../../../docs/prototypes/agent-workbench/', import.meta.url));
  for (const file of ['ui/navigation/work-icons.js', 'client/embed/client.js', 'workbench/gateway.mjs']) {
    const source = file.startsWith('ui/') ? path.join(ui, file.slice(3)) : path.join(harness, file);
    const [expected, delivered] = await Promise.all([readFile(source), readFile(path.join(adapter, file))]);
    assert.ok(expected.equals(delivered), 'Unexpected packaged Agent artwork or adapter: ' + file);
  }
}

export async function verifyWorkIconInventory(stage) {
  const upstream = path.join(stage, 'node_modules', '@deepseek-ai');
  const load = name => readFile(path.join(upstream, name), 'utf8');
  const [group, program, trigger, disclosure] = await Promise.all([
    load('dsh-client-ui-chat/src/client/chat/ChatGroupSeat.tsx'),
    load('dsh-client-ui-tool/src/client/tool/components/ProgramCallRow.tsx'),
    load('dsh-client-ui-chat/src/client/chat/TurnTriggerNodeView.tsx'),
    load('dsh-client-ui-primitives/src/client/DisclosureRow.tsx'),
  ]);
  // Read only source files in the reviewed inventory. Registrations are spread
  // across the main tool package and independent client extensions.
  const manifest = JSON.parse(await readFile(path.join(stage, 'manifest.json'), 'utf8'));
  const clients = Object.keys(manifest.files).filter(file =>
    /^node_modules\/@deepseek-ai\/[^/]+\/src\/client\/.*\.tsx?$/.test(file));
  const registered = [];
  const renderers = [];
  const controls = new Set();
  for (const file of clients) {
    const source = await readFile(path.join(stage, file), 'utf8');
    const isRow = /<(?:DisclosureRow|ToolRow|CordisCallHeader|CordisPreparingRow)\b/.test(source);
    if (isRow) renderers.push(path.basename(file, '.tsx'));
    if (isRow || /\/(?:CodeToolbar|ToolDetails|CompactionItem|TurnProcessNodeView|InspectButton|ChatGroupSeat|TurnTriggerNodeView|Deliverables|WebBlock)\.tsx$/.test(file)
      || file.endsWith('/dsh-client-ui-deliverables/src/client/ChangedFiles.tsx')) {
      for (const match of source.matchAll(/\bIcon(\w+?)(?:Regular|Medium)\b/g)) controls.add(match[1]);
    }
    for (const match of source.matchAll(/name:\s*['"]tool\.call\.toolview['"],\s*key:\s*['"]([^'"]+)/g)) {
      registered.push(match[1]);
    }
  }
  assert.deepEqual(registered.sort(), Object.values(toolIcons).flat().sort(),
    'Review dedicated tool views added or removed in the candidate Harness');
  assert.deepEqual(renderers.sort(), [
    'ActionRow', 'CommandStatusRow', 'ContextInjectionRow', 'CordisActionRow', 'CordisCallHeader',
    'CordisDefineRow', 'CordisPreparingRow', 'CordisRunRow', 'GenericToolCard', 'MessageItem',
    'PreparationCard', 'PresentRow', 'ProgramCallRow', 'QuestionToolRow', 'ReasoningRow',
    'SkillRow', 'SystemPromptRow', 'TaskCard', 'TeamCommandRow', 'ToolCallTree', 'ToolRow',
    'WorkflowRunPanel', 'ask-question-row', 'bash-sample', 'details-row', 'file-mutation-row',
    'office-row', 'read-family-row', 'search-row', 'source-code-row', 'todo-row', 'web-row',
  ].sort(), 'Review new or removed disclosure renderers');
  assert.deepEqual([...controls].sort(), [
    'AgentPresetOutline', 'ApiOutline', 'BranchOutline', 'BrowseOutline', 'CheckOutline', 'ChecklistOutline',
    'ChevronDownOutline', 'ChevronRightOutline', 'ChevronUpOutline', 'ClockOutline', 'CodeOutline',
    'ContextInjectionOutline', 'CopyOutline', 'CordisPluginOutline', 'CursorOutline', 'DeliverDoc',
    'EditOutline', 'EllipsisOutline', 'GlobeOutline', 'GoalOutline', 'HubOutline', 'InspectOutline', 'KeyboardOutline',
    'NowrapFill', 'PaperPlaneOutline', 'PlanOutline', 'PlayOutline', 'QuestionOutline', 'QueueOutline', 'RightUpOutline',
    'ScreenshotOutline', 'SearchOutline', 'SkillOutline', 'Sparkle', 'StopFill', 'ThinkOutline',
    'TrashOutline', 'UsersOutline', 'WarningOutline', 'WifiOffOutline', 'WifiOutline', 'WindowOutline', 'WrapFill',
  ].sort(), 'Review changed upstream work-control glyphs');
  const keys = (source, constant) => {
    const body = source.split('const ' + constant + ':')[1]?.split('= {')[1]?.split('\n}')[0];
    assert.ok(body, 'Review upstream ' + constant + ' declaration');
    return [...body.matchAll(/^\s*(\w+):/gm)].map(match => match[1]).sort();
  };
  const activities = keys(group, 'PROCESS_ICONS');
  assert.deepEqual(activities, [
    'thinking', 'read', 'readImage', 'search', 'edit', 'write', 'commands', 'code',
    'webSearch', 'webFetch', 'subagents', 'plan', 'questions', 'tools', 'context',
  ].sort(), 'Review new/removed step activities and update D symbols');
  assert.equal(new Set(activities.map(activity => workIcon({activity}))).size, activities.length);
  assert.deepEqual(keys(program, 'ACTIVITY_ICONS'), [
    'read', 'search', 'edit', 'commands', 'web', 'agents', 'plan', 'questions', 'tasks',
    'sessions', 'computer', 'browser', 'messages', 'skills', 'deliverables', 'plugins', 'workflows',
  ].sort(), 'Review program-call activities');
  assert.deepEqual(keys(trigger, 'TRIGGER_ICONS'), [
    'continue', 'request', 'goal', 'agent', 'team', 'subagent', 'github', 'webhook', 'schedule', 'job', 'plugin',
  ].sort(), 'Review turn triggers');
  for (const marker of ['data-disclosure-header', 'data-disclosure-row', 'aria-expanded']) {
    assert.ok(disclosure.includes(marker), 'Review upstream disclosure markup: ' + marker);
  }
}
