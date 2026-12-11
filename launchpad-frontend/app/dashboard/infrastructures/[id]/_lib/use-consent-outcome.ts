import { useEffect } from 'react';
import { toast } from 'sonner';

const OUTCOMES: Record<string, { ok: boolean; message: string }> = {
  granted: { ok: true, message: 'Admin consent granted. Run the setup command to finish connecting.' },
  denied: { ok: false, message: 'Admin consent was not granted. A tenant admin has to accept it; open the setup command for a fresh link.' },
  expired: { ok: false, message: 'That consent link expired. Open the setup command for a fresh one.' },
  invalid: { ok: false, message: 'That consent link was already used or is not valid. Open the setup command for a fresh one.' },
  tenant_mismatch: { ok: false, message: 'Consent came from a different tenant than the one this infrastructure is connected to.' },
};

/** Reports the ?consent= outcome the provider's consent redirect lands with, then drops it from the URL. */
export function useConsentOutcome() {
  useEffect(() => {
    const url = new URL(window.location.href);
    const outcome = OUTCOMES[url.searchParams.get('consent') ?? ''];
    if (!outcome) return;
    if (outcome.ok) toast.success(outcome.message);
    else toast.error(outcome.message);
    url.searchParams.delete('consent');
    window.history.replaceState(null, '', url.toString());
  }, []);
}
