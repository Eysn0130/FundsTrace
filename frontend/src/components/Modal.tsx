import { useEffect, useId, useRef, type DragEvent, type ReactNode } from 'react';

function availableFocus(element: HTMLElement) {
  if (!element.isConnected || element.matches(':disabled,[aria-disabled="true"]')) return false;
  for (let parent: HTMLElement | null = element; parent; parent = parent.parentElement) {
    if (parent.hidden || parent.inert || parent.classList.contains('page-inactive') || parent.getAttribute('aria-hidden') === 'true') return false;
    const style = getComputedStyle(parent);
    if (style.display === 'none' || style.visibility === 'hidden' || style.visibility === 'collapse') return false;
    if (parent instanceof HTMLDetailsElement && !parent.open && !parent.querySelector('summary')?.contains(element)) return false;
  }
  return true;
}

export function Modal({ title, children, onClose, busy = false, className = 'modal', onFileDrop, compact = false, dismissOutside = false, headerAction }: { title: string; children: ReactNode; onClose: () => void; busy?: boolean; className?: string; onFileDrop?: (event: DragEvent<HTMLElement>) => void; compact?: boolean; dismissOutside?: boolean; headerAction?: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const outsideDown = useRef(false);
  const titleId = useId();
  useEffect(() => {
    const element = dialog.current;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const scope = previous?.closest('.funds-trace') || element?.closest('.funds-trace');
    element?.showModal();
    window.dispatchEvent(new CustomEvent('funds:feedback-modal', { detail: { open: !!document.querySelector('dialog[open]') } }));
    // Start at the title of long verification/import dialogs, keeping the
    // native dialog focus trap and Escape behavior inside this document.
    // A field asks for the focus by data-initial-focus: React writes no autofocus attribute, and focuses before the dialog is open.
    const initial = element?.querySelector<HTMLElement>('[data-initial-focus]') || element;
    initial?.focus({ preventScroll: true });
    return () => {
      element?.close();
      window.dispatchEvent(new CustomEvent('funds:feedback-modal', { detail: { open: !!document.querySelector('dialog[open]') } }));
      const candidates = (root: Element) => [...root.querySelectorAll<HTMLElement>('button,input,select,textarea,a[href],summary,[tabindex]')]
        .find(node => !element?.contains(node) && (node.tabIndex >= 0 || node.matches('summary')) && availableFocus(node));
      const target = previous && availableFocus(previous) ? previous : (scope && candidates(scope)) || candidates(document.body);
      target?.focus({ preventScroll: true });
    };
  }, []);
  const hasFiles = (event: DragEvent) => Array.from(event.dataTransfer.types ?? []).includes('Files') || event.dataTransfer.files.length > 0 || Array.from(event.dataTransfer.items ?? []).some(item => item.kind === 'file');
  return <dialog ref={dialog} className={className} aria-labelledby={titleId} tabIndex={-1}
    onPointerDown={event => { outsideDown.current = event.target === event.currentTarget && (event.clientX < event.currentTarget.getBoundingClientRect().left || event.clientX > event.currentTarget.getBoundingClientRect().right || event.clientY < event.currentTarget.getBoundingClientRect().top || event.clientY > event.currentTarget.getBoundingClientRect().bottom); }}
    onPointerUp={event => { const outside = outsideDown.current; outsideDown.current = false; const bounds = event.currentTarget.getBoundingClientRect(); if (dismissOutside && !busy && outside && event.target === event.currentTarget && (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom)) onClose(); }}
    onDragOver={event => { if (onFileDrop && hasFiles(event)) event.preventDefault(); }}
    onDrop={event => { if (onFileDrop && hasFiles(event)) onFileDrop(event); }} onCancel={event => {
    if (event.target !== event.currentTarget) return;
    event.preventDefault(); if (!busy) onClose();
  }}>
    <header className={`modal-heading ${compact ? 'is-compact' : ''}`}><h2 id={titleId} className={compact ? 'ft-sr-only' : undefined}>{title}</h2>{headerAction}<button type="button" className="icon-button" disabled={busy} aria-label="关闭对话框" onClick={onClose}><img src="/static/ui-icons/x.svg" width="20" height="20" alt="" /></button></header>
    {children}
  </dialog>;
}
