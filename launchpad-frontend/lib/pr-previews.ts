export interface PrPreviewSettings {
  preview_deployments: boolean;
  preview_max_concurrent: number;
}

export const PREVIEW_CAP_CHOICES = [1, 2, 3, 5, 10];

/** Plain statement of what turning previews on can cost; shown next to the toggle. */
export function previewCostCopy(maxConcurrent: number): string {
  const n = Math.max(1, Math.floor(maxConcurrent));
  return (
    `Each open pull request from this repository gets its own small deployment (the smallest size) in your cloud account, ` +
    `which your cloud provider bills you for while it runs. At most ${n} run at once; the rest are skipped. ` +
    `A preview is removed when its pull request closes, or after a few days without new commits. ` +
    `Pull requests from forks are ignored, and previews get no database unless you attach one.`
  );
}

/** `remaining` is the time left from remainingLabel in lib/ttl.ts, null once it has passed. */
export function previewExpiryText(remaining: string | null): string {
  return remaining ? `Removed in ${remaining} without new commits` : 'Removal due';
}

export function pullRequestLabel(number: number, title: string): string {
  const trimmed = title.trim();
  return trimmed ? `#${number} ${trimmed}` : `#${number}`;
}

export function droppedEnvsText(keys: string[]): string | null {
  if (keys.length === 0) return null;
  const shown = keys.slice(0, 3).join(', ');
  const more = keys.length > 3 ? ` and ${keys.length - 3} more` : '';
  return `Not copied because they look like database connections: ${shown}${more}.`;
}

export function capDraftIsValid(value: number): boolean {
  return Number.isInteger(value) && value >= 1 && value <= 10;
}
