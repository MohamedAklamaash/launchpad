const STORAGE_KEY = 'launchpad_org_settling_until';
const SETTLING_WINDOW_MS = 20_000;
export const SETTLING_RETRY_DELAYS_MS = [500, 1000, 2000] as const;

export function markOrgSettling(now: number = Date.now()): void {
  try {
    sessionStorage.setItem(STORAGE_KEY, String(now + SETTLING_WINDOW_MS));
  } catch {
  }
}

export function isOrgSettling(now: number = Date.now()): boolean {
  try {
    const until = Number(sessionStorage.getItem(STORAGE_KEY));
    return Number.isFinite(until) && until > now;
  } catch {
    return false;
  }
}

export function settlingRetryDelay(attempt: number): number | null {
  return SETTLING_RETRY_DELAYS_MS[attempt] ?? null;
}
