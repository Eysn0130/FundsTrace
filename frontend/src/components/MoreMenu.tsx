import { createContext, useContext, useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import './controls.css';

const MenuClose = createContext<() => void>(() => {});
const commands = (menu: HTMLElement | null) => [...menu?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') ?? []];

/** Low-frequency page commands, in the same menu as the canvas toolbar. */
export function MoreMenu({ disabled = false, resetKey, children }: { disabled?: boolean; resetKey?: unknown; children: ReactNode }) {
  const [open, setOpen] = useState<false | 'first' | 'last'>(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => { setOpen(false); }, [resetKey]);
  useEffect(() => { if (disabled) setOpen(false); }, [disabled]);
  useEffect(() => {
    if (!open) return;
    const items = commands(menu.current);
    (open === 'last' ? items.at(-1) : items[0])?.focus({ preventScroll: true });
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener('pointerdown', closeOutside);
    return () => document.removeEventListener('pointerdown', closeOutside);
  }, [open]);
  // The trigger stays focusable while busy (aria-disabled): a native disabled button would drop keyboard focus for good.
  // Return focus before the command runs, so a dialog it opens restores focus here.
  const close = () => { setOpen(false); trigger.current?.focus({ preventScroll: true }); };
  const move = (event: KeyboardEvent<HTMLDivElement>) => {
    const items = commands(menu.current), index = items.indexOf(document.activeElement as HTMLButtonElement);
    const next = event.key === 'ArrowDown' ? items[(index + 1) % items.length] : event.key === 'ArrowUp' ? items[(index - 1 + items.length) % items.length]
      : event.key === 'Home' ? items[0] : event.key === 'End' ? items.at(-1) : null;
    if (next) { event.preventDefault(); next.focus({ preventScroll: true }); }
    else if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); }
    else if (event.key === 'Tab') setOpen(false);
  };
  return <div ref={root} className="more-menu" onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false); }}>
    <button ref={trigger} type="button" className="more-menu-trigger" aria-label="更多" title="更多" aria-haspopup="menu" aria-expanded={!!open} aria-controls={open ? id : undefined} aria-disabled={disabled}
      onClick={() => { if (!disabled) setOpen(value => value ? false : 'first'); }}
      onKeyDown={event => { if (!disabled && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) { event.preventDefault(); setOpen(event.key === 'ArrowUp' ? 'last' : 'first'); } }}>
      <img src="/static/ui-icons/dots.svg" alt="" />
    </button>
    {open && <div ref={menu} id={id} role="menu" aria-label="更多" className="more-menu-list" onKeyDown={move}><MenuClose.Provider value={close}>{children}</MenuClose.Provider></div>}
  </div>;
}

export function MenuItem({ icon, danger = false, disabled = false, opens, onSelect, children }: { icon: string; danger?: boolean; disabled?: boolean; opens?: 'dialog'; onSelect: () => void; children: ReactNode }) {
  const close = useContext(MenuClose);
  return <button type="button" role="menuitem" tabIndex={-1} className={danger ? 'more-menu-item danger' : 'more-menu-item'} aria-haspopup={opens} disabled={disabled}
    onClick={() => { close(); onSelect(); }}><img src={`/static/ui-icons/${icon}.svg`} alt="" />{children}</button>;
}

export const MenuSeparator = () => <div role="separator" className="more-menu-separator" />;
