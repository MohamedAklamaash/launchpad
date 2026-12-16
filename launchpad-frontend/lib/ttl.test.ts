import assert from 'node:assert/strict';
import { test } from 'node:test';
import { describeHours, remainingLabel } from './ttl.ts';

const NOW = Date.parse('2026-12-17T00:00:00Z');
const at = (hours: number) => new Date(NOW + hours * 3_600_000).toISOString();

test('remainingLabel', () => {
  assert.equal(remainingLabel(at(76), NOW), '3 days 4 hours');
  assert.equal(remainingLabel(at(48), NOW), '2 days');
  assert.equal(remainingLabel(at(5), NOW), '5 hours');
  assert.equal(remainingLabel(at(0.2), NOW), '12 minutes');
  assert.equal(remainingLabel(at(-1), NOW), null);
});

test('describeHours', () => {
  assert.equal(describeHours(24), '1 day');
  assert.equal(describeHours(168), '7 days');
  assert.equal(describeHours(5), '5 hours');
  assert.equal(describeHours(30), '30 hours');
});
