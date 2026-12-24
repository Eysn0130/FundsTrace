// Time playback driven by public API responses (tests/test_time_playback_window.py).
//
// The production controller runs in the canvas investigation fixture. Each
// request it makes is answered from FT_PLAYBACK_FILE, which the Python test
// fills from the public API of a synthetic case. The first request without an
// answer is printed as FT_PLAYBACK_REQUEST=<base64 json> and ends this run;
// the Python test answers it and runs again. What the controller then shows is
// printed as FT_PLAYBACK_RESULT=<base64 json>; the expectations stay in Python.
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { fixture, flush } from './canvas_investigation_ui_harness.mjs';

const print = (marker, value) => console.log(marker + Buffer.from(JSON.stringify(value)).toString('base64'));

test('time playback over public responses', async () => {
  const { scenario, answers } = JSON.parse(readFileSync(process.env.FT_PLAYBACK_FILE, 'utf8'));
  const h = fixture();
  // The canvas's own money format (static/app.js totalLabel), which the HTML export repeats.
  h.env.totalLabel = (totals, fallback, currency) => h.env.FundsMoney.totals(totals, fallback, currency);
  h.state.caseId = scenario.case_id; h.state.cases = [{ id: scenario.case_id, name: 'Synthetic case' }];
  h.state.lastGraph = scenario.graph;
  let answered = 0;
  // Answers every request made so far; false once one has no answer yet.
  const settle = async () => {
    for (;;) {
      await flush();
      if (answered === h.calls.length) return true;
      const call = h.calls[answered], key = call.path + '\n' + call.options.body;
      if (!Object.hasOwn(answers, key)) { print('FT_PLAYBACK_REQUEST=', { path: call.path, body: call.options.body }); return false; }
      h.respond(answered++, answers[key].body, answers[key].status);
    }
  };
  const opening = h.api.execute('timePlayback');
  if (!await settle()) return;
  await opening;
  h.element('investigationStart').value = scenario.start; h.element('investigationEnd').value = scenario.end;
  const previewing = h.element('investigationTimePreview').click();
  if (!await settle()) return;
  await previewing;
  const preview = h.element('investigationStatus').textContent;
  const playing = h.element('investigationStartPlayback').click();
  if (!await settle()) return;
  await playing; await flush();
  if (scenario.scope_accounts) {
    // A narrower view of the frame, as a neighborhood draws it: its cards come from the frame read again for that part.
    const keep = new Set(scenario.scope_accounts), projected = h.currentVisible();
    h.api.scopeGraph({ nodes: projected.nodes.filter(node => keep.has(node.account)),
      edges: projected.edges.filter(edge => keep.has(edge.source) && keep.has(edge.target)) }, projected);
    if (!await settle()) return;
  }
  const status = h.element('investigationStatus');
  print('FT_PLAYBACK_RESULT=', { preview, frame: h.element('investigationFrame').textContent,
    errors: [...h.toasts.filter(item => item.type === 'err').map(item => item.message), ...(status.dataset.error === 'true' ? [status.textContent] : [])],
    edges: h.currentVisible().edges.map(edge => [edge.source, edge.target, edge.amount_totals]),
    window: h.api.exportWindow(), description: h.api.description(), keep_disabled: h.element('investigationKeep').disabled });
});
