export const MAX_TTL_HOURS = 720;

export const TTL_CHOICES: { hours: number; label: string }[] = [
  { hours: 24, label: '1 day' },
  { hours: 72, label: '3 days' },
  { hours: 168, label: '7 days' },
  { hours: 336, label: '14 days' },
  { hours: 720, label: '30 days' },
];

export function describeHours(hours: number): string {
  const days = hours / 24;
  if (hours >= 24 && Number.isInteger(days)) return `${days} day${days === 1 ? '' : 's'}`;
  return `${hours} hour${hours === 1 ? '' : 's'}`;
}

/** "3 days 4 hours", "5 hours", "12 minutes"; null once the time has passed. */
export function remainingLabel(expiresAt: string, now: number): string | null {
  const ms = Date.parse(expiresAt) - now;
  if (Number.isNaN(ms) || ms <= 0) return null;
  const minutes = Math.ceil(ms / 60_000);
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const plural = (n: number, unit: string) => `${n} ${unit}${n === 1 ? '' : 's'}`;
  if (days > 0) return hours > 0 ? `${plural(days, 'day')} ${plural(hours, 'hour')}` : plural(days, 'day');
  if (hours > 0) return plural(hours, 'hour');
  return plural(minutes, 'minute');
}

/**
 * The API sets the timer to N hours from now, so extending by `addHours` means asking for what is
 * left plus `addHours`, rounded up and capped at the API's maximum.
 */
export function extendedHours(expiresAt: string | null | undefined, addHours: number, now: number): number {
  const left = expiresAt ? Math.max(0, Math.ceil((Date.parse(expiresAt) - now) / 3_600_000)) : 0;
  return Math.min(MAX_TTL_HOURS, (Number.isNaN(left) ? 0 : left) + addHours);
}
