import type { FixAccess, FixError, FixProposal, FixProposalList, FixFileDiff, RedeployNote } from '../types/fix-proposals.ts';
import type { FailureHint } from '../types/failure-hint.ts';

const EXEC_MODE = '100755';

/**
 * The proposals worth offering beside one failure: the ones that name its code, plus, for a failed
 * build, the ones that resolve a refusal the source preflight raised. `refused` is the wizard's case
 * (no deploy yet, the preflight says the repository cannot be built as it is).
 */
export function relevantFixes(proposals: FixProposal[], context: { code?: string | null; failed?: boolean; refused?: boolean }): FixProposal[] {
  return proposals.filter(
    (p) =>
      (!!context.code && p.addresses.includes(context.code)) ||
      ((context.failed === true || context.refused === true) && p.resolves_refusal),
  );
}

export function requestNoun(list: Pick<FixProposalList, 'request_noun'>): string {
  return list.request_noun || 'pull request';
}

export function createButtonLabel(noun: string, proposal: FixProposal, several: boolean): string {
  return several ? `Create a ${noun} to ${lowerFirst(proposal.title)}` : `Create a ${noun} with this fix`;
}

function lowerFirst(text: string): string {
  return text.charAt(0).toLowerCase() + text.slice(1);
}

export function modeChangeText(file: FixFileDiff): string | null {
  if (file.status !== 'mode' || !file.previous_mode) return null;
  return file.mode === EXEC_MODE ? `Mode ${file.previous_mode} to ${file.mode}: marked executable` : `Mode ${file.previous_mode} to ${file.mode}`;
}

export function fileStatusLabel(file: FixFileDiff): string {
  if (file.status === 'added') return 'New file';
  if (file.status === 'mode') return 'Mode change only';
  return 'Modified';
}

export function attribution(list: Pick<FixProposalList, 'provider_label' | 'access'>): string {
  const who = list.access?.identity;
  return who ? `${who} on ${list.provider_label}, the account Launchpad is connected with` : `the account Launchpad is connected with on ${list.provider_label}`;
}

const BLOCKED_TITLES: Record<string, string> = {
  fix_write_scope_missing: 'The connected sign-in cannot write to this repository',
  fix_no_push_access: 'Your account cannot push to this repository',
  fix_repo_archived: 'This repository is archived',
  source_not_connected: 'This provider is not connected',
  source_token_invalid: 'The stored sign-in was rejected',
  repo_not_found: 'Launchpad cannot see this repository',
};

export function blockedTitle(access: FixAccess): string {
  return BLOCKED_TITLES[access.reason] ?? 'Launchpad cannot open this for you';
}

export function reconnectLabel(access: FixAccess): string | null {
  if (access.reconnect === 'oauth') return 'Reconnect with write access';
  if (access.reconnect === 'token') return 'Reconnect with a token that can write';
  return null;
}

export function redeployText(note: RedeployNote | undefined, noun: string): string {
  if (note === 'auto_deploy') return `We will redeploy when you merge it: this application deploys on every push to its branch.`;
  if (note === 'manual_redeploy') return `Auto-deploy is off for this application, so after you merge the ${noun} click Redeploy on the application page.`;
  return `After you merge the ${noun}, deploy the application again.`;
}

export function describeFixError(err: unknown): FixError {
  const data = ((err as { response?: { data?: Record<string, unknown> } })?.response?.data ?? {}) as Record<string, unknown>;
  const message = typeof data.error === 'string' && data.error ? data.error : 'Launchpad could not open the request. Nothing was changed in your repository.';
  return {
    code: typeof data.code === 'string' ? data.code : 'unknown',
    message,
    access: (data.access as FixAccess | undefined) ?? null,
    hint: (data.failure_hint as FailureHint | undefined) ?? null,
  };
}

/** The number a diff row shows: the new line for additions and context, the old line for removals. */
export function lineNumber(line: { type: string; old_no: number | null; new_no: number | null }): number | null {
  return line.type === 'del' ? line.old_no : line.new_no;
}
