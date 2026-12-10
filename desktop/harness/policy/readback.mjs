import assert from 'node:assert/strict';
import { syntheticProvider, localProvider } from './policy.mjs';

const forbiddenServices = [
  'pluginMarket', 'deepseekAccount', 'cliAccounts', 'mcpAccounts',
  'mcpManager', 'remoteConnection', 'productTelemetry', 'productAnalytics', 'sessionTelemetry',
  'officeKit', 'sessionLogDeepSeek', 'sessionFeedback', 'messageFeedback', 'dynamicCordisRunner'
];
const forbiddenClients = [
  'ui-plugin-market', 'ui-plugin-recommendations',
  'ui-settings-account', 'ui-account-notifications', 'ui-connector-account', 'ui-settings-session-log',
  'product-analytics', 'ui-sidebar', 'ui-cordis', 'remote-connection', 'ui-message-feedback', 'ui-settings-web-search'
].map(name => '@deepseek-ai/dsh-client-' + name);
const blockedTools = new Set([
  'tool-bash', 'tool-pwsh', 'tool-bash-persistent', 'tool-pwsh-persistent', 'terminal', 'terminal-bash',
  'tool-schedule', 'tool-document', 'tool-terminal', 'terminal-panel', 'tool-cordis', 'plugin-manager/tools', 'plugin-market/tools', 'tool-web'
].map(name => '@deepseek-ai/dsh-' + name));

/** Call after appReady, outside plugin activation. Inspects live host state without creating sessions or making requests. */
export async function readHarnessPolicy(ctx, {syntheticModel, localModel, permission} = {}) {
  const required = name => {
    const value = ctx.get(name);
    assert.ok(value, 'Missing Host service ' + name);
    return value;
  };
  const observedServices = Object.fromEntries(forbiddenServices.map(name => [name, Boolean(ctx.get(name))]));
  assert.deepEqual(Object.keys(observedServices).filter(name => observedServices[name]), [], 'Forbidden Host service mounted');
  const graph = required('clientModules').graph().entries.map(row => row.id);
  for (const id of ['ui-chat', 'ui-settings', 'ui-workspace']) {
    assert.ok(graph.includes('@deepseek-ai/dsh-client-' + id), 'Incomplete Web client graph: ' + id);
  }
  assert.deepEqual(graph.filter(id => forbiddenClients.includes(id)), [], 'Forbidden client modules published');

  const presets = await required('agentPresets').compositionInventory();
  assert.deepEqual(presets.map(p => p.id).sort(), ['minimal', 'ptc', 'standard']);
  const presetTools = Object.fromEntries(presets.map(preset => {
    assert.ok(!preset.broken, 'Unusable preset ' + preset.id + ': ' + preset.broken);
    const selected = preset.rows.filter(row => blockedTools.has(row.moduleName));
    assert.ok(selected.length, 'Cannot inspect restricted tools for ' + preset.id);
    for (const row of selected) assert.equal(row.enabled, false, preset.id + ': ' + row.moduleName);
    return [preset.id, selected.map(row => row.entryId)];
  }));
  const web = required('web').listProviders();
  assert.deepEqual(web, {search: [], fetch: []}, 'An outbound web provider is registered');
  const llm = required('llm');
  const providers = llm.listProviders().map(row => row.id);
  const expected = syntheticModel !== undefined ? [syntheticProvider] : localModel ? [localProvider] : [];
  assert.deepEqual(providers, expected, 'Unexpected active model provider');
  // The user's own terminal tab is mounted; the Agent shell tools above stay disabled in every preset.
  for (const service of ['pluginManager', 'schedule', 'terminalController']) assert.ok(ctx.get(service), 'Missing Host service ' + service);
  // Subagents follow the Session's model: no child route can be chosen.
  assert.equal(required('subagentModelSelection').allowedRoutes(), undefined, 'Subagent model selection enabled');
  // No Host-wide Agent terminal tool is registered (terminal_* or user_terminal_* would reach a shell or the user's screen).
  const toolNames = required('tools').getAll().map(tool => String(tool?.name ?? tool?.id ?? tool));
  assert.deepEqual(toolNames.filter(name => /^(user_)?terminal_/.test(name)), [], 'Agent terminal tool registered');
  if (syntheticModel !== undefined) {
    // Only the audited, memory-only adapter is admitted to discovery.
    const models = await llm.listModels(syntheticProvider);
    assert.deepEqual(models.map(row => row.id), [syntheticModel], 'Unexpected synthetic model roster');
  }
  // The permission new conversations start with is the one Main carried in (upstream's menu, upstream's behaviour).
  const catalog = await required('permissionPresets').catalog();
  // Upstream's menu: four presets per conversation (自动审查 included); three of them can be the default.
  const permissionOptions = (catalog?.options || []).map(option => option.value ?? option.id);
  const defaultOptions = (catalog?.defaultOptions || []).map(option => option.value ?? option.id);
  for (const id of ['read-only', 'workspace-write', 'danger-full-access', 'auto']) assert.ok(permissionOptions.includes(id), 'Missing permission option ' + id);
  for (const id of ['read-only', 'workspace-write', 'danger-full-access']) assert.ok(defaultOptions.includes(id), 'Missing default permission option ' + id);
  if (permission) assert.equal(catalog.defaultPreset, permission, 'Unexpected default permission');
  return {observedServices, webClientModules:graph.length, presetTools, webProviders:web, modelProviders:providers,
    permission:catalog.defaultPreset, permissionOptions};
}
