"use client";

import { useEffect, useState } from "react";
import { Timer } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { infrastructureOpsApi } from "@/lib/api/infrastructure-ops";
import { roleCan } from "@/lib/org-matrix";
import { describeHours, MAX_TTL_HOURS } from "@/lib/ttl";
import type { OrgRole } from "@/types/organization";

/** New infrastructures delete themselves after this many hours unless it is left empty (off). */
export function OrgTtlDefault({ myRole }: { myRole: OrgRole }) {
  const [saved, setSaved] = useState<number | null | undefined>(undefined);
  const [hours, setHours] = useState("");
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const canEdit = roleCan(myRole, "delete_infrastructure");

  useEffect(() => {
    let cancelled = false;
    infrastructureOpsApi
      .getTtlDefault()
      .then((d) => {
        if (cancelled) return;
        setSaved(d.default_ttl_hours ?? null);
        setHours(d.default_ttl_hours ? String(d.default_ttl_hours) : "");
      })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, []);

  const parsed = hours.trim() === "" ? null : Number(hours);
  const valid = parsed === null || (Number.isInteger(parsed) && parsed >= 1 && parsed <= MAX_TTL_HOURS);
  const dirty = parsed !== saved;

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!valid || !dirty) return;
    setSaving(true);
    try {
      const d = await infrastructureOpsApi.setTtlDefault(parsed);
      setSaved(d.default_ttl_hours ?? null);
      toast.success(d.default_ttl_hours ? `New infrastructure deletes itself after ${describeHours(d.default_ttl_hours)}` : "Automatic deletion is off by default");
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } };
      toast.error(err.response?.data?.error || "Could not save the default");
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={save} className="flex gap-3 rounded-md border border-border bg-surface-1 p-4">
      <Timer className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      <div className="min-w-0 flex-1 space-y-2 text-sm">
        <div>
          <p className="font-medium text-foreground">Delete new infrastructure automatically</p>
          <p className="mt-0.5 text-muted-foreground">
            {saved === undefined
              ? failed ? "Could not load the default." : "Loading…"
              : saved
                ? `New infrastructure deletes itself after ${describeHours(saved)} unless it is extended. Off by default otherwise.`
                : "Off. New infrastructure stays until someone deletes it. Turn it on for trials."}
          </p>
        </div>
        {saved !== undefined && canEdit && (
          <div className="flex flex-wrap items-end gap-2">
            <div className="space-y-1">
              <Label htmlFor="org-ttl-hours" className="text-xs text-muted-foreground">Hours (1 to {MAX_TTL_HOURS}, empty for off)</Label>
              <Input
                id="org-ttl-hours"
                type="number"
                inputMode="numeric"
                min={1}
                max={MAX_TTL_HOURS}
                value={hours}
                onChange={(e) => setHours(e.target.value)}
                aria-invalid={!valid}
                className="w-28 font-mono"
              />
            </div>
            <Button type="submit" size="sm" variant="outline" disabled={saving || !valid || !dirty}>
              {saving ? "Saving…" : "Save"}
            </Button>
          </div>
        )}
      </div>
    </form>
  );
}
