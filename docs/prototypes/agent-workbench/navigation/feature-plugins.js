import {content,el,icon,art,button,toggle,label,choice,input,formDialog,notice,tabs,dialog} from './feature-ui.js?v=plugin-art-2';

import {
  readPluginConfig,writePluginConfig,isPluginEnabled,enablePlugin,pluginSources,setPluginSource,subscribePluginState,
} from './plugin-state.js';

const basics=[
  ['agent','子智能体','设置委派层级、并行数量和模型。'],
  ['web','网页搜索与获取','选择搜索和读取网页的服务。'],
  ['loop','Agent 循环','设置同时调用工具的数量上限。'],
  ['terminal','终端','限制命令运行时间和输出大小。']
];
// Stable package identifiers and MORE membership from DSH official-bundles 0.2.3-alpha.2.
// Icon identifiers describe presentation only; several packages intentionally share one.
const extras=[
  ['experimental-plugin-market-bundle','index','自定义插件索引','从自己的索引浏览和安装插件。',true],
  ['experimental-auto-review','audit','自动授权审查','工具执行前，由模型逐项审查调用请求。',true],
  ['experimental-forge-bundle','worktree','变更请求与工作树','跟踪代码变更请求，在独立工作树中处理修改。',true],
  ['experimental-inspector-profile','source','开发者工具','检查会话数据、运行日志和诊断信息。'],
  ['cua-bundle','read','Computer Use','通过桌面驱动查看屏幕、操作鼠标和键盘。'],
  ['timeline','history','时间线','查看任务进度、阻塞原因和历次变更。'],
  ['experimental-terminal-bundle','terminal','持久终端','在多次调用间保留同一个终端会话。'],
  ['experimental-cot-translation-bundle','threads','思考过程机器翻译','翻译展开的思考内容，可对照原文。'],
  ['experimental-session-titles-bundle','edit','随对话更新的标题','根据对话内容自动更新会话标题。'],
  ['experimental-badge-skill-bundle','skills','DSH 徽章技能','为生成的文档或合并请求添加 DSH 署名徽章。'],
  ['deepseek-chat-import','archive','DeepSeek 会话导入','从 DeepSeek 导出的 ZIP 导入历史会话。'],
  ['subagent-codex','agent','Codex 子智能体','将独立任务委派给 Codex。',false,false],
  ['subagent-claude-code','agent','Claude Code 子智能体','将独立任务委派给 Claude Code。',false,false],
].map(([suffix,id,name,description,front=false,installed=true])=>({
  pkg:'@deepseek-ai/dsh-'+suffix,id,name,description,front,installed,
}));
const market=extras[0].pkg;
const generated=new Set(['agent','web','loop','terminal','index','audit','worktree']);
function glyph(id){return generated.has(id)?art(id):icon(id)}
function pluginButton(id,name,description,cls,open){
  const b=el('button',cls),copy=el('span','plugin-copy');
  b.type='button';b.onclick=open;
  const title=el('strong','plugin-title',name),subtitle=el('small','plugin-subtitle',description);
  subtitle.id='plugin-desc-'+name.replaceAll(' ','-');
  copy.append(title,el('br'),subtitle);
  b.append(glyph(id),copy);
  b.setAttribute('aria-label',name);
  b.setAttribute('aria-describedby',subtitle.id);
  return b;
}
function numeric(value,min){
  const n=input(value,'number');n.min=String(min);n.step='1';n.required=true;return n;
}

function failed(error){
  notice(error?.name==='QuotaExceededError'?'本地空间不足，未保存':
    error?.name==='SecurityError'?'无法访问预览存储':(error.message||'未保存'));
}

