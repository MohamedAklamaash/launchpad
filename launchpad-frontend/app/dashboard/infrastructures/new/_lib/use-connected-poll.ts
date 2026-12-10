import { useState, useEffect } from 'react';
import { infrastructureApi } from '@/lib/api/infrastructures';

export function useConnectedPoll(createdId: string | undefined) {
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    if (!createdId || connected) return;
    const timer = setInterval(() => {
      infrastructureApi
        .get(createdId)
        .then((i) => { if (i.is_cloud_authenticated || i.status !== 'PENDING') setConnected(true); })
        .catch(() => { });
    }, 5000);
    return () => clearInterval(timer);
  }, [createdId, connected]);

  return connected;
}
