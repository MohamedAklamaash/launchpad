import { Check, Minus } from 'lucide-react';
import { CopyButton } from '@/components/landing/copy-button';
import { IAM_POLICY_SUMMARY } from '@/lib/iam-policy-summary';
import { PROOF_TAGS, ROLE_NAMES, ROLE_ROWS, type ProofTag } from '@/lib/landing-content';
import { cn } from '@/lib/utils';

export function CodeBlock({ title, code, typed, className }: { title: string; code: string; typed?: boolean; className?: string }) {
  const lines = code.split('\n');
  return (
    <figure className={cn('min-w-0 overflow-hidden rounded-lg border border-border bg-card shadow-popover', typed && 'type-skip', className)}>
      <figcaption className="flex items-center justify-between gap-3 border-b border-border bg-surface-1 px-3 py-2">
        <span className="truncate font-mono text-xs text-muted-foreground">{title}</span>
        <CopyButton text={code} />
      </figcaption>
      <pre tabIndex={0} aria-label={title} className="whitespace-pre-wrap break-all px-4 py-3.5 font-mono text-xs leading-relaxed text-foreground">
        <code>
          {typed
            ? lines.map((line, i) => (
                <span key={i}>
                  <span className="type-line" style={{ '--i': i } as React.CSSProperties}>{line}</span>
                  {i < lines.length - 1 && '\n'}
                </span>
              ))
            : code}
        </code>
      </pre>
    </figure>
  );
}

const PROOF_STYLE: Record<ProofTag, string> = {
  real: 'border-success/40 text-success',
  simulated: 'border-brand/40 text-brand',
  beta: 'border-warning/45 text-warning',
};

export function ProofChips({ tags }: { tags: readonly ProofTag[] }) {
  return (
    <ul className="flex flex-wrap gap-1.5" aria-label="Proof level">
      {tags.map((t) => (
        <li key={t} className={cn('chip rounded-sm border px-1.5 py-px font-mono text-[0.6875rem] leading-4', PROOF_STYLE[t])}>
          {PROOF_TAGS[t]}
        </li>
      ))}
    </ul>
  );
}

export function PolicyGroups() {
  return (
    <ol className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
      {IAM_POLICY_SUMMARY.groups.map((g) => (
          <li key={g.id}>
            <details open className="smooth group p-5">
              <summary className="flex items-center justify-between gap-4 marker:content-none">
                <h3 className="text-sm font-medium text-foreground">{g.title}</h3>
                <span aria-hidden="true" className="font-mono text-muted-foreground transition-transform duration-200 group-open:rotate-45">+</span>
              </summary>
            <div className="mt-2 min-w-0">
              <p className="mb-3 break-words font-mono text-xs text-muted-foreground">Resource: {g.resource}</p>
              <ul className="flex flex-wrap gap-1.5" aria-label={`Actions: ${g.title}`}>
                {g.actions.map((a) => (
                  <li key={a} className="rounded-sm bg-surface-3 px-1.5 py-0.5 font-mono text-xs text-foreground">
                    {a}
                  </li>
                ))}
              </ul>
              {'condition' in g && g.condition && (
                <p className="mt-2.5 text-xs text-foreground">
                  <span className="text-muted-foreground">Condition: </span>
                  {g.condition}
                </p>
              )}
              <p className="mt-2 text-sm text-muted-foreground">{g.note}</p>
            </div>
            </details>
          </li>
        ))}
    </ol>
  );
}

export function TrustPolicy() {
  const { roleName, trust } = IAM_POLICY_SUMMARY;
  return (
    <dl className="rounded-lg border border-border bg-card p-4 font-mono text-xs leading-relaxed">
      <dt className="text-muted-foreground">Trust policy on {roleName}</dt>
      <dd className="mt-2 break-words text-foreground">
        <span className="text-muted-foreground">Principal: </span>
        {trust.principal}
      </dd>
      <dd className="break-words text-foreground">
        <span className="text-muted-foreground">Condition: </span>
        {trust.condition}
      </dd>
    </dl>
  );
}

export function RolesTable() {
  return (
    <div className="relative overflow-x-auto rounded-lg border border-border" tabIndex={0} role="region" aria-label="Roles and what each can do">
      <table className="w-full min-w-[34rem] text-left text-sm">
        <caption className="sr-only">What each organization role can do</caption>
        <thead className="bg-surface-1 text-xs text-muted-foreground">
          <tr>
            <th scope="col" className="px-4 py-2.5 font-medium">Action</th>
            {ROLE_NAMES.map((r) => (
              <th key={r} scope="col" className="w-20 px-2 py-2.5 text-center font-medium">{r}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {ROLE_ROWS.map((row) => (
            <tr key={row.capability}>
              <th scope="row" className="px-4 py-2.5 font-normal text-foreground">{row.capability}</th>
              {ROLE_NAMES.map((r) => {
                const allowed = row.roles.includes(r);
                return (
                  <td key={r} className="px-2 py-2.5 text-center">
                    {allowed ? (
                      <Check className="mx-auto size-4 text-success" aria-hidden="true" />
                    ) : (
                      <Minus className="mx-auto size-4 text-muted-foreground" aria-hidden="true" />
                    )}
                    <span className="sr-only">{allowed ? 'Yes' : 'No'}</span>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
