export const POLLING_STATUSES = ['CREATED', 'BUILDING', 'PUSHING_IMAGE', 'DEPLOYING'];
export const ACTIVE_POLL_MS = 3000;
export const IDLE_POLL_MS = 15000;
export const IN_PROGRESS_BUILD_STATUSES = ['BUILDING', 'PUSHING_IMAGE'];

export const IN_FLIGHT_HINT: Record<string, string> = {
  CREATED: 'Queued, waiting for a build slot…',
  BUILDING: 'Building your image, usually a couple of minutes…',
  PUSHING_IMAGE: 'Pushing the built image to your registry…',
  DEPLOYING: 'Rolling out, waiting for tasks to pass health checks…',
};

export const FOCUS_ICON = 'rounded-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60';
