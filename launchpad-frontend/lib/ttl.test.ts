import assert from 'node:assert/strict';
import { test } from 'node:test';
import { describeHours, extendedHours, MAX_TTL_HOURS, remainingLabel } from './ttl.ts';

const NOW = Date.parse('2026-12-17T00:00:00Z');
const at = (hours: number) => new Date(NOW + hours * 3_600_000).toISOString();

test('remainingLabel', () => {
  assert.equal(remainingLabel(at(76), NOW), '3 days 4 hours');
  assert.equal(remainingLabel(at(48), NOW), '2 days');
  assert.equal(remainingLabel(at(5), NOW), '5 hours');
  assert.equal(remainingLabel(at(0.2), NOW), '12 minutes');
  assert.equal(remainingLabel(at(-1), NOW), null);
});

test('extendedHours adds to what is left and caps at the maximum', () => {
  assert.equal(extendedHours(at(10), 24, NOW), 34);
  assert.equal(extendedHours(at(10.2), 24, NOW), 35);
  assert.equal(extendedHours(at(-5), 24, NOW), 24);
  assert.equal(extendedHours(null, 168, NOW), 168);
  assert.equal(extendedHours(at(700), 168, NOW), MAX_TTL_HOURS);
});

test('describeHours', () => {
  assert.equal(describeHours(24), '1 day');
  assert.equal(describeHours(168), '7 days');
  assert.equal(describeHours(5), '5 hours');
  assert.equal(describeHours(30), '30 hours');
});
