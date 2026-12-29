const REASONS: Record<string, string> = {
  eks_container_insights_pending: "Container Insights hasn't reported data for this app yet, it can take a few minutes after deploy.",
  not_reported_by_provider: 'Not available yet for this provider.',
  not_reported_by_cluster: 'Not available yet for this cluster: request metrics need an ingress controller that reports them.',
  needs_cloudwatch_agent: "Memory isn't reported by EC2 unless the CloudWatch agent runs on the instance, so Launchpad leaves it out.",
  no_load_balancer: 'This target has no load balancer, so there are no request or health-target metrics.',
  scheduled_job: 'A cron job runs only on its schedule, so it has no always-on charts. See Recent runs and the logs.',
  load_balancer_not_found: "Launchpad couldn't find this app's load balancer.",
  target_group_not_found: "Launchpad couldn't find this app's load balancer target group.",
  metrics_server_not_installed: "metrics-server isn't installed on this cluster, so CPU and memory can't be read.",
  role_missing_metrics_grant: "Launchpad's cluster access can't read pod metrics yet. Reconnect the cluster to refresh its permissions.",
};

export function unavailableMessage(code: string): string {
  return REASONS[code] ?? `Metrics unavailable (${code}).`;
}

export interface ChartAvailability {
  reason?: string;
  note?: string;
}

export function chartAvailability(unavailable: Record<string, string | undefined>, keys: string[]): ChartAvailability {
  const reasons = keys.map((key) => unavailable[key]).filter((code): code is string => Boolean(code));
  if (reasons.length === 0) return {};
  if (reasons.length === keys.length) return { reason: unavailableMessage(reasons[0]) };
  return { note: unavailableMessage(reasons[0]) };
}
