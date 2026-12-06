const pages = {
  threads: ['本案导航', '先看会话，插件与自动化分别进入完整页面。'],
  plugins: ['插件', '内置项打开配置，实验性插件可查看详情或切换启停。'],
  'plugin-more': ['更多实验性插件', '按当前 DSH 提供的实验性插件展开；未安装与关闭为不同状态。'],
  'plugin-controls': ['插件按钮', '七枚功能图标与刷新、添加、启停、键盘焦点和处理中状态。'],
  tasks: ['自动化', '任务按案件归属，规则与运行记录通过任务 ID 关联到交付会话。'],
  install: ['添加插件', '主按钮打开安装表单，箭头列出添加方式。包名、Git 仓库和本地目录共用一个输入框。'],
  rule: ['新建任务', '三版共用的二级页面。同时核对任务内容、关联会话、重复规则、时区及下次运行时间。'],
  icons: ['功能图标', '三版共用一套 24 × 24 SVG 图标。功能由轮廓区分，选中态沿用工作台重点色。'],
};
const directions = {
  A: ['会话列表','四项内置配置用卡片识别，实验扩展集中在下方清单。','任务列表与规则检查器并排。'],
  B: ['工具轨','左边进入配置，右边查看和启停实验性插件。','周计划展示排程冲突，运行记录保留交付会话入口。'],
  C: ['案件概览','左边选择条目，右边直接编辑。图中展示子智能体的运行限制与模型选择。','以任务及其运行时间线组织页面，优先回查结果与证据。'],
};
const pluginNames={A:'四卡总览',B:'双栏设置',C:'列表与详情'};
const mode={A:'list',B:'rail',C:'case'};
const params = new URLSearchParams(location.search);
let variant = Object.hasOwn(directions,params.get('variant')) ? params.get('variant') : 'A';
let view = Object.hasOwn(pages,params.get('view')) ? params.get('view') : 'plugins';
const host = parent!==window && parent.location.origin===location.origin ? parent.agentPreviewDock : null;
const link=(v,p)=>'?'+new URLSearchParams({variant:v,view:p});
function draw(){
  const art = ['threads','plugins','tasks'].includes(view) ? variant+'-'+view : view==='icons'?'icon-family':view;
  const url='art/'+art+'.svg';
  const pluginView=['plugins','install','plugin-more','plugin-controls'].includes(view);
  const variantLabel=v=>pluginView?pluginNames[v]:directions[v][0];
  const common=['install','plugin-more','plugin-controls','icons','rule'].includes(view);
  const label=(common?'共用':variant+' · '+variantLabel(variant))+' · '+pages[view][0];
  document.title=label+' · 循迹设计稿';
  document.querySelector('#board').src=url;document.querySelector('#board').alt=label;
  const calendar=variant==='B'&&view==='tasks';
  const live=document.querySelector('#scheduleBoard');
  if(calendar&&!live.hasAttribute('src'))live.src='feature-page.html?page=tasks&gallery=1';
  live.hidden=!calendar;document.querySelector('#board').hidden=calendar;
  document.querySelector('#original').href=url;
  const description=view==='plugins'?directions[variant][1]:view==='tasks'?directions[variant][2]:pages[view][1];
  document.querySelector('#caption').textContent=label+'　｜　'+description;
  for(const a of document.querySelectorAll('nav a')){
    const v=a.dataset.v||variant,p=a.dataset.page||view;
    if(a.dataset.v)a.textContent=v+'　'+variantLabel(v);
    a.href=link(v,p);
    if(v===variant&&p===view)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');
    a.onclick=e=>{if(e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;e.preventDefault();variant=v;view=p;history.replaceState(null,'',link(v,p));draw()};
  }
  const back=document.querySelector('#return');
  back.href='/synthetic/agent-workbench?case_id=2&navDesign='+mode[variant];
  if(host)back.onclick=e=>{e.preventDefault();host.closeDesignPage(window,mode[variant])};
}
draw();
window.addEventListener('keydown',e=>{if(e.key==='Escape'&&host)host.closeDesignPage(window,mode[variant])});
