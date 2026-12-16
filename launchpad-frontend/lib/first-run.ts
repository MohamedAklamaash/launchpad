import type { Application } from '../types/application';
import type { Infrastructure } from '../types/infrastructure';

/**
 * Where a first-time user is on the way to a live application, derived from what exists.
 * Pure (the registry lookup is injected), so the overview, the onboarding screens and the
 * tests all agree on it. Returns null once nothing is outstanding, or once the user has
 * dismissed the final step.
 */
export type FirstRunKey =
  | 'connect'
  | 'run-script'
  | 'provisioning'
  | 'fix-infra'
  | 'deploy'
  | 'building'
  | 'fix-app'
  | 'live';

export type FirstRunStepState = 'done' | 'current' | 'pending' | 'error';

export interface FirstRunStage {
  label: string;
  state: FirstRunStepState;
}

export interface FirstRunStep {
  key: FirstRunKey;
  title: string;
  body: string;
  href: string;
  cta: string;
  /** "Usually 5 to 10 minutes" */
  etaText?: string;
  tone: 'brand' | 'warning' | 'destructive' | 'success';
  /** The whole journey, with this step marked current (or error). */
  stages: FirstRunStage[];
  /** Zero-based index of the current stage in `stages`. */
  stage: number;
  /** Extra links shown with the final step. */
  also?: { label: string; href: string }[];
}

export interface FirstRunInput {
  infrastructures: Pick<Infrastructure, 'id' | 'name' | 'status' | 'is_cloud_authenticated' | 'compute_type'>[];
  /** null while the application list is still loading. */
  apps: Pick<Application, 'id' | 'name' | 'status' | 'is_sleeping' | 'infrastructure_id' | 'deployment_url' | 'host_url'>[] | null;
  canCreateInfra: boolean;
  canDeploy: boolean;
  membersHref?: string;
  /** The final step was dismissed by this viewer. */
  dismissed?: boolean;
  /** From the registry: compute id -> usual provisioning time ("5 to 10"). */
  provisionMinutes: (computeType: string) => string | undefined;
}

export const FIRST_RUN_STAGES = ['Connect a cloud account', 'Run the setup command', 'Provisioning', 'Deploy an application', 'Live'] as const;

const IN_FLIGHT = new Set(['CREATED', 'BUILDING', 'PUSHING_IMAGE', 'DEPLOYING']);

function stages(current: number, failed = false): FirstRunStage[] {
  return FIRST_RUN_STAGES.map((label, i) => ({
    label,
    state: i < current ? 'done' : i === current ? (failed ? 'error' : 'current') : 'pending',
  }));
}

function isLive(a: NonNullable<FirstRunInput['apps']>[number]): boolean {
  return a.status === 'ACTIVE' && !a.is_sleeping;
}

/** True once the organization is clearly past its first run: a second app beside a live one. */
export function firstRunComplete(apps: FirstRunInput['apps']): boolean {
  return apps !== null && apps.length > 1 && apps.some(isLive);
}

