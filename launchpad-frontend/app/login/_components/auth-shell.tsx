import Link from 'next/link';
import { LogoMark } from '@/components/logo-mark';
import { ThemeToggle } from '@/components/theme-toggle';
import { ProviderMark, StatusChip } from '@/components/provider-mark';
import { PROVIDER_ADAPTERS } from '@/lib/providers';
import { cn } from '@/lib/utils';

const STEPS = [
  { title: 'Sign in with GitHub', body: 'Launchpad reads the repositories you choose and nothing else.', eta: '1 minute' },
  { title: 'Connect a cloud account', body: 'Paste one command into your cloud shell. It creates a scoped role you can delete at any time.', eta: '2 minutes, then 5 to 10 to provision' },
  { title: 'Push to deploy', body: 'The image builds in your account and goes live behind an HTTPS URL.', eta: '3 to 6 minutes for a first build' },
];

function ProductPanel() {
  return (
    <aside
      aria-label="About Launchpad"
      className="dot-grid sticky top-0 hidden h-dvh flex-col justify-center border-l border-border bg-surface-1 px-12 lg:flex xl:px-20"
    >
      <div className="reveal reveal-2 mx-auto w-full max-w-md">
        <p className="eyebrow">What happens next</p>
        <h2 className="mt-3 text-3xl font-semibold text-foreground">Deploy from GitHub into a cloud account you own.</h2>
        <p className="mt-3 text-sm text-muted-foreground">
          Apps, databases, URLs and logs stay in your account, on your bill. Launchpad holds one role you grant and can remove.
        </p>

        <ol className="relative mt-8 space-y-5">
          <span aria-hidden="true" className="absolute bottom-3 left-[0.6875rem] top-3 w-px bg-border" />
          {STEPS.map((s, i) => (
            <li key={s.title} className="relative flex gap-4">
              <span className="relative z-10 flex size-[1.375rem] shrink-0 items-center justify-center rounded-full border border-border bg-card font-mono text-2xs tabular text-muted-foreground">
                {i + 1}
              </span>
              <div>
                <p className="flex flex-wrap items-baseline gap-x-2 text-sm font-medium text-foreground">
                  {s.title}
                  <span className="font-mono text-2xs font-normal text-muted-foreground">{s.eta}</span>
                </p>
                <p className="mt-0.5 text-xs text-muted-foreground">{s.body}</p>
              </div>
            </li>
          ))}
        </ol>

        <div className="mt-9 border-t border-border pt-5">
          <p className="eyebrow">Runs on</p>
          <ul className="mt-3 space-y-2.5">
            {PROVIDER_ADAPTERS.map((a) => (
              <li key={a.id} className="flex items-center gap-2.5">
                <ProviderMark provider={a.id} size={20} />
                <span className="text-sm text-foreground">{a.label}</span>
                <StatusChip status={a.status} />
              </li>
            ))}
          </ul>
        </div>
      </div>
    </aside>
  );
}

export function AuthShell({ children, panel = true, wide = false, card = false }: { children: React.ReactNode; panel?: boolean; wide?: boolean; card?: boolean }) {
  return (
    <div className={cn('min-h-dvh bg-background', panel && 'lg:grid lg:grid-cols-2')}>
      <div className="flex min-h-dvh flex-col">
        <header className="flex h-14 items-center justify-between px-4 sm:px-6 lg:px-8">
          <Link href="/" className="flex items-center gap-2.5 rounded-md font-display text-base font-semibold tracking-tight text-foreground">
            <LogoMark size={22} />
            Launchpad
          </Link>
          <ThemeToggle />
        </header>

        <main className="flex flex-1 items-start justify-center px-4 pb-16 pt-10 sm:items-center sm:pt-0">
          <div className={cn('reveal w-full', wide || card ? 'max-w-md' : 'max-w-[22rem]', card && 'rounded-lg border border-border bg-card p-5 shadow-card sm:p-7')}>{children}</div>
        </main>

        <footer className="px-4 pb-6 text-center text-xs text-muted-foreground sm:px-6 lg:px-8 lg:text-left">
          Your apps run in your own cloud account.
        </footer>
      </div>
      {panel && <ProductPanel />}
    </div>
  );
}

export function AuthSpinner() {
  return <div aria-hidden="true" className="size-5 animate-spin rounded-full border-2 border-border border-t-brand" />;
}
