'use client';

import { useId, useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { cn } from '@/lib/utils';

/** A log that can be folded away. Open while a build runs or after a failure; the log keeps streaming while folded. */
export function LogDisclosure({ title, defaultOpen = true, children }: { title: string; defaultOpen?: boolean; children: React.ReactNode }) {
  const [open, setOpen] = useState(defaultOpen);
  const regionId = useId();
  return (
    <div className="space-y-2">
      <button type="button" aria-expanded={open} aria-controls={regionId} onClick={() => setOpen((o) => !o)}
        className="inline-flex items-center gap-1.5 rounded-sm text-sm font-medium text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
        <ChevronRight className={cn('size-4 text-muted-foreground transition-transform motion-reduce:transition-none', open && 'rotate-90')} aria-hidden="true" />
        {title}
      </button>
      <div id={regionId} hidden={!open}>{children}</div>
    </div>
  );
}
