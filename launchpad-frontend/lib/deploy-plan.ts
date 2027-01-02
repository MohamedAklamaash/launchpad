import type { BuildpacksCapability, BuildStrategy } from './build-strategy.ts';

const NAME = /^[a-z0-9]([-a-z0-9]*[a-z0-9])?$/;
const NAME_MAX = 63;
const LAST_INFRA_KEY = 'launchpad.last-infra';

export function isValidAppName(name: string): boolean {
  return name.length <= NAME_MAX && NAME.test(name);
}

export function defaultAppName(repoUrl: string, suggested?: string | null): string {
  const slug = (suggested || repoUrl.trim().replace(/\/+$/, '').replace(/\.git$/i, '').split('/').pop() || '')
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, NAME_MAX)
    .replace(/-+$/, '');
  return slug;
}

export interface PlanInfo {
  dockerfiles: string[];
  dockerfile_path: string | null;
  port: number | null;
  preflight?: { label: string; summary: string; deployable: boolean; fix: string; port?: number | null; build_context?: string; fixable_by?: string | null; warnings?: string[] | null } | null;
}

export interface BuildPlan {
  label: string;
  detail: string;
  tone: 'ok' | 'info' | 'warning';
  deployable: boolean;
  warnings: string[];
}

export function buildPlan(info: PlanInfo, buildpacks: BuildpacksCapability, strategy: BuildStrategy, dockerfilePath: string, startCommand = ''): BuildPlan {
  const plan = chooseBuildPlan(info, buildpacks, strategy, dockerfilePath, startCommand);
  return { ...plan, warnings: info.preflight?.warnings ?? [] };
}

function chooseBuildPlan(info: PlanInfo, buildpacks: BuildpacksCapability, strategy: BuildStrategy, dockerfilePath: string, startCommand: string): Omit<BuildPlan, 'warnings'> {
  const hasDockerfile = info.dockerfiles.length > 0;
  if (strategy === 'buildpacks' && buildpacks.enabled) {
    return { label: 'Buildpacks', detail: 'Built from your source with buildpacks; a Dockerfile, if any, is ignored.', tone: 'info', deployable: true };
  }
  if (hasDockerfile) {
    return { label: `Dockerfile at ${dockerfilePath || info.dockerfiles[0]}`, detail: 'Built exactly as the Dockerfile says.', tone: 'ok', deployable: true };
  }
  if (buildpacks.enabled && strategy !== 'dockerfile') {
    const p = info.preflight;
    if (p && !p.deployable && p.fixable_by === 'start_command' && startCommand.trim()) {
      return { label: p.label, detail: 'Launchpad will run your Start command.', tone: 'info', deployable: true };
    }
    if (p) return { label: p.deployable ? p.label : 'Cannot be deployed as it is', detail: p.deployable ? p.summary : `${p.summary} ${p.fix}`.trim(), tone: p.deployable ? 'info' : 'warning', deployable: p.deployable };
    return { label: 'Buildpacks', detail: 'No Dockerfile found, so Launchpad builds the source with buildpacks.', tone: 'info', deployable: true };
  }
  return { label: 'No Dockerfile found', detail: 'Add a Dockerfile to the repository, or set its path under Advanced settings if it lives deeper.', tone: 'warning', deployable: true };
}

export interface InfraChoice {
  id: string;
}

export function pickInfra<T extends InfraChoice>(eligible: T[], requested: string | null, last: string | null): T | undefined {
  return eligible.find((i) => i.id === requested) ?? eligible.find((i) => i.id === last) ?? eligible[0];
}

export function readLastInfra(): string | null {
  try {
    return window.localStorage.getItem(LAST_INFRA_KEY);
  } catch {
    return null;
  }
}

export function rememberLastInfra(id: string): void {
  try {
    window.localStorage.setItem(LAST_INFRA_KEY, id);
  } catch {
  }
}

export function safeReturnPath(raw: string | null | undefined): string | null {
  if (!raw || !raw.startsWith('/dashboard/') || raw.startsWith('//') || raw.includes('\\') || /[\r\n]/.test(raw)) return null;
  return raw;
}

export function connectInfraHref(repoUrl: string, branch: string): string {
  const back = `/dashboard/applications/new?${new URLSearchParams({ ...(repoUrl ? { repo: repoUrl } : {}), ...(branch ? { branch } : {}) }).toString()}`;
  return `/dashboard/infrastructures/new?${new URLSearchParams({ return: back }).toString()}`;
}

export function returnHref(returnPath: string, infraId: string): string {
  const [path, query = ''] = returnPath.split('?');
  const params = new URLSearchParams(query);
  params.set('infra', infraId);
  return `${path}?${params.toString()}`;
}

export interface InfraLike {
  id: string;
  status: string;
  exited_at?: string | null;
  is_cloud_authenticated?: boolean;
}

export type Waiting = { id: string; reason: 'run-setup' | 'provisioning' | 'error' };

export const isDeployTarget = (i: InfraLike): boolean => i.status === 'ACTIVE' && !i.exited_at;

export function waitingInfra(all: InfraLike[], requested: string | null): Waiting | null {
  const live = all.filter((i) => !i.exited_at && !isDeployTarget(i));
  const pick = live.find((i) => i.id === requested) ?? live.find((i) => i.status === 'PENDING' || i.status === 'PROVISIONING' || i.status === 'UPDATING') ?? live.find((i) => i.status === 'ERROR');
  if (!pick) return null;
  if (pick.status === 'ERROR') return { id: pick.id, reason: 'error' };
  return { id: pick.id, reason: pick.status === 'PENDING' && !pick.is_cloud_authenticated ? 'run-setup' : 'provisioning' };
}
