import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  missingDockerfileFallsBack,
  normalizeBuildpacks,
  strategyHint,
  strategyOptions,
  usesDockerfilePath,
} from './build-strategy.ts';

const on = normalizeBuildpacks({
  enabled: true,
  languages: [{ id: 'node', label: 'Node.js' }, { id: 'python', label: 'Python' }, { id: 'go', label: 'Go' }],
});

test('buildpacks are off unless the platform says enabled: true with a language list', () => {
  const offs = [undefined, null, {}, 'yes', { enabled: 'true', languages: [] }, { enabled: true }, { enabled: false, languages: [{ id: 'a', label: 'A' }] }];
  for (const raw of offs) {
    const capability = normalizeBuildpacks(raw);
    assert.equal(capability.enabled, false);
    assert.deepEqual(strategyOptions(capability), []);
  }
});

test('the choices are Dockerfile versus buildpacks only when the capability is on', () => {
  assert.deepEqual(strategyOptions(on).map((o) => o.value), ['auto', 'dockerfile', 'buildpacks']);
  assert.ok(strategyOptions(on).some((o) => o.label === 'Buildpacks (no Dockerfile needed)'));
});

test('malformed language entries are dropped, the rest kept', () => {
  const capability = normalizeBuildpacks({ enabled: true, languages: [{ id: 'node', label: 'Node.js' }, { id: 3 }, null] });
  assert.deepEqual(capability.languages, [{ id: 'node', label: 'Node.js' }]);
});

test('the hint names the supported languages', () => {
  assert.match(strategyHint(on, 'auto'), /Node\.js, Python, Go/);
  assert.match(strategyHint(on, 'buildpacks'), /Node\.js, Python, Go/);
  assert.doesNotMatch(strategyHint(on, 'dockerfile'), /Node\.js/);
});

test('a missing Dockerfile is only a dead end when buildpacks cannot take over', () => {
  assert.equal(missingDockerfileFallsBack(on, 'auto'), true);
  assert.equal(missingDockerfileFallsBack(on, 'buildpacks'), true);
  assert.equal(missingDockerfileFallsBack(on, 'dockerfile'), false);
  assert.equal(missingDockerfileFallsBack(normalizeBuildpacks(null), 'auto'), false);
});

test('the Dockerfile path field is hidden only for an explicit buildpacks choice', () => {
  assert.equal(usesDockerfilePath(on, 'buildpacks'), false);
  assert.equal(usesDockerfilePath(on, 'auto'), true);
  assert.equal(usesDockerfilePath(normalizeBuildpacks(null), 'buildpacks'), true);
});
