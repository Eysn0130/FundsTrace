import type { FeedbackStore } from './feedback-core.mjs';

export function mountFeedbackViewport(document: Document, store: FeedbackStore, options?: {
  host?: HTMLElement;
  modalBlocked?: boolean;
}): {
  setModalBlocked(value: boolean): void;
  dispose(): void;
};