function openPluginConfig(id){
  const item=basics.find(row=>row[0]===id);
  if(!item)return false;
  const [,title,description]=item,values={};
  let initial;try{initial=readPluginConfig(id)}catch(error){failed(error);return false}
  const modal=formDialog(title,'保存到预览',()=>{
    const next={};
    for(const [key,node] of Object.entries(values)){
      next[key]=node.type==='checkbox'?node.checked:node.type==='number'?node.valueAsNumber:node.value;
    }
    try{writePluginConfig(id,next,initial);notice('已保存到预览');return true}
    catch(error){failed(error);return false}
  });
  modal.fields.append(el('p','description',description));
  function add(key,name,node){values[key]=node;modal.fields.append(label(name,node))}
  if(id==='agent'){
    add('depth','最大递归深度',numeric(initial.depth,0));
    add('parallel','子智能体并行数量上限',numeric(initial.parallel,1));
    const box=input('','checkbox');box.checked=initial.models;add('models','允许子智能体选择模型',box);
    const info=el('p','muted','授权模型由连接的 DSH 宿主提供。');
    info.hidden=!box.checked;box.onchange=()=>{info.hidden=!box.checked};modal.fields.append(info);
  }else if(id==='web'){
    add('search','网页搜索提供方',choice(['自动选择','DeepSeek Search API'],initial.search));
    add('fetch','网页获取提供方',choice(['本机直接获取'],initial.fetch));
  }else if(id==='loop')add('parallel','并行工具调用数',numeric(initial.parallel,1));
  else{
    add('timeout','命令超时（毫秒）',numeric(initial.timeout,1));
    add('bytes','最大输出字节数',numeric(initial.bytes,1));
  }
  modal.open();return true;
}

