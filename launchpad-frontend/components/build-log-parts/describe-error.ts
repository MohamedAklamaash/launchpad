import { LogError } from './types';

export function describeError(e: unknown): LogError {
  const err = e as { response?: { status?: number; data?: { error?: string; code?: string }; headers?: Record<string, string> } };
  const resp = err.response;
  const status = resp?.status ?? null;
  const code = resp?.data?.code;

  switch (status) {
    case 403:
      return { status, message: 'Only the infrastructure owner can view build logs.' };
    case 404:
      return { status, message: 'No build logs available.' };
    case 409:
      return {
        status,
        message: code === 'legacy_build'
          ? 'This deployment used the pre-platform build path, no build logs are available.'
          : (resp?.data?.error || 'Build logs are not available for this deployment.'),
      };
    case 429: {
      const retryAfter = resp?.headers?.['retry-after'];
      const seconds = retryAfter ? parseInt(retryAfter, 10) : NaN;
      return {
        status,
        message: Number.isFinite(seconds) ? `Too many requests. Retrying in ${seconds}s.` : 'Too many requests. Retrying shortly.',
      };
    }
    case 502:
    case 503:
      return { status, message: 'Build log service is temporarily unavailable. Try again shortly.' };
    default:
      return { status, message: resp?.data?.error || 'Failed to load build logs.' };
  }
}
