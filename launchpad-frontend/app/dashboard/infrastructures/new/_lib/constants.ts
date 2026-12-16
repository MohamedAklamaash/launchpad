import type { CloudProvider } from '@/types/infrastructure';
import { adapterFor } from '@/lib/providers';
import { inSentence } from '@/lib/utils';

export const API_GATEWAY_URL = process.env.NEXT_PUBLIC_API_GATEWAY_URL || 'http://localhost:8000';

export function wizardSteps(provider: CloudProvider, withRegion: boolean) {
  const m = adapterFor(provider);
  return [
    { title: 'Provider', blurb: 'Pick the cloud your apps will run in. Everything Launchpad builds lives in your own account there.' },
    {
      title: 'Account',
      blurb: withRegion
        ? `Name this infrastructure, enter the ${inSentence(m.idLabel)} of the ${m.accountNoun} it will live in, and pick its region.`
        : `Name this infrastructure and enter the ${inSentence(m.idLabel)} of the ${m.accountNoun} it will live in.`,
    },
    { title: 'Compute', blurb: 'Choose how your apps run. This is the one choice that can’t be changed later.' },
  ];
}
