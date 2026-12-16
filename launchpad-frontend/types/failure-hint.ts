/** Plain-language reason and next step the API attaches to a known failure (shared/errors/hints). */
export interface FailureHint {
  code: string;
  reason: string;
  next_step: string;
}
