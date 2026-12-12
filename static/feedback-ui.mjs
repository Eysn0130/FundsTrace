import { createFeedbackStore } from './feedback-core.mjs';
import { mountFeedbackViewport } from './feedback-viewport.mjs';

const store = createFeedbackStore();
let viewport, modalBlocked = false, disposed = false;

const feedback = Object.freeze({
  ...store,
  setModalBlocked(value) {
    modalBlocked = value === true;
    viewport?.setModalBlocked(modalBlocked);
  },
  dispose() {
    disposed = true;
    viewport?.dispose();
    store.dispose();
  },
});

function mount() {
  const embedded = window.parent !== window && new URLSearchParams(window.location.search).get('embedded') === '1';
  if (disposed || embedded) return;
  viewport = mountFeedbackViewport(document, store, { modalBlocked });
}

window.FundsFeedback = feedback;
window.dispatchEvent(new CustomEvent('funds:feedback-ready', { detail: feedback }));
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount, { once: true });
else mount();

export { feedback };
