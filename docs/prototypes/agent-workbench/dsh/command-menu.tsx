/** Local preview adapter for the upstream 0.2.3-alpha.4 MenuView and highlight reducer. */
import React from 'react'
import {createRoot} from 'react-dom/client'
import {MenuView} from 'src/ui-input-trigger/src/client/MenuView.tsx'
import {MENU_CLOSED, menuReduce} from 'src/ui-input-trigger/src/core/menu.ts'
import {zh} from 'src/ui-input-trigger/src/client/locales.ts'
import rows from './command-rows.json'

const items = rows.map(row => ({
  ...row,
  icon: ({size = 14}) => <svg width={size} height={size} aria-hidden="true">
    <use href={'dsh/command-icons.svg#' + row.name} />
  </svg>,
}))
const noCrumbs = new Map()
const headers = {subscribe: () => () => {}, getSnapshot: () => noCrumbs}

export function mountCommandMenu(host, trigger, draft, pick) {
  const listeners = new Set<() => void>()
  let state = MENU_CLOSED
  const menu = {
    getSnapshot: () => state,
    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
  }
  function update(next) {
    if (next === state) return
    state = next
    trigger.setAttribute('aria-expanded', String(state.open))
    listeners.forEach(fn => fn())
  }
  function close() { update(menuReduce(state, {type:'close'})) }
  function select(source, index) {
    if (!state.open || source !== 'command') return
    const choice = items[index]
    close()
    pick(choice.name)
  }
  trigger.onclick = () => {
    draft.focus({preventScroll:true})
    if (state.open) return close()
    update({...MENU_CLOSED, open:true, groups:[{source:'command',status:'ready',items}],
      highlight:{source:'command',index:0}})
  }
  draft.addEventListener('keydown', event => {
    if (!state.open || event.isComposing || event.keyCode === 229) return
    if (event.key === 'Enter' && (event.shiftKey || event.altKey || event.getModifierState('AltGraph') || (event.ctrlKey && event.metaKey))) return
    if (event.key === 'Tab') { close(); return }
    if (!['ArrowDown','ArrowUp','Escape','Enter'].includes(event.key)) return
    event.preventDefault()
    event.stopImmediatePropagation()
    if (event.key === 'Escape') { close(); trigger.focus(); return }
    if (event.key === 'Enter') { select('command',state.highlight.index); return }
    update(menuReduce(state,{type:'move',dir:event.key==='ArrowDown'?1:-1}))
  }, true)
  draft.addEventListener('input',close)
  function NativeMenu() {
    const snapshot = React.useSyncExternalStore(menu.subscribe, menu.getSnapshot)
    React.useLayoutEffect(() => {
      const list = host.querySelector('[role="listbox"]')
      if (list && snapshot.open) {
        list.id = host.id + '-list'
        draft.setAttribute('aria-controls', list.id)
        draft.setAttribute('aria-autocomplete', 'list')
        const item = list.getAttribute('aria-activedescendant')
        if (item) draft.setAttribute('aria-activedescendant', item)
      } else {
        draft.removeAttribute('aria-controls')
        draft.removeAttribute('aria-autocomplete')
        draft.removeAttribute('aria-activedescendant')
      }
    }, [snapshot])
    return <MenuView menu={menu} headers={headers} t={key => zh[key] ?? key}
      onPick={select} onCrumb={()=>{}} onDismiss={close}
      onHover={(source,index)=>update(menuReduce(state,{type:'hover',source,index}))}/>
  }
  createRoot(host).render(<NativeMenu/>)
  return close
}
