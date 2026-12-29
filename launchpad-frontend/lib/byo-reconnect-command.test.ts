import assert from 'node:assert/strict';
import { test } from 'node:test';
import { recordedSettings } from './providers/byo-reconnect-env.ts';

const fresh = { provider_identity: null };
const connected = {
  provider_identity: {
    server: 'https://77.114.72.142:8443', namespace: 'launchpad', service_account: 'launchpad-deployer',
    ingress_class: 'traefik', ingress_namespace: 'kube-system', connect_mode: 'direct' as const, registry_insecure: false,
    exposure: 'ingress' as const, cluster_uid: '5b0c6e1a-6d4e-4b8f-9a0e-1f2e3d4c5b6a',
    registry: '123456789012.dkr.ecr.us-east-2.amazonaws.com/lp', discovery_scope: 'cluster' as const,
  },
};

test('before onboarding nothing is recorded, so the script detects or defaults every setting', () => {
  assert.deepEqual(recordedSettings(fresh, 'direct'), []);
  assert.deepEqual(recordedSettings({ provider_identity: { namespace: 'x' } }, 'direct'), [], 'no cluster_uid means not connected yet');
});

test('a reconnect command carries every recorded setting so re-running it changes nothing by accident', () => {
  const lines = recordedSettings(connected, 'direct');
  for (const expected of [
    'export LAUNCHPAD_API_SERVER=https://77.114.72.142:8443',
    'export LAUNCHPAD_NAMESPACE=launchpad',
    'export LAUNCHPAD_EXPOSURE=ingress',
    'export LAUNCHPAD_INGRESS_CLASS=traefik',
    'export LAUNCHPAD_INGRESS_NAMESPACE=kube-system',
    'export LAUNCHPAD_DISCOVERY=1',
    'export LAUNCHPAD_REGISTRY=123456789012.dkr.ecr.us-east-2.amazonaws.com/lp',
  ]) {
    assert.ok(lines.includes(expected), `${expected} missing from:\n${lines.join('\n')}`);
  }
  assert.ok(!lines.some((l) => l.startsWith('export LAUNCHPAD_REGISTRY_INSECURE=')), 'false flags are not rendered');
  assert.ok(!lines.some((l) => l.startsWith('export LAUNCHPAD_BASE_DOMAIN=')), 'unset values are not rendered');
});

test('switching a reconnect to agent mode drops the API server address (the agent dials out)', () => {
  const lines = recordedSettings(connected, 'agent');
  assert.ok(!lines.some((l) => l.startsWith('export LAUNCHPAD_API_SERVER=')));
  assert.ok(lines.includes('export LAUNCHPAD_INGRESS_NAMESPACE=kube-system'));
});
