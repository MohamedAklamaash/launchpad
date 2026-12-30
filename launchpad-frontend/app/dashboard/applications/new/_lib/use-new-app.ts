'use client';

import { useEffect, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { toast } from 'sonner';
import { applicationApi } from '@/lib/api/applications';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { sourcesApi } from '@/lib/api/sources';
import type { GithubRepository } from '@/lib/api/github';
import { DEFAULT_APP_PORT, portAfterInspection } from '@/lib/app-port';
import type { BuildStrategy } from '@/lib/build-strategy';
import { computeMachineSizes, computeSizing } from '@/lib/cloud-providers';
import { defaultAppName, isDeployTarget, pickInfra, readLastInfra, rememberLastInfra, waitingInfra } from '@/lib/deploy-plan';
import { envPayload, withNeededRows, type EnvRow } from '@/lib/env-text';
import { jobPayload, type JobFormFields } from '@/lib/jobs';
import { holdWebhook } from '@/lib/pending-webhook';
import { DEFAULT_SOURCE_PROVIDER, isRepoUrl, type SourceProviderCap } from '@/lib/source-providers';
import type { ApplicationCreate } from '@/types/application';
import type { Infrastructure } from '@/types/infrastructure';
import type { Inspection } from '../_components/repository-step';
import { readableCreateError } from './create-error';
import type { NewApplicationForm } from './types';

const SETTLE_POLL_MS = 8000;

function providerForUrl(providers: SourceProviderCap[], url: string): string {
  if (isRepoUrl(DEFAULT_SOURCE_PROVIDER, url)) return DEFAULT_SOURCE_PROVIDER;
  return providers.find((p) => p.id !== DEFAULT_SOURCE_PROVIDER && isRepoUrl(p.id, url))?.id ?? DEFAULT_SOURCE_PROVIDER;
}

function withoutCommands(form: NewApplicationForm): Omit<NewApplicationForm, 'install_command' | 'build_command' | 'start_command'> {
  const { install_command: _i, build_command: _b, start_command: _s, ...rest } = form; // eslint-disable-line @typescript-eslint/no-unused-vars
  return rest;
}

export interface Extras {
  autoDeploy: boolean;
  previews: boolean;
  databaseIds: string[];
}

export function useNewApp(providers: SourceProviderCap[]) {
  const router = useRouter();
  const search = useSearchParams();
  const requestedInfra = search.get('infra');
  const [all, setAll] = useState<Infrastructure[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [sourceProvider, setSourceProvider] = useState(DEFAULT_SOURCE_PROVIDER);
  const [inspection, setInspection] = useState<Inspection>({ state: 'idle' });
  const [envRows, setEnvRows] = useState<EnvRow[]>([]);
  const [needed, setNeeded] = useState<string[]>([]);
  const [extras, setExtras] = useState<Extras>({ autoDeploy: true, previews: false, databaseIds: [] });
  const nameTouched = useRef(false);
  const portTouched = useRef(false);
  const contextTouched = useRef(false);
  const [form, setForm] = useState<NewApplicationForm>({
    infrastructure_id: '',
    name: '',
    description: '',
    project_remote_url: '',
    project_branch: 'main',
    dockerfile_path: 'Dockerfile',
    build_strategy: 'auto' as BuildStrategy,
    build_context: '',
    install_command: '',
    build_command: '',
    start_command: '',
    port: DEFAULT_APP_PORT,
    machine_size: '',
  });

  const set = (k: string, v: string | number) => {
    if (k === 'name') nameTouched.current = true;
    if (k === 'port') portTouched.current = true;
    if (k === 'build_context') contextTouched.current = true;
    setForm((p) => ({ ...p, [k]: v }));
  };

  const eligible = (all ?? []).filter(isDeployTarget);
  const waiting = all ? waitingInfra(all, requestedInfra) : null;
  const selectedInfra = eligible.find((i) => i.id === form.infrastructure_id);
  const machineSizes = selectedInfra && computeSizing(selectedInfra.compute_type) === 'machine' ? computeMachineSizes(selectedInfra.compute_type) : [];
  const machineSize = machineSizes.find((m) => m.id === form.machine_size)?.id ?? machineSizes[0]?.id ?? '';

  const [reloads, setReloads] = useState(0);
  useEffect(() => {
    let live = true;
    infrastructureApi.list()
      .then((data) => {
        if (!live) return;
        setAll(data);
        const targets = data.filter(isDeployTarget);
        setForm((p) => (targets.some((i) => i.id === p.infrastructure_id) ? p : { ...p, infrastructure_id: pickInfra(targets, requestedInfra, readLastInfra())?.id ?? '' }));
      })
      .catch(() => toast.error('Could not load your infrastructure', { id: 'app-new-infra-load' }));
    return () => {
      live = false;
    };
  }, [requestedInfra, reloads]);

  const settling = all !== null && eligible.length === 0 && waiting !== null && waiting.reason === 'provisioning';
  useEffect(() => {
    if (!settling) return;
    const timer = setInterval(() => {
      if (!document.hidden) setReloads((n) => n + 1);
    }, SETTLE_POLL_MS);
    return () => clearInterval(timer);
  }, [settling]);

  const inspect = (url: string, branch: string | undefined, provider: string) => {
    if (!isRepoUrl(provider, url)) return;
    setInspection({ state: 'loading' });
    sourcesApi
      .repositoryInfo(provider, url.trim(), branch)
      .then((info) => {
        setInspection({ state: 'done', info });
        const keys = info.env_keys ?? [];
        setNeeded(keys);
        setEnvRows((rows) => withNeededRows(rows, keys));
        setForm((p) => ({
          ...p,
          project_branch: branch || info.default_branch || p.project_branch,
          dockerfile_path: info.dockerfile_path ?? p.dockerfile_path,
          port: portAfterInspection(info.port ?? info.preflight?.port, portTouched.current, p.port),
          build_context: contextTouched.current ? p.build_context : info.preflight?.build_context ?? '',
          name: nameTouched.current ? p.name : defaultAppName(url, info.suggested_name),
        }));
      })
      .catch((err: unknown) => {
        const error = err as { response?: { data?: { error?: string } } };
        setInspection({ state: 'failed', message: error.response?.data?.error || 'Could not read the repository. Check the branch, Dockerfile and port under Advanced settings.' });
      });
  };

  const chooseRepo = (url: string, branch: string, provider: string) => {
    nameTouched.current = false;
    portTouched.current = false;
    contextTouched.current = false;
    setSourceProvider(provider);
    setEnvRows((rows) => rows.filter(([k, v]) => v !== '' || !needed.includes(k)));
    setNeeded([]);
    setForm((p) => ({ ...p, project_remote_url: url, project_branch: branch, port: DEFAULT_APP_PORT, dockerfile_path: 'Dockerfile', build_context: '', name: defaultAppName(url) }));
    inspect(url, branch || undefined, provider);
  };

  const pickRepo = (repo: GithubRepository) => chooseRepo(repo.html_url, repo.default_branch, repo.source ?? sourceProvider);

  const urlChange = (url: string) => {
    if (isRepoUrl(sourceProvider, url)) chooseRepo(url, '', sourceProvider);
    else {
      setForm((p) => ({ ...p, project_remote_url: url }));
      setInspection({ state: 'idle' });
    }
  };

  const changeSourceProvider = (id: string) => {
    setSourceProvider(id);
    portTouched.current = false;
    setForm((p) => ({ ...p, project_remote_url: '', port: DEFAULT_APP_PORT }));
    setInspection({ state: 'idle' });
  };

  const branchBlur = () => {
    if (inspection.state === 'done' && inspection.info.branch !== form.project_branch) inspect(form.project_remote_url, form.project_branch, sourceProvider);
  };

  const presetRepo = search.get('repo');
  const presetBranch = search.get('branch') ?? '';
  const presetDone = useRef(false);
  useEffect(() => {
    if (presetDone.current || !presetRepo) return;
    presetDone.current = true;
    chooseRepo(presetRepo, presetBranch, providerForUrl(providers, presetRepo));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, from the link that brought us here
  }, []);

  const launch = async (job: JobFormFields, commands: Partial<ApplicationCreate>) => {
    setLoading(true);
    try {
      const app = await applicationApi.create({
        ...withoutCommands(form),
        ...(sourceProvider === DEFAULT_SOURCE_PROVIDER ? {} : { source_provider: sourceProvider }),
        ...(job.kind === 'web' ? {} : { port: undefined }),
        machine_size: machineSize || undefined,
        envs: envPayload(envRows),
        ...(extras.databaseIds.length > 0 ? { attached_database_ids: extras.databaseIds } : {}),
        ...commands,
        ...jobPayload(job),
      });
      rememberLastInfra(form.infrastructure_id);
      await applyExtras(app.id, extras);
      router.push(`/dashboard/applications/${app.id}`);
    } catch (err: unknown) {
      const error = err as { response?: { data?: { error?: string } } };
      toast.error(readableCreateError(error.response?.data?.error || 'Could not deploy the application.'));
      setLoading(false);
    }
  };

  return {
    form, set, loading, launch, inspection, sourceProvider, changeSourceProvider, pickRepo, urlChange, branchBlur,
    all, eligible, waiting, selectedInfra, machineSizes, machineSize, envRows, setEnvRows, needed, extras, setExtras,
  };
}

async function applyExtras(appId: string, extras: Extras): Promise<void> {
  if (extras.previews) {
    await applicationApi.update(appId, { preview_deployments: true })
      .catch(() => toast.warning('The application was created, but pull request previews could not be turned on. Turn them on from the application page.'));
  }
  if (extras.autoDeploy) {
    await applicationApi.rotateWebhookSecret(appId)
      .then((creds) => {
        if (!creds.registered) holdWebhook(appId, creds);
      })
      .catch(() => toast.warning('The application was created, but auto-deploy on push could not be set up. Set it up from the application page.'));
  }
}
