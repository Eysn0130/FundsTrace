import assert from 'node:assert/strict';
import { syntheticProvider, localProvider } from './policy.mjs';

// The inspector's live tool-result service and its client view belong to the same optional plugin.
const keptOffServices = ['productTelemetry', 'productAnalytics', 'sessionToolResults'];
const keptOffClients = ['product-analytics', 'ui-sidebar', 'ui-trajectory'].map(name => '@deepseek-ai/dsh-client-' + name);

/** Call after appReady, outside plugin activation. Inspects live host state without creating sessions or making requests. */
export async function readHarnessPolicy(ctx, {syntheticModel, localModel} = {}) {
  const required = name => {
    const value = ctx.get(name);
    assert.ok(value, 'Missing Host service ' + name);
    return value;
  };
  const observedServices = Object.fromEntries(keptOffServices.map(name => [name, Boolean(ctx.get(name))]));
  assert.deepEqual(Object.keys(observedServices).filter(name => observedServices[name]), [], 'A kept-off Harness service is mounted');
  const graph = required('clientModules').graph().entries.map(row => row.id);
  // Upstream's panels, the built-in browser tab included.
  for (const id of ['ui-chat', 'ui-settings', 'ui-workspace', 'ui-sidebar-browser']) {
    assert.ok(graph.includes('@deepseek-ai/dsh-client-' + id), 'Incomplete Web client graph: ' + id);
  }
  assert.deepEqual(graph.filter(id => keptOffClients.includes(id)), [], 'A kept-off client module is published');
  const providers = required('llm').listProviders().map(row => row.id);
  const ours = syntheticModel !== undefined ? syntheticProvider : localModel ? localProvider : null;
  if (ours) assert.ok(providers.includes(ours), 'The local model provider is missing');
  // Upstream's permission menu: four presets per conversation (自动审查 included); three of them can be the default.
  const catalog = await required('permissionPresets').catalog();
  const permissionOptions = (catalog?.options || []).map(option => option.value ?? option.id);
  const defaultOptions = (catalog?.defaultOptions || []).map(option => option.value ?? option.id);
  for (const id of ['read-only', 'workspace-write', 'danger-full-access', 'auto']) assert.ok(permissionOptions.includes(id), 'Missing permission option ' + id);
  for (const id of ['read-only', 'workspace-write', 'danger-full-access']) assert.ok(defaultOptions.includes(id), 'Missing default permission option ' + id);
  return {observedServices, webClientModules: graph.length, modelProviders: providers, permission: catalog.defaultPreset, permissionOptions};
}
