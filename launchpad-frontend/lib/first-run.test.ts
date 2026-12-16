import assert from 'node:assert/strict';
import { test } from 'node:test';
import { firstRunStep, type FirstRunInput } from './first-run.ts';

const infra = (over: Partial<FirstRunInput['infrastructures'][number]> = {}) => ({
  id: 'i1', name: 'production', status: 'ACTIVE' as const, is_cloud_authenticated: true, compute_type: 'ecs_fargate' as const, ...over,
});
const app = (over: Partial<NonNullable<FirstRunInput['apps']>[number]> = {}) => ({
  id: 'a1', name: 'api', status: 'ACTIVE' as const, is_sleeping: false, infrastructure_id: 'i1', deployment_url: 'https://x.cloudfront.net', host_url: null, ...over,
});
const base: FirstRunInput = {
  infrastructures: [], apps: null, canCreateInfra: true, canDeploy: true,
  membersHref: '/dashboard/organizations/o1/members', provisionMinutes: (c) => (c === 'ecs_fargate' ? '5 to 10' : undefined),
};
const states = (s: ReturnType<typeof firstRunStep>) => s?.stages.map((x) => x.state).join(',');

test('no infrastructure: connect, unless the role cannot', () => {
  const s = firstRunStep(base);
  assert.equal(s?.key, 'connect');
  assert.equal(states(s), 'current,pending,pending,pending,pending');
  assert.equal(firstRunStep({ ...base, canCreateInfra: false }), null);
});

test('pending onboarding beats everything else', () => {
  const s = firstRunStep({ ...base, infrastructures: [infra({ status: 'ERROR' }), infra({ id: 'i2', name: 'edge', status: 'PENDING', is_cloud_authenticated: false })] });
  assert.equal(s?.key, 'run-script');
  assert.equal(s?.href, '/dashboard/infrastructures/i2');
  assert.equal(states(s), 'done,current,pending,pending,pending');
});

test('failed provisioning before provisioning in progress, marked at the stage it failed', () => {
  const s = firstRunStep({ ...base, infrastructures: [infra({ status: 'PROVISIONING' }), infra({ id: 'i2', status: 'ERROR' })] });
  assert.equal(s?.key, 'fix-infra');
  assert.equal(states(s), 'done,done,error,pending,pending');
  const early = firstRunStep({ ...base, infrastructures: [infra({ status: 'ERROR', is_cloud_authenticated: false })] });
  assert.equal(states(early), 'done,error,pending,pending,pending');
});

test('a failed infrastructure does not block the journey once another one is active', () => {
  assert.equal(firstRunStep({ ...base, infrastructures: [infra(), infra({ id: 'i2', status: 'ERROR' })], apps: [] })?.key, 'deploy');
});

test('provisioning carries the registry ETA and is skipped once another infra is active', () => {
  const s = firstRunStep({ ...base, infrastructures: [infra({ status: 'PROVISIONING' })] });
  assert.equal(s?.key, 'provisioning');
  assert.equal(s?.etaText, 'Usually 5 to 10 minutes');
  assert.equal(firstRunStep({ ...base, infrastructures: [infra({ status: 'PENDING' })] })?.key, 'provisioning');
  assert.equal(firstRunStep({ ...base, infrastructures: [infra({ status: 'PROVISIONING', compute_type: 'eks' })] })?.etaText, undefined);
  assert.notEqual(firstRunStep({ ...base, infrastructures: [infra(), infra({ id: 'i2', status: 'PROVISIONING' })], apps: [] })?.key, 'provisioning');
});

test('apps unknown yet: nothing, rather than a wrong step', () => {
  assert.equal(firstRunStep({ ...base, infrastructures: [infra()], apps: null }), null);
});

test('active infra and no apps: deploy into that infra, unless the role cannot', () => {
  const s = firstRunStep({ ...base, infrastructures: [infra()], apps: [] });
  assert.equal(s?.key, 'deploy');
  assert.equal(s?.href, '/dashboard/applications/new?infra=i1');
  assert.equal(states(s), 'done,done,done,current,pending');
  assert.equal(firstRunStep({ ...base, infrastructures: [infra()], apps: [], canDeploy: false }), null);
});

test('building, then failed, when nothing is live', () => {
  assert.equal(firstRunStep({ ...base, infrastructures: [infra()], apps: [app({ status: 'FAILED' }), app({ id: 'a2', status: 'BUILDING' })] })?.key, 'building');
  const failed = firstRunStep({ ...base, infrastructures: [infra()], apps: [app({ status: 'FAILED' })] });
  assert.equal(failed?.key, 'fix-app');
  assert.equal(states(failed), 'done,done,done,error,pending');
});

test('one live app: the final step, with the follow-ups, until dismissed', () => {
  const s = firstRunStep({ ...base, infrastructures: [infra()], apps: [app()] });
  assert.equal(s?.key, 'live');
  assert.equal(states(s), 'done,done,done,done,done');
  assert.deepEqual(s?.also?.map((a) => a.label), ['Deploy on every push', 'Invite a teammate']);
  assert.equal(firstRunStep({ ...base, infrastructures: [infra()], apps: [app()], membersHref: undefined })?.also?.length, 1);
  assert.equal(firstRunStep({ ...base, infrastructures: [infra()], apps: [app()], dismissed: true }), null);
});

test('a second app beside a live one ends the first run; a sleeping app is not live', () => {
  assert.equal(firstRunStep({ ...base, infrastructures: [infra()], apps: [app(), app({ id: 'a2', status: 'BUILDING' })] }), null);
  assert.equal(firstRunStep({ ...base, infrastructures: [infra()], apps: [app({ is_sleeping: true })] }), null);
});
