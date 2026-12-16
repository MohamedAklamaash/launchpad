import Link from 'next/link';
import { ArrowLeft, ArrowRight, ArrowUpRight, ChevronDown } from 'lucide-react';
import { SiteFooter, SiteHeader, container } from '@/components/landing/site-chrome';
import { OnThisPage } from '@/components/docs/on-this-page';
import { DOCS, SECURITY_LINK } from '@/lib/docs-nav';
import { cn } from '@/lib/utils';

function NavList({ current }: { current: string }) {
  return (
    <ul className="space-y-0.5 text-sm">
      {DOCS.map((d) => {
        const active = d.href === current;
        return (
          <li key={d.href}>
            <Link
              href={d.href}
              aria-current={active ? 'page' : undefined}
              className={cn(
                'relative block rounded-md px-3 py-1.5 transition-colors',
                active
                  ? "bg-surface-3 font-medium text-foreground before:absolute before:inset-y-1.5 before:left-0 before:w-0.5 before:rounded-full before:bg-brand before:content-['']"
                  : 'text-muted-foreground hover:bg-surface-3 hover:text-foreground',
              )}
            >
              {d.title}
            </Link>
          </li>
        );
      })}
      <li className="mt-2 border-t border-border pt-2">
        <Link href={SECURITY_LINK.href} className="flex items-center gap-1 rounded-md px-3 py-1.5 text-muted-foreground transition-colors hover:bg-surface-3 hover:text-foreground">
          {SECURITY_LINK.title}
          <ArrowUpRight className="size-3.5" aria-hidden="true" />
        </Link>
      </li>
    </ul>
  );
}

function Pager({ current }: { current: string }) {
  const i = DOCS.findIndex((d) => d.href === current);
  const prev = i > 0 ? DOCS[i - 1] : null;
  const next = i >= 0 && i < DOCS.length - 1 ? DOCS[i + 1] : null;
  const card = 'group flex min-w-0 flex-1 flex-col gap-1 rounded-lg border border-border p-4 transition-colors hover:border-hairline-strong hover:bg-surface-1';
  return (
    <nav aria-label="Previous and next page" className="mt-16 flex flex-col gap-3 border-t border-border pt-8 sm:flex-row">
      {prev ? (
        <Link href={prev.href} className={card}>
          <span className="flex items-center gap-1 text-xs text-muted-foreground"><ArrowLeft className="size-3.5" aria-hidden="true" /> Previous</span>
          <span className="text-sm font-medium text-foreground">{prev.title}</span>
        </Link>
      ) : <span className="hidden flex-1 sm:block" />}
      {next && (
        <Link href={next.href} className={cn(card, 'sm:items-end sm:text-right')}>
          <span className="flex items-center gap-1 text-xs text-muted-foreground">Next <ArrowRight className="size-3.5" aria-hidden="true" /></span>
          <span className="text-sm font-medium text-foreground">{next.title}</span>
        </Link>
      )}
    </nav>
  );
}

export function DocsShell({
  current,
  eyebrow,
  title,
  lead,
  children,
}: {
  current: string;
  eyebrow: string;
  title: string;
  lead: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="landing min-h-dvh bg-background text-foreground">
      <SiteHeader />
      <div className={cn(container, 'grid grid-cols-[minmax(0,1fr)] gap-8 py-10 sm:py-14 lg:grid-cols-[14rem_minmax(0,1fr)] lg:gap-14 xl:grid-cols-[14rem_minmax(0,1fr)_11rem]')}>
        <aside className="lg:sticky lg:top-20 lg:self-start">
          <details className="group rounded-lg border border-border lg:hidden">
            <summary className="flex cursor-pointer items-center justify-between px-3 py-2.5 text-sm font-medium marker:content-none">
              Documentation
              <ChevronDown className="size-4 text-muted-foreground transition-transform group-open:rotate-180" aria-hidden="true" />
            </summary>
            <nav aria-label="Documentation" className="border-t border-border p-2">
              <NavList current={current} />
            </nav>
          </details>
          <nav aria-label="Documentation" className="hidden lg:block">
            <p className="eyebrow mb-2 px-3">Documentation</p>
            <NavList current={current} />
          </nav>
        </aside>
        <main id="main" className="min-w-0">
          <article className="reveal max-w-[46rem]">
            <header>
              <p className="eyebrow">{eyebrow}</p>
              <h1 className="mt-2 text-3xl font-semibold sm:text-4xl">{title}</h1>
              <div className="mt-4 max-w-[70ch] text-lg text-muted-foreground">{lead}</div>
            </header>
            <div className="mt-10 border-t border-border pt-10">{children}</div>
            <Pager current={current} />
          </article>
        </main>
        <aside className="hidden xl:block">
          <div className="sticky top-20">
            <OnThisPage />
          </div>
        </aside>
      </div>
      <SiteFooter />
    </div>
  );
}
