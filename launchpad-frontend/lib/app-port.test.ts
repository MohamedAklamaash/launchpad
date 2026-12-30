import assert from 'node:assert/strict';
import { test } from 'node:test';
import { DEFAULT_APP_PORT, isValidAppPort, portAfterInspection } from './app-port.ts';

test('ports from 1 to 65535 are valid, everything else is not', () => {
  for (const p of [1, 80, 443, 8080, 65535]) assert.equal(isValidAppPort(p), true);
  for (const p of [0, -1, 65536, 80.5, NaN]) assert.equal(isValidAppPort(p), false);
});

test('repo A (Dockerfile, port 80) then repo B (no Dockerfile) does not carry 80 over', () => {
  let port = portAfterInspection(80, false, DEFAULT_APP_PORT);
  assert.equal(port, 80);
  port = portAfterInspection(null, false, port);
  assert.equal(port, DEFAULT_APP_PORT);
});

test('a port typed for this repo survives inspection', () => {
  assert.equal(portAfterInspection(80, true, 3000), 3000);
  assert.equal(portAfterInspection(null, true, 3000), 3000);
});

test('an out-of-range detected port falls back to the default', () => {
  assert.equal(portAfterInspection(70000, false, 80), DEFAULT_APP_PORT);
});
