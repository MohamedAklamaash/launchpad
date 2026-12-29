import assert from 'node:assert/strict';
import { test } from 'node:test';
import { healthBadge } from './app-health.ts';
import { chartAvailability, unavailableMessage } from './metric-reasons.ts';

test('a running app gets a health badge with the server reason as its title', () => {
  const badge = healthBadge({ status: 'ACTIVE', health_state: 'unhealthy', health_reason: 'No healthy targets are serving traffic' });
  assert.deepEqual(badge, { statusKey: 'UNHEALTHY', title: 'No healthy targets are serving traffic' });
  assert.equal(healthBadge({ status: 'ACTIVE', health_state: 'degraded' })?.statusKey, 'DEGRADED');
  assert.equal(healthBadge({ status: 'ACTIVE', health_state: 'healthy' })?.statusKey, 'HEALTHY');
});

test('states the status badge already covers get no health badge', () => {
  assert.equal(healthBadge({ status: 'ACTIVE', is_sleeping: true, health_state: 'sleeping' }), null);
  assert.equal(healthBadge({ status: 'DEPLOYING', health_state: 'deploying' }), null);
  assert.equal(healthBadge({ status: 'FAILED', health_state: 'unhealthy' }), null);
  assert.equal(healthBadge({ status: 'CREATED', health_state: 'not_deployed' }), null);
});

test('an older server without health fields shows nothing rather than a guess', () => {
  assert.equal(healthBadge({ status: 'ACTIVE' }), null);
});

test('a demo infrastructure says Simulated', () => {
  const badge = healthBadge({ status: 'ACTIVE', health_state: 'healthy', health_reason: 'Running with no problems detected' }, true);
  assert.match(badge?.title ?? '', /^Simulated:/);
});

test('every unavailable code the backend emits has a plain-language reason', () => {
  for (const code of [
    'not_reported_by_provider',
    'not_reported_by_cluster',
    'needs_cloudwatch_agent',
    'no_load_balancer',
    'load_balancer_not_found',
    'target_group_not_found',
    'metrics_server_not_installed',
    'role_missing_metrics_grant',
    'eks_container_insights_pending',
  ]) {
    assert.doesNotMatch(unavailableMessage(code), /^Metrics unavailable/, code);
  }
  assert.equal(unavailableMessage('k8s-500'), 'Metrics unavailable (k8s-500).');
});

test('memory unavailable on EC2 does not hide the CPU line', () => {
  const unavailable = { memory_percent: 'needs_cloudwatch_agent' };
  const result = chartAvailability(unavailable, ['cpu_percent', 'memory_percent']);
  assert.equal(result.reason, undefined);
  assert.match(result.note ?? '', /CloudWatch agent/);
});

test('a chart whose every series is unavailable shows the reason instead of an empty plot', () => {
  const unavailable = { http_4xx: 'no_load_balancer', http_5xx: 'no_load_balancer' };
  assert.match(chartAvailability(unavailable, ['http_4xx', 'http_5xx']).reason ?? '', /no load balancer/);
  assert.deepEqual(chartAvailability({}, ['cpu_percent']), {});
});
