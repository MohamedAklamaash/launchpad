import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  attribution,
  blockedTitle,
  createButtonLabel,
  describeFixError,
  lineNumber,
  modeChangeText,
  reconnectLabel,
  redeployText,
  relevantFixes,
} from './fix-proposals.ts';
import type { FixAccess, FixFileDiff, FixProposal } from '../types/fix-proposals.ts';

const proposal = (id: string, over: Partial<FixProposal> = {}): FixProposal => ({
  id,
  title: 'Add a start script to package.json',
  explanation: 'why',
  addresses: [],
  resolves_refusal: false,
  files: [],
  ...over,
});

const access = (over: Partial<FixAccess> = {}): FixAccess => ({ can_write: true, identity: 'alice', reason: '', message: '', reconnect: '', ...over });

test('a failure card offers the fixes that name its code and the ones that resolve a refusal', () => {
  const start = proposal('node-start-script', { addresses: ['buildpacks_no_start_entry'] });
  const pin = proposal('node-version-pin', { addresses: ['preflight_refusal'], resolves_refusal: true });
  const ignore = proposal('dockerignore', { addresses: ['docker_build_step_failed', 'recommended'] });
  const all = [start, pin, ignore];

  assert.deepEqual(relevantFixes(all, { code: 'buildpacks_no_start_entry', failed: true }).map((p) => p.id), ['node-start-script', 'node-version-pin']);
  assert.deepEqual(relevantFixes(all, { code: 'docker_build_step_failed' }).map((p) => p.id), ['dockerignore']);
  assert.deepEqual(relevantFixes(all, { code: 'unmatched_failure' }), []);
});

test('the wizard offers only fixes for a refusal, or the one a missing Dockerfile names', () => {
  const nginx = proposal('static-site-dockerfile', { addresses: ['dockerfile_missing'] });
  const pin = proposal('python-version-pin', { resolves_refusal: true });
  const ignore = proposal('dockerignore', { addresses: ['recommended'] });
  assert.deepEqual(relevantFixes([nginx, pin, ignore], { refused: true }).map((p) => p.id), ['python-version-pin']);
  assert.deepEqual(relevantFixes([nginx, pin, ignore], { code: 'dockerfile_missing' }).map((p) => p.id), ['static-site-dockerfile']);
});

test('the button says what it does, with the provider noun, and names the fix when there are several', () => {
  const fix = proposal('x');
  assert.equal(createButtonLabel('pull request', fix, false), 'Create a pull request with this fix');
  assert.equal(createButtonLabel('merge request', fix, false), 'Create a merge request with this fix');
  assert.equal(createButtonLabel('pull request', fix, true), 'Create a pull request to add a start script to package.json');
});

test('a mode-only file says which bits change and that the text does not', () => {
  const file: FixFileDiff = { path: 'start.sh', status: 'mode', mode: '100755', previous_mode: '100644', lines: [] };
  assert.equal(modeChangeText(file), 'Mode 100644 to 100755: marked executable');
  assert.equal(modeChangeText({ ...file, status: 'modified' }), null);
});

test('the commit is attributed to the connected account as the provider reports it', () => {
  assert.match(attribution({ provider_label: 'GitHub', access: access() }), /^alice on GitHub/);
  assert.match(attribution({ provider_label: 'GitLab', access: null }), /GitLab/);
});

test('a token that cannot write is named, and reconnecting is offered only where it can help', () => {
  assert.equal(blockedTitle(access({ reason: 'fix_write_scope_missing' })), 'The connected sign-in cannot write to this repository');
  assert.equal(blockedTitle(access({ reason: 'something_new' })), 'Launchpad cannot open this for you');
  assert.equal(reconnectLabel(access({ reconnect: 'oauth' })), 'Reconnect with write access');
  assert.equal(reconnectLabel(access({ reconnect: 'token' })), 'Reconnect with a token that can write');
  assert.equal(reconnectLabel(access({ reconnect: '' })), null);
});

test('the success text says whether merging redeploys', () => {
  assert.match(redeployText('auto_deploy', 'pull request'), /We will redeploy when you merge it/);
  assert.match(redeployText('manual_redeploy', 'merge request'), /click Redeploy/);
  assert.match(redeployText(undefined, 'pull request'), /deploy the application again/);
});

test('an API error keeps its code, its message, the access verdict and the hint with steps', () => {
  const hint = { code: 'fix_no_push_access', reason: 'r', next_step: 'n', steps: ['a'], snippet: null };
  const error = describeFixError({ response: { data: { error: 'refused', code: 'fix_no_push_access', access: access({ can_write: false }), failure_hint: hint } } });
  assert.equal(error.code, 'fix_no_push_access');
  assert.equal(error.message, 'refused');
  assert.equal(error.access?.can_write, false);
  assert.deepEqual(error.hint, hint);
  assert.equal(describeFixError(new Error('offline')).code, 'unknown');
});

test('removed lines show their old number and everything else its new one', () => {
  assert.equal(lineNumber({ type: 'del', old_no: 4, new_no: null }), 4);
  assert.equal(lineNumber({ type: 'add', old_no: null, new_no: 7 }), 7);
  assert.equal(lineNumber({ type: 'hunk', old_no: null, new_no: null }), null);
});
