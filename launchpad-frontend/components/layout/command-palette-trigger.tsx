'use client';

import dynamic from 'next/dynamic';
import { useEffect, useState, useSyncExternalStore } from 'react';
import { Search } from 'lucide-react';
import { cn } from '@/lib/utils';

// The palette (and the catalog store behind it) loads the first time it is opened, not with every page.
const CommandPalette = dynamic(() => import('@/components/layout/command-palette').then((m) => m.CommandPalette), { ssr: false });

const noSubscribe = () => () => {};
function useIsMac() {
  return useSyncExternalStore(noSubscribe, () => /Mac|iPhone|iPad/.test(navigator.platform), () => true);
}

/** Header trigger: a bordered search field look on desktop, an icon on phones. Opens on ⌘K / Ctrl+K too. */
export function CommandPaletteTrigger({ className }: { className?: string }) {
  const [open, setOpen] = useState(false);
  const [opens, setOpens] = useState(0);
  const mac = useIsMac();
  const setOpenCounted = (next: boolean) => {
    setOpen(next);
    if (next) setOpens((n) => n + 1);
  };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setOpen((o) => {
          if (!o) setOpens((n) => n + 1);
          return !o;
        });
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
  return (
    <>
      <button
        type="button"
        onClick={() => setOpenCounted(true)}
        aria-keyshortcuts={mac ? 'Meta+K' : 'Control+K'}
        className={cn(
          'inline-flex h-8 items-center gap-2 rounded-md border border-border bg-surface-1 px-2 text-sm text-muted-foreground transition-colors hover:border-hairline-strong hover:text-foreground sm:w-56 sm:px-2.5',
          className,
        )}
      >
        <Search className="size-4 shrink-0" aria-hidden="true" />
        <span className="sr-only sm:not-sr-only sm:flex-1 sm:text-left">Search</span>
        <kbd aria-hidden="true" className="hidden rounded-sm border border-border bg-background px-1.5 font-mono text-2xs sm:block">
          {mac ? '⌘' : 'Ctrl'} K
        </kbd>
      </button>
      {opens > 0 && <CommandPalette key={opens} open={open} onOpenChange={setOpenCounted} />}
    </>
  );
}
