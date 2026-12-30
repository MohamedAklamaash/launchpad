'use client';

import { useEffect, useState } from 'react';
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Database as DatabaseIcon } from 'lucide-react';
import { Application, ApplicationUpdate } from '@/types/application';
import { ManagedDatabase } from '@/types/database';
import { applicationApi } from '@/lib/api/applications';
import { databaseApi } from '@/lib/api/databases';
import { toast } from 'sonner';
import { EnvEditor } from '@/components/env-editor';
import { computeMachineSizes } from '@/lib/cloud-providers';
import { strategyHint, strategyOptions, usesDockerfilePath, type BuildStrategy } from '@/lib/build-strategy';
import { useBuildpacks } from '@/lib/use-buildpacks';
import { MAX_APP_PORT, MIN_APP_PORT } from '@/lib/app-port';
import { CommandFields } from '@/components/command-fields';
import { commandsOf, commandsValid, fieldId, methodFor, updateCommandPayload, type CommandContext, type CommandField, type CommandValues } from '@/lib/build-commands';

interface Props {
  app: Application;
  computeType?: string;
  open: boolean;
  onClose: () => void;
  onSaved: (updated: Application) => void;
  /** Focus this command field on open: the link in a failure's fix steps. */
  focusField?: CommandField | null;
}

