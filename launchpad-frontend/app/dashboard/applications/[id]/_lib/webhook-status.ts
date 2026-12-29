import { Application } from '@/types/application';

const WEBHOOK_RESULT_LABELS: Record<string, string> = {
  deployed: 'deploy queued',
  ignored: 'ignored',
  duplicate: 'duplicate delivery',
  ping: 'ping received',
  preview: 'pull request preview queued',
  preview_removed: 'pull request preview removed',
  error: 'failed to queue a deploy',
};

export function webhookStatusText(app: Application, providerLabel = 'GitHub'): string {
  if (!app.webhook_configured) return `No webhook secret yet. Generate one, then add the webhook in ${providerLabel}.`;
  if (!app.last_webhook_at) return 'Secret set. No deliveries received yet.';
  const result = WEBHOOK_RESULT_LABELS[app.last_webhook_result ?? ''] ?? app.last_webhook_result ?? 'received';
  return `Last delivery ${new Date(app.last_webhook_at).toLocaleString()}: ${result}.`;
}
