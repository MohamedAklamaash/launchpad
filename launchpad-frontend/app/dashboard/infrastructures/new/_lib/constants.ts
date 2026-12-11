import type { CloudProvider } from '@/types/infrastructure';
import { adapterFor } from '@/lib/providers';
import { inSentence } from '@/lib/utils';

export const API_GATEWAY_URL = process.env.NEXT_PUBLIC_API_GATEWAY_URL || 'http://localhost:8000';

export function wizardSteps(provider: CloudProvider, withRegion: boolean) {
  const m = adapterFor(provider);
  const steps = [
    { title: 'Provider', blurb: 'Pick the cloud your apps will run in. Everything Launchpad builds lives in your own account there.' },
    { title: 'Account', blurb: `Name this infrastructure and enter the ${inSentence(m.idLabel)} of the ${m.accountNoun} it will live in.` },
    { title: 'Compute', blurb: 'Choose serverless containers, a Kubernetes cluster or one Docker host VM, then set CPU and memory ceilings. This can’t be changed later.' },
    { title: 'Region', blurb: 'Pick the region Launchpad deploys into.' },
  ];
  return withRegion ? steps : steps.slice(0, 3);
}