export function pluginView(){
  let section='home',query='',redraw=null,lastOpener=null,started=false;
  function focusVisible(selector){content.querySelector(selector)?.focus({preventScroll:true})}
  function reset(){section='home';query='';lastOpener=null;redraw=null}
  function navigate(next){
    section=next;query='';content.scrollTop=0;redraw();
    if(next==='more')focusVisible('input[type=search]');
    else if(next==='discover')focusVisible('[data-index-action]');
    else if(lastOpener==='more')focusVisible('[data-open-more]');
    else focusVisible('[data-plugin-tab] button');
    lastOpener=next;
  }
  function back(){if(section==='home')return false;navigate('home');return true}
  function changeSource(kind,spec,add){
    try{setPluginSource(kind,spec,add);return true}catch(error){failed(error);return false}
  }
  function sourceForm(kind){
    const isIndex=kind==='index',field=input('');field.required=true;field.maxLength=isIndex?512:180;
    const modal=formDialog(isIndex?'添加索引':'添加插件','添加到预览',()=>{
      const spec=field.value.trim();if(!spec){field.focus();return false}
      if(!changeSource(kind,spec,true))return false;
      notice(isIndex?'索引地址已保存':'来源已加入预览');return true;
    });
    modal.fields.append(label(isIndex?'索引地址':'包名、Git 地址或本地目录',field));modal.open();
  }
  function onStorage(){
    if(!redraw)return;
    const active=document.activeElement,key=active?.dataset.pluginFocus;
    if(dialog.open&&section==='discover'&&!isPluginEnabled(market))dialog.close();
    redraw();
    if(key)focusVisible('[data-plugin-focus="'+CSS.escape(key)+'"]');
  }

  function draw(update){
    redraw=update;
    if(!started){subscribePluginState(onStorage);started=true}
    let enabled,added,indexes;
    try{
      enabled=new Set(extras.filter(entry=>entry.installed&&isPluginEnabled(entry.pkg)).map(entry=>entry.pkg));
      added=pluginSources('package');indexes=pluginSources('index');
    }catch(error){content.append(el('p','empty','无法读取插件预览状态'),button('重试',update,'quiet','refresh'));return}
    if(section==='discover'&&!enabled.has(market))section='home';

    if(enabled.has(market)&&section!=='more'){
      const bar=tabs([['home','已安装'],['discover','发现']],section,navigate);
      bar.dataset.pluginTab='';content.append(bar);
    }
    const toolbar=el('div','toolbar ends');
    if(section==='discover'){
      const add=button('添加索引',()=>sourceForm('index'),'primary','plus');add.dataset.indexAction='';add.dataset.pluginFocus='add-index';
      toolbar.append(el('h2','','插件索引'),add);content.append(toolbar);
      if(!indexes.length){content.append(el('p','empty','尚未添加索引'));return}
      const list=el('div','entries');
      for(const url of indexes){
        const row=el('div','extension'),name=el('span','extension-info package-name',url);
        const remove=button('移除 '+url,()=>changeSource('index',url,false),'icon-btn','close',true);
        row.append(name,remove);list.append(row);
      }
      content.append(list,el('p','muted','预览仅保存索引地址。'));return;
    }
    if(section==='more'){
      toolbar.append(button('实验性插件',()=>navigate('home'),'text-btn','back'));content.append(toolbar);
      const search=input(query,'search');search.setAttribute('aria-label','搜索插件');search.placeholder='搜索插件';search.dataset.pluginFocus='search';search.oninput=()=>{query=search.value;renderRows()};content.append(search);
    }else{
      toolbar.append(el('h2','','内置插件配置'));
      const actions=el('div','actions'),split=el('div','split-btn'),menu=el('div','action-menu');menu.popover='auto';menu.id='install-menu';
      const chevron=button('选择添加方式',null,'','down',true);chevron.setAttribute('popovertarget',menu.id);
      menu.append(button('安装第三方插件',()=>{menu.hidePopover();sourceForm('package')},'','plus'));
      split.append(button('添加',()=>sourceForm('package'),'','plus'),chevron);
      const refresh=button('刷新',()=>{update();focusVisible('[data-refresh-plugins]')},'icon-btn','refresh',true);refresh.dataset.refreshPlugins='';
      actions.append(refresh,split,menu);toolbar.append(actions);content.append(toolbar);
      const list=el('div','builtin-plugins');
      for(const [id,name,description] of basics)list.append(pluginButton(id,name,description,'builtin-plugin',()=>openPluginConfig(id)));
      content.append(list);
      const h=el('div','subhead'),more=button('更多',()=>navigate('more'),'quiet','next');more.dataset.openMore='';more.dataset.pluginFocus='more';
      h.append(el('h2','','实验性插件'),more);content.append(h);
    }
    const list=el('div','entries');content.append(list);
    function renderRows(){
      list.replaceChildren();
      const term=query.trim().toLowerCase();
      const items=extras.filter(item=>(section==='more'||item.front||enabled.has(item.pkg))&&
        (!term||[item.name,item.pkg,item.description].some(value=>value.toLowerCase().includes(term))));
      for(const {id,pkg,name,description,installed} of items){
        const row=el('div','extension'),on=enabled.has(pkg);
        const info=pluginButton(id,name,description,'extension-info',()=>{
          const m=formDialog(name);m.fields.append(el('p','description',description),
            el('p','muted',installed?(on?'已开启':'已关闭'):'未安装'));m.open();
        });
        info.dataset.pluginFocus='info-'+pkg;
        if(installed){
          const sw=toggle(name,on,value=>{
            try{enablePlugin(pkg,value)}
            catch(error){failed(error);return}
            const next=content.querySelector('[data-plugin-focus="'+CSS.escape(pkg)+'"]');
            (next||content.querySelector('[data-open-more]'))?.focus({preventScroll:true});
          });sw.dataset.pluginFocus=pkg;row.append(info,sw);
        }else row.append(info,el('small','muted','未安装'));
        list.append(row);
      }
      if(!items.length)list.append(el('p','empty','没有匹配的插件'));
    }
    renderRows();
    if(section==='home'&&added.length){
      content.append(el('h2','subhead','已添加到预览'));
      for(const spec of added){
        const row=el('details','package-name'),summary=el('summary','plugin-copy');
        const name=spec.replace(/[\\/]+$/,'').split(/[\\/]/).pop()?.replace(/\.git$/,'')||spec;
        summary.append(el('span','button-label',name),el('span','plugin-subtitle','添加来源：'+spec));
        row.append(summary,button('移除',()=>changeSource('package',spec,false),'quiet'));content.append(row);
      }
    }
  }
  return {draw,back,reset};
}
