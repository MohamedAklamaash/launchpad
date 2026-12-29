import type { AppKind, ApplicationCreate, ConcurrencyPolicy, CronPreview, JobRun, JobRunStatus, JobRunsResponse } from '@/types/application';

export const APP_KINDS: { id: AppKind; title: string; description: string }[] = [
  { id: 'web', title: 'Web service', description: 'Serves HTTP traffic on its own URL.' },
  { id: 'worker', title: 'Background worker', description: 'Runs all the time with no URL, restarted if it stops.' },
  { id: 'cron', title: 'Cron job', description: 'Runs a command on a schedule, then exits.' },
];

export const KIND_UNAVAILABLE = 'Not available on this target yet';

export interface JobFormFields {
  kind: AppKind;
  start_command: string;
  schedule: string;
  timezone: string;
  concurrency_policy: ConcurrencyPolicy;
  timeout_seconds: number;
  retries: number;
}

export const DEFAULT_JOB_FIELDS: JobFormFields = {
  kind: 'web',
  start_command: '',
  schedule: '0 3 * * *',
  timezone: 'UTC',
  concurrency_policy: 'forbid',
  timeout_seconds: 3600,
  retries: 0,
};

export const TIMEOUT_RANGE = { min: 60, max: 86400 };
export const RETRIES_RANGE = { min: 0, max: 5 };

export function kindBadge(kind: AppKind | undefined): string | null {
  if (kind === 'worker') return 'Worker';
  if (kind === 'cron') return 'Cron job';
  return null;
}

export function kindAvailable(kind: AppKind, appKinds: string[]): boolean {
  return kind === 'web' || appKinds.includes(kind);
}

export interface KindOption {
  id: AppKind;
  title: string;
  description: string;
  disabled: boolean;
  disabledReason?: string;
}

/** The kind chooser's options; empty when the platform has background jobs off, so the wizard stays web only. */
export function kindOptions(backgroundJobs: boolean, appKinds: string[]): KindOption[] {
  if (!backgroundJobs) return [];
  return APP_KINDS.map((k) => {
    const available = kindAvailable(k.id, appKinds);
    return { ...k, disabled: !available, disabledReason: available ? undefined : KIND_UNAVAILABLE };
  });
}

export type PreviewState =
  | { state: 'idle' }
  | { state: 'loading' }
  | { state: 'valid'; description: string; nextRuns: string[] }
  | { state: 'invalid'; message: string }
  | { state: 'unavailable'; message: string };

export function previewFromResponse(r: CronPreview): PreviewState {
  if (r.valid) return { state: 'valid', description: r.description ?? '', nextRuns: r.next_runs };
  return { state: 'invalid', message: r.error || 'This schedule is not valid.' };
}

export async function loadPreview(
  fetcher: (schedule: string, timezone: string) => Promise<CronPreview>,
  schedule: string,
  timezone: string,
): Promise<PreviewState> {
  if (!schedule.trim()) return { state: 'invalid', message: 'Enter a schedule.' };
  try {
    return previewFromResponse(await fetcher(schedule.trim(), timezone.trim() || 'UTC'));
  } catch {
    return { state: 'unavailable', message: 'Could not check the schedule right now. Try again in a moment.' };
  }
}

export type RunsView =
  | { state: 'unsupported'; note: string }
  | { state: 'empty' }
  | { state: 'rows'; runs: JobRun[] };

export function runsView(r: JobRunsResponse): RunsView {
  if (!r.supported) return { state: 'unsupported', note: r.note || 'Run history is not recorded on this target: see logs.' };
  return r.runs.length === 0 ? { state: 'empty' } : { state: 'rows', runs: r.runs };
}

export function jobFieldsValid(f: JobFormFields, previewValid: boolean): boolean {
  if (f.kind !== 'cron') return true;
  const inRange = (n: number, r: { min: number; max: number }) => Number.isInteger(n) && n >= r.min && n <= r.max;
  return previewValid && inRange(f.timeout_seconds, TIMEOUT_RANGE) && inRange(f.retries, RETRIES_RANGE);
}

/** Fields of the create request that depend on the app kind; web sends none of them. */
export function jobPayload(f: JobFormFields): Partial<ApplicationCreate> {
  if (f.kind === 'web') return {};
  const command = f.start_command.trim();
  const base: Partial<ApplicationCreate> = { kind: f.kind, ...(command ? { start_command: command } : {}) };
  if (f.kind === 'worker') return base;
  return {
    ...base,
    schedule: f.schedule.trim(),
    timezone: f.timezone.trim() || 'UTC',
    concurrency_policy: f.concurrency_policy,
    timeout_seconds: f.timeout_seconds,
    retries: f.retries,
  };
}

export function formatDuration(seconds: number | null): string {
  if (seconds === null || seconds === undefined) return '-';
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds % 60);
  if (m < 60) return s ? `${m}m ${s}s` : `${m}m`;
  const h = Math.floor(m / 60);
  return m % 60 ? `${h}h ${m % 60}m` : `${h}h`;
}

export function formatRunTime(iso: string, timezone: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const format = (timeZone: string) => new Intl.DateTimeFormat('en-GB', { dateStyle: 'medium', timeStyle: 'short', timeZone }).format(date);
  try {
    return format(timezone);
  } catch {
    return format('UTC');
  }
}

export function runStatusLabel(status: JobRunStatus, exitCode: number | null): string {
  if (status === 'succeeded') return 'Succeeded';
  if (status === 'failed') return exitCode === null ? 'Failed' : `Failed (exit ${exitCode})`;
  if (status === 'running') return 'Running';
  return 'Unknown';
}
