export interface FailureSnippet {
  title: string;
  language: string;
  code: string;
}

export interface FailureHint {
  code: string;
  reason: string;
  next_step: string;
  steps?: string[];
  snippet?: FailureSnippet | null;
  deployment_id?: string | null;
  action?: { label: string; field: 'install_command' | 'build_command' | 'start_command' } | null;
}
