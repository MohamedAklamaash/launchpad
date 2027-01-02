import type { FailureHint, FailureSnippet } from '../types/failure-hint.ts';

const ISSUE_URL = 'https://github.com/MohamedAklamaash/launchpad/issues/new';
const FALLBACK_STEP = 'Open the full log of the failed run, fix the cause, and retry.';

export interface FixCard {
  code: string;
  cause: string;
  steps: string[];
  snippet: FailureSnippet | null;
  reportHref: string | null;
  action: { label: string; href: string } | null;
}

export function reportHref(hint: FailureHint, title: string): string | null {
  if (!hint.deployment_id) return null;
  const query = new URLSearchParams({
    title: `${title}: ${hint.code}`,
    body: `Reference: ${hint.deployment_id}\nFailure code: ${hint.code}\n\nWhat I was doing:\n`,
  });
  return `${ISSUE_URL}?${query.toString()}`;
}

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
