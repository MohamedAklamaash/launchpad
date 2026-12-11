import { Check, ExternalLink, KeyRound } from 'lucide-react';
import { buttonVariants } from '@/components/ui/button';
import type { ProviderConsentLink } from '@/types/infrastructure';

export function ConsentStep({ link, copy, granted }: {
  link: ProviderConsentLink;
  copy: { title: string; description: string; action: string; granted: string };
  granted: boolean;
}) {
  return (
    <section aria-labelledby="consent-step" className="space-y-3 rounded-lg border border-border bg-card p-4">
      <div className="flex items-start gap-3">
        {granted
          ? <Check className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" />
          : <KeyRound className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />}
        <div className="min-w-0 flex-1 space-y-0.5">
          <h2 id="consent-step" className="text-sm font-medium text-foreground">Step 1: {copy.title}</h2>
          <p className="text-xs text-muted-foreground">{granted ? copy.granted : copy.description}</p>
        </div>
      </div>
      {!granted && (
        <div className="flex flex-wrap items-center gap-3 pl-7">
          <a
            href={link.url}
            target="_blank"
            rel="noopener noreferrer"
            className={buttonVariants({ size: 'sm' })}
          >
            {copy.action}
            <ExternalLink className="size-3.5" aria-hidden="true" />
          </a>
          <span className="text-xs text-muted-foreground">
            App ID <code className="font-mono text-foreground">{link.client_id}</code>. This page notices when consent is granted.
          </span>
        </div>
      )}
    </section>
  );
}
