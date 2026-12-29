import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { runInNewContext } from 'node:vm';
import { displayOperationalTime, displayTime, displayTimeBound, displayTradeTime, formatMoney } from './format';

const legacyMoneySource = readFileSync(resolve(process.cwd(), '../static/money.js'), 'utf8');
const legacyMoney = runInNewContext(`${legacyMoneySource}\nFundsMoney;`) as {
  format(value: string | null | undefined): string;
};

describe('decimal presentation', () => {
  it.each<[string | null | undefined, string]>([
    ['9999999999999999.99', '9,999,999,999,999,999.99'],
    ['9999999999999999.98', '9,999,999,999,999,999.98'],
    ['-123.45', '-123.45'],
    ['-0.01', '-0.01'],
    ['0.00', '0.00'],
    ['0', '0.00'],
    ['1.2', '1.20'],
    ['1234567', '1,234,567.00'],
    ['+0000123.40', '123.40'],
    ['-0.00', '0.00'],
    [null, '—'],
    [undefined, '—'],
    ['', '—'],
    ['NaN', '金额格式错误'],
    ['Infinity', '金额格式错误'],
    ['0.001', '金额格式错误'],
    ['1.000', '金额格式错误'],
    ['1e3', '金额格式错误'],
    [' 1.00', '金额格式错误'],
    ['1,000.00', '金额格式错误'],
    ['12junk34', '金额格式错误'],
  ])('uses the same lossless legacy and React display for %s', (value, expected) => {
    expect(legacyMoney.format(value)).toBe(expected);
    expect(formatMoney(value)).toBe(expected);
  });
});

describe('timestamp presentation', () => {
  it('shows UTC operational timestamps in this computer\'s time zone, to the second', () => {
    const zone = process.env.TZ;
    try {
      process.env.TZ = 'Asia/Shanghai';
      expect(displayOperationalTime('2026-10-15T04:30:00Z')).toBe('2026-10-15 12:30:00');
      expect(displayOperationalTime('2026-10-15T04:30:00.123456Z')).toBe('2026-10-15 12:30:00');
      expect(displayOperationalTime('2026-11-14T19:10:00.123456+00:00')).toBe('2026-11-15 03:10:00');
      process.env.TZ = 'America/New_York';
      expect(displayOperationalTime('2026-10-15T04:30:00Z')).toBe('2026-10-15 00:30:00');
    } finally { if (zone === undefined) delete process.env.TZ; else process.env.TZ = zone; }
  });

  it('does not assign a timezone to legacy naive times or change transaction presentation', () => {
    expect(displayOperationalTime('2026-10-14 21:30:00')).toBe('2026-10-14 21:30:00');
    expect(displayOperationalTime(null)).toBe('—');
    expect(displayTradeTime({ trade_time: '2026-01-01 00:00:00' })).toBe('2026-01-01 时刻未证');
    expect(displayTradeTime({ trade_time: '2026-01-01T00:00:00', trade_time_utc: '2025-12-31T16:00:00Z' })).toBe('2026-01-01 00:00:00');
    expect(displayTradeTime({ trade_time: '2026-01-01T00:00:01' })).toBe('2026-01-01 00:00:01');
    expect(displayTradeTime({ trade_time: null })).toBe('—');
    // The original writes this midnight beside other clocks of its column.
    expect(displayTradeTime({ trade_time: '2026-01-01 00:00:00', written_midnights: ['2026-01-01'] })).toBe('2026-01-01 00:00:00');
    expect(['2026-01-01 00:00:00', '2026-01-01 00:00:01', '2026-01-01 00:00:00Z', '2026-01-01', null, undefined].map(displayTimeBound))
      .toEqual(['2026-01-01', '2026-01-01 00:00:01', '2026-01-01 00:00:00Z', '2026-01-01', '—', '—']);
    expect(displayTime('2026-01-01T10:00:00')).toBe('2026-01-01 10:00:00');
    expect(displayTime('2026-01-01T10:00:00.123456')).toBe('2026-01-01 10:00:00.123456');
    expect(displayTime('2026-01-01T10:00:00Z')).toBe('2026-01-01 10:00:00Z');
    expect(displayTime('2026-01-01T10:00:00.123456Z')).toBe('2026-01-01 10:00:00.123456Z');
    expect(displayTime('2026-01-01T10:00:00.123456+08:00')).toBe('2026-01-01 10:00:00.123456+08:00');
  });
});
