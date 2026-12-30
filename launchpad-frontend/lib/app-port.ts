export const MIN_APP_PORT = 1;
export const MAX_APP_PORT = 65535;
export const DEFAULT_APP_PORT = 8080;

export function isValidAppPort(port: number): boolean {
  return Number.isInteger(port) && port >= MIN_APP_PORT && port <= MAX_APP_PORT;
}

export const APP_PORT_ERROR = 'Use a whole number from 1 to 65535.';

/** The port after a repository inspection: what the user typed for this repo, else what was detected, else the default. Never the previous repo's. */
export function portAfterInspection(detected: number | null | undefined, touched: boolean, current: number): number {
  if (touched) return current;
  return detected && isValidAppPort(detected) ? detected : DEFAULT_APP_PORT;
}
