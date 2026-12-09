window.__ModuleLoader__.load({
  id:'@fundstrace/brand',
  factory(require) {
    const {createElement: el} = require('react');
    function Mark() {
      return el('strong',{'data-ft-brand':'',style:{fontFamily:'system-ui',letterSpacing:'.04em'}},'循迹 FundsTrace');
    }
    return {
      inject:['slots','theme'],
      apply(ctx) {
        ctx.effect(()=>ctx.theme.overrideTokens('fundstrace',{
          '--dsw-alias-brand-primary':{light:'#285fcc',dark:'#8ab6ff'},
          '--dsw-alias-button-primary-fill':{light:'#285fcc',dark:'#306bdf'},
          '--dsw-alias-bg-base':{light:'#fafafa',dark:'#181818'},
          '--dsw-alias-bg-layer-1':{light:'#f1f2f4',dark:'#222222'},
        }));
        for (const name of ['sidebar.brand.mark','conversation.hero.brand.mark']) {
          ctx.slots.inject(name,()=>ctx.slots.register({name,priority:-100},Mark));
        }
      },
    };
  },
});
