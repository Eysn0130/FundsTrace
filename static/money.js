/* Lossless legacy monetary display. Authoritative amounts arrive as decimal strings. */
(function (root) {
  'use strict';
  function cents(value) {
    // Safe integers support old count-free fixtures; floats must never be accepted as money.
    if (typeof value === 'number' && !Number.isSafeInteger(value)) throw new TypeError('Money must be a decimal string');
    const match = /^([+-]?)(\d+)(?:\.(\d{1,2}))?$/.exec(String(value));
    if (!match) throw new TypeError('Invalid money value');
    const result = BigInt(match[2]) * 100n + BigInt((match[3] || '').padEnd(2, '0'));
    return match[1] === '-' ? -result : result;
  }
  function format(value, missing = '—') {
    if (value == null || value === '') return missing;
    if (typeof value === 'number' && Number.isSafeInteger(value)) value = String(value);
    const match = typeof value === 'string' && /^([+-]?)(\d+)(?:\.(\d{1,2}))?$/.exec(value);
    if (!match) return '金额格式错误';
    const whole = match[2].replace(/^0+(?=\d)/, '');
    const fraction = (match[3] || '').padEnd(2, '0');
    const sign = match[1] === '-' && (whole !== '0' || fraction !== '00') ? '-' : '';
    return `${sign}${whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')}.${fraction}`;
  }
  function count(value) {
    const text = String(value ?? 0);
    return /^-?\d+$/.test(text) ? text.replace(/\B(?=(\d{3})+(?!\d))/g, ',') : '—';
  }
  function currency(value, code = 'CNY') {
    const normalized = code == null ? '' : String(code);
    // An amount no record states is unknown, not zero and not absent.
    if (value == null || value === '') return `${normalized || '未标注币种'} 金额待定`;
    const prefix = normalized === 'CNY' ? '¥' : normalized ? normalized + ' ' : '未标注币种 ';
    return `${prefix}${format(value)}`;
  }
  function totals(rows, fallback = null, code = 'CNY') {
    if (Array.isArray(rows) && rows.length) return rows.map(row => currency(row.amount, row.currency)).join('\n');
    return fallback == null ? '—' : currency(fallback, code);
  }
  root.FundsMoney = Object.freeze({ cents, format, count, currency, totals });

  /* A payment's time, or the first or last of several, as every page writes it. A midnight without an offset proves
   * the day alone (time_precision.day_only): the original writes only a date, or its clock was not read. Of the days
   * `written_midnights` the original writes the midnight itself (time_precision.written_midnights). */
  function day(row, field = 'trade_time') {
    const bare = row?.trade_time_utc ? null : /^(\d{4}-\d{2}-\d{2})[ T]00:00(?::00(?:\.0+)?)?$/.exec(row?.[field] || '')?.[1];
    return bare && !row.written_midnights?.includes(bare) ? bare : null;
  }
  function text(row, field = 'trade_time') {
    return day(row, field) ?? String(row?.[field] || '').replace('T', ' ');
  }
  /** From the first to the last. A clock alone stands behind the dash only where both ends of one day have one. */
  function span(row, first, last) {
    const from = text(row, first), to = text(row, last);
    if (!from || !to || from === to) return from || to;
    return `${from} — ${from.length > 10 && to.length > 10 && from.slice(0, 10) === to.slice(0, 10) ? to.slice(11) : to}`;
  }
  /** The time one side of a hop check compared: `name` is credit or debit. A day compared alone says so, unless the
   * original writes its midnight out (analytics.show_check_midnights). */
  function compared(check, name) {
    return `${check[`${name}_time`] || '未确定'}${check[`${name}_written_midnight`] ? ' 00:00:00' : check[`${name}_time_precision`] === 'date' ? '（仅日期）' : ''}`;
  }
  root.FundsTime = Object.freeze({ day, text, span, compared });
})(typeof globalThis === 'undefined' ? self : globalThis);