export function EditAppSheet({ app, computeType = '', open, onClose, onSaved, focusField = null }: Props) {
  const [form, setForm] = useState({
    name: app.name,
    description: app.description ?? '',
    project_branch: app.branch,
    dockerfile_path: app.dockerfile_path,
    build_strategy: (app.build_strategy ?? 'auto') as BuildStrategy,
    port: String(app.port),
    machine_size: app.machine_size,
  });
  const [envs, setEnvs] = useState<[string, string][]>(Object.entries(app.envs ?? {}));
  const [commands, setCommands] = useState<CommandValues>(commandsOf(app));
  const [saving, setSaving] = useState(false);
  const [databases, setDatabases] = useState<ManagedDatabase[]>([]);
  const [attachedIds, setAttachedIds] = useState<string[]>(app.attached_database_ids ?? []);

  useEffect(() => {
    databaseApi.list(app.infrastructure_id)
      .then((dbs) => {
        setDatabases(dbs.filter((d) => d.status === 'ACTIVE'));
        const liveIds = new Set(dbs.map((d) => d.id));
        setAttachedIds((prev) => prev.filter((id) => liveIds.has(id)));
      })
      .catch(() => setDatabases([]));
  }, [app.infrastructure_id]);

  const toggleDatabase = (id: string) => {
    setAttachedIds((prev) => prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]);
  };

  const set = (k: string, v: string | number) => setForm((p) => ({ ...p, [k]: v }));
  const machineSizes = computeMachineSizes(computeType);
  const buildpacks = useBuildpacks();
  const strategies = strategyOptions(buildpacks);
  const isWeb = !app.kind || app.kind === 'web';
  const commandContext: CommandContext = { method: methodFor(null, buildpacks.enabled, form.build_strategy) };
  const changedCommands = updateCommandPayload(commandsOf(app), commands);
  if (!isWeb) delete changedCommands.start_command;

  useEffect(() => {
    if (!open || !focusField) return;
    const timer = window.setTimeout(() => {
      const input = document.getElementById(fieldId('edit', focusField));
      input?.scrollIntoView({ block: 'center' });
      input?.focus();
    }, 150);
    return () => window.clearTimeout(timer);
  }, [open, focusField]);

  const handleSave = async () => {
    setSaving(true);
    try {
      const payload: ApplicationUpdate = {
        name: form.name.trim(),
        description: form.description,
        project_branch: form.project_branch.trim(),
        dockerfile_path: form.dockerfile_path.trim(),
        ...(strategies.length > 0 ? { build_strategy: form.build_strategy } : {}),
        ...changedCommands,
        port: Number(form.port),
        ...(machineSizes.length > 0 && form.machine_size ? { machine_size: form.machine_size } : {}),
        envs: Object.fromEntries(envs.filter(([k]) => k.trim())),
        attached_database_ids: attachedIds,
      };
      const updated = await applicationApi.update(app.id, payload);
      toast.success('Application updated');
      onSaved(updated);
      onClose();
    } catch (err: unknown) {
      const error = err as { response?: { data?: { error?: string } } };
      toast.error(error.response?.data?.error || 'Update failed');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Sheet open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <SheetContent className="flex w-full flex-col overflow-y-auto sm:w-[480px] sm:max-w-[640px]">
        <SheetHeader className="shrink-0">
          <SheetTitle className="text-foreground">Edit application</SheetTitle>
        </SheetHeader>

        <div className="flex-1 space-y-6 overflow-y-auto px-4">
          <Section label="General">
            <Field id="edit-name" label="Name">
              <Input id="edit-name" value={form.name} onChange={(e) => set('name', e.target.value)} />
            </Field>
            <Field id="edit-description" label="Description">
              <Input id="edit-description" value={form.description} onChange={(e) => set('description', e.target.value)}
                placeholder="Optional" />
            </Field>
          </Section>

          <Section label="Repository">
            <Field id="edit-branch" label="Branch">
              <Input id="edit-branch" value={form.project_branch} onChange={(e) => set('project_branch', e.target.value)} className="font-mono" />
            </Field>
            {strategies.length > 0 && (
              <Field id="edit-build-strategy" label="Build with" hint={strategyHint(buildpacks, form.build_strategy)}>
                <Select value={form.build_strategy} onValueChange={(v) => v && set('build_strategy', v)}>
                  <SelectTrigger id="edit-build-strategy" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {strategies.map((o) => (
                      <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            )}
            {usesDockerfilePath(buildpacks, form.build_strategy) && (
              <Field id="edit-dockerfile" label="Dockerfile">
                <Input id="edit-dockerfile" value={form.dockerfile_path} onChange={(e) => set('dockerfile_path', e.target.value)} className="font-mono" />
              </Field>
            )}
          </Section>

          <Section label="Build and run">
            <CommandFields idPrefix="edit" context={commandContext} values={commands} includeStart={isWeb}
              onChange={(field, value) => setCommands((c) => ({ ...c, [field]: value }))} />
          </Section>

          <Section label="Resources">
            <Field id="edit-port" label="Port">
              <Input id="edit-port" type="number" value={form.port} onChange={(e) => set('port', e.target.value)}
                min={MIN_APP_PORT} max={MAX_APP_PORT} className="font-mono" />
            </Field>
            {machineSizes.length > 0 && (
              <Field id="edit-machine-size" label="Machine size">
                <Select value={form.machine_size} onValueChange={(v) => v && set('machine_size', v)}>
                  <SelectTrigger id="edit-machine-size" className="w-full font-mono">
                    <SelectValue placeholder="Choose a machine size" />
                  </SelectTrigger>
                  <SelectContent>
                    {machineSizes.map((m) => (
                      <SelectItem key={m.id} value={m.id} className="font-mono">{m.id} · {m.vcpu} vCPU · {m.memoryGb} GB</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            )}
          </Section>

          <Section label="Databases">
            {databases.length === 0 ? (
              <p className="text-xs text-muted-foreground px-1">
                No active managed databases in this infrastructure yet.
              </p>
            ) : (
              <div className="divide-y divide-border rounded-md border border-border bg-surface-1">
                {databases.map((db) => (
                  <label key={db.id} className="flex items-center gap-3 px-4 py-2.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={attachedIds.includes(db.id)}
                      onChange={() => toggleDatabase(db.id)}
                      className="h-3.5 w-3.5 accent-brand"
                    />
                    <DatabaseIcon className="size-3.5 text-muted-foreground shrink-0" />
                    <span className="text-xs text-foreground/80 flex-1 truncate">{db.name}</span>
                    <span className="data text-muted-foreground">{db.engine}</span>
                  </label>
                ))}
              </div>
            )}
            <p className="text-xs text-muted-foreground px-1 mt-1.5">
              Attaching doesn’t redeploy. Redeploy the app to inject the new credentials.
            </p>
          </Section>

          <EnvEditor envs={envs} onChange={setEnvs} />
        </div>

        <div className="shrink-0 border-t border-border p-4">
          <Button onClick={handleSave} disabled={saving || !commandsValid(commands)} size="lg" className="w-full">
            {saving ? 'Saving…' : 'Save changes'}
          </Button>
        </div>
      </SheetContent>
    </Sheet>
  );
}

function Section({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <section className="space-y-3">
      <h3 className="text-sm font-medium text-foreground">{label}</h3>
      <div className="space-y-3">{children}</div>
    </section>
  );
}

function Field({ id, label, hint, children }: { id: string; label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-baseline justify-between">
        <Label htmlFor={id}>{label}</Label>
        {hint && <span className="text-xs text-muted-foreground">{hint}</span>}
      </div>
      {children}
    </div>
  );
}
