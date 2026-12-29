/** Format decimal money without Number conversion, rounding or inventing missing values. */
export function formatMoney(value: string | null | undefined): string {
  if (value == null || value === '') return '—';
  const match = typeof value === 'string' && /^([+-]?)(\d+)(?:\.(\d{1,2}))?$/.exec(value);
  if (!match) return '金额格式错误';
  const whole = match[2].replace(/^0+(?=\d)/, '');
  const fraction = (match[3] || '').padEnd(2, '0');
  const sign = match[1] === '-' && (whole !== '0' || fraction !== '00') ? '-' : '';
  return `${sign}${whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')}.${fraction}`;
}

export function reportMoneyUnit(currency: string | null): string {
  return currency === 'CNY' ? '元' : currency || '币种未明确';
}

export function formatReportMoney(value: string | null, currency: string | null): string {
  const amount = formatMoney(value);
  if (!value || !currency) return amount;
  return currency === 'CNY' ? `${amount}元` : `${amount} ${currency}`;
}

export function displayTime(value: string | null): string {
  return value?.replace('T', ' ') || '—';
}

/** The day of a time that proves no more. A midnight without an offset proves the day alone: the original writes only a
 *  date, or its clock was not read or is no clock of the payment (time_precision.day_only). */
function provedDay(value: string | null | undefined): string | undefined {
  return /^(\d{4}-\d{2}-\d{2})[ T]00:00(?::00(?:\.0+)?)?$/.exec(value ?? '')?.[1];
}

/** The time of one payment. Its own midnight stands where the original writes it (time_precision.written_midnights). */
export function displayTradeTime(row: { trade_time?: string | null; trade_time_utc?: string | null; written_midnights?: string[] }): string {
  const day = row.trade_time_utc ? undefined : provedDay(row.trade_time);
  return day && !row.written_midnights?.includes(day) ? `${day} 时刻未证` : displayTime(row.trade_time ?? null);
}

/** The first or the last time of several payments: the day alone where no more is proved. */
export function displayTimeBound(value: string | null | undefined): string {
  return provedDay(value) ?? displayTime(value ?? null);
}

/** Operational timestamps that carry UTC explicitly are shown in this computer's time zone, to the second.
 *  A legacy time without a zone is left as written. */
export function displayOperationalTime(value: string | null): string {
  if (!value) return '—';
  const at = /(Z|\+00:00)$/.test(value) ? new Date(value) : null;
  if (!at || Number.isNaN(at.getTime())) return value.replace('T', ' ').slice(0, 19);
  const two = (part: number) => String(part).padStart(2, '0');
  return `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())} ${two(at.getHours())}:${two(at.getMinutes())}:${two(at.getSeconds())}`;
}

export function formatFileSize(bytes: number | undefined): string {
  if (bytes === undefined) return '—';
  if (bytes < 1024) return `${bytes.toLocaleString('zh-CN')} B`;
  const unit = bytes < 1024 * 1024 ? 'KB' : 'MB';
  const scale = unit === 'KB' ? 1024 : 1024 * 1024;
  return `${(bytes / scale).toLocaleString('zh-CN', { maximumFractionDigits: 1 })} ${unit}`;
}

export function formatImportDuration(milliseconds: number | undefined): string {
  if (milliseconds === undefined) return '—';
  const rounded = Math.round(milliseconds);
  if (!rounded) return '<1 ms';
  if (rounded < 1000) return `${rounded} ms`;
  return `${(milliseconds / 1000).toLocaleString('zh-CN', { maximumFractionDigits: 1 })} s`;
}
