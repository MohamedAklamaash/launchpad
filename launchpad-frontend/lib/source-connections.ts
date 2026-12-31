import type { SourceConnection } from '@/lib/api/sources';
import type { User } from '@/types/auth';

export type ConnectionStatus = 'connected' | 'needs_reconnect' | 'not_connected';

const RECONNECT_KEY = 'launchpad.source-reconnect';

export function readNeedsReconnect(): Set<string> {
  try {
    const raw = JSON.parse(window.localStorage.getItem(RECONNECT_KEY) ?? '[]') as unknown;
    return new Set(Array.isArray(raw) ? raw.filter((id): id is string => typeof id === 'string') : []);
  } catch {
    return new Set();
  }
}

function writeNeedsReconnect(ids: Set<string>): void {
  try {
    window.localStorage.setItem(RECONNECT_KEY, JSON.stringify([...ids]));
  } catch {
  }
}

export function markNeedsReconnect(id: string): void {
  writeNeedsReconnect(readNeedsReconnect().add(id));
}

export function clearNeedsReconnect(id: string): void {
  const ids = readNeedsReconnect();
  if (ids.delete(id)) writeNeedsReconnect(ids);
}

export function connectionStatus(connection: SourceConnection | undefined, needsReconnect: boolean): ConnectionStatus {
  if (!connection) return 'not_connected';
  return needsReconnect ? 'needs_reconnect' : 'connected';
}

export const STATUS_LABEL: Record<ConnectionStatus, string> = {
  connected: 'Connected',
  needs_reconnect: 'Needs reconnect',
  not_connected: 'Not connected',
};

export function connectedOn(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const time = Date.parse(iso);
  if (Number.isNaN(time)) return null;
  return new Date(time).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
}

export interface SourceApp {
  id: string;
  name: string;
  auto_deploy: boolean;
}

const NAMED_LIMIT = 5;

export function dependentAppsSentence(apps: SourceApp[]): string {
  const names = apps.slice(0, NAMED_LIMIT).map((a) => a.name);
  const more = apps.length - names.length;
  if (more > 0) return `${names.join(', ')} and ${more} more`;
  if (names.length > 1) return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
  return names[0] ?? '';
}

export interface DisconnectCopy {
  title: string;
  body: string[];
}

export function disconnectCopy(label: string, apps: SourceApp[], signsInWithIt = false): DisconnectCopy {
  const title = `Disconnect ${label}?`;
  const keepsSignIn = signsInWithIt ? [`You can still sign in with ${label}. Only repository access is removed.`] : [];
  if (apps.length === 0) {
    return {
      title,
      body: [
        `No application deploys from ${label} right now.`,
        `Its repositories stop appearing in the picker until you connect again.`,
        ...keepsSignIn,
      ],
    };
  }
  const autoDeploy = apps.filter((a) => a.auto_deploy).length;
  return {
    title,
    body: [
      `${apps.length === 1 ? '1 application deploys' : `${apps.length} applications deploy`} from ${label}: ${dependentAppsSentence(apps)}.`,
      'They keep running.' + (autoDeploy > 0 ? ' Auto-deploy on push stops until you reconnect, and deploying them again needs the connection too.' : ' Deploying them again needs the connection.'),
      ...keepsSignIn,
    ],
  };
}

export function signInMethodIds(user: Pick<User, 'has_password' | 'metadata'>): string[] {
  const github = !!user.metadata?.github;
  const ids: string[] = [];
  if (user.has_password ?? !github) ids.push('email');
  if (github) ids.push('github');
  return ids;
}
