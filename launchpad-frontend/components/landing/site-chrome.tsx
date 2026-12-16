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

const FOOTER_COLUMNS: { title: string; links: { href: string; label: string; external?: boolean }[] }[] = [
  {
    title: 'Product',
    links: [
      { href: '/#how-it-works', label: 'How it works' },
      { href: '/#costs', label: 'What it costs' },
      { href: '/#clouds', label: 'Clouds and compute' },
      { href: '/pricing', label: 'Pricing' },
    ],
  },
  {
    title: 'Docs',
    links: [
      { href: '/docs/quickstart', label: 'Quickstart' },
      { href: '/docs/concepts', label: 'Concepts' },
      { href: '/docs/roles', label: 'Roles and permissions' },
      { href: '/docs/troubleshooting', label: 'Troubleshooting' },
    ],
  },
  {
    title: 'Security',
    links: [
      { href: '/security', label: 'Security and permissions' },
      { href: LINKS.iamDoc, label: 'IAM policy', external: true },
      { href: LINKS.keylessDoc, label: 'Keyless trust', external: true },
      { href: LINKS.securityPolicy, label: 'Report a vulnerability', external: true },
    ],
  },
  {
    title: 'Launchpad',
    links: [
      { href: LINKS.repo, label: 'Source on GitHub', external: true },
      { href: LINKS.newIssue, label: 'Open an issue', external: true },
      { href: '/login', label: 'Sign in' },
    ],
  },
];

export function SiteFooter() {
  return (
    <footer className="border-t border-border py-12">
      <div className={cn(container, 'grid gap-10 md:grid-cols-[minmax(0,1.2fr)_repeat(4,minmax(0,1fr))]')}>
        <div className="max-w-xs">
          <span className="flex items-center gap-2.5 font-display text-base font-semibold text-foreground">
            <LogoMark size={18} />
            Launchpad
          </span>
          <p className="mt-2 text-xs text-muted-foreground">Deploy from GitHub into a cloud account you own. Source on GitHub.</p>
        </div>
        {FOOTER_COLUMNS.map((col) => (
          <nav key={col.title} aria-label={col.title} className="text-sm">
            <p className="eyebrow mb-3">{col.title}</p>
            <ul className="space-y-2">
              {col.links.map((l) => (
                <li key={l.href}>
                  <NavItem {...l} className="text-muted-foreground transition-colors hover:text-foreground" />
                </li>
              ))}
            </ul>
          </nav>
        ))}
      </div>
      <div className={cn(container, 'mt-10 flex flex-col gap-3 border-t border-border pt-6 text-xs text-faint sm:flex-row sm:items-start sm:justify-between')}>
        <p className="max-w-2xl">
          AWS, Google Cloud, Microsoft Azure, Kubernetes, GitHub, Docker, PostgreSQL, MySQL, Redis and MongoDB are trademarks of their
          owners, shown to identify your own accounts and tools. No endorsement is implied.
        </p>
        <p className="shrink-0">© {new Date().getFullYear()} Launchpad</p>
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
