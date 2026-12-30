export interface PendingWebhook {
  webhook_url: string;
  secret: string;
  instructions: string;
  provider?: string;
  registered?: boolean;
}

type Store = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

const key = (appId: string) => `launchpad.webhook-pending.${appId}`;

function tabStore(): Store | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

/** The webhook secret is shown once. Created with the app, it waits here (this tab only) for the app page to show it. */
export function holdWebhook(appId: string, creds: PendingWebhook, store: Store | null = tabStore()): void {
  try {
    store?.setItem(key(appId), JSON.stringify(creds));
  } catch {
    // The secret can be rotated from the app page.
  }
}

export function takeWebhook(appId: string, store: Store | null = tabStore()): PendingWebhook | null {
  try {
    const raw = store?.getItem(key(appId));
    if (!raw) return null;
    store?.removeItem(key(appId));
    const value = JSON.parse(raw) as Partial<PendingWebhook>;
    return typeof value.webhook_url === 'string' && typeof value.secret === 'string' ? (value as PendingWebhook) : null;
  } catch {
    return null;
  }
}
