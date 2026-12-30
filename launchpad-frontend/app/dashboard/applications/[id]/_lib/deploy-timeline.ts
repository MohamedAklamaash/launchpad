import type { TimelineStep } from '@/components/ui/status-timeline';

const STAGES = [
  { status: 'CREATED', label: 'Fetching source', detail: 'Queued for a build slot in your account; the commit is then pulled from your repository.' },
  { status: 'BUILDING', label: 'Building', detail: 'Building the image. The log below streams as it runs.' },
  { status: 'PUSHING_IMAGE', label: 'Pushing image', detail: 'Pushing the built image to your registry.' },
  { status: 'DEPLOYING', label: 'Rolling out', detail: 'Rolling out: new tasks start and must pass their health checks before traffic moves.' },
  { status: 'ACTIVE', label: 'Live', detail: undefined },
];

export function deployTimeline(status: string): TimelineStep[] | null {
  const stage = STAGES.findIndex((s) => s.status === status);
  if (stage < 0) return null;
  return STAGES.map((s, i) => ({
    label: s.label,
    state: i < stage || status === 'ACTIVE' ? 'done' : i === stage ? 'current' : 'pending',
    detail: s.detail,
  }));
}
