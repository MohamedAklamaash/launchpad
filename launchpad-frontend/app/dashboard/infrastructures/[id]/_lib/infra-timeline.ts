import { adapterFor, providerOf } from '@/lib/cloud-providers';
import type { StepState, TimelineStep } from '@/components/ui/status-timeline';
import type { Infrastructure } from '@/types/infrastructure';

const HIDDEN = new Set(['DESTROYING', 'DESTROYED']);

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
  return [
    { label: 'Created', state: state(0) },
    { label: `${noun[0].toUpperCase()}${noun.slice(1)} connected`, state: state(1) },
    { label: infra.status === 'UPDATING' ? 'Updating' : 'Provisioned', state: state(2) },
    { label: 'Ready', state: state(3) },
  ];
}
