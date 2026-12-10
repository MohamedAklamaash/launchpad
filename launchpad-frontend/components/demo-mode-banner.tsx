'use client';

import { useState } from 'react';
import { FlaskConical, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useDemoMode } from '@/lib/use-demo-mode';

const DISMISSED_KEY = 'launchpad:demo-banner-dismissed';

function readDismissed(): boolean {
  try {
    return typeof window !== 'undefined' && window.sessionStorage.getItem(DISMISSED_KEY) === '1';
  } catch {
    return false;
  }
}

export function DemoModeBanner() {
  const demoMode = useDemoMode();
  const [dismissed, setDismissed] = useState(readDismissed);

  if (!demoMode || dismissed) return null;

  const dismiss = () => {
    setDismissed(true);
    try {
      window.sessionStorage.setItem(DISMISSED_KEY, '1');
    } catch {}
  };

  return (
    <div role="status" className="flex items-start gap-3 border-b border-warning/30 bg-warning/10 px-4 py-2.5 text-sm text-foreground sm:px-6">
      <FlaskConical className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
      <p className="min-w-0 flex-1">
        <span className="font-medium">Demo mode:</span> no real cloud resources are created. Deployed URLs are placeholders and will not open.
      </p>
      <Button variant="ghost" size="icon-xs" aria-label="Dismiss demo mode notice" onClick={dismiss} className="-my-0.5">
        <X />
      </Button>
    </div>
  );
}
