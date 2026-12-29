'use client';

import { useMemo } from 'react';
import { Input } from '@/components/ui/input';
import { Field, fieldErrorId, fieldHintId } from '@/components/ui/field';
import { ChoiceCard, ChoiceGroup } from '@/components/ui/choice-card';
import { formatRunTime, RETRIES_RANGE, TIMEOUT_RANGE, type JobFormFields, type KindOption, type PreviewState } from '@/lib/jobs';

interface Props {
  options: KindOption[];
  job: JobFormFields;
  onChange: (patch: Partial<JobFormFields>) => void;
  preview: PreviewState;
}

function timeZones(): string[] {
  try {
    return (Intl as unknown as { supportedValuesOf: (key: string) => string[] }).supportedValuesOf('timeZone');
  } catch {
    return [];
  }
}

export function SchedulePreview({ preview, timezone }: { preview: PreviewState; timezone: string }) {
  return (
    <div id="cron-preview" aria-live="polite" className="min-h-10 text-xs">
      {preview.state === 'loading' && <p className="text-muted-foreground">Checking the schedule…</p>}
      {preview.state === 'valid' && (
        <div className="space-y-1">
          <p className="text-foreground">Runs {preview.description}</p>
          <p className="text-muted-foreground">Next runs</p>
          <ul className="data space-y-0.5 text-foreground">
            {preview.nextRuns.map((run) => <li key={run}>{formatRunTime(run, timezone)}</li>)}
          </ul>
        </div>
      )}
      {(preview.state === 'invalid' || preview.state === 'unavailable') && <p className="text-destructive">{preview.message}</p>}
    </div>
  );
}

function NumberField({ id, label, hint, value, range, onChange }: {
  id: string; label: string; hint: string; value: number; range: { min: number; max: number }; onChange: (n: number) => void;
}) {
  const invalid = !Number.isInteger(value) || value < range.min || value > range.max;
  return (
    <Field id={id} label={label} hint={hint} error={invalid ? `Use ${range.min} to ${range.max}.` : undefined}>
      <Input id={id} type="number" min={range.min} max={range.max} value={Number.isNaN(value) ? '' : value} className="font-mono"
        onChange={(e) => onChange(e.target.value === '' ? NaN : parseInt(e.target.value, 10))}
        aria-invalid={invalid || undefined} aria-describedby={invalid ? fieldErrorId(id) : fieldHintId(id)} />
    </Field>
  );
}

export function JobFields({ options, job, onChange, preview }: Props) {
  const zones = useMemo(() => timeZones(), []);
  if (options.length === 0) return null;
  const isCron = job.kind === 'cron';
  return (
    <div className="space-y-4">
      <div className="space-y-1.5">
        <span id="kind-label" className="text-xs font-medium text-foreground/90">What are you deploying</span>
        <ChoiceGroup labelledBy="kind-label" columns={3}>
          {options.map((o) => (
            <ChoiceCard key={o.id} selected={job.kind === o.id} onSelect={() => onChange({ kind: o.id })} title={o.title}
              description={o.description} disabled={o.disabled} disabledReason={o.disabledReason} />
          ))}
        </ChoiceGroup>
      </div>

      {job.kind !== 'web' && (
        <Field id="app-start-command" label="Start command" optional hint="Blank runs the image's own command">
          <Input id="app-start-command" value={job.start_command} onChange={(e) => onChange({ start_command: e.target.value })}
            placeholder={isCron ? 'npm run nightly-report' : 'node worker.js'} className="font-mono" aria-describedby={fieldHintId('app-start-command')} />
        </Field>
      )}

      {isCron && (
        <>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field id="app-schedule" label="Schedule" hint="Minute hour day month weekday">
              <Input id="app-schedule" value={job.schedule} onChange={(e) => onChange({ schedule: e.target.value })} className="font-mono"
                placeholder="0 3 * * *" spellCheck={false} aria-describedby="cron-preview" aria-invalid={preview.state === 'invalid' || undefined} />
            </Field>
            <Field id="app-timezone" label="Time zone" hint="UTC by default">
              <Input id="app-timezone" value={job.timezone} onChange={(e) => onChange({ timezone: e.target.value })} list="app-timezone-list" className="font-mono" spellCheck={false} />
              <datalist id="app-timezone-list">{zones.map((z) => <option key={z} value={z} />)}</datalist>
            </Field>
          </div>
          <SchedulePreview preview={preview} timezone={job.timezone || 'UTC'} />
          <div className="space-y-1.5">
            <span id="concurrency-label" className="text-xs font-medium text-foreground/90">If a run is still going when the next one is due</span>
            <ChoiceGroup labelledBy="concurrency-label" columns={2}>
              <ChoiceCard selected={job.concurrency_policy === 'forbid'} onSelect={() => onChange({ concurrency_policy: 'forbid' })}
                title="Skip the new run" description="The running one finishes first." />
              <ChoiceCard selected={job.concurrency_policy === 'replace'} onSelect={() => onChange({ concurrency_policy: 'replace' })}
                title="Replace the running one" description="Stop it and start the new run." />
            </ChoiceGroup>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <NumberField id="app-timeout" label="Time limit (seconds)" hint="Per run" value={job.timeout_seconds} range={TIMEOUT_RANGE} onChange={(n) => onChange({ timeout_seconds: n })} />
            <NumberField id="app-retries" label="Retries" hint="After a failed run" value={job.retries} range={RETRIES_RANGE} onChange={(n) => onChange({ retries: n })} />
          </div>
        </>
      )}
    </div>
  );
}
