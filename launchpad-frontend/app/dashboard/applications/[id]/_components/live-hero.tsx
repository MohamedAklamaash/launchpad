'use client';

import Link from 'next/link';
import { ArrowRight, CircleCheck, Database, ExternalLink, Globe, KeyRound, X } from 'lucide-react';
import { buttonVariants } from '@/components/ui/button-variants';
import { CopyButton } from '@/components/landing/copy-button';
import type { Application } from '@/types/application';

interface Props {
  app: Application;
  url: string;
  placeholder: boolean;
  onDismiss: () => void;
}

/** The first time an app is live: its address as the headline, and what Launchpad already set up. */
export function LiveHero({ app, url, placeholder, onDismiss }: Props) {
  return (
    <section aria-labelledby="live-title" className="rounded-lg border border-success/30 bg-success-soft px-5 py-5">
      <div className="flex items-start justify-between gap-3">
        <p className="inline-flex items-center gap-1.5 font-mono text-xs text-foreground">
          <CircleCheck className="size-4 text-success" aria-hidden="true" /> Live
        </p>
        <button type="button" onClick={onDismiss}
          className="inline-flex items-center gap-1 rounded-sm text-xs text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
          <X className="size-3.5" aria-hidden="true" /> Got it
        </button>
      </div>
      <h2 id="live-title" className="mt-2 text-base font-medium text-foreground">{app.name} is live</h2>
      {placeholder ? (
        <p className="mt-1 break-all font-mono text-lg text-muted-foreground sm:text-2xl">{url}</p>
      ) : (
        <a href={url} target="_blank" rel="noopener noreferrer"
          className="mt-1 block break-all rounded-sm font-mono text-lg text-brand underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60 sm:text-2xl">
          {url}
        </a>
      )}
      <div className="mt-4 flex flex-wrap items-center gap-2">
        {!placeholder && (
          <a href={url} target="_blank" rel="noopener noreferrer" className={buttonVariants()}>
            Open <ExternalLink className="size-3.5" aria-hidden="true" />
          </a>
        )}
        <CopyButton text={url} label="Copy URL" className="h-9 px-3 text-sm" />
      </div>
      {placeholder && <p className="mt-3 text-xs text-muted-foreground">Simulated infrastructure: this URL is a placeholder and will not open.</p>}
      <p className="mt-3 text-xs text-muted-foreground">
        {app.webhook_configured
          ? <>Auto-deploy is on: pushes to <span className="font-mono text-foreground">{app.branch}</span> redeploy it once the webhook is set up below.</>
          : <>Auto-deploy on push is off. <Link href="#auto-deploy" className="font-medium text-foreground hover:underline">Turn it on</Link>.</>}
      </p>
    </section>
  );
}

const NEXT_STEPS = [
  { icon: Globe, title: 'Use your own domain', body: 'Point a domain at the app; Launchpad gets the certificate.', href: '#custom-domains', cta: 'Add a custom domain', domain: true },
  { icon: KeyRound, title: 'Set environment variables', body: 'Secrets and settings the app reads at start. Redeploy to apply.', href: '#env-vars', cta: 'Open variables', domain: false },
  { icon: Database, title: 'Add a database', body: 'Create one on the infrastructure page, then attach it to the app.', href: '', cta: 'Open infrastructure', domain: false },
] as const;

/** Three quiet next steps after the first success. Hidden with the hero. */
export function FirstDeployChecklist({ app, canDomain }: { app: Application; canDomain: boolean }) {
  const steps = NEXT_STEPS.filter((s) => !s.domain || canDomain);
  return (
    <section aria-labelledby="next-title" className="rounded-lg border border-border bg-card">
      <h2 id="next-title" className="border-b border-border px-4 py-2.5 text-sm font-medium text-foreground">Next steps</h2>
      <ul className="divide-y divide-border">
        {steps.map(({ icon: Icon, title, body, href, cta }) => (
          <li key={title} className="flex items-center gap-3 px-4 py-3">
            <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <p className="text-sm text-foreground">{title}</p>
              <p className="text-xs text-muted-foreground">{body}</p>
            </div>
            <Link href={href || `/dashboard/infrastructures/${app.infrastructure_id}`} className="inline-flex shrink-0 items-center gap-1 rounded-sm text-xs font-medium text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
              {cta} <ArrowRight className="size-3" aria-hidden="true" />
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
