import type { ActionSpec, InventoryItem } from '@/types/inventory';

export type ActionErrorCode = 'grant_missing' | 'managed' | 'confirmation_mismatch' | 'rate_limited' | 'forbidden' | 'not_listed' | 'unknown' | string;

export interface ActionError {
  code: ActionErrorCode;
  message: string;
  needs: string[];
}

/** Plain-language failure of an action call. `grant_missing` is the only one with its own next step: Refresh policy. */
export function toActionError(err: unknown): ActionError {
  const e = err as { response?: { status?: number; data?: { error?: string; code?: string; needs?: string[]; retry_after_seconds?: number } } };
  const status = e.response?.status;
  const data = e.response?.data;
  if (data?.code) {
    const wait = data.code === 'rate_limited' && data.retry_after_seconds ? ` Try again in ${data.retry_after_seconds} seconds.` : '';
    return { code: data.code, message: `${data.error ?? 'That did not work.'}${wait}`, needs: data.needs ?? [] };
  }
  if (status === 403) return { code: 'forbidden', message: data?.error ?? 'Your organization role does not permit this. Owners and admins can change resources.', needs: [] };
  return { code: 'unknown', message: data?.error ?? 'That did not work. Check your connection and try again.', needs: [] };
}

export function consequenceText(spec: ActionSpec, name: string): string {
  return spec.consequence.replaceAll('{name}', name);
}

/** The typed confirmation passes on the row's name or its id, exactly. */
export function confirmationMatches(typed: string, item: Pick<InventoryItem, 'name' | 'id'>): boolean {
  const value = typed.trim();
  return value !== '' && (value === item.name || value === item.id);
}

/** Keys the cloud or Launchpad owns: shown, never editable. Mirrors the server's list. */
export function isReservedTagKey(key: string): boolean {
  const k = key.toLowerCase();
  return k.startsWith('aws:') || k.startsWith('launchpad:') || k.startsWith('launchpad-') || k.startsWith('launchpad.dev/') || k === 'managedby';
}

export interface TagDiff {
  set: Record<string, string>;
  remove: string[];
}

export function diffTags(before: Record<string, string>, after: Record<string, string>): TagDiff {
  const set: Record<string, string> = {};
  for (const [key, value] of Object.entries(after)) {
    if (!(key in before) || before[key] !== value) set[key] = value;
  }
  const remove = Object.keys(before).filter((key) => !(key in after));
  return { set, remove };
}

export function tagDiffSummary(diff: TagDiff): string {
  const parts: string[] = [];
  const added = Object.keys(diff.set).length;
  if (added > 0) parts.push(`${added} added or changed`);
  if (diff.remove.length > 0) parts.push(`${diff.remove.length} removed`);
  return parts.join(', ');
}

/** A tag key must be 1-128 characters, a value up to 256, and at most 20 changes go in one save. */
export function validateTagEdit(diff: TagDiff): string | null {
  const total = Object.keys(diff.set).length + diff.remove.length;
  if (total === 0) return 'Nothing changed yet.';
  if (total > 20) return 'Change at most 20 tags at a time.';
  for (const [key, value] of Object.entries(diff.set)) {
    if (key.trim() === '') return 'A tag key cannot be empty.';
    if (key.length > 128) return 'Tag keys can be at most 128 characters.';
    if (value.length > 256) return 'Tag values can be at most 256 characters.';
    if (isReservedTagKey(key)) return `The tag ${key} is reserved and cannot be set here.`;
  }
  return null;
}
