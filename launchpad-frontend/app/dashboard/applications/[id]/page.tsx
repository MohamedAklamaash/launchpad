'use client';

import { useEffect, useState, useRef, useCallback } from 'react';
import { useRouter, useParams, useSearchParams } from 'next/navigation';
import { editField, type CommandField } from '@/lib/build-commands';
import Link from 'next/link';
import dynamic from 'next/dynamic';
import { buttonVariants } from '@/components/ui/button-variants';
import { EmptyState } from '@/components/ui/empty-state';
import { Skeleton } from '@/components/ui/skeleton';
import { PackageX } from 'lucide-react';
import { Breadcrumbs } from '@/components/ui/breadcrumbs';
import { ProviderMark } from '@/components/provider-mark';
import { providerOf } from '@/lib/cloud-providers';
import { Application } from '@/types/application';
import { Infrastructure } from '@/types/infrastructure';
import { applicationApi } from '@/lib/api/applications';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { useAuthStore } from '@/lib/store/auth';
import { useOrgRole } from '@/lib/use-org-role';
import { useDemoMode } from '@/lib/use-demo-mode';
import { usePlatformStore } from '@/lib/store/platform';
import { toast } from 'sonner';
import { EditAppSheet } from '@/components/edit-app-sheet';
import { DeploymentHistory } from '@/components/deployment-history';
import { AppMetricsPanel } from '@/components/app-metrics-panel';
import { AppAlertsToggle } from '@/components/app-alerts-toggle';
import { AppLiveLogs } from '@/components/app-live-logs';
import { CustomDomainsPanel } from '@/components/custom-domains-panel';
import { ActionBar } from './_components/action-bar';
import { AppHeader } from './_components/app-header';
import { ExitedBanner, SleepingBanner } from './_components/app-banners';
import { DeployProgress } from './_components/deploy-progress';
import { DeleteDialog } from './_components/delete-dialog';
import { EnvVarsPanel } from './_components/env-vars-panel';
import { JobPanel } from './_components/job-panel';
import { RepoResourcesPanels } from './_components/repo-resources-panels';
import { WebhookSection } from './_components/webhook-section';
import { AppCostPanel } from './_components/app-cost';
import { useCostHints } from '@/lib/use-cost-hints';
import { takeWebhook } from '@/lib/pending-webhook';
import { PreviewBanner } from './_components/app-banners';
const PreviewsPanel = dynamic(() => import('./_components/previews-panel').then((m) => m.PreviewsPanel), { ssr: false });
import { ACTIVE_POLL_MS, IDLE_POLL_MS, POLLING_STATUSES } from './_lib/constants';
import { PendingAction, WebhookCredentials } from './_lib/types';

