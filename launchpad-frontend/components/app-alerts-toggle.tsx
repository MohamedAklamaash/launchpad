'use client';

import { useState } from 'react';
import { Bell } from 'lucide-react';
import { toast } from 'sonner';
import { applicationApi } from '@/lib/api/applications';
import { describeApiError } from '@/lib/api-error';

interface Props {
  appId: string;
  enabled: boolean;
  canEdit: boolean;
  onChange: (enabled: boolean) => void;
}

export function AppAlertsToggle({ appId, enabled, canEdit, onChange }: Props) {
  const [saving, setSaving] = useState(false);

  const toggle = async () => {
    const next = !enabled;
    setSaving(true);
    try {
      await applicationApi.update(appId, { alerts_enabled: next });
      onChange(next);
      toast.success(next ? 'Email alerts on' : 'Email alerts off');
    } catch (e: unknown) {
      toast.error(describeApiError(e, 'Could not change email alerts').message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex items-center justify-between gap-3 rounded-lg border border-border bg-card px-4 py-2.5">
      <div className="flex min-w-0 items-start gap-2">
        <Bell className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
        <div className="min-w-0">
          <p id={`alerts-label-${appId}`} className="text-sm font-medium text-foreground">Email alerts</p>
          <p className="text-xs text-muted-foreground">
            Owners and admins get an email when a deploy fails, or when this app turns unhealthy and when it recovers. Health is
            checked every few minutes from your own cloud account, on targets that report it.
          </p>
        </div>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={enabled}
        aria-labelledby={`alerts-label-${appId}`}
        disabled={saving || !canEdit}
        title={canEdit ? undefined : 'Your role cannot change this setting'}
        onClick={toggle}
        className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border border-border transition-colors disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60 ${
          enabled ? 'bg-brand' : 'bg-muted'
        }`}
      >
        <span
          aria-hidden="true"
          className={`inline-block size-3.5 rounded-full bg-background shadow transition-transform ${enabled ? 'translate-x-4' : 'translate-x-0.5'}`}
        />
      </button>
    </div>
  );
}
