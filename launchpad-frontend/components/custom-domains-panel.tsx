'use client';

import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { Skeleton } from '@/components/ui/skeleton';
import { Check, Copy, Globe, Loader2, Plus, ShieldCheck, ShieldX, Trash2 } from 'lucide-react';
import { customDomainApi } from '@/lib/api/custom-domains';
import { CustomDomain, DnsRecord } from '@/types/custom-domain';
import { toast } from 'sonner';

interface Props {
  appId: string;
  infraId: string;
}

function errorMessage(e: unknown, fallback: string): string {
  const err = e as { response?: { status?: number; data?: { error?: string } } };
  return err.response?.data?.error || fallback;
}

const STATUS_BADGE: Record<CustomDomain['status'], { variant: 'default' | 'secondary' | 'destructive'; label: string }> = {
  PENDING: { variant: 'secondary', label: 'Pending' },
  VALIDATED: { variant: 'default', label: 'Validated' },
  DISABLING: { variant: 'secondary', label: 'Removing' },
  DISABLED: { variant: 'destructive', label: 'Disabled' },
};

const HOSTNAME_RE = /^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$/i;

function CopyField({ record, warn }: { record: DnsRecord; warn?: string }) {
  const [copied, setCopied] = useState(false);

  const copy = () => {
    if (!record.value) return;
    navigator.clipboard.writeText(record.value).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    });
  };

  return (
    <div className="space-y-1 rounded-md border border-border bg-surface-1 px-3 py-2">
      <div className="flex items-center justify-between gap-2">
        <span className="data text-muted-foreground">{record.type} · {record.name}</span>
        {record.value && (
          <button
            type="button"
            onClick={copy}
            aria-label={copied ? `Copied ${record.type} value` : `Copy ${record.type} value for ${record.name}`}
            className="shrink-0 rounded-sm text-muted-foreground hover:text-foreground transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
          >
            {copied ? <Check className="size-3.5 text-success" /> : <Copy className="size-3.5" />}
          </button>
        )}
      </div>
      <code className="data block break-all">
        {record.value || 'Still generating, refresh in a moment'}
      </code>
      {record.written && <p className="text-xs text-success">Added to your DNS zone by Launchpad.</p>}
      {warn && <p className="text-xs text-warning">{warn}</p>}
    </div>
  );
}

