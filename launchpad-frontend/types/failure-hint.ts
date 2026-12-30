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
}