export function firstRunStep(input: FirstRunInput): FirstRunStep | null {
  const { infrastructures, apps } = input;
  if (input.dismissed || firstRunComplete(apps)) return null;

  if (infrastructures.length === 0) {
    if (!input.canCreateInfra) return null;
    return {
      key: 'connect',
      title: 'Connect a cloud account',
      body: 'Pick your cloud and region, then run one command in your own cloud shell. Nothing is created in your account until you do.',
      href: '/dashboard/infrastructures/new',
      cta: 'Connect an account',
      tone: 'brand',
      stages: stages(0),
      stage: 0,
    };
  }

  const waiting = infrastructures.find((i) => i.status === 'PENDING' && !i.is_cloud_authenticated);
  if (waiting) {
    return {
      key: 'run-script',
      title: `Run the setup command for ${waiting.name}`,
      body: 'Launchpad is waiting for the command to call back from your account. Provisioning starts on its own when it does.',
      href: `/dashboard/infrastructures/${waiting.id}`,
      cta: 'Show the command',
      etaText: 'Usually under two minutes once you run it',
      tone: 'warning',
      stages: stages(1),
      stage: 1,
    };
  }

  const failedInfra = infrastructures.find((i) => i.status === 'ERROR');
  const active = infrastructures.filter((i) => i.status === 'ACTIVE');
  if (failedInfra && active.length === 0) {
    const stage = failedInfra.is_cloud_authenticated ? 2 : 1;
    return {
      key: 'fix-infra',
      title: `Provisioning failed for ${failedInfra.name}`,
      body: 'The reason and the next step are on the infrastructure page. Reprovision retries from where it stopped.',
      href: `/dashboard/infrastructures/${failedInfra.id}`,
      cta: 'See what happened',
      tone: 'destructive',
      stages: stages(stage, true),
      stage,
    };
  }

  const provisioning = infrastructures.find((i) => i.status === 'PROVISIONING' || (i.status === 'PENDING' && i.is_cloud_authenticated));
  if (active.length === 0 && provisioning) {
    const eta = input.provisionMinutes(provisioning.compute_type);
    return {
      key: 'provisioning',
      title: `Provisioning ${provisioning.name}`,
      body: 'The network, registry and compute are being created in your account. It is safe to leave: you get an email when it is ready or if it fails.',
      href: `/dashboard/infrastructures/${provisioning.id}`,
      cta: 'Watch progress',
      etaText: eta ? `Usually ${eta} minutes` : undefined,
      tone: 'brand',
      stages: stages(2),
      stage: 2,
    };
  }

  if (active.length === 0 || apps === null) return null;

  if (apps.length === 0) {
    if (!input.canDeploy) return null;
    const target = active[0];
    return {
      key: 'deploy',
      title: 'Deploy your first application',
      body: `${target.name} is ready. Pick a GitHub repository with a Dockerfile; Launchpad builds the image in your account and puts it behind an HTTPS URL.`,
      href: `/dashboard/applications/new?infra=${target.id}`,
      cta: 'Deploy from GitHub',
      etaText: 'A first build usually takes 3 to 6 minutes',
      tone: 'brand',
      stages: stages(3),
      stage: 3,
    };
  }

  const live = apps.find(isLive);
  const building = apps.find((a) => IN_FLIGHT.has(a.status));
  const failedApp = apps.find((a) => a.status === 'FAILED');

  if (!live && building) {
    return {
      key: 'building',
      title: `Building ${building.name}`,
      body: 'Follow the build log line by line. When the roll-out finishes the app is live at its URL.',
      href: `/dashboard/applications/${building.id}`,
      cta: 'Watch the build',
      tone: 'brand',
      stages: stages(3),
      stage: 3,
    };
  }
  if (!live && failedApp) {
    return {
      key: 'fix-app',
      title: `The last deploy of ${failedApp.name} failed`,
      body: 'The reason, the next step and the build log are on the application page.',
      href: `/dashboard/applications/${failedApp.id}`,
      cta: 'See the error',
      tone: 'destructive',
      stages: stages(3, true),
      stage: 3,
    };
  }
  if (live) {
    const also = [{ label: 'Deploy on every push', href: `/dashboard/applications/${live.id}#auto-deploy` }];
    if (input.membersHref) also.push({ label: 'Invite a teammate', href: input.membersHref });
    return {
      key: 'live',
      title: `${live.name} is live`,
      body: live.deployment_url || live.host_url
        ? 'Open it at its URL. Next, add the GitHub webhook so a push deploys it, and invite the people who should see it.'
        : 'Its URL appears on the application page once the load balancer answers.',
      href: `/dashboard/applications/${live.id}`,
      cta: 'Open the application',
      tone: 'success',
      stages: stages(5),
      stage: 4,
      also,
    };
  }
  return null;
}
