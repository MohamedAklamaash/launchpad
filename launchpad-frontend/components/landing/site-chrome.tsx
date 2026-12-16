import Link from 'next/link';
import { LogoMark } from '@/components/logo-mark';
import { ThemeToggle } from '@/components/theme-toggle';
import { buttonVariants } from '@/components/ui/button-variants';
import { LINKS } from '@/lib/landing-content';
import { cn } from '@/lib/utils';

export const container = 'mx-auto w-full max-w-7xl px-4 sm:px-6 lg:px-8';

const NAV = [
  { href: '/security', label: 'Security' },
  { href: '/pricing', label: 'Pricing' },
  { href: '/docs', label: 'Docs' },
  { href: LINKS.repo, label: 'GitHub', external: true },
];

const navLink = 'rounded-md px-2.5 py-1.5 text-sm text-muted-foreground transition-colors hover:bg-surface-3 hover:text-foreground';

function NavItem({ href, label, external, className }: { href: string; label: string; external?: boolean; className?: string }) {
  return external ? (
    <a href={href} target="_blank" rel="noopener noreferrer" className={className}>
      {label}
    </a>
  ) : (
    <Link href={href} className={className}>
      {label}
    </Link>
  );
}

export function SiteHeader() {
  return (
    <header className="sticky top-0 z-40 border-b border-border bg-background">
      <div className={cn(container, 'flex h-14 items-center justify-between gap-4')}>
        <div className="flex items-center gap-6">
          <Link href="/" className="flex items-center gap-2.5 rounded-md font-display text-base font-semibold tracking-tight">
            <LogoMark size={22} />
            Launchpad
          </Link>
          <nav aria-label="Main" className="hidden items-center gap-1 md:flex">
            {NAV.map((n) => (
              <NavItem key={n.href} {...n} className={navLink} />
            ))}
          </nav>
        </div>
        <div className="flex items-center gap-1">
          <ThemeToggle />
          <Link href="/login" className={buttonVariants({ size: 'default' })}>
            Sign in
          </Link>
        </div>
      </div>
      <nav aria-label="Main (compact)" className={cn(container, 'flex gap-1 overflow-x-auto pb-2 md:hidden')}>
        {NAV.map((n) => (
          <NavItem key={n.href} {...n} className={cn(navLink, 'shrink-0 px-2')} />
        ))}
      </nav>
    </header>
  );
}

export function SiteFooter() {
  return (
    <footer className="border-t border-border py-10">
      <div className={cn(container, 'flex flex-col gap-6 text-sm text-muted-foreground sm:flex-row sm:items-start sm:justify-between')}>
        <div className="max-w-sm">
          <span className="flex items-center gap-2.5 font-display text-base font-semibold text-foreground">
            <LogoMark size={18} />
            Launchpad
          </span>
          <p className="mt-2 text-xs">Deploy to your own cloud account. Source on GitHub.</p>
          <p className="mt-3 text-xs text-faint">
            AWS, Google Cloud, Microsoft Azure, Kubernetes, GitHub, Docker, PostgreSQL, MySQL, Redis and MongoDB are trademarks of their
            owners, shown to identify your own accounts and tools. No endorsement is implied.
          </p>
        </div>
        <nav aria-label="Footer" className="flex flex-wrap gap-x-5 gap-y-2">
          <Link href="/security" className="transition-colors hover:text-foreground">Security</Link>
          <Link href="/pricing" className="transition-colors hover:text-foreground">Pricing</Link>
          <Link href="/docs" className="transition-colors hover:text-foreground">Docs</Link>
          <Link href="/docs/troubleshooting" className="transition-colors hover:text-foreground">Troubleshooting</Link>
          <a href={LINKS.iamDoc} target="_blank" rel="noopener noreferrer" className="transition-colors hover:text-foreground">IAM policy</a>
          <a href={LINKS.repo} target="_blank" rel="noopener noreferrer" className="transition-colors hover:text-foreground">GitHub</a>
          <Link href="/login" className="transition-colors hover:text-foreground">Sign in</Link>
        </nav>
      </div>
    </footer>
  );
}

export function SectionHead({ id, label, title, children }: { id: string; label: string; title: string; children?: React.ReactNode }) {
  return (
    <div className="max-w-2xl">
      <p className="eyebrow">{label}</p>
      <h2 id={id} className="mt-2 text-2xl font-semibold text-foreground sm:text-3xl">
        {title}
      </h2>
      {children && <div className="mt-3 space-y-3 text-base text-muted-foreground">{children}</div>}
    </div>
  );
}
