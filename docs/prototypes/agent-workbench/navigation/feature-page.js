import {pluginView} from './feature-plugins.js?v=plugin-inventory-1';
import {scheduleView} from './feature-schedule.js?v=global-schedule-2';
import {content, notice, dialog, button} from './feature-ui.js?v=plugin-art-2';

const host = window.parent === window ? null : window.parent.agentPreviewDock;
const gallery=!host&&new URLSearchParams(location.search).has('gallery');
const views = {plugins: pluginView(), tasks: scheduleView()};
let page,releaseManagement,inventory=false;
function setInventory(next){
  releaseManagement?.();releaseManagement=null;inventory=next;
  document.querySelector('#pageActions').replaceChildren();redraw();
}

function redraw(){
  if (!page) return;
  if(page==='plugins'&&host){
    document.title=document.querySelector('#title').textContent=inventory?'内置插件清单':'插件';
    const actions=document.querySelector('#pageActions');
    if(!host.hasPluginInventory)actions.replaceChildren();
    if(host.hasPluginInventory && !inventory && !actions.firstElementChild)actions.append(button('内置插件清单',()=>setInventory(true),'quiet'));
    if(inventory||host.hasNativeManagement){
      if(!releaseManagement)releaseManagement=inventory?host.mountPluginInventory(window,content,back):host.mountPluginManager(window,content,back);
      return;
    }
  }
  content.replaceChildren();
  views[page].draw(redraw);
}
function show(next){
  if (!Object.hasOwn(views,next)) return;
  if (page !== next) {
    if (dialog.open) dialog.close();
    if(page==='tasks')views.tasks.leave();
    releaseManagement?.();releaseManagement=null;
    if (page==='plugins') views.plugins.reset();
    inventory=false;page=next;
    document.querySelector('#pageActions').replaceChildren();
    notice('');
    content.scrollTop=0;
  }
  document.title=document.querySelector('#title').textContent=page==='plugins'?'插件':'自动化';
  redraw();
}
function back(){
  if (dialog.open) {dialog.close();return}
  if (page==='plugins' && inventory){setInventory(false);document.querySelector('#pageActions button')?.focus();return}
  if (page==='tasks' && views.tasks.back()) return;
  if (page==='plugins' && !releaseManagement && views.plugins.back()) return;
  if (page==='plugins') views.plugins.reset();
  if (host) host.closeDesignPage(window);
  else location.assign('/synthetic/agent-workbench?navDesign=list');
}
document.querySelector('#back').onclick=back;
document.querySelector('#fold').onclick=()=>host?.fold(window);
document.addEventListener('keydown',e=>{
  if(!gallery && e.key==='Escape' && !dialog.open && !document.querySelector(':popover-open') && !e.defaultPrevented){
    e.preventDefault();back();
  }
});
window.agentFeatures={show,refreshInventory(){
  if(page!=='plugins')return;
  if(inventory&&!host.hasPluginInventory)setInventory(false);else redraw();
},leave(){inventory=false;releaseManagement?.();releaseManagement=null;if(page==='plugins')views.plugins.reset();if(page==='tasks')views.tasks.leave()}};
if (!host) {
  document.querySelector('#fold').hidden=true;
  if(gallery)document.querySelector('#back').hidden=true;
  show(new URLSearchParams(location.search).get('page')==='tasks'?'tasks':'plugins');
}
