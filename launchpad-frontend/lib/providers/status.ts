/** GA; Beta: live and real-capable, not yet verified on a real account; Preview: not usable for real yet (the VM targets). */
export type ProviderStatus = 'ga' | 'beta' | 'preview';

export const STATUS_NOTES: Record<Exclude<ProviderStatus, 'ga'>, string> = {
  beta: 'Beta: live and real-capable, not yet verified on a real account.',
  preview: 'Preview: simulated on demo deployments only; not usable for real yet.',
};

export function isProviderStatus(value: unknown): value is ProviderStatus {
  return value === 'ga' || value === 'beta' || value === 'preview';
}
