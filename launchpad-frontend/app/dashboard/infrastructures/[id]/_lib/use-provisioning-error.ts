import { useEffect, useState } from 'react';
import { infrastructureApi } from '@/lib/api/infrastructures';

export function useProvisioningError(id: string, isOwner: boolean, status: string | undefined) {
  const [provisioningError, setProvisioningError] = useState<string | null>(null);

  useEffect(() => {
    if (!isOwner || status !== 'ERROR') return;
    let cancelled = false;
    infrastructureApi.getLogs(id)
      .then((logs) => { if (!cancelled) setProvisioningError(logs.error_message); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [id, isOwner, status]);

  return provisioningError;
}
