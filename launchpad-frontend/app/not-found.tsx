import type { Metadata } from 'next';
import Link from 'next/link';
import { SiteFooter, SiteHeader, container } from '@/components/landing/site-chrome';
import { buttonVariants } from '@/components/ui/button-variants';
import { cn } from '@/lib/utils';

export const metadata: Metadata = {
  title: 'Page not found · Launchpad',
  robots: { index: false },
};

export default function NotFound() {
  return (
    <div className="landing flex min-h-dvh flex-col bg-background text-foreground">
      <SiteHeader />
      <main className={cn(container, 'flex-1 py-20 sm:py-28')}>
        <div className="max-w-xl">
          <p className="font-mono text-xs text-brand">404</p>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">Page not found</h1>
          <p className="mt-4 text-base text-muted-foreground">
            This address doesn&rsquo;t match anything in Launchpad. It may have moved, or the link
            may be mistyped.
          </p>
          <nav aria-label="Where to go next" className="mt-8 flex flex-wrap gap-3">
            <Link href="/dashboard" className={buttonVariants()}>
              Go to the dashboard
            </Link>
            <Link href="/" className={buttonVariants({ variant: 'outline' })}>
              Home
            </Link>
            <Link href="/security" className={buttonVariants({ variant: 'ghost' })}>
              Security
            </Link>
          </nav>
        </div>
      </main>
      <SiteFooter />
    </div>
  );
}
