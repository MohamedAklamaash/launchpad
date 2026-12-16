import Link from 'next/link';
import { ArrowUpRight, CircleHelp } from 'lucide-react';
import { cn } from '@/lib/utils';

/** Quiet link to the docs page for the current step or screen. */
export function HelpLink({ href, label = 'Help with this step', className }: { href: string; label?: string; className?: string }) {
  const external = /^https?:/.test(href);
  const cls = cn(
    'inline-flex items-center gap-1.5 rounded-md px-1.5 py-1 text-xs text-muted-foreground transition-colors hover:bg-surface-3 hover:text-foreground',
    className,
  );
  const body = (
    <>
      <CircleHelp className="size-3.5" aria-hidden="true" />
      {label}
      {external && <ArrowUpRight className="size-3" aria-hidden="true" />}
    </>
  );
  return external ? (
    <a href={href} target="_blank" rel="noopener noreferrer" className={cls}>
      {body}
    </a>
  ) : (
    <Link href={href} className={cls}>
      {body}
    </Link>
  );
}
