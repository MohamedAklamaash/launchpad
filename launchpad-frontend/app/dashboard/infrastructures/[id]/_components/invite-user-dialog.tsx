'use client';

import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Copy, Check } from 'lucide-react';
import { authApi } from '@/lib/api/auth';
import { toast } from 'sonner';

type InviteUserDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  infraId: string;
  onInvited: () => Promise<void>;
};

export function InviteUserDialog({ open, onOpenChange, infraId: id, onInvited }: InviteUserDialogProps) {
  const [inviteForm, setInviteForm] = useState({ email: '', password: '', user_name: '', role: 'user' as 'admin' | 'user' | 'guest' });
  const [inviting, setInviting] = useState(false);
  const [inviteUrl, setInviteUrl] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const handleInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    setInviting(true);
    try {
      await authApi.inviteUser({ ...inviteForm, infra_id: id });
      const url = `${window.location.origin}/login?email=${encodeURIComponent(inviteForm.email)}`;
      setInviteUrl(url);
      toast.success('User invited successfully');
      await onInvited();
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } };
      toast.error(err.response?.data?.error || 'Failed to invite user');
    } finally {
      setInviting(false);
    }
  };

  const copyUrl = () => {
    if (!inviteUrl) return;
    navigator.clipboard.writeText(inviteUrl);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const closeInviteDialog = () => {
    onOpenChange(false);
    setInviteUrl(null);
    setInviteForm({ email: '', password: '', user_name: '', role: 'user' });
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) closeInviteDialog(); else onOpenChange(true); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="text-base font-semibold">{inviteUrl ? 'Invitation ready' : 'Invite user'}</DialogTitle>
        </DialogHeader>
        {inviteUrl ? (
          <div className="space-y-4">
            <p className="text-xs text-muted-foreground">
              Share this link with <span className="text-foreground font-mono">{inviteForm.email}</span>.
            </p>
            <div className="flex items-center gap-3 rounded-md border border-border bg-surface-1 p-3">
              <p className="flex-1 break-all font-mono text-xs text-muted-foreground">{inviteUrl}</p>
              <button aria-label="Copy link" onClick={copyUrl} className="shrink-0 rounded-sm text-muted-foreground transition-colors hover:text-foreground">
                {copied ? <Check className="size-4 text-success" /> : <Copy className="size-4" />}
              </button>
            </div>
            <Button onClick={closeInviteDialog} variant="outline" className="w-full">Done</Button>
          </div>
        ) : (
          <form onSubmit={handleInvite} className="space-y-3">
            {[
              { label: 'Email', type: 'email', placeholder: 'user@example.com', key: 'email' },
              { label: 'Username', type: 'text', placeholder: 'johndoe', key: 'user_name' },
              { label: 'Temporary password', type: 'password', placeholder: '10 to 72 characters', key: 'password' },
            ].map(({ label, type, placeholder, key }) => (
              <div key={key} className="space-y-1.5">
                <Label htmlFor={`invite-${key}`}>{label}</Label>
                <Input id={`invite-${key}`} type={type} placeholder={placeholder}
                  value={inviteForm[key as keyof typeof inviteForm]}
                  onChange={(e) => setInviteForm({ ...inviteForm, [key]: e.target.value })}
                  required minLength={key === 'password' ? 10 : undefined} maxLength={key === 'password' ? 72 : undefined}
                  />
              </div>
            ))}
            <div className="space-y-1.5">
              <Label htmlFor="invite-role">Role</Label>
              <Select value={inviteForm.role} onValueChange={(v) => setInviteForm({ ...inviteForm, role: v as 'admin' | 'user' | 'guest' })}>
                <SelectTrigger id="invite-role" className="w-full"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="admin">Admin: can deploy apps</SelectItem>
                  <SelectItem value="user">User: view only</SelectItem>
                  <SelectItem value="guest">Guest: limited access</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <Button type="submit" disabled={inviting} className="w-full mt-1">
              {inviting ? 'Inviting…' : 'Send invite'}
            </Button>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
