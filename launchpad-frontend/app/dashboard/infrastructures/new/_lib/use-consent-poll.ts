import { useEffect, useState } from 'react';
import { infrastructureApi } from '@/lib/api/infrastructures';

export function useConsentPoll(infraId: string | undefined, enabled: boolean) {
  const [granted, setGranted] = useState(false);

  useEffect(() => {
    if (!infraId || !enabled || granted) return;
    const timer = setInterval(() => {
      infrastructureApi
        .get(infraId)
        .then((i) => { if (i.provider_consent?.granted) setGranted(true); })
        .catch(() => { });
    }, 5000);
    return () => clearInterval(timer);
  }, [infraId, enabled, granted]);

  return granted;
}
