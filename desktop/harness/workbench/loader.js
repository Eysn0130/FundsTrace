// Mount FundsTrace's confirmed Agent workbench chrome beside the graph.
// The Harness conversation itself is loaded per case by the dock through Main.
if (window === window.top && window.FundsAgentWorkbench && !document.getElementById('agentPreviewDock')) {
  const base = '/__agent/ui/';
  const link = document.createElement('link');
  link.rel = 'stylesheet'; link.href = base + 'dock.css';
  const script = document.createElement('script');
  script.src = base + 'dock.js'; script.async = false; script.dataset.harness = 'live';
  // 成果: the left main area's page for files the case's Agent turns wrote.
  const outputsStyle = document.createElement('link');
  outputsStyle.rel = 'stylesheet'; outputsStyle.href = base + 'outputs.css';
  const outputs = document.createElement('script');
  outputs.src = base + 'outputs.js'; outputs.async = false;
  document.head.append(link, outputsStyle, script, outputs);
}
