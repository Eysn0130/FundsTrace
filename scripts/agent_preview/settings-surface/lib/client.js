// DSH's prebuilt Client module format. React and slot ownership stay in the authenticated Web Host.
window.__ModuleLoader__.load({
  id: 'fundstrace-dsh-settings-surface',
  factory(require) {
    function apply(ctx) {
      const parentOrigin = window.__FUNDSTRACE_PARENT_ORIGIN__;
      const plugins = location.hash === '#fundstrace-plugins';
      const schedules=location.hash==='#fundstrace-schedules';
      if (window.parent === window || (!plugins && !schedules) || !document.referrer ||
          new URL(document.referrer).origin !== parentOrigin) return;
      const tell = type => window.parent.postMessage({type:'fundstrace-settings:'+type},parentOrigin);
      let mounted=false;
      const connection=ctx.connection.state;
      function connectionChanged(){
        if(mounted)tell(connection.getSnapshot()==='connected'?'ready':'unavailable');
      }
      function post(type){
        if(type==='ready'){mounted=true;connectionChanged()}
        else if(type==='unavailable'){mounted=false;tell(type)}
        else tell(type);
      }
      ctx.effect(()=>connection.subscribe(connectionChanged));
      function theme(event) {
        if(event.origin!==parentOrigin || event.source!==window.parent || event.data?.type!=='fundstrace:surface-theme')return;
        const root=document.documentElement, mode=event.data.theme;
        if(mode==='dark'||mode==='light')root.style.colorScheme=mode;
        for(const key of ['surface-raised','surface-input','surface-control','text-primary','text-subtle','accent','action-fill','action-on','selection-surface','border','focus-ring']){
          const value=event.data.colors?.[key];
          if(typeof value==='string' && CSS.supports('color',value)) root.style.setProperty('--ft-'+key,value);
        }
        const aliases={'label-primary':'text-primary','label-secondary':'text-subtle','label-tertiary':'text-subtle','label-caption':'text-subtle','label-primary-foreground':'action-on','settings-card-fill':'surface-control','bg-module-platform':'surface-control','bg-surface':'surface-raised','bg-base':'surface-input','bg-layer-1':'surface-raised','bg-layer-2':'surface-control','brand-primary':'accent','interactive-bg-active':'selection-surface','interactive-bg-hover':'selection-surface','border-l1':'border','border-l2':'border','border-l3':'border','border-l4':'border'};
        for(const target of [root,document.body]){
          target.style.colorScheme=mode;
          for(const [name,key] of Object.entries(aliases))target.style.setProperty('--dsw-alias-'+name,'var(--ft-'+key+')');
        }
      }
      window.addEventListener('message',theme);
      ctx.effect(()=>()=>window.removeEventListener('message',theme));
      if(schedules){
        ctx.inject(['remote','remote.schedule','layout'],child=>window.__FT_SCHEDULE_SURFACE__(child,parentOrigin,post));
        return;
      }
      if(plugins){
        ctx.inject(['pluginNavigation'],child=>{
          child.pluginNavigation.openList();
          const css=document.createElement('style');
          // DSH owns card contents, enabled state, registry, subpages, prompts and RPC. Only skin the documented panel surfaces.
          css.textContent=`
            :root{--ft-page:var(--ft-surface-input,Canvas);background:var(--ft-page)}
            div:has(>[data-shell-overlay]){display:block!important}
            div:has(>[data-shell-overlay])>:not(:has(>[data-global-panel])):not([data-shell-overlay]){display:none!important}
            [data-global-panel]{position:fixed!important;inset:0;max-width:none!important;background:var(--ft-page);color:var(--ft-text-primary,CanvasText)}
            [data-plugin-panel]{background:var(--ft-page);font-size:13px}
            [data-plugin-body]{padding:12px!important}
            [data-plugin-bar] header{margin:0}
            [data-plugin-header-part=title],[data-plugin-header-part=intro]{display:none}
            [data-plugin-panel] [data-plugin-package="@deepseek-ai/dsh-experimental-voice-input-bundle"]{display:none}
            [data-plugin-item] button,[data-plugin-package] button{font-family:inherit}
            [data-plugin-item] [id]:is(span),[data-plugin-package] [id]:is(span){color:var(--ft-text-subtle);display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
          `;
          const art={
            '[data-plugin-item="subagent"]':'agent','[data-plugin-item="web-search"]':'web','[data-plugin-item="agent-loop"]':'loop','[data-plugin-item="shell"]':'terminal',
            '[data-plugin-package="@deepseek-ai/dsh-experimental-plugin-market-bundle"]':'index','[data-plugin-package="@deepseek-ai/dsh-experimental-auto-review"]':'audit','[data-plugin-package="@deepseek-ai/dsh-experimental-forge-bundle"]':'worktree',
          };
          for(const [selector,id] of Object.entries(art)){
            const icon=selector+' > div:first-child > span[aria-hidden="true"]:first-child';
            css.textContent+=icon+'{width:38px;height:38px;background:transparent url("'+parentOrigin+'/synthetic/agent-panel/navigation/art/model-icons/'+id+'.svg?v=original-b") center/contain no-repeat!important;border:0}'+icon+' > *{visibility:hidden}';
          }
          document.head.append(css);post('ready');
          child.effect(()=>()=>{css.remove();post('unavailable')});
        });
        return;
      }

    }
    return {inject:['slots','locale','remoteAccess','connection'],apply};
  },
});
