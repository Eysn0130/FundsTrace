import { useEffect, useRef, type ReactNode } from 'react';
import { Modal } from './Modal';
import './controls.css';

/** The same decision dialog as the canvas: object and effect, Cancel focused first. */
export function ConfirmDialog({ title, children, accept, danger = false, busy = false, acceptDisabled = false, acceptBusy = false, progress, onAccept, onClose }: {
  title: string; children: ReactNode; accept: string; danger?: boolean; busy?: boolean; acceptDisabled?: boolean; acceptBusy?: boolean; progress?: ReactNode; onAccept: () => void; onClose: () => void;
}) {
  const cancel = useRef<HTMLButtonElement>(null);
  useEffect(() => { cancel.current?.focus({ preventScroll: true }); }, []);
  return <Modal title={title} busy={busy} className="modal confirm-dialog" onClose={onClose}>
    <div className="confirm-message">{children}</div>{progress}
    <footer className="modal-footer">
      <button ref={cancel} type="button" className="button secondary" disabled={busy} onClick={onClose}>取消</button>
      <button type="button" className={danger ? 'button secondary danger' : 'button primary'} aria-busy={acceptBusy} disabled={acceptDisabled} onClick={onAccept}>{accept}</button>
    </footer>
  </Modal>;
}