export default function ApplicationDetailPage() {
  const router = useRouter();
  const { id } = useParams<{ id: string }>();
  const [app, setApp] = useState<Application | null>(null);
  const [infra, setInfra] = useState<Infrastructure | null>(null);
  const [loading, setLoading] = useState(true);
  const [actionLoading, setActionLoading] = useState(false);
  const [pendingAction, setPendingAction] = useState<PendingAction>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [focusField, setFocusField] = useState<CommandField | null>(null);
  const searchParams = useSearchParams();
  const editRequest = searchParams.get('edit');
  const [revealedEnvs, setRevealedEnvs] = useState<Set<string>>(new Set());
  const [webhookCreds, setWebhookCreds] = useState<WebhookCredentials | null>(null);
  const [webhookLoading, setWebhookLoading] = useState(false);
  const [editingEnvs, setEditingEnvs] = useState(false);
  const [envRows, setEnvRows] = useState<[string, string][]>([]);
  const [savingEnvs, setSavingEnvs] = useState(false);
  const [hasRollbackAccess, setHasRollbackAccess] = useState(false);
  const intervalRef = useRef<NodeJS.Timeout | null>(null);
  const user = useAuthStore((s) => s.user);
  const orgRole = useOrgRole();
  const demoMode = useDemoMode();
  const previewsAvailable = usePlatformStore((s) => s.previewDeployments);
  const loadPlatform = usePlatformStore((s) => s.load);
  useEffect(() => {
    void loadPlatform();
  }, [loadPlatform]);
  const legacyCanEdit = user?.role === 'super_admin' || user?.role === 'admin';
  const canEdit = orgRole.allow('deploy', legacyCanEdit);
  const appLoaded = app !== null;
  const exited = app?.infrastructure_exited ?? false;
  useEffect(() => {
    const field = editField(editRequest) ?? editField(window.location.hash);
    if (!field || !appLoaded || !canEdit || exited) return;
    setFocusField(field);
    setEditOpen(true);
    if (editRequest) router.replace(`${window.location.pathname}${window.location.hash}`, { scroll: false });
  }, [editRequest, appLoaded, canEdit, exited, router]);
  const canEditEnvs = orgRole.allow('env_vars', legacyCanEdit);
  const canRollbackRole = orgRole.allow('rollback', legacyCanEdit);
  const canDeployNow = orgRole.allow('deploy', true);
  const canDeleteApp = orgRole.allow('delete_application', true);
  const legacyIsOwner = !!infra && !!user && infra.user_id === user.id;
  const canSeeLogs = orgRole.allow('logs_metrics', legacyIsOwner);
  const canManageDomains = orgRole.allow('custom_domains', legacyIsOwner);

  useEffect(() => {
    const held = takeWebhook(id);
    if (held) setWebhookCreds(held);
  }, [id]);

  const deletedRef = useRef(false);
  const costHints = useCostHints(app?.infrastructure_id ?? '', infra?.status === 'ACTIVE', `${app?.status}|${app?.is_sleeping}`);

  const loadApp = useCallback(async () => {
    if (deletedRef.current) return;
    try {
      const data = await applicationApi.get(id);
      setApp(data);
      return data;
    } catch (e: unknown) {
      if (deletedRef.current) return;
      const error = e as { response?: { data?: { error?: string } } };
      toast.error(error.response?.data?.error || 'Failed to load application', { id: 'app-load' });
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    loadApp();
  }, [id, loadApp]);

  useEffect(() => {
    if (!app?.infrastructure_id) return;
    infrastructureApi.get(app.infrastructure_id).then(setInfra).catch(() => setInfra(null));
  }, [app?.infrastructure_id]);

  useEffect(() => {
    if (!app) return;
    const busy = POLLING_STATUSES.includes(app.status) && !app.is_sleeping;
    intervalRef.current = setInterval(() => {
      if (!document.hidden) loadApp();
    }, busy ? ACTIVE_POLL_MS : IDLE_POLL_MS);
    return () => { if (intervalRef.current) clearInterval(intervalRef.current); };
  }, [app, app?.status, app?.is_sleeping, loadApp]);

  const generateWebhook = async () => {
    setWebhookLoading(true);
    try {
      const creds = await applicationApi.rotateWebhookSecret(id);
      setWebhookCreds(creds);
      loadApp();
      toast.success('Webhook secret generated. Save it now, it will not be shown again.');
    } catch (e: unknown) {
      const error = e as { response?: { data?: { error?: string } } };
      toast.error(error.response?.data?.error || 'Failed to generate webhook secret');
    } finally {
      setWebhookLoading(false);
    }
  };

  const startEditEnvs = () => {
    setEnvRows(Object.entries(app?.envs ?? {}));
    setEditingEnvs(true);
  };

  const saveEnvs = async () => {
    setSavingEnvs(true);
    try {
      const envs = Object.fromEntries(envRows.filter(([k]) => k.trim()));
      await applicationApi.update(id, { envs });
      setApp((prev) => (prev ? { ...prev, envs } : prev));
      toast.success('Environment variables updated');
      setEditingEnvs(false);
    } catch (e: unknown) {
      const error = e as { response?: { data?: { error?: string } } };
      toast.error(error.response?.data?.error || 'Failed to update variables');
    } finally {
      setSavingEnvs(false);
    }
  };

  const copyToClipboard = (value: string, label: string) => {
    navigator.clipboard.writeText(value).then(
      () => toast.success(`${label} copied`),
      () => toast.error(`Failed to copy ${label}`),
    );
  };

  const action = async (fn: () => Promise<void>, successMsg: string, key: PendingAction = null) => {
    setActionLoading(true);
    setPendingAction(key);
    try {
      await fn();
      toast.success(successMsg);
      loadApp();
    } catch (e: unknown) {
      const error = e as { response?: { data?: { error?: string } } };
      toast.error(error.response?.data?.error || 'Action failed');
    } finally {
      setActionLoading(false);
      setPendingAction(null);
    }
  };

  if (loading) return (
    <div className="space-y-6" role="status" aria-busy="true" aria-label="Loading application">
      <Skeleton className="h-4 w-48" />
      <div className="space-y-2.5">
        <Skeleton className="h-7 w-56" />
        <Skeleton className="h-4 w-80 max-w-full" />
      </div>
      <Skeleton className="h-[3.75rem] w-full" />
      <div className="grid grid-cols-1 gap-4 md:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Skeleton className="h-40 w-full" />
        <Skeleton className="h-40 w-full" />
      </div>
    </div>
  );

  if (!app) return (
    <EmptyState
      icon={PackageX}
      title="Application not found"
      description="It may have been deleted, or you may not have access to it."
      action={<Link href="/dashboard/applications" className={buttonVariants({ variant: 'outline' })}>Back to applications</Link>}
    />
  );


  const displayStatus = app.is_sleeping ? 'SLEEPING' : app.status;
  const placeholderUrls = demoMode || !!infra?.is_mock;

  return (
    <div className="reveal space-y-6">
      <Breadcrumbs
        items={[
          { label: 'Applications', href: '/dashboard/applications' },
          ...(infra
            ? [{ label: <><ProviderMark provider={providerOf(infra)} size={12} />{infra.name}</>, href: `/dashboard/infrastructures/${infra.id}` }]
            : []),
          { label: app.name },
        ]}
      />

      <AppHeader app={app} displayStatus={displayStatus} infra={infra}>
        <ActionBar
          app={app}
          appId={id}
          canDeployNow={canDeployNow}
          canRollbackRole={canRollbackRole}
          hasRollbackAccess={hasRollbackAccess}
          canDeleteApp={canDeleteApp}
          canEdit={canEdit}
          actionLoading={actionLoading}
          pendingAction={pendingAction}
          onAction={action}
          onDelete={() => setDeleteOpen(true)}
          onEdit={() => setEditOpen(true)}
        />
      </AppHeader>

      {app.infrastructure_exited && <ExitedBanner />}

      {app.is_sleeping && <SleepingBanner />}

      {app.preview && <PreviewBanner preview={app.preview} />}

      <DeployProgress
        app={app}
        appId={id}
        infra={infra}
        canSeeLogs={canSeeLogs}
        canRetry={canDeployNow && !app.infrastructure_exited}
        retrying={pendingAction === 'retry'}
        onRetry={() => action(() => applicationApi.deploy(id), 'Retry queued', 'retry')}
        onEdit={canEdit && !app.infrastructure_exited ? () => setEditOpen(true) : undefined}
        canDomain={canManageDomains && !!infra && (!app.kind || app.kind === 'web')}
        placeholderUrls={placeholderUrls}
      />

      <RepoResourcesPanels app={app} computeType={infra?.compute_type} />

      {app.kind && app.kind !== 'web' && <JobPanel app={app} />}

      <AppCostPanel cost={costHints?.estimate?.apps?.find((a) => a.id === id)} simulated={!!infra?.is_mock} />

      {!app.preview && (
        <WebhookSection
          app={app}
          canEdit={canEdit}
          webhookCreds={webhookCreds}
          webhookLoading={webhookLoading}
          onGenerate={generateWebhook}
          onCopy={copyToClipboard}
        />
      )}

      {!app.preview && previewsAvailable && (
        <PreviewsPanel app={app} appId={id} canEdit={canEdit && !app.infrastructure_exited} onChanged={() => loadApp()} />
      )}

      {(canEditEnvs || (app.envs && Object.keys(app.envs).length > 0)) && (
        <EnvVarsPanel
          app={app}
          canEditEnvs={canEditEnvs}
          editingEnvs={editingEnvs}
          savingEnvs={savingEnvs}
          envRows={envRows}
          setEnvRows={setEnvRows}
          revealedEnvs={revealedEnvs}
          setRevealedEnvs={setRevealedEnvs}
          onStartEdit={startEditEnvs}
          onCancel={() => setEditingEnvs(false)}
          onSave={saveEnvs}
        />
      )}

      <DeploymentHistory
        appId={id}
        appStatus={app.status}
        refreshKey={`${app.updated_at}|${app.last_webhook_at ?? ''}`}
        canRollback={!!canRollbackRole && !app.infrastructure_exited}
        canList={!!canRollbackRole}
        onRolledBack={() => loadApp()}
        onAccessChange={setHasRollbackAccess}
      />

      {canSeeLogs && infra && (
        <div className="space-y-3">
          <h2 className="text-sm font-medium text-foreground">Observability</h2>
          <AppAlertsToggle
            appId={id}
            enabled={app.alerts_enabled ?? true}
            canEdit={canEdit && !app.infrastructure_exited}
            onChange={(enabled) => setApp((prev) => (prev ? { ...prev, alerts_enabled: enabled } : prev))}
          />
          <AppMetricsPanel appId={id} infraId={infra.id} computeType={infra.compute_type} isMock={infra.is_mock} cloudProvider={infra.cloud_provider} />
          <AppLiveLogs appId={id} infraId={infra.id} computeType={infra.compute_type} cloudProvider={infra.cloud_provider} deployed={app.status === 'ACTIVE' || app.is_sleeping || Boolean(app.deployment_url)} />
        </div>
      )}

      {canManageDomains && infra && (!app.kind || app.kind === 'web') && <CustomDomainsPanel appId={id} infraId={infra.id} />}

      <DeleteDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        appName={app.name}
        actionLoading={actionLoading}
        pendingAction={pendingAction}
        onConfirm={() => action(async () => {
          deletedRef.current = true;
          try {
            await applicationApi.delete(id);
          } catch (err) {
            deletedRef.current = false;
            throw err;
          }
          router.push('/dashboard');
        }, 'Application deleted', 'delete')}
      />

      {editOpen && (
        <EditAppSheet
          app={app}
          focusField={focusField}
          computeType={infra?.compute_type}
          open={editOpen}
          onClose={() => { setEditOpen(false); setFocusField(null); }}
          onSaved={() => loadApp()}
        />
      )}
    </div>
  );
}
