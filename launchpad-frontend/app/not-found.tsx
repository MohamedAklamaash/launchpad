import type { Metadata } from 'next';
import Link from 'next/link';
import { AuthShell } from '@/app/login/_components/auth-shell';
import { buttonVariants } from '@/components/ui/button-variants';

export const metadata: Metadata = {
  title: 'Page not found · Launchpad',
  robots: { index: false },
};

export default function NotFound() {
  return (
    <AuthShell panel={false} wide>
      <p className="font-mono text-xs tabular text-brand">404</p>
      <h1 className="mt-2 text-3xl font-semibold text-foreground">Page not found</h1>
      <p className="mt-3 text-sm text-muted-foreground">
        This address doesn&rsquo;t match anything in Launchpad. It may have moved, or the link
        may be mistyped.
      </p>
      <nav aria-label="Where to go next" className="mt-6 flex flex-wrap gap-3">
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
    </AuthShell>
  );
}
