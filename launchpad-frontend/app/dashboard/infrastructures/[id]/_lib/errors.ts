export async function extractBlobErrorMessage(error: unknown, fallback = 'Failed to download evidence pack'): Promise<string> {
  const data = (error as { response?: { data?: unknown } })?.response?.data;
  if (data instanceof Blob) {
    try {
      const parsed = JSON.parse(await data.text()) as { error?: string };
      if (parsed.error) return parsed.error;
    } catch {
    }
  }
  return fallback;
}

export function retryAfterHint(error: unknown): string {
  const res = (error as { response?: { status?: number; headers?: Record<string, string> } })?.response;
  if (res?.status !== 429) return '';
  const seconds = Number(res.headers?.['retry-after']);
  if (!Number.isFinite(seconds) || seconds <= 0) return 'Try again later.';
  if (seconds < 90) return `Try again in ${Math.ceil(seconds)} seconds.`;
  if (seconds < 90 * 60) return `Try again in ${Math.ceil(seconds / 60)} minutes.`;
  return `Try again in about ${Math.round(seconds / 3600)} hours.`;
}

export function withHint(message: string, hint: string): string {
  if (!hint) return message;
  return `${/[.!?]$/.test(message) ? message : `${message}.`} ${hint}`;
}
