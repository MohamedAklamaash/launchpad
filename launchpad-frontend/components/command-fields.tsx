'use client';

import { Input } from '@/components/ui/input';
import { Field, fieldErrorId, fieldHintId } from '@/components/ui/field';
import {
  COMMAND_LABELS,
  DOCKERFILE_NOTE,
  commandHelp,
  commandProblem,
  fieldId,
  placeholderFor,
  runLineText,
  visibleFields,
  whatRuns,
  type CommandContext,
  type CommandField,
  type CommandValues,
} from '@/lib/build-commands';

interface Props {
  /** `app` in the new-application wizard, `edit` in the edit sheet: the input ids are `<prefix>-start-command` and so on. */
  idPrefix: string;
  context: CommandContext;
  values: CommandValues;
  onChange: (field: CommandField, value: string) => void;
  /** False for a worker or cron job, whose start command is asked for with its other job settings. */
  includeStart?: boolean;
}

/** Install, build and start command inputs for the builds that honour them, with a preview of what will run. */
export function CommandFields({ idPrefix, context, values, onChange, includeStart = true }: Props) {
  const fields = visibleFields(context).filter((f) => includeStart || f !== 'start');
  const lines = whatRuns(context, values, fields);
  return (
    <div className="space-y-4">
      {fields.map((field) => {
        const id = fieldId(idPrefix, field);
        const problem = commandProblem(values[field]);
        return (
          <Field key={field} id={id} label={COMMAND_LABELS[field]} optional hint={commandHelp(field, context.method)} error={problem ?? undefined}>
            <Input id={id} value={values[field]} onChange={(e) => onChange(field, e.target.value)}
              placeholder={placeholderFor(field, context)} className="font-mono" spellCheck={false} autoComplete="off"
              aria-invalid={problem !== null || undefined} aria-describedby={problem ? fieldErrorId(id) : fieldHintId(id)} />
          </Field>
        );
      })}
      <div role="group" aria-label="What runs" className="space-y-1 rounded-md border border-border bg-surface-1 px-3 py-2.5">
        <p className="text-xs font-medium text-foreground">What runs</p>
        {lines.length > 0 && (
          <ul className="space-y-0.5 font-mono text-xs text-foreground/90">
            {lines.map((line) => <li key={line.field} className="break-words">{runLineText(line)}</li>)}
          </ul>
        )}
        {context.method === 'dockerfile' && <p className="text-xs text-muted-foreground">{DOCKERFILE_NOTE}</p>}
      </div>
    </div>
  );
}
