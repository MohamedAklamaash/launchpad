'use client';

import { useState } from 'react';
import { Check, ChevronsUpDown, Plus } from 'lucide-react';
import { toast } from 'sonner';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { apiErrorMessage, goToDashboard, organizationApi, switchToOrg } from '@/lib/api/organizations';
import { useOrgStore } from '@/lib/store/org';
import { useOrgRole } from '@/lib/use-org-role';
import { ROLE_LABEL } from '@/lib/org-matrix';
import { cn } from '@/lib/utils';

export function OrgSwitcher({ className }: { className?: string }) {
  const { org: active, loading } = useOrgRole();
  const orgs = useOrgStore((s) => s.orgs);
  const status = useOrgStore((s) => s.status);
  const load = useOrgStore((s) => s.load);
  const [switchingId, setSwitchingId] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState('');
  const [creating, setCreating] = useState(false);

  const handleSwitch = async (id: string, settling = false) => {
    if (id === active?.id || switchingId) return;
    setSwitchingId(id);
    try {
      await switchToOrg(id, settling);
      goToDashboard();
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Could not switch organization'));
      setSwitchingId(null);
    }
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreating(true);
    try {
      const created = await organizationApi.create(name.trim());
      await load(true);
      toast.success(`Created ${created.name}`);
      setCreateOpen(false);
      await handleSwitch(created.id, true);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Could not create organization'));
    } finally {
      setCreating(false);
    }
  };

  const label = active?.name ?? (loading ? 'Loading…' : status === 'error' ? 'Organizations unavailable' : 'No organization');

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger
          className={cn(
            'flex h-9 max-w-[220px] items-center gap-2 rounded-md px-1.5 text-sm font-medium text-foreground outline-none transition-colors hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring/60 sm:max-w-[260px]',
            className,
          )}
        >
          <span
            aria-hidden="true"
            className="flex size-6 shrink-0 items-center justify-center rounded-sm bg-foreground font-display text-2xs font-semibold text-background"
          >
            {(active?.name ?? '?').trim().charAt(0).toUpperCase()}
          </span>
          <span className="min-w-0 flex-1 truncate text-left">
            <span className="sr-only">{active ? "Switch organization, current: " : "Switch organization: "}</span>
            {label}
          </span>
          <ChevronsUpDown className="size-3.5 shrink-0 text-faint" />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="min-w-[260px]">
          <p className="eyebrow px-2 py-1.5">Organizations</p>
          {orgs.length === 0 && (
            <p className="px-3 py-2 text-xs text-muted-foreground">
              {status === 'error' ? 'Could not load your organizations.' : 'You are not in any organization yet.'}
            </p>
          )}
          {orgs.map((o) => (
            <DropdownMenuItem
              key={o.id}
              onClick={() => handleSwitch(o.id)}
              disabled={switchingId !== null}
              className="cursor-pointer"
            >
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="truncate text-sm">{o.name}</span>
                <span className="text-[11px] text-muted-foreground">
                  {o.is_personal ? 'Personal' : 'Team'} · {ROLE_LABEL[o.role]}
                </span>
              </span>
              {o.id === active?.id && (
                <>
                  <Check aria-hidden className="ml-2 h-3.5 w-3.5 text-brand" />
                  <span className="sr-only">(current)</span>
                </>
              )}
            </DropdownMenuItem>
          ))}
          <DropdownMenuSeparator />
          <DropdownMenuItem onClick={() => { setName(''); setCreateOpen(true); }} className="cursor-pointer">
            <Plus className="mr-2 h-3.5 w-3.5" />
            Create team org
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>

      <Dialog open={createOpen} onOpenChange={(o) => !creating && setCreateOpen(o)}>
        <DialogContent>
          <form onSubmit={handleCreate} className="grid gap-4">
            <DialogHeader>
              <DialogTitle className="text-base font-semibold">Create team org</DialogTitle>
            </DialogHeader>
            <div className="space-y-1.5">
              <Label htmlFor="org-name">Name</Label>
              <Input id="org-name" value={name} onChange={(e) => setName(e.target.value)} required maxLength={64}
                autoFocus placeholder="Acme Platform" />
              <p className="text-xs text-muted-foreground">You become its owner and can invite teammates afterwards.</p>
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setCreateOpen(false)} disabled={creating}>Cancel</Button>
              <Button type="submit" disabled={creating || !name.trim()}>{creating ? 'Creating…' : 'Create'}</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
