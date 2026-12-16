import assert from 'node:assert/strict';
import { test } from 'node:test';
import { withScriptDownloads } from './script-downloads.ts';

const BASE = 'https://raw.githubusercontent.com/o/r/abc123/app_scripts';

test('downloads the named script to a file before running it', () => {
  assert.equal(
    withScriptDownloads('LAUNCHPAD_X=1 bash delete_k8s_service_account.sh --report-to https://h/x', BASE),
    `curl -fsSL ${BASE}/delete_k8s_service_account.sh -o delete_k8s_service_account.sh && LAUNCHPAD_X=1 bash delete_k8s_service_account.sh --report-to https://h/x`,
  );
});

test('each script once, in order of appearance', () => {
  const out = withScriptDownloads('bash delete_aws_role.sh\nbash delete_gcp_launchpad.sh && bash delete_aws_role.sh', `${BASE}/`);
  assert.equal(out.match(/curl /g)?.length, 2);
  assert.ok(out.startsWith(`curl -fsSL ${BASE}/delete_aws_role.sh -o delete_aws_role.sh && curl -fsSL ${BASE}/delete_gcp_launchpad.sh`));
  assert.ok(withScriptDownloads('bash delete_azure_launchpad.sh', BASE).includes('/delete_azure_launchpad.sh -o'));
});

test('leaves other commands, unknown scripts and checkouts alone', () => {
  assert.equal(withScriptDownloads('kubectl delete ns x', BASE), 'kubectl delete ns x');
  assert.equal(withScriptDownloads('bash delete_other.sh', BASE), 'bash delete_other.sh');
  assert.equal(withScriptDownloads('bash delete_aws_role.sh.bak', BASE), 'bash delete_aws_role.sh.bak');
  assert.equal(withScriptDownloads('bash delete_aws_role.sh', null), 'bash delete_aws_role.sh');
});

test('does not download twice when the command already does', () => {
  const cmd = 'curl -fsSL u -o delete_aws_role.sh && bash delete_aws_role.sh';
  assert.equal(withScriptDownloads(cmd, BASE), cmd);
});
