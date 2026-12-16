import type { FailureHint } from '@/types/failure-hint';

export function FailureHintText({ hint }: { hint: FailureHint }) {
  return (
    <div className="mt-2 space-y-1 text-sm" data-failure-code={hint.code}>
      <p className="text-foreground">{hint.reason}</p>
      <p className="text-muted-foreground">
        <span className="font-medium text-foreground">Next step: </span>
        {hint.next_step}
      </p>
    </div>
  );
}
