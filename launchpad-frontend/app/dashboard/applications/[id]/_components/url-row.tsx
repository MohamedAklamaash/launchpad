import { ExternalLink } from 'lucide-react';
import { Button } from '@/components/ui/button';

export function UrlRow({ label, url, placeholder = false }: { label: string; url: string; placeholder?: boolean }) {
  if (placeholder) {
    return (
      <div className="flex items-center justify-between gap-4 rounded-lg border border-dashed border-border bg-surface-1 px-4 py-3">
        <div className="min-w-0">
          <p className="flex items-center gap-2 text-xs text-muted-foreground">
            {label}
            <span className="rounded-md border border-border px-1.5 py-px text-[11px] font-medium">placeholder</span>
          </p>
          <p className="mt-0.5 truncate font-mono text-sm text-muted-foreground">{url}</p>
        </div>
        <Button
          variant="ghost"
          size="icon-sm"
          disabled
          aria-label={`Open ${label} (unavailable in demo mode)`}
          title="Demo mode: this URL is a placeholder and will not open."
        >
          <ExternalLink />
        </Button>
      </div>
    );
  }

  return (
    <a
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      className="group flex items-center justify-between gap-4 rounded-lg border border-border bg-surface-1 px-4 py-3 outline-none transition-colors hover:bg-muted/40 focus-visible:ring-2 focus-visible:ring-ring/60"
    >
      <div className="min-w-0">
        <p className="text-xs text-muted-foreground">{label}</p>
        <p className="mt-0.5 truncate font-mono text-sm text-brand">{url}</p>
      </div>
      <ExternalLink className="size-4 shrink-0 text-muted-foreground transition-colors group-hover:text-foreground" />
    </a>
  );
}
