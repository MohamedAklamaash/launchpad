import { useEffect, useState } from 'react';
import { infrastructureApi } from '@/lib/api/infrastructures';
import type { FailureHint } from '@/types/failure-hint';

export interface ProvisioningError {
  message: string | null;
  hint: FailureHint | null;
}

export function useProvisioningError(id: string, isOwner: boolean, status: string | undefined) {
  const [provisioningError, setProvisioningError] = useState<ProvisioningError | null>(null);

  useEffect(() => {
    if (!isOwner || status !== 'ERROR') return;
    let cancelled = false;
    infrastructureApi.getLogs(id)
      .then((logs) => {
        if (!cancelled) setProvisioningError({ message: logs.error_message, hint: logs.failure_hint ?? null });
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [id, isOwner, status]);

  return provisioningError;
}
