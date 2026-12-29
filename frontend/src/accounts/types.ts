import type { Certainty } from '../lib/certainty';
export type AccountSource = 'flows' | 'identity';
export type AccountContext = Readonly<{ caseId: string; name: string; generation: number }>;
export type AccountRow = Readonly<{
  account: string; display_account?: string; account_number?: string; cards?: string[]; names?: string[];
  bank?: string; kind?: string; status?: string;
  name: string; id_no: string | null; identity_updated_at: string | null; photo_at: string | null;
  is_main: boolean; main_source: 'auto' | 'manual' | null; main_marked_at: string | null; has_flows: boolean;
  /** Per-account totals in the list; an older service leaves them out. */
  banks?: string[];
}> & AccountRowTotals;
export type AccountRowTotals = Readonly<{ cnt?: number | null; in_cnt?: number | null; out_cnt?: number | null; in_totals?: CurrencyTotal[]; out_totals?: CurrencyTotal[]; tmin?: string | null; tmax?: string | null }> & AccountCertainty;
/** What of each sum is certain, and how many payments may be one with a payment of another account. */
export type AccountCertainty = Readonly<{ certainty?: Certainty; in_certainty?: Certainty; out_certainty?: Certainty; questions_elsewhere?: number }>;
export type CurrencyTotal = Readonly<{ currency: string; amount: string | null }>;
export type AccountPage = Readonly<{ case_id: string; source: AccountSource; total: number; page: number; page_size: number; items: AccountRow[] }>;
export type AccountProfile = AccountRow & Readonly<{
  source_ledger?: Readonly<{ count: number; unknown_effect_count: number; zero_count: number; paired_count: number }>;
  case_id: string; photo: null | { updated_at: string; crop_cx: number; crop_cy: number; crop_r: number };
  cnt: number | null; in_cnt: number | null; out_cnt: number | null;
  funds?: Readonly<{ observation_count: number }>; in_totals: CurrencyTotal[]; out_totals: CurrencyTotal[];
  in_amt: string | null; out_amt: string | null; tmin: string | null; tmax: string | null;
  top_counterparties: ReadonlyArray<{ acct: string; display_account?: string; name: string; in_cnt: number | null; out_cnt: number | null; in_totals: CurrencyTotal[]; out_totals: CurrencyTotal[]; in_certainty?: Certainty; out_certainty?: Certainty }>;
}>;
export type PhotoCrop = Readonly<{ cx: number; cy: number; r: number }>;
export type AccountMutation =
  | { kind: 'identity-set'; account: string; idNo: string }
  | { kind: 'photo-set'; account: string; file: File; crop: PhotoCrop }
  | { kind: 'photo-clear'; account: string }
  | { kind: 'photo-crop'; account: string; crop: PhotoCrop }
  | { kind: 'main-set'; account: string; on: boolean };
export type UnresolvedAccountOperation = Readonly<{ operationId: string; account: string; kind: AccountMutation['kind'] }>;
export type AccountWorkspaceActions = Readonly<{
  mutate(payload: AccountMutation, signal: AbortSignal): Promise<void>;
  reconcile(operationId: string, signal: AbortSignal): Promise<void>;
  openMainAccounts(signal: AbortSignal): void | Promise<void>;
  importIdentity(signal: AbortSignal): void | Promise<void>;
  downloadTemplate(signal: AbortSignal): void | Promise<void>;
  viewFlows(account: string, signal: AbortSignal): void | Promise<void>;
}>;
/** The list's order. An amount order compares one currency; `__none__` names records that state none. */
export type AccountOrder = Readonly<{ sort?: 'account' | 'count' | 'in_amount' | 'out_amount'; order?: 'asc' | 'desc'; currency?: string }>;
export const orderOf = ({ sort, order, currency }: AccountOrder): AccountOrder => ({ ...(sort ? { sort } : {}), ...(order ? { order } : {}), ...(currency ? { currency } : {}) });
export type AccountRegistryApi = Readonly<{
  list(caseId: string, query: { source: AccountSource; q: string; page: number; pageSize: number; accountExact?: boolean } & AccountOrder, signal: AbortSignal): Promise<AccountPage>;
  /** The same page with each account's counts, totals, period and banks. Absent on a host that does not offer it. */
  activity?(caseId: string, query: { source: AccountSource; q: string; page: number; pageSize: number; accountExact?: boolean } & AccountOrder, signal: AbortSignal): Promise<AccountPage>;
  suggestions?(caseId: string, query: { source: AccountSource; q: string; offset: number; limit: number }, signal: AbortSignal): Promise<AccountSuggestions>;
  profile(caseId: string, account: string, signal: AbortSignal): Promise<AccountProfile>;
  photoUrl(caseId: string, account: string, updatedAt: string, original?: boolean): string;
}>;
export type AccountSuggestion = Readonly<{ account: string; display_account?: string; name: string; id_no: string | null; matched_field: 'account' | 'name' | 'id'; matched_text: string }>;
export type AccountSuggestions = Readonly<{ case_id: string; source: AccountSource; query: string; items: AccountSuggestion[]; has_more: boolean; next_offset: number | null }>;
