window.__ModuleLoader__.load({
  id: '@fundstrace/composer',
  factory(require) {
    const {createElement: el} = require('react');
    function Composer({toggleSessions, useInput, inputActions, disabled, blocked, placeholder, onRequestWorkspace, accessory}) {
      const draft = useInput(state => state?.draft) ?? '';
      const inert = disabled || Boolean(blocked) || !inputActions;
      function submit(event) {
        event.preventDefault();
        if (!inert && draft.trim()) inputActions.submit();
      }
      return el('form', {'data-ft-composer':'', onSubmit:submit,
        style:{padding:'12px',borderRadius:'18px',background:'var(--dsw-alias-bg-layer-1)'}},
        accessory,
        el('textarea', {'aria-label':'消息', value:draft, disabled:inert, placeholder:placeholder || '询问循迹',
          style:{display:'block',width:'100%',minHeight:'44px',resize:'vertical',background:'transparent',color:'inherit',border:0,font:'inherit'},
          onChange:event=>inputActions.setDraft(event.currentTarget.value)}),
        el('div',{style:{display:'flex',justifyContent:'flex-end',gap:'8px'}},
          el('button',{type:'button',onClick:toggleSessions,'aria-label':'会话列表'},'会话列表'),
          disabled && onRequestWorkspace && el('button',{type:'button',onClick:onRequestWorkspace},'选择工作区'),
          el('button',{type:'submit',disabled:inert || !draft.trim()},'发送')));
    }
    return {
      inject:['slots','layout'],
      apply(ctx) {
        ctx.slots.inject('conversation.composer.bar',()=>ctx.slots.register(
          {name:'conversation.composer.bar',priority:-100,inject:()=>({toggleSessions:()=>ctx.layout.toggleSidebar()})}, Composer));
      },
    };
  },
});
