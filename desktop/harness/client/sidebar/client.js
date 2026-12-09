window.__ModuleLoader__.load({
  id:'@fundstrace/sidebar',
  factory(require) {
    const {createElement: el} = require('react');
    return {
      inject:['slots','uiWorkspace','layout'],
      apply(ctx) {
        function Sidebar({renderSlot,useSessions}) {
          const catalog = useSessions(state => state);
          const button = {display:'block',width:'100%',font:'inherit',padding:'7px 10px',border:0,textAlign:'left',
            borderRadius:'7px',background:'transparent',color:'inherit',cursor:'pointer'};
          return el('nav',{'data-ft-sidebar':'','aria-label':'案件会话',
            style:{display:'flex',flexDirection:'column',gap:'8px',height:'100%',minHeight:0,padding:'12px'}},
            el('div',{style:{display:'flex',justifyContent:'space-between',alignItems:'center'}},
              renderSlot('sidebar.brand.mark',{size:24}),el('button',{type:'button',onClick:()=>ctx.layout.toggleSidebar(),'aria-label':'收起会话列表'},'收起')),
            el('button',{type:'button',style:{...button,textAlign:'center',color:'white',background:'var(--dsw-alias-button-primary-fill)'},
              onClick:()=>ctx.uiWorkspace.startSession()},'新建会话'),
            el('div',{style:{flex:1,overflow:'auto'}},...catalog.ids.map(id=>el('button',{
              key:id,type:'button',style:button,onClick:()=>ctx.uiWorkspace.openSession(id),
            },catalog.byId[id].displayTitle))),
            renderSlot('sidebar.settings',{wide:true}));
        }
        ctx.slots.inject('sidebar',()=>ctx.slots.register({
          name:'sidebar',
          children:{'sidebar.brand.mark':{kind:'single',scope:'root'},'sidebar.settings':{kind:'single',scope:'root'}},
        },Sidebar));
      },
    };
  },
});
