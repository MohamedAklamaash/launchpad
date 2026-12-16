import assert from 'node:assert/strict';
import { test } from 'node:test';
import { formatAsOf, formatPerDay, formatPerMonth, parseCostEstimate, sortRunning } from './cost.ts';

test('parseCostEstimate tolerates absent fields', () => {
  assert.equal(parseCostEstimate(undefined), undefined);
  assert.equal(parseCostEstimate({ items: [] }), undefined);
  assert.deepEqual(parseCostEstimate({ usd_per_day: 2 }), { items: [], usd_per_day: 2, usd_per_month: 60, as_of: undefined, basis: undefined });
});

test('parseCostEstimate keeps well-formed items only', () => {
  const e = parseCostEstimate({ usd_per_day: 3, usd_per_month: 90, as_of: '2026-12-01', items: [{ label: 'NAT', usd_per_day: 1.2 }, { label: 5 }, null] });
  assert.deepEqual(e?.items, [{ label: 'NAT', usd_per_day: 1.2 }]);
  assert.equal(e?.as_of, '2026-12-01');
});

test('money formatting', () => {
  assert.equal(formatPerDay(1.5), '$1.50/day');
  assert.equal(formatPerMonth(45), '$45.00/month');
  assert.equal(formatPerMonth(1234.5), '$1,235/month');
});

test('formatAsOf', () => {
  assert.equal(formatAsOf('2026-12-17'), 'Dec 17, 2026');
  assert.equal(formatAsOf('not a date'), 'not a date');
});

test('sortRunning puts real ones first, dearest first', () => {
  const row = (name: string, usd_per_day: number, simulated = false) => ({ infrastructure_id: name, name, provider: 'aws', compute_type: 'x', simulated, usd_per_day });
  assert.deepEqual(sortRunning([row('demo', 9, true), row('a', 1), row('b', 5)]).map((r) => r.name), ['b', 'a', 'demo']);
});
