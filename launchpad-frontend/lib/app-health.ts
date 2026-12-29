export type AppHealthState = 'healthy' | 'degraded' | 'unhealthy' | 'sleeping' | 'deploying' | 'not_deployed';

export interface HealthSubject {
  status: string;
  is_sleeping?: boolean;
  health_state?: AppHealthState | null;
  health_reason?: string | null;
}

export interface HealthBadgeModel {
  statusKey: 'HEALTHY' | 'DEGRADED' | 'UNHEALTHY';
  title: string;
}

const LIVE_STATES: AppHealthState[] = ['healthy', 'degraded', 'unhealthy'];

// The status badge already says Sleeping, Deploying, Failed and Created, so a health
// badge is only added for a running app, where the status alone ("Active") says nothing about health.
export function healthBadge(app: HealthSubject, simulated = false): HealthBadgeModel | null {
  if (app.status !== 'ACTIVE' || app.is_sleeping) return null;
  const state = app.health_state;
  if (!state || !LIVE_STATES.includes(state)) return null;
  const reason = app.health_reason || '';
  return {
    statusKey: state.toUpperCase() as HealthBadgeModel['statusKey'],
    title: simulated ? `Simulated: no real health checks run on a demo infrastructure. ${reason}`.trim() : reason,
  };
}
