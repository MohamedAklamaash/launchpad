import type { FailureHint } from './failure-hint.ts';

export interface DiffLine {
  type: 'hunk' | 'add' | 'del' | 'ctx';
  text: string;
  old_no: number | null;
  new_no: number | null;
}

export interface FixFileDiff {
  path: string;
  status: 'added' | 'modified' | 'mode';
  mode: string;
  previous_mode: string | null;
  lines: DiffLine[];
}

export interface FixProposal {
  id: string;
  title: string;
  explanation: string;
  addresses: string[];
  resolves_refusal: boolean;
  files: FixFileDiff[];
}

export type ReconnectKind = '' | 'oauth' | 'token';

export interface FixAccess {
  can_write: boolean;
  identity: string;
  reason: string;
  message: string;
  reconnect: ReconnectKind;
}

export type RedeployNote = 'auto_deploy' | 'manual_redeploy' | 'after_merge_deploy';

export interface FixProposalList {
  supported: boolean;
  provider: string;
  provider_label: string;
  request_noun?: string;
  repository?: string;
  branch?: string;
  build_context?: string;
  proposals: FixProposal[];
  access: FixAccess | null;
  redeploy?: RedeployNote;
}

export interface FixPullRequestResult {
  pull_request: { number: number; url: string; created: boolean };
  branch: string;
  label: string;
  request_noun?: string;
}

/** A repository, or an application's repository, that fixes are listed for. */
export type FixSource =
  | { kind: 'application'; applicationId: string }
  | { kind: 'repository'; provider: string; url: string; branch: string; buildContext: string };

export interface FixError {
  code: string;
  message: string;
  access: FixAccess | null;
  hint: FailureHint | null;
}
