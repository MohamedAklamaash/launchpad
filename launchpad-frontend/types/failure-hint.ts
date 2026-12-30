export interface FailureSnippet {
  title: string;
  language: string;
  code: string;
}

/** Cause and numbered fix the API attaches to a failure (shared/errors/hints). */
export interface FailureHint {
  code: string;
  reason: string;
  next_step: string;
  steps?: string[];
  snippet?: FailureSnippet | null;
  deployment_id?: string | null;
  /** A setting that fixes it: the dashboard links to that field in the edit sheet. */
  action?: { label: string; field: 'install_command' | 'build_command' | 'start_command' } | null;
}
