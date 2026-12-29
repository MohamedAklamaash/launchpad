import assert from 'node:assert/strict';
import { test } from 'node:test';
import { formatAsOf, formatPerDay, formatPerMonth, parseCostEstimate, priceRegionNote, sortRunning } from './cost.ts';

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

const withApps = {
  usd_per_day: 2.28, usd_per_month: 68.4, as_of: '2026-06', basis: 'List prices.', region: 'eu-west-1', price_region: 'us-east-1',
  assumptions: ['List prices for us-east-1.'],
  items: [],
  apps: [
    { id: 'a1', name: 'web', state: 'running', usd_per_day: 0.3, usd_per_month: 9, items: [{ label: 'Compute', usd_per_day: 0.3 }], assumptions: ['0.25 vCPU and 0.5 GB memory, running 24 hours a day.'] },
    { id: 'a2', name: 'napping', state: 'sleeping', usd_per_day: 0.04, usd_per_month: 1.2, items: [], assumptions: ['Sleeping: only its disk is charged.'] },
    { id: 'bad', name: 'odd', state: 'exploding', usd_per_day: 1 },
    { name: 'no id', state: 'running', usd_per_day: 1 },
  ],
};

test('parseCostEstimate keeps per-app estimates and drops malformed ones', () => {
  const e = parseCostEstimate(withApps);
  assert.deepEqual(e?.apps?.map((a) => [a.id, a.state, a.usd_per_month]), [['a1', 'running', 9], ['a2', 'sleeping', 1.2]]);
});

test('each app inherits the dating and region of the infrastructure and keeps its own assumptions first', () => {
  const app = parseCostEstimate(withApps)?.apps?.[0];
  assert.equal(app?.as_of, '2026-06');
  assert.equal(app?.price_region, 'us-east-1');
  assert.deepEqual(app?.assumptions, ['0.25 vCPU and 0.5 GB memory, running 24 hours a day.', 'List prices for us-east-1.']);
});

test('estimates from older deployments carry no apps or assumptions', () => {
  const e = parseCostEstimate({ usd_per_day: 1.98, usd_per_month: 59.4 });
  assert.equal(e?.apps, undefined);
  assert.equal(e?.assumptions, undefined);
});

test('priceRegionNote names the price region and flags a different infrastructure region', () => {
  assert.equal(priceRegionNote({ region: 'us-east-1', price_region: 'us-east-1' }), 'Prices for us-east-1');
  assert.equal(priceRegionNote({ region: 'eu-west-1', price_region: 'us-east-1' }), 'Prices for us-east-1; yours is eu-west-1');
  assert.equal(priceRegionNote({ price_region: 'us-east-1' }), 'Prices for us-east-1');
  assert.equal(priceRegionNote({ region: 'x' }), undefined);
});
