import type { FailureHint, FailureSnippet } from '../types/failure-hint.ts';

const ISSUE_URL = 'https://github.com/MohamedAklamaash/launchpad/issues/new';
const FALLBACK_STEP = 'Open the full log of the failed run, fix the cause, and retry.';

export interface FixCard {
  code: string;
  cause: string;
  steps: string[];
  snippet: FailureSnippet | null;
  reportHref: string | null;
  /** A link to the setting that fixes it, when the hint names one. */
  action: { label: string; href: string } | null;
}

/** The report link carries the failure code and the reference to quote, never the raw error. */
export function reportHref(hint: FailureHint, title: string): string | null {
  if (!hint.deployment_id) return null;
  const query = new URLSearchParams({
    title: `${title}: ${hint.code}`,
    body: `Reference: ${hint.deployment_id}\nFailure code: ${hint.code}\n\nWhat I was doing:\n`,
  });
  return `${ISSUE_URL}?${query.toString()}`;
}

/** What the dashboard shows first for a failure: the cause, then numbered steps, then a copy-ready snippet. */
export function fixCard(hint: FailureHint, title: string): FixCard {
  const steps = hint.steps && hint.steps.length > 0 ? hint.steps : [hint.next_step || FALLBACK_STEP];
  return {
    code: hint.code,
    cause: hint.reason,
    steps,
    snippet: hint.snippet ?? null,
    reportHref: hint.code === 'unmatched_failure' ? reportHref(hint, title) : null,
    action: hint.action ? { label: hint.action.label, href: `?edit=${hint.action.field}` } : null,
  };
}
