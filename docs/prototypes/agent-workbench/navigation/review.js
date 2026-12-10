// Review controls live in the preview caption, outside the proposed product UI.
export function mountReview(caption, initial, change) {
  const names = {list:'A 会话列表',rail:'B 工具轨',case:'C 案件概览'};
  const bar = document.createElement('div');
  bar.className='nav-review-tools';bar.setAttribute('role','group');bar.setAttribute('aria-label','侧栏设计对照');
  const buttons = new Map();
  for (const [key,label] of Object.entries(names)) {
    const button=document.createElement('button');button.type='button';button.textContent=label;
    button.setAttribute('aria-pressed',String(key===initial));
    button.onclick=()=>change(key);
    buttons.set(key,button);bar.append(button);
  }
  caption.append(bar);
  return selected=>{for(const [id,b] of buttons)b.setAttribute('aria-pressed',String(id===selected))};
}
