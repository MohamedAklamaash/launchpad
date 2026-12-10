import Link from 'next/link';
import { ArrowUpRight, Info, TriangleAlert } from 'lucide-react';
import { cn } from '@/lib/utils';

export function Section({ id, title, children }: { id: string; title: string; children: React.ReactNode }) {
  return (
    <section aria-labelledby={id} className="mt-14 first:mt-0 scroll-mt-20">
      <h2 id={id} className="group text-2xl font-semibold text-foreground">
        <a href={`#${id}`} className="no-underline">
          {title}
          <span aria-hidden="true" className="ml-2 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100">#</span>
        </a>
      </h2>
      <div className="mt-4 space-y-4 text-base leading-7 text-muted-foreground [&>ol]:max-w-[70ch] [&>p]:max-w-[70ch] [&>ul]:max-w-[70ch]">{children}</div>
    </section>
  );
}

export function H3({ id, children }: { id?: string; children: React.ReactNode }) {
  return <h3 id={id} className="scroll-mt-20 pt-3 text-lg font-semibold text-foreground">{children}</h3>;
}

export function C({ children }: { children: React.ReactNode }) {
  return <code className="rounded-sm border border-border bg-surface-1 px-1 py-px font-mono text-[0.875em] text-foreground">{children}</code>;
}

export function A({ href, children }: { href: string; children: React.ReactNode }) {
  const cls = 'font-medium text-brand underline-offset-4 hover:underline';
  if (href.startsWith('/') || href.startsWith('#')) return <Link href={href} className={cls}>{children}</Link>;
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={cn(cls, 'inline-flex items-center gap-0.5')}>
      {children}
      <ArrowUpRight className="size-3.5" aria-hidden="true" />
    </a>
  );
}

export function Steps({ children }: { children: React.ReactNode }) {
  return <ol className="list-decimal space-y-2 pl-5 marker:text-muted-foreground">{children}</ol>;
}

export function Bullets({ children }: { children: React.ReactNode }) {
  return <ul className="list-disc space-y-2 pl-5 marker:text-muted-foreground">{children}</ul>;
}

export function Note({ tone = 'info', title, children }: { tone?: 'info' | 'warn'; title: string; children: React.ReactNode }) {
  const Icon = tone === 'warn' ? TriangleAlert : Info;
  return (
    <div
      role="note"
      aria-label={title}
      className={cn(
        'flex max-w-[70ch] gap-3 rounded-lg border px-4 py-3 text-sm leading-6',
        tone === 'warn' ? 'border-warning/40 bg-warning/5' : 'border-border bg-surface-1',
      )}
    >
      <Icon className={cn('mt-0.5 size-4 shrink-0', tone === 'warn' ? 'text-warning' : 'text-brand')} aria-hidden="true" />
      <div className="min-w-0 space-y-1">
        <p className="font-medium text-foreground">{title}</p>
        <div className="text-muted-foreground">{children}</div>
      </div>
    </div>
  );
}

export function Table({ head, rows, caption }: { head: string[]; rows: React.ReactNode[][]; caption: string }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-border" role="region" aria-label={caption} tabIndex={0}>
      <table className="w-full min-w-[32rem] text-left text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead className="bg-surface-1 text-xs text-muted-foreground">
          <tr>
            {head.map((h) => (
              <th key={h} scope="col" className="px-3.5 py-2.5 font-medium">{h}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {rows.map((r, i) => (
            <tr key={i} className="align-top">
              {r.map((c, j) =>
                j === 0 ? (
                  <th key={j} scope="row" className="px-3.5 py-2.5 font-medium text-foreground">{c}</th>
                ) : (
                  <td key={j} className="px-3.5 py-2.5 text-muted-foreground">{c}</td>
                ),
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
