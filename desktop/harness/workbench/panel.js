const bridge = window.FundsAgentWorkbench;
let active, generation = 0, previousFocus;

function closePanel() {
  generation++;
  if (!active) return;
  active.remove();
  active = null;
  document.documentElement.classList.remove('ft-agent-open');
  bridge.revoke();
  if (previousFocus?.isConnected) previousFocus.focus({preventScroll:true});
}

async function openPanel() {
  if (active) { closePanel(); return; }
  const caseId = new URL(location.href).searchParams.get('case_id');
  if (!caseId) return;
  const revision = ++generation;
  previousFocus = document.activeElement;
  const aside = document.createElement('aside');
  const title = document.createElement('strong');
  const header = document.createElement('header');
  const close = document.createElement('button');
  const status = document.createElement('p');
  aside.id = 'ft-agent-workbench';
  aside.setAttribute('aria-label','案件助手');
  title.textContent = '案件助手';
  close.type = 'button'; close.textContent = '收起'; close.onclick = closePanel;
  status.setAttribute('role','status'); status.textContent = '正在打开本案会话…';
  header.append(title,close); aside.append(header,status);
  document.body.append(aside); active = aside;
  document.documentElement.classList.add('ft-agent-open');
  close.focus({preventScroll:true});
  try {
    const path = await bridge.open(caseId);
    if (revision !== generation) return;
    const frame = document.createElement('iframe');
    frame.title = '案件会话'; frame.referrerPolicy = 'no-referrer'; frame.src = path;
    status.replaceWith(frame);
  } catch {
    if (revision === generation) status.textContent = '此案件的隔离会话未能启动。';
  }
}
const stylesheet=document.createElement('link');
stylesheet.rel='stylesheet'; stylesheet.href='/__agent/panel.css'; document.head.append(stylesheet);
window.FundsAgentPanel = Object.freeze({toggle:openPanel, revoke:closePanel});
window.addEventListener('pagehide',closePanel);
