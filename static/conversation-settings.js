/* The settings dialog owns its controls. Only data and accepted mutations cross the host boundary. */
(() => {
  'use strict';
  const endpoint = document.querySelector('meta[name="funds-conversation-settings"]')?.content;
  const desktop = window.FundsDesktopHarnessSettings;
  if (window !== window.top || (!desktop && endpoint !== '/synthetic/settings')) return;
  // First use of the installed app: the Agent's components may still be unpacking. The sections say so and fill in
  // by themselves once they are ready.
  let preparing=false,stopWaiting=null;
  function waitForRuntime(){
    if(stopWaiting||!window.FundsRuntimeState)return;
    stopWaiting=window.FundsRuntimeState.subscribe(next=>{
      if(next.state==='preparing'||next.state==='idle')return;
      stopWaiting?.();stopWaiting=null;preparing=false;
      for(const section of sections)section.render();
      // Failed: the sections say they cannot be read (the panel shows why).
      if(next.state!=='ready')for(const section of sections)section.announce?.('暂时无法读取这些设置。');
      // The models page also needs its account list again (its first request failed while preparing).
      if(next.state==='ready')refresh(Boolean(document.querySelector('[data-settings-panel="models"]:not([hidden])'))).catch(()=>{});
    });
  }
  async function request(action) {
    if (desktop) {
      try { return await (action ? desktop.change(action) : desktop.read()); }
      catch (error) {
        if (/DSH_PREPARING/.test(error?.message)) { preparing=true; waitForRuntime(); for(const section of sections)section.render(); }
        throw error;
      }
    }
    const response = await fetch(endpoint, action ? {
      method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(action), cache:'no-store',
    } : {cache:'no-store'});
    if (!response.ok) {
      if (response.status === 409) throw Error('设置已在其他窗口更改，请重新打开并核对。');
      const error=await response.json().catch(()=>null);
      if(error?.code==='DSH_CREDENTIAL_CLEANUP_FAILED')throw Error(error.code);
      throw Error(action ? '设置未保存。' : '暂时无法读取设置。');
    }
    return response.json();
  }
  const sections = new Set();
  let state,reading,requested=false,modelPageRequested=false,writes=0,sequence=0;
  const channel=!desktop&&typeof BroadcastChannel==='function'?new BroadcastChannel('ft-settings-changed'):null;
  function el(tag, text, cls) {
    const node=document.createElement(tag);
    if(text!==undefined)node.textContent=text;
    if(cls)node.className=cls;
    return node;
  }
  function button(text, action, cls) {
    const node=el('button',text,cls);node.type='button';node.onclick=action;return node;
  }
  function absorb(next){
    if(!next || !next.fields || !Array.isArray(next.providers))throw Error('设置数据不完整。');
    if(state && JSON.stringify(state)===JSON.stringify(next))return state;
    state=next;
    for(const section of sections)section.render();
    window.dispatchEvent(new Event('funds-conversation-settings-change'));
    return next;
  }
  function refresh(modelPage=false){
    requested=true;modelPageRequested ||= modelPage;
    if(writes)return Promise.resolve(state);
    if(!reading)reading=(async()=>{
      while(requested&&!writes){
        requested=false;
        const stamp=sequence;
        const withAccount=modelPageRequested;modelPageRequested=false;
        let next=await request();
        if(withAccount&&next.canReadAccountModels)next=await request({type:'readModelPage'});
        if(stamp===sequence&&!writes)absorb(next);
      }
      return state;
    })().finally(()=>{reading=null;if(requested&&!writes)refresh().catch(()=>{})});
    return reading;
  }
  async function commit(action){
    const stamp=++sequence;writes++;
    try{
      const next=await request(action);
      if(stamp===sequence)absorb(next);
      channel?.postMessage('updated');
      return next;
    }finally{
      writes--;requested=true;
      if(!writes)refresh().catch(()=>{});
    }
  }
  const names={
    fontSize:'会话正文字号',codeFontSize:'代码字号',terminalFontSize:'终端字号',
    textFontFamily:'正文字体',codeFontFamily:'等宽字体',terminalFontFamily:'终端字体',
    transcriptView:'工作步骤展示',collapseTiming:'工作步骤收起时机',foldedReplies:'收起后显示的回复',
    performanceUsage:'用量显示',developerTools:'显示代码工作视图',permission:'默认权限',
    defaultPreset:'默认会话模式',language:'会话界面语言',busyAction:'生成期间发送消息',
    linkOpening:'打开链接',sessionLog:'发送会话日志',
  };
  const labels={
    compact:'精简',standard:'标准',detailed:'详细',verbose:'完整',completion:'回答结束后','next-input':'下次输入时',
    all:'全部回复',final:'最终回复',queue:'排队发送',steer:'插话发送',simple:'简洁',system:'跟随系统',
    'read-only':'仅可查看','workspace-write':'案件内修改','danger-full-access':'完全权限',auto:'自动审查',
    en:'English',zh:'中文',ja:'日本語',es:'Español',fr:'Français',de:'Deutsch',ru:'Русский',pt:'Português',
  };
  const numericRanges={fontSize:[10,22],codeFontSize:[10,16],terminalFontSize:[10,20]};
  function optionParts(o){
    const v=typeof o==='object'?o.value??o.id:o;
    return [String(v),typeof o==='object'?(o.label??o.name??labels[v]??v):(labels[v]??v)];
  }
  function choiceControl(options,value){
    const control=el('select');
    for(const o of options){const [v,label]=optionParts(o);control.add(new Option(label,v,false,v===String(value)))}
    return control;
  }
  function row(label,control,help){
    control.setAttribute('aria-label',label);
    const line=el('label',undefined,'ft-pref-row'),text=el('span',undefined,'ft-pref-text');
    text.append(el('span',label));
    if(help)text.append(el('small',help));
    line.append(text,control);return line;
  }
  function heading(node,text){node.append(el('h4',text,'ft-pref-group'))}
  function fieldRow(section,id,help) {
    const field=state?.fields?.[id];if(!field)return null;
    const label=names[id]||id;
    let control;
    if(Array.isArray(field.options)&&field.options.length)control=choiceControl(field.options,field.value);
    else if(typeof field.value==='boolean'){
      control=el('input');control.type='checkbox';control.checked=field.value;
    }else{
      control=el('input');control.type=numericRanges[id]?'number':'text';control.value=field.value??'';
      if(numericRanges[id]){const [min,max]=numericRanges[id];control.min=min;control.max=max;control.step=1}
      else control.placeholder='系统默认';
    }
    control.setAttribute('aria-label',label);control.dataset.preference=id;
    control.disabled=field.writable===false || state.writable===false;
    control.oninput=()=>{control.dataset.editing='true'};
    if(control.matches('input[type=text],input[type=number]')){
      control.onkeydown=event=>{
        if(event.key==='Enter'&&!event.isComposing){event.preventDefault();control.blur()}
      };
    }
    control.onchange=async()=>{
      delete control.dataset.editing;
      const value=control.type==='checkbox'?control.checked:control.type==='number'?control.valueAsNumber:control.value;
      if(!control.checkValidity() || (control.type==='number' && !Number.isInteger(value))){control.reportValidity();return}
      let confirmed=false;
      if(id==='permission'&&value==='danger-full-access'&&value!==field.value){
        confirmed=await section.confirm('确认启用完全权限？','启用完全权限后，新会话将减少确认步骤，可以直接读写本案文件夹以外的文件。仅建议在你信任后续任务时使用。','启用完全权限');
        if(!confirmed){control.value=field.value;return}
      }
      if(id==='permission'&&value==='auto'&&value!==field.value){
        confirmed=await section.confirm('启用自动审查？','自动审查不使用沙箱。每次工具调用前，都会由与当前 Agent 相同的模型进行审查；审查拒绝的调用由你批准或拒绝。此功能仍属实验性，可能误放行或误拒绝，并会消耗额外 token。','启用自动审查');
        if(!confirmed){control.value=field.value;return}
      }
      control.disabled=true;
      await section.change({type:'set',id,value,revision:field.revision,confirmed});
      if(control.isConnected)control.disabled=state?.writable===false;
    };
    const line=row(label,control,help);
    if(numericRanges[id]){
      const measured=el('span',undefined,'ft-px-field');
      const unit=el('span','px');unit.setAttribute('aria-hidden','true');
      control.setAttribute('aria-label',label+'（像素）');
      measured.append(control,unit);line.append(measured);
    }
    return line;
  }
  function fieldGroup(section,target,title,ids,help){
    const rows=ids.map(id=>fieldRow(section,id,help?.[id])).filter(Boolean);
    if(rows.length){heading(target,title);target.append(...rows)}
  }
  const presetArt={
    standard:['layers','处理日常文件和资料'],
    ptc:['network','批量调用工具并汇总结果'],
    minimal:['list','用终端和图片读取测试基础能力'],
    cordis:['settings','编写插件、组合工具'],
  };
  function showComposition(seat,trigger){
    const dialog=el('dialog',undefined,'ft-pref-confirm ft-composition');
    dialog.setAttribute('aria-label','预设组成');
    const header=el('header',undefined,'ft-pref-heading'),title=el('h4','预设组成');
    header.append(title,button('关闭',()=>dialog.close()));
    const choices=choiceControl(state.presets.map(p=>({value:p.id,label:p.name})),state.fields.defaultPreset?.value);
    const content=el('div',undefined,'ft-composition-content');
    function show(){
      const preset=state.inventory?.agentPresets.find(p=>p.id===choices.value);
      content.replaceChildren();
      if(!preset?.rows?.length){content.append(el('p','没有可显示的插件。'));return}
      const list=el('ul');
      for(const part of preset.rows)list.append(el('li',(part.name||part.id)+(part.enabled===false?' · 已停用':'')));
      content.append(list);
    }
    choices.onchange=show;
    dialog.append(header,row('查看模式',choices),content);seat.append(dialog);show();
    dialog.addEventListener('close',()=>{
      dialog.remove();
      if(seat.getClientRects().length)(trigger.isConnected?trigger:seat.querySelector('[data-preset-inspect]'))?.focus({preventScroll:true});
    },{once:true});
    dialog.showModal();choices.focus();
  }
  function presetCards(section,body,seat){
    const field=state.fields.defaultPreset;
    if(!field||!state.presets.length)return;
    const head=el('div',undefined,'ft-pref-heading'),title=el('h4','默认会话模式','ft-pref-group');
    title.id='ft-default-mode-title';head.append(title);
    if(state.inventory?.agentPresets?.length){
      const inspect=button('查看组成',()=>showComposition(seat,inspect),'ft-quiet');
      inspect.dataset.presetInspect='';head.append(inspect);
    }
    const cards=el('div',undefined,'ft-preset-cards');
    cards.setAttribute('role','radiogroup');cards.setAttribute('aria-labelledby',title.id);
    const allowed=new Set((field.options||[]).map(option=>option.value));
    for(const preset of state.presets){
      const [icon,copy]=presetArt[preset.id]||['layers',''];
      const card=el('label',undefined,'ft-mode-card'),input=el('input');
      input.type='radio';input.name='ft-default-preset';input.dataset.preference='defaultPreset';input.value=preset.id;
      input.setAttribute('aria-label',preset.name);input.checked=field.value===preset.id;
      input.disabled=!state.writable||field.writable===false||!allowed.has(preset.id);
      const glyph=el('img');glyph.src='/static/ui-icons/'+icon+'.svg';glyph.alt='';
      const desc=el('small',preset.description||copy||preset.id);
      desc.id='ft-mode-desc-'+preset.id;input.setAttribute('aria-describedby',desc.id);
      card.append(input,glyph,el('strong',preset.name),desc);
      if(!allowed.has(preset.id)){
        const why=preset.available && preset.requiresDeveloperTools?'开启代码工作视图后可选':'当前不可用';
        card.title=why;card.append(el('small',why,'ft-mode-unavailable'));
      }
      input.onchange=()=>{if(input.checked)void section.choosePreset(cards,input,field.revision)};
      cards.append(card);
    }
    body.append(head,cards);
  }
  function preferences(){
    const prefs={};
    for(const key of ['fontSize','codeFontSize','textFontFamily','codeFontFamily','busyAction','transcriptView','collapseTiming','foldedReplies','language']){
      if(state?.fields[key])prefs[key]=state.fields[key].value;
    }
    const perm=state?.fields.permission;
    if(perm){
      prefs.defaultPermission=perm.value;
      prefs.permissionOptions=(perm.options||[]).map(o=>{const [value,name]=optionParts(o);return {value,name}});
    }
    return prefs;
  }
  function providerName(p){
    const catalogNames={openai:'OpenAI',anthropic:'Anthropic','amazon-bedrock':'Amazon Bedrock',azure:'Azure',openrouter:'OpenRouter'};
    return p.name&&p.name!==p.id?p.name:catalogNames[p.id]||p.id;
  }
  function authStatus(p){
    const auth=p.auth;
    if(p.kind==='account')return '帐号已登录';
    if(auth?.source==='environment')return '使用环境凭据';
    if(auth?.source==='external')return '由提供商管理凭据';
    if(p.credentialSet)return '已配置 API 密钥';
    if(auth?.state==='external')return auth.nativeOAuth&&!auth.refs?.length?'使用提供商登录状态':'使用提供商原生认证';
    if(auth?.state==='optional')return '密钥可选';
    if(auth?.state==='unknown')return '认证状态待确认';
    return '未设置 API 密钥';
  }
  function credentialHelp(p){
    const refs=p?.auth?.refs||[];
    if(p?.id==='amazon-bedrock')return '可使用 AWS 凭据链。';
    if(p?.auth?.state==='external')return '沿用提供商的认证方式。';
    if(refs.length)return '环境变量 '+refs.join('、');
    return '';
  }
  function suggestedRoute(address,providers){
    let host;
    try{host=new URL(address).hostname}catch{return ''}
    let base=host.toLowerCase().replace(/^api\./,'').replace(/[^a-z0-9]+/g,'-').replace(/^-+|-+$/g,'').slice(0,60).replace(/-+$/,'');
    if(!base)return '';
    if(!/^[a-z]/.test(base))base='local-'+base;
    const taken=new Set(providers.map(p=>p.id));
    let id=base;for(let i=2;taken.has(id);i++)id=base+'-'+i;
    return id;
  }
  function mount(id,seat){
    const body=el('div',undefined,'ft-native-settings'),status=el('p',undefined,'fta-status');
    status.setAttribute('role','status');status.hidden=true;
    seat.replaceChildren(body,status);
    let openEditor,disposed=false,choosingPreset=false;
    let modelWrite=null,unseenModelError=false;
    function trackModelWrite(work){
      unseenModelError=false;
      const pending=work();
      modelWrite=pending;
      pending.then(ok=>{if(modelWrite===pending){unseenModelError=ok===false;modelWrite=null}},()=>{if(modelWrite===pending){unseenModelError=true;modelWrite=null}});
      return pending;
    }
    function announce(text){status.textContent=text;status.hidden=!text}
    const section={
      announce:text=>announce(text),
      async choosePreset(cards,input,revision){
        if(choosingPreset)return;
        choosingPreset=true;
        const focused=cards.contains(document.activeElement);
        cards.inert=true;cards.setAttribute('aria-busy','true');
        try{await section.change({type:'set',id:'defaultPreset',value:input.value,revision})}
        finally{
          choosingPreset=false;
          if(!disposed){
            section.render();
            if(focused&&seat.getClientRects().length&&(document.activeElement===document.body||cards.contains(document.activeElement))){
              seat.querySelector('[name=ft-default-preset]:checked')?.focus({preventScroll:true});
            }
          }
        }
      },
      async change(action){
        announce('');
        try{await commit(action);return true}
        catch(error){announce(/CONFLICT|其他窗口/.test(error.message)?'设置已在其他窗口更改，请核对后重试。':'设置未保存，请核对当前值后再试。');if(!disposed)section.render();return false}
      },
      confirm(title,detail,accept){
        return new Promise(resolve=>{
          const dialog=el('dialog',undefined,'ft-pref-confirm');
          const label=el('h3',title);dialog.setAttribute('aria-label',title);dialog.append(label,el('p',detail));
          const actions=el('div',undefined,'ft-pref-actions');
          actions.append(button('取消',()=>dialog.close()),button(accept,()=>dialog.close('accept'),'fta-primary'));
          dialog.append(actions);seat.append(dialog);
          dialog.addEventListener('close',()=>{const ok=dialog.returnValue==='accept';dialog.remove();resolve(ok)},{once:true});
          dialog.showModal();actions.firstElementChild.focus();
        });
      },
      render(){
        if(disposed||openEditor||choosingPreset||body.contains(document.activeElement)&&document.activeElement.dataset.editing)return;
        const focus=body.contains(document.activeElement)?document.activeElement.dataset.preference:null;
        body.replaceChildren();
        if(!state){
          body.setAttribute('aria-busy','true');
          if(preparing)body.append(el('p','Agent 组件准备中，完成后这里会自动显示。','fta-description'));
          return;
        }
        body.removeAttribute('aria-busy');
        if(id==='appearance'){
          fieldGroup(section,body,'会话文字',['textFontFamily','fontSize','codeFontFamily','codeFontSize'],{
            fontSize:'用于提问和回复正文。',codeFontSize:'用于会话中的代码和工具输出。',
          });
          fieldGroup(section,body,'终端',['terminalFontFamily','terminalFontSize']);
        }else if(id==='conversation'){
          // Each case conversation reads these when it opens; one already open keeps what it started with.
          if(state.appliesOnOpen)body.append(el('p','更改在案件对话重新打开后生效（同一案件开了多个窗口时，要全部关掉再打开）。','fta-description'));
          presetCards(section,body,seat);
          fieldGroup(section,body,'会话操作',['language','busyAction','linkOpening'],{language:'用于会话状态和工具标签。',busyAction:'在回复生成期间按下发送时执行。',linkOpening:'对话里的网页链接在内置浏览器或系统浏览器中打开。'});
          const modes=['transcriptView','collapseTiming'];
          if(state.fields.transcriptView?.value!=='verbose')modes.push('foldedReplies');
          modes.push('performanceUsage');
          fieldGroup(section,body,'工作步骤',modes,{transcriptView:'控制回复中展示的工具调用细节。'});
          fieldGroup(section,body,'开发工具',['developerTools']);
          const workspaces=el('div');body.append(workspaces);
          void window.FundsSessionHistory?.mountHistoryWorkspaces(workspaces,section);
        }else if(id==='privacy'){
          fieldGroup(section,body,'访问权限',['permission'],{permission:'只用于之后创建的会话。'});
          // Off until the user turns it on (FundsTrace's default; nothing goes out without the user acting).
          fieldGroup(section,body,'数据共享',['sessionLog'],{sessionLog:'允许符合条件的官方 DeepSeek 模型请求附带会话日志。默认关闭。'});
        }else if(id==='about'){
          if(state.version){const line=el('div',undefined,'ft-pref-row');line.append(el('span','DeepSeek Harness'),el('span',state.version));body.append(line)}
          if(state.canOpenConfig&&desktop&&state.fields.developerTools?.value===true)body.append(button('打开配置文件',()=>section.change({type:'openConfig'})));
        }else if(id==='models'){
          for(const provider of state.providers.filter(p=>p.configured||p.kind==='official')){
            const item=el('div',undefined,'ft-provider'),identity=el('div',undefined,'ft-pref-text');
            identity.append(el('strong',providerName(provider)),el('small',authStatus(provider)));
            item.append(identity);
            if(!provider.readOnly){
              const editButton=button('编辑',()=>edit(provider),'ft-edit-provider');
              editButton.dataset.providerId=provider.id;
              const glyph=el('img');glyph.src='/static/ui-icons/pencil.svg';glyph.alt='';editButton.prepend(glyph);item.append(editButton);
            }
            body.append(item);
            if(provider.needsSetup && provider.credentialWritable && state.writable){
              const input=el('input');input.type='password';input.autocomplete='new-password';input.maxLength=8192;
              input.placeholder='输入 DeepSeek API 密钥';
              input.oninput=()=>{input.dataset.editing='true'};
              input.onchange=async()=>{
                delete input.dataset.editing;
                const value=input.value.trim();if(!value||input.disabled)return;
                input.disabled=true;
                return trackModelWrite(async()=>{
                  try{await commit({type:'setCredential',id:provider.id,revision:provider.revision,credentialRevision:provider.credentialRevision,value});input.value='';return true}
                  catch(error){announce(/CONFLICT|其他窗口/.test(error.message)?'密钥已在其他窗口更改，请重新打开模型设置。':'密钥未更新，请检查输入后重试。');return false}
                  finally{input.disabled=false}
                });
              };
              input.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();input.blur()}};
              body.append(row('API 密钥',input,credentialHelp(provider)));
            }
          }
          if(state.writable&&(state.providerTypes?.length||state.providers.some(p=>!p.configured)))body.append(button('＋ 添加模型提供商',()=>edit(null),'ft-provider-add'));
        }
        if(focus)body.querySelector(focus==='defaultPreset'?'[name=ft-default-preset]:checked':'[data-preference="'+CSS.escape(focus)+'"]')?.focus({preventScroll:true});
      }
    };
    function edit(provider){
      const form=el('form',undefined,'ft-provider-form');
      form.tabIndex=-1;form.setAttribute('aria-label',provider?'编辑提供商':'添加模型提供商');
      openEditor=form;body.replaceChildren();
      const formTitle=el('h4',provider?providerName(provider):'添加提供商','ft-pref-group ft-basic-only');
      form.append(formTitle);
      let chosen=provider, custom=false, choices, typeTabs=[];
      if(!provider){
        const catalog=state.providers.filter(p=>!p.configured&&p.kind==='catalog');
        const hasCustom=state.providerTypes?.some(p=>p.id==='custom');
        const options=[{value:'',label:'选择提供商'},...catalog.map(p=>({value:p.id,label:providerName(p)}))];
        choices=choiceControl(options,'');const catalogRow=row('提供商',choices);catalogRow.classList.add('ft-basic-only');
        if(catalog.length&&hasCustom){
          const ways=el('div',undefined,'ft-provider-types ft-basic-only');ways.setAttribute('role','group');ways.setAttribute('aria-label','接入方式');
          for(const [title,isCustom] of [['预置提供商',false],['自定义 API',true]]){
            const pick=button(title,()=>{
              if(custom===isCustom)return;
              custom=isCustom;chosen=custom?null:catalog.find(p=>p.id===choices.value);
              catalogRow.hidden=custom;
              for(const tab of ways.children)tab.setAttribute('aria-pressed',String(tab===pick));
              drawFields();
            });
            pick.setAttribute('aria-pressed',String(!isCustom));ways.append(pick);typeTabs.push(pick);
          }
          form.append(ways);
        }
        custom=!catalog.length&&!!hasCustom;catalogRow.hidden=custom;
        form.append(catalogRow);
        choices.onchange=()=>{chosen=catalog.find(p=>p.id===choices.value);drawFields()};
      }
      const fieldsBox=el('div');form.append(fieldsBox);
      function drawFields(){
        fieldsBox.replaceChildren();form.dataset.level='basic';
        if(!custom&&!chosen){
          form.onsubmit=event=>event.preventDefault();form.oninput=form.onchange=form.onclick=null;
          const actions=el('div',undefined,'ft-pref-actions');actions.append(button('取消',finish));fieldsBox.append(actions);return;
        }
        const customRoute=custom||chosen?.kind==='custom';
        const inputField=(label,id,value='',type='text',help='')=>{
          const control=el('input');control.name=id;control.type=type;control.value=value||'';control.autocomplete='off';
          fieldsBox.append(row(label,control,help));return control;
        };
        const route=state.providerTypes?.find(t=>t.id==='custom');
        let key,idControl,displayName;
        if(customRoute){
          idControl=inputField('提供商标识','id',chosen?.id);
          idControl.required=true;idControl.readOnly=Boolean(provider);
          if(!provider){idControl.pattern='[a-z][a-z0-9]*(?:-[a-z0-9]+)*';idControl.placeholder='例如 my-provider';idControl.title='使用小写字母开头，可包含数字和连字符。'}
          displayName=inputField('显示名称','displayName',chosen?.name);displayName.placeholder='默认使用提供商标识';
        }
        const nativeAuth=!custom&&chosen?.kind==='catalog' &&
          (chosen.id==='amazon-bedrock'||chosen.auth?.state==='external'||chosen.auth?.source==='environment');
        if(nativeAuth){
          const nativeRow=el('div',undefined,'ft-pref-row ft-basic-only');
          nativeRow.append(el('span','认证方式'),el('span',chosen.id==='amazon-bedrock'?'AWS 凭据链':authStatus(chosen)));
          fieldsBox.append(nativeRow);
        }
        if(custom||chosen?.auth?.canSet||chosen?.credentialWritable){
          key=inputField('API 密钥','apiKey','','password',credentialHelp(chosen));
          key.autocomplete='new-password';key.maxLength=8192;
          key.placeholder=chosen?.credentialSet?'输入替换密钥':'输入 API 密钥';
          key.parentElement.classList.add(nativeAuth?'ft-extra-only':'ft-basic-only');
        }
        if(idControl)idControl.parentElement.classList.add('ft-extra-only');
        if(displayName)displayName.parentElement.classList.add('ft-extra-only');
        const advanced=el('div',undefined,'ft-provider-options');fieldsBox.append(advanced);
        const pathBar=el('nav',undefined,'ft-provider-path ft-extra-only');
        pathBar.setAttribute('aria-label','提供商配置位置');
        const back=button(chosen?providerName(chosen):'自定义 API',()=>level(false),'ft-advanced-back');
        back.setAttribute('aria-label','返回连接设置');back.title='返回连接设置';
        const backIcon=el('img');backIcon.src='/static/ui-icons/chevron-left.svg';backIcon.alt='';back.prepend(backIcon);
        const currentPage=el('h4','高级配置');currentPage.setAttribute('aria-current','page');
        pathBar.append(back,currentPage);fieldsBox.prepend(pathBar);
        let advancedTrigger;
        function level(open){
          form.dataset.level=open?'advanced':'basic';
          if(open)back.focus();else advancedTrigger.focus();
          const panel=seat.closest('[role=tabpanel]');if(panel)panel.scrollTop=0;
        }
        const errorLine=el('p',undefined,'fta-status');errorLine.hidden=true;errorLine.setAttribute('role','alert');
        fieldsBox.append(errorLine);
        let revision=chosen?.revision??route?.revision,credentialRevision=chosen?.credentialRevision;
        let queue=Promise.resolve(),conflicted=false,lastInput=null;
        const errors=new Map();let failureSeenOnClose=false;
        function errorAt(field,message,control){
          if(message){errors.set(field,message);failureSeenOnClose=false}else errors.delete(field);
          if(control?.isConnected && 'validity' in control){
            if(message)control.setAttribute('aria-invalid','true');else control.removeAttribute('aria-invalid');
          }
          errorLine.textContent=[...errors.values()].join(' ');errorLine.hidden=!errors.size;
        }
        function failEdit(field,error,control){
          conflicted ||= /CONFLICT|其他窗口/.test((error.code||'')+' '+error.message);
          if(!disposed && openEditor===form){
            errorAt(field,conflicted?'其他窗口已更改此提供商。请返回列表后重新打开。':
              field==='credential'?'密钥未更新，请检查输入后重试。':'此项未更改，请检查输入后重试。',control);
          }
        }
        function enqueue(task){queue=queue.then(task).catch(()=>{});return queue}
        function liveEdit(edit){
          if(conflicted)return;
          if(edit.error){errorAt(edit.key,edit.error,edit.control);return}
          errorAt(edit.key,'',edit.control);
          enqueue(async()=>{
            if(conflicted)return;
            try{
              const receipt=await commit({type:'saveProvider',id:provider.id,revision,...edit.build()});
              const accepted=receipt.providers.find(p=>p.id===provider.id);
              if(!accepted)throw Error('DSH_CONFLICT');
              revision=accepted.revision;edit.accept?.(accepted);
            }catch(error){failEdit(edit.key,error,edit.control)}
          });
        }
        const options=window.FundsTraceProviderOptions.renderProviderOptions(advanced,{
          provider:chosen,providerType:route,isNewCustom:custom,onEdit:provider?liveEdit:undefined,
          readCatalog:id=>request({type:'readCatalog',id}),
          connectionFields:[idControl,displayName,nativeAuth?key:null].filter(Boolean).map(input=>input.parentElement),
        });
        const connection=advanced.querySelector('.ft-provider-connection');
        if(connection)connection.classList.add(customRoute?'ft-basic-only':'ft-extra-only');
        advanced.querySelector('.ft-provider-advanced')?.classList.add('ft-extra-only');
        if(customRoute && key && !nativeAuth)advanced.append(key.parentElement);
        // A technical route id is generated from the endpoint until the user supplies one.
        const endpoint=connection?.querySelector('input[type=url]');
        if(custom&&endpoint&&idControl){
          let automatic=true;
          idControl.oninput=()=>{automatic=!idControl.value.trim();if(automatic)idControl.value=suggestedRoute(endpoint.value,state.providers)};
          endpoint.addEventListener('input',()=>{if(automatic)idControl.value=suggestedRoute(endpoint.value,state.providers)});
        }
        advancedTrigger=button('',()=>level(true),'ft-advanced-link ft-basic-only');
        advancedTrigger.append(el('span','高级配置'),el('small',customRoute?'名称与标识、模型与重试':'服务地址、模型与重试'));
        const arrow=el('img');arrow.src='/static/ui-icons/chevron-right.svg';arrow.alt='';advancedTrigger.append(arrow);
        fieldsBox.append(advancedTrigger);
        const actions=el('div',undefined,'ft-pref-actions ft-basic-only');fieldsBox.append(actions);
        function finish(){
          if(disposed||openEditor!==form)return;
          const returnFocus=seat.getClientRects().length&&(form.contains(document.activeElement)||document.activeElement===document.body);
          openEditor=null;section.render();announce('');
          if(returnFocus){
            const trigger=provider&&body.querySelector('[data-provider-id="'+CSS.escape(provider.id)+'"]');
            (trigger||body.querySelector('.ft-provider-add'))?.focus({preventScroll:true});
          }
        }
        if(provider){
          actions.classList.add('ft-provider-edit-actions');
          let closed=false;
          // Closing the containing dialog can detach an active input before a browser fires change.
          form.oninput=event=>{const input=event.target;if(input.matches('input:not([type=checkbox]),textarea'))lastInput=input};
          form.onchange=event=>{if(lastInput===event.target)lastInput=null};
          form.finishInput=()=>{
            const target=lastInput;lastInput=null;
            if(target&&form.contains(target))target.dispatchEvent(new Event('change',{bubbles:true}));
          };
          form.beforeClose=async()=>{
            form.finishInput();form.inert=true;
            try{await queue}finally{form.inert=false}
            if(errors.size&&!failureSeenOnClose){failureSeenOnClose=true;return false}
            return true;
          };
          form.onsubmit=event=>{event.preventDefault();form.finishInput()};
          form.onkeydown=event=>{
            if(event.key==='Enter'&&!event.isComposing&&event.target.matches('input:not([type=checkbox])')){
              event.preventDefault();event.target.blur();form.finishInput();
            }
          };
          if(displayName)displayName.onchange=()=>{
            const value=displayName.value.trim();
            liveEdit({key:'name',control:displayName,build:()=>({name:value})});
          };
          if(key)key.onchange=()=>{
            const value=key.value;
            if(!value || conflicted)return;
            errorAt('credential','',key);
            enqueue(async()=>{
              if(conflicted)return;
              try{
                const receipt=await commit({type:'setCredential',id:provider.id,revision,credentialRevision,value});
                const accepted=receipt.providers.find(p=>p.id===provider.id);
                if(!accepted)throw Error('DSH_CONFLICT');
                revision=accepted.revision;credentialRevision=accepted.credentialRevision;
                updateKeyAction(accepted);
                if(key.value===value){key.value='';key.placeholder='输入替换密钥'}
              }catch(error){failEdit('credential',error,key)}
            });
          };
          let editingProvider=chosen;
          const keyAction=button('',async()=>{
            if(closed || conflicted)return;
            form.finishInput();await queue;if(conflicted)return;
            const remove=editingProvider.auth?.canClear;
            if(!remove&&!editingProvider.auth?.canUnbind)return;
            const label=remove?'移除已存密钥':'解除密钥绑定';
            if(!await section.confirm(label+'？',remove?'此提供商将失去这个已存密钥。':'此提供商将恢复默认认证方式。',label))return;
            await enqueue(async()=>{
            try{
              const receipt=await commit({type:remove?'clearCredential':'unbindCredential',id:provider.id,revision,credentialRevision,confirmed:true});
              const accepted=receipt.providers.find(p=>p.id===provider.id);
              if(!accepted)throw Error('DSH_CONFLICT');
              revision=accepted.revision;credentialRevision=accepted.credentialRevision;
              updateKeyAction(accepted);if(key){key.value='';key.placeholder='输入 API 密钥'}
            }catch(error){
              if(/DSH_CREDENTIAL_CLEANUP_FAILED/.test(error.message)){unseenModelError=true;finish();announce('密钥绑定已解除，原密钥未能清理。')}
              else failEdit('credential',error,keyAction);
            }
            });
          },'ft-quiet');
          function updateKeyAction(current){
            editingProvider=current;
            keyAction.textContent=current.auth?.canClear?'移除已存密钥':'解除密钥绑定';
            keyAction.hidden=!current.auth?.canClear&&!current.auth?.canUnbind;
          }
          updateKeyAction(chosen);actions.append(keyAction);
          if(chosen.removable)actions.append(button('移除提供商',async()=>{
            if(closed||conflicted)return;
            form.finishInput();
            if(await section.confirm('移除'+chosen.name+'？','该提供商将从模型列表移除。','移除')){
              await queue;
              if(conflicted)return;
              await enqueue(async()=>{try{await commit({type:'removeProvider',id:chosen.id,revision,confirmed:true});finish()}
              catch(error){
                if(/DSH_CREDENTIAL_CLEANUP_FAILED/.test(error.message)){unseenModelError=true;finish();announce('提供商已移除，旧密钥未能清理。')}
                else failEdit('remove',error);
              }});
            }
          },'ft-remove'));
          actions.append(button('返回列表',async()=>{
            if(closed)return;
            const acknowledged=errors.size>0;
            form.finishInput();closed=true;
            // All edits issued by this form settle before its list takes the focus back.
            form.inert=true;await queue;form.inert=false;closed=false;
            if(!errors.size||conflicted||acknowledged)finish();
          },'fta-primary'));
          return;
        }
        // A new provider enters the directory only after the user explicitly creates it.
        actions.classList.add('ft-provider-create-actions','ft-basic-only');actions.append(button('取消',finish));
        const add=el('button','添加','fta-primary');add.type='submit';actions.append(add);
        function updateAdd(){
          const protocol=fieldsBox.querySelector('[data-provider-field="protocol"]');
          if(key){
            key.required=custom?protocol?.value==='google-generative-ai':chosen?.canAddWithoutCredential===false&&!chosen?.credentialSet;
            if(!chosen?.credentialSet)key.placeholder=key.required?'此协议需要 API 密钥':'可选';
          }
          const duplicate=custom&&state.providers.some(p=>p.id===idControl.value.trim());
          if(idControl)idControl.setCustomValidity(duplicate?'此提供商标识已被使用。':'');
          let valid=!form.querySelector(':invalid');
          if(valid){try{options.readPatch()}catch{valid=false}}
          add.disabled=!valid;
        }
        advanced.addEventListener('invalid',event=>{if(event.target.closest('.ft-extra-only'))level(true)},true);
        form.oninput=updateAdd;form.onchange=updateAdd;
        form.onclick=()=>queueMicrotask(()=>{if(add.isConnected)updateAdd()});
        updateAdd();
        form.onsubmit=event=>{
          event.preventDefault();
          if(!form.inert&&!disposed&&openEditor===form)void trackModelWrite(addProvider);
        };
        async function addProvider(){
          const providerId=idControl?.value.trim()||chosen?.id;
          const credential=key?.value.trim();
          form.inert=true;form.setAttribute('aria-busy','true');errorAt('create','');
          try{
            const changes=options.readPatch();
            if(customRoute&&displayName.value.trim())changes.name=displayName.value.trim();
            if(custom&&changes.protocol==='google-generative-ai'&&!credential)throw Error('请填写此协议所需的 API 密钥。');
            await commit({type:custom?'createProvider':'addCatalogProvider',id:providerId,revision,...changes,
              ...(credential?{credential}:{})});
            if(key)key.value='';
            finish();return true;
          }catch(error){
            if(disposed||openEditor!==form)return;
            errorAt('create',/CONFLICT|其他窗口/.test(error.message)?'提供商已更改，请重新打开。':
              error.message.startsWith('请')?error.message:'无法添加提供商，请检查输入。');
            return false;
          }finally{form.inert=false;form.removeAttribute('aria-busy')}
        };
      }
      drawFields();body.append(form);(choices||fieldsBox.querySelector('input,textarea'))?.focus();
    }
    sections.add(section);section.render();
    // While the Agent's components are preparing, the section says so (render) and refills when ready: no error.
    refresh(id==='models').then(()=>{if(status.textContent==='暂时无法读取这些设置。')announce('')},
      error=>{if(!/DSH_PREPARING/.test(error?.message))announce('暂时无法读取这些设置。')});
    const release=()=>{openEditor?.finishInput?.();disposed=true;sections.delete(section);seat.replaceChildren()};
    release.beforeClose=async()=>{
      if(modelWrite)await modelWrite;
      const editorReady=await openEditor?.beforeClose?.();
      if(unseenModelError){unseenModelError=false;return false}
      return editorReady!==false;
    };
    return release;
  }
  function mountInventory(container){
    const doc=container.ownerDocument,list=el('div',undefined,'ft-native-settings');
    list.dataset.inventory='';const search=el('input');search.type='search';search.placeholder='搜索插件';search.setAttribute('aria-label','搜索插件');
    const selected=el('select');selected.setAttribute('aria-label','会话预设');
    const body=el('div');
    function render(){
      const inventory=state?.inventory;if(!inventory)return;
      if(!selected.options.length)for(const preset of inventory.agentPresets){
        selected.add(new Option(preset.name,preset.id,preset.isDefault,preset.isDefault));
      }
      const term=search.value.trim().toLowerCase();body.replaceChildren();
      for(const [title,entries] of [['会话插件',inventory.agentPresets.find(p=>p.id===selected.value)?.rows||[]],['全局插件',inventory.entries]]){
        const found=entries.filter(p=>[p.name,p.id,p.description].some(v=>String(v||'').toLowerCase().includes(term)));
        if(found.length){heading(body,title);for(const p of found){
          const item=el('details',undefined,'ft-preset-details');item.append(el('summary',(p.name||p.id)+(p.enabled===false?' · 已停用':'')),el('p',p.description||p.id));body.append(item);
        }}
      }
      if(!body.children.length)body.append(el('p','没有匹配的插件。'));
    }
    search.oninput=selected.onchange=render;list.append(search,selected,body);container.replaceChildren(list);render();
    const section={render};sections.add(section);
    return ()=>{sections.delete(section);list.remove()};
  }
  function searchEntries(){
    const categories={appearance:['fontSize','codeFontSize','terminalFontSize','textFontFamily','codeFontFamily','terminalFontFamily'],
      conversation:['language','busyAction','linkOpening','defaultPreset','transcriptView','collapseTiming','foldedReplies','performanceUsage','developerTools'],
      privacy:['permission','sessionLog']};
    const entries=[];
    for(const [id,keys] of Object.entries(categories))for(const key of keys){
      if(!state?.fields[key]||(key==='foldedReplies'&&state.fields.transcriptView?.value==='verbose'))continue;
      entries.push([id,names[key],key==='defaultPreset'?'[name=ft-default-preset]:checked':'[data-preference="'+key+'"]',key==='defaultPreset'?'新会话 预设 模式 '+key:key]);
    }

    if(state?.providers?.length)entries.push(['models','模型提供商','.ft-provider-form, .ft-provider button, .ft-provider-add','API 密钥 DeepSeek']);
    return entries;
  }
  window.FundsConversationSettings=Object.freeze({mount,mountInventory,preferences,searchEntries,get snapshot(){return state}});
  desktop?.subscribe?.(()=>refresh().catch(()=>{}));
  window.addEventListener('focus',()=>{if(sections.size)refresh().catch(()=>{})});
  if(channel)channel.onmessage=event=>{if(event.data==='updated')refresh().catch(()=>{})};
  if(!desktop)refresh().catch(()=>{});
})();
