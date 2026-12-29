export interface ApiErrorInfo {
  status?: number;
  message: string;
  retryAfterSeconds?: number;
}

interface AxiosLike {
  response?: {
    status?: number;
    headers?: Record<string, unknown>;
    data?: {
      message?: unknown;
      error?: unknown;
      detail?: unknown;
      details?: { issues?: { message?: unknown }[]; retry_after_seconds?: unknown };
    };
  };
}

const text = (value: unknown): string => (typeof value === 'string' ? value.trim() : '');

export function describeApiError(err: unknown, fallback: string): ApiErrorInfo {
  const response = (err as AxiosLike | undefined)?.response;
  if (!response) {
    return { message: 'Could not reach Launchpad. Check your connection and try again.' };
  }
  const status = response.status;
  const data = response.data ?? {};
  const retryHeader = Number(response.headers?.['retry-after']);
  const retryBody = Number(data.details?.retry_after_seconds);
  const retryAfterSeconds = [retryHeader, retryBody].find((n) => Number.isFinite(n) && n > 0);

  if (status === 429 && !text(data.message) && !text(data.error)) {
    const wait = retryAfterSeconds ? ` Wait ${retryAfterSeconds} seconds and try again.` : ' Wait a minute and try again.';
    return { status, message: `Too many requests from this connection.${wait}`, retryAfterSeconds };
  }
  if (status === 422) {
    const issues = (data.details?.issues ?? []).map((i) => text(i.message)).filter(Boolean);
    return {
      status,
      message: issues.length ? issues.join(' ') : 'Some of the details are not valid. Check the fields and try again.',
    };
  }
  if (status !== undefined && status >= 500) {
    return { status, message: 'Launchpad had a problem on its side. Try again in a minute.' };
  }
  const message = text(data.message) || text(data.error) || text(data.detail) || fallback;
  return { status, message, retryAfterSeconds };
}
