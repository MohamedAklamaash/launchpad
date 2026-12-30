import assert from 'node:assert/strict';
import { test } from 'node:test';
import { buildPlan, connectInfraHref, defaultAppName, isValidAppName, pickInfra, returnHref, safeReturnPath, waitingInfra } from './deploy-plan.ts';

const on = { enabled: true, languages: [{ id: 'node', label: 'Node.js' }] };
const off = { enabled: false, languages: [] };
const docker = { dockerfiles: ['Dockerfile'], dockerfile_path: 'Dockerfile', port: 8080 };
const none = { dockerfiles: [], dockerfile_path: null, port: null };

test('the app name follows the repository, lowercased and safe', () => {
  assert.equal(defaultAppName('https://github.com/acme/Hello_World.git'), 'hello-world');
  assert.equal(defaultAppName('https://gitlab.com/g/sub/My.App/'), 'my-app');
  assert.equal(defaultAppName('https://github.com/a/b', 'suggested-name'), 'suggested-name');
  assert.equal(isValidAppName(defaultAppName('https://github.com/a/' + 'x'.repeat(80))), true);
  assert.equal(defaultAppName(''), '');
});

test('a Dockerfile is built as written, wherever it is', () => {
  const plan = buildPlan(docker, on, 'auto', 'services/api/Dockerfile');
  assert.equal(plan.label, 'Dockerfile at services/api/Dockerfile');
  assert.equal(plan.deployable, true);
});

test('no Dockerfile with buildpacks on says what the preflight found and holds back what cannot run', () => {
  const ok = buildPlan({ ...none, preflight: { label: 'Node.js app', summary: 'Runs npm start.', deployable: true, fix: '' } }, on, 'auto', 'Dockerfile');
  assert.deepEqual([ok.label, ok.deployable, ok.tone], ['Node.js app', true, 'info']);
  const bad = buildPlan({ ...none, preflight: { label: 'Angular', summary: 'Needs a server.', deployable: false, fix: 'Add a Dockerfile.' } }, on, 'auto', 'Dockerfile');
  assert.deepEqual([bad.deployable, bad.tone, bad.detail], [false, 'warning', 'Needs a server. Add a Dockerfile.']);
});

test('no Dockerfile and no buildpacks warns but does not invent a fallback', () => {
  const plan = buildPlan(none, off, 'auto', 'Dockerfile');
  assert.deepEqual([plan.label, plan.tone], ['No Dockerfile found', 'warning']);
});

test('the target is the one asked for, else the one used last, else the first', () => {
  const list = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
  assert.equal(pickInfra(list, 'c', 'b')?.id, 'c');
  assert.equal(pickInfra(list, 'gone', 'b')?.id, 'b');
  assert.equal(pickInfra(list, null, 'gone')?.id, 'a');
  assert.equal(pickInfra([], null, null), undefined);
});

test('only dashboard paths are followed back', () => {
  assert.equal(safeReturnPath('/dashboard/applications/new?repo=x'), '/dashboard/applications/new?repo=x');
  for (const bad of ['https://evil.test/dashboard/', '//evil.test', '/login', '/dashboard\\..', null, '']) assert.equal(safeReturnPath(bad), null);
});

test('the infrastructure wizard link round-trips the repository and the new target', () => {
  const href = connectInfraHref('https://github.com/acme/web', 'main');
  const back = new URLSearchParams(href.split('?')[1]).get('return')!;
  assert.equal(safeReturnPath(back), back);
  const final = returnHref(back, 'infra-1');
  const params = new URLSearchParams(final.split('?')[1]);
  assert.deepEqual([final.split('?')[0], params.get('repo'), params.get('branch'), params.get('infra')], ['/dashboard/applications/new', 'https://github.com/acme/web', 'main', 'infra-1']);
});

test('an account that is not ready says what it waits for; an exited or ready one does not', () => {
  const infra = (id: string, status: string, extra = {}) => ({ id, status, ...extra });
  assert.deepEqual(waitingInfra([infra('a', 'PENDING', { is_cloud_authenticated: false })], null), { id: 'a', reason: 'run-setup' });
  assert.deepEqual(waitingInfra([infra('a', 'PENDING', { is_cloud_authenticated: true })], null), { id: 'a', reason: 'provisioning' });
  assert.deepEqual(waitingInfra([infra('a', 'ERROR'), infra('b', 'PROVISIONING')], null), { id: 'b', reason: 'provisioning' });
  assert.deepEqual(waitingInfra([infra('a', 'ERROR'), infra('b', 'PROVISIONING')], 'a'), { id: 'a', reason: 'error' });
  assert.equal(waitingInfra([infra('a', 'ACTIVE'), infra('b', 'PROVISIONING', { exited_at: '2026-01-01' })], null), null);
});

test('a repository only a Start command can fix becomes deployable once one is typed, and its warnings are kept', () => {
  const info = { ...none, preflight: { label: 'Node.js project without a server', summary: 'No start script.', deployable: false, fix: 'Set a Start command.', fixable_by: 'start_command', warnings: ['start.sh is not executable.'] } };
  assert.equal(buildPlan(info, on, 'auto', 'Dockerfile').deployable, false);
  const typed = buildPlan(info, on, 'auto', 'Dockerfile', ' ./start.sh ');
  assert.equal(typed.deployable, true);
  assert.equal(typed.detail, 'Launchpad will run your Start command.');
  assert.deepEqual(typed.warnings, ['start.sh is not executable.']);
});
