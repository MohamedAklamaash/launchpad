import { adapterFor, providerOf } from '@/lib/cloud-providers';
import type { StepState, TimelineStep } from '@/components/ui/status-timeline';
import type { Infrastructure } from '@/types/infrastructure';

const HIDDEN = new Set(['DESTROYING', 'DESTROYED']);

/** Queued or running: the account is connected and Terraform has not finished. */
export function provisioningInFlight(infra: Pick<Infrastructure, 'status' | 'is_cloud_authenticated'>): boolean {
  return (infra.status === 'PENDING' && infra.is_cloud_authenticated) || infra.status === 'PROVISIONING' || infra.status === 'UPDATING';
}

/** One line under the current stage saying what is happening right now. */
function detailFor(infra: Infrastructure, stage: number, failed: boolean): string | undefined {
  if (failed) return undefined;
  if (stage === 1) return 'Run the setup command in your account. This page updates on its own when it calls back.';
  if (stage !== 2) return undefined;
  if (infra.status === 'PENDING') return 'Queued. A worker picks it up within a minute.';
  if (infra.status === 'UPDATING') return 'Applying the change in your account.';
  return 'Creating the network, registry and compute in your account. The log below shows each step as it runs.';
}

function stageOf(infra: Infrastructure): { stage: number; failed: boolean } {
  const connected = infra.is_cloud_authenticated;
  if (infra.status === 'ACTIVE') return { stage: 4, failed: false };
  if (infra.status === 'ERROR') return { stage: connected ? 2 : 1, failed: true };
  if (infra.status === 'PROVISIONING' || infra.status === 'UPDATING') return { stage: 2, failed: false };
  return { stage: connected ? 2 : 1, failed: false };
}

export function infraTimeline(infra: Infrastructure): TimelineStep[] | null {
  if (HIDDEN.has(infra.status)) return null;
  const noun = adapterFor(providerOf(infra)).accountNoun;
  const { stage, failed } = stageOf(infra);
  const state = (i: number): StepState => (i < stage ? 'done' : i === stage ? (failed ? 'error' : 'current') : 'pending');
  const detail = detailFor(infra, stage, failed);
  return [
    { label: 'Created', state: state(0) },
    { label: `${noun[0].toUpperCase()}${noun.slice(1)} connected`, state: state(1), detail: stage === 1 ? detail : undefined },
    { label: infra.status === 'UPDATING' ? 'Updating' : 'Provisioned', state: state(2), detail: stage === 2 ? detail : undefined },
    { label: 'Ready', state: state(3) },
  ];
}
