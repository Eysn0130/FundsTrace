import { formatMoney } from './format';

type Total = Readonly<{ currency: string | null; amount: string | null; count?: number | null }>;
type Part = Readonly<{ cnt: number; amount_totals: ReadonlyArray<Total> }>;
/** What of a counted sum is certain whichever way the open questions are answered, and what may still fall away.
 *  The service states both; nothing here adds or subtracts. */
export type Certainty = Readonly<{ state: 'settled' | 'pending' | 'failed'; confirmed: Part | null; open: Part | null }>;

/** Nothing is confirmed yet because the books are still being compared: the service states it otherwise once they are,
 *  also where the comparison found nothing and no figure changes. */
export const comparing = (certainty: Certainty | null | undefined) => certainty?.state === 'pending';
/** How long to wait before the next look: most cases are compared within seconds, a large one takes long. */
export const nextLook = (turn: number) => turn < 5 ? 2000 : 10000;

/** A fee or a currency exposure can be pending while the payment count is certain. */
export const hasOpenPart = (open: Part | null | undefined): open is Part =>
  !!open && (open.cnt > 0 || open.amount_totals.length > 0);

/** The certain part where something is open; without a question, or while none is stated, the counted sum stands alone. */
export const certainPart = (certainty: Certainty | null | undefined): Part | null => certainty?.confirmed && hasOpenPart(certainty.open) ? certainty.confirmed : null;

/** What stands beside the main figure: the open part by number and amount, or that the figure is not settled at all. */
export function OpenPart({ certainty, amounts = true, className = 'open-part' }: { certainty: Certainty | null | undefined; amounts?: boolean; className?: string }) {
  if (!certainty) return null;
  if (certainty.state !== 'settled') return <small className={className}>待重新核对</small>;
  if (!hasOpenPart(certainty.open)) return null;
  const label = certainty.open.cnt ? '待认定 ' + certainty.open.cnt.toLocaleString('zh-CN') + ' 笔' : '金额待认定';
  return <small className={className}>{label}{amounts && certainty.open.amount_totals.map(total =>
    <span key={total.currency ?? ''}> {total.amount == null ? '金额待定' : formatMoney(total.amount)} {total.currency || '未标注币种'}</span>)}</small>;
}
