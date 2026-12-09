// Mount FundsTrace's confirmed Agent workbench chrome beside the graph.
// The Harness conversation itself is loaded per case by the dock through Main.
if (window.FundsAgentWorkbench && !document.getElementById('agentPreviewDock')) {
  const base = '/__agent/ui/';
  const link = document.createElement('link');
  link.rel = 'stylesheet'; link.href = base + 'dock.css';
  const script = document.createElement('script');
  script.src = base + 'dock.js'; script.async = false; script.dataset.harness = 'live';
  document.head.append(link, script);
}
