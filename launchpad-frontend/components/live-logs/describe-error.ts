import { LogError } from './types';

const ACCESS_DENIED_CODES = new Set(['AccessDenied', 'AccessDeniedException', 'UnauthorizedOperation', 'Forbidden']);

export function describeError(e: unknown): LogError {
  const err = e as {
    response?: { status?: number; data?: { error?: string; code?: string }; headers?: Record<string, string> };
  };
  const status = err.response?.status ?? null;
  const serverMessage = err.response?.data?.error;
  const code = err.response?.data?.code;

  if (status === 422 && code === 'policy_refresh_required') {
    return { status, message: 'Launchpad needs the logs permissions in your cloud account. Refresh its permissions.', policyRefresh: true };
  }
  if (status === 502 && code && ACCESS_DENIED_CODES.has(code)) {
    return { status, message: 'Launchpad is missing a permission it needs to read logs in your cloud account.', policyRefresh: true };
  }

  switch (status) {
    case 400:
      return { status, message: serverMessage || 'Invalid request parameters.' };
    case 403:
      return { status, message: 'Only the infrastructure owner can view runtime logs.' };
    case 404:
      return { status, message: 'Application not found.' };
    case 409:
      return { status, message: 'Application is not deployed yet.' };
    case 429: {
      const retryAfter = err.response?.headers?.['retry-after'];
      const seconds = retryAfter ? parseInt(retryAfter, 10) : NaN;
      return {
        status,
        message: Number.isFinite(seconds) ? `Too many requests. Retrying in ${seconds}s.` : 'Too many requests. Retrying shortly.',
        retryAfterSeconds: Number.isFinite(seconds) ? seconds : undefined,
      };
    }
    case 502:
    case 503:
      return { status, message: 'Log service is temporarily unavailable. Try again shortly.' };
    default:
      return { status, message: serverMessage || 'Failed to load logs.' };
  }
}
