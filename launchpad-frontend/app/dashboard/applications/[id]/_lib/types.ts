export type PendingAction = 'deploy' | 'sleep' | 'wake' | 'retry' | 'delete' | null;

export interface WebhookCredentials {
  webhook_url: string;
  secret: string;
  instructions: string;
  provider?: string;
  registered?: boolean;
}
