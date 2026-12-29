import assert from 'node:assert/strict';
import { test } from 'node:test';
import { DEFAULT_JOB_FIELDS, formatDuration, formatRunTime, jobFieldsValid, jobPayload, kindAvailable, kindOptions, loadPreview, runStatusLabel, runsView } from './jobs.ts';

const f = (over = {}) => ({ ...DEFAULT_JOB_FIELDS, ...over });

test('web sends no job fields', () => {
  assert.deepEqual(jobPayload(f()), {});
});

test('worker sends kind and the trimmed command only', () => {
  assert.deepEqual(jobPayload(f({ kind: 'worker', start_command: ' node worker.js ' })), { kind: 'worker', start_command: 'node worker.js' });
  assert.deepEqual(jobPayload(f({ kind: 'worker' })), { kind: 'worker' });
});

test('cron sends the schedule and limits', () => {
  assert.deepEqual(jobPayload(f({ kind: 'cron', schedule: ' 0 3 * * * ', start_command: 'npm run job' })), {
    kind: 'cron', start_command: 'npm run job', schedule: '0 3 * * *', timezone: 'UTC',
    concurrency_policy: 'forbid', timeout_seconds: 3600, retries: 0,
  });
});

test('cron is invalid until the preview is valid and limits are in range', () => {
  assert.equal(jobFieldsValid(f({ kind: 'cron' }), false), false);
  assert.equal(jobFieldsValid(f({ kind: 'cron' }), true), true);
  assert.equal(jobFieldsValid(f({ kind: 'cron', timeout_seconds: 10 }), true), false);
  assert.equal(jobFieldsValid(f({ kind: 'cron', retries: 6 }), true), false);
  assert.equal(jobFieldsValid(f({ kind: 'worker' }), false), true);
});

test('web is always available, other kinds need the compute to list them', () => {
  assert.equal(kindAvailable('web', []), true);
  assert.equal(kindAvailable('cron', ['web']), false);
  assert.equal(kindAvailable('cron', ['web', 'cron']), true);
});

test('kind chooser is hidden when background jobs are off', () => {
  assert.deepEqual(kindOptions(false, ['web', 'worker', 'cron']), []);
});

test('kinds a target lacks are disabled with the honest reason', () => {
  const options = kindOptions(true, ['web', 'worker']);
  assert.deepEqual(options.map((o) => [o.id, o.disabled]), [['web', false], ['worker', false], ['cron', true]]);
  assert.equal(options[2].disabledReason, 'Not available on this target yet');
  assert.equal(options[0].disabledReason, undefined);
});

test('preview: valid, invalid, empty and unreachable', async () => {
  const calls: string[][] = [];
  const ok = async (s: string, tz: string) => {
    calls.push([s, tz]);
    return { valid: true, error: null, description: 'every day at 03:00 UTC', next_runs: ['a', 'b', 'c'] };
  };
  assert.deepEqual(await loadPreview(ok, ' 0 3 * * * ', ''), { state: 'valid', description: 'every day at 03:00 UTC', nextRuns: ['a', 'b', 'c'] });
  assert.deepEqual(calls, [['0 3 * * *', 'UTC']]);
  const bad = async () => ({ valid: false, error: 'minute must be 0 to 59', description: null, next_runs: [] });
  assert.deepEqual(await loadPreview(bad, '99 * * * *', 'UTC'), { state: 'invalid', message: 'minute must be 0 to 59' });
  assert.equal((await loadPreview(ok, '  ', 'UTC')).state, 'invalid');
  const down = async () => { throw new Error('network'); };
  assert.equal((await loadPreview(down, '* * * * *', 'UTC')).state, 'unavailable');
});

test('runs view: unsupported note, empty, rows', () => {
  assert.deepEqual(runsView({ supported: false, runs: [], note: 'see logs' }), { state: 'unsupported', note: 'see logs' });
  assert.equal(runsView({ supported: false, runs: [], note: null }).state, 'unsupported');
  assert.deepEqual(runsView({ supported: true, runs: [], note: null }), { state: 'empty' });
  const run = { started_at: '2026-12-30T03:00:00Z', finished_at: null, duration_seconds: null, exit_code: null, status: 'running' as const };
  assert.deepEqual(runsView({ supported: true, runs: [run], note: null }), { state: 'rows', runs: [run] });
});

test('durations, times and statuses read plainly', () => {
  assert.equal(formatDuration(null), '-');
  assert.equal(formatDuration(42), '42s');
  assert.equal(formatDuration(125), '2m 5s');
  assert.equal(formatDuration(3600), '1h');
  assert.match(formatRunTime('2026-12-30T03:00:00Z', 'UTC'), /30 Dec 2026,? 03:00/);
  assert.equal(formatRunTime('2026-12-30T03:00:00Z', 'Not/AZone'), formatRunTime('2026-12-30T03:00:00Z', 'UTC'));
  assert.equal(runStatusLabel('failed', 2), 'Failed (exit 2)');
  assert.equal(runStatusLabel('running', null), 'Running');
});
