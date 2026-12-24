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
})(typeof globalThis === 'undefined' ? self : globalThis);
