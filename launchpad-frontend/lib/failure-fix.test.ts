import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fixCard } from './failure-fix.ts';

test('a known failure renders its cause, numbered steps and snippet, with no report link', () => {
  const card = fixCard(
    {
      code: 'dockerfile_missing',
      reason: 'The build found no Dockerfile at the configured path.',
      next_step: 'Check the Dockerfile path.',
      steps: ['Open Settings and check the Dockerfile path.', 'Add a Dockerfile at the root.', 'Click Retry.'],
      snippet: { title: 'Dockerfile for a static site served by nginx', language: 'dockerfile', code: 'FROM nginx' },
      deployment_id: 'b-1',
    },
    'The last deploy failed',
  );
  assert.deepEqual(card, {
    code: 'dockerfile_missing',
    cause: 'The build found no Dockerfile at the configured path.',
    steps: ['Open Settings and check the Dockerfile path.', 'Add a Dockerfile at the root.', 'Click Retry.'],
    snippet: { title: 'Dockerfile for a static site served by nginx', language: 'dockerfile', code: 'FROM nginx' },
    reportHref: null,
    action: null,
    action: null,
  });
});

test('an unmatched failure keeps its three steps and a report link carrying the reference, not the raw error', () => {
  const card = fixCard(
    {
      code: 'unmatched_failure',
      reason: 'Launchpad does not recognise this failure yet. The first error line is: boom',
      next_step: 'Open the full build log.',
      steps: ['Open the full build log.', 'Retry the same commit.', 'Edit the app settings.'],
      snippet: null,
      deployment_id: 'b-42',
    },
    'The last deploy failed',
  );
  assert.equal(card.steps.length, 3);
  assert.ok(card.reportHref?.startsWith('https://github.com/MohamedAklamaash/launchpad/issues/new?'));
  const body = new URL(card.reportHref!).searchParams.get('body') ?? '';
  assert.match(body, /Reference: b-42/);
  assert.doesNotMatch(body, /boom/);
});

test('an older API answer without steps still shows its next step', () => {
  const card = fixCard({ code: 'x', reason: 'Cause.', next_step: 'Do this.' }, 'Failed');
  assert.deepEqual(card.steps, ['Do this.']);
});

test('a hint that names a setting links to its field in the edit sheet', () => {
  const card = fixCard(
    { code: 'buildpacks_no_start_entry', reason: 'No start entry.', next_step: 'Set a start command.', steps: ['Set a Start command.'], action: { label: 'Set a Start command in Advanced settings', field: 'start_command' } },
    'The last deploy failed',
  );
  assert.deepEqual(card.action, { label: 'Set a Start command in Advanced settings', href: '?edit=start_command' });
});