export function CustomDomainsPanel({ appId, infraId }: Props) {
  const [domains, setDomains] = useState<CustomDomain[]>([]);
  const [loading, setLoading] = useState(true);
  const [hostname, setHostname] = useState('');
  const [claiming, setClaiming] = useState(false);
  const [verifyingId, setVerifyingId] = useState<string | null>(null);
  const [removingId, setRemovingId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await customDomainApi.list(infraId);
      setDomains(data);
    } catch (e: unknown) {
      toast.error(errorMessage(e, 'Failed to load custom domains'));
    } finally {
      setLoading(false);
    }
  }, [infraId]);

  useEffect(() => {
    load();
  }, [load]);

  const handleClaim = async () => {
    const trimmed = hostname.trim();
    if (!trimmed) return;
    const ascii = [...trimmed].every((c) => c.charCodeAt(0) < 128);
    if (ascii && !HOSTNAME_RE.test(trimmed)) {
      toast.error('Enter a hostname like app.example.com, without https:// or a path.');
      return;
    }
    setClaiming(true);
    try {
      const domain = await customDomainApi.claim(infraId, appId, trimmed);
      setDomains((prev) => [domain, ...prev]);
      setHostname('');
      toast.success('Domain claimed, save the ownership token below, it will not be shown again.');
    } catch (e: unknown) {
      toast.error(errorMessage(e, 'Failed to claim domain'));
    } finally {
      setClaiming(false);
    }
  };

  const handleVerify = async (domainId: string) => {
    setVerifyingId(domainId);
    try {
      const updated = await customDomainApi.verify(infraId, domainId);
      setDomains((prev) => prev.map((d) => (d.id === domainId ? updated : d)));
      toast.success(`${updated.hostname} is now live`);
    } catch (e: unknown) {
      toast.error(errorMessage(e, 'Verification failed, check the DNS records below and try again'));
    } finally {
      setVerifyingId(null);
    }
  };

  const handleRemove = async (domainId: string) => {
    setRemovingId(domainId);
    try {
      await customDomainApi.remove(infraId, domainId);
      await load();
    } catch (e: unknown) {
      toast.error(errorMessage(e, 'Failed to remove domain'));
    } finally {
      setRemovingId(null);
    }
  };

  return (
    <div id="custom-domains" className="scroll-mt-20 overflow-hidden rounded-lg border border-border bg-card">
      <div className="flex items-center gap-2 border-b border-border px-4 py-2.5">
        <Globe className="size-3.5 text-muted-foreground" />
        <h3 className="text-sm font-medium text-foreground">Custom domains</h3>
        {domains.length > 0 && <span className="data tabular text-muted-foreground">{domains.length}</span>}
      </div>

      <div className="space-y-4 p-4">
      <div className="flex items-center gap-2">
        <Input
          value={hostname}
          onChange={(e) => setHostname(e.target.value)}
          placeholder="app.example.com"
          aria-label="Hostname to claim"
          autoComplete="off"
          className="text-sm"
          onKeyDown={(e) => { if (e.key === 'Enter') handleClaim(); }}
        />
        <Button onClick={handleClaim} disabled={claiming || !hostname.trim()} className="gap-1.5 shrink-0">
          {claiming ? <Loader2 className="size-3.5 animate-spin" /> : <Plus className="size-3.5" />}
          Claim
        </Button>
      </div>

      {loading ? (
        <div className="space-y-2" role="status" aria-busy="true" aria-label="Loading custom domains">
          <Skeleton className="h-14 w-full" />
        </div>
      ) : domains.length === 0 ? (
        <p className="rounded-md border border-dashed border-border px-3 py-4 text-center text-xs text-muted-foreground">
          No custom domains yet. Claim one above to point your own hostname at this app.
        </p>
      ) : (
        <div className="space-y-3">
          {domains.map((domain) => {
            const badge = STATUS_BADGE[domain.status];
            return (
              <div key={domain.id} className="space-y-3 rounded-md border border-border p-3.5">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="data truncate text-sm font-medium">{domain.hostname}</span>
                    <Badge variant={badge.variant}>{badge.label}</Badge>
                  </div>
                  {domain.status !== 'DISABLED' && (
                    <Button
                      variant="outline" size="sm" className="gap-1.5 shrink-0"
                      onClick={() => handleRemove(domain.id)} disabled={removingId === domain.id}
                    >
                      {removingId === domain.id ? <Loader2 className="size-3.5 animate-spin" /> : <Trash2 className="size-3.5" />}
                      Remove
                    </Button>
                  )}
                </div>

                {domain.status === 'PENDING' && (
                  <div className="space-y-2">
                    <p className="text-xs text-muted-foreground">
                      {domain.ownership_txt.written
                        ? 'Launchpad added these records to the DNS zone in your cloud account. Verify once they resolve, usually within a few minutes.'
                        : 'Add these records at your DNS provider, then verify.'}{' '}
                      Expires {new Date(domain.expires_at).toLocaleString()} if not verified.
                    </p>
                    <CopyField
                      record={domain.ownership_txt}
                      warn={
                        domain.ownership_txt.written
                          ? undefined
                          : domain.ownership_txt.value
                            ? 'Shown once, save it now.'
                            : 'Already claimed once; delete and re-claim to see it again.'
                      }
                    />
                    {domain.routing_mode === 'alb' && <CopyField record={domain.routing_record} />}
                    {domain.acm_validation ? (
                      <CopyField record={domain.acm_validation} />
                    ) : (
                      <p className="text-xs text-muted-foreground">
                        Certificate validation record is still generating, refresh shortly.
                      </p>
                    )}
                    <Button
                      size="sm" className="gap-1.5" onClick={() => handleVerify(domain.id)}
                      disabled={verifyingId === domain.id}
                    >
                      {verifyingId === domain.id ? <Loader2 className="size-3.5 animate-spin" /> : <ShieldCheck className="size-3.5" />}
                      Verify
                    </Button>
                  </div>
                )}

                {domain.status === 'PENDING' && domain.routing_mode === 'cdn' && (
                  <p className="text-xs text-muted-foreground">
                    Verifying creates the domain&apos;s HTTPS distribution in your account; the address to point{' '}
                    {domain.hostname} at appears then.
                  </p>
                )}

                {domain.status === 'VALIDATED' && (
                  <div className="space-y-2">
                    <p className="text-xs text-success flex items-center gap-1.5">
                      <ShieldCheck className="size-3.5" />
                      {domain.routing_record.written || domain.routing_mode === 'alb'
                        ? `Live at https://${domain.hostname}`
                        : `Ready: point ${domain.hostname} at the address below`}
                      {domain.last_verified_at && ` · last verified ${new Date(domain.last_verified_at).toLocaleString()}`}
                    </p>
                    {domain.routing_mode === 'cdn' && domain.routing_record.value && !domain.routing_record.written && (
                      <CopyField
                        record={domain.routing_record}
                        warn="A root domain (no subdomain) cannot be a CNAME: use your DNS provider's ALIAS or ANAME record, or a DNS zone in your cloud account."
                      />
                    )}
                  </div>
                )}

                {domain.status === 'DISABLED' && (
                  <p className="text-xs text-muted-foreground flex items-center gap-1.5">
                    <ShieldX className="size-3.5" />
                    Disabled, ownership could no longer be verified, or it was removed.
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}
      </div>
    </div>
  );
}
