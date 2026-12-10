import type { TimelineStep } from '@/components/ui/status-timeline';
import { IN_FLIGHT_HINT } from './constants';

const STAGES = [
  { status: 'CREATED', label: 'Queued' },
  { status: 'BUILDING', label: 'Build' },
  { status: 'PUSHING_IMAGE', label: 'Push image' },
  { status: 'DEPLOYING', label: 'Roll out' },
  { status: 'ACTIVE', label: 'Live' },
];

export function deployTimeline(status: string): TimelineStep[] | null {
  const stage = STAGES.findIndex((s) => s.status === status);
  if (stage < 0) return null;
  return STAGES.map((s, i) => ({
    label: s.label,
    state: i < stage || status === 'ACTIVE' ? 'done' : i === stage ? 'current' : 'pending',
    detail: IN_FLIGHT_HINT[s.status],
  }));
}
