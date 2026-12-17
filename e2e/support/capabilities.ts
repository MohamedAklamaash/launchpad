import { existsSync } from 'node:fs';
import { CAPABILITIES_FILE, readJson } from './env.ts';

export const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

export interface Compute {
  id: string;
  label: string;
  kind: string;
  enabled: boolean;
}
export interface Provider {
  id: string;
  label: string;
  status: string;
  available: boolean;
  regions: string[];
  compute: Compute[];
  databases: { engine: string; label: string }[];
  /** The provider lists what already exists in a connected account (the "Your cloud" page). */
  discovery?: boolean;
  onboarding?: { default_trust_mode?: string | null; trust_modes?: string[] };
}

type RawRegion = string | { value?: string; id?: string };
type RawProvider = Omit<Provider, 'regions' | 'compute' | 'available'> & {
  available?: boolean;
  regions?: RawRegion[];
  compute?: (Omit<Compute, 'enabled'> & { enabled?: boolean })[];
};

export function providers(): Provider[] {
  if (process.env.E2E_LIST_ONLY && !existsSync(CAPABILITIES_FILE)) return [];
  const raw = readJson<{ providers?: RawProvider[] }>(CAPABILITIES_FILE).providers ?? [];
  return raw.map((p) => ({
    ...p,
    available: p.available !== false,
    regions: (p.regions ?? []).map((r) => (typeof r === 'string' ? r : (r.value ?? r.id ?? ''))).filter(Boolean),
    compute: (p.compute ?? []).map((c) => ({ ...c, enabled: c.enabled !== false })),
    databases: p.databases ?? [],
  }));
}
