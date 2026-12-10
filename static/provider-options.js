/* FundsTrace owns these inputs. Their choices and inherited values come from the DSH Host DTO. */
(() => {
  const el=(tag,text)=>{const node=document.createElement(tag);if(text!=null)node.textContent=text;return node};
  const button=(text,click)=>{const node=el('button',text);node.type='button';node.addEventListener('click',click);return node};
  let nextId=0;
  function row(parent,title,control){
    const line=el('div'),label=el('label',title);
    control.id='ft-model-setting-'+(++nextId);label.htmlFor=control.id;
    line.className='ft-pref-row';line.append(label,control);parent.append(line);return control;
  }
  function select(options,current){
    const node=el('select');
    for(const [value,label] of options){const item=el('option',label);item.value=value;node.append(item)}
    node.value=current;return node;
  }
  const choice=(value,label)=>[value,label??value];
  function number(value,limits){
    const node=el('input');node.type='number';node.min=limits.min;node.max=limits.max;node.step=limits.step;
    if(value!=null)node.value=value;
    if(limits.default!=null)node.placeholder=String(limits.default);
    return node;
  }
  function disclosure(parent,title){
    const detail=el('details');detail.append(el('summary',title));parent.append(detail);return detail;
  }
  function checked(label,field,value){
    const node=el('input');node.type='checkbox';node.checked=value;row(field,label,node);return node;
  }

  function renderProviderOptions(container,{provider,providerType,isNewCustom=false,onEdit,readCatalog,connectionFields=[]}){
    const advanced=provider?.advanced??providerType?.advanced;
    if(!advanced||provider?.readOnly)return {readPatch:()=>({})};
    const pending={},cleared=new Set();
    const change=(key,value)=>{cleared.delete(key);pending[key]=value};
    const reset=key=>{delete pending[key];if(onEdit||advanced.owned[key])cleared.add(key)};
    // A committed list item can be renamed while an earlier edit is still in flight.
    // Track its accepted Host identity separately from the editable ID.
    const acceptedIds=new WeakMap(), resetButtons=new Map();
    function resetButton(parent,key,label,fn){
      const control=button(label,()=>{fn();emit(key,control)});
      control.hidden=!advanced.owned[key];
      resetButtons.set(key,control);parent.append(control);
    }
    function emit(key,control){
      if(!onEdit)return;
      try{
        if(control?.validity && !control.validity.valid)throw Error(control.validationMessage);
        const patch=readPatch(key),items=patch.models?models.slice():[];
        if(!Object.keys(patch).length)return;
        onEdit({key,control,build(){
          if(!patch.models)return patch;
          return {models:patch.models.map((model,i)=>{
            const source=acceptedIds.get(items[i]),next={...model};
            delete next.sourceId;
            if(source&&source!==model.id)next.sourceId=source;
            return next;
          })};
        },accept(dto){
          items.forEach((item,i)=>acceptedIds.set(item,patch.models[i].id));
          const reset=resetButtons.get(key);if(reset)reset.hidden=!dto.advanced?.owned?.[key];
        }});
      }catch(error){onEdit({key,control,error:error.message})}
    }
    container.addEventListener('change',event=>{
      const key=event.target.closest('[data-provider-field]')?.dataset.providerField;
      if(key)emit(key,event.target);
    });
    const connection=el('div');connection.className='ft-provider-connection';container.append(connection);
    const urls=advanced.baseUrl;
    if(urls.editable){
      const input=el('input');input.type='url';input.placeholder=urls.default||(isNewCustom?'https://api.example.com/v1':provider?.id==='amazon-bedrock'?'由 AWS 区域决定':provider?.baseURLEnv?.length?'使用环境配置':'沿用提供商默认地址');input.value=advanced.owned.baseUrl?provider.baseUrl:'';
      input.required=isNewCustom;input.dataset.providerField='baseUrl';
      row(connection,'服务地址',input);
      input.oninput=()=>input.value.trim()?change('baseUrl',input.value.trim()):reset('baseUrl');
      if(!isNewCustom)resetButton(connection,'baseUrl','恢复继承的地址',()=>{input.value='';reset('baseUrl')});
    }
    let chosenProtocol=provider?.protocol||'';
    if(advanced.protocol.options.length){
      const protocolNames={'openai-completions':'OpenAI Chat Completions','openai-responses':'OpenAI Responses','anthropic-messages':'Anthropic Messages','google-generative-ai':'Google Gemini'};
      const control=select([choice('','继承协议'),...advanced.protocol.options.map(p=>choice(p,protocolNames[p]||p))],chosenProtocol);
      if(isNewCustom){control.required=true;control.value=chosenProtocol||advanced.protocol.options[0];chosenProtocol=control.value;change('protocol',chosenProtocol)}
      control.dataset.providerField='protocol';row(connection,'协议',control);
      control.onchange=()=>{chosenProtocol=control.value;if(chosenProtocol)change('protocol',chosenProtocol);else reset('protocol');drawModels()};
    }
    const limits=advanced.model.limits;
    let models=structuredClone(provider?.models??[]),modelsDirty=false;
    if(isNewCustom&&!models.length)models.push({id:''});
    models.forEach(model=>acceptedIds.set(model,model.id));
    const area=el('section');area.className='ft-provider-advanced';
    area.setAttribute('aria-label','高级配置');
    const tabs=el('div');tabs.className='ft-provider-tabs';tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label','高级配置');
    area.append(tabs);container.append(area);
    const views=[];
    let activeView, catalogEpoch=0;
    function openView(index,focus=false){
      const next=views[index];if(!next)return;
      if(activeView!==next)catalogEpoch++;
      activeView=next;
      for(const view of views){
        const selected=view===next;
        view.tab.tabIndex=selected?0:-1;view.tab.setAttribute('aria-selected',String(selected));view.panel.hidden=!selected;
      }
      if(focus)next.tab.focus();
    }
    function view(label){
      const index=views.length,tab=button(label,()=>openView(index));
      tab.dataset.providerTab=String(index);tab.setAttribute('role','tab');tab.id='ft-provider-tab-'+(++nextId);
      const panel=el('div');panel.className='ft-provider-tabpanel';panel.id=tab.id+'-panel';panel.setAttribute('role','tabpanel');panel.setAttribute('aria-labelledby',tab.id);
      tab.setAttribute('aria-controls',panel.id);tabs.append(tab);area.append(panel);
      const definition={tab,panel};views.push(definition);
      if(!activeView)openView(index);else{tab.tabIndex=-1;tab.setAttribute('aria-selected','false');panel.hidden=true}
      return definition;
    }
    tabs.addEventListener('keydown',event=>{
      const index=views.findIndex(v=>v.tab===event.target);if(index<0)return;
      const last=views.length-1;
      const next={ArrowRight:(index+1)%views.length,ArrowLeft:(index+last)%views.length,Home:0,End:last}[event.key];
      if(next!==undefined){event.preventDefault();openView(next,true)}
    });
    container.addEventListener('invalid',event=>{
      const index=views.findIndex(v=>v.panel.contains(event.target));
      if(index<0)return;openView(index);
      for(let node=event.target.parentElement;node&&node!==area;node=node.parentElement){if(node.tagName==='DETAILS')node.open=true}
    },true);
    const modelView=view('模型目录'),list=modelView.panel;
    const rows=el('div');rows.className='ft-provider-models';rows.dataset.providerField='models';
    const toolbar=el('div');toolbar.className='ft-provider-catalog-actions';
    list.append(rows,toolbar);
    function updateModelHeading(summary,model){
      if(!summary)return;
      const identity=el('span');identity.className='ft-model-identity';
      identity.append(el('strong',model.name||model.id||'新模型'));
      if(model.name && model.id && model.name!==model.id)identity.append(el('code',model.id));
      summary.replaceChildren(identity);
      const kinds=(model.inputTypes??[]).map(kind=>({text:'文本',image:'图像'})[kind]).filter(Boolean);
      if(kinds.length){
        const formats=el('small',kinds.join('、'));formats.className='ft-model-formats';
        formats.setAttribute('aria-label','输入类型：'+formats.textContent);summary.append(formats);
      }
    }
    let firstId;
    if(isNewCustom){
      firstId=el('input');firstId.required=true;firstId.autocomplete='off';firstId.placeholder='按接口文档填写';
      row(connection,'模型 ID',firstId);
      firstId.oninput=()=>{
        const first=models[0];first.id=firstId.value.trim();markModels();
        updateModelHeading(rows.querySelector('summary'),first);
      };
    }
    if(provider?.canDiscover===true && typeof readCatalog==='function'){
      const picker=el('div');picker.className='ft-provider-catalog-picker';picker.hidden=true;picker.setAttribute('aria-live','polite');
      list.append(picker);
      let request=null;
      const load=button('从本地目录选择',async()=>{
        if(request)return;
        const epoch=catalogEpoch;
        load.disabled=true;load.setAttribute('aria-busy','true');
        picker.hidden=false;picker.textContent='正在读取本地目录…';
        try{
          request=Promise.resolve(readCatalog(provider.id));
          const result=await request;
          if(epoch!==catalogEpoch||!list.isConnected||!area.contains(picker)||activeView!==modelView){picker.hidden=true;return}
          const items=new Map();
          for(const item of result?.models??[]){
            if(typeof item?.id==='string' && item.id && !models.some(m=>m.id===item.id))
              items.set(item.id,typeof item.name==='string'?item.name:'');
          }
          picker.replaceChildren();
          if(!items.size){picker.textContent='没有可加入的本地模型。';return}
          const menu=select([...items].map(([id,name])=>choice(id,name&&name!==id?name+' · '+id:id)),items.keys().next().value);
          row(picker,'本地模型',menu);
          const use=button('加入目录',()=>{
            const id=menu.value;if(!items.has(id)||models.some(m=>m.id===id))return;
            // The registered adapter supplies capabilities until the user explicitly overrides them.
            const model={id};const title=items.get(id);if(title&&title!==id)model.name=title;
            models.push(model);markModels();drawModels();picker.hidden=true;emit('models',rows);load.focus();
          });
          picker.append(use);menu.focus();
        }catch{
          if(epoch===catalogEpoch&&list.isConnected&&activeView===modelView)picker.textContent='暂时无法读取本地目录。';
        }finally{
          load.disabled=false;load.removeAttribute('aria-busy');request=null;
        }
      });
      toolbar.append(load);
    }
    function markModels(){modelsDirty=true;cleared.delete('models')}
    function drawModels(){
      rows.replaceChildren();
      if(firstId)firstId.value=models[0].id;
      models.forEach((m,index)=>{
        const detail=disclosure(rows,m.name||m.id||'新模型');detail.className='ft-catalog-model';detail.open=!m.id && !(firstId && index===0);
        const heading=detail.querySelector('summary');
        if(!firstId||index!==0){
          const id=el('input');id.value=m.id||'';id.required=true;row(detail,'模型 ID',id);
          id.oninput=()=>{if(!m.sourceId&&provider?.models?.some(original=>original.id===m.id))m.sourceId=m.id;m.id=id.value.trim();markModels();updateModelHeading(heading,m)};
        }
        const name=el('input');name.value=m.name||'';row(detail,'显示名称',name);
        name.oninput=()=>{m.name=name.value.trim()||null;markModels();updateModelHeading(heading,m)};
        for(const [key,label] of [['contextWindow','上下文窗口'],['maxTokens','最大输出 Token']]){
          if(!limits[key])continue;
          const input=number(m[key],limits[key]);row(detail,label,input);
          input.oninput=()=>{m[key]=input.value===''?null:input.valueAsNumber;markModels()};
        }
        const group=el('fieldset');group.append(el('legend','输入类型'));detail.append(group);
        const controls=[];
        const refreshInputs=()=>{
          const selected=m.inputTypes??advanced.model.defaultInput;
          for(const [kind,input] of controls){input.checked=selected.includes(kind);input.disabled=input.checked&&selected.length===1}
          updateModelHeading(heading,m);
        };
        for(const type of advanced.model.inputOptions){
          const input=checked(type==='image'?'图像':'文本',group,false);controls.push([type,input]);
          input.onchange=()=>{m.inputTypes=controls.filter(([,c])=>c.checked).map(([v])=>v);markModels();refreshInputs()};
        }
        group.append(button('继承输入类型',()=>{m.inputTypes=null;markModels();refreshInputs();emit('models',group)}));refreshInputs();
        const gemini=chosenProtocol==='google-generative-ai';
        const levels=advanced.model.reasoningLevels.filter(level=>!gemini||['minimal','low','medium','high'].includes(level));
        if(levels.length){
          const group=disclosure(detail,'推理等级');
          for(const level of levels){
            const line=el('div');group.append(line);
            const active=checked(level,line,Object.hasOwn(m.reasoningEfforts||{},level));
            const wire=el('input');wire.value=m.reasoningEfforts?.[level]??(level==='off'?'':level);
            wire.disabled=gemini||!active.checked;
            if(!gemini)row(line,'传给模型的值',wire);
            const update=()=>{
              const next={...(m.reasoningEfforts||{})};
              if(active.checked)next[level]=gemini?level:wire.value.trim()||(level==='off'?null:level);
              else delete next[level];
              m.reasoningEfforts=Object.keys(next).length?next:null;wire.disabled=gemini||!active.checked;markModels();
            };
            active.onchange=update;wire.oninput=update;
          }
        }
        const actions=el('div');actions.className='ft-pref-actions';
        for(const [delta,label] of [[-1,'上移'],[1,'下移']]){
          const move=button(label,()=>{[models[index],models[index+delta]]=[models[index+delta],models[index]];markModels();drawModels();emit('models',rows)});
          move.disabled=index+delta<0||index+delta>=models.length;actions.append(move);
        }
        const remove=button('移除模型',()=>{models.splice(index,1);markModels();drawModels();emit('models',rows)});
        remove.disabled=Boolean(firstId)&&models.length===1;actions.append(remove);detail.append(actions);
      });
    }
    drawModels();
    toolbar.append(button('添加模型',()=>{models.push({id:''});markModels();drawModels();rows.lastElementChild?.querySelector('input')?.focus()}));
    if(!isNewCustom)resetButton(toolbar,'models','恢复继承的模型',()=>{models=structuredClone(advanced.model.inherited);models.forEach(item=>acceptedIds.set(item,item.id));modelsDirty=false;reset('models');drawModels()});
    const definition=advanced.retry;
    if(definition.branches.length){
      const pane=view('重试策略').panel;pane.dataset.providerField='retryPolicy';
      const modeName=value=>value==='always'?'持续重试':value==='normal'?'常规重试':value;
      const inheritedMode=definition.defaultMode??definition.branches[0].mode;
      const mode=select([choice('','继承 · '+modeName(inheritedMode)),...definition.branches.map(b=>choice(b.mode,b.mode==='always'?'持续重试':'常规重试'))],definition.value?.mode??'');
      row(pane,'重试模式',mode);const rest=el('div');pane.append(rest);
      let policy=structuredClone(definition.value??{});
      function renderRetry(){
        rest.replaceChildren();const branch=definition.branches.find(b=>b.mode===mode.value);
        if(!branch)return;
        const names={maxRetries:'最大重试次数',initialDelayMs:'初始延迟（毫秒）',maxDelayMs:'最长延迟（毫秒）',jitterRatio:'延迟抖动比例',retryableCodes:'可重试的错误码'};
        for(const [key,rule] of Object.entries(branch.fields)){
          const holder=key==='maxRetries'||key==='retryableCodes'?policy:(policy.backoff??={});
          const input=rule.type==='codes'?el('input'):number(holder[key],rule);
          if(rule.type==='codes'){input.value=(holder[key]??[]).join(', ');input.placeholder=(rule.default||[]).join(', ')}
          row(rest,names[key],input);
          input.oninput=()=>{
            if(!input.value.trim())delete holder[key];
            else holder[key]=rule.type==='codes'?input.value.split(/[,，]/).map(x=>x.trim()).filter(Boolean):input.valueAsNumber;
            change('retryPolicy',policy);
          };
        }
      }
      mode.onchange=()=>{policy={mode:mode.value};if(mode.value)change('retryPolicy',policy);else reset('retryPolicy');renderRetry()};
      renderRetry();
    }
    // Custom routes need their endpoint and protocol in the connection form.
    // Catalog routes expose inherited endpoint overrides alongside other optional fields.
    const overrideEndpoint=!isNewCustom && provider?.kind!=='custom' && connection.childElementCount>0;
    if(overrideEndpoint || connectionFields.length){
      const settings=view('连接参数').panel;
      settings.append(...connectionFields);
      if(overrideEndpoint)settings.append(connection);
    }
    function readPatch(key){
      const relevant=key ? container.querySelector('[data-provider-field="'+key+'"]') : container;
      const invalid=relevant?.matches(':invalid')?relevant:relevant?.querySelector(':invalid');
      if(invalid)throw Error(invalid.validationMessage);
      const result=key?(Object.hasOwn(pending,key)?{[key]:structuredClone(pending[key])}:{}):structuredClone(pending);
      if((!key||key==='models')&&(modelsDirty||isNewCustom)){
        const ids=new Set();
        for(const model of models){
          if(!model.id||ids.has(model.id))throw Error('每个模型需要唯一的模型 ID。');
          ids.add(model.id);
        }
        if(isNewCustom&&!models.length)throw Error('请添加模型。');
        result.models=structuredClone(models);
      }
      const unset=[...cleared].filter(item=>!key||item===key);if(unset.length)result.unset=unset;
      return result;
    }
    return {readPatch};
  }
  window.FundsTraceProviderOptions={renderProviderOptions};
})();
