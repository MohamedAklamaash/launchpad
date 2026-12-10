const UNAVAILABLE_REASONS: Record<string, string> = {
  eks_container_insights_pending: "Container Insights hasn't reported data for this app yet, it can take a few minutes after deploy.",
};

export function unavailableMessage(code: string): string {
  return UNAVAILABLE_REASONS[code] ?? `Metrics unavailable (${code}).`;
}

export interface MetricsError {
  kind: 'not_deployed' | 'policy' | 'unavailable' | 'not_found' | 'error';
  message: string;
  pauseAutoRefresh: boolean;
}

export function describeError(e: unknown): { error: MetricsError; deniedActions?: string[] } {
  const err = e as {
    response?: { status?: number; data?: { error?: string; code?: string; denied_actions?: string[] } };
  };
  const status = err.response?.status;
  const code = err.response?.data?.code;
  const serverMessage = err.response?.data?.error;

  if (status === 422 && code === 'policy_refresh_required') {
    return {
      error: {
        kind: 'policy',
        message: 'Launchpad needs the metrics permissions in your cloud account. Refresh its permissions.',
        pauseAutoRefresh: true,
      },
      deniedActions: err.response?.data?.denied_actions,
    };
  }
  if (status === 409) {
    return { error: { kind: 'not_deployed', message: 'Metrics appear after the first deploy.', pauseAutoRefresh: true } };
  }
  if (status === 404) {
    return { error: { kind: 'not_found', message: 'Application not found.', pauseAutoRefresh: true } };
  }
  if (status === 503) {
    return { error: { kind: 'unavailable', message: serverMessage || 'Metrics are temporarily unavailable.', pauseAutoRefresh: false } };
  }
  return { error: { kind: 'error', message: serverMessage || 'Failed to load metrics.', pauseAutoRefresh: false } };
}
